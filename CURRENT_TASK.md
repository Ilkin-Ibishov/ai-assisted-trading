# CURRENT_TASK.md
# Update this file before every Cursor session. Keep it short and specific.

---

## Task
Step 18 — Baseline signal + ground truth evaluation layer.

Build an evaluation harness that compares the technical analyst's baseline signal
(deterministic Python rules) and the LLM signal against actual forward returns.
This establishes a measurable accuracy baseline before tuning prompts or indicators.

## Context modules to load (load ONLY these — nothing else)
- context/agents.md           <- Technical analyst indicators + baseline signal spec
- context/backtesting.md      <- Backtest architecture, split definitions

## Existing files to read
- agents/technical_analyst.py <- _compute_baseline(), _compute_indicators()
- agents/base.py              <- AnalystOutput contract
- backtest/backtester.py      <- Backtest runner, trade evaluation
- config/config.yaml          <- Model config, backtest splits

## Expected output files
- evaluation/baseline_eval.py <- Script to evaluate baseline signal vs forward returns
- evaluation/__init__.py      <- Package marker

## Definition of done
1. baseline_eval.py can run on the validate split:
   ```
   python evaluation/baseline_eval.py --split validate
   ```
   Produces accuracy, precision, recall for BUY/SELL/HOLD vs 5-day forward returns.

2. Output includes confusion matrix and per-signal metrics.

3. Comparison table: baseline signal accuracy vs random baseline.

## Constraints
- Use existing OHLCV cache — do not re-download data
- Forward return = (close[t+5] - close[t]) / close[t]
- BUY correct if forward return > 0, SELL correct if forward return < 0
- HOLD is always "correct" (not penalized) for accuracy purposes
- Do not call any LLM — this is pure Python evaluation

## Notes for AI agent
After completing this task:
1. Report baseline accuracy numbers for the validate split
2. Note which tickers the baseline performs best/worst on
3. Update CURRENT_TASK.md for Step 19
4. Remind user to update PROJECT_SPEC.md Section 26
