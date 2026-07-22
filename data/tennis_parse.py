"""
Tennis Betfair BASIC parser — timestamped LTP checkpoints (2-way Match Odds).
=============================================================================
Adapts basic_time_parse.py for tennis: 2 runners, no draw, player names.
For each singles Match Odds market, extract the last-traded price as of
T-24h/12h/8h/4h/2h/1h/30m before match start, for both runners, plus the
first-trade timing (how early tennis markets open).

Output: data/tennis/tennis_betfair_timeline.csv (one row per market).
"""

import bz2
import json
import os
import glob
from multiprocessing import Pool

import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TENNIS_DIRS = [os.path.join(BASE, "Tennis Jan 2024-2025"),
               os.path.join(BASE, "Tennis2022-2023"),
               os.path.join(BASE, "Tennis 2019-2021")]
OUT_CSV = os.path.join(BASE, "data/tennis/tennis_betfair_timeline.csv")

CHECKPOINTS = [24, 12, 8, 4, 2, 1, 0.5]
CP_KEYS = ["24h", "12h", "8h", "4h", "2h", "1h", "30m"]


def parse_file(path):
    try:
        with bz2.open(path, "rt", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception:
        return None

    start_ms = None
    runners = None            # [(id, name, sort)]
    first_ltp_pt = None
    last_ltp = {}             # rid -> price
    cp_prices = {k: {} for k in CP_KEYS}
    cp_ms = None
    cp_done = [False] * len(CP_KEYS)
    in_play = False

    for line in lines:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("op") != "mcm":
            continue
        pt = msg.get("pt", 0)

        for mc in msg.get("mc", []):
            md = mc.get("marketDefinition")
            if md:
                if md.get("marketType") != "MATCH_ODDS":
                    return None
                if md.get("eventTypeId") not in (None, "2"):  # 2 = tennis
                    pass
                rs = md.get("runners", [])
                # singles only: exactly 2 runners, names without "/"
                if len(rs) != 2:
                    return None
                if any("/" in (r.get("name") or "") for r in rs):
                    return None
                runners = [(r.get("id"), r.get("name"), r.get("sortPriority")) for r in rs]
                if start_ms is None and md.get("marketTime"):
                    start_ms = pd.Timestamp(md["marketTime"]).timestamp() * 1000
                    cp_ms = [start_ms - h * 3600e3 for h in CHECKPOINTS]
                if md.get("inPlay") or md.get("status") == "SUSPENDED":
                    in_play = True

            if cp_ms is not None:
                for i, t in enumerate(cp_ms):
                    if not cp_done[i] and pt > t:
                        cp_prices[CP_KEYS[i]] = dict(last_ltp)
                        cp_done[i] = True

            for rc in mc.get("rc", []):
                rid = rc.get("id"); ltp = rc.get("ltp")
                if rid is None or ltp is None:
                    continue
                if first_ltp_pt is None:
                    first_ltp_pt = pt
                if not in_play:
                    last_ltp[rid] = float(ltp)
        if in_play:
            break

    if start_ms is None or runners is None or first_ltp_pt is None or not last_ltp:
        return None
    while cp_ms is not None and not all(cp_done):
        for i in range(len(cp_ms)):
            if not cp_done[i]:
                cp_prices[CP_KEYS[i]] = dict(last_ltp)
                cp_done[i] = True

    close = dict(last_ltp)
    r0, r1 = runners[0], runners[1]
    row = {
        "market_id": os.path.basename(path).replace(".bz2", ""),
        "kickoff_ms": start_ms,
        "first_ltp_hrs_before": round((start_ms - first_ltp_pt) / 3600e3, 2),
        "r0_id": r0[0], "r0_name": r0[1],
        "r1_id": r1[0], "r1_name": r1[1],
    }
    for k in CP_KEYS:
        row[f"r0_{k}"] = cp_prices[k].get(r0[0])
        row[f"r1_{k}"] = cp_prices[k].get(r1[0])
    row["r0_close"] = close.get(r0[0])
    row["r1_close"] = close.get(r1[0])
    return row


if __name__ == "__main__":
    files = []
    for d in TENNIS_DIRS:
        files.extend(glob.glob(os.path.join(d, "**", "1.*.bz2"), recursive=True))
    # dedup by market id (folders may overlap on 2024/2025)
    seen, uniq = set(), []
    for f in files:
        mid = os.path.basename(f)
        if mid not in seen:
            seen.add(mid); uniq.append(f)
    files = uniq
    print(f"Tennis market files (deduped): {len(files)}")

    with Pool(8) as pool:
        results = []
        for i, r in enumerate(pool.imap_unordered(parse_file, files, chunksize=50)):
            if i % 3000 == 0:
                print(f"  parsed {i}/{len(files)}, kept {len(results)}", flush=True)
            if r:
                results.append(r)

    df = pd.DataFrame(results)
    ko = pd.to_datetime(df["kickoff_ms"], unit="ms", utc=True)
    df["kickoff"] = ko
    df["ko_date"] = ko.dt.date
    df.to_csv(OUT_CSV, index=False)
    print(f"Saved {len(df)} singles Match Odds markets → {OUT_CSV}")
    print(f"Date range: {ko.min()} → {ko.max()}")
    print(f"First-trade timing (hrs before start): median {df['first_ltp_hrs_before'].median():.1f}, "
          f"25th {df['first_ltp_hrs_before'].quantile(.25):.1f}, 75th {df['first_ltp_hrs_before'].quantile(.75):.1f}")
