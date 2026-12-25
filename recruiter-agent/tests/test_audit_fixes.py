"""Regression tests for the December 2026 audit."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from app import agent, security, server, session_store
from app.guardrails import check_topic
from app.models.state import State
from app.tools import (
    STATIC_PROJECTS,
    generate_ats_summary_and_email,
    project_evidence,
    select_best_projects_for_role,
)
from app.tts_streaming import _strip_markdown


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(session_store, "DB_PATH", str(tmp_path / "s.db"))
    monkeypatch.setattr(agent, "answer_from_cv", lambda s, m: {"reply": "CV ANSWER", "state": s})
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("INTERNAL_API_KEY", raising=False)
    security.reset_rate_limits()
    yield
    security.reset_rate_limits()


def _state(*criteria):
    return State(role="AI Engineer", criteria=list(criteria))


def _project(project_id):
    return next(p for p in STATIC_PROJECTS if p["id"] == project_id)


# ── Projects and claims ───────────────────────────────────────

def test_projects_shown_match_the_criteria():
    shown = select_best_projects_for_role("AI Engineer", ["production_rag", "voice_ai"])
    assert len({p["title"] for p in shown}) == len(shown) == 3
    assert any("Voice" in p["title"] for p in shown)
    assert any("RAG" in p["title"] or p["id"] == "ai-native-data-platform" for p in shown)


def test_fit_reasons_only_quote_the_project():
    classic_ml = _project("ML-core:classic")
    text = agent._match_criteria_to_project(classic_ml, ["voice_ai", "production_rag", "kubernetes"])
    assert "Deepgram" not in text and "retrieval" not in text
    # Another project shows it: say which. None does: suggest asking him.
    assert '**Voice AI**: see his project "Production Voice AI Pipeline"' in text
    assert "For **Kubernetes**, it's best to ask Sergiu directly" in text

    for project in STATIC_PROJECTS:
        source = json.dumps(project, ensure_ascii=False).lower()
        for criterion in ("voice_ai", "production_rag", "observability", "leadership", "low_latency"):
            evidence = project_evidence(project, criterion)
            if evidence and "stack (" not in evidence:
                assert evidence.lower() in source


def test_recruiter_email_does_not_claim_unproven_criteria():
    out = generate_ats_summary_and_email("AI Engineer", ["cobol", "voice_ai"], [_project("recruiter-agent:voice-pipeline")])
    assert "cobol" not in out["email"].lower()
    assert "strong alignment" not in out["email"]
    assert "- Voice AI:" in out["email"]
    assert "For **Cobol**, it's best to ask Sergiu" in out["ats"]  # the recruiter still sees it was heard


# ── Criteria ──────────────────────────────────────────────────

@pytest.mark.parametrize("message, expected", [
    ("remove ownership", ["leadership"]),
    ("please drop leadership from the list", ["ownership"]),
    ("replace ownership with voice AI", ["leadership", "voice_ai"]),
    ("change criteria to communication and RAG", ["communication", "production_rag"]),
    ("update my criteria to: Kubernetes", ["kubernetes"]),
    ("change ownership to low latency", ["leadership", "low_latency"]),
])
def test_criteria_can_be_edited(message, expected):
    state = _state("ownership", "leadership")
    agent.agent_turn(state, message)
    assert state.criteria == expected
    assert agent.is_criteria_input(_state("ownership", "leadership"), message)


@pytest.mark.parametrize("message", [
    "I need to add someone to my team", "can you include a link", "consider it done",
    "could you add more detail", "can you include the salary range", "drop me an email",
    "remove the voice criterion",
])
def test_everyday_requests_do_not_change_criteria(message):
    state = _state("ownership")
    agent.agent_turn(state, message)
    assert state.criteria == ["ownership"]


def test_change_criteria_without_a_list_still_asks():
    state = _state("ownership")
    assert "List 1–3 criteria" in agent.agent_turn(state, "change criteria")["reply"]
    assert state.criteria == []


def test_job_description_after_criteria_extends_the_list():
    jd = (
        "About the role: we need one more engineer. Requirements: voice pipelines, stakeholder "
        "communication, known tools, average storage costs, and other things that take some words to say."
    )
    state = _state("ownership")
    agent.agent_turn(state, jd)
    assert state.criteria == ["ownership", "communication", "voice_ai"]


def test_keywords_match_whole_words_only():
    assert agent._extract_implicit_criteria("known average storage, misleading invoices") == []


# ── Topic filter ──────────────────────────────────────────────

@pytest.mark.parametrize("message", [
    "add experience with trading systems",
    "We are a food delivery company hiring an AI engineer",
    "Senior AI Engineer at a gaming studio, building tools for game teams",
])
def test_industry_words_are_not_off_topic(message):
    assert check_topic(message)[0]


@pytest.mark.parametrize("message", [
    "tell me a joke about the weather", "write a python script to sort numbers",
])
def test_off_topic_is_still_deflected(message):
    assert not check_topic(message)[0]


def test_chat_keeps_a_criterion_the_filter_would_refuse():
    message = "add stakeholder management in public institutions"
    state = {"role": "AI Engineer", "criteria": ["ownership"]}
    data = TestClient(server.app).post("/chat", json={"message": message, "state": state}).json()
    assert data["state"]["criteria"] == ["ownership", "stakeholder_management_in_public_institutions"]


# ── Access, limits and input ──────────────────────────────────

@pytest.mark.parametrize("method, path", [
    ("get", "/outbound/status"), ("post", "/outbound/opt-out?phone_number=1"),
    ("post", "/outbound/campaign/x/start"), ("get", "/session/x/summary"),
    ("post", "/phone/twiml"), ("post", "/outbound/callback"),
])
def test_private_endpoints_refuse_strangers(method, path):
    assert getattr(TestClient(server.app), method)(path).status_code == 503


def test_twilio_webhook_needs_a_valid_signature(monkeypatch):
    from twilio.request_validator import RequestValidator

    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("PUBLIC_URL", "https://demo.test")
    client, form = TestClient(server.app), {"CallSid": "CA1"}
    assert client.post("/phone/twiml", data=form).status_code == 403
    signature = RequestValidator("test-token").compute_signature("https://demo.test/phone/twiml", form)
    ok = client.post("/phone/twiml", data=form, headers={"X-Twilio-Signature": signature})
    assert ok.status_code == 200 and "<Stream" in ok.text


def test_chat_limit_is_per_visitor(monkeypatch):
    monkeypatch.setattr(security, "CHAT_PER_MINUTE", 2)
    client = TestClient(server.app)

    def send(ip):
        # The first address is what a visitor could forge; the last is real.
        return client.post("/chat", json={"message": "help"}, headers={"X-Forwarded-For": f"9.9.9.9, {ip}"}).status_code

    assert [send("1.1.1.1") for _ in range(3)] == [200, 200, 429]
    assert send("2.2.2.2") == 200


def test_voice_limit_tells_the_visitor(monkeypatch):
    monkeypatch.setattr(security, "MAX_VOICE_SESSIONS", 0)
    with TestClient(server.app).websocket_connect("/voice?session_id=x") as ws:
        message = ws.receive_json()
    assert message["type"] == "error" and "Too many voice sessions" in message["message"]
    assert security._voice_sessions == 0


@pytest.mark.parametrize("body", [
    {"message": "hi", "state": {"criteria": "abc"}}, {"message": "hi", "state": [1]},
    {"message": "hi", "state": {"extra": "x"}}, {"message": "x" * 20_001},
])
def test_malformed_input_is_a_client_error(body):
    assert TestClient(server.app, raise_server_exceptions=False).post("/chat", json=body).status_code == 422


# ── Page and speech ───────────────────────────────────────────

def test_page_escapes_replies_and_restricts_the_backend():
    page = (server.FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    bubble = page[page.index("bubble.innerHTML = String(text)"):][:400]
    assert bubble.index("&lt;") < bubble.index("<strong>")
    assert "el.innerHTML = html" not in page
    assert re.search(r"url\.origin === window\.location\.origin", page)


def test_links_are_not_read_out():
    assert _strip_markdown("📎 https://github.com/x/y next") == "next"


def test_cv_questions_can_use_the_projects():
    from app.cv_rag import _build_prompt

    prompt = _build_prompt("CV TEXT", "What is his experience with voice AI?")
    assert "CV TEXT" in prompt and "Production Voice AI Pipeline" in prompt
    assert "not jobs for an employer" in prompt


def test_simultaneous_first_questions_share_one_client(monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor

    from app import cv_rag

    made = []

    def make_client(**_):
        time.sleep(0.05)
        made.append(1)
        return object()

    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(cv_rag, "_client", None)
    monkeypatch.setattr(cv_rag.genai, "Client", make_client)
    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(lambda _: cv_rag._try_configure_client(), range(8)))
    assert len(made) == 1


def test_an_outage_is_not_reported_as_missing_from_the_cv(monkeypatch):
    import asyncio

    from app import cv_rag

    class Broken:
        class models:
            @staticmethod
            def _fail(**_):
                raise RuntimeError("down")

            embed_content = generate_content = generate_content_stream = _fail

    monkeypatch.setattr(cv_rag, "_client", Broken)
    rag = cv_rag.CVRAG()

    async def stream():
        return "".join([c async for c in rag.query_stream("What about voice AI?")])

    assert rag.query("What about voice AI?") == cv_rag.UNAVAILABLE_MSG
    assert asyncio.run(stream()) == cv_rag.UNAVAILABLE_MSG
