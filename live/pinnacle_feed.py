"""
Pinnacle odds feed — adapter interface + mock + real-source slot.
================================================================
The pipeline depends only on the abstract `PinnacleFeed.get_odds(...)` contract,
so we can develop and test now and drop in a real source (The Odds API, a
scraper, or Pinnacle's API) later without touching pipeline code.

Fixture identity is (division, date, home_team, away_team) using the SAME
normalisation as the historical matcher, so live fixtures line up with the
Betfair markets exactly as they did in the backtest.
"""

from __future__ import annotations

import os
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from typing import Optional

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "data", "matching"))
from fixture_matcher import normalize, load_aliases, apply_alias, ALIASES_PATH  # noqa: E402

from live.signal import PinnacleOdds

_PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_dotenv():
    """Populate os.environ from the project .env (no python-dotenv dependency)."""
    path = os.path.join(_PROJ, ".env")
    if not os.path.exists(path):
        return
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


@dataclass(frozen=True)
class FixtureKey:
    division: str          # E2 / E3 / SP2 / I2 / T1
    match_date: date
    home_norm: str         # normalised + alias-applied
    away_norm: str

    @classmethod
    def build(cls, division: str, match_date: date, home: str, away: str,
              aliases: dict) -> "FixtureKey":
        return cls(division, match_date,
                   apply_alias(normalize(home), aliases),
                   apply_alias(normalize(away), aliases))


class PinnacleFeed(ABC):
    """Return current Pinnacle 1X2 odds for a fixture, or None if not priced yet."""

    @abstractmethod
    def get_odds(self, key: FixtureKey) -> Optional[PinnacleOdds]:
        ...


# ── Mock feed (deterministic, for pipeline tests + dry runs) ──────────────────
class MockPinnacleFeed(PinnacleFeed):
    """
    In-memory feed seeded with a dict of {FixtureKey: PinnacleOdds}.
    Used to exercise the pipeline end-to-end with no network.
    """
    def __init__(self, table: Optional[dict] = None):
        self._table = table or {}

    def set(self, key: FixtureKey, odds: PinnacleOdds):
        self._table[key] = odds

    def get_odds(self, key: FixtureKey) -> Optional[PinnacleOdds]:
        return self._table.get(key)


# ── The Odds API adapter (real source slot) ───────────────────────────────────
class TheOddsApiFeed(PinnacleFeed):
    """
    Adapter for the-odds-api.com (includes Pinnacle for these leagues on paid tiers).
    Not active until THE_ODDS_API_KEY is set; wired but intentionally minimal —
    we finalise field mapping once you've chosen the subscription.

    League → the-odds-api sport key mapping (to confirm against their catalogue):
      E2  → soccer_efl_league_one? (verify)   E3 → soccer_efl_league_two?
      SP2 → soccer_spain_segunda_division     I2 → soccer_italy_serie_b
      T1  → soccer_turkey_super_league
    """
    # Verified against the live Odds API catalogue (2026-07). Deployable set:
    SPORT_KEYS = {
        "I2":  "soccer_italy_serie_b",          # Serie B
        "E3":  "soccer_england_league2",        # League 2
        "N1":  "soccer_netherlands_eredivisie", # Eredivisie
        "P1":  "soccer_portugal_primeira_liga", # Primeira Liga
        "T1":  "soccer_turkey_super_league",    # Süper Lig
        "E2":  "soccer_england_league1",        # League 1 (on-watch)
        "SP2": "soccer_spain_segunda_division", # Segunda (cut, mapping kept)
    }
    BASE = "https://api.the-odds-api.com/v4"

    def __init__(self, api_key: Optional[str] = None, region: str = "eu"):
        _load_dotenv()
        self.api_key = api_key or os.getenv("ODDS_API_KEY")
        self.region = region
        self._aliases = load_aliases(ALIASES_PATH)
        self._cache: dict = {}    # division → {FixtureKey: PinnacleOdds}
        self.last_credits_remaining: Optional[int] = None

    def active_sports(self) -> set:
        """Free /sports call — which of our leagues are currently live/upcoming."""
        import requests
        try:
            r = requests.get(f"{self.BASE}/sports",
                             params={"apiKey": self.api_key}, timeout=20)
            live = {s["key"] for s in r.json()}
        except Exception:
            return set()
        return {div for div, key in self.SPORT_KEYS.items() if key in live}

    def _fetch_division(self, division: str) -> dict:
        import requests
        sport = self.SPORT_KEYS.get(division)
        if not sport or not self.api_key:
            return {}
        url = f"{self.BASE}/sports/{sport}/odds"
        params = {"apiKey": self.api_key, "regions": self.region,
                  "markets": "h2h", "oddsFormat": "decimal", "bookmakers": "pinnacle"}
        try:
            r = requests.get(url, params=params, timeout=20)
            r.raise_for_status()
            rem = r.headers.get("x-requests-remaining")
            if rem is not None:
                self.last_credits_remaining = int(rem)
            events = r.json()
        except Exception:
            return {}

        table = {}
        for ev in events:
            pin = next((b for b in ev.get("bookmakers", [])
                        if b.get("key") == "pinnacle"), None)
            if not pin:
                continue
            mkt = next((m for m in pin.get("markets", []) if m.get("key") == "h2h"), None)
            if not mkt:
                continue
            prices = {o["name"]: o["price"] for o in mkt.get("outcomes", [])}
            home_name, away_name = ev.get("home_team"), ev.get("away_team")
            draw_p = prices.get("Draw")
            hp, ap = prices.get(home_name), prices.get(away_name)
            if not all([hp, ap, draw_p]):
                continue
            from datetime import datetime, timezone
            ko = datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00"))
            key = FixtureKey.build(division, ko.astimezone(timezone.utc).date(),
                                   home_name, away_name, self._aliases)
            table[key] = PinnacleOdds(home=hp, draw=draw_p, away=ap)
        return table

    def get_odds(self, key: FixtureKey) -> Optional[PinnacleOdds]:
        if key.division not in self._cache:
            self._cache[key.division] = self._fetch_division(key.division)
        return self._cache[key.division].get(key)

    def refresh(self):
        self._cache.clear()


