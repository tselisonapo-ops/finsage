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


def _seller(key: str) -> dict:
    with _LOCK:
        s = _SELLERS.setdefault(key, {
            "offers": [], "seen_orders": 0, "orders": [],
            "calls": 0, "seq": 7300,
        })
        return s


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
        offers = s["offers"] or [
            {"offer_id": f"TL-OFFER-{i + 101}", "sku": sku, "price": price,
             "status": "active"}
            for i, (sku, _n, price) in enumerate(_PRODUCTS[:4])
        ]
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
            fulfilment = round(min(45.0, 8 + 2 * n_items), 2)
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
    return _respond(key, {"seller_account": f"seller-{abs(hash(key or '')) % 9999}",
                          "offers": s["offers"]})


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
    key = _auth_key(provider)
    period = time.strftime("%b %Y")
    return _respond(key, {"settlements": [{
        "settlement_id": f"STL-{period.replace(' ', '-')}",
        "period": period, "gross": 0, "fees": 0, "net": 0,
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
    qty = (body.get("variant") or {}).get("inventory_quantity")
    return _respond(key, {"variant": {"id": vid, "inventory_quantity": qty}})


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
    return _respond(key, {"id": pid, "stock_quantity":
                          (request.get_json(silent=True) or {}).get("stock_quantity")})


@provider_sim_bp.route("/provider-api/<provider>/wc/v3/system_status", methods=["GET"])
def sim_wc_status(provider):
    return _respond(_auth_key(provider), {"environment": {"version": "sandbox"}})


@provider_sim_bp.route("/provider-api/<provider>/health", methods=["GET"])
def sim_health(provider):
    return jsonify({"ok": True, "provider": provider, "sandbox": True})
