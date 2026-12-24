# BackEnd/Services/commerce/commerce_finance_routes.py
"""
FinSage Commerce — Phase 6 (Financial integration) API.

Register alongside the other Commerce blueprints in api_server.py:

    from BackEnd.Services.commerce.commerce_finance_routes import commerce_finance_bp
    app.register_blueprint(commerce_finance_bp)

Endpoints (all company-scoped and Commerce-permission-gated):

    GET    /api/companies/<cid>/commerce/finance/overview        finance KPI strip
    GET    /api/companies/<cid>/commerce/fees                    fee analytics (Transactions & Fees)
    GET    /api/companies/<cid>/commerce/fees/events             fee event ledger
    POST   /api/companies/<cid>/commerce/fees/recompute          recompute expected fees
    POST   /api/companies/<cid>/commerce/settlements/import      statement import (manual)
    GET    /api/companies/<cid>/commerce/settlements/<id>/detail batch + lines + exceptions
    POST   /api/companies/<cid>/commerce/settlements/<id>/reconcile   match lines → exceptions
    POST   /api/companies/<cid>/commerce/settlements/<id>/approve     approve + post GL journal
    GET    /api/companies/<cid>/commerce/reconciliation/exceptions    exception queue
    POST   /api/companies/<cid>/commerce/reconciliation/exceptions/<id>/resolve
    GET    /api/companies/<cid>/commerce/gl/mappings             chart-of-accounts mapping
    PATCH  /api/companies/<cid>/commerce/gl/mappings             update a mapping
    GET    /api/companies/<cid>/commerce/gl/journals             posted journals
    GET    /api/companies/<cid>/commerce/gl/journals/<id>        journal detail (balanced lines)
    GET    /api/companies/<cid>/commerce/analytics/profitability channel profitability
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
from BackEnd.Services.commerce.connectors.connector_schema import ensure_connector_schema
from BackEnd.Services.commerce.commerce_finance_schema import ensure_finance_schema
from BackEnd.Services.commerce.commerce_operations_schema import ensure_operations_schema
from BackEnd.Services.commerce.commerce_finance_service import (
    CommerceFinanceService,
    FinanceError,
)

logger = logging.getLogger("finsage.commerce.finance")

commerce_finance_bp = Blueprint("commerce_finance", __name__)

_fin: CommerceFinanceService | None = None


def _prepare(company_id: int) -> CommerceFinanceService:
    """Idempotent per-request schema + service bootstrap."""
    ensure_commerce_schema(db_service, company_id)
    ensure_connector_schema(db_service, company_id)
    ensure_operations_schema(db_service, company_id)
    ensure_finance_schema(db_service, company_id)
    global _fin
    if _fin is None:
        _fin = CommerceFinanceService(db_service)
    return _fin


def _actor() -> int | None:
    user = getattr(g, "current_user", {}) or {}
    return int(user.get("id") or 0) or None


def _payload() -> dict:
    return request.get_json(silent=True) or {}


def _audit(company_id: int, action: str, entity_type: str = "",
           entity_id: str = "", detail: dict | None = None):
    user = getattr(g, "current_user", {}) or {}
    record_commerce_audit(
        db_service, company_id,
        actor_user_id=user.get("id"),
        action=action, entity_type=entity_type, entity_id=entity_id,
        detail=detail, ip_address=request.remote_addr or "",
    )


@commerce_finance_bp.errorhandler(FinanceError)
def _finance_error(err):
    return jsonify({"ok": False, "error": str(err)}), 400


# ═══════════════════════════════════════════════════════════════
# Finance overview + fees
# ═══════════════════════════════════════════════════════════════

@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/finance/overview",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="settlements.view")
def finance_overview(company_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    return jsonify({"ok": True, **fin.finance_overview(company_id)})


@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/fees",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="settlements.view")
def fees_overview(company_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    days = max(1, min(int(request.args.get("days") or 30), 365))
    return jsonify({"ok": True, **fin.fees_overview(company_id, days=days)})


@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/fees/events",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="settlements.view")
def fee_events(company_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    return jsonify({"ok": True, **fin.fee_events_list(
        company_id,
        q=str(request.args.get("q") or ""),
        fee_type=str(request.args.get("fee_type") or ""),
        status=str(request.args.get("status") or ""),
        limit=min(int(request.args.get("limit") or 100), 300),
    )})


@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/fees/recompute",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("settlements.reconcile")
def fees_recompute(company_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    result = fin.recompute_open_fees(company_id)
    _audit(company_id, "finance.fees.recompute", "commerce_fee_events", "",
           result)
    return jsonify({"ok": True, **result})


# ═══════════════════════════════════════════════════════════════
# Settlements — import / reconcile / approve
# ═══════════════════════════════════════════════════════════════

@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/settlements/import",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("settlements.reconcile")
def settlements_import(company_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    payload = _payload()
    result = fin.import_settlement(
        company_id,
        provider=str(payload.get("provider") or ""),
        period_label=str(payload.get("period_label") or ""),
        gross=payload.get("gross") or 0,
        fees=payload.get("fees") or 0,
        net=payload.get("net") or 0,
        lines=payload.get("lines") or [],
        channel_id=payload.get("channel_id"),
        source="manual",
    )
    _audit(company_id, "finance.settlement.import", "commerce_settlement",
           result.get("label"), result)
    return jsonify({"ok": True, **result})


@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/settlements/<int:settlement_id>/detail",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="settlements.view")
def settlement_detail(company_id, settlement_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    detail = fin.settlement_detail(company_id, settlement_id)
    if not detail:
        return jsonify({"ok": False, "error": "Settlement not found"}), 404
    return jsonify({"ok": True, **detail})


@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/settlements/<int:settlement_id>/reconcile",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("settlements.reconcile")
def settlement_reconcile(company_id, settlement_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    result = fin.reconcile_settlement(company_id, settlement_id)
    _audit(company_id, "finance.settlement.reconcile", "commerce_settlement",
           result.get("label"), result)
    return jsonify({"ok": True, **result})


@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/settlements/<int:settlement_id>/approve",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("settlements.approve")
def settlement_approve(company_id, settlement_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    payload = _payload()
    result = fin.approve_settlement(
        company_id, settlement_id,
        actor_user_id=_actor(),
        memo=str(payload.get("memo") or ""),
    )
    _audit(company_id, "finance.settlement.approve", "commerce_settlement",
           f"STL-{int(settlement_id):03d}", result)
    return jsonify({"ok": True, **result})


# ═══════════════════════════════════════════════════════════════
# Reconciliation exception queue
# ═══════════════════════════════════════════════════════════════

@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/reconciliation/exceptions",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="settlements.view")
def reconciliation_exceptions(company_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    return jsonify({"ok": True, **fin.exceptions_list(
        company_id, status=str(request.args.get("status") or "open"))})


@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/reconciliation/exceptions/<int:exception_id>/resolve",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("settlements.reconcile")
def resolve_exception(company_id, exception_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    payload = _payload()
    result = fin.resolve_exception(
        company_id, exception_id,
        action=str(payload.get("action") or ""),
        note=str(payload.get("note") or ""),
        matched_order_id=payload.get("matched_order_id"),
        actor_user_id=_actor(),
    )
    _audit(company_id, "finance.exception.resolve",
           "commerce_reconciliation_exception", str(exception_id), result)
    return jsonify({"ok": True, **result})


# ═══════════════════════════════════════════════════════════════
# GL integration
# ═══════════════════════════════════════════════════════════════

@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/gl/mappings",
    methods=["GET", "PATCH", "OPTIONS"],
)
@require_commerce_access(permission="settlements.view")
def gl_mappings(company_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    if request.method == "PATCH":
        if not _has_perm("settlements.approve"):
            return jsonify({"ok": False,
                            "error": "Missing Commerce permission: settlements.approve"}), 403
        payload = _payload()
        result = fin.update_gl_mapping(
            company_id,
            mapping_key=str(payload.get("mapping_key") or ""),
            account_code=str(payload.get("account_code") or ""),
            account_name=str(payload.get("account_name") or ""),
            actor_user_id=_actor(),
        )
        _audit(company_id, "finance.gl.mapping.update",
               "commerce_gl_account_mapping",
               result.get("mapping_key"), result)
        return jsonify({"ok": True, **result})
    return jsonify({"ok": True, "mappings": fin.gl_mappings(company_id)})


@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/gl/journals",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="settlements.view")
def gl_journals(company_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    return jsonify({"ok": True, **fin.gl_journals_list(company_id)})


@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/gl/journals/<int:journal_id>",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="settlements.view")
def gl_journal_detail(company_id, journal_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    detail = fin.journal_detail(company_id, journal_id)
    if not detail:
        return jsonify({"ok": False, "error": "Journal not found"}), 404
    return jsonify({"ok": True, **detail})


def _has_perm(permission: str) -> bool:
    perms = getattr(g, "commerce_permissions", []) or []
    return permission in perms


# ═══════════════════════════════════════════════════════════════
# Channel profitability
# ═══════════════════════════════════════════════════════════════

@commerce_finance_bp.route(
    "/api/companies/<int:company_id>/commerce/analytics/profitability",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="analytics.view")
def channel_profitability(company_id):
    if request.method == "OPTIONS":
        return "", 204
    fin = _prepare(company_id)
    days = max(1, min(int(request.args.get("days") or 30), 365))
    return jsonify({"ok": True, **fin.channel_profitability(company_id, days=days)})
