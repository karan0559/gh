"""C4: /health, /ready and refusing to start on an invalid configuration."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

import api.app as api_app
from agent.llm import provider_from_env
from api.app import config_problems, create_app, settings_from_env, startup_app
from tests.test_api import settings_for

LLM_ENV = {"GROQ_API_KEY": "not-a-real-key", "GROQ_MODEL_MAIN": "m", "GROQ_MODEL_FAST": "f"}


def client_with(tmp_path, db_path, llm: bool = True) -> TestClient:
    provider = provider_from_env(LLM_ENV, cache_dir=None) if llm else None
    return TestClient(create_app(settings_for(tmp_path, db_path), provider=provider, load_env=False))


def test_health_only_says_the_process_is_alive(tmp_path):
    client = client_with(tmp_path, tmp_path / "missing.db", llm=False)
    response = client.get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "alive"})


def test_ready_when_everything_is_in_place(tmp_path, olist_db_path):
    response = client_with(tmp_path, olist_db_path).get("/ready")
    assert response.status_code == 200
    assert response.json() == {
        "ready": True,
        "checks": {"sales_db_readable": True, "app_db_writable": True, "llm_key_configured": True},
    }


def test_not_ready_without_a_readable_sales_db(tmp_path):
    response = client_with(tmp_path, tmp_path / "missing.db").get("/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["sales_db_readable"] is False


def test_not_ready_when_sales_db_is_not_a_database(tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_text("this is not sqlite", encoding="utf-8")
    response = client_with(tmp_path, bad).get("/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["sales_db_readable"] is False


def test_not_ready_when_sales_db_lacks_the_analytics_tables(tmp_path):
    db_path = tmp_path / "raw.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("CREATE TABLE orders (order_id TEXT)")
    connection.close()
    response = client_with(tmp_path, db_path).get("/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["sales_db_readable"] is False


def test_not_ready_when_app_db_is_not_writable(tmp_path, olist_db_path):
    client = client_with(tmp_path, olist_db_path)
    client.app.state.store.path = tmp_path  # a directory cannot be opened as a database
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["app_db_writable"] is False


def test_ready_for_fixed_plan_without_an_llm_key(tmp_path, olist_db_path):
    response = client_with(tmp_path, olist_db_path, llm=False).get("/ready")
    assert (response.status_code, response.json()["ready"]) == (200, True)
    assert response.json()["checks"]["llm_key_configured"] is False


def problems(tmp_path, db_path, env):
    return " ".join(config_problems(settings_for(tmp_path, db_path), env))


def test_a_valid_configuration_has_no_problems(tmp_path, olist_db_path):
    env = {"INSIGHTPILOT_ANALYST_KEY": "a", "INSIGHTPILOT_APPROVER_KEY": "b", **LLM_ENV}
    assert config_problems(settings_for(tmp_path, olist_db_path).model_copy(update={"demo_keys": False}), env) == []


def test_only_one_role_key_is_invalid(tmp_path, olist_db_path):
    assert "Set both" in problems(tmp_path, olist_db_path, {"INSIGHTPILOT_ANALYST_KEY": "a"})


def test_identical_role_keys_are_invalid(tmp_path, olist_db_path):
    env = {"INSIGHTPILOT_ANALYST_KEY": "same", "INSIGHTPILOT_APPROVER_KEY": "same"}
    assert "must be different" in problems(tmp_path, olist_db_path, env)


def test_demo_keys_are_refused_on_render(tmp_path, olist_db_path):
    assert "Demo keys are not allowed" in problems(tmp_path, olist_db_path, {"RENDER": "true"})


def test_a_missing_database_is_invalid(tmp_path):
    assert "python scripts/load_real_data.py" in problems(tmp_path, tmp_path / "none.db", {})


def test_an_llm_key_without_models_is_invalid(tmp_path, olist_db_path):
    assert "LLM configuration" in problems(tmp_path, olist_db_path, {"GROQ_API_KEY": "x"})


@pytest.fixture()
def clean_startup(monkeypatch):
    monkeypatch.setattr(api_app, "load_dotenv", lambda: None)
    monkeypatch.setattr(api_app, "configure_logging", lambda: None)
    for name in ("INSIGHTPILOT_ANALYST_KEY", "INSIGHTPILOT_APPROVER_KEY", "GROQ_API_KEY", "GEMINI_API_KEY", "RENDER"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_startup_stops_with_a_clear_message(clean_startup, tmp_path):
    clean_startup.setenv("INSIGHTPILOT_DB", str(tmp_path / "none.db"))
    clean_startup.setenv("INSIGHTPILOT_ANALYST_KEY", "only-one")
    with pytest.raises(SystemExit) as stopped:
        startup_app()
    message = str(stopped.value)
    assert "cannot start" in message and "Set both" in message and "python scripts/load_real_data.py" in message


def test_startup_rejects_a_bad_number(clean_startup):
    clean_startup.setenv("INSIGHTPILOT_RATE_LIMIT_PER_MINUTE", "lots")
    with pytest.raises(SystemExit, match="rate_limit_per_minute"):
        startup_app()


def test_startup_builds_the_app_when_valid(clean_startup, tmp_path, olist_db_path):
    clean_startup.setenv("INSIGHTPILOT_DB", str(olist_db_path))
    clean_startup.setenv("INSIGHTPILOT_APP_DB", str(tmp_path / "app.db"))
    clean_startup.setenv("INSIGHTPILOT_CHECKPOINT_DB", str(tmp_path / "checkpoints.db"))
    assert TestClient(startup_app()).get("/health").status_code == 200


def test_importing_the_module_does_not_build_an_app():
    assert not hasattr(api_app, "app")


def test_settings_read_optional_limits(clean_startup):
    clean_startup.setenv("INSIGHTPILOT_RUN_LIMIT_PER_MINUTE", "3")
    assert settings_from_env().run_limit_per_minute == 3
