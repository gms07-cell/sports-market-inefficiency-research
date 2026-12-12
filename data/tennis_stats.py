"""
Tennis 2024 — full stats table for the moderate-odds underdog lay.
==================================================================
Reads data/tennis/tennis_matched.csv (Pinnacle × real Betfair 2024 timeline).
Reports for the defensible configuration (lay underdog, moderate odds):
  flat-stake: n, yield, win%, mean odds, per-bet & annualised Sharpe
  ¹⁄₃-Kelly:  final bank, profit, max drawdown
  plus per-tour and per-month consistency.
"""

import argparse
import os
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMISSION = 0.02
KELLY = 1/3
START_BANK = 2000.0
MIN_STAKE = 2.0


def to_f(v):
    try: return float(v)
    except: return np.nan


def bets_for(mdf, cp, threshold, odds_lo, odds_hi):
    """Return DataFrame of bets (date, odds, won_lay, p) laying underdog."""
    rows = []
    for _, r in mdf.iterrows():
        psw, psl = to_f(r["PSW"]), to_f(r["PSL"])
        if np.isnan(psw) or np.isnan(psl):
            continue
        # favourite = lower Pinnacle odds; underdog = higher. Winner slot = 'W'.
        if psw == psl:
            continue
        w_is_fav = psw < psl
        dog_is_winner = not w_is_fav                 # did the underdog win the match?
        ps   = psl if w_is_fav else psw              # underdog's Pinnacle price
        ps_o = psw if w_is_fav else psl              # favourite's Pinnacle price
        entry = to_f(r[f"los_{cp}"]) if w_is_fav else to_f(r[f"win_{cp}"])  # underdog Betfair @ cp
        if any(np.isnan(x) for x in [ps, ps_o, entry]): continue
        if any(x <= 1.0 for x in [psw, psl, ps, ps_o, entry]): continue
        if not (odds_lo <= entry < odds_hi): continue
        if ps / entry <= threshold: continue
        p = (1/ps) / ((1/ps) + (1/ps_o))             # de-vigged prob underdog wins
        if (1-p) - (p*(entry-1))/(1-COMMISSION) <= 0: continue
        rows.append({"date": pd.to_datetime(r["date"]), "tour": r["tour"], "kickoff": r.get("kickoff"),
                     "odds": entry, "p": p, "won_lay": (not dog_is_winner)})
    return pd.DataFrame(rows, columns=["date", "tour", "kickoff", "odds", "p", "won_lay"])


def flat_stats(b):
    if len(b) < 10: return None
    ret = np.where(b["won_lay"], (1-COMMISSION), -(b["odds"]-1))
    yr = 1.0  # single year
    per_bet_sh = ret.mean()/ret.std() if ret.std() > 0 else 0
    ann_sh = per_bet_sh * np.sqrt(len(b)/yr)
    return {"n": len(b), "yield": ret.mean(), "win": b["won_lay"].mean(),
            "odds": b["odds"].mean(), "sh": per_bet_sh, "ann_sh": ann_sh}


def kelly_bank(b, delay):
    if __package__:
        from .portfolio_bank import kelly_bank as simulate
    else:
        from portfolio_bank import kelly_bank as simulate
    events = []
    for r in b.itertuples():
        fkl = (1-r.p) - r.p*(r.odds-1)/(1-COMMISSION)
        events.append(dict(kickoff=r.kickoff, hours_before=8, L=r.odds, fkl=fkl, won=r.won_lay))
    return simulate(events, settlement_hours=delay, start=START_BANK, fraction=KELLY,
                    commission=COMMISSION, minimum=MIN_STAKE)


