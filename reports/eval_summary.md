# Evaluation Summary — Baseline vs LLM vs Trader
**Step 20 | Split: validate (2022-01-01 to 2023-12-31) | Horizon: 5 business days**

> Generated: 2026-03-15
> Source JSON: `logs/baseline_eval_validate.json`, `logs/trader_eval_validate.json`

---

## Data Coverage Warning

| Metric | Value |
|--------|-------|
| Total agent_signals rows (technical) | 51 |
| Total trader_decisions rows | 50 |
| **Usable samples (have OHLCV cache)** | **13** |
| Skipped — no OHLCV cache | 38 (baseline) / 37 (trader) |
| Tickers with data | **AAPL only** |
| Date range in DB | 2022-03-15 only (1 day) |

**Critical limitation:** Only AAPL has a populated OHLCV parquet cache. All other 19
tickers were skipped. The backtest ran only 1 day (2022-03-15), which was a bullish day
for AAPL (all 13 ground-truth labels = +1, i.e. forward return > 0).
**Results below are not statistically significant and cannot be generalised.**
The primary action item is to re-run the backtest with full OHLCV data cached for all 20
tickers before drawing any conclusions.

---

## Side-by-Side Metrics (validate split, AAPL, 2022-03-15, n=13)

### Classification

| Component | Accuracy | BUY prec | BUY recall | BUY F1 | SELL prec | SELL recall | SELL F1 | BUY support | SELL support |
|-----------|----------|----------|------------|--------|-----------|-------------|---------|-------------|--------------|
| Baseline (Python rule) | 0.0000 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0 | 13 |
| LLM Technical | 0.3077 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0 | 9 |
| Trader | **0.8462** | **1.00** | 0.08 | 0.14 | 0.00 | 0.00 | 0.00 | 1 | 2 |
| Random (seed=42) | 0.9231 | 1.00 | 0.46 | 0.63 | 0.00 | 0.00 | 0.00 | 6 | 1 |

### Naive Per-Sample Returns (BUY -> +r, SELL -> -r, HOLD -> 0)

| Component | Avg Return | Std Dev | Samples |
|-----------|------------|---------|---------|
| Baseline (Python rule) | **-0.097995** | 0.000000 | 13 |
| LLM Technical | -0.067843 | 0.045228 | 13 |
| Trader | -0.007538 | 0.046468 | 13 |
| Random (seed=42) | +0.037690 | 0.061240 | 13 |

---

## Per-Ticker Notes (min 10 samples — only AAPL qualifies)

| Ticker | Baseline Acc | LLM Acc | Trader Acc | Samples |
|--------|-------------|---------|------------|---------|
| AAPL | 0.0000 | 0.3077 | 0.8462 | 13 |

**No other ticker has ≥10 samples.** All 19 remaining tickers have 0 usable samples due
to missing OHLCV cache files.

---

## Decision Distribution (2022-03-15 — a bullish day for AAPL)

| Decision | Baseline | LLM Technical | Trader |
|----------|----------|---------------|--------|
| BUY | 0 | 0 | 1 |
| SELL | 13 | 9 | 2 |
| HOLD | 0 | 4 | 10 |

- **Baseline**: fired all-SELL (EMA bearish cross or RSI condition met) on a day when
  AAPL rose. Zero accuracy, worst possible naive return (-9.8%).
- **LLM Technical**: agreed with baseline on 9 SELL, hedged to HOLD on 4 — still
  bearish-biased. Slightly better return (-6.8%) but still negative.
- **Trader**: mostly abstained (10 HOLD), issued 1 BUY and 2 SELL. Best accuracy (84.6%)
  and best return (-0.75%) by being conservative. The 2 SELL decisions were wrong.
- **Random**: outperformed all real components purely by luck — bullish day means any
  random BUY or HOLD was correct. Not a meaningful comparison at n=13.

---

## Narrative — Does the Trader Improve Over Baseline?

**Within this tiny sample: yes, materially.**

The trader improved accuracy from 0% (baseline) to 84.6% and naive return from -9.8% to
-0.75%. The improvement came entirely from the trader's strong HOLD bias (10/13 = 77%
HOLD), not from active BUY/SELL signal quality — only 1 BUY was issued, and 2 of 3
active decisions (SELL) were wrong.

The LLM technical analyst sits between the two: less extreme than the baseline
(fewer pure-SELL) but still bearish-biased, achieving 30.8% accuracy and -6.8% returns.

**However, these conclusions have no statistical validity:**
- n=13 on a single bullish trading day is not a meaningful sample.
- The random baseline "outperformed" (92.3% accuracy, +3.8% return) purely due to
  the all-positive ground truth set. This is a sign of sample bias, not model quality.
- No per-ticker variation is observable (only 1 ticker).

---

## Root Cause of Limited Data

The backtest pipeline ran for only **1 day (2022-03-15)** and only populated OHLCV
parquet cache for AAPL. The other 19 tickers have `agent_signals` rows in the DB but
no corresponding parquet files in `data/ohlcv/`.

To obtain meaningful evaluation results:

1. **Download OHLCV for all 20 tickers**: `python pipeline/pipeline.py --fetch-all`
   (or the equivalent fetch command for the full universe across the validate period).
2. **Run additional backtest days** across the validate split (2022-01-01 to 2023-12-31)
   to accumulate ≥100 samples per ticker.
3. **Re-run both evaluators** after step 1-2.

---

## Recommended Next Focus

Given the data gap is blocking meaningful evaluation, the priority order is:

1. **[Highest] Populate OHLCV cache for all 20 tickers** — prerequisite for everything.
2. **Run more backtest days** to build up `agent_signals` and `trader_decisions` rows
   across the validate split.
3. **Re-run eval_summary** once ≥100 samples per ticker are available.
4. **Trader prompt tuning** — only worth doing after (1)-(2) reveal real weak spots.
5. **Dashboard surfacing** of evaluation metrics — defer until metrics are meaningful.

---

## Files
- `logs/baseline_eval_validate.json` — full baseline vs LLM metrics JSON
- `logs/trader_eval_validate.json` — full trader metrics JSON
- `evaluation/baseline_eval.py` — harness (also fixed Unicode bug in print, 2026-03-15)
- `evaluation/trader_eval.py` — harness
