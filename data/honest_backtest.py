"""
HONEST BACKTEST — timestamped entry prices, no lookahead
========================================================
Entry and signal use the actual last-traded price at T-24h / T-12h / T-8h
before kickoff (from basic_ltp_timeline.csv, real timestamps).

From T-12h onward the Betfair price is strictly fresher than football-data's
Pinnacle snapshot (collected ~1-2 days pre-match), so no lookahead is possible.
T-24h is borderline (flagged in output). T-8h is fully safe but lower-edge.

Signal:  PSopen / (ltp_cp + spread) > 1.01   — signal and entry at same price
Sizing:  ¹⁄₃ Kelly, settlement-aware (sized off previous day's settled bank)
Costs:   2% commission | spreads of +0/+1/+2 ticks | stake caps
"""

import os
import sys
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "data"))

from spread_analysis import add_ticks
from stress_test import settle, stats, fmt_bank, row_str, HDR
from edge_decay_analysis import load_fd, runner_prices, LEAGUES, SEL_COL, CP_KEYS

COMMISSION = 0.02
THRESHOLD  = 1.01
YEARS      = list(range(2019, 2027))


def build_px():
    """Fixture-level dataset: PS odds, FTR, lay-runner price at each checkpoint."""
    tl = pd.read_csv(os.path.join(BASE, "data/basic_ltp_timeline.csv"), low_memory=False)
    tl["market_id"] = tl["market_id"].astype(str)
    tl_idx = tl.set_index("market_id").to_dict("index")

    mm = pd.read_csv(os.path.join(BASE, "data/matching/football_to_betfair_matches.csv"),
                     low_memory=False)
    mm["betfair_market_id"] = mm["betfair_market_id"].astype(str)
    mm["date"] = pd.to_datetime(mm["date"], errors="coerce")

    rows = []
    for lg, (outcome, ps_co, ps_o1, ps_o2) in LEAGUES.items():
        fd = load_fd(lg)
        m_lg = mm[mm["division"] == lg]
        merged = m_lg.merge(fd, left_on=["date", "home_team", "away_team"],
                            right_on=["Date", "HomeTeam", "AwayTeam"], how="inner")
        for _, r in merged.iterrows():
            tlr = tl_idx.get(r["betfair_market_id"])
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
            row = {"league": lg, "outcome": outcome, "ftr": ftr, "date": r["date"],
                   "psco": psco, "pso1": pso1, "pso2": pso2}
            for k in CP_KEYS:
                row[f"ltp_{k}"] = prices.get(k)
            rows.append(row)
    return pd.DataFrame(rows)


def collect(px, cp, n_ticks):
    """Qualifying bet events at a checkpoint with spread applied."""
    col = f"ltp_{cp}"
    events = []
    for _, r in px.dropna(subset=[col]).iterrows():
        raw = r[col]
        if raw <= 1.0: continue
        L = add_ticks(raw, n_ticks) if n_ticks else raw
        if r["psco"] / L <= THRESHOLD: continue
        ov = 1/r["psco"] + 1/r["pso1"] + 1/r["pso2"]
        p  = (1/r["psco"]) / ov
        fkl = (1-p) - (p*(L-1)) / (1-COMMISSION)
        if fkl <= 0: continue
        events.append({"date": r["date"], "fkl": fkl, "L": L,
                       "won": (r["ftr"] != r["outcome"]),
                       "league": r["league"]})
    return events


if __name__ == "__main__":
    px = build_px()
    print(f"Fixture dataset: {len(px)} rows, "
          f"{px['date'].min().date()} → {px['date'].max().date()}")

    print(f"\nHONEST BACKTEST — signal & entry at timestamped LTP | ¹⁄₃ Kelly settlement-aware | 2% comm")
    print(f"T-24h borderline lookahead-safe; T-12h and T-8h fully safe")

    # ── A) Main grid: checkpoint × spread × sizing ───────────────────────────
    for cp, cp_note in [("24h", "borderline — Pinnacle snapshot may post-date price"),
                        ("12h", "lookahead-free"),
                        ("8h",  "lookahead-free")]:
        print(f"\n\n{'='*112}")
        print(f"ENTRY AT T-{cp}  ({cp_note})")
        print("="*112); print(HDR); print("  " + "-"*108)
        for n_ticks in [0, 1, 2]:
            evs = collect(px, cp, n_ticks)
            tick_lbl = "raw LTP" if n_ticks == 0 else f"+{n_ticks} tick{'s' if n_ticks>1 else ''}"
            for cap_kw, cap_lbl in [({"stake_cap": None}, "uncapped"),
                                    ({"stake_cap": 200},  "£200 cap"),
                                    ({"flat_stake": 10},  "flat £10")]:
                s = stats(settle(evs, commission=COMMISSION, **cap_kw))
                print(row_str(f"{tick_lbl:<9} {cap_lbl}", s))
            print("  " + "·"*108)

    # ── B) Per-league at T-12h +2 ticks, flat £10 ────────────────────────────
    print(f"\n\n{'='*112}")
    print("PER-LEAGUE — T-12h | +2 ticks | flat £10 (pure edge)")
    print("="*112); print(HDR); print("  " + "-"*108)
    evs12 = collect(px, "12h", 2)
    for lg in LEAGUES:
        evs_lg = [e for e in evs12 if e["league"] == lg]
        s = stats(settle(evs_lg, commission=COMMISSION, flat_stake=10))
        print(row_str(f"{lg}", s))
    s = stats(settle(evs12, commission=COMMISSION, flat_stake=10))
    print("  " + "-"*108)
    print(row_str("COMBINED", s))

    # ── C) Year-by-year, T-12h +2 ticks, £200 cap ────────────────────────────
    print(f"\n\n{'='*112}")
    print("YEAR-BY-YEAR — T-12h | +2 ticks | £200 cap | ¹⁄₃ Kelly settlement-aware")
    print("="*112)
    b = settle(evs12, commission=COMMISSION, stake_cap=200)
    b["y"] = b["date"].dt.year
    print(f"  {'Year':<6}  {'Bets':>5}  {'Yield':>7}  {'Profit £':>10}  {'EOY Bank':>12}")
    print("  " + "-"*50)
    for y, g in b.groupby("y"):
        print(f"  {y:<6}  {len(g):>5}  {g['pnl'].sum()/g['stake'].sum()*100:>+6.1f}%  "
              f"£{g['pnl'].sum():>9,.0f}  {fmt_bank(g['bank'].iloc[-1]):>12}")
