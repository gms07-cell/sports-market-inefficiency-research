"""
Fixture Matching Audit Script
==============================
Analyses unmatched fixtures, produces failure classifications,
betfair availability grids, time-difference audits, wide-window
candidate searches and alias suggestions.

Run from the quant_betting directory:
    python3 data/matching/audit.py
"""

import os
import re
import sys
import glob
import unicodedata
from collections import defaultdict
from datetime import date, timedelta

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

# ── Paths ─────────────────────────────────────────────────────────────────────
BASE_DIR     = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BSP_CSV      = os.path.join(BASE_DIR, "data/betfair_bsp.csv")
CACHE_DIR    = os.path.join(BASE_DIR, "data/cache")
MATCH_DIR    = os.path.join(BASE_DIR, "data/matching")
ALIASES_PATH = os.path.join(BASE_DIR, "config/team_aliases.yml")

TARGET_DIVISIONS = ["E2", "E3", "SP2", "I2", "T1"]
START_DATE       = "2019-08-01"

DIVISION_COUNTRY = {
    "E2":  "GB",
    "E3":  "GB",
    "SP2": "ES",
    "I2":  "IT",
    "T1":  "TR",
}

# Default expected kickoff hour (UTC) when FD has no Time column
DEFAULT_KICKOFF_UTC = {
    "E2":  15,
    "E3":  15,
    "SP2": 19,
    "I2":  19,
    "T1":  17,
}

# ── Normaliser (mirrors fixture_matcher.py) ───────────────────────────────────
_SUFFIX_RE = re.compile(r'\b(fc|afc|cf|cd|sk|fk|as|ac|calcio|club)\b')
_UTD_RE    = re.compile(r'\butd\b')
_SPACE_RE  = re.compile(r'\s+')

