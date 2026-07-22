"""
PRO Data — Order-Book Depth & Timing Analysis (INSIGHT ONLY, NO BACKTESTING)
============================================================================
PRO-tier files contain full depth: atl (available-to-lay = unmatched backer
money we could lay into), atb, and trd (traded ladder), streamed from market
creation to settlement.

Coverage: May 2015 – Jan 2016 (GB/ES/IT/TR Match Odds). Predates our backtest
window, so used purely to answer structural questions:

  1. When does the market actually open / first trade, relative to kickoff?
  2. How much LAY liquidity exists at T−48h/24h/12h/6h/3h/1h/15m/2m?
  3. How much of that is within +5% of the best lay price (our ladder-sweep zone)?
  4. How does traded volume accumulate toward kickoff?

Matched to 2015-16 football-data fixtures for our five leagues so the numbers
reflect OUR market tiers, not Premier League liquidity.
"""

import bz2
import json
import os
import sys
import glob
from datetime import datetime, timezone, timedelta

import numpy as np
import pandas as pd

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRO_DIR  = os.path.join(BASE_DIR, "PRO")
IDX_CSV  = os.path.join(BASE_DIR, "data/pro_market_index.csv")
OUT_CSV  = os.path.join(BASE_DIR, "results/2026-07-08_pro_depth_snapshots.csv")

sys.path.insert(0, os.path.join(BASE_DIR, "data/matching"))
from fixture_matcher import normalize, load_aliases, apply_alias, ALIASES_PATH

# league → (FD file, country code, runner we LAY)
LEAGUES = {
    "E2":  ("1516_E2.csv",  "GB", "draw"),   # League 1 Draw LAY
    "E3":  ("1516_E3.csv",  "GB", "away"),   # League 2 Away LAY
    "SP2": ("1516_SP2.csv", "ES", "away"),
    "I2":  ("1516_I2.csv",  "IT", "home"),
    "T1":  ("1516_T1.csv",  "TR", "away"),
}

# hours before kickoff
CHECKPOINTS = [48, 24, 12, 6, 3, 1, 0.25, 2/60]
CP_LABELS   = ["T-48h", "T-24h", "T-12h", "T-6h", "T-3h", "T-1h", "T-15m", "T-2m"]


# ── Phase 1: index PRO files (first line only) ───────────────────────────────
def build_index():
    if os.path.exists(IDX_CSV):
        return pd.read_csv(IDX_CSV)
    files = glob.glob(os.path.join(PRO_DIR, "**", "1.*.bz2"), recursive=True)
    rows = []
    for i, path in enumerate(files):
        if i % 2000 == 0:
            print(f"  indexing {i}/{len(files)}", flush=True)
        try:
            with bz2.open(path, "rt", encoding="utf-8") as f:
                msg = json.loads(f.readline())
            md = msg["mc"][0].get("marketDefinition")
            if not md or md.get("marketType") != "MATCH_ODDS": continue
            if md.get("eventTypeId") != "1": continue
            runners = sorted(md.get("runners", []),
                             key=lambda r: r.get("sortPriority", 99))
            if len(runners) < 3: continue
            home, away, draw = None, None, None
            for r in runners:
                nm = r.get("name", "").lower()
                if "draw" in nm: draw = r
                elif home is None: home = r
                elif away is None: away = r
            if draw is None:
                home, away, draw = runners[0], runners[1], runners[2]
            if not all([home, away, draw]): continue
            rows.append({
                "path": path,
                "market_id": msg["mc"][0]["id"],
                "event_name": md.get("eventName", ""),
                "country": md.get("countryCode", ""),
                "kickoff": md.get("marketTime", ""),
                "home_name": home.get("name", ""),
                "away_name": away.get("name", ""),
                "home_id": home.get("id"), "away_id": away.get("id"),
                "draw_id": draw.get("id"),
            })
        except Exception:
            continue
    idx = pd.DataFrame(rows)
    idx.to_csv(IDX_CSV, index=False)
    print(f"  indexed {len(idx)} MATCH_ODDS markets → {IDX_CSV}")
    return idx


