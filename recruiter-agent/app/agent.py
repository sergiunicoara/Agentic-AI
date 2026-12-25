# app/agent.py — Production Recruiter Tour Agent

from __future__ import annotations

import logging
from typing import AsyncGenerator, Dict, Any, List, Tuple, Optional
import re

logger = logging.getLogger(__name__)

from .models.state import State
from .tools import (
    ask_sergiu_note,
    best_evidence,
    get_all_projects,
    project_evidence,
    select_best_projects_for_role,
    generate_ats_summary_and_email,
)
from .utils.criteria_display import humanize_criteria
from .utils.normalize import MAX_CRITERIA, canonical_criterion, normalize_criteria
from .cv_rag import get_cv_rag  # <-- CV RAG integration

# Langfuse v4 — optional, degrades gracefully
try:
    from langfuse import observe, get_client as _lf_get_client
    _HAS_LANGFUSE = True
except ImportError:
    _HAS_LANGFUSE = False
    def observe(*a, **kw):          # type: ignore[misc]
        return lambda f: f
    def _lf_get_client():           # type: ignore[misc]
        return None


def _lf_update_span(**kwargs) -> None:
    if not _HAS_LANGFUSE:
        return
    try:
        lf = _lf_get_client()
        if lf:
            lf.update_current_span(**kwargs)
    except Exception:
        pass


# ------------------------------------------------------------
# Role extraction
# ------------------------------------------------------------

VALID_ROLES = [
    # Longer/more specific variants must come BEFORE shorter ones
    "lead ai engineer",
    "senior machine learning engineer",
    "senior ml engineer",
    "senior ai engineer",
    "senior llm engineer",
    "senior nlp engineer",
    "senior data scientist",
    "senior software engineer",
    "senior voice ai engineer",
    "voice ai engineer",
    "machine learning engineer",
    "ml engineer",
    "ai engineer",
    "llm engineer",
    "nlp engineer",
    "data scientist",
    "ml scientist",
    "ai researcher",
    "software engineer",
    "backend engineer",
    "full stack engineer",
    "devops engineer",
]

ROLE_ENDINGS = ["engineer", "scientist", "developer", "researcher"]


_ACRONYMS = {"ai", "ml", "llm", "nlp", "rag", "cv", "api", "sdk"}


def _title_preserve_acronyms(s: str) -> str:
    """Like str.title() but keeps known acronyms uppercase."""
    return " ".join(
        w.upper() if w.lower() in _ACRONYMS else w.capitalize()
        for w in s.split()
    )


def extract_role(text: str) -> Optional[str]:
    """
    Simple heuristic role extraction from free text / job description.
    No LLM, deterministic & cheap.
    """
    t = text.lower().strip()

    # direct matches first
    for r in VALID_ROLES:
        if r in t:
            return _title_preserve_acronyms(r)

    # generic "<something> engineer|scientist|developer|researcher"
    match = re.search(
        r"\b([a-z0-9 /+_-]+?(engineer|scientist|developer|researcher))\b",
        t,
    )
    if match:
        return _title_preserve_acronyms(match.group(1).strip())

    return None


# ------------------------------------------------------------
# Memory helpers (simple internal long-term memory)
# ------------------------------------------------------------

def remember(state: State, kind: str, payload: Dict[str, Any]) -> None:
    """
    Very lightweight "memory" mechanism.

    We store only structured, meaningful events – not raw chat.
    """
    state.memory.append(
        {
            "kind": kind,
            "payload": payload,
        }
    )


# ------------------------------------------------------------
# CV Q&A helpers (RAG questions)
# ------------------------------------------------------------

# Matched with WORD BOUNDARIES (see _CV_KEYWORD_RE), never as raw substrings.
# Substring matching here used to fire on "capa(city) planning",
# "cloud-(based) infrastructure", "(address) technical debt" and
# "(contact) center" — hijacking criteria collection into CV Q&A and
# stranding the conversation. Keep every entry safe under \b...\b:
#   - no bare "based"  (hyphen is a word boundary → "cloud-based" matches)
#   - no bare "contact" (→ "contact center")
#   - no bare "address" (almost always the verb in this domain)
CV_QUERY_KEYWORDS = [
    "phone",
    "contact details",
    "contact info",
    "contact number",
    "email",
    "e-mail",
    "certification",
    "certifications",
    "certificate",
    "certified",
    "education",
    "educational",
    "university",
    # NOTE: "location", "city", "country" and "degree" are deliberately NOT
    # keywords. Even word-bounded they fire on ordinary recruiter/JD prose
    # ("location-based services", "to a degree, yes"). Real questions about
    # them always carry a candidate reference ("what is his location?",
    # "where is he based?", "what degree does he have?") and are caught by
    # _CV_QUESTION_SHAPES instead.
    "based in",
    "years of experience",
    "how many years",
    "training",
    "trainings",
    "skillset",
    "tech stack",
    "technologies",
    "his skills",
    "his experience",
    "his background",
    "cv",
    "resume",
]

_CV_KEYWORD_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(k) for k in CV_QUERY_KEYWORDS) + r")\b",
    re.IGNORECASE,
)

# How the recruiter refers to the candidate.
_CANDIDATE_REF = r"(?:he|him|his|sergiu|the candidate|this candidate)"

