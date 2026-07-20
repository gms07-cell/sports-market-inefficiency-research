"""
Order manager: translates Signal objects into Betfair orders, tracks
open orders, and handles cancellation of stale unmatched bets.
"""

import logging
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

from config import (
    ODDS_DRIFT_LIMIT,
    UNMATCHED_CANCEL_SEC,
    LIQUIDITY_MIN_GBP,
    PAPER_TRADE,
    BEST_EXECUTION_TOLERANCE,
)
from execution.betfair_client import BetfairClient
from execution.risk_manager import ExposureTracker, DailyLossTracker
from monitoring.logger import (
    log_bet, log_settlement, update_bet_status, update_bet_execution,
)
from strategies.base_strategy import Signal

log = logging.getLogger(__name__)

# Runner name → internal selection key
_RUNNER_TO_SELECTION = {
    "home wins":            "home",
    "the draw":             "draw",
    "away wins":            "away",
    "over 2.5 goals":       "over_2_5",
    "under 2.5 goals":      "under_2_5",
    "yes":                  "yes",
    "no":                   "no",
}


class OrderManager:
    def __init__(self, client: BetfairClient, exposure: ExposureTracker):
        self.client        = client
        self.exposure      = exposure
        self.daily_tracker = DailyLossTracker(exposure.bank_gbp)
        self._open_orders: dict[str, dict] = {}

    # ── Pre-match order placement ──────────────────────────────────────────────

    def place_signal(
        self,
        signal: Signal,
        market_id: str,
        selection_id: int,
        current_odds: float,
        matched_volume: float,
        signal_id: Optional[int] = None,
        odds_movement_direction: Optional[str] = None,
        volume_at_placement: Optional[float] = None,
        filter_applied: Optional[str] = None,
    ) -> Optional[str]:
        """
        Validate and place a bet for a signal. Returns bet_id or None.
        Includes 3B (best-execution re-fetch) and 3C (confirmation loop).
        """
        # 2E — daily loss limit
        if self.daily_tracker.is_halted(self.exposure.bank_gbp):
            log.info("Daily loss limit active — skipping %s", signal)
            return None

        # Liquidity filter
        if matched_volume < LIQUIDITY_MIN_GBP:
            log.debug(
                "Skipping %s — insufficient liquidity £%.0f < £%.0f",
                signal, matched_volume, LIQUIDITY_MIN_GBP,
            )
            return None

        # Drift check — reject if price has moved significantly since signal
        signal_odds = signal.betfair_odds
        drift = abs(current_odds - signal_odds) / signal_odds if signal_odds > 0 else 1.0
        if drift > ODDS_DRIFT_LIMIT:
            log.info(
                "Skipping %s — odds drifted %.1f%% since signal", signal, drift * 100
            )
            return None

        # 3B: Re-fetch odds immediately before placement
        placement_odds = current_odds
        if not PAPER_TRADE:
            placement_odds = self._best_execution_check(
                signal, market_id, selection_id, current_odds
            )
            if placement_odds is None:
                return None  # edge gone at execution time

        stake = signal.kelly_stake
        price = _round_betfair_price(placement_odds)

        # 2D — liability buffer check for lay bets
        if signal.side == "LAY" and not self.exposure.can_place_lay(stake, price):
            return None

        result = self.client.place_order(
            market_id    = market_id,
            selection_id = selection_id,
            side         = signal.side,
            price        = price,
            size         = stake,
        )

        status = result.get("status")
        if status in ("SUCCESS", "PAPER"):
            bet_id    = result["bet_id"]
            liability = stake * (price - 1) if signal.side == "LAY" else stake

            db_bet_id = log_bet(
                signal_id               = signal_id,
                strategy                = signal.strategy,
                market_id               = market_id,
                selection_id            = str(selection_id),
                side                    = signal.side,
                requested_odds          = price,
                stake_gbp               = stake,
                liability_gbp           = liability,
                paper_trade             = PAPER_TRADE,
                odds_movement_direction = odds_movement_direction,
                odds_at_signal          = signal_odds,
                odds_at_placement       = placement_odds,
                volume_at_placement     = volume_at_placement,
                filter_applied          = filter_applied,
            )

            if signal.side == "BACK":
                self.exposure.record_back(market_id, stake)
            else:
                self.exposure.record_lay(market_id, liability)

            self._open_orders[bet_id] = {
                "signal":       signal,
                "placed_ts":    time.time(),
                "market_id":    market_id,
                "selection_id": selection_id,
                "stake":        stake,
                "side":         signal.side,
                "db_bet_id":    db_bet_id,
            }
            log.info("Placed %s → bet_id=%s", signal, bet_id)

            # 3C: Confirmation loop
            self._confirm_placement(bet_id, db_bet_id, market_id, stake, price, result)

            return bet_id

        log.warning("Order rejected for %s: %s", signal, result.get("error", "unknown"))
        return None

    def _best_execution_check(
        self,
        signal: Signal,
        market_id: str,
        selection_id: int,
        current_odds: float,
    ) -> Optional[float]:
        """
        Re-fetch live odds just before placement. If moved > BEST_EXECUTION_TOLERANCE
        from signal price, re-evaluate edge. Returns adjusted price or None (skip).
        """
        try:
            fresh_books  = self.client.get_market_odds([market_id])
            fresh_runner = (
                fresh_books.get(market_id, {})
                           .get("runners", {})
                           .get(selection_id, {})
            )
            if signal.side == "LAY":
                fresh_odds = fresh_runner.get("lay_price") or fresh_runner.get("back_price")
            else:
                fresh_odds = fresh_runner.get("back_price") or fresh_runner.get("lay_price")

            if not fresh_odds:
                return current_odds  # can't fetch — proceed with original

            signal_odds = signal.betfair_odds
            drift = abs(fresh_odds - signal_odds) / signal_odds if signal_odds > 0 else 0.0

            if drift > BEST_EXECUTION_TOLERANCE:
                fresh_implied = 1.0 / fresh_odds if fresh_odds > 0 else 1.0
                fresh_edge    = signal.model_prob / fresh_implied - 1.0
                if fresh_edge <= 0:
                    log.info(
                        "Best execution: edge gone — signal=%.2f fresh=%.2f model_p=%.3f, skipping %s",
                        signal_odds, fresh_odds, signal.model_prob, signal,
                    )
                    return None
                log.info(
                    "Best execution: odds %.2f→%.2f (%.1f%%), edge still %.1f%% — proceeding",
                    signal_odds, fresh_odds, drift * 100, fresh_edge * 100,
                )
            return float(fresh_odds)

        except Exception as exc:
            log.warning("Best execution re-fetch failed for %s: %s — using original odds", signal, exc)
            return current_odds

    def _confirm_placement(
        self,
        bet_id: str,
        db_bet_id: int,
        market_id: str,
        stake: float,
        requested_price: float,
        place_result: dict,
    ) -> None:
        """
        3C: Wait 5 s, check fill status, cancel unmatched remainder, log slippage.
        No-op in paper trade mode.
        """
        if PAPER_TRADE:
            update_bet_status(db_bet_id, "MATCHED", requested_price)
            return

        time.sleep(5)
        try:
            current_orders = {o["bet_id"]: o for o in self.client.get_current_orders()}
        except Exception as exc:
            log.warning("Confirmation loop: could not fetch orders: %s", exc)
            return

        if bet_id in current_orders:
            size_remaining = current_orders[bet_id].get("size_remaining", 0.0)
            size_matched   = stake - size_remaining

            if size_remaining > 0:
                cancelled = self.client.cancel_order(market_id, bet_id)
                if cancelled:
                    log.info(
                        "Confirmation: cancelled unmatched remainder £%.2f of bet %s",
                        size_remaining, bet_id,
                    )
                if size_matched < 0.5:
                    update_bet_status(db_bet_id, "CANCELLED")
                    self._open_orders.pop(bet_id, None)
                    return

        matched_price = place_result.get("avg_price", requested_price)
        slippage      = matched_price - requested_price
        update_bet_execution(
            db_bet_id,
            matched_price    = matched_price,
            slippage         = slippage,
            odds_at_placement = requested_price,
        )
        if slippage != 0:
            log.info(
                "Confirmation: bet %s matched @ %.2f (requested %.2f, slippage %+.3f)",
                bet_id, matched_price, requested_price, slippage,
            )

    # ── Cancellation of stale unmatched bets ──────────────────────────────────

    def cancel_stale_orders(self):
        """Cancel any unmatched bets older than UNMATCHED_CANCEL_SEC."""
        current_orders = {o["bet_id"]: o for o in self.client.get_current_orders()}
        now = time.time()

        for bet_id, info in list(self._open_orders.items()):
            if bet_id not in current_orders:
                # Already matched or cancelled externally
                self._open_orders.pop(bet_id, None)
                continue

            age = now - info["placed_ts"]
            if age > UNMATCHED_CANCEL_SEC:
                cancelled = self.client.cancel_order(info["market_id"], bet_id)
                if cancelled:
                    log.info("Cancelled stale bet %s (age %.0fs)", bet_id, age)
                    update_bet_status(info["db_bet_id"], "CANCELLED")
                    self._open_orders.pop(bet_id, None)

    # ── Settlement ─────────────────────────────────────────────────────────────

    def settle_market(self, market_id: str, from_ts: datetime):
        """Fetch cleared orders for a market and log P&L."""
        cleared = self.client.get_cleared_orders(from_ts)
        for order in cleared:
            if order["market_id"] != market_id:
                continue
            # Find corresponding open order
            db_id = self._get_db_bet_id(order["bet_id"])
            if db_id is None:
                continue
            pnl   = order.get("profit", 0.0)
            comm  = order.get("commission", 0.0)
            outcome = "WON" if pnl > 0 else ("VOIDED" if pnl == 0 else "LOST")
            log_settlement(db_id, outcome, pnl, comm)
            self.daily_tracker.record_pnl(pnl, self.exposure.bank_gbp)
            self._open_orders.pop(order["bet_id"], None)

        self.exposure.settle(market_id)

    def _get_db_bet_id(self, bet_id: str) -> Optional[int]:
        info = self._open_orders.get(bet_id)
        return info["db_bet_id"] if info else None


def _round_betfair_price(price: float) -> float:
    """
    Round to nearest valid Betfair price increment.
    Betfair price ladder:
      1.01–2.00  : 0.01 increments
      2.00–3.00  : 0.02 increments
      3.00–4.00  : 0.05 increments
      4.00–6.00  : 0.10 increments
      6.00–10.00 : 0.20 increments
      10.0–20.0  : 0.50 increments
      20.0–30.0  : 1.00 increments
      30.0–50.0  : 2.00 increments
      50.0–100   : 5.00 increments
      100+       : 10.0 increments
    """
    if price <= 0:
        return 1.01
    breakpoints = [
        (2.0,  0.01),
        (3.0,  0.02),
        (4.0,  0.05),
        (6.0,  0.10),
        (10.0, 0.20),
        (20.0, 0.50),
        (30.0, 1.00),
        (50.0, 2.00),
        (100.0, 5.00),
    ]
    for limit, inc in breakpoints:
        if price < limit:
            return round(round(price / inc) * inc, 10)
    return round(round(price / 10.0) * 10.0, 2)
