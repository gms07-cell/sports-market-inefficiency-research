"""
Full portfolio stats — 7 validated football leagues + tennis, £2,000 bank.
=========================================================================
Uniform honest method: football signal PS/ltp_12h > 1.02, lay validated side,
entry ltp_12h; tennis lay underdog 2.0-3.0 at T-8h. 2% commission.

Per-strategy flat-stake edge, then combined on a single ¹⁄₃-Kelly bank from £2,000
(uncapped + £200-capped) and year-by-year.
"""
import os, sys
import numpy as np, pandas as pd
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
import eu_league_validate as eu
import tennis_wf_stats as tw

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMM = 0.02; KELLY = 1/3; START = 2000.0; MIN_STAKE = 2.0
THR_F = 1.02; CP = "12h"

# deployable core: SP2 cut (near-zero edge), E2 parked (2023-25 half went negative)
FOOTBALL = [("T1","A","Super Lig"),("I2","H","Serie B"),("E3","A","League 2"),
            ("N1","D","Eredivisie"),("P1","A","Primeira Liga")]
SIDE = {"H":"LayHome","D":"LayDraw","A":"LayAway"}


def football_events(matches, tl_idx):
    per = {}; allev = []
    for div, side, nm in FOOTBALL:
        df = eu.build(div, side, matches, tl_idx)
        evs = []
        for _, r in df.dropna(subset=[f"ltp_{CP}"]).iterrows():
            L = r[f"ltp_{CP}"]
            if L <= 1.0 or r["psco"]/L <= THR_F: continue
            ov = 1/r["psco"]+1/r["pso1"]+1/r["pso2"]; p = (1/r["psco"])/ov
            fkl = (1-p)-(p*(L-1))/(1-COMM)
            if fkl <= 0: continue
            evs.append({"date":pd.to_datetime(r["date"]),"grp":f"{div} {SIDE[side]}",
                        "p":p,"L":L,"fkl":fkl,"won":(r["ftr"]!=r["outcome"])})
        per[f"{div} {SIDE[side]}"] = evs; allev += evs
    return allev, per


def tennis_events():
    mdf = pd.read_csv(os.path.join(BASE,"data/tennis/tennis_matched.csv"), low_memory=False)
    b = tw.bets(mdf)
    evs = []
    for _, r in b.iterrows():
        p, L = r["p"], r["odds"]
        fkl = (1-p)-(p*(L-1))/(1-COMM)
        if fkl <= 0: continue
        evs.append({"date":pd.to_datetime(r["date"]),"grp":"Tennis dog 2-3",
                    "p":p,"L":L,"fkl":fkl,"won":bool(r["won_lay"])})
    return evs


def flat(evs):
    if len(evs) < 15: return None
    ret = np.array([(1-COMM) if e["won"] else -(e["L"]-1) for e in evs])
    d = pd.to_datetime([e["date"] for e in evs]); yrs = max((d.max()-d.min()).days/365.25,.1)
    sh = ret.mean()/ret.std() if ret.std()>0 else 0
    return {"n":len(evs),"yield":ret.mean(),"win":np.mean([e["won"] for e in evs]),
            "ann":sh*np.sqrt(len(evs)/yrs),"flatpnl":ret.sum()*10}


def kelly_bank(evs, cap=None):
    evs = sorted(evs, key=lambda e:e["date"]); bank=START; banks=[]
    for e in evs:
        stake = KELLY*e["fkl"]*bank/(e["L"]-1) if e["fkl"]>0 else 0
        if cap: stake=min(stake,cap)
        if stake>=MIN_STAKE:
            bank += stake*(1-COMM) if e["won"] else -stake*(e["L"]-1)
        banks.append((e["date"],bank))
    b=np.array([x[1] for x in banks]); peak=np.maximum.accumulate(b)
    return {"final":bank,"mdd":((b-peak)/peak).min() if len(b) else 0,"banks":banks}


if __name__ == "__main__":
    matches = pd.read_csv(os.path.join(BASE,"data/matching/football_to_betfair_matches.csv"),low_memory=False)
    matches["betfair_market_id"]=matches["betfair_market_id"].astype(str)
    matches["date"]=pd.to_datetime(matches["date"],errors="coerce")
    tl = pd.read_csv(os.path.join(BASE,"data/basic_ltp_timeline.csv"),low_memory=False)
    tl["market_id"]=tl["market_id"].astype(str); tl_idx=tl.set_index("market_id").to_dict("index")

    fbev, per = football_events(matches, tl_idx)
    tnev = tennis_events()
    per["Tennis dog 2-3"] = tnev
    allev = fbev + tnev

    print("FULL PORTFOLIO — 7 football leagues + tennis | honest T-12h/8h | thr 1.02 | 2% comm")
    print("="*90)
    print(f"  {'Strategy':<20}{'Bets':>6}{'Yield':>8}{'Win%':>6}{'AnnSharpe':>11}{'FlatP&L(£10)':>13}")
    print("  "+"-"*84)
    for k in list(per):
        s = flat(per[k])
        if s: print(f"  {k:<20}{s['n']:>6}{s['yield']*100:>+7.1f}%{s['win']*100:>5.0f}%"
                     f"{s['ann']:>11.2f}{'£'+format(s['flatpnl'],',.0f'):>13}")
    print("  "+"-"*84)
    sc = flat(allev)
    print(f"  {'COMBINED':<20}{sc['n']:>6}{sc['yield']*100:>+7.1f}%{sc['win']*100:>5.0f}%"
          f"{sc['ann']:>11.2f}{'£'+format(sc['flatpnl'],',.0f'):>13}")

    print(f"\n  £2,000 START — combined single ¹⁄₃-Kelly bank:")
    for cap,lbl in [(None,"uncapped"),(200,"£200/bet cap")]:
        k = kelly_bank(allev, cap)
        print(f"    {lbl:<14} final £{k['final']:>10,.0f}   MaxDD {k['mdd']*100:>+6.1f}%")

    # year-by-year on the £200-capped bank
    k = kelly_bank(allev, 200)
    df = pd.DataFrame(k["banks"], columns=["date","bank"]); df["y"]=df["date"].dt.year
    print(f"\n  Year-by-year (combined, £200-cap Kelly, £2,000 start):")
    print(f"    {'Year':<6}{'Bets':>6}{'EOY Bank':>12}{'Yr Return':>11}")
    prev=START
    for y,g in df.groupby("y"):
        eoy=g["bank"].iloc[-1]; ret=(eoy-prev)/prev*100
        print(f"    {y:<6}{len(g):>6}{'£'+format(eoy,',.0f'):>12}{ret:>+10.0f}%")
        prev=eoy
