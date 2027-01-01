FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 git ca-certificates \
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
USER app
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn gateway:app --host 0.0.0.0 --port \"\u0024{PORT:-8000}\" --no-access-log"]
