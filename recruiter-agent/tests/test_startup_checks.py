import pytest
from fastapi.testclient import TestClient
from google.auth.exceptions import DefaultCredentialsError
from google.genai import errors as genai_errors

from app import cv_rag, server, session_store, startup_checks
from app.memory import store as memory_store


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(startup_checks, "_gemini_cached", None)
    monkeypatch.setattr(session_store, "DB_PATH", str(tmp_path / "s.db"))
    monkeypatch.setattr(memory_store, "DEFAULT_DB_PATH", str(tmp_path / "m.db"))


def _gemini(monkeypatch, exc=None):
    calls = []

    class Models:
        def count_tokens(self, **kwargs):
            calls.append(kwargs)
            if exc:
                raise exc

    monkeypatch.setattr(cv_rag, "_try_configure_client", lambda: True)
    monkeypatch.setattr(cv_rag, "_client", type("C", (), {"models": Models()})())
    return calls


def _api_error(code):
    return genai_errors.APIError(code, {"error": {"message": "x", "status": "X"}})


@pytest.mark.parametrize("exc, expected", [
    (None, "ok"),
    (_api_error(403), "misconfigured"),
    (_api_error(429), "unavailable"),
    (_api_error(503), "unavailable"),
    (DefaultCredentialsError("none"), "misconfigured"),
    (TimeoutError("slow"), "unavailable"),
])
def test_gemini_status(monkeypatch, exc, expected):
    _gemini(monkeypatch, exc)
    assert startup_checks.check_gemini() == expected


def test_gemini_probe_is_cached(monkeypatch):
    calls = _gemini(monkeypatch)
    startup_checks.check_gemini()
    startup_checks.check_gemini()
    assert len(calls) == 1


def test_unwritable_database(monkeypatch, tmp_path):
    monkeypatch.setattr(session_store, "DB_PATH", str(tmp_path / "missing" / "s.db"))
    assert startup_checks.check_database() == "misconfigured"


def test_startup_aborts_on_cloud_run_only(monkeypatch):
    _gemini(monkeypatch, _api_error(403))
    monkeypatch.delenv("K_SERVICE", raising=False)
    startup_checks.enforce_startup_config()
    monkeypatch.setenv("K_SERVICE", "recruiter-agent")
    with pytest.raises(RuntimeError, match="STARTUP ABORTED: misconfigured gemini"):
        startup_checks.enforce_startup_config()


def test_temporary_outage_does_not_block_startup(monkeypatch):
    _gemini(monkeypatch, _api_error(503))
    monkeypatch.setenv("K_SERVICE", "recruiter-agent")
    startup_checks.enforce_startup_config()


def test_health_reports_degraded_without_details(monkeypatch):
    _gemini(monkeypatch, _api_error(403))
    r = TestClient(server.app).get("/health")
    assert r.status_code == 503
    assert r.json()["status"] == "degraded"
    assert r.json()["checks"] == {"database": "ok", "gemini": "misconfigured"}


def test_friendly_error_page(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "FRONTEND_DIR", tmp_path)  # no index.html -> RuntimeError
    client = TestClient(server.app, raise_server_exceptions=False)
    page = client.get("/", headers={"accept": "text/html"})
    assert page.status_code == 500 and "temporarily unavailable" in page.text
    api = client.get("/", headers={"accept": "application/json"})
    assert api.status_code == 500 and "temporarily unavailable" in api.json()["detail"]
