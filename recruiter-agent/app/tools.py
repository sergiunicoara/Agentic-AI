# app/tools.py

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .utils.criteria_display import humanize_criteria
from .utils.normalize import VALID_CRITERIA


# ============================================================
# PORTFOLIO
#
# Curated by hand. Loading every Markdown file from GitHub once presented
# recording scripts and notes to recruiters as projects. Add new work here.
# ============================================================

STATIC_PROJECTS: List[Dict[str, Any]] = [
    {
        "id": "ai-engineering-toolkit",
        "title": "AI Engineering Workflow Toolkit",
        "summary": (
            "Production-grade CI/CD quality gate for AI-assisted codebases: every git diff runs "
            "through a deterministic tool pipeline (AST analysis, test coverage, dependency audit) "
            "before any LLM judgement fires. FastAPI backend with live WebSocket streaming, "
            "React dashboard with approve-rate stats and eval regression scores, and a "
            "multi-metric LLM judge that blocks merges if quality regresses."
        ),
        "impact": [
            "Enforces deterministic tool checks before LLM evaluation — eliminates hallucinated verdicts",
            "Real-time WebSocket streams pipeline results to dashboard as each stage completes",
            "Multi-metric judge scores faithfulness, relevancy, and factuality per review",
            "Approve-rate and regression trend charts visible across all PRs in the dashboard",
            "One-command deploy: Docker Compose brings up API, judge, and React frontend",
        ],
        "tags": [
            "agents", "llm", "evaluation", "observability", "ci-cd", "websocket",
            "production", "fastapi", "react", "python", "agentic",
        ],
        "link": "https://github.com/sergiunicoara/Agentic-AI/tree/main/AIEngineering%20workflow%20toolkit",
        "source_repo": "Agentic-AI",
    },
    {
        "id": "ai-native-data-platform",
        "title": "AI-Native Data Platform",
        "summary": (
            "Production-grade RAG platform scaffold demonstrating the engineering patterns used "
            "in real AI-native systems: multi-stage retrieval, multimodal ingestion, runtime "
            "reliability contracts, DSPy-optimized NL→SQL, and a full Prometheus + Grafana "
            "observability stack."
        ),
        "impact": [
            "Multi-stage retrieval pipeline: embedding → re-rank → NL→SQL with DSPy optimisation",
            "Multimodal ingestion handles text, tables, and images in a unified pipeline",
            "Runtime reliability contracts (SLOs) enforce retrieval quality at inference time",
            "Prometheus + Grafana observability stack: latency, recall, and error-rate dashboards",
            "Modular scaffold: swap vector store, LLM, or retriever without changing the pipeline contract",
        ],
        "tags": [
            "rag", "production_rag", "retrieval", "embeddings", "observability",
            "multimodal", "nlp", "production", "pipeline", "llm", "python",
        ],
        "link": "https://github.com/sergiunicoara/Agentic-AI/tree/main/ai-native-data-platform",
        "source_repo": "Agentic-AI",
    },
    {
        "id": "recruiter-agent:voice-pipeline",
        "title": "Production Voice AI Pipeline",
        "summary": (
            "Real-time voice agent on Cloud Run: Deepgram nova-2 STT over WebSocket → "
            "deterministic agentic orchestrator → Google Neural2-D TTS with sentence-level "
            "streaming. Continuous conversation loop with barge-in (RMS VAD), silence keepalive, "
            "and Redis session state (SQLite fallback). OTel-traced, critic agent (A2A), LLM-as-Judge "
            "evaluation harness, MCP tool endpoints, and CI golden dataset tests. "
            "~430ms measured agent+TTS time-to-first-audio."
        ),
        "impact": [
            "~430ms measured agent+TTS time-to-first-audio on Cloud Run (~600-730ms full voice turn incl. Deepgram STT endpointing)",
            "Barge-in via RMS VAD — user interrupts TTS mid-sentence instantly",
            "Silence keepalive prevents Deepgram timeout during TTS playback",
            "OTel span per voice turn: transcript len, reply len, session_id",
            "Critic agent can score replies on faithfulness, relevancy and factuality",
            "MCP tool endpoints enable agent-to-agent discovery and validation",
        ],
        "tags": [
            "voice", "stt", "tts", "deepgram", "websocket", "agentic", "production",
            "cloud-run", "low-latency", "low_latency", "streaming", "real-time",
            "observability", "rag", "voice_ai", "python",
        ],
        "link": "https://github.com/sergiunicoara/Agentic-AI/tree/main/recruiter-agent",
        "source_repo": "Agentic-AI",
    },
    {
        "id": "agent-observability:otel-dashboard",
        "title": "Agent Observability Dashboard (OTel + gRPC)",
        "summary": (
            "Full-stack observability platform for agentic workflows: FastAPI + gRPC backend, "
            "React/Recharts frontend, OTel Collector, Postgres audit log, Redis JWT revocation. "
            "Real-time event streaming via gRPC-Web → Envoy. RBAC, AuditLogMiddleware, "
            "and an SDK with AgentTracer context manager for any agentic span."
        ),
        "impact": [
            "Production-grade OTel instrumentation with OTLP export to collector",
            "Real-time dashboard streams latency metrics per agent turn",
            "SDK: AgentTracer wraps any agentic span — zero boilerplate for consumers",
            "Docker Compose one-command: collector + backend + frontend + Postgres + Redis",
            "RBAC (viewer/developer/admin) with JWT + Redis revocation",
        ],
        "tags": [
            "observability", "otel", "opentelemetry", "langsmith", "langfuse", "grpc",
            "real-time", "streaming", "production", "agents", "monitoring", "tracing",
            "evaluation", "fastapi", "python",
        ],
        "link": "https://github.com/sergiunicoara/Agentic-AI/tree/main/agent-observability",
        "source_repo": "Agentic-AI",
    },
    {
        "id": "graphrag:ragas-pipeline",
        "title": "GraphRAG Pipeline with RAGAS Evaluation",
        "summary": (
            "Production RAG pipeline with graph-augmented retrieval: embeddings, vector store, "
            "re-ranking, and a RAGAS evaluation harness. Achieves context_precision=1.0 and "
            "context_recall=1.0 on the golden test set. Automated CI gate blocks deploys if "
            "recall drops below threshold."
        ),
        "impact": [
            "context_precision = 1.0, context_recall = 1.0 on eval dataset",
            "Automated RAGAS CI gate: no deploy if recall regresses",
            "Graph-augmented retrieval outperforms naive cosine on multi-hop queries",
            "End-to-end: ingestion → chunking → embedding → retrieval → ranking → LLM response",
        ],
        "tags": [
            "rag", "production_rag", "retrieval", "embeddings", "ranking", "evaluation",
            "ragas", "production", "pipeline", "llm", "graphrag", "vector search",
        ],
        "link": "https://github.com/sergiunicoara/Agentic-AI",
        "source_repo": "Agentic-AI",
    },
    {
        "id": "Generative-AI:portfolio",
        "title": "End-to-End Generative AI Portfolio",
        "summary": (
            "Curated collection of generative AI projects in the Generative-AI repo, "
            "including RAG chatbots, vision + language apps, and API-integrated assistants."
        ),
        "impact": [
            "Demonstrates hands-on experience with multiple GenAI use cases",
            "Shows ability to structure a project portfolio clearly for recruiters",
            "Covers prompt engineering, evaluation, and practical deployment patterns",
        ],
        "tags": ["llm", "rag", "genai", "portfolio"],
        "link": "https://github.com/sergiunicoara/Generative-AI",
        "source_repo": "Generative-AI",
    },
    {
        "id": "Agentic-AI:systems",
        "title": "Agentic AI Systems",
        "summary": (
            "Experiments with agentic workflows, tools, and multi-step reasoning "
            "for building more autonomous AI systems."
        ),
        "impact": [
            "Shows understanding of modern agent patterns beyond single prompts",
            "Highlights tool-use, planning, and orchestration skills",
            "Aligns directly with 'agentic AI' course and recruiter agent project",
        ],
        "tags": ["agents", "llm", "tools", "orchestration"],
        "link": "https://github.com/sergiunicoara/Agentic-AI",
        "source_repo": "Agentic-AI",
    },
    {
        "id": "NLP:core",
        "title": "Natural Language Processing Pipelines",
        "summary": (
            "Collection of NLP projects in the Natural-language-processing-NLP repo, "
            "including classic text preprocessing, feature engineering, and modeling."
        ),
        "impact": [
            "Proves strong foundations in NLP beyond LLMs",
            "Shows comfort with tokenization, embeddings, and evaluation",
            "Useful to signal depth for roles that mix classic NLP with LLM work",
        ],
        "tags": ["nlp", "ml", "text"],
        "link": "https://github.com/sergiunicoara/Natural-language-processing-NLP",
        "source_repo": "Natural-language-processing-NLP",
    },
    {
        "id": "DeepLearning:experiments",
        "title": "Deep Learning Experiments",
        "summary": (
            "DeepLearning repo with neural network experiments, training loops, "
            "and model architectures."
        ),
        "impact": [
            "Shows ability to work with deep learning frameworks end-to-end",
            "Demonstrates experimentation mindset (trying architectures, tuning)",
            "Good signal for roles that care about DL fundamentals",
        ],
        "tags": ["deep-learning", "pytorch", "ml"],
        "link": "https://github.com/sergiunicoara/DeepLearning",
        "source_repo": "DeepLearning",
    },
    {
        "id": "ML-core:classic",
        "title": "Classic ML: Regression, Clustering & Dimensionality Reduction",
        "summary": (
            "Regression, Clustering, and Dimensionality-reduction repos combined: "
            "implementing fundamental ML techniques and visualizing results."
        ),
        "impact": [
            "Shows solid understanding of core ML algorithms",
            "Demonstrates ability to explain and visualize results",
            "Useful to prove fundamentals for ML Engineer roles",
        ],
        "tags": ["ml", "regression", "clustering", "dimensionality-reduction"],
        "link": "https://github.com/sergiunicoara",
        "source_repo": "multiple",
    },
]


