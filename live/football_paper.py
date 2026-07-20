"""
Football paper-trading pass — live Pinnacle (Odds API) × live Betfair (delayed key).
===================================================================================
Deployable leagues and validated lay sides (from the honest walk-forwards):

    T1 Süper Lig      → lay AWAY
    I2 Serie B        → lay HOME
    E3 League 2       → lay AWAY
    N1 Eredivisie     → lay DRAW
    P1 Primeira Liga  → lay AWAY

(E2 League 1 is parked — 2023-25 half went negative; SP2 cut.)

For each live Betfair Match Odds market that matches a Pinnacle fixture in one of
these leagues, evaluate the validated signal at the CURRENT prices and LOG the
intended fill. Places no orders.

Run:  PYTHONPATH=. python3 live/football_paper.py       # one live pass
"""

from __future__ import annotations
import csv
import os
from datetime import datetime, timezone, timedelta

from live.pinnacle_feed import TheOddsApiFeed, FixtureKey
from live.betfair_live import LiveBetfairProvider, SOCCER
from live.signal import evaluate, DEFAULT_THRESHOLD
from live import recorder

sys_path_proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_PATH = os.path.join(sys_path_proj, "results", "football_paper_log.csv")

BANK = 2000.0
STAKE_CAP = 200.0

# validated lay side per deployable league
LAY_OUTCOME = {"T1": "A", "I2": "H", "E3": "A", "N1": "D", "P1": "A"}
DEPLOYABLE = list(LAY_OUTCOME)


def _runner_map(mk: dict, key: FixtureKey, aliases) -> dict:
    """Map Betfair runners to H/D/A using normalised names vs the fixture key."""
    from fixture_matcher import normalize, apply_alias
    out = {}
    for r in mk["runners"]:
        nm = r["name"] or ""
        if "draw" in nm.lower():
            out["D"] = r
            continue
        norm = apply_alias(normalize(nm), aliases)
        if norm == key.home_norm:
            out["H"] = r
        elif norm == key.away_norm:
            out["A"] = r
    # NO positional fallback: historical matching saw AWAY_HOME-flipped markets,
    # so guessing order risks laying the WRONG side. If names don't resolve,
    # the caller skips the market (and it shows up in the log as unmapped).
    return out


