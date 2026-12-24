"""Regression: a criterion the recruiter adds must be kept, or refused out loud."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import agent, server, session_store, session_summary, voice
from app.models.state import State
from app.turn_state import drop_stale_transcripts
from app.utils.normalize import MAX_CRITERIA


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path):
    monkeypatch.setattr(session_store, "DB_PATH", str(tmp_path / "s.db"))
    monkeypatch.setattr(agent, "answer_from_cv", lambda s, m: {"reply": "CV ANSWER", "state": s})
    project = {"id": "p", "title": "P", "summary": "", "tags": [], "impact": []}
    monkeypatch.setattr(agent, "select_best_projects_for_role", lambda *a: [project, project])


def _state(*criteria):
    return State(role="AI Engineer", criteria=list(criteria))


@pytest.mark.parametrize("message, added", [
    ("add communication", ["communication"]),
    ("Add communication.", ["communication"]),
    ("also leadership", ["leadership"]),
    ("Leadership.", ["leadership"]),
    ("communication and leadership", ["communication", "leadership"]),
    ("please add Kubernetes as a criterion", ["kubernetes"]),
    ("can you also include CI/CD to the criteria", ["ci_cd"]),
    ("add one more: communication", ["communication"]),
    ("add developer experience", ["developer_experience"]),
    ("add certifications", ["certifications"]),
    ("add research and development", ["research_and_development"]),
])
def test_added_criterion_is_kept(message, added):
    state = _state("ownership")
    state.extra.update(projects=[{}, {}], deep_dive_index=2)
    reply = agent.agent_turn(state, message)["reply"]
    assert state.role == "AI Engineer"
    assert state.criteria == ["ownership", *added]
    assert reply.startswith("Added")
    assert "projects" not in state.extra  # shortlist is rebuilt


@pytest.mark.parametrize("message", [
    "next", "show next project", "ats", "add a summary", "What is his email?",
    "also what is his email?", "what certifications does he have?", "include his email",
])
def test_other_messages_do_not_add_criteria(message, monkeypatch):
    monkeypatch.setattr(agent, "generate_ats_summary_and_email", lambda *a: {"ats": "", "email": ""})
    state = _state("ownership")
    agent.agent_turn(state, message)
    assert state.criteria == ["ownership"]


def test_restating_a_role_still_switches():
    state = _state("ownership")
    agent.agent_turn(state, "data scientist")
    assert state.role == "Data Scientist" and state.criteria == []


def test_add_without_a_name_asks_and_duplicates_are_reported():
    state = _state("ownership")
    assert "Which criterion" in agent.agent_turn(state, "add another criterion")["reply"]
    assert "already on your list" in agent.agent_turn(state, "add ownership")["reply"]
    assert state.criteria == ["ownership"]


@pytest.mark.parametrize("message, expected", [
    ("production RAG and ownership", ["production_rag", "ownership"]),
    ("end-to-end, low-latency", ["ownership", "low_latency"]),
    ("RAG, ownership, leadership, communication, and voice AI",
     ["production_rag", "ownership", "leadership", "communication", "voice_ai"]),
    ("add communication", ["communication"]),
])
def test_first_criteria_message(message, expected):
    state = _state()
    agent.agent_turn(state, message)
    assert state.criteria == expected


def test_full_list_names_what_was_left_out():
    state = _state(*[f"c{i}" for i in range(MAX_CRITERIA)])
    reply = agent.agent_turn(state, "add communication")["reply"]
    assert len(state.criteria) == MAX_CRITERIA
    assert "left out: **Communication**" in reply


def test_queued_criteria_survive_the_agent_speaking():
    async def run():
        queue = asyncio.Queue()
        for text in ("Ownership.", "next", "add Kubernetes", "summary"):
            queue.put_nowait(text)
        state = _state("production_rag")
        dropped = drop_stale_transcripts(queue, lambda t: agent.is_criteria_input(state, t))
        return dropped, [queue.get_nowait() for _ in range(queue.qsize())]

    assert asyncio.run(run()) == (1, ["Ownership.", "add Kubernetes", "summary"])


def test_chat_endpoint_keeps_the_criterion_across_turns():
    client = TestClient(server.app)
    state = None
    for message in ("AI engineer", "production RAG", "add communication", "add Kubernetes"):
        data = client.post("/chat", json={"session_id": "t", "message": message, "state": state}).json()
        state = data["state"]
    assert state["criteria"] == ["production_rag", "communication", "kubernetes"]
    # A page refresh loses the browser state; the server session has it.
    data = client.post("/chat", json={"session_id": "t", "message": "help"}).json()
    assert data["state"]["criteria"] == state["criteria"]


def test_visitors_without_an_id_do_not_share_a_session():
    client = TestClient(server.app)
    first = client.post("/chat", json={"message": "AI engineer"}).json()
    second = client.post("/chat", json={"message": "help"}).json()
    assert first["session_id"] != second["session_id"]
    assert second["state"]["role"] is None


def test_voice_session_keeps_criteria_spoken_while_the_agent_talks(monkeypatch):
    """Runs the real voice handler with Deepgram and TTS replaced."""
    handlers = {}

    class FakeDeepgram:
        def on(self, event, handler):
            handlers[event] = handler

        async def start(self, options):
            return True

        async def finish(self):
            pass

    connection = FakeDeepgram()
    listen = SimpleNamespace(asyncwebsocket=SimpleNamespace(v=lambda _: connection))
    monkeypatch.setattr(voice, "DeepgramClient", lambda key: SimpleNamespace(listen=listen))
    monkeypatch.setattr(voice, "_get_deepgram_key", lambda: "fake")
    monkeypatch.setattr(session_summary, "generate_session_summary", lambda **kw: {})

    async def slow_tts(text, *args, **kwargs):
        await asyncio.sleep(0.05)
        return b"audio"

    monkeypatch.setattr(voice, "_tts_bytes", slow_tts)

    async def say(text):
        result = SimpleNamespace(
            channel=SimpleNamespace(alternatives=[SimpleNamespace(transcript=text)]),
            is_final=True, speech_final=True,
        )
        await handlers[voice.LiveTranscriptionEvents.Transcript](None, result)

    async def run():
        states, done = [], asyncio.Event()

        class FakeSocket:
            async def accept(self): ...
            async def close(self, code=1000): ...
            async def send_bytes(self, data): ...

            async def send_text(self, text):
                event = json.loads(text)
                if event["type"] == "ready":
                    # One sentence with pauses, faster than the agent can answer.
                    for part in ("AI engineer.", "Production rag.", "Ownership.", "And leadership."):
                        await say(part)
                if event["type"] == "reply":
                    states.append(event["state"])
                    if len(states) == 4:
                        done.set()

            async def receive(self):
                await asyncio.wait_for(done.wait(), 20)
                return {"type": "websocket.disconnect"}

        await voice.voice_handler(FakeSocket(), "voice-test")
        return states

    states = asyncio.run(run())
    assert states[-1]["criteria"] == ["production_rag", "ownership", "leadership"]
    assert "projects" not in states[-1]["extra"]
    assert session_store.load_session("voice-test").criteria == states[-1]["criteria"]
