"""
Own-data recorder — builds our private Betfair history, snapshot by snapshot.
=============================================================================
Every scheduler pass appends the full top-3 book (both sides, all runners,
traded volume) of every MATCHED fixture to results/market_snapshots.csv —
regardless of whether the signal fires or the fixture is inside its entry
window. Over weeks this accumulates exactly what the paid PRO tier sells:
timestamped price + depth curves for OUR markets, at zero cost (Betfair data
calls are free; the ~1-min delay is irrelevant at hours-to-kickoff horizons).

One row per runner per snapshot. Analyse later with pandas.
"""

from __future__ import annotations
import csv
import os

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAP_CSV = os.path.join(PROJ, "results", "market_snapshots.csv")

FIELDS = ["ts", "sport", "market_id", "event", "hrs_to_ko", "selection_id",
          "runner_role", "back1", "back1_sz", "back2", "back2_sz", "back3", "back3_sz",
          "lay1", "lay1_sz", "lay2", "lay2_sz", "lay3", "lay3_sz",
          "ltp", "runner_tv", "market_tv", "inplay"]


def record(ts: str, sport: str, market_id: str, event: str, hrs_to_ko: float,
           snapshot: dict, roles: dict = None, path: str = SNAP_CSV):
    """
    snapshot: LiveBetfairProvider.market_snapshot() output.
    roles: optional {selection_id: "H"/"D"/"A"/"p1"/"p2"/"dog"/"fav"} labels.
    """
    roles = roles or {}
    rows = []
    for sel_id, r in snapshot.get("runners", {}).items():
        row = {"ts": ts, "sport": sport, "market_id": market_id, "event": event,
               "hrs_to_ko": round(hrs_to_ko, 2), "selection_id": sel_id,
               "runner_role": roles.get(sel_id, ""),
               "ltp": r.get("ltp"), "runner_tv": r.get("tv"),
               "market_tv": snapshot.get("total_matched"),
               "inplay": snapshot.get("inplay")}
        for side in ("back", "lay"):
            levels = r.get(side) or []
            for i in range(3):
                p, s = (levels[i] if i < len(levels) else ("", ""))
                row[f"{side}{i+1}"] = p
                row[f"{side}{i+1}_sz"] = s
        rows.append(row)
    if not rows:
        return
    new = not os.path.exists(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        for row in rows:
            w.writerow(row)
