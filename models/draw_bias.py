"""
Draw Bias model.

Betfair bettors consistently overprice draws in lower leagues. This model
quantifies that bias per league and generates LAY signals when the bias
is large enough to trade after commission.
"""

import logging

import numpy as np
import pandas as pd

from config import DRAW_FADE_THRESHOLD

log = logging.getLogger(__name__)


class DrawBiasModel:
    def __init__(self):
        self._bias: dict[str, dict] = {}  # league → stats
        self._history: pd.DataFrame = pd.DataFrame()
        self.is_fitted = False

    def fit(self, df: pd.DataFrame) -> "DrawBiasModel":
        """
        Compute historical draw frequency and average B365 draw implied
        probability per league.
        """
        # Keep completed match history for rolling draw rate queries
        cols = [c for c in ["Date", "Div", "FTR"] if c in df.columns]
        self._history = df[cols].dropna(subset=["FTR"]).copy()
        if "Date" in self._history.columns:
            self._history["Date"] = pd.to_datetime(self._history["Date"], errors="coerce")
            self._history = self._history.dropna(subset=["Date"])

        for league, grp in df.groupby("Div"):
            grp = grp.dropna(subset=["FTR"])
            if len(grp) < 50:
                continue

            actual_draw_freq = (grp["FTR"] == "D").mean()

            # B365 implied draw probability (where available)
            if "B365D" in grp.columns:
                valid = grp["B365D"].dropna()
                avg_implied = (1.0 / valid).mean() if len(valid) > 0 else np.nan
            else:
                avg_implied = np.nan

            self._bias[league] = {
                "actual_draw_freq":  float(actual_draw_freq),
                "avg_b365_implied":  float(avg_implied) if not np.isnan(avg_implied) else None,
                "overround":         (float(avg_implied) / float(actual_draw_freq))
                                     if (not np.isnan(avg_implied) and actual_draw_freq > 0)
                                     else None,
                "n_matches":         len(grp),
            }

        self.is_fitted = True
        log.info("DrawBiasModel fitted on %d leagues", len(self._bias))
        return self

    def bias_for(self, league: str) -> dict:
        return self._bias.get(league, {})

    def rolling_draw_rate(self, league: str, as_of_date, days: int = 60) -> float | None:
        """
        Returns the draw rate for `league` over the `days` days ending on (but not
        including) `as_of_date`. Returns None if fewer than 10 completed matches exist
        in that window (not enough data to be meaningful).
        """
        if self._history.empty:
            return None
        as_of = pd.Timestamp(as_of_date)
        cutoff = as_of - pd.Timedelta(days=days)
        mask = (
            (self._history["Div"] == league) &
            (self._history["Date"] >= cutoff) &
            (self._history["Date"] < as_of)
        )
        window = self._history[mask]
        if len(window) < 10:
            return None
        return float((window["FTR"] == "D").mean())

    def should_lay_draw(
        self,
        league: str,
        current_betfair_draw_odds: float,
    ) -> tuple[bool, float]:
        """
        Returns (should_lay, edge_fraction).

        We lay the draw when:
          betfair_implied_draw_prob > actual_historical_draw_freq * DRAW_FADE_THRESHOLD

        Edge fraction = (bf_implied - actual_freq) / actual_freq
        """
        stats = self._bias.get(league)
        if stats is None:
            return False, 0.0

        actual_freq = stats.get("actual_draw_freq", 0.0)
        if actual_freq <= 0:
            return False, 0.0

        bf_implied = 1.0 / current_betfair_draw_odds if current_betfair_draw_odds > 0 else 0.0
        ratio = bf_implied / actual_freq

        edge = bf_implied - actual_freq   # positive = Betfair overprices draws
        should_lay = ratio >= DRAW_FADE_THRESHOLD

        return should_lay, float(edge)

    def summary(self) -> pd.DataFrame:
        rows = []
        for league, stats in self._bias.items():
            rows.append({"league": league, **stats})
        return pd.DataFrame(rows)