# Natural question shapes about the candidate. The keyword list alone missed
# a whole class of ordinary phrasings — "Does he have experience with
# Kubernetes?", "Has he worked with RAG?", "Where did he study?" — which
# then fell through to role extraction and answered "I didn't catch the
# job role".
_CV_QUESTION_SHAPES = [
    # "does/has/can/is ... he ..."
    re.compile(
        r"\b(?:does|do|did|has|have|had|is|was|are|were|can|could|will|would|should)\s+"
        + _CANDIDATE_REF + r"\b",
        re.IGNORECASE,
    ),
    # "where/what/how ... he/his ..."
    re.compile(
        r"\b(?:where|what|when|which|how|who|why)\b[^?]*\b" + _CANDIDATE_REF + r"\b",
        re.IGNORECASE,
    ),
    # "tell me about him / his background"
    re.compile(r"\btell me about\s+" + _CANDIDATE_REF + r"\b", re.IGNORECASE),
    # "his <cv-ish noun>"
    re.compile(
        r"\b" + _CANDIDATE_REF + r"\s+(?:experience|background|skills?|education|"
        r"certifications?|degree|stack|role|roles|job|jobs)\b",
        re.IGNORECASE,
    ),
]

# If the message contains any of these it is a hiring request,
# not a CV question — even if it also contains a CV keyword.
_HIRING_MARKERS = [
    "i'm hiring",
    "im hiring",
    "we're hiring",
    "we are hiring",
    "looking for a",
    "looking for an",
    "i need a",
    "i need an",
    "hiring a",
    "hiring an",
    "searching for a",
    "i want a",
    "we want a",
    "we need a",
]


def _explicit_candidate_question(msg: str) -> bool:
    """
    True only for an actual interrogative *about the candidate*.

    Deliberately strict — it is used both to override the hiring-marker
    block and to decide whether a CV question may interrupt criteria
    collection, so a JD sentence like "must have 5 years of experience"
    must NOT qualify (no question mark, no candidate reference).
    """
    low = msg.lower()
    interrogative = (
        "?" in low
        or re.match(r"^\s*(?:what|where|when|which|how|who|why|does|do|did|is|was|has|have|can|could)\b", low)
        is not None
    )
    if not interrogative:
        return False
    return re.search(r"\b(?:he|him|his|sergiu)\b", low) is not None


def _looks_like_cv_question(msg: str) -> bool:
    """
    Heuristic to decide if the recruiter is asking something
    that should be answered from the CV (via RAG).

    Hiring requests like "I'm hiring a Senior ML Engineer with RAG experience"
    are excluded even if they contain CV keywords — UNLESS the same message
    also carries an explicit question about the candidate
    ("I'm hiring an ML engineer - what is his phone number?"), which used to
    be silently refused.
    """
    low = msg.lower()

    # Hiring requests take priority — never route these to CV RAG,
    # unless the message explicitly asks something about the candidate.
    if any(m in low for m in _HIRING_MARKERS) and not _explicit_candidate_question(low):
        return False

    if _CV_KEYWORD_RE.search(low):
        return True

    return any(p.search(low) for p in _CV_QUESTION_SHAPES)


def _awaiting_criteria(state: State) -> bool:
    """The agent has a role and has just asked for evaluation criteria."""
    return bool(state.role) and not state.criteria


_CV_ANSWER_PREFIX = "Here’s what I found in Sergiu’s CV and projects:\n\n"


def answer_from_cv(state: State, user_message: str) -> Optional[Dict[str, Any]]:
    """
    Try to answer recruiter question using CV-RAG.
    Returns a reply dict or None if something goes wrong.
    """
    try:
        rag = get_cv_rag()
        answer = rag.query(user_message)

        # log in lightweight memory so we can inspect later
        remember(
            state,
            "cv_rag_query",
            {"question": user_message, "answer": answer},
        )

        reply = (
            f"{_CV_ANSWER_PREFIX}"
            f"{answer}"
        )

        return {"reply": reply, "state": state}
    except Exception as e:
        remember(
            state,
            "cv_rag_error",
            {"question": user_message, "error": type(e).__name__},
        )
        return {
            "reply": (
                "CV Q&A is temporarily unavailable right now, "
                "but you can still explore projects and ATS summaries."
            ),
            "state": state,
        }


# ------------------------------------------------------------
# Project → explanation helpers
# ------------------------------------------------------------

def _match_criteria_to_project(project: Dict[str, Any], criteria: List[str]) -> str:
    """How a project meets the criteria, in the project's own words.

    Criteria it says nothing about are named, never backed by a made-up reason.
    """
    lines: List[str] = []
    not_covered: List[str] = []
    for label, criterion in zip(humanize_criteria(criteria), criteria):
        evidence = project_evidence(project, criterion)
        if evidence:
            lines.append(f"- **{label}**: {evidence}")
            continue
        elsewhere = best_evidence(get_all_projects(), criterion)
        if elsewhere:
            lines.append(f"- **{label}**: see his project \"{elsewhere[1]}\"")
        else:
            not_covered.append(criterion)
    if not_covered:
        lines.append(f"- {ask_sergiu_note(not_covered)}")
    return "\n".join(lines)


