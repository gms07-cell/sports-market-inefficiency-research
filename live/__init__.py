"""
Live Pinnacle-vs-Betfair strategy — paper-trading pipeline.

The research (data/) validated a lay strategy: when a de-vigged Pinnacle price
sits above Betfair's traded price by more than a threshold, lay the runner.

This package implements the LIVE, lookahead-free version:
  - signal.py        — de-vig, lay-Kelly, threshold check (pure, tested)
  - pinnacle_feed.py — Pinnacle odds adapter (mock + real slot)
  - pipeline.py      — three-pass paper loop (T-24h / T-12h / T-6h)

Design principles carried over from the research findings:
  1. Anchor the signal to Pinnacle's CURRENT price, never a frozen opener
     (a frozen anchor turns real news into fake buy signals).
  2. Kelly quota is price-dependent — top up only what the current edge justifies,
     never "complete the fill" at worse prices.
  3. Take the book (cross the spread); do not rest passive lay offers in thin markets.
"""