def get_all_projects() -> List[Dict[str, Any]]:
    return STATIC_PROJECTS


# ============================================================
# EVIDENCE: what a project really says about a criterion
# ============================================================

_TAG_EVIDENCE = "part of this project's stack"
# Synonyms that are fine for reading a request but too loose to prove anything.
_NOT_EVIDENCE = {"end-to-end", "end to end", "audio", "leading", "fast response"}


def _criterion_pattern(criterion: str) -> "re.Pattern[str]":
    terms = {criterion, *VALID_CRITERIA.get(criterion, [])} - _NOT_EVIDENCE
    alternatives = "|".join(
        r"[\s_/-]*".join(re.escape(word) for word in re.split(r"[\s_/-]+", term) if word)
        for term in sorted(terms, key=len, reverse=True)
    )
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)


def project_evidence(project: Dict[str, Any], criterion: str) -> Optional[str]:
    """The project's own words on a criterion, or None if it says nothing."""
    pattern = _criterion_pattern(criterion)
    summary = re.split(r"(?<=[.!?])\s+", project.get("summary", ""))
    for text in [*(project.get("impact") or []), *summary]:
        if pattern.search(text):
            return text.strip()
    for tag in project.get("tags", []):
        if pattern.fullmatch(tag):
            return f"{_TAG_EVIDENCE} ({tag.replace('_', ' ')})"
    return None


