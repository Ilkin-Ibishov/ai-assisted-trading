# CURRENT_TASK.md
# Update this file before every Cursor session. Keep it short and specific.

---

## Task
Step 20 — Compare baseline, LLM, and trader performance and surface findings.

Use the existing evaluation harnesses to compare the technical baseline,
LLM technical signal, and final trader decisions against 5-day forward returns,
then summarize where each component helps or hurts overall performance and
decide how to surface these metrics (docs and/or dashboard).

## Context modules to load (load ONLY these — nothing else)
- context/agents.md           <- AnalystOutput and TraderDecision contracts
- context/backtesting.md      <- Backtest architecture, split definitions
- context/data_pipeline.md    <- OHLCV cache and forward-return safety rules
- context/logging_db.md       <- agent_signals, trader_decisions, trades schemas

## Existing files to read
- agents/base.py              <- AnalystOutput and TraderDecision contracts
- backtest/backtester.py      <- get_date_range(), generate_trading_days()
- pipeline/pipeline.py        <- load_ohlcv(), _filter_ohlcv_before()
- db/db.py                    <- readers for agent_signals, trader_decisions
- evaluation/baseline_eval.py <- Baseline vs LLM evaluation harness
- evaluation/trader_eval.py   <- Trader decision evaluation harness
- config/config.yaml          <- Model config, backtest splits, logging.db_path

## Expected output files
- reports/eval_summary.md     <- Human-readable summary of baseline vs LLM vs trader

## Definition of done
1. baseline_eval.py and trader_eval.py can both run on the validate split:
   ```
   python evaluation/baseline_eval.py --split validate
   python evaluation/trader_eval.py --split validate
   ```
   Produces accuracy, precision, recall for BUY/SELL/HOLD vs 5-day forward returns.

2. reports/eval_summary.md includes:
   - Side-by-side metrics for technical baseline, LLM technical, and trader
     (accuracy, precision/recall for BUY/SELL, naive returns).
   - Per-ticker notes on where baseline/LLM/trader perform best and worst.
   - A brief narrative on whether trader decisions materially improve over
     the technical baseline and/or LLM alone.

## Constraints
- Use existing OHLCV cache — do not re-download data
- Forward return = (close[t+5] - close[t]) / close[t] for all components
- BUY correct if forward return > 0, SELL correct if forward return < 0
- HOLD is always "correct" (not penalized) for accuracy purposes in accuracy metrics
- All evaluation must be pure Python — never call any LLM

## Notes for AI agent
After completing this task:
1. Report, for the validate split, how technical baseline, LLM, and trader
   compare on accuracy and naive per-sample returns (overall and per-ticker).
2. Recommend next focus area (e.g. trader prompt tuning, baseline rule tweaks,
   or dashboard surfacing of evaluation metrics).
3. Update CURRENT_TASK.md for Step 21 with the chosen next focus.
4. Remind user to update PROJECT_SPEC.md Section 26 with the evaluation findings.
