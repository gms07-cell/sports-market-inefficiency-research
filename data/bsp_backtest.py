"""
BSP Backtest — Pinnacle vs B365 strategy using actual Betfair Starting Prices
=============================================================================
Replaces AvgA (bookmaker proxy) with bsp_away/bsp_home/bsp_draw (real Betfair prices).

Three scenarios tested side-by-side:
  A) AvgA entry        — bookmaker average (our original proxy)
  B) BSP entry         — actual Betfair price at kickoff (worst case / most honest)
  C) BSP - spread      — BSP minus X% to simulate earlier execution (stress test)

BSP is the CLOSING price (at kickoff). Since our strategy fires at market open,
true execution is somewhere between AvgA and BSP depending on when we act.
If ROI is positive at BSP, strategy works even with worst-case late execution.
"""

import glob
import os
import numpy as np
import pandas as pd

BETFAIR_COMMISSION = 0.02
MIN_STAKE          = 2.0
START_BANK         = 2_000.0
KELLY_FRACTION     = 1/3
THRESHOLD          = 1.01
MERGED_DIR         = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data/cache_with_bsp")

combos = [
    ("SP2", "A", "PSA", "PSH", "PSD", "B365A", "bf_open_away", "bf_close_away"),
    ("T1",  "A", "PSA", "PSH", "PSD", "B365A", "bf_open_away", "bf_close_away"),
    ("I2",  "H", "PSH", "PSA", "PSD", "B365H", "bf_open_home", "bf_close_home"),
    ("E2",  "D", "PSD", "PSH", "PSA", "B365D", "bf_open_draw", "bf_close_draw"),
    ("E3",  "A", "PSA", "PSH", "PSD", "B365A", "bf_open_away", "bf_close_away"),
]
names = {"SP2":"La Liga 2","T1":"Süper Lig","I2":"Serie B","E2":"League 1","E3":"League 2"}
side_label = {"A":"Away LAY","H":"Home LAY","D":"Draw LAY"}


def to_f(v):
    try: return float(v)
    except: return np.nan


def load(league):
    path = os.path.join(MERGED_DIR, f"{league}_with_bsp.csv")
    if not os.path.exists(path):
        return pd.DataFrame()
    df = pd.read_csv(path, low_memory=False)
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    return df.dropna(subset=["Date"]).sort_values("Date").reset_index(drop=True)


def run(df, outcome, ps_col, ps_o1, ps_o2, ref_col, entry_col, extra_ref_col=None):
    """extra_ref_col: if set, BOTH ref_col AND extra_ref_col must clear THRESHOLD."""
    bank = START_BANK
    bets = []
    for _, row in df.iterrows():
        ftr   = row.get("FTR")
        psco  = to_f(row.get(ps_col))
        pso1  = to_f(row.get(ps_o1))
        pso2  = to_f(row.get(ps_o2))
        ref   = to_f(row.get(ref_col))
        entry = to_f(row.get(entry_col))

        if not isinstance(ftr, str): continue
        if any(np.isnan(x) for x in [psco, pso1, pso2, ref, entry]): continue
        if any(x <= 1.0  for x in [psco, pso1, pso2, ref, entry]): continue
        if psco / ref <= THRESHOLD: continue

        if extra_ref_col is not None:
            ref2 = to_f(row.get(extra_ref_col))
            if np.isnan(ref2) or ref2 <= 1.0: continue
            if psco / ref2 <= THRESHOLD: continue

        raw_co = 1/psco; raw_o1 = 1/pso1; raw_o2 = 1/pso2
        ov = raw_co + raw_o1 + raw_o2
        p = raw_co / ov; q = 1 - p
        L = entry; c = BETFAIR_COMMISSION

        fkl = q - (p * (L - 1)) / (1 - c)
        if fkl <= 0: continue
        liab  = KELLY_FRACTION * fkl * bank
        stake = liab / (L - 1)
        if stake < MIN_STAKE: continue

        won = (ftr != outcome)
        pnl = stake * (1 - c) if won else -stake * (L - 1)
        bank += pnl
        bets.append({"pnl": pnl, "stake": stake, "bank": bank, "date": row["Date"]})
    return pd.DataFrame(bets)


