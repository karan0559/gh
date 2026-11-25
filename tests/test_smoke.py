"""The deployment smoke test, run against a local app so it is known to pass before it is pointed at a live URL."""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.app import create_app
from eval.smoke import Smoke
from tests.test_api import settings_for

KEYS = {"analyst": "a-private-key", "approver": "b-private-key"}


def test_the_smoke_test_passes_against_a_healthy_app(tmp_path, olist_db_path):
    settings = settings_for(tmp_path, olist_db_path).model_copy(
        update={"keys": KEYS, "demo_keys": False, "rate_limit_per_minute": 100_000}  # the test polls without sleeping
    )
    app = create_app(settings, provider=None, load_env=False)
    app.state.http_client_factory = lambda: TestClient(app)
    checks = Smoke(TestClient(app), KEYS["analyst"], KEYS["approver"], timeout_s=120, sleep=lambda _: None).run(
        use_llm=False
    )
    failed = {check.name: check.detail for check in checks if check.required and not check.passed}
    assert failed == {}
    assert any(check.name == "LLM configured" and not check.passed and not check.required for check in checks)
    assert len(checks) >= 18
