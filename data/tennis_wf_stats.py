"""Fixed-band sensitivity analysis. See tennis_walkforward.py for band selection."""
import os
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMISSION = 0.02
CP = "8h"; THR = 1.02; LO, HI = 2.0, 3.0


def to_f(v):
    try: return float(v)
    except: return np.nan


def bets(mdf, lo=LO, hi=HI):
    rows = []
    for _, r in mdf.iterrows():
        psw, psl = to_f(r["PSW"]), to_f(r["PSL"])
        if not np.isfinite([psw, psl]).all() or psw == psl: continue
        w_is_fav = psw < psl
        dog_won = not w_is_fav
        ps = psl if w_is_fav else psw
        ps_o = psw if w_is_fav else psl
        entry = to_f(r[f"los_{CP}"]) if w_is_fav else to_f(r[f"win_{CP}"])
        if any(np.isnan(x) for x in [ps, ps_o, entry]): continue
        if any(x <= 1.0 for x in [psw, psl, ps, ps_o, entry]): continue
        if not (lo <= entry < hi): continue
        if ps / entry <= THR: continue
        p = (1/ps) / ((1/ps) + (1/ps_o))
        if (1-p) - (p*(entry-1))/(1-COMMISSION) <= 0: continue
        rows.append({"date": pd.to_datetime(r["date"]), "year": pd.to_datetime(r["date"]).year,
                     "tour": r.get("tour"), "kickoff": r.get("kickoff"), "odds": entry, "p": p, "won_lay": (not dog_won)})
    return pd.DataFrame(rows, columns=["date", "year", "tour", "kickoff", "odds", "p", "won_lay"])


def flat(b):
    """Flat stakes, annualised by average bets per calendar year in the sample."""
    if b.empty:
        return None
    ret = np.where(b["won_lay"], 1 - COMMISSION, -(b["odds"] - 1))
    sh = ret.mean() / ret.std() if np.ptp(ret) > 0 else 0
    years = b["year"].max() - b["year"].min() + 1
    return dict(n=len(b), y=ret.mean(), win=b["won_lay"].mean(), odds=b["odds"].mean(),
                shb=sh, ann=sh*np.sqrt(len(b)/years), profit=ret.sum()*10)


if __name__ == "__main__":
    path = os.path.join(BASE, "data/tennis/tennis_matched.csv")
    if not os.path.exists(path):
        raise SystemExit("Missing tennis_matched.csv. See data/README.md for the input files.")
    b = bets(pd.read_csv(path, low_memory=False))
    b = b[b["year"].isin([2022, 2023, 2024])]
    print(f"Fixed band [{LO}, {HI}), {CP} before start, assumed fills at last trade")
    print("Descriptive results only. See tennis_walkforward.py for the selected band.")
    for label, group in [*b.groupby("year"), ("All", b)]:
        s = flat(group)
        if s is not None:
            print(f"{label} | n={s['n']} | yield {s['y']:+.1%} | "
                  f"per-bet Sharpe {s['shb']:.3f} | frequency-adjusted {s['ann']:.2f}")
    if b.empty:
        print("No qualifying observations.")
    else:
        for tour, group in b.groupby("tour"):
            result = flat(group)
            print(f"{tour} | n={result['n']} | yield {result['y']:+.1%}")
        quarters = [flat(g)["y"] for _, g in b.groupby(b["date"].dt.to_period("Q")) if len(g) >= 10]
        print(f"Positive quarters (at least 10 bets): {sum(y > 0 for y in quarters)}/{len(quarters)}")
