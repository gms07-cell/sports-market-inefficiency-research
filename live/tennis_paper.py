"""
Tennis paper-trading pass — live Pinnacle (Odds API) × live Betfair (delayed key).
=================================================================================
For each live Betfair tennis Match Odds market, find the matching Pinnacle prices,
identify the underdog, and if the signal fires (lay dog, odds 2.0-3.0,
ps_dog/lay > threshold, Kelly>0), LOG the intended fill. Places no orders.

Run:  python3 live/tennis_paper.py            # one live pass
"""

from __future__ import annotations
import csv
import os
from datetime import datetime, timezone

from live.pinnacle_feed import TennisOddsFeed, name_surname_key, tennis_keys_match
from live.betfair_live import LiveBetfairProvider, TENNIS
from live.signal import evaluate_tennis_underdog
from live import recorder

LOG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "results", "tennis_paper_log.csv")
BANK = 2000.0
STAKE_CAP = 200.0
TENNIS_THRESHOLD = 1.02   # fixed research scenario (thr 1.02, dog 2.0-3.0, T-8h)


def run_pass(bank: float = BANK, threshold: float = TENNIS_THRESHOLD,
             stake_cap: float = STAKE_CAP, hours_ahead: float = 48,
             log_path: str = LOG_PATH, state: dict = None,
             entry_window=(8.0, 0.25)) -> dict:
    """
    state: {market_id: filled_liability} persisted across cycles for top-up.
    entry_window: (max_hours, min_hours) before kickoff to act — tennis opens
                  ~4-8h out and liquidity peaks near start, so default T-8h..T-15m.
    """
    now = datetime.now(timezone.utc)
    state = state if state is not None else {}

    # 1) Free check FIRST — no active ATP/WTA tournament means nothing to do:
    #    skip Betfair login, skip odds fetch, skip everything. Zero cost, zero work.
    pin = TennisOddsFeed()
    active = pin.active_tournaments()
    if not active:
        return {"pinnacle_matches": 0, "active_tournaments": [], "betfair_markets": 0,
                "matched": 0, "signals": [], "records": [], "credits_left": None,
                "state": state, "earliest_ko_hrs": None}

    # 2) Pinnacle tennis matches (live) — index by date for matching (costs credits)
    pmatches = pin.get_matches(active)
    from collections import defaultdict
    by_date = defaultdict(list)
    for m in pmatches:
        by_date[m.match_date].append(m)
    earliest_ko_hrs = (min((m.kickoff - now).total_seconds() / 3600.0
                           for m in pmatches) if pmatches
                       else 24.0)  # "active" tournament but zero matches — back off anyway

    # 3) Betfair — only reached if there's something worth checking
    bf = LiveBetfairProvider()
    if not bf.login():
        return {"error": "betfair login failed"}
    try:
        markets = bf.list_markets(TENNIS, hours_ahead=hours_ahead)
        recs = []
        n_matched = 0
        for mk in markets:
            if len(mk["runners"]) != 2:
                continue
            r1, r2 = mk["runners"]
            k1, k2 = name_surname_key(r1["name"]), name_surname_key(r2["name"])
            # match to a Pinnacle match on same day (±1) by both surnames
            import datetime as _dt
            mstart = mk["start_time"]
            mdate = (datetime.fromisoformat(mstart.replace("Z", "+00:00")).date()
                     if isinstance(mstart, str) else mstart.date() if mstart else now.date())
            hit = None
            for dd in (mdate, mdate + _dt.timedelta(days=1), mdate - _dt.timedelta(days=1)):
                for pm in by_date.get(dd, []):
                    if (tennis_keys_match(k1, pm.p1_key) and tennis_keys_match(k2, pm.p2_key)):
                        hit = (pm, r1, r2); break
                    if (tennis_keys_match(k1, pm.p2_key) and tennis_keys_match(k2, pm.p1_key)):
                        hit = (pm, r1, r2); break
                if hit: break
            if not hit:
                continue
            n_matched += 1
            pm, rr1, rr2 = hit
            hrs_to_start = (pm.kickoff - now).total_seconds() / 3600.0

            # map each Betfair runner to its Pinnacle price
            def pin_price(runner_key):
                return pm.p1_odds if tennis_keys_match(runner_key, pm.p1_key) else pm.p2_odds
            price1, price2 = pin_price(k1), pin_price(k2)
            # underdog = higher Pinnacle price
            if price1 == price2:
                continue
            if price1 > price2:
                dog_rr, fav_rr, dog_ps, fav_ps = rr1, rr2, price1, price2
            else:
                dog_rr, fav_rr, dog_ps, fav_ps = rr2, rr1, price2, price1
            dog_name = dog_rr["name"]

            # own-data recorder: snapshot EVERY matched fixture (window or not)
            snap = bf.market_snapshot(mk["market_id"])
            recorder.record(now.isoformat(), "tennis", mk["market_id"],
                            mk["event_name"], hrs_to_start, snap,
                            roles={dog_rr["id"]: "dog", fav_rr["id"]: "fav"})

            # entry-window filter: only EVALUATE within [min, max] hours pre-start
            if not (entry_window[1] <= hrs_to_start <= entry_window[0]):
                continue
            dog_book = snap.get("runners", {}).get(dog_rr["id"], {})
            lay = dog_book.get("lay") or []
            lay_price, lay_size = (lay[0][0], lay[0][1]) if lay else (None, 0.0)

            filled = state.get(mk["market_id"], 0.0)
            res = evaluate_tennis_underdog(
                fav_ps, dog_ps, dog_name, lay_price, lay_size, bank,
                already_filled_liability=filled,
                threshold=threshold, stake_cap=stake_cap)
            if res.fires:
                state[mk["market_id"]] = filled + res.topup_liability
            rec = {
                "ts": now.isoformat(), "event": mk["event_name"],
                "market_id": mk["market_id"], "start_time": str(mstart),
                "hrs_to_start": round(hrs_to_start, 2),
                "selection_id": dog_rr["id"],
                "lay_player": dog_name, "pinnacle_dog": dog_ps, "pinnacle_fav": fav_ps,
                "bf_lay_price": lay_price, "bf_lay_size": lay_size,
                "ratio": round(res.ratio, 4), "prob_dog": round(res.prob, 4),
                "fires": res.fires, "reason": res.reason,
                "filled_before": round(filled, 2),
                "topup_stake": res.topup_stake, "topup_liability": res.topup_liability,
            }
            recs.append(rec)

        # 3) log
        if recs:
            new = not os.path.exists(log_path)
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, "a", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(recs[0].keys()))
                if new: w.writeheader()
                for r in recs: w.writerow(r)

        return {"pinnacle_matches": len(pmatches), "active_tournaments": active,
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
    print(f"Active tennis tournaments (Odds API): {s['active_tournaments']}")
    print(f"Pinnacle tennis matches: {s['pinnacle_matches']}")
    print(f"Betfair tennis markets (next 48h): {s['betfair_markets']}")
    print(f"Fixtures matched (Pinnacle × Betfair): {s['matched']}")
    print(f"Signals fired: {len(s['signals'])}")
    for r in s["signals"]:
        print(f"  LAY {r['lay_player']} @ {r['bf_lay_price']} £{r['topup_stake']} "
              f"(Pin {r['pinnacle_dog']}, ratio {r['ratio']}) — {r['event']}")
    if s["records"]:
        print(f"\n  {len(s['records'])} evaluations logged → {LOG_PATH}")
    print(f"  Odds API credits left: {s['credits_left']}")
