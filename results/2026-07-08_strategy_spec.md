# Strategy Specification — Baseline (as of 2026-07-08)

Snapshot of the strategy and backtest configuration BEFORE the Phase-1 stress test.
Results: `2026-07-08_baseline_backtest.txt`, `2026-07-08_spread_analysis.txt`
Code: `data/bsp_backtest.py`, `data/spread_analysis.py` (as of this date)

## Strategy

LAY on Betfair when Pinnacle's opening odds exceed the reference price by >1%.

- **Signal**: `PSopen / ref > 1.01` where ref depends on league (below)
- **Entry**: Betfair open price (first LTP of match day), LAY side
- **Probabilities**: de-vigged Pinnacle 3-way — `p = (1/PS_out) / (1/PSH + 1/PSD + 1/PSA)`
- **Staking**: ¹⁄₃ Kelly for LAY: `fkl = q − p(L−1)/(1−c)`, `liability = ⅓ · fkl · bank`,
  `stake = liability/(L−1)`
- **Commission**: 2% | **Min stake**: £2 | **Start bank**: £2,000 | **No stake/liability cap**

## Active combos & best signal per league

| League | Side | Signal reference |
|--------|------|------------------|
| SP2 La Liga 2 | Away LAY | BFOpen |
| T1 Süper Lig | Away LAY | BOTH (B365 AND BFOpen) |
| I2 Serie B | Home LAY | BFOpen |
| E2 League 1 | Draw LAY | B365 |
| E3 League 2 | Away LAY | BOTH (B365 AND BFOpen) |

## Data

- Football-data.co.uk fixtures 2019-20 → 2025-26 (PS/B365/Avg columns)
- Betfair Basic-tier historical LTPs, 98,765 markets, fixture match coverage ~93%
- `bf_open` = first LTP of match day; `bf_close` = last LTP before in-play/suspension
- Matching: `data/matching/fixture_matcher.py` (exact → alias → fuzzy, threshold 95)

## Headline results (in-sample, uncapped, 2% commission)

Combined single shared bank, best-per-league signals, BF Open entry:

| Spread | Bets | Yield | Sharpe | MaxDD | Final Bank |
|--------|------|-------|--------|-------|------------|
| None | 2,764 | +46.6% | 2.38 | −44.4% | £150.1m |
| +2 ticks | 1,651 | +55.2% | 1.93 | −39.7% | £10.9m |
| +5 ticks | 762 | +74.3% | 1.80 | −31.6% | £1.14m |
| +5% | 1,023 | +74.6% | 1.52 | −34.0% | £1.13m |

6/7 profitable years in every BF-Open spread scenario (2020 negative).
BF Close variant: profitable but much weaker (£9.8k final, MaxDD −54%).

Spread convention: applied to signal AND entry for Open scenarios (same moment);
signal raw / entry adjusted for Close scenarios.

## Known caveats (why the stress test exists)

1. bf_open tradeability unverified — first LTP may be stale/thin; no order-book depth data
2. Possible lookahead: football-data PS snapshot timing vs bf_open timing unknown
3. Double in-sample selection: combos AND per-league signals chosen on full history
4. Kelly sizing treats de-vigged Pinnacle as true probability
5. 2% commission assumes discount status (UK base is 5%)
6. No liquidity/stake cap — compounding results are notional, not deployable
7. Intraday compounding: same-weekend bets sized off unsettled P&L

## Phase-1 stress test plan (next)

- 5% commission variant
- Stake caps (£100/£200/£500/uncapped) + flat-stake yield view
- Threshold sensitivity (1.005/1.01/1.02/1.03) under spread
- Walk-forward: select signals on 2019–2022, evaluate untouched on 2023–2025