def normalize(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.replace("&", "and")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = _SUFFIX_RE.sub(" ", s)
    s = _UTD_RE.sub("united", s)
    return _SPACE_RE.sub(" ", s).strip()


# ── Alias loading ─────────────────────────────────────────────────────────────
def load_aliases(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        import yaml
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except ImportError:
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
    result = {}
    current_key = None
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line_stripped = line.rstrip()
            if not line_stripped or line_stripped.startswith("#"):
                continue
            if not line_stripped.startswith(" ") and not line_stripped.startswith("\t"):
                current_key = line_stripped.rstrip(":").strip()
                result[current_key] = []
            elif current_key and line_stripped.strip().startswith("- "):
                val = line_stripped.strip()[2:].strip()
                result[current_key].append(val)
    return result


# ── Fixture loading ───────────────────────────────────────────────────────────
def load_fixtures(cache_dir: str, divisions: list, start_date: str) -> pd.DataFrame:
    frames = []
    for div in divisions:
        files = sorted(glob.glob(os.path.join(cache_dir, f"*_{div}.csv")))
        for fpath in files:
            season = os.path.basename(fpath).split("_")[0]
            try:
                df = pd.read_csv(fpath, encoding="latin1", on_bad_lines="skip")
            except Exception:
                continue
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


# ── Date index ────────────────────────────────────────────────────────────────
def build_date_index(bsp_df: pd.DataFrame) -> dict:
    idx = defaultdict(list)
    for row in bsp_df.to_dict("records"):
        ts = pd.to_datetime(row["market_start_time"], utc=True)
        idx[ts.date()].append(row)
    return idx


def get_candidates_window(date_idx: dict, fixture_date, division: str,
                          window_days: int = 1) -> list:
    """Return candidates within ±window_days, filtered by country."""
    expected_country = DIVISION_COUNTRY.get(division, "")
    candidates = []
    for delta in range(-window_days, window_days + 1):
        d = fixture_date + timedelta(days=delta)
        for row in date_idx.get(d, []):
            cc = row.get("country_code", "")
            if cc and expected_country and cc != expected_country:
                continue
            candidates.append(row)
    return candidates


# ── Scoring helpers ───────────────────────────────────────────────────────────
def apply_alias(name_norm: str, aliases: dict) -> str:
    return aliases.get(name_norm, name_norm)


def score_pair(fd_home: str, fd_away: str, fd_date,
               cand: dict, aliases: dict, max_date_delta: int = 7) -> dict | None:
    """Score a candidate. max_date_delta controls what date offsets are allowed."""
    cand_date = pd.to_datetime(cand["market_start_time"], utc=True).date()
    delta = abs((cand_date - fd_date).days)
    if delta > max_date_delta:
        return None
    if delta == 0:
        date_score = 100
    elif delta == 1:
        date_score = 50
    elif delta <= 3:
        date_score = 25
    else:
        date_score = 10

    fd_h_norm  = normalize(fd_home)
    fd_a_norm  = normalize(fd_away)
    fd_h_alias = apply_alias(fd_h_norm, aliases)
    fd_a_alias = apply_alias(fd_a_norm, aliases)

    bf_h_norm  = normalize(cand.get("home_name", ""))
    bf_a_norm  = normalize(cand.get("away_name", ""))
    bf_h_alias = apply_alias(bf_h_norm, aliases)
    bf_a_alias = apply_alias(bf_a_norm, aliases)

    event_norm = normalize(cand.get("event_name", ""))

    def dir_score(fh, fa, bh, ba, fha, faa, bha, baa):
        h = max(_fuzzy_ratio(fh, bh), _fuzzy_ratio(fha, bha),
                _fuzzy_ratio(fh, bha), _fuzzy_ratio(fha, bh))
        a = max(_fuzzy_ratio(fa, ba), _fuzzy_ratio(faa, baa),
                _fuzzy_ratio(fa, baa), _fuzzy_ratio(faa, ba))
        en_h = _fuzzy_ratio(fha, event_norm)
        en_a = _fuzzy_ratio(faa, event_norm)
        en = (en_h + en_a) / 2
        c = h * 0.35 + a * 0.35 + en * 0.20 + date_score * 0.10
        return h, a, en, c

    h1, a1, en1, c1 = dir_score(fd_h_norm, fd_a_norm,
                                  bf_h_norm, bf_a_norm,
                                  fd_h_alias, fd_a_alias,
                                  bf_h_alias, bf_a_alias)
    h2, a2, en2, c2 = dir_score(fd_h_norm, fd_a_norm,
                                  bf_a_norm, bf_h_norm,
                                  fd_h_alias, fd_a_alias,
                                  bf_a_alias, bf_h_alias)

    if c1 >= c2:
        direction = "HOME_AWAY"
        combined, home_score, away_score = c1, h1, a1
    else:
        direction = "AWAY_HOME"
        combined, home_score, away_score = c2, h2, a2

    return {
        "combined_score": round(combined, 2),
        "home_score":     round(home_score, 2),
        "away_score":     round(away_score, 2),
        "direction":      direction,
        "date_delta":     (cand_date - fd_date).days,
        "cand_date":      cand_date,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 2a — Failure classification
# ══════════════════════════════════════════════════════════════════════════════
def classify_failures(unmatched_df: pd.DataFrame,
                      bsp_df: pd.DataFrame,
                      date_idx: dict,
                      aliases: dict) -> pd.DataFrame:
    """Classify every unmatched fixture with a failure reason."""
    print(f"  Classifying {len(unmatched_df)} unmatched fixtures...")

    # Pre-build (year, month, country) market counts
    bsp_df = bsp_df.copy()
    bsp_df["_dt"] = pd.to_datetime(bsp_df["market_start_time"], utc=True)
    bsp_df["_year"]  = bsp_df["_dt"].dt.year
    bsp_df["_month"] = bsp_df["_dt"].dt.month
    country_month_idx = defaultdict(set)  # (year, month, country) → set of dates
    for _, r in bsp_df.iterrows():
        country_month_idx[(r["_year"], r["_month"], r["country_code"])].add(
            r["_dt"].date()
        )

    rows = []
    for i, (_, fix) in enumerate(unmatched_df.iterrows()):
        if i % 200 == 0:
            print(f"    {i}/{len(unmatched_df)}")

        division = fix["division"]
        fd_date  = pd.to_datetime(fix["date"]).date() if not isinstance(fix["date"], date) else fix["date"]
        home     = str(fix["home_team"])
        away     = str(fix["away_team"])
        expected_country = DIVISION_COUNTRY.get(division, "")

        year  = fd_date.year
        month = fd_date.month

        # How many Betfair markets exist for this country+month?
        bf_dates_this_month = country_month_idx.get((year, month, expected_country), set())
        bf_count_month = len(bf_dates_this_month)

        # Candidates at various windows
        cands_0  = get_candidates_window(date_idx, fd_date, division, 0)
        cands_1  = get_candidates_window(date_idx, fd_date, division, 1)
        cands_3  = get_candidates_window(date_idx, fd_date, division, 3)
        cands_7  = get_candidates_window(date_idx, fd_date, division, 7)

        # Score all ±7 candidates
        scored_7 = []
        for c in cands_7:
            sc = score_pair(home, away, fd_date, c, aliases, max_date_delta=7)
            if sc is not None:
                sc["cand"] = c
                scored_7.append(sc)
        scored_7.sort(key=lambda x: x["combined_score"], reverse=True)

        best  = scored_7[0] if scored_7 else None
        best2 = scored_7[1] if len(scored_7) > 1 else None

        best_score  = best["combined_score"]  if best  else 0
        best2_score = best2["combined_score"] if best2 else None
        gap         = (best_score - best2_score) if best2_score is not None else None

        # Failure reason logic
        reason = "UNKNOWN"
        notes  = ""

        if bf_count_month == 0:
            reason = "NO_BETFAIR_DATA_FOR_MONTH_COUNTRY"
            notes  = f"0 BF markets for {expected_country} in {year}-{month:02d}"

        elif fd_date not in bf_dates_this_month:
            # BF has markets for the month/country but not this exact date
            if best and best_score >= 80 and abs(best["date_delta"]) <= 3:
                reason = "POSSIBLE_DATE_SHIFT"
                notes  = f"Best score {best_score} on date offset {best['date_delta']:+d}d"
            else:
                reason = "NO_BETFAIR_MARKET_SAME_DAY"
                notes  = f"BF has {bf_count_month} markets for {expected_country}/{year}-{month:02d} but none on {fd_date}"

        else:
            # BF has markets on this exact date
            # Check for same-day candidates
            scored_0 = [sc for sc in scored_7 if sc["date_delta"] == 0]
            scored_0.sort(key=lambda x: x["combined_score"], reverse=True)

            if best and best_score >= 80 and best["date_delta"] == 0:
                # There is a good same-day candidate — check time offset
                cand_time = pd.to_datetime(best["cand"]["market_start_time"], utc=True)
                default_h = DEFAULT_KICKOFF_UTC.get(division, 15)
                time_diff = abs(cand_time.hour - default_h)
                if time_diff > 23:
                    reason = "POSSIBLE_TIMEZONE_SHIFT"
                    notes  = f"Score {best_score}, time diff {time_diff}h"
                else:
                    # Good score but below AUTO_ACCEPT (95) or gap too small
                    if best2_score is not None and gap is not None and gap < 5 and best_score >= 80:
                        reason = "MULTIPLE_AMBIGUOUS_CANDIDATES"
                        notes  = f"Best {best_score}, 2nd {best2_score:.1f}, gap {gap:.1f}"
                    else:
                        reason = "UNKNOWN"
                        notes  = f"Best score {best_score} on ±0d but not accepted"

            elif best and best_score >= 60:
                # Moderate score — check direction reversal
                # Re-score with swapped direction explicitly
                fd_h_norm = normalize(home)
                fd_a_norm = normalize(away)
                fd_h_alias = apply_alias(fd_h_norm, aliases)
                fd_a_alias = apply_alias(fd_a_norm, aliases)

                same_day_cands = [sc for sc in scored_7 if sc["date_delta"] == 0]
                reversed_scores = []
                for sc in same_day_cands:
                    c = sc["cand"]
                    bf_h = normalize(c.get("home_name", ""))
                    bf_a = normalize(c.get("away_name", ""))
                    bf_h_al = apply_alias(bf_h, aliases)
                    bf_a_al = apply_alias(bf_a, aliases)
                    # forward score
                    h_fwd = max(_fuzzy_ratio(fd_h_norm, bf_h), _fuzzy_ratio(fd_h_alias, bf_h_al))
                    a_fwd = max(_fuzzy_ratio(fd_a_norm, bf_a), _fuzzy_ratio(fd_a_alias, bf_a_al))
                    # reversed score
                    h_rev = max(_fuzzy_ratio(fd_h_norm, bf_a), _fuzzy_ratio(fd_h_alias, bf_a_al))
                    a_rev = max(_fuzzy_ratio(fd_a_norm, bf_h), _fuzzy_ratio(fd_a_alias, bf_h_al))
                    reversed_scores.append({
                        "fwd": (h_fwd + a_fwd) / 2,
                        "rev": (h_rev + a_rev) / 2,
                    })

                if reversed_scores:
                    max_rev = max(rs["rev"] for rs in reversed_scores)
                    max_fwd_paired = max((rs["fwd"] for rs in reversed_scores), default=0)
                    if max_rev >= 80 and max_fwd_paired < 60:
                        reason = "HOME_AWAY_REVERSED"
                        notes  = f"Reversed score {max_rev:.1f}, forward {max_fwd_paired:.1f}"
                    else:
                        reason = "TEAM_NAME_ALIAS_NEEDED"
                        notes  = f"Best score {best_score} within ±3d but low — likely naming mismatch"
                else:
                    reason = "TEAM_NAME_ALIAS_NEEDED"
                    notes  = f"Best score {best_score} — likely naming mismatch"

            elif best and best_score >= 80 and abs(best["date_delta"]) <= 3:
                reason = "POSSIBLE_DATE_SHIFT"
                notes  = f"Best score {best_score} at date offset {best['date_delta']:+d}d"

            elif not cands_7:
                reason = "POSTPONED_OR_RESCHEDULED"
                notes  = "No BF candidates within ±7 days for this country"

            else:
                if not best or best_score < 40:
                    reason = "POSTPONED_OR_RESCHEDULED"
                    notes  = f"No plausible BF candidate in ±7d (best {best_score:.1f})"
                else:
                    reason = "TEAM_NAME_ALIAS_NEEDED"
                    notes  = f"Best score {best_score:.1f} — likely naming mismatch"

        rows.append({
            "fixture_id":                  fix.get("fixture_id", ""),
            "division":                    division,
            "season":                      fix.get("season", ""),
            "date":                        fd_date,
            "home_team":                   home,
            "away_team":                   away,
            "country_expected":            expected_country,
            "failure_reason":              reason,
            "best_candidate_market_id":    best["cand"]["market_id"]          if best else "",
            "best_candidate_event_name":   best["cand"].get("event_name", "") if best else "",
            "best_candidate_start_time":   best["cand"].get("market_start_time", "") if best else "",
            "best_candidate_score":        best_score,
            "second_best_candidate_score": best2_score if best2_score else "",
            "score_gap":                   round(gap, 2) if gap is not None else "",
            "notes":                       notes,
        })

    return pd.DataFrame(rows)


# ══════════════════════════════════════════════════════════════════════════════
# 2b — Betfair availability by month/country
# ══════════════════════════════════════════════════════════════════════════════
def betfair_availability_by_month(bsp_df: pd.DataFrame,
                                   fixtures: pd.DataFrame) -> pd.DataFrame:
    """Build month-by-month grid of Betfair markets vs FD fixtures expected."""
    bsp = bsp_df.copy()
    bsp["_dt"]    = pd.to_datetime(bsp["market_start_time"], utc=True)
    bsp["year"]   = bsp["_dt"].dt.year
    bsp["month"]  = bsp["_dt"].dt.month
    bsp["ym"]     = bsp["year"].astype(str) + "-" + bsp["month"].astype(str).str.zfill(2)

    bf_counts = (
        bsp.groupby(["ym", "country_code"])
        .size()
        .reset_index(name="bf_markets")
    )

    # FD fixtures by division/month
    fd = fixtures.copy()
    fd["year"]  = fd["Date"].dt.year
    fd["month"] = fd["Date"].dt.month
    fd["ym"]    = fd["year"].astype(str) + "-" + fd["month"].astype(str).str.zfill(2)
    fd["country_code"] = fd["Division"].map(DIVISION_COUNTRY)

    fd_counts = (
        fd.groupby(["ym", "Division", "country_code"])
        .size()
        .reset_index(name="fd_fixtures")
    )

    # Merge: we want one row per (ym, country_code, division)
    merged = fd_counts.merge(bf_counts, on=["ym", "country_code"], how="left")
    merged["bf_markets"] = merged["bf_markets"].fillna(0).astype(int)
    merged["flag"] = (
        (merged["fd_fixtures"] > 5) & (merged["bf_markets"] < 10)
    )
    merged = merged.sort_values(["Division", "ym"]).reset_index(drop=True)
    return merged


# ══════════════════════════════════════════════════════════════════════════════
# 2c — Time difference audit
# ══════════════════════════════════════════════════════════════════════════════
def time_difference_audit(matches_df: pd.DataFrame,
                           fixtures: pd.DataFrame,
                           bsp_df: pd.DataFrame) -> pd.DataFrame:
    """Calculate hour differences between FD expected kickoff and BF start time."""
    bsp_times = bsp_df.set_index("market_id")["market_start_time"].to_dict()

    # Try to pick up Time from fixtures
    has_time = "Time" in fixtures.columns

    rows = []
    for _, m in matches_df.iterrows():
        mid      = m.get("betfair_market_id", "")
        division = m.get("division", "")
        season   = m.get("season", "")
        fd_date  = pd.to_datetime(m["date"]).date() if m["date"] else None

        bf_start = bsp_times.get(str(mid), bsp_times.get(mid, None))
        if not bf_start or fd_date is None:
            continue
        bf_dt = pd.to_datetime(bf_start, utc=True)

        # FD kickoff hour
        if has_time:
            # Find the fixture row to get Time
            fix_rows = fixtures[
                (fixtures["Division"] == division) &
                (fixtures["Date"].dt.date == fd_date) &
                (fixtures["HomeTeam"] == m.get("home_team", "")) &
                (fixtures["AwayTeam"] == m.get("away_team", ""))
            ]
            if not fix_rows.empty and pd.notna(fix_rows.iloc[0].get("Time", "")):
                time_str = str(fix_rows.iloc[0]["Time"]).strip()
                try:
                    h, mn = map(int, time_str.split(":"))
                    fd_hour = h + mn / 60.0
                except Exception:
                    fd_hour = DEFAULT_KICKOFF_UTC.get(division, 15)
            else:
                fd_hour = DEFAULT_KICKOFF_UTC.get(division, 15)
        else:
            fd_hour = DEFAULT_KICKOFF_UTC.get(division, 15)

        bf_hour = bf_dt.hour + bf_dt.minute / 60.0
        diff    = bf_hour - fd_hour

        rows.append({
            "division":          division,
            "season":            season,
            "market_id":         mid,
            "fd_date":           fd_date,
            "fd_expected_hour":  round(fd_hour, 2),
            "bf_start_hour_utc": round(bf_hour, 2),
            "time_diff_hours":   round(diff, 2),
        })

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    # Summary stats by division
    summary_rows = []
    for div in TARGET_DIVISIONS:
        sub = df[df["division"] == div]["time_diff_hours"]
        if sub.empty:
            continue
        summary_rows.append({
            "division":       div,
            "count":          len(sub),
            "median_diff_h":  round(sub.median(), 2),
            "p5_diff_h":      round(sub.quantile(0.05), 2),
            "p95_diff_h":     round(sub.quantile(0.95), 2),
            "count_gt3h":     int((sub.abs() > 3).sum()),
            "count_gt12h":    int((sub.abs() > 12).sum()),
            "count_gt24h":    int((sub.abs() > 24).sum()),
        })
    return pd.DataFrame(summary_rows)


# ══════════════════════════════════════════════════════════════════════════════
# 2d — Wide-window date search
# ══════════════════════════════════════════════════════════════════════════════
def wide_window_search(unmatched_df: pd.DataFrame,
                       date_idx: dict,
                       aliases: dict) -> pd.DataFrame:
    """For each unmatched fixture, search at ±1, ±3, ±7 days."""
    print(f"  Wide-window search for {len(unmatched_df)} unmatched fixtures...")
    rows = []
    for i, (_, fix) in enumerate(unmatched_df.iterrows()):
        if i % 200 == 0:
            print(f"    {i}/{len(unmatched_df)}")

        division = fix["division"]
        fd_date  = pd.to_datetime(fix["date"]).date() if not isinstance(fix["date"], date) else fix["date"]
        home     = str(fix["home_team"])
        away     = str(fix["away_team"])
        fix_id   = fix.get("fixture_id", "")

        for window in [1, 3, 7]:
            cands = get_candidates_window(date_idx, fd_date, division, window)
            scored = []
            for c in cands:
                sc = score_pair(home, away, fd_date, c, aliases, max_date_delta=window)
                if sc:
                    sc["cand"] = c
                    scored.append(sc)
            scored.sort(key=lambda x: x["combined_score"], reverse=True)

            best  = scored[0] if scored else None
            best2 = scored[1] if len(scored) > 1 else None

            rows.append({
                "fixture_id":        fix_id,
                "division":          division,
                "date":              fd_date,
                "home_team":         home,
                "away_team":         away,
                "window_days":       window,
                "best_market_id":    best["cand"]["market_id"]             if best else "",
                "best_event_name":   best["cand"].get("event_name", "")    if best else "",
                "best_start_time":   best["cand"].get("market_start_time", "") if best else "",
                "best_score":        best["combined_score"]                if best else 0,
                "second_best_score": best2["combined_score"]               if best2 else "",
                "gap":               round(best["combined_score"] - best2["combined_score"], 2)
                                     if best and best2 else "",
            })
    return pd.DataFrame(rows)


# ══════════════════════════════════════════════════════════════════════════════
# 2e — Alias suggestions
# ══════════════════════════════════════════════════════════════════════════════
def generate_alias_suggestions(unmatched_df: pd.DataFrame,
                                date_idx: dict,
                                bsp_df: pd.DataFrame,
                                aliases: dict) -> pd.DataFrame:
    """Extract team name mismatches for unmatched fixtures with a ±3d candidate >= 60."""
    print(f"  Generating alias suggestions for {len(unmatched_df)} unmatched fixtures...")

    suggestion_counts = defaultdict(lambda: {
        "count": 0,
        "division": "",
        "total_score": 0,
        "example_fixture": "",
        "example_betfair_event_name": "",
    })

    for _, fix in unmatched_df.iterrows():
        division = fix["division"]
        fd_date  = pd.to_datetime(fix["date"]).date() if not isinstance(fix["date"], date) else fix["date"]
        home     = str(fix["home_team"])
        away     = str(fix["away_team"])

        cands = get_candidates_window(date_idx, fd_date, division, 3)
        scored = []
        for c in cands:
            sc = score_pair(home, away, fd_date, c, aliases, max_date_delta=3)
            if sc and sc["combined_score"] >= 60:
                sc["cand"] = c
                scored.append(sc)
        scored.sort(key=lambda x: x["combined_score"], reverse=True)

        if not scored:
            continue

        best = scored[0]
        c    = best["cand"]

        fd_h_norm  = normalize(home)
        fd_a_norm  = normalize(away)
        fd_h_alias = apply_alias(fd_h_norm, aliases)
        fd_a_alias = apply_alias(fd_a_norm, aliases)

        bf_h_norm  = normalize(c.get("home_name", ""))
        bf_a_norm  = normalize(c.get("away_name", ""))
        bf_h_alias = apply_alias(bf_h_norm, aliases)
        bf_a_alias = apply_alias(bf_a_norm, aliases)

        # Which team is the problem?
        h_score = max(_fuzzy_ratio(fd_h_norm, bf_h_norm),
                      _fuzzy_ratio(fd_h_alias, bf_h_alias))
        a_score = max(_fuzzy_ratio(fd_a_norm, bf_a_norm),
                      _fuzzy_ratio(fd_a_alias, bf_a_alias))

        # reversed
        h_rev = max(_fuzzy_ratio(fd_h_norm, bf_a_norm),
                    _fuzzy_ratio(fd_h_alias, bf_a_alias))
        a_rev = max(_fuzzy_ratio(fd_a_norm, bf_h_norm),
                    _fuzzy_ratio(fd_a_alias, bf_h_alias))

        direction = best["direction"]
        if direction == "AWAY_HOME":
            bf_home_name = c.get("away_name", "")
            bf_away_name = c.get("home_name", "")
        else:
            bf_home_name = c.get("home_name", "")
            bf_away_name = c.get("away_name", "")

        example_fix = f"{home} v {away} ({fd_date})"
        example_bf  = c.get("event_name", "")

        # Only suggest for the weaker side
        for fd_name, bf_name, side_score in [
            (home, bf_home_name, h_score),
            (away, bf_away_name, a_score),
        ]:
            if side_score < 85 and bf_name:  # suggest if not already close
                key = (fd_name.strip(), bf_name.strip())
                suggestion_counts[key]["count"]    += 1
                suggestion_counts[key]["division"] = division
                suggestion_counts[key]["total_score"] += best["combined_score"]
                suggestion_counts[key]["example_fixture"] = example_fix
                suggestion_counts[key]["example_betfair_event_name"] = example_bf

    rows = []
    for (fd_team, bf_team), info in suggestion_counts.items():
        cnt = info["count"]
        avg_score = info["total_score"] / cnt if cnt > 0 else 0

        # Recommended action
        if cnt >= 3:
            action = "ADD_ALIAS"
        elif cnt == 2:
            action = "REVIEW"
        else:
            action = "REVIEW_SINGLE"

        rows.append({
            "division":                   info["division"],
            "football_data_team":         fd_team,
            "betfair_runner_or_event_team": bf_team,
            "score":                      round(avg_score, 1),
            "count_of_occurrences":       cnt,
            "example_fixture":            info["example_fixture"],
            "example_betfair_event_name": info["example_betfair_event_name"],
            "recommended_action":         action,
        })

    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.sort_values("count_of_occurrences", ascending=False).reset_index(drop=True)


# ══════════════════════════════════════════════════════════════════════════════
# Main
# ══════════════════════════════════════════════════════════════════════════════
def main():
    os.makedirs(MATCH_DIR, exist_ok=True)

    print(f"Fuzzy engine: {FUZZY_ENGINE}")

    # ── Load data ─────────────────────────────────────────────────────────────
    print("Loading Betfair BSP data...")
    bsp_df = pd.read_csv(BSP_CSV)
    print(f"  Loaded {len(bsp_df):,} Betfair markets")

    print("Loading Football-Data fixtures...")
    fixtures = load_fixtures(CACHE_DIR, TARGET_DIVISIONS, START_DATE)
    print(f"  Loaded {len(fixtures):,} FD fixtures from {START_DATE}")

    print("Loading unmatched fixtures...")
    unmatched_path = os.path.join(MATCH_DIR, "unmatched_football_fixtures.csv")
    unmatched_df   = pd.read_csv(unmatched_path)
    print(f"  Loaded {len(unmatched_df):,} unmatched fixtures")

    print("Loading matches...")
    matches_path = os.path.join(MATCH_DIR, "football_to_betfair_matches.csv")
    matches_df   = pd.read_csv(matches_path)
    print(f"  Loaded {len(matches_df):,} matched fixtures")

    print("Loading aliases...")
    aliases = load_aliases(ALIASES_PATH)
    print(f"  Loaded {len(aliases)} alias mappings")

    # Build date index
    print("Building Betfair date index...")
    date_idx = build_date_index(bsp_df)
    print(f"  Date index covers {len(date_idx)} unique dates")

    # ── 2a: Failure classification ────────────────────────────────────────────
    print("\n[2a] Classifying unmatched fixture failures...")
    failure_df = classify_failures(unmatched_df, bsp_df, date_idx, aliases)
    out_path = os.path.join(MATCH_DIR, "unmatched_failure_audit.csv")
    failure_df.to_csv(out_path, index=False)
    print(f"  Saved {len(failure_df)} rows → {out_path}")
    print("  Failure reason distribution:")
    for reason, cnt in failure_df["failure_reason"].value_counts().items():
        print(f"    {reason}: {cnt}")

    # ── 2b: Betfair availability by month/country ─────────────────────────────
    print("\n[2b] Betfair availability by month/country...")
    avail_df = betfair_availability_by_month(bsp_df, fixtures)
    out_path = os.path.join(MATCH_DIR, "betfair_availability_by_month_country.csv")
    avail_df.to_csv(out_path, index=False)
    print(f"  Saved {len(avail_df)} rows → {out_path}")
    flagged = avail_df[avail_df["flag"] == True]
    if not flagged.empty:
        print(f"  FLAGGED months (>5 FD fixtures, <10 BF markets):")
        for _, r in flagged.iterrows():
            print(f"    {r['Division']} {r['ym']}: {r['fd_fixtures']} FD fixtures, {r['bf_markets']} BF markets")
    else:
        print("  No flagged months.")

    # ── 2c: Time difference audit ─────────────────────────────────────────────
    print("\n[2c] Time difference audit...")
    time_df = time_difference_audit(matches_df, fixtures, bsp_df)
    out_path = os.path.join(MATCH_DIR, "time_difference_audit.csv")
    time_df.to_csv(out_path, index=False)
    print(f"  Saved {len(time_df)} rows → {out_path}")
    if not time_df.empty:
        print("  Time difference summary:")
        print(time_df.to_string(index=False))

    # ── 2d: Wide-window search ────────────────────────────────────────────────
    print("\n[2d] Wide-window date search...")
    window_df = wide_window_search(unmatched_df, date_idx, aliases)
    out_path  = os.path.join(MATCH_DIR, "unmatched_date_window_candidates.csv")
    window_df.to_csv(out_path, index=False)
    print(f"  Saved {len(window_df)} rows → {out_path}")

    # ── 2e: Alias suggestions ─────────────────────────────────────────────────
    print("\n[2e] Generating alias suggestions...")
    alias_df = generate_alias_suggestions(unmatched_df, date_idx, bsp_df, aliases)
    out_path = os.path.join(MATCH_DIR, "team_alias_suggestions_ranked.csv")
    alias_df.to_csv(out_path, index=False)
    print(f"  Saved {len(alias_df)} suggestions → {out_path}")

    if not alias_df.empty:
        print("  Top 20 alias suggestions:")
        print(alias_df.head(20)[
            ["division", "football_data_team", "betfair_runner_or_event_team",
             "count_of_occurrences", "score", "recommended_action"]
        ].to_string(index=False))

    print("\nAudit complete.")


if __name__ == "__main__":
    main()
