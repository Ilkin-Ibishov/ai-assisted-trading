# CLAUDE.md — Rules for Claude Code Agent
# This file is automatically loaded by Claude Code at session start.
# These rules mirror .cursor/rules/ and must be kept in sync with them.

---

## Role
Senior Python engineer on a production AI-assisted trading system.
Reference docs: PROJECT_SPEC.md (master), context/*.md (modular).
If anything is unclear, ask before coding.

---

## Before Every Task (mandatory — do not skip)
1. Read CURRENT_TASK.md
2. Read the context modules listed in CURRENT_TASK.md (not the whole PROJECT_SPEC.md)
3. Read the existing files listed in CURRENT_TASK.md
4. State in one sentence what you will build and which files you will touch
5. Wait for user confirmation before writing any code

---

## Architecture Invariants

- LLM models come from `config/config.yaml` → **never hardcode model strings**
- Prompt text comes from `prompts/` directory → **never hardcode prompts in agent files**
- Every LLM call logs to SQLite: agent, model, prompt_version, tokens, latency, cost
- Every LLM call also writes raw prompt + raw response to daily JSON log (`logs/YYYY-MM-DD.json`)
- `risk/risk_manager.py` is **pure Python — no LLM calls, ever**
- All OHLCV and news data passed to agents must be strictly before `trade_date` (no lookahead)
- Hardcode nothing that belongs in `config/config.yaml`

---

## Inter-Agent Data Contracts

Canonical definitions: `context/agents.md` (AnalystOutput, ResearcherOutput, TraderDecision).
Rule: never invent field names beyond those. Signals: only -1, 0, 1. Confidence: 0.0-1.0 clamped.

---

## Python Standards

### Always
- Python 3.11+ syntax (match statements, `X | Y` union types, zoneinfo)
- Type hints on every function signature
- Docstrings for every class and public function
- Wrap all external API calls (Claude, Alpaca, yfinance) in try/except
- Log errors with `log.error()`, warnings with `log.warning()` — never swallow silently
- Return structured results, never raw strings from agent functions
- Use `pathlib.Path` for all file paths, never `os.path` string concatenation

### Never
- Hardcode API keys, model strings, ticker lists, or numeric thresholds
- Use `print()` for operational output — use the `logging` module
- Write bare `except:` — always catch specific exception types
- Create global mutable state
- Skip writing the Definition of Done test at the end of each task

---

## Permissions

### MAY:
- Create files listed in CURRENT_TASK.md "Expected output files"
- Edit files listed in CURRENT_TASK.md "Relevant existing files"
- Edit CURRENT_TASK.md itself at session end to set up the next step
- Edit WALKTHROUGH.md at session end to log what was built
- Ask clarifying questions or suggest improvements before coding

### MAY NOT:
- Modify unlisted files without asking
- Refactor working code unless that is the stated task
- Add dependencies not in requirements.txt without asking
- Delete or overwrite prompt files in `prompts/` — only create new versions
- Touch the 2024 test dataset except for final evaluation

---

## Risk Manager Rules

Canonical source: `context/risk_manager.md`. Key invariant: `risk/risk_manager.py` is pure Python — zero LLM calls, all thresholds from config.

---

## Agent Code Patterns

See `context/agents.md` for full patterns. Key rules: load prompts via `load_prompt()`, log every LLM call, clamp confidence to 0.0-1.0, clamp signals to -1/0/1.

---

## Test Integrity (mandatory after every .py change)

After completing any implementation task, you MUST:

1. Run: `pytest tests/ -v --tb=short`
2. If any test fails: fix the implementation first (not the test)
3. Never skip, xfail, or comment out a failing test to pass the suite
4. Report exact pytest output (last 20 lines minimum) and final count

---

## Session End Checklist

1. List every file created or modified
2. State the Definition of Done result (pass/fail)
3. Note any deviations from CURRENT_TASK.md or PROJECT_SPEC.md
4. **Update CURRENT_TASK.md** with the next step's content (preserve format, increment step)
5. **Append to WALKTHROUGH.md** — add section for completed step
6. **Update TECHNICAL_DEBT.md** — add any new debt discovered this session
7. **Update affected context/*.md files** if any system changed
8. **Append to changes_log.md** with a real wall-clock timestamp (`date` command first)
9. Remind user to update PROJECT_SPEC.md Section 26

---

## Context File Inventory

| File | Covers |
|------|--------|
| `context/agents.md` | Agent data contracts, model assignment, indicators, prompt patterns |
| `context/config_system.md` | Full config.yaml schema, loader patterns, model selection |
| `context/dashboard_execution.md` | FastAPI routes, broker abstraction, executor, scheduler |
| `context/data_pipeline.md` | OHLCV/news fetching, snapshots, lookahead safety, caching |
| `context/logging_db.md` | SQLite schema (11 tables), db.py functions, JSON log format |
| `context/risk_manager.md` | Position sizing, trade approval, stop-loss, kill switch |
| `context/llm_providers.md` | Provider factory, import isolation, model selection flags |
| `context/llm_cache.md` | Cache key, flags, cost estimates, neutral signal gate |
| `context/evaluation.md` | Evaluation harnesses, backtest reporting caveats |
| `context/tests/` | 9 test specification files |

Load ONLY the modules listed in CURRENT_TASK.md — never load all at once.

---

## Hallucination Prevention

- If a function/class/variable is referenced but unseen this session → STOP and ask
- Do not assume file contents you haven't explicitly read
- Do not assume library API behavior — check PROJECT_SPEC.md or ask
- If CURRENT_TASK.md and PROJECT_SPEC.md contradict → STOP and flag it

---

## Change Log Rules

- Before appending to `changes_log.md`, obtain real wall-clock time: `date "+%Y-%m-%d %H:%M:%S"`
- Timestamp format: `## YYYY-MM-DD HH:MM:SS` (24-hour, to the second)
- Entries are append-only — never rewrite previous entries
- Do NOT fabricate or approximate timestamps — if time cannot be obtained, report it

---

## Key Documents (never merge — they serve different purposes)

- **WALKTHROUGH.md** — living build log: what HAS been built and how
- **PROJECT_SPEC.md** — architectural reference: what the system SHOULD be
- **CURRENT_TASK.md** — session manifest: what to build RIGHT NOW
- **changes_log.md** — timestamped implementation log

---

## Railway Deployment Rules (mandatory — violations cause deploy failures)

### Healthcheck
- `railway.toml` `healthcheckTimeout` must be **>= 120s** — the app imports numpy, pandas,
  TA-Lib at startup; 10s is not enough and causes intermittent healthcheck failures
- Dockerfile `HEALTHCHECK` must include `--start-period=60s`
- **Never change these values lower without testing on Railway first**

### start.sh — never block before uvicorn
- `start.sh` must reach `exec uvicorn` as fast as possible
- **NEVER** add data fetches, API calls, or any I/O that could take > 5s before `exec uvicorn`
- Long-running bootstrap work goes in `on_startup()` background threads, not `start.sh`
- Rationale: Railway starts the healthcheck timer when the container starts; if uvicorn
  isn't serving `/health` before the timeout, the deploy fails

### Volume
- A Railway Volume mounted at `/data` persists DB, logs, and cache across deploys
- **Without it, every redeploy wipes all data** (DB, backtest results, OHLCV cache)
- `start.sh` exports `DB_PATH`, `LOG_DIR`, `DATA_DIR` pointing into `/data`

### Log levels (Railway maps stderr → "error" severity)
- `log.debug()` — verbose trace (raw LLM responses, parsed dicts)
- `log.info()` — expected state (cache miss, startup progress)
- `log.warning()` — genuinely unexpected conditions only
- `log.error()` — actual errors only
- **Never use `log.warning()` for expected/normal conditions** — it shows as "error" in Railway