def run_pass(bank: float = BANK, threshold: float = 1.02,
             stake_cap: float = STAKE_CAP, hours_ahead: float = 26,
             log_path: str = LOG_PATH, state: dict = None,
             entry_window=(24.0, 6.0)) -> dict:
    """
    state: {market_id: filled_liability} persisted across cycles (top-up ladder).
    entry_window: act between T-24h and T-6h (validated honest window; edge is
                  gone by T-6h..kickoff so later cycles stop topping up).
    threshold 1.02: the level the deployable backtest used at T-12h.
    """
    now = datetime.now(timezone.utc)
    state = state if state is not None else {}

    # 1) Free check FIRST — if none of our deployable leagues are active, skip
    #    Betfair login and everything else. Zero cost, zero work.
    pin = TheOddsApiFeed()
    active = [d for d in pin.active_sports() if d in DEPLOYABLE]
    if not active:
        return {"active_leagues": [], "pinnacle_fixtures": 0, "betfair_markets": 0,
                "matched": 0, "signals": [], "records": [], "credits_left": None,
                "state": state, "earliest_ko_hrs": None}

    tables = {d: pin._fetch_division(d) for d in active}   # 1 credit per league

    # earliest fixture date across fetched Pinnacle tables — lets the scheduler
    # back off during pre-season instead of re-spending credits every 5h.
    # (Date-granular = conservative: treats kickoff as midnight, so the scheduler
    # only ever wakes EARLY, never late.)
    all_dates = [k.match_date for tbl in tables.values() for k in tbl]
    if all_dates:
        d0 = min(all_dates)
        midnight = datetime(d0.year, d0.month, d0.day, tzinfo=timezone.utc)
        earliest_ko_hrs = max((midnight - now).total_seconds() / 3600.0, 0.0)
    else:
        earliest_ko_hrs = 48.0   # "active" leagues but zero fixtures returned — back off anyway

    # 2) Betfair — only reached if there's something worth checking
    bf = LiveBetfairProvider()
    if not bf.login():
        return {"error": "betfair login failed"}
    try:
        markets = bf.list_markets(SOCCER, hours_ahead=hours_ahead, max_results=400)
        recs, n_matched = [], 0
        for mk in markets:
            if len(mk["runners"]) != 3 or " v " not in mk["event_name"]:
                continue
            h_name, a_name = mk["event_name"].split(" v ", 1)
            mstart = mk["start_time"]
            ko = (datetime.fromisoformat(mstart.replace("Z", "+00:00"))
                  if isinstance(mstart, str) else mstart)
            if ko.tzinfo is None:
                ko = ko.replace(tzinfo=timezone.utc)

            hit_div, odds, key = None, None, None
            for d, tbl in tables.items():
                if not tbl:
                    continue
                for delta in (0, 1, -1):
                    k = FixtureKey.build(d, (ko + timedelta(days=delta)).date(),
                                         h_name, a_name, pin._aliases)
                    if k in tbl:
                        hit_div, odds, key = d, tbl[k], k
                        break
                if hit_div:
                    break
            if not hit_div:
                continue
            n_matched += 1
            hrs_to_ko = (ko - now).total_seconds() / 3600.0

            outcome = LAY_OUTCOME[hit_div]
            rmap = _runner_map(mk, key, pin._aliases)

            # own-data recorder: snapshot EVERY matched fixture (window or not)
            snap = bf.market_snapshot(mk["market_id"])
            recorder.record(now.isoformat(), "football", mk["market_id"],
                            mk["event_name"], hrs_to_ko, snap,
                            roles={r["id"]: role for role, r in rmap.items()})

            # entry-window filter: only EVALUATE between T-24h and T-6h
            if not (entry_window[1] <= hrs_to_ko <= entry_window[0]):
                continue

            runner = rmap.get(outcome)
            if runner is None:
                # visible skip — runner names didn't map (add an alias, don't guess)
                recs.append({
                    "ts": now.isoformat(), "division": hit_div,
                    "event": mk["event_name"], "market_id": mk["market_id"],
                    "start_time": str(mstart), "hrs_to_ko": round(hrs_to_ko, 2),
                    "outcome": outcome, "selection_id": "", "pinnacle_price": "", "bf_lay_price": "",
                    "bf_lay_size": "", "ratio": 0, "prob": 0, "fires": False,
                    "reason": "RUNNER UNMAPPED — alias needed",
                    "filled_before": 0, "topup_stake": 0, "topup_liability": 0,
                })
                continue
            rb = snap.get("runners", {}).get(runner["id"], {})
            lay = rb.get("lay") or []
            lay_price, lay_size = (lay[0][0], lay[0][1]) if lay else (None, 0.0)

            filled = state.get(mk["market_id"], 0.0)
            res = evaluate(odds, outcome, lay_price, lay_size or 0.0, bank,
                           already_filled_liability=filled,
                           threshold=threshold, stake_cap=stake_cap)
            if res.fires:
                state[mk["market_id"]] = filled + res.topup_liability

            recs.append({
                "ts": now.isoformat(), "division": hit_div,
                "event": mk["event_name"], "market_id": mk["market_id"],
                "start_time": str(mstart), "hrs_to_ko": round(hrs_to_ko, 2),
                "outcome": outcome, "selection_id": runner["id"],
                "pinnacle_price": round(getattr(odds, {"H": "home", "D": "draw", "A": "away"}[outcome]), 3),
                "bf_lay_price": lay_price, "bf_lay_size": lay_size,
                "ratio": round(res.ratio, 4), "prob": round(res.prob, 4),
                "fires": res.fires, "reason": res.reason,
                "filled_before": round(filled, 2),
                "topup_stake": res.topup_stake, "topup_liability": res.topup_liability,
            })

        if recs:
            new = not os.path.exists(log_path)
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, "a", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(recs[0].keys()))
                if new:
                    w.writeheader()
                for r in recs:
                    w.writerow(r)

        return {"active_leagues": active,
                "pinnacle_fixtures": sum(len(t) for t in tables.values()),
                "betfair_markets": len(markets), "matched": n_matched,
                "signals": [r for r in recs if r["fires"]], "records": recs,
                "credits_left": pin.last_credits_remaining, "state": state,
                "earliest_ko_hrs": earliest_ko_hrs}
    finally:
        bf.logout()


if __name__ == "__main__":
    s = run_pass()
    if s.get("error"):
        print("ERROR:", s["error"]); raise SystemExit(1)
    print(f"Active deployable leagues: {s['active_leagues']}")
    print(f"Pinnacle fixtures: {s['pinnacle_fixtures']} | Betfair markets: {s['betfair_markets']}")
    print(f"Matched: {s['matched']} | in-window evaluations: {len(s['records'])} | signals: {len(s['signals'])}")
    for r in s["signals"]:
        print(f"  LAY {r['outcome']} @ {r['bf_lay_price']} £{r['topup_stake']} "
              f"(Pin {r['pinnacle_price']}, ratio {r['ratio']}) — {r['division']} {r['event']}")
    print(f"Odds API credits left: {s['credits_left']}")
