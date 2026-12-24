# BackEnd/Services/commerce/connectors/takealot/mappings.py
"""
Field mappings — Takealot documented fields → FinSage Commerce canonical
shapes. Every mapping cites the documented source (spec §3).

The `Sale` schema below is quoted verbatim from Takealot's published
OpenAPI spec for "view sales orders" (takealot-view-sales-orders-api,
version 2.0, artifacts.apis.io):

    Sale: shipment_id, shipment_state_id, po_number, shipment_name,
          offer_id, product_title, takealot_url_mobi, sku, tsin,
          order_id, order_item_id, quantity, selling_price, dc,
          customer_dc, order_date, sale_status (boolean), promotion,
          customer, stock_source_region

Consequences recorded honestly (spec §9 / §12):
  * A `Sale` row is an ORDER ITEM (order_id + order_item_id) — the
    connector groups rows by order_id into one canonical order.
  * The documented schema carries NO commission / fulfilment-fee /
    payout fields. Fee amounts therefore arrive via FinSage's own
    expected-fee engine and are reconciled when Takealot documents a
    transactions/payouts surface — no fee figures are invented here.
  * `sale_status` is a boolean; `shipment_state_id` is an integer whose
    label semantics are NOT published — the raw value is preserved and
    mapped conservatively (unknown → "processing").
"""

from __future__ import annotations

from BackEnd.Services.commerce.connectors.takealot.exceptions import (
    TakealotUnsupportedError,
)

SELLER_API_VERSION = "v2"


def build_sales_filters(*, start_date: str | None = None,
                        end_date: str | None = None,
                        sku: str | None = None,
                        product_title: str | None = None,
                        tsin: str | None = None,
                        order_id: str | None = None) -> dict:
    """Documented query parameters of GET /{v}/sales/orders:
    start_date + end_date are REQUIRED; sku, product_title, tsin,
    order_id optional. (GET /{v}/sales additionally documents the
    semicolon `filters` list — we use the explicit query parameters,
    which both sales endpoints share.)"""
    params: dict = {}
    if start_date:
        params["start_date"] = start_date
    if end_date:
        params["end_date"] = end_date
    if sku:
        params["sku"] = sku
    if product_title:
        params["product_title"] = product_title
    if tsin:
        params["tsin"] = tsin
    if order_id:
        params["order_id"] = order_id
    return params


def normalize_sale_status(sale: dict) -> str:
    """Conservative status mapping from DOCUMENTED fields only.

    sale_status (boolean)  — True: a successful sale line; False: not
                             completed (cancelled / failed).
    shipment_state_id      — integer referencing the shipment state;
                             present ⇒ the line is in the fulfilment
                             flow (shipment_id/shipment_name accompany
                             it). NULL ⇒ no shipment recorded yet.

    Mapping: False → cancelled; True + no shipment state → paid
    (money received, fulfilment pending); True + shipment state →
    shipped. Raw shipment_state_id is always preserved in order meta —
    no unpublished state labels are invented.
    """
    if sale.get("sale_status") is False:
        return "cancelled"
    if sale.get("sale_status") is True:
        if sale.get("shipment_state_id") is not None:
            return "shipped"
        return "paid"
    return "processing"


def sale_line_to_item(sale: dict) -> dict:
    """One documented Sale row → one canonical order item."""
    qty = int(sale.get("quantity") or 0)
    unit = float(sale.get("selling_price") or 0)
    return {
        # Takealot's own identifiers, preserved for traceability:
        "sku": str(sale.get("sku") or ""),
        "offer_id": sale.get("offer_id"),
        "tsin": sale.get("tsin"),
        "order_item_id": sale.get("order_item_id"),
        "name": sale.get("product_title") or sale.get("sku"),
        "qty": qty,
        "unit_price": unit,
        "line_total": round(unit * qty, 2),
        # fulfillment context (documented fields, raw):
        "dc": sale.get("dc"),
        "customer_dc": sale.get("customer_dc"),
        "stock_source_region": sale.get("stock_source_region"),
        "promotion": bool(sale.get("promotion")) if sale.get("promotion") is not None else None,
    }


