"""
Paper-trading scheduler — credit-frugal poll loop.
==================================================
Each cycle: run the tennis paper pass (football added when its season opens),
carrying per-market filled-liability state across cycles so the Kelly top-up
ladder works and nothing is double-logged. State persists to JSON so the loop
survives restarts (safe to run under cron).

Usage:
  python3 live/scheduler.py --once           # one cycle (for cron)
  python3 live/scheduler.py --loop 30        # run forever, every 30 min

Credit discipline: the tennis pass polls only ACTIVE tournaments (free /sports)
and only evaluates fixtures inside the entry window (default T-8h..T-15m), so
odds credits are spent only where a signal could actually fire.
"""

from __future__ import annotations
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from live.tennis_paper import run_pass as tennis_pass
from live.football_paper import run_pass as football_pass
from live.drawfade_paper import run_pass as drawfade_pass

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.path.join(PROJ, "live", "paper_state.json")
CYCLE_LOG = os.path.join(PROJ, "results", "scheduler_cycles.log")

# Credit throttling: odds fetches cost 1 credit per league/tournament, budget is
# 500/month (~16/day). Passes no-op unless this much time has elapsed since the
# last run of that sport. Entry windows are wide (football 24h→6h, tennis 8h→15m),
# so these gaps still give each fixture 3-4 top-up opportunities.
# "research" = broad top-liquidity recorder (Betfair only, zero credits) — hourly.
# "drawfade" = Betfair-only strategy (no Pinnacle/Odds-API credits) — can poll often.
MIN_GAP_HOURS = {"tennis": 4.0, "football": 5.0, "research": 1.0, "drawfade": 1.0}

# Back-off: if the nearest fixture is further out than the entry window's start,
# sleep until margin hours before it (capped so we never sleep past the next
# reasonable check-in). ENTRY_START must match each pass's entry_window[0].
ENTRY_START_HOURS = {"tennis": 8.0, "football": 24.0, "drawfade": 3.0}
BACKOFF_MARGIN = {"tennis": 6.0, "football": 26.0, "drawfade": 2.0}
BACKOFF_CAP_HOURS = {"tennis": 24.0, "football": 48.0, "drawfade": 24.0}


def load_state() -> dict:
    if os.path.exists(STATE_PATH):
        try:
            s = json.load(open(STATE_PATH))
            s.setdefault("tennis", {}); s.setdefault("football", {})
            s.setdefault("drawfade", {})
            s.setdefault("last_run", {}); s.setdefault("next_due", {})
            s.setdefault("bank", 2000.0); s.setdefault("drawfade_bank", 2000.0)
            return s
        except Exception:
            pass
    return {"tennis": {}, "football": {}, "drawfade": {}, "last_run": {},
            "next_due": {}, "bank": 2000.0, "drawfade_bank": 2000.0, "cycles": 0}


def _due(state: dict, sport: str) -> bool:
    """Has enough time passed since this sport's last odds fetch?"""
    from datetime import datetime as _dt
    now = _dt.now(timezone.utc)
    # explicit back-off (e.g. football pre-season: sleep until fixtures approach)
    nd = state.get("next_due", {}).get(sport)
    if nd:
        try:
            if now < _dt.fromisoformat(nd):
                return False
        except ValueError:
            pass
    last = state["last_run"].get(sport)
    if not last:
        return True
    elapsed = (now - _dt.fromisoformat(last)).total_seconds() / 3600
    return elapsed >= MIN_GAP_HOURS[sport]


def save_state(state: dict):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    json.dump(state, open(STATE_PATH, "w"), indent=2)


def _log_cycle(line: str):
    os.makedirs(os.path.dirname(CYCLE_LOG), exist_ok=True)
    with open(CYCLE_LOG, "a") as f:
        f.write(line + "\n")


