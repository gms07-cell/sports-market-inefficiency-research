"""
Over/Under 2.5 market parser — timestamped LTP checkpoints, matched via eventId.
================================================================================
Unlike Match Odds (fuzzy team-name matching needed), O/U markets share the same
Betfair eventId as their corresponding Match Odds market for the same fixture —
so we can join directly on data/matching/football_to_betfair_matches.csv's
betfair_event_id column. No re-matching needed.

Extracts LTP checkpoints for the "Over 2.5 Goals" runner at the same time
offsets used for Match Odds (data/basic_ltp_timeline.csv), so the two can be
joined checkpoint-by-checkpoint for the correlated-market-lag test.
"""
import bz2
import json
import glob
import os
from multiprocessing import Pool

import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKPOINTS = [24, 12, 8, 6, 4, 2, 1, 0.5]
CP_KEYS = ["24h", "12h", "8h", "6h", "4h", "2h", "1h", "30m"]


def parse_ou_file(path):
    try:
        with bz2.open(path, "rt") as f:
            lines = [l.strip() for l in f if l.strip()]
    except Exception:
        return None

    market_id = None
    event_id = None
    kickoff_ms = None
    over_id = None
    first_ltp = {}
    last_ltp = {}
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
            if market_id is None:
                market_id = mc.get("id")
            md = mc.get("marketDefinition")
            if md:
                if md.get("marketType") != "OVER_UNDER_25":
                    return None
                event_id = md.get("eventId")
                if kickoff_ms is None and md.get("marketTime"):
                    kickoff_ms = pd.Timestamp(md["marketTime"]).timestamp() * 1000
                    cp_ms = [kickoff_ms - h * 3600e3 for h in CHECKPOINTS]
                if over_id is None:
                    for r in md.get("runners", []):
                        if "Over" in (r.get("name") or ""):
                            over_id = r["id"]
                if md.get("inPlay") or md.get("status") == "SUSPENDED":
                    in_play = True

            if cp_ms is not None:
                for i, t in enumerate(cp_ms):
                    if not cp_done[i] and pt > t:
                        cp_prices[CP_KEYS[i]] = dict(last_ltp)
                        cp_done[i] = True

            for rc in mc.get("rc", []):
                rid = rc.get("id")
                ltp = rc.get("ltp")
                if rid is None or ltp is None:
                    continue
                if rid not in first_ltp:
                    first_ltp[rid] = float(ltp)
                if not in_play:
                    last_ltp[rid] = float(ltp)
        if in_play:
            break

    if over_id is None or kickoff_ms is None or over_id not in last_ltp:
        return None
    while cp_ms is not None and not all(cp_done):
        for i in range(len(cp_ms)):
            if not cp_done[i]:
                cp_prices[CP_KEYS[i]] = dict(last_ltp)
                cp_done[i] = True

    row = {"market_id": market_id, "event_id": str(event_id),
          "over_selection_id": over_id, "kickoff_ms": kickoff_ms}
    for k in CP_KEYS:
        row[f"over_{k}"] = cp_prices[k].get(over_id)
    row["over_close"] = last_ltp.get(over_id)
    return row


def parse_all(src_dirs, out_csv):
    files = []
    for d in src_dirs:
        files.extend(glob.glob(os.path.join(BASE, d, "**", "1.*.bz2"), recursive=True))
    print(f"O/U files found: {len(files)}")

    with Pool(8) as pool:
        results = []
        for i, r in enumerate(pool.imap_unordered(parse_ou_file, files, chunksize=50)):
            if i % 2000 == 0:
                print(f"  parsed {i}/{len(files)}, kept {len(results)}", flush=True)
            if r:
                results.append(r)

    df = pd.DataFrame(results)
    df.to_csv(out_csv, index=False)
    print(f"Saved {len(df)} O/U markets → {out_csv}")
    return df


if __name__ == "__main__":
    parse_all(["Football_OU_AH_sample"],
              os.path.join(BASE, "data", "ou_timeline_sample.csv"))
