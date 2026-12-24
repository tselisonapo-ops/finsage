# BackEnd/Services/commerce/connectors/base.py
"""
Standard connector contract (spec §Phase 3 — "Standard connector
architecture").

Every marketplace adapter implements this interface. The sync runner,
scheduler and webhook processor only talk to this contract, so adding a
marketplace never touches the engine.

Canonical order shape returned by fetch_orders():

    {
      "external_order_ref": "TL-77351-A",
      "provider":          "takealot",
      "customer_name":     "Thabo M.",
      "customer_email":    "thabo@example.com",
      "destination":       "Johannesburg, GP",
      "currency":          "ZAR",
      "total":             1250.00,      # gross
      "fees":              187.50,       # marketplace commission/fulfilment
      "net":               1062.50,
      "status":            "paid",       # pending|paid|processing|shipped|completed|cancelled
      "fulfilment_status": "Awaiting fulfilment",
      "external_created_at": "2026-12-24T09:14:00Z",
      "items": [
        {"sku": "SKU-WH-001", "name": "Wireless Headphones",
         "qty": 1, "unit_price": 899.00, "line_total": 899.00},
      ],
    }

Adapters talk HTTP to the provider API. In production the base URL is
the provider's real endpoint; in the hosted prototype the connectors are
pointed at the embedded provider sandbox (`provider_simulator.py`)
because real seller API credentials are not available in this workspace.
"""

from __future__ import annotations

import requests


class ConnectorError(Exception):
    """Raised for any provider-API failure (auth, rate limit, HTTP, shape)."""


class BaseConnector:
    """Contract every marketplace adapter implements."""

    provider = "base"
    display_name = "Base"

    def __init__(self, credentials: dict, api_base: str, timeout: int = 20):
        self.credentials = dict(credentials or {})
        self.api_base = str(api_base or "").rstrip("/")
        self.timeout = timeout

    # ── HTTP helper ──────────────────────────────────────────────
    def _request(self, method: str, path: str, *, params=None, json_body=None,
                 headers=None, auth_header: str | None = None) -> dict:
        url = f"{self.api_base}{path}"
        hdrs = {"Accept": "application/json"}
        if auth_header:
            hdrs["Authorization"] = auth_header
        if headers:
            hdrs.update(headers)
        try:
            resp = requests.request(
                method, url, params=params, json=json_body,
                headers=hdrs, timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise ConnectorError(f"{self.provider}: network error — {exc.__class__.__name__}: {exc}") from exc
        if resp.status_code in (401, 403):
            raise ConnectorError(f"{self.provider}: credential rejected (HTTP {resp.status_code})")
        if resp.status_code == 429:
            raise ConnectorError(f"{self.provider}: rate limited (HTTP 429) — backoff scheduled")
        if resp.status_code >= 500:
            raise ConnectorError(f"{self.provider}: provider error (HTTP {resp.status_code})")
        if resp.status_code >= 400:
            detail = ""
            try:
                detail = str(resp.json())[:300]
            except Exception:
                detail = resp.text[:300]
            raise ConnectorError(f"{self.provider}: request failed (HTTP {resp.status_code}) {detail}")
        try:
            return resp.json()
        except ValueError:
            raise ConnectorError(f"{self.provider}: non-JSON response (HTTP {resp.status_code})")

    # ── Contract ────────────────────────────────────────────────
    def validate_credentials(self) -> dict:
        """Probe the provider with the stored credentials.
        Returns {'ok': bool, 'detail': str, 'account': str}."""
        raise NotImplementedError

    def fetch_orders(self, since_iso: str | None = None) -> list[dict]:
        """Canonical orders created/updated since the given ISO stamp."""
        raise NotImplementedError

    def fetch_listings(self) -> list[dict]:
        """Canonical listings: {external_product_id, sku, status, price}."""
        raise NotImplementedError

    def push_stock(self, items: list[dict]) -> dict:
        """Push available-to-sell quantities: [{external_product_id, sku, qty}].
        Returns {'updated': n, 'failed': n}."""
        raise NotImplementedError

    def fetch_settlements(self, since_iso: str | None = None) -> list[dict]:
        """Canonical settlement batches (providers that expose financials)."""
        return []  # not every provider exposes settlements
