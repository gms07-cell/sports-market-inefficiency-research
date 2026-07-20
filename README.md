# Sports-Market Inefficiency Research & Trading System

A research project and live paper-trading system exploring pricing inefficiencies
on the Betfair Exchange — primarily divergence between Pinnacle (the sharpest
reference bookmaker) and Betfair's own market, plus an independent
market-structure bias in how draws are priced. Covers football and tennis.

**Status: paper-trading only, private repo, no real capital deployed.** The
live pipeline runs on a scheduled loop and logs intended bets against real
market prices to compare live performance against backtested expectations —
the standard gate before any capital would go live.

---

## Why this exists

Betting exchanges are peer-to-peer markets, not bookmakers — Betfair takes a
commission and has no incentive to limit winners, unlike a soft bookmaker.
That makes them one of the few retail-accessible venues where a genuine,
statistically-validated pricing edge can actually be captured at scale rather
than getting your account restricted. This project treats it as a market
microstructure research problem: find real, mechanism-backed inefficiencies,
validate them rigorously, and only then consider deploying capital.

## The core method

1. **Signal**: Pinnacle's odds are treated as the best available estimate of
   true probability (widely regarded as the sharpest book in the industry).
   When Pinnacle prices an outcome meaningfully differently from Betfair's
   current price, that gap is the signal.
2. **Execution**: lay (bet against) the mispriced outcome on Betfair.
3. **Validation**: every result in this repo is walk-forward tested — the
   selection/threshold/side is chosen on one time period and evaluated,
   untouched, on a later period. Anything that only works in-sample is
   explicitly rejected, not reported as a finding.

A methodology note worth being upfront about: an early version of this
project used Betfair's *first recorded price of the day* as the "opening"
price. Re-parsing with real timestamps showed that price was often **2–4 days
stale** relative to Pinnacle's snapshot — a lookahead bias that inflated
early results. The current codebase uses timestamped checkpoints (hours
before kickoff) throughout specifically to avoid this class of error; see
[`PINNACLE_STRATEGY_WRITEUP.md`](PINNACLE_STRATEGY_WRITEUP.md) for the full
account.

## What's validated (and what isn't)

| Strategy | Result | Sample | Notes |
|---|---|---|---|
| **Pinnacle-vs-Betfair, combined** (football + tennis) | **+9.8% yield, 1.68 Sharpe** | 3,049 bets, 2019–2025, walk-forward | Multiple leagues + ATP/WTA; commission and stake caps modelled |
| **DrawFade** (lay the draw vs. historical frequency) | **Sharpe 1.31**, one league only | League One (England), 796 bets | Tested across 14 leagues on real execution prices — worked in exactly **one**; every other league was flat or strongly negative (e.g. −18% to −32% yield) and was correctly excluded, not averaged in |

Three further hypotheses were tested with the same rigor and **rejected** —
recorded here because a negative result under walk-forward is still a real
finding, and because a research log that only reports wins isn't credible:

- **Goals-based (Poisson) pricing model** — backed home/away when a
  team-strength model disagreed with the market. Combined yield −4.0%,
  Sharpe ≈ −1.3 across 14 leagues; the model was simply less well-calibrated
  than the market it was trying to beat.
- **Cross-market lag** (Match Odds → Over/Under 2.5) — hypothesis was that a
  thinner, less-watched market would lag a move in the more liquid one.
  Tested on 2,315 fixtures / ~12,000 checkpoint-pairs: markets moved together,
  no exploitable lag at hourly resolution.
- **Horse-racing steam continuation** — hypothesis that a shortening price
  underreacts (informed money arriving gradually). Tested on 1,556 races:
  closing prices were fully calibrated regardless of how much a horse had
  moved beforehand. Mainstream UK racing turned out to be too efficient for
  this signal, unlike the thinner football/tennis markets above.

All backtests use real, timestamped Betfair execution prices — not a
bookmaker-average proxy — after an earlier version of this project found that
proxy prices materially overstate real edge.

## Architecture

