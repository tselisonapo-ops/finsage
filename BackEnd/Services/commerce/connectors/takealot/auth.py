# BackEnd/Services/commerce/connectors/takealot/auth.py
"""
Connection authentication + seller identity (spec §4 / §5 auth.py).

Verification strategy (both surfaces documented — nothing invented):

  1. Seller API v2 (REQUIRED): GET /{v}/offers with the Seller Portal
     API key in the Authorization header. A 200 proves the credential
     AND returns the seller's own offers — the account is identified by
     its data (no separate seller-id input is required, per spec §4
     "If the API key independently identifies the seller, do not require
     an unnecessary seller ID").
  2. Marketplace API v1 (OPTIONAL probe): GET /offers with the portal's
     Key ID / Key Secret pair as HTTP Basic auth. Reports per-surface
     results so the customer knows exactly what was validated and which
     surface answered (spec §3: "Confirm whether the same seller
     credential can access both surfaces" — answered empirically per
     account, never assumed).

Credentials are decrypted here (backend only), never logged, and the
result carries only masked previews handled by the routes/vault layer.
"""

from __future__ import annotations

import logging

from BackEnd.Services.commerce.connectors.takealot.client import (
    TakealotClient, SELLER_API_VERSION,
)
from BackEnd.Services.commerce.connectors.takealot.exceptions import (
    TakealotAuthError, TakealotBadResponseError, TakealotError,
)

logger = logging.getLogger("finsage.commerce.takealot.auth")


def verify_connection(credentials: dict) -> dict:
    """Validate Takealot credentials against BOTH documented surfaces.

    Returns the wizard's validation payload:
        {
          "ok": bool,                    # seller surface verified
          "detail": str,
          "account": str,                # seller identity derived from data
          "surfaces": {
             "seller_v2": {"ok": bool, "detail": str},
             "marketplace_v1": {"ok": bool, "detail": str, "configured": bool},
          },
          "seller": {...identity...},
          "offers_seen": int,
        }
    """
    client = TakealotClient(credentials)
    surfaces: dict = {}
    seller_identity: dict = {}
    offers_seen = 0

    # ── 1) Seller API v2 (mandatory) ─────────────────────────────
    try:
        probe = client.probe_seller_surface()
        offers = probe.get("offers") or []
        offers_seen = len(offers)
        skus = [o.get("sku") for o in offers if o.get("sku")]
        seller_identity = {
            "identified_via": f"GET /{SELLER_API_VERSION}/offers (documented)",
            "offers_seen": offers_seen,
            "sample_skus": skus[:5],
        }
        surfaces["seller_v2"] = {
            "ok": True,
            "detail": f"Seller API v2 verified — {offers_seen} offer(s) visible",
        }
    except TakealotError as exc:
        surfaces["seller_v2"] = {"ok": False, "detail": str(exc)}
        return {
            "ok": False,
            "detail": _friendly_error(exc),
            "account": "",
            "surfaces": surfaces,
            "seller": seller_identity,
            "offers_seen": 0,
        }

    # ── 2) Marketplace API v1 (optional probe) ───────────────────
    if client.marketplace_available:
        try:
            client.probe_marketplace_surface()
            surfaces["marketplace_v1"] = {
                "ok": True, "configured": True,
                "detail": "Marketplace API v1 verified (Key ID / Key Secret accepted)",
            }
        except TakealotError as exc:
            surfaces["marketplace_v1"] = {
                "ok": False, "configured": True,
                "detail": f"Marketplace API v1 rejected the key pair: {exc}",
            }
    else:
        surfaces["marketplace_v1"] = {
            "ok": False, "configured": False,
            "detail": "Not configured — Seller API v2 covers the imported modules; "
                      "Marketplace API keys can be added later under Settings.",
        }

    offer_word = "offer" if offers_seen == 1 else "offers"
    return {
        "ok": True,
        "detail": (f"Takealot Seller API verified — {offers_seen} {offer_word} visible "
                   f"for this seller key"),
        "account": _seller_label(seller_identity),
        "surfaces": surfaces,
        "seller": seller_identity,
        "offers_seen": offers_seen,
    }


def _seller_label(identity: dict) -> str:
    """The Seller API key identifies the account by its data — label it
    from the sample SKUs/offer count (no invented /seller endpoint)."""
    skus = identity.get("sample_skus") or []
    if skus:
        return f"Takealot seller ({skus[0]}…)"
    return "Takealot seller account"


def _friendly_error(exc: TakealotError) -> str:
    """Clear customer-facing authentication errors (spec §4)."""
    if "not configured" in str(exc):
        return str(exc)  # the customer's own setup gap, stated precisely
    if isinstance(exc, TakealotAuthError):
        return ("Takealot rejected the API key (401/403). Regenerate it in "
                "Seller Portal → API Integration → Seller API → Authentication "
                "and make sure it was copied completely.")
    if isinstance(exc, TakealotBadResponseError):
        return ("Takealot answered unexpectedly. The API may be temporarily "
                "unavailable — verify again in a few minutes.")
    if isinstance(exc, TakealotRateLimitedError):
        return "Takealot is rate limiting this key — try verifying again shortly."
    return f"Verification failed: {exc}"
