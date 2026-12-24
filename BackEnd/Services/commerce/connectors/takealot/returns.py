# BackEnd/Services/commerce/connectors/takealot/returns.py
"""
Returns module — GATED (spec §5 returns.py, §8, §9).

Same gating rationale as shipments.py: the Marketplace API docs index
names "returns" among its resources, but the documented paths/schemas
are unverified from this environment, and nothing in the published
Seller API specs covers returns. Nothing is invented or called.

POLICY (already enforced engine-wide, restated per spec §5): when return
import lands, returned goods will NOT automatically return to available
inventory — they follow FinSage's inventory inspection and disposition
workflow (stocktakes → review → approve → ledger adjustment).
"""

from __future__ import annotations

from BackEnd.Services.commerce.connectors.takealot.client import TakealotClient
from BackEnd.Services.commerce.connectors.takealot.exceptions import (
    TakealotUnsupportedError,
)


class TakealotReturns:
    def __init__(self, client: TakealotClient):
        self.client = client

    def fetch_returns(self):
        """GATED: exact returns endpoint path unconfirmed."""
        raise TakealotUnsupportedError(
            "Takealot return retrieval is pending confirmation of the "
            "documented endpoint paths. Imported orders preserve sale "
            "status; returns will follow the inspection & disposition "
            "workflow — never auto-restocking.")
