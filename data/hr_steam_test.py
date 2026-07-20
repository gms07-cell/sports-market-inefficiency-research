"""
Horse racing — steam continuation, first-pass test on the small GB WIN sample.
================================================================================
Hypothesis: informed money arrives gradually (large bettors split orders to avoid
moving thin markets against themselves), so a horse whose price has shortened a
lot from early trading to close is still "mid-absorption" — the closing price
underreacts, and the horse outperforms what its closing price implies.

Test: for each race, take each runner's FIRST recorded ltp (early) and LAST ltp
before in-play (close). steam = early_price / close_price (>1 = shortened).
Bucket runners by steam ratio, compare actual win rate to the field-de-vigged
win probability implied by the CLOSE price. If steamers systematically
outperform their closing price, that's the continuation effect.

Self-contained: WINNER/LOSER is in the same files, no external data needed.
"""
import bz2
import glob
import json
from collections import defaultdict

import numpy as np


def parse_race(path):
    try:
        with bz2.open(path, "rt") as f:
            lines = [l.strip() for l in f if l.strip()]
    except Exception:
        return None

    runners_def = None
    first_ltp = {}
    last_ltp = {}
    final_status = {}
    in_play = False

    for line in lines:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("op") != "mcm":
            continue
        for mc in msg.get("mc", []):
            md = mc.get("marketDefinition")
            if md:
                if md.get("marketType") != "WIN":
                    return None
                runners_def = md.get("runners", [])
                for r in runners_def:
                    final_status[r["id"]] = r.get("status")   # keep updating — WINNER/LOSER arrives AFTER in-play
                if md.get("inPlay") or md.get("status") == "SUSPENDED":
                    in_play = True
            for rc in mc.get("rc", []):
                rid = rc.get("id")
                ltp = rc.get("ltp")
                if rid is None or ltp is None:
                    continue
                if rid not in first_ltp:
                    first_ltp[rid] = float(ltp)
                if not in_play:
                    last_ltp[rid] = float(ltp)
        # do NOT break — keep scanning to the end of the file for the
        # eventual settlement status (WINNER/LOSER), which posts post-race

    if runners_def is None or len(runners_def) < 3:
        return None
    if not all(rid in last_ltp and rid in first_ltp for rid in first_ltp):
        pass

    rows = []
    for r in runners_def:
        rid = r["id"]
        if rid not in first_ltp or rid not in last_ltp:
            continue
        status = final_status.get(rid)
        if status not in ("WINNER", "LOSER"):
            continue   # skip REMOVED / non-runners
        rows.append({
            "rid": rid, "early": first_ltp[rid], "close": last_ltp[rid],
            "won": status == "WINNER",
        })
    if len(rows) < 3:
        return None
    return rows


def devig_probs(closes):
    raw = [1.0 / c for c in closes]
    ov = sum(raw)
    return [x / ov for x in raw]


if __name__ == "__main__":
    files = glob.glob("HorseRacing_WIN_sample/**/1.*.bz2", recursive=True)
    print(f"Parsing {len(files)} races...")

    all_runners = []
    races_used = 0
    for f in files:
        race = parse_race(f)
        if race is None:
            continue
        closes = [r["close"] for r in race]
        if any(c <= 1.0 for c in closes):
            continue
        probs = devig_probs(closes)
        for r, p in zip(race, probs):
            if r["early"] <= 1.0 or r["close"] <= 1.0:
                continue
            r["close_prob"] = p
            r["steam"] = r["early"] / r["close"]
            all_runners.append(r)
        races_used += 1

    print(f"Races used: {races_used} | Runners: {len(all_runners)}")

    # Bucket by steam ratio
    buckets = [(0, 0.9), (0.9, 1.05), (1.05, 1.2), (1.2, 1.5), (1.5, 2.0), (2.0, 100)]
    print(f"\n{'Steam bucket':<16}{'N':>7}{'ActualWin%':>12}{'ImpliedWin%':>13}{'Edge':>9}")
    print("-" * 60)
    for lo, hi in buckets:
        sub = [r for r in all_runners if lo <= r["steam"] < hi]
        if len(sub) < 20:
            print(f"  {lo}-{hi:<10}  insufficient (n={len(sub)})")
            continue
        actual = np.mean([r["won"] for r in sub])
        implied = np.mean([r["close_prob"] for r in sub])
        edge = actual - implied
        print(f"  {lo}-{hi:<10}{len(sub):>7}{actual*100:>11.1f}%{implied*100:>12.1f}%"
              f"{edge*100:>+8.1f}pp")

    # Simple lay-the-field-favourite-when-no-steam / back-the-steamer sanity check
    print(f"\n{'='*60}")
    print("Quick yield check: BACK when steam >= 1.2 (shortened 20%+), flat stake")
    print("=" * 60)
    COMMISSION = 0.02
    for thr in [1.1, 1.2, 1.5]:
        sub = [r for r in all_runners if r["steam"] >= thr]
        if len(sub) < 20:
            continue
        rets = [(r["close"] - 1) * (1 - COMMISSION) if r["won"] else -1.0 for r in sub]
        rets = np.array(rets)
        print(f"  steam>={thr}: n={len(sub):<5} yield {rets.mean()*100:>+6.2f}%  "
              f"win {np.mean([r['won'] for r in sub])*100:.1f}%  avg close odds "
              f"{np.mean([r['close'] for r in sub]):.2f}")
