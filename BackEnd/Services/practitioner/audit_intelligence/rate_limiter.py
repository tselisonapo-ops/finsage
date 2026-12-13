"""FinSage AI Audit Intelligence — per-endpoint rate limiting (plan §12.6).

Token-bucket limiting for the AI-audit analysis endpoints so a very large
engagement (or a runaway client script) cannot saturate the analytical engine.
Additive and self-contained:

    * key = authenticated user id (from g.current_user / request.jwt_payload,
      set by require_auth) falling back to the remote address
    * limits are env-configurable:
        AUDIT_AI_RATE_LIMIT_PER_MIN  (default 120 requests/min/user)
        AUDIT_AI_RATE_LIMIT_BURST    (default 240 tokens in the bucket)
    * OPTIONS preflights are always allowed (CORS must never break)
    * exceeding the limit returns the standard {ok:false} envelope with 429
      and a Retry-After header

Wrap order in api_server.register_aar_blueprints: ai_rate_limit(require_auth(view))
so authentication happens first and the user key is available.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Optional

from flask import g, request

from BackEnd.Services.practitioner.audit_assurance.aar_common import _json_err


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: float):
        self.retry_after = max(1, int(round(retry_after)))
        super().__init__(f"Rate limit exceeded; retry after {self.retry_after}s")


class TokenBucketLimiter:
    """Thread-safe token bucket, one bucket per key."""

    def __init__(self, per_minute: Optional[int] = None, burst: Optional[int] = None):
        self.rate_per_min = int(per_minute if per_minute is not None else
                                os.getenv("AUDIT_AI_RATE_LIMIT_PER_MIN", "120"))
        self.burst = int(burst if burst is not None else
                         os.getenv("AUDIT_AI_RATE_LIMIT_BURST", "240"))
        if self.rate_per_min <= 0:  # disabled / invalid config -> allow all
            self.rate_per_min = 0
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, last_refill)
        self._lock = threading.Lock()

    def allow(self, key: str, now: Optional[float] = None) -> tuple[bool, float]:
        """Returns (allowed, retry_after_seconds). Disabled limiter allows all."""
        if self.rate_per_min <= 0 or self.burst <= 0:
            return True, 0.0
        now = time.monotonic() if now is None else now
        refill_rate = self.rate_per_min / 60.0
        with self._lock:
            tokens, last = self._buckets.get(key, (float(self.burst), now))
            tokens = min(float(self.burst), tokens + (now - last) * refill_rate)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                return True, 0.0
            self._buckets[key] = (tokens, now)
            retry = (1.0 - tokens) / refill_rate if refill_rate > 0 else 1.0
            return False, retry

    def prune(self, older_than_seconds: float = 3600.0, now: Optional[float] = None) -> int:
        """Drop stale buckets so long-lived processes do not grow unbounded."""
        now = time.monotonic() if now is None else now
        with self._lock:
            stale = [k for k, (_, last) in self._buckets.items()
                     if now - last > older_than_seconds]
            for k in stale:
                self._buckets.pop(k, None)
            return len(stale)


_LIMITER = TokenBucketLimiter()


def _client_key() -> str:
    try:
        payload = getattr(g, "jwt_payload", None) or {}
        user = payload.get("user_id") or payload.get("sub")
        if user is not None:
            return f"u:{user}"
    except Exception:
        pass
    try:
        return f"ip:{request.remote_addr or 'unknown'}"
    except Exception:
        return "unknown"


def ai_rate_limit(view):
    """Decorate an AI-audit view with the shared token-bucket limiter."""
    def wrapped(*args, **kwargs):
        if request.method == "OPTIONS":
            return view(*args, **kwargs)
        allowed, retry = _LIMITER.allow(_client_key())
        if not allowed:
            resp = _json_err("AI Audit Intelligence rate limit exceeded — "
                             "slow down or retry later.", 429)
            try:
                resp.headers["Retry-After"] = str(max(1, int(round(retry))))
            except Exception:
                pass
            return resp
        return view(*args, **kwargs)
    wrapped.__name__ = getattr(view, "__name__", "ai_rate_limited")
    wrapped._ai_rate_limited = True  # idempotent wrap guard
    return wrapped
