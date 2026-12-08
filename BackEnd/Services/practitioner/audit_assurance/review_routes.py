"""FinSage AAR — AAR-scoped review workflow routes.

Blueprint ``aar_review_bp``. Integrates the AAR entities into a single review
surface (the existing Practitioner Suite uses a polymorphic review_queue; this
exposes an AAR-scoped view over the same idea):

  * GET /audit-review/queue aggregates AAR entities whose status indicates they
    are awaiting or in review: audit_procedures (in_progress/completed),
    audit_findings (open), audit_reports (draft/reviewed) and
    audit_adjustments (submitted).
  * POST /audit-review/<entity>/<sid>/action dispatches a review action
    (review/approve/return/complete) to the right aar_data.set_*_status based on
    the entity slug. audit_reports actions require partner-level authorisation.

Follows the same conventions as findings_routes.py.
"""
from __future__ import annotations

from flask import Blueprint, g, request

from BackEnd.Services.auth_middleware import require_auth
from BackEnd.Services.db_service import db_service
from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _body_json, _actor,
    _check_company, _require_engagement_access, _schema,
    _can_view_audit, _can_manage_audit, _can_authorise_report, _audit_aar,
)
from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data

bp = Blueprint("aar_review_bp", __name__)

ENTITY = "audit_review"

_REVIEW_ACTIONS = {"review", "approve", "return", "complete"}

# AAR entities exposed on the review queue. For each entity we record:
#   * statuses      — the review-relevant status set (used by the queue query and
#                    to validate an optional status filter)
#   * label_col     — the column projected as `label` for the queue item
#   * getter        — the aar_data getter used to fetch + re-read the row
#   * actions       — action -> target status mapping
#   * setter        — the aar_data set_*_status method (or "submit" flag for
#                    audit_adjustments, whose status is journal-driven)
#   * partner_only  — when True, actions require _can_authorise_report
_REVIEW_DISPATCH = {
    "audit_procedure": {
        "statuses": ("in_progress", "completed"),
        "label_col": "procedure_type",
        "getter": "get_audit_procedure",
        "setter": "set_audit_procedure_status",
        "actions": {"review": "in_progress", "approve": "completed",
                    "return": "open", "complete": "completed"},
        "partner_only": False,
    },
    "audit_finding": {
        "statuses": ("open",),
        "label_col": "finding_type",
        "getter": "get_audit_finding",
        "setter": "set_audit_finding_status",
        "actions": {"review": "in_progress", "approve": "cleared",
                    "return": "open", "complete": "cleared"},
        "partner_only": False,
    },
    "audit_report": {
        "statuses": ("draft", "reviewed"),
        "label_col": "report_type",
        "getter": "get_audit_report",
        "setter": "set_audit_report_status",
        "actions": {"review": "reviewed", "approve": "reviewed",
                    "return": "draft", "complete": "reviewed"},
        "partner_only": True,
    },
    "audit_adjustment": {
        # Adjustment status is journal-driven; the only review action is
        # 'review', which submits the adjustment (status='submitted'). Posting /
        # approval is handled by the link-journal endpoint once a journal exists.
        "statuses": ("submitted",),
        "label_col": "account_name",
        "getter": "get_audit_adjustment",
        "submit": True,
        "actions": {"review": "submitted"},
        "partner_only": False,
    },
}

# Map entity slug -> physical table name (singular slug -> plural table).
_REVIEW_TABLE = {
    "audit_procedure": "audit_procedures",
    "audit_finding": "audit_findings",
    "audit_report": "audit_reports",
    "audit_adjustment": "audit_adjustments",
}


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


@bp.route("/api/companies/<int:cid>/audit-review/queue", methods=["GET", "OPTIONS"])
@require_auth
def review_queue(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view the audit review queue.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    if not engagement_id:
        return _json_err("engagement_id is required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    status_filter = (request.args.get("status") or "").strip().lower()
    sch = _schema(db_service, cid)

    items = []
    for entity_type, cfg in _REVIEW_DISPATCH.items():
        statuses = list(cfg["statuses"])
        # If a status filter is supplied, only entities whose review set
        # includes that status can contribute rows.
        if status_filter and status_filter not in statuses:
            continue
        table = _REVIEW_TABLE[entity_type]
        label_col = cfg["label_col"]
        placeholders = ",".join(["%s"] * len(statuses))
        sql = (
            f"SELECT id, engagement_id, status, {label_col} AS label "
            f"FROM {sch}.{table} "
            f"WHERE engagement_id=%s AND company_id=%s "
            f"AND COALESCE(is_active, TRUE)=TRUE "
            f"AND status IN ({placeholders}) "
            f"ORDER BY id ASC"
        )
        params = (engagement_id, cid, *statuses)
        try:
            rows = db_service.fetch_all(sql, params) or []
        except Exception:
            rows = []
        for r in rows:
            items.append({
                "entity_type": entity_type,
                "id": r["id"],
                "engagement_id": r["engagement_id"],
                "status": r["status"],
                "label": r.get("label"),
            })
    return _json_ok({"items": items, "count": len(items)})


@bp.route(
    "/api/companies/<int:cid>/audit-review/<entity>/<int:sid>/action",
    methods=["POST", "OPTIONS"],
)
@require_auth
def review_action(cid, entity, sid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    cfg = _REVIEW_DISPATCH.get(entity)
    if not cfg:
        return _json_err(
            f"Unknown review entity. Allowed: {sorted(_REVIEW_DISPATCH)}.", 400
        )
    # Role gate: audit_reports require partner-level authorisation; everything
    # else requires audit-management rights.
    if cfg.get("partner_only"):
        if not _can_authorise_report(payload):
            return _json_err(
                "Partner-level authorisation required to act on this entity.", 403
            )
    else:
        if not _can_manage_audit(payload):
            return _json_err("Not permitted to perform review actions.", 403)
    body = _body_json()
    action = str(body.get("action") or "").strip().lower()
    if action not in _REVIEW_ACTIONS:
        return _json_err(f"Invalid action. Allowed: {sorted(_REVIEW_ACTIONS)}.", 400)
    target_status = cfg["actions"].get(action)
    if not target_status:
        return _json_err(
            f"Action '{action}' is not supported for entity '{entity}'.", 400
        )
    getter = getattr(aar_data, cfg["getter"])
    existing = getter(cid, sid)
    if not existing:
        return _json_err(f"{entity} not found.", 404)
    engagement_id = existing.get("engagement_id")
    if not engagement_id:
        return _json_err("Entity is not engagement-scoped.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    # audit_adjustment submit is only valid on a 'proposed' row; check before
    # opening the transaction so a rejection does not commit an empty txn.
    if cfg.get("submit") and existing.get("status") != "proposed":
        return _json_err(
            "Only a 'proposed' adjustment can be submitted for review.", 409,
            current_status=existing.get("status"),
        )
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        if cfg.get("submit"):
            aar_data.submit_audit_adjustment(cid, sid, actor, cur=cur)
        else:
            setter = getattr(aar_data, cfg["setter"])
            setter(cid, sid, target_status, actor, cur=cur)
        after = getter(cid, sid, cur=cur)
        _audit_aar(cid, actor, "review_action", ENTITY, sid,
                   entity_ref=f"engagement={engagement_id};{entity};action={action}",
                   before=existing, after=after,
                   message=f"Review action '{action}' on {entity} (-> {target_status})",
                   cur=cur)
    return _json_ok({
        "entity_type": entity,
        "id": sid,
        "action": action,
        "status": (after or {}).get("status"),
        "entity": after,
    })
