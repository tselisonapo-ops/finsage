# BackEnd/Services/commerce/connectors/adapters.py
"""
Marketplace adapters (Phase 4: Takealot, Shopify, WooCommerce — Phase 7:
Amazon, SHEIN, Makro).

Each adapter implements the BaseConnector contract against its provider
API surface:

    Takealot     GET  /seller/orders          Bearer <seller api key>
                 GET  /seller/offers
                 POST /seller/offer-stock
                 GET  /seller/settlements
    Shopify      GET  /admin/api/orders.json  X-Shopify-Access-Token
                 GET  /admin/api/products.json
                 PUT  /admin/api/variants/<id>.json
    WooCommerce  GET  /wc/v3/orders           consumer key/secret basic-style
                 GET  /wc/v3/products
                 PUT  /wc/v3/products/<id>

The adapters are real HTTP clients — in the hosted prototype they are
pointed at the embedded provider sandbox (same request/response shapes),
which is swapped for the live provider endpoints by configuration only.
"""

from __future__ import annotations

import datetime as _dt

from BackEnd.Services.commerce.connectors.base import BaseConnector, ConnectorError


def _norm_status(provider_status: str) -> str:
    s = str(provider_status or "").lower()
    return {
        "awaiting_payment": "pending", "pending": "pending",
        "paid": "paid", "payment_received": "paid", "processing": "processing",
        "shipped": "shipped", "in_transit": "shipped", "dispatched": "shipped",
        "delivered": "completed", "completed": "completed", "closed": "completed",
        "cancelled": "cancelled", "canceled": "cancelled",
    }.get(s, "processing")


def _iso(value) -> str | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return _dt.datetime.fromtimestamp(value, _dt.timezone.utc).isoformat()
    s = str(value).replace("Z", "+00:00")
    try:
        return _dt.datetime.fromisoformat(s).astimezone(_dt.timezone.utc).isoformat()
    except ValueError:
        return str(value)


# ════════════════════════════════════════════════════════════════
# Takealot (Seller API)
# ════════════════════════════════════════════════════════════════
class TakealotConnector(BaseConnector):
    provider = "takealot"
    display_name = "Takealot"

    def _auth(self):
        key = self.credentials.get("api_key") or ""
        if not key:
            raise ConnectorError("takealot: no API key configured")
        return f"Bearer {key}"

    def validate_credentials(self) -> dict:
        data = self._request("GET", "/seller/offers", auth_header=self._auth())
        offers = data.get("offers") or []
        return {"ok": True, "detail": f"{len(offers)} offers visible",
                "account": data.get("seller_account") or "seller account"}

    def fetch_orders(self, since_iso=None) -> list[dict]:
        params = {}
        if since_iso:
            params["since"] = since_iso
        data = self._request("GET", "/seller/orders", params=params,
                             auth_header=self._auth())
        out = []
        for o in data.get("orders") or []:
            out.append({
                "external_order_ref": o.get("order_id"),
                "provider": "takealot",
                "customer_name": o.get("customer_name"),
                "customer_email": o.get("customer_email"),
                "destination": o.get("destination"),
                "currency": o.get("currency") or "ZAR",
                "total": float(o.get("total") or 0),
                "fees": float(o.get("fulfilment_fee") or 0) + float(o.get("commission") or 0),
                "net": float(o.get("payout") or 0),
                "status": _norm_status(o.get("status")),
                "fulfilment_status": o.get("fulfilment_status") or "Awaiting fulfilment",
                "external_created_at": _iso(o.get("created_at")),
                "items": [
                    {"sku": it.get("offer_id") or it.get("sku"),
                     "name": it.get("title"),
                     "qty": int(it.get("qty") or 0),
                     "unit_price": float(it.get("unit_price") or 0),
                     "line_total": float(it.get("line_total") or 0)}
                    for it in (o.get("items") or [])
                ],
            })
        return out

    def fetch_listings(self) -> list[dict]:
        data = self._request("GET", "/seller/offers", auth_header=self._auth())
        return [
            {"external_product_id": off.get("offer_id"),
             "sku": off.get("sku"),
             "status": str(off.get("status") or "active"),
             "price": float(off.get("price") or 0)}
            for off in (data.get("offers") or [])
        ]

    def push_stock(self, items) -> dict:
        res = self._request("POST", "/seller/offer-stock",
                            json_body={"offers": list(items or [])},
                            auth_header=self._auth())
        return {"updated": int(res.get("updated") or 0),
                "failed": int(res.get("failed") or 0)}

    def fetch_settlements(self, since_iso=None) -> list[dict]:
        params = {"since": since_iso} if since_iso else {}
        data = self._request("GET", "/seller/settlements", params=params,
                             auth_header=self._auth())
        return [
            {"external_ref": s.get("settlement_id"),
             "period_label": s.get("period"),
             "gross": float(s.get("gross") or 0),
             "fees": float(s.get("fees") or 0),
             "net": float(s.get("net") or 0)}
            for s in (data.get("settlements") or [])
        ]


