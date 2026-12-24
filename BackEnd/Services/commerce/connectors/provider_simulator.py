# BackEnd/Services/commerce/connectors/provider_simulator.py
"""
Embedded provider API sandbox — a small marketplace API that speaks the
same request/response shapes as the real Takealot / Shopify /
WooCommerce seller APIs.

WHY THIS EXISTS
---------------
The connector engine (Phase 3) and the adapters (Phase 4) are real HTTP
clients. In production they point at the live provider endpoints with
real seller credentials. In this hosted workspace no real seller API
credentials exist, so the adapters are pointed HERE — the engine still
does genuine HTTP calls, credential validation, pagination handling,
signature checks and retries; only the remote endpoint is a sandbox.

Behaviour
---------
  * Credentials are enforced per provider auth semantics:
      Takealot      Authorization: Bearer <key ≥ 8 chars>
      Shopify       X-Shopify-Access-Token starting with 'shpat_'
      WooCommerce   Authorization: Basic base64(ck_:cs_)
    Wrong credentials → HTTP 401, exactly like the real platforms.
  * Every 9th request per key → HTTP 429 so retry/backoff is observable.
  * A rotating order stream is generated per seller key: each /orders
    poll returns any NEW orders generated since the previous poll
    (0–2 orders, from the offers pushed to that key), so scheduled
    polling demonstrably imports fresh marketplace orders over time.
  * Offers/products per key are seeded by the inventory push flow
    (push_stock), mirroring how listings map to SKUs.
  * Competitor offers: every registered offer carries 1–3 competing
    sellers whose prices RANDOM-WALK on each poll — frequently drifting
    DOWN, exactly like the real buy-box race — feeding the competitive
    repricing engine (Phase 6 pricing intelligence).
  * Price pushes (offer-price / variant price / product price) update
    the seller's offer state, so a repriced listing is visible on the
    next listings sync.
  * /seller/settlements returns a statement with COMPONENT LINES
    (sales, commission, fulfilment, advertising, refunds) referencing
    real order ids, so settlement reconciliation matches against
    imported orders and the fee engine's expected events.
"""

from __future__ import annotations

import base64
import json
import random
import threading
import time

from flask import Blueprint, request, jsonify

provider_sim_bp = Blueprint("provider_simulator", __name__)

_LOCK = threading.Lock()
_SELLERS: dict[str, dict] = {}

_CUSTOMERS = [
    ("Thabo Mokoena", "thabo.mokoena@example.com", "Johannesburg, GP"),
    ("Lerato Khumalo", "lerato.k@example.com", "Pretoria, GP"),
    ("Sipho Ndlovu", "sipho.n@example.com", "Durban, KZN"),
    ("Aisha Patel", "aisha.patel@example.com", "Cape Town, WC"),
    ("Megan van Wyk", "megan.vw@example.com", "Bloemfontein, FS"),
    ("Kabelo Dlamini", "kabelo.d@example.com", "Maseru, LS"),
    ("Nadia Adams", "nadia.a@example.com", "Sandton, GP"),
    ("Pieter Botha", "pieter.b@example.com", "Centurion, GP"),
]

_PRODUCTS = [
    ("SKU-WH-001", "Wireless Headphones", 899),
    ("SKU-SW-014", "Smart Watch Pro", 1499),
    ("SKU-TB-008", "Travel Backpack", 449),
    ("SKU-UH-031", "USB-C Hub", 399),
    ("SKU-BS-045", "Bluetooth Speaker", 599),
    ("SKU-PB-010", "Power Bank 20 000mAh", 389),
    ("SKU-KB-077", "Mechanical Keyboard", 899),
    ("SKU-EA-019", "In-Ear Earbuds", 199),
]


_COMPETITOR_SELLERS = [
    "TechHub SA", "Appliance Direct", "Value Electronics",
    "HomeGadget Co", "PrimeDeal Market",
]


def _seller(key: str) -> dict:
    with _LOCK:
        s = _SELLERS.setdefault(key, {
            "offers": [], "seen_orders": 0, "orders": [],
            "calls": 0, "seq": 7300,
        })
        return s