# ── Tennis: 2-way live Pinnacle feed (per-tournament keys) ────────────────────
import re as _re
import unicodedata as _ud


def name_surname_key(full_name: str):
    """'Carlos Alcaraz' -> ('alcaraz','c'); handles accents/hyphens/multi-word."""
    if not full_name:
        return None
    s = _ud.normalize("NFD", full_name.strip().lower())
    s = "".join(c for c in s if _ud.category(c) != "Mn")
    s = _re.sub(r"[^a-z ]", " ", s)
    parts = s.split()
    if len(parts) < 2:
        return None
    return (" ".join(parts[1:]), parts[0][0])   # (surname_tokens, first initial)


def tennis_keys_match(a, b) -> bool:
    """Loose surname match with equal first initial (handles ordering/multi-word)."""
    if a is None or b is None or a[1] != b[1]:
        return False
    x, y = a[0], b[0]
    return x == y or x in y or y in x or x.split()[-1] == y.split()[-1]


@dataclass
class TennisMatch:
    match_date: date
    kickoff: object                 # tz-aware datetime UTC
    p1_name: str; p1_key: tuple; p1_odds: float
    p2_name: str; p2_key: tuple; p2_odds: float


class TennisOddsFeed:
    """
    Live Pinnacle tennis (ATP+WTA singles) via the Odds API per-tournament keys.
    get_matches() returns TennisMatch objects with both players' Pinnacle prices,
    to be joined to Betfair tennis markets by surname+date downstream.

    EXCLUDE_ATP_KEYS: cut from the 6-year by-tournament backtest (dog 2.0-3.0,
    T-8h, thr 1.02) — real samples, consistently negative or minority-of-years
    profitable:
      - ATP Masters 1000 (all 9): -5.8% yield, n=276, only 2/6 years profitable
      - ATP Wimbledon: -10.7%, n=33, 0/0 years profitable in-sample
      - ATP Australian Open: -5.2%, n=49, negative Sharpe, one catastrophic year
    WTA is kept at every tier (broadly positive everywhere; WTA250 is 6/6 years
    positive — the single most reliable slice in the whole backtest). ATP French
    Open / US Open / all ATP 250s & 500s are kept (positive in the breakdown).
    See results/2026-07-15_tennis_by_tournament.txt for the full numbers.
    """
    BASE = "https://api.the-odds-api.com/v4"

    EXCLUDE_ATP_KEYS = {
        # Masters 1000 (all 9)
        "tennis_atp_indian_wells", "tennis_atp_miami_open",
        "tennis_atp_monte_carlo_masters", "tennis_atp_madrid_open",
        "tennis_atp_italian_open", "tennis_atp_canadian_open",
        "tennis_atp_cincinnati_open", "tennis_atp_shanghai_masters",
        "tennis_atp_paris_masters",
        # Slams that back-tested negative for the men's draw specifically
        "tennis_atp_wimbledon", "tennis_atp_aus_open_singles",
    }

    def __init__(self, api_key: Optional[str] = None, region: str = "eu"):
        _load_dotenv()
        self.api_key = api_key or os.getenv("ODDS_API_KEY")
        self.region = region
        self.last_credits_remaining: Optional[int] = None

    def active_tournaments(self) -> list:
        """All active ATP/WTA tournaments MINUS the backtest-cut ATP events
        (see EXCLUDE_ATP_KEYS docstring). WTA is never filtered."""
        import requests
        try:
            r = requests.get(f"{self.BASE}/sports",
                             params={"apiKey": self.api_key}, timeout=20)
            return [s["key"] for s in r.json()
                    if s["key"].startswith(("tennis_atp_", "tennis_wta_"))
                    and s["key"] not in self.EXCLUDE_ATP_KEYS]
        except Exception:
            return []

    def _fetch_tournament(self, sport_key: str) -> list:
        import requests
        from datetime import datetime, timezone
        try:
            r = requests.get(f"{self.BASE}/sports/{sport_key}/odds",
                             params={"apiKey": self.api_key, "regions": self.region,
                                     "markets": "h2h", "oddsFormat": "decimal",
                                     "bookmakers": "pinnacle"}, timeout=20)
            rem = r.headers.get("x-requests-remaining")
            if rem is not None:
                self.last_credits_remaining = int(rem)
            events = r.json()
        except Exception:
            return []
        out = []
        for ev in events:
            pin = next((b for b in ev.get("bookmakers", [])
                        if b.get("key") == "pinnacle"), None)
            if not pin:
                continue
            mkt = next((m for m in pin.get("markets", []) if m.get("key") == "h2h"), None)
            if not mkt or len(mkt.get("outcomes", [])) != 2:
                continue
            (n1, pr1), (n2, pr2) = [(o["name"], o["price"]) for o in mkt["outcomes"]]
            if "/" in n1 or "/" in n2:          # skip doubles
                continue
            k1, k2 = name_surname_key(n1), name_surname_key(n2)
            if not k1 or not k2:
                continue
            ko = datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00"))
            out.append(TennisMatch(ko.astimezone(timezone.utc).date(), ko,
                                   n1, k1, pr1, n2, k2, pr2))
        return out

    def get_matches(self, sport_keys: Optional[list] = None) -> list:
        keys = sport_keys if sport_keys is not None else self.active_tournaments()
        matches = []
        for sk in keys:
            matches.extend(self._fetch_tournament(sk))
        return matches
