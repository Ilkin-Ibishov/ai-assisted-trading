# Architecture & Safety
# alwaysApply: true
# Source: mirrors .cursor/rules/architecture.mdc

## Invariants
- LLM models come from config/config.yaml → never hardcode model strings
- Prompt text comes from prompts/ directory → never hardcode prompts in agent files
- Every LLM call logs to SQLite: agent, model, prompt_version, tokens, latency, cost
- Every LLM call also writes raw prompt + raw response to daily JSON log
- Risk manager (risk/risk_manager.py) is pure Python — no LLM calls, ever
- All OHLCV and news data passed to agents must be strictly before trade_date (no lookahead)
- Hardcode nothing that belongs in config/config.yaml

## Inter-Agent Data Contracts
Canonical source: `context/agents.md`. Never invent field names beyond those definitions.

## Hallucination Prevention
- If a function/class/variable is referenced but unseen this session → STOP and ask
- Do not assume file contents you haven't explicitly read
- Do not assume library API behavior — check PROJECT_SPEC.md or ask
- If CURRENT_TASK.md and PROJECT_SPEC.md contradict → STOP and flag it
- Agent signals: only -1 (bearish), 0 (neutral), 1 (bullish) — no other values
