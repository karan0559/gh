# InsightPilot: one container serving the API, the web page and the mock services.
# The build stage gets the Olist CSV files and builds data/olist.db; only that database reaches the runtime image.
#   Real data on Render:   add a Secret File named kaggle.json (Kaggle > Settings > API > Create New Token) to the
#                          service. It is mounted as a build secret for one RUN step and never stored in a layer.
#   Real data locally:     have the 9 files in ./dataset, or pass --secret id=kaggle_json,src=<path to kaggle.json>.
#   CI or a quick test:    docker build --build-arg DATASET_SOURCE=fixture .  (synthetic, no token)
# To update the base image: docker pull python:3.12-slim, then copy its digest here.
ARG PYTHON_IMAGE=python:3.12.16-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

# Build stage: install dependencies into a virtual environment, then fetch and load the dataset.
FROM ${PYTHON_IMAGE} AS build

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install -r requirements.txt \
    && /opt/venv/bin/pip uninstall -y pip

COPY data/__init__.py data/olist_fixture.py data/
COPY scripts/__init__.py scripts/load_real_data.py scripts/derive_real_data.py scripts/fetch_olist.py scripts/
# Local builds may carry the CSVs in ./dataset; a build from the repository has none (they are never committed).
# requirements.txt is listed so this COPY has a source even when ./dataset is absent.
COPY requirements.txt dataset* raw/

ARG DATASET_SOURCE=kaggle
# The Kaggle token is a build secret, never a build arg: Render mounts a secret file named kaggle.json here (its
# secret ID is kaggle_json), and it is never written to a layer. Locally:
#   docker build --secret id=kaggle_json,src=%USERPROFILE%\.kaggle\kaggle.json .
RUN --mount=type=secret,id=kaggle_json,dst=/run/secrets/kaggle.json \
    if [ "$DATASET_SOURCE" = "fixture" ]; then \
        /opt/venv/bin/python scripts/fetch_olist.py --out raw --fixture; \
    else \
        KAGGLE_CONFIG=/run/secrets/kaggle.json /opt/venv/bin/python scripts/fetch_olist.py --out raw; \
    fi \
    && /opt/venv/bin/python scripts/load_real_data.py --raw raw --db data/olist.db \
    && rm -rf raw

# Runtime stage: the web service and the loader used to build synthetic dispatch cases. No pip, raw data or eval code.
FROM ${PYTHON_IMAGE} AS runtime

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY --from=build /opt/venv /opt/venv
COPY --from=build /build/data/olist.db data/olist.db
COPY data/__init__.py data/dispatch_scenario.py data/imports.py data/olist_fixture.py data/
COPY data/glossary/ data/glossary/
COPY scripts/__init__.py scripts/check_monitor.py scripts/load_real_data.py scripts/derive_real_data.py scripts/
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
ENV INSIGHTPILOT_DB=/app/data/olist.db \
    INSIGHTPILOT_APP_DB=/app/var/app.db \
    INSIGHTPILOT_CHECKPOINT_DB=/app/var/checkpoints.db \
    INSIGHTPILOT_LLM_CACHE=/app/var/llm_cache \
    PORT=8000
VOLUME ["/app/var"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/ready', timeout=4)"

CMD ["sh", "-c", "exec python -m uvicorn api.asgi:app --host 0.0.0.0 --port ${PORT}"]
