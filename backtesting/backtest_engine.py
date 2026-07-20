"""
Walk-forward backtesting engine — DrawFade strategy only.

Train window: TRAIN_SEASONS
Test window:  TEST_SEASONS

For each match in the test set:
  1. Fit DrawBiasModel on training data
  2. Generate lay-draw signal using B365 draw odds
  3. Simulate bet at those odds with 2% commission
  4. Record P&L
"""

import logging

import pandas as pd

from config import BETFAIR_COMMISSION, TRAIN_SEASONS, TEST_SEASONS
from data.ingestion import download_all
from models.draw_bias import DrawBiasModel
from backtesting.metrics import compute_all

log = logging.getLogger(__name__)


def run_backtest(verbose: bool = True) -> dict:
    """
    Run walk-forward DrawFade backtest.
    Returns dict with strategy metrics.
    """
    log.info("=== DrawFade walk-forward backtest ===")
    log.info("Train: %s  |  Test: %s", TRAIN_SEASONS, TEST_SEASONS)

    log.info("Downloading training data…")
    train_df = download_all(seasons=TRAIN_SEASONS)
    log.info("Downloading test data…")
    test_df  = download_all(seasons=TEST_SEASONS)

    if train_df.empty or test_df.empty:
        log.error("Data download failed. Check connectivity.")
        return {}

    log.info("Train rows: %d  |  Test rows: %d", len(train_df), len(test_df))

    draw_model = DrawBiasModel().fit(train_df)
    bets       = _backtest_draw(test_df, draw_model)

    if not bets:
        log.warning("No DrawFade bets generated in test period")
        return {}

    bets_df = pd.DataFrame(bets)
    m       = compute_all(bets_df)

    if verbose:
        _print_metrics(m)

    return {"DrawFade": m}


def _backtest_draw(test_df: pd.DataFrame, model: DrawBiasModel) -> list[dict]:
    """Lay the draw when overpriced vs historical frequency."""
    bets = []

    for _, row in test_df.iterrows():
        league    = row.get("Div", "")
        draw_odds = row.get("B365D")
        if pd.isna(draw_odds) or draw_odds <= 0:
            continue

        should_lay, edge = model.should_lay_draw(league, draw_odds)
        if not should_lay or edge <= 0:
            continue

        ftr = row.get("FTR", "")
        won = (ftr != "D")  # layer wins when it's NOT a draw

        stake     = 10.0
        liability = stake * (draw_odds - 1)
        pnl       = stake * (1 - BETFAIR_COMMISSION) if won else -liability

        bets.append({
            "date":         row["Date"],
            "strategy":     "DrawFade",
            "league":       league,
            "home":         row.get("HomeTeam", ""),
            "away":         row.get("AwayTeam", ""),
            "outcome":      "lay_draw",
            "stake":        stake,
            "bet_odds":     draw_odds,
            "closing_odds": row.get("BbMxD", draw_odds),
            "model_prob":   model.bias_for(league).get("actual_draw_freq", 0.3),
            "edge":         edge,
            "pnl":          pnl,
            "won":          int(won),
        })

    return bets


def _print_metrics(m: dict):
    print(f"\n{'═'*50}")
    print(f"  Strategy: DrawFade")
    print(f"{'─'*50}")
    print(f"  Bets:         {m.get('n_bets', 0)}")
    print(f"  ROI:          {m.get('roi_pct', 0):.2f}%")
    print(f"  Win rate:     {m.get('win_rate_pct', 0):.1f}%")
    print(f"  Total P&L:    £{m.get('total_pnl', 0):.2f}")
    sortino     = m.get("sortino", 0)
    sortino_str = "∞ (fixed stakes)" if sortino == float("inf") else f"{sortino:.3f}"
    print(f"  Sharpe:       {m.get('sharpe', 0):.3f}")
    print(f"  Sortino:      {sortino_str}")
    print(f"  Max drawdown: {m.get('max_drawdown_pct', 0):.1f}%")
    print(f"  CLV:          {m.get('clv', 0):.4f}")
    print(f"  Avg odds:     {m.get('avg_odds', 0):.2f}")
    print(f"{'═'*50}")
