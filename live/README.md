# Live Pinnacle-vs-Betfair Paper Pipeline

Paper-trading implementation of the lay strategy validated in `data/` and
`results/`. Logs *intended* fills — places no real money — so we can compare
live signal-vs-fill reality against the backtest before risking capital.

## Status

| Component | State |
|-----------|-------|
| `signal.py` — de-vig, lay-Kelly, threshold | ✅ done, 11/11 tests (`tests/test_signal.py`) |
| `pipeline.py` — three-pass loop, top-up ladder | ✅ done, 4/4 tests (`tests/test_pipeline.py`) |
| `run_paper.py --demo` — end-to-end mock run | ✅ works, no keys needed |
| Betfair book provider | ✅ wired to existing `execution/betfair_client.py` (needs `betfairlightweight` + keys) |
| Pinnacle feed (`TheOddsApiFeed`) | ⚠️ wired, needs `THE_ODDS_API_KEY` + field-mapping confirmation |
| Live fixture discovery (Betfair catalogue → division tag) | ⛔ remaining wiring step |

## Design rules (enforced in code + tests)

1. **Anchor to CURRENT Pinnacle**, never a frozen opener — a frozen anchor turns
   real news into fake buy signals (`test_news_move_does_not_manufacture_signal`).
2. **Price-dependent top-up** — each pass only adds the liability the *current*
   edge justifies, minus what's already filled. Never chase at worse prices
   (`test_no_topup_when_target_met`).
3. **Take the book** — fills capped by real size sitting on the lay side; no
   passive resting offers in thin markets (`test_capped_by_available_liquidity`).

## Parameters (from research)

- Threshold **1.03** (best out-of-sample; filters Pinnacle's ~4% noise band)
- **¹⁄₃ Kelly**, 2% commission, £2 min stake
- Three passes: **T−24h / T−12h / T−6h** (edge decays after T−12h; liquidity
  peaks ~T−6h — see `results/2026-07-09_edge_decay_report.txt`)
- Lay outcomes: SP2→A, T1→A, I2→H, E2→D, E3→A

## Run

```bash
python3 live/run_paper.py --demo --cap 200      # mock, no keys
python3 tests/test_signal.py                    # signal unit tests
python3 tests/test_pipeline.py                  # pipeline e2e tests
```

## To go live (your inputs needed)

1. **Betfair App Key** — confirm status (may already exist from historical purchase),
   set `BETFAIR_USERNAME/PASSWORD/APP_KEY`, `pip install betfairlightweight`.
2. **Pinnacle feed** — subscribe to a source (The Odds API includes Pinnacle);
   set `THE_ODDS_API_KEY`; confirm the five `SPORT_KEYS` against their catalogue.
3. Then the last code step is live fixture discovery (Betfair `listMarketCatalogue`
   → tag division), after which `run_paper.py --pass T-24h` runs the real loop.

Target: paper-live for the 2026-27 opening weekends (EFL early Aug, T1/SP2/I2 mid-Aug).
