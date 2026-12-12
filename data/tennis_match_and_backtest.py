"""
Tennis: match Betfair timeline to tennis-data, then explore price differences.
===================================================================
Match key: match date + both players' (surname + first initial).
  tennis-data:  "Karatsev A."  -> surname 'karatsev', initial 'a'
  Betfair name: "Aslan Karatsev" -> surname 'karatsev', initial 'a'

The checkpoint price is a last trade. Availability of the bookmaker quote
at the same time needs separate verification.
"""

import os
import glob
import re
import unicodedata
import warnings
import zipfile
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TL_CSV = os.path.join(BASE, "data/tennis/tennis_betfair_timeline.csv")
COMMISSION = 0.02
# tennis markets open ~8h before start (median), so the comparison
# window is later than football — include the closer checkpoints.
CP_KEYS = ["12h", "8h", "4h", "2h", "1h"]


def strip_accents(s):
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def td_key(name):
    """tennis-data 'Surname F.' (may be multi-word surname) -> (surname_tokens, initial)."""
    if not isinstance(name, str):
        return None
    s = strip_accents(name.strip().lower())
    m = re.match(r"^(.*?)\s+([a-z])\.?\s*$", s)
    if not m:
        return None
    surname = re.sub(r"[^a-z ]", "", m.group(1)).strip()
    return (surname, m.group(2)) if surname else None


def bf_key(name):
    """Betfair 'Firstname Surname' -> (surname_tokens, first initial)."""
    if not isinstance(name, str):
        return None
    s = strip_accents(name.strip().lower())
    s = re.sub(r"[^a-z ]", " ", s)
    parts = s.split()
    if len(parts) < 2:
        return None
    initial = parts[0][0]
    surname = " ".join(parts[1:])
    return (surname, initial)


def keys_match(td, bf):
    """Loose surname match: one surname string contains the other; initials equal."""
    if td is None or bf is None:
        return False
    if td[1] != bf[1]:
        return False
    a, b = td[0], bf[0]
    return a == b or a in b or b in a or a.split()[-1] == b.split()[-1]


def load_pinnacle():
    rows = []
    for f in sorted(glob.glob(os.path.join(BASE, "data/tennis/*.xlsx"))):
        tour = "ATP" if os.path.basename(f).startswith("atp") else "WTA"
        if not zipfile.is_zipfile(f):
            warnings.warn(f"Skipping invalid workbook {os.path.basename(f)}", stacklevel=2)
            continue
        df = pd.read_excel(f)
        df["tour"] = tour
        rows.append(df)
    if not rows:
        raise ValueError("No readable tennis workbooks")
    p = pd.concat(rows, ignore_index=True)
    p["date"] = pd.to_datetime(p["Date"], errors="coerce").dt.date
    return p


def build_matched():
    tl = pd.read_csv(TL_CSV, dtype={"market_id": str}, low_memory=False)
    tl["ko_date"] = pd.to_datetime(tl["kickoff"], utc=True, errors="coerce").dt.date
    # index Betfair markets by date
    from collections import defaultdict
    by_date = defaultdict(list)
    for row in tl.to_dict("records"):
        by_date[row["ko_date"]].append(row)

    pin = load_pinnacle()
    matched = []
    for _, pr in pin.iterrows():
        cmt = pr.get("Comment")
        if isinstance(cmt, str) and cmt in ("Walkover", "Awarded"):
            continue
        d = pr["date"]
        wk, lk = td_key(pr.get("Winner")), td_key(pr.get("Loser"))
        if wk is None or lk is None:
            continue
        # search Betfair markets on date ±1
        cands = []
        import datetime as _dt
        for delta in (0, 1, -1):
            dd = d + _dt.timedelta(days=delta)
            cands.extend(by_date.get(dd, []))
        hit = None
        for c in cands:
            k0, k1 = bf_key(c["r0_name"]), bf_key(c["r1_name"])
            # winner/loser must map to the two runners (either order)
            if (keys_match(wk, k0) and keys_match(lk, k1)):
                hit = (c, "0w")   # r0 = winner
                break
            if (keys_match(wk, k1) and keys_match(lk, k0)):
                hit = (c, "1w")   # r1 = winner
                break
        if hit is None:
            continue
        c, orient = hit
        win_pref = "r0" if orient == "0w" else "r1"
        los_pref = "r1" if orient == "0w" else "r0"
        rec = {"tour": pr["tour"], "date": d, "Comment": cmt,
               "Winner": pr.get("Winner"), "Loser": pr.get("Loser"),
               "PSW": pr.get("PSW"), "PSL": pr.get("PSL"),
               "Tournament": pr.get("Tournament"),
               "Series": pr.get("Series") if pr["tour"] == "ATP" else pr.get("Tier"),
               "kickoff": c["kickoff"], "market_id": c["market_id"]}
        for cp in CP_KEYS:
            rec[f"win_{cp}"] = c[f"{win_pref}_{cp}"]
            rec[f"los_{cp}"] = c[f"{los_pref}_{cp}"]
        matched.append(rec)
    return pd.DataFrame(matched), len(pin)


