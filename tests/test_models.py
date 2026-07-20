"""Unit tests for DrawFade model, risk manager, price rounding, and metrics."""

import numpy as np
import pandas as pd
import pytest

from models.draw_bias import DrawBiasModel
from execution.risk_manager import kelly_stake, lay_liability
from execution.order_manager import _round_betfair_price
from backtesting.metrics import sharpe_ratio, max_drawdown, clv_metric, roi


def _make_match_df(n: int = 200) -> pd.DataFrame:
    rng        = np.random.default_rng(42)
    home_goals = rng.poisson(1.5, n)
    away_goals = rng.poisson(1.1, n)
    ftr        = np.where(home_goals > away_goals, "H",
                  np.where(home_goals == away_goals, "D", "A"))
    return pd.DataFrame({
        "Div":      "E1",
        "Season":   "2223",
        "Date":     pd.date_range("2022-08-01", periods=n, freq="3D"),
        "HomeTeam": [f"TeamH{i % 10}" for i in range(n)],
        "AwayTeam": [f"TeamA{i % 10}" for i in range(n)],
        "FTHG":     home_goals.astype(float),
        "FTAG":     away_goals.astype(float),
        "FTR":      ftr,
        "B365D":    3.2,
        "BbMxD":    3.30,
    })


# ── DrawBiasModel ──────────────────────────────────────────────────────────────

class TestDrawBiasModel:
    def test_fit(self):
        df    = _make_match_df(200)
        model = DrawBiasModel().fit(df)
        assert model.is_fitted
        stats = model.bias_for("E1")
        assert 0 < stats["actual_draw_freq"] < 1

    def test_should_lay_when_overpriced(self):
        df     = _make_match_df(200)
        model  = DrawBiasModel().fit(df)
        actual = model._bias["E1"]["actual_draw_freq"]
        # Odds implying 10% more probability than actual → should lay
        overpriced_odds = 1.0 / (actual * 1.10)
        should_lay, edge = model.should_lay_draw("E1", overpriced_odds)
        assert should_lay
        assert edge > 0

    def test_no_lay_when_fairly_priced(self):
        df     = _make_match_df(200)
        model  = DrawBiasModel().fit(df)
        actual = model._bias["E1"]["actual_draw_freq"]
        fair_odds = 1.0 / actual
        should_lay, _ = model.should_lay_draw("E1", fair_odds)
        assert not should_lay

    def test_rolling_draw_rate(self):
        df    = _make_match_df(200)
        model = DrawBiasModel().fit(df)
        rate  = model.rolling_draw_rate("E1", pd.Timestamp("2023-06-01"))
        assert rate is None or 0 <= rate <= 1

    def test_unknown_league_returns_no_lay(self):
        df    = _make_match_df(200)
        model = DrawBiasModel().fit(df)
        should_lay, edge = model.should_lay_draw("XX", 3.2)
        assert not should_lay
        assert edge == 0.0


# ── Kelly / stake sizing ───────────────────────────────────────────────────────

class TestKelly:
    def test_positive_kelly_back(self):
        stake = kelly_stake(model_prob=0.50, decimal_odds=2.20, bank_gbp=1000)
        assert stake >= 2.0
        assert stake <= 10.0  # ≤ 1% of £1000

    def test_negative_kelly_returns_zero(self):
        stake = kelly_stake(model_prob=0.45, decimal_odds=2.0, bank_gbp=1000)
        assert stake == 0.0

    def test_min_bet_threshold(self):
        stake = kelly_stake(model_prob=0.51, decimal_odds=2.01, bank_gbp=50)
        assert stake == 0.0 or stake >= 2.0

    def test_lay_stake_with_edge(self):
        stake = kelly_stake(model_prob=0.28, decimal_odds=3.5, bank_gbp=1000, side="LAY")
        assert stake >= 0.0

    def test_lay_smaller_than_back_due_to_commission(self):
        # LAY Kelly must be ≤ equivalent BACK Kelly (commission reduces net gain)
        back  = kelly_stake(model_prob=0.50, decimal_odds=2.0, bank_gbp=1000, side="BACK")
        lay   = kelly_stake(model_prob=0.50, decimal_odds=2.0, bank_gbp=1000, side="LAY")
        assert lay <= back

    def test_liability(self):
        liability = lay_liability(10.0, 3.5)
        assert abs(liability - 25.0) < 0.01


# ── Betfair price rounding ─────────────────────────────────────────────────────

class TestPriceRounding:
    def test_low_price(self):
        assert _round_betfair_price(1.055) == pytest.approx(1.05, abs=0.001)

    def test_mid_price(self):
        assert _round_betfair_price(3.14) in [3.10, 3.15]

    def test_high_price(self):
        assert _round_betfair_price(11.3) in [11.0, 11.5]


# ── Backtest metrics ───────────────────────────────────────────────────────────

class TestMetrics:
    def test_sharpe_positive(self):
        returns = np.array([0.02, 0.01, -0.005, 0.03, 0.015])
        assert sharpe_ratio(returns) > 0

    def test_max_drawdown(self):
        cumulative = np.array([0, 5, 10, 8, 12, 9, 15], dtype=float)
        dd = max_drawdown(cumulative)
        assert dd < 0
        assert dd >= -1.0

    def test_clv_positive_when_beating_closing(self):
        bet     = np.array([2.2, 3.1, 1.9])
        closing = np.array([2.0, 3.0, 1.8])
        assert clv_metric(bet, closing) > 0

    def test_roi(self):
        stakes = np.array([10.0, 10.0, 10.0])
        pnl    = np.array([5.0, -10.0, 8.0])
        assert abs(roi(stakes, pnl) - 0.1) < 0.001
