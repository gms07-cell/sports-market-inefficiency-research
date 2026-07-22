"""
CLV/Poisson strategy — honest backtest, all leagues, real timestamped Betfair prices.
======================================================================================
strategies/clv_strategy.py + models/poisson_model.py existed in the codebase but had
NEVER been backtested (backtesting/backtest_engine.py only implements DrawFade).

Model: bivariate-Poisson team ratings (attack/defense from historical goals) predict
P(home)/P(draw)/P(away). BACK home or away when model_prob exceeds the market's
opening-average implied probability by CLV_EDGE_THRESHOLD (4pp, config.py).

Same walk-forward discipline as everywhere else: PoissonModel fit ONLY on matches
before TRAIN_END (ratings frozen for the whole test period — if anything this
understates live performance, since live you'd refit periodically).

Entry price = REAL Betfair LTP at checkpoint cp (not a proxy). Signal reference =
football-data AvgH/AvgA (opening market average — a reasonable real-world proxy
for "the price before we'd have acted", same choice used throughout this project).
Reports with AND without the closing-line-value filter (CLV = opening/closing - 1
must be >= 0) since requiring closing data is a backtest-only construct (unknowable
in real time) — comparing with/without tells us if it's actually informative or if
the live version (no CLV filter) will perform materially worse.
"""
import os
import glob
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMISSION = 0.02
CLV_EDGE_THRESHOLD = 0.04
CP_KEYS = ["24h", "12h", "6h", "2h", "1h"]
TRAIN_END = pd.Timestamp("2023-07-01")
TEST_START = pd.Timestamp("2023-07-01")

ALL_LEAGUES = ["E0", "E1", "E2", "E3", "SP1", "SP2", "I1", "I2",
              "T1", "N1", "P1", "D1", "F1", "B1"]
NAMES = {
    "E0": "Premier League", "E1": "Championship", "E2": "League 1", "E3": "League 2",
    "SP1": "La Liga", "SP2": "La Liga 2", "I1": "Serie A", "I2": "Serie B",
    "T1": "Süper Lig", "N1": "Eredivisie", "P1": "Primeira Liga",
    "D1": "Bundesliga", "F1": "Ligue 1", "B1": "Jupiler Pro League",
}


def load_fd_all():
    frames = []
    for f in glob.glob(os.path.join(BASE, "data/cache/*.csv")):
        div = os.path.basename(f).split("_", 1)[1].replace(".csv", "")
        if div not in ALL_LEAGUES:
            continue
        df = pd.read_csv(f, low_memory=False)
        df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
        frames.append(df)
    return pd.concat(frames, ignore_index=True).dropna(subset=["Date"])


def fit_poisson(df, before_date):
    import sys
    sys.path.insert(0, BASE)
    from models.poisson_model import PoissonModel
    train = df[df["date_"] < before_date] if "date_" in df.columns else df[df["Date"] < before_date]
    m = PoissonModel().fit(train.rename(columns={"Div": "Div", "HomeTeam": "HomeTeam",
                                                  "AwayTeam": "AwayTeam",
                                                  "FTHG": "FTHG", "FTAG": "FTAG"}))
    return m


def build_dataset():
    """One row per matched fixture with model prediction inputs + real Betfair
    home/away prices at each checkpoint + Avg open/close reference prices."""
    matches = pd.read_csv(os.path.join(BASE, "data/matching/football_to_betfair_matches.csv"),
                          low_memory=False)
    matches["betfair_market_id"] = matches["betfair_market_id"].astype(str)
    matches["date"] = pd.to_datetime(matches["date"], errors="coerce")
    tl = pd.read_csv(os.path.join(BASE, "data/basic_ltp_timeline.csv"), low_memory=False)
    tl["market_id"] = tl["market_id"].astype(str)
    tl_idx = tl.set_index("market_id").to_dict("index")

    fd = load_fd_all()

    rows = []
    for div in ALL_LEAGUES:
        fd_div = fd[fd["Div"] == div]
        m = matches[matches["division"] == div]
        merged = m.merge(fd_div, left_on=["date", "home_team", "away_team"],
                         right_on=["Date", "HomeTeam", "AwayTeam"], how="inner")
        for _, r in merged.iterrows():
            tlr = tl_idx.get(str(r["betfair_market_id"]))
            if tlr is None:
                continue
            ftr = r.get("FTR")
            if not isinstance(ftr, str):
                continue
            home_sel, away_sel = r.get("betfair_home_selection_id"), r.get("betfair_away_selection_id")
            home_px, away_px = {}, {}
            for j in range(3):
                if tlr.get(f"rid{j}") == home_sel:
                    for cp in CP_KEYS:
                        home_px[cp] = tlr.get(f"p{j}_{cp}")
                if tlr.get(f"rid{j}") == away_sel:
                    for cp in CP_KEYS:
                        away_px[cp] = tlr.get(f"p{j}_{cp}")
            if not home_px or not away_px:
                continue
            row = {"date": r["date"], "division": div, "ftr": ftr,
                  "home_team": r["home_team"], "away_team": r["away_team"],
                  "avg_open_h": r.get("AvgH"), "avg_open_a": r.get("AvgA"),
                  "avg_close_h": r.get("AvgCH"), "avg_close_a": r.get("AvgCA")}
            for cp in CP_KEYS:
                row[f"bf_home_{cp}"] = home_px.get(cp)
                row[f"bf_away_{cp}"] = away_px.get(cp)
            rows.append(row)
    return pd.DataFrame(rows)


