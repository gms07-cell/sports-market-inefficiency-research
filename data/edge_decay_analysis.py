"""
Edge Decay Analysis — how the Pinnacle-vs-Betfair edge evolves from open to kickoff
===================================================================================
Uses data/basic_ltp_timeline.csv (timestamped LTP snapshots from BASIC files).

Answers:
  1. How stale is bf_open? (hours between first LTP and kickoff)
  2. Price path: how does the lay runner's price drift from T-48h to close?
  3. Edge decay: flat-stake yield if we enter at each checkpoint
     (signal = PSopen / ltp_at_checkpoint > 1.01 on the adjusted price,
      entry at that same price, 2% commission)
"""

import os
import glob
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMELINE_CSV = os.path.join(BASE, "data/basic_ltp_timeline.csv")
MATCHES_CSV  = os.path.join(BASE, "data/matching/football_to_betfair_matches.csv")

COMMISSION = 0.02
THRESHOLD  = 1.01
CP_KEYS = ["48h", "24h", "12h", "8h", "6h", "4h", "2h", "1h", "30m", "close"]

# league → (lay outcome FD letter, PS col of outcome, other PS cols)
LEAGUES = {
    "SP2": ("A", "PSA", "PSH", "PSD"),
    "T1":  ("A", "PSA", "PSH", "PSD"),
    "I2":  ("H", "PSH", "PSA", "PSD"),
    "E2":  ("D", "PSD", "PSH", "PSA"),
    "E3":  ("A", "PSA", "PSH", "PSD"),
}
SEL_COL = {"A": "betfair_away_selection_id", "H": "betfair_home_selection_id",
           "D": "betfair_draw_selection_id"}


def load_fd(league):
    frames = []
    for f in glob.glob(os.path.join(BASE, f"data/cache/*_{league}.csv")):
        df = pd.read_csv(f, low_memory=False)
        df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
        frames.append(df)
    fd = pd.concat(frames, ignore_index=True)
    return fd.dropna(subset=["Date"])


def runner_prices(tl_row, sel_id):
    """Extract this selection's price at every checkpoint from wide timeline row."""
    for j in range(3):
        if tl_row.get(f"rid{j}") == sel_id:
            return {k: tl_row.get(f"p{j}_{k}") for k in CP_KEYS}
    return None


