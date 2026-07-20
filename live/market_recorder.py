"""
Research recorder — builds a broad own-data archive beyond the strategy markets.
================================================================================
Every hour, snapshots the top-liquidity Betfair markets (soccer + tennis Match
Odds within 36h of start, ranked by total matched volume) into monthly-rotated
CSVs: results/research_snapshots_YYYYMM.csv.

Purpose: raw material for researching NEW strategies (top leagues, in-run price
curves, liquidity structure) — deliberately wider than the leagues we trade.
Selection is BY LIQUIDITY, not by league name, so it automatically captures
whatever is deep (Premier League, Champions League, Slams, ...) without
maintaining league lists.

Cost: zero Odds API credits (Betfair only); batched calls (40 markets/call) keep
API usage trivial. Disk: roughly 3-5 MB/day at default caps.
"""

from __future__ import annotations
import os
from datetime import datetime, timezone

from live.betfair_live import SOCCER, TENNIS
from live import recorder

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CAPS = {SOCCER: 120, TENNIS: 120}      # top-N by matched volume per sport
HOURS_AHEAD = 36
SPORT_NAME = {SOCCER: "rec_soccer", TENNIS: "rec_tennis"}


def _out_path(now) -> str:
    return os.path.join(PROJ, "results", f"research_snapshots_{now.strftime('%Y%m')}.csv")


def run_recording(bf) -> dict:
    """Record top-liquidity markets. `bf` = logged-in LiveBetfairProvider."""
    now = datetime.now(timezone.utc)
    path = _out_path(now)
    total_rows = 0
    per_sport = {}

    for etype, cap in CAPS.items():
        mkts = bf.list_markets(etype, hours_ahead=HOURS_AHEAD, max_results=1000)
        # rank by liquidity — this is the "higher liquidity leagues" selector
        mkts.sort(key=lambda m: -(m.get("total_matched") or 0))
        chosen = mkts[:cap]
        books = bf.market_books([m["market_id"] for m in chosen])

        for m in chosen:
            snap = books.get(m["market_id"])
            if not snap:
                continue
            try:
                st = m.get("start_time")
                ko = (datetime.fromisoformat(str(st).replace("Z", "+00:00"))
                      if st else now)
                if ko.tzinfo is None:
                    ko = ko.replace(tzinfo=timezone.utc)
                hrs = (ko - now).total_seconds() / 3600.0
            except (ValueError, TypeError):
                hrs = 0.0
            event = f'{m.get("competition","")} | {m["event_name"]}'
            recorder.record(now.isoformat(), SPORT_NAME[etype], m["market_id"],
                            event, hrs, snap, path=path)
            total_rows += len(snap.get("runners", {}))
        per_sport[SPORT_NAME[etype]] = len(chosen)

    return {"markets": per_sport, "rows": total_rows, "file": os.path.basename(path)}
