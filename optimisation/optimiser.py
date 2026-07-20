"""
Walk-forward Bayesian parameter optimisation for the DrawFade strategy.

Optimises three parameters:
  kelly_fraction    — 0.10 to 0.50
  harvest_threshold — £3,000 to £10,000 in steps of £500 (absolute bank level)
  max_stake_pct     — 0.005 to 0.05

Objective: maximise total_wealth (final bank + cumulative harvested profit)
Hard constraints: max_drawdown < 25%, longest harvest drought < 48 months

Walk-forward splits (never leaks held-out data):
  Split 1: Train 2010-2015, Val 2015-2017
  Split 2: Train 2010-2017, Val 2017-2019
  Split 3: Train 2010-2019, Val 2019-2021
  Split 4: Train 2010-2021, Val 2021-2023
  Held-out: 2023-2025 (never used in any split)

Usage:
  python -m optimisation.optimiser             # 150 trials per split
  python -m optimisation.optimiser --trials 5  # quick smoke test
"""

import argparse
import logging

import numpy as np
import optuna
import pandas as pd

from config import BETFAIR_COMMISSION, MIN_STAKE
from data.ingestion import download_all
from models.draw_bias import DrawBiasModel

log = logging.getLogger(__name__)
optuna.logging.set_verbosity(optuna.logging.WARNING)

# ── Walk-forward splits ────────────────────────────────────────────────────────

SPLITS = [
    {
        "name":  "Split 1",
        "label": "Train 2010–2015  Val 2015–2017",
        "train": ["1011", "1112", "1213", "1314", "1415"],
        "val":   ["1516", "1617"],
    },
    {
        "name":  "Split 2",
        "label": "Train 2010–2017  Val 2017–2019",
        "train": ["1011", "1112", "1213", "1314", "1415", "1516", "1617"],
        "val":   ["1718", "1819"],
    },
    {
        "name":  "Split 3",
        "label": "Train 2010–2019  Val 2019–2021",
        "train": ["1011", "1112", "1213", "1314", "1415",
                  "1516", "1617", "1718", "1819"],
        "val":   ["1920", "2021"],
    },
    {
        "name":  "Split 4",
        "label": "Train 2010–2021  Val 2021–2023",
        "train": ["1011", "1112", "1213", "1314", "1415",
                  "1516", "1617", "1718", "1819", "1920", "2021"],
        "val":   ["2122", "2223"],
    },
]

HELD_OUT_SEASONS  = ["2324", "2425"]
TRAIN_FOR_HELDOUT = ["1011", "1112", "1213", "1314", "1415",
                     "1516", "1617", "1718", "1819", "1920",
                     "2021", "2122", "2223"]

# Baseline params used as comparison benchmark on the held-out period.
# These match the user's manually chosen values.
MANUAL_PARAMS = {
    "kelly_fraction":    0.25,
    "harvest_threshold": 5000,
    "max_stake_pct":     0.02,
}

STARTING_BANK = 1_000.0


# ── Core helpers ───────────────────────────────────────────────────────────────

def _kelly_lay(
    model_prob:    float,
    decimal_odds:  float,
    bank:          float,
    kelly_fraction: float,
    max_stake_pct: float,
) -> float:
    """
    Commission-adjusted Kelly stake for a lay bet.
    Mirrors the fixed formula in risk_manager.py — takes params explicitly
    so the optimiser never mutates global config.
    """
    b = (1.0 - BETFAIR_COMMISSION) / (decimal_odds - 1.0)
    p = 1.0 - model_prob   # probability we WIN the lay (event doesn't happen)
    q = model_prob
    if b <= 0:
        return 0.0
    f_star = (b * p - q) / b
    if f_star <= 0:
        return 0.0
    stake = f_star * kelly_fraction * bank
    stake = min(stake, bank * max_stake_pct)
    return round(stake, 2) if stake >= MIN_STAKE else 0.0


def _months_between(d1, d2) -> float:
    return max(0.0, (pd.Timestamp(d2) - pd.Timestamp(d1)).days / 30.44)


def _longest_drought_months(harvest_dates: list, val_df: pd.DataFrame) -> float:
    """Longest gap between harvests (or between period edges and nearest harvest)."""
    if val_df.empty:
        return 0.0
    start = val_df["Date"].min()
    end   = val_df["Date"].max()

    if not harvest_dates:
        return _months_between(start, end)

    gaps = [_months_between(start, harvest_dates[0])]
    for i in range(len(harvest_dates) - 1):
        gaps.append(_months_between(harvest_dates[i], harvest_dates[i + 1]))
    gaps.append(_months_between(harvest_dates[-1], end))
    return max(gaps)


