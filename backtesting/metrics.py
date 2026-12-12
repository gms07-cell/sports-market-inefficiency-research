"""Performance metrics for backtesting output."""

import numpy as np
import pandas as pd


def sharpe_ratio(returns: np.ndarray, periods_per_year: float = 252) -> float:
    """Annualised Sharpe ratio from a series of per-bet returns."""
    if len(returns) < 2:
        return 0.0
    mean = np.mean(returns)
    std  = np.std(returns, ddof=1)
    if std == 0:
        return 0.0
    return float(mean / std * np.sqrt(periods_per_year))


def sortino_ratio(returns: np.ndarray, periods_per_year: float = 252) -> float:
    """Annualised Sortino ratio (downside deviation only)."""
    if len(returns) < 2:
        return 0.0
    mean = np.mean(returns)
    downside = returns[returns < 0]
    if len(downside) < 2:
        return float("inf") if mean > 0 else 0.0
    downside_std = np.std(downside, ddof=1)
    if downside_std < 1e-9:
        # All losses identical (e.g. fixed-stake flat bets) — Sortino is
        # effectively infinite when mean > 0; use Sharpe as proxy instead.
        return float("inf") if mean > 0 else 0.0
    return float(mean / downside_std * np.sqrt(periods_per_year))


def max_drawdown(cumulative_pnl: np.ndarray) -> float:
    """
    Maximum peak-to-trough drawdown as a fraction of the starting bank.
    Prepends 0 so drawdowns from flat start are captured correctly.
    Returns a negative fraction (e.g. -0.12 = 12% drawdown).
    """
    if len(cumulative_pnl) == 0:
        return 0.0
    series = np.concatenate([[0.0], cumulative_pnl])
    starting_bank = 1000.0   # normalise against a £1000 bank (backtest uses £10 stakes)
    peak = np.maximum.accumulate(series + starting_bank)
    drawdown = (series + starting_bank - peak) / peak
    return float(drawdown.min())


def clv_metric(bet_odds: np.ndarray, closing_odds: np.ndarray) -> float:
    """
    Average CLV = mean( log(bet_odds / closing_odds) ).
    Positive means we consistently got better prices than closing.
    """
    valid = (bet_odds > 0) & (closing_odds > 0)
    if valid.sum() == 0:
        return 0.0
    return float(np.mean(np.log(bet_odds[valid] / closing_odds[valid])))


def roi(stakes: np.ndarray, pnl: np.ndarray) -> float:
    total_stake = stakes.sum()
    if total_stake == 0:
        return 0.0
    return float(pnl.sum() / total_stake)


def win_rate(outcomes: np.ndarray) -> float:
    """outcomes: 1 = won, 0 = lost."""
    if len(outcomes) == 0:
        return 0.0
    return float(outcomes.mean())


def compute_all(df: pd.DataFrame) -> dict:
    """
    df must have columns: pnl, stake, bet_odds, closing_odds, won (0/1).
    Returns a dict of all metrics.
    """
    pnl_arr     = df["pnl"].values.astype(float)
    stake_arr   = df["stake"].values.astype(float)
    bet_arr     = df["bet_odds"].values.astype(float)
    closing_arr = df["closing_odds"].values.astype(float)
    won_arr     = df["won"].values.astype(float)

    cumulative = np.cumsum(pnl_arr)
    # Use normalised returns for Sharpe; use raw P&L for Sortino
    # (normalised returns have zero downside variance for fixed-stake bets)
    returns    = pnl_arr / np.where(stake_arr > 0, stake_arr, 1.0)
    n = len(pnl_arr)

    return {
        "n_bets":           len(df),
        "total_pnl":        float(pnl_arr.sum()),
        "roi_pct":          roi(stake_arr, pnl_arr) * 100,
        "win_rate_pct":     win_rate(won_arr) * 100,
        "sharpe":           sharpe_ratio(returns, periods_per_year=n),
        "sortino":          sortino_ratio(pnl_arr, periods_per_year=n),
        "max_drawdown_pct": max_drawdown(cumulative) * 100,
        "clv":              clv_metric(bet_arr, closing_arr),
        "avg_odds":         float(np.mean(bet_arr[bet_arr > 0])) if (bet_arr > 0).any() else 0.0,
        "avg_stake":        float(stake_arr.mean()),
    }