def format_project_deep_dive(
    project: Dict[str, Any],
    role: str,
    criteria: List[str],
    index: int,
    total: int,
) -> str:
    impacts_list = project.get("impact") or []
    if not isinstance(impacts_list, list):
        impacts_list = [str(impacts_list)]

    impacts = "\n".join(f"- {i}" for i in impacts_list)

    fit_text = _match_criteria_to_project(project, criteria)

    return (
        f"**Deep Dive {index+1} of {total}: {project['title']}**\n\n"
        f"**Target role:** {role}\n"
        f"**Evaluation criteria:** {', '.join(humanize_criteria(criteria))}\n\n"
        f"**What this project is about**\n"
        f"{project['summary']}\n\n"
        f"**Impact (concrete outcomes)**\n{impacts}\n\n"
        f"**How this matches your criteria**\n{fit_text}\n\n"
        f"📎 {project.get('link', '(link unavailable)')}\n\n"
        "Say **next** or **another** for the next project · **2** or **ats** for a summary.\n"
    )


# ------------------------------------------------------------
# Internal helpers
# ------------------------------------------------------------

def _get_projects_for_state(state: State) -> Tuple[List[Dict[str, Any]], int]:
    """
    Lazily compute project shortlist + deep-dive index
    using select_best_projects_for_role().
    Projects + index live in state.extra to avoid bloating the main schema.
    """
    projects: List[Dict[str, Any]] = state.extra.get("projects", [])
    deep_idx: int = state.extra.get("deep_dive_index", 0)

    if not state.role or not state.criteria:
        # shouldn't happen if called correctly
        return projects or get_all_projects(), deep_idx

    if not projects or len(projects) < 2:
        try:
            projects = select_best_projects_for_role(
                state.role,
                state.criteria,
            )
        except Exception:
            projects = []

        if not projects or len(projects) < 2:
            projects = get_all_projects()

        state.extra["projects"] = projects
        # Preserve index if it already exists — projects may have been stripped from
        # the client payload but the index survived the round-trip. Only reset on
        # a genuine first load (role/criteria just set, no prior index).
        if "deep_dive_index" not in state.extra:
            state.extra["deep_dive_index"] = 0
            deep_idx = 0

    return projects, deep_idx


def _is_job_description(msg: str) -> bool:
    """
    Very rough heuristic to detect pasted job descriptions.
    """
    words = msg.split()
    if len(words) < 20:
        return False
    # look for JD-ish words
    jd_markers = ["responsibilities", "requirements", "nice to have", "about the role"]
    low = msg.lower()
    return any(m in low for m in jd_markers) or len(words) > 40


_CRITERIA_KEYWORDS = {
    "production_rag": r"rag|retrieval|embeddings?|vector(?: \w+)?|graphrag",
    "leadership": r"leadership|lead|leads|leading|mentor(?:s|ing)?",
    "ownership": r"ownership|own|owns|end[- ]to[- ]end|shipped|ship",
    "communication": r"communication|stakeholders?",
    "deep_learning": r"transformers?|fine[- ]?tun(?:e|ing)|deep learning",
    "voice_ai": r"voice|stt|tts|speech|asr|deepgram|phonebot|voicebot|telephony|audio",
    "observability": r"observability|langsmith|langfuse|otel|opentelemetry|tracing|evaluation|evals",
    "low_latency": r"low[- ]latency|real[- ]?time|streaming|latency",
}


def _extract_implicit_criteria(msg: str) -> List[str]:
    """Known criteria mentioned in free text, as whole words ("own" is not in "known")."""
    return [
        criterion
        for criterion, words in _CRITERIA_KEYWORDS.items()
        if re.search(rf"\b(?:{words})\b", msg, re.IGNORECASE)
    ]


# Polite words before the actual request: "please add X", "can you also add X"
_FILLER = (
    r"^(?:(?:please|ok|okay|and|also|oh|yes|yeah|so|now|i|i'd|we|we'd|would|like|want|need|"
    r"to|can|could|you|let's|lets)[\s,]+)*"
)
_ADD_REQUEST_RE = re.compile(
    _FILLER + r"(add|include|consider)\b[\s:,-]*(.*)$", re.IGNORECASE | re.DOTALL
)
_REMOVE_RE = re.compile(
    _FILLER + r"(?:remove|delete|drop|forget|take (?:out|off))\b[\s:,-]*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_REPLACE_RE = re.compile(
    _FILLER + r"(?:replace|swap|change)\s+(.+?)\s+(?:with|for|to|by)\s+(.+)$",
    re.IGNORECASE | re.DOTALL,
)
# "change criteria", "update my criteria to X, Y"
_SET_CRITERIA_RE = re.compile(
    r"\b(?:change|update|set|switch)\s+(?:(?:the|my|our|your)\s+)?(?:evaluation\s+)?criteria\b"
    r"(?:\s*(?:to|:)\s*(.+))?",
    re.IGNORECASE | re.DOTALL,
)
_NAMES_CRITERIA_RE = re.compile(r"\b(?:criteri(?:on|a)|requirements?)\b", re.IGNORECASE)
# "add someone to my team", "include a link": requests, but not for a criterion
_NOT_A_CRITERION_RE = re.compile(
    r"\b(?:someone|somebody|anyone|it|this|that|these|those|me|my|us|them|more|about|"
    r"details?|info|information|links?|photos?|pictures?|examples?|salary|meeting|call|"
    r"calendar|shortlist|projects?)\b",
    re.IGNORECASE,
)
# "also X", "and X", "plus X"
_ALSO_RE = re.compile(r"^(?:(?:and|also|plus|oh)[\s,]+)+", re.IGNORECASE)
_ADD_LEAD_RE = re.compile(
    r"^(?:(?:one|another|a|an|the|new|more|extra|criterion|criteria|requirements?|called|is|are)"
    r"(?:[\s:,-]+|$))+",
    re.IGNORECASE,
)
_ADD_TAIL_RE = re.compile(
    r"[\s,]*\b(?:too|as well|also|please|(?:as|to|from|off|in)\s+(?:(?:a|an|the|my|our|your)\s+)?"
    r"(?:(?:new|another|extra)\s+)?(?:criterion|criteria|requirements?|list))$",
    re.IGNORECASE,
)
_NOT_CRITERIA = {"summary", "ats", "ats summary", "email", "project", "next project", "another project"}


