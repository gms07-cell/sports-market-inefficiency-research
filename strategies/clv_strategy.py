"""
CLV (Closing Line Value) strategy.

BACK home or away wins when our Poisson model shows edge against the
opening market average odds AND the closing line moved in our favour
(market subsequently agreed with our assessment).

Independence from DrawFade:
  - Different selection: home/away wins only (never draws)
  - Different side: BACK (DrawFade is LAY)
  - Different model: Poisson goals (DrawFade uses frequency bias)
  - Different market signal: model vs opening price (DrawFade uses overround ratio)

CLV measurement:
  - Entry odds    = AvgH / AvgA (market average opening)
  - Closing odds  = AvgCH / AvgCA (market average closing)
  - CLV fraction  = entry_odds / closing_odds - 1
    Positive CLV → we got better odds than the market settled at → sharp signal
  - Average CLV > 0 across all bets = evidence the model is genuinely sharp
"""

import logging
from datetime import date as date_type

import pandas as pd

from config import CLV_EDGE_THRESHOLD, KELLY_FRACTION, MAX_BET_FRACTION, MIN_BET_GBP, BETFAIR_COMMISSION
from models.poisson_model import PoissonModel
from execution.risk_manager import kelly_stake
from strategies.base_strategy import BaseStrategy, Signal

log = logging.getLogger(__name__)

# Minimum CLV to confirm signal is sharp (0 = any positive CLV accepted)
MIN_CLV = 0.0


class CLVStrategy(BaseStrategy):
    name = "CLV"

    def __init__(self, model: PoissonModel):
        self.model = model

    def generate_signals(self, fixtures: list[dict], bank_gbp: float) -> list[Signal]:
        """
        Expects each fixture dict to contain:
          home_team, away_team, league, fixture_id,
          betfair_odds: {home: float, away: float},
          avg_open_odds: {home: float, away: float},   ← market average at open
          avg_close_odds: {home: float, away: float},  ← market average at close (if available)
        """
        if not self.model.is_fitted:
            log.warning("PoissonModel not fitted — skipping CLV signals")
            return []

        signals = []
        for fix in fixtures:
            league     = fix.get("league", "")
            home_team  = fix.get("home_team", "")
            away_team  = fix.get("away_team", "")
            fixture_id = fix.get("fixture_id", "")

            probs = self.model.predict(home_team, away_team, league)
            if probs is None:
                continue
            p_home, p_draw, p_away = probs

            # Use Betfair live odds as entry price, avg open as signal reference
            bf_odds    = fix.get("betfair_odds", {})
            avg_open   = fix.get("avg_open_odds", {})
            avg_close  = fix.get("avg_close_odds", {})

            for selection, model_prob, open_key in [
                ("home", p_home, "home"),
                ("away", p_away, "away"),
            ]:
                entry_odds = bf_odds.get(selection, 0.0)
                if entry_odds <= 1.0:
                    continue

                open_odds  = avg_open.get(selection, entry_odds)
                close_odds = avg_close.get(selection, None)

                # CLV: did the closing line move toward our selection?
                clv = None
                if close_odds and close_odds > 1.0 and open_odds > 1.0:
                    clv = open_odds / close_odds - 1.0  # positive = line shortened (good)

                # Edge vs opening market price (our primary signal)
                open_implied = 1.0 / open_odds if open_odds > 0 else 0.0
                edge = model_prob - open_implied   # positive = model more bullish than market

                if edge < CLV_EDGE_THRESHOLD:
                    continue

                # Require positive CLV if we have closing data
                if clv is not None and clv < MIN_CLV:
                    log.debug(
                        "CLV %s v %s %s: edge %.1f%% but CLV negative (%.1f%%) — skip",
                        home_team, away_team, selection, edge * 100, clv * 100,
                    )
                    continue

                stake = kelly_stake(
                    model_prob   = model_prob,
                    decimal_odds = entry_odds,
                    bank_gbp     = bank_gbp,
                    side         = "BACK",
                )
                if stake < MIN_BET_GBP:
                    continue

                betfair_prob = 1.0 / entry_odds

                signals.append(Signal(
                    strategy     = self.name,
                    league       = league,
                    home_team    = home_team,
                    away_team    = away_team,
                    market_type  = "MATCH_ODDS",
                    selection    = selection,
                    side         = "BACK",
                    model_prob   = model_prob,
                    betfair_prob = betfair_prob,
                    edge         = edge,
                    kelly_stake  = stake,
                    confidence   = min(edge / 0.08, 1.0),
                    fixture_id   = fixture_id,
                    notes        = (
                        f"model_p={model_prob:.1%} "
                        f"open_implied={open_implied:.1%} "
                        f"edge={edge:.1%} "
                        f"clv={clv:+.1%}" if clv is not None else
                        f"model_p={model_prob:.1%} "
                        f"open_implied={open_implied:.1%} "
                        f"edge={edge:.1%} clv=n/a"
                    ),
                ))

        return signals
