"""
Spread / Slippage Analysis — Combined Best-Per-League Strategy
==============================================================
Tests how execution spread affects the combined bank.

Key design decisions:
  - For BF OPEN scenarios: signal uses the ADJUSTED price (spread applied to BFopen).
    Rationale: signal and execution happen at the same moment; we only trade if
    the edge survives the spread we actually pay.
  - For BF CLOSE scenarios: signal is observed at open (raw BFopen/B365, no spread).
    Entry is BFclose + spread. You saw the signal at open, waited, then executed.
  - B365 reference columns are NEVER spread-adjusted (external bookmaker price).
  - Betfair tick ladder is implemented correctly (non-linear step sizes).

Best-per-league signals:
  SP2 → BFOpen signal  |  T1 → BOTH  |  I2 → BFOpen signal
  E2  → B365 signal    |  E3 → BOTH
"""

import os
import numpy as np
import pandas as pd

# ── Constants (must match bsp_backtest.py) ────────────────────────────────────
BETFAIR_COMMISSION = 0.02
MIN_STAKE          = 2.0
START_BANK         = 2_000.0
KELLY_FRACTION     = 1 / 3
THRESHOLD          = 1.01
MERGED_DIR         = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data/cache_with_bsp")

combos = [
    ("SP2", "A", "PSA", "PSH", "PSD", "B365A", "bf_open_away", "bf_close_away"),
    ("T1",  "A", "PSA", "PSH", "PSD", "B365A", "bf_open_away", "bf_close_away"),
    ("I2",  "H", "PSH", "PSA", "PSD", "B365H", "bf_open_home", "bf_close_home"),
    ("E2",  "D", "PSD", "PSH", "PSA", "B365D", "bf_open_draw", "bf_close_draw"),
    ("E3",  "A", "PSA", "PSH", "PSD", "B365A", "bf_open_away", "bf_close_away"),
]

# Best signal per league: "bf_open" | "both" | "b365"
best_signal = {
    "SP2": "bf_open",
    "T1":  "both",
    "I2":  "bf_open",
    "E2":  "b365",
    "E3":  "both",
}

# ── Betfair tick ladder ───────────────────────────────────────────────────────
# (lower_inclusive, upper_exclusive, tick_size)
_TICK_LADDER = [
    (1.01,   2.00,  0.01),
    (2.00,   3.00,  0.02),
    (3.00,   4.00,  0.05),
    (4.00,   6.00,  0.10),
    (6.00,  10.00,  0.20),
    (10.00, 20.00,  0.50),
    (20.00, 30.00,  1.00),
    (30.00, 50.00,  2.00),
    (50.00,100.00,  5.00),
    (100.00,1001.0,10.00),
]

def _tick_size(price):
    for lo, hi, ts in _TICK_LADDER:
        if lo <= price < hi:
            return ts
    return 10.0

def add_ticks(price, n):
    """Advance a Betfair price upward by n ticks (for LAY slippage)."""
    p = float(price)
    for _ in range(n):
        p = round(p + _tick_size(p), 10)
    return round(p, 2)

def pct_up(price, pct):
    """Adjust price upward by a percentage, rounded to 2dp."""
    return round(float(price) * (1.0 + pct), 2)

# ── Data loading ──────────────────────────────────────────────────────────────
def to_f(v):
    try: return float(v)
    except: return np.nan

def load(league):
    path = os.path.join(MERGED_DIR, f"{league}_with_bsp.csv")
    if not os.path.exists(path): return pd.DataFrame()
    df = pd.read_csv(path, low_memory=False)
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    return df.dropna(subset=["Date"]).sort_values("Date").reset_index(drop=True)

