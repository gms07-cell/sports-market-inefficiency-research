"""
Tennis Proxy Scan — does the Pinnacle-vs-bookie lay edge exist in tennis?
========================================================================
Same methodology as football's multi_league_scan (proxy, football-data-style):
  signal:  PS_side / B365_side > threshold   (Pinnacle longer than B365 on a side)
  entry:   Avg_side  (market-average price as lay proxy — real Betfair TBD)
  sizing:  flat £10, 2-way de-vigged Pinnacle probs, 2% commission

Tennis specifics:
  - 2-way market: reconstruct FAVOURITE / UNDERDOG by pre-match Pinnacle odds
    (lower odds = favourite) so nothing leaks the result into selection.
  - Test laying the favourite and laying the underdog separately.
  - Exclude Walkover / Awarded (no real match); Retired settles normally
    (tennis-data Winner = player who advanced, which is how Betfair settles).
  - Segment by tour (ATP/WTA) × tier (Series) — hypothesis: lower tiers lag more,
    like football's lower divisions.

PROXY caveat identical to football: Avg-entry overstates vs real exchange prices.
Positive here => worth downloading Betfair tennis data to validate. Flat => skip.
"""

import numpy as np
import pandas as pd

COMMISSION = 0.02
THRESHOLD  = 1.02


def load_all():
    if __package__:
        from .tennis_match_and_backtest import load_pinnacle
    else:
        from tennis_match_and_backtest import load_pinnacle
    return load_pinnacle()


def to_f(v):
    try: return float(v)
    except: return np.nan


def scan(df, lay_side):
    """
    lay_side: 'fav' or 'dog'. Flat £10 lay of that side when signal fires.
    Returns (yield, n, sharpe).
    """
    rets = []
    for _, r in df.iterrows():
        cmt = r.get("Comment")
        if isinstance(cmt, str) and cmt in ("Walkover", "Awarded"):
            continue
        psw, psl = to_f(r.get("PSW")), to_f(r.get("PSL"))
        avw, avl = to_f(r.get("AvgW")), to_f(r.get("AvgL"))
        bw, bl   = to_f(r.get("B365W")), to_f(r.get("B365L"))
        if any(np.isnan(x) for x in [psw, psl, avw, avl, bw, bl]): continue
        if any(x <= 1.0 for x in [psw, psl, avw, avl, bw, bl]): continue

        # favourite = lower Pinnacle odds. W won the match.
        if psw == psl:
            continue
        w_is_fav = psw < psl
        if lay_side == "fav":
            ps, ref, entry = (psw, bw, avw) if w_is_fav else (psl, bl, avl)
            side_won = w_is_fav               # did the side we laid win the match?
            ps_other = psl if w_is_fav else psw
        else:  # dog
            ps, ref, entry = (psl, bl, avl) if w_is_fav else (psw, bw, avw)
            side_won = (not w_is_fav)
            ps_other = psw if w_is_fav else psl

        if ps / ref <= THRESHOLD: continue
        # 2-way de-vig prob that the laid side WINS
        p = (1/ps) / ((1/ps) + (1/ps_other))
        L = entry
        fkl = (1 - p) - (p * (L - 1)) / (1 - COMMISSION)
        if fkl <= 0: continue

        won_lay = not side_won
        pnl = 10 * (1 - COMMISSION) if won_lay else -10 * (L - 1)
        rets.append(pnl / 10)
    if len(rets) < 30:
        return None
    a = np.array(rets)
    return a.mean(), len(a), (a.mean() / a.std() if a.std() > 0 else 0)


def fmt(res):
    if res is None:
        return f"{'·':>16}"
    y, n, sh = res
    return f"{y*100:>+6.1f}%/{n:<5}S{sh:>4.2f}"


if __name__ == "__main__":
    df = load_all()
    print(f"Loaded {len(df)} tennis matches ({df['tour'].value_counts().to_dict()})")
    print(f"Years present: {sorted(pd.to_datetime(df['date']).dt.year.dropna().astype(int).unique().tolist())}")

    print(f"\nTENNIS PROXY SCAN — flat £10 lay | PS/B365 > {THRESHOLD} | Avg entry | 2% comm")
    print("Reconstructed favourite/underdog by Pinnacle odds (no result leak)")
    print("=" * 84)
    print(f"  {'Segment':<28} {'Lay FAVOURITE':>18} {'Lay UNDERDOG':>18}")
    print("  " + "-" * 80)

    # Overall by tour
    for tour in ["ATP", "WTA"]:
        sub = df[df["tour"] == tour]
        print(f"  {tour + ' (all tiers)':<28} {fmt(scan(sub,'fav')):>18} {fmt(scan(sub,'dog')):>18}")
    print()

    # By tour × tier
    for tour in ["ATP", "WTA"]:
        sub = df[df["tour"] == tour]
        column = "Series" if tour == "ATP" else "Tier"
        for tier in sorted(sub[column].dropna().unique(), key=str):
            seg = sub[sub[column] == tier]
            print(f"  {tour+' / '+str(tier):<28} {fmt(scan(seg,'fav')):>18} {fmt(scan(seg,'dog')):>18}")
        print()
