"""
Correlated-market lag — does Match Odds movement predict a LATER O/U move?
============================================================================
Mechanism: Match Odds is the most liquid, most-watched market; O/U 2.5 is
thinner. If sharp money moves Match Odds first, O/U should catch up with a
lag — meaning a big Match-Odds move at checkpoint (A→B) should correlate more
with the O/U move in the NEXT interval (B→C) than with the O/U move in the
SAME interval (A→B), where an efficient/synchronized market would show the
opposite (all correlation concurrent, none lagged).

Model-free: no probability model needed, pure statistical lead-lag test.
Join: O/U's eventId == Match Odds' matched betfair_event_id (exact, no fuzzy
matching needed) → data/basic_ltp_timeline.csv gives the real Match Odds
price path for the same event.
"""
import os
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CP_ORDER = ["24h", "12h", "8h", "6h", "4h", "2h", "1h", "30m"]  # coarse -> fine


def to_f(v):
    try:
        f = float(v)
        return f if f > 1.0 else np.nan
    except (TypeError, ValueError):
        return np.nan


def build_joined():
    ou = pd.read_csv(os.path.join(BASE, "data/ou_timeline_sample.csv"), low_memory=False)
    ou["event_id"] = ou["event_id"].astype(str)

    matches = pd.read_csv(os.path.join(BASE, "data/matching/football_to_betfair_matches.csv"),
                          low_memory=False)
    matches["betfair_event_id"] = matches["betfair_event_id"].astype(str)
    matches["betfair_market_id"] = matches["betfair_market_id"].astype(str)

    tl = pd.read_csv(os.path.join(BASE, "data/basic_ltp_timeline.csv"), low_memory=False)
    tl["market_id"] = tl["market_id"].astype(str)

    # O/U -> matched fixture (via eventId) -> Match Odds market_id -> its price path
    m = ou.merge(matches[["betfair_event_id", "betfair_market_id", "division", "date",
                          "home_team", "away_team", "betfair_home_selection_id",
                          "betfair_away_selection_id"]],
                left_on="event_id", right_on="betfair_event_id", how="inner")
    m = m.merge(tl, left_on="betfair_market_id", right_on="market_id",
               suffixes=("_ou", "_mo"), how="inner")
    return m


def moves_dataset(df):
    """For each fixture, compute Match-Odds away-prob and O/U over-price at
    every checkpoint, then derive consecutive-interval moves for both."""
    rows = []
    for _, r in df.iterrows():
        # locate which rid slot is the away runner in the Match Odds timeline row
        away_sel = r.get("betfair_away_selection_id")
        away_slot = None
        for j in range(3):
            if r.get(f"rid{j}") == away_sel:
                away_slot = j
                break
        if away_slot is None:
            continue

        mo_away = {}
        ou_over = {}
        for cp in CP_ORDER:
            mo_p = to_f(r.get(f"p{away_slot}_{cp}"))
            ou_p = to_f(r.get(f"over_{cp}"))
            if not np.isnan(mo_p):
                mo_away[cp] = 1.0 / mo_p     # implied away-win prob
            if not np.isnan(ou_p):
                ou_over[cp] = 1.0 / ou_p     # implied P(over 2.5)

        for i in range(len(CP_ORDER) - 2):
            a, b, c = CP_ORDER[i], CP_ORDER[i + 1], CP_ORDER[i + 2]
            if a not in mo_away or b not in mo_away:
                continue
            if a not in ou_over or b not in ou_over or c not in ou_over:
                continue
            mo_move_ab = mo_away[b] - mo_away[a]
            ou_move_ab = ou_over[b] - ou_over[a]     # concurrent
            ou_move_bc = ou_over[c] - ou_over[b]      # next interval (lag)
            rows.append({"mo_move": mo_move_ab, "ou_concurrent": ou_move_ab,
                        "ou_lag": ou_move_bc, "interval": f"{a}->{b}->{c}"})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    print("Joining O/U to matched Match Odds price paths (via eventId)...")
    joined = build_joined()
    print(f"Joined fixtures: {len(joined)} (unique events: {joined['event_id'].nunique()})")
    if len(joined) == 0:
        print("No joins yet — need more O/U files downloaded. Exiting.")
        raise SystemExit(0)

    moves = moves_dataset(joined)
    print(f"Move-pairs (fixture x consecutive-checkpoint-triple): {len(moves)}")
    if len(moves) < 30:
        print("Too few move-pairs yet for a meaningful correlation test.")
        raise SystemExit(0)

    print(f"\n{'='*70}")
    print("LEAD-LAG TEST — correlation of Match-Odds move with O/U move")
    print("="*70)
    r_concurrent = moves["mo_move"].corr(moves["ou_concurrent"])
    r_lag = moves["mo_move"].corr(moves["ou_lag"])
    print(f"  corr(MO move, O/U CONCURRENT move):  {r_concurrent:+.4f}")
    print(f"  corr(MO move, O/U NEXT-interval move): {r_lag:+.4f}")
    print()
    if r_lag > r_concurrent and r_lag > 0.05:
        print("  -> Evidence of LAG: O/U catches up to Match Odds with a delay.")
    elif abs(r_concurrent) > abs(r_lag):
        print("  -> Markets move TOGETHER (concurrent), no exploitable lag.")
    else:
        print("  -> No clear relationship either way (both near zero).")

    print(f"\n  By interval position:")
    for interval, g in moves.groupby("interval"):
        if len(g) < 15:
            continue
        rc = g["mo_move"].corr(g["ou_concurrent"])
        rl = g["mo_move"].corr(g["ou_lag"])
        print(f"    {interval:<20} n={len(g):<5} concurrent r={rc:>+.3f}  lag r={rl:>+.3f}")
