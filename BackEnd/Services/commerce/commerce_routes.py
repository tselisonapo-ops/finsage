# BackEnd/Services/commerce/commerce_routes.py
"""
FinSage Commerce — Flask blueprint.

API namespace (matches the technical specification FC-001 §5.1):

    /api/companies/<int:company_id>/commerce/...

Register in api_server.py alongside the other blueprints:

    from BackEnd.Services.commerce.commerce_routes import commerce_bp
    app.register_blueprint(commerce_bp)

Every route passes through require_commerce_access → FinSage identity,
company membership, RETAIL-ONLY company gate, Commerce role and the
fine-grained permission — all enforced server-side.
"""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request, g

from BackEnd.Services.db_service import db_service
from BackEnd.Services.commerce.commerce_access import (
    require_commerce_access,
    require_commerce_permission,
    build_commerce_access_descriptor,
    fetch_company_row,
    company_is_retail_commerce,
)
from BackEnd.Services.commerce.commerce_schema import (
    ensure_commerce_schema,
    record_commerce_audit,
)
from BackEnd.Services.commerce.commerce_service import CommerceService
from BackEnd.Services.commerce.commerce_inventory_service import (
    CommerceInventoryService,
)

logger = logging.getLogger("finsage.commerce")

commerce_bp = Blueprint("commerce", __name__)

_svc: CommerceService | None = None
_inv: CommerceInventoryService | None = None


def _services():
    global _svc, _inv
    if _svc is None:
        _svc = CommerceService(db_service)
    if _inv is None:
        _inv = CommerceInventoryService(db_service)
    return _svc, _inv


def _company_currency(company_id: int) -> str:
    company = getattr(g, "commerce_company", None) or fetch_company_row(company_id) or {}
    return company.get("currency") or "ZAR"


def _audit(company_id: int, action: str, entity_type: str = "",
           entity_id: str = "", detail: dict | None = None):
    user = getattr(g, "current_user", {}) or {}
    record_commerce_audit(
        db_service, company_id,
        actor_user_id=user.get("id"),
        action=action, entity_type=entity_type, entity_id=entity_id,
        detail=detail, ip_address=request.remote_addr or "",
    )


# ═══════════════════════════════════════════════════════════════
# Access descriptor — used by the Commerce frontend gate
# ═══════════════════════════════════════════════════════════════

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/access",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access
def commerce_access(company_id):
    if request.method == "OPTIONS":
        return "", 204
    return jsonify({"ok": True, "access": build_commerce_access_descriptor(company_id)})


# A cheap pre-flight endpoint the launcher/direct-URL flow can call to
# decide visibility BEFORE opening the workspace. Retail-only.
@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/availability",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access
def commerce_availability(company_id):
    if request.method == "OPTIONS":
        return "", 204
    company = getattr(g, "commerce_company", None) or fetch_company_row(company_id)
    return jsonify({
        "ok": True,
        "available": True,
        "retail": company_is_retail_commerce(company),
        "role": getattr(g, "commerce_role", ""),
    })


