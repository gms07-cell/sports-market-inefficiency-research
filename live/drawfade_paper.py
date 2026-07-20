"""
DrawFade paper-trading pass — Betfair only, no Pinnacle credits used.
=====================================================================
Reuses the existing DrawFade infrastructure (models/draw_bias.py,
strategies/draw_fade_strategy.py, execution/risk_manager.py) — lay the draw
when Betfair's implied draw probability exceeds the league's long-run
historical draw frequency by DRAW_FADE_THRESHOLD (config.py, currently 1.06).

RE-VALIDATED on real timestamped Betfair prices (data/drawfade_honest_backtest.py,
results/2026-07-15_drawfade_honest_backtest.txt) — the original backtest_engine.py
number (+9.44%, "Sharpe 3.05") used B365 (bookmaker) odds as an entry proxy, the
same limitation the Pinnacle work had before real-price validation. On real
Betfair prices, walk-forward (fit <2023-07, test after):
  - Yield HOLDS: +9.4% at the best checkpoint (T-2h), close to the proxy number
  - Sharpe roughly HALVES: 2.33 (proxy, mis-annualized was 3.05) → 1.31 (real, honest)
  - Edge is STRONGEST close to kickoff (T-2h > T-6h > T-24h) — opposite pattern
    from the Pinnacle strategies, where edge decays toward kickoff. Entry window
    below is narrowed to center on T-2h rather than T-6h for this reason.
  - E3 League 2 is UNCONFIRMED: -3.0% walk-forward, n=95, thin sample — watch,
    don't trust yet.
  - E1/E2 both positive and reasonably sampled (n=341/780).

Betfair competition IDs were WRONG in the original config (E1 pointed at the
Premier League) — fixed 2026-07-15, verified live via list_competitions().

Run:  PYTHONPATH=. python3 live/drawfade_paper.py
"""

from __future__ import annotations
import csv
import os
from datetime import datetime, timezone, timedelta

from config import LEAGUES, ACTIVE_LEAGUES, ALL_SEASONS, DRAW_FADE_THRESHOLD
from data.ingestion import download_all
from models.draw_bias import DrawBiasModel
from strategies.draw_fade_strategy import DrawFadeStrategy
from live.betfair_live import LiveBetfairProvider, SOCCER
from live import recorder

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_PATH = os.path.join(PROJ, "results", "drawfade_paper_log.csv")

BANK = 2000.0
COMPETITION_IDS = [LEAGUES[lg]["betfair_id"] for lg in ACTIVE_LEAGUES]
COMP_TO_LEAGUE = {v["betfair_id"]: k for k, v in LEAGUES.items()}


def _fit_model() -> DrawBiasModel:
    """Fit on locally-cached seasons (fast — network only on first run per
    season, and only the current season needs periodic refresh for the
    rolling-draw-rate circuit breaker to see recent results)."""
    df = download_all(seasons=ALL_SEASONS, leagues=ACTIVE_LEAGUES)
    return DrawBiasModel().fit(df)


