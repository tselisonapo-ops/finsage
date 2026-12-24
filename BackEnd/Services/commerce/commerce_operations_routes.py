# BackEnd/Services/commerce/commerce_operations_routes.py
"""
FinSage Commerce — Phase 5 operations API (fulfilment, returns, pricing).

Register alongside commerce_bp / commerce_connector_bp in api_server.py:

    from BackEnd.Services.commerce.commerce_operations_routes import commerce_operations_bp
    app.register_blueprint(commerce_operations_bp)

Endpoints (all company-scoped and Commerce-permission-gated):

    GET    /api/companies/<cid>/commerce/fulfilment/queue      board + KPIs
    GET    /api/companies/<cid>/commerce/fulfilment/candidates orders ready to fulfil
    GET    /api/companies/<cid>/commerce/fulfilment/<id>       run detail (lines, events)
    POST   /api/companies/<cid>/commerce/fulfilment            create run for an order
    POST   /api/companies/<cid>/commerce/fulfilment/<id>/pick     per-line picks
    POST   /api/companies/<cid>/commerce/fulfilment/<id>/pack     per-line packs
    POST   /api/companies/<cid>/commerce/fulfilment/<id>/dispatch carrier + tracking + stock
    POST   /api/companies/<cid>/commerce/fulfilment/<id>/complete
    POST   /api/companies/<cid>/commerce/fulfilment/<id>/cancel
    GET    /api/companies/<cid>/commerce/returns               RMA list + KPIs
    GET    /api/companies/<cid>/commerce/returns/<id>          RMA detail (lines, refunds)
    POST   /api/companies/<cid>/commerce/returns               create RMA from an order
    POST   /api/companies/<cid>/commerce/returns/<id>/decide   approve / reject
    POST   /api/companies/<cid>/commerce/returns/<id>/receive  receive units (+ restock)
    POST   /api/companies/<cid>/commerce/returns/<id>/refund   record a refund
    GET    /api/companies/<cid>/commerce/pricing/rules
    POST   /api/companies/<cid>/commerce/pricing/rules
    PATCH  /api/companies/<cid>/commerce/pricing/rules/<id>
    DELETE /api/companies/<cid>/commerce/pricing/rules/<id>
    GET    /api/companies/<cid>/commerce/pricing/preview       effective price per listing
"""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request, g

from BackEnd.Services.db_service import db_service
from BackEnd.Services.commerce.commerce_access import (
    require_commerce_access,
    require_commerce_permission,
)
from BackEnd.Services.commerce.commerce_schema import (
    ensure_commerce_schema,
    record_commerce_audit,
)
from BackEnd.Services.commerce.commerce_operations_schema import (
    ensure_operations_schema,
)
from BackEnd.Services.commerce.commerce_operations_service import (
    CommerceOperationsService,
    OperationsError,
)

logger = logging.getLogger("finsage.commerce.operations")

commerce_operations_bp = Blueprint("commerce_operations", __name__)

_ops: CommerceOperationsService | None = None


def _prepare(company_id: int) -> CommerceOperationsService:
    """Idempotent per-request schema + service bootstrap (connector-routes
    convention)."""
    ensure_commerce_schema(db_service, company_id)
    ensure_operations_schema(db_service, company_id)
    global _ops
    if _ops is None:
        from BackEnd.Services.commerce.commerce_inventory_service import (
            CommerceInventoryService,
        )
        _ops = CommerceOperationsService(
            db_service, CommerceInventoryService(db_service))
    return _ops


def _audit(company_id: int, action: str, entity_type: str = "",
           entity_id: str = "", detail: dict | None = None):
    user = getattr(g, "current_user", {}) or {}
    record_commerce_audit(
        db_service, company_id,
        actor_user_id=user.get("id"),
        action=action, entity_type=entity_type, entity_id=entity_id,
        detail=detail, ip_address=request.remote_addr or "",
    )


def _actor() -> int | None:
    user = getattr(g, "current_user", {}) or {}
    return int(user.get("id") or 0) or None


def _payload() -> dict:
    return request.get_json(silent=True) or {}


@commerce_operations_bp.errorhandler(OperationsError)
def _operations_error(err):
    return jsonify({"ok": False, "error": str(err)}), 400


# ═══════════════════════════════════════════════════════════════
# Fulfilment
# ═══════════════════════════════════════════════════════════════