def group_sales_into_orders(sales: list[dict]) -> list[dict]:
    """Group documented Sale rows (order items) into canonical orders —
    one order per order_id, earliest order_date wins, gross = Σ selling
    price × qty. Fee fields are NOT documented by Takealot: `fees` stays
    None so downstream engines classify instead of fabricating."""
    orders: dict[str, dict] = {}
    for sale in sales or []:
        order_id = str(sale.get("order_id") or "")
        if not order_id or order_id == "None":
            continue
        item = sale_line_to_item(sale)
        o = orders.get(order_id)
        if o is None:
            o = {
                "external_order_ref": order_id,
                "provider": "takealot",
                "customer_name": (sale.get("customer") or None),
                "customer_email": None,        # not documented on Sale
                "destination": (sale.get("customer_dc") or sale.get("dc")),
                "currency": "ZAR",             # Takealot trades in ZAR
                "total": 0.0,
                "fees": None,                  # pending documented payout data
                "net": None,
                "status": normalize_sale_status(sale),
                "fulfilment_status": None,     # shipment_state_id preserved raw
                "external_created_at": sale.get("order_date"),
                "items": [],
                "meta": {
                    "po_number": sale.get("po_number"),
                    "shipment_id": sale.get("shipment_id"),
                    "shipment_name": sale.get("shipment_name"),
                    "shipment_state_id": sale.get("shipment_state_id"),
                    "takealot_url_mobi": sale.get("takealot_url_mobi"),
                },
            }
            orders[order_id] = o
        o["items"].append(item)
        o["total"] = round(o["total"] + item["line_total"], 2)
        # Any non-completed line demotes the whole order's status view.
        if item["qty"] and sale.get("sale_status") is False:
            o["status"] = "cancelled"
    return list(orders.values())


def offer_to_listing(offer: dict) -> dict:
    """Documented V2Offer fields → canonical listing.
    V2Offer: tsin_id, offer_id, sku, barcode, product_label_number,
    selling_price, rrp, leadtime_days, leadtime_stock[], status, title,
    offer_url, stock_cover[], sales_units[], discount, discount_shown,
    storage_fee_eligible."""
    status = str(offer.get("status") or "")
    # Documented offer status strings include "Buyable" / "Not Buyable" /
    # "Disabled by Seller" (update-offer spec). Canonical mapping:
    if status.lower() in ("buyable", "active", "live", "published"):
        listing_status = "active"
    elif "disabled" in status.lower():
        listing_status = "disabled"
    else:
        listing_status = status or "unknown"
    return {
        "external_product_id": str(offer.get("offer_id") or ""),
        "sku": str(offer.get("sku") or ""),
        "barcode": str(offer.get("barcode") or ""),
        "tsin": offer.get("tsin_id"),
        "title": offer.get("title"),
        "status": listing_status,
        "price": float(offer.get("selling_price") or 0),   # integer rands
        "rrp": float(offer.get("rrp") or 0),
        "leadtime_days": offer.get("leadtime_days"),
        "stock": _offer_stock_total(offer),
        "offer_url": offer.get("offer_url"),
    }


def _offer_stock_total(offer: dict) -> int:
    """Σ quantity_available across documented stock blocks
    (leadtime_stock[] / stock_cover[] / warehouse stock)."""
    total = 0
    for block in (offer.get("leadtime_stock") or []) + (offer.get("warehouse_stock") or []):
        qty = block.get("quantity_available") if isinstance(block, dict) else None
        if qty:
            total += int(qty)
    return total


def offer_identifier(offer: dict) -> str:
    """Documented identifier convention (update/get-offer specs):
    prepend ID / BARCODE / SKU, e.g. 'ID234', 'BARCODE3223', 'SKUDF22'."""
    if offer.get("offer_id"):
        return f"ID{offer['offer_id']}"
    if offer.get("barcode"):
        return f"BARCODE{offer['barcode']}"
    if offer.get("sku"):
        return f"SKU{offer['sku']}"
    raise TakealotUnsupportedError("offer has no documented identifier")


def build_offer_update(*, price: float | None = None,
                       leadtime_days: int | None = None,
                       disable: bool | None = None) -> dict:
    """Body for PATCH /v2/offers/offer/{identifier} — ONLY the fields the
    published V2OfferSingleUpdate schema documents as writable:
    sku, selling_price (positive whole number — integer rands), rrp,
    leadtime_days (-1 removes), leadtime_stock (merchant_warehouse_id +
    quantity), status (Disable | Re-enable)."""
    body: dict = {}
    if price is not None:
        body["selling_price"] = max(1, int(round(float(price))))
    if leadtime_days is not None:
        body["leadtime_days"] = int(leadtime_days)
    if disable is True:
        body["status"] = "Disable"
    elif disable is False:
        body["status"] = "Re-enable"
    if not body:
        raise TakealotUnsupportedError("no writable fields supplied for offer update")
    return body
