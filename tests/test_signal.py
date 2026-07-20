"""
Tests for live/signal.py — verify it reproduces the validated backtest math
and the three live design rules (current-anchor, price-dependent top-up, take-book).
"""

import os
import sys
import math

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from live.signal import (
    PinnacleOdds, lay_kelly_fraction, evaluate,
    BETFAIR_COMMISSION, KELLY_FRACTION,
)


def approx(a, b, tol=1e-6):
    return abs(a - b) <= tol


# ── De-vig matches the backtest formula ──────────────────────────────────────
def test_devig_normalises_to_one():
    o = PinnacleOdds(home=2.10, draw=3.40, away=3.90)
    ph, pd, pa = o.implied()
    assert approx(ph + pd + pa, 1.0)
    # each is raw/overround
    ov = 1/2.10 + 1/3.40 + 1/3.90
    assert approx(ph, (1/2.10) / ov)
    assert approx(pa, (1/3.90) / ov)


def test_overround_above_one():
    o = PinnacleOdds(2.0, 3.5, 4.0)
    assert o.overround > 1.0


# ── Lay-Kelly matches fkl = q - p(L-1)/(1-c) ─────────────────────────────────
def test_lay_kelly_formula():
    # p=0.22 at L=4.0 gives a POSITIVE edge (not clamped), so we can compare directly
    p, L, c = 0.22, 4.0, BETFAIR_COMMISSION
    expected = (1 - p) - (p * (L - 1)) / (1 - c)
    assert expected > 0                                  # sanity: this case has edge
    assert approx(lay_kelly_fraction(p, L, c), expected)


def test_lay_kelly_clamped_at_zero():
    # very likely outcome, high lay price → negative raw → clamp 0
    assert lay_kelly_fraction(0.90, 5.0) == 0.0


# ── Signal fires only above threshold ─────────────────────────────────────────
def test_below_threshold_does_not_fire():
    # Pinnacle away 4.00, lay available 3.95 → ratio 1.0127 < 1.03
    o = PinnacleOdds(2.0, 3.6, 4.00)
    r = evaluate(o, "A", lay_price=3.95, lay_size_available=1000,
                 bank=2000, threshold=1.03)
    assert not r.fires
    assert "below threshold" in r.reason


def test_above_threshold_fires_with_correct_sizing():
    # Pinnacle away 4.20, lay available 4.00 → ratio 1.05 > 1.03
    o = PinnacleOdds(2.10, 3.60, 4.20)
    bank = 2000.0
    r = evaluate(o, "A", lay_price=4.00, lay_size_available=10_000,
                 bank=bank, threshold=1.03)
    assert r.fires
    # recompute expected liability/stake by hand
    p = o.prob("A")
    fkl = (1 - p) - (p * 3.0) / (1 - BETFAIR_COMMISSION)
    exp_liab = KELLY_FRACTION * fkl * bank
    exp_stake = exp_liab / 3.0
    assert approx(r.topup_liability, exp_liab, tol=1e-4)
    assert approx(r.topup_stake, exp_stake, tol=1e-4)


# ── Design rule 2: price-dependent top-up (never chase) ──────────────────────
def test_topup_subtracts_already_filled():
    o = PinnacleOdds(2.10, 3.60, 4.20)
    bank = 2000.0
    full = evaluate(o, "A", 4.00, 10_000, bank, threshold=1.03)
    # already filled half the target liability at an equal-or-better edge
    half = full.target_liability / 2
    r = evaluate(o, "A", 4.00, 10_000, bank,
                 already_filled_liability=half, threshold=1.03)
    assert r.fires
    assert approx(r.topup_liability, full.target_liability - half, tol=1e-4)


def test_no_topup_when_target_met():
    o = PinnacleOdds(2.10, 3.60, 4.20)
    full = evaluate(o, "A", 4.00, 10_000, 2000, threshold=1.03)
    r = evaluate(o, "A", 4.00, 10_000, 2000,
                 already_filled_liability=full.target_liability, threshold=1.03)
    assert not r.fires
    assert "already filled" in r.reason


# ── Design rule 3: take the book — cannot exceed available size ───────────────
def test_capped_by_available_liquidity():
    o = PinnacleOdds(2.10, 3.60, 4.20)
    r = evaluate(o, "A", 4.00, lay_size_available=5.0,  # only £5 sitting there
                 bank=2000, threshold=1.03)
    assert r.fires
    assert approx(r.topup_stake, 5.0)


def test_stake_cap_applied():
    o = PinnacleOdds(2.10, 3.60, 4.20)
    r = evaluate(o, "A", 4.00, 10_000, bank=2000,
                 threshold=1.03, stake_cap=20.0)
    assert r.fires
    assert r.topup_stake <= 20.0 + 1e-9


# ── Design rule 1: anchoring to current Pinnacle kills fake signals ──────────
def test_news_move_does_not_manufacture_signal():
    """
    Frozen-opener failure mode: away opens 4.50, news makes away likelier,
    both Pinnacle and Betfair shorten to ~4.10. With a FROZEN 4.50 anchor the
    ratio 4.50/4.10 = 1.098 would fire hard. With the CURRENT price (4.15) the
    ratio 4.15/4.10 = 1.012 < 1.03 correctly does NOT fire.
    """
    current = PinnacleOdds(2.30, 3.70, 4.15)
    r = evaluate(current, "A", lay_price=4.10, lay_size_available=10_000,
                 bank=2000, threshold=1.03)
    assert not r.fires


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
            print(f"  ERROR {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{passed}/{len(fns)} passed")