@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/fulfilment/queue",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="fulfilment.view")
def ops_fulfilment_queue(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    return jsonify({"ok": True, **ops.fulfilment_queue(
        company_id, status=str(request.args.get("status") or ""),
        q=str(request.args.get("q") or ""))})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/fulfilment/candidates",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="fulfilment.view")
def ops_fulfilment_candidates(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    return jsonify({"ok": True, **ops.fulfilment_candidates(
        company_id, q=str(request.args.get("q") or ""))})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/fulfilment",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("fulfilment.pick")
def ops_fulfilment_create(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    payload = _payload()
    run = ops.create_fulfilment(
        company_id,
        order_number=str(payload.get("order_number") or ""),
        priority=str(payload.get("priority") or "Normal"),
        warehouse=str(payload.get("warehouse") or "Main warehouse"),
        notes=str(payload.get("notes") or ""),
        actor_user_id=_actor(),
    )
    _audit(company_id, "fulfilment.create", "commerce_fulfilment",
           run.get("label"), run)
    return jsonify({"ok": True, **run})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/fulfilment/<int:fulfilment_id>",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="fulfilment.view")
def ops_fulfilment_detail(company_id, fulfilment_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    detail = ops.fulfilment_detail(company_id, fulfilment_id)
    if not detail:
        return jsonify({"ok": False, "error": "Fulfilment run not found"}), 404
    return jsonify({"ok": True, **detail})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/fulfilment/<int:fulfilment_id>/pick",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("fulfilment.pick")
def ops_fulfilment_pick(company_id, fulfilment_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    result = ops.pick(company_id, fulfilment_id,
                      lines=_payload().get("lines") or [],
                      actor_user_id=_actor())
    _audit(company_id, "fulfilment.pick", "commerce_fulfilment",
           f"FUL-{int(fulfilment_id):04d}", {"status": result.get("status")})
    return jsonify({"ok": True, **result})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/fulfilment/<int:fulfilment_id>/pack",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("fulfilment.pack")
def ops_fulfilment_pack(company_id, fulfilment_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    result = ops.pack(company_id, fulfilment_id,
                      lines=_payload().get("lines") or [],
                      actor_user_id=_actor())
    _audit(company_id, "fulfilment.pack", "commerce_fulfilment",
           f"FUL-{int(fulfilment_id):04d}", {"status": result.get("status")})
    return jsonify({"ok": True, **result})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/fulfilment/<int:fulfilment_id>/dispatch",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("fulfilment.dispatch")
def ops_fulfilment_dispatch(company_id, fulfilment_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    payload = _payload()
    result = ops.dispatch(
        company_id, fulfilment_id,
        carrier=str(payload.get("carrier") or ""),
        tracking_number=str(payload.get("tracking_number") or ""),
        label_ref=str(payload.get("label_ref") or ""),
        actor_user_id=_actor(),
    )
    _audit(company_id, "fulfilment.dispatch", "commerce_fulfilment",
           f"FUL-{int(fulfilment_id):04d}",
           {"carrier": result.get("carrier"), "tracking": result.get("tracking_number")})
    return jsonify({"ok": True, **result})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/fulfilment/<int:fulfilment_id>/complete",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("fulfilment.dispatch")
def ops_fulfilment_complete(company_id, fulfilment_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    result = ops.complete(company_id, fulfilment_id, actor_user_id=_actor())
    _audit(company_id, "fulfilment.complete", "commerce_fulfilment",
           f"FUL-{int(fulfilment_id):04d}", result)
    return jsonify({"ok": True, **result})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/fulfilment/<int:fulfilment_id>/cancel",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("fulfilment.dispatch")
def ops_fulfilment_cancel(company_id, fulfilment_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    result = ops.cancel(company_id, fulfilment_id,
                        reason=str(_payload().get("reason") or ""),
                        actor_user_id=_actor())
    _audit(company_id, "fulfilment.cancel", "commerce_fulfilment",
           f"FUL-{int(fulfilment_id):04d}", result)
    return jsonify({"ok": True, **result})


# ═══════════════════════════════════════════════════════════════
# Returns & refunds
# ═══════════════════════════════════════════════════════════════

@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/returns",
    methods=["GET", "POST", "OPTIONS"],
)
@require_commerce_access(permission="returns.view")
def ops_returns(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    if request.method == "POST":
        if not _has_perm("returns.approve"):
            return jsonify({"ok": False,
                            "error": "Missing Commerce permission: returns.approve"}), 403
        payload = _payload()
        rma = ops.create_return(
            company_id,
            order_number=str(payload.get("order_number") or ""),
            lines=payload.get("lines") or [],
            reason=str(payload.get("reason") or ""),
            resolution=str(payload.get("resolution") or "refund"),
            restock=bool(payload.get("restock", True)),
            customer_note=str(payload.get("customer_note") or ""),
            actor_user_id=_actor(),
        )
        _audit(company_id, "returns.create", "commerce_return",
               rma.get("rma_number"), rma)
        return jsonify({"ok": True, **rma})
    return jsonify({"ok": True, **ops.returns_list(
        company_id, status=str(request.args.get("status") or ""),
        q=str(request.args.get("q") or ""))})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/returns/<int:return_id>",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="returns.view")
def ops_return_detail(company_id, return_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    detail = ops.return_detail(company_id, return_id)
    if not detail:
        return jsonify({"ok": False, "error": "RMA not found"}), 404
    return jsonify({"ok": True, **detail})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/returns/<int:return_id>/decide",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("returns.approve")
def ops_return_decide(company_id, return_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    payload = _payload()
    result = ops.decide_return(
        company_id, return_id,
        approve=bool(payload.get("approve", True)),
        note=str(payload.get("note") or ""),
        actor_user_id=_actor(),
    )
    _audit(company_id, "returns.decide", "commerce_return",
           result.get("rma_number"), result)
    return jsonify({"ok": True, **result})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/returns/<int:return_id>/receive",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("inventory.adjust")
def ops_return_receive(company_id, return_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    result = ops.receive_return(company_id, return_id,
                                lines=_payload().get("lines") or [],
                                actor_user_id=_actor())
    _audit(company_id, "returns.receive", "commerce_return",
           f"RMA-{int(return_id):04d}", result)
    return jsonify({"ok": True, **result})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/returns/<int:return_id>/refund",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("returns.approve")
def ops_return_refund(company_id, return_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    payload = _payload()
    result = ops.record_refund(
        company_id, return_id,
        amount=payload.get("amount"),
        method=str(payload.get("method") or "original_payment"),
        provider_ref=str(payload.get("provider_ref") or ""),
        reason=str(payload.get("reason") or ""),
        actor_user_id=_actor(),
    )
    _audit(company_id, "returns.refund", "commerce_return",
           f"RMA-{int(return_id):04d}", result)
    return jsonify({"ok": True, **result})


def _has_perm(permission: str) -> bool:
    perms = getattr(g, "commerce_permissions", []) or []
    return permission in perms


# ═══════════════════════════════════════════════════════════════
# Pricing rules & effective-price preview
# ═══════════════════════════════════════════════════════════════

@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/pricing/rules",
    methods=["GET", "POST", "OPTIONS"],
)
@require_commerce_access(permission="products.view")
def ops_pricing_rules(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    if request.method == "POST":
        if not _has_perm("products.edit"):
            return jsonify({"ok": False,
                            "error": "Missing Commerce permission: products.edit"}), 403
        payload = _payload()
        rule = ops.create_price_rule(
            company_id,
            name=str(payload.get("name") or ""),
            scope=str(payload.get("scope") or "product"),
            rule_type=str(payload.get("rule_type") or "channel_price"),
            price=payload.get("price"),
            channel_id=payload.get("channel_id"),
            sku=str(payload.get("sku") or ""),
            compare_at=payload.get("compare_at"),
            starts_at=payload.get("starts_at"),
            ends_at=payload.get("ends_at"),
            actor_user_id=_actor(),
        )
        _audit(company_id, "pricing.rule.create", "commerce_price_rule",
               rule.get("label"), rule)
        return jsonify({"ok": True, **rule})
    return jsonify({"ok": True, **ops.price_rules(company_id)})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/pricing/rules/<int:rule_id>",
    methods=["PATCH", "DELETE", "OPTIONS"],
)
@require_commerce_permission("products.edit")
def ops_price_rule_update(company_id, rule_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    if request.method == "DELETE":
        result = ops.delete_price_rule(company_id, rule_id)
        _audit(company_id, "pricing.rule.delete", "commerce_price_rule",
               f"PR-{int(rule_id):03d}", result)
        return jsonify({"ok": True, **result})
    payload = _payload()
    result = ops.update_price_rule(
        company_id, rule_id,
        is_active=payload.get("is_active"),
        price=payload.get("price"),
        name=payload.get("name"),
        ends_at=payload.get("ends_at"),
    )
    _audit(company_id, "pricing.rule.update", "commerce_price_rule",
           f"PR-{int(rule_id):03d}", result)
    return jsonify({"ok": True, **result})


@commerce_operations_bp.route(
    "/api/companies/<int:company_id>/commerce/pricing/preview",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="products.view")
def ops_pricing_preview(company_id):
    if request.method == "OPTIONS":
        return "", 204
    ops = _prepare(company_id)
    return jsonify({"ok": True, **ops.pricing_preview(
        company_id, q=str(request.args.get("q") or ""))})
