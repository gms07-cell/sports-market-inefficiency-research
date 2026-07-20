"""SQLite-backed bet logger. Every signal, placement, and settlement goes here."""

import sqlite3
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

from config import DB_PATH, ODDS_MOVEMENT_THRESHOLD

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB_PATH))
    con.row_factory = sqlite3.Row
    return con


def init_db() -> None:
    with _conn() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS signals (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            ts          TEXT    NOT NULL,
            strategy    TEXT    NOT NULL,
            league      TEXT,
            home_team   TEXT,
            away_team   TEXT,
            market_type TEXT,
            selection   TEXT,
            model_prob  REAL,
            betfair_prob REAL,
            edge        REAL,
            kelly_stake REAL,
            acted       INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS bets (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            ts           TEXT    NOT NULL,
            signal_id    INTEGER REFERENCES signals(id),
            strategy     TEXT    NOT NULL,
            market_id    TEXT,
            selection_id TEXT,
            side         TEXT,   -- BACK or LAY
            requested_odds REAL,
            matched_odds   REAL,
            stake_gbp    REAL,
            liability_gbp REAL,
            status       TEXT DEFAULT 'PENDING',
            paper_trade  INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS settlements (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            ts         TEXT    NOT NULL,
            bet_id     INTEGER REFERENCES bets(id),
            outcome    TEXT,   -- WON / LOST / VOIDED
            pnl_gbp    REAL,
            commission REAL
        );

        CREATE TABLE IF NOT EXISTS bank_snapshots (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            ts       TEXT    NOT NULL,
            bank_gbp REAL    NOT NULL
        );

        CREATE TABLE IF NOT EXISTS odds_history (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            fixture_id     TEXT    NOT NULL,
            ts             TEXT    NOT NULL,
            draw_odds      REAL    NOT NULL,
            volume_matched REAL
        );

        CREATE TABLE IF NOT EXISTS blocked_bets (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            ts          TEXT    NOT NULL,
            fixture_id  TEXT,
            home_team   TEXT,
            away_team   TEXT,
            league      TEXT,
            reason      TEXT    NOT NULL,
            draw_odds   REAL,
            direction   TEXT,
            edge        REAL
        );
        """)

    # Migrate existing bets table — safe to re-run (columns already present are ignored)
    new_cols = [
        "ALTER TABLE bets ADD COLUMN odds_movement_direction TEXT",
        "ALTER TABLE bets ADD COLUMN odds_at_signal          REAL",
        "ALTER TABLE bets ADD COLUMN odds_at_placement       REAL",
        "ALTER TABLE bets ADD COLUMN volume_at_placement     REAL",
        "ALTER TABLE bets ADD COLUMN matched_price           REAL",
        "ALTER TABLE bets ADD COLUMN slippage                REAL",
        "ALTER TABLE bets ADD COLUMN filter_applied          TEXT",
    ]
    with _conn() as con:
        for stmt in new_cols:
            try:
                con.execute(stmt)
            except sqlite3.OperationalError:
                pass  # column already exists

    log.info("Database initialised at %s", DB_PATH)


def log_signal(
    strategy: str,
    league: str,
    home_team: str,
    away_team: str,
    market_type: str,
    selection: str,
    model_prob: float,
    betfair_prob: float,
    edge: float,
    kelly_stake: float,
) -> int:
    ts = datetime.now(timezone.utc).isoformat()
    with _conn() as con:
        cur = con.execute(
            """INSERT INTO signals
               (ts,strategy,league,home_team,away_team,market_type,
                selection,model_prob,betfair_prob,edge,kelly_stake)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (ts, strategy, league, home_team, away_team, market_type,
             selection, model_prob, betfair_prob, edge, kelly_stake),
        )
        return cur.lastrowid


def log_bet(
    signal_id: Optional[int],
    strategy: str,
    market_id: str,
    selection_id: str,
    side: str,
    requested_odds: float,
    stake_gbp: float,
    liability_gbp: float,
    paper_trade: bool = True,
    odds_movement_direction: Optional[str] = None,
    odds_at_signal: Optional[float] = None,
    odds_at_placement: Optional[float] = None,
    volume_at_placement: Optional[float] = None,
    filter_applied: Optional[str] = None,
) -> int:
    ts = datetime.now(timezone.utc).isoformat()
    with _conn() as con:
        cur = con.execute(
            """INSERT INTO bets
               (ts, signal_id, strategy, market_id, selection_id, side,
                requested_odds, stake_gbp, liability_gbp, paper_trade,
                odds_movement_direction, odds_at_signal, odds_at_placement,
                volume_at_placement, filter_applied)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (ts, signal_id, strategy, market_id, selection_id, side,
             requested_odds, stake_gbp, liability_gbp, int(paper_trade),
             odds_movement_direction, odds_at_signal, odds_at_placement,
             volume_at_placement, filter_applied),
        )
        if signal_id:
            con.execute("UPDATE signals SET acted=1 WHERE id=?", (signal_id,))
        return cur.lastrowid


def update_bet_status(bet_id: int, status: str, matched_odds: Optional[float] = None):
    with _conn() as con:
        if matched_odds is not None:
            con.execute(
                "UPDATE bets SET status=?, matched_odds=? WHERE id=?",
                (status, matched_odds, bet_id),
            )
        else:
            con.execute("UPDATE bets SET status=? WHERE id=?", (status, bet_id))


def log_settlement(bet_id: int, outcome: str, pnl_gbp: float, commission: float):
    ts = datetime.now(timezone.utc).isoformat()
    with _conn() as con:
        con.execute(
            "INSERT INTO settlements (ts,bet_id,outcome,pnl_gbp,commission) VALUES (?,?,?,?,?)",
            (ts, bet_id, outcome, pnl_gbp, commission),
        )
        con.execute("UPDATE bets SET status='SETTLED' WHERE id=?", (bet_id,))


def log_bank_snapshot(bank_gbp: float):
    ts = datetime.now(timezone.utc).isoformat()
    with _conn() as con:
        con.execute("INSERT INTO bank_snapshots (ts,bank_gbp) VALUES (?,?)", (ts, bank_gbp))


def update_bet_execution(
    bet_id: int,
    matched_price: float,
    slippage: float,
    odds_at_placement: Optional[float] = None,
):
    """Store post-confirmation execution data (matched price, slippage)."""
    with _conn() as con:
        con.execute(
            """UPDATE bets
               SET status='MATCHED', matched_odds=?, slippage=?, odds_at_placement=?
               WHERE id=?""",
            (matched_price, slippage, odds_at_placement, bet_id),
        )


def log_odds_snapshot(fixture_id: str, draw_odds: float, volume_matched: float) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    with _conn() as con:
        con.execute(
            "INSERT INTO odds_history (fixture_id, ts, draw_odds, volume_matched) VALUES (?,?,?,?)",
            (fixture_id, ts, draw_odds, volume_matched),
        )


def get_odds_snapshots(fixture_id: str, hours_back: float = 2.0) -> list[tuple]:
    """Return (ts, draw_odds) pairs for fixture_id over the past hours_back hours."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours_back)).isoformat()
    with _conn() as con:
        rows = con.execute(
            "SELECT ts, draw_odds FROM odds_history "
            "WHERE fixture_id=? AND ts >= ? ORDER BY ts ASC",
            (fixture_id, cutoff),
        ).fetchall()
    return [(r["ts"], r["draw_odds"]) for r in rows]


def get_odds_movement(fixture_id: str) -> dict:
    """
    Compute direction and velocity from stored snapshots over the last 2 hours.
    Returns: {direction, velocity, current_odds, reference_odds, change_pct}
    direction: 'rising' | 'falling' | 'stable' | 'unknown'
    velocity: fractional change per hour (positive = drifting out)
    """
    snapshots = get_odds_snapshots(fixture_id, hours_back=2.0)
    if len(snapshots) < 2:
        return {
            "direction":     "unknown",
            "velocity":      0.0,
            "current_odds":  None,
            "reference_odds": None,
            "change_pct":    0.0,
        }

    ref_ts_str,    ref_odds    = snapshots[0]
    latest_ts_str, latest_odds = snapshots[-1]

    t0 = datetime.fromisoformat(ref_ts_str)
    t1 = datetime.fromisoformat(latest_ts_str)
    hours = max((t1 - t0).total_seconds() / 3600, 0.01)

    change_pct = (latest_odds - ref_odds) / ref_odds
    velocity   = change_pct / hours

    if change_pct < -ODDS_MOVEMENT_THRESHOLD:
        direction = "falling"
    elif change_pct > ODDS_MOVEMENT_THRESHOLD:
        direction = "rising"
    else:
        direction = "stable"

    return {
        "direction":      direction,
        "velocity":       velocity,
        "current_odds":   latest_odds,
        "reference_odds": ref_odds,
        "change_pct":     change_pct,
    }


def log_blocked_bet(
    fixture_id: str,
    home_team: str,
    away_team: str,
    league: str,
    reason: str,
    draw_odds: float,
    direction: Optional[str] = None,
    edge: float = 0.0,
) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    with _conn() as con:
        con.execute(
            """INSERT INTO blocked_bets
               (ts, fixture_id, home_team, away_team, league, reason, draw_odds, direction, edge)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (ts, fixture_id, home_team, away_team, league, reason, draw_odds, direction, edge),
        )
    log.info(
        "Blocked bet: %s v %s [%s] — %s (odds=%.2f dir=%s edge=%.1f%%)",
        home_team, away_team, league, reason, draw_odds, direction or "n/a", edge * 100,
    )


def get_open_bets() -> list:
    with _conn() as con:
        rows = con.execute(
            "SELECT * FROM bets WHERE status IN ('PENDING','MATCHED')"
        ).fetchall()
    return [dict(r) for r in rows]


def get_pnl_summary() -> dict:
    with _conn() as con:
        row = con.execute(
            "SELECT COUNT(*) as n, SUM(pnl_gbp) as total, "
            "SUM(CASE WHEN outcome='WON' THEN 1 ELSE 0 END) as wins "
            "FROM settlements"
        ).fetchone()
    return dict(row) if row else {"n": 0, "total": 0.0, "wins": 0}
