# BackEnd/Services/commerce/connectors/takealot/client.py
"""
Shared HTTP client for the two documented Takealot API surfaces.

Sources of truth (verified 2026-12-24, recorded per spec §3):

  * Seller API v2 — base https://seller-api.takealot.com/
    Published OpenAPI 3.2 specs (artifacts.apis.io/takealot, Takealot's
    published artifact set) for view-sales / view-sales-orders /
    sales-summary / get-offers / update-an-offer / batch / stock-counts.
    Auth per spec description: "You will need to generate an API key and
    attach an Authorization header to each request" — key minted in the
    Seller Portal (https://seller.takealot.com/api/seller-api).
    Endpoints: GET /{version}/sales, GET /{version}/sales/orders,
               GET /{version}/sales/orders/{order_id}/customer_invoices_credit_notes,
               GET /{version}/sales/summary, GET /v2/offers,
               PATCH|POST /v2/offers/offer/{identifier},
               GET /v2/offers/batch/{batch_id}, GET /{version}/offers/stock_counts
    Pagination: page_number (1-based) + page_size (≤100); responses carry
    page_summary {page_size, page_number, total}.
    Rate limits: per-key x-RateLimit-Limit / -Remaining / -Reset headers
    (Takealot's published rate-limit documentation).

  * Marketplace API v1 — base https://marketplace-api.takealot.com/v1
    Official docs (https://marketplace-api.takealot.com/v1/docs) list
    offers/orders/returns/shipments resources and get|post /offers
    operations. Auth: the portal-issued Marketplace API key pair
    (Key ID / Key Secret) used for HTTP Basic authentication — the
    integration vendors' documented usage (Flowgear: base URL
    marketplace-api.takealot.com/v1 with a single ApiKey "Password"
    property ⇒ Basic header). The docs page itself is Cloudflare-gated
    to datacenter traffic, so ONLY the verified probe + offers list are
    used here; everything else stays behind capability gates.

Sandbox mode: when FINSAGE_PROVIDER_API_BASE is set (hosted prototype)
both surfaces are pointed at the embedded provider sandbox, which speaks
the SAME documented request/response shapes. Production needs no code
change — only absent env var + real credentials.

Logging: method, path, status and rate-limit headers only. Authorization
headers and credential values are NEVER logged.
"""

from __future__ import annotations

import base64
import logging
import os
import time

import requests

from BackEnd.Services.commerce.connectors.takealot.exceptions import (
    TakealotAuthError, TakealotBadResponseError, TakealotNetworkError,
    TakealotRateLimitedError, TakealotServerError,
)

logger = logging.getLogger("finsage.commerce.takealot")

# ── Documented API bases (production) ───────────────────────────
SELLER_API_BASE = "https://seller-api.takealot.com"
MARKETPLACE_API_BASE = "https://marketplace-api.takealot.com/v1"
SELLER_API_VERSION = "v2"

# Embedded provider-sandbox base (hosted prototype). When set, every
# surface is rewritten to {SANDBOX}/takealot/<suffix> with identical paths.
_SANDBOX_BASE = os.environ.get("FINSAGE_PROVIDER_API_BASE", "").rstrip("/")

MAX_PAGE_SIZE = 100          # documented limit for sales & offers
MAX_RETRIES = 2              # controlled retries for retryable failures
RETRY_BACKOFF_SECONDS = 2    # exponential base: 2s, 4s


def _sandboxed(path: str) -> str:
    return f"{_SANDBOX_BASE}/takealot{path}"