if __name__ == "__main__":
    tl = pd.read_csv(TIMELINE_CSV, low_memory=False)
    tl["market_id"] = tl["market_id"].astype(str)
    tl_idx = tl.set_index("market_id").to_dict("index")

    mm = pd.read_csv(MATCHES_CSV, low_memory=False)
    mm["betfair_market_id"] = mm["betfair_market_id"].astype(str)
    mm["date"] = pd.to_datetime(mm["date"], errors="coerce")

    # ── 1) bf_open staleness ─────────────────────────────────────────────────
    print("="*100)
    print("1) HOW STALE IS bf_open?  (hours between first LTP in file and kickoff)")
    print("="*100)
    mm_tl = mm.merge(tl[["market_id", "first_ltp_hrs_before_ko"]],
                     left_on="betfair_market_id", right_on="market_id", how="inner")
    print(f"  {'League':<7} {'N':>6}  {'median':>8}  {'25%':>8}  {'75%':>8}  {'95%':>8}")
    for lg, g in mm_tl.groupby("division"):
        s = g["first_ltp_hrs_before_ko"].dropna()
        print(f"  {lg:<7} {len(s):>6}  {s.median():>7.1f}h  {s.quantile(.25):>7.1f}h  "
              f"{s.quantile(.75):>7.1f}h  {s.quantile(.95):>7.1f}h")

    # ── Build per-fixture dataset: PS odds + FTR + lay-runner price path ────
    rows = []
    for lg, (outcome, ps_co, ps_o1, ps_o2) in LEAGUES.items():
        fd = load_fd(lg)
        m_lg = mm[mm["division"] == lg]
        merged = m_lg.merge(
            fd, left_on=["date", "home_team", "away_team"],
            right_on=["Date", "HomeTeam", "AwayTeam"], how="inner")
        for _, r in merged.iterrows():
            tlr = tl_idx.get(r["betfair_market_id"])
            if tlr is None: continue
            sel = r[SEL_COL[outcome]]
            prices = runner_prices(tlr, sel)
            if prices is None: continue
            try:
                psco = float(r[ps_co]); pso1 = float(r[ps_o1]); pso2 = float(r[ps_o2])
            except (ValueError, TypeError):
                continue
            if not (psco > 1 and pso1 > 1 and pso2 > 1): continue
            ftr = r.get("FTR")
            if not isinstance(ftr, str): continue
            row = {"league": lg, "outcome": outcome, "ftr": ftr,
                   "psco": psco, "pso1": pso1, "pso2": pso2,
                   "date": r["date"]}
            for k in CP_KEYS:
                row[f"ltp_{k}"] = prices.get(k)
            rows.append(row)
    px = pd.DataFrame(rows)
    print(f"\n  Fixture-level dataset: {len(px)} rows")

    # ── 2) Price path relative to close ──────────────────────────────────────
    print(f"\n{'='*100}")
    print("2) PRICE PATH — median (ltp at checkpoint / ltp at close) for the LAY runner")
    print("   >1.00 = price drifts DOWN into kickoff (we lay high early = good)")
    print("   <1.00 = price drifts UP into kickoff (early lay was cheap = bad for early entry)")
    print("="*100)
    hdr = "  ".join(f"{k:>7}" for k in CP_KEYS)
    print(f"  {'League':<7} {hdr}")
    for lg, g in px.groupby("league"):
        cells = []
        for k in CP_KEYS:
            r = (g[f"ltp_{k}"] / g["ltp_close"]).dropna()
            cells.append(f"{r.median():>7.3f}" if len(r) > 20 else f"{'·':>7}")
        print(f"  {lg:<7} " + "  ".join(cells))

    # Availability of a price at each checkpoint
    print(f"\n  % of fixtures with a traded price by checkpoint:")
    print(f"  {'League':<7} {hdr}")
    for lg, g in px.groupby("league"):
        cells = [f"{g[f'ltp_{k}'].notna().mean()*100:>6.0f}%" for k in CP_KEYS]
        print(f"  {lg:<7} " + "  ".join(cells))

    # ── 3) Edge decay: flat-stake yield entering at each checkpoint ─────────
    print(f"\n{'='*100}")
    print("3) EDGE DECAY — flat £10 stakes | signal PSopen/ltp_cp > 1.01 | entry at ltp_cp | 2% comm")
    print("   Signal AND entry both use the price at that checkpoint")
    print("="*100)
    print(f"  {'League':<7} {hdr}")

    def run_cp(g, k):
        col = f"ltp_{k}"
        sub = g.dropna(subset=[col])
        pnl = stk = 0.0; n = 0; wins = 0
        for _, r in sub.iterrows():
            L = r[col]
            if L <= 1.0: continue
            if r["psco"] / L <= THRESHOLD: continue
            raw = 1/r["psco"] + 1/r["pso1"] + 1/r["pso2"]
            p = (1/r["psco"]) / raw
            fkl = (1-p) - (p*(L-1))/(1-COMMISSION)
            if fkl <= 0: continue
            won = (r["ftr"] != r["outcome"])
            pnl += 10*(1-COMMISSION) if won else -10*(L-1)
            stk += 10; n += 1; wins += won
        return (pnl/stk if stk > 0 else None), n

    for lg, g in px.groupby("league"):
        cells = []
        for k in CP_KEYS:
            y, n = run_cp(g, k)
            cells.append(f"{y*100:>+6.1f}%" if y is not None and n >= 30 else f"{'·':>7}")
        print(f"  {lg:<7} " + "  ".join(cells))

    print(f"\n  Bet counts:")
    print(f"  {'League':<7} {hdr}")
    for lg, g in px.groupby("league"):
        cells = []
        for k in CP_KEYS:
            _, n = run_cp(g, k)
            cells.append(f"{n:>7}")
        print(f"  {lg:<7} " + "  ".join(cells))

    # Combined
    print(f"\n  COMBINED (all 5 league/sides):")
    print(f"  {'':<7} {hdr}")
    cells = []; counts = []
    for k in CP_KEYS:
        y, n = run_cp(px, k)
        cells.append(f"{y*100:>+6.1f}%" if y is not None else f"{'·':>7}")
        counts.append(f"{n:>7}")
    print(f"  {'yield':<7} " + "  ".join(cells))
    print(f"  {'bets':<7} " + "  ".join(counts))
