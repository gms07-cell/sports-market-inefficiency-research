"""
Tennis walk-forward — the decisive out-of-sample test.
=======================================================
Select the underdog-lay odds band on 2022-2023, evaluate BLIND on 2024.
Also reports per-year stats for all three years (2022/2023/2024) so we can see
whether the edge is stable year-to-year (the test the football top leagues failed).

Uses the matched dataset (Pinnacle × real timestamped Betfair) for all years now
that 2022-2023 Betfair data is parsed. Entry T-8h (lookahead-free, good coverage),
threshold 1.02, flat £10, 2% commission.
"""

import os
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMISSION = 0.02
CP = "8h"
THR = 1.02
TRAIN_YEARS = [2022, 2023]
TEST_YEAR = 2024
CANDIDATE_BANDS = [(1.5, 2.0), (2.0, 3.0), (3.0, 5.0), (2.0, 5.0), (2.0, 4.0), (2.5, 4.5)]


def to_f(v):
    try: return float(v)
    except: return np.nan


def bets_for(mdf, lo, hi):
    rows = []
    for _, r in mdf.iterrows():
        psw, psl = to_f(r["PSW"]), to_f(r["PSL"])
        if np.isnan(psw) or np.isnan(psl): continue
        w_is_fav = psw < psl
        dog_is_winner = not w_is_fav
        ps   = psl if w_is_fav else psw
        ps_o = psw if w_is_fav else psl
        entry = to_f(r[f"los_{CP}"]) if w_is_fav else to_f(r[f"win_{CP}"])
        if any(np.isnan(x) for x in [ps, ps_o, entry]): continue
        if any(x <= 1.0 for x in [psw, psl, ps, ps_o, entry]): continue
        if not (lo <= entry < hi): continue
        if ps / entry <= THR: continue
        p = (1/ps) / ((1/ps) + (1/ps_o))
        if (1-p) - (p*(entry-1))/(1-COMMISSION) <= 0: continue
        rows.append({"year": pd.to_datetime(r["date"]).year,
                     "odds": entry, "won_lay": (not dog_is_winner)})
    return pd.DataFrame(rows)


def stats(b):
    if len(b) < 15: return None
    ret = np.where(b["won_lay"], (1-COMMISSION), -(b["odds"]-1))
    sh = ret.mean()/ret.std() if ret.std() > 0 else 0
    return {"n": len(b), "yield": ret.mean(), "win": b["won_lay"].mean(),
            "sh_bet": sh, "ann_sh": sh*np.sqrt(len(b))}


if __name__ == "__main__":
    mdf = pd.read_csv(os.path.join(BASE, "data/tennis/tennis_matched.csv"), low_memory=False)
    mdf["year"] = pd.to_datetime(mdf["date"]).dt.year
    print(f"Matched rows: {len(mdf)} | by year: {mdf['year'].value_counts().sort_index().to_dict()}")

    # 1) Per-band, per-year (is the edge stable across years?)
    print(f"\nPER-YEAR YIELD by candidate band (lay underdog, T-{CP}, thr {THR}, flat £10):")
    print(f"  {'Band':<12} " + "".join(f"{y:>16}" for y in [2022, 2023, 2024]))
    for lo, hi in CANDIDATE_BANDS:
        b = bets_for(mdf, lo, hi)
        cells = []
        for y in [2022, 2023, 2024]:
            s = stats(b[b["year"] == y])
            cells.append(f"{'·':>16}" if s is None
                         else f"{s['yield']*100:>+6.1f}%/{s['n']:<4}")
        print(f"  dog {lo}-{hi:<6} " + "".join(cells))

    # 2) Walk-forward: pick best band on 2022-2023 by Sharpe, test on 2024
    print(f"\nWALK-FORWARD — select band on {TRAIN_YEARS} (by per-bet Sharpe), test blind on {TEST_YEAR}:")
    train = mdf[mdf["year"].isin(TRAIN_YEARS)]
    best_band, best_sh = None, -99
    print(f"  In-sample ({TRAIN_YEARS}):")
    for lo, hi in CANDIDATE_BANDS:
        s = stats(bets_for(train, lo, hi))
        if s is None: continue
        tag = ""
        if s["sh_bet"] > best_sh:
            best_sh, best_band = s["sh_bet"], (lo, hi); tag = ""
        print(f"    dog {lo}-{hi:<6} yield {s['yield']*100:>+6.1f}%  n={s['n']:<4} "
              f"Sharpe/bet {s['sh_bet']:.3f}")
    print(f"  -> chosen band: dog {best_band[0]}-{best_band[1]}")

    test = mdf[mdf["year"] == TEST_YEAR]
    s_oos = stats(bets_for(test, best_band[0], best_band[1]))
    print(f"\n  OUT-OF-SAMPLE ({TEST_YEAR}), band dog {best_band[0]}-{best_band[1]}:")
    if s_oos:
        print(f"    yield {s_oos['yield']*100:+.1f}%  n={s_oos['n']}  win {s_oos['win']*100:.0f}%  "
              f"per-bet Sharpe {s_oos['sh_bet']:.3f}  ann Sharpe {s_oos['ann_sh']:.2f}")
        verdict = "HOLDS ✅" if s_oos["yield"] > 0.02 else ("MARGINAL" if s_oos["yield"] > 0 else "FAILS ❌")
        print(f"    verdict: {verdict}")

    # 3) reverse check: select on 2024, test on 2022-2023 (symmetry)
    print(f"\n  Reverse (select on 2024, test on {TRAIN_YEARS}):")
    best_b2, best_s2 = None, -99
    for lo, hi in CANDIDATE_BANDS:
        s = stats(bets_for(test, lo, hi))
        if s and s["sh_bet"] > best_s2:
            best_s2, best_b2 = s["sh_bet"], (lo, hi)
    s_rev = stats(bets_for(train, best_b2[0], best_b2[1]))
    if s_rev:
        print(f"    chosen dog {best_b2[0]}-{best_b2[1]} -> {TRAIN_YEARS}: "
              f"yield {s_rev['yield']*100:+.1f}%  n={s_rev['n']}  ann Sharpe {s_rev['ann_sh']:.2f}")
