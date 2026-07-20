"""Downloads historical CSV data from football-data.co.uk and caches locally."""

import io
import logging
from pathlib import Path

import pandas as pd
import requests

from config import CACHE_DIR, FOOTBALL_DATA_BASE_URL, ALL_SEASONS, LEAGUES, ACTIVE_LEAGUES

log = logging.getLogger(__name__)

# Canonical column renames: raw CSV header → our internal name
COLUMN_MAP = {
    "Div": "Div", "Date": "Date",
    "HomeTeam": "HomeTeam", "AwayTeam": "AwayTeam",
    "FTHG": "FTHG", "FTAG": "FTAG", "FTR": "FTR",
    "HTHG": "HTHG", "HTAG": "HTAG", "HTR": "HTR",
    "HS": "HS", "AS": "AS", "HST": "HST", "AST": "AST",
    "HC": "HC", "AC": "AC", "HY": "HY", "AY": "AY", "HR": "HR", "AR": "AR",
    # B365 opening odds
    "B365H": "B365H", "B365D": "B365D", "B365A": "B365A",
    # B365 closing odds (same bookmaker, end of market)
    "B365CH": "B365CH", "B365CD": "B365CD", "B365CA": "B365CA",
    # Market maximum odds — opening and closing
    "MaxH": "MaxH",   "MaxD": "MaxD",   "MaxA": "MaxA",
    "MaxCH": "MaxCH", "MaxCD": "MaxCD", "MaxCA": "MaxCA",
    # Market average odds — opening and closing
    "AvgH": "AvgH",   "AvgD": "AvgD",   "AvgA": "AvgA",
    "AvgCH": "AvgCH", "AvgCD": "AvgCD", "AvgCA": "AvgCA",
    # Pinnacle closing (sharp-money reference)
    "PSCD": "PSCD",
    # Legacy BbMx / BbAv (older seasons)
    "BbMxH": "BbMxH", "BbMxD": "BbMxD", "BbMxA": "BbMxA",
    "BbAvH": "BbAvH", "BbAvD": "BbAvD", "BbAvA": "BbAvA",
}

REQUIRED_COLS = ["Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG", "FTR"]


def _cache_path(season: str, league: str) -> Path:
    return CACHE_DIR / f"{season}_{league}.csv"


def download_season(season: str, league: str, force: bool = False) -> pd.DataFrame:
    """
    Download one season/league CSV. Returns empty DataFrame on failure.
    season: e.g. "2425"
    league: e.g. "E1"
    """
    cache = _cache_path(season, league)
    if cache.exists() and not force:
        df = pd.read_csv(cache, low_memory=False)
        df.columns = [c.lstrip("ï»¿") for c in df.columns]
        return df

    url = f"{FOOTBALL_DATA_BASE_URL}/{season}/{league}.csv"
    try:
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        df = pd.read_csv(io.StringIO(resp.text), low_memory=False)
        df.columns = [c.lstrip("ï»¿") for c in df.columns]
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        df.to_csv(cache, index=False)
        log.info("Downloaded %s %s → %d rows", season, league, len(df))
        return df
    except Exception as exc:
        log.warning("Failed to download %s %s: %s", season, league, exc)
        return pd.DataFrame()


def download_all(seasons: list[str] | None = None, leagues: list[str] | None = None,
                 force: bool = False) -> pd.DataFrame:
    """Download all season/league combinations and return a single merged DataFrame."""
    seasons = seasons or ALL_SEASONS
    leagues = leagues or ACTIVE_LEAGUES

    frames = []
    for season in seasons:
        for league in leagues:
            df = download_season(season, league, force=force)
            if df.empty:
                continue
            df["Season"] = season
            frames.append(df)

    if not frames:
        log.error("No data downloaded at all — check network connectivity.")
        return pd.DataFrame()

    combined = pd.concat(frames, ignore_index=True)
    combined = _clean(combined)
    log.info("Total rows after merge & clean: %d", len(combined))
    return combined


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    # Keep only columns we have (schema varies by season), plus injected columns
    injected = [c for c in ["Season"] if c in df.columns]
    existing = {k: v for k, v in COLUMN_MAP.items() if k in df.columns}
    df = df[list(existing.keys()) + injected].rename(columns=existing)

    # Drop rows missing critical fields
    df = df.dropna(subset=[c for c in REQUIRED_COLS if c in df.columns])

    # Parse dates — football-data.co.uk uses DD/MM/YY or DD/MM/YYYY
    df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
    df = df.dropna(subset=["Date"])
    df = df.sort_values("Date").reset_index(drop=True)

    # Numeric coercion
    num_cols = [c for c in df.columns if c not in ("Div", "Date", "HomeTeam", "AwayTeam",
                                                    "FTR", "HTR", "Season")]
    df[num_cols] = df[num_cols].apply(pd.to_numeric, errors="coerce")

    return df


def refresh_current_season() -> pd.DataFrame:
    """Re-download current season data (called each morning)."""
    from config import CURRENT_SEASON
    return download_all(seasons=[CURRENT_SEASON], force=True)
