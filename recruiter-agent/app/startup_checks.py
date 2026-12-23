"""Configuration checks used at startup and by /health.

Statuses: "ok", "misconfigured" (needs a human: bad key, missing permission,
unwritable path) or "unavailable" (probably temporary: quota, network, outage).
Details go to the logs only, because /health is public.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from typing import Dict, Tuple

from google.auth.exceptions import DefaultCredentialsError
from google.genai import errors as genai_errors
from google.genai import types

from . import cv_rag, session_store
from .memory import store as memory_store

logger = logging.getLogger(__name__)

# /health is public, so Gemini is probed at most once per interval.
GEMINI_CACHE_SECONDS = 300.0

_gemini_lock = threading.Lock()
_gemini_cached: Tuple[float, str] | None = None


def check_database() -> str:
    """Confirm that both SQLite files can be written."""
    paths = {
        "SESSION_DB_PATH": session_store.DB_PATH,
        "MEMORY_DB_PATH": memory_store.DEFAULT_DB_PATH,
    }
    status = "ok"
    for name, path in paths.items():
        try:
            conn = sqlite3.connect(path, timeout=2)
            try:
                conn.execute("BEGIN IMMEDIATE")  # takes the write lock
                conn.rollback()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            locked = "locked" in str(exc).lower()
            logger.error("config check: %s=%s is not writable: %s", name, path, exc)
            if not locked:
                status = "misconfigured"
            elif status == "ok":
                status = "unavailable"
    return status


def _probe_gemini() -> str:
    try:
        if not cv_rag._try_configure_client():
            logger.error(
                "config check: no Gemini access. Set GOOGLE_API_KEY, or give the "
                "service account Vertex AI access."
            )
            return "misconfigured"
        # countTokens checks auth, permissions and the model without generating.
        cv_rag._client.models.count_tokens(
            model=cv_rag.GEN_MODEL,
            contents="ping",
            config=types.CountTokensConfig(http_options=types.HttpOptions(timeout=10_000)),
        )
        return "ok"
    except DefaultCredentialsError:
        logger.error(
            "config check: GOOGLE_API_KEY is missing or rejected, and there are no "
            "Google Cloud credentials for the Vertex AI fallback."
        )
        return "misconfigured"
    except genai_errors.APIError as exc:
        logger.error("config check: Gemini returned %s: %s", exc.code, exc.message)
        return "misconfigured" if exc.code in (400, 401, 403, 404) else "unavailable"
    except Exception as exc:
        logger.warning("config check: Gemini probe failed: %s", exc)
        return "unavailable"


def check_gemini() -> str:
    global _gemini_cached
    with _gemini_lock:
        now = time.monotonic()
        if _gemini_cached is None or now - _gemini_cached[0] > GEMINI_CACHE_SECONDS:
            _gemini_cached = (now, _probe_gemini())
        return _gemini_cached[1]


def run_checks() -> Dict[str, str]:
    return {"database": check_database(), "gemini": check_gemini()}


def enforce_startup_config() -> None:
    """Stop a misconfigured revision from starting on Cloud Run.

    Cloud Run then rejects the deploy and keeps the previous revision live.
    Temporary failures never block startup. Outside Cloud Run (K_SERVICE is
    unset) problems are only logged, so tests and local work need no credentials.
    """
    bad = [name for name, status in run_checks().items() if status == "misconfigured"]
    if bad and os.environ.get("K_SERVICE"):
        raise RuntimeError(
            f"STARTUP ABORTED: misconfigured {', '.join(bad)}. "
            "See the 'config check' log lines above."
        )
