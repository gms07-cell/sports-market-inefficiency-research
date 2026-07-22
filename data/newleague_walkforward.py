"""
Walk-forward validation — high-liquidity leagues (E1/I1/SP1).
=============================================================
The side selection (Champ=LayHome, SerieA=LayDraw, LaLiga=LayAway) was made
on the full history — in-sample. This tests whether it holds out-of-sample:

  1. IN-SAMPLE  (2019-01 .. 2022-12): for each league, pick the lay side with the
     best flat-£10 Sharpe at T-12h, threshold 1.01 (loose = most bets).
  2. OUT-OF-SAMPLE (2023-01 .. 2025-12): evaluate that chosen side, untouched.

T-12h only (lookahead-free). Flat £10, 2% commission, raw LTP. Premier League
excluded (dead in every prior test).
"""

import os
import sys
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "data"))
import newleague_honest_scan as nl   # noqa: E402

CP = "12h"
THRESHOLD = 1.01
CUTOFF = pd.Timestamp("2023-01-01")
WF_LEAGUES = ["E1", "I1", "SP1"]
SIDES = ["H", "D", "A"]
SIDE_LBL = {"H": "LayHome", "D": "LayDraw", "A": "LayAway"}


def build_with_date(div, outcome, matches, tl_idx):
    """Like nl.build but keeps the fixture date for train/test split."""
    ps_co, ps_o1, ps_o2 = nl.PS[outcome]
    fd = nl.load_fd(div)
    m = matches[matches["division"] == div]
    merged = m.merge(fd, left_on=["date", "home_team", "away_team"],
                     right_on=["Date", "HomeTeam", "AwayTeam"], how="inner")
    rows = []
    for _, r in merged.iterrows():
        tlr = tl_idx.get(str(r["betfair_market_id"]))
        if tlr is None: continue
        prices = nl.runner_prices(tlr, r[nl.SEL_COL[outcome]])
        if prices is None: continue
        try:
            psco = float(r[ps_co]); pso1 = float(r[ps_o1]); pso2 = float(r[ps_o2])
        except (ValueError, TypeError):
            continue
        if not (psco > 1 and pso1 > 1 and pso2 > 1): continue
        ftr = r.get("FTR")
        if not isinstance(ftr, str): continue
        rows.append({"date": r["date"], "ftr": ftr, "outcome": outcome,
                     "psco": psco, "pso1": pso1, "pso2": pso2,
                     "ltp": prices.get(CP)})
    return pd.DataFrame(rows)


def evaluate(df):
    """Flat £10 at T-12h, threshold 1.01. Returns (yield, n, sharpe)."""
    sub = df.dropna(subset=["ltp"])
    rets = []
    for _, r in sub.iterrows():
        L = r["ltp"]
        if L <= 1.0 or r["psco"] / L <= THRESHOLD: continue
        ov = 1/r["psco"] + 1/r["pso1"] + 1/r["pso2"]
        p = (1/r["psco"]) / ov
        if (1-p) - (p*(L-1))/(1-nl.COMMISSION) <= 0: continue
        won = (r["ftr"] != r["outcome"])
        rets.append((10*(1-nl.COMMISSION) if won else -10*(L-1)) / 10)
    if len(rets) < 10:
        return None
    a = np.array(rets)
    return a.mean(), len(a), (a.mean()/a.std() if a.std() > 0 else 0)


if __name__ == "__main__":
    matches = pd.read_csv(os.path.join(BASE, "data/matching/football_to_betfair_matches.csv"),
                          low_memory=False)
    matches["betfair_market_id"] = matches["betfair_market_id"].astype(str)
    matches["date"] = pd.to_datetime(matches["date"], errors="coerce")
    tl = pd.read_csv(os.path.join(BASE, "data/basic_ltp_timeline.csv"), low_memory=False)
    tl["market_id"] = tl["market_id"].astype(str)
    tl_idx = tl.set_index("market_id").to_dict("index")

    print("WALK-FORWARD — high-liquidity leagues | T-12h | thr 1.01 | flat £10 | 2% comm")
    print("Select side on 2019-2022 (by Sharpe), evaluate blind on 2023-2025")
    print("=" * 96)

    # cache datasets per (league, side)
    data = {(div, o): build_with_date(div, o, matches, tl_idx)
            for div in WF_LEAGUES for o in SIDES}

    print(f"\nIN-SAMPLE selection (2019-2022):")
    print(f"  {'League':<14} " + "".join(f"{SIDE_LBL[o]:>18}" for o in SIDES) + "   -> chosen")
    chosen = {}
    for div in WF_LEAGUES:
        cells, sharpes = [], {}
        for o in SIDES:
            df_is = data[(div, o)]
            df_is = df_is[df_is["date"] < CUTOFF]
            res = evaluate(df_is)
            if res is None:
                cells.append(f"{'—':>18}"); sharpes[o] = -99
            else:
                y, n, sh = res
                cells.append(f"{y*100:>+6.1f}%/{n:<3}S{sh:>4.2f}")
                sharpes[o] = sh
        chosen[div] = max(sharpes, key=sharpes.get)
        print(f"  {nl.NAMES[div]:<14} " + "".join(cells) + f"   -> {SIDE_LBL[chosen[div]]}")

    print(f"\nOUT-OF-SAMPLE evaluation (2023-2025, blind):")
    print(f"  {'League':<14} {'Chosen side':<10} {'Yield':>8} {'Bets':>6} {'Sharpe':>7}")
    print("  " + "-" * 52)
    oos_all = []
    for div in WF_LEAGUES:
        o = chosen[div]
        df_oos = data[(div, o)]
        df_oos = df_oos[df_oos["date"] >= CUTOFF]
        res = evaluate(df_oos)
        oos_all.append((div, o, df_oos))
        if res is None:
            print(f"  {nl.NAMES[div]:<14} {SIDE_LBL[o]:<10} {'insufficient':>8}")
        else:
            y, n, sh = res
            print(f"  {nl.NAMES[div]:<14} {SIDE_LBL[o]:<10} {y*100:>+7.1f}% {n:>6} {sh:>7.2f}")

    # combined OOS
    combined = pd.concat([d for _, _, d in oos_all], ignore_index=True)
    res = evaluate(combined)
    if res:
        y, n, sh = res
        print("  " + "-" * 52)
        print(f"  {'COMBINED':<14} {'':<10} {y*100:>+7.1f}% {n:>6} {sh:>7.2f}")
