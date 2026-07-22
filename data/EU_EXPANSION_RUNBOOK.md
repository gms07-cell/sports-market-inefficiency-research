# EU Football Expansion — Runbook

Validate N1/P1/D1/F1/B1 (Eredivisie, Primeira Liga, Bundesliga, Ligue 1, Jupiler Pro)
the moment the Betfair data lands. Pinnacle side (football-data cache) already present.

## Prereqs (done)
- `fixture_matcher.py` — divisions + country codes added (N1→NL, P1→PT, D1→DE, F1→FR, B1→BE)
- `betfair_bsp_parser.py` + `basic_time_parse.py` — auto-scan any `Football*` folder at project root
- `eu_league_validate.py` — per-side × checkpoint scan, threshold sweep, walk-forward (ready)

## Steps when Betfair data is downloaded (folder named `Football*`)

```bash
cd sports-market-inefficiency-research   # or wherever you cloned this repo

# 1. Re-parse Betfair market metadata (adds NL/PT/DE/FR/BE markets to betfair_bsp.csv)
python3 data/betfair_bsp_parser.py --reparse

# 2. Match FD fixtures -> Betfair markets (generates team_alias_suggestions_ranked.csv)
python3 data/matching/fixture_matcher.py

# 3. Add aliases: read data/matching/team_alias_suggestions_ranked.csv, add high-count
#    mismatches to config/team_aliases.yml (e.g. Paris SG->PSG, Sp Lisbon->Sporting,
#    M'gladbach->Monchengladbach, Ein Frankfurt->Eintracht Frankfurt, For Sittard->
#    Fortuna Sittard). Re-run step 2. (Same data-driven workflow that lifted SP1 72%->95%.)

# 4. Parse timestamped LTPs for the newly matched markets
python3 data/basic_time_parse.py

# 5. Validate: coverage, edge-by-side, threshold sweep, WALK-FORWARD (the decider)
python3 data/eu_league_validate.py
```

## Decision rule (same as tennis / top-flight tests)
- Walk-forward: pick side on 2019-2022, test blind 2023-2025.
- Keep a league only if OOS yield stays clearly positive on the SAME side selected
  in-sample, with stable per-year behaviour. Discard the rest (they were in-sample noise).
- Expect the efficiency pattern: any that hold likely lay Away/Draw in the less-analysed
  fixtures; the proxy's headline % will shrink on real exchange prices.

## Notes
- Netherlands 2019-20 season was voided (COVID) — fewer Eredivisie matches that year.
- Aliases are done AFTER the first match run (data-driven), not guessed up front.