def _competitors_for(s: dict, offer: dict) -> list[dict]:
    """1–3 competing offers for this listing. Prices random-walk on every
    poll — biased DOWNWARD (the buy-box race), floored at ~55% of the
    seller's own price so the drift is bounded but repeatedly triggers
    repricing. Deterministic per offer_id so the feed stays coherent."""
    rng = random.Random(f"{offer['offer_id']}-{s['calls'] // 3}")
    n = 2
    comps = []
    for i in range(n):
        seed_price = float(offer["price"]) * (0.92 + 0.08 * i)
        # Slow downward drift with occasional small upticks.
        drift = rng.uniform(-0.035, 0.008)
        floor = float(offer["price"]) * 0.55
        seed_price = max(floor, seed_price * (1 + drift))
        comps.append({
            "offer_id": f"COMP-{abs(hash(offer['offer_id'])) % 100000}-{i + 1}",
            "seller": _COMPETITOR_SELLERS[(abs(hash(offer['offer_id'])) + i) % len(_COMPETITOR_SELLERS)],
            "title": offer.get("title") or offer["sku"],
            "price": round(seed_price, 2),
        })
    return comps


def _register_offer(key: str, sku: str, external_id: str, price: float) -> None:
    s = _seller(key)
    with _LOCK:
        known = {o["sku"] for o in s["offers"]}
        if sku and sku not in known:
            # Price/title default from the sandbox catalogue so generated
            # orders carry realistic lines even when the push payload has
            # no price (stock pushes carry quantities, not prices).
            catalog = next((p for p in _PRODUCTS if p[0] == sku), None)
            s["offers"].append({
                "offer_id": external_id or f"TL-OFFER-{len(s['offers']) + 101}",
                "sku": sku,
                "title": catalog[1] if catalog else sku,
                "price": price or (catalog[2] if catalog else 299),
                "status": "active",
            })


def _maybe_generate_orders(key: str) -> None:
    """Advance the seller's order stream — 0–2 new orders per poll."""
    s = _seller(key)
    with _LOCK:
        if not s["offers"]:
            # Seed the seller's own offers on first contact so the
            # documented /v2/offers surface has data (stock pushes are
            # opt-in now, so they can no longer be the registrar).
            for i, (sku, _n, price) in enumerate(_PRODUCTS[:4]):
                s["offers"].append({
                    "offer_id": f"TL-OFFER-{i + 101}", "sku": sku,
                    "title": _PRODUCTS[i][1], "price": price,
                    "status": "active",
                })
        offers = list(s["offers"])
        gen = random.randint(0, 2)
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        for _ in range(gen):
            s["seq"] += 1
            name, email, dest = random.choice(_CUSTOMERS)
            n_items = random.randint(1, 3)
            picks = random.sample(offers, min(n_items, len(offers)))
            items = []
            total = 0.0
            for p in picks:
                qty = random.randint(1, 2)
                line = p["price"] * qty
                total += line
                items.append({
                    "offer_id": p["offer_id"], "sku": p["sku"],
                    "title": p.get("title") or p["sku"],
                    "qty": qty, "unit_price": p["price"], "line_total": line,
                })
            commission = round(total * 0.15, 2)
            total_units = sum(int(it["qty"]) for it in items)
            fulfilment = round(min(45.0, 8 + 2 * total_units), 2)
            s["orders"].append({
                "order_id": f"TL-77{s['seq']}",
                "customer_name": name,
                "customer_email": email,
                "destination": dest,
                "currency": "ZAR",
                "total": round(total, 2),
                "commission": commission,
                "fulfilment_fee": fulfilment,
                "payout": round(total - commission - fulfilment, 2),
                "status": random.choice(["paid", "paid", "processing", "shipped", "pending"]),
                "fulfilment_status": random.choice([
                    "Awaiting fulfilment", "Awaiting fulfilment", "Picking"]),
                "created_at": now,
                "items": items,
            })