# ── Simulation ─────────────────────────────────────────────────────────────────

def _simulate(
    val_df:            pd.DataFrame,
    model:             DrawBiasModel,
    kelly_fraction:    float,
    harvest_threshold: float,   # absolute £ bank level at which to harvest
    max_stake_pct:     float,
    starting_bank:     float = STARTING_BANK,
) -> dict:
    """
    Simulate DrawFade on val_df using the given parameters.
    Does NOT mutate any global config.

    Returns:
        total_wealth      — final bank + cumulative harvested profit
        max_drawdown      — peak-to-trough fraction (e.g. 0.18 = 18%)
        longest_drought   — longest gap between harvests in months
        sharpe            — annualised Sharpe from per-bet normalised returns
        n_bets            — number of bets placed
        n_harvests        — number of harvest events
    """
    bank            = starting_bank
    total_harvested = 0.0
    peak_bank       = starting_bank
    max_dd          = 0.0
    harvest_dates   = []
    pnl_series      = []
    stake_series    = []

    for _, row in val_df.sort_values("Date").iterrows():
        league    = row.get("Div", "")
        draw_odds = row.get("B365D")
        if pd.isna(draw_odds) or draw_odds <= 0:
            continue

        should_lay, edge = model.should_lay_draw(league, draw_odds)
        if not should_lay or edge <= 0:
            continue

        actual_freq = model.bias_for(league).get("actual_draw_freq", 0.3)
        stake       = _kelly_lay(actual_freq, draw_odds, bank, kelly_fraction, max_stake_pct)
        if stake == 0.0:
            continue

        ftr       = row.get("FTR", "")
        won       = (ftr != "D")
        liability = stake * (draw_odds - 1.0)
        pnl       = stake * (1.0 - BETFAIR_COMMISSION) if won else -liability

        bank += pnl
        if bank <= 0:
            bank = 0.0
            break

        pnl_series.append(pnl)
        stake_series.append(stake)

        # Running max drawdown (against the active peak, not including harvested)
        if bank > peak_bank:
            peak_bank = bank
        dd    = (peak_bank - bank) / peak_bank if peak_bank > 0 else 0.0
        max_dd = max(max_dd, dd)

        # Harvest: when bank reaches the absolute threshold, pocket profit and reset
        if bank >= harvest_threshold:
            profit          = bank - starting_bank
            total_harvested += profit
            bank             = starting_bank
            peak_bank        = starting_bank
            harvest_dates.append(row["Date"])

    drought = _longest_drought_months(harvest_dates, val_df)

    # Sharpe from per-bet normalised returns
    if len(pnl_series) >= 2:
        pnl_arr   = np.array(pnl_series)
        stk_arr   = np.array(stake_series)
        returns   = pnl_arr / np.where(stk_arr > 0, stk_arr, 1.0)
        std       = np.std(returns, ddof=1)
        sharpe    = float(np.mean(returns) / std * np.sqrt(len(returns))) if std > 0 else 0.0
    else:
        sharpe = 0.0

    return {
        "total_wealth":    bank + total_harvested,
        "max_drawdown":    max_dd,
        "longest_drought": drought,
        "sharpe":          sharpe,
        "n_bets":          len(pnl_series),
        "n_harvests":      len(harvest_dates),
    }


# ── Optuna objective ───────────────────────────────────────────────────────────

def _objective(
    trial:    optuna.Trial,
    train_df: pd.DataFrame,
    val_df:   pd.DataFrame,
) -> float:
    kelly_fraction    = trial.suggest_float("kelly_fraction",    0.10, 0.50)
    harvest_threshold = trial.suggest_int(  "harvest_threshold", 3000, 10000, step=500)
    max_stake_pct     = trial.suggest_float("max_stake_pct",     0.005, 0.05)

    model  = DrawBiasModel().fit(train_df)
    result = _simulate(val_df, model,
                       kelly_fraction, float(harvest_threshold), max_stake_pct)

    if result["max_drawdown"] >= 0.25 or result["longest_drought"] >= 48:
        return -999.0

    return result["total_wealth"]


# ── Main optimisation run ──────────────────────────────────────────────────────