# ── Phase 2: match to 2015-16 fixtures ───────────────────────────────────────
def match_fixtures(idx):
    aliases = load_aliases(ALIASES_PATH)
    idx = idx.copy()
    idx["ko"] = pd.to_datetime(idx["kickoff"], utc=True, errors="coerce")
    idx["ko_date"] = idx["ko"].dt.date
    idx["h_norm"] = idx["home_name"].fillna("").map(normalize)
    idx["a_norm"] = idx["away_name"].fillna("").map(normalize)

    matched = []
    for lg, (fd_file, country, lay_runner) in LEAGUES.items():
        fd = pd.read_csv(os.path.join(BASE_DIR, "data/cache", fd_file),
                         low_memory=False)
        fd["Date"] = pd.to_datetime(fd["Date"], dayfirst=True, errors="coerce")
        cand_pool = idx[idx["country"] == country]
        n_match = 0
        for _, fx in fd.iterrows():
            if pd.isna(fx["Date"]): continue
            fh = apply_alias(normalize(str(fx["HomeTeam"])), aliases)
            fa = apply_alias(normalize(str(fx["AwayTeam"])), aliases)
            # allow kickoff on fixture date ±1 day (TZ)
            dates = {fx["Date"].date(), (fx["Date"] + timedelta(days=1)).date(),
                     (fx["Date"] - timedelta(days=1)).date()}
            pool = cand_pool[cand_pool["ko_date"].isin(dates)]
            hit = None
            for _, c in pool.iterrows():
                ch = apply_alias(c["h_norm"], aliases)
                ca = apply_alias(c["a_norm"], aliases)
                if (ch == fh and ca == fa):
                    hit = c; break
                # fuzzy fallback
                import difflib
                if (difflib.SequenceMatcher(None, ch, fh).ratio() > 0.87 and
                        difflib.SequenceMatcher(None, ca, fa).ratio() > 0.87):
                    hit = c; break
            if hit is not None:
                n_match += 1
                matched.append({
                    "league": lg, "lay_runner": lay_runner,
                    "path": hit["path"], "market_id": hit["market_id"],
                    "event_name": hit["event_name"], "kickoff": hit["kickoff"],
                    "home_id": hit["home_id"], "away_id": hit["away_id"],
                    "draw_id": hit["draw_id"],
                })
        print(f"  {lg}: matched {n_match}/{len(fd)} fixtures "
              f"(PRO window covers only part of the season)")
    return pd.DataFrame(matched)