# ── Core bet collection with spread ──────────────────────────────────────────
def collect_bets(df, outcome, ps_col, ps_o1, ps_o2,
                 sig_col,              # primary signal column
                 entry_col,            # execution price column (bf_open or bf_close)
                 extra_sig_col=None,   # secondary signal column ("both" mode: bf_open)
                 adj_sig=False,        # apply spread to sig_col?
                 adj_extra=False,      # apply spread to extra_sig_col?
                 price_adj=None):      # callable: raw price → adjusted price
    """
    adj_sig:   True  when sig_col is a BF price and we're in an Open scenario
               False when sig_col is B365, or when sig is BFopen but entry is BFclose
    adj_extra: True  when extra_sig_col is BF and we're in an Open scenario
               False when extra_sig_col is BFopen but entry is BFclose (signal was at open)
    """
    events = []
    for _, row in df.iterrows():
        ftr  = row.get("FTR")
        psco = to_f(row.get(ps_col))
        pso1 = to_f(row.get(ps_o1))
        pso2 = to_f(row.get(ps_o2))

        if not isinstance(ftr, str): continue
        if any(np.isnan(x) for x in [psco, pso1, pso2]): continue
        if any(x <= 1.0  for x in [psco, pso1, pso2]): continue

        # Entry price (always spread-adjusted if price_adj given)
        raw_entry = to_f(row.get(entry_col))
        if np.isnan(raw_entry) or raw_entry <= 1.0: continue
        entry = price_adj(raw_entry) if price_adj else raw_entry
        if entry <= 1.0: continue

        # Primary signal reference
        raw_sig = to_f(row.get(sig_col))
        if np.isnan(raw_sig) or raw_sig <= 1.0: continue
        sig = price_adj(raw_sig) if (adj_sig and price_adj) else raw_sig
        if psco / sig <= THRESHOLD: continue

        # Secondary signal (BOTH mode)
        if extra_sig_col is not None:
            raw_extra = to_f(row.get(extra_sig_col))
            if np.isnan(raw_extra) or raw_extra <= 1.0: continue
            extra = price_adj(raw_extra) if (adj_extra and price_adj) else raw_extra
            if np.isnan(extra) or extra <= 1.0: continue
            if psco / extra <= THRESHOLD: continue

        raw_co = 1/psco; raw_o1 = 1/pso1; raw_o2 = 1/pso2
        ov  = raw_co + raw_o1 + raw_o2
        p   = raw_co / ov
        q   = 1 - p
        L   = entry
        fkl = q - (p * (L - 1)) / (1 - BETFAIR_COMMISSION)
        if fkl <= 0: continue

        events.append({
            "date": row["Date"],
            "fkl": fkl,
            "L": L,
            "won": (ftr != outcome),
        })
    return events


def bank_from_events(events):
    events = sorted(events, key=lambda e: e["date"])
    bank = START_BANK
    bets = []
    for ev in events:
        liab  = KELLY_FRACTION * ev["fkl"] * bank
        stake = liab / (ev["L"] - 1)
        if stake < MIN_STAKE: continue
        c   = BETFAIR_COMMISSION
        pnl = stake * (1 - c) if ev["won"] else -stake * (ev["L"] - 1)
        bank += pnl
        bets.append({"pnl": pnl, "stake": stake, "bank": bank, "date": ev["date"]})
    return pd.DataFrame(bets)


def stats(b):
    if len(b) < 20: return None
    arr = b["bank"].values
    rp  = np.maximum.accumulate(arr)
    mdd = ((arr - rp) / rp).min()
    roi = b["pnl"].sum() / b["stake"].sum()
    ret = b["pnl"] / b["stake"]
    yr2 = max((pd.to_datetime(b["date"]).max() -
               pd.to_datetime(b["date"]).min()).days / 365.25, 0.1)
    sb  = ret.mean() / ret.std() * np.sqrt(len(b) / yr2) if ret.std() > 0 else 0
    yb  = b.copy(); yb["y"] = pd.to_datetime(yb["date"]).dt.year
    yp  = sum(1 for _, g in yb.groupby("y")
              if len(g) >= 10 and g["pnl"].sum() / g["stake"].sum() > 0)
    return {"roi": roi, "sb": sb, "mdd": mdd, "n": len(b), "yp": yp,
            "fb": b["bank"].iloc[-1]}


def yr_returns(b, years):
    b = b.copy()
    b["year"] = pd.to_datetime(b["date"]).dt.year
    out = {}
    for y in years:
        g = b[b["year"] == y]
        if len(g) < 5:
            out[y] = None; continue
        prev  = b[b["year"] < y]
        start = prev["bank"].iloc[-1] if len(prev) > 0 else START_BANK
        out[y] = (g["bank"].iloc[-1] - start) / start
    return out