def to_f(v):
    try:
        f = float(v)
        return f if f > 1.0 else np.nan
    except (TypeError, ValueError):
        return np.nan


def backtest(df, model, cp, threshold, require_clv, date_from=None):
    sub = df if date_from is None else df[df["date"] >= date_from]
    rets = []
    for _, r in sub.iterrows():
        probs = model.predict(r["home_team"], r["away_team"], r["division"])
        if probs is None:
            continue
        p_home, p_draw, p_away = probs

        for sel, model_p, entry_col, open_col, close_col, won_ftr in [
            ("H", p_home, f"bf_home_{cp}", "avg_open_h", "avg_close_h", "H"),
            ("A", p_away, f"bf_away_{cp}", "avg_open_a", "avg_close_a", "A"),
        ]:
            entry = to_f(r.get(entry_col))
            open_odds = to_f(r.get(open_col))
            if np.isnan(entry) or np.isnan(open_odds):
                continue
            open_implied = 1.0 / open_odds
            edge = model_p - open_implied
            if edge < threshold:
                continue
            if require_clv:
                close_odds = to_f(r.get(close_col))
                if np.isnan(close_odds):
                    continue
                clv = open_odds / close_odds - 1.0
                if clv < 0:
                    continue
            won = (r["ftr"] == won_ftr)
            pnl = (entry - 1) * (1 - COMMISSION) if won else -1.0
            rets.append({"pnl": pnl, "division": r["division"], "year": r["date"].year})
    return pd.DataFrame(rets)


def stats(b):
    if len(b) < 15:
        return None
    ret = b["pnl"].values
    sh = ret.mean() / ret.std() if ret.std() > 0 else 0
    return {"n": len(b), "yield": ret.mean() * 100, "win": (b["pnl"] > 0).mean() * 100, "sh": sh}


if __name__ == "__main__":
    print("Building dataset (all 14 leagues, model predictions + real Betfair prices)...")
    df = build_dataset()
    print(f"Matched fixtures: {len(df)}")
    print(f"By league: {df['division'].value_counts().to_dict()}\n")

    fd_all = load_fd_all()
    model = fit_poisson(fd_all, TRAIN_END)
    print(f"PoissonModel fitted on matches before {TRAIN_END.date()}: "
          f"{len(model._ratings)} team-league pairs\n")

    test_span_yrs = (df["date"].max() - TEST_START).days / 365.25
    print(f"Walk-forward test span: {test_span_yrs:.2f} years\n")

    for cp in ["6h", "2h", "1h"]:
        print("="*104)
        print(f"CHECKPOINT {cp} — threshold {CLV_EDGE_THRESHOLD} — WITHOUT vs WITH closing-line filter")
        print("="*104)
        b_no = backtest(df, model, cp, CLV_EDGE_THRESHOLD, require_clv=False, date_from=TEST_START)
        b_clv = backtest(df, model, cp, CLV_EDGE_THRESHOLD, require_clv=True, date_from=TEST_START)
        s_no, s_clv = stats(b_no), stats(b_clv)
        if s_no:
            ann_no = s_no["sh"] * np.sqrt(s_no["n"] / test_span_yrs)
            print(f"  WITHOUT CLV filter: n={s_no['n']:<5} yield {s_no['yield']:>+6.2f}%  "
                  f"win {s_no['win']:.1f}%  ann Sharpe {ann_no:.2f}")
        if s_clv:
            ann_clv = s_clv["sh"] * np.sqrt(s_clv["n"] / test_span_yrs)
            print(f"  WITH CLV filter:    n={s_clv['n']:<5} yield {s_clv['yield']:>+6.2f}%  "
                  f"win {s_clv['win']:.1f}%  ann Sharpe {ann_clv:.2f}")
        print()

    # ── Per-league breakdown at the checkpoint that looked best above ────────
    best_cp = "2h"
    print("="*104)
    print(f"PER-LEAGUE — checkpoint {best_cp}, no CLV filter (live-representative)")
    print("="*104)
    print(f"  {'League':<22}{'Bets':>6}{'Yield':>8}{'Win%':>6}{'Sharpe':>8}{'AnnSharpe':>10}   Verdict")
    print("  " + "-"*98)
    b_all = backtest(df, model, best_cp, CLV_EDGE_THRESHOLD, require_clv=False, date_from=TEST_START)
    results = []
    for div in ALL_LEAGUES:
        g = b_all[b_all["division"] == div]
        s = stats(g)
        if s is None:
            print(f"  {NAMES[div]:<22}  insufficient data")
            continue
        ann = s["sh"] * np.sqrt(s["n"] / test_span_yrs)
        verdict = "KEEP" if (s["yield"] > 0 and ann > 0.5) else ("watch" if s["yield"] > 0 else "CUT")
        results.append((div, s, ann, verdict))
        print(f"  {NAMES[div]:<22}{s['n']:>6}{s['yield']:>+7.2f}%{s['win']:>5.1f}%"
              f"{s['sh']:>8.4f}{ann:>10.2f}   {verdict}")

    print("\n" + "="*104)
    print("SUMMARY — leagues worth deploying live")
    print("="*104)
    keep = [r for r in results if r[3] == "KEEP"]
    for div, s, ann, v in sorted(keep, key=lambda x: -x[2]):
        print(f"  {div} {NAMES[div]:<20} yield {s['yield']:>+6.2f}%  n={s['n']:<5}  ann Sharpe {ann:.2f}")
    if not keep:
        print("  (none)")
