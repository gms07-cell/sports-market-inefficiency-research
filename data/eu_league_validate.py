"""
EU football expansion — validate N1/P1/D1/F1/B1 on real timestamped Betfair.
============================================================================
Runs AFTER: (1) fixture_matcher.py (9+5 leagues), (2) basic_time_parse.py.
Same honest, lookahead-free method as the 5 validated leagues:

  A) per league × per lay side (H/D/A) × checkpoint (T-24h/12h) — where is the edge?
  B) threshold sweep (1.03/1.02/1.015/1.01) at T-12h — does it hold as we loosen?
  C) walk-forward — pick side on 2019-2022, test blind on 2023-2025 (the decider)

Football markets open early (T-24h+), so T-12h is the lookahead-free checkpoint.
Flat £10, 2% commission, raw LTP.
"""

import os
import glob
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMISSION = 0.02
CP_KEYS = ["24h", "12h"]
EU_LEAGUES = ["N1", "P1", "D1", "F1", "B1"]
NAMES = {"N1": "Eredivisie", "P1": "Primeira Liga", "D1": "Bundesliga",
         "F1": "Ligue 1", "B1": "Jupiler Pro"}
SEL_COL = {"A": "betfair_away_selection_id", "H": "betfair_home_selection_id",
           "D": "betfair_draw_selection_id"}
PS = {"H": ("PSH", "PSA", "PSD"), "D": ("PSD", "PSH", "PSA"), "A": ("PSA", "PSH", "PSD")}
SIDES = [("H", "LayHome"), ("D", "LayDraw"), ("A", "LayAway")]
CUTOFF = pd.Timestamp("2023-01-01")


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
    if fd.empty: return pd.DataFrame()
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
        row = {"date": r["date"], "ftr": ftr, "outcome": outcome,
               "psco": psco, "pso1": pso1, "pso2": pso2}
        for k in CP_KEYS:
            row[f"ltp_{k}"] = prices.get(k)
        rows.append(row)
    return pd.DataFrame(rows)


def flat_yield(df, cp, threshold):
    col = f"ltp_{cp}"
    if col not in df.columns: return None
    sub = df.dropna(subset=[col])
    rets = []
    for _, r in sub.iterrows():
        L = r[col]
        if L <= 1.0 or r["psco"] / L <= threshold: continue
        ov = 1/r["psco"] + 1/r["pso1"] + 1/r["pso2"]
        p = (1/r["psco"]) / ov
        if (1-p) - (p*(L-1))/(1-COMMISSION) <= 0: continue
        rets.append((10*(1-COMMISSION) if (r["ftr"] != r["outcome"]) else -10*(L-1)) / 10)
    if len(rets) < 20: return None
    a = np.array(rets)
    return a.mean(), len(a), (a.mean()/a.std() if a.std() > 0 else 0)


if __name__ == "__main__":
    mpath = os.path.join(BASE, "data/matching/football_to_betfair_matches.csv")
    matches = pd.read_csv(mpath, low_memory=False)
    matches["betfair_market_id"] = matches["betfair_market_id"].astype(str)
    matches["date"] = pd.to_datetime(matches["date"], errors="coerce")
    tl = pd.read_csv(os.path.join(BASE, "data/basic_ltp_timeline.csv"), low_memory=False)
    tl["market_id"] = tl["market_id"].astype(str)
    tl_idx = tl.set_index("market_id").to_dict("index")

    print("EU FOOTBALL VALIDATION — real timestamped Betfair | flat £10 | 2% comm")
    print("=" * 96)
    print("\nMATCH COVERAGE:")
    for div in EU_LEAGUES:
        fd = load_fd(div); m = matches[matches["division"] == div]
        n = len(m); tot = len(fd[fd["Date"] >= pd.Timestamp("2019-08-01")]) if not fd.empty else 0
        print(f"  {div} {NAMES[div]:<15} matched {n:>4} markets  (FD fixtures since 2019: {tot})")

    if all(len(matches[matches["division"] == d]) == 0 for d in EU_LEAGUES):
        print("\n⚠ No EU-league matches yet — download Betfair data, run parser + matcher first.")
        raise SystemExit

    # cache datasets
    data = {(div, o): build(div, o, matches, tl_idx) for div in EU_LEAGUES for o in ["H","D","A"]}

    # A) per side × checkpoint, threshold 1.02
    print("\nA) EDGE BY SIDE × CHECKPOINT (threshold 1.02):")
    print(f"  {'League':<15} {'Side':<8} {'T-24h':>16} {'T-12h':>16}")
    for div in EU_LEAGUES:
        for o, lbl in SIDES:
            df = data[(div, o)]
            if df.empty: continue
            cells = []
            for cp in CP_KEYS:
                res = flat_yield(df, cp, 1.02)
                cells.append(f"{'·':>16}" if res is None else f"{res[0]*100:>+6.1f}%/{res[1]:<4}S{res[2]:.2f}")
            print(f"  {NAMES[div]:<15} {lbl:<8} {cells[0]:>16} {cells[1]:>16}")
        print()

    # B) threshold sweep at T-12h (best side per league picked by n-weighted signal)
    print("B) THRESHOLD SWEEP at T-12h:")
    print(f"  {'League':<15} {'Side':<8}" + "".join(f"{f'thr {t}':>13}" for t in [1.03,1.02,1.015,1.01]))
    for div in EU_LEAGUES:
        for o, lbl in SIDES:
            df = data[(div, o)]
            if df.empty: continue
            cells = []
            for thr in [1.03, 1.02, 1.015, 1.01]:
                res = flat_yield(df, "12h", thr)
                cells.append(f"{'·':>13}" if res is None else f"{res[0]*100:>+5.1f}%/{res[1]:<4}")
            print(f"  {NAMES[div]:<15} {lbl:<8}" + "".join(cells))
        print()

    # C) walk-forward: pick side on <2023 by Sharpe, test blind >=2023 (T-12h, thr 1.01)
    print("C) WALK-FORWARD (pick side on 2019-2022 by Sharpe, test blind 2023-2025 | T-12h thr 1.01):")
    print(f"  {'League':<15} {'Chosen':<9} {'IS yield':>9} {'OOS yield':>10} {'OOS n':>6} {'OOS Sharpe':>11}")
    for div in EU_LEAGUES:
        best, best_sh = None, -99
        for o in ["H","D","A"]:
            df = data[(div, o)]
            if df.empty: continue
            r = flat_yield(df[df["date"] < CUTOFF], "12h", 1.01)
            if r and r[2] > best_sh:
                best_sh, best = r[2], o
        if best is None:
            print(f"  {NAMES[div]:<15} (insufficient)"); continue
        df = data[(div, best)]
        ris = flat_yield(df[df["date"] < CUTOFF], "12h", 1.01)
        roos = flat_yield(df[df["date"] >= CUTOFF], "12h", 1.01)
        lbl = dict(SIDES)[best]
        if roos:
            print(f"  {NAMES[div]:<15} {lbl:<9} {ris[0]*100:>+8.1f}% {roos[0]*100:>+9.1f}% "
                  f"{roos[1]:>6} {roos[2]:>11.3f}")
        else:
            print(f"  {NAMES[div]:<15} {lbl:<9} {ris[0]*100:>+8.1f}%   OOS insufficient")