if __name__ == "__main__":
    mdf = pd.read_csv(os.path.join(BASE, "data/tennis/tennis_matched.csv"), low_memory=False)
    parser = argparse.ArgumentParser()
    parser.add_argument("--settlement-hours", type=float, required=True)
    delay = parser.parse_args().settlement_hours
    print(f"Assumed settlement {delay:g} hours after scheduled start")
    mdf = mdf[pd.to_datetime(mdf["date"]).dt.year == 2024]
    CP = "8h"
    THR = 1.02

    print(f"TENNIS 2024 — LAY UNDERDOG | entry T-{CP} | threshold {THR} | 2% comm")
    print(f"Real timestamped Betfair (2024) × Pinnacle. Flat £10 and ¹⁄₃-Kelly (£2,000 start).")
    print("=" * 100)

    buckets = [(1.5,2.0),(2.0,3.0),(3.0,5.0),(2.0,5.0),(5.0,100)]
    lbls    = {(1.5,2.0):"dog 1.5-2.0",(2.0,3.0):"dog 2.0-3.0",(3.0,5.0):"dog 3.0-5.0",
               (2.0,5.0):"dog 2.0-5.0 *",(5.0,100):"dog 5.0+  (FLB)"}
    print(f"\n  {'Bucket':<15} {'Bets':>5} {'Yield':>7} {'Win%':>6} {'AvgOdds':>8} "
          f"{'Sharpe/bet':>10} {'AnnSharpe':>10} {'KellyFinal':>11} {'MaxDD':>7}")
    print("  " + "-"*92)
    for bk in buckets:
        b = bets_for(mdf, CP, THR, bk[0], bk[1])
        s = flat_stats(b)
        if s is None:
            print(f"  {lbls[bk]:<15} insufficient"); continue
        k = kelly_bank(b, delay)
        print(f"  {lbls[bk]:<15} {s['n']:>5} {s['yield']*100:>+6.1f}% {s['win']*100:>5.0f}% "
              f"{s['odds']:>8.2f} {s['sh']:>10.3f} {s['ann_sh']:>10.2f} "
              f"£{k['final']:>9,.0f} {k['mdd']*100:>+6.1f}%")
    print("  * = exploratory band (moderate odds, FLB-excluded)")

    # Per-tour for the primary band
    print(f"\n  Primary band (dog 2.0-5.0) by tour:")
    print(f"  {'Tour':<8} {'Bets':>5} {'Yield':>7} {'Win%':>6} {'AnnSharpe':>10} {'KellyFinal':>11}")
    print("  " + "-"*52)
    b_all = bets_for(mdf, CP, THR, 2.0, 5.0)
    if b_all.empty:
        raise SystemExit("No qualifying 2024 observations")
    for tour in ["ATP", "WTA"]:
        bt = b_all[b_all["tour"] == tour]
        s = flat_stats(bt)
        if s is None: continue
        k = kelly_bank(bt, delay)
        print(f"  {tour:<8} {s['n']:>5} {s['yield']*100:>+6.1f}% {s['win']*100:>5.0f}% "
              f"{s['ann_sh']:>10.2f} £{k['final']:>9,.0f}")

    # Monthly consistency (primary band)
    print(f"\n  Monthly consistency (dog 2.0-5.0, flat £10 yield):")
    b_all["month"] = b_all["date"].dt.to_period("M")
    print(f"  {'Month':<9} {'Bets':>5} {'Yield':>8}")
    print("  " + "-"*26)
    pos = 0; tot = 0
    for m, g in b_all.groupby("month"):
        if len(g) < 5: continue
        ret = np.where(g["won_lay"], (1-COMMISSION), -(g["odds"]-1))
        y = ret.mean()
        tot += 1; pos += (y > 0)
        print(f"  {str(m):<9} {len(g):>5} {y*100:>+7.1f}%")
    print(f"  → {pos}/{tot} months positive")

    # Checkpoint comparison for primary band
    print(f"\n  Primary band (dog 2.0-5.0) across checkpoints:")
    print(f"  {'CP':<6} {'Bets':>5} {'Yield':>7} {'AnnSharpe':>10}")
    print("  " + "-"*32)
    for cp in ["12h","8h","4h","2h","1h"]:
        b = bets_for(mdf, cp, THR, 2.0, 5.0)
        s = flat_stats(b)
        if s is None: continue
        print(f"  {cp:<6} {s['n']:>5} {s['yield']*100:>+6.1f}% {s['ann_sh']:>10.2f}")