def run_cycle() -> dict:
    """One poll cycle. Returns a summary dict."""
    state = load_state()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = []

    bank = state.get("bank", 2000.0)                    # Pinnacle portfolio (tennis+football)
    drawfade_bank = state.get("drawfade_bank", 2000.0)   # separate — independent strategy
    BANKS = {"tennis": bank, "football": bank, "drawfade": drawfade_bank}

    for sport, pass_fn in [("tennis", tennis_pass), ("football", football_pass),
                           ("drawfade", drawfade_pass)]:
        if not _due(state, sport):
            lines.append(f"{now}  {sport}: throttled (last run < {MIN_GAP_HOURS[sport]}h ago)")
            continue
        try:
            r = pass_fn(bank=BANKS[sport], state=state[sport])
        except Exception as e:
            lines.append(f"{now}  {sport} ERROR: {e}")
            continue
        if r.get("error"):
            lines.append(f"{now}  {sport} ERROR: {r['error']}")
            continue
        state[sport] = r["state"]
        state["last_run"][sport] = now
        # back-off: if the nearest fixture is well outside the entry window,
        # sleep until margin-hours before it instead of polling every cycle for
        # nothing. Applies to both sports (pre-season football; tennis between
        # rounds / no match within the entry window today).
        eko = r.get("earliest_ko_hrs")
        state.setdefault("next_due", {})
        entry_start = ENTRY_START_HOURS[sport]
        if eko is not None and eko > entry_start + 6:
            from datetime import datetime as _dt, timedelta as _td
            sleep_h = min(eko - BACKOFF_MARGIN[sport], BACKOFF_CAP_HOURS[sport])
            if sleep_h > 0:
                state["next_due"][sport] = (_dt.now(timezone.utc) + _td(hours=sleep_h)).isoformat()
        else:
            state["next_due"].pop(sport, None)
        active = r.get("active_tournaments") or r.get("active_leagues") or []
        lines.append(f"{now}  {sport}: active={len(active)} "
                     f"bf_markets={r['betfair_markets']} matched={r['matched']} "
                     f"signals={len(r['signals'])} credits_left={r['credits_left']}")
        for s in r["signals"]:
            who = s.get("lay_player") or f"{s.get('division','')} {s.get('outcome','')}"
            lines.append(f"    LAY {who} @ {s['bf_lay_price']} £{s['topup_stake']} "
                         f"(ratio {s['ratio']}) — {s['event']}")

    # ── Research recorder: broad top-liquidity snapshots (Betfair only, free) ──
    if _due(state, "research"):
        try:
            from live.betfair_live import LiveBetfairProvider
            from live.market_recorder import run_recording
            bf = LiveBetfairProvider()
            if bf.login():
                try:
                    rr = run_recording(bf)
                    state["last_run"]["research"] = now
                    lines.append(f"{now}  research: {rr['markets']} "
                                 f"{rr['rows']} rows → {rr['file']}")
                finally:
                    bf.logout()
        except Exception as e:
            lines.append(f"{now}  research ERROR: {e}")

    # ── Settlement: resolve fills whose markets have closed, update paper banks ──
    # Two independent portfolios: Pinnacle (tennis+football share one bank) and
    # DrawFade (its own bank — a separate strategy, tracked separately on purpose).
    try:
        from live.settlement import run_settlement
        st = run_settlement()
        if st.get("settled"):
            pinnacle_pnl = sum(pnl for sport, pnl in st.get("pnl_by_sport", {}).items()
                               if sport in ("tennis", "football"))
            drawfade_pnl = st.get("pnl_by_sport", {}).get("drawfade", 0.0)
            state["bank"] = round(bank + pinnacle_pnl, 2)
            state["drawfade_bank"] = round(drawfade_bank + drawfade_pnl, 2)
            for sport, mids in st["market_ids"].items():
                for mid in mids:
                    state.get(sport, {}).pop(mid, None)   # liability no longer open
            lines.append(f"{now}  settlement: {st['settled']} fills settled, "
                         f"pinnacle pnl £{pinnacle_pnl:+,.2f} (bank £{state['bank']:,.2f}), "
                         f"drawfade pnl £{drawfade_pnl:+,.2f} (bank £{state['drawfade_bank']:,.2f})")
        elif st.get("error"):
            lines.append(f"{now}  settlement ERROR: {st['error']}")
    except Exception as e:
        lines.append(f"{now}  settlement ERROR: {e}")

    summary = "\n".join(lines)
    state["cycles"] = state.get("cycles", 0) + 1
    save_state(state)
    _log_cycle(summary)

    # regenerate the dashboard after every cycle
    try:
        from live.dashboard import generate
        generate()
    except Exception:
        pass

    return {"summary": summary, "cycle": state["cycles"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="run a single cycle (cron)")
    ap.add_argument("--loop", type=float, metavar="MIN",
                    help="run forever, one cycle every MIN minutes")
    args = ap.parse_args()

    if args.loop:
        print(f"Scheduler loop: one cycle every {args.loop} min. Ctrl-C to stop.")
        while True:
            r = run_cycle()
            print(r["summary"])
            time.sleep(args.loop * 60)
    else:
        r = run_cycle()
        print(r["summary"])
        print(f"(cycle #{r['cycle']}; state → {STATE_PATH})")


if __name__ == "__main__":
    main()