def run_optimisation(n_trials: int = 150) -> None:
    """Run 4-split walk-forward optimisation then validate on the held-out period."""

    _header("DrawFade Parameter Optimisation",
            f"Bayesian search (Optuna TPE) — {n_trials} trials per split")

    # ── Download all required data once ───────────────────────────────────────
    seen    = set()
    ordered = []
    for s in [s for sp in SPLITS for s in sp["train"] + sp["val"]] + HELD_OUT_SEASONS:
        if s not in seen:
            seen.add(s)
            ordered.append(s)

    print(f"\nDownloading data for seasons: {ordered[0]} → {ordered[-1]} …")
    full_df = download_all(seasons=ordered)

    if full_df.empty:
        print("ERROR: no data downloaded — check network connectivity.")
        return

    print(f"  {len(full_df):,} match rows loaded.\n")

    # ── Per-split optimisation ─────────────────────────────────────────────────
    split_results = []

    for split in SPLITS:
        print(f"{'─'*60}")
        print(f"  {split['name']}  {split['label']}")
        print(f"{'─'*60}")

        train_df = full_df[full_df["Season"].isin(split["train"])].copy()
        val_df   = full_df[full_df["Season"].isin(split["val"])].copy()

        print(f"  Train: {len(train_df):,} rows  |  Val: {len(val_df):,} rows")

        study = optuna.create_study(
            direction = "maximize",
            sampler   = optuna.samplers.TPESampler(seed=42),
        )
        study.optimize(
            lambda trial, td=train_df, vd=val_df: _objective(trial, td, vd),
            n_trials          = n_trials,
            show_progress_bar = True,
        )

        best = study.best_trial.params

        # Re-simulate with best params to get full metrics
        model  = DrawBiasModel().fit(train_df)
        result = _simulate(val_df, model,
                           best["kelly_fraction"],
                           float(best["harvest_threshold"]),
                           best["max_stake_pct"])

        split_results.append({
            "name":               split["name"],
            "kelly_fraction":     best["kelly_fraction"],
            "harvest_threshold":  best["harvest_threshold"],
            "max_stake_pct":      best["max_stake_pct"],
            "val_total_wealth":   result["total_wealth"],
            "val_sharpe":         result["sharpe"],
            "val_max_drawdown":   result["max_drawdown"],
            "val_drought":        result["longest_drought"],
            "val_n_bets":         result["n_bets"],
            "val_n_harvests":     result["n_harvests"],
        })

        print(f"\n  Best: Kelly={best['kelly_fraction']:.3f}  "
              f"Harvest=£{best['harvest_threshold']:,}  "
              f"MaxStake={best['max_stake_pct']:.3f}")
        print(f"  Val:  Wealth=£{result['total_wealth']:,.0f}  "
              f"Sharpe={result['sharpe']:.3f}  "
              f"MaxDD={result['max_drawdown']:.1%}  "
              f"Drought={result['longest_drought']:.0f}mo  "
              f"Bets={result['n_bets']}  Harvests={result['n_harvests']}\n")

    # ── Results table ──────────────────────────────────────────────────────────
    _print_results_table(split_results)

    # ── Averaged parameters ────────────────────────────────────────────────────
    avg_kelly   = float(np.mean([r["kelly_fraction"]   for r in split_results]))
    avg_harvest = int(round(np.mean([r["harvest_threshold"] for r in split_results]) / 500) * 500)
    avg_stake   = float(np.mean([r["max_stake_pct"]    for r in split_results]))

    print(f"\n{'═'*60}")
    print("  Averaged optimal parameters")
    print(f"{'─'*60}")
    print(f"  Kelly fraction:    {avg_kelly:.3f}")
    print(f"  Harvest threshold: £{avg_harvest:,}")
    print(f"  Max stake pct:     {avg_stake:.3f}")
    print(f"{'═'*60}\n")

    # ── Held-out validation ────────────────────────────────────────────────────
    _test_held_out(full_df, avg_kelly, avg_harvest, avg_stake)


