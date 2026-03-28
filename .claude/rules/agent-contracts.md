# Agent Code Contracts
# applies to: agents/**/*.py, pipeline/**/*.py
# Source: mirrors .cursor/rules/agent-contracts.mdc

## Data Contracts
Canonical source: `context/agents.md` (AnalystOutput, ResearcherOutput, TraderDecision).
Rule: use ONLY those fields. Signals: -1 | 0 | 1. Confidence: 0.0-1.0 clamped.

## Patterns & Token Rules
See `context/agents.md` sections "Base Agent Pattern", "Prompt Loading", "Token Efficiency".
