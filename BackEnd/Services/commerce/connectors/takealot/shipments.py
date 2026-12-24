# BackEnd/Services/commerce/connectors/takealot/shipments.py
"""
Shipments module — GATED (spec §5 shipments.py, §13 Phase 3).

The official Marketplace API docs INDEX names "shipments" among its
resources, but the exact endpoint paths, methods and response schemas
could not be verified from this environment (the docs page is
Cloudflare-gated) and Takealot's published Seller API specs do not
include shipments. Per the spec's hard rule — "Do not invent Takealot
endpoints" — nothing is called until the paths are confirmed with an
authorized seller account (outstanding requirement §15.10).

The Sale schema DOES document shipment_id / shipment_name /
shipment_state_id on each sale line; those raw values are already
preserved on imported orders (mappings.py), so shipment context is
visible without guessing at an endpoint.
"""

from __future__ import annotations

from BackEnd.Services.commerce.connectors.takealot.client import TakealotClient
from BackEnd.Services.commerce.connectors.takealot.exceptions import (
    TakealotUnsupportedError,
)


class TakealotShipments:
    def __init__(self, client: TakealotClient):
        self.client = client

    def fetch_shipments(self):
        """GATED: exact shipment endpoint path unconfirmed."""
        raise TakealotUnsupportedError(
            "Takealot shipment retrieval is pending confirmation of the "
            "documented endpoint paths (Marketplace API docs are "
            "Cloudflare-gated from this environment). Shipment references "
            "from the sales schema are preserved on imported orders.")
