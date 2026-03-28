# CURRENT_TASK.md

## Task
Re-run the Jan–Mar 2022 backtest with all 4 fixes applied (conviction delta gate, neutral signal gate, fundamentals price context, trader_decision_id propagation). Compare results against the previous run (41.2% win rate, -$38 P&L, -1.57 Sharpe, 17 trades). Capital: $6,000 minimum. ATR stops enabled, long-only.

## Context modules to load
- context/agents.md
- context/risk_manager.md
- context/llm_cache.md

## Existing files to read
- backtest/backtester.py
- pipeline/orchestrator.py
- config/config.yaml
- TECHNICAL_DEBT.md

## Expected output files
- reports/ (updated backtest results)

## Constraints
- Do NOT touch the 2024 test dataset
- Use --split validate for 2022 window
- Capital must be >= $6,000 (H-06 workaround)
- Do NOT delete the DB — append to existing data

## Definition of done
- Backtest completes without errors
- Results compared to previous run (win rate, P&L, Sharpe, trade count)
- Neutral gate activations logged and counted
- trader_decision_id populated (not NULL) in new trades

## Next step after this task
Signal quality calibration (M-07) or ground truth evaluation improvement