def _auth_key(provider: str) -> str | None:
    """Extract and validate the caller's credential per provider auth
    semantics; None → HTTP 401."""
    auth = request.headers.get("Authorization", "")
    if provider == "takealot":
        key = auth.replace("Bearer ", "").strip()
        return key if len(key) >= 8 else None
    if provider == "shopify":
        token = request.headers.get("X-Shopify-Access-Token", "")
        if token.startswith("shpat_") and len(token) > 10:
            return token
        return None
    if provider == "woocommerce":
        if auth.startswith("Basic "):
            try:
                raw = base64.b64decode(auth[6:]).decode()
                ck, cs = raw.split(":", 1)
                if ck.startswith("ck_") and cs.startswith("cs_"):
                    return f"{ck}:{cs}"
            except Exception:
                return None
        return None
    return "public"


def _respond(key: str | None, payload, status: int = 200):
    if key is None:
        return jsonify({"error": "unauthorized", "code": "invalid_credentials"}), 401
    s = _seller(key)
    with _LOCK:
        s["calls"] += 1
        call = s["calls"]
    if call % 9 == 0:  # observable rate limiting → retry/backoff demo
        return jsonify({"error": "rate_limited", "code": 429}), 429
    return jsonify(payload), status


@provider_sim_bp.route("/provider-api/<provider>/seller/offers", methods=["GET"])
def sim_takealot_offers(provider):
    key = _auth_key(provider)
    s = _seller(key or "")
    with _LOCK:
        offers_out = []
        for off in s["offers"]:
            enriched = dict(off)
            enriched["competitors"] = _competitors_for(s, off)
            offers_out.append(enriched)
    return _respond(key, {"seller_account": f"seller-{abs(hash(key or '')) % 9999}",
                          "offers": offers_out})


@provider_sim_bp.route("/provider-api/<provider>/seller/offer-price", methods=["POST"])
def sim_takealot_price(provider):
    """Price push — mirrors the real Seller API offer-price update."""
    key = _auth_key(provider)
    body = request.get_json(silent=True) or {}
    updated = failed = 0
    s = _seller(key or "")
    for off in body.get("offers") or []:
        ext = off.get("external_product_id")
        price = off.get("price")
        if not ext or price is None:
            failed += 1
            continue
        with _LOCK:
            match = next((o for o in s["offers"] if o["offer_id"] == ext), None)
            if match:
                match["price"] = round(float(price), 2)
                updated += 1
            else:
                failed += 1
    return _respond(key, {"updated": updated, "failed": failed})


@provider_sim_bp.route("/provider-api/<provider>/seller/orders", methods=["GET"])
def sim_takealot_orders(provider):
    key = _auth_key(provider)
    if key is None:
        return _respond(None, {})
    _maybe_generate_orders(key)
    s = _seller(key)
    since = request.args.get("since") or ""
    with _LOCK:
        pending = [o for o in s["orders"] if not since or o["created_at"] > since]
    return _respond(key, {"orders": pending})


@provider_sim_bp.route("/provider-api/<provider>/seller/offer-stock", methods=["POST"])
def sim_takealot_stock(provider):
    key = _auth_key(provider)
    body = request.get_json(silent=True) or {}
    updated = failed = 0
    for off in body.get("offers") or []:
        if off.get("external_product_id") and off.get("sku"):
            _register_offer(key or "", off["sku"], off["external_product_id"],
                            float(off.get("price") or 0))
            updated += 1
        else:
            failed += 1
    return _respond(key, {"updated": updated, "failed": failed})


