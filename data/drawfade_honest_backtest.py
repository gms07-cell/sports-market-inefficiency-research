"""
DrawFade — honest backtest on REAL timestamped Betfair prices (not B365 proxy).
================================================================================
The pre-built backtesting/backtest_engine.py enters at B365 (bookmaker) odds —
the same proxy limitation the Pinnacle work had before real-price validation.
We already have real timestamped Betfair LTPs for E1/E2/E3 (data/basic_ltp_
timeline.csv, matched via data/matching/football_to_betfair_matches.csv) from
the earlier high-liquidity-league expansion. This uses those instead.

Model: lay draw when bf_implied_prob(at checkpoint cp) > historical league draw
freq * DRAW_FADE_THRESHOLD. Historical freq is fit walk-forward (train on early
seasons, test on later, never peeking at test-period results) — same discipline
as every other strategy in this project.

Checkpoints tested: 24h/12h/6h/2h/1h before kickoff (deeper = more lookahead-
free relative to any single fitted-frequency snapshot, since the model itself
only uses PRE-test-period history, not point-in-time info).
"""
import os
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMISSION = 0.02
THRESHOLD = 1.06     # config.DRAW_FADE_THRESHOLD
CP_KEYS = ["24h", "12h", "6h", "2h", "1h"]
LEAGUES = ["E1", "E2", "E3"]
TRAIN_END = pd.Timestamp("2023-07-01")   # fit on matches before this
TEST_START = pd.Timestamp("2023-07-01")  # evaluate on matches from this on


def load_fd(div):
    import glob
    frames = []
    for f in glob.glob(os.path.join(BASE, f"data/cache/*_{div}.csv")):
        df = pd.read_csv(f, low_memory=False)
        df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
        frames.append(df)
    return pd.concat(frames, ignore_index=True).dropna(subset=["Date"]) if frames else pd.DataFrame()


def build_dataset():
    """One row per matched E1/E2/E3 fixture: date, division, FTR, draw price @ each cp."""
    matches = pd.read_csv(os.path.join(BASE, "data/matching/football_to_betfair_matches.csv"),
                          low_memory=False)
    matches["betfair_market_id"] = matches["betfair_market_id"].astype(str)
    matches["date"] = pd.to_datetime(matches["date"], errors="coerce")
    tl = pd.read_csv(os.path.join(BASE, "data/basic_ltp_timeline.csv"), low_memory=False)
    tl["market_id"] = tl["market_id"].astype(str)
    tl_idx = tl.set_index("market_id").to_dict("index")

    rows = []
    for div in LEAGUES:
        fd = load_fd(div)
        m = matches[matches["division"] == div]
        merged = m.merge(fd, left_on=["date", "home_team", "away_team"],
                         right_on=["Date", "HomeTeam", "AwayTeam"], how="inner")
        for _, r in merged.iterrows():
            tlr = tl_idx.get(str(r["betfair_market_id"]))
            if tlr is None:
                continue
            ftr = r.get("FTR")
            if not isinstance(ftr, str):
                continue
            draw_sel = r.get("betfair_draw_selection_id")
            draw_price = {}
            for j in range(3):
                if tlr.get(f"rid{j}") == draw_sel:
                    for cp in CP_KEYS:
                        draw_price[cp] = tlr.get(f"p{j}_{cp}")
                    break
            if not draw_price:
                continue
            row = {"date": r["date"], "division": div, "ftr": ftr}
            row.update({f"draw_{cp}": draw_price.get(cp) for cp in CP_KEYS})
            rows.append(row)
    return pd.DataFrame(rows)


def fit_draw_freq(df, before_date):
    """Historical draw frequency per league using only matches before before_date."""
    hist = df[df["date"] < before_date]
    out = {}
    for div, g in hist.groupby("division"):
        if len(g) >= 50:
            out[div] = (g["ftr"] == "D").mean()
    return out


