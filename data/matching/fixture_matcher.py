"""
Fixture Matcher
===============
Matches Football-Data (FD) fixtures against Betfair Match Odds markets.

For each FD fixture in target leagues (E2, E3, SP2, I2, T1) from Aug 2019 onward,
find the corresponding Betfair market in betfair_bsp.csv.

Outputs:
  - data/matching/football_to_betfair_matches.csv
  - data/matching/unmatched_football_fixtures.csv
  - data/matching/ambiguous_football_fixtures.csv
  - data/matching/unmatched_betfair_markets.csv
  - data/matching/team_alias_suggestions.csv
  - data/cache_with_bsp/{LEAGUE}_with_bsp.csv  (for bsp_backtest.py)

Usage:
  python3 data/matching/fixture_matcher.py
  python3 data/matching/fixture_matcher.py --reparse-betfair
  python3 data/matching/fixture_matcher.py --add-aliases
"""

import os
import re
import sys
import glob
import logging
import unicodedata
from collections import defaultdict
from datetime import timedelta

import pandas as pd
import numpy as np

# ── Try rapidfuzz, fall back to difflib ──────────────────────────────────────
try:
    from rapidfuzz import fuzz as _rfuzz
    def _fuzzy_ratio(a: str, b: str) -> float:
        return _rfuzz.token_set_ratio(a, b)
    FUZZY_ENGINE = "rapidfuzz"
except ImportError:
    from difflib import SequenceMatcher
    def _fuzzy_ratio(a: str, b: str) -> float:
        return SequenceMatcher(None, a, b).ratio() * 100
    FUZZY_ENGINE = "difflib"

log = logging.getLogger(__name__)

# ── Paths ─────────────────────────────────────────────────────────────────────
BASE_DIR     = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BSP_CSV      = os.path.join(BASE_DIR, "data/betfair_bsp.csv")
CACHE_DIR    = os.path.join(BASE_DIR, "data/cache")
MATCH_DIR    = os.path.join(BASE_DIR, "data/matching")
OUT_DIR      = os.path.join(BASE_DIR, "data/cache_with_bsp")
ALIASES_PATH  = os.path.join(BASE_DIR, "config/team_aliases.yml")
MANUAL_OVERRIDES_PATH = os.path.join(BASE_DIR, "config/manual_fixture_matches.csv")

# ── Configuration ─────────────────────────────────────────────────────────────
TARGET_DIVISIONS = ["E2", "E3", "SP2", "I2", "T1",       # validated 5
                    "E0", "E1", "I1", "SP1",             # top flights (ruled out)
                    "N1", "P1", "D1", "F1", "B1"]        # EU expansion (to validate)
START_DATE       = "2019-08-01"

DIVISION_COUNTRY = {
    "E2":  "GB",
    "E3":  "GB",
    "SP2": "ES",
    "I2":  "IT",
    "T1":  "TR",
    "E0":  "GB",   # Premier League
    "E1":  "GB",   # Championship
    "I1":  "IT",   # Serie A
    "SP1": "ES",   # La Liga
    "N1":  "NL",   # Eredivisie (Netherlands)
    "P1":  "PT",   # Primeira Liga (Portugal)
    "D1":  "DE",   # Bundesliga (Germany)
    "F1":  "FR",   # Ligue 1 (France)
    "B1":  "BE",   # Jupiler Pro League (Belgium)
}

AUTO_ACCEPT_THRESHOLD  = 95
MANUAL_REVIEW_THRESHOLD = 85
MIN_GAP                 = 5

# ── Normalizer ────────────────────────────────────────────────────────────────
_SUFFIX_RE  = re.compile(r'\b(fc|afc|cf|cd|sk|fk|as|ac|calcio|club)\b')
_UTD_RE     = re.compile(r'\butd\b')
_SPACE_RE   = re.compile(r'\s+')

def normalize(s: str) -> str:
    """Lowercase, strip accents, remove common suffixes, normalize whitespace."""
    if not s:
        return ""
    # Strip accents
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    # Replace & with and
    s = s.replace("&", "and")
    # Remove punctuation (keep letters, digits, spaces)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    # Remove common suffixes
    s = _SUFFIX_RE.sub(" ", s)
    # Expand utd
    s = _UTD_RE.sub("united", s)
    # Normalize whitespace
    return _SPACE_RE.sub(" ", s).strip()


# ── Alias loading ─────────────────────────────────────────────────────────────
def load_aliases(path: str) -> dict:
    """
    Load config/team_aliases.yml.
    Returns {normalize(variant): normalize(canonical)}.
    """
    if not os.path.exists(path):
        log.warning("Alias file not found: %s", path)
        return {}
    try:
        import yaml
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except ImportError:
        # Manual YAML parser for simple key: [list] format
        data = _parse_simple_yaml(path)

    if not data:
        return {}

    result = {}
    for canonical, variants in data.items():
        if variants is None:
            continue
        norm_canonical = normalize(str(canonical))
        for v in variants:
            norm_v = normalize(str(v))
            result[norm_v] = norm_canonical
    return result


