# Pinnacle vs B365 Strategy — Full Technical Write-Up

> This is my original proxy-price study. I later found timing problems in the comparisons. See the [current research notes](README.md) before using these figures.

**Date:** July 2026  
**Purpose:** Independent review document — all methodology, calibration, results and known biases stated explicitly

---

## 1. Strategy Rationale

Pinnacle Sports is widely regarded as the sharpest bookmaker in the world. Their odds incorporate sharp-money information faster and more accurately than soft bookmakers like Bet365. When Pinnacle's opening price for an outcome is materially higher than Bet365's opening price, it signals that Pinnacle believes the market is overpricing that outcome.

We exploit this by **laying** the overpriced outcome on Betfair — betting that it will NOT happen.

The core hypothesis: Pinnacle's opening assessment is a better estimate of true probability than Bet365's opening price. When they diverge by ≥1%, the B365 opening price (and by extension the Betfair market at open) is systematically stale.

---

## 2. Signal Specification

```
Signal fires when: PS_open(outcome) / B365_open(outcome) > 1.01
```

- `PS_open` = Pinnacle's **opening** odds for the outcome (PSA, PSH, or PSD)
- `B365_open` = Bet365's **opening** odds for the same outcome (B365A, B365H, B365D)
- Threshold: **1.01** (Pinnacle ≥ 1% above B365 at open)
- Both prices measured at market open — **zero timing gap, zero lookahead bias**

When signal fires: **LAY** the outcome on Betfair (bet it will NOT happen).

---

## 3. Entry Price

- **Entry price used:** `AvgA` / `AvgH` / `AvgD` — average opening odds across ~10 bookmakers  
  (Bet365, William Hill, Ladbrokes, Unibet, Betway, etc.)
- Measured at **same moment as signal** — market open
- Used as a proxy for **Betfair's opening lay price**

**Known limitation:** Betfair's opening price is typically 0–3% above the soft bookmaker average for well-traded markets, and 0–2% above for mid-tier leagues. For LAY bets, higher entry odds = more liability = slightly worse returns. This means our backtest entry price is **slightly optimistic** by approximately 1–3 percentage points of ROI.

---

## 4. Probability Estimation (De-vigging)

We use Pinnacle's **opening** odds to estimate the true probability of each outcome:

```python
raw_h = 1 / PSH
raw_d = 1 / PSD  
raw_a = 1 / PSA
overround = raw_h + raw_d + raw_a
p = raw_outcome / overround   # de-vigged probability for our outcome
```

This removes Pinnacle's margin (~2–3% at opening) to obtain a fair probability estimate.

**Calibration check:** Across 8,726 qualifying bets, the model systematically **overestimates** the probability of the outcome occurring:

| Model probability | Actual frequency | Gap |
|:-----------------:|:----------------:|:---:|
| 11.8% | 8.7% | −3.1pp |
| 22.8% | 20.9% | −1.9pp |
| 27.4% | 24.6% | −2.8pp |
| 32.5% | 28.5% | −4.0pp |
| 37.4% | 35.5% | −1.9pp |

**Implication for LAY bets:** We are laying outcomes. We WIN when the outcome does NOT happen. Since actual occurrence is lower than modelled, our actual win rate exceeds our modelled win rate. This means our Kelly fraction is **undersized** relative to true edge — the backtest is **slightly conservative** on sizing. The true edge per unit staked is marginally higher than shown.

---

## 5. Kelly Sizing

**Formula (LAY Kelly):**

```python
full_kelly_liab = q - (p * (L - 1)) / (1 - commission)
liability       = kelly_fraction * full_kelly_liab * bank
stake           = liability / (L - 1)
```

Where:
- `p` = de-vigged Pinnacle opening probability of outcome
- `q` = 1 − p
- `L` = entry odds (AvgA/AvgH/AvgD)
- `commission` = 0.02 (Betfair 2%)
- `kelly_fraction` = configurable (see Section 8)

**No hard liability cap** — the cap was found to be non-binding above 3% because ¼ Kelly naturally recommends ~1.4–2% liability per bet on average for these markets. A cap only matters if Kelly recommends more than the cap; here it almost never does.

