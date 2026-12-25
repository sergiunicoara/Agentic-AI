"""Protection for cost-bearing endpoints: internal keys, Twilio signatures, visitor limits."""

from __future__ import annotations

import hmac
import os
import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from typing import Deque, Dict, Iterator

from fastapi import HTTPException, Request, status
from starlette.requests import HTTPConnection

from .session_store import _get_redis


_requests: Dict[str, Deque[float]] = defaultdict(deque)
_lock = threading.Lock()


def _internal_api_key() -> str:
    return os.environ.get("INTERNAL_API_KEY", "").strip()


def _rate_limit_per_minute() -> int:
    raw = os.environ.get("INTERNAL_API_RATE_LIMIT_PER_MINUTE", "30")
    try:
        return max(1, int(raw))
    except ValueError:
        return 30


def reset_rate_limits() -> None:
    """Clear in-process rate-limit state. Used only by tests."""
    with _lock:
        _requests.clear()


async def require_internal_access(request: Request) -> None:
    """Require a configured shared key and rate-limit protected operations.

    The limiter is deliberately a second line of defence. API-key authentication
    prevents anonymous model-cost abuse; deploy Redis/Cloud Armor for a
    cross-instance global limit when horizontally scaling Cloud Run.
    """
    expected = _internal_api_key()
    supplied = request.headers.get("X-Internal-Api-Key", "")

    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Internal API access is not configured",
        )
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid internal API key",
        )

    client_host = request.client.host if request.client else "unknown"
    bucket = f"{client_host}:{request.url.path}"
    now = time.monotonic()
    cutoff = now - 60.0
    limit = _rate_limit_per_minute()

    redis_client = _get_redis()
    if redis_client is not None:
        # A fixed one-minute Redis bucket provides a shared Cloud Run limit.
        window = int(time.time() // 60)
        redis_key = f"recruiter:rate-limit:{bucket}:{window}"
        try:
            count = int(redis_client.incr(redis_key))
            if count == 1:
                redis_client.expire(redis_key, 60)
            if count > limit:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Internal API rate limit exceeded",
                    headers={"Retry-After": "60"},
                )
            return
        except HTTPException:
            raise
        except Exception:
            # Fall back to the in-process limiter if Redis becomes unavailable.
            pass

    with _lock:
        attempts = _requests[bucket]
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if len(attempts) >= limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Internal API rate limit exceeded",
                headers={"Retry-After": "60"},
            )
        attempts.append(now)


# ------------------------------------------------------------
# Public demo limits. Per instance, so the real ceiling is this times the
# maximum number of Cloud Run instances.
# ------------------------------------------------------------

CHAT_PER_MINUTE = 30
VOICE_PER_MINUTE = 6
MAX_VOICE_SESSIONS = 10
_MAX_TRACKED_VISITORS = 10_000
_voice_sessions = 0


def _client_ip(conn: HTTPConnection) -> str:
    # Cloud Run appends the real address last; earlier entries can be forged.
    forwarded = conn.headers.get("x-forwarded-for", "").split(",")[-1].strip()
    return forwarded or (conn.client.host if conn.client else "unknown")


def within_public_limit(conn: HTTPConnection, scope: str, per_minute: int) -> bool:
    """Count one use by this visitor; False when they are over the limit."""
    now = time.monotonic()
    with _lock:
        if len(_requests) > _MAX_TRACKED_VISITORS:
            for key in [k for k, v in _requests.items() if not v or v[-1] <= now - 60.0]:
                del _requests[key]
        uses = _requests[f"public:{scope}:{_client_ip(conn)}"]
        while uses and uses[0] <= now - 60.0:
            uses.popleft()
        if len(uses) >= per_minute:
            return False
        uses.append(now)
        return True


async def limit_chat(request: Request) -> None:
    if not within_public_limit(request, "chat", CHAT_PER_MINUTE):
        raise HTTPException(status_code=429, detail="Too many messages", headers={"Retry-After": "60"})


async def limit_voice(request: Request) -> None:
    if not within_public_limit(request, "voice", VOICE_PER_MINUTE):
        raise HTTPException(status_code=429, detail="Too many calls", headers={"Retry-After": "60"})


@contextmanager
def voice_slot(conn: HTTPConnection) -> Iterator[bool]:
    """Yields False when this visitor, or the server, has too many voice sessions."""
    global _voice_sessions
    allowed = within_public_limit(conn, "voice", VOICE_PER_MINUTE)
    with _lock:
        allowed = allowed and _voice_sessions < MAX_VOICE_SESSIONS
        _voice_sessions += allowed
    try:
        yield allowed
    finally:
        with _lock:
            _voice_sessions -= allowed


# ------------------------------------------------------------
# Twilio
# ------------------------------------------------------------

def twilio_configured() -> bool:
    return bool(os.environ.get("TWILIO_AUTH_TOKEN", "").strip())


async def require_twilio(request: Request) -> None:
    """Accept only webhooks signed with this account's Twilio token."""
    if not twilio_configured():
        raise HTTPException(status_code=503, detail="Phone calls are not configured")
    from twilio.request_validator import RequestValidator

    base = os.environ.get("PUBLIC_URL", "").rstrip("/") or f"https://{request.headers.get('host', '')}"
    url = base + request.url.path + (f"?{request.url.query}" if request.url.query else "")
    valid = RequestValidator(os.environ["TWILIO_AUTH_TOKEN"].strip()).validate(
        url, dict(await request.form()), request.headers.get("X-Twilio-Signature", "")
    )
    if not valid:
        raise HTTPException(status_code=403, detail="Invalid Twilio signature")
