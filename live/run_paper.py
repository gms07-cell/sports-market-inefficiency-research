"""
Paper pipeline runner.
======================
  python3 live/run_paper.py --demo         # mock feed + mock book, no keys needed
  python3 live/run_paper.py --pass T-24h   # live (needs BETFAIR_* + THE_ODDS_API_KEY)

--demo seeds a few representative fixtures across all five leagues so you can
watch the three-pass loop and the CSV log behave end-to-end with no network.

Live mode is wired but inert until credentials exist:
  BETFAIR_USERNAME / BETFAIR_PASSWORD / BETFAIR_APP_KEY   (betfairlightweight)
  THE_ODDS_API_KEY                                        (Pinnacle prices)
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from live.signal import PinnacleOdds, DEFAULT_THRESHOLD
from live.pinnacle_feed import (MockPinnacleFeed, FixtureKey, load_aliases,
                                ALIASES_PATH)
from live.pipeline import (PaperPipeline, PaperFixture, MockBookProvider,
                           LAY_OUTCOME)

LOG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "results", "paper_log.csv")


def demo_fixtures_and_feeds(aliases):
    """Five representative fixtures — one per league — with plausible prices."""
    ko = datetime.now(timezone.utc) + timedelta(hours=24)
    d = ko.date()

    # (division, home, away, mkt, sel H/D/A, pinnacle H/D/A, betfair best-lay on lay-runner, size)
    setup = [
        ("SP2", "Sporting Gijon", "Levante",  "1.101", (11,12,13), (2.4,3.2,3.30), 3.05, 40),   # lay A
        ("T1",  "Basaksehir",     "Trabzonspor","1.102",(21,22,23),(2.9,3.3,2.70), 2.55, 30),   # lay A
        ("I2",  "Modena",         "Bari",     "1.103", (31,32,33), (2.10,3.4,4.2), 1.98, 25),   # lay H
        ("E2",  "Wigan",          "Peterboro","1.104", (41,42,43), (2.5,3.15,3.0), 3.02, 60),   # lay D
        ("E3",  "Notts County",   "Grimsby",  "1.105", (51,52,53), (2.2,3.4,3.60), 3.30, 20),   # lay A
    ]

    fixtures, table, book = [], {}, {}
    for div, home, away, mkt, sels, (ph, pd, pa), lay_px, lay_sz in setup:
        fx = PaperFixture(div, d, home, away, ko, mkt,
                          {"H": sels[0], "D": sels[1], "A": sels[2]})
        fixtures.append(fx)
        table[FixtureKey.build(div, d, home, away, aliases)] = PinnacleOdds(ph, pd, pa)
        book[(mkt, fx.lay_selection_id)] = (lay_px, lay_sz)
    return fixtures, MockPinnacleFeed(table), MockBookProvider(book)


def run_demo(threshold, stake_cap):
    aliases = load_aliases(ALIASES_PATH)
    fixtures, pin, book = demo_fixtures_and_feeds(aliases)
    pipe = PaperPipeline(pin, book, aliases, bank=2000.0,
                         threshold=threshold, stake_cap=stake_cap,
                         log_path=LOG_PATH)

    print(f"DEMO paper run — ¹⁄₃ Kelly | threshold {threshold} | "
          f"cap {stake_cap or 'none'} | bank £2,000")
    print(f"Lay outcomes: {LAY_OUTCOME}\n")

    for plabel in ["T-24h", "T-12h", "T-6h"]:
        recs = pipe.run_pass(fixtures, plabel)
        print(f"── Pass {plabel} ─────────────────────────────────────────────")
        print(f"  {'League':<5} {'Fixture':<28} {'Pin':>5} {'Lay':>5} "
              f"{'Ratio':>6} {'Fire':>5} {'+Stake':>7} {'FilledLiab':>10}")
        for r in recs:
            print(f"  {r['division']:<5} {r['fixture']:<28} "
                  f"{r['pinnacle_price']:>5} {str(r['lay_price']):>5} "
                  f"{r['ratio']:>6} {'YES' if r['fires'] else ' - ':>5} "
                  f"{r['topup_stake']:>7} {r['filled_liability_after']:>10}")
        print()

    s = pipe.summary()
    print(f"Summary: {s['fixtures_bet']}/{s['fixtures_seen']} fixtures bet | "
          f"total stake £{s['total_stake']} | total liability £{s['total_liability']}")
    print(f"Log appended → {LOG_PATH}")


def run_live(pass_label, threshold, stake_cap):
    print("Live mode selected.")
    missing = [k for k in ["BETFAIR_USERNAME", "BETFAIR_PASSWORD", "BETFAIR_APP_KEY",
                           "THE_ODDS_API_KEY"] if not os.getenv(k)]
    if missing:
        print(f"  Cannot run live — missing credentials: {missing}")
        print("  Set them in the environment / .env, then re-run.")
        print("  (Use --demo to exercise the pipeline without credentials.)")
        return
    # Wiring for when creds exist:
    from execution.betfair_client import BetfairClient
    from live.pinnacle_feed import TheOddsApiFeed
    from live.pipeline import BetfairBookProvider

    aliases = load_aliases(ALIASES_PATH)
    client = BetfairClient()
    if not client.login():
        print("  Betfair login failed."); return
    book = BetfairBookProvider(client)
    pin = TheOddsApiFeed()
    # NOTE: fixture discovery from Betfair catalogue + division tagging is the
    # remaining wiring step — deferred until keys are live so it's testable.
    print("  Credentials present. Fixture discovery wiring is the next live step.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="run mock demo, no keys")
    ap.add_argument("--pass", dest="pass_label", default="T-24h",
                    choices=["T-24h", "T-12h", "T-6h"])
    ap.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    ap.add_argument("--cap", type=float, default=None, help="per-bet stake cap £")
    args = ap.parse_args()

    if args.demo:
        run_demo(args.threshold, args.cap)
    else:
        run_live(args.pass_label, args.threshold, args.cap)
