# Railway Deployment — Revised Implementation Plan (v2)

## Revision Notes
This plan incorporates findings from a code-level review by the Cursor IDE agent. The original plan had 3 wrong assumptions (scheduler library, frontend URLs, Python version) and missed several blockers (init_db gap, host binding, eval module DB bypass). All corrected below.

---

## Architecture

Single Railway service, single container, single process:
- **FastAPI** serves dashboard + API on `$PORT`, bound to `0.0.0.0`
- **Scheduler** runs in a daemon thread inside the FastAPI process (adapted from the existing blocking `schedule` loop)
- **Backtester** triggered via new API endpoint, runs as FastAPI BackgroundTask
- **SQLite WAL** on a Railway Volume mounted at `/data`

Why single process: SQLite doesn't support concurrent writers across processes. Everything must share one process to avoid DB locks.

---

## Phase 1: Code Changes (7 files to modify)

### 1.1 — `config/loader.py`
**Problem:** No env var support. `PROMPTS_DIR = Path("prompts")` is CWD-relative.
**Change:**
- Add env var override layer: after loading config.yaml, check `os.environ` for `DB_PATH`, `LOG_DIR`, `DATA_DIR`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, `FINNHUB_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
- Env vars take precedence over yaml values
- Fix `PROMPTS_DIR` to resolve relative to the module file: `Path(__file__).parent.parent / "prompts"`
- Override must happen inside `load_config()` BEFORE `lru_cache` freezes the result — so the function loads yaml first, then overlays env vars, then returns the merged dict

### 1.2 — `db/db.py`
**Problem:** `_DEFAULT_DB_PATH = Path("db/trading.db")` is CWD-relative. Works only if CWD is project root.
**Change:**
- Check `os.environ.get("DB_PATH")` first, fall back to current default
- This is the single source of truth for DB location — all callers go through db.py functions

### 1.3 — `evaluation/baseline_eval.py` and `evaluation/trader_eval.py`
**Problem:** These call `sqlite3.connect()` directly, bypassing db.py. If DB_PATH is overridden via env var, these modules won't know.
**Change:**
- Import the DB path from db.py instead of hardcoding it
- Or: import and use db.py's connection function
- This ensures all DB access respects the env var override

### 1.4 — `utils/json_logger.py`
**Problem:** Log dir comes from config `cfg["logging"]["log_dir"]` which resolves to `"logs"` — CWD-relative.
**Change:**
- Check `os.environ.get("LOG_DIR")` first, fall back to config value

### 1.5 — `pipeline/pipeline.py` and `agents/fundamentals_analyst.py`
**Problem:** Data directories (`data/ohlcv`, `data/news`, `data/fundamentals`) are CWD-relative Path literals.
**Change:**
- Check `os.environ.get("DATA_DIR")` and derive subdirectories from it
- Fall back to current CWD-relative paths for local development
- Ensure `mkdir(parents=True, exist_ok=True)` before first write to each data directory

### 1.6 — `dashboard/main.py`
**Problem:** No `init_db()` call. No lightweight `/health`. No backtest API. No scheduler integration.
**Changes (4 additions):**

**a) Startup event:**
```python
@app.on_event("startup")
def on_startup():
    init_db()  # ensure DB + schema exist
    start_scheduler_thread()  # daemon thread for trading scheduler
```

**b) Lightweight health endpoint:**
```python
@app.get("/health")
def health():
    return {"status": "ok"}
```
(Keep existing `/api/health` for detailed health data. Railway hits `/health` for liveness checks.)

**c) Backtest API:**
```python
@app.post("/api/backtest/run")
async def run_backtest_api(request: BacktestRequest, bg: BackgroundTasks):
    if backtest_status["running"]:
        return {"error": "Backtest already running"}
    bg.add_task(execute_backtest, request)
    return {"status": "started"}

@app.get("/api/backtest/status")
def get_backtest_status():
    return backtest_status
```
(`run_backtest()` from `backtest/backtester.py` is already callable programmatically — returns a dict.)

**d) Import and call scheduler in daemon thread** (see 1.7)

### 1.7 — `scheduler/scheduler.py`
**Problem:** `start_scheduler()` has a blocking `while True: schedule.run_pending(); time.sleep(30)` loop. Cannot run in the FastAPI main thread.
**Change:**
- Add a wrapper function:
```python
def start_scheduler_thread():
    t = threading.Thread(target=start_scheduler, daemon=True, name="trading-scheduler")
    t.start()
    return t