def _split_criteria(text: str) -> List[str]:
    """Split "RAG, ownership and leadership" into separate criteria.

    "and" only splits next to a known criterion, so "research and development"
    stays whole.
    """
    items: List[str] = []
    for part in re.split(r"[,;\n]+", text):
        words = re.split(r"\s+(?:and|&|plus)\s+", part.strip(), flags=re.IGNORECASE)
        items.extend(words if any(canonical_criterion(w) for w in words) else [part])

    cleaned = []
    for item in items:
        item = re.sub(r"^(?:and|plus)\s+|\s+(?:and|plus)$", "", item.strip(" .:!?-*"), flags=re.IGNORECASE)
        if item and not item.isdigit() and item.lower() not in {"and", "plus"}:
            cleaned.append(item)
    return cleaned


def _strip_request_words(text: str) -> str:
    """"a new criterion: RAG to the list" -> "RAG"."""
    text = _ADD_LEAD_RE.sub("", text.strip())
    while _ADD_TAIL_RE.search(text):
        text = _ADD_TAIL_RE.sub("", text)
    return text


def _parse_added_criteria(msg: str) -> Optional[List[str]]:
    """Criteria the recruiter wants to add to the ones already set.

    Returns None when the message is not about adding criteria, and [] for a
    request that names none ("add another criterion"). Without an explicit
    "add", every item must be a known criterion. That covers voice, where a
    pause splits one list into several transcripts.
    """
    text = msg.strip().strip(".,!;:").strip()
    if _explicit_candidate_question(msg) or _is_job_description(msg):
        return None

    request = _ADD_REQUEST_RE.match(text)
    if not request:
        items = _split_criteria(_ALSO_RE.sub("", text))
        return items if items and all(canonical_criterion(i) for i in items) else None

    verb = request.group(1).lower()
    names_criteria = _NAMES_CRITERIA_RE.search(text) is not None
    rest = _strip_request_words(request.group(2))
    low = rest.lower()
    if not names_criteria and _NOT_A_CRITERION_RE.search(rest):
        return None
    if "?" in rest or low in _NOT_CRITERIA or any(r in low for r in VALID_ROLES):
        return None
    if re.search(r"\b(?:he|him|his|sergiu)\b", low):
        return None
    items = _split_criteria(rest)
    # "include" and "consider" are everyday words, so they need a clear criterion.
    if verb != "add" and not names_criteria and not all(canonical_criterion(i) for i in items):
        return None
    return items if all(len(i.split()) <= 6 for i in items) else None


def _parse_criteria_edit(state: State, msg: str) -> Optional[Tuple[List[str], List[str]]]:
    """(criteria to remove, items to add) for "remove X" or "replace X with Y".

    None when the message is something else; ([], []) when it asks to remove a
    criterion that is not on the list.
    """
    if not state.criteria or _explicit_candidate_question(msg) or _is_job_description(msg):
        return None
    text = msg.strip().strip(".,!?;:").strip()

    def on_list(part: str) -> List[str]:
        wanted = normalize_criteria(_split_criteria(_strip_request_words(part)), limit=100)
        return [c for c in wanted if c in state.criteria]

    replace = _REPLACE_RE.match(text)
    if replace and on_list(replace.group(1)):
        return on_list(replace.group(1)), _split_criteria(_strip_request_words(replace.group(2)))

    remove = _REMOVE_RE.match(text)
    if remove and (on_list(remove.group(1)) or _NAMES_CRITERIA_RE.search(text)):
        return on_list(remove.group(1)), []
    return None


def is_criteria_input(state: State, msg: str) -> bool:
    """True if skipping this message would lose a change to the criteria."""
    return (
        _awaiting_criteria(state)
        or bool(_parse_added_criteria(msg))
        or _parse_criteria_edit(state, msg) is not None
        or _SET_CRITERIA_RE.search(msg) is not None
    )


