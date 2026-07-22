"""
Honest scan of the high-liquidity leagues (E0/E1/I1/SP1) on REAL timestamped Betfair.
====================================================================================
Same honest, lookahead-free method as honest_backtest.py, but:
  - covers the four top flights we just matched
  - tests ALL THREE lay sides (H/D/A) per league — we do NOT assume the proxy's
    best side survives once real exchange prices replace the AvgA bookie proxy
  - entry/signal at T-24h / T-12h / T-8h, raw LTP and +2 ticks, flat £10, 2% comm

Requires (run first):
  1. data/matching/fixture_matcher.py   (9-league matching — adds E0/E1/I1/SP1)
  2. data/basic_time_parse.py           (re-parse timestamped LTPs for new markets)
"""

import os
import sys
import glob
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "data"))
from spread_analysis import add_ticks  # noqa: E402

COMMISSION = 0.02
THRESHOLD  = 1.03
CP_KEYS    = ["24h", "12h", "8h"]
NEW_LEAGUES = ["E0", "E1", "I1", "SP1"]
NAMES = {"E0": "Premier League", "E1": "Championship",
         "I1": "Serie A", "SP1": "La Liga"}

SEL_COL = {"A": "betfair_away_selection_id", "H": "betfair_home_selection_id",
           "D": "betfair_draw_selection_id"}
PS = {"H": ("PSH", "PSA", "PSD"), "D": ("PSD", "PSH", "PSA"), "A": ("PSA", "PSH", "PSD")}


def to_f(v):
    try: return float(v)
    except: return np.nan


def load_fd(div):
    frames = []
    for f in glob.glob(os.path.join(BASE, f"data/cache/*_{div}.csv")):
        df = pd.read_csv(f, low_memory=False)
        df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
        frames.append(df)
    return pd.concat(frames, ignore_index=True).dropna(subset=["Date"]) if frames else pd.DataFrame()


def runner_prices(tl_row, sel_id):
    for j in range(3):
        if tl_row.get(f"rid{j}") == sel_id:
            return {k: tl_row.get(f"p{j}_{k}") for k in CP_KEYS}
    return None


def build(div, outcome, matches, tl_idx):
    ps_co, ps_o1, ps_o2 = PS[outcome]
    fd = load_fd(div)
    m = matches[matches["division"] == div]
    merged = m.merge(fd, left_on=["date", "home_team", "away_team"],
                     right_on=["Date", "HomeTeam", "AwayTeam"], how="inner")
    rows = []
    for _, r in merged.iterrows():
        tlr = tl_idx.get(str(r["betfair_market_id"]))
        if tlr is None: continue
        prices = runner_prices(tlr, r[SEL_COL[outcome]])
        if prices is None: continue
        try:
            psco = float(r[ps_co]); pso1 = float(r[ps_o1]); pso2 = float(r[ps_o2])
        except (ValueError, TypeError):
            continue
        if not (psco > 1 and pso1 > 1 and pso2 > 1): continue
        ftr = r.get("FTR")
        if not isinstance(ftr, str): continue
        row = {"ftr": ftr, "outcome": outcome, "psco": psco, "pso1": pso1, "pso2": pso2}
        for k in CP_KEYS:
            row[f"ltp_{k}"] = prices.get(k)
        rows.append(row)
    return pd.DataFrame(rows)


def flat_yield(df, cp, n_ticks):
    col = f"ltp_{cp}"
    if col not in df.columns: return None
    sub = df.dropna(subset=[col])
    rets = []
    for _, r in sub.iterrows():
        raw = r[col]
        if raw <= 1.0: continue
        L = add_ticks(raw, n_ticks) if n_ticks else raw
        if r["psco"] / L <= THRESHOLD: continue
        ov = 1/r["psco"] + 1/r["pso1"] + 1/r["pso2"]
        p = (1/r["psco"]) / ov
        fkl = (1-p) - (p*(L-1))/(1-COMMISSION)
        if fkl <= 0: continue
        won = (r["ftr"] != r["outcome"])
        rets.append((10*(1-COMMISSION) if won else -10*(L-1)) / 10)
    if len(rets) < 30: return None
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

    # coverage report
    print("MATCH COVERAGE (new leagues):")
    for div in NEW_LEAGUES:
        fd = load_fd(div)
        m = matches[matches["division"] == div]
        cov = len(m) / len(fd) * 100 if len(fd) else 0
        print(f"  {div:<4} {NAMES[div]:<16} matched {len(m):>4} / {len(fd):>4} FD fixtures ({cov:.0f}%)")

    print(f"\nHONEST SCAN — real timestamped Betfair | flat £10 | threshold {THRESHOLD} | 2% comm")
    print("Testing all 3 lay sides; +0t = raw LTP, +2t = +2 ticks (realistic)")
    print("=" * 100)
    hdr = "".join(f"{f'{cp} +0t':>11}{f'{cp} +2t':>11}" for cp in CP_KEYS)
    print(f"  {'League':<16} {'Side':<5} {hdr}")
    print("  " + "-" * 96)

    for div in NEW_LEAGUES:
        for outcome in ["H", "D", "A"]:
            df = build(div, outcome, matches, tl_idx)
            if df.empty:
                continue
            cells = []
            for cp in CP_KEYS:
                for nt in [0, 2]:
                    res = flat_yield(df, cp, nt)
                    if res is None:
                        cells.append(f"{'·':>11}")
                    else:
                        y, n, sh = res
                        cells.append(f"{y*100:>+6.1f}%/{n:<3}")
            side_lbl = {"H": "LayH", "D": "LayD", "A": "LayA"}[outcome]
            print(f"  {NAMES[div]:<16} {side_lbl:<5} " + "".join(cells))
        print()