```
- The daemon flag ensures the thread dies when the main process exits
- No changes to the existing `start_scheduler()` logic — it runs identically, just in a background thread
- Export `start_scheduler_thread` for dashboard/main.py to import

---

## Phase 2: New Files (4 files)

### 2.1 — `Dockerfile`
```dockerfile
FROM python:3.13-slim AS builder

# Compile TA-Lib 0.4.0 C library from source
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential wget \
    && wget -q http://prdownloads.sourceforge.net/ta-lib/ta-lib-0.4.0-src.tar.gz \
    && tar -xzf ta-lib-0.4.0-src.tar.gz \
    && cd ta-lib && ./configure --prefix=/usr/local && make -j$(nproc) && make install \
    && cd .. && rm -rf ta-lib ta-lib-0.4.0-src.tar.gz

FROM python:3.13-slim

COPY --from=builder /usr/local/lib/libta_lib* /usr/local/lib/
COPY --from=builder /usr/local/include/ta-lib /usr/local/include/ta-lib
RUN ldconfig

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -s /bin/bash trader
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /data/db /data/logs /data/cache /data/data/ohlcv /data/data/news /data/data/fundamentals
RUN chown -R trader:trader /app /data

USER trader

HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD curl -f http://localhost:${PORT:-8000}/health || exit 1

EXPOSE ${PORT:-8000}
CMD ["bash", "start.sh"]
```

Notes:
- `python:3.13-slim` — latest stable. 3.14 images may not be available on Docker Hub yet. If you're using 3.14-only syntax (unlikely), we'll need to check.
- `WORKDIR /app` is critical — all CWD-relative paths resolve from here
- TA-Lib 0.4.0 C library is the standard version compatible with Python TA-Lib >=0.4.28

### 2.2 — `start.sh`
```bash
#!/bin/bash
set -e

VOLUME="/data"
PORT="${PORT:-8000}"

# Ensure volume directories exist
mkdir -p "$VOLUME/db" "$VOLUME/logs" "$VOLUME/cache" \
         "$VOLUME/data/ohlcv" "$VOLUME/data/news" "$VOLUME/data/fundamentals"

# Export env vars for the app to pick up
export DB_PATH="$VOLUME/db/trading.db"
export LOG_DIR="$VOLUME/logs"
export CACHE_DIR="$VOLUME/cache"
export DATA_DIR="$VOLUME/data"

echo "[startup] DB: $DB_PATH"
echo "[startup] Data: $DATA_DIR"
echo "[startup] Port: $PORT"

# Initialize DB schema (idempotent)
python -c "from db.db import init_db; init_db()"

# Launch: uvicorn serves dashboard, scheduler starts in startup event
exec python -m uvicorn dashboard.main:app \
    --host 0.0.0.0 \
    --port "$PORT" \
    --workers 1 \
    --log-level info
```

Key differences from v1:
- Explicit `init_db()` call before uvicorn starts (belt and suspenders — dashboard startup also calls it)
- `--host 0.0.0.0` overrides the `127.0.0.1` in config.yaml
- `--workers 1` enforced — SQLite WAL requires single writer
- `DATA_DIR` exported as single root — app derives ohlcv/news/fundamentals from it

### 2.3 — `railway.toml`
```toml
[build]
dockerfilePath = "Dockerfile"

