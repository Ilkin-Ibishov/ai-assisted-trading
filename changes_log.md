## 2026-03-15 18:30:00

- Implemented `evaluation/baseline_eval.py` and `evaluation/__init__.py` to evaluate the technical baseline vs LLM signals against 5-business-day forward returns, including confusion-matrix metrics and a random-decision baseline on the same samples.
- Added `tests/test_baseline_eval.py` to validate forward-return calculation, label mapping, and metric aggregation logic, and confirmed the full pytest suite passes via `python -m pytest tests/ -v --tb=short`.
- Updated `context/data_pipeline.md` to document the evaluation harness’s use of OHLCV cache, forward-return computation, ground-truth labels, and deterministic recomputation of the baseline signal.

## 2026-03-15 18:50:00

- Enhanced `evaluation/baseline_eval.py` with a configurable horizon (`--horizon`), naive per-sample return metrics for baseline/LLM/random (BUY→+r, SELL→-r, HOLD→0), per-ticker accuracy summaries (top/bottom 5 tickers with sufficient samples), and an optional `--json-out` argument to write a full metrics report to disk.
- Extended `tests/test_baseline_eval.py` to cover the new `_compute_strategy_returns` helper and adjusted numerical tolerances for floating-point comparisons, then re-ran `python -m pytest tests/ -v --tb=short` and verified all 157 tests pass.

