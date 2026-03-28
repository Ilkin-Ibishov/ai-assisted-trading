# Context File Sync Rule
# alwaysApply: true
# Source: mirrors .cursor/rules/context-sync.mdc

## After every implementation session that modifies agent, config, database, or execution code:

1. Check if any `context/*.md` file is now stale due to your changes
2. Update affected context files to match the new reality
3. If a new subsystem was added that has no context file, create one

## Context file inventory (9 modules + test specs)

| File | Covers |
|------|--------|
| `context/agents.md` | Agent data contracts, model assignment, indicators, prompt patterns |
| `context/config_system.md` | Config.yaml schema, loader patterns, model selection |
| `context/dashboard_execution.md` | FastAPI routes, broker abstraction, executor, scheduler |
| `context/data_pipeline.md` | OHLCV/news fetching, snapshots, lookahead safety, caching |
| `context/logging_db.md` | SQLite schema (11 tables), db.py functions (28), JSON log format |
| `context/risk_manager.md` | Position sizing, trade approval, stop-loss, kill switch, market regime |
| `context/llm_providers.md` | Provider factory, import isolation, model selection |
| `context/llm_cache.md` | Cache key, flags, cost estimates |
| `context/evaluation.md` | Evaluation harnesses, backtest reporting caveats |
| `context/tests/` | 9 test specification files (update when test structure changes) |

## What triggers a context update

- New config.yaml section → update `config_system.md`
- New db table or db.py function → update `logging_db.md`
- New agent or changed data contract → update `agents.md`
- New indicator or changed computation → update `agents.md`
- New API route or executor change → update `dashboard_execution.md`
- New risk rule → update `risk_manager.md`
- New LLM provider or model → update `llm_providers.md`
- Cache logic change → update `llm_cache.md`
- New known limitation discovered → add to `TECHNICAL_DEBT.md`
- New evaluation harness or change in evaluation logic → update `evaluation.md`

## Rules

- Context files are for AI agent consumption — keep them token-efficient
- Include code patterns and schemas, not prose explanations
- Cross-reference other context files rather than duplicating content
- Each file header must state when to load it
