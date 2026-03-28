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
# OHLCV bootstrap runs in background thread (see dashboard/main.py on_startup)
exec python -m uvicorn dashboard.main:app \
    --host 0.0.0.0 \
    --port "$PORT" \
    --workers 1 \
    --log-level info
