"""Load test for the deterministic, no-LLM endpoints only. See ``loadtest/README.md``. Never point this at Render."""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from locust import HttpUser, between, events, task

ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
KEY = {"X-API-Key": os.environ.get("LOADTEST_KEY", "analyst-demo")}


@events.test_start.add_listener
def refuse_remote_hosts(environment, **_kwargs):
    if urlsplit(environment.host or "").hostname not in ALLOWED_HOSTS:
        raise SystemExit(f"Refusing to load-test {environment.host}: local hosts only.")


class ReadOnlyUser(HttpUser):
    wait_time = between(0.1, 0.5)

    @task(3)
    def health(self):
        self.client.get("/health")

    @task(1)
    def ready(self):
        self.client.get("/ready", name="/ready")

    @task(3)
    def config(self):
        self.client.get("/v1/config")

    @task(2)
    def stats(self):
        self.client.get("/v1/stats", headers=KEY)

    @task(2)
    def approvals(self):
        self.client.get("/v1/approvals", headers=KEY)
