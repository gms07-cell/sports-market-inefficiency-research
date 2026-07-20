"""Tests for live/settlement.py — pure settle_fills logic with a fake book."""

import os
import sys
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from live.settlement import settle_fills, COMMISSION


NOW = datetime(2026, 8, 1, 20, 0, tzinfo=timezone.utc)
KO_PAST = (NOW - timedelta(hours=6)).isoformat()      # settled window
KO_RECENT = (NOW - timedelta(hours=1)).isoformat()    # inside grace
KO_STALE = (NOW - timedelta(hours=100)).isoformat()   # past stale limit


def fill(mid, sel, stake=10.0, price=2.5, start=KO_PAST, sport="tennis"):
    return {"market_id": mid, "selection_id": str(sel), "_stake": stake,
            "_price": price, "_sport": sport, "start_time": start,
            "event": "A v B", "lay_player": "B"}


def book(status_by_sel):
    return {"runners": {s: {"runner_status": st} for s, st in status_by_sel.items()}}


def test_lay_wins_when_runner_loses():
    rows = settle_fills([fill("1.1", 111)], lambda m: book({111: "LOSER"}), now=NOW)
    assert len(rows) == 1
    r = rows[0]
    assert r["won"] and not r["void"]
    assert abs(r["pnl"] - 10 * (1 - COMMISSION)) < 1e-9


def test_lay_loses_when_runner_wins():
    rows = settle_fills([fill("1.1", 111, stake=10, price=2.5)],
                        lambda m: book({111: "WINNER"}), now=NOW)
    r = rows[0]
    assert not r["won"] and not r["void"]
    assert abs(r["pnl"] - (-10 * 1.5)) < 1e-9


def test_waits_during_grace_period():
    rows = settle_fills([fill("1.1", 111, start=KO_RECENT)],
                        lambda m: book({111: "LOSER"}), now=NOW)
    assert rows == []                       # too soon after kickoff


def test_waits_while_market_unresolved():
    rows = settle_fills([fill("1.1", 111)], lambda m: book({111: "ACTIVE"}), now=NOW)
    assert rows == []                       # not closed yet, not stale


def test_stale_market_voids():
    rows = settle_fills([fill("1.1", 111, start=KO_STALE)],
                        lambda m: book({111: "ACTIVE"}), now=NOW)
    assert len(rows) == 1 and rows[0]["void"] and rows[0]["pnl"] == 0.0


def test_multiple_topups_same_market_all_settle():
    fills = [fill("1.1", 111, stake=10, price=2.5),
             fill("1.1", 111, stake=5, price=2.6)]
    rows = settle_fills(fills, lambda m: book({111: "LOSER"}), now=NOW)
    assert len(rows) == 2
    assert abs(sum(r["pnl"] for r in rows) - (15 * (1 - COMMISSION))) < 1e-9


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in fns:
        try:
            fn(); print(f"  PASS  {fn.__name__}"); passed += 1
        except AssertionError as e:
            print(f"  FAIL  {fn.__name__}: {e}")
    print(f"\n{passed}/{len(fns)} passed")