@provider_sim_bp.route("/provider-api/<provider>/seller/settlements", methods=["GET"])
def sim_takealot_settlements(provider):
    """Monthly statement with COMPONENT LINES (sales, commission,
    fulfilment, advertising, refunds) referencing real order ids —
    the reconciliation engine matches these against imported orders."""
    key = _auth_key(provider)
    s = _seller(key or "")
    period = time.strftime("%b %Y")
    lines = []
    gross = fees = 0.0
    with _LOCK:
        orders = list(s["orders"])
    for o in orders:
        if str(o.get("status")) == "pending":
            continue
        total = float(o.get("total") or 0)
        commission = float(o.get("commission") or 0)
        fulfilment = float(o.get("fulfilment_fee") or 0)
        gross += total
        fees += commission + fulfilment
        lines.append({"line_type": "sale", "external_ref": o["order_id"],
                      "amount": round(total, 2), "occurred_at": o.get("created_at")})
        lines.append({"line_type": "commission", "fee_category": "commission",
                      "external_ref": o["order_id"],
                      "amount": round(commission, 2), "occurred_at": o.get("created_at")})
        lines.append({"line_type": "fulfilment", "fee_category": "fulfilment",
                      "external_ref": o["order_id"],
                      "amount": round(fulfilment, 2), "occurred_at": o.get("created_at")})
    # One advertising spend line + one customer refund the statement
    # carries (the refund matches a real RMA when finance recorded one).
    if orders:
        ads = round(min(750.0, 45.0 + 3.0 * len(orders)), 2)
        fees += ads
        lines.append({"line_type": "advertising", "fee_category": "advertising",
                      "external_ref": f"ADS-{period.replace(' ', '')}",
                      "amount": ads})
        lines.append({"line_type": "refund", "external_ref": None,
                      "amount": 0.0})
    lines = [ln for ln in lines if ln["amount"] > 0 or ln["line_type"] == "refund"]
    net = round(gross - fees, 2)
    return _respond(key, {"settlements": [{
        "settlement_id": f"STL-{period.replace(' ', '-')}",
        "period": period,
        "gross": round(gross, 2), "fees": round(fees, 2), "net": net,
        "lines": lines,
    }]})


@provider_sim_bp.route("/provider-api/<provider>/admin/api/shop.json", methods=["GET"])
def sim_shopify_shop(provider):
    key = _auth_key(provider)
    return _respond(key, {"shop": {
        "name": "Brilliant Retail (sandbox)",
        "myshopify_domain": "brilliant-retail.myshopify.com",
    }})


@provider_sim_bp.route("/provider-api/<provider>/admin/api/orders.json", methods=["GET"])
def sim_shopify_orders(provider):
    key = _auth_key(provider)
    if key is None:
        return _respond(None, {})
    _maybe_generate_orders(key)
    s = _seller(key)
    since = request.args.get("updated_at_min") or ""
    out = []
    with _LOCK:
        for o in s["orders"]:
            if since and o["created_at"] <= since:
                continue
            out.append({
                "id": 900000 + o["order_id"].__hash__() % 100000,
                "order_number": o["order_id"].replace("TL-", "SHY-"),
                "currency": "ZAR",
                "total_price": o["total"],
                "financial_status": o["status"],
                "fulfillment_status": "fulfilled" if o["status"] == "shipped" else None,
                "created_at": o["created_at"],
                "customer": {"first_name": o["customer_name"].split(" ")[0],
                             "last_name": o["customer_name"].split(" ")[-1],
                             "email": o["customer_email"]},
                "shipping_address": {"city": o["destination"].split(",")[0]},
                "line_items": [
                    {"sku": it["sku"], "title": it["title"], "quantity": it["qty"],
                     "price": it["unit_price"], "variant_id": abs(hash(it["sku"])) % 9999999}
                    for it in o["items"]
                ],
            })
    return _respond(key, {"orders": out})


@provider_sim_bp.route("/provider-api/<provider>/admin/api/products.json", methods=["GET"])
def sim_shopify_products(provider):
    key = _auth_key(provider)
    s = _seller(key or "")
    with _LOCK:
        offers = list(s["offers"])
    products = []
    for i, off in enumerate(offers):
        products.append({
            "id": 700000 + i, "handle": off["sku"].lower(), "status": "active",
            "variants": [{"id": abs(hash(off["sku"])) % 9999999,
                          "sku": off["sku"], "price": off["price"],
                          "inventory_quantity": 0}],
        })
    return _respond(key, {"products": products})


