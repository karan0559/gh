# InsightPilot: one container serving the API, the web page and the mock mail service.
# sales.db is generated at build time (seed 42), so the image always carries the data the tests and evaluation use.
# To update the base image: docker pull python:3.12-slim, then copy its digest here.
ARG PYTHON_IMAGE=python:3.12.16-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

# Build stage: install dependencies into a virtual environment and generate the dataset.
FROM ${PYTHON_IMAGE} AS build

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install -r requirements.txt \
    && /opt/venv/bin/pip uninstall -y pip

COPY data/ data/
RUN /opt/venv/bin/python -m data.generate --db data/sales.db --truth /tmp/ground_truth.json

# Runtime stage: only what the service needs. No pip, generator or evaluation code.
FROM ${PYTHON_IMAGE} AS runtime

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY --from=build /opt/venv /opt/venv
COPY --from=build /build/data/sales.db data/sales.db
COPY data/__init__.py data/config.py data/
COPY data/glossary/ data/glossary/
COPY tools/ tools/
COPY agent/ agent/
COPY api/ api/
COPY enterprise_mock/ enterprise_mock/
COPY ui/ ui/

# Code and data stay owned by root, so the runtime user cannot change them. Only var/ is writable.
RUN useradd --create-home --uid 10001 app \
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
