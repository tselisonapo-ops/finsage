# BackEnd/Services/commerce/connectors/takealot/exceptions.py
"""
Takealot connector exception hierarchy (spec §5).

Every error carries enough context for the sync runner to classify it as
retryable (rate limit, server error, timeout) or non-retryable (auth,
unsupported capability, malformed payload) WITHOUT ever embedding the
credentials that caused it.
"""

from __future__ import annotations


class TakealotError(Exception):
    """Base class for every Takealot connector failure."""

    retryable = False

    def __init__(self, message: str, *, status: int | None = None,
                 retry_after: float | None = None, surface: str | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.surface = surface  # "seller_v2" | "marketplace_v1" | None


class TakealotAuthError(TakealotError):
    """401/403 — credential missing, invalid, revoked or wrong scheme."""
    retryable = False


class TakealotRateLimitedError(TakealotError):
    """429 — provider rate limit hit. Carries the provider's own
    backoff hint (Retry-After header or x-RateLimit-Reset)."""
    retryable = True


class TakealotServerError(TakealotError):
    """5xx — provider-side failure, safe to retry with backoff."""
    retryable = True


class TakealotNetworkError(TakealotError):
    """Timeout / connection failure — retryable."""
    retryable = True


class TakealotBadResponseError(TakealotError):
    """Malformed or unexpected response body (non-JSON, missing envelope)."""
    retryable = False


class TakealotUnsupportedError(TakealotError):
    """The operation is NOT implemented against a documented Takealot
    endpoint. Raised (never silently ignored) so the sync engine records
    an honest per-module status instead of pretending success."""
    retryable = False
