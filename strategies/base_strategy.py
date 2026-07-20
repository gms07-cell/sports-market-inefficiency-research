"""Abstract base class for all strategies."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Signal:
    strategy:    str
    league:      str
    home_team:   str
    away_team:   str
    market_type: str          # 'MATCH_ODDS', 'OVER_UNDER_25', 'BOTH_TEAMS_TO_SCORE'
    selection:   str          # 'home', 'draw', 'away', 'over', 'under', 'yes', 'no'
    side:        str          # 'BACK' or 'LAY'
    model_prob:  float
    betfair_prob: float
    edge:        float        # fraction: positive = we have edge
    kelly_stake: float        # recommended stake in GBP (already sized)
    confidence:  float = 0.0  # 0-1 composite confidence
    fixture_id:  Optional[str] = None
    notes:       str = ""

    @property
    def fair_odds(self) -> float:
        return 1.0 / self.model_prob if self.model_prob > 0 else 999.0

    @property
    def betfair_odds(self) -> float:
        return 1.0 / self.betfair_prob if self.betfair_prob > 0 else 999.0

    def is_valid(self) -> bool:
        return (
            self.edge > 0
            and self.kelly_stake >= 2.0  # Betfair minimum
            and 0 < self.model_prob < 1
            and 0 < self.betfair_prob < 1
        )

    def __repr__(self) -> str:
        return (
            f"Signal({self.strategy} | {self.home_team} vs {self.away_team} "
            f"| {self.market_type}/{self.selection} {self.side} "
            f"@ {self.betfair_odds:.2f} | edge={self.edge:.1%} | stake=£{self.kelly_stake:.2f})"
        )


class BaseStrategy(ABC):
    name: str = "base"

    @abstractmethod
    def generate_signals(self, fixtures: list[dict], bank_gbp: float) -> list[Signal]:
        """
        Given a list of upcoming fixture dicts and current bank size,
        return a list of Signal objects.

        Each fixture dict must contain at minimum:
          home_team, away_team, league, kick_off (datetime),
          betfair_market_id (optional), betfair_odds (dict)
        """
        ...
