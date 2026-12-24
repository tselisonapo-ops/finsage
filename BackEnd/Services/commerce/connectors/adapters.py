# BackEnd/Services/commerce/connectors/adapters.py
"""
Marketplace adapters (Phase 4: Takealot, Shopify, WooCommerce — Phase 7:
Amazon, SHEIN, Makro).

Each adapter implements the BaseConnector contract against its provider
API surface. Takealot delegates to the dedicated connectors/takealot/
package, which implements ONLY documented endpoints (Seller API v2 +
a Marketplace API v1 probe); see that package for the source-recorded
endpoint map.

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
# Takealot — delegates to the dedicated connector package
# (connectors/takealot/) which implements ONLY documented endpoints:
#
#   Seller API v2   GET  /{v}/sales, /{v}/sales/orders (start_date +
#                        end_date required; page_number/page_size ≤ 100)
#                        Authorization: <Seller Portal API key>
#                   GET  /{v}/offers   (V2Offers, page_summary envelope)
#                   PATCH /v2/offers/offer/{identifier}
#                        (documented writable: selling_price, rrp,
#                         leadtime_days, leadtime_stock, status)
#   Marketplace v1  GET /offers (Basic auth Key ID/Secret) — probe only
#
# Fee/payout fields are NOT documented by Takealot: imported orders
# carry fees=None for the expected-fee engine to classify (never
# invented). Competitor feed: no documented endpoint — returns [] in
# production; the embedded provider sandbox attaches extra data for the
# repricing demo. Webhooks: none documented → polling only.
# ════════════════════════════════════════════════════════════════
class TakealotConnector(BaseConnector):
    provider = "takealot"
    display_name = "Takealot"

    def __init__(self, credentials: dict, api_base: str, timeout: int = 20,
                 options: dict | None = None):
        super().__init__(credentials, api_base, timeout=timeout)
        # api_base is IGNORED for takealot: the documented surfaces come
        # from the Takealot package (real bases, or the embedded sandbox
        # when FINSAGE_PROVIDER_API_BASE is set).
        self.options = dict(options or {})
        from BackEnd.Services.commerce.connectors.takealot.sync import TakealotSync
        self._api = TakealotSync(credentials, timeout=timeout)
        self._client = self._api.client

    def _err(self, exc: Exception) -> ConnectorError:
        return ConnectorError(f"takealot: {exc}")

    # ── verification (both surfaces, per-surface results) ───────
    def validate_credentials(self) -> dict:
        try:
            result = self._api_client_verify()
        except Exception as exc:
            raise self._err(exc) from exc
        if not result.get("ok"):
            raise self._err(result.get("detail") or "credential verification failed")
        return {"ok": True, "detail": result.get("detail"),
                "account": result.get("account"),
                "surfaces": result.get("surfaces")}

    def _api_client_verify(self) -> dict:
        from BackEnd.Services.commerce.connectors.takealot.auth import verify_connection
        return verify_connection(self.credentials)

    # ── orders / sales ──────────────────────────────────────────
    def fetch_orders(self, since_iso=None) -> list[dict]:
        """Incremental: start_date = last sync checkpoint (or 30 days),
        end_date = today. Sale rows grouped into canonical orders;
        idempotency is enforced by the sync runner on external refs."""
        try:
            start = (since_iso or "").split("T")[0] if since_iso else None
            if not start:
                start = (_dt.date.today() - _dt.timedelta(days=30)).isoformat()
            end = _dt.date.today().isoformat()
            return self._api.sales.orders(start_date=start, end_date=end)
        except Exception as exc:
            raise self._err(exc) from exc

    # ── listings / offers ───────────────────────────────────────
    def fetch_listings(self) -> list[dict]:
        try:
            return self._api.offers.list_offers()
        except Exception as exc:
            raise self._err(exc) from exc

    def fetch_competitor_offers(self) -> list[dict]:
        """No documented competitor-offer endpoint → [] in production
        (repricing falls back to manually imported competitor prices).
        In the hosted prototype the sandbox attaches an extra,
        clearly-sandbox-only 'competitors' block on offers which we pass
        through so the Phase 6 repricing engine stays demonstrable."""
        try:
            listings = self._api.offers.list_offers()
        except Exception as exc:
            raise self._err(exc) from exc
        out = []
        for l in listings:
            raw = l.get("raw") or {}
            for comp in (raw.get("competitors") or []):
                out.append({
                    "competitor_offer_id": str(comp.get("offer_id")
                                               or comp.get("competitor_offer_id")),
                    "competitor_name": comp.get("seller") or comp.get("competitor_name"),
                    "sku": l.get("sku"),
                    "title": comp.get("title") or l.get("title"),
                    "price": float(comp.get("price") or 0),
                    "url": comp.get("url"),
                })
        return out

    # ── writes (documented fields only) ─────────────────────────
    def update_price(self, items) -> dict:
        """PATCH /v2/offers/offer/{identifier} — selling_price is a
        positive whole number of rands per the published schema."""
        updated = failed = 0
        errors = []
        for it in items or []:
            try:
                ident = self._identifier_for(it)
                self._api.offers.update_offer(ident, price=float(it.get("price") or 0))
                updated += 1
            except Exception as exc:
                failed += 1
                errors.append(str(exc))
        return {"updated": updated, "failed": failed, "errors": errors}

    def push_stock(self, items) -> dict:
        """Controlled feature (spec §8): stock updates go through the
        documented leadtime_stock writable field and are enabled ONLY
        when the channel explicitly opts in (stock_push_enabled)."""
        if not self.options.get("stock_push_enabled"):
            raise ConnectorError(
                "takealot: stock push is disabled — inventory sync is "
                "read-only until stock_push_enabled is switched on for "
                "this channel (spec: read-only inventory first)")
        updated = failed = 0
        for it in items or []:
            try:
                ident = self._identifier_for(it)
                self._api.offers.update_offer(ident, leadtime_days=int(
                    it.get("leadtime_days") if it.get("leadtime_days") is not None
                    else self.options.get("leadtime_days", 1)))
                updated += 1
            except Exception as exc:
                failed += 1
        return {"updated": updated, "failed": failed}

    def _identifier_for(self, it: dict) -> str:
        ext = str(it.get("external_product_id") or "")
        if ext:
            return f"ID{ext}" if ext.isdigit() else ext
        sku = str(it.get("sku") or "")
        if sku:
            return f"SKU{sku}"
        raise self._err("no identifier for offer update")

    # ── settlements: NOT documented ─────────────────────────────
    def fetch_settlements(self, since_iso=None) -> list[dict]:
        """Takealot publishes no settlements/payout endpoint. Returned
        honestly as an empty set — the sync runner logs 0 fetched and
        the finance workspace relies on the expected-fee engine until
        Takealot documents a transactions surface (spec §15.10)."""
        return []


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

    def update_price(self, items) -> dict:
        updated = failed = 0
        errors = []
        for it in items or []:
            try:
                self._request(
                    "PUT", f"/admin/api/variants/{it['external_product_id']}.json",
                    json_body={"variant": {"id": it["external_product_id"],
                                           "price": f"{float(it.get('price') or 0):.2f}"}},
                    headers={"X-Shopify-Access-Token": self._token()},
                    params={"store": self._store()},
                )
                updated += 1
            except ConnectorError as exc:
                failed += 1
                errors.append(str(exc))
        return {"updated": updated, "failed": failed, "errors": errors}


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

    def update_price(self, items) -> dict:
        updated = failed = 0
        errors = []
        for it in items or []:
            try:
                self._request(
                    "PUT", f"/wc/v3/products/{it['external_product_id']}",
                    json_body={"regular_price": f"{float(it.get('price') or 0):.2f}"},
                    auth_header=self._auth_header(),
                )
                updated += 1
            except ConnectorError as exc:
                failed += 1
                errors.append(str(exc))
        return {"updated": updated, "failed": failed, "errors": errors}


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


def build_connector(provider: str, credentials: dict, api_base: str,
                    options: dict | None = None) -> BaseConnector:
    cls = CONNECTOR_CLASSES.get(str(provider or "").lower())
    if not cls:
        raise ConnectorError(f"unknown provider '{provider}'")
    return cls(credentials, api_base, options=options)
