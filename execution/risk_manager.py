"""
Kelly Criterion position sizing and exposure management.

Rules:
  - Quarter Kelly (KELLY_FRACTION = 0.25) — do not increase
  - Hard cap at MAX_STAKE_PCT (1%) of current bank per bet
  - Minimum stake MIN_STAKE (£2, Betfair minimum)
  - Reject negative Kelly (no edge)
  - Liability buffer: 30% of bank must remain free from open liabilities (BUFFER_PCT)
  - Daily loss limit: halt trading after MAX_DAILY_LOSS_PCT loss in one calendar day
"""

import logging
from datetime import datetime, timezone

from config import (
    KELLY_FRACTION,
    MAX_BET_FRACTION,   # = MAX_STAKE_PCT alias
    MIN_BET_GBP,        # = MIN_STAKE alias
    BETFAIR_COMMISSION,
    BUFFER_PCT,
    MAX_DAILY_LOSS_PCT,
    HARVEST_THRESHOLD,
    PAPER_TRADE,
)

log = logging.getLogger(__name__)


def kelly_stake(
    model_prob: float,
    decimal_odds: float,
    bank_gbp: float,
    side: str = "BACK",
) -> float:
    """
    Returns recommended stake in GBP after applying quarter-Kelly and hard cap.
    Returns 0.0 if Kelly is negative (no edge) or stake falls below minimum.

    side='BACK'  — standard Kelly
    side='LAY'   — lay variant: treats liability as the risk and derives Kelly accordingly
    """
    if bank_gbp <= 0 or model_prob <= 0 or model_prob >= 1:
        return 0.0

    if side == "BACK":
        b = decimal_odds - 1.0
        p = model_prob
        q = 1.0 - p
        f_star = (b * p - q) / b
        # Commission-adjusted
        b_net = b * (1.0 - BETFAIR_COMMISSION)
        f_adj = (b_net * p - q) / b_net
        if f_adj <= 0:
            return 0.0
        stake = f_adj * KELLY_FRACTION * bank_gbp
    else:
        # LAY: win when event doesn't happen, net gain = stake * (1 - commission)
        # loss = stake * (odds - 1). Effective b accounts for commission on winnings.
        b = (1.0 - BETFAIR_COMMISSION) / (decimal_odds - 1.0)
        p = 1.0 - model_prob
        q = model_prob
        if b <= 0:
            return 0.0
        f_star = (b * p - q) / b
        if f_star <= 0:
            return 0.0
        stake = f_star * KELLY_FRACTION * bank_gbp

    # 2B — hard cap at MAX_STAKE_PCT (2%) of bank
    stake = min(stake, bank_gbp * MAX_BET_FRACTION)
    stake = max(stake, 0.0)

    # 2C — minimum stake check
    if stake < MIN_BET_GBP:
        return 0.0

    return round(stake, 2)


def lay_liability(stake: float, decimal_odds: float) -> float:
    """Maximum loss on a lay bet (what we owe if the event occurs)."""
    return round(stake * (decimal_odds - 1.0), 2)


def max_acceptable_odds(model_prob: float, min_edge: float = 0.0) -> float:
    required_prob = model_prob / (1.0 + min_edge)
    return 1.0 / required_prob if required_prob > 0 else 999.0