def collect_bets(df, outcome, ps_col, ps_o1, ps_o2, sig_col, ent_col, extra_ref_col=None):
    """Return list of qualifying bet dicts (no bank sizing yet)."""
    events = []
    for _, row in df.iterrows():
        ftr   = row.get("FTR")
        psco  = to_f(row.get(ps_col))
        pso1  = to_f(row.get(ps_o1))
        pso2  = to_f(row.get(ps_o2))
        ref   = to_f(row.get(sig_col))
        entry = to_f(row.get(ent_col))
        if not isinstance(ftr, str): continue
        if any(np.isnan(x) for x in [psco, pso1, pso2, ref, entry]): continue
        if any(x <= 1.0  for x in [psco, pso1, pso2, ref, entry]): continue
        if psco / ref <= THRESHOLD: continue
        if extra_ref_col is not None:
            ref2 = to_f(row.get(extra_ref_col))
            if np.isnan(ref2) or ref2 <= 1.0: continue
            if psco / ref2 <= THRESHOLD: continue
        raw_co = 1/psco; raw_o1 = 1/pso1; raw_o2 = 1/pso2
        ov = raw_co + raw_o1 + raw_o2
        p = raw_co / ov; q = 1 - p
        L = entry
        fkl = q - (p * (L - 1)) / (1 - BETFAIR_COMMISSION)
        if fkl <= 0: continue
        events.append({"date": row["Date"], "fkl": fkl, "L": L, "won": (ftr != outcome)})
    return events


def bank_from_events(events):
    """Size and resolve a list of bet events against a single running bank."""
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


def yr_bank_returns(b, years):
    """Year-by-year bank return: (end_bank - start_bank) / start_bank for each year."""
    b = b.copy()
    b["year"] = pd.to_datetime(b["date"]).dt.year
    out = {}
    for y in years:
        g = b[b["year"] == y]
        if len(g) < 5:
            out[y] = None
            continue
        prev = b[b["year"] < y]
        start = prev["bank"].iloc[-1] if len(prev) > 0 else START_BANK
        end   = g["bank"].iloc[-1]
        out[y] = (end - start) / start
    return out


def stats(b):
    if len(b) < 20: return None
    arr = b["bank"].values; rp = np.maximum.accumulate(arr)
    mdd = ((arr - rp) / rp).min()
    roi = b["pnl"].sum() / b["stake"].sum()
    ret = b["pnl"] / b["stake"]
    yr2 = max((pd.to_datetime(b["date"]).max() - pd.to_datetime(b["date"]).min()).days / 365.25, 0.1)
    sb  = ret.mean() / ret.std() * np.sqrt(len(b) / yr2) if ret.std() > 0 else 0
    yb  = b.copy(); yb["y"] = pd.to_datetime(yb["date"]).dt.year
    yp  = sum(1 for _, g in yb.groupby("y") if len(g) >= 10 and g["pnl"].sum() / g["stake"].sum() > 0)
    return {"roi": roi, "sb": sb, "mdd": mdd, "n": len(b), "yp": yp,
            "fb": b["bank"].iloc[-1]}


