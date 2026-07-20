"""
Live Betfair provider — interactive login (delayed key), market discovery, book.
==============================================================================
The existing execution/betfair_client.py uses CERT login; the delayed key here
uses interactive (username/password/app-key) login instead. Read-only: lists
markets and returns book depth. Places no orders (paper trading logs intended fills).
"""

from __future__ import annotations
import os
from datetime import datetime, timezone, timedelta
from typing import Optional

_PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_dotenv():
    path = os.path.join(_PROJ, ".env")
    if not os.path.exists(path):
        return
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


# Betfair event type IDs
SOCCER, TENNIS = "1", "2"


class LiveBetfairProvider:
    def __init__(self):
        _load_dotenv()
        self._client = None

    def login(self) -> bool:
        import betfairlightweight as bfl
        self._client = bfl.APIClient(
            os.environ["BETFAIR_USERNAME"], os.environ["BETFAIR_PASSWORD"],
            app_key=os.environ["BETFAIR_APP_KEY"], lightweight=True)
        self._client.login_interactive()
        return bool(self._client.session_token)

    def logout(self):
        try: self._client.logout()
        except Exception: pass

    def list_markets(self, event_type_id: str, hours_ahead: float = 72,
                     max_results: int = 200, competition_ids: list = None) -> list[dict]:
        """MATCH_ODDS markets starting within hours_ahead. Returns dicts with
        market_id, event_name, start_time, runners [{id,name}].
        competition_ids: optional — restrict to specific Betfair competitions
        (more reliable than matching on competition name, which is often absent
        for lower-league markets)."""
        from betfairlightweight.filters import market_filter
        now = datetime.now(timezone.utc)
        f = dict(event_type_ids=[event_type_id], market_type_codes=["MATCH_ODDS"],
                market_start_time={"from": now.isoformat(),
                                   "to": (now + timedelta(hours=hours_ahead)).isoformat()})
        if competition_ids:
            f["competition_ids"] = competition_ids
        mkts = self._client.betting.list_market_catalogue(
            filter=market_filter(**f),
            market_projection=["EVENT", "COMPETITION", "RUNNER_DESCRIPTION",
                               "MARKET_START_TIME"],
            max_results=max_results, sort="FIRST_TO_START")
        out = []
        for m in mkts:
            out.append({
                "market_id": m["marketId"],
                "event_name": m["event"]["name"],
                "competition": (m.get("competition") or {}).get("name", ""),
                "competition_id": (m.get("competition") or {}).get("id", ""),
                "start_time": m.get("marketStartTime"),
                "total_matched": m.get("totalMatched", 0) or 0,
                "runners": [{"id": r["selectionId"], "name": r["runnerName"]}
                            for r in m.get("runners", [])],
            })
        return out

    def market_books(self, market_ids: list[str]) -> dict:
        """
        Batched book fetch: EX_BEST_OFFERS weighs 5/market, request cap is 200
        weight → 40 markets per call. Returns {market_id: market_snapshot-dict}.
        """
        out = {}
        for i in range(0, len(market_ids), 40):
            chunk = market_ids[i:i + 40]
            try:
                books = self._client.betting.list_market_book(
                    market_ids=chunk,
                    price_projection={"priceData": ["EX_BEST_OFFERS"],
                                      "exBestOffersOverrides": {"bestPricesDepth": 3}})
            except Exception:
                continue
            for b in books or []:
                runners = {}
                for r in b.get("runners", []):
                    ex = r.get("ex") or {}
                    runners[r["selectionId"]] = {
                        "back": [(x["price"], x["size"]) for x in (ex.get("availableToBack") or [])[:3]],
                        "lay":  [(x["price"], x["size"]) for x in (ex.get("availableToLay") or [])[:3]],
                        "ltp":  r.get("lastPriceTraded"),
                        "tv":   r.get("totalMatched", 0) or 0,
                        "runner_status": r.get("status"),
                    }
                out[b["marketId"]] = {"status": b.get("status"), "inplay": b.get("inplay"),
                                      "total_matched": b.get("totalMatched", 0) or 0,
                                      "runners": runners}
        return out

    def best_lay(self, market_id: str, selection_id) -> tuple[Optional[float], float]:
        """Return (best_lay_price, size) for a runner, or (None, 0.0)."""
        snap = self.market_snapshot(market_id)
        r = snap.get("runners", {}).get(selection_id, {})
        lay = r.get("lay") or []
        return (lay[0][0], lay[0][1]) if lay else (None, 0.0)

    def market_snapshot(self, market_id: str) -> dict:
        """
        Full top-3 book for every runner — the raw material for building our own
        historical dataset (depth, both sides, traded volume), one call per market.
        Returns {"status","inplay","total_matched","runners":{sel_id:{back,lay,ltp,tv}}}
        where back/lay are [(price,size)×≤3] best-first.
        """
        books = self._client.betting.list_market_book(
            market_ids=[market_id],
            price_projection={"priceData": ["EX_BEST_OFFERS"],
                              "exBestOffersOverrides": {"bestPricesDepth": 3}})
        if not books:
            return {"runners": {}}
        b = books[0]
        runners = {}
        for r in b.get("runners", []):
            ex = r.get("ex") or {}
            runners[r["selectionId"]] = {
                "back": [(x["price"], x["size"]) for x in (ex.get("availableToBack") or [])[:3]],
                "lay":  [(x["price"], x["size"]) for x in (ex.get("availableToLay") or [])[:3]],
                "ltp":  r.get("lastPriceTraded"),
                "tv":   r.get("totalMatched", 0) or 0,
                "runner_status": r.get("status"),   # ACTIVE / WINNER / LOSER / REMOVED
            }
        return {"status": b.get("status"), "inplay": b.get("inplay"),
                "total_matched": b.get("totalMatched", 0) or 0, "runners": runners}

    def market_status(self, market_id: str) -> dict:
        books = self._client.betting.list_market_book(market_ids=[market_id])
        b = books[0] if books else {}
        return {"status": b.get("status"), "inplay": b.get("inplay"),
                "matched": b.get("totalMatched", 0)}