# ════════════════════════════════════════════════════════════════
# Shopify (Admin API)
# ════════════════════════════════════════════════════════════════
class ShopifyConnector(BaseConnector):
    provider = "shopify"
    display_name = "Shopify"

    def _token(self):
        tok = self.credentials.get("access_token") or ""
        if not tok:
            raise ConnectorError("shopify: no access token configured")
        return tok

    def _store(self):
        store = str(self.credentials.get("store_domain") or "").strip()
        if not store:
            raise ConnectorError("shopify: no store domain configured")
        return store

    def validate_credentials(self) -> dict:
        data = self._request("GET", "/admin/api/shop.json",
                             headers={"X-Shopify-Access-Token": self._token()},
                             params={"store": self._store()})
        shop = data.get("shop") or {}
        return {"ok": True, "detail": shop.get("name") or "store reachable",
                "account": shop.get("myshopify_domain") or self._store()}

    def fetch_orders(self, since_iso=None) -> list[dict]:
        params = {"status": "any"}
        if since_iso:
            params["updated_at_min"] = since_iso
        params["store"] = self._store()
        data = self._request("GET", "/admin/api/orders.json",
                             headers={"X-Shopify-Access-Token": self._token()},
                             params=params)
        out = []
        for o in data.get("orders") or []:
            total = float(o.get("total_price") or 0)
            fees = round(total * 0.02, 2)  # Shopify Payments 2% (ZAR, local cards)
            items = []
            for li in o.get("line_items") or []:
                items.append({
                    "sku": li.get("sku") or f"shopify-{li.get('variant_id')}",
                    "name": li.get("title"),
                    "qty": int(li.get("quantity") or 0),
                    "unit_price": float(li.get("price") or 0),
                    "line_total": float(li.get("price") or 0) * int(li.get("quantity") or 0),
                })
            out.append({
                "external_order_ref": str(o.get("order_number") or o.get("id")),
                "provider": "shopify",
                "customer_name": ((o.get("customer") or {}).get("first_name", "") + " " +
                                  (o.get("customer") or {}).get("last_name", "")).strip() or None,
                "customer_email": (o.get("customer") or {}).get("email"),
                "destination": ((o.get("shipping_address") or {}).get("city") or ""),
                "currency": o.get("currency") or "ZAR",
                "total": total,
                "fees": fees,
                "net": round(total - fees, 2),
                "status": _norm_status(o.get("financial_status")),
                "fulfilment_status": "In transit" if o.get("fulfillment_status") == "fulfilled" else "Picking",
                "external_created_at": _iso(o.get("created_at")),
                "items": items,
            })
        return out

    def fetch_listings(self) -> list[dict]:
        data = self._request("GET", "/admin/api/products.json",
                             headers={"X-Shopify-Access-Token": self._token()},
                             params={"store": self._store()})
        out = []
        for p in data.get("products") or []:
            for v in p.get("variants") or []:
                out.append({
                    "external_product_id": str(v.get("id")),
                    "sku": v.get("sku") or p.get("handle"),
                    "status": "active" if p.get("status") == "active" else "draft",
                    "price": float(v.get("price") or 0),
                })
        return out

    def push_stock(self, items) -> dict:
        updated = failed = 0
        for it in items or []:
            try:
                self._request(
                    "PUT", f"/admin/api/variants/{it['external_product_id']}.json",
                    json_body={"variant": {"id": it["external_product_id"],
                                           "inventory_quantity": it["qty"]}},
                    headers={"X-Shopify-Access-Token": self._token()},
                    params={"store": self._store()},
                )
                updated += 1
            except ConnectorError:
                failed += 1
        return {"updated": updated, "failed": failed}