def to_f(v):
    try: return float(v)
    except: return np.nan


def backtest(mdf, cp, threshold, odds_lo, odds_hi, lay="dog"):
    """Flat £10 lay of favourite/underdog at checkpoint cp, entry-odds in [lo,hi)."""
    rets = []
    for _, r in mdf.iterrows():
        psw, psl = to_f(r["PSW"]), to_f(r["PSL"])
        win_px, los_px = to_f(r[f"win_{cp}"]), to_f(r[f"los_{cp}"])
        if psw == psl or not np.isfinite([psw, psl, win_px, los_px]).all(): continue
        if any(x <= 1.0 for x in [psw, psl, win_px, los_px]): continue
        w_is_fav = psw < psl
        # choose side to lay
        if lay == "dog":
            side_is_winner = (not w_is_fav)     # underdog = the non-favourite
        else:
            side_is_winner = w_is_fav
        # side's pre-match Pinnacle price + Betfair entry price
        if side_is_winner:
            ps, entry, ps_o = psw, win_px, psl
        else:
            ps, entry, ps_o = psl, los_px, psw
        if not (odds_lo <= entry < odds_hi): continue
        if ps / entry <= threshold: continue
        p = (1/ps) / ((1/ps) + (1/ps_o))
        if (1-p) - (p*(entry-1))/(1-COMMISSION) <= 0: continue
        won_lay = not side_is_winner
        rets.append((10*(1-COMMISSION) if won_lay else -10*(entry-1)) / 10)
    if len(rets) < 20:
        return None
    a = np.array(rets)
    return a.mean(), len(a), (a.mean()/a.std() if a.std() > 0 else 0)


if __name__ == "__main__":
    mdf, n_pin = build_matched()
    print(f"Pinnacle matches: {n_pin}")
    print(f"Matched to Betfair timeline: {len(mdf)}")
    if len(mdf):
        print(f"  by tour: {mdf['tour'].value_counts().to_dict()}")
        print(f"  date range: {mdf['date'].min()} → {mdf['date'].max()}")

    if mdf.empty:
        raise SystemExit("No matches found. Leaving existing output unchanged.")
    mdf.to_csv(os.path.join(BASE, "data/tennis/tennis_matched.csv"), index=False)

    print(f"\nBetfair last-trade sensitivity | flat £10 | 2% comm")
    print("Lay UNDERDOG, by odds bucket & checkpoint (check Pinnacle availability separately)")
    print("=" * 92)
    buckets = [(1.5, 2.0), (2.0, 3.0), (3.0, 5.0), (5.0, 100)]
    for thr in [1.02, 1.03]:
        print(f"\n threshold {thr}:")
        print(f"  {'odds bucket':<14} " + "".join(f"{cp:>20}" for cp in CP_KEYS))
        for lo, hi in buckets:
            cells = []
            for cp in CP_KEYS:
                res = backtest(mdf, cp, thr, lo, hi, lay="dog")
                cells.append(f"{'·':>20}" if res is None
                             else f"{res[0]*100:>+7.1f}%/{res[1]:<4}S{res[2]:>4.2f}")
            print(f"  dog {lo:>4}-{hi:<6} " + "".join(cells))
