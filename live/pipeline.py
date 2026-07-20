"""
Paper-trading pipeline — three-pass loop (T-24h / T-12h / T-6h).
================================================================
For each fixture, at each scheduled pass:
  1. pull CURRENT Pinnacle 1X2 (anchor to live price — design rule 1)
  2. pull Betfair book: best-lay price + size on the runner we lay for this league
  3. evaluate the signal, sized by ¹⁄₃-Kelly minus liability already filled
  4. LOG the intended fill (paper — no order placed)

Live we see the REAL best-lay price and size, so we take the actual offer — no
synthetic spread needed (the backtest's +ticks modelled the LTP→offer gap, which
disappears when we observe the book directly).

Everything is dependency-injected (PinnacleFeed, BookProvider) so the whole loop
runs end-to-end against mocks with no network / no API keys.
"""

from __future__ import annotations

import csv
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timezone
from typing import Optional

from live.signal import evaluate, PinnacleOdds, SignalResult, DEFAULT_THRESHOLD
from live.pinnacle_feed import PinnacleFeed, FixtureKey

# League → outcome we LAY (from the validated combos)
LAY_OUTCOME = {"SP2": "A", "T1": "A", "I2": "H", "E2": "D", "E3": "A"}

PASSES = ["T-24h", "T-12h", "T-6h"]        # scheduled snapshot windows
PASS_HOURS = {"T-24h": 24, "T-12h": 12, "T-6h": 6}


@dataclass
class PaperFixture:
    division: str
    match_date: date
    home: str
    away: str
    kickoff: datetime                        # tz-aware UTC
    market_id: str
    selection_ids: dict                      # {"H": id, "D": id, "A": id}

    def key(self, aliases: dict) -> FixtureKey:
        return FixtureKey.build(self.division, self.match_date,
                                self.home, self.away, aliases)

    @property
    def lay_outcome(self) -> str:
        return LAY_OUTCOME[self.division]

    @property
    def lay_selection_id(self):
        return self.selection_ids[self.lay_outcome]


# ── Book provider protocol ────────────────────────────────────────────────────
class BookProvider(ABC):
    @abstractmethod
    def best_lay(self, market_id: str, selection_id) -> tuple[Optional[float], float]:
        """Return (best_lay_price, size_available) or (None, 0.0)."""
        ...


class BetfairBookProvider(BookProvider):
    """Wraps the existing execution.betfair_client.BetfairClient."""
    def __init__(self, client):
        self.client = client

    def best_lay(self, market_id, selection_id):
        books = self.client.get_market_odds([market_id])
        runner = books.get(market_id, {}).get("runners", {}).get(selection_id, {})
        return runner.get("lay_price"), (runner.get("lay_size") or 0.0)


class MockBookProvider(BookProvider):
    """{(market_id, selection_id): (price, size)} for tests / dry runs."""
    def __init__(self, table: Optional[dict] = None):
        self.table = table or {}

    def best_lay(self, market_id, selection_id):
        return self.table.get((market_id, selection_id), (None, 0.0))


# ── Per-fixture accumulated state (survives across passes) ────────────────────
@dataclass
class FixtureState:
    filled_liability: float = 0.0
    fills: list = field(default_factory=list)   # list of dicts


# ── The pipeline ──────────────────────────────────────────────────────────────
class PaperPipeline:
    def __init__(self, pinnacle: PinnacleFeed, book: BookProvider,
                 aliases: dict, bank: float,
                 threshold: float = DEFAULT_THRESHOLD,
                 stake_cap: Optional[float] = None,
                 log_path: Optional[str] = None):
        self.pinnacle = pinnacle
        self.book = book
        self.aliases = aliases
        self.bank = bank
        self.threshold = threshold
        self.stake_cap = stake_cap
        self.log_path = log_path
        self.state: dict[str, FixtureState] = {}     # market_id → state

    def run_pass(self, fixtures: list[PaperFixture], pass_label: str,
                 now: Optional[datetime] = None) -> list[dict]:
        """Run one snapshot pass over all fixtures. Returns list of fill records."""
        now = now or datetime.now(timezone.utc)
        records = []
        for fx in fixtures:
            st = self.state.setdefault(fx.market_id, FixtureState())
            outcome = fx.lay_outcome

            pin = self.pinnacle.get_odds(fx.key(self.aliases))
            if pin is None:
                continue                                   # not priced by Pinnacle yet

            lay_price, lay_size = self.book.best_lay(fx.market_id, fx.lay_selection_id)

            res: SignalResult = evaluate(
                pin, outcome, lay_price, lay_size, self.bank,
                already_filled_liability=st.filled_liability,
                threshold=self.threshold, stake_cap=self.stake_cap,
            )

            rec = {
                "ts": now.isoformat(),
                "pass": pass_label,
                "division": fx.division,
                "fixture": f"{fx.home} v {fx.away}",
                "kickoff": fx.kickoff.isoformat(),
                "market_id": fx.market_id,
                "outcome": outcome,
                "pinnacle_price": round(getattr(pin, {"H":"home","D":"draw","A":"away"}[outcome]), 3),
                "pinnacle_prob": round(res.prob, 4),
                "lay_price": lay_price,
                "lay_size_avail": lay_size,
                "ratio": round(res.ratio, 4),
                "fires": res.fires,
                "reason": res.reason,
                "topup_stake": round(res.topup_stake, 2),
                "topup_liability": round(res.topup_liability, 2),
                "filled_liability_before": round(st.filled_liability, 2),
            }

            if res.fires:
                st.filled_liability += res.topup_liability
                st.fills.append(rec)
            rec["filled_liability_after"] = round(st.filled_liability, 2)
            records.append(rec)

        if self.log_path:
            self._append_log(records)
        return records

    def _append_log(self, records: list[dict]):
        if not records:
            return
        new = not os.path.exists(self.log_path)
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        with open(self.log_path, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(records[0].keys()))
            if new:
                w.writeheader()
            for r in records:
                w.writerow(r)

    def summary(self) -> dict:
        n_fix = len(self.state)
        n_bet = sum(1 for s in self.state.values() if s.fills)
        total_liab = sum(s.filled_liability for s in self.state.values())
        total_stake = sum(f["topup_stake"] for s in self.state.values() for f in s.fills)
        return {"fixtures_seen": n_fix, "fixtures_bet": n_bet,
                "total_liability": round(total_liab, 2),
                "total_stake": round(total_stake, 2)}