def _parse_simple_yaml(path: str) -> dict:
    """Minimal YAML parser for our aliases format (no PyYAML dependency)."""
    result = {}
    current_key = None
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line_stripped = line.rstrip()
            if not line_stripped or line_stripped.startswith("#"):
                continue
            # Top-level key
            if not line_stripped.startswith(" ") and not line_stripped.startswith("\t"):
                current_key = line_stripped.rstrip(":").strip()
                result[current_key] = []
            elif current_key and line_stripped.strip().startswith("- "):
                val = line_stripped.strip()[2:].strip()
                result[current_key].append(val)
    return result


# ── Candidate indexing ────────────────────────────────────────────────────────
def build_date_index(bsp_df: pd.DataFrame) -> dict:
    """Build {date: [list of row dicts]} for fast date-based lookup."""
    idx = defaultdict(list)
    for row in bsp_df.to_dict("records"):
        ts = pd.to_datetime(row["market_start_time"], utc=True)
        idx[ts.date()].append(row)
    return idx


def get_candidates(date_idx: dict, fixture_date, division: str) -> list:
    """Return Betfair candidates within ±1 day, optionally filtered by country."""
    expected_country = DIVISION_COUNTRY.get(division, "")
    candidates = []
    for delta in [-1, 0, 1]:
        d = fixture_date + timedelta(days=delta)
        for row in date_idx.get(d, []):
            cc = row.get("country_code", "")
            # If country_code is known and doesn't match, skip
            if cc and expected_country and cc != expected_country:
                continue
            candidates.append(row)
    return candidates


# ── Scoring ───────────────────────────────────────────────────────────────────
def apply_alias(name_norm: str, aliases: dict) -> str:
    """Return aliased name if available, else original."""
    return aliases.get(name_norm, name_norm)


def score_candidate(fd_home: str, fd_away: str, fd_date,
                    cand: dict, aliases: dict) -> dict | None:
    """
    Score a Betfair candidate against an FD fixture.
    Returns None if date_score == 0.
    Returns a scoring dict with direction and scores.
    """
    # Date score
    cand_date = pd.to_datetime(cand["market_start_time"], utc=True).date()
    delta = abs((cand_date - fd_date).days)
    if delta == 0:
        date_score = 100
    elif delta == 1:
        date_score = 50
    else:
        return None

    # Normalize FD names
    fd_h_norm = normalize(fd_home)
    fd_a_norm = normalize(fd_away)
    # Apply aliases to FD names
    fd_h_alias = apply_alias(fd_h_norm, aliases)
    fd_a_alias = apply_alias(fd_a_norm, aliases)

    # Normalize BF names
    bf_h_norm = normalize(cand.get("home_name", ""))
    bf_a_norm = normalize(cand.get("away_name", ""))
    # Apply aliases to BF names
    bf_h_alias = apply_alias(bf_h_norm, aliases)
    bf_a_alias = apply_alias(bf_a_norm, aliases)

    # Event name for secondary scoring
    event_name_norm = normalize(cand.get("event_name", ""))

    def score_direction(fh, fa, bh, ba, fh_al, fa_al, bh_al, ba_al):
        # Home team score: max of direct and aliased
        h_score = max(
            _fuzzy_ratio(fh, bh),
            _fuzzy_ratio(fh_al, bh_al),
            _fuzzy_ratio(fh, bh_al),
            _fuzzy_ratio(fh_al, bh),
        )
        # Away team score
        a_score = max(
            _fuzzy_ratio(fa, ba),
            _fuzzy_ratio(fa_al, ba_al),
            _fuzzy_ratio(fa, ba_al),
            _fuzzy_ratio(fa_al, ba),
        )
        # Event name score: does event_name contain both teams?
        en_h = _fuzzy_ratio(fh_al, event_name_norm)
        en_a = _fuzzy_ratio(fa_al, event_name_norm)
        en_score = (en_h + en_a) / 2

        combined = (h_score * 0.35 + a_score * 0.35 +
                    en_score * 0.20 + date_score * 0.10)
        return h_score, a_score, en_score, combined

    # Try HOME_AWAY direction
    h1, a1, en1, c1 = score_direction(
        fd_h_norm, fd_a_norm, bf_h_norm, bf_a_norm,
        fd_h_alias, fd_a_alias, bf_h_alias, bf_a_alias
    )

    # Try AWAY_HOME direction (BF home = FD away)
    h2, a2, en2, c2 = score_direction(
        fd_h_norm, fd_a_norm, bf_a_norm, bf_h_norm,
        fd_h_alias, fd_a_alias, bf_a_alias, bf_h_alias
    )

    if c1 >= c2:
        direction = "HOME_AWAY"
        home_score, away_score, en_score, combined = h1, a1, en1, c1
        # IDs in original order
        matched_home_id  = cand.get("home_id")
        matched_away_id  = cand.get("away_id")
        matched_draw_id  = cand.get("draw_id")
        matched_home_name = cand.get("home_name", "")
        matched_away_name = cand.get("away_name", "")
    else:
        direction = "AWAY_HOME"
        home_score, away_score, en_score, combined = h2, a2, en2, c2
        # Swap: BF away is FD home
        matched_home_id   = cand.get("away_id")
        matched_away_id   = cand.get("home_id")
        matched_draw_id   = cand.get("draw_id")
        matched_home_name = cand.get("away_name", "")
        matched_away_name = cand.get("home_name", "")

    return {
        "combined_score":   round(combined, 2),
        "home_team_score":  round(home_score, 2),
        "away_team_score":  round(away_score, 2),
        "event_name_score": round(en_score, 2),
        "date_score":       date_score,
        "direction":        direction,
        "matched_home_id":  matched_home_id,
        "matched_away_id":  matched_away_id,
        "matched_draw_id":  matched_draw_id,
        "matched_home_name": matched_home_name,
        "matched_away_name": matched_away_name,
        "matched_draw_name": cand.get("draw_name", ""),
        "cand":             cand,
    }


