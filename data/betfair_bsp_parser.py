"""
Betfair Basic Historical Data — BSP Parser
==========================================
Parses Betfair basic-tier bz2 files to extract Betfair Starting Price (BSP)
for football Match Odds markets.

WHAT TO DOWNLOAD from historicdata.betfair.com
-----------------------------------------------
1. Log in at https://historicdata.betfair.com
2. Sport:       Soccer
3. Plan:        Basic (free)
4. Market type: Match Odds
5. Competitions (select all of these):
     - Spanish Segunda Division  (→ SP2)
     - Turkish Super Lig         (→ T1)
     - Italian Serie B           (→ I2)
     - English League 1          (→ E2, third tier)
     - English League 2          (→ E3, fourth tier)
6. Seasons: 2019-20 through 2024-25
7. Download — saves as a large .tar or .zip

Extract to: BASIC/ (relative to the project root)
Expected structure: BASIC/{year}/{month}/{day}/{eventId}/{marketId}.bz2

HOW BSP RELATES TO OUR STRATEGY
---------------------------------
BSP = Betfair Starting Price at kickoff — the WORST CASE entry price.
Our strategy fires at market OPEN; executing early gives better prices than BSP.
If ROI is positive with BSP, strategy is robust to late execution.
If ROI is negative with BSP, edge requires early execution (likely still real).

WHAT BSP GIVES US
-----------------
- True Betfair lay price — not a proxy
- At kickoff (market close) — most conservative estimate
- No look-ahead bias (BSP is a single closing snapshot)
- Allows stress-testing: BSP ±X% to model earlier execution

NOTE: League classification is NOT done here. Matching to football-data fixtures
is handled by data/matching/fixture_matcher.py.
"""

import bz2
import json
import os
import glob
import logging
from pathlib import Path
from datetime import datetime, timezone

import pandas as pd

log = logging.getLogger(__name__)


def parse_market_file(path: str) -> dict | None:
    """
    Parse a single Betfair Basic-tier bz2 file.

    Football Match Odds markets do NOT have BSP (that's horse racing only).
    Instead the files contain ltp (last traded price) snapshots throughout the day.
    We extract:
      - open_*  : first ltp seen for each runner (earliest in file = market open price)
      - close_* : last ltp seen before suspension (= kickoff price, worst-case entry)

    Returns dict or None if not a qualifying football Match Odds market.
    """
    try:
        with bz2.open(path, "rt", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip()]
    except Exception as e:
        log.debug("Could not read %s: %s", path, e)
        return None

    market_def  = None
    market_id   = None
    ltp_open    = {}   # runner_id → first ltp seen (morning open)
    ltp_close   = {}   # runner_id → last ltp before kickoff (pre-match close)
    in_play     = False

    for line in lines:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue

        if msg.get("op") != "mcm":
            continue

        for mc in msg.get("mc", []):
            if market_id is None:
                market_id = mc.get("id")

            md = mc.get("marketDefinition")
            if md:
                if md.get("eventTypeId") != "1":
                    return None
                if md.get("marketType") != "MATCH_ODDS":
                    return None
                market_def = md
                # Once market goes in-play, stop recording close prices
                if md.get("inPlay") or md.get("status") == "SUSPENDED":
                    in_play = True

            for rc in mc.get("rc", []):
                rid = rc.get("id")
                ltp = rc.get("ltp")
                if rid is None or ltp is None:
                    continue
                ltp = float(ltp)
                if rid not in ltp_open:
                    ltp_open[rid] = ltp
                if not in_play:
                    ltp_close[rid] = ltp

    if market_def is None or not ltp_close:
        return None

    # Full ISO market start time string
    market_time_str = market_def.get("marketTime", "")
    if not market_time_str:
        return None

    # Identify runners: sort by sortPriority, find Draw by name
    runners = sorted(market_def.get("runners", []),
                     key=lambda r: r.get("sortPriority", 99))
    if len(runners) < 3:
        return None

    home_runner = away_runner = draw_runner = None
    for r in runners:
        name = r.get("name", "").lower()
        if "draw" in name or name == "the draw":
            draw_runner = r
        elif home_runner is None:
            home_runner = r
        elif away_runner is None:
            away_runner = r

    if draw_runner is None and len(runners) >= 3:
        home_runner = runners[0]
        away_runner = runners[1]
        draw_runner = runners[2]

    if not all([home_runner, away_runner, draw_runner]):
        return None

    def get_prices(runner):
        rid = runner["id"]
        o = ltp_open.get(rid)
        c = ltp_close.get(rid)
        return o, c

    oh, ch = get_prices(home_runner)
    oa, ca = get_prices(away_runner)
    od, cd = get_prices(draw_runner)

    # Need at least closing prices for all three runners
    if not all([ch, ca, cd]):
        return None

    # Sanity: prices should be in realistic range
    for p in [x for x in [oh, ch, oa, ca, od, cd] if x is not None]:
        if not (1.01 < p < 1000):
            return None

    return {
        "market_id":            market_id,
        "event_id":             str(market_def.get("eventId", "")),
        "event_name":           market_def.get("eventName", ""),
        "country_code":         market_def.get("countryCode", ""),
        "market_start_time":    market_time_str,
        "home_name":            home_runner.get("name", ""),
        "away_name":            away_runner.get("name", ""),
        "draw_name":            draw_runner.get("name", ""),
        "home_id":              int(home_runner.get("id", 0)),
        "away_id":              int(away_runner.get("id", 0)),
        "draw_id":              int(draw_runner.get("id", 0)),
        # Opening prices (first ltp of the day — closest to what we'd execute at)
        "bf_open_home":         round(oh, 3) if oh else None,
        "bf_open_away":         round(oa, 3) if oa else None,
        "bf_open_draw":         round(od, 3) if od else None,
        # Closing prices (last ltp before kickoff — worst case entry)
        "bf_close_home":        round(ch, 3),
        "bf_close_away":        round(ca, 3),
        "bf_close_draw":        round(cd, 3),
    }


