# Following a price through a match day

The first version of the backtest gave me one price per match. I wanted to know what would happen if I checked again a few hours later. By then the reference price might have moved, or there might be less money available at the exchange price.

## Try the mock feed

From the repository root, after [installing the dependencies](../README.md#run-a-small-example), run

```sh
python live/run_paper.py --demo --cap 200
python -m pytest -q tests/test_signal.py tests/test_pipeline.py tests/test_settlement.py
```

The demo checks the same five fixtures 24, 12 and 6 hours before their scheduled starts. Look at one fixture across the three passes in `results/paper_log.csv`. Each run starts fresh and appends its own rows.

A lay position wins if the chosen outcome doesn't happen. At decimal odds of 3.0, a £10 stake puts £20 at risk. That's the liability. If the next pass calls for £25 of total liability, the model has £5 left to add. It also checks the size available at the quoted price.

## Following the code

* [signal.py](signal.py) converts the bookmaker prices into probabilities and calculates the target exposure.
* [pipeline.py](pipeline.py) remembers previous passes. The mock book treats an intended trade as filled immediately. It can't tell us whether the quote would still be there when an order arrived.
* [football_paper.py](football_paper.py) and [tennis_paper.py](tennis_paper.py) use separate fixture feeds and entry windows. The demo is an earlier three-pass experiment with its own settings.
* [settlement.py](settlement.py) checks reported outcomes and calculates paper profit or loss. Its tests use a fake book.

The mock run needs no credentials and sends no orders. Connecting to an external price feed is a separate step. A recorded paper fill only tells me what the model intended to do.
