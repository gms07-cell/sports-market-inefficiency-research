"""Central configuration — all thresholds, constants, and league codes live here."""

from pathlib import Path

# ── Paths ──────────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent
CACHE_DIR = BASE_DIR / "data" / "cache"
DB_PATH = BASE_DIR / "monitoring" / "bets.db"

# ── Leagues ────────────────────────────────────────────────────────────────────
# English Football League only — consistent edge confirmed across 15-year backtest
LEAGUES = {
    # betfair_id verified live 2026-07-15 via list_competitions — the previous
    # E1 id (10932509) was actually the PREMIER LEAGUE, not the Championship.
    "E1": {"name": "Championship", "country": "England", "betfair_id": "7129730"},
    "E2": {"name": "League 1",     "country": "England", "betfair_id": "35"},
    "E3": {"name": "League 2",     "country": "England", "betfair_id": "37"},
}
ACTIVE_LEAGUES = ["E1", "E2", "E3"]

# Per-league volume caps (fraction of draw-selection matched volume)
VOLUME_CAP_BY_LEAGUE = {"E1": 0.05, "E2": 0.05, "E3": 0.03}

# Per-league odds-movement filter flag
ODDS_FILTER_BY_LEAGUE = {"E1": True, "E2": True, "E3": True}

# ── Seasons ────────────────────────────────────────────────────────────────────
# Recent 6 seasons used for normal train/test cycle
ALL_SEASONS   = ["1920", "2021", "2122", "2223", "2324", "2425", "2526"]
TRAIN_SEASONS = ["1920", "2021", "2122", "2223", "2324"]  # ends May 2024
TEST_SEASONS  = ["2425", "2526"]                           # starts Aug 2024
CURRENT_SEASON = "2526"

# Full 16-season history for extended walk-forward validation
HISTORY_SEASONS = [
    "1011", "1112", "1213", "1314", "1415",
    "1516", "1617", "1718", "1819", "1920",
    "2021", "2122", "2223", "2324", "2425", "2526",
]

FOOTBALL_DATA_BASE_URL = "https://www.football-data.co.uk/mmz4281"

# ── Model hyper-parameters ─────────────────────────────────────────────────────
HOME_ADVANTAGE = 1.20
POISSON_SIMS   = 50_000
FORM_WINDOW    = 5

# ── Circuit breaker ────────────────────────────────────────────────────────────
DRAW_RATE_CEILING = 0.33   # halt DrawFade signals when rolling 60-day draw rate exceeds this

# ── Profit harvesting ──────────────────────────────────────────────────────────
HARVEST_THRESHOLD = 0.50   # harvest when bank is 50% above cycle start bank

# ── Edge thresholds ────────────────────────────────────────────────────────────
CLV_EDGE_THRESHOLD  = 0.04   # model_prob must exceed opening implied by at least 4pp
DRAW_FADE_THRESHOLD = 1.06   # lay when bf_implied > actual_draw_freq * 1.06

# ── Odds movement filter ───────────────────────────────────────────────────────
ODDS_MOVEMENT_FILTER    = True   # global switch (per-league override via ODDS_FILTER_BY_LEAGUE)
ODDS_MOVEMENT_THRESHOLD = 0.02   # "falling" = odds down >2% vs 2 hours ago

# ── Liquidity filter ───────────────────────────────────────────────────────────
MINIMUM_LIQUIDITY = 2_000  # min £2k matched on draw selection
VOLUME_CAP_PCT    = 0.03   # fallback cap if league not in VOLUME_CAP_BY_LEAGUE

# ── Kelly / stake sizing ───────────────────────────────────────────────────────
KELLY_FRACTION    = 0.25   # quarter-Kelly — do not increase without explicit instruction
MAX_STAKE_PCT     = 0.01   # hard cap: never more than 1% of current bank per bet
MIN_STAKE         = 2.00   # Betfair minimum lay stake
BUFFER_PCT        = 0.30   # keep 30% of bank free from open liabilities at all times
MAX_DAILY_LOSS_PCT = 0.05  # stop placing bets once daily loss exceeds 5% of start-of-day bank

# ── Execution ──────────────────────────────────────────────────────────────────
BETFAIR_COMMISSION = 0.02
MAX_BET_FRACTION   = MAX_STAKE_PCT  # alias — risk_manager.py imports this name
MIN_BET_GBP           = MIN_STAKE      # alias used by risk_manager.py
LIQUIDITY_MIN_GBP     = 1_000
ODDS_DRIFT_LIMIT      = 0.05
UNMATCHED_CANCEL_SEC  = 60
SESSION_REFRESH_HOURS = 3.5
BEST_EXECUTION_TOLERANCE = 0.03

# ── Automation schedule ────────────────────────────────────────────────────────
MORNING_REFRESH_HOUR = 7
PREMATCH_WINDOW_MIN  = 30

# ── Paper trading ──────────────────────────────────────────────────────────────
PAPER_TRADE    = True
PAPER_BANK_GBP = 1_000.0