def best_evidence(
    projects: List[Dict[str, Any]], criterion: str
) -> Optional[Tuple[str, str]]:
    """(evidence, project title) from the first project that shows a criterion."""
    found = [(project_evidence(p, criterion), p.get("title", "")) for p in projects]
    # A sentence says more than a tag, so tags come last.
    found = sorted((f for f in found if f[0]), key=lambda f: f[0].startswith(_TAG_EVIDENCE))
    return found[0] if found else None


def ask_sergiu_note(criteria: List[str]) -> str:
    """Names criteria no project shows, so none is silently ignored."""
    return (
        f"For **{', '.join(humanize_criteria(criteria))}**, it's best to ask Sergiu directly: "
        "these project notes don't cover it."
    )


# ============================================================
# SCORING LOGIC
# ============================================================

def score_project_for_role_and_criteria(
    project: Dict[str, Any],
    role: str,
    criteria: List[str],
) -> int:
    """+5 for each criterion the project shows, +1 for each role word in its title."""
    title = set(re.findall(r"\w+", project.get("title", "").lower()))
    return 5 * sum(project_evidence(project, c) is not None for c in criteria) + len(
        title & set(role.lower().split())
    )


# ============================================================
# SELECT BEST PROJECTS
# ============================================================

def select_best_projects_for_role(role: str, criteria: List[str]) -> List[Dict[str, Any]]:
    """
    Returns the top 2–3 relevant projects (full dicts) based on scoring.
    """
    projects = get_all_projects()
    scored = []

    for p in projects:
        relevance = score_project_for_role_and_criteria(p, role, criteria)
        scored.append((relevance, p))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = [p for score, p in scored if score > 0][:3]

    # If everything scored 0 (rare), just take 3 by default
    if not top:
        top = [p for _, p in scored[:3]]

    return top


