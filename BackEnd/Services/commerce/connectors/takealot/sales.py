# BackEnd/Services/commerce/connectors/takealot/sales.py
"""
Sales module — documented operations only (spec §5 sales.py).

Documented surface (Seller API v2, published OpenAPI specs):

  GET /{v}/sales                filters: start_date, end_date, sku,
                                product_title, tsin, dc, customer_dc,
                                sale_status, po_number, order_id,
                                promotion (semicolon `filters` list)
                                + page_number / page_size (≤100)
  GET /{v}/sales/orders         explicit query params: start_date and
                                end_date REQUIRED; sku, product_title,
                                tsin, order_id optional; page_number /
                                page_size (≤100). Response:
                                {page_summary, sales: [Sale…]}
  GET /{v}/sales/orders/{order_id}/customer_invoices_credit_notes
  GET /{v}/sales/summary

Takealot's sales endpoints are READ-ONLY reporting surfaces — they do
not document order-management actions (accept, cancel, waybill). Those
stay in FinSage's own Fulfilment workspace.
"""

from __future__ import annotations

import logging

from BackEnd.Services.commerce.connectors.takealot.client import (
    TakealotClient, SELLER_API_VERSION, MAX_PAGE_SIZE,
)
from BackEnd.Services.commerce.connectors.takealot.mappings import (
    build_sales_filters, group_sales_into_orders,
)

logger = logging.getLogger("finsage.commerce.takealot.sales")


class TakealotSales:
    def __init__(self, client: TakealotClient):
        self.client = client

    def view_sales(self, *, start_date: str | None = None,
                   end_date: str | None = None,
                   sku: str | None = None, order_id: str | None = None,
                   page_size: int = MAX_PAGE_SIZE,
                   max_pages: int = 50) -> list[dict]:
        """Raw documented Sale rows from GET /{v}/sales/orders
        (start_date/end_date required by that endpoint)."""
        params = build_sales_filters(start_date=start_date, end_date=end_date,
                                     sku=sku, order_id=order_id)
        return self.client.paginate(f"/{SELLER_API_VERSION}/sales/orders",
                                    surface="seller_v2", params=params,
                                    page_size=page_size, max_pages=max_pages)

    def orders(self, *, start_date: str, end_date: str,
               sku: str | None = None, order_id: str | None = None,
               page_size: int = MAX_PAGE_SIZE,
               max_pages: int = 50) -> list[dict]:
        """Documented Sale rows → canonical FinSage orders (grouped by
        order_id; fee fields intentionally None — see mappings.py)."""
        sales = self.view_sales(start_date=start_date, end_date=end_date,
                                sku=sku, order_id=order_id,
                                page_size=page_size, max_pages=max_pages)
        orders = group_sales_into_orders(sales)
        logger.info("takealot sales: %d Sale rows → %d canonical orders",
                    len(sales), len(orders))
        return orders

    def sales_summary(self) -> dict:
        """GET /{v}/sales/summary — documented aggregate view."""
        return self.client.request(
            "GET", f"/{SELLER_API_VERSION}/sales/summary", surface="seller_v2")

    def customer_invoices(self, order_id: str) -> dict:
        """GET /{v}/sales/orders/{order_id}/customer_invoices_credit_notes
        — customer invoices / credit notes for one order."""
        return self.client.request(
            "GET",
            f"/{SELLER_API_VERSION}/sales/orders/{order_id}/customer_invoices_credit_notes",
            surface="seller_v2")
