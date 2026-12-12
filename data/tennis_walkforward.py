"""Select a band on earlier seasons, then evaluate only that band on the next season."""
from pathlib import Path

import numpy as np
import pandas as pd

if __package__:
    from .tennis_wf_stats import bets, flat
else:
    from tennis_wf_stats import bets, flat

TRAIN_YEARS = (2022, 2023)
TEST_YEAR = 2024
CANDIDATE_BANDS = [(1.5, 2.0), (2.0, 3.0), (3.0, 5.0), (2.0, 5.0), (2.0, 4.0), (2.5, 4.5)]


def select_band(train):
    best, best_score = None, -np.inf
    for band in CANDIDATE_BANDS:
        sample = bets(train, *band)
        if len(sample) < 15:
            continue
        score = flat(sample)["shb"]
        if score > best_score:
            best, best_score = band, score
    return best


def walk_forward(matches, years=TRAIN_YEARS, test_year=TEST_YEAR):
    if not years or max(years) >= test_year:
        raise ValueError("All training years must precede the evaluation year")
    year = pd.to_datetime(matches["date"]).dt.year
    band = select_band(matches[year.isin(years)])
    if band is None:
        return None, None
    evaluation = bets(matches[year == test_year], *band)
    return band, flat(evaluation) if len(evaluation) >= 15 else None


if __name__ == "__main__":
    path = Path(__file__).parent / "tennis" / "tennis_matched.csv"
    if not path.exists():
        raise SystemExit("Missing tennis_matched.csv. See data/README.md for the input files.")
    band, result = walk_forward(pd.read_csv(path, low_memory=False))
    print(f"Training years {TRAIN_YEARS}, selected band {band}")
    if result is None:
        print("Fewer than 15 qualifying observations in training or evaluation.")
    else:
        print(f"{TEST_YEAR} | n={result['n']} | yield {result['y']:+.1%} | "
              f"per-bet Sharpe {result['shb']:.3f} | assumed fills at last trade")