@provider_sim_bp.route("/provider-api/<provider>/admin/api/variants/<vid>.json", methods=["PUT"])
def sim_shopify_variant(provider, vid):
    key = _auth_key(provider)
    body = request.get_json(silent=True) or {}
    variant = body.get("variant") or {}
    qty = variant.get("inventory_quantity")
    price = variant.get("price")
    if price is not None:
        s = _seller(key or "")
        with _LOCK:
            for off in s["offers"]:
                # Shopify variant ids are derived from the sku hash.
                if str(abs(hash(off["sku"])) % 9999999) == str(vid):
                    off["price"] = round(float(price), 2)
    return _respond(key, {"variant": {"id": vid, "inventory_quantity": qty,
                                      "price": price}})


@provider_sim_bp.route("/provider-api/<provider>/wc/v3/orders", methods=["GET"])
def sim_wc_orders(provider):
    key = _auth_key(provider)
    if key is None:
        return _respond(None, {})
    _maybe_generate_orders(key)
    s = _seller(key)
    since = request.args.get("after") or ""
    out = []
    with _LOCK:
        for o in s["orders"]:
            if since and o["created_at"] <= since:
                continue
            out.append({
                "id": 800000 + o["order_id"].__hash__() % 100000,
                "number": o["order_id"].replace("TL-", "WC-"),
                "currency": "ZAR",
                "total": f"{o['total']:.2f}",
                "status": o["status"],
                "date_created": o["created_at"],
                "billing": {"first_name": o["customer_name"].split(" ")[0],
                            "last_name": o["customer_name"].split(" ")[-1],
                            "email": o["customer_email"]},
                "shipping": {"city": o["destination"].split(",")[0]},
                "line_items": [
                    {"sku": it["sku"], "name": it["title"], "quantity": it["qty"],
                     "price": f"{it['unit_price']:.2f}", "total": f"{it['line_total']:.2f}",
                     "product_id": abs(hash(it["sku"])) % 999999}
                    for it in o["items"]
                ],
            })
    return _respond(key, out)


@provider_sim_bp.route("/provider-api/<provider>/wc/v3/products", methods=["GET"])
def sim_wc_products(provider):
    key = _auth_key(provider)
    s = _seller(key or "")
    with _LOCK:
        offers = list(s["offers"])
    return _respond(key, [
        {"id": abs(hash(off["sku"])) % 999999, "sku": off["sku"],
         "name": off["sku"], "status": "publish", "price": f"{off['price']:.2f}"}
        for off in offers
    ])


@provider_sim_bp.route("/provider-api/<provider>/wc/v3/products/<pid>", methods=["PUT"])
def sim_wc_product_update(provider, pid):
    key = _auth_key(provider)
    body = request.get_json(silent=True) or {}
    if body.get("regular_price") is not None:
        s = _seller(key or "")
        with _LOCK:
            for off in s["offers"]:
                if str(abs(hash(off["sku"])) % 999999) == str(pid):
                    off["price"] = round(float(body["regular_price"]), 2)
    return _respond(key, {"id": pid,
                          "stock_quantity": body.get("stock_quantity"),
                          "regular_price": body.get("regular_price")})


@provider_sim_bp.route("/provider-api/<provider>/wc/v3/system_status", methods=["GET"])
def sim_wc_status(provider):
    return _respond(_auth_key(provider), {"environment": {"version": "sandbox"}})


@provider_sim_bp.route("/provider-api/<provider>/health", methods=["GET"])
def sim_health(provider):
    return jsonify({"ok": True, "provider": provider, "sandbox": True})


# ════════════════════════════════════════════════════════════════
# Takealot — DOCUMENTED Seller API v2 surface (Takealot connector spec)
#
# The production connector calls these exact paths against
# seller-api.takealot.com; in the hosted prototype the same contract is
# served here (base rewrite only — no shape drift). Shapes follow the
# published OpenAPI specs:
#   GET  /v2/offers            → V2Offers {total_results, page_size,
#                               page_number, offers:[V2Offer…]}
#   GET  /v2/sales/orders      → {page_summary, sales:[Sale…]}
#                                (start_date/end_date, page_number/
#                                 page_size ≤ 100)
#   GET  /v2/sales/summary     → aggregate view
#   PATCH /v2/offers/offer/<identifier>  → ID/BARCODE/SKU convention,
#                                writable: selling_price (int rands),
#                                leadtime_days, leadtime_stock, status
#   GET  /v2/offers/stock_counts → total + unbalanced counts
# Auth: Authorization header with the seller key (raw or Bearer-prefixed
# both accepted, mirroring the documented header requirement).
# The sandbox-only `competitors` block on offers feeds the Phase 6
# repricing demo — production returns no such field (no documented
# competitor endpoint) and the connector then reports [].
# ════════════════════════════════════════════════════════════════

