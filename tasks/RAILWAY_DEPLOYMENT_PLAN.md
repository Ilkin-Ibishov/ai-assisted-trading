# Railway Deployment — Implementation Plan (FOR REVIEW)

## Goal
Deploy the AI-assisted trading system to Railway so it can run paper trading (24/7 scheduler) and backtests simultaneously, without requiring a local laptop to stay open.

## Proposed Architecture

**Single Railway service** running one container with:
- FastAPI dashboard (HTTP server on Railway's $PORT)
- APScheduler running in-process (paper trading scheduler)
- Backtester triggered via new API endpoint (runs as FastAPI BackgroundTask)

**Database: SQLite + Railway Volume**
- Railway Volume mounted at `/data`
- `start.sh` wires DB, logs, cache, and data directories to the volume via env vars
- No PostgreSQL migration — keeps all 28 DB functions and schema.sql untouched

**Why single service:** SQLite doesn't support concurrent access from separate containers. Running everything in one process avoids the need for a shared database solution.

---

## Implementation Steps (in order)

### Phase 1: Make the codebase deployment-ready

**1.1 — Environment variable config override**
Modify `config/loader.py` to accept env var overrides for:
- `DB_PATH` → path to SQLite database
- `LOG_DIR` → JSON log output directory  
- `CACHE_DIR` → LLM response cache directory
- `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`
- `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`
- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
- `FINNHUB_API_KEY` (if used)

Env vars take precedence over config.yaml values. Config.yaml remains the default for local development.

**1.2 — Path handling audit**
Scan entire codebase for:
- Hardcoded Windows paths (`C:\`, backslashes in path strings)
- Any `os.path.join` that assumes Windows separators
- File paths that aren't using `pathlib.Path` or `os.path`

Convert all paths to use `pathlib.Path` for cross-platform compatibility (Windows local dev ↔ Linux Railway).

**1.3 — Data directory configurability**
Ensure these directories are configurable via env vars (not hardcoded relative paths):
- `db/trading.db` → `DB_PATH`
- `logs/` → `LOG_DIR`
- `data/news/` → `NEWS_DIR` or derived from `DATA_DIR`
- `data/fundamentals/` → `FUNDAMENTALS_DIR` or derived from `DATA_DIR`
- `data/ohlcv/` (parquet cache) → `OHLCV_DIR` or derived from `DATA_DIR`
- LLM cache directory → `CACHE_DIR`

**1.4 — Health endpoint**
Add `GET /health` to `dashboard/main.py` returning:
- DB connectivity check
- Scheduler status (running / stopped)
- Last successful pipeline run timestamp
- Disk space on volume (optional)

**1.5 — Backtester API endpoint**
Add to `dashboard/main.py`:
- `POST /api/backtest/run` — accepts start_date, end_date, tickers list, triggers backtest as BackgroundTask
- `GET /api/backtest/status` — returns running/complete/error + last result summary
- Only one backtest can run at a time (mutex)
- This replaces the need for CLI access to run backtests

**1.6 — Dashboard API base URL**
The frontend (`static/index.html`) likely has hardcoded API base URLs (e.g., `http://localhost:8000`). These need to be relative URLs (`/api/...`) or configurable, so the dashboard works when accessed via Railway's public URL.

### Phase 2: Containerization

**2.1 — Dockerfile**
- Base: `python:3.11-slim`
- Multi-stage build: compile TA-Lib C library from source in builder stage, copy to runtime
- Install Python deps from `requirements.txt`
- Non-root user (`trader`)
- `CMD ["bash", "start.sh"]`

**2.2 — start.sh**
- Creates volume subdirectories if they don't exist
- Exports env vars pointing to volume paths
- Handles first-run (no DB exists yet) vs subsequent runs (DB already on volume)
- Launches uvicorn with `--workers 1` (SQLite WAL requires single writer)

**2.3 — railway.toml**
- Points to Dockerfile
- Sets health check path to `/health`
- Restart policy: on failure with max retries

**2.4 — .dockerignore**
- Exclude `.git`, `__pycache__`, `db/trading.db*`, `logs/`, `data/`, `.env`, `venv`

### Phase 3: Deploy and verify

**3.1 — Railway setup**
- Create project, connect GitHub repo
- Attach Volume at `/data`
- Set all env vars
- Deploy

**3.2 — Verification checklist**
- `/health` returns OK
- Dashboard loads at public URL
- Scheduler fires at configured time
- Backtest can be triggered via API
- DB persists across redeploy (test with `railway up` twice)
- Telegram notifications work from server

---

## Assumptions I'm making (PLEASE VERIFY)

1. `config/loader.py` currently reads only from `config.yaml` with no env var support
2. The scheduler (`scheduler/scheduler.py`) is started somewhere in the FastAPI app startup (or needs to be wired in)
3. `dashboard/main.py` is the FastAPI app entry point and can be run with `uvicorn dashboard.main:app`
4. The backtester currently runs only via CLI (e.g., `python -m backtester ...` or similar)
5. `static/index.html` fetches from hardcoded localhost URLs
6. All data paths (DB, logs, cache, parquet, news) are currently relative to the project root
7. There are no Windows-specific system calls or dependencies beyond path separators
8. `requirements.txt` exists and is up to date with all dependencies
9. The scheduler uses APScheduler or similar and can run as an in-process background thread
10. SQLite WAL mode is already enabled and the DB is accessed from a single process

---

## Risks I see

1. **TA-Lib version mismatch** — the Dockerfile compiles TA-Lib from source; version must match what the Python `TA-Lib` package expects
2. **SQLite concurrency** — if the scheduler, backtest runner, and dashboard all write to DB simultaneously within the same process, WAL mode handles this, but long-running backtest transactions could block dashboard reads
3. **Memory pressure** — a backtest with 20 tickers × 3 months of LLM calls will accumulate significant in-memory state. Railway's default container might run low on RAM
4. **Cold start data** — first deploy has no OHLCV parquet cache, no news cache, no DB. The system needs to bootstrap all of this. Is there a migration/init script?
5. **Secrets in config.yaml** — if API keys are currently in config.yaml (not .env), they might accidentally get deployed in the Docker image. Need `.dockerignore` to handle this, or ensure config.yaml has no secrets committed.

---

## Questions for the codebase agent

Please review this plan against the actual code and tell me:

1. **Config system**: How does `config/loader.py` currently work? Does it already support env vars? What's the exact structure?
2. **Scheduler integration**: How is the scheduler started? Is it already wired into the FastAPI app lifecycle, or is it a separate process?
3. **Backtester entry point**: What's the exact CLI command to run a backtest? What module/function is the entry point?
4. **Path hardcoding**: Are there any Windows-specific paths or assumptions in the codebase?
5. **Frontend API calls**: What base URL does `static/index.html` use for API requests?
6. **Data initialization**: What happens on first run with no DB/cache? Is there auto-init?
7. **requirements.txt**: Is it complete and current? Any deps installed manually that aren't listed?
8. **TA-Lib version**: What version of TA-Lib (C library) and TA-Lib (Python wrapper) are installed locally?
9. **Memory footprint**: What's the peak memory usage during a full backtest run?
10. **Any other deployment blockers** you can see that this plan misses?

Also, look for any flaws in the architecture itself — is single-service the right call? Am I underestimating the SQLite concurrency issue? Is there anything in the codebase that fundamentally won't work in a Linux container?