# ============================================================
# ATS SUMMARY + RECRUITER EMAIL
# ============================================================

def generate_ats_summary_and_email(
    role: str,
    criteria: List[str],
    projects: List[Dict[str, Any]],
) -> Dict[str, str]:
    """
    Generates:
      - ATS-style summary text
      - Recruiter follow-up email draft
    using grounded project information.
    """
    crit_text = ", ".join(humanize_criteria(criteria)) or "the key requirements"
    projects_list_text = "\n".join(
        f"- {p.get('title', '(untitled)')} → {p.get('summary', '')}" for p in projects
    ) or "Projects list not available."

    # Only criteria a project really covers; nothing is claimed for the others.
    portfolio = [*projects, *(p for p in get_all_projects() if p not in projects)]
    evidence_lines = []
    not_covered = []
    for label, criterion in zip(humanize_criteria(criteria), criteria):
        found = best_evidence(portfolio, criterion)
        if found:
            evidence_lines.append(f"- {label}: {found[0]} ({found[1]})")
        else:
            not_covered.append(criterion)
    evidence_text = (
        "What his projects show for your criteria:\n" + "\n".join(evidence_lines) + "\n\n"
        if evidence_lines
        else ""
    )

    ats_text = (
        f"Role: {role}\n"
        f"Key criteria: {crit_text}\n\n"
        f"Candidate: Sergiu\n\n"
        f"{evidence_text}"
        f"{ask_sergiu_note(not_covered) + chr(10) * 2 if not_covered else ''}"
        f"Relevant projects:\n"
        f"{projects_list_text}\n\n"
        f"Portfolio: GitHub user 'sergiunicoara', covering agents, RAG, NLP and classic ML.\n"
    )

    email_text = (
        f"Hi,\n\n"
        f"I looked at Sergiu's profile for the {role} opening.\n\n"
        f"{evidence_text}"
        f"Relevant projects:\n"
        f"{projects_list_text}\n\n"
        f"All projects are available on GitHub under the username 'sergiunicoara'.\n\n"
        f"I suggest an interview to go through these projects with him.\n\n"
        f"Best,\n"
        f"Your AI recruiter agent"
    )

    return {
        "ats": ats_text,
        "email": email_text,
    }