def _over_limit_note(names: List[str]) -> str:
    return (
        f"\n\n⚠️ I can track up to {MAX_CRITERIA} criteria, so I left out: "
        f"**{', '.join(humanize_criteria(names))}**. "
        "Say `change criteria` to start a new list."
    )


def _add_criteria(state: State, items: List[str]) -> Dict[str, Any]:
    if not items:
        return {
            "reply": "Sure. Which criterion should I add? For example: `add communication`.",
            "state": state,
        }

    before = list(state.criteria)
    wanted = before + [c for c in normalize_criteria(items, limit=100) if c not in before]
    state.criteria = wanted[: max(MAX_CRITERIA, len(before))]
    added = state.criteria[len(before):]
    left_out = wanted[len(state.criteria):]

    if added:
        remember(state, "add_criteria", {"added": added, "criteria": list(state.criteria)})
        # The project shortlist depends on the criteria, so rebuild it.
        state.extra.pop("projects", None)
        state.extra.pop("deep_dive_index", None)

    if added:
        head = f"Added **{', '.join(humanize_criteria(added))}**."
    elif left_out:
        head = "Your list is full."
    else:
        head = "That's already on your list."
    reply = f"{head} I'm now evaluating against: **{', '.join(humanize_criteria(state.criteria))}**."
    if left_out:
        reply += _over_limit_note(left_out)
    reply += "\n\nSay **next** for a project deep dive or **summary** for an ATS summary."
    return {"reply": reply, "state": state}


def _edit_criteria(state: State, remove: List[str], add: List[str]) -> Dict[str, Any]:
    if not remove:
        return {
            "reply": (
                "That isn't on your list. I'm evaluating against: "
                f"**{', '.join(humanize_criteria(state.criteria))}**."
            ),
            "state": state,
        }
    kept = [c for c in state.criteria if c not in remove]
    wanted = kept + [c for c in normalize_criteria(add, limit=100) if c not in kept]
    state.criteria, left_out = wanted[:MAX_CRITERIA], wanted[MAX_CRITERIA:]
    remember(state, "edit_criteria", {"removed": remove, "criteria": list(state.criteria)})
    state.extra.pop("projects", None)
    state.extra.pop("deep_dive_index", None)

    reply = f"Removed **{', '.join(humanize_criteria(remove))}**. "
    if state.criteria:
        reply += f"I'm now evaluating against: **{', '.join(humanize_criteria(state.criteria))}**."
    else:
        reply += "Your list is empty now. Which criteria should I use instead?"
    if left_out:
        reply += _over_limit_note(left_out)
    return {"reply": reply, "state": state}


def _set_criteria(state: State, raw_crit: List[str]) -> Dict[str, Any]:
    """Replace the whole list with what the recruiter named."""
    recognized, unrecognized = _split_recognized_unrecognized(raw_crit)
    if not recognized or len("".join(recognized)) < 3:
        return {
            "reply": (
                "Please provide criteria with a bit more detail "
                "(e.g. `production RAG`, `ownership`, `communication`)."
            ),
            "state": state,
        }

    left_out = recognized[MAX_CRITERIA:]
    state.criteria = recognized[:MAX_CRITERIA]
    state.extra.pop("projects", None)
    state.extra.pop("deep_dive_index", None)
    remember(
        state,
        "set_criteria",
        {"criteria": state.criteria, "raw": raw_crit, "extra_context": unrecognized},
    )
    reply = _format_criteria_confirmation(role=state.role, recognized=state.criteria)
    if left_out:
        reply += _over_limit_note(left_out)
    return {"reply": reply, "state": state}


def _routes_to_cv(state: State, msg: str) -> bool:
    """CV Q&A is available anytime, except that it must not swallow criteria.

    While awaiting criteria, only an explicit question about the candidate may
    interrupt; "add certifications" adds a criterion instead of asking one.
    """
    if not _looks_like_cv_question(msg) or _explicit_candidate_question(msg):
        return _looks_like_cv_question(msg)
    return not (state.role and is_criteria_input(state, msg))


def _split_recognized_unrecognized(raw_crit: List[str]) -> Tuple[List[str], List[str]]:
    """
    Normalize every criterion, and list which ones are not standard ones.

    Non-standard criteria are kept as slugs in the first list too.
    """
    recognized = normalize_criteria(raw_crit, limit=100)
    unrecognized = [raw for raw in raw_crit if not canonical_criterion(raw)]
    return recognized, unrecognized


def _format_criteria_confirmation(
    role: Optional[str],
    recognized: List[str],
) -> str:
    """Nicely formatted message after criteria parsing."""
    header_parts: List[str] = []
    if role:
        header_parts.append(f"for **{role}**")
    header = "Perfect — I’ll evaluate Sergiu’s fit"
    if header_parts:
        header += " " + " ".join(header_parts)
    header += " based on:\n"

    lines: List[str] = [header]

    if recognized:
        for c in recognized:
            # show canonical criteria nicely
            lines.append(f"- **{humanize_criteria([c])[0]}**")

    lines.append(
        "\nFrom here you can:\n"
        "1) Project deep dive — say **next** or **another** (or type `1`)\n"
        "2) ATS summary + recruiter email — say **summary** or **ats** (or type `2`)\n\n"
        "You can also paste a job description for additional context."
    )

    return "\n".join(lines)


