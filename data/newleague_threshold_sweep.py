"""
Threshold sweep on high-liquidity leagues — T-24h & T-12h, real timestamped Betfair.
====================================================================================
In high-liquidity leagues we are NOT book-constrained, so a lower threshold (more
signals) may convert liquidity into deployable volume even at thinner per-bet edge.

For each league × lay side, sweep threshold ∈ {1.03,1.02,1.015,1.01} at T-24h and
T-12h. Flat £10, 2% commission, raw LTP (no synthetic spread — live we take the book).

Reuses build/flat_yield from newleague_honest_scan (single source of truth).
"""

import os
import sys
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "data"))
import newleague_honest_scan as nl   # noqa: E402

THRESHOLDS = [1.03, 1.02, 1.015, 1.01]
CPS = ["24h", "12h"]
SIDES = [("H", "LayHome"), ("D", "LayDraw"), ("A", "LayAway")]


def flat_yield_thr(df, cp, threshold):
    """Flat £10 lay at checkpoint cp (raw LTP) with a given threshold."""
    col = f"ltp_{cp}"
    if col not in df.columns:
        return None
    sub = df.dropna(subset=[col])
    rets = []
    for _, r in sub.iterrows():
        L = r[col]
        if L <= 1.0:
            continue
        if r["psco"] / L <= threshold:
            continue
        ov = 1/r["psco"] + 1/r["pso1"] + 1/r["pso2"]
        p = (1/r["psco"]) / ov
        fkl = (1 - p) - (p * (L - 1)) / (1 - nl.COMMISSION)
        if fkl <= 0:
            continue
        won = (r["ftr"] != r["outcome"])
        rets.append((10 * (1 - nl.COMMISSION) if won else -10 * (L - 1)) / 10)
    if len(rets) < 20:
        return None
    a = np.array(rets)
    return a.mean(), len(a), (a.mean() / a.std() if a.std() > 0 else 0)


if __name__ == "__main__":
    matches = pd.read_csv(os.path.join(BASE, "data/matching/football_to_betfair_matches.csv"),
                          low_memory=False)
    matches["betfair_market_id"] = matches["betfair_market_id"].astype(str)
    matches["date"] = pd.to_datetime(matches["date"], errors="coerce")

    tl = pd.read_csv(os.path.join(BASE, "data/basic_ltp_timeline.csv"), low_memory=False)
    tl["market_id"] = tl["market_id"].astype(str)
    tl_idx = tl.set_index("market_id").to_dict("index")

    print("THRESHOLD SWEEP — high-liquidity leagues | real timestamped Betfair | flat £10 | 2% comm")
    print("Each cell: yield / n  (raw LTP; live we take the book so no synthetic spread)")
    print("T-12h is lookahead-free; T-24h borderline (Pinnacle snapshot ~contemporaneous)")
    print("=" * 108)

    for div in nl.NEW_LEAGUES:
        print(f"\n── {div} {nl.NAMES[div]} ──")
        # header
        cols = "".join(f"{f'thr {t}':>13}" for t in THRESHOLDS)
        print(f"  {'Side':<9} {'CP':<5}{cols}")
        print("  " + "-" * 98)
        for outcome, side_lbl in SIDES:
            df = nl.build(div, outcome, matches, tl_idx)
            if df.empty:
                continue
            for cp in CPS:
                cells = []
                for thr in THRESHOLDS:
                    res = flat_yield_thr(df, cp, thr)
                    if res is None:
                        cells.append(f"{'·':>13}")
                    else:
                        y, n, sh = res
                        cells.append(f"{y*100:>+5.1f}%/{n:<4}")
                print(f"  {side_lbl:<9} {cp:<5}" + "".join(cells))
            print()
