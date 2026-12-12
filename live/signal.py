"""
Signal engine — de-vig, lay-Kelly, threshold check.
====================================================
Pure functions, no I/O, so they are unit-testable and reproduce the exact
formulas validated in the backtest (data/bsp_backtest.py, honest_backtest.py).

Formulas (must match research):
  de-vig:   p_out = (1/PS_out) / (1/PSH + 1/PSD + 1/PSA)
  lay Kelly: fkl  = q - p*(L-1)/(1-c),   q = 1 - p
  liability = kelly_frac * fkl * bank
  stake     = liability / (L - 1)
  signal fires when:  PS_out / L > threshold  AND  fkl > 0
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Optional
from math import isfinite

# ── Strategy constants (from validated backtest) ──────────────────────────────
BETFAIR_COMMISSION = 0.02     # user confirmed 2% discount rate available
KELLY_FRACTION     = 1 / 3    # ¹⁄₃ Kelly
MIN_STAKE          = 2.00     # Betfair minimum
DEFAULT_THRESHOLD  = 1.03     # research: 1.03 best out-of-sample (filters Pinnacle noise band)


@dataclass
class PinnacleOdds:
    """Three-way 1X2 prices from Pinnacle for one fixture, at one moment."""
    home: float
    draw: float
    away: float

    def implied(self) -> tuple[float, float, float]:
        """De-vigged (normalised) probabilities for (home, draw, away)."""
        rh, rd, ra = 1 / self.home, 1 / self.draw, 1 / self.away
        ov = rh + rd + ra
        return rh / ov, rd / ov, ra / ov

    def prob(self, outcome: str) -> float:
        ph, pd, pa = self.implied()
        return {"H": ph, "D": pd, "A": pa}[outcome]

    @property
    def overround(self) -> float:
        return 1 / self.home + 1 / self.draw + 1 / self.away


def lay_kelly_fraction(p: float, lay_price: float,
                       commission: float = BETFAIR_COMMISSION) -> float:
    """
    Optimal fraction of bank to risk as LIABILITY when laying at `lay_price`,
    given true win-probability-of-the-backer `p`. Returns 0 if no edge.
    """
    q = 1 - p                      # prob the lay wins (outcome does NOT happen)
    L = lay_price
    fkl = q - (p * (L - 1)) / (1 - commission)
    return max(fkl, 0.0)


@dataclass
class TennisResult:
    fires: bool
    reason: str
    lay_player: str                # the underdog we'd lay
    lay_price: float               # Betfair price we'd take
    prob: float                    # de-vigged Pinnacle prob the underdog wins
    ratio: float                   # ps_dog / lay_price (divergence measure)
    kelly_fkl: float
    topup_stake: float
    topup_liability: float


def evaluate_tennis_underdog(
    ps_fav: float, ps_dog: float, dog_name: str,
    lay_price: Optional[float], lay_size_available: float, bank: float,
    already_filled_liability: float = 0.0,
    *,
    threshold: float = DEFAULT_THRESHOLD,
    odds_lo: float = 2.0, odds_hi: float = 3.0,
    kelly_fraction: float = KELLY_FRACTION,
    commission: float = BETFAIR_COMMISSION,
    min_stake: float = MIN_STAKE,
    stake_cap: Optional[float] = None,
) -> TennisResult:
    """
    Tennis paper strategy: LAY the underdog (higher Pinnacle price) when its
    Betfair lay price sits in [odds_lo, odds_hi) and Pinnacle prices it even
    longer than Betfair (ps_dog / lay_price > threshold). 2-way de-vig.

    ps_fav / ps_dog: current Pinnacle prices for favourite / underdog.
    lay_price: Betfair price we'd actually take on the underdog (spread-adjusted
               by caller = the real best-lay offer). Anchor to CURRENT Pinnacle.
    """
    if not (isfinite(ps_fav) and isfinite(ps_dog) and 1 < ps_fav < ps_dog):
        return TennisResult(False, "no distinct underdog", dog_name, 0, 0, 0, 0, 0, 0)
    p = (1 / ps_dog) / ((1 / ps_dog) + (1 / ps_fav))   # de-vig: prob underdog wins

    def _reject(reason, ratio=0.0, fkl=0.0):
        return TennisResult(False, reason, dog_name, lay_price or 0.0, p, ratio, fkl, 0.0, 0.0)

    if lay_price is None or not isfinite(lay_price) or lay_price <= 1.0:
        return _reject("no lay price available")
    if not all(isfinite(v) and v >= 0 for v in (lay_size_available, bank, already_filled_liability)):
        return _reject("invalid liquidity, bank or existing exposure")
    if not (odds_lo <= lay_price < odds_hi):
        return _reject(f"lay price {lay_price} outside band [{odds_lo},{odds_hi})")
    ratio = ps_dog / lay_price
    if ratio <= threshold:
        return _reject(f"below threshold ({ratio:.4f} <= {threshold})", ratio)
    fkl = lay_kelly_fraction(p, lay_price, commission)
    if fkl <= 0:
        return _reject(f"no Kelly edge (fkl={fkl:.4f})", ratio, fkl)

    target_liability = kelly_fraction * fkl * bank
    topup_liability = target_liability - already_filled_liability
    if topup_liability <= 0:
        return _reject("target already filled", ratio, fkl)
    stake = topup_liability / (lay_price - 1)
    if stake_cap is not None and stake > stake_cap:
        stake = stake_cap; topup_liability = stake * (lay_price - 1)
    if stake > lay_size_available:
        stake = lay_size_available; topup_liability = stake * (lay_price - 1)
    if stake < min_stake:
        return _reject(f"top-up £{stake:.2f} below min £{min_stake:.2f}", ratio, fkl)

    return TennisResult(True, "fires", dog_name, lay_price, p, ratio, fkl,
                        round(stake, 2), round(topup_liability, 2))


@dataclass
class SignalResult:
    fires: bool
    reason: str                    # human-readable why / why-not
    outcome: str                   # H / D / A
    lay_price: float               # price we would take (book best-lay + spread)
    prob: float                    # de-vigged Pinnacle prob of the outcome
    ratio: float                   # PS_out / lay_price  (the divergence measure)
    kelly_fkl: float               # lay-Kelly liability fraction
    target_liability: float        # ¹⁄₃-Kelly liability this pass wants IN TOTAL
    target_stake: float            # corresponding backer's stake
    topup_liability: float         # liability to add now (target minus already filled)
    topup_stake: float             # stake to add now


def evaluate(
    pinnacle: PinnacleOdds,
    outcome: str,
    lay_price: Optional[float],
    lay_size_available: float,
    bank: float,
    already_filled_liability: float = 0.0,
    *,
    threshold: float = DEFAULT_THRESHOLD,
    kelly_fraction: float = KELLY_FRACTION,
    commission: float = BETFAIR_COMMISSION,
    min_stake: float = MIN_STAKE,
    stake_cap: Optional[float] = None,
) -> SignalResult:
    """
    Decide whether — and how much — to lay `outcome` right now.

    lay_price:  the price we would actually TAKE (already spread-adjusted by caller,
                i.e. the best price with real size sitting on the lay side).
    already_filled_liability: liability we've accumulated on this outcome in earlier
                passes AT OR BELOW the current edge — subtracted from the target so we
                only ever top up (never chase at worse prices).

    Anchoring rule: `pinnacle` MUST be the current live price, not a frozen opener.
    """
    if not all(isfinite(v) and v > 1 for v in (pinnacle.home, pinnacle.draw, pinnacle.away)):
        return SignalResult(False, "invalid reference price", outcome, 0, 0, 0, 0, 0, 0, 0, 0)
    p = pinnacle.prob(outcome)

    def _reject(reason: str, ratio: float = 0.0, fkl: float = 0.0) -> SignalResult:
        return SignalResult(False, reason, outcome, lay_price or 0.0, p, ratio,
                            fkl, 0.0, 0.0, 0.0, 0.0)

    if lay_price is None or not isfinite(lay_price) or lay_price <= 1.0:
        return _reject("no lay price available")
    if not all(isfinite(v) and v >= 0 for v in (lay_size_available, bank, already_filled_liability)):
        return _reject("invalid liquidity, bank or existing exposure")

    # divergence measure: raw Pinnacle price of the outcome / price we'd lay at
    ratio = getattr(pinnacle, outcome_attr(outcome)) / lay_price
    if ratio <= threshold:
        return _reject(f"below threshold ({ratio:.4f} <= {threshold})", ratio)

    fkl = lay_kelly_fraction(p, lay_price, commission)
    if fkl <= 0:
        return _reject(f"no Kelly edge at this price (fkl={fkl:.4f})", ratio, fkl)

    target_liability = kelly_fraction * fkl * bank
    topup_liability = target_liability - already_filled_liability
    if topup_liability <= 0:
        return _reject("target already filled at this-or-better edge", ratio, fkl)

    # convert liability → backer's stake (what Betfair calls "size" on a lay)
    stake = topup_liability / (lay_price - 1)

    # apply per-bet stake cap (liquidity proxy) if given
    if stake_cap is not None and stake > stake_cap:
        stake = stake_cap
        topup_liability = stake * (lay_price - 1)

    # cannot take more than what's sitting in the book
    if stake > lay_size_available:
        stake = lay_size_available
        topup_liability = stake * (lay_price - 1)

    if stake < min_stake:
        return _reject(f"top-up stake £{stake:.2f} below min £{min_stake:.2f}", ratio, fkl)

    return SignalResult(
        fires=True,
        reason="fires",
        outcome=outcome,
        lay_price=lay_price,
        prob=p,
        ratio=ratio,
        kelly_fkl=fkl,
        target_liability=target_liability,
        target_stake=target_liability / (lay_price - 1),
        topup_liability=topup_liability,
        topup_stake=stake,
    )


def outcome_attr(outcome: str) -> str:
    return {"H": "home", "D": "draw", "A": "away"}[outcome]