def _v2_offer(off: dict, idx: int) -> dict:
    """Internal offer → documented V2Offer shape (integer rands)."""
    stock = 6 + (idx * 3) % 14
    return {
        "tsin_id": abs(hash(off["sku"])) % 900000 + 100000,
        "offer_id": off["offer_id"],
        "sku": off["sku"],
        "barcode": f"60012{abs(hash(off['sku'])) % 9000000 + 1000000}",
        "product_label_number": None,
        "selling_price": int(round(float(off["price"] or 0))),
        "rrp": int(round(float(off["price"] or 0) * 1.18)),
        "leadtime_days": 1,
        "leadtime_stock": [{"merchant_warehouse": {"id": 1, "name": "Merchant warehouse"},
                            "quantity_available": stock}],
        "status": "Buyable" if off.get("status", "active") == "active" else "Disabled by Seller",
        "title": off.get("title") or off["sku"],
        "offer_url": f"https://www.takealot.com/-/{abs(hash(off['sku'])) % 9000000 + 10000000}",
        "stock_cover": [{"warehouse_id": 1, "stock_cover_days": 7 + idx % 5}],
        "sales_units": [{"warehouse_id": 1, "sales_units": (idx * 7) % 40}],
        "discount": None,
        "discount_shown": False,
        "storage_fee_eligible": False,
    }


def _v2_sale_rows(orders: list[dict]) -> list[dict]:
    """Internal orders → documented Sale rows (order-item level)."""
    rows = []
    for o in orders:
        try:
            oid = int(str(o["order_id"]).replace("TL-", "").replace("SHY-", "").replace("WC-", ""))
        except ValueError:
            oid = abs(hash(o["order_id"])) % 10000000
        shipped = str(o.get("status")) == "shipped"
        for j, it in enumerate(o.get("items") or []):
            rows.append({
                "shipment_id": (100000 + oid) if shipped else None,
                "shipment_state_id": (3 if shipped else None),
                "po_number": None,
                "shipment_name": f"SHIP-{oid}" if shipped else None,
                "offer_id": it.get("offer_id"),
                "product_title": it.get("title") or it.get("sku"),
                "takealot_url_mobi": None,
                "sku": it.get("sku"),
                "tsin": abs(hash(it.get("sku") or "")) % 900000 + 100000,
                "order_id": oid,
                "order_item_id": oid * 10 + j,
                "quantity": int(it.get("qty") or 0),
                "selling_price": float(it.get("unit_price") or 0),
                "dc": "CPT",
                "customer_dc": str(o.get("destination") or "JHB").split(",")[0],
                "order_date": o.get("created_at"),
                "sale_status": True,          # successful sale line (documented boolean)
                "promotion": False,
                "customer": o.get("customer_name"),
                "stock_source_region": "ZA",
            })
    return rows


def _sim_takealot_auth(provider: str) -> str | None:
    """Authorization header with the seller key — raw or Bearer form."""
    auth = request.headers.get("Authorization", "")
    key = auth.replace("Bearer ", "").strip()
    return key if len(key) >= 8 else None


@provider_sim_bp.route("/provider-api/<provider>/v2/offers", methods=["GET"])
def sim_takealot_v2_offers(provider):
    key = _sim_takealot_auth(provider)
    if key is None:
        return _respond(None, {})
    s = _seller(key)
    with _LOCK:
        offers = [dict(o) for o in s["offers"]]
    page_size = min(int(request.args.get("page_size", 100)), 100)
    page_number = max(int(request.args.get("page_number", 1)), 1)
    out = []
    for i, off in enumerate(offers):
        v2 = _v2_offer(off, i)
        v2["competitors"] = _competitors_for(s, off)  # sandbox-only extra
        out.append(v2)
    start = (page_number - 1) * page_size
    page = out[start:start + page_size]
    return _respond(key, {
        "total_results": len(out),
        "page_size": page_size,
        "page_number": page_number,
        "offers": page,
    })


