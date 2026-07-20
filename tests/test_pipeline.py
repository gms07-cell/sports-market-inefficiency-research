"""
End-to-end pipeline test — three-pass loop against mock Pinnacle + mock book.
Proves: signal fires, liability accumulates across passes (top-up, not re-bet),
and thin liquidity caps each pass.
"""

import os
import sys
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from live.signal import PinnacleOdds
from live.pinnacle_feed import MockPinnacleFeed, FixtureKey
from live.pipeline import PaperPipeline, PaperFixture, MockBookProvider

ALIASES = {}   # names already canonical in this test


def make_fixture():
    return PaperFixture(
        division="I2",                       # I2 → lay HOME
        match_date=date(2026, 8, 22),
        home="Modena", away="Bari",
        kickoff=datetime(2026, 8, 22, 18, 0, tzinfo=timezone.utc),
        market_id="1.234567",
        selection_ids={"H": 111, "D": 222, "A": 333},
    )


def test_three_pass_topup_accumulates():
    fx = make_fixture()
    # Pinnacle home 2.10 → we lay home. Book best-lay 1.98 → ratio 1.061 > 1.03
    pin = MockPinnacleFeed({
        FixtureKey.build("I2", fx.match_date, "Modena", "Bari", ALIASES):
            PinnacleOdds(home=2.10, draw=3.40, away=4.20)
    })
    # thin book each pass so no single pass fills the whole Kelly target
    book = MockBookProvider({("1.234567", 111): (1.98, 15.0)})

    pipe = PaperPipeline(pin, book, ALIASES, bank=2000.0, threshold=1.03)

    r1 = pipe.run_pass([fx], "T-24h")[0]
    assert r1["fires"]
    assert r1["topup_stake"] == 15.0                       # capped by £15 book
    liab1 = pipe.state["1.234567"].filled_liability

    r2 = pipe.run_pass([fx], "T-12h")[0]
    assert r2["fires"]
    assert r2["filled_liability_before"] == round(liab1, 2)  # remembers pass 1
    liab2 = pipe.state["1.234567"].filled_liability
    assert liab2 > liab1                                    # topped up, not reset

    r3 = pipe.run_pass([fx], "T-6h")[0]
    # by now cumulative liability may reach the ¹⁄₃-Kelly target → stops
    assert pipe.state["1.234567"].filled_liability >= liab2

    s = pipe.summary()
    assert s["fixtures_bet"] == 1


def test_no_fire_when_book_aligned():
    fx = make_fixture()
    pin = MockPinnacleFeed({
        FixtureKey.build("I2", fx.match_date, "Modena", "Bari", ALIASES):
            PinnacleOdds(home=2.10, draw=3.40, away=4.20)
    })
    # best-lay 2.08 → ratio 2.10/2.08 = 1.0096 < 1.03 → no fire
    book = MockBookProvider({("1.234567", 111): (2.08, 500.0)})
    pipe = PaperPipeline(pin, book, ALIASES, bank=2000.0, threshold=1.03)
    r = pipe.run_pass([fx], "T-24h")[0]
    assert not r["fires"]
    assert "below threshold" in r["reason"]


def test_missing_pinnacle_price_skips():
    fx = make_fixture()
    pin = MockPinnacleFeed({})                              # nothing priced
    book = MockBookProvider({("1.234567", 111): (1.98, 500.0)})
    pipe = PaperPipeline(pin, book, ALIASES, bank=2000.0)
    recs = pipe.run_pass([fx], "T-24h")
    assert recs == []                                      # skipped, no crash


def test_csv_log_written(tmp_path=None):
    import tempfile
    fx = make_fixture()
    pin = MockPinnacleFeed({
        FixtureKey.build("I2", fx.match_date, "Modena", "Bari", ALIASES):
            PinnacleOdds(home=2.10, draw=3.40, away=4.20)
    })
    book = MockBookProvider({("1.234567", 111): (1.98, 500.0)})
    path = os.path.join(tempfile.mkdtemp(), "paper_log.csv")
    pipe = PaperPipeline(pin, book, ALIASES, bank=2000.0, threshold=1.03,
                         log_path=path)
    pipe.run_pass([fx], "T-24h")
    assert os.path.exists(path)
    with open(path) as f:
        lines = f.readlines()
    assert len(lines) == 2                                 # header + 1 row


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in fns:
        try:
            fn()
            print(f"  PASS  {fn.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"  FAIL  {fn.__name__}: {e}")
        except Exception as e:
            import traceback; traceback.print_exc()
            print(f"  ERROR {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{passed}/{len(fns)} passed")