```
live/            Current live paper-trading system (actively cron-scheduled)
  signal.py        Core de-vig / Kelly / threshold logic (unit-tested)
  pipeline.py       Signal evaluation loop
  betfair_live.py    Betfair Exchange API client (delayed key)
  pinnacle_feed.py   Live Pinnacle odds feed (The Odds API)
  football_paper.py, tennis_paper.py, drawfade_paper.py
                     Per-strategy live signal generation
  settlement.py     Settles logged bets against results, tracks P&L
  scheduler.py      Cron entry point — runs all strategies + settlement
  dashboard.py      Generates a static HTML status dashboard

data/            Research scripts — backtests, validation, data pipelines
  bf_historic_downloader.py   Automates Betfair's historical-data API
  fixture_matcher.py (matching/)  Reconciles fixtures across data sources
  *_honest_backtest.py, *_walkforward.py   Walk-forward validation scripts
  See data/README.md for a full index.

strategies/, models/    Strategy logic + statistical models (DrawFade, Poisson)
execution/              Betfair client, order/risk management (legacy runner)
monitoring/             SQLite logging + terminal dashboard (legacy runner)
main.py                 Original standalone DrawFade-only runner
tests/                  Unit tests (pytest, no live connection required)
```

Two ways to run this exist because the project grew in two phases: `main.py`
is the original single-strategy (DrawFade) automation loop; `live/` is the
current system, built to add the Pinnacle-based strategies and unify
scheduling, settlement, and monitoring under one cron job. `live/` is what's
actually running.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in Betfair + Odds API credentials — see below
pytest tests/ -v       # all tests run with no live connection
```

**Credentials needed** (`.env`):
- `BETFAIR_USERNAME` / `BETFAIR_PASSWORD` / `BETFAIR_APP_KEY` — a free
  Betfair account and a **delayed** API key are enough for paper trading
  (see [SETUP.md](SETUP.md)).
- `ODDS_API_KEY` — Pinnacle odds feed via [The Odds API](https://the-odds-api.com)
  (free tier available).

**Run a backtest:**
```bash
python data/honest_backtest.py          # football, walk-forward, real prices
python data/tennis_wf_stats.py          # tennis, walk-forward, real prices
python data/drawfade_honest_backtest.py # DrawFade, real prices
```

**Run the live paper pipeline once:**
```bash
PYTHONPATH=. python3 live/scheduler.py --once
```

In production this runs on a cron schedule (every 30 minutes); the scheduler
self-throttles against each API's rate limits and only evaluates fixtures
inside each strategy's validated entry window.

## Data sources

- **[football-data.co.uk](https://football-data.co.uk)** — historical results
  and closing bookmaker odds, free.
- **[tennis-data.co.uk](https://tennis-data.co.uk)** — historical ATP/WTA
  results and Pinnacle odds, free.
- **[The Odds API](https://the-odds-api.com)** — live Pinnacle odds feed.
- **Betfair Historical Data API** — real exchange prices, automated via
  `data/bf_historic_downloader.py` (requires a Betfair account with
  purchased historical data access; raw files are not included in this repo,
  both for size and because redistributing Betfair's data isn't permitted).

## Known limitations

- **Liquidity-capped, not infinitely scalable.** Backtest "final bank" figures
  under full Kelly compounding are illustrative, not achievable — real
  markets in these leagues can typically absorb roughly £100–500 per bet
  before moving the price. All headline figures above use realistic stake
  caps, not uncapped Kelly.
- **Paper-tested, not live-capital-tested.** The live pipeline validates that
  real-time signal generation and execution assumptions match the backtest;
  it has not yet run for long enough, or with real stakes, to confirm live
  performance matches backtested performance.
- **Sample sizes vary by strategy.** The combined portfolio result (3,049
  bets) is reasonably powered; DrawFade's single surviving league (796 bets)
  is smaller and the yield estimate is correspondingly less precise.
- **Threshold and league selection involve researcher judgement**, mitigated
  by walk-forward testing throughout, but not eliminated by it.

## Further reading

- [`PINNACLE_STRATEGY_WRITEUP.md`](PINNACLE_STRATEGY_WRITEUP.md) — full
  technical write-up of the core strategy, methodology, and known biases.
- [`live/README.md`](live/README.md) — live pipeline design and status.
- [`data/README.md`](data/README.md) — index of research/validation scripts.
- [`SETUP.md`](SETUP.md) — detailed setup and troubleshooting guide.
