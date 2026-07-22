"""
Tennis walk-forward — full stats table for the validated band (dog 2.0-3.0).
Real timestamped Betfair 2022-2024 x Pinnacle. Entry T-8h, threshold 1.02, 2% comm.
"""
import os
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMISSION = 0.02; KELLY = 1/3; START = 2000.0; MIN_STAKE = 2.0
CP = "8h"; THR = 1.02; LO, HI = 2.0, 3.0


def to_f(v):
    try: return float(v)
    except: return np.nan


def bets(mdf):
    rows = []
    for _, r in mdf.iterrows():
        psw, psl = to_f(r["PSW"]), to_f(r["PSL"])
        if np.isnan(psw) or np.isnan(psl): continue
        w_is_fav = psw < psl
        dog_won = not w_is_fav
        ps = psl if w_is_fav else psw
        ps_o = psw if w_is_fav else psl
        entry = to_f(r[f"los_{CP}"]) if w_is_fav else to_f(r[f"win_{CP}"])
        if any(np.isnan(x) for x in [ps, ps_o, entry]): continue
        if any(x <= 1.0 for x in [psw, psl, ps, ps_o, entry]): continue
        if not (LO <= entry < HI): continue
        if ps / entry <= THR: continue
        p = (1/ps) / ((1/ps) + (1/ps_o))
        if (1-p) - (p*(entry-1))/(1-COMMISSION) <= 0: continue
        rows.append({"date": pd.to_datetime(r["date"]), "year": pd.to_datetime(r["date"]).year,
                     "odds": entry, "p": p, "won_lay": (not dog_won)})
    return pd.DataFrame(rows)


def flat(b):
    ret = np.where(b["won_lay"], 1-COMMISSION, -(b["odds"]-1))
    sh = ret.mean()/ret.std() if ret.std() > 0 else 0
    return dict(n=len(b), y=ret.mean(), win=b["won_lay"].mean(), odds=b["odds"].mean(),
                shb=sh, ann=sh*np.sqrt(len(b)), profit=ret.sum()*10)


def kelly(b):
    b = b.sort_values("date"); bank = START; banks = []
    for _, r in b.iterrows():
        fkl = (1-r["p"]) - (r["p"]*(r["odds"]-1))/(1-COMMISSION)
        stake = KELLY*fkl*bank/(r["odds"]-1) if fkl > 0 else 0
        if stake >= MIN_STAKE:
            bank += stake*(1-COMMISSION) if r["won_lay"] else -stake*(r["odds"]-1)
        banks.append(bank)
    banks = np.array(banks); peak = np.maximum.accumulate(banks)
    return dict(final=bank, mdd=((banks-peak)/peak).min() if len(banks) else 0)


if __name__ == "__main__":
    mdf = pd.read_csv(os.path.join(BASE, "data/tennis/tennis_matched.csv"), low_memory=False)
    mdf["year"] = pd.to_datetime(mdf["date"]).dt.year
    b = bets(mdf)
    b = b[b["year"].isin([2022, 2023, 2024])]

    print(f"TENNIS WALK-FORWARD STATS — LAY UNDERDOG odds {LO}-{HI} | T-{CP} | thr {THR} | 2% comm")
    print(f"Real timestamped Betfair 2022-2024 x Pinnacle | flat £10 & ¹⁄₃-Kelly (£2,000)")
    print("=" * 96)
    print(f"\n  {'Period':<14} {'Bets':>5} {'Yield':>7} {'Win%':>6} {'AvgOdds':>8} "
          f"{'Sh/bet':>7} {'AnnSh':>6} {'FlatP&L':>9} {'KellyEnd':>9} {'MaxDD':>7}")
    print("  " + "-"*90)
    for y in [2022, 2023, 2024]:
        g = b[b["year"] == y]; s = flat(g); k = kelly(g)
        print(f"  {y:<14} {s['n']:>5} {s['y']*100:>+6.1f}% {s['win']*100:>5.0f}% {s['odds']:>8.2f} "
              f"{s['shb']:>7.3f} {s['ann']:>6.2f} £{s['profit']:>7,.0f} £{k['final']:>7,.0f} {k['mdd']*100:>+6.1f}%")
    print("  " + "-"*90)
    s = flat(b); k = kelly(b)
    print(f"  {'ALL 3 YEARS':<14} {s['n']:>5} {s['y']*100:>+6.1f}% {s['win']*100:>5.0f}% {s['odds']:>8.2f} "
          f"{s['shb']:>7.3f} {s['ann']:>6.2f} £{s['profit']:>7,.0f} £{k['final']:>7,.0f} {k['mdd']*100:>+6.1f}%")

    # Walk-forward framing
    tr = b[b["year"].isin([2022, 2023])]; te = b[b["year"] == 2024]
    st, se = flat(tr), flat(te)
    print(f"\n  WALK-FORWARD (band fixed at {LO}-{HI}):")
    print(f"    In-sample 2022-23 : yield {st['y']*100:+.1f}%  n={st['n']}  ann Sharpe {st['ann']:.2f}")
    print(f"    Out-of-sample 2024: yield {se['y']*100:+.1f}%  n={se['n']}  ann Sharpe {se['ann']:.2f}")
    print(f"    → OOS holds in-sample level: {'YES' if se['y'] > 0.8*st['y'] else 'partial'}")

    # By tour
    print(f"\n  By tour (all 3 years):")
    for t in ["ATP", "WTA"]:
        gg = mdf[mdf["tour"] == t]
        bt = bets(gg); bt = bt[bt["year"].isin([2022,2023,2024])]
        if len(bt) < 15: continue
        s = flat(bt)
        print(f"    {t}: yield {s['y']*100:+.1f}%  n={s['n']}  win {s['win']*100:.0f}%  ann Sharpe {s['ann']:.2f}")

    # Half-year consistency
    print(f"\n  Half-year consistency:")
    b["half"] = pd.to_datetime(b["date"]).dt.to_period("Q").astype(str)
    pos = tot = 0
    for h, g in b.groupby(b["date"].dt.to_period("6M") if False else pd.to_datetime(b["date"]).dt.to_period("Q")):
        if len(g) < 10: continue
        ret = np.where(g["won_lay"], 1-COMMISSION, -(g["odds"]-1))
        tot += 1; pos += (ret.mean() > 0)
    print(f"    quarters positive: {pos}/{tot}")
