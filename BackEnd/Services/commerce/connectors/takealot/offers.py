# BackEnd/Services/commerce/connectors/takealot/offers.py
"""
Offers module — documented operations only (spec §5 offers.py).

Documented surface (Seller API v2, published OpenAPI specs):

  GET  /{v}/offers                     page_number / page_size (≤100)
                                       — filters param is DEPRECATED per
                                       the published spec: not used.
  GET  /v2/offers/offer/{identifier}   identifier convention: ID<offer_id>
                                       | BARCODE<barcode> | SKU<sku>
                                       ("Get an offer" published spec).
  PATCH /v2/offers/offer/{identifier}  writable fields per published
                                       V2OfferSingleUpdate: sku,
                                       selling_price (positive whole
                                       number), rrp, leadtime_days,
                                       leadtime_stock (merchant_
                                       warehouse_id + quantity), status
                                       (Disable | Re-enable).
  POST /v2/offers/offer/{identifier}   create by identifier.
  POST /v2/offers/batch …              batch create/update (published
                                       "create a batch" spec; up to
                                       10 000 items).
  GET  /v2/offers/batch/{batch_id}     batch processing status.

Not implemented (not documented): deleting offers, editing fields outside
the published writable set, marketplace-wide competitor feeds.
"""

from __future__ import annotations

import logging

from BackEnd.Services.commerce.connectors.takealot.client import (
    TakealotClient, SELLER_API_VERSION, MAX_PAGE_SIZE,
)
from BackEnd.Services.commerce.connectors.takealot.mappings import (
    build_offer_update, offer_identifier, offer_to_listing,
)

logger = logging.getLogger("finsage.commerce.takealot.offers")


class TakealotOffers:
    def __init__(self, client: TakealotClient):
        self.client = client

    # ── reads ───────────────────────────────────────────────────
    def list_offers(self, *, page_size: int = MAX_PAGE_SIZE,
                    max_pages: int = 50) -> list[dict]:
        """All offers, paginated (documented page_summary scheme).
        Returns canonical listings + raw offer payloads preserved."""
        rows = self.client.paginate(f"/{SELLER_API_VERSION}/offers",
                                    surface="seller_v2",
                                    page_size=page_size, max_pages=max_pages)
        out = []
        for offer in rows:
            listing = offer_to_listing(offer)
            listing["raw"] = offer           # provider data preserved
            out.append(listing)
        return out

    def get_offer(self, identifier: str) -> dict:
        """One offer by the documented identifier convention
        (ID<offer_id> | BARCODE<barcode> | SKU<sku>)."""
        body = self.client.request(
            "GET", f"/{SELLER_API_VERSION}/offers/offer/{identifier}",
            surface="seller_v2")
        offer = body.get("offer") if isinstance(body, dict) else body
        if not isinstance(offer, dict):
            from BackEnd.Services.commerce.connectors.takealot.exceptions import (
                TakealotBadResponseError)
            raise TakealotBadResponseError(
                f"offer response for {identifier} has unexpected shape")
        return offer

    def offers_by_sku(self, sku: str) -> dict:
        """Documented SKU identifier convention."""
        return self.get_offer(f"SKU{sku}")

    def offers_by_barcode(self, barcode: str) -> dict:
        """Documented barcode identifier convention."""
        return self.get_offer(f"BARCODE{barcode}")

    # ── writes (documented writable fields only) ────────────────
    def update_offer(self, identifier: str, *, price: float | None = None,
                     leadtime_days: int | None = None,
                     disable: bool | None = None) -> dict:
        body = build_offer_update(price=price, leadtime_days=leadtime_days,
                                  disable=disable)
        return self.client.request(
            "PATCH", f"/{SELLER_API_VERSION}/offers/offer/{identifier}",
            surface="seller_v2", json_body=body)

    def create_offer(self, identifier: str, payload: dict) -> dict:
        """Create an offer against a documented identifier
        (Takealot catalogue product). Payload fields follow the
        published V2OfferSingleCreate schema — callers must only pass
        documented fields (sku, selling_price, rrp, leadtime_*)."""
        return self.client.request(
            "POST", f"/{SELLER_API_VERSION}/offers/offer/{identifier}",
            surface="seller_v2", json_body=payload)

    # ── batch operations ────────────────────────────────────────
    def submit_batch(self, operations: list[dict]) -> dict:
        """Submit a documented offer batch; returns the batch id for
        status tracking. (Batch item shape per published spec.)"""
        body = self.client.request(
            "POST", f"/{SELLER_API_VERSION}/offers/batch",
            surface="seller_v2", json_body={"operations": operations})
        return {"batch_id": (body.get("batch_id") if isinstance(body, dict) else None),
                "raw": body}

    def batch_status(self, batch_id: str) -> dict:
        """Track a submitted batch's processing status (documented)."""
        return self.client.request(
            "GET", f"/{SELLER_API_VERSION}/offers/batch/{batch_id}",
            surface="seller_v2")