class TakealotClient:
    """One client per connection (per seller). Both surfaces share the
    timeout, retry, rate-limit and logging policy."""

    def __init__(self, credentials: dict, timeout: int = 20):
        self.timeout = int(timeout)
        # "seller_api_key" is the documented credential name; "api_key"
        # is the legacy field from connections created before the
        # Takealot package existed (vault payloads migrate lazily).
        self._seller_key = str(credentials.get("seller_api_key")
                               or credentials.get("api_key") or "").strip()
        self._key_id = str(credentials.get("key_id") or "").strip()
        self._key_secret = str(credentials.get("key_secret") or "").strip()
        # Empirically resolved Authorization scheme for the Seller API
        # (raw key vs Bearer-prefixed). The published spec mandates "an
        # Authorization header" without fixing the prefix, so the first
        # 401/200 pair resolves it for the lifetime of this process.
        self._seller_scheme: str | None = None  # "raw" | "bearer"
        self._marketplace_available = bool(self._key_id and self._key_secret)
        self._seller_available = bool(self._seller_key)

        if _SANDBOX_BASE:
            self.seller_base = _sandboxed("")           # .../takealot
            self.marketplace_base = _sandboxed("")      # same sandbox host
        else:
            self.seller_base = SELLER_API_BASE
            self.marketplace_base = MARKETPLACE_API_BASE

    # ── availability ────────────────────────────────────────────
    @property
    def seller_available(self) -> bool:
        return self._seller_available

    @property
    def marketplace_available(self) -> bool:
        return self._marketplace_available

    # ── auth headers ────────────────────────────────────────────
    def _seller_auth_header(self) -> str:
        if not self._seller_key:
            raise TakealotAuthError(
                "Takealot Seller API key is not configured "
                "(Seller Portal → API Integration → Seller API → Authentication)",
                surface="seller_v2")
        if self._seller_scheme == "bearer":
            return f"Bearer {self._seller_key}"
        return self._seller_key  # raw key — the documented default

    def _marketplace_auth_header(self) -> str:
        if not self._marketplace_available:
            raise TakealotAuthError(
                "Takealot Marketplace API Key ID / Key Secret are not configured",
                surface="marketplace_v1")
        blob = base64.b64encode(f"{self._key_id}:{self._key_secret}".encode()).decode()
        return f"Basic {blob}"

    # ── core request ────────────────────────────────────────────
    def _request_once(self, method: str, url: str, auth_header: str, *,
                      params=None, json_body=None) -> tuple[int, dict | list, dict]:
        headers = {"Accept": "application/json", "Authorization": auth_header}
        try:
            resp = requests.request(method, url, params=params, json=json_body,
                                    headers=headers, timeout=self.timeout)
        except requests.RequestException as exc:
            raise TakealotNetworkError(
                f"network error — {exc.__class__.__name__}: {exc}") from exc

        # Rate-limit metadata (never logs the Authorization header).
        rl = {k: resp.headers.get(k) for k in
              ("x-RateLimit-Limit", "x-RateLimit-Remaining", "x-RateLimit-Reset",
               "Retry-After") if resp.headers.get(k)}
        if rl:
            logger.info("takealot %s %s -> %s rate-limit %s",
                        method, resp.url.split("?")[0], resp.status_code, rl)

        if resp.status_code in (401, 403):
            raise TakealotAuthError(
                f"credential rejected (HTTP {resp.status_code})",
                status=resp.status_code)
        if resp.status_code == 429:
            retry_after = None
            ra = resp.headers.get("Retry-After")
            reset = resp.headers.get("x-RateLimit-Reset")
            if ra and str(ra).isdigit():
                retry_after = float(ra)
            elif reset and str(reset).isdigit():
                retry_after = max(0.0, float(reset) - time.time())
            raise TakealotRateLimitedError(
                "rate limited (HTTP 429)", status=429, retry_after=retry_after)
        if resp.status_code >= 500:
            raise TakealotServerError(
                f"provider error (HTTP {resp.status_code})", status=resp.status_code)
        if resp.status_code >= 400:
            raise TakealotBadResponseError(
                f"request failed (HTTP {resp.status_code}) {resp.text[:200]}",
                status=resp.status_code)

        try:
            body = resp.json()
        except ValueError as exc:
            raise TakealotBadResponseError(
                f"non-JSON response (HTTP {resp.status_code})") from exc
        return resp.status_code, body, rl

    def request(self, method: str, path: str, *, surface: str = "seller_v2",
                params=None, json_body=None, retry_auth_scheme: bool = True) -> dict | list:
        """One documented call with controlled retries. Raises the typed
        exceptions; callers translate ConnectorError at the adapter edge."""
        if surface == "seller_v2":
            base, auth = self.seller_base, self._seller_auth_header()
            url = f"{base}{path}"
        elif surface == "marketplace_v1":
            base, auth = self.marketplace_base, self._marketplace_auth_header()
            url = f"{base}{path}"
        else:  # pragma: no cover — defensive
            raise TakealotBadResponseError(f"unknown surface '{surface}'")

        attempts = 0
        while True:
            attempts += 1
            try:
                status, body, _rl = self._request_once(method, url, auth,
                                                       params=params,
                                                       json_body=json_body)
            except TakealotAuthError as exc:
                # One-shot scheme resolution for the Seller API: the
                # published spec requires "an Authorization header" but
                # leaves the prefix undocumented; if the raw key is
                # rejected exactly once, retry with Bearer and remember.
                if (surface == "seller_v2" and retry_auth_scheme
                        and self._seller_scheme is None and exc.status == 401):
                    self._seller_scheme = "bearer"
                    auth = self._seller_auth_header()
                    retry_auth_scheme = False
                    continue
                exc.surface = surface
                raise
            except (TakealotRateLimitedError, TakealotServerError,
                    TakealotNetworkError) as exc:
                if attempts > MAX_RETRIES:
                    exc.surface = surface
                    raise
                wait = getattr(exc, "retry_after", None) or (
                    RETRY_BACKOFF_SECONDS * (2 ** (attempts - 1)))
                logger.warning("takealot %s %s retryable failure (%s) — retry %d/%d in %.1fs",
                               method, path, exc, attempts, MAX_RETRIES, wait)
                time.sleep(min(wait, 30))
                continue
            except (TakealotAuthError, TakealotBadResponseError) as exc:
                exc.surface = surface
                raise
            return body

    # ── pagination ──────────────────────────────────────────────
    def paginate(self, path: str, *, surface: str = "seller_v2",
                 params=None, page_size: int = MAX_PAGE_SIZE,
                 max_pages: int = 50) -> list:
        """Iterate a documented page_summary-paginated endpoint
        (page_number 1-based, page_size ≤ 100). Yields accumulated rows."""
        rows: list = []
        params = dict(params or {})
        params["page_size"] = min(int(page_size), MAX_PAGE_SIZE)
        seen_pages = 0
        for page in range(1, max_pages + 1):
            params["page_number"] = page
            body = self.request("GET", path, surface=surface, params=params)
            if not isinstance(body, dict):
                raise TakealotBadResponseError(
                    f"expected an object response from {path}, got {type(body).__name__}")
            data = body.get("sales") or body.get("offers") or body.get("documents") or []
            summary = body.get("page_summary") or {}
            rows.extend(data)
            seen_pages = page
            total = int(summary.get("total") or 0)
            size = int(summary.get("page_size") or params["page_size"])
            if not data or (total and len(rows) >= total) or len(data) < size:
                break
        logger.info("takealot %s paginated: %d rows over %d page(s)",
                    path, len(rows), seen_pages)
        return rows

    # ── surface probes (verification only) ──────────────────────
    def probe_seller_surface(self) -> dict:
        """GET /{v}/offers — a documented, read-only, low-volume call that
        proves the Seller API key works and returns the seller's own
        offers (which identify the seller account)."""
        body = self.request("GET", f"/{SELLER_API_VERSION}/offers",
                            surface="seller_v2")
        offers = body.get("offers") if isinstance(body, dict) else None
        if offers is None:
            raise TakealotBadResponseError(
                "Seller API offers response missing 'offers' array")
        return {"ok": True, "offers": offers, "total_results":
                body.get("total_results") if isinstance(body, dict) else None}

    def probe_marketplace_surface(self) -> dict:
        """GET /offers on Marketplace API v1 — verified operation from the
        official docs index. Used ONLY to validate the Key ID/Secret pair."""
        body = self.request("GET", "/offers", surface="marketplace_v1")
        return {"ok": True, "body": body}
