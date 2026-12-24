# BackEnd/Services/commerce/commerce_repricing_routes.py
"""
FinSage Commerce — Competitive repricing API (pricing intelligence).

Register alongside the other Commerce blueprints in api_server.py:

    from BackEnd.Services.commerce.commerce_repricing_routes import commerce_repricing_bp
    app.register_blueprint(commerce_repricing_bp)

Endpoints (permissions follow the pricing convention — products.view to
see, products.edit to change; applying to live channels is additionally
audited):

    GET    /api/companies/<cid>/commerce/pricing/dashboard        repricing KPIs
    GET    /api/companies/<cid>/commerce/pricing/reprice-rules    rules list
    POST   /api/companies/<cid>/commerce/pricing/reprice-rules    create rule
    PATCH  /api/companies/<cid>/commerce/pricing/reprice-rules/<id>   toggle / tune
    DELETE /api/companies/<cid>/commerce/pricing/reprice-rules/<id>   remove
    GET    /api/companies/<cid>/commerce/pricing/competitors      competitor watch (our price vs market)
    GET    /api/companies/<cid>/commerce/pricing/competitor-offers  raw competitor offer feed
    POST   /api/companies/<cid>/commerce/pricing/reprice/run      run a repricing scan now
    GET    /api/companies/<cid>/commerce/pricing/reprice/events   decision audit trail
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
from BackEnd.Services.commerce.commerce_repricing_service import (
    CommerceRepricingService,
    RepricingError,
)

logger = logging.getLogger("finsage.commerce.repricing")

commerce_repricing_bp = Blueprint("commerce_repricing", __name__)

_rp: CommerceRepricingService | None = None


def _prepare(company_id: int) -> CommerceRepricingService:
    ensure_commerce_schema(db_service, company_id)
    ensure_connector_schema(db_service, company_id)
    ensure_finance_schema(db_service, company_id)
    global _rp
    if _rp is None:
        _rp = CommerceRepricingService(db_service)
    return _rp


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


@commerce_repricing_bp.errorhandler(RepricingError)
def _repricing_error(err):
    return jsonify({"ok": False, "error": str(err)}), 400


# ── Dashboard / read models ──────────────────────────────────────

@commerce_repricing_bp.route(
    "/api/companies/<int:company_id>/commerce/pricing/dashboard",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="products.view")
def repricing_dashboard(company_id):
    if request.method == "OPTIONS":
        return "", 204
    rp = _prepare(company_id)
    return jsonify({"ok": True, **rp.pricing_dashboard(company_id)})


@commerce_repricing_bp.route(
    "/api/companies/<int:company_id>/commerce/pricing/competitors",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="products.view")
def competitor_watch(company_id):
    if request.method == "OPTIONS":
        return "", 204
    rp = _prepare(company_id)
    return jsonify({"ok": True, **rp.competitor_watch(
        company_id, q=str(request.args.get("q") or ""),
        limit=min(int(request.args.get("limit") or 60), 200))})


@commerce_repricing_bp.route(
    "/api/companies/<int:company_id>/commerce/pricing/competitor-offers",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="products.view")
def competitor_offers(company_id):
    if request.method == "OPTIONS":
        return "", 204
    rp = _prepare(company_id)
    return jsonify({"ok": True, **rp.competitor_offers(
        company_id, sku=str(request.args.get("sku") or ""),
        limit=min(int(request.args.get("limit") or 120), 300))})


@commerce_repricing_bp.route(
    "/api/companies/<int:company_id>/commerce/pricing/reprice/events",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="products.view")
def reprice_events(company_id):
    if request.method == "OPTIONS":
        return "", 204
    rp = _prepare(company_id)
    return jsonify({"ok": True, **rp.reprice_events(
        company_id, limit=min(int(request.args.get("limit") or 80), 300))})


# ── Rules ────────────────────────────────────────────────────────

@commerce_repricing_bp.route(
    "/api/companies/<int:company_id>/commerce/pricing/reprice-rules",
    methods=["GET", "POST", "OPTIONS"],
)
@require_commerce_access(permission="products.view")
def reprice_rules(company_id):
    if request.method == "OPTIONS":
        return "", 204
    rp = _prepare(company_id)
    if request.method == "POST":
        perms = getattr(g, "commerce_permissions", []) or []
        if "products.edit" not in perms:
            return jsonify({"ok": False,
                            "error": "Missing Commerce permission: products.edit"}), 403
        payload = _payload()
        rule = rp.create_rule(
            company_id,
            name=str(payload.get("name") or ""),
            scope=str(payload.get("scope") or "channel"),
            strategy=str(payload.get("strategy") or "match"),
            undercut_value=payload.get("undercut_value") or 0,
            min_margin_pct=payload.get("min_margin_pct") if payload.get("min_margin_pct") is not None else 10.0,
            min_price=payload.get("min_price"),
            max_change_pct=payload.get("max_change_pct") if payload.get("max_change_pct") is not None else 20.0,
            channel_id=payload.get("channel_id"),
            sku=str(payload.get("sku") or ""),
            follow_rises=bool(payload.get("follow_rises", False)),
            auto_apply=bool(payload.get("auto_apply", True)),
            actor_user_id=_actor(),
        )
        _audit(company_id, "pricing.reprice_rule.create",
               "commerce_reprice_rule", rule.get("label"), rule)
        return jsonify({"ok": True, **rule})
    return jsonify({"ok": True, **rp.rules(company_id)})


@commerce_repricing_bp.route(
    "/api/companies/<int:company_id>/commerce/pricing/reprice-rules/<int:rule_id>",
    methods=["PATCH", "DELETE", "OPTIONS"],
)
@require_commerce_permission("products.edit")
def reprice_rule_update(company_id, rule_id):
    if request.method == "OPTIONS":
        return "", 204
    rp = _prepare(company_id)
    if request.method == "DELETE":
        result = rp.delete_rule(company_id, rule_id)
        _audit(company_id, "pricing.reprice_rule.delete",
               "commerce_reprice_rule", f"RR-{int(rule_id):03d}", result)
        return jsonify({"ok": True, **result})
    result = rp.update_rule(company_id, rule_id, payload=_payload())
    _audit(company_id, "pricing.reprice_rule.update",
           "commerce_reprice_rule", f"RR-{int(rule_id):03d}", result)
    return jsonify({"ok": True, **result})


# ── Run the scan ─────────────────────────────────────────────────

@commerce_repricing_bp.route(
    "/api/companies/<int:company_id>/commerce/pricing/reprice/run",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("products.edit")
def reprice_run(company_id):
    """Run a repricing scan now. Pulls fresh competitor prices for every
    connected channel first, then evaluates all active rules."""
    if request.method == "OPTIONS":
        return "", 204
    rp = _prepare(company_id)
    payload = _payload()
    channel_id = payload.get("channel_id")

    # Fresh observations: one connector pull per connected channel.
    observed = _observe_all(company_id, channel_id=channel_id)

    def factory(provider, channel):
        from BackEnd.Services.commerce.connectors.adapters import build_connector
        from BackEnd.Services.commerce.connectors.sync_runner import (
            provider_api_base,
        )
        from BackEnd.Services.commerce.connectors.vault import (
            get_credentials, CredentialVaultError,
        )
        creds = get_credentials(channel.get("credential_vault_ref") or "")
        return build_connector(provider, creds, provider_api_base(provider))

    connector_errors: list[str] = [o.get("error") for o in observed
                                   if o.get("error")]
    try:
        result = rp.run_scan(company_id, channel_id=channel_id,
                             connector_factory=factory,
                             actor_user_id=_actor())
    except Exception as exc:
        logger.exception("repricing scan failed for company %s", company_id)
        return jsonify({"ok": False, "error": f"scan failed: {exc}"}), 500
    if connector_errors:
        result["observation_errors"] = connector_errors
    _audit(company_id, "pricing.reprice.scan", "commerce_reprice_events", "",
           {k: v for k, v in result.items() if k != "errors"} | {"errors": len(result.get("errors") or [])})
    return jsonify({"ok": True, **result})


def _observe_all(company_id: int, channel_id: int | None = None) -> list[dict]:
    """Pull the competitor price feed for each connected channel."""
    rp = _prepare(company_id)
    schema = f"company_{int(company_id)}"
    sql = f"""
        SELECT id, provider, seller_name, status, credential_vault_ref
        FROM {schema}.commerce_channels WHERE company_id = %s
    """
    params: tuple = (int(company_id),)
    if channel_id:
        sql += " AND id = %s"
        params = (int(company_id), int(channel_id))
    channels = db_service.fetch_all(sql, params) or []
    out = []
    from BackEnd.Services.commerce.connectors.adapters import build_connector
    from BackEnd.Services.commerce.connectors.base import ConnectorError
    from BackEnd.Services.commerce.connectors.sync_runner import provider_api_base
    from BackEnd.Services.commerce.connectors.vault import (
        get_credentials, CredentialVaultError,
    )
    for ch in channels:
        if str(ch.get("status")) != "connected":
            continue
        provider = str(ch.get("provider") or "").lower()
        try:
            creds = get_credentials(ch.get("credential_vault_ref") or "")
            connector = build_connector(provider, creds, provider_api_base(provider))
            counts = rp.observe_competitor_offers(company_id, ch, connector)
            out.append({"channel": provider, **counts})
        except (ConnectorError, CredentialVaultError) as exc:
            out.append({"channel": provider, "error": str(exc)})
    return out