[deploy]
healthcheckPath = "/health"
healthcheckTimeout = 10
restartPolicyType = "ON_FAILURE"
restartPolicyMaxRetries = 5
```

### 2.4 — `.dockerignore`
```
.git
__pycache__
*.pyc
.env
.venv
venv
db/trading.db*
logs/
data/
*.parquet
.pytest_cache
htmlcov
.coverage
.agents/
.claude/
.cursor/
context/
tests/
ablation_results.json
```

---

## Phase 3: Cleanup

### 3.1 — Remove dead dependency
Remove `backtrader>=1.9.78` from `requirements.txt` — never imported anywhere.

### 3.2 — Secrets audit
Verify `config.yaml` does NOT contain API keys (they should only be in `.env` locally and Railway env vars in prod). If config.yaml has keys, either:
- Move them to `.env` and update loader.py to read from there
- Or ensure `.dockerignore` excludes config.yaml (but then the app can't read defaults)

Best approach: config.yaml has placeholder/empty values for secrets, real values come from env vars.

### 3.3 — Pin dependency versions
Current `requirements.txt` has unpinned versions. For Docker reproducibility, run:
```bash
pip freeze > requirements-lock.txt
```
Use `requirements-lock.txt` in Dockerfile. Keep `requirements.txt` as the human-readable loose version.

---

## Phase 4: Deploy and Verify

### 4.1 — Local Docker test
```bash
docker build -t trading .
docker run -p 8000:8000 \
  -e PORT=8000 \
  -e ANTHROPIC_API_KEY=test \
  -e GEMINI_API_KEY=test \
  -e ALPACA_API_KEY=test \
  -e ALPACA_SECRET_KEY=test \
  -v trading-data:/data \
  trading
```
Verify: `curl http://localhost:8000/health` returns 200.

### 4.2 — Railway deploy
1. Push to GitHub
2. Railway → New Project → GitHub repo
3. Add Volume → mount at `/data`
4. Set all env vars in Variables tab
5. Deploy

### 4.3 — Verification checklist
- [ ] `/health` returns `{"status": "ok"}`
- [ ] Dashboard loads at public URL
- [ ] `/api/health` returns detailed status
- [ ] Scheduler thread is alive (visible in `/api/health` or logs)
- [ ] `POST /api/backtest/run` starts a backtest
- [ ] `GET /api/backtest/status` shows progress/result
- [ ] Telegram notification fires (if configured)
- [ ] Redeploy → DB still has data (volume persistence test)
- [ ] `pytest tests/ -v` still passes locally (no regressions)

---

## Risks and Mitigations

| Risk | Severity | Mitigation |
|------|----------|------------|
| Scheduler daemon thread crashes silently | High | Add try/except in thread with Telegram alert on crash. Add scheduler heartbeat check to `/api/health`. |
| Backtest + paper trading contend for SQLite | Medium | WAL mode handles this for single-process. Backtest uses read-heavy + batch writes. Monitor for "database is locked" errors in logs. |
| RAM pressure during full backtest | Medium | Railway allows configuring instance size. Start with 1GB. Monitor. Scale if needed. |
| First deploy has no OHLCV cache — yfinance bootstrap takes 10+ min | Low | Acceptable for first run. Data persists on volume after that. Could pre-seed by uploading parquet files. |
| Python 3.13 vs local 3.14 mismatch | Low | Unlikely to matter — no 3.14-only syntax expected. If issues, switch to `python:3.14-rc-slim` or wait for stable 3.14 image. |
| No graceful shutdown on container stop | Medium | Add signal handler for SIGTERM: cancel in-flight LLM calls, flush DB writes. Phase 2 enhancement. |
| `lru_cache` on `load_config()` freezes config | Low | Env var overlay happens inside the function before return. Cache stores the merged result. Works correctly. |

---

## Open Questions for Cursor Agent (final feasibility check)

1. Does `start_scheduler()` import or call any module that triggers `load_config()` at import time? If so, the lru_cache could freeze before env vars are set in `start.sh`. We need to confirm the import chain.

2. Is there any Python 3.14-specific syntax in the codebase (e.g., `type` statements, new pattern matching features) that would fail on 3.13?

3. The `utils/llm_cache.py` has `Path("prompts")` at line 21 — is this also CWD-relative and does it need the same fix as `config/loader.py`?

4. Does `run_backtest()` in `backtest/backtester.py` use any global mutable state that would conflict with the scheduler running simultaneously in another thread? (e.g., shared connection pools, global variables)

5. Are there any file locks or `fcntl`/`msvcrt` calls that would behave differently on Linux vs Windows?

6. The config.yaml has `host: "127.0.0.1"` — does the FastAPI app read this and pass it to uvicorn programmatically, or is it only used when running `python dashboard/main.py` directly? (If the latter, our `start.sh` uvicorn command with `--host 0.0.0.0` overrides it correctly.)

7. What is the actual structure of secrets in config.yaml — are API keys stored there, or in .env, or both?