def run_pass(bank: float = BANK, stake_cap: float = 200.0,
             hours_ahead: float = 30, log_path: str = LOG_PATH,
             state: dict = None, entry_window=(3.0, 0.5)) -> dict:
    """
    state: {market_id: liability} — single-shot per market (DrawFade sizes off
    current bank each call; we fire once per fixture, not incrementally).
    entry_window: (max_hours, min_hours) before kickoff to act.
    """
    now = datetime.now(timezone.utc)
    state = state if state is not None else {}

    bf = LiveBetfairProvider()
    if not bf.login():
        return {"error": "betfair login failed"}

    try:
        markets = bf.list_markets(SOCCER, hours_ahead=hours_ahead,
                                  max_results=200, competition_ids=COMPETITION_IDS)
        if not markets:
            return {"active_leagues": [], "betfair_markets": 0, "matched": 0,
                    "signals": [], "records": [], "credits_left": None,
                    "state": state, "earliest_ko_hrs": None}

        model = _fit_model()
        strategy = DrawFadeStrategy(model)

        recs, n_matched, active_leagues = [], 0, set()
        earliest_ko_hrs = None

        for mk in markets:
            if len(mk["runners"]) != 3 or " v " not in mk["event_name"]:
                continue
            league = COMP_TO_LEAGUE.get(str(mk.get("competition_id") or ""))
            if league is None:
                continue   # shouldn't happen — query is pre-filtered to our 3 IDs
            active_leagues.add(league)
            n_matched += 1

            mstart = mk["start_time"]
            ko = (datetime.fromisoformat(mstart.replace("Z", "+00:00"))
                  if isinstance(mstart, str) else mstart)
            if ko.tzinfo is None:
                ko = ko.replace(tzinfo=timezone.utc)
            hrs_to_ko = (ko - now).total_seconds() / 3600.0
            earliest_ko_hrs = hrs_to_ko if earliest_ko_hrs is None else min(earliest_ko_hrs, hrs_to_ko)

            snap = bf.market_snapshot(mk["market_id"])
            draw_runner = next((r for r in mk["runners"] if "draw" in (r["name"] or "").lower()), None)
            recorder.record(now.isoformat(), "drawfade", mk["market_id"],
                            mk["event_name"], hrs_to_ko, snap,
                            roles={draw_runner["id"]: "draw"} if draw_runner else {})

            if not (entry_window[1] <= hrs_to_ko <= entry_window[0]):
                continue
            if draw_runner is None:
                continue
            if mk["market_id"] in state:
                continue   # already fired on this market — single-shot

            draw_book = snap.get("runners", {}).get(draw_runner["id"], {})
            lay = draw_book.get("lay") or []
            if not lay:
                continue
            draw_price = lay[0][0]
            draw_liq = draw_book.get("tv", 0) or snap.get("total_matched", 0)

            # feed the odds-movement gate's history (harmless first pass — gate
            # defaults to "unknown"/permissive until 2h of snapshots exist)
            try:
                from monitoring.logger import log_odds_snapshot
                log_odds_snapshot(mk["market_id"], draw_price, draw_liq)
            except Exception:
                pass

            h_name, a_name = mk["event_name"].split(" v ", 1)
            fixture = {
                "league": league, "home_team": h_name, "away_team": a_name,
                "fixture_id": mk["market_id"], "kick_off": ko,
                "betfair_odds": {"draw": draw_price}, "draw_volume": draw_liq,
            }
            signals = strategy.generate_signals([fixture], bank)
            sig = signals[0] if signals else None

            if sig is not None:
                stake = min(sig.kelly_stake, stake_cap)
                liab = stake * (draw_price - 1)
                state[mk["market_id"]] = round(liab, 2)
            rec = {
                "ts": now.isoformat(), "division": league,
                "event": mk["event_name"], "market_id": mk["market_id"],
                "start_time": str(mstart), "hrs_to_ko": round(hrs_to_ko, 2),
                "outcome": "D", "selection_id": draw_runner["id"],
                "pinnacle_price": "",  # no Pinnacle involved — column kept for schema parity
                "bf_lay_price": draw_price, "bf_lay_size": lay[0][1],
                "ratio": round((1 / draw_price) / max(model.bias_for(league).get("actual_draw_freq", 1e-9), 1e-9), 4),
                "prob": model.bias_for(league).get("actual_draw_freq", 0),
                "fires": sig is not None,
                "reason": "fires" if sig is not None else "no edge / filtered",
                "filled_before": 0.0,
                "topup_stake": round(min(sig.kelly_stake, stake_cap), 2) if sig else 0.0,
                "topup_liability": state.get(mk["market_id"], 0.0) if sig else 0.0,
            }
            recs.append(rec)

        if recs:
            new = not os.path.exists(log_path)
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, "a", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(recs[0].keys()))
                if new:
                    w.writeheader()
                for r in recs:
                    w.writerow(r)

        return {"active_leagues": sorted(active_leagues),
                "betfair_markets": len(markets), "matched": n_matched,
                "signals": [r for r in recs if r["fires"]], "records": recs,
                "credits_left": None, "state": state,
                "earliest_ko_hrs": earliest_ko_hrs}
    finally:
        bf.logout()


if __name__ == "__main__":
    s = run_pass()
    if s.get("error"):
        print("ERROR:", s["error"]); raise SystemExit(1)
    print(f"Active leagues: {s['active_leagues']} | Betfair markets: {s['betfair_markets']}")
    print(f"Matched: {s['matched']} | evaluations: {len(s['records'])} | signals: {len(s['signals'])}")
    for r in s["signals"]:
        print(f"  LAY DRAW @ {r['bf_lay_price']} £{r['topup_stake']} "
              f"(edge ratio {r['ratio']}) — {r['division']} {r['event']}")
