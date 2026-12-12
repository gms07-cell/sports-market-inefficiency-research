"""Descriptive football and fixed-band tennis results using last-trade proxies."""
import argparse
import os
import numpy as np
import pandas as pd

if __package__:
    from . import eu_league_validate as eu, tennis_wf_stats as tw
    from .portfolio_bank import kelly_bank
else:
    import eu_league_validate as eu
    import tennis_wf_stats as tw
    from portfolio_bank import kelly_bank

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMM = 0.02
THR_F = 1.02; CP = "12h"

# Exploratory subset selected after reviewing results. SP2 cut (near-zero edge), E2 parked (2023-25 half went negative)
FOOTBALL = [("T1","A","Super Lig"),("I2","H","Serie B"),("E3","A","League 2"),
            ("N1","D","Eredivisie"),("P1","A","Primeira Liga")]
SIDE = {"H":"LayHome","D":"LayDraw","A":"LayAway"}


def football_events(matches, tl_idx):
    per = {}; allev = []
    for div, side, nm in FOOTBALL:
        df = eu.build(div, side, matches, tl_idx)
        if df.empty:
            per[f"{div} {SIDE[side]}"] = []
            continue
        evs = []
        for _, r in df.dropna(subset=[f"ltp_{CP}"]).iterrows():
            L = r[f"ltp_{CP}"]
            if L <= 1.0 or r["psco"]/L <= THR_F: continue
            ov = 1/r["psco"]+1/r["pso1"]+1/r["pso2"]; p = (1/r["psco"])/ov
            fkl = (1-p)-(p*(L-1))/(1-COMM)
            if fkl <= 0: continue
            evs.append({"date":pd.to_datetime(r["date"]),"grp":f"{div} {SIDE[side]}",
                        "kickoff": pd.to_datetime(r["kickoff_ms"], unit="ms", utc=True),
                        "hours_before": 12, "p":p,"L":L,"fkl":fkl,"won":(r["ftr"]!=r["outcome"])})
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
                    "kickoff": r["kickoff"], "hours_before": 8,
                    "p":p,"L":L,"fkl":fkl,"won":bool(r["won_lay"])})
    return evs


def flat(evs):
    if not evs: return None
    ret = np.array([(1-COMM) if e["won"] else -(e["L"]-1) for e in evs])
    d = pd.to_datetime([e["date"] for e in evs]); yrs = d.max().year - d.min().year + 1
    sh = ret.mean()/ret.std() if np.ptp(ret)>0 else 0
    return {"n":len(evs),"yield":ret.mean(),"win":np.mean([e["won"] for e in evs]),
            "ann":sh*np.sqrt(len(evs)/yrs),"flatpnl":ret.sum()*10}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settlement-hours", type=float,
                        help="Model settlement this many hours after scheduled start")
    args = parser.parse_args()
    inputs = ["data/matching/football_to_betfair_matches.csv",
              "data/basic_ltp_timeline.csv", "data/tennis/tennis_matched.csv"]
    missing = [path for path in inputs if not os.path.isfile(os.path.join(BASE, path))]
    if missing:
        parser.error("Missing " + ", ".join(missing) + ". See data/README.md.")
    matches = pd.read_csv(os.path.join(BASE, inputs[0]), dtype={"betfair_market_id": str},
                          low_memory=False)
    matches["date"] = pd.to_datetime(matches["date"], errors="coerce")
    tl = pd.read_csv(os.path.join(BASE, inputs[1]), dtype={"market_id": str}, low_memory=False)
    football, groups = football_events(matches, tl.set_index("market_id").to_dict("index"))
    tennis = tennis_events()
    groups["Tennis dog 2-3"] = tennis
    all_events = football + tennis
    print(f"{len(FOOTBALL)} football leagues configured + fixed tennis band [2, 3)")
    print("Exploratory, assumed fills at last trade, 2% commission, flat £10 stakes")
    print("Sharpe uses bets per calendar year. It is sensitive to correlated bets.")
    for name, events in [*groups.items(), ("Combined", all_events)]:
        result = flat(events)
        if result is None:
            print(f"{name}: no qualifying rows, check inputs")
            continue
        print(f"{name:20} n={result['n']:5} | yield {result['yield']:+.1%} | "
              f"frequency-adjusted Sharpe {result['ann']:.2f} | £{result['flatpnl']:,.0f}")

    if args.settlement_hours is not None and all_events:
        print(f"Scenario only. Settlement assumed {args.settlement_hours:g} hours after start.")
        for cap in [None, 200]:
            result = kelly_bank(all_events, cap, settlement_hours=args.settlement_hours)
            print(f"Cap {cap} | fills {result['filled']} | final £{result['final']:,.2f} | "
                  f"settled drawdown {result['mdd']:.1%}")
        by_year = {}
        for when, balance in result["banks"]:
            by_year[when.year] = balance
        for year, balance in by_year.items():
            print(f"{year} closing balance with £200 stake cap: £{balance:,.2f}")