# ═══════════════════════════════════════════════════════════════
# Dashboard
# ═══════════════════════════════════════════════════════════════

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/dashboard",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="dashboard.view")
def commerce_dashboard(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ensure_commerce_schema(db_service, company_id)
    svc, _ = _services()
    return jsonify({"ok": True, **svc.dashboard(company_id, _company_currency(company_id))})


# ═══════════════════════════════════════════════════════════════
# Orders
# ═══════════════════════════════════════════════════════════════

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/orders",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="orders.view")
def commerce_orders(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ensure_commerce_schema(db_service, company_id)
    svc, _ = _services()
    data = svc.orders(
        company_id,
        q=request.args.get("q", ""),
        status=request.args.get("status", ""),
        channel=request.args.get("channel", ""),
        limit=min(int(request.args.get("limit", 50)), 200),
        offset=int(request.args.get("offset", 0)),
    )
    return jsonify({"ok": True, **data})


@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/orders/<path:order_number>",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="orders.view")
def commerce_order_detail(company_id, order_number):
    if request.method == "OPTIONS":
        return "", 204
    svc, _ = _services()
    detail = svc.order_detail(company_id, order_number)
    if not detail:
        return jsonify({"ok": False, "error": "Order not found"}), 404
    return jsonify({"ok": True, **detail})


@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/orders/<path:order_number>/cancel",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("orders.cancel")
def commerce_order_cancel(company_id, order_number):
    if request.method == "OPTIONS":
        return "", 204
    schema = f"company_{int(company_id)}"
    user = getattr(g, "current_user", {}) or {}

    db_service.execute_sql(
        f"""
        UPDATE {schema}.commerce_orders
        SET status = 'cancelled',
            fulfilment_status = 'Cancelled',
            updated_at = NOW()
        WHERE company_id = %s AND order_number = %s
          AND status NOT IN ('completed', 'cancelled')
        """,
        (int(company_id), str(order_number)),
    )

    # Release any active reservations for this order
    db_service.execute_sql(
        f"""
        UPDATE {schema}.commerce_stock_reservations r
        SET status = 'released', released_at = NOW()
        FROM {schema}.commerce_orders o
        WHERE r.order_id = o.id
          AND o.company_id = %s
          AND o.order_number = %s
          AND r.status = 'active'
        """,
        (int(company_id), str(order_number)),
    )

    db_service.execute_sql(
        f"""
        INSERT INTO {schema}.commerce_order_events (order_id, event, meta, actor_user_id)
        SELECT id, 'Order cancelled', 'Stock reservations released', %s
        FROM {schema}.commerce_orders
        WHERE company_id = %s AND order_number = %s
        """,
        (int(user.get("id") or 0) or None, int(company_id), str(order_number)),
    )

    _audit(company_id, "order.cancel", "order", order_number)
    return jsonify({"ok": True})


# ═══════════════════════════════════════════════════════════════
# Catalogue (reads the EXISTING inventory_items master)
# ═══════════════════════════════════════════════════════════════

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/products",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="products.view")
def commerce_products(company_id):
    if request.method == "OPTIONS":
        return "", 204
    svc, _ = _services()
    return jsonify({
        "ok": True,
        **svc.products(company_id, q=request.args.get("q", ""),
                       limit=min(int(request.args.get("limit", 100)), 500)),
    })


@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/products",
    methods=["POST"],
)
@require_commerce_permission("products.create")
def commerce_product_create(company_id):
    """Creates a product in the EXISTING inventory_items master (not a
    Commerce copy) so Accounting, OPS and POS keep seeing the same SKU."""
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name") or "").strip()
    sku = str(payload.get("sku") or "").strip()
    if not name or not sku:
        return jsonify({"ok": False, "error": "name and sku are required"}), 400

    schema = f"company_{int(company_id)}"
    user = getattr(g, "current_user", {}) or {}

    try:
        row = db_service.fetch_one(
            f"""
            INSERT INTO {schema}.inventory_items
                (sku, name, category, sales_price, purchase_cost, created_by_user_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (sku, name, str(payload.get("category") or "General"),
             float(payload.get("sales_price") or 0),
             float(payload.get("purchase_cost") or 0),
             int(user.get("id") or 0) or None),
        )
    except Exception as exc:
        logger.warning("product create failed: %s", exc)
        return jsonify({"ok": False, "error": "SKU already exists or insert failed"}), 409

    _audit(company_id, "product.create", "inventory_item",
           row.get("id"), {"sku": sku, "name": name})
    return jsonify({"ok": True, "id": (row or {}).get("id")})


@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/products/listings",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="products.view")
def commerce_product_listings(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ensure_commerce_schema(db_service, company_id)
    svc, _ = _services()
    return jsonify({"ok": True, **svc.channel_listings(company_id)})


# ═══════════════════════════════════════════════════════════════
# Inventory — CommerceInventoryService on the EXISTING tables
# ═══════════════════════════════════════════════════════════════

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/inventory/overview",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="inventory.view")
def commerce_inventory_overview(company_id):
    if request.method == "OPTIONS":
        return "", 204
    _, inv = _services()
    data = inv.stock_overview(
        company_id, q=request.args.get("q", ""),
        limit=min(int(request.args.get("limit", 100)), 500),
    )
    return jsonify({"ok": True, **data})


@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/inventory/reservations",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="inventory.view")
def commerce_inventory_reservations(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ensure_commerce_schema(db_service, company_id)
    _, inv = _services()
    return jsonify({"ok": True, **inv.reservations(company_id)})


@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/inventory/adjustments",
    methods=["POST"],
)
@require_commerce_permission("inventory.adjust")
def commerce_inventory_adjust(company_id):
    """Stock adjustment / transfer written through the EXISTING inventory
    ledger (inventory_tx + inventory_layers, source='commerce')."""
    payload = request.get_json(silent=True) or {}
    sku = str(payload.get("sku") or "").strip()
    if not sku:
        return jsonify({"ok": False, "error": "sku is required"}), 400

    _, inv = _services()
    item = inv.resolve_item_by_sku(company_id, sku)
    if not item:
        return jsonify({"ok": False, "error": f"SKU '{sku}' not found in the FinSage inventory"}), 404

    user = getattr(g, "current_user", {}) or {}
    tx_type = str(payload.get("tx_type") or "adjustment")

    if tx_type == "transfer":
        result = inv.create_stock_transfer(
            company_id,
            item_id=int(item["id"]),
            qty=float(payload.get("qty") or 0),
            from_location=str(payload.get("from_location") or "Main warehouse"),
            to_location=str(payload.get("to_location") or "Retail store"),
            actor_user_id=user.get("id"),
        )
        _audit(company_id, "inventory.transfer", "inventory_item", item["id"], result)
    else:
        qty = float(payload.get("qty") or 0)
        if qty == 0:
            return jsonify({"ok": False, "error": "qty cannot be zero"}), 400
        result = inv.create_stock_adjustment(
            company_id,
            item_id=int(item["id"]),
            qty_delta=qty,
            reason=str(payload.get("reason") or "Commerce adjustment"),
            actor_user_id=user.get("id"),
        )
        _audit(company_id, "inventory.adjust", "inventory_item", item["id"], result)

    return jsonify({"ok": True, **result})


# ── Stock Items: inventory_items master + layers join ────────────

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/inventory/items",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="inventory.view")
def commerce_inventory_items(company_id):
    """Stock Items view — inventory_items (what the shop sells) joined
    with its live on-hand position from inventory_layers."""
    if request.method == "OPTIONS":
        return "", 204
    _, inv = _services()
    data = inv.list_stock_items(
        company_id,
        q=request.args.get("q", "") or None,
        status=request.args.get("status", "") or None,
        location=request.args.get("location", "") or None,
        limit=min(int(request.args.get("limit", 200)), 500),
        offset=int(request.args.get("offset", 0)),
    )
    return jsonify({"ok": True, **data})


@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/inventory/items",
    methods=["POST"],
)
@require_commerce_permission("products.create")
def commerce_inventory_item_create(company_id):
    """New Inventory Item modal — INSERT into the EXISTING inventory_items
    master (what the shop sells). Defines the item ONLY: no stock levels
    or layers are created here; stock arrives via /inventory/receipts."""
    payload = request.get_json(silent=True) or {}
    try:
        result = _services()[1].create_inventory_item(
            company_id,
            sku=payload.get("sku"),
            name=payload.get("name"),
            barcode=payload.get("barcode"),
            auto_barcode=bool(payload.get("auto_barcode")),
            category=payload.get("category") or "General",
            unit=payload.get("unit") or "each",
            vat_code=payload.get("vat_code") or "STANDARD",
            sales_price=payload.get("sales_price") or 0,
            purchase_cost=payload.get("purchase_cost") or 0,
            reorder_level=payload.get("reorder_level") or 0,
            track_stock=payload.get("track_stock", True),
            is_taxable=payload.get("is_taxable", True),
            is_active=payload.get("is_active", True),
            actor_user_id=(getattr(g, "current_user", {}) or {}).get("id"),
        )
    except ValueError as exc:
        code = 409 if "already exists" in str(exc) else 400
        return jsonify({"ok": False, "error": str(exc)}), code

    _audit(company_id, "inventory.item.create", "inventory_item",
           result.get("item_id"), {"sku": result.get("sku")})
    return jsonify({"ok": True, **result})


# ── Movement ledger: inventory_tx ⋈ tx_lines ─────────────────────

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/inventory/movements",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="inventory.view")
def commerce_inventory_movements(company_id):
    """Audit trail — every inventory_tx with its tx_lines, from every
    source (commerce, pos, marketplace)."""
    if request.method == "OPTIONS":
        return "", 204
    _, inv = _services()
    data = inv.list_movements(
        company_id,
        q=request.args.get("q", "") or None,
        type=request.args.get("type", "") or None,
        limit=min(int(request.args.get("limit", 200)), 500),
        offset=int(request.args.get("offset", 0)),
    )
    return jsonify({"ok": True, **data})


# ── Receive inventory: inventory_tx receipt + layers ─────────────

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/inventory/receipts",
    methods=["POST"],
)
@require_commerce_permission("inventory.adjust")
def commerce_inventory_receipt_create(company_id):
    """Receive stock on the Inventory Movement page.

    Posts inventory_tx (tx_type='receipt') + tx_lines and appends
    qty_in layers to inventory_layers — the table that holds the actual
    stock on hand."""
    payload = request.get_json(silent=True) or {}
    sku = str(payload.get("sku") or "").strip()
    qty = float(payload.get("qty") or 0)
    if not sku:
        return jsonify({"ok": False, "error": "sku is required"}), 400
    if qty <= 0:
        return jsonify({"ok": False, "error": "qty must be a positive number"}), 400

    _, inv = _services()
    item = inv.resolve_item_by_sku(company_id, sku)
    if not item:
        return jsonify({"ok": False, "error": f"SKU '{sku}' not found in inventory_items — define it under Stock Items first"}), 404

    try:
        result = inv.create_receipt(
            company_id,
            item_id=int(item["id"]),
            qty=qty,
            location=payload.get("location") or "Main warehouse",
            unit_cost=payload.get("unit_cost"),
            reference=payload.get("reference"),
            notes=payload.get("note"),
            actor_user_id=(getattr(g, "current_user", {}) or {}).get("id"),
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    _audit(company_id, "inventory.receive", "inventory_item", item["id"], result)
    return jsonify({"ok": True, **result})


# ═══════════════════════════════════════════════════════════════
# Channels
# ═══════════════════════════════════════════════════════════════

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/channels",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="channels.view")
def commerce_channels(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ensure_commerce_schema(db_service, company_id)
    svc, _ = _services()
    return jsonify({"ok": True, **svc.channels(company_id)})


@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/channels",
    methods=["POST"],
)
@require_commerce_permission("channels.connect")
def commerce_channel_create(company_id):
    payload = request.get_json(silent=True) or {}
    provider = str(payload.get("provider") or "").strip().lower()
    if not provider:
        return jsonify({"ok": False, "error": "provider is required"}), 400

    svc, _ = _services()
    # NOTE: credential_vault_ref stores a reference to the encrypted secret;
    # raw API keys must NEVER be persisted here (spec §5.5).
    channel_id = svc.create_channel(
        company_id,
        provider=provider,
        seller_name=str(payload.get("seller_name") or ""),
        credential_ref=str(payload.get("credential_hint") or ""),
        actor_user_id=(getattr(g, "current_user", {}) or {}).get("id"),
    )
    _audit(company_id, "channel.create", "commerce_channel", channel_id,
           {"provider": provider})
    return jsonify({"ok": True, "id": channel_id})


@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/channels/<int:channel_id>/sync",
    methods=["POST"],
)
@require_commerce_permission("channels.sync")
def commerce_channel_sync(company_id, channel_id):
    svc, _ = _services()
    job = svc.queue_channel_sync(company_id, channel_id,
                                 actor_user_id=(getattr(g, "current_user", {}) or {}).get("id"))
    _audit(company_id, "channel.sync", "commerce_channel", channel_id, job)
    return jsonify({"ok": True, **job})


# ═══════════════════════════════════════════════════════════════
# Fulfilment — the Phase 2 derived queue was replaced by the Phase 5
# operations engine (commerce_operations_routes.py): real runs with
# per-line picking/packing, dispatch and stock postings. Only the
# legacy advance endpoint stays for API compatibility.
# ═══════════════════════════════════════════════════════════════

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/fulfilment/<path:order_number>/advance",
    methods=["POST"],
)
@require_commerce_permission("fulfilment.pick")
def commerce_fulfilment_advance(company_id, order_number):
    payload = request.get_json(silent=True) or {}
    schema = f"company_{int(company_id)}"
    user = getattr(g, "current_user", {}) or {}

    stage_flow = {"Picking": "Packing", "Packing": "Dispatch", "Dispatch": "Completed"}
    current = str(payload.get("stage") or "Picking")
    nxt = stage_flow.get(current)
    if not nxt:
        return jsonify({"ok": False, "error": "Unknown fulfilment stage"}), 400

    db_service.execute_sql(
        f"""
        UPDATE {schema}.commerce_orders
        SET fulfilment_status = %s, updated_at = NOW()
        WHERE company_id = %s AND order_number = %s
        """,
        (nxt, int(company_id), str(order_number)),
    )
    db_service.execute_sql(
        f"""
        INSERT INTO {schema}.commerce_order_events (order_id, event, meta, actor_user_id)
        SELECT id, %s, %s, %s FROM {schema}.commerce_orders
        WHERE company_id = %s AND order_number = %s
        """,
        (f"Fulfilment advanced to {nxt}", f"from {current}",
         int(user.get("id") or 0) or None, int(company_id), str(order_number)),
    )
    _audit(company_id, "fulfilment.advance", "order", order_number,
           {"from": current, "to": nxt})
    return jsonify({"ok": True, "stage": nxt})


# ═══════════════════════════════════════════════════════════════
# Settlements
# ═══════════════════════════════════════════════════════════════

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/settlements",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="settlements.view")
def commerce_settlements(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ensure_commerce_schema(db_service, company_id)
    svc, _ = _services()
    return jsonify({"ok": True, **svc.settlements(company_id)})


# ═══════════════════════════════════════════════════════════════
# Analytics
# ═══════════════════════════════════════════════════════════════

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/analytics/overview",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="analytics.view")
def commerce_analytics(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ensure_commerce_schema(db_service, company_id)
    svc, _ = _services()
    return jsonify({"ok": True, **svc.analytics(company_id)})


# ═══════════════════════════════════════════════════════════════
# Users & Settings
# ═══════════════════════════════════════════════════════════════

@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/users",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="users.manage")
def commerce_users(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ensure_commerce_schema(db_service, company_id)
    schema = f"company_{int(company_id)}"
    rows = db_service.fetch_all(
        f"""
        SELECT u.email,
               COALESCE(u.first_name || ' ' || u.last_name, u.email) AS name,
               r.role, r.is_active, r.updated_at
        FROM {schema}.commerce_user_roles r
        JOIN public.users u ON u.id = r.user_id
        WHERE r.company_id = %s
        ORDER BY u.email
        """,
        (int(company_id),),
    ) or []
    counts = {
        "admins": sum(1 for r in rows if r.get("role") == "commerce_admin"),
        "operations": sum(1 for r in rows if str(r.get("role", "")).startswith(("commerce", "marketplace", "catalogue", "inventory", "fulfilment")) and r.get("role") != "commerce_admin"),
        "finance": sum(1 for r in rows if str(r.get("role", "")).startswith("finance")) + sum(1 for r in rows if r.get("role") == "read_only_auditor"),
    }

    # Display fields for the Users & Access table (Access.jsx).
    ROLE_SCOPE = {
        "commerce_admin": "Full access",
        "commerce_manager": "Orders, catalogue, channels",
        "marketplace_manager": "Connections, listings, sync",
        "catalogue_manager": "Products, variants, pricing",
        "inventory_manager": "Stock, reservations, adjustments",
        "fulfilment_operator": "Picking, packing, dispatch",
        "finance_analyst": "Settlements, analytics",
        "finance_approver": "Settlement approvals, GL posting",
        "read_only_auditor": "View-only audit access",
    }
    for r in rows:
        role = str(r.get("role") or "")
        r["role_label"] = role.replace("_", " ").title()
        r["scope"] = ROLE_SCOPE.get(role, "Workspace access")
        r["status"] = "Active" if r.get("is_active") else "Pending"
        r["last_active"] = r.get("updated_at")

    return jsonify({"ok": True, "counts": counts, "members": rows})


@commerce_bp.route(
    "/api/companies/<int:company_id>/commerce/settings",
    methods=["GET", "PATCH", "OPTIONS"],
)
@require_commerce_access
def commerce_settings(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ensure_commerce_schema(db_service, company_id)
    schema = f"company_{int(company_id)}"

    if request.method == "PATCH":
        if not getattr(g, "commerce_permissions", []) or not (
            "settings.manage" in getattr(g, "commerce_permissions", [])
        ):
            return jsonify({"ok": False, "error": "Missing Commerce permission: settings.manage"}), 403
        user = getattr(g, "current_user", {}) or {}
        payload = request.get_json(silent=True) or {}
        existing = db_service.fetch_one(
            f"SELECT id FROM {schema}.commerce_settings WHERE company_id = %s ORDER BY id DESC LIMIT 1",
            (int(company_id),),
        )
        if existing:
            db_service.execute_sql(
                f"""
                UPDATE {schema}.commerce_settings
                SET workspace_name = %s, default_currency = %s, timezone = %s,
                    updated_by = %s, updated_at = NOW()
                WHERE id = %s
                """,
                (str(payload.get("workspace_name") or ""),
                 str(payload.get("currency") or "ZAR"),
                 str(payload.get("timezone") or "Africa/Maseru"),
                 int(user.get("id") or 0) or None,
                 int(existing.get("id"))),
            )
        else:
            db_service.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_settings
                    (workspace_name, default_currency, timezone, updated_by)
                VALUES (%s, %s, %s, %s)
                """,
                (str(payload.get("workspace_name") or ""),
                 str(payload.get("currency") or "ZAR"),
                 str(payload.get("timezone") or "Africa/Maseru"),
                 int(user.get("id") or 0) or None),
            )
        _audit(company_id, "settings.update", "commerce_settings", "")
        return jsonify({"ok": True})

    row = db_service.fetch_one(
        f"SELECT * FROM {schema}.commerce_settings WHERE company_id = %s ORDER BY id DESC LIMIT 1",
        (int(company_id),),
    ) or {}
    return jsonify({
        "ok": True,
        "workspace_name": row.get("workspace_name"),
        "currency": row.get("default_currency") or _company_currency(company_id),
        "timezone": row.get("timezone") or "Africa/Maseru",
        "sync_policy": [
            {"key": "Order polling interval", "value": f"{row.get('order_poll_minutes') or 5} minutes"},
            {"key": "Inventory sync interval", "value": f"{row.get('inventory_sync_minutes') or 5} minutes"},
            {"key": "Product sync interval", "value": f"{row.get('product_sync_minutes') or 30} minutes"},
            {"key": "Failed sync retry", "value": "Exponential backoff"},
        ],
    })
