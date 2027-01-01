FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 git ca-certificates gosu \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps chromium
COPY src/ ./src/
RUN git clone --filter=blob:none https://github.com/Fire162/telegram-mcp.git /tmp/fire162-telegram-mcp \
    && git -C /tmp/fire162-telegram-mcp checkout --detach 1b09cc673a5bfd8616dd631751baeef18090e224 \
    && mkdir -p vendor/fire162-telegram-mcp \
    && cp -a /tmp/fire162-telegram-mcp/. vendor/fire162-telegram-mcp/ \
    && rm -rf vendor/fire162-telegram-mcp/.git /tmp/fire162-telegram-mcp
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid 10001 --create-home app \
    && mkdir -p /data /ms-playwright \
    && chown -R app:app /app /data /ms-playwright
ENV PYTHONPATH=/app/src:/app/vendor/fire162-telegram-mcp
EXPOSE 8000
# Railway mounts persistent volumes after image build, so image-time chown alone
# cannot fix ownership of /data. Repair only the mounted data directory and its
# top-level state files at startup, then drop privileges before starting the app.
CMD ["sh", "-c", "chown app:app /data && chmod 700 /data && find /data -maxdepth 1 -type f -exec chown app:app {} + && find /data -maxdepth 1 -type f -exec chmod 600 {} + && exec gosu app uvicorn gateway:app --host 0.0.0.0 --port \"\u0024{PORT:-8000}\" --no-access-log"]
