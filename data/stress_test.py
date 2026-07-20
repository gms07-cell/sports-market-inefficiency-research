"""
Phase-1 Stress Test — Deployable-Economics Version
==================================================
Differences vs baseline spread_analysis.py:

  1. SETTLEMENT-AWARE SIZING — bets are sized off the bank as of the end of the
     PREVIOUS day. Same-day/weekend bets can no longer compound off unsettled P&L.
  2. COMMISSION SWEEP — 2% (discount) vs 5% (UK base rate).
  3. STAKE CAPS — uncapped / £500 / £200 / £100 per bet (liquidity proxy).
  4. FLAT STAKING — £10 level stakes: pure edge measurement, no compounding.
  5. THRESHOLD SENSITIVITY — 1.005 / 1.01 / 1.015 / 1.02 / 1.03.
  6. WALK-FORWARD — per-league signal (B365/BFOpen/BOTH) selected using ONLY
     2019–2022 bets, then evaluated untouched on 2023–2025.

Base execution assumption throughout: BF Open +2 ticks (spread applied to both
signal and entry — same moment), which was the realistic mid-case in the
baseline spread analysis.
"""

import os
import sys
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spread_analysis import (add_ticks, load, to_f, combos, best_signal)

MIN_STAKE  = 2.0
START_BANK = 2_000.0
KELLY_FRAC = 1 / 3
YEARS      = list(range(2019, 2026))
CUTOFF     = pd.Timestamp("2023-01-01")   # walk-forward boundary

BASE_ADJ = lambda p: add_ticks(p, 2)      # base execution: +2 ticks


# ── Bet collection (parametrised commission + threshold) ─────────────────────
def collect(df, outcome, ps_col, ps_o1, ps_o2, sig_col, entry_col,
            extra_sig_col=None, adj_sig=True, adj_extra=True,
            price_adj=BASE_ADJ, threshold=1.01, commission=0.02):
    events = []
    for _, row in df.iterrows():
        ftr  = row.get("FTR")
        psco = to_f(row.get(ps_col))
        pso1 = to_f(row.get(ps_o1))
        pso2 = to_f(row.get(ps_o2))
        if not isinstance(ftr, str): continue
        if any(np.isnan(x) for x in [psco, pso1, pso2]): continue
        if any(x <= 1.0  for x in [psco, pso1, pso2]): continue

        raw_entry = to_f(row.get(entry_col))
        if np.isnan(raw_entry) or raw_entry <= 1.0: continue
        entry = price_adj(raw_entry) if price_adj else raw_entry

        raw_sig = to_f(row.get(sig_col))
        if np.isnan(raw_sig) or raw_sig <= 1.0: continue
        sig = price_adj(raw_sig) if (adj_sig and price_adj) else raw_sig
        if psco / sig <= threshold: continue

        if extra_sig_col is not None:
            raw_x = to_f(row.get(extra_sig_col))
            if np.isnan(raw_x) or raw_x <= 1.0: continue
            x = price_adj(raw_x) if (adj_extra and price_adj) else raw_x
            if psco / x <= threshold: continue

        raw_co = 1/psco; raw_o1 = 1/pso1; raw_o2 = 1/pso2
        ov = raw_co + raw_o1 + raw_o2
        p  = raw_co / ov; q = 1 - p
        L  = entry
        fkl = q - (p * (L - 1)) / (1 - commission)
        if fkl <= 0: continue

        events.append({"date": row["Date"], "fkl": fkl, "L": L,
                       "won": (ftr != outcome)})
    return events


def league_events(df, combo, mode, price_adj=BASE_ADJ,
                  threshold=1.01, commission=0.02):
    """Collect events for one league under a given signal mode."""
    league, outcome, ps_col, ps_o1, ps_o2, ref_col, open_col, close_col = combo
    if mode == "bf_open":
        return collect(df, outcome, ps_col, ps_o1, ps_o2, open_col, open_col,
                       adj_sig=True, price_adj=price_adj,
                       threshold=threshold, commission=commission)
    elif mode == "both":
        return collect(df, outcome, ps_col, ps_o1, ps_o2, ref_col, open_col,
                       extra_sig_col=open_col, adj_sig=False, adj_extra=True,
                       price_adj=price_adj, threshold=threshold,
                       commission=commission)
    else:  # b365
        return collect(df, outcome, ps_col, ps_o1, ps_o2, ref_col, open_col,
                       adj_sig=False, price_adj=price_adj,
                       threshold=threshold, commission=commission)


