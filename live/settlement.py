"""
Settlement — turns logged paper fills into P&L.
===============================================
Reads fired fills from the paper logs, and once a market has CLOSED on Betfair,
settles each fill against the laid runner's result:

  laid runner WINNER → lay LOST  → pnl = -stake × (price − 1)
  laid runner LOSER  → lay WON   → pnl = +stake × (1 − commission)
  anything else (voided/removed after 72h grace) → void, pnl = 0

Appends to results/settlements.csv, and returns the settled market ids per sport
so the scheduler can purge open-liability state and update the paper bank.

Pure logic is separated (settle_fills) so it's unit-testable without Betfair.
"""

from __future__ import annotations
import csv
import os
from collections import defaultdict
from datetime import datetime, timezone, timedelta

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS = {"tennis": os.path.join(PROJ, "results", "tennis_paper_log.csv"),
        "football": os.path.join(PROJ, "results", "football_paper_log.csv"),
        "drawfade": os.path.join(PROJ, "results", "drawfade_paper_log.csv")}
SETTLE_CSV = os.path.join(PROJ, "results", "settlements.csv")

COMMISSION = 0.02
GRACE_HOURS = 3       # don't try to settle until kickoff + grace
STALE_HOURS = 72      # after this, a still-unresolved market settles as void

FIELDS = ["ts_settled", "sport", "market_id", "event", "lay",
          "price", "stake", "runner_status", "won", "void", "pnl"]


def load_fills() -> list[dict]:
    """All fired fills with a selection_id, from both sport logs."""
    fills = []
    for sport, path in LOGS.items():
        if not os.path.exists(path):
            continue
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                if str(r.get("fires", "")).lower() != "true":
                    continue
                if not r.get("selection_id"):
                    continue
                try:
                    r["_stake"] = float(r.get("topup_stake") or 0)
                    r["_price"] = float(r.get("bf_lay_price") or 0)
                except ValueError:
                    continue
                if r["_stake"] <= 0 or r["_price"] <= 1:
                    continue
                r["_sport"] = sport
                fills.append(r)
    return fills


def already_settled() -> set:
    done = set()
    if os.path.exists(SETTLE_CSV):
        with open(SETTLE_CSV, newline="") as f:
            for r in csv.DictReader(f):
                done.add(r["market_id"])
    return done


def _parse_start(v: str):
    try:
        s = str(v).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def settle_fills(fills: list[dict], get_book, now=None) -> list[dict]:
    """
    Pure settlement: fills grouped by market; get_book(market_id) → market_snapshot
    dict. Returns settlement rows for markets that resolved (or went stale-void).
    """
    now = now or datetime.now(timezone.utc)
    by_market = defaultdict(list)
    for f in fills:
        by_market[f["market_id"]].append(f)

    rows = []
    for mid, mfills in by_market.items():
        start = _parse_start(mfills[0].get("start_time"))
        if start is None or now < start + timedelta(hours=GRACE_HOURS):
            continue                                   # too early to settle
        book = get_book(mid) or {}
        runners = book.get("runners", {})
        stale = now > start + timedelta(hours=STALE_HOURS)

        for f in mfills:
            sel = int(float(f["selection_id"]))
            status = (runners.get(sel) or {}).get("runner_status")
            if status == "WINNER":
                won, void, pnl = False, False, -f["_stake"] * (f["_price"] - 1)
            elif status == "LOSER":
                won, void, pnl = True, False, f["_stake"] * (1 - COMMISSION)
            elif stale:
                won, void, pnl = False, True, 0.0     # unresolved after 72h → void
            else:
                break                                  # market not closed yet — wait
            rows.append({
                "ts_settled": now.isoformat(timespec="seconds"),
                "sport": f["_sport"], "market_id": mid,
                "event": f.get("event", ""),
                "lay": f.get("lay_player") or f.get("outcome", ""),
                "price": f["_price"], "stake": f["_stake"],
                "runner_status": status or "UNKNOWN",
                "won": won, "void": void, "pnl": round(pnl, 2),
            })
    return rows


def run_settlement(provider=None) -> dict:
    """IO wrapper: load fills, settle pending via Betfair, persist, summarise."""
    fills = load_fills()
    done = already_settled()
    pending = [f for f in fills if f["market_id"] not in done]
    if not pending:
        return {"settled": 0, "pnl": 0.0, "pnl_by_sport": {}, "market_ids": {}}

    own_login = provider is None
    if own_login:
        from live.betfair_live import LiveBetfairProvider
        provider = LiveBetfairProvider()
        if not provider.login():
            return {"error": "betfair login failed", "settled": 0, "pnl": 0.0,
                    "pnl_by_sport": {}, "market_ids": {}}
    try:
        rows = settle_fills(pending, provider.market_snapshot)
    finally:
        if own_login:
            provider.logout()

    if rows:
        new = not os.path.exists(SETTLE_CSV)
        os.makedirs(os.path.dirname(SETTLE_CSV), exist_ok=True)
        with open(SETTLE_CSV, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            if new:
                w.writeheader()
            for r in rows:
                w.writerow(r)

    ids = defaultdict(set)
    pnl_by_sport = defaultdict(float)
    for r in rows:
        ids[r["sport"]].add(r["market_id"])
        pnl_by_sport[r["sport"]] += r["pnl"]
    return {"settled": len(rows), "pnl": round(sum(r["pnl"] for r in rows), 2),
            "pnl_by_sport": {k: round(v, 2) for k, v in pnl_by_sport.items()},
            "market_ids": {k: sorted(v) for k, v in ids.items()}}
