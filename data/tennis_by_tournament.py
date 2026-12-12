"""
Tennis backtest broken down BY TOURNAMENT / TIER, year on year.
================================================================
Fixed band: lay underdog, Betfair price in [2.0,3.0), entry T-8h,
threshold 1.02, flat £10, 2% commission. Same method as tennis_wf_stats.py,
sliced by Tournament and by Series/Tier instead of aggregated.

Answers: which tournaments/tiers actually carry the edge reliably, vs which
are noise riding on the aggregate number.
"""
import os
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMISSION = 0.02
CP = "8h"
THR = 1.02
LO, HI = 2.0, 3.0
YEARS = [2019, 2020, 2021, 2022, 2023, 2024]

TIER_MAP = {
    "Grand Slam": "Slam",
    "Masters 1000": "Masters/1000", "WTA1000": "Masters/1000",
    "ATP500": "500", "WTA500": "500", "Premier": "500",
    "ATP250": "250", "WTA250": "250", "International": "250",
    "Masters Cup": "Finals", "Tour Championships": "Finals",
}


def to_f(v):
    try: return float(v)
    except: return np.nan


def tier_bucket(s):
    if s in TIER_MAP:
        return TIER_MAP[s]
    if isinstance(s, str) and s.startswith("WTA"):
        return "250"   # typo'd point-total rows (WTA251 etc.)
    return "Other"


def bets(df):
    rows = []
    for _, r in df.iterrows():
        psw, psl = to_f(r["PSW"]), to_f(r["PSL"])
        if np.isnan(psw) or np.isnan(psl):
            continue
        if psw == psl:
            continue
        w_is_fav = psw < psl
        dog_won = not w_is_fav
        ps = psl if w_is_fav else psw
        ps_o = psw if w_is_fav else psl
        entry = to_f(r[f"los_{CP}"]) if w_is_fav else to_f(r[f"win_{CP}"])
        if any(np.isnan(x) for x in [ps, ps_o, entry]):
            continue
        if any(x <= 1.0 for x in [psw, psl, ps, ps_o, entry]):
            continue
        if not (LO <= entry < HI):
            continue
        if ps / entry <= THR:
            continue
        p = (1 / ps) / ((1 / ps) + (1 / ps_o))
        if (1 - p) - (p * (entry - 1)) / (1 - COMMISSION) <= 0:
            continue
        rows.append({"year": pd.to_datetime(r["date"]).year, "odds": entry,
                     "won_lay": (not dog_won), "tour": r["tour"],
                     "tournament": r.get("Tournament"), "tier": tier_bucket(r.get("Series"))})
    return pd.DataFrame(rows)


def stats(g):
    if len(g) < 8:
        return None
    ret = np.where(g["won_lay"], 1 - COMMISSION, -(g["odds"] - 1))
    sh = ret.mean() / ret.std() if ret.std() > 0 else 0
    return {"n": len(g), "yield": ret.mean() * 100, "win": g["won_lay"].mean() * 100, "sh": sh}


def yr_row(g, years=YEARS):
    cells = []
    pos = tot = 0
    for y in years:
        gy = g[g["year"] == y]
        s = stats(gy)
        if s is None:
            cells.append("   ·   ")
        else:
            tot += 1
            pos += s["yield"] > 0
            cells.append(f"{s['yield']:>+5.0f}%{'✅' if s['yield']>0 else '❌'}")
    return cells, pos, tot


if __name__ == "__main__":
    mdf = pd.read_csv(os.path.join(BASE, "data/tennis/tennis_matched.csv"), low_memory=False)
    b = bets(mdf)
    b = b[b["year"].isin(YEARS)]
    print(f"Total qualifying bets (dog {LO}-{HI}, T-{CP}, thr {THR}): {len(b)}")

    # ── 1) By TIER (the reliable, high-sample view) ──────────────────────────
    print(f"\n{'='*118}")
    print("BY TIER — year-on-year yield (flat £10, 2% comm)")
    print("="*118)
    hdr = "".join(f"{y:>9}" for y in YEARS)
    print(f"  {'Tier':<16}{'Overall':>10}{'n':>6}{'Sharpe':>7}  {hdr}   Yrs+")
    print("  " + "-"*112)
    tier_order = ["Slam", "Masters/1000", "500", "250", "Finals", "Other"]
    for tier in tier_order:
        g = b[b["tier"] == tier]
        s = stats(g)
        if s is None:
            continue
        cells, pos, tot = yr_row(g)
        print(f"  {tier:<16}{s['yield']:>+9.1f}%{s['n']:>6}{s['sh']:>7.3f}  "
              + "".join(cells) + f"   {pos}/{tot}")

    # ── 2) By TIER x TOUR (ATP vs WTA within each tier) ───────────────────────
    print(f"\n{'='*118}")
    print("BY TIER x TOUR")
    print("="*118)
    print(f"  {'Tier':<10}{'Tour':<6}{'Overall':>10}{'n':>6}{'Sharpe':>7}  {hdr}   Yrs+")
    print("  " + "-"*112)
    for tier in tier_order:
        for tour in ["ATP", "WTA"]:
            g = b[(b["tier"] == tier) & (b["tour"] == tour)]
            s = stats(g)
            if s is None:
                continue
            cells, pos, tot = yr_row(g)
            print(f"  {tier:<10}{tour:<6}{s['yield']:>+9.1f}%{s['n']:>6}{s['sh']:>7.3f}  "
                  + "".join(cells) + f"   {pos}/{tot}")

    # ── 3) By NAMED TOURNAMENT (recurring events, ranked by sample size) ──────
    print(f"\n{'='*118}")
    print("BY NAMED TOURNAMENT (min 25 bets total) — ranked by overall yield")
    print("="*118)
    print(f"  {'Tournament':<28}{'Tour':<6}{'Overall':>10}{'n':>6}{'Sharpe':>7}  {hdr}   Yrs+")
    print("  " + "-"*112)
    results = []
    for (tname, tour), g in b.groupby(["tournament", "tour"]):
        s = stats(g)
        if s is None or s["n"] < 25:
            continue
        cells, pos, tot = yr_row(g)
        results.append((s["yield"], tname, tour, s, cells, pos, tot))
    for yld, tname, tour, s, cells, pos, tot in sorted(results, key=lambda x: -x[0]):
        print(f"  {tname[:27]:<28}{tour:<6}{s['yield']:>+9.1f}%{s['n']:>6}{s['sh']:>7.3f}  "
              + "".join(cells) + f"   {pos}/{tot}")
