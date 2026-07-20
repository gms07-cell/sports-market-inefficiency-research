# Research scripts index

This folder is a research log, not a library — each script was written to
answer a specific question during development, in roughly the order below.
Scripts marked **(final)** feed the numbers quoted in the top-level README;
the rest are the validation and dead-end work that got there, kept for
transparency rather than deleted.

Raw data (Betfair `.bz2` market files, large derived CSVs) is gitignored —
see the top-level README's *Data sources* section for how to regenerate it.

## 1. Data acquisition

| Script | Purpose |
|---|---|
| `bf_historic_downloader.py` | Automates Betfair's Historical Data API (login, list, download) — replaces manual browser downloads |
| `ingestion.py` | Downloads results + closing bookmaker odds from football-data.co.uk |
| `betfair_download.py`, `bf_api_probe.py`, `bf_list_data.py`, `bf_probe2.py`, `bf_probe3.py`, `bf_probe4.py` | Early, exploratory probes of the Betfair API before `bf_historic_downloader.py` consolidated the working approach |

## 2. Parsing raw market data

| Script | Purpose |
|---|---|
| `betfair_bsp_parser.py` | Parses football Match Odds `.bz2` streams into open/close prices |
| `basic_time_parse.py` | Re-parses with real per-message timestamps into hours-before-kickoff checkpoints — the fix for the lookahead-bias issue described in the top-level README |
| `tennis_parse.py` | Same, for tennis Match Odds markets (2-way) |
| `ou_parser.py` | Parses Over/Under 2.5 markets, joined via Betfair `eventId` |
| `pro_depth_analysis.py`, `tennis_pro_depth.py` | Parse Betfair PRO-tier (order-book depth) samples — used only to estimate realistic liquidity, not for signal backtesting |

## 3. Fixture matching

| Script | Purpose |
|---|---|
| `matching/fixture_matcher.py` | Reconciles football-data.co.uk fixtures to Betfair markets (team-name normalisation + fuzzy matching) |
| `matching/audit.py` | Coverage/quality checks on the matching output |
| `tennis_match_and_backtest.py` | Same reconciliation for tennis (surname-based matching against Pinnacle) |

## 4. Strategy validation — Pinnacle vs Betfair **(final)**

| Script | Purpose |
|---|---|
| `honest_backtest.py` | **(final)** Football walk-forward backtest on real timestamped prices |
| `tennis_wf_stats.py` | **(final)** Tennis walk-forward backtest on real timestamped prices |
| `edge_decay_analysis.py` | Measures how the edge decays from market-open to kickoff — informed the entry-window choice used live |
| `eu_league_validate.py`, `newleague_honest_scan.py`, `newleague_threshold_sweep.py`, `newleague_walkforward.py`, `multi_league_scan.py` | League-by-league expansion and threshold-sensitivity testing |
| `combined_portfolio.py`, `portfolio_full_stats.py` | **(final)** Combines football + tennis into the single portfolio quoted in the top-level README |
| `bsp_backtest.py`, `spread_analysis.py`, `stress_test.py` | Execution-cost robustness checks (spread, commission, staking) |
| `tennis_by_tournament.py`, `tennis_proxy_scan.py`, `tennis_stats.py`, `tennis_walkforward.py` | Tennis-specific breakdowns (by tournament tier, proxy-vs-real-price comparison) |

## 5. Strategy validation — DrawFade **(final)**

| Script | Purpose |
|---|---|
| `drawfade_honest_backtest.py` | **(final)** Re-validates the existing DrawFade model on real Betfair prices |
| `drawfade_all_leagues.py` | **(final)** Tests DrawFade across all 14 available leagues — the source of the "one league only" finding in the top-level README |

## 6. Rejected hypotheses (kept as evidence of process)

| Script | Purpose | Result |
|---|---|---|
| `clv_honest_backtest.py` | Poisson goals-model pricing strategy | Rejected — negative Sharpe across 14 leagues |
| `correlated_market_lag_test.py` | Match Odds → Over/Under lag hypothesis | Rejected — no lag detected |
| `hr_steam_test.py` | Horse-racing price-momentum hypothesis | Rejected — no edge found |
