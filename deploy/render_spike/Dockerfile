# Throwaway M2 deploy test. Build from the repo root:
#   docker build -f deploy/render_spike/Dockerfile -t insightpilot-spike .
FROM python:3.12-slim

WORKDIR /app

COPY deploy/render_spike/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY data/ data/
COPY tools/ tools/
COPY deploy/render_spike/app.py app.py

# Build the database into the image: Render's free filesystem is ephemeral and its CPU is small.
RUN python -m data.generate --db data/sales.db

# Run as a non-root user. /app stays owned by root, so the database directory is not writable.
RUN useradd --create-home spike
USER spike

ENV PORT=10000
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT}"]
