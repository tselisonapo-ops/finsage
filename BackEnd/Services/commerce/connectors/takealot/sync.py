# BackEnd/Services/commerce/connectors/takealot/sync.py
"""
Synchronization coordinator (spec §5 sync.py / §7).

One TakealotSync per connection. Only DOCUMENTED operations are exposed;
gated ones raise TakealotUnsupportedError so the sync engine records an
honest per-module status (spec §7 "Only expose operations actually
implemented and documented").

    sync_seller()        identity derivation (documented offers data)
    sync_offers()        offers → canonical listings (+ stock levels)
    sync_sales()         sales/orders → canonical orders (idempotent at
                         the engine layer: external refs per company)
    sync_transactions()  sale-line classification → finance import
                         (fees pending provider documentation)
    sync_balances()      UNSUPPORTED (no documented endpoint) — the
                         derived snapshot lives in balances.py and is
                         computed from imported data by the caller.
    sync_shipments()     GATED (paths unconfirmed)
    sync_returns()       GATED (paths unconfirmed)
    sync_facilities()    GATED (paths unconfirmed)
    sync_all()           seller + offers + sales + transactions

Checkpoints: incremental sales sync passes start_date = the caller's
last checkpoint (channel.last_synced_at); everything is idempotent at
the sync-runner layer (dedupe by provider + external ref within the
company schema, spec §6/§7).
"""

from __future__ import annotations

import logging

from BackEnd.Services.commerce.connectors.takealot.auth import verify_connection
from BackEnd.Services.commerce.connectors.takealot.balances import TakealotBalances
from BackEnd.Services.commerce.connectors.takealot.client import TakealotClient
from BackEnd.Services.commerce.connectors.takealot.exceptions import (
    TakealotUnsupportedError,
)
from BackEnd.Services.commerce.connectors.takealot.facilities import TakealotFacilities
from BackEnd.Services.commerce.connectors.takealot.offers import TakealotOffers
from BackEnd.Services.commerce.connectors.takealot.returns import TakealotReturns
from BackEnd.Services.commerce.connectors.takealot.sales import TakealotSales
from BackEnd.Services.commerce.connectors.takealot.seller import TakealotSeller
from BackEnd.Services.commerce.connectors.takealot.shipments import TakealotShipments
from BackEnd.Services.commerce.connectors.takealot.transactions import TakealotTransactions

logger = logging.getLogger("finsage.commerce.takealot.sync")


class TakealotSync:
    def __init__(self, credentials: dict, timeout: int = 20):
        self.client = TakealotClient(credentials, timeout=timeout)
        self.seller = TakealotSeller(self.client)
        self.offers = TakealotOffers(self.client)
        self.sales = TakealotSales(self.client)
        self.transactions = TakealotTransactions(self.client)
        self.balances = TakealotBalances(self.client)
        self.shipments = TakealotShipments(self.client)
        self.returns = TakealotReturns(self.client)
        self.facilities = TakealotFacilities(self.client)

    # ── documented, implemented ─────────────────────────────────
    def sync_seller(self) -> dict:
        return self.seller.identity()

    def sync_offers(self, *, max_pages: int = 50) -> dict:
        listings = self.offers.list_offers(max_pages=max_pages)
        return {"listings": listings, "fetched": len(listings)}

    def sync_sales(self, *, start_date: str, end_date: str,
                   sku: str | None = None, order_id: str | None = None,
                   max_pages: int = 50) -> dict:
        orders = self.sales.orders(start_date=start_date, end_date=end_date,
                                   sku=sku, order_id=order_id,
                                   max_pages=max_pages)
        return {"orders": orders, "fetched": len(orders)}

    def sync_transactions(self, *, start_date: str, end_date: str,
                          max_pages: int = 50) -> dict:
        sales_rows = self.sales.view_sales(start_date=start_date,
                                           end_date=end_date,
                                           max_pages=max_pages)
        classified = self.transactions.transactions(sales_rows)
        return {"transactions": classified, "fetched": len(classified)}

    def sync_all(self, *, start_date: str, end_date: str,
                 max_pages: int = 50) -> dict:
        """Full documented sync: seller + offers + sales + transactions."""
        return {
            "seller": self.sync_seller(),
            "offers": self.sync_offers(max_pages=max_pages),
            "sales": self.sync_sales(start_date=start_date, end_date=end_date,
                                     max_pages=max_pages),
            "transactions": self.sync_transactions(start_date=start_date,
                                                   end_date=end_date,
                                                   max_pages=max_pages),
        }

    # ── gated — not documented ──────────────────────────────────
    def sync_balances(self) -> dict:
        raise TakealotUnsupportedError(
            "balances: Takealot publishes no balance endpoint — the "
            "FinSage-derived snapshot is available via balances.py.")

    def sync_shipments(self) -> dict:
        raise TakealotUnsupportedError(
            "shipments: endpoint paths pending confirmation with an "
            "authorized seller account.")

    def sync_returns(self) -> dict:
        raise TakealotUnsupportedError(
            "returns: endpoint paths pending confirmation with an "
            "authorized seller account.")

    def sync_facilities(self) -> dict:
        raise TakealotUnsupportedError(
            "facilities: endpoint paths pending confirmation; DC context "
            "arrives with each documented sale line.")