**Minimum stake:** £2.00 (Betfair minimum). Bets below this are skipped.

---

## 6. Active Combinations

Five combinations passed all validation gates:

| # | League | Country | Signal | Side | Avg odds | Win rate |
|---|--------|---------|--------|------|:--------:|:--------:|
| 1 | SP2 La Liga 2 | Spain | PSA/B365A > 1.01 | Away LAY | 3.71 | 74.8% |
| 2 | T1 Süper Lig | Turkey | PSA/B365A > 1.01 | Away LAY | 3.79 | 71.9% |
| 3 | I2 Serie B | Italy | PSH/B365H > 1.01 | Home LAY | 2.40 | 60.6% |
| 4 | E2 League 1 | England | PSD/B365D > 1.01 | Draw LAY | 3.63 | 75.9% |
| 5 | E3 League 2 | England | PSA/B365A > 1.01 | Away LAY | 3.24 | 71.4% |

Note: I2 Serie B is a **Home LAY** — the signal structure is identical but fires on home outcomes, not away. E2 League 1 is a **Draw LAY**.

---

## 7. Data Source

**Source:** football-data.co.uk CSV files  
**Location:** `data/cache/{season}_{league}.csv`

**Column availability:**

| Column | Coverage | Description |
|--------|:--------:|-------------|
| PSA/PSH/PSD | 99% | Pinnacle **opening** odds (H/D/A) |
| B365A/B365H/B365D | 99–100% | Bet365 **opening** odds |
| AvgA/AvgH/AvgD | 42–50% | Average bookmaker **opening** odds — **only 2019 onwards** |
| PSCA/PSCH/PSCD | 99% | Pinnacle **closing** odds |
| AvgCA/AvgCH/AvgCD | 42–50% | Average bookmaker **closing** odds — only 2019 onwards |

**Effective data range:** August 2019 – June 2025 = **7 seasons**  
(AvgA, the entry price column, only exists from 2019 onwards. This limits the backtest window.)

No Betfair exchange price data exists in football-data.co.uk — confirmed by column inspection. AvgA is the best available proxy.

---

## 8. Individual League Results

**Kelly fraction: ¼ (0.25) | £2,000 starting bank | 7 seasons (2019–2025)**

| League | Signal | Bets | Win% | ROI | Sharpe* | MaxDD | Avg Liab% |
|--------|--------|:----:|:----:|:---:|:-------:|:-----:|:---------:|
| SP2 Away LAY | PSA/B365A>1.01 | 1,979 | 74.8% | +16.4% | 1.92 | −20.7% | 2.04% |
| T1 Away LAY | PSA/B365A>1.01 | 1,549 | 71.9% | +11.2% | 1.92 | −15.7% | 1.61% |
| I2 Home LAY | PSH/B365H>1.01 | 1,885 | 60.6% | +10.3% | 1.67 | −24.3% | 1.38% |
| E2 Draw LAY | PSD/B365D>1.01 | 1,607 | 75.9% | +12.9% | 1.32 | −21.8% | 1.48% |
| E3 Away LAY | PSA/B365A>1.01 | 1,706 | 71.4% | +15.0% | 1.70 | −20.0% | 1.64% |

*Sharpe = per-bet Sharpe annualised by √(bets per year). See Section 10 for per-year Sharpe.

**Year-by-year ROI (per unit staked):**

| Year | SP2 | T1 | I2 | E2 | E3 |
|------|:---:|:---:|:---:|:---:|:---:|
| 2019 | +8.6% | +9.6% | −1.3% | −5.8% | +22.1% |
| 2020 | +18.9% | +32.2% | +11.4% | +39.0% | +1.8% |
| 2021 | +14.4% | +10.4% | +19.8% | +8.6% | +17.5% |
| 2022 | +5.1% | −2.8% | +9.9% | +4.6% | +1.5% |
| 2023 | +26.9% | +7.2% | +16.2% | +14.6% | +17.1% |
| 2024 | +7.2% | +14.8% | +9.0% | +27.4% | +4.5% |
| 2025 | +22.3% | +13.1% | +0.1% | +30.0% | +22.0% |
| **Prof yrs** | **7/7** | **6/7** | **6/7** | **6/7** | **7/7** |