class ExposureTracker:
    """Track open P&L exposure across all markets."""

    def __init__(self, bank_gbp: float):
        self.bank_gbp = bank_gbp
        self._open_backs: dict[str, float] = {}
        self._open_lays:  dict[str, float] = {}

    def record_back(self, market_id: str, stake: float):
        self._open_backs[market_id] = self._open_backs.get(market_id, 0.0) + stake

    def record_lay(self, market_id: str, liability: float):
        self._open_lays[market_id] = self._open_lays.get(market_id, 0.0) + liability

    def settle(self, market_id: str):
        self._open_backs.pop(market_id, None)
        self._open_lays.pop(market_id, None)

    def total_exposure(self) -> float:
        return sum(self._open_backs.values()) + sum(self._open_lays.values())

    def exposure_pct(self) -> float:
        return self.total_exposure() / self.bank_gbp if self.bank_gbp > 0 else 0.0

    def update_bank(self, new_bank: float):
        self.bank_gbp = new_bank

    # 2D — liability buffer check
    def can_place_lay(self, stake: float, odds: float) -> bool:
        """
        Returns False if placing this lay bet would leave less than BUFFER_PCT
        (30%) of the current bank free from open liabilities.
        """
        liability     = stake * (odds - 1.0)
        after_exposure = self.total_exposure() + liability
        free_bank     = self.bank_gbp - after_exposure
        required_free = self.bank_gbp * BUFFER_PCT
        if free_bank < required_free:
            log.warning(
                "Liability buffer breach: placing this bet would leave £%.2f free "
                "(need ≥ £%.2f = %.0f%% of bank) — skipped",
                free_bank, required_free, BUFFER_PCT * 100,
            )
            return False
        return True


class DailyLossTracker:
    """
    2E — Track realised P&L within each calendar day (UTC).
    Halts new bet placement once daily loss exceeds MAX_DAILY_LOSS_PCT of
    the bank at the start of that day. Resets automatically at midnight UTC.
    """

    def __init__(self, bank_gbp: float):
        self._day_start_bank = bank_gbp
        self._day_pnl        = 0.0
        self._today          = ""
        self._halted         = False

    def _roll_day(self, today: str, current_bank: float):
        if self._today != today:
            self._today          = today
            self._day_start_bank = current_bank
            self._day_pnl        = 0.0
            self._halted         = False

    def record_pnl(self, pnl: float, current_bank: float):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._roll_day(today, current_bank)
        self._day_pnl += pnl
        limit = self._day_start_bank * MAX_DAILY_LOSS_PCT
        if not self._halted and self._day_pnl < -limit:
            self._halted = True
            log.warning(
                "Daily loss limit reached: lost £%.2f today (limit £%.2f = %.0f%% of £%.2f) "
                "— trading halted until %s UTC midnight",
                -self._day_pnl, limit, MAX_DAILY_LOSS_PCT * 100,
                self._day_start_bank, today,
            )

    def is_halted(self, current_bank: float) -> bool:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._roll_day(today, current_bank)
        return self._halted


class ProfitHarvester:
    """
    Locks in profits by resetting the active bank to the cycle start bank
    whenever the bank grows by HARVEST_THRESHOLD (50%) above cycle start.

    In paper trade mode: logs the harvest event only.
    In live mode:        logs the harvest event and flags the withdrawal amount.
    """

    def __init__(self, cycle_start_bank: float):
        self._cycle_start = cycle_start_bank
        self._total_harvested = 0.0
        self._harvest_count   = 0

    def check(self, current_bank: float) -> float:
        """
        Call after every settled bet. Returns the active bank to use for
        subsequent stake sizing (either current_bank unchanged, or reset to
        cycle start after a harvest).
        """
        trigger = self._cycle_start * (1.0 + HARVEST_THRESHOLD)
        if current_bank < trigger:
            return current_bank

        amount = current_bank - self._cycle_start
        self._total_harvested += amount
        self._harvest_count   += 1

        if PAPER_TRADE:
            log.info(
                "harvest trigger [paper]: bank at £%.2f, would withdraw £%.2f "
                "→ reset to £%.2f (harvest #%d, total harvested £%.2f)",
                current_bank, amount, self._cycle_start,
                self._harvest_count, self._total_harvested,
            )
        else:
            log.warning(
                "HARVEST TRIGGER: bank at £%.2f — withdraw £%.2f to return to £%.2f. "
                "ACTION REQUIRED. (harvest #%d, total harvested £%.2f)",
                current_bank, amount, self._cycle_start,
                self._harvest_count, self._total_harvested,
            )

        return self._cycle_start

    @property
    def total_harvested(self) -> float:
        return self._total_harvested

    @property
    def harvest_count(self) -> int:
        return self._harvest_count