# ── Validation ────────────────────────────────────────────────────────────────
def validate_candidate(cand: dict, fd_date) -> tuple[bool, str]:
    """Return (ok, reason). Checks runner count, draw runner, IDs, date."""
    # 3 runners
    if not (cand.get("home_id") and cand.get("away_id") and cand.get("draw_id")):
        return False, "missing_runner_ids"

    # Draw runner identified
    draw_name = cand.get("draw_name", "").lower()
    if "draw" not in draw_name:
        return False, "no_draw_runner"

    # IDs distinct
    ids = {cand.get("home_id"), cand.get("away_id"), cand.get("draw_id")}
    if len(ids) < 3:
        return False, "duplicate_runner_ids"

    # Date within ±1 day
    cand_date = pd.to_datetime(cand["market_start_time"], utc=True).date()
    if abs((cand_date - fd_date).days) > 1:
        return False, "date_out_of_range"

    return True, ""


# ── Exact / alias matching ────────────────────────────────────────────────────
def exact_match(fd_h_norm: str, fd_a_norm: str, cand: dict, aliases: dict) -> bool:
    """Check if event_name contains both normalized FD team names as substrings."""
    en = normalize(cand.get("event_name", ""))
    if not en:
        return False

    fd_h_alias = apply_alias(fd_h_norm, aliases)
    fd_a_alias = apply_alias(fd_a_norm, aliases)

    # Check both directions
    for fh, fa in [(fd_h_alias, fd_a_alias), (fd_h_norm, fd_a_norm)]:
        if fh in en and fa in en:
            return True
    return False


# ── Load fixtures ─────────────────────────────────────────────────────────────
def load_fixtures(cache_dir: str, divisions: list, start_date: str) -> pd.DataFrame:
    """Load all FD fixture CSVs for target divisions, filter by start_date."""
    frames = []
    for div in divisions:
        files = sorted(glob.glob(os.path.join(cache_dir, f"*_{div}.csv")))
        for fpath in files:
            season = os.path.basename(fpath).split("_")[0]
            try:
                df = pd.read_csv(fpath, encoding="latin1", on_bad_lines="skip")
            except Exception as e:
                log.warning("Could not read %s: %s", fpath, e)
                continue

            # Remove header-repeat rows
            if "Div" in df.columns:
                df = df[df["Div"] != "Div"]

            df["Division"] = div
            df["Season"]   = season
            df["Date"]     = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
            df = df.dropna(subset=["Date", "HomeTeam", "AwayTeam"])
            frames.append(df)

    if not frames:
        return pd.DataFrame()

    all_fixtures = pd.concat(frames, ignore_index=True)
    all_fixtures = all_fixtures[all_fixtures["Date"] >= pd.Timestamp(start_date)]
    all_fixtures = all_fixtures.sort_values(["Division", "Date"]).reset_index(drop=True)
    all_fixtures["fixture_id"] = all_fixtures.index
    return all_fixtures