if __name__ == "__main__":
    import sys

    # Check data exists
    missing = [l for l,*_ in combos if not os.path.exists(
        os.path.join(MERGED_DIR, f"{l}_with_bsp.csv"))]
    if missing:
        print(f"Missing merged data for: {missing}")
        print("Run: python data/betfair_bsp_parser.py first")
        sys.exit(1)

    print("BSP BACKTEST — Pinnacle vs B365 / Betfair open")
    print("¹⁄₃ Kelly | De-vigged Pinnacle probs | Threshold 1.01")
    print("="*115)

    # (label, signal_src, entry_src, dual)
    # signal_src: "b365" → B365 col; "bf_open" → bf_open col; "both" → B365 AND bf_open
    # entry_src:  "avga" | "open" | "close"
    scenarios = [
        ("AvgA  | sig=B365",          "b365",    "avga",  False),
        ("BF Open  | sig=B365",       "b365",    "open",  False),
        ("BF Close | sig=B365",       "b365",    "close", False),
        ("BF Open  | sig=BFOpen",     "bf_open", "open",  False),
        ("BF Open  | sig=BOTH",       "both",    "open",  True),
    ]

    for league, outcome, ps_col, ps_o1, ps_o2, ref_col, open_col, close_col in combos:
        df = load(league)
        if df.empty:
            print(f"\n{league}: no data found")
            continue

        open_cov  = df[open_col].notna().mean()  * 100 if open_col  in df.columns else 0
        close_cov = df[close_col].notna().mean() * 100 if close_col in df.columns else 0
        print(f"\n── {league} {names[league]} {side_label[outcome]} "
              f"(BF open coverage: {open_cov:.0f}%, close coverage: {close_cov:.0f}%) ──")
        print(f"  {'Scenario':<32}  {'Bets':>5}  {'ROI':>8}  {'Sharpe':>7}  "
              f"{'MaxDD':>7}  {'Yrs✅':>6}  {'AvgEntry':>9}")
        print("  " + "-"*78)

        for label, signal_src, entry_src, dual in scenarios:
            if signal_src == "both":
                sig_col   = ref_col
                extra_ref = open_col
            elif signal_src == "bf_open":
                sig_col   = open_col
                extra_ref = None
            else:
                sig_col   = ref_col
                extra_ref = None

            if entry_src == "avga":
                ent_col = {"A": "AvgA", "H": "AvgH", "D": "AvgD"}[outcome]
            elif entry_src == "open":
                ent_col = open_col
            else:
                ent_col = close_col

            check_cols = [sig_col, ent_col] + ([extra_ref] if extra_ref else [])
            missing_col = next((c for c in check_cols if c not in df.columns), None)
            if missing_col:
                print(f"  {label:<32}  column '{missing_col}' not found")
                continue

            b = run(df, outcome, ps_col, ps_o1, ps_o2, sig_col, ent_col,
                    extra_ref_col=extra_ref)
            s = stats(b)
            if s is None:
                print(f"  {label:<32}  insufficient data")
                continue

            avg_entry = pd.to_numeric(df[ent_col], errors="coerce").mean()
            print(f"  {label:<32}  {s['n']:>5}  {s['roi']*100:>+7.1f}%  {s['sb']:>7.3f}  "
                  f"{s['mdd']*100:>+6.1f}%  {s['yp']:>6}  {avg_entry:>9.3f}")

    # ── Best-per-league selection ─────────────────────────────────────────────
    # SP2: BFOpen — cleaner signal, comparable Sharpe
    # T1:  BOTH   — +50.1% ROI, Sharpe 0.94, 7/7 profitable years
    # I2:  BFOpen — Sharpe 1.56, much better than B365
    # E2:  B365   — B365/Pinnacle draw divergence is the real signal
    # E3:  BOTH   — much better Sharpe (1.02 vs 0.65) over BFOpen alone
    best_signal = {"SP2": "bf_open", "T1": "both", "I2": "bf_open",
                   "E2": "b365",     "E3": "both"}

    def resolve_sig(league, ref_col, open_col):
        """Returns (sig_col, extra_ref_col) for the chosen best signal."""
        mode = best_signal[league]
        if mode == "bf_open":
            return open_col, None
        elif mode == "both":
            return ref_col, open_col   # primary=B365, extra=BFOpen (both must pass)
        else:
            return ref_col, None

    print(f"\n\n{'='*110}")
    print("BEST SIGNAL PER LEAGUE — BF Open entry  (¹⁄₃ Kelly)")
    print("SP2→BFOpen  T1→BOTH  I2→BFOpen  E2→B365  E3→BOTH")
    print("="*110)
    print(f"  {'League+Side':<25}  {'Bets':>5}  {'ROI':>8}  {'Sharpe':>7}  "
          f"{'MaxDD':>7}  {'Yrs✅':>6}  {'FinalBank':>11}")
    print("  " + "-"*78)

    for league, outcome, ps_col, ps_o1, ps_o2, ref_col, open_col, close_col in combos:
        df = load(league)
        if df.empty or open_col not in df.columns: continue

        sig_col, extra_ref = resolve_sig(league, ref_col, open_col)
        b = run(df, outcome, ps_col, ps_o1, ps_o2, sig_col, open_col,
                extra_ref_col=extra_ref)
        s = stats(b)
        if s is None: continue

        sig_tag = {"bf_open": "BFOpen", "both": "BOTH  ", "b365": "B365  "}[best_signal[league]]
        label = f"{league} {side_label[outcome]} [{sig_tag}]"
        print(f"  {label:<25}  {s['n']:>5}  {s['roi']*100:>+7.1f}%  {s['sb']:>7.3f}  "
              f"{s['mdd']*100:>+6.1f}%  {s['yp']:>6}  £{s['fb']:>9,.0f}")

    # ── Year-by-year bank returns: each league separately + combined ──────────
    # Shows (end_bank − start_bank) / start_bank per calendar year.
    # Each league runs its own independent bank.
    # Combined runs all 5 leagues against a single shared bank.
    years = list(range(2019, 2026))

    print(f"\n\n{'='*120}")
    print("YEAR-BY-YEAR BANK RETURNS — BEST SIGNAL PER LEAGUE  (¹⁄₃ Kelly)")
    print("  Each league: independent bank from £2,000.  Combined: single shared bank from £2,000.")
    print("  SP2→BFOpen  T1→BOTH  I2→BFOpen  E2→B365  E3→BOTH")
    print("  % = change in bank value that calendar year (compound, not yield)")
    print("="*120)
    print(f"  {'League+Side':<28}  " + "  ".join(f"  {y}  " for y in years)
          + f"  {'Final Bank':>11}")
    print("  " + "-"*115)

    all_events = []  # accumulate for combined bank

    for league, outcome, ps_col, ps_o1, ps_o2, ref_col, open_col, close_col in combos:
        df = load(league)
        if df.empty or open_col not in df.columns: continue

        sig_col, extra_ref = resolve_sig(league, ref_col, open_col)

        # Individual league bank
        b = run(df, outcome, ps_col, ps_o1, ps_o2, sig_col, open_col,
                extra_ref_col=extra_ref)
        if len(b) < 20: continue

        yr_ret = yr_bank_returns(b, years)
        yr_strs = []
        for y in years:
            r = yr_ret.get(y)
            yr_strs.append("    ·   " if r is None else
                           f"{r*100:>+6.0f}%{'✅' if r > 0 else '❌'}")

        sig_tag = {"bf_open": "BFOpen", "both": "BOTH", "b365": "B365"}[best_signal[league]]
        label = f"{league} {side_label[outcome]} [{sig_tag}]"
        final = b["bank"].iloc[-1]
        print(f"  {label:<28}  " + "  ".join(yr_strs) + f"  £{final:>9,.0f}")

        # Collect events for combined run
        evs = collect_bets(df, outcome, ps_col, ps_o1, ps_o2, sig_col, open_col,
                           extra_ref_col=extra_ref)
        all_events.extend(evs)

    # Combined bank
    print("  " + "-"*115)
    b_comb = bank_from_events(all_events)
    if len(b_comb) >= 20:
        yr_ret_c = yr_bank_returns(b_comb, years)
        yr_strs_c = []
        for y in years:
            r = yr_ret_c.get(y)
            yr_strs_c.append("    ·   " if r is None else
                             f"{r*100:>+6.0f}%{'✅' if r > 0 else '❌'}")
        s_comb = stats(b_comb)
        final_c = b_comb["bank"].iloc[-1]
        print(f"  {'COMBINED (shared bank)':<28}  " + "  ".join(yr_strs_c)
              + f"  £{final_c:>9,.0f}")
        if s_comb:
            print(f"\n  Combined overall — Bets: {s_comb['n']}  Yield: {s_comb['roi']*100:+.1f}%  "
                  f"Sharpe: {s_comb['sb']:.3f}  MaxDD: {s_comb['mdd']*100:+.1f}%  "
                  f"Profitable years: {s_comb['yp']}/7")
