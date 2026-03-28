FROM python:3.13-slim AS builder

# Compile TA-Lib 0.4.0 C library from source
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential wget \
    && wget -q http://prdownloads.sourceforge.net/ta-lib/ta-lib-0.4.0-src.tar.gz \
    && tar -xzf ta-lib-0.4.0-src.tar.gz \
    && cd ta-lib && ./configure --prefix=/usr/local && make && make install \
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

RUN chmod +x start.sh \
    && mkdir -p /data/db /data/logs /data/cache /data/data/ohlcv /data/data/news /data/data/fundamentals
RUN chown -R trader:trader /app /data

USER trader

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -f http://localhost:${PORT:-8000}/health || exit 1

EXPOSE ${PORT:-8000}
CMD ["bash", "start.sh"]
