"""
PRO Tennis Depth — real sweepable liquidity for the underdog lay (INSIGHT ONLY).
===============================================================================
PRO-tier tennis (Apr-May 2016) has full depth (atl = available-to-lay = back money
we can lay into). We measure, for the moderate underdog (Betfair price 2-3):
  - best lay price and the £ sweepable within +5% of it, at each pre-match checkpoint
  - % of markets that could absorb £100 / £200 / £500

Restricted to MAIN-TOUR matches (matched to tennis-data 2016 ATP+WTA) to avoid
diluting with thin ITF/Challenger markets. This is a LOW estimate: sparse month,
early exchange years — today's liquidity is materially higher.
"""

import bz2, json, os, glob, re, unicodedata
from datetime import timedelta
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRO_DIR = os.path.join(BASE, "Pro Tennis Apr 2016")

CHECKPOINTS = [8, 4, 2, 1, 0.5, 10/60]      # hours before start
CP_LABELS = ["T-8h", "T-4h", "T-2h", "T-1h", "T-30m", "T-10m"]


def strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")

def td_surname(name):
    if not isinstance(name, str): return None
    s = strip_accents(name.strip().lower())
    m = re.match(r"^(.*?)\s+([a-z])\.?\s*$", s)
    if not m: return None
    return (re.sub(r"[^a-z ]", "", m.group(1)).strip(), m.group(2))

def bf_surname(name):
    if not isinstance(name, str): return None
    s = re.sub(r"[^a-z ]", " ", strip_accents(name.strip().lower())).split()
    if len(s) < 2: return None
    return (" ".join(s[1:]), s[0][0])

def kmatch(a, b):
    if a is None or b is None or a[1] != b[1]: return False
    return a[0] == b[0] or a[0] in b[0] or b[0] in a[0] or a[0].split()[-1] == b[0].split()[-1]


def load_maindraw_2016():
    rows = []
    for f in ["atp_2016.xlsx", "wta_2016.xlsx"]:
        d = pd.read_excel(os.path.join(BASE, "data/tennis", f))
        d["date"] = pd.to_datetime(d["Date"], errors="coerce").dt.date
        rows.append(d[["date", "Winner", "Loser"]])
    return pd.concat(rows, ignore_index=True)


def replay_depth(path, checkpoints_ms):
    """Return {cp_label: {rid: (best_lay, depth5pct)}} and runner (id,name) list."""
    try:
        with bz2.open(path, "rt") as f:
            lines = f.readlines()
    except Exception:
        return None, None
    runners = None
    atl = {}   # rid -> {price:size}
    snaps = {lbl: {} for lbl in CP_LABELS}
    cp_i = 0
    in_play = False

    def snapshot():
        out = {}
        for rid, book in atl.items():
            levels = sorted((p, s) for p, s in book.items() if s > 0)
            if not levels:
                out[rid] = (None, 0.0); continue
            best = levels[0][0]
            d5 = sum(s for p, s in levels if p <= best * 1.05)
            out[rid] = (best, round(d5, 2))
        return out

    for line in lines:
        try: msg = json.loads(line)
        except json.JSONDecodeError: continue
        if msg.get("op") != "mcm": continue
        pt = msg.get("pt", 0)
        while cp_i < len(checkpoints_ms) and pt > checkpoints_ms[cp_i]:
            snaps[CP_LABELS[cp_i]] = snapshot()
            cp_i += 1
        for mc in msg.get("mc", []):
            md = mc.get("marketDefinition")
            if md:
                if md.get("marketType") != "MATCH_ODDS": return None, None
                rs = md.get("runners", [])
                if len(rs) != 2: return None, None
                runners = [(r.get("id"), r.get("name")) for r in rs]
                if md.get("inPlay") or md.get("status") == "SUSPENDED":
                    in_play = True
            if mc.get("img"):
                atl.clear()
            for rc in mc.get("rc", []):
                rid = rc.get("id")
                if rid is None: continue
                if "atl" in rc:
                    d = atl.setdefault(rid, {})
                    for p, s in rc["atl"]:
                        if s == 0: d.pop(p, None)
                        else: d[p] = s
        if in_play: break
    while cp_i < len(checkpoints_ms):
        snaps[CP_LABELS[cp_i]] = snapshot(); cp_i += 1
    return snaps, runners


