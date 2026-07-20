"""Draw Fade strategy: LAY the draw when Betfair overprices it vs historical frequency."""

import logging

from config import (
    DRAW_FADE_THRESHOLD, ODDS_MOVEMENT_FILTER,
    MINIMUM_LIQUIDITY, VOLUME_CAP_PCT,
    VOLUME_CAP_BY_LEAGUE, ODDS_FILTER_BY_LEAGUE,
    DRAW_RATE_CEILING,
)
from models.draw_bias import DrawBiasModel
from execution.risk_manager import kelly_stake, lay_liability
from strategies.base_strategy import BaseStrategy, Signal

log = logging.getLogger(__name__)


class DrawFadeStrategy(BaseStrategy):
    name = "DrawFade"

    def __init__(self, model: DrawBiasModel):
        self.model = model

    def generate_signals(self, fixtures: list[dict], bank_gbp: float) -> list[Signal]:
        if not self.model.is_fitted:
            log.warning("DrawBiasModel not fitted — skipping DrawFade signals")
            return []

        signals = []
        _circuit_breaker_logged: set[str] = set()  # avoid log spam per league per call

        for fix in fixtures:
            bf_odds   = fix.get("betfair_odds", {})
            draw_odds = bf_odds.get("draw", 0.0)
            if draw_odds <= 0:
                continue

            league     = fix.get("league", "")
            home_team  = fix.get("home_team", "")
            away_team  = fix.get("away_team", "")
            fixture_id = fix.get("fixture_id", "")

            # ── Circuit breaker ────────────────────────────────────────────────
            fixture_date = fix.get("kick_off")
            rolling_rate = self.model.rolling_draw_rate(league, fixture_date) if fixture_date else None
            if rolling_rate is not None and rolling_rate > DRAW_RATE_CEILING:
                if league not in _circuit_breaker_logged:
                    log.warning(
                        "circuit breaker active: %s draw rate at %.1f%% — above %.0f%% ceiling",
                        league, rolling_rate * 100, DRAW_RATE_CEILING * 100,
                    )
                    _circuit_breaker_logged.add(league)
                continue

            should_lay, edge = self.model.should_lay_draw(league, draw_odds)
            if not should_lay or edge <= 0:
                continue

            # ── Odds movement gate ─────────────────────────────────────────────
            odds_direction    = "unknown"
            league_wants_filter = ODDS_FILTER_BY_LEAGUE.get(league, ODDS_MOVEMENT_FILTER)
            if league_wants_filter and fixture_id:
                from monitoring.logger import get_odds_movement, log_blocked_bet
                movement      = get_odds_movement(fixture_id)
                odds_direction = movement.get("direction", "unknown")

                if odds_direction == "falling":
                    log_blocked_bet(
                        fixture_id = fixture_id,
                        home_team  = home_team,
                        away_team  = away_team,
                        league     = league,
                        reason     = "odds_falling",
                        draw_odds  = draw_odds,
                        direction  = odds_direction,
                        edge       = edge,
                    )
                    continue
                elif odds_direction == "rising":
                    log.info(
                        "DrawFade %s v %s: sharp agreement (odds rising)", home_team, away_team
                    )
                else:
                    log.debug(
                        "DrawFade %s v %s: odds %s — proceeding", home_team, away_team, odds_direction
                    )

            # ── Liquidity gate ─────────────────────────────────────────────────
            draw_volume = fix.get("draw_volume") or fix.get("matched_gbp", 0.0)
            if draw_volume < MINIMUM_LIQUIDITY:
                from monitoring.logger import log_blocked_bet
                log_blocked_bet(
                    fixture_id = fixture_id,
                    home_team  = home_team,
                    away_team  = away_team,
                    league     = league,
                    reason     = "insufficient_liquidity",
                    draw_odds  = draw_odds,
                    direction  = odds_direction,
                    edge       = edge,
                )
                continue

            # ── Core DrawFade logic ────────────────────────────────────────────
            stats     = self.model.bias_for(league)
            draw_freq = stats.get("actual_draw_freq", 0.3)

            stake = kelly_stake(
                model_prob   = draw_freq,
                decimal_odds = draw_odds,
                bank_gbp     = bank_gbp,
                side         = "LAY",
            )

            # Hard cap: per-league fraction of draw selection volume
            volume_cap = draw_volume * VOLUME_CAP_BY_LEAGUE.get(league, VOLUME_CAP_PCT)
            stake      = min(stake, volume_cap)

            if stake < 2.0:
                continue

            liability = lay_liability(stake, draw_odds)

            signals.append(Signal(
                strategy     = self.name,
                league       = league,
                home_team    = home_team,
                away_team    = away_team,
                market_type  = "MATCH_ODDS",
                selection    = "draw",
                side         = "LAY",
                model_prob   = draw_freq,
                betfair_prob = 1.0 / draw_odds,
                edge         = edge,
                kelly_stake  = stake,
                confidence   = min(edge / 0.08, 1.0),
                fixture_id   = fixture_id,
                notes        = (
                    f"draw_actual={draw_freq:.1%} "
                    f"bf_implied={1/draw_odds:.1%} "
                    f"odds_dir={odds_direction} "
                    f"vol=£{draw_volume:.0f} "
                    f"liability=£{liability:.2f}"
                ),
            ))

        return signals
