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

# Bootstrap OHLCV data if cache is empty (first deploy)
if [ -z "$(ls -A "$VOLUME/data/ohlcv/" 2>/dev/null)" ]; then
    echo "[startup] No OHLCV cache found — bootstrapping price data..."
    python -c "
from pipeline.pipeline import fetch_ohlcv
from config.loader import load_config
cfg = load_config()
tickers = cfg['universe']['tickers']
fetch_ohlcv(tickers, '2024-01-01', '2026-12-31')
print('[startup] OHLCV bootstrap complete')
" || echo "[startup] OHLCV bootstrap failed (non-fatal) — scheduler will retry"
fi

# Launch: uvicorn serves dashboard, scheduler starts in startup event
exec python -m uvicorn dashboard.main:app \
    --host 0.0.0.0 \
    --port "$PORT" \
    --workers 1 \
    --log-level info
