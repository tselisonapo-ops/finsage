"""FinSage AAR — audit engagement extension routes.

Blueprint ``aar_engagement_ext_bp``. Extends the existing Practitioner Suite
engagements surface with the audit workflow stage and the AAR roll-up summary,
following the same conventions as findings_routes.py:

  * Blueprint with no url_prefix; full path in the @bp.route decorator
  * company-scoped under /api/companies/<int:cid>/audit-engagements
  * @require_auth on every handler; OPTIONS short-circuited to 204
  * _check_company (wraps _deny_if_wrong_company) enforces tenancy
  * role gate via _can_view_audit (reads) / _can_manage_audit (mutations)
  * engagement-scoped access via _require_engagement_access
  * mutations run inside db_service.transaction() and write the audit_trail
    through _audit_aar(... cur=cur ...) so the log joins the transaction
  * _json_ok / _json_err response envelope
"""
from __future__ import annotations

from flask import Blueprint, g, request

from BackEnd.Services.auth_middleware import require_auth
from BackEnd.Services.db_service import db_service
from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _body_json, _actor,
    _check_company, _require_engagement_access,
    _can_view_audit, _can_manage_audit, _audit_aar,
)
from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data

bp = Blueprint("aar_engagement_ext_bp", __name__)

ENTITY = "audit_engagement"
# Engagement types that belong to the AAR module (everything the existing
# practitioner engagements table can carry that we treat as an audit/assurance
# engagement for workflow-stage purposes).
_AUDIT_ENGAGEMENT_TYPES = (
    "audit", "compilation", "review", "aup", "internal_audit",
)


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


@bp.route("/api/companies/<int:cid>/audit-engagements", methods=["GET", "OPTIONS"])
@require_auth
def list_audit_engagements(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view audit engagements.", 403)
    sch = aar_data._sch(cid)
    placeholders = ",".join(["%s"] * len(_AUDIT_ENGAGEMENT_TYPES))
    sql = (
        f"SELECT * FROM {sch}.engagements "
        f"WHERE company_id=%s AND COALESCE(is_active, TRUE)=TRUE "
        f"AND engagement_type IN ({placeholders}) "
        f"ORDER BY id DESC"
    )
    try:
        rows = db_service.fetch_all(sql, (cid, *_AUDIT_ENGAGEMENT_TYPES)) or []
    except Exception as exc:
        return _json_err("Failed to list audit engagements.", 500, detail=str(exc))
    return _json_ok({"items": rows, "count": len(rows)})


@bp.route("/api/companies/<int:cid>/audit-engagements/<int:eid>", methods=["GET", "OPTIONS"])
@require_auth
def get_audit_engagement(cid, eid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view audit engagements.", 403)
    engagement = aar_data.get_engagement_for_audit(cid, eid)
    if not engagement:
        return _json_err("Audit engagement not found.", 404)
    member, err = _require_engagement_access(payload, cid, eid, db_service)
    if err:
        return err
    summary = aar_data.get_audit_engagement_summary(cid, eid)
    return _json_ok({"engagement": engagement, "summary": summary})


@bp.route(
    "/api/companies/<int:cid>/audit-engagements/<int:eid>/stage",
    methods=["POST", "OPTIONS"],
)
@require_auth
def set_audit_engagement_stage(cid, eid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted to set the engagement workflow stage.", 403)
    engagement = aar_data.get_engagement_for_audit(cid, eid)
    if not engagement:
        return _json_err("Audit engagement not found.", 404)
    member, err = _require_engagement_access(payload, cid, eid, db_service)
    if err:
        return err
    body = _body_json()
    stage = str(body.get("stage") or "").strip().lower()
    if stage not in aar_data.AUDIT_STAGES:
        return _json_err(
            f"Invalid stage. Allowed: {list(aar_data.AUDIT_STAGES)}.", 400
        )
    actor = _actor(payload)
    before = engagement
    with db_service.transaction() as (conn, cur):
        aar_data.set_engagement_workflow_stage(cid, eid, stage, actor, cur=cur)
        after = aar_data.get_engagement_for_audit(cid, eid, cur=cur)
        _audit_aar(cid, actor, "set_engagement_stage", ENTITY, eid,
                   entity_ref=f"engagement={eid}", before=before, after=after,
                   message=f"Engagement workflow stage -> {stage}", cur=cur)
    return _json_ok({"engagement": after})
