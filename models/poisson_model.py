"""
Poisson goals model for home/away win probability estimation.

Estimates per-team attack and defense ratings from historical match data,
then uses bivariate Poisson to compute P(home win), P(draw), P(away win).

Design:
  - Attack rating  = team's avg goals scored / league avg goals scored (same venue)
  - Defense rating = team's avg goals conceded / league avg goals conceded (same venue)
  - E[home goals]  = home_attack × away_defense × league_avg_home_goals × HOME_ADVANTAGE
  - E[away goals]  = away_attack × home_defense × league_avg_away_goals
  - Ratings are per-league and per-venue (home/away split)
  - Minimum 8 prior matches at each venue required before rating is trusted;
    falls back to league mean (1.0) if insufficient data
"""

import logging
from typing import Optional

import numpy as np
import pandas as pd
from scipy.stats import poisson

from config import HOME_ADVANTAGE

log = logging.getLogger(__name__)

MAX_GOALS = 10   # truncate Poisson at 10 goals per side (P(X>10) < 0.01%)
MIN_MATCHES = 8  # minimum prior matches per venue before using team rating


class PoissonModel:
    def __init__(self):
        self._ratings: dict[str, dict] = {}   # (league, team) → ratings dict
        self._league_avg: dict[str, dict] = {}  # league → {avg_hg, avg_ag}
        self.is_fitted = False

    # ── Fitting ───────────────────────────────────────────────────────────────

    def fit(self, df: pd.DataFrame) -> "PoissonModel":
        """
        Fit on a completed-match DataFrame. Expects columns:
          Div, HomeTeam, AwayTeam, FTHG, FTAG
        All rows are used as training data — pass only rows prior to the
        match you intend to predict (expanding window in backtest).
        """
        df = df.dropna(subset=["FTHG", "FTAG", "HomeTeam", "AwayTeam", "Div"])
        self._ratings.clear()
        self._league_avg.clear()

        for league, grp in df.groupby("Div"):
            avg_hg = grp["FTHG"].mean()
            avg_ag = grp["FTAG"].mean()
            if avg_hg == 0 or avg_ag == 0:
                continue
            self._league_avg[league] = {"avg_hg": avg_hg, "avg_ag": avg_ag}

            teams = set(grp["HomeTeam"]) | set(grp["AwayTeam"])
            for team in teams:
                home_rows = grp[grp["HomeTeam"] == team]
                away_rows = grp[grp["AwayTeam"] == team]

                h_att = (home_rows["FTHG"].mean() / avg_hg
                         if len(home_rows) >= MIN_MATCHES else 1.0)
                h_def = (home_rows["FTAG"].mean() / avg_ag
                         if len(home_rows) >= MIN_MATCHES else 1.0)
                a_att = (away_rows["FTAG"].mean() / avg_ag
                         if len(away_rows) >= MIN_MATCHES else 1.0)
                a_def = (away_rows["FTHG"].mean() / avg_hg
                         if len(away_rows) >= MIN_MATCHES else 1.0)

                self._ratings[(league, team)] = {
                    "h_att": float(h_att), "h_def": float(h_def),
                    "a_att": float(a_att), "a_def": float(a_def),
                    "home_matches": len(home_rows),
                    "away_matches": len(away_rows),
                }

        self.is_fitted = bool(self._league_avg)
        log.info(
            "PoissonModel fitted — %d leagues, %d team-league pairs",
            len(self._league_avg), len(self._ratings),
        )
        return self

    # ── Prediction ────────────────────────────────────────────────────────────

    def predict(
        self,
        home_team: str,
        away_team: str,
        league: str,
    ) -> Optional[tuple[float, float, float]]:
        """
        Returns (p_home, p_draw, p_away) or None if league unknown.
        """
        avgs = self._league_avg.get(league)
        if avgs is None:
            return None

        avg_hg = avgs["avg_hg"]
        avg_ag = avgs["avg_ag"]

        hr = self._ratings.get((league, home_team), {})
        ar = self._ratings.get((league, away_team), {})

        lam_h = (hr.get("h_att", 1.0) * ar.get("a_def", 1.0)
                 * avg_hg * HOME_ADVANTAGE)
        lam_a = (ar.get("a_att", 1.0) * hr.get("h_def", 1.0)
                 * avg_ag)

        return _bivariate_poisson(lam_h, lam_a)

    def ratings_for(self, league: str, team: str) -> dict:
        return self._ratings.get((league, team), {})


# ── Internal helpers ──────────────────────────────────────────────────────────

def _bivariate_poisson(lam_h: float, lam_a: float) -> tuple[float, float, float]:
    """P(home win), P(draw), P(away win) from independent Poisson lambdas."""
    lam_h = max(lam_h, 1e-6)
    lam_a = max(lam_a, 1e-6)

    hg = np.arange(MAX_GOALS + 1)
    ag = np.arange(MAX_GOALS + 1)

    ph = poisson.pmf(hg, lam_h)   # shape (11,)
    pa = poisson.pmf(ag, lam_a)   # shape (11,)

    grid = np.outer(ph, pa)        # grid[i,j] = P(home=i, away=j)

    p_home = float(np.tril(grid, -1).sum())   # home_goals > away_goals
    p_draw = float(np.trace(grid))
    p_away = float(np.triu(grid,  1).sum())

    # Normalise for truncation rounding
    total = p_home + p_draw + p_away
    if total > 0:
        p_home /= total
        p_draw /= total
        p_away /= total

    return p_home, p_draw, p_away
