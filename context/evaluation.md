# CONTEXT: Evaluation Harnesses
# Load this module when working on: evaluation/baseline_eval.py,
# evaluation/trader_eval.py, or any task that consumes their metrics.

## Files
```text
evaluation/
├── baseline_eval.py   ← Technical baseline vs LLM technical signal
└── trader_eval.py     ← Final TraderDecision vs forward returns
```

## Shared Concepts
- Both evaluators:
  - Use `config/config.yaml` for:
    - `backtest` split ranges (train/validate/test).
    - `universe.tickers`.
    - `logging.db_path` (SQLite location) — overridden by `DB_PATH` env var if set.
  - Use `backtest/backtester.get_date_range(split)` to map split → (start_date, end_date).
  - Use `pipeline/pipeline.load_ohlcv(ticker)` and `_filter_ohlcv_before(df, trade_date)`
    to enforce lookahead-safe entry prices.
  - Work entirely in **pure Python** — no LLM calls.

- Forward return (shared definition):
  - Anchor date: last OHLCV bar **strictly before** `trade_date`:
    - `df_past = _filter_ohlcv_before(df, trade_date)`.
    - `entry_close = df_past['close'].iloc[-1]`.
  - Forward date: `horizon_days` bars ahead in the full OHLCV index:
    - `forward_close = df['close'].iloc[pos + horizon_days]`.
  - Return:
    - `fwd_ret = (forward_close - entry_close) / entry_close`.
  - Horizon:
    - Default 5 business days, configurable via `--horizon N`.

- Ground-truth label:
  - `+1` if `fwd_ret > 0`.
  - `-1` if `fwd_ret < 0`.
  - `0` if `fwd_ret == 0`.

- Correctness rule (accuracy metric):
  - BUY correct if `gt > 0`.
  - SELL correct if `gt < 0`.
  - HOLD is always treated as correct for **accuracy** (but still appears
    explicitly in confusion matrices).

- Naive strategy returns:
  - For each sample, map decision and `fwd_ret` to a per-sample return:
    - BUY  → `+fwd_ret`.
    - SELL → `-fwd_ret`.
    - HOLD → `0.0`.
  - Aggregated metrics:
    - `samples`, `avg_return`, `stdev`.

- Random baseline:
  - Uses the same sample set and draws decisions from:
    - `["BUY", "SELL", "HOLD"]` with a fixed seed (e.g. 42).
  - Evaluated with the **same** classification and return metrics.

## Mandatory Caveat for Backtest Reporting
Any backtest metric reported MUST include these notes:
1. Survivorship bias present — results are inflated
2. Fundamentals data is unreliable (future knowledge)
3. Gemini backtest ≠ Claude live performance
Never report backtest Sharpe ratio as if it were live performance.

## baseline_eval.py — Technical Baseline vs LLM Technical
- Source data:
  - Reads technical analyst signals from `agent_signals`:
    - `SELECT ticker, trade_date, signal FROM agent_signals WHERE agent='technical' ...`.
  - Recomputes the **Python baseline** from OHLCV:
    - `TechnicalAnalyst._compute_indicators(df_past)` and
      `TechnicalAnalyst._compute_baseline(indicators)`.
  - Maps LLM signal (`signal ∈ {-1,0,1}`) to decisions:
    - `1 → BUY`, `-1 → SELL`, `0 → HOLD`.

- Metrics reported:
  - Classification blocks:
    - `baseline`: deterministic Python rule.
    - `llm`: technical analyst LLM output.
    - `random`: random decisions.
  - Returns:
    - Naive per-sample returns for baseline/LLM/random.
  - Per-ticker summary (min 10 samples):
    - Baseline and LLM accuracy per ticker, top/bottom 5.

- CLI:
```bash
python evaluation/baseline_eval.py --split validate \
       --tickers AAPL,MSFT --horizon 5 \
       --json-out logs/baseline_eval_validate.json
```

## trader_eval.py — Final TraderDecision vs Forward Returns
- Source data:
  - Reads final trader decisions from `trader_decisions`:
    - `SELECT ticker, trade_date, decision FROM trader_decisions ...`.
  - Filters decisions to `{"BUY","SELL","HOLD"}`.

- Metrics reported:
  - Classification blocks:
    - `trader`: final trader decisions.
    - `random`: random baseline.
  - Returns:
    - Naive per-sample returns for trader and random.
  - Per-ticker summary (min 10 samples):
    - Trader accuracy per ticker, top/bottom 5.

- CLI:
```bash
python evaluation/trader_eval.py --split validate \
       --tickers AAPL,MSFT --horizon 5 \
       --json-out logs/trader_eval_validate.json
```