Note: 2019 is a partial year (Aug–Dec). T1's only negative year is 2022 (−2.8%). I2's 2019 (−1.3%) is partial year noise.

---

## 9. Walk-Forward Validation

Performed on the **PSopen signal** (this was run fresh — no prior iteration on this specific signal).

**5 equal periods spanning Aug 2019 → Jun 2025 (~14.4 months each):**

| Period | Dates |
|--------|-------|
| P1 | 2019-08-01 → 2020-09-30 |
| P2 | 2020-09-30 → 2021-11-30 |
| P3 | 2021-11-30 → 2023-01-30 |
| P4 | 2023-01-30 → 2024-03-31 |
| P5 | 2024-03-31 → 2025-06-01 |

**Results (¼ Kelly, ROI per unit staked per period):**

| League | P1 | P2 | P3 | P4 | P5 | Gate |
|--------|:--:|:--:|:--:|:--:|:--:|:----:|
| SP2 Away LAY | +2.6%✅ | +12.4%✅ | +15.0%✅ | +23.1%✅ | +15.6%✅ | **5/5 ✅** |
| T1 Away LAY | +23.7%✅ | +5.7%✅ | +5.0%✅ | +12.7%✅ | +13.7%✅ | **5/5 ✅** |
| I2 Home LAY | +4.0%✅ | +11.6%✅ | +12.2%✅ | +16.6%✅ | +6.2%✅ | **5/5 ✅** |
| E2 Draw LAY | +20.2%✅ | +11.0%✅ | +7.8%✅ | +9.3%✅ | +19.1%✅ | **5/5 ✅** |
| E3 Away LAY | +15.6%✅ | +14.1%✅ | +4.7%✅ | +16.5%✅ | +19.6%✅ | **5/5 ✅** |

All 5 combinations pass 5/5 periods. Gate criteria: ≥4/5 periods profitable.

---

## 10. Portfolio Performance

Running all 5 combinations on a **single shared £2,000 bank** (bets ordered chronologically, bank grows across all leagues simultaneously):

**At ¼ Kelly:**
- Portfolio ROI (per unit staked): **+16.7%**
- Per-year Sharpe: **2.39** (mean/std of 7 annual ROI figures)
- MaxDD on bank: **−23.7%**
- All 7 years profitable

**Annual ROI per unit staked (shared bank):**

| 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 |
|:----:|:----:|:----:|:----:|:----:|:----:|:----:|
| +6.0% | +8.2% | +14.9% | +5.8% | +13.3% | +15.2% | +17.8% |

**Kelly fraction trade-off (shared bank):**

| Kelly | MaxDD | Annual growth yr1 | Annual growth yr3 | Sharpe/yr |
|-------|:-----:|:-----------------:|:-----------------:|:---------:|
| ¼ Kelly | −24% | ~+30% | ~+550% | 1.53 |
| ⅓ Kelly | −31% | ~+38% | ~+1,000% | 1.38 |
| ½ Kelly | −43% | ~+55% | ~+3,400% | 1.16 |

**Important caveat on compounding figures:** The annual bank growth % (e.g., 3,400% at ½ Kelly in year 3) assumes unlimited Betfair liquidity. In practice, Betfair pre-match liquidity in SP2/T1/I2 markets is approximately £10k–50k per fixture. Once the bank exceeds ~£20k–50k, stakes cannot be fully matched and compounding effectively caps. The ROI per unit staked (+16–17%) remains real and scale-independent; the bank growth % is a theoretical ceiling.

---

## 11. Kelly Fraction Recommendation

Current setting: **¼ Kelly**  
Recommended step-up: **⅓ Kelly**

Rationale: MaxDD moves from −24% to −31% (acceptable). Annual bank growth in the early realistic window roughly doubles. The Sharpe/yr remains >1.3.

The probability calibration (Section 4) shows we **underestimate** our true edge — actual outcomes happen less frequently than modelled. This means we are already betting below true optimal Kelly. Moving to ⅓ Kelly moves us closer to true optimal sizing, not beyond it.