# ── Settlement-aware bank engine ─────────────────────────────────────────────
def settle(events, commission, stake_cap=None, flat_stake=None):
    """
    Size bets off the bank at the end of the PREVIOUS calendar day.
    flat_stake: if set, ignore Kelly and use level stakes (bank still tracked).
    """
    events = sorted(events, key=lambda e: e["date"])
    bank = START_BANK
    bets = []
    i = 0
    while i < len(events):
        day = events[i]["date"]
        sizing_bank = bank                      # settled bank before this day
        day_pnl = 0.0
        while i < len(events) and events[i]["date"] == day:
            ev = events[i]; i += 1
            if flat_stake is not None:
                stake = flat_stake
            else:
                liab  = KELLY_FRAC * ev["fkl"] * sizing_bank
                stake = liab / (ev["L"] - 1)
            if stake_cap is not None:
                stake = min(stake, stake_cap)
            if stake < MIN_STAKE: continue
            pnl = stake * (1 - commission) if ev["won"] else -stake * (ev["L"] - 1)
            day_pnl += pnl
            bets.append({"pnl": pnl, "stake": stake, "date": ev["date"],
                         "bank": None})
        bank += day_pnl
        # backfill bank column for the day's bets (end-of-day value)
        for b in bets[len(bets) - 1::-1]:
            if b["bank"] is None: b["bank"] = bank
            else: break
    return pd.DataFrame(bets)


def stats(b):
    if len(b) < 20: return None
    arr = b["bank"].values
    rp  = np.maximum.accumulate(arr)
    mdd = ((arr - rp) / rp).min()
    roi = b["pnl"].sum() / b["stake"].sum()
    ret = b["pnl"] / b["stake"]
    yrs = max((b["date"].max() - b["date"].min()).days / 365.25, 0.1)
    sb  = ret.mean() / ret.std() * np.sqrt(len(b) / yrs) if ret.std() > 0 else 0
    yb  = b.copy(); yb["y"] = b["date"].dt.year
    yp  = sum(1 for _, g in yb.groupby("y")
              if len(g) >= 10 and g["pnl"].sum() / g["stake"].sum() > 0)
    ny  = sum(1 for _, g in yb.groupby("y") if len(g) >= 10)
    return {"roi": roi, "sb": sb, "mdd": mdd, "n": len(b), "yp": yp, "ny": ny,
            "fb": b["bank"].iloc[-1], "profit": b["pnl"].sum()}


def fmt_bank(v):
    return f"£{v/1e6:,.1f}m" if v >= 1e6 else f"£{v:,.0f}"


def row_str(label, s, width=26):
    if s is None:
        return f"  {label:<{width}}  insufficient data"
    return (f"  {label:<{width}}  {s['n']:>5}  {s['roi']*100:>+6.1f}%  "
            f"{s['sb']:>6.2f}  {s['mdd']*100:>+6.1f}%  {s['yp']:>2}/{s['ny']}  "
            f"{fmt_bank(s['fb']):>12}  £{s['profit']:>12,.0f}")


HDR = (f"  {'Scenario':<26}  {'Bets':>5}  {'Yield':>7}  {'Sharpe':>6}  "
       f"{'MaxDD':>7}  {'Yrs':>4}  {'FinalBank':>12}  {'Profit £':>13}")