# ── Phase 3: replay order book, snapshot at checkpoints ──────────────────────
def replay_market(path, rid_lay, kickoff_utc):
    """
    Returns dict: checkpoint label → snapshot metrics for the lay runner,
    plus first-trade time and final pre-play volumes.
    atl semantics: unmatched BACK money we can LAY into. Best = lowest price.
    """
    try:
        with bz2.open(path, "rt", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception:
        return None

    ko_ms = kickoff_utc.timestamp() * 1000
    cp_ms = [(lbl, ko_ms - h * 3600 * 1000)
             for lbl, h in zip(CP_LABELS, CHECKPOINTS)]

    atl = {}         # rid → {price: size}
    trd = {}         # rid → {price: cum_traded}
    first_trade_pt = None
    snaps = {}
    cp_i = 0
    in_play = False

    def snapshot():
        book = atl.get(rid_lay, {})
        levels = sorted((p, s) for p, s in book.items() if s > 0)
        r_trd = trd.get(rid_lay, {})
        vol_runner = sum(r_trd.values())
        vol_market = sum(sum(d.values()) for d in trd.values())
        if not levels:
            return {"best": None, "best_size": 0.0, "d5": 0.0,
                    "vol_r": vol_runner, "vol_m": vol_market}
        best = levels[0][0]
        d5 = sum(s for p, s in levels if p <= best * 1.05)
        return {"best": best, "best_size": levels[0][1], "d5": round(d5, 2),
                "vol_r": round(vol_runner, 2), "vol_m": round(vol_market, 2)}

    for line in lines:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("op") != "mcm": continue
        pt = msg.get("pt", 0)

        # take any due snapshots BEFORE applying this message
        while cp_i < len(cp_ms) and pt > cp_ms[cp_i][1]:
            snaps[cp_ms[cp_i][0]] = snapshot()
            cp_i += 1

        for mc in msg.get("mc", []):
            md = mc.get("marketDefinition")
            if md and (md.get("inPlay") or md.get("status") == "SUSPENDED"):
                in_play = True
            if mc.get("img"):
                atl.clear(); trd.clear()
            for rc in mc.get("rc", []):
                rid = rc.get("id")
                if rid is None: continue
                if "atl" in rc:
                    d = atl.setdefault(rid, {})
                    for p, s in rc["atl"]:
                        if s == 0: d.pop(p, None)
                        else: d[p] = s
                if "trd" in rc:
                    d = trd.setdefault(rid, {})
                    for p, s in rc["trd"]:
                        d[p] = s
                    if first_trade_pt is None and rc["trd"]:
                        first_trade_pt = pt
        if in_play:
            break

    # snapshots that never triggered (market created after checkpoint, or
    # stream ended first): fill remaining pre-KO checkpoints with current state
    while cp_i < len(cp_ms):
        snaps[cp_ms[cp_i][0]] = snapshot()
        cp_i += 1

    first_trade_hrs = (None if first_trade_pt is None
                       else (ko_ms - first_trade_pt) / 3600e3)
    return {"snaps": snaps, "first_trade_hrs": first_trade_hrs}


# ── Main ─────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("Phase 1: indexing PRO files ...")
    idx = build_index()
    print(f"  {len(idx)} MATCH_ODDS markets in index")

    print("\nPhase 2: matching to 2015-16 fixtures ...")
    mm = match_fixtures(idx)
    print(f"  total matched: {len(mm)}")

    print("\nPhase 3: replaying order books ...")
    rows = []
    for i, m in mm.iterrows():
        if len(rows) % 200 == 0:
            print(f"  replayed {len(rows)}/{len(mm)}", flush=True)
        ko = pd.to_datetime(m["kickoff"], utc=True)
        rid = {"home": m["home_id"], "away": m["away_id"],
               "draw": m["draw_id"]}[m["lay_runner"]]
        res = replay_market(m["path"], rid, ko)
        if res is None: continue
        for lbl, s in res["snaps"].items():
            rows.append({"league": m["league"], "market_id": m["market_id"],
                         "event": m["event_name"], "cp": lbl,
                         "best_lay": s["best"], "best_size": s["best_size"],
                         "depth_5pct": s["d5"], "vol_runner": s["vol_r"],
                         "vol_market": s["vol_m"],
                         "first_trade_hrs": res["first_trade_hrs"]})
    snap_df = pd.DataFrame(rows)
    snap_df.to_csv(OUT_CSV, index=False)
    print(f"  saved {len(snap_df)} snapshots → {OUT_CSV}")

    # ── Phase 4: report ──────────────────────────────────────────────────────
    print(f"\n{'='*105}")
    print("FIRST TRADE TIMING — hours before kickoff (per league)")
    print("="*105)
    ft = snap_df.drop_duplicates("market_id")[["league", "first_trade_hrs"]].dropna()
    print(f"  {'League':<7} {'N':>5}  {'median':>8}  {'25%':>8}  {'75%':>8}  {'max':>8}")
    for lg, g in ft.groupby("league"):
        q = g["first_trade_hrs"].quantile
        print(f"  {lg:<7} {len(g):>5}  {q(0.5):>7.1f}h  {q(0.25):>7.1f}h  "
              f"{q(0.75):>7.1f}h  {g['first_trade_hrs'].max():>7.0f}h")

    print(f"\n{'='*105}")
    print("LAY-SIDE DEPTH WITHIN +5% OF BEST PRICE (median £ | 25th pct £) by time to kickoff")
    print("  = money we could sweep with the ladder approach")
    print("="*105)
    hdr = "  ".join(f"{l:>13}" for l in CP_LABELS)
    print(f"  {'League':<7} {hdr}")
    for lg, g in snap_df.groupby("league"):
        cells = []
        for lbl in CP_LABELS:
            gc = g[g["cp"] == lbl]["depth_5pct"]
            cells.append(f"£{gc.median():>5.0f}|£{gc.quantile(0.25):>4.0f}")
        print(f"  {lg:<7} " + "  ".join(f"{c:>13}" for c in cells))

    print(f"\n{'='*105}")
    print("TRADED VOLUME ON LAY RUNNER — median £ traded so far, by time to kickoff")
    print("="*105)
    print(f"  {'League':<7} {hdr}")
    for lg, g in snap_df.groupby("league"):
        cells = []
        for lbl in CP_LABELS:
            gc = g[g["cp"] == lbl]["vol_runner"]
            cells.append(f"£{gc.median():>10,.0f}")
        print(f"  {lg:<7} " + "  ".join(f"{c:>13}" for c in cells))

    print(f"\n{'='*105}")
    print("MARKETS WITH ≥£100 SWEEPABLE (within +5%) — % of markets, by time to kickoff")
    print("="*105)
    print(f"  {'League':<7} {hdr}")
    for lg, g in snap_df.groupby("league"):
        cells = []
        for lbl in CP_LABELS:
            gc = g[g["cp"] == lbl]["depth_5pct"]
            cells.append(f"{(gc >= 100).mean()*100:>11.0f}%")
        print(f"  {lg:<7} " + "  ".join(f"{c:>13}" for c in cells))

    print(f"\n{'='*105}")
    print("MARKETS WITH ≥£500 SWEEPABLE (within +5%) — % of markets, by time to kickoff")
    print("="*105)
    print(f"  {'League':<7} {hdr}")
    for lg, g in snap_df.groupby("league"):
        cells = []
        for lbl in CP_LABELS:
            gc = g[g["cp"] == lbl]["depth_5pct"]
            cells.append(f"{(gc >= 500).mean()*100:>11.0f}%")
        print(f"  {lg:<7} " + "  ".join(f"{c:>13}" for c in cells))
