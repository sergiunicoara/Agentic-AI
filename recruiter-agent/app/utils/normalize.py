from __future__ import annotations
from typing import List
import re

# Canonical criteria & synonyms
VALID_CRITERIA = {
    "leadership": ["leadership", "leadershi", "leader", "leading"],
    "communication": ["communication", "comms", "communication skills"],
    "ownership": ["ownership", "owner", "takes ownership", "end-to-end", "end to end"],
    "production_rag": ["production rag", "rag", "retrieval", "prod rag", "embeddings", "ranking", "vector search", "graphrag"],
    "deep_learning": ["deep learning", "transformer", "transformers", "fine-tuning", "fine-tune", "finetuning", "bert", "llm fine-tuning"],
    "voice_ai": [
        "voice ai", "voice", "stt", "tts", "speech", "asr",
        "deepgram", "telephony", "speech-to-text", "text-to-speech",
        "phone bot", "phonebot", "voicebot", "voice bot", "phone assistant",
        "elevenlabs", "eleven labs", "whisper", "asr/stt", "audio",
    ],
    "observability": [
        "observability", "langsmith", "langfuse", "otel", "opentelemetry",
        "tracing", "monitoring", "evaluation", "evals", "llm evaluation",
    ],
    "low_latency": [
        "low latency", "low-latency", "latency", "real-time", "realtime",
        "streaming", "real time", "sub-200ms", "fast response",
    ],
}

def slugify(text: str) -> str:
    """Turn unknown criteria into safe internal identifiers."""
    text = text.lower()
    text = re.sub(r"[^\w]+", "_", text)
    return text.strip("_")

# Most criteria a session can hold when the recruiter names them explicitly.
MAX_CRITERIA = 8

_VARIANT_TO_CANON = {
    v: canon for canon, variants in VALID_CRITERIA.items() for v in [canon, *variants]
}


def canonical_criterion(text: str) -> str | None:
    """Canonical key for a known criterion or synonym, else None."""
    x = text.strip().lower().strip(" .;:,!?")
    return _VARIANT_TO_CANON.get(x) or _VARIANT_TO_CANON.get(x.replace("-", " "))


def normalize_criteria(raw_list: List[str] | None, limit: int = 4) -> List[str]:
    if not raw_list:
        return []

    cleaned: List[str] = []

    for c in raw_list:
        if not c:
            continue

        canon = canonical_criterion(c)
        if canon:
            cleaned.append(canon)
            continue

        # If not a known criterion → keep it but normalize safely
        slug = slugify(c)
        if slug:
            cleaned.append(slug)

    # Deduplicate while preserving order
    seen = set()
    result: List[str] = []
    for c in cleaned:
        if c not in seen:
            seen.add(c)
            result.append(c)

    # Default of 4 suits criteria inferred from a JD; explicit lists pass more.
    return result[:limit]
