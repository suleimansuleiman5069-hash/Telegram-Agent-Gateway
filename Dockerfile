FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && playwright install --with-deps chromium
COPY src/ ./src/
COPY vendor/fire162-telegram-mcp/ ./vendor/fire162-telegram-mcp/
ENV PYTHONPATH=/app/src:/app/vendor/fire162-telegram-mcp
EXPOSE 8000
CMD ["uvicorn", "gateway:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