if __name__ == "__main__":
    md = load_maindraw_2016()
    # index main-draw matches by date
    from collections import defaultdict
    by_date = defaultdict(list)
    for _, r in md.iterrows():
        wk, lk = td_surname(r["Winner"]), td_surname(r["Loser"])
        if wk and lk:
            by_date[r["date"]].append((wk, lk))

    files = glob.glob(os.path.join(PRO_DIR, "**", "1.*.bz2"), recursive=True)
    print(f"PRO tennis files: {len(files)} (Apr-May 2016)")

    rows = []
    n_main = 0
    for i, path in enumerate(files):
        if i % 1000 == 0:
            print(f"  {i}/{len(files)} processed, {n_main} main-draw matched", flush=True)
        # peek kickoff + runners
        try:
            with bz2.open(path, "rt") as f:
                first = json.loads(f.readline())
            md0 = first["mc"][0].get("marketDefinition", {})
        except Exception:
            continue
        if md0.get("marketType") != "MATCH_ODDS" or len(md0.get("runners", [])) != 2:
            continue
        ko = pd.Timestamp(md0["marketTime"]) if md0.get("marketTime") else None
        if ko is None: continue
        rns = [(r.get("id"), r.get("name")) for r in md0["runners"]]
        k0, k1 = bf_surname(rns[0][1]), bf_surname(rns[1][1])
        # main-draw check on date ±1
        is_main = False
        for delta in (0, 1, -1):
            for (wk, lk) in by_date.get((ko.date() + timedelta(days=delta)), []):
                if (kmatch(wk, k0) and kmatch(lk, k1)) or (kmatch(wk, k1) and kmatch(lk, k0)):
                    is_main = True; break
            if is_main: break
        if not is_main:
            continue
        n_main += 1

        ko_ms = ko.timestamp() * 1000
        cp_ms = [ko_ms - h * 3600e3 for h in CHECKPOINTS]
        snaps, runners = replay_depth(path, cp_ms)
        if snaps is None: continue
        for lbl in CP_LABELS:
            snap = snaps.get(lbl, {})
            # underdog = runner with higher best-lay price (if available)
            priced = [(rid, bl, d5) for rid, (bl, d5) in snap.items() if bl]
            if len(priced) != 2: continue
            priced.sort(key=lambda x: x[1])     # ascending price: [fav, dog]
            fav, dog = priced[0], priced[1]
            rows.append({"cp": lbl, "market": os.path.basename(path),
                         "dog_price": dog[1], "dog_depth5": dog[2],
                         "fav_price": fav[1], "fav_depth5": fav[2]})

    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(BASE, "results/2026-07-09_tennis_pro_depth_snapshots.csv"), index=False)
    print(f"\nMain-draw markets matched: {n_main} | depth snapshots: {len(df)}")

    # Focus: underdog priced 2-3 (our band)
    band = df[(df["dog_price"] >= 2.0) & (df["dog_price"] < 3.0)]
    print(f"\nSWEEPABLE LAY DEPTH on the UNDERDOG (Betfair price 2.0-3.0), within +5% of best lay")
    print("Apr-May 2016 main-tour | LOW estimate (sparse month, early exchange)")
    print("=" * 78)
    print(f"  {'Checkpoint':<10} {'Markets':>8} {'Median £':>9} {'25th £':>8} {'75th £':>8} "
          f"{'≥£100':>7} {'≥£200':>7} {'≥£500':>7}")
    print("  " + "-"*72)
    for lbl in CP_LABELS:
        g = band[band["cp"] == lbl]["dog_depth5"]
        if len(g) < 5:
            print(f"  {lbl:<10} {len(g):>8}  (too few)"); continue
        print(f"  {lbl:<10} {len(g):>8} {g.median():>9.0f} {g.quantile(.25):>8.0f} "
              f"{g.quantile(.75):>8.0f} {(g>=100).mean()*100:>6.0f}% {(g>=200).mean()*100:>6.0f}% "
              f"{(g>=500).mean()*100:>6.0f}%")
