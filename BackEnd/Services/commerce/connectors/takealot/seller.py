# BackEnd/Services/commerce/connectors/takealot/seller.py
"""
Seller identity module (spec §5 seller.py).

Takealot's documented surfaces expose seller identity implicitly — the
Seller API key itself identifies the seller, and every documented
response (offers, sales, summary) is scoped to that seller. There is no
documented "GET /seller" endpoint in the published specs, so none is
called. Identity is derived at verification time from documented data:
the offers the key can see (count, sample SKUs, titles, offer URLs).

If Takealot later documents a seller-profile endpoint, only this module
changes.
"""

from __future__ import annotations

from BackEnd.Services.commerce.connectors.takealot.client import (
    TakealotClient, SELLER_API_VERSION,
)


class TakealotSeller:
    def __init__(self, client: TakealotClient):
        self.client = client

    def identity(self) -> dict:
        """Derive seller identity from documented offers data.
        Returns {"identified_via", "offers_seen", "sample_skus",
        "sample_titles"} — sufficient to label the connection honestly
        (auth.py builds the display label from this)."""
        probe = self.client.probe_seller_surface()
        offers = probe.get("offers") or []
        return {
            "identified_via": f"GET /{SELLER_API_VERSION}/offers (documented)",
            "offers_seen": len(offers),
            "sample_skus": [o.get("sku") for o in offers if o.get("sku")][:5],
            "sample_titles": [o.get("title") for o in offers if o.get("title")][:5],
        }
