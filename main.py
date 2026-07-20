"""
Entry point. Orchestrates the full automation loop:
  07:00 UTC — refresh data, retrain model, generate pre-match signals
  T-30 min  — place bets if signal still valid
  Post-match — settle bets, update bank, check profit harvest

Run modes:
  python main.py backtest      # run walk-forward backtest only
  python main.py paper         # paper trading (default)
  python main.py live          # live trading (requires funded Betfair account)
"""

import logging
import sys
import time
from datetime import datetime, timezone, timedelta

import schedule
from dotenv import load_dotenv

# ── Bootstrap ──────────────────────────────────────────────────────────────────
load_dotenv()

from config import (
    PAPER_TRADE, PAPER_BANK_GBP, LEAGUES,
    MORNING_REFRESH_HOUR, PREMATCH_WINDOW_MIN,
)
from monitoring.logger import init_db, log_signal, log_bank_snapshot, get_pnl_summary
from monitoring.dashboard import render_dashboard, print_signal, print_bet_placed
from data.ingestion import download_all, refresh_current_season
from models.draw_bias import DrawBiasModel
from strategies.draw_fade_strategy import DrawFadeStrategy
from execution.betfair_client import BetfairClient
from execution.order_manager import OrderManager
from execution.risk_manager import ExposureTracker, ProfitHarvester

log = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)-25s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# ── Global state ───────────────────────────────────────────────────────────────
_bank_gbp: float = PAPER_BANK_GBP
_model: DrawBiasModel = None
_strategy: DrawFadeStrategy = None
_signals_today: list = []
_betfair: BetfairClient = None
_order_mgr: OrderManager = None
_profit_harvester: ProfitHarvester = None


# ── Model initialisation ───────────────────────────────────────────────────────

def init_model(full_df):
    global _model, _strategy
    log.info("Fitting DrawBiasModel…")
    draw = DrawBiasModel().fit(full_df)
    _model = draw
    _strategy = DrawFadeStrategy(draw)
    log.info("Model fitted. Strategy ready.")


# ── Morning refresh ────────────────────────────────────────────────────────────

def morning_refresh():
    global _signals_today, _bank_gbp
    log.info("=== Morning refresh ===")

    _signals_today = []
    refresh_current_season()
    full_df = download_all()

    if full_df.empty:
        log.error("No data available — skipping morning refresh")
        return

    init_model(full_df)

    if _betfair is None or not _betfair._logged_in:
        log.info("Betfair not connected — generating signals without live odds")
        return

    markets = _betfair.get_todays_markets()
    if not markets:
        log.info("No markets found for today")
        return

    market_ids = [m["market_id"] for m in markets[:50]]
    books = _betfair.get_market_odds(market_ids)

    fixtures = _build_fixture_list(markets, books)
    log.info("Built %d fixtures for signal generation", len(fixtures))

    sigs = _strategy.generate_signals(fixtures, _bank_gbp)
    for sig in sigs:
        if sig.is_valid():
            sid = log_signal(
                strategy     = sig.strategy,
                league       = sig.league,
                home_team    = sig.home_team,
                away_team    = sig.away_team,
                market_type  = sig.market_type,
                selection    = sig.selection,
                model_prob   = sig.model_prob,
                betfair_prob = sig.betfair_prob,
                edge         = sig.edge,
                kelly_stake  = sig.kelly_stake,
            )
            sig.fixture_id = str(sid)
            _signals_today.append(sig)
            print_signal(sig)

    log.info("Morning refresh complete. %d valid signals today.", len(_signals_today))
    log_bank_snapshot(_bank_gbp)
    render_dashboard(_bank_gbp, _signals_today, paper_trade=PAPER_TRADE)


# ── Pre-match bet placement ────────────────────────────────────────────────────