# ── Main ─────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    dfs = {c[0]: load(c[0]) for c in combos}
    combo_map = {c[0]: c for c in combos}

    def combined_events(signal_map, price_adj=BASE_ADJ, threshold=1.01,
                        commission=0.02, date_from=None, date_to=None):
        evs = []
        for lg, combo in combo_map.items():
            df = dfs[lg]
            if df.empty: continue
            if date_from is not None or date_to is not None:
                m = pd.Series(True, index=df.index)
                if date_from is not None: m &= df["Date"] >= date_from
                if date_to   is not None: m &= df["Date"] <  date_to
                df = df[m]
            evs.extend(league_events(df, combo, signal_map[lg],
                                     price_adj=price_adj, threshold=threshold,
                                     commission=commission))
        return evs

    print("PHASE-1 STRESS TEST — settlement-aware sizing | BF Open +2 ticks | best-per-league signals")
    print("Baseline saved at results/2026-07-08_*  |  ¹⁄₃ Kelly unless stated  |  £2,000 start")

    # ── A) Commission sweep ──────────────────────────────────────────────────
    print(f"\n\n{'='*112}")
    print("A) COMMISSION — 2% (discount) vs 5% (UK base) | uncapped Kelly")
    print("="*112); print(HDR); print("  " + "-"*108)
    for c in [0.02, 0.05]:
        evs = combined_events(best_signal, commission=c)
        s = stats(settle(evs, commission=c))
        print(row_str(f"Commission {c*100:.0f}%", s))

    # ── B) Stake caps at 5% commission ──────────────────────────────────────
    print(f"\n\n{'='*112}")
    print("B) STAKE CAPS — 5% commission | Kelly capped per bet (liquidity proxy)")
    print("="*112); print(HDR); print("  " + "-"*108)
    evs5 = combined_events(best_signal, commission=0.05)
    for cap, lbl in [(None, "Uncapped"), (500, "£500 cap"),
                     (200, "£200 cap"), (100, "£100 cap")]:
        s = stats(settle(evs5, commission=0.05, stake_cap=cap))
        print(row_str(lbl, s))

    # ── C) Flat £10 stakes — pure edge, 5% commission ────────────────────────
    print(f"\n\n{'='*112}")
    print("C) FLAT £10 STAKES — pure edge measurement | 5% commission")
    print("="*112); print(HDR); print("  " + "-"*108)
    for lg, combo in combo_map.items():
        evs = league_events(dfs[lg], combo, best_signal[lg], commission=0.05)
        s = stats(settle(evs, commission=0.05, flat_stake=10))
        print(row_str(f"{lg} [{best_signal[lg]}]", s))
    s = stats(settle(evs5, commission=0.05, flat_stake=10))
    print("  " + "-"*108)
    print(row_str("COMBINED", s))

    # ── D) Threshold sensitivity — 5% comm, £200 cap ─────────────────────────
    print(f"\n\n{'='*112}")
    print("D) THRESHOLD SENSITIVITY — 5% commission | £200 stake cap | +2 ticks")
    print("="*112); print(HDR); print("  " + "-"*108)
    for th in [1.005, 1.01, 1.015, 1.02, 1.03]:
        evs = combined_events(best_signal, threshold=th, commission=0.05)
        s = stats(settle(evs, commission=0.05, stake_cap=200))
        print(row_str(f"Threshold {th}", s))

    # ── E) Walk-forward signal selection ─────────────────────────────────────
    print(f"\n\n{'='*112}")
    print("E) WALK-FORWARD — signal per league chosen on 2019–2022 ONLY (flat-stake Sharpe),")
    print("   then evaluated blind on 2023–2025 | 5% commission | +2 ticks")
    print("="*112)

    modes = ["b365", "bf_open", "both"]
    wf_selection = {}
    print(f"\n  In-sample selection (2019–2022, flat £10):")
    print(f"  {'League':<8}  " + "".join(f"{m:>22}" for m in modes) + "   → chosen")
    for lg, combo in combo_map.items():
        df_is = dfs[lg][dfs[lg]["Date"] < CUTOFF]
        cells, scores = [], {}
        for m in modes:
            evs = league_events(df_is, combo, m, commission=0.05)
            s = stats(settle(evs, commission=0.05, flat_stake=10))
            if s is None:
                cells.append(f"{'—':>22}"); scores[m] = -99
            else:
                cells.append(f"{s['roi']*100:>+7.1f}% (S {s['sb']:>4.2f})")
                scores[m] = s["sb"]
        wf_selection[lg] = max(scores, key=scores.get)
        print(f"  {lg:<8}  " + "".join(cells) + f"   → {wf_selection[lg]}")

    match_note = "SAME as hand-picked" if wf_selection == best_signal else \
                 f"DIFFERS from hand-picked ({ {k:v for k,v in best_signal.items() if wf_selection[k]!=v} })"
    print(f"\n  Walk-forward selection {match_note}")

    print(f"\n  Out-of-sample evaluation (2023–2025, untouched):")
    print(HDR); print("  " + "-"*108)
    for lbl, sel in [("WF selection OOS", wf_selection),
                     ("Hand-picked OOS", best_signal)]:
        evs = combined_events(sel, commission=0.05, date_from=CUTOFF)
        s = stats(settle(evs, commission=0.05, stake_cap=200))
        print(row_str(f"{lbl} (£200 cap)", s))
        s = stats(settle(evs, commission=0.05, flat_stake=10))
        print(row_str(f"{lbl} (flat £10)", s))

    # ── F) Deployable scenario ───────────────────────────────────────────────
    print(f"\n\n{'='*112}")
    print("F) DEPLOYABLE SCENARIO — WF signals | 5% comm | +2 ticks | £200 cap | settlement-aware")
    print("="*112); print(HDR); print("  " + "-"*108)
    evs = combined_events(wf_selection, commission=0.05)
    b = settle(evs, commission=0.05, stake_cap=200)
    s = stats(b)
    print(row_str("Full period 2019–2025", s))

    if s:
        b = b.copy(); b["y"] = b["date"].dt.year
        print(f"\n  {'Year':<6}  {'Bets':>5}  {'Yield':>7}  {'Profit £':>10}  {'EOY Bank':>12}")
        print("  " + "-"*50)
        for y, g in b.groupby("y"):
            print(f"  {y:<6}  {len(g):>5}  {g['pnl'].sum()/g['stake'].sum()*100:>+6.1f}%  "
                  f"£{g['pnl'].sum():>9,.0f}  {fmt_bank(g['bank'].iloc[-1]):>12}")