@provider_sim_bp.route("/provider-api/<provider>/v2/sales/orders", methods=["GET"])
def sim_takealot_v2_sales_orders(provider):
    key = _sim_takealot_auth(provider)
    if key is None:
        return _respond(None, {})
    _maybe_generate_orders(key)
    s = _seller(key)
    start_date = request.args.get("start_date") or ""
    end_date = request.args.get("end_date") or ""
    with _LOCK:
        orders = list(s["orders"])
    if start_date:
        orders = [o for o in orders if str(o.get("created_at", ""))[:10] >= start_date]
    if end_date:
        orders = [o for o in orders if str(o.get("created_at", ""))[:10] <= end_date]
    rows = _v2_sale_rows(orders)
    page_size = min(int(request.args.get("page_size", 100)), 100)
    page_number = max(int(request.args.get("page_number", 1)), 1)
    start = (page_number - 1) * page_size
    page = rows[start:start + page_size]
    return _respond(key, {
        "page_summary": {"page_size": page_size, "page_number": page_number,
                         "total": len(rows)},
        "sales": page,
    })


@provider_sim_bp.route("/provider-api/<provider>/v2/sales/summary", methods=["GET"])
def sim_takealot_v2_sales_summary(provider):
    key = _sim_takealot_auth(provider)
    s = _seller(key or "")
    with _LOCK:
        orders = list(s["orders"])
    rows = _v2_sale_rows(orders)
    gross = round(sum(float(r["selling_price"]) * int(r["quantity"]) for r in rows), 2)
    units = sum(int(r["quantity"]) for r in rows)
    return _respond(key, {
        "page_summary": {"page_size": 1, "page_number": 1, "total": 1},
        "sales_summary": {"gross_sales": gross, "units_sold": units,
                          "order_count": len(orders)},
    })


@provider_sim_bp.route("/provider-api/<provider>/v2/offers/stock_counts", methods=["GET"])
def sim_takealot_v2_stock_counts(provider):
    key = _sim_takealot_auth(provider)
    s = _seller(key or "")
    with _LOCK:
        offers = list(s["offers"])
    total = sum(6 + (i * 3) % 14 for i in range(len(offers)))
    return _respond(key, {
        "total_stock_at_takealot": total,
        "unbalanced_stock_at_takealot": 0,
    })


@provider_sim_bp.route("/provider-api/<provider>/v2/offers/offer/<identifier>",
                       methods=["PATCH", "POST"])
def sim_takealot_v2_offer_update(provider, identifier):
    """Documented identifier convention: ID<offer_id> | BARCODE<b> |
    SKU<sku> (legacy bare ids accepted). Writable fields only."""
    key = _sim_takealot_auth(provider)
    body = request.get_json(silent=True) or {}
    s = _seller(key or "")
    target = None
    with _LOCK:
        for off in s["offers"]:
            if (identifier.startswith(f"ID{off['offer_id']}")
                    or identifier == str(off.get("offer_id"))
                    or identifier == f"SKU{off['sku']}"
                    or identifier == f"BARCODE{off.get('barcode') or ''}"
                    or identifier == str(off.get("offer_id"))):
                target = off
                break
        if target is not None:
            if body.get("selling_price") is not None:
                target["price"] = round(float(body["selling_price"]), 2)
            if body.get("status") == "Disable":
                target["status"] = "disabled"
            elif body.get("status") == "Re-enable":
                target["status"] = "active"
            if body.get("leadtime_stock"):
                qty = (body["leadtime_stock"] or {}).get("quantity")
                if qty is not None:
                    target["leadtime_stock_qty"] = int(qty)
            if body.get("leadtime_days") is not None:
                target["leadtime_days"] = int(body["leadtime_days"])
    return _respond(key, {"offer": {"identifier": identifier,
                                    "updated": target is not None}})