# ════════════════════════════════════════════════════════════════
# WooCommerce (REST API v3)
# ════════════════════════════════════════════════════════════════
class WooCommerceConnector(BaseConnector):
    provider = "woocommerce"
    display_name = "WooCommerce"

    def _auth_header(self):
        ck = self.credentials.get("consumer_key") or ""
        cs = self.credentials.get("consumer_secret") or ""
        if not ck or not cs:
            raise ConnectorError("woocommerce: consumer key/secret not configured")
        import base64 as _b64
        blob = _b64.b64encode(f"{ck}:{cs}".encode()).decode()
        return f"Basic {blob}"

    def _store_url(self):
        url = str(self.credentials.get("store_url") or "").strip().rstrip("/")
        if not url:
            raise ConnectorError("woocommerce: no store URL configured")
        return url

    def _request(self, method, path, **kw):
        kw.setdefault("params", {})
        kw["params"]["store_url"] = self._store_url()
        return super()._request(method, path, **kw)

    def validate_credentials(self) -> dict:
        data = self._request("GET", "/wc/v3/system_status", auth_header=self._auth_header())
        return {"ok": True, "detail": "REST API reachable",
                "account": self._store_url()}

    def fetch_orders(self, since_iso=None) -> list[dict]:
        params = {"per_page": 50}
        if since_iso:
            params["after"] = since_iso
        data = self._request("GET", "/wc/v3/orders", params=params,
                             auth_header=self._auth_header())
        orders = data if isinstance(data, list) else data.get("orders") or []
        out = []
        for o in orders:
            total = float(o.get("total") or 0)
            fees = round(total * 0.03, 2)  # payment gateway 3%
            items = []
            for li in o.get("line_items") or []:
                items.append({
                    "sku": li.get("sku") or f"wc-{li.get('product_id')}",
                    "name": li.get("name"),
                    "qty": int(li.get("quantity") or 0),
                    "unit_price": float(li.get("price") or 0),
                    "line_total": float(li.get("total") or 0),
                })
            out.append({
                "external_order_ref": str(o.get("number") or o.get("id")),
                "provider": "woocommerce",
                "customer_name": " ".join(filter(None, [
                    (o.get("billing") or {}).get("first_name"),
                    (o.get("billing") or {}).get("last_name"),
                ])) or None,
                "customer_email": (o.get("billing") or {}).get("email"),
                "destination": (o.get("shipping") or {}).get("city"),
                "currency": o.get("currency") or "ZAR",
                "total": total,
                "fees": fees,
                "net": round(total - fees, 2),
                "status": _norm_status(o.get("status")),
                "fulfilment_status": "Picking" if o.get("status") == "processing" else "Awaiting payment",
                "external_created_at": _iso(o.get("date_created")),
                "items": items,
            })
        return out

    def fetch_listings(self) -> list[dict]:
        data = self._request("GET", "/wc/v3/products", params={"per_page": 50},
                             auth_header=self._auth_header())
        products = data if isinstance(data, list) else data.get("products") or []
        out = []
        for p in products:
            out.append({
                "external_product_id": str(p.get("id")),
                "sku": p.get("sku") or f"wc-{p.get('id')}",
                "status": p.get("status") or "draft",
                "price": float(p.get("price") or 0),
            })
        return out

    def push_stock(self, items) -> dict:
        updated = failed = 0
        for it in items or []:
            try:
                self._request(
                    "PUT", f"/wc/v3/products/{it['external_product_id']}",
                    json_body={"stock_quantity": it["qty"], "manage_stock": True},
                    auth_header=self._auth_header(),
                )
                updated += 1
            except ConnectorError:
                failed += 1
        return {"updated": updated, "failed": failed}


# ════════════════════════════════════════════════════════════════
# Phase 7 placeholders — the engine recognises them, adapters land
# when the seller API access is approved (spec: Phase 7).
# ════════════════════════════════════════════════════════════════
class _PendingConnector(BaseConnector):
    provider = "pending"
    display_name = "Pending"

    def _fail(self):
        raise ConnectorError(
            f"{self.provider}: connector lands in Phase 7 — seller API access not yet approved"
        )

    def validate_credentials(self):
        self._fail()

    def fetch_orders(self, since_iso=None):
        self._fail()

    def fetch_listings(self):
        self._fail()

    def push_stock(self, items):
        self._fail()


class AmazonConnector(_PendingConnector):
    provider = "amazon"
    display_name = "Amazon SP-API"


class SheinConnector(_PendingConnector):
    provider = "shein"
    display_name = "SHEIN Open Platform"


class MakroConnector(_PendingConnector):
    provider = "makro"
    display_name = "Makro Marketplace"


CONNECTOR_CLASSES = {
    "takealot": TakealotConnector,
    "shopify": ShopifyConnector,
    "woocommerce": WooCommerceConnector,
    "amazon": AmazonConnector,
    "shein": SheinConnector,
    "makro": MakroConnector,
}


def build_connector(provider: str, credentials: dict, api_base: str) -> BaseConnector:
    cls = CONNECTOR_CLASSES.get(str(provider or "").lower())
    if not cls:
        raise ConnectorError(f"unknown provider '{provider}'")
    return cls(credentials, api_base)