# ── Combined run for one spread scenario ─────────────────────────────────────
def run_combined(dfs, base, price_adj):
    """
    base:      "open" or "close"
    price_adj: callable applied to the BF execution column (and signal where appropriate)
    Returns DataFrame of all bets against a single shared bank.
    """
    all_events = []

    for league, outcome, ps_col, ps_o1, ps_o2, ref_col, open_col, close_col in combos:
        df = dfs.get(league)
        if df is None or df.empty: continue

        entry_col = open_col if base == "open" else close_col
        if entry_col not in df.columns: continue

        mode = best_signal[league]

        if mode == "bf_open":
            # Signal = BFopen (adjusted in Open scenario, raw in Close scenario)
            sig_col      = open_col
            extra_sig    = None
            adj_sig      = (base == "open")   # adjust if we're doing Open
            adj_extra    = False

        elif mode == "both":
            # Primary signal = B365 (never adjusted)
            # Secondary signal = BFopen (adjusted in Open, raw in Close)
            sig_col      = ref_col
            extra_sig    = open_col
            adj_sig      = False               # B365 never adjusted
            adj_extra    = (base == "open")    # adjust BFopen only in Open scenario

        else:  # "b365"
            sig_col      = ref_col
            extra_sig    = None
            adj_sig      = False
            adj_extra    = False

        evs = collect_bets(
            df, outcome, ps_col, ps_o1, ps_o2,
            sig_col=sig_col,
            entry_col=entry_col,
            extra_sig_col=extra_sig,
            adj_sig=adj_sig,
            adj_extra=adj_extra,
            price_adj=price_adj,
        )
        all_events.extend(evs)

    return bank_from_events(all_events)


# ── Main ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    years = list(range(2019, 2026))

    # Load all data once
    dfs = {league: load(league) for league, *_ in combos}

    # Spread scenarios: (label, adj_fn or None)
    tick_spreads = [
        ("No spread",  None),
        ("+1 tick",    lambda p: add_ticks(p, 1)),
        ("+2 ticks",   lambda p: add_ticks(p, 2)),
        ("+3 ticks",   lambda p: add_ticks(p, 3)),
        ("+5 ticks",   lambda p: add_ticks(p, 5)),
    ]
    pct_spreads = [
        ("+1%",   lambda p: pct_up(p, 0.01)),
        ("+2%",   lambda p: pct_up(p, 0.02)),
        ("+3%",   lambda p: pct_up(p, 0.03)),
        ("+5%",   lambda p: pct_up(p, 0.05)),
    ]

    for base_label, base_key in [("BF OPEN", "open"), ("BF CLOSE", "close")]:
        all_scenarios = tick_spreads + pct_spreads

        print(f"\n{'='*140}")
        print(f"SPREAD ANALYSIS — COMBINED STRATEGY — {base_label}")
        print(f"  ¹⁄₃ Kelly | £2,000 start | Signal threshold 1.01")
        if base_key == "open":
            print(f"  BF Open scenarios: spread applied to signal AND entry (same moment)")
        else:
            print(f"  BF Close scenarios: signal at open (raw), spread applied to entry only")
        print(f"  Best-per-league: SP2→BFOpen  T1→BOTH  I2→BFOpen  E2→B365  E3→BOTH")
        print("="*140)

        # Header
        yr_hdr = "  ".join(f" {y}" for y in years)
        print(f"  {'Scenario':<20}  {'Bets':>5}  {'Yield':>7}  {'Sharpe':>7}  "
              f"{'MaxDD':>7}  {'Yrs✅':>5}  {yr_hdr}  {'Final Bank':>13}")
        print("  " + "-"*135)

        for label, price_adj in all_scenarios:
            b = run_combined(dfs, base_key, price_adj)

            if len(b) < 20:
                print(f"  {label:<20}  — no qualifying bets")
                continue

            s = stats(b)
            if s is None:
                print(f"  {label:<20}  — insufficient data")
                continue

            yr = yr_returns(b, years)
            yr_strs = []
            for y in years:
                r = yr.get(y)
                if r is None:
                    yr_strs.append("     ·  ")
                else:
                    yr_strs.append(f"{r*100:>+6.0f}%{'✅' if r > 0 else '❌'}")

            fb_str = f"£{s['fb']:>12,.0f}" if s["fb"] < 1e9 else f"£{s['fb']/1e6:>9.1f}m"
            print(f"  {label:<20}  {s['n']:>5}  {s['roi']*100:>+6.1f}%  {s['sb']:>7.3f}  "
                  f"{s['mdd']*100:>+6.1f}%  {s['yp']:>5}  "
                  + "  ".join(yr_strs)
                  + f"  {fb_str}")

        # Separator between tick and pct sections
        print("  " + "·"*135)
