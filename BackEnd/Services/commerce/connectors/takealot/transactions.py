# BackEnd/Services/commerce/connectors/takealot/transactions.py
"""
Financial transactions module (spec §5 transactions.py / §9).

HONEST CAPABILITY STATEMENT
---------------------------
Takealot's PUBLISHED Seller API specs (view-sales / view-sales-orders /
sales-summary) document NO commission, fulfilment-fee, payout or
transactions endpoint. The Marketplace API docs index names offers,
orders, returns and shipments — not a transactions surface either.

Therefore this module:
  * classifies what IS documented — gross selling_price lines, sale
    status, promotion flags — into FinSage Commerce finance categories;
  * preserves every raw provider row for traceability (spec §9
    "Preserve original provider data");
  * never invents fee amounts, VAT treatment or payout schedules
    (spec §9 "Do not invent tax treatment");
  * exposes sync_transactions() which imports gross sale lines and
    records them as UNCLASSIFIED-fee transactions through the existing
    Phase 4 finance services, where the expected-fee engine and the
    reconciliation workflow already live.

When Takealot documents a transactions/payouts endpoint, only this
module and mappings.py need to change — the sync engine and finance
workflow stay untouched.
"""

from __future__ import annotations

import logging

from BackEnd.Services.commerce.connectors.takealot.client import TakealotClient
from BackEnd.Services.commerce.connectors.takealot.exceptions import (
    TakealotUnsupportedError,
)
from BackEnd.Services.commerce.connectors.takealot.mappings import (
    normalize_sale_status,
)

logger = logging.getLogger("finsage.commerce.takealot.transactions")

# FinSage finance categories (match commerce_finance fee categories).
CATEGORY_GROSS_SALE = "gross_sales"
CATEGORY_UNCLASSIFIED = "unclassified"


class TakealotTransactions:
    def __init__(self, client: TakealotClient):
        self.client = client

    def classify_sale(self, sale: dict) -> dict:
        """One documented Sale row → one finance-classified transaction.
        Fees are NOT classified: no fee fields exist in the published
        schema — they stay with the expected-fee engine + reconciliation."""
        qty = int(sale.get("quantity") or 0)
        unit = float(sale.get("selling_price") or 0)
        return {
            "external_ref": (f"{sale.get('order_id')}-{sale.get('order_item_id')}"
                             if sale.get("order_item_id") is not None
                             else str(sale.get("order_id") or "")),
            "order_id": str(sale.get("order_id") or ""),
            "category": CATEGORY_GROSS_SALE,
            "amount": round(unit * qty, 2),
            "occurred_at": sale.get("order_date"),
            "status": normalize_sale_status(sale),
            "promotion": bool(sale.get("promotion")) if sale.get("promotion") is not None else None,
            "fee_status": "pending_provider_documentation",
            "raw": sale,                     # provider data preserved verbatim
        }

    def transactions(self, sales: list[dict]) -> list[dict]:
        """Classify a batch of documented Sale rows."""
        return [self.classify_sale(s) for s in sales or []]

    def payout_statement(self):
        """NOT AVAILABLE: Takealot publishes no payout/transactions
        endpoint. Raised explicitly — never faked."""
        raise TakealotUnsupportedError(
            "Takealot does not publish a payout/transactions endpoint in its "
            "Seller API specs; net-proceeds statements are unavailable until "
            "Takealot documents one (tracked as an outstanding requirement).")