def parse_all_markets(raw_dir, output_csv: str) -> pd.DataFrame:
    """
    Walk raw_dir (str or list of dirs), parse all bz2 files, return DataFrame of
    football BSP data. Dedups by market id across folders.
    Skips the event-level bundle files (which have the same name as the event dir).
    """
    roots = [raw_dir] if isinstance(raw_dir, str) else list(raw_dir)
    files, seen = [], set()
    for root in roots:
        for f in glob.glob(os.path.join(root, "**", "1.*.bz2"), recursive=True):
            mid = os.path.basename(f)
            if mid not in seen:
                seen.add(mid); files.append(f)
    log.info("Found %d market files to parse across %d roots", len(files), len(roots))

    rows = []
    for i, path in enumerate(files):
        if i % 500 == 0:
            log.info("Parsed %d / %d files, found %d matches so far",
                     i, len(files), len(rows))
        result = parse_market_file(path)
        if result:
            rows.append(result)

    df = pd.DataFrame(rows)
    if df.empty:
        log.warning("No football Match Odds markets found in %s", raw_dir)
        return df

    df["market_start_time"] = pd.to_datetime(df["market_start_time"], utc=True)
    df = df.sort_values("market_start_time").reset_index(drop=True)
    df.to_csv(output_csv, index=False)
    log.info("Saved %d BSP records to %s", len(df), output_csv)
    return df


# ── Main: run parse + save ────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    BSP_CSV = os.path.join(PROJ, "data/betfair_bsp.csv")
    # Original BASIC folder + any football expansion folders (exclude tennis / PRO)
    RAW_DIRS = [os.path.join(PROJ, "BASIC")]
    for d in glob.glob(os.path.join(PROJ, "*")):
        name = os.path.basename(d)
        if not os.path.isdir(d) or name == "BASIC": continue
        if "ennis" in name or name == "PRO" or name.startswith("Pro"): continue
        if name.startswith("Football") or "2019-2025" in name or "2019-2026" in name:
            RAW_DIRS.append(d)
    log.info("Football data roots: %s", RAW_DIRS)

    # Parse all Betfair bz2 files
    if os.path.exists(BSP_CSV) and "--reparse" not in sys.argv:
        log.info("Loading existing BSP data from %s", BSP_CSV)
        bsp_df = pd.read_csv(BSP_CSV)
    else:
        log.info("Parsing Betfair bz2 files from %s", RAW_DIRS)
        bsp_df = parse_all_markets(RAW_DIRS, BSP_CSV)

    if bsp_df.empty:
        print(f"\nNo BSP data found. Download football Match Odds data from:")
        print("  https://historicdata.betfair.com")
        print(f"Extract to: {RAW_DIR}")
        sys.exit(1)

    print(f"\nBetfair data loaded: {len(bsp_df)} markets")
    print(f"\nColumns: {bsp_df.columns.tolist()}")
    print(f"\nDate range: {bsp_df['market_start_time'].min()} → {bsp_df['market_start_time'].max()}")
    print(f"\nCountry code breakdown:")
    print(bsp_df["country_code"].value_counts().head(20))
    print(f"\nSample event_names:")
    print(bsp_df["event_name"].dropna().head(10).tolist())
    print(f"\nSample runner names (home_name):")
    print(bsp_df["home_name"].dropna().head(10).tolist())

    print("\nDone. Run fixture matching with: python3 data/matching/fixture_matcher.py")
