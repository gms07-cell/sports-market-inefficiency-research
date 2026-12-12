# When two sports markets disagree

I wanted to see whether I could spot a pricing mistake using data I could get hold of as a student. I started with football, comparing Pinnacle's odds with prices on the Betfair Exchange, then tried the same idea on tennis.

My first mistake was treating the first trade in a market as its opening price for the comparison. When I went back through the timestamps, I found cases where the Betfair trade was two to four days older than the Pinnacle quote. A lot can change in that time. I could have been measuring the arrival of new information.

I rebuilt the comparison around fixed times before a match. That still leaves a question I can't answer from the basic historical feed alone. If the last trade happened at those odds, how much could I actually have traded at that price?

## Run a small example

The demo follows five fictional football fixtures. It checks the price three times and records how much exposure each pass would add. You can run it without an exchange account or any historical data.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
python live/run_paper.py --demo --cap 200
```

The demo uses mock prices and appends rows to `results/paper_log.csv`. [The paper trading notes](live/README.md) explain the columns and assumptions.

## What I found

One idea I dropped was that the market for total goals might lag behind the match odds. In [613 matched fixtures](results/2026-07-19_correlated_lag_full.txt), the correlation between a move in the match odds and the next move in the goals market was just 0.0012. I couldn't see a useful lead at those intervals. A faster response could easily have happened between observations.

The tennis results made me look more closely at how I chose which bets to include. [Selecting on 2022 and 2023](results/2026-07-09_tennis_walkforward.txt) picked underdogs priced from 1.5 up to 2.0. A [separate analysis](results/2026-07-09_tennis_wf_stats.txt) fixed the range at 2.0 to 3.0. That second range accounts for 2,293 of the 3,049 bets in my [old combined report](results/2026-07-10_portfolio_refreshed.txt). The report mixes years I used to develop the idea with years I used to assess it.

I keep those files as a record of the original runs. The code now separates the two questions. [Which range would the earlier data have selected?](data/tennis_walkforward.py) And [how did a particular range behave across years?](data/tennis_wf_stats.py)

## How I read the results

* **Prices.** The historical comparison uses the last trade seen by each checkpoint. The exchange data doesn't establish the available size at that price, and I don't have an exact publication time for every Pinnacle quote.
* **Returns.** The old report's 9.8% yield and 1.68 Sharpe came from flat stakes. The Sharpe scales individual bet returns by betting frequency. Bets on the same day can be related, so I'd want to see daily portfolio returns too.
* **Capital.** The original compounded curve credited results one match at a time. The [revised calculation](data/portfolio_bank.py) holds back the maximum loss on each open position until settlement. Where settlement times are missing, the delay has to be supplied as an assumption.

These are historical simulations and paper trades. I haven't put real money behind the results. My next check would be to record both quotes at the same instant, then measure how much of the apparent difference survives the spread and available size.

The [research notes](data/README.md) cover the input files, matching and analysis scripts. The raw exchange history and derived CSVs are outside this repository.
