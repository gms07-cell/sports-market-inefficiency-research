"""Small synthetic examples. No exchange account or historic feed required."""
import bz2
import json

import numpy as np
import pandas as pd
import pytest

from backtesting.metrics import max_drawdown
from data import basic_time_parse, tennis_parse
from data.portfolio_bank import kelly_bank
from data.tennis_walkforward import walk_forward
from data.tennis_wf_stats import bets, flat
from live.signal import PinnacleOdds, evaluate, evaluate_tennis_underdog


def event(hour=12, won=False):
    return dict(kickoff=f"2024-01-01 {hour}:00Z", hours_before=1, L=2.0, fkl=0.9, won=won)


def test_first_loss_counts_towards_drawdown():
    assert max_drawdown(np.array([-50.0])) == pytest.approx(-0.05)
    result = kelly_bank([event()], start=100, settlement_hours=2)
    assert result["mdd"] == pytest.approx(-0.3)


def test_overlapping_entries_cannot_spend_unsettled_winnings():
    # First position risks £30, leaving £70. Second risks 30% of £70.
    result = kelly_bank([event(12, True), event(13)], start=100, settlement_hours=2)
    assert result["final"] == pytest.approx(100 + 30 * 0.98 - 21)
    assert result["banks"][0][0] == pd.Timestamp("2024-01-01 14:00Z")


def test_observed_settlement_releases_funds_before_next_entry():
    first = dict(event(12, True), settled_at="2024-01-01 13:00Z")
    second = dict(event(14), settled_at="2024-01-01 15:00Z")
    result = kelly_bank([second, first], start=100)
    assert result["final"] == pytest.approx(129.4 * 0.7)


def test_simultaneous_positions_share_capital():
    events = [event()] * 5
    assert kelly_bank(events, start=100, settlement_hours=3)["final"] == pytest.approx(0)
    events.append(event(won=True))
    a = kelly_bank(events, start=100, settlement_hours=3)
    b = kelly_bank(events[::-1], start=100, settlement_hours=3)
    assert a["final"] == pytest.approx(b["final"])


def test_no_implicit_instant_settlement():
    with pytest.raises(ValueError, match="settled_at"):
        kelly_bank([event()])
    with pytest.raises(ValueError, match="kickoff"):
        kelly_bank([dict(event(), kickoff=None)], settlement_hours=1)


def tennis(year, odds, won):
    return dict(date=f"{year}-02-01", PSW=1.3 if won else 3.4, PSL=3.4 if won else 1.3,
                win_8h=odds, los_8h=odds)


def test_equal_prices_have_no_underdog():
    row = dict(tennis(2023, 2.1, False), PSW=2.4, PSL=2.4)
    assert bets(pd.DataFrame([row])).empty
    assert not evaluate_tennis_underdog(2.4, 2.4, "A", 2.1, 50, 1000).fires


def test_band_is_selected_only_on_earlier_seasons():
    train = [tennis(2022, 1.8, i < 15) for i in range(20)]
    train += [tennis(2023, 2.2, i < 10) for i in range(20)]
    for outcome in [True, False]:
        test = [tennis(2024, 1.8, outcome)] * 20 + [tennis(2024, 2.2, not outcome)] * 20
        band, summary = walk_forward(pd.DataFrame(train + test))
        assert band == (1.5, 2.0)
        assert summary["y"] == pytest.approx(0.98 if outcome else -0.8)


def test_insufficient_samples_and_invalid_split():
    matches = pd.DataFrame([tennis(2023, 2.4, True)])
    assert walk_forward(matches) == (None, None)
    with pytest.raises(ValueError):
        walk_forward(matches, years=(2023, 2024))


def test_annualisation_uses_frequency_instead_of_total_bets():
    sample = [tennis(2022, 2.2, i < 8) for i in range(10)]
    more = [dict(row, date="2023-02-01") for row in sample]
    assert flat(bets(pd.DataFrame(sample)))["ann"] == pytest.approx(
        flat(bets(pd.DataFrame(sample + more)))["ann"])


def test_invalid_prices_and_liquidity_do_not_fire():
    assert not evaluate(PinnacleOdds(0, 3, 5), "H", 1.9, 10, 500).fires
    for value in [0, np.nan, np.inf, -1]:
        assert not evaluate(PinnacleOdds(2.2, 3, 5), "H", 1.9, value, 500).fires
        assert not evaluate_tennis_underdog(1.5, 3.4, "A", value, 20, 500).fires


def stream(tmp_path, sport="2"):
    path = tmp_path / "1.10.bz2"
    start = pd.Timestamp("2024-05-01 15:00Z")
    rows = []
    for hours, status, price in [(14, "OPEN", 2.4), (13, "SUSPENDED", None),
                                 (10, "OPEN", 2.6), (7, "OPEN", 2.8)]:
        md = dict(eventTypeId=sport, marketType="MATCH_ODDS", marketTime=start.isoformat(),
                  runners=[{"id": 1, "name": "A"}, {"id": 2, "name": "B"}], status=status)
        pt = int((start - pd.Timedelta(hours=hours)).timestamp() * 1000)
        rows.append(json.dumps(dict(op="mcm", pt=pt, mc=[
            dict(marketDefinition=md, rc=[dict(id=1, ltp=price)])])))
    path.write_bytes(bz2.compress("\n".join(rows).encode()))
    return str(path)


def test_checkpoint_only_uses_prior_trades_and_stops_at_end_of_file(tmp_path):
    tennis_row = tennis_parse.parse_file(stream(tmp_path))
    football_row = basic_time_parse.parse_file((stream(tmp_path, "1"), "1.10"))
    for row, runner in [(tennis_row, "r0"), (football_row, "p0")]:
        assert row[runner + "_12h"] == 2.4
        assert row[runner + "_8h"] == 2.6
        assert row[runner + "_4h"] is None


def test_tennis_parser_excludes_other_sports(tmp_path):
    assert tennis_parse.parse_file(stream(tmp_path, "1")) is None


def test_football_and_tennis_reach_the_same_settlement_clock(tmp_path, monkeypatch):
    from data import portfolio_full_stats as report

    start = pd.Timestamp("2024-02-01 15:00Z")
    matches = pd.DataFrame([dict(date=start.tz_localize(None).normalize(), division="T1",
                                 home_team="A", away_team="B", betfair_market_id="1.100",
                                 betfair_away_selection_id=123)])
    timeline = {"1.100": dict(kickoff_ms=start.timestamp()*1000, rid0=123, p0_12h=2.2)}
    cache = tmp_path / "data" / "cache"
    cache.mkdir(parents=True)
    (cache / "2024_T1.csv").write_text(
        "Date,HomeTeam,AwayTeam,PSH,PSD,PSA,FTR\n01/02/2024,A,B,2,3,3.5,H\n")
    tennis_dir = tmp_path / "data" / "tennis"
    tennis_dir.mkdir()
    row = dict(tennis(2024, 2.2, True), kickoff=start.isoformat())
    pd.DataFrame([row]).to_csv(tennis_dir / "tennis_matched.csv", index=False)
    monkeypatch.setattr(report.eu, "BASE", str(tmp_path))
    monkeypatch.setattr(report, "BASE", str(tmp_path))
    football, _ = report.football_events(matches, timeline)
    all_events = football + report.tennis_events()
    result = kelly_bank(all_events, settlement_hours=4, cap=10)
    assert result["filled"] == 2
    assert result["banks"] == [(start + pd.Timedelta(hours=4), pytest.approx(2019.6))]
