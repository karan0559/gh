# InsightPilot: one container serving the API, the web page and the mock mail service.
# sales.db is generated at build time (seed 42), so the image always carries the data the tests and evaluation use.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY data/ data/
COPY tools/ tools/
COPY agent/ agent/
COPY api/ api/
COPY enterprise_mock/ enterprise_mock/
COPY eval/ eval/
COPY ui/ ui/

# Build the dataset, then make the code and data read-only for the runtime user. Only var/ is writable.
RUN python -m data.generate --db data/sales.db --truth /tmp/ground_truth.json \
    && useradd --create-home --uid 10001 app \
    && mkdir -p var \
    && chown app:app var

USER app
ENV INSIGHTPILOT_DB=/app/data/sales.db \
    INSIGHTPILOT_APP_DB=/app/var/app.db \
    INSIGHTPILOT_CHECKPOINT_DB=/app/var/checkpoints.db \
    INSIGHTPILOT_LLM_CACHE=/app/var/llm_cache \
    PORT=8000
VOLUME ["/app/var"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/api/health', timeout=4)"

CMD ["sh", "-c", "exec python -m uvicorn api.app:app --host 0.0.0.0 --port ${PORT}"]
