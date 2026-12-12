# Research notes

I keep the scripts for individual experiments here so I can trace a result back to its inputs. For a quick introduction, start with the [offline demo](../README.md#run-a-small-example). The historical scripts need extra data.

## Building the inputs

I used football results and bookmaker odds from [Football-Data](https://www.football-data.co.uk/), tennis results from [Tennis-Data](https://www.tennis-data.co.uk/) and market streams from [Betfair Historical Data](https://historicdata.betfair.com/). Raw exchange files and the large intermediate CSVs are excluded from Git.

For football, [ingestion.py](ingestion.py) handles the season files in `data/cache/`. [The fixture matcher](matching/fixture_matcher.py) joins the fixtures to the parsed Betfair markets. I check ambiguous names and unmatched fixtures before using the output. [basic_time_parse.py](basic_time_parse.py) then reads the original streams to get last-traded prices before kick-off.

For tennis, [tennis_parse.py](tennis_parse.py) builds a timeline for each singles market. Check the source directories at the top of the script against your local folders. [tennis_match_and_backtest.py](tennis_match_and_backtest.py) matches both players by name and date, allowing a day's difference. Name matching can be ambiguous. The included workbooks have gaps, including ATP 2025. A failed download had saved an HTML error page under that filename.

Rebuild the tennis matches if you have an older CSV without the scheduled start time. The portfolio uses that field to work out when capital is tied up.

## Which script answers which question?

| Question | Script |
| --- | --- |
| Which odds range does the earlier tennis sample choose? | [tennis_walkforward.py](tennis_walkforward.py) |
| How does a fixed range of 2.0 to 3.0 behave? | [tennis_wf_stats.py](tennis_wf_stats.py) |
| What changes if I allow a worse football entry price? | [honest_backtest.py](honest_backtest.py) |
| How sensitive is the portfolio to settlement timing? | [portfolio_full_stats.py](portfolio_full_stats.py) |
| Did the goals market move after match odds changed? | [correlated_market_lag_test.py](correlated_market_lag_test.py) |

## Running the historical comparison

From the repository root, the combined report reads `data/matching/football_to_betfair_matches.csv`, `data/basic_ltp_timeline.csv`, the football season cache and `data/tennis/tennis_matched.csv`.

```sh
python data/tennis_walkforward.py
python data/tennis_wf_stats.py
python data/portfolio_full_stats.py
python data/portfolio_full_stats.py --settlement-hours 4
```

The first portfolio command reports flat stakes. The second adds a scenario in which every position settles four hours after the scheduled start. I use that as a sensitivity check. The actual delay varies by match. Simultaneous positions share the available balance, and drawdown starts from the initial bank.

The [dated outputs](../results/) predate the latest changes to parsing, selection and accounting. I haven't rerun them on the full exchange history. The [early strategy write-up](../PINNACLE_STRATEGY_WRITEUP.md) used bookmaker averages as a stand-in for exchange prices.
