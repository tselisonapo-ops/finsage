# BackEnd/Services/commerce/connectors/takealot/facilities.py
"""
Facilities module (spec §5 facilities.py).

Takealot's sales schema documents per-line distribution-centre context:
`dc` (fulfilment DC) and `customer_dc` (customer pickup DC), plus
`stock_source_region`. Those values are imported with every sale line.

A facility/warehouse master-data endpoint exists in the Seller Portal
context (merchant warehouses are referenced by merchant_warehouse_id in
the offer leadtime_stock writable field), but the marketplace-side
regional facility listing endpoint is not verifiable from this
environment — so no endpoint is invented here.
"""

from __future__ import annotations

from BackEnd.Services.commerce.connectors.takealot.client import TakealotClient
from BackEnd.Services.commerce.connectors.takealot.exceptions import (
    TakealotUnsupportedError,
)


class TakealotFacilities:
    def __init__(self, client: TakealotClient):
        self.client = client

    def fetch_facilities(self):
        """GATED: no verifiable facility-listing endpoint; DC context is
        imported per sale line via the documented dc / customer_dc /
        stock_source_region fields."""
        raise TakealotUnsupportedError(
            "Takealot facility listing endpoint unconfirmed. Distribution-"
            "centre context (dc, customer_dc, stock_source_region) is "
            "imported with each documented sale line instead.")