# ------------------------------------------------------------
# Main agent logic
# ------------------------------------------------------------

@observe(name="agent_turn")
def agent_turn(state: State, user_message: str) -> Dict[str, Any]:
    """
    Core orchestrator: implements the role → criteria → project selection → ATS loop,
    plus CV Q&A (RAG over the CV).

    This function is intentionally deterministic (no direct LLM calls here) so it
    plays nicely with evaluation, trajectories, and CI tests. All LLM work happens
    in tools (Gemini, RAG, etc.).
    """
    msg = user_message.strip()
    # Deepgram punctuate:true appends periods ("Two." "Another.") — strip trailing
    # punctuation so short-command matching works regardless of STT punctuation.
    low = msg.lower().strip(".,!?;:").strip()

    # Langfuse: tag the span with session metadata
    _lf_update_span(
        input=user_message,
        metadata={"role": state.role, "criteria": state.criteria, "source": state.source},
    )

    # --------------------------------------------------------
    # Global commands
    # --------------------------------------------------------
    if low in ["reset", "start over", "restart"]:
        remember(
            state,
            "session_reset",
            {"previous_role": state.role, "previous_criteria": state.criteria},
        )
        state.role = None
        state.criteria = []
        state.extra.pop("projects", None)
        state.extra.pop("deep_dive_index", None)

        return {
            "reply": (
                "✅ Resetting the recruiter tour.\n\n"
                "What role are you hiring for?\n"
                "Examples: **Senior ML Engineer, AI Engineer, Data Scientist**."
            ),
            "state": state,
        }

    if "change role" in low:
        remember(
            state,
            "change_role",
            {"old_role": state.role},
        )
        state.role = None
        state.criteria = []
        state.extra.pop("projects", None)
        state.extra.pop("deep_dive_index", None)

        return {
            "reply": (
                "Sure — let's adjust the target role.\n\n"
                "What role are you hiring for now?"
            ),
            "state": state,
        }

    set_request = _SET_CRITERIA_RE.search(msg)
    if set_request and state.role and set_request.group(1):
        return _set_criteria(state, _split_criteria(set_request.group(1)))

    if set_request:
        remember(
            state,
            "change_criteria",
            {"old_criteria": state.criteria},
        )
        state.criteria = []
        state.extra.pop("projects", None)
        state.extra.pop("deep_dive_index", None)

        return {
            "reply": (
                "Got it — let's update your evaluation criteria.\n\n"
                "List 1–3 criteria (comma-separated), e.g.:\n"
                "- production RAG\n"
                "- ownership\n"
                "- leadership\n"
                "- communication"
            ),
            "state": state,
        }

    if low in ["help", "menu", "options"]:
        return {
            "reply": (
                "Here’s what I can do:\n\n"
                "1. **Project deep dives** – walk you through the most relevant projects.\n"
                "2. **ATS-style summary** – concise summary + recruiter follow-up email draft.\n"
                "3. **CV Q&A** – ask about phone number, certifications, skills, location, etc.\n\n"
                "You can say:\n"
                "- `1` or `another` → next project deep dive\n"
                "- `2` or `ats` → ATS summary\n"
                "- `what is his phone number?` → CV-based answer\n"
                "- `change role` / `change criteria` / `reset`"
            ),
            "state": state,
        }

    # --------------------------------------------------------
    # CV Q&A (RAG) — see _routes_to_cv for what it must not swallow
    # --------------------------------------------------------
    if _routes_to_cv(state, msg):
        rag_result = answer_from_cv(state, msg)
        if rag_result is not None:
            return rag_result
        # If something went wrong, we fall through to the usual logic.

    # --------------------------------------------------------
    # Recruiter auto-landing from GitHub / LinkedIn
    # --------------------------------------------------------
    if low == "recruiter_auto_start":
        return {
            "reply": (
                "👋 Welcome! What role are you hiring for?\n"
                "Examples: **Senior ML Engineer, AI Engineer, Data Scientist**."
            ),
            "state": state,
        }

    if state.source in ["linkedin", "github"] and state.role is None:
        return {
            "reply": (
                "👋 Welcome, and thanks for checking out Sergiu’s work.\n\n"
                "To tailor the tour, what role are you hiring for?\n"
                "Examples: **Senior ML Engineer, AI Engineer, Data Scientist**."
            ),
            "state": state,
        }

    # --------------------------------------------------------
    # 1. If we already have role + criteria → menu mode
    # --------------------------------------------------------
    if state.role and state.criteria:
        # Before role and menu matching: "add developer experience" is not a new
        # role, and "add one more: ownership" is not a request for more projects.
        edit = _parse_criteria_edit(state, msg)
        if edit is not None:
            return _edit_criteria(state, *edit)
        added = _parse_added_criteria(msg)
        if added is not None:
            return _add_criteria(state, added)

        # A JD often contains "more" or "one", so handle it before menu words.
        if _is_job_description(msg):
            remember(
                state,
                "job_description",
                {"text": msg, "role": state.role, "criteria": state.criteria},
            )
            from_jd = [c for c in _extract_implicit_criteria(msg) if c not in state.criteria]
            if from_jd:
                return _add_criteria(state, from_jd)
            return {
                "reply": (
                    "Thanks for the job description. It adds no new criteria that I recognise, "
                    f"so I'm still evaluating against "
                    f"**{', '.join(humanize_criteria(state.criteria))}**.\n\n"
                    "Say `add` and a criterion to extend the list, **next** for a project "
                    "deep dive or **summary** for an ATS summary."
                ),
                "state": state,
            }

        role = state.role
        criteria = state.criteria

        # If the user restates a role (e.g. "AI engineer") while already in a session,
        # treat it as wanting to start over with a new role — not a menu command.
        _NAV_WORDS = {"1", "one", "won", "deep", "dive", "another", "next", "more",
                      "yes", "y", "continue", "go", "show", "ok", "okay"}
        _ATS_WORDS = {"2", "two", "to", "too", "ats", "summary", "ats summary"}
        restated_role = extract_role(msg)
        if restated_role and low not in _NAV_WORDS and \
                low not in _ATS_WORDS and \
                not _is_job_description(msg) and not _looks_like_cv_question(msg):
            remember(state, "change_role", {"old_role": state.role})
            state.role = restated_role
            state.criteria = []
            state.extra.pop("projects", None)
            state.extra.pop("deep_dive_index", None)
            return {
                "reply": (
                    f"Switching to **{restated_role}**.\n\n"
                    "What are your top 1–3 evaluation criteria?\n"
                    "Examples: **production RAG, ownership, voice AI, communication**.\n\n"
                    "You can list them comma-separated."
                ),
                "state": state,
            }

        projects, deep_idx = _get_projects_for_state(state)

        # OPTION 1: deep dive / another / yes / next
        # Also match short phrases containing a nav word (e.g. "next one", "show next")
        _NAV = _NAV_WORDS | {"another"}
        _low_words = low.split()
        if low in _NAV or (len(_low_words) <= 6 and any(w in _NAV for w in _low_words)):
            total = len(projects)
            if total == 0:
                # ultra-defensive, should never happen
                projects = get_all_projects()
                total = len(projects)

            project = projects[deep_idx % total]

            reply = format_project_deep_dive(
                project=project,
                role=role,
                criteria=criteria,
                index=deep_idx % total,
                total=total,
            )

            # memory: recruiter looked at this project
            remember(
                state,
                "view_project",
                {"project_id": project.get("id"), "role": role, "criteria": criteria},
            )

            state.extra["deep_dive_index"] = (deep_idx + 1) % total

            return {"reply": reply, "state": state}

        # OPTION 2: ATS summary  ("to"/"too" are common STT substitutions for "two")
        if low in ["2", "two", "to", "too", "ats", "summary", "ats summary"]:
            # Ensure projects shortlist exists
            projects, _ = _get_projects_for_state(state)
            summaries = generate_ats_summary_and_email(role, criteria, projects)

            remember(
                state,
                "ats_requested",
                {"role": role, "criteria": criteria},
            )

            return {
                "reply": (
                    f"**ATS-ready summary for {role}**\n\n"
                    f"{summaries['ats']}\n\n"
                    "---\n\n"
                    f"**Recruiter email template**\n\n"
                    f"{summaries['email']}\n\n"
                    "You can reply with:\n"
                    "- `1` or `another` for project deep dives\n"
                    "- `change criteria` or `change role` to adjust focus"
                ),
                "state": state,
            }

        # default menu reminder
        return {
            "reply": (
                f"You're all set for a **{role}** search focusing on "
                f"**{', '.join(humanize_criteria(criteria))}**.\n\n"
                "You can:\n"
                "1) Project deep dive (`1`, `another`, `next`)\n"
                "2) ATS summary + email (`2`, `ats`)\n"
                "Say `add` and a criterion to extend your list, "
                "or paste a job description for extra context.\n\n"
                "At any point, you can also ask CV questions like:\n"
                "- `What is his phone number?`\n"
                "- `Which certifications does he have?`\n"
                "- `Where is he based?`"
            ),
            "state": state,
        }

    # --------------------------------------------------------
    # 2. ROLE DETECTION STAGE
    # --------------------------------------------------------
    if state.role is None:
        # try to detect role from plain sentence or JD snippet
        role = extract_role(msg)

        # if it looks like a JD but we couldn't detect role, ask explicitly
        if not role and _is_job_description(msg):
            remember(
                state,
                "job_description_no_role",
                {"text": msg},
            )
            return {
                "reply": (
                    "Thanks for the job description.\n"
                    "To tailor the tour, what **role title** are you hiring for?\n"
                    "Examples: **Senior ML Engineer, AI Engineer, Data Scientist**."
                ),
                "state": state,
            }

        if role:
            state.role = role
            remember(state, "set_role", {"role": role})

            # Strip the detected role from the message before looking for criteria —
            # otherwise role words ("lead", "senior") falsely trigger criteria ("leadership").
            msg_for_criteria = re.sub(re.escape(role), "", msg, flags=re.IGNORECASE).strip()
            implicit_criteria = _extract_implicit_criteria(msg_for_criteria)
            if implicit_criteria:
                state.criteria = implicit_criteria
                remember(
                    state,
                    "set_criteria",
                    {"criteria": implicit_criteria, "raw": implicit_criteria, "extra_context": []},
                )
                reply = _format_criteria_confirmation(
                    role=role,
                    recognized=implicit_criteria,
                )
                return {"reply": reply, "state": state}

            return {
                "reply": (
                    f"Great — targeting a **{role}** role.\n\n"
                    "What are your top 1–3 evaluation criteria?\n"
                    "Examples: **production RAG, ownership, leadership, communication**.\n\n"
                    "You can list them comma-separated."
                ),
                "state": state,
            }

        # Detect shortcut intents sent before a role is established
        _SHORTCUT_INTENTS = {"ats", "2", "two", "summary", "ats summary", "1", "one", "another", "next", "more"}
        if low.strip() in _SHORTCUT_INTENTS:
            intent_label = "ATS summary" if low.strip() in {"ats", "2", "two", "summary", "ats summary"} else "project deep dive"
            return {
                "reply": (
                    f"To generate the **{intent_label}** I need to know the target role first.\n\n"
                    "Please specify it (e.g. **Senior ML Engineer**, **AI Engineer**, **Data Scientist**)."
                ),
                "state": state,
            }

        return {
            "reply": (
                "I didn’t quite catch the job role.\n\n"
                "Please specify it explicitly (e.g. **Senior ML Engineer**, **AI Engineer**, **Data Scientist**)."
            ),
            "state": state,
        }

    # --------------------------------------------------------
    # 3. CRITERIA STAGE
    # --------------------------------------------------------
    if not state.criteria:
        # If recruiter pasted a JD here *after* giving role, derive criteria
        if _is_job_description(msg):
            crit = _extract_implicit_criteria(msg)
            if not crit:
                return {
                    "reply": (
                        "Thanks for the job description. I couldn't pick out criteria I know.\n\n"
                        "Which 1–3 matter most to you? You can list them comma-separated."
                    ),
                    "state": state,
                }
            state.criteria = crit
            remember(
                state,
                "set_criteria_from_jd",
                {"criteria": crit, "role": state.role, "jd": msg},
            )
            return {
                "reply": (
                    "Got it — based on this job description, I’ll focus on:\n"
                    f"**{', '.join(humanize_criteria(crit))}**.\n\n"
                    "You can reply with:\n"
                    "1) Project deep dive\n"
                    "2) ATS summary + email template\n\n"
                    "Or say `change criteria` if you’d like to tweak them."
                ),
                "state": state,
            }

        # reject pure numbers like "2"
        if msg.isdigit():
            return {
                "reply": (
                    "To set evaluation criteria, please use meaningful text such as:\n"
                    "• production RAG\n"
                    "• ownership\n"
                    "• leadership\n"
                    "• communication\n\n"
                    "You can list 1–3 criteria, comma-separated."
                ),
                "state": state,
            }

        raw_crit = _parse_added_criteria(msg)
        if raw_crit is None:
            raw_crit = _split_criteria(msg)
        return _set_criteria(state, raw_crit)

    # --------------------------------------------------------
    # Final fallback (should rarely hit)
    # --------------------------------------------------------
    return {
        "reply": (
            "You’re set up with a role and criteria.\n\n"
            "You can:\n"
            "1) Request a project deep dive (`1`, `another`)\n"
            "2) Request an ATS-style summary (`2`, `ats`)\n"
            "Or say `help` to see all options.\n\n"
            "You can also ask CV-specific questions like phone number, certifications, or skills."
        ),
        "state": state,
    }


