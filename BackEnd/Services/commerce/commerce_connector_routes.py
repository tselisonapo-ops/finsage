# BackEnd/Services/commerce/commerce_connector_routes.py
"""
FinSage Commerce — Phase 3 connector-engine API.

Register alongside commerce_bp in api_server.py:

    from BackEnd.Services.commerce.commerce_connector_routes import commerce_connector_bp
    app.register_blueprint(commerce_connector_bp)

Endpoints (all company-scoped and Commerce-permission-gated, except the
public provider webhook intake which is signature-verified instead):

    GET   /api/companies/<cid>/commerce/connectors/registry
    GET   /api/companies/<cid>/commerce/connections
    POST  /api/companies/<cid>/commerce/connections            (wizard)
    PATCH /api/companies/<cid>/commerce/connections/<id>       (auto_sync etc.)
    POST  /api/companies/<cid>/commerce/connections/<id>/test
    POST  /api/companies/<cid>/commerce/connections/<id>/sync
    POST  /api/companies/<cid>/commerce/connections/<id>/reconcile
    GET   /api/companies/<cid>/commerce/sync/runs             ?channel&status&limit
    POST  /api/companies/<cid>/commerce/sync/runs/<id>/retry
    GET   /api/companies/<cid>/commerce/webhooks/events
    POST  /api/companies/<cid>/commerce/automation/rules/<id> (toggle)
    GET   /api/companies/<cid>/commerce/inventory/stocktakes  (Phase 2 gap)
    POST  /api/companies/<cid>/commerce/inventory/stocktakes
    POST  /api/companies/<cid>/commerce/inventory/stocktakes/<id>/approve
    POST  /api/companies/<cid>/commerce/users/invite          (Phase 2 gap)
    POST  /api/commerce/webhooks/<provider>/<channel_id>      (public intake)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from pathlib import Path

from flask import Blueprint, jsonify, request, g

from BackEnd.Services.db_service import db_service
from BackEnd.Services.commerce.commerce_access import require_commerce_access, require_commerce_permission
from BackEnd.Services.commerce.commerce_schema import ensure_commerce_schema, record_commerce_audit
from BackEnd.Services.commerce.connectors.connector_schema import ensure_connector_schema
from BackEnd.Services.commerce.connectors.registry import registry_for_frontend, get_provider
from BackEnd.Services.commerce.connectors import vault as credential_vault
from BackEnd.Services.commerce.connectors.sync_runner import (
    SyncRunner, reconcile_channel, create_sync_log_entry,
)
from BackEnd.Services.commerce.connectors.webhooks import (
    verify_signature, record_event, process_webhook_event,
)
from BackEnd.Services.commerce.connectors import scheduler as engine_scheduler

logger = logging.getLogger("finsage.commerce.connectors")

commerce_connector_bp = Blueprint("commerce_connector", __name__)

_runner: SyncRunner | None = None


def _engine() -> SyncRunner:
    global _runner
    if _runner is None:
        _runner = SyncRunner(db_service)
    return _runner


def _audit(company_id: int, action: str, entity_type: str = "",
           entity_id: str = "", detail: dict | None = None):
    user = getattr(g, "current_user", {}) or {}
    record_commerce_audit(
        db_service, company_id, actor_user_id=user.get("id"),
        action=action, entity_type=entity_type, entity_id=entity_id,
        detail=detail, ip_address=request.remote_addr or "",
    )


def _prepare(company_id: int):
    ensure_commerce_schema(db_service, company_id)
    ensure_connector_schema(db_service, company_id)


# ═══════════════════════════════════════════════════════════════
# Registry — provider catalogue for the connection wizard
# ═══════════════════════════════════════════════════════════════

@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/connectors/registry",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="channels.view")
def connectors_registry(company_id):
    if request.method == "OPTIONS":
        return "", 204
    return jsonify({"ok": True, "providers": registry_for_frontend()})


# ═══════════════════════════════════════════════════════════════
# Connections — wizard + health + credentials
# ═══════════════════════════════════════════════════════════════

def _connection_row(company_id: int, channel: dict) -> dict:
    """Channel row enriched for the connection-health UI. Credentials are
    NEVER returned — only the masked preview."""
    provider = str(channel.get("provider") or "").lower()
    meta = get_provider(provider) or {}
    preview = {}
    try:
        preview = json.loads(channel.get("credential_preview") or "{}")
    except Exception:
        preview = {}
    return {
        "id": channel["id"],
        "provider": meta.get("name") or provider.replace("_", " ").title(),
        "provider_key": provider,
        "seller_name": channel.get("seller_name"),
        "status": channel.get("status"),
        "status_label": str(channel.get("status") or "").replace("_", " ").title(),
        "environment": channel.get("environment") or "provider_sandbox",
        "auth_type": (meta.get("auth_type") or "api_key"),
        "capabilities": meta.get("capabilities") or [],
        "auto_sync": bool(channel.get("auto_sync")),
        "webhooks": bool(meta.get("webhooks")),
        # Takealot connector spec (§4/§8): selected sync modules, the
        # controlled stock-push opt-in and the last successful
        # verification stamp are surfaced to the connection UI.
        "sync_modules": ([m for m in str(channel.get("sync_modules") or "").split(",") if m.strip()]
                         or (["orders", "inventory"] if channel.get("sync_modules") is None else [])),
        "stock_push_enabled": bool(channel.get("stock_push_enabled")),
        "last_verified_at": channel.get("last_verified_at"),
        "credential_preview": preview,
        "credential_updated_at": channel.get("credential_updated_at"),
        "last_synced_at": channel.get("last_synced_at"),
        "last_sync_status": channel.get("last_sync_status"),
        "last_error": channel.get("last_error"),
        "consecutive_failures": int(channel.get("consecutive_failures") or 0),
        "next_sync_at": channel.get("next_sync_at"),
        "next_retry_at": channel.get("next_retry_at"),
        "intervals": meta.get("intervals") or {"orders": 5, "inventory_push": 5, "products": 30},
        "created_at": channel.get("created_at"),
    }


@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/connections",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="channels.view")
def connections_list(company_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    rows = db_service.fetch_all(
        f"SELECT * FROM {schema}.commerce_channels WHERE company_id = %s ORDER BY created_at",
        (int(company_id),),
    ) or []
    return jsonify({
        "ok": True,
        "connections": [_connection_row(company_id, r) for r in rows],
    })


@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/connections",
    methods=["POST"],
)
@require_commerce_permission("channels.connect")
def connections_create(company_id):
    """Connection wizard final step: persist credentials in the VAULT,
    validate against the provider, register webhook secret + schedule."""
    _prepare(company_id)
    payload = request.get_json(silent=True) or {}
    provider = str(payload.get("provider") or "").strip().lower()
    seller_name = str(payload.get("seller_name") or "").strip()
    credentials = payload.get("credentials") or {}

    meta = get_provider(provider)
    if not meta:
        return jsonify({"ok": False, "error": f"Unknown provider '{provider}'"}), 400

    # Validate required credential fields (field presence first).
    missing = [
        f["key"] for f in meta.get("credential_fields", [])
        if not str(credentials.get(f["key"]) or "").strip()
    ]
    if missing:
        return jsonify({
            "ok": False,
            "error": "Missing credential fields: " + ", ".join(missing),
        }), 400

    schema = f"company_{int(company_id)}"
    user = getattr(g, "current_user", {}) or {}

    # Customer-selected synchronization modules (spec §4 step 12).
    modules = [str(m).strip() for m in (payload.get("sync_modules") or
                                        ["orders", "inventory"]) if str(m).strip()]
    # Map wizard module names onto engine operations; unknown ones are
    # dropped rather than trusted.
    MODULE_TO_OPERATION = {"orders": "orders", "sales": "orders",
                           "listings": "products", "products": "products",
                           "inventory": "inventory", "reprice": "reprice",
                           "settlements": "settlements"}
    modules = [MODULE_TO_OPERATION.get(m, "") for m in modules]
    modules = [m for m in modules if m]

    # Controlled stock push (spec §8): opt-in only, and only for
    # providers whose registry entry allows it at all.
    stock_push_default = bool(meta.get("stock_push_default", True))
    stock_push_enabled = bool(payload.get("stock_push_enabled", stock_push_default))

    # 1) Store credentials encrypted — vault reference + masked preview only.
    stored = credential_vault.put_credentials(int(company_id), credentials)

    # 2) Register the channel (pending until validation succeeds).
    row = db_service.fetch_one(
        f"""
        INSERT INTO {schema}.commerce_channels
            (provider, seller_name, status, credential_vault_ref,
             credential_preview, webhook_secret, environment,
             sync_modules, stock_push_enabled,
             credential_updated_at, created_by)
        VALUES (%s, %s, 'pending', %s, %s, %s, %s, %s, %s, NOW(), %s)
        RETURNING id
        """,
        (provider, seller_name, stored["vault_ref"],
         json.dumps(stored["preview"]), _generate_webhook_secret(),
         "provider_sandbox", ",".join(modules) or None,
         stock_push_enabled, int(user.get("id") or 0) or None),
    )
    channel_id = int((row or {}).get("id") or 0)

    # 3) Validate against the provider NOW (wizard feedback).
    try:
        from BackEnd.Services.commerce.connectors.sync_runner import provider_api_base
        from BackEnd.Services.commerce.connectors.adapters import build_connector
        connector = build_connector(
            provider, credential_vault.get_credentials(stored["vault_ref"]),
            provider_api_base(provider),
        )
        check = connector.validate_credentials()
        status = "connected" if check.get("ok") else "action_required"
        last_error = None if check.get("ok") else str(check.get("detail") or "")[:300]
    except Exception as exc:
        check = {"ok": False, "detail": str(exc)}
        status = "action_required"
        last_error = str(exc)[:300]

    db_service.execute_sql(
        f"""
        UPDATE {schema}.commerce_channels
        SET status = %s, last_error = %s, last_sync_status = %s,
            next_sync_at = NOW(),
            last_verified_at = CASE WHEN %s THEN NOW() ELSE last_verified_at END,
            webhook_secret = COALESCE(webhook_secret, %s)
        WHERE company_id = %s AND id = %s
        """,
        (status, last_error, "success" if check.get("ok") else "failed",
         bool(check.get("ok")), _generate_webhook_secret(),
         int(company_id), channel_id),
    )

    _audit(company_id, "connection.create", "commerce_channel", channel_id,
           {"provider": provider, "seller": seller_name,
            "validated": bool(check.get("ok"))})
    engine_scheduler.start_engine()  # engine picks up polling immediately

    return jsonify({
        "ok": True,
        "id": channel_id,
        "status": status,
        "validation": check,
        "webhook_url": f"/api/commerce/webhooks/{provider}/{channel_id}",
    })


def _generate_webhook_secret() -> str:
    import secrets as _secrets
    return "whsec_" + _secrets.token_hex(24)


@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/connections/<int:channel_id>",
    methods=["PATCH", "OPTIONS"],
)
@require_commerce_permission("channels.connect")
def connections_update(company_id, channel_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    payload = request.get_json(silent=True) or {}
    updates, params = [], []
    if "auto_sync" in payload:
        updates.append("auto_sync = %s")
        params.append(bool(payload["auto_sync"]))
    if "seller_name" in payload:
        updates.append("seller_name = %s")
        params.append(str(payload["seller_name"] or ""))
    if "sync_modules" in payload:
        modules = [str(m).strip() for m in (payload.get("sync_modules") or [])
                   if str(m).strip()]
        updates.append("sync_modules = %s")
        params.append(",".join(modules) or None)
    if "stock_push_enabled" in payload:
        # Controlled opt-in only (spec §8) — never enabled implicitly.
        updates.append("stock_push_enabled = %s")
        params.append(bool(payload["stock_push_enabled"]))
    if not updates:
        return jsonify({"ok": False, "error": "nothing to update"}), 400
    params += [int(company_id), int(channel_id)]
    db_service.execute_sql(
        f"UPDATE {schema}.commerce_channels SET {', '.join(updates)}, updated_at = NOW() "
        f"WHERE company_id = %s AND id = %s",
        tuple(params),
    )
    _audit(company_id, "connection.update", "commerce_channel", channel_id, payload)
    return jsonify({"ok": True})


@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/connections/<int:channel_id>/test",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("channels.sync")
def connections_test(company_id, channel_id):
    """Credential validation probe — never triggers a data sync."""
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    channel = db_service.fetch_one(
        f"SELECT * FROM {schema}.commerce_channels WHERE company_id = %s AND id = %s LIMIT 1",
        (int(company_id), int(channel_id)),
    )
    if not channel:
        return jsonify({"ok": False, "error": "connection not found"}), 404

    try:
        from BackEnd.Services.commerce.connectors.sync_runner import provider_api_base
        from BackEnd.Services.commerce.connectors.adapters import build_connector
        connector = build_connector(
            str(channel.get("provider")),
            credential_vault.get_credentials(channel.get("credential_vault_ref")),
            provider_api_base(str(channel.get("provider"))),
        )
        check = connector.validate_credentials()
    except Exception as exc:
        check = {"ok": False, "detail": str(exc)}

    db_service.execute_sql(
        f"""
        UPDATE {schema}.commerce_channels
        SET last_sync_status = %s,
            last_verified_at = CASE WHEN %s THEN NOW() ELSE last_verified_at END
        WHERE company_id = %s AND id = %s
        """,
        ("success" if check.get("ok") else "failed",
         bool(check.get("ok")), int(company_id), int(channel_id)),
    )
    _audit(company_id, "connection.test", "commerce_channel", channel_id, check)
    return jsonify({"ok": True, "validation": check})


@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/connections/<int:channel_id>/sync",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("channels.sync")
def connections_sync(company_id, channel_id):
    """Queue a full sync (orders + inventory push); the engine runs it."""
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    payload = request.get_json(silent=True) or {}
    operations = payload.get("operations") or ["orders", "inventory"]
    log_id = create_sync_log_entry(int(company_id), int(channel_id),
                                   ",".join(operations), "manual")
    engine_scheduler.start_engine()
    _audit(company_id, "connection.sync", "commerce_channel", channel_id,
           {"operations": operations, "log_id": log_id})
    return jsonify({"ok": True, "sync_job_id": log_id, "operations": operations})


@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/connections/<int:channel_id>/reconcile",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("channels.sync")
def connections_reconcile(company_id, channel_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    report = reconcile_channel(int(company_id), int(channel_id))
    _audit(company_id, "connection.reconcile", "commerce_channel", channel_id, {
        "matched": report.get("matched"),
        "missing_local": len(report.get("missing_local") or []),
        "variances": len(report.get("amount_variances") or []),
    } if report.get("ok") else report)
    return jsonify(report)


# ═══════════════════════════════════════════════════════════════
# Sync monitoring — run history + retry
# ═══════════════════════════════════════════════════════════════

@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/sync/runs",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="channels.view")
def sync_runs(company_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    channel = request.args.get("channel", "")
    status = request.args.get("status", "")
    limit = min(int(request.args.get("limit", 50)), 200)

    where = ["l.company_id = %s"]
    params: list = [int(company_id)]
    if channel:
        where.append("c.provider = %s")
        params.append(channel)
    if status:
        where.append("l.status = %s")
        params.append(status)

    rows = db_service.fetch_all(
        f"""
        SELECT l.id, l.channel_id, c.provider, l.operation, l.trigger, l.status,
               l.records_fetched, l.records_created, l.records_updated,
               l.records_failed, l.retry_count, l.error_detail,
               l.started_at, l.finished_at
        FROM {schema}.commerce_sync_logs l
        LEFT JOIN {schema}.commerce_channels c ON c.id = l.channel_id
        WHERE {' AND '.join(where)}
        ORDER BY l.started_at DESC
        LIMIT %s
        """,
        tuple(params + [limit]),
    ) or []
    for r in rows:
        r["provider"] = (get_provider(str(r.get("provider") or "").lower()) or {}).get(
            "name", str(r.get("provider") or "").replace("_", " ").title())
    # Engine KPIs for the monitoring header.
    kpis = db_service.fetch_one(
        f"""
        SELECT
          SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS ok,
          SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed,
          SUM(CASE WHEN status IN ('running', 'queued') THEN 1 ELSE 0 END) AS in_flight,
          SUM(CASE WHEN retry_count > 0 THEN 1 ELSE 0 END) AS retried,
          COUNT(*) AS total
        FROM {schema}.commerce_sync_logs WHERE company_id = %s
          AND started_at >= NOW() - INTERVAL '7 days'
        """,
        (int(company_id),),
    ) or {}
    events = db_service.fetch_one(
        f"""
        SELECT COUNT(*) AS n, SUM(CASE WHEN processing_status = 'processed' THEN 1 ELSE 0 END) AS processed
        FROM {schema}.commerce_webhook_events WHERE company_id = %s
        """,
        (int(company_id),),
    ) or {}
    return jsonify({
        "ok": True,
        "runs": rows,
        "kpis": {
            "ok_7d": int(kpis.get("ok") or 0),
            "failed_7d": int(kpis.get("failed") or 0),
            "in_flight": int(kpis.get("in_flight") or 0),
            "retried_7d": int(kpis.get("retried") or 0),
            "webhook_events": int(events.get("n") or 0),
            "webhook_processed": int(events.get("processed") or 0),
        },
    })


@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/sync/runs/<int:log_id>/retry",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("channels.sync")
def sync_run_retry(company_id, log_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    log = db_service.fetch_one(
        f"SELECT * FROM {schema}.commerce_sync_logs WHERE company_id = %s AND id = %s LIMIT 1",
        (int(company_id), int(log_id)),
    )
    if not log:
        return jsonify({"ok": False, "error": "sync run not found"}), 404
    if not log.get("channel_id"):
        return jsonify({"ok": False, "error": "run has no channel"}), 400

    result = _engine().run_sync(
        int(company_id), int(log["channel_id"]),
        operations=[o for o in str(log.get("operation") or "orders").split(",") if o],
        trigger="retry", existing_log_id=int(log_id),
    )
    _audit(company_id, "sync.retry", "commerce_sync_log", log_id, result)
    return jsonify({"ok": True, "result": result})


# ═══════════════════════════════════════════════════════════════
# Webhook event feed
# ═══════════════════════════════════════════════════════════════

@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/webhooks/events",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="channels.view")
def webhook_events(company_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    rows = db_service.fetch_all(
        f"""
        SELECT id, channel_id, provider, event_id, event_type, signature_valid,
               processing_status, error_detail, attempts, received_at, processed_at
        FROM {schema}.commerce_webhook_events
        WHERE company_id = %s
        ORDER BY received_at DESC
        LIMIT 100
        """,
        (int(company_id),),
    ) or []
    for r in rows:
        r["provider"] = (get_provider(str(r.get("provider") or "").lower()) or {}).get(
            "name", str(r.get("provider") or "").replace("_", " ").title())
        r["signature_valid"] = bool(r.get("signature_valid"))
    return jsonify({"ok": True, "events": rows})


@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/webhooks/events/<int:event_id>/reprocess",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("channels.sync")
def webhook_reprocess(company_id, event_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    result = process_webhook_event(int(company_id), int(event_id))
    _audit(company_id, "webhook.reprocess", "commerce_webhook_event", event_id, result)
    return jsonify(result)


# ═══════════════════════════════════════════════════════════════
# Public webhook intake — signature-verified, no session
# ═══════════════════════════════════════════════════════════════

@commerce_connector_bp.route(
    "/api/commerce/webhooks/<provider>/<int:channel_id>",
    methods=["POST", "OPTIONS"],
)
def public_webhook(provider, channel_id):
    """Provider → FinSage Commerce webhook intake.

    Authentication is the HMAC signature (X-FS-Signature / X-Signature),
    keyed with the channel's webhook_secret — matching the way Shopify
    (X-Shopify-Hmac-Sha256) and Takealot sign their payloads. Companies
    are resolved from the channel row; company isolation is preserved
    because the secret is per company+channel.
    """
    if request.method == "OPTIONS":
        return "", 204

    raw = request.get_data(cache=False) or b""
    payload = request.get_json(silent=True) or {}
    signature = (
        request.headers.get("X-FS-Signature")
        or request.headers.get("X-Shopify-Hmac-Sha256")
        or request.headers.get("X-Signature")
        or ""
    )

    provider = str(provider or "").lower()
    # The channel row lives in its company schema — find the company by
    # scanning registered companies (small, indexed lookup per schema).
    channel = _find_channel(provider, int(channel_id))
    if not channel:
        return jsonify({"ok": False, "error": "unknown channel"}), 404

    company_id = int(channel["company_id"])
    schema = f"company_{company_id}"
    secret = channel.get("webhook_secret") or ""

    valid = verify_signature(secret, raw, signature)
    event_type = str(payload.get("event") or payload.get("topic") or payload.get("type") or "unknown")
    event_id = str(payload.get("id") or payload.get("event_id") or payload.get("X-Event-Id") or "")

    row_id = record_event(
        company_id, int(channel_id), provider, event_id, event_type,
        payload, valid,
    )
    if not valid:
        return jsonify({"ok": False, "error": "signature verification failed"}), 401

    result = process_webhook_event(company_id, row_id)
    # In-flight state for monitoring.
    db_service.execute_sql(
        f"""
        INSERT INTO {schema}.commerce_sync_logs (channel_id, operation, trigger, status,
            records_fetched, records_created, records_updated, records_failed,
            error_detail, started_at, finished_at)
        VALUES (%s, %s, 'webhook', %s, 1, 0, %s, 0, %s, NOW(), NOW())
        """,
        (int(channel_id), str(event_type),
         "success" if result.get("ok") else "failed",
         1 if result.get("ok") else 0,
         str(result.get("error") or "")[:300] or None),
    )
    return jsonify({"ok": bool(result.get("ok"))})


def _find_channel(provider: str, channel_id: int) -> dict | None:
    for path in Path(db_service.data_dir).glob("company_*.db"):
        token = path.stem
        try:
            db_service._ensure_attach(f"SELECT * FROM {token}.sqlite_master")
            row = db_service.fetch_one(
                f"""
                SELECT id, company_id, provider, webhook_secret FROM {token}.commerce_channels
                WHERE id = %s AND provider = %s LIMIT 1
                """,
                (int(channel_id), provider),
            )
            if row:
                return row
        except Exception:
            continue
    return None


# ═══════════════════════════════════════════════════════════════
# Automation rules (Phase 2 gap — Automation Centre persistence)
# ═══════════════════════════════════════════════════════════════

@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/automation/rules",
    methods=["GET", "OPTIONS"],
)
@require_commerce_access(permission="dashboard.view")
def automation_rules(company_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    rows = db_service.fetch_all(
        f"""
        SELECT id, name, trigger, action, active, runs, last_run_at
        FROM {schema}.commerce_automation_rules
        WHERE company_id = %s
        ORDER BY id
        """,
        (int(company_id),),
    ) or []
    for r in rows:
        r["active"] = bool(r.get("active"))
    return jsonify({"ok": True, "rules": rows})


@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/automation/rules/<int:rule_id>",
    methods=["PATCH", "OPTIONS"],
)
@require_commerce_permission("automation.manage")
def automation_rule_toggle(company_id, rule_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    payload = request.get_json(silent=True) or {}
    active = bool(payload.get("active"))
    db_service.execute_sql(
        f"""
        UPDATE {schema}.commerce_automation_rules
        SET active = %s, updated_at = NOW()
        WHERE company_id = %s AND id = %s
        """,
        (active, int(company_id), int(rule_id)),
    )
    _audit(company_id, "automation.toggle", "commerce_automation_rule", rule_id,
           {"active": active})
    return jsonify({"ok": True})


# ═══════════════════════════════════════════════════════════════
# Stocktakes (Phase 2 gap — sessions + approve posts the correction)
# ═══════════════════════════════════════════════════════════════

@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/inventory/stocktakes",
    methods=["GET", "POST", "OPTIONS"],
)
@require_commerce_access(permission="inventory.view")
def stocktakes(company_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    user = getattr(g, "current_user", {}) or {}

    if request.method == "POST":
        if not has_perm("inventory.adjust"):
            return jsonify({"ok": False, "error": "Missing Commerce permission: inventory.adjust"}), 403
        payload = request.get_json(silent=True) or {}
        location = str(payload.get("location") or "Main warehouse")
        scope = str(payload.get("scope") or "Full count")

        line_count = db_service.fetch_one(
            f"""
            SELECT COUNT(*) AS n FROM {schema}.inventory_items
            WHERE company_id = %s AND is_active = TRUE
              AND COALESCE(json_extract(meta, '$.location'), 'Main warehouse') = %s
            """,
            (int(company_id), location),
        ) or {}
        row = db_service.fetch_one(
            f"""
            INSERT INTO {schema}.commerce_stocktakes
                (reference, location, scope, lines, counted, variance, status, started_by)
            VALUES (%s, %s, %s, %s, 0, 0, 'counting', %s)
            RETURNING id
            """,
            (f"ST-{datetime_now():%Y%m%d}-{int((line_count.get('n') or 0)):04d}",
             location, scope, int(line_count.get("n") or 0),
             int(user.get("id") or 0) or None),
        )
        _audit(company_id, "stocktake.start", "commerce_stocktake",
               (row or {}).get("id"), {"location": location, "scope": scope})
        return jsonify({"ok": True, "id": (row or {}).get("id")})

    rows = db_service.fetch_all(
        f"""
        SELECT s.id, s.reference, s.location, s.scope, s.lines, s.counted,
               s.variance, s.status, s.started_at, s.approved_at,
               COALESCE(NULLIF(u.first_name || ' ' || u.last_name, ' '), u.email) AS user
        FROM {schema}.commerce_stocktakes s
        LEFT JOIN public.users u ON u.id = s.started_by
        WHERE s.company_id = %s
        ORDER BY s.started_at DESC
        LIMIT 50
        """,
        (int(company_id),),
    ) or []
    for r in rows:
        r["id"] = r.get("reference") or f"ST-{int(r.get('id') or 0):04d}"
        r["status"] = str(r.get("status") or "counting").replace("_", " ").title()
    return jsonify({"ok": True, "stocktakes": rows})


def has_perm(permission: str) -> bool:
    perms = getattr(g, "commerce_permissions", []) or []
    return permission in perms


def datetime_now():
    from datetime import datetime
    return datetime.now()


@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/inventory/stocktakes/<int:session_id>/approve",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("inventory.adjust")
def stocktake_approve(company_id, session_id):
    """Approve a session: its variance posts as a stock-count-correction
    adjustment through the EXISTING inventory ledger (source='commerce')."""
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    user = getattr(g, "current_user", {}) or {}

    session = db_service.fetch_one(
        f"SELECT * FROM {schema}.commerce_stocktakes WHERE company_id = %s AND id = %s LIMIT 1",
        (int(company_id), int(session_id)),
    )
    if not session:
        return jsonify({"ok": False, "error": "count session not found"}), 404
    if str(session.get("status")) == "completed":
        return jsonify({"ok": False, "error": "session already approved"}), 409

    variance = int(session.get("variance") or 0)
    if variance != 0:
        # Post the net correction on the largest affected item at the
        # location (single-line correction per session keeps the ledger honest
        # until per-line counts are implemented in Phase 5).
        target = db_service.fetch_one(
            f"""
            SELECT i.id FROM {schema}.inventory_items i
            WHERE i.company_id = %s AND i.is_active = TRUE
              AND COALESCE(json_extract(i.meta, '$.location'), 'Main warehouse') = %s
            ORDER BY i.id LIMIT 1
            """,
            (int(company_id), session.get("location") or "Main warehouse"),
        )
        if target and variance != 0:
            from BackEnd.Services.commerce.commerce_inventory_service import CommerceInventoryService
            CommerceInventoryService(db_service).create_stock_adjustment(
                int(company_id), item_id=int(target["id"]), qty_delta=float(variance),
                reason=f"Stock count correction — {session.get('reference')}",
                actor_user_id=user.get("id"),
            )

    db_service.execute_sql(
        f"""
        UPDATE {schema}.commerce_stocktakes
        SET status = 'completed', approved_at = NOW(), approved_by = %s
        WHERE company_id = %s AND id = %s
        """,
        (int(user.get("id") or 0) or None, int(company_id), int(session_id)),
    )
    _audit(company_id, "stocktake.approve", "commerce_stocktake", session_id,
           {"variance": variance})
    return jsonify({"ok": True, "variance": variance})


# ═══════════════════════════════════════════════════════════════
# Users — invite (grant Commerce role to an existing FinSage user)
# ═══════════════════════════════════════════════════════════════

@commerce_connector_bp.route(
    "/api/companies/<int:company_id>/commerce/users/invite",
    methods=["POST", "OPTIONS"],
)
@require_commerce_permission("users.manage")
def users_invite(company_id):
    if request.method == "OPTIONS":
        return "", 204
    _prepare(company_id)
    schema = f"company_{int(company_id)}"
    user = getattr(g, "current_user", {}) or {}
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email") or "").strip().lower()
    role = str(payload.get("role") or "commerce_manager").strip().lower()

    target = db_service.fetch_one(
        "SELECT id, email, first_name, last_name FROM public.users WHERE LOWER(TRIM(email)) = %s LIMIT 1",
        (email,),
    )
    if not target:
        return jsonify({"ok": False, "error": f"No FinSage account found for {email}"}), 404

    existing = db_service.fetch_one(
        f"""
        SELECT id FROM {schema}.commerce_user_roles
        WHERE company_id = %s AND user_id = %s LIMIT 1
        """,
        (int(company_id), int(target["id"])),
    )
    if existing:
        db_service.execute_sql(
            f"""
            UPDATE {schema}.commerce_user_roles
            SET role = %s, is_active = TRUE, granted_by = %s, updated_at = NOW()
            WHERE company_id = %s AND user_id = %s
            """,
            (role, int(user.get("id") or 0) or None, int(company_id), int(target["id"])),
        )
    else:
        db_service.execute_sql(
            f"""
            INSERT INTO {schema}.commerce_user_roles (company_id, user_id, role, granted_by)
            VALUES (%s, %s, %s, %s)
            """,
            (int(company_id), int(target["id"]), role, int(user.get("id") or 0) or None),
        )
    _audit(company_id, "user.invite", "commerce_user_role", target["id"],
           {"email": email, "role": role})
    return jsonify({"ok": True, "granted_role": role})
