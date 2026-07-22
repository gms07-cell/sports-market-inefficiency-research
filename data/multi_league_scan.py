"""
Multi-League Signal Scan (proxy) — where does the Pinnacle-vs-bookie edge exist?
================================================================================
Fast first-pass map using football-data only (NO Betfair data needed):
  signal:  PS_out / B365_out > threshold   (Pinnacle longer than B365 = lay candidate)
  entry:   Avg{H,D,A}  (market-average bookie price as proxy for the lay price)
  sizing:  flat £10 (pure edge), de-vigged Pinnacle probs, 2% commission

This is a PROXY (same caveats as our early work) — its job is only to rank
leagues/sides by apparent edge so we know which are worth validating with real
Betfair data. Positive here ≠ tradeable; negative here ≈ don't bother.
"""

import glob
import os
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMISSION = 0.02
THRESHOLD  = 1.02

DIV_NAMES = {
    "E0": "England Prem", "E1": "England Champ", "E2": "England L1", "E3": "England L2",
    "SP1": "Spain LaLiga", "SP2": "Spain LaLiga2", "I1": "Italy SerieA", "I2": "Italy SerieB",
    "D1": "Germany Bund", "D2": "Germany Bund2", "F1": "France L1", "F2": "France L2",
    "N1": "Netherlands", "P1": "Portugal", "B1": "Belgium", "G1": "Greece",
    "SC0": "Scotland Prem", "SC1": "Scotland Ch",
    "T1": "Turkey SuperLig",
}
# Leagues where we HAVE Betfair BASIC data (country codes GB/ES/IT/TR)
HAVE_BETFAIR = {"E0", "E1", "E2", "E3", "SP1", "SP2", "I1", "I2", "T1"}


def to_f(v):
    try: return float(v)
    except: return np.nan


def load_div(div):
    frames = []
    for f in glob.glob(os.path.join(BASE, f"data/cache/*_{div}.csv")):
        try:
            df = pd.read_csv(f, low_memory=False)
            df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
            frames.append(df)
        except Exception:
            continue
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True).dropna(subset=["Date"])


def scan_side(df, outcome):
    """Flat-£10 lay of `outcome`. Returns (yield, n, sharpe, wins_frac)."""
    ps_map = {"H": ("PSH", "PSA", "PSD", "B365H", "AvgH"),
              "D": ("PSD", "PSH", "PSA", "B365D", "AvgD"),
              "A": ("PSA", "PSH", "PSD", "B365A", "AvgA")}
    ps_co, ps_o1, ps_o2, b365, avg = ps_map[outcome]
    # some seasons use 'Avg' others 'BbAv' — fall back
    if avg not in df.columns:
        alt = {"AvgH": "BbAvH", "AvgD": "BbAvD", "AvgA": "BbAvA"}[avg]
        avg = alt if alt in df.columns else None
    need = [ps_co, ps_o1, ps_o2, b365, "FTR"]
    if avg is None or any(c not in df.columns for c in need):
        return None

    rets = []
    for _, r in df.iterrows():
        ftr = r.get("FTR")
        psco = to_f(r.get(ps_co)); pso1 = to_f(r.get(ps_o1)); pso2 = to_f(r.get(ps_o2))
        ref  = to_f(r.get(b365));  entry = to_f(r.get(avg))
        if not isinstance(ftr, str): continue
        if any(np.isnan(x) for x in [psco, pso1, pso2, ref, entry]): continue
        if any(x <= 1.0 for x in [psco, pso1, pso2, ref, entry]): continue
        if psco / ref <= THRESHOLD: continue
        raw = 1/psco + 1/pso1 + 1/pso2
        p = (1/psco) / raw
        fkl = (1 - p) - (p * (entry - 1)) / (1 - COMMISSION)
        if fkl <= 0: continue
        won = (ftr != outcome)
        pnl = 10 * (1 - COMMISSION) if won else -10 * (entry - 1)
        rets.append(pnl / 10)
    if len(rets) < 30:
        return None
    a = np.array(rets)
    return a.mean(), len(a), (a.mean() / a.std() if a.std() > 0 else 0)


if __name__ == "__main__":
    print("MULTI-LEAGUE SIGNAL SCAN (proxy) — flat £10 lay | PS/B365 > 1.02 | Avg entry | 2% comm")
    print("Ranked by best single side per league. ★ = we have Betfair data to validate.")
    print("=" * 92)
    print(f"  {'League':<18} {'BF?':>4}  "
          f"{'LayHome':>18}  {'LayDraw':>18}  {'LayAway':>18}")
    print(f"  {'':<18} {'':>4}  "
          f"{'yield/n':>18}  {'yield/n':>18}  {'yield/n':>18}")
    print("  " + "-" * 88)

    rows = []
    for div in DIV_NAMES:
        df = load_div(div)
        if df.empty: continue
        cells = {}
        best = -99
        for o in ["H", "D", "A"]:
            res = scan_side(df, o)
            if res is None:
                cells[o] = ("·", 0, 0); continue
            y, n, sh = res
            cells[o] = (f"{y*100:+.1f}%", n, sh)
            best = max(best, y * 100 if n >= 50 else -99)
        star = "★" if div in HAVE_BETFAIR else " "
        def fmt(c):
            if c[1] == 0: return f"{'·':>18}"
            return f"{c[0]:>8} n={c[1]:<7}"
        print(f"  {DIV_NAMES[div]:<18} {star:>4}  "
              f"{fmt(cells['H']):>18}  {fmt(cells['D']):>18}  {fmt(cells['A']):>18}")
        rows.append((div, best, cells))

    # Ranked shortlist of promising (positive best side, ≥50 bets, have Betfair)
    print("\n" + "=" * 92)
    print("SHORTLIST — leagues with a positive side AND Betfair data to validate")
    print("=" * 92)
    shortlist = sorted([r for r in rows if r[1] > 3 and r[0] in HAVE_BETFAIR],
                       key=lambda r: -r[1])
    for div, best, cells in shortlist:
        sides = []
        for o, lbl in [("H","LayH"),("D","LayD"),("A","LayA")]:
            if cells[o][1] >= 50 and cells[o][0] != "·":
                sides.append(f"{lbl} {cells[o][0]} (n={cells[o][1]})")
        print(f"  {DIV_NAMES[div]:<18} best {best:+.1f}%  |  " + "  ".join(sides))