def backtest(df, cp, freq_by_league, threshold, date_from=None, date_to=None):
    sub = df.dropna(subset=[f"draw_{cp}"])
    if date_from is not None:
        sub = sub[sub["date"] >= date_from]
    if date_to is not None:
        sub = sub[sub["date"] < date_to]
    rets = []
    for _, r in sub.iterrows():
        freq = freq_by_league.get(r["division"])
        if freq is None:
            continue
        price = r[f"draw_{cp}"]
        if pd.isna(price) or price <= 1.0:
            continue
        bf_implied = 1.0 / price
        if bf_implied / freq <= threshold:
            continue
        won = (r["ftr"] != "D")
        pnl = (1 - COMMISSION) if won else -(price - 1)
        rets.append({"pnl": pnl, "division": r["division"], "year": r["date"].year})
    return pd.DataFrame(rets)


def stats(b):
    if len(b) < 15:
        return None
    ret = b["pnl"].values
    sh = ret.mean() / ret.std() if ret.std() > 0 else 0
    return {"n": len(b), "yield": ret.mean() * 100, "win": (b["pnl"] > 0).mean() * 100, "sh": sh}


if __name__ == "__main__":
    print("Building E1/E2/E3 dataset with real timestamped Betfair draw prices...")
    df = build_dataset()
    print(f"Matched fixtures with a draw price at ≥1 checkpoint: {len(df)}")
    print(f"Date range: {df['date'].min().date()} → {df['date'].max().date()}")
    print(f"By league: {df['division'].value_counts().to_dict()}")

    # ── A) Checkpoint comparison, full history (in-sample freq fit) ──────────
    freq_all = fit_draw_freq(df, df["date"].max() + pd.Timedelta(days=1))
    print(f"\nFull-history draw frequency: {freq_all}")

    print(f"\n{'='*90}")
    print(f"A) CHECKPOINT COMPARISON — full history, threshold {THRESHOLD}, in-sample freq")
    print("="*90)
    print(f"  {'CP':<6}{'Bets':>6}{'Yield':>8}{'Win%':>6}{'Sharpe':>8}")
    for cp in CP_KEYS:
        b = backtest(df, cp, freq_all, THRESHOLD)
        s = stats(b)
        if s:
            print(f"  {cp:<6}{s['n']:>6}{s['yield']:>+7.2f}%{s['win']:>5.1f}%{s['sh']:>8.4f}")

    # ── B) WALK-FORWARD — fit freq on pre-2023-07 matches, test after ────────
    print(f"\n{'='*90}")
    print(f"B) WALK-FORWARD — freq fit on matches before {TRAIN_END.date()}, tested after")
    print("="*90)
    freq_wf = fit_draw_freq(df, TRAIN_END)
    print(f"  Fitted (train-only) draw frequency: { {k: round(v,3) for k,v in freq_wf.items()} }")
    print(f"\n  {'CP':<6}{'Bets':>6}{'Yield':>8}{'Win%':>6}{'Sharpe':>8}")
    for cp in CP_KEYS:
        b = backtest(df, cp, freq_wf, THRESHOLD, date_from=TEST_START)
        s = stats(b)
        if s:
            print(f"  {cp:<6}{s['n']:>6}{s['yield']:>+7.2f}%{s['win']:>5.1f}%{s['sh']:>8.4f}")
        else:
            print(f"  {cp:<6}  insufficient data")

    # ── C) Best checkpoint — by league and year ──────────────────────────────
    best_cp = "6h"
    print(f"\n{'='*90}")
    print(f"C) WALK-FORWARD @ {best_cp} — by league")
    print("="*90)
    b_all = backtest(df, best_cp, freq_wf, THRESHOLD, date_from=TEST_START)
    print(f"  {'League':<8}{'Bets':>6}{'Yield':>8}{'Win%':>6}{'Sharpe':>8}")
    for div, g in b_all.groupby("division"):
        s = stats(g)
        if s:
            print(f"  {div:<8}{s['n']:>6}{s['yield']:>+7.2f}%{s['win']:>5.1f}%{s['sh']:>8.4f}")

    print(f"\n  {'Year':<8}{'Bets':>6}{'Yield':>8}{'Win%':>6}")
    for y, g in b_all.groupby("year"):
        s = stats(g)
        if s:
            print(f"  {y:<8}{s['n']:>6}{s['yield']:>+7.2f}%{s['win']:>5.1f}%")