def prematch_sweep():
    """Called every minute; places bets for fixtures kicking off in ~30 min."""
    if not _signals_today or _order_mgr is None:
        return

    now    = datetime.now(timezone.utc)
    cutoff = now + timedelta(minutes=PREMATCH_WINDOW_MIN)

    markets = _betfair.get_todays_markets() if _betfair._logged_in else []
    if not markets:
        return

    mkt_by_event = {m["event_name"]: m for m in markets}
    market_ids   = [m["market_id"] for m in markets[:50]]
    books        = _betfair.get_market_odds(market_ids)

    for sig in list(_signals_today):
        event_key = f"{sig.home_team} v {sig.away_team}"
        mkt = mkt_by_event.get(event_key)
        if mkt is None:
            continue

        kick_off = mkt.get("kick_off")
        if kick_off is None:
            continue
        if isinstance(kick_off, str):
            kick_off = datetime.fromisoformat(kick_off.replace("Z", "+00:00"))
        if not (now <= kick_off <= cutoff):
            continue

        market_id = mkt["market_id"]
        book      = books.get(market_id, {})
        matched   = book.get("matched", 0.0)

        runner_id = _find_runner_id(mkt["runners"], sig.selection)
        if runner_id is None:
            continue

        current_odds = _get_runner_price(book, runner_id, sig.side)
        if current_odds is None or current_odds <= 0:
            continue

        bet_id = _order_mgr.place_signal(
            signal         = sig,
            market_id      = market_id,
            selection_id   = runner_id,
            current_odds   = current_odds,
            matched_volume = matched,
            signal_id      = int(sig.fixture_id) if sig.fixture_id else None,
        )

        if bet_id:
            print_bet_placed(bet_id, sig, current_odds)
            _signals_today.remove(sig)


# ── Post-match settlement ──────────────────────────────────────────────────────

def post_match_settle():
    global _bank_gbp
    if _order_mgr is None:
        return

    from_ts      = datetime.now(timezone.utc) - timedelta(hours=12)
    markets_done = set()
    for bet in _get_open_bets():
        mid = bet["market_id"]
        if mid not in markets_done:
            _order_mgr.settle_market(mid, from_ts)
            markets_done.add(mid)

    if _betfair and _betfair._logged_in and not PAPER_TRADE:
        funds = _betfair.get_account_funds()
        if funds.get("available"):
            _bank_gbp = funds["available"]
    else:
        summary  = get_pnl_summary()
        _bank_gbp = PAPER_BANK_GBP + (summary.get("total") or 0.0)

    if _profit_harvester:
        _bank_gbp = _profit_harvester.check(_bank_gbp)

    _order_mgr.exposure.update_bank(_bank_gbp)
    log_bank_snapshot(_bank_gbp)
    log.info("Post-match settlement done. Bank: £%.2f", _bank_gbp)


def _get_open_bets():
    from monitoring.logger import get_open_bets
    return get_open_bets()


# ── Odds snapshot polling ──────────────────────────────────────────────────────

def poll_odds_snapshots():
    """
    Every 15 min: for each fixture kicking off within the next 3 hours,
    snapshot the draw odds and volume into odds_history.
    """
    if _betfair is None or not _betfair._logged_in:
        return

    now    = datetime.now(timezone.utc)
    window = now + timedelta(hours=3)

    try:
        markets = _betfair.get_todays_markets()
    except Exception as exc:
        log.warning("poll_odds_snapshots: failed to fetch markets: %s", exc)
        return

    for mkt in markets:
        kick_off = mkt.get("kick_off")
        if kick_off is None:
            continue
        if isinstance(kick_off, str):
            kick_off = datetime.fromisoformat(kick_off.replace("Z", "+00:00"))
        if not (now <= kick_off <= window):
            continue

        market_id      = mkt["market_id"]
        runners        = sorted(mkt.get("runners", []), key=lambda r: r.get("sort", 99))
        if len(runners) < 2:
            continue
        draw_runner_id = runners[1]["id"]  # index 1 = draw in MATCH_ODDS

        _betfair.snapshot_draw_odds(
            fixture_id     = market_id,
            market_id      = market_id,
            draw_runner_id = draw_runner_id,
        )


# ── Helpers ────────────────────────────────────────────────────────────────────

