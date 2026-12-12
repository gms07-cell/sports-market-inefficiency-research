"""
BASIC files — timestamped LTP extraction for matched markets
============================================================
For every market in football_to_betfair_matches.csv, extract:
  - pt (timestamp) of the FIRST ltp in the file → how stale is bf_open?
  - last ltp seen BEFORE each checkpoint (hours before kickoff), per runner
  - last ltp before in-play (= close)

Output: data/basic_ltp_timeline.csv (one row per market, wide format)
"""

import bz2
import json
import os
import glob
import sys
from multiprocessing import Pool

import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATCHES_CSV = os.path.join(BASE, "data/matching/football_to_betfair_matches.csv")
OUT_CSV     = os.path.join(BASE, "data/basic_ltp_timeline.csv")

# hours before kickoff
CHECKPOINTS = [48, 24, 12, 8, 6, 4, 2, 1, 0.5]
CP_KEYS = ["48h", "24h", "12h", "8h", "6h", "4h", "2h", "1h", "30m"]


def parse_file(args):
    path, market_id = args
    try:
        with bz2.open(path, "rt", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception:
        return None

    kickoff_ms = None
    runner_ids = []
    first_ltp_pt = None
    last_ltp = {}                       # rid → (pt, price) most recent
    cp_prices = {k: {} for k in CP_KEYS}  # cp → rid → price
    close_prices = {}
    in_play = False
    cp_ms = None
    cp_done = [False] * len(CP_KEYS)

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
                if kickoff_ms is None and md.get("marketTime"):
                    kickoff_ms = pd.Timestamp(md["marketTime"]).timestamp() * 1000
                    cp_ms = [kickoff_ms - h * 3600e3 for h in CHECKPOINTS]
                if md.get("inPlay") or md.get("status") == "CLOSED":
                    in_play = True

            # snapshot checkpoints crossed by this message time
            if cp_ms is not None:
                for i, t in enumerate(cp_ms):
                    if not cp_done[i] and pt > t:
                        cp_prices[CP_KEYS[i]] = {r: p for r, (q, p) in last_ltp.items()}
                        cp_done[i] = True

            for rc in mc.get("rc", []):
                rid = rc.get("id"); ltp = rc.get("ltp")
                if rid is None or ltp is None:
                    continue
                if first_ltp_pt is None:
                    first_ltp_pt = pt
                if not in_play:
                    last_ltp[rid] = (pt, float(ltp))
        if in_play:
            break

    if kickoff_ms is None or first_ltp_pt is None or not last_ltp:
        return None

    # any checkpoints not crossed before the stream ends: leave empty
    close_prices = {r: p for r, (q, p) in last_ltp.items()}

    row = {
        "market_id": market_id,
        "kickoff_ms": kickoff_ms,
        "first_ltp_hrs_before_ko": round((kickoff_ms - first_ltp_pt) / 3600e3, 2),
    }
    all_rids = sorted(close_prices.keys())
    for j, rid in enumerate(all_rids[:3]):
        row[f"rid{j}"] = rid
        for k in CP_KEYS:
            row[f"p{j}_{k}"] = cp_prices[k].get(rid)
        row[f"p{j}_close"] = close_prices.get(rid)
    return row


if __name__ == "__main__":
    mm = pd.read_csv(MATCHES_CSV, dtype={"betfair_market_id": str}, low_memory=False)
    needed = set(mm["betfair_market_id"].astype(str))
    print(f"Matched markets needed: {len(needed)}")

    # Original BASIC folder + any football expansion folders (exclude tennis / PRO)
    roots = [os.path.join(BASE, "BASIC")]
    for d in glob.glob(os.path.join(BASE, "*")):
        name = os.path.basename(d)
        if not os.path.isdir(d) or name == "BASIC": continue
        if "ennis" in name or name == "PRO" or name.startswith("Pro"): continue
        if name.startswith("Football") or "2019-2025" in name or "2019-2026" in name:
            roots.append(d)
    files = []
    for root in roots:
        files.extend(glob.glob(os.path.join(root, "**", "1.*.bz2"), recursive=True))
    tasks = []
    seen = set()
    for p in files:
        mid = os.path.basename(p).replace(".bz2", "")
        if mid in needed and mid not in seen:
            tasks.append((p, mid))
            seen.add(mid)
    print(f"Files to parse: {len(tasks)}")

    with Pool(8) as pool:
        results = []
        for i, r in enumerate(pool.imap_unordered(parse_file, tasks, chunksize=50)):
            if i % 1000 == 0:
                print(f"  parsed {i}/{len(tasks)}", flush=True)
            if r:
                results.append(r)

    if not results:
        raise SystemExit("No markets parsed. Check your input directories.")
    df = pd.DataFrame(results)
    df.to_csv(OUT_CSV, index=False)
    print(f"Saved {len(df)} markets → {OUT_CSV}")
