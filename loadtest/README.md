# Load test

Deterministic, no-LLM endpoints only: `/health`, `/ready`, `/v1/config`, `/v1/stats`, `/v1/approvals`. The locustfile refuses any host except `127.0.0.1` and `localhost`. Never load-test the LLM path or Render's free tier.

## How it was run (11 Nov 2026)

Locust is installed in its own virtual environment, so it cannot change the project's dependencies.

```bash
python -m venv .locust && .locust/Scripts/pip install locust      # Locust 2.47.0

# Server: a dummy LLM key so /ready passes (no run is started, so no LLM call is made),
# and a raised per-key limit so the test measures the server, not the 429 limiter.
GROQ_API_KEY=dummy-no-calls INSIGHTPILOT_RATE_LIMIT_PER_MINUTE=1000000 python -m uvicorn api.asgi:app --port 18003

.locust/Scripts/locust -f loadtest/locustfile.py --headless -u 10 -r 10 -t 2m --host http://127.0.0.1:18003 --csv u10
.locust/Scripts/locust -f loadtest/locustfile.py --headless -u 20 -r 20 -t 2m --host http://127.0.0.1:18003 --csv u20
```

**Machine:** laptop with a 12th Gen Intel Core i7-1255U (10 cores, 12 threads), 15.7 GB RAM, Windows 11 (build 26200). Server and Locust were on the same machine. The server was one uvicorn process on Python 3.13.2.

## Results

Each user waits 0.1 to 0.5 s between requests.

| Users | Requests | Errors | p50 | p95 | Throughput |
|---|---|---|---|---|---|
| 10 | 3,733 | 0 (0.00%) | 9 ms | 23 ms | 31.4 req/s |
| 20 | 7,485 | 0 (0.00%) | 11 ms | 29 ms | 63.0 req/s |

By endpoint at 20 users:

| Endpoint | p50 | p95 |
|---|---|---|
| `/health` | 9 ms | 23 ms |
| `/v1/config` | 9 ms | 23 ms |
| `/v1/stats` | 13 ms | 33 ms |
| `/v1/approvals` | 14 ms | 35 ms |
| `/ready` | 15 ms | 31 ms |

## What this does not show

- Throughput stayed below what the server can do, because each user pauses between requests. This is not a saturation test.
- It covers no agent runs. One worker thread runs agent requests one at a time, so their throughput is limited by design, and LLM runs by Groq's quota.
- A laptop is not Render. The free tier has 0.15 CPU, so expect far slower responses there.