def _build_fixture_list(markets: list, books: dict) -> list:
    """Merge market catalogue with price data."""
    comp_to_league = {v["betfair_id"]: k for k, v in LEAGUES.items()}

    fixtures = []
    for mkt in markets:
        comp_id = mkt.get("competition_id", "")
        league  = comp_to_league.get(comp_id, comp_id)
        runners = mkt.get("runners", [])

        sorted_runners = sorted(runners, key=lambda r: r.get("sort", 99))
        home = sorted_runners[0]["name"] if len(sorted_runners) > 0 else "?"
        away = sorted_runners[1]["name"] if len(sorted_runners) > 1 else "?"

        book    = books.get(mkt["market_id"], {})
        bf_odds = _extract_bf_odds(book, sorted_runners)

        draw_volume = bf_odds.pop("_draw_volume", 0.0) or book.get("matched", 0.0)

        fixtures.append({
            "fixture_id":   mkt["market_id"],
            "market_id":    mkt["market_id"],
            "home_team":    home,
            "away_team":    away,
            "league":       league,
            "kick_off":     mkt.get("kick_off"),
            "betfair_odds": bf_odds,
            "matched_gbp":  book.get("matched", 0.0),
            "draw_volume":  draw_volume,
        })

    return fixtures


def _extract_bf_odds(book: dict, sorted_runners: list) -> dict:
    """Return odds dict + _draw_volume for the sorted runner list."""
    runners_book  = book.get("runners", {})
    odds          = {}
    ids           = [r["id"] for r in sorted_runners]
    selection_map = {"home": 0, "draw": 1, "away": 2}

    for sel, idx in selection_map.items():
        if idx < len(ids):
            rid   = ids[idx]
            rd    = runners_book.get(rid, {})
            price = rd.get("back_price") or rd.get("lay_price")
            if price:
                odds[sel] = float(price)
            if sel == "draw":
                odds["_draw_volume"] = float(rd.get("total_matched") or 0.0)

    return odds


def _find_runner_id(runners: list, selection: str) -> int | None:
    sel_map = {"home": 0, "draw": 1, "away": 2}
    idx = sel_map.get(selection.lower())
    if idx is not None and idx < len(runners):
        sorted_r = sorted(runners, key=lambda r: r.get("sort", 99))
        return sorted_r[idx]["id"]
    return None


def _get_runner_price(book: dict, runner_id: int, side: str) -> float | None:
    rd = book.get("runners", {}).get(runner_id, {})
    if side == "BACK":
        return rd.get("back_price")
    return rd.get("lay_price")


# ── Scheduling ─────────────────────────────────────────────────────────────────

def setup_schedule():
    schedule.every().day.at(f"{MORNING_REFRESH_HOUR:02d}:00").do(morning_refresh)
    schedule.every(1).minutes.do(prematch_sweep)
    schedule.every(1).minutes.do(lambda: _order_mgr.cancel_stale_orders() if _order_mgr else None)
    schedule.every(15).minutes.do(poll_odds_snapshots)
    schedule.every().hour.do(post_match_settle)
    log.info("Scheduler configured.")


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    global _betfair, _order_mgr, _profit_harvester

    mode = sys.argv[1] if len(sys.argv) > 1 else "paper"

    print("╔══════════════════════════════════════════════════════╗")
    print("║       Quant Betting — DrawFade Strategy               ║")
    print(f"║       Mode: {mode.upper():<44}║")
    print("╚══════════════════════════════════════════════════════╝\n")

    init_db()

    if mode == "backtest":
        from backtesting.backtest_engine import run_backtest
        run_backtest(verbose=True)
        return

    _profit_harvester = ProfitHarvester(PAPER_BANK_GBP)

    _betfair  = BetfairClient()
    connected = _betfair.login()
    if not connected:
        log.warning("Betfair login failed — running in PAPER mode without live odds")

    exposure   = ExposureTracker(_bank_gbp)
    _order_mgr = OrderManager(_betfair, exposure) if connected else None

    if mode == "live":
        import config
        config.PAPER_TRADE = False
        log.warning("LIVE MODE ACTIVE — real money will be bet!")

    log.info("Loading historical data for model training…")
    full_df = download_all()
    if not full_df.empty:
        init_model(full_df)

    setup_schedule()
    morning_refresh()

    log.info("Automation loop running. Press Ctrl+C to stop.")
    try:
        while True:
            schedule.run_pending()
            time.sleep(30)
    except KeyboardInterrupt:
        log.info("Shutting down.")


if __name__ == "__main__":
    main()