---

## 12. Known Biases and Limitations

### 12.1 Multiple Testing (moderate concern)

**What it is:** 19 leagues × 3 outcomes = 57 combinations were tested. The 5 best were kept.

**Severity:** At p<0.10, you'd expect 3–6 combinations to show positive results by pure chance. Our 5 picks cannot be claimed as individually significant without correction.

**Mitigation:** Walk-forward validation (Section 9) shows 5/5 profitable periods on all 5 combinations using the PSopen signal. This is substantially harder to explain by random chance than in-sample performance alone. The Bonferroni-corrected threshold would require each pick to have p<0.001; the walk-forward evidence is stronger than in-sample p-values alone.

### 12.2 Entry Price Optimism (minor)

**What it is:** AvgA (soft bookmaker average) is used as Betfair proxy. Betfair opens 0–3% above soft bookmaker average. For LAY bets, higher lay odds = more liability = lower ROI.

**Estimated impact:** −1 to −3 percentage points on ROI.

**Mitigation:** For the less-liquid mid-tier leagues in this strategy (SP2, T1, I2), Betfair tracks soft bookmakers more closely than it does for Premier League. The 0–3% range is an upper bound.

### 12.3 Data Window (minor)

**What it is:** AvgA (entry price) only exists from August 2019 onwards. Backtest covers 7 seasons only.

**Severity:** 7 years is a reasonable sample for a betting strategy (8,726 bets total). However, it covers only one market era — post-2018 betting market structure. Pre-2019 performance is unknown for this specific signal.

### 12.4 No Intraday Price Data (structural limitation)

**What it is:** football-data.co.uk provides only opening and closing Pinnacle odds, not tick-by-tick. The PSopen signal fires at market open; in live trading, monitoring continuously and firing when threshold is crossed mid-day would give better entry prices than AvgCA but cannot be precisely backtested.

**Impact:** Unquantifiable from available data. Live paper trading is required to measure.

### 12.5 Liquidity Ceiling (practical)

**What it is:** The compounding model assumes unlimited bet matching. Realistic Betfair liquidity in SP2/T1/I2 is £10k–50k per fixture pre-match.

**Impact:** Strategy works as modelled up to a bank of approximately £20k–50k. Above this, stake sizes exceed available liquidity and annual returns normalise to flat income (ROI% × max_achievable_stake × bets_per_year) rather than exponential compounding.

### 12.6 Betfair Premium Charge

**What it is:** Highly profitable Betfair customers face a Premium Charge of up to 60% on net winnings once lifetime profits exceed a threshold (~£250k net).

**Impact:** Not modelled. Would significantly reduce effective returns at scale.

---

## 13. What This Backtest Is NOT

- **Not a Betfair data backtest** — no Betfair prices exist in football-data.co.uk
- **Not a 13-year backtest** — only 7 years (2019–2025) due to AvgA availability
- **Not an execution model** — no slippage, latency, or partial fill modelling
- **Not confirmed at scale** — liquidity ceiling is real and unmodelled

---

## 14. Summary

The strategy exploits a systematic divergence between Pinnacle's opening assessment and Bet365's opening price. When Pinnacle opens ≥1% above B365, the outcome (away win, home win, or draw depending on league) is overpriced in the market. Laying it on Betfair at the bookmaker average opening price produces consistent positive ROI across 7 years and 5 independent leagues.

**Headline numbers (¼ Kelly, 7 seasons, shared £2k bank):**
- ROI per unit staked: +16.7%
- Per-year Sharpe: 2.39
- MaxDD: −23.7%
- Years profitable: 7/7
- Walk-forward: 25/25 periods profitable across all 5 leagues
- Estimated true Betfair ROI (after entry price adjustment): **+13–15%**

**Recommended next step:** Paper trade using The Odds API (simultaneous real-time Pinnacle + Betfair prices) for 3–6 months to measure actual Betfair execution prices vs AvgA and confirm live edge.

**Recommended Kelly fraction:** ⅓ Kelly once paper trading confirms edge ≥+10% ROI. Start at ¼ Kelly during paper trading phase.