def _print_results_table(results: list[dict]) -> None:
    W = 62
    print(f"\n{'═'*W}")
    print(f"  {'Split':<8} {'Kelly':>7} {'Harvest':>9} {'MaxStake':>9} "
          f"{'Sharpe':>8} {'MaxDD':>7}")
    print(f"{'─'*W}")
    kellys    = []
    harvests  = []
    stakes    = []
    sharpes   = []
    drawdowns = []
    for r in results:
        print(f"  {r['name']:<8} "
              f"{r['kelly_fraction']:>7.3f} "
              f"£{r['harvest_threshold']:>7,} "
              f"{r['max_stake_pct']:>9.3f} "
              f"{r['val_sharpe']:>8.3f} "
              f"{r['val_max_drawdown']:>6.1%}")
        kellys.append(r["kelly_fraction"])
        harvests.append(r["harvest_threshold"])
        stakes.append(r["max_stake_pct"])
        sharpes.append(r["val_sharpe"])
        drawdowns.append(r["val_max_drawdown"])
    print(f"{'─'*W}")
    avg_h = int(round(np.mean(harvests) / 500) * 500)
    print(f"  {'Avg':<8} "
          f"{np.mean(kellys):>7.3f} "
          f"£{avg_h:>7,} "
          f"{np.mean(stakes):>9.3f} "
          f"{np.mean(sharpes):>8.3f} "
          f"{np.mean(drawdowns):>6.1%}")
    print(f"  {'Std':<8} "
          f"{np.std(kellys):>7.3f} "
          f"£{np.std(harvests):>7,.0f} "
          f"{np.std(stakes):>9.3f} "
          f"{np.std(sharpes):>8.3f} "
          f"{np.std(drawdowns):>6.1%}")
    print(f"{'═'*W}\n")


def _test_held_out(
    full_df:     pd.DataFrame,
    avg_kelly:   float,
    avg_harvest: int,
    avg_stake:   float,
) -> None:
    print(f"{'═'*60}")
    print("  Held-out period: 2023–2025 (never used in optimisation)")
    print(f"{'─'*60}")

    held_out_df = full_df[full_df["Season"].isin(HELD_OUT_SEASONS)].copy()
    train_df    = full_df[full_df["Season"].isin(TRAIN_FOR_HELDOUT)].copy()

    if held_out_df.empty:
        print("  ERROR: no held-out data found")
        return

    model = DrawBiasModel().fit(train_df)

    # Run with averaged optimal params
    opt_result = _simulate(held_out_df, model,
                           avg_kelly, float(avg_harvest), avg_stake)

    # Run with manual params
    man_result = _simulate(held_out_df, model,
                           MANUAL_PARAMS["kelly_fraction"],
                           float(MANUAL_PARAMS["harvest_threshold"]),
                           MANUAL_PARAMS["max_stake_pct"])

    print(f"\n  {'':22} {'Wealth':>8} {'Sharpe':>8} {'MaxDD':>7} {'Harvests':>9}")
    print(f"  {'─'*58}")
    print(f"  {'Manual params':<22} "
          f"£{man_result['total_wealth']:>7,.0f} "
          f"{man_result['sharpe']:>8.3f} "
          f"{man_result['max_drawdown']:>6.1%} "
          f"{man_result['n_harvests']:>9}")
    print(f"  {'Averaged optimal':<22} "
          f"£{opt_result['total_wealth']:>7,.0f} "
          f"{opt_result['sharpe']:>8.3f} "
          f"{opt_result['max_drawdown']:>6.1%} "
          f"{opt_result['n_harvests']:>9}")

    man_wealth = man_result["total_wealth"]
    opt_wealth = opt_result["total_wealth"]

    if man_wealth > 0:
        improvement = (opt_wealth - man_wealth) / man_wealth
    else:
        improvement = 0.0

    sign = "+" if improvement >= 0 else ""
    print(f"\n  Improvement: {sign}{improvement:.1%}")
    print(f"{'─'*60}")

    THRESHOLD = 0.15
    if improvement <= THRESHOLD:
        print(f"\n  ⚠  WARNING: optimised params beat manual params by only "
              f"{sign}{improvement:.1%}")
        print(f"     (threshold: +{THRESHOLD:.0%})")
        print( "     Recommend keeping current manual parameters.")
        print( "     Averaged optimal params may be overfitting to training splits.")
    else:
        print(f"\n  ✓  Optimised params beat manual params by {sign}{improvement:.1%}")
        print( "     Averaged optimal parameters are recommended.")

    print(f"{'═'*60}\n")


# ── Formatting helpers ─────────────────────────────────────────────────────────

def _header(*lines: str) -> None:
    W = 60
    print(f"\n{'═'*W}")
    for line in lines:
        print(f"  {line}")
    print(f"{'═'*W}")


# ── CLI entry point ────────────────────────────────────────────────────────────

def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="DrawFade parameter optimiser")
    p.add_argument("--trials", type=int, default=150,
                   help="Optuna trials per split (default 150; use 5 for a smoke test)")
    return p.parse_args()


if __name__ == "__main__":
    logging.basicConfig(
        level  = logging.WARNING,
        format = "%(asctime)s %(levelname)s %(message)s",
    )
    args = _parse_args()
    run_optimisation(n_trials=args.trials)
