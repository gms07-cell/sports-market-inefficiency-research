# Setup Guide

> These notes cover the older standalone runner. For the offline research demo, start with the [current README](README.md#run-a-small-example). The historical estimates below are exploratory.


## Step 1 — Create a Free Betfair Account + API Credentials

1. Go to [betfair.com](https://www.betfair.com) and register a free account.
2. Once registered, navigate to **Account > Security Settings > API**.
3. Click **"Create API Application"**:
   - Application Name: anything (e.g. `QuantBot`)
   - Select **"Exchange"** access
   - Note down the **Application Key** (this is your `BETFAIR_APP_KEY`)
4. For **live trading**, you need a minimum deposit (£5–£10 is sufficient to
   unlock API access). For **paper trading only**, no deposit is needed but
   login still requires a registered account.
5. Your credentials:
   - `BETFAIR_USERNAME` = your Betfair email or username
   - `BETFAIR_PASSWORD` = your Betfair password
   - `BETFAIR_APP_KEY`  = the key from step 3 (starts with a random string)

> `.env.example` contains placeholders only. A **delayed** key (free) is
> enough for paper trading; a live key requires a small funded deposit.

---

## Step 2 — Install Python Dependencies

Requires Python 3.11 or 3.12.

```bash
cd sports-market-inefficiency-research   # or wherever you cloned this repo
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Verify installation:
```bash
python -c "import betfairlightweight; import sklearn; print('OK')"
```

---

## Step 3 — Fill in the .env File

```bash
cp .env.example .env
```

Edit `.env`:

```
BETFAIR_USERNAME=your_betfair_username
BETFAIR_PASSWORD=your_betfair_password
BETFAIR_APP_KEY=your_app_key_here
PAPER_TRADE=true
PAPER_BANK_GBP=1000
```

> Never commit `.env` to git. It is already in `.gitignore` (add it if needed).

---

## Step 4 — Run the Backtest

Before placing any real bets, validate the system on historical data:

```bash
python main.py backtest
```

This will:
1. Download ~5 seasons of data for all 6 leagues from football-data.co.uk
   (first run takes 2–5 minutes; data is cached locally in `data/cache/`)
2. Train models on seasons 2019–2024
3. Test on seasons 2023–2025 (walk-forward, no data leakage)
4. Print per-strategy and combined metrics

**Expected output example:**
```
══════════════════════════════════════════════════
  Strategy: CLV
──────────────────────────────────────────────────
  Bets:          312
  ROI:           4.8%
  Win rate:      46.2%
  Total P&L:     £150.14
  Sharpe:        1.62
  Sortino:       2.11
  Max drawdown:  -12.3%
  CLV:           0.0284
  Avg odds:      2.47
```

If combined Sharpe < 1.0, the system prints a warning explaining which
strategies are underperforming.

---

## Step 5 — Paper Trading

Paper trading runs the full live loop but simulates all bets:

```bash
python main.py paper
```

The system will:
- Log into Betfair (or warn if credentials are wrong)
- Run a morning refresh at 07:00 UTC (also runs once on startup)
- Generate signals for today's fixtures
- Simulate bet placements (logged to `monitoring/bets.db`)
- Display live dashboard in terminal

Let it run for at least 2–4 weeks to observe signal generation across
multiple matchdays before going live.

**Check paper P&L:**
```bash
python -c "
from monitoring.logger import get_pnl_summary
print(get_pnl_summary())
"
```

---

## Step 6 — Going Live

When you are satisfied with paper trading results:

1. Ensure `.env` has `PAPER_TRADE=false`
2. Verify Betfair account has sufficient funds
3. Start with a conservative bank (£200–£500 recommended for initial live run)
4. Update `PAPER_BANK_GBP` in `.env` to match your actual Betfair balance

```bash
python main.py live
```

**Recommended pre-live checklist:**
- [ ] Betfair account funded with at least your intended starting bank
- [ ] API key confirmed working (`python main.py paper` runs without auth errors)
- [ ] Backtest Sharpe ≥ 1.0 on most recent 2 test seasons
- [ ] At least 2 weeks of paper trading observed
- [ ] You understand the limitations documented in README.md
- [ ] `MAX_BET_FRACTION = 0.02` (2%) in `config.py` — do not increase this initially
- [ ] `KELLY_FRACTION = 0.25` (quarter Kelly) in `config.py`

---

## Monitoring

View all bets in the SQLite database:

```bash
sqlite3 monitoring/bets.db "SELECT * FROM bets ORDER BY ts DESC LIMIT 20;"
sqlite3 monitoring/bets.db "SELECT outcome, COUNT(*), SUM(pnl_gbp) FROM settlements GROUP BY outcome;"
```

Or use any SQLite GUI (TablePlus, DB Browser for SQLite).

---

## Running Tests

```bash
pytest tests/ -v
```

All tests should pass without a Betfair connection.

---

## Adjusting Thresholds

Key parameters in `config.py`:

| Parameter | Default | Effect |
|---|---|---|
| `KELLY_FRACTION` | 0.25 | Reduce to 0.10 for very conservative sizing |
| `MAX_BET_FRACTION` | 0.02 | Max 2% of bank per bet |
| `CLV_EDGE_THRESHOLD` | 0.03 | Increase to reduce bet frequency |
| `POISSON_EDGE_THRESHOLD` | 0.04 | Same |
| `DRAW_FADE_THRESHOLD` | 1.06 | Increase for more selective draw fades |
| `LIQUIDITY_MIN_GBP` | 1000 | Increase to only trade liquid markets |

---

## Troubleshooting

**"No data downloaded"**
- Check internet connectivity
- football-data.co.uk may have rate limits; wait 60s and retry

**"Betfair login failed"**
- Verify credentials in `.env`
- Check Betfair account isn't locked (2FA may be required — disable for API)
- Ensure APP_KEY matches the application type (Exchange, not Sportsbook)

**"No signals today"**
- Edge thresholds may be too high for current market conditions
- Try `POISSON_EDGE_THRESHOLD = 0.03` in `config.py`
- Check that Betfair markets are returning odds (run `python main.py paper`)

**Import errors**
- Ensure you activated the virtual environment: `source .venv/bin/activate`
- Reinstall: `pip install -r requirements.txt`
