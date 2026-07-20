"""
Betfair API wrapper using betfairlightweight.

Handles:
  - Login / session keep-alive
  - Market discovery (today's football fixtures in target leagues)
  - Live price polling
  - Streaming subscription for in-play
  - Order placement (BACK / LAY)
  - Order cancellation
  - P&L retrieval
"""

import logging
import os
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

import betfairlightweight as bfl
from betfairlightweight import APIClient
from betfairlightweight.filters import (
    market_filter,
    streaming_market_filter,
    streaming_market_data_filter,
)
from betfairlightweight.resources.bettingresources import (
    MarketBook, RunnerBook
)

from config import LEAGUES, PAPER_TRADE, LIQUIDITY_MIN_GBP, SESSION_REFRESH_HOURS

log = logging.getLogger(__name__)

# Betfair event type ID for football
FOOTBALL_EVENT_TYPE_ID = "1"

# Market types we trade
TRADEABLE_MARKET_TYPES = {"MATCH_ODDS"}


class BetfairClient:
    def __init__(self):
        self._client: Optional[APIClient] = None
        self._logged_in = False
        self._session_ts: float = 0.0
        self._session_ttl = SESSION_REFRESH_HOURS * 3600  # refresh before 4h TTL

    # ── Auth ───────────────────────────────────────────────────────────────────

    def login(self) -> bool:
        username = os.getenv("BETFAIR_USERNAME")
        password = os.getenv("BETFAIR_PASSWORD")
        app_key  = os.getenv("BETFAIR_APP_KEY")

        if not all([username, password, app_key]):
            log.error("BETFAIR_USERNAME / BETFAIR_PASSWORD / BETFAIR_APP_KEY not set in .env")
            return False

        try:
            self._client = bfl.APIClient(
                username=username,
                password=password,
                app_key=app_key,
                lightweight=True,
            )
            self._client.login()
            self._logged_in = True
            self._session_ts = time.time()
            log.info("Betfair login successful")
            return True
        except Exception as exc:
            log.error("Betfair login failed: %s", exc)
            return False

    def keep_alive(self):
        if not self._logged_in:
            return
        if time.time() - self._session_ts > self._session_ttl:
            try:
                self._client.keep_alive()
                self._session_ts = time.time()
                log.debug("Betfair session refreshed")
            except Exception as exc:
                log.warning("keep_alive failed, re-logging: %s", exc)
                self.login()

    def _ensure_session(self):
        if not self._logged_in:
            self.login()
        else:
            self.keep_alive()

    # ── Market discovery ───────────────────────────────────────────────────────

    def get_todays_markets(self) -> list[dict]:
        """
        Return list of market dicts for today's fixtures across all target leagues.
        Each dict: {market_id, event_name, home_team, away_team, market_type,
                    kick_off, competition_id, matched_gbp}
        """
        self._ensure_session()
        now = datetime.now(timezone.utc)
        end = now + timedelta(hours=36)

        competition_ids = [info["betfair_id"] for info in LEAGUES.values()]

        try:
            markets = self._client.betting.list_market_catalogue(
                filter=market_filter(
                    event_type_ids=[FOOTBALL_EVENT_TYPE_ID],
                    competition_ids=competition_ids,
                    market_start_time={"from": now.isoformat(), "to": end.isoformat()},
                    market_type_codes=list(TRADEABLE_MARKET_TYPES),
                ),
                market_projection=[
                    "EVENT", "COMPETITION", "MARKET_START_TIME",
                    "RUNNER_DESCRIPTION", "MARKET_STATE"
                ],
                max_results=200,
                locale="en",
            )
        except Exception as exc:
            log.error("list_market_catalogue failed: %s", exc)
            return []

        result = []
        for mkt in markets:
            runners = mkt.runners or []
            teams = [r.runner_name for r in runners if r.runner_name]

            result.append({
                "market_id":     mkt.market_id,
                "market_type":   mkt.market_name,
                "event_name":    mkt.event.name if mkt.event else "",
                "kick_off":      mkt.market_start_time,
                "competition_id": mkt.competition.id if mkt.competition else "",
                "runners":       [{
                    "id":   r.selection_id,
                    "name": r.runner_name,
                    "sort": r.sort_priority,
                } for r in runners],
                "matched_gbp":   mkt.total_matched or 0.0,
            })

        log.info("Found %d markets for today", len(result))
        return result

    def get_market_odds(self, market_ids: list[str]) -> dict[str, dict]:
        """
        Returns {market_id: {runner_id: {back_price, back_size, lay_price, lay_size}}}
        """
        self._ensure_session()
        if not market_ids:
            return {}

        try:
            books = self._client.betting.list_market_book(
                market_ids=market_ids,
                price_projection={
                    "priceData": ["EX_BEST_OFFERS"],
                    "exBestOffersOverrides": {
                        "bestPricesDepth": 3,
                        "rollupModel": "STAKE",
                    },
                },
            )
        except Exception as exc:
            log.error("list_market_book failed: %s", exc)
            return {}

        result = {}
        for book in books:
            runners = {}
            for runner in (book.runners or []):
                ex = runner.ex
                if ex is None:
                    continue
                best_back = ex.available_to_back[0].price if ex.available_to_back else None
                best_back_size = ex.available_to_back[0].size if ex.available_to_back else None
                best_lay  = ex.available_to_lay[0].price  if ex.available_to_lay  else None
                best_lay_size  = ex.available_to_lay[0].size  if ex.available_to_lay  else None
                runners[runner.selection_id] = {
                    "back_price":    best_back,
                    "back_size":     best_back_size,
                    "lay_price":     best_lay,
                    "lay_size":      best_lay_size,
                    "status":        runner.status,
                    "last_price":    runner.last_price_traded,
                    "total_matched": getattr(runner, "total_matched", None) or 0.0,
                }
            result[book.market_id] = {
                "runners": runners,
                "status":  book.status,
                "inplay":  book.inplay,
                "matched": book.total_matched or 0.0,
            }

        return result

    def get_account_funds(self) -> dict:
        self._ensure_session()
        try:
            funds = self._client.account.get_account_funds()
            return {
                "available":  funds.available_to_bet_balance,
                "exposure":   funds.exposure,
                "retained":   funds.retained_commission,
            }
        except Exception as exc:
            log.error("get_account_funds failed: %s", exc)
            return {}

    # ── Order placement ────────────────────────────────────────────────────────

    def place_order(
        self,
        market_id: str,
        selection_id: int,
        side: str,           # "BACK" or "LAY"
        price: float,
        size: float,
    ) -> dict:
        """
        Place a limit order. Returns {'status', 'bet_id', 'matched_size', 'avg_price'}.
        In PAPER_TRADE mode, simulates a fill at the requested price.
        """
        if PAPER_TRADE:
            log.info(
                "[PAPER] %s %s on market %s sel %s @ %.2f stake £%.2f",
                side, "draw" if selection_id == 0 else str(selection_id),
                market_id, selection_id, price, size,
            )
            return {
                "status":       "PAPER",
                "bet_id":       f"PAPER_{int(time.time())}",
                "matched_size": size,
                "avg_price":    price,
            }

        self._ensure_session()
        try:
            resp = self._client.betting.place_orders(
                market_id=market_id,
                instructions=[{
                    "orderType": "LIMIT",
                    "selectionId": selection_id,
                    "side": side,
                    "limitOrder": {
                        "size":         size,
                        "price":        price,
                        "persistenceType": "LAPSE",
                    },
                }],
                customer_ref=f"qb_{int(time.time())}",
            )
            if resp.status == "SUCCESS":
                ins = resp.instruction_reports[0]
                return {
                    "status":       "SUCCESS",
                    "bet_id":       ins.bet_id,
                    "matched_size": ins.size_matched or 0.0,
                    "avg_price":    ins.average_price_matched or price,
                }
            else:
                log.warning("Order failed: %s", resp.error_code)
                return {"status": "FAILED", "error": resp.error_code}
        except Exception as exc:
            log.error("place_order exception: %s", exc)
            return {"status": "ERROR", "error": str(exc)}

    def cancel_order(self, market_id: str, bet_id: str) -> bool:
        if PAPER_TRADE:
            log.info("[PAPER] Cancel bet %s on market %s", bet_id, market_id)
            return True
        self._ensure_session()
        try:
            resp = self._client.betting.cancel_orders(
                market_id=market_id,
                instructions=[{"betId": bet_id}],
            )
            return resp.status == "SUCCESS"
        except Exception as exc:
            log.error("cancel_order exception: %s", exc)
            return False

    def get_current_orders(self) -> list[dict]:
        self._ensure_session()
        try:
            orders = self._client.betting.list_current_orders()
            return [
                {
                    "bet_id":      o.bet_id,
                    "market_id":   o.market_id,
                    "selection_id": o.selection_id,
                    "side":        o.side,
                    "price":       o.price_size.price,
                    "size_remaining": o.size_remaining,
                    "placed_ts":   o.placed_date.timestamp() if o.placed_date else 0,
                }
                for o in (orders.current_orders or [])
            ]
        except Exception as exc:
            log.error("list_current_orders failed: %s", exc)
            return []

    # ── Odds tracking ──────────────────────────────────────────────────────────

    def get_draw_volume(self, market_id: str, draw_runner_id: int) -> float:
        """
        Return total-matched volume on the draw selection.
        Falls back to market-level total_matched if selection data is unavailable.
        """
        books = self.get_market_odds([market_id])
        book  = books.get(market_id, {})
        runner = book.get("runners", {}).get(draw_runner_id, {})
        selection_matched = runner.get("total_matched", 0.0)
        return selection_matched if selection_matched > 0 else book.get("matched", 0.0)

    def snapshot_draw_odds(
        self,
        fixture_id: str,
        market_id: str,
        draw_runner_id: int,
    ) -> dict:
        """
        Fetch current draw price + volume, store a snapshot in odds_history.
        Returns {'draw_odds': float|None, 'volume': float}.
        Called every 15 min from 3h before kick-off.
        """
        from monitoring.logger import log_odds_snapshot

        self._ensure_session()
        books  = self.get_market_odds([market_id])
        book   = books.get(market_id, {})
        runner = book.get("runners", {}).get(draw_runner_id, {})

        draw_odds = runner.get("lay_price") or runner.get("back_price")
        volume    = runner.get("total_matched") or book.get("matched", 0.0)

        if draw_odds:
            log_odds_snapshot(fixture_id, float(draw_odds), float(volume))
            log.debug("Odds snapshot %s: draw=%.2f vol=£%.0f", fixture_id, draw_odds, volume)

        return {"draw_odds": draw_odds, "volume": volume}

    def get_cleared_orders(self, from_ts: datetime) -> list[dict]:
        """Fetch settled bets since from_ts for P&L reconciliation."""
        self._ensure_session()
        try:
            result = self._client.betting.list_cleared_orders(
                bet_status="SETTLED",
                settled_date_range={"from": from_ts.isoformat()},
            )
            return [
                {
                    "bet_id":      o.bet_id,
                    "market_id":   o.market_id,
                    "selection_id": o.selection_id,
                    "side":        o.side,
                    "price_matched": o.price_matched,
                    "size_settled":  o.size_settled,
                    "profit":        o.profit,
                    "commission":    o.commission,
                }
                for o in (result.cleared_orders or [])
            ]
        except Exception as exc:
            log.error("list_cleared_orders failed: %s", exc)
            return []
