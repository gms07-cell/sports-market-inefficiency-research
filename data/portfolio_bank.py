"""Settlement-aware accounting for hypothetical lay positions."""
from collections import defaultdict
from math import fsum, isfinite

import pandas as pd


def kelly_bank(events, cap=None, *, settlement_hours=None, start=2000.0,
               fraction=1/3, commission=0.02, minimum=2.0):
    """Reserve worst-case losses until settlement. Times are UTC.

    Each event needs kickoff, hours_before, L, fkl and won. Supply a settled_at
    timestamp per event or explicitly choose a post-start delay for a scenario.
    Simultaneous entries share available capital pro rata.
    """
    if settlement_hours is not None and (not isfinite(settlement_hours) or settlement_hours < 0):
        raise ValueError("Invalid settlement delay")
    if not isfinite(start) or start <= 0 or not 0 <= fraction <= 1 or not 0 <= commission < 1:
        raise ValueError("Invalid bank, sizing or commission")
    if cap is not None and (not isfinite(cap) or cap < 0):
        raise ValueError("Invalid stake cap")

    entries = defaultdict(list)
    settlements = defaultdict(list)
    times = set()
    for event in events:
        kickoff = pd.to_datetime(event.get("kickoff"), utc=True)
        if pd.isna(kickoff):
            raise ValueError("Missing kickoff. Rebuild the matched data with timestamps.")
        entered = kickoff - pd.Timedelta(hours=event["hours_before"])
        settled = pd.to_datetime(event.get("settled_at"), utc=True)
        if pd.isna(settled):
            if settlement_hours is None:
                raise ValueError("Supply settled_at or specify settlement_hours")
            settled = kickoff + pd.Timedelta(hours=settlement_hours)
        if pd.isna(entered) or entered >= settled or entered > kickoff:
            raise ValueError("Invalid event times")
        if not isfinite(event["L"]) or event["L"] <= 1 or not isfinite(event["fkl"]):
            raise ValueError("Invalid price or sizing fraction")
        entries[entered].append((event, settled))
        times.update((entered, settled))

    bank = peak = start
    reserved = mdd = 0.0
    filled = 0
    history = []
    for time in sorted(times):
        due = settlements[time]
        if due:
            reserved = max(0.0, reserved - fsum(risk for risk, _ in due))
            bank += fsum(pnl for _, pnl in due)
            peak = max(bank, peak)
            mdd = min(mdd, (bank - peak) / peak)
            history.append((time, bank))

        available = max(0.0, bank - reserved)
        requests = []
        for event, settled in entries[time]:
            odds = event["L"]
            stake = fraction * max(0, event["fkl"]) * available / (odds - 1)
            if cap is not None:
                stake = min(stake, cap)
            if stake >= minimum:
                requests.append((event, settled, stake))
        total = fsum(stake * (event["L"] - 1) for event, _, stake in requests)
        scale = min(1.0, available / total) if total else 0.0
        for event, settled, requested in requests:
            stake = requested * scale
            if stake < minimum:
                continue
            risk = stake * (event["L"] - 1)
            reserved += risk
            pnl = stake * (1 - commission) if event["won"] else -risk
            settlements[settled].append((risk, pnl))
            filled += 1

    return {"final": bank, "mdd": mdd, "banks": history, "filled": filled}