# ------------------------------------------------------------
# Streaming entry point (P1 — lower TTFA for LLM-backed paths)
# ------------------------------------------------------------

async def agent_turn_stream(
    state: State,
    user_message: str,
) -> AsyncGenerator[str, None]:
    """
    Async generator version of agent_turn.

    Routing:
    - CV RAG questions → streams Gemini token chunks so TTS fires on the first
      sentence boundary instead of waiting for the full answer.
    - All other paths (deterministic routing, project deep dive, ATS template) →
      calls the synchronous agent_turn() and yields the full reply as one chunk.
      These paths are already <35ms, so there is no streaming benefit.

    The state object is mutated in-place (same contract as agent_turn).
    The caller does NOT need to reassign ctx["state"].
    """
    msg = user_message.strip()

    # ── CV RAG streaming path ────────────────────────────────────────────────
    if _routes_to_cv(state, msg):
        rag = get_cv_rag()
        if hasattr(rag, "query_stream"):
            # Prefix matches the synchronous answer_from_cv() framing
            prefix = _CV_ANSWER_PREFIX
            yield prefix
            full_answer = ""
            try:
                async for chunk in rag.query_stream(msg):
                    full_answer += chunk
                    yield chunk
                # Mirror the state mutation that answer_from_cv() performs
                remember(
                    state,
                    "cv_rag_query",
                    {"question": msg, "answer": full_answer},
                )
                return
            except Exception as exc:
                logger.warning(
                    "agent_turn_stream: CV RAG stream failed (%s), using sync fallback", exc
                )
                # Fall through — synchronous path will overwrite the partial prefix
                # by returning a clean reply via the non-streaming route.

    # ── Synchronous fallback for all other paths ─────────────────────────────
    result = agent_turn(state, user_message)
    yield result.get("reply", "")