# ── Main matching logic ───────────────────────────────────────────────────────
def run_matching(bsp_df: pd.DataFrame, fixtures: pd.DataFrame,
                 aliases: dict,
                 manual_overrides: dict | None = None) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Main matching loop.
    Returns (matches_df, unmatched_df, ambiguous_df).

    manual_overrides: dict mapping fixture_id → override row (from load_manual_overrides).
    Overrides are applied before all fuzzy-matching stages.
    """
    date_idx = build_date_index(bsp_df)
    if manual_overrides is None:
        manual_overrides = {}

    match_rows      = []
    unmatched_rows  = []
    ambiguous_rows  = []
    matched_market_ids = set()

    total = len(fixtures)
    for i, (_, fix) in enumerate(fixtures.iterrows()):
        if i % 500 == 0:
            log.info("Matching %d / %d fixtures...", i, total)

        fd_home   = str(fix.get("HomeTeam", ""))
        fd_away   = str(fix.get("AwayTeam", ""))
        fd_date   = fix["Date"].date()
        division  = fix["Division"]
        season    = fix["Season"]
        fix_id    = fix["fixture_id"]

        fd_h_norm = normalize(fd_home)
        fd_a_norm = normalize(fd_away)

        # ── Stage 0: Manual override ──────────────────────────────────────────
        if int(fix_id) in manual_overrides:
            ov = manual_overrides[int(fix_id)]
            mid = ov["betfair_market_id"]
            # Find the Betfair row
            bf_rows = bsp_df[bsp_df["market_id"].astype(str) == str(mid)]
            if not bf_rows.empty:
                cand = bf_rows.iloc[0].to_dict()
                # Use override IDs if provided, else use market's own IDs
                if pd.notna(ov.get("home_selection_id")):
                    cand["home_id"] = ov["home_selection_id"]
                if pd.notna(ov.get("draw_selection_id")):
                    cand["draw_id"] = ov["draw_selection_id"]
                if pd.notna(ov.get("away_selection_id")):
                    cand["away_id"] = ov["away_selection_id"]
                sc = score_candidate(fd_home, fd_away, fd_date, cand, aliases)
                if sc:
                    row = _build_match_row(fix, cand, sc, "manual_override",
                                           sc["combined_score"], None, None)
                    row["approval_note"] = ov.get("approval_note", "")
                    match_rows.append(row)
                    matched_market_ids.add(cand["market_id"])
                    log.info("Manual override applied: fixture %s → market %s", fix_id, mid)
                    continue
            else:
                log.warning("Manual override for fixture %s references unknown market %s", fix_id, mid)

        candidates = get_candidates(date_idx, fd_date, division)

        # ── Stage 1: Exact match ──────────────────────────────────────────────
        exact_matches = [c for c in candidates
                         if exact_match(fd_h_norm, fd_a_norm, c, aliases)]
        if len(exact_matches) == 1:
            cand = exact_matches[0]
            ok, reason = validate_candidate(cand, fd_date)
            if ok:
                sc = score_candidate(fd_home, fd_away, fd_date, cand, aliases)
                if sc:
                    match_rows.append(_build_match_row(
                        fix, cand, sc, "exact", sc["combined_score"], None, None
                    ))
                    matched_market_ids.add(cand["market_id"])
                    continue

        # ── Stage 2: Alias match ──────────────────────────────────────────────
        if len(exact_matches) != 1:
            fd_h_alias = apply_alias(fd_h_norm, aliases)
            fd_a_alias = apply_alias(fd_a_norm, aliases)
            alias_matches = [c for c in candidates
                             if exact_match(fd_h_alias, fd_a_alias, c, aliases)]
            if len(alias_matches) == 1:
                cand = alias_matches[0]
                ok, reason = validate_candidate(cand, fd_date)
                if ok:
                    sc = score_candidate(fd_home, fd_away, fd_date, cand, aliases)
                    if sc:
                        match_rows.append(_build_match_row(
                            fix, cand, sc, "alias", sc["combined_score"], None, None
                        ))
                        matched_market_ids.add(cand["market_id"])
                        continue

        # ── Stage 3: Fuzzy scoring ────────────────────────────────────────────
        scored = []
        for cand in candidates:
            ok, reason = validate_candidate(cand, fd_date)
            if not ok:
                continue
            sc = score_candidate(fd_home, fd_away, fd_date, cand, aliases)
            if sc:
                scored.append(sc)

        scored.sort(key=lambda x: x["combined_score"], reverse=True)

        if scored:
            best = scored[0]
            second_best_score = scored[1]["combined_score"] if len(scored) > 1 else None
            gap = (best["combined_score"] - second_best_score) if second_best_score is not None else None

            if (best["combined_score"] >= AUTO_ACCEPT_THRESHOLD and
                    (second_best_score is None or gap >= MIN_GAP)):
                # Auto-accept
                match_rows.append(_build_match_row(
                    fix, best["cand"], best, "fuzzy",
                    best["combined_score"], second_best_score, gap
                ))
                matched_market_ids.add(best["cand"]["market_id"])
                continue
            elif best["combined_score"] >= MANUAL_REVIEW_THRESHOLD:
                # Ambiguous
                row = _base_fixture_row(fix)
                row.update({
                    "best_bf_market_id":    best["cand"]["market_id"],
                    "best_bf_event_name":   best["cand"].get("event_name", ""),
                    "best_score":           best["combined_score"],
                    "second_best_score":    second_best_score,
                    "gap":                  gap,
                    "bf_home_name":         best["cand"].get("home_name", ""),
                    "bf_away_name":         best["cand"].get("away_name", ""),
                    "direction":            best["direction"],
                })
                ambiguous_rows.append(row)
                continue

        # ── Stage 4: Unmatched ────────────────────────────────────────────────
        row = _base_fixture_row(fix)
        if scored:
            row["closest_bf_event_name"] = scored[0]["cand"].get("event_name", "")
            row["closest_score"]         = scored[0]["combined_score"]
            row["closest_bf_home"]       = scored[0]["cand"].get("home_name", "")
            row["closest_bf_away"]       = scored[0]["cand"].get("away_name", "")
        else:
            row["closest_bf_event_name"] = ""
            row["closest_score"]         = 0
            row["closest_bf_home"]       = ""
            row["closest_bf_away"]       = ""
        unmatched_rows.append(row)

    matches_df   = pd.DataFrame(match_rows)
    unmatched_df = pd.DataFrame(unmatched_rows)
    ambiguous_df = pd.DataFrame(ambiguous_rows)

    # Find unmatched Betfair markets
    all_market_ids = set(bsp_df["market_id"].astype(str))
    unmatched_bf_ids = all_market_ids - {str(m) for m in matched_market_ids}

    return matches_df, unmatched_df, ambiguous_df, unmatched_bf_ids


def _base_fixture_row(fix) -> dict:
    return {
        "fixture_id": fix["fixture_id"],
        "division":   fix["Division"],
        "season":     fix["Season"],
        "date":       fix["Date"].date(),
        "home_team":  fix.get("HomeTeam", ""),
        "away_team":  fix.get("AwayTeam", ""),
    }


def _build_match_row(fix, cand: dict, sc: dict, method: str,
                     combined_score: float, second_best: float | None,
                     gap: float | None) -> dict:
    row = _base_fixture_row(fix)
    row.update({
        "betfair_market_id":          cand["market_id"],
        "betfair_event_id":           cand.get("event_id", ""),
        "betfair_event_name":         cand.get("event_name", ""),
        "betfair_market_start_time":  cand.get("market_start_time", ""),
        "betfair_home_selection_id":  sc["matched_home_id"],
        "betfair_draw_selection_id":  sc["matched_draw_id"],
        "betfair_away_selection_id":  sc["matched_away_id"],
        "betfair_home_runner_name":   sc["matched_home_name"],
        "betfair_draw_runner_name":   sc["matched_draw_name"],
        "betfair_away_runner_name":   sc["matched_away_name"],
        "match_method":               method,
        "match_confidence":           (
            "high" if combined_score >= AUTO_ACCEPT_THRESHOLD else
            "medium" if combined_score >= MANUAL_REVIEW_THRESHOLD else "low"
        ),
        "combined_score":             combined_score,
        "second_best_score":          second_best,
        "gap_to_second_best":         gap,
        "direction":                  sc["direction"],
    })
    return row


# ── Alias suggestions ─────────────────────────────────────────────────────────
def generate_alias_suggestions(unmatched_df: pd.DataFrame,
                                bsp_df: pd.DataFrame) -> pd.DataFrame:
    """For each unmatched FD fixture, find closest BF candidate and suggest alias."""
    if unmatched_df.empty:
        return pd.DataFrame()

    date_idx = build_date_index(bsp_df)
    suggestions = []

    for _, row in unmatched_df.iterrows():
        if not row.get("closest_score", 0) or row["closest_score"] < 30:
            continue
        suggestion = {
            "fd_home":         row["home_team"],
            "fd_away":         row["away_team"],
            "date":            row["date"],
            "division":        row["division"],
            "closest_bf_home": row.get("closest_bf_home", ""),
            "closest_bf_away": row.get("closest_bf_away", ""),
            "closest_event":   row.get("closest_bf_event_name", ""),
            "score":           row.get("closest_score", 0),
            "suggested_alias_home": f"{row['home_team']}: [{row.get('closest_bf_home', '')}]",
            "suggested_alias_away": f"{row['away_team']}: [{row.get('closest_bf_away', '')}]",
        }
        suggestions.append(suggestion)

    return pd.DataFrame(suggestions)


# ── Per-league enriched CSVs ──────────────────────────────────────────────────
def write_enriched_league_csvs(matches_df: pd.DataFrame, bsp_df: pd.DataFrame,
                                fixtures: pd.DataFrame, cache_dir: str,
                                out_dir: str):
    """Join matches with BSP prices, write per-league enriched CSVs."""
    os.makedirs(out_dir, exist_ok=True)

    if matches_df.empty:
        log.warning("No matches to enrich.")
        return

    # Build price lookup from bsp_df
    bsp_prices = bsp_df.set_index("market_id")[
        ["bf_open_home", "bf_open_away", "bf_open_draw",
         "bf_close_home", "bf_close_away", "bf_close_draw"]
    ].copy()

    for division in TARGET_DIVISIONS:
        div_files = sorted(glob.glob(os.path.join(cache_dir, f"*_{division}.csv")))
        if not div_files:
            continue

        # Load all seasons for this division
        frames = []
        for fpath in div_files:
            season = os.path.basename(fpath).split("_")[0]
            try:
                df = pd.read_csv(fpath, encoding="latin1", on_bad_lines="skip")
            except Exception:
                continue
            if "Div" in df.columns:
                df = df[df["Div"] != "Div"]
            df["_Season"] = season
            df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
            df = df.dropna(subset=["Date", "HomeTeam", "AwayTeam"])
            frames.append(df)

        if not frames:
            continue

        div_fixtures = pd.concat(frames, ignore_index=True)
        div_fixtures = div_fixtures[div_fixtures["Date"] >= pd.Timestamp(START_DATE)]

        # Get matches for this division
        div_matches = matches_df[matches_df["division"] == division].copy()

        # Build lookup: (home_team, date) -> match row
        enriched_rows = []
        for _, fix_row in div_fixtures.iterrows():
            home = str(fix_row.get("HomeTeam", ""))
            away = str(fix_row.get("AwayTeam", ""))
            date = fix_row["Date"].date()

            # Find matching row
            match = div_matches[
                (div_matches["home_team"] == home) &
                (div_matches["away_team"] == away) &
                (div_matches["date"] == date)
            ]

            row = fix_row.to_dict()
            if len(match) > 0:
                m = match.iloc[0]
                mid = m["betfair_market_id"]
                direction = m.get("direction", "HOME_AWAY")

                if mid in bsp_prices.index:
                    prices = bsp_prices.loc[mid]
                    if direction == "AWAY_HOME":
                        # Swap home/away prices
                        row["bf_open_home"]   = prices["bf_open_away"]
                        row["bf_open_away"]   = prices["bf_open_home"]
                        row["bf_close_home"]  = prices["bf_close_away"]
                        row["bf_close_away"]  = prices["bf_close_home"]
                    else:
                        row["bf_open_home"]   = prices["bf_open_home"]
                        row["bf_open_away"]   = prices["bf_open_away"]
                        row["bf_close_home"]  = prices["bf_close_home"]
                        row["bf_close_away"]  = prices["bf_close_away"]
                    row["bf_open_draw"]   = prices["bf_open_draw"]
                    row["bf_close_draw"]  = prices["bf_close_draw"]
                    row["bf_match_score"]  = m["combined_score"]
                    row["bf_match_method"] = m["match_method"]
                else:
                    _add_null_bf_cols(row)
            else:
                _add_null_bf_cols(row)

            enriched_rows.append(row)

        out_df = pd.DataFrame(enriched_rows)
        out_path = os.path.join(out_dir, f"{division}_with_bsp.csv")
        out_df.to_csv(out_path, index=False)
        log.info("Wrote %d rows → %s", len(out_df), out_path)


def _add_null_bf_cols(row: dict):
    for col in ["bf_open_home", "bf_open_away", "bf_open_draw",
                "bf_close_home", "bf_close_away", "bf_close_draw"]:
        row[col] = np.nan
    row["bf_match_score"]  = 0.0
    row["bf_match_method"] = ""


# ── Coverage report ───────────────────────────────────────────────────────────
def print_coverage_report(matches_df: pd.DataFrame, unmatched_df: pd.DataFrame,
                           ambiguous_df: pd.DataFrame, fixtures: pd.DataFrame,
                           unmatched_bf_ids: set, bsp_df: pd.DataFrame):
    print("\n" + "="*70)
    print("FIXTURE MATCHING COVERAGE REPORT")
    print("="*70)
    print(f"Fuzzy engine: {FUZZY_ENGINE}")
    print(f"Thresholds: auto_accept={AUTO_ACCEPT_THRESHOLD}, "
          f"manual_review={MANUAL_REVIEW_THRESHOLD}, min_gap={MIN_GAP}")
    print()

    total_fixtures  = len(fixtures)
    total_matched   = len(matches_df)
    total_unmatched = len(unmatched_df)
    total_ambiguous = len(ambiguous_df)

    print(f"{'Division':<8} {'Season':<8} {'Total':>6} {'Exact':>6} "
          f"{'Alias':>6} {'Fuzzy':>6} {'Unmatch':>8} {'Ambig':>6} {'Rate':>7}")
    print("-"*70)

    for div in TARGET_DIVISIONS:
        div_fix  = fixtures[fixtures["Division"] == div]
        seasons  = sorted(div_fix["Season"].unique())

        div_total     = 0
        div_exact     = 0
        div_alias     = 0
        div_fuzzy     = 0
        div_unmatched = 0
        div_ambiguous = 0

        for season in seasons:
            fix_s  = div_fix[div_fix["Season"] == season]
            n_fix  = len(fix_s)

            if not matches_df.empty:
                m_s    = matches_df[(matches_df["division"] == div) &
                                    (matches_df["season"] == season)]
            else:
                m_s = pd.DataFrame()

            if not unmatched_df.empty:
                u_s    = unmatched_df[(unmatched_df["division"] == div) &
                                      (unmatched_df["season"] == season)]
            else:
                u_s = pd.DataFrame()

            if not ambiguous_df.empty:
                a_s    = ambiguous_df[(ambiguous_df["division"] == div) &
                                      (ambiguous_df["season"] == season)]
            else:
                a_s = pd.DataFrame()

            n_exact    = len(m_s[m_s["match_method"] == "exact"]) if not m_s.empty else 0
            n_alias    = len(m_s[m_s["match_method"] == "alias"]) if not m_s.empty else 0
            n_fuzzy    = len(m_s[m_s["match_method"] == "fuzzy"]) if not m_s.empty else 0
            n_unmatched = len(u_s)
            n_ambiguous = len(a_s)
            n_matched  = len(m_s)
            rate = (n_matched / n_fix * 100) if n_fix > 0 else 0

            print(f"{div:<8} {season:<8} {n_fix:>6} {n_exact:>6} "
                  f"{n_alias:>6} {n_fuzzy:>6} {n_unmatched:>8} "
                  f"{n_ambiguous:>6} {rate:>6.1f}%")

            div_total     += n_fix
            div_exact     += n_exact
            div_alias     += n_alias
            div_fuzzy     += n_fuzzy
            div_unmatched += n_unmatched
            div_ambiguous += n_ambiguous

        div_matched = div_exact + div_alias + div_fuzzy
        div_rate = (div_matched / div_total * 100) if div_total > 0 else 0
        print(f"{'':>8} {'TOTAL':<8} {div_total:>6} {div_exact:>6} "
              f"{div_alias:>6} {div_fuzzy:>6} {div_unmatched:>8} "
              f"{div_ambiguous:>6} {div_rate:>6.1f}%")
        print()

    print("-"*70)
    overall_rate = (total_matched / total_fixtures * 100) if total_fixtures > 0 else 0
    print(f"OVERALL: {total_fixtures} fixtures | "
          f"{total_matched} matched ({overall_rate:.1f}%) | "
          f"{total_unmatched} unmatched | "
          f"{total_ambiguous} ambiguous")
    print()

    if not matches_df.empty:
        method_counts = matches_df["match_method"].value_counts()
        print("Match method breakdown:")
        for method, count in method_counts.items():
            print(f"  {method}: {count}")
        print()

    print(f"Total Betfair markets in BSP file: {len(bsp_df)}")
    print(f"Betfair markets matched: {total_matched}")
    print(f"Betfair markets unmatched (informational): {len(unmatched_bf_ids)}")
    print("="*70)


# ── Manual overrides ─────────────────────────────────────────────────────────
def load_manual_overrides(path: str) -> dict:
    """
    Load config/manual_fixture_matches.csv.

    Workflow for adding manual overrides:
    1. Inspect data/matching/ambiguous_football_fixtures.csv to find fixtures
       that scored 85–94 and appear to be correct matches but below auto-accept.
    2. Verify the betfair_market_id is correct by checking the event_name.
    3. Add a row to config/manual_fixture_matches.csv with:
       - football_data_fixture_id: the fixture_id from unmatched/ambiguous file
       - betfair_market_id: the Betfair market ID you want to force-match
       - home_selection_id, draw_selection_id, away_selection_id: runner IDs
         (can be left blank to let the matcher infer from the BSP data)
       - approved_by: your initials or name
       - approval_note: brief reason why the match is correct
    4. Re-run fixture_matcher.py — manual overrides are applied before fuzzy
       matching, so they take precedence over all automated stages.

    Returns {fixture_id: {betfair_market_id, home_selection_id, ...}}
    """
    if not os.path.exists(path):
        log.debug("No manual overrides file at %s", path)
        return {}
    try:
        df = pd.read_csv(path)
    except Exception as e:
        log.warning("Could not read manual overrides: %s", e)
        return {}

    if df.empty or "football_data_fixture_id" not in df.columns:
        return {}

    overrides = {}
    for _, row in df.iterrows():
        fix_id = row.get("football_data_fixture_id")
        mid    = row.get("betfair_market_id")
        if pd.isna(fix_id) or pd.isna(mid):
            continue
        overrides[int(fix_id)] = {
            "betfair_market_id":    str(mid),
            "home_selection_id":    row.get("home_selection_id"),
            "draw_selection_id":    row.get("draw_selection_id"),
            "away_selection_id":    row.get("away_selection_id"),
            "approved_by":          row.get("approved_by", ""),
            "approval_note":        row.get("approval_note", ""),
        }
    log.info("Loaded %d manual fixture overrides from %s", len(overrides), path)
    return overrides


# ── Entry point ───────────────────────────────────────────────────────────────
def main():
    import argparse
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s"
    )

    parser = argparse.ArgumentParser(description="Match FD fixtures to Betfair markets")
    parser.add_argument("--reparse-betfair", action="store_true",
                        help="Force re-parse betfair bsp CSV (re-run parser)")
    parser.add_argument("--add-aliases", action="store_true",
                        help="Only regenerate alias suggestions")
    args = parser.parse_args()

    os.makedirs(MATCH_DIR, exist_ok=True)
    os.makedirs(OUT_DIR, exist_ok=True)

    # ── Load Betfair BSP data ─────────────────────────────────────────────────
    if not os.path.exists(BSP_CSV):
        log.error("BSP CSV not found: %s — run betfair_bsp_parser.py first", BSP_CSV)
        sys.exit(1)

    log.info("Loading Betfair BSP data from %s", BSP_CSV)
    bsp_df = pd.read_csv(BSP_CSV)
    log.info("Loaded %d Betfair markets", len(bsp_df))

    # Check if new-format columns are present
    if "event_name" not in bsp_df.columns:
        log.error(
            "betfair_bsp.csv is missing 'event_name' column. "
            "Run: python3 data/betfair_bsp_parser.py --reparse"
        )
        sys.exit(1)

    # ── Load Football-Data fixtures ───────────────────────────────────────────
    log.info("Loading Football-Data fixtures from %s", CACHE_DIR)
    fixtures = load_fixtures(CACHE_DIR, TARGET_DIVISIONS, START_DATE)
    log.info("Loaded %d FD fixtures from %s onward", len(fixtures), START_DATE)

    if fixtures.empty:
        log.error("No fixtures found in %s for divisions %s", CACHE_DIR, TARGET_DIVISIONS)
        sys.exit(1)

    # ── Load aliases ──────────────────────────────────────────────────────────
    aliases = load_aliases(ALIASES_PATH)
    log.info("Loaded %d alias mappings (engine: %s)", len(aliases), FUZZY_ENGINE)

    # ── Load manual overrides ─────────────────────────────────────────────────
    manual_overrides = load_manual_overrides(MANUAL_OVERRIDES_PATH)

    # ── Run matching ──────────────────────────────────────────────────────────
    log.info("Starting fixture matching...")
    result = run_matching(bsp_df, fixtures, aliases, manual_overrides)
    matches_df, unmatched_df, ambiguous_df, unmatched_bf_ids = result

    # ── Save outputs ──────────────────────────────────────────────────────────
    matches_path = os.path.join(MATCH_DIR, "football_to_betfair_matches.csv")
    matches_df.to_csv(matches_path, index=False)
    log.info("Saved %d matches → %s", len(matches_df), matches_path)

    unmatched_path = os.path.join(MATCH_DIR, "unmatched_football_fixtures.csv")
    unmatched_df.to_csv(unmatched_path, index=False)
    log.info("Saved %d unmatched fixtures → %s", len(unmatched_df), unmatched_path)

    ambiguous_path = os.path.join(MATCH_DIR, "ambiguous_football_fixtures.csv")
    ambiguous_df.to_csv(ambiguous_path, index=False)
    log.info("Saved %d ambiguous fixtures → %s", len(ambiguous_df), ambiguous_path)

    # Unmatched Betfair markets
    bf_unmatched_df = bsp_df[bsp_df["market_id"].astype(str).isin(unmatched_bf_ids)].copy()
    bf_unmatched_path = os.path.join(MATCH_DIR, "unmatched_betfair_markets.csv")
    bf_unmatched_df.to_csv(bf_unmatched_path, index=False)
    log.info("Saved %d unmatched Betfair markets → %s",
             len(bf_unmatched_df), bf_unmatched_path)

    # Alias suggestions
    suggestions_df = generate_alias_suggestions(unmatched_df, bsp_df)
    suggestions_path = os.path.join(MATCH_DIR, "team_alias_suggestions.csv")
    suggestions_df.to_csv(suggestions_path, index=False)
    log.info("Saved %d alias suggestions → %s", len(suggestions_df), suggestions_path)

    # ── Write enriched per-league CSVs ────────────────────────────────────────
    log.info("Writing enriched per-league CSVs...")
    write_enriched_league_csvs(matches_df, bsp_df, fixtures, CACHE_DIR, OUT_DIR)

    # ── Coverage report ───────────────────────────────────────────────────────
    print_coverage_report(
        matches_df, unmatched_df, ambiguous_df, fixtures,
        unmatched_bf_ids, bsp_df
    )


if __name__ == "__main__":
    main()
