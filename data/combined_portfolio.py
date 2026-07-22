"""
Combined portfolio — football + tennis on one shared bank.
==========================================================
Both validated edges, run against a single bank over the overlapping window
where both have real timestamped Betfair data (2022-2024):

  Football: 5 lower leagues, best-per-league side, honest T-12h, threshold 1.03
  Tennis:   lay underdog odds 2.0-3.0, T-8h, threshold 1.02

Reports each alone vs combined — yield, annualised Sharpe, max drawdown, and the
monthly-return correlation (the diversification test). Flat £10 for edge; ¹⁄₃-Kelly
shared bank for growth/drawdown.
"""

import os
import sys
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "data"))

COMMISSION = 0.02; KELLY = 1/3; START = 2000.0; MIN_STAKE = 2.0
WINDOW = (2022, 2024)


def football_events():
    import honest_backtest as hb
    px = hb.build_px()
    evs = hb.collect(px, "12h", 0)          # honest lookahead-free, raw LTP
    out = []
    for e in evs:
        d = pd.to_datetime(e["date"])
        if WINDOW[0] <= d.year <= WINDOW[1]:
            out.append({"date": d, "sport": "football", "fkl": e["fkl"],
                        "L": e["L"], "won": e["won"]})
    return out


def tennis_events():
    import tennis_wf_stats as tw
    mdf = pd.read_csv(os.path.join(BASE, "data/tennis/tennis_matched.csv"), low_memory=False)
    b = tw.bets(mdf)                         # dog 2.0-3.0, T-8h
    out = []
    for _, r in b.iterrows():
        d = pd.to_datetime(r["date"])
        if WINDOW[0] <= d.year <= WINDOW[1]:
            p, L = r["p"], r["odds"]
            fkl = (1-p) - (p*(L-1))/(1-COMMISSION)
            out.append({"date": d, "sport": "tennis", "fkl": fkl,
                        "L": L, "won": bool(r["won_lay"])})
    return out


def flat_series(evs):
    evs = sorted(evs, key=lambda e: e["date"])
    recs = []
    for e in evs:
        pnl = 10*(1-COMMISSION) if e["won"] else -10*(e["L"]-1)
        recs.append({"date": e["date"], "ret": pnl/10, "pnl": pnl, "stake": 10})
    return pd.DataFrame(recs)


def kelly_series(evs):
    evs = sorted(evs, key=lambda e: e["date"])
    bank = START; recs = []
    for e in evs:
        fkl, L = e["fkl"], e["L"]
        stake = KELLY*fkl*bank/(L-1) if fkl > 0 else 0
        if stake < MIN_STAKE:
            recs.append({"date": e["date"], "bank": bank}); continue
        bank += stake*(1-COMMISSION) if e["won"] else -stake*(L-1)
        recs.append({"date": e["date"], "bank": bank})
    return pd.DataFrame(recs)


def summarise(name, evs):
    f = flat_series(evs)
    yrs = max((f["date"].max()-f["date"].min()).days/365.25, 0.1)
    ret = f["ret"]
    ann = ret.mean()/ret.std()*np.sqrt(len(f)/yrs) if ret.std() > 0 else 0
    k = kelly_series(evs)
    banks = k["bank"].values; peak = np.maximum.accumulate(banks)
    mdd = ((banks-peak)/peak).min()
    return {"name": name, "n": len(f), "yield": ret.mean(), "ann": ann,
            "mdd": mdd, "kfinal": banks[-1], "flat_pnl": f["pnl"].sum()}


def monthly_returns(evs):
    f = flat_series(evs)
    f["m"] = f["date"].dt.to_period("M")
    return f.groupby("m")["pnl"].sum()


if __name__ == "__main__":
    print("Loading football events (this rebuilds the fixture dataset)...", flush=True)
    fb = football_events()
    print(f"  football bets 2022-2024: {len(fb)}")
    tn = tennis_events()
    print(f"  tennis bets 2022-2024:   {len(tn)}")
    combined = fb + tn

    print(f"\nCOMBINED PORTFOLIO — football + tennis | one shared bank | 2022-2024")
    print(f"Football: 5 leagues, honest T-12h, thr 1.03 | Tennis: dog 2.0-3.0, T-8h, thr 1.02")
    print("=" * 92)
    print(f"  {'Strategy':<20} {'Bets':>5} {'Yield':>7} {'AnnSharpe':>10} {'MaxDD(Kelly)':>13} {'KellyEnd':>10} {'FlatP&L':>9}")
    print("  " + "-"*88)
    for name, evs in [("Football alone", fb), ("Tennis alone", tn), ("COMBINED", combined)]:
        s = summarise(name, evs)
        print(f"  {s['name']:<20} {s['n']:>5} {s['yield']*100:>+6.1f}% {s['ann']:>10.2f} "
              f"{s['mdd']*100:>+12.1f}% £{s['kfinal']:>8,.0f} £{s['flat_pnl']:>7,.0f}")

    # Diversification: correlation of monthly P&L
    mf, mt = monthly_returns(fb), monthly_returns(tn)
    aligned = pd.concat([mf.rename("fb"), mt.rename("tn")], axis=1).dropna()
    if len(aligned) > 3:
        corr = aligned["fb"].corr(aligned["tn"])
        print(f"\n  Monthly-P&L correlation (football vs tennis): {corr:+.3f}")
        print(f"  ({len(aligned)} overlapping months — near-zero/negative = good diversification)")

    # Combined annualised Sharpe vs weighted-average of the two (diversification gain)
    sf = summarise("f", fb); st = summarise("t", tn); sc = summarise("c", combined)
    avg_ann = (sf["ann"]*sf["n"] + st["ann"]*st["n"]) / (sf["n"]+st["n"])
    print(f"\n  Bet-weighted avg standalone AnnSharpe: {avg_ann:.2f}")
    print(f"  Combined AnnSharpe:                    {sc['ann']:.2f}")
    print(f"  Diversification gain: {sc['ann']-avg_ann:+.2f} Sharpe")
