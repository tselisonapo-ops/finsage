"""FinSage AAR — audit risk register routes.

Blueprint ``aar_risk_bp``. Follows the existing Practitioner Suite
conventions exactly:

  * Blueprint with no url_prefix; full path in the @bp.route decorator
  * company-scoped under /api/companies/<int:cid>/audit-risk-register
  * @require_auth on every handler; OPTIONS short-circuited to 204
  * _check_company (wraps _deny_if_wrong_company) enforces tenancy
  * role gate via _can_view_audit / _can_manage_audit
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

bp = Blueprint("aar_risk_bp", __name__)

ENTITY = "audit_risk"
# Allowed status transitions for a risk register entry.
_RISK_STATUSES = {"open", "in_progress", "resolved", "closed"}


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


@bp.route("/api/companies/<int:cid>/audit-risk-register", methods=["GET", "OPTIONS"])
@require_auth
def list_audit_risks(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view the audit risk register.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    if not engagement_id:
        return _json_err("engagement_id is required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    rows = aar_data.list_audit_risks(cid, engagement_id)
    return _json_ok({"items": rows, "count": len(rows)})


@bp.route("/api/companies/<int:cid>/audit-risk-register", methods=["POST", "OPTIONS"])
@require_auth
def create_audit_risk(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted to create audit risks.", 403)
    body = _body_json()
    engagement_id = body.get("engagement_id")
    if not engagement_id:
        return _json_err("engagement_id is required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    actor = _actor(payload)
    fields = {k: v for k, v in body.items() if k != "engagement_id"}
    with db_service.transaction() as (conn, cur):
        new_id = aar_data.create_audit_risk(cid, engagement_id, fields, actor, cur=cur)
        after = aar_data.get_audit_risk(cid, new_id, cur=cur)
        _audit_aar(cid, actor, "create_risk", ENTITY, new_id,
                   entity_ref=f"engagement={engagement_id}", before=None, after=after,
                   message="Audit risk created", cur=cur)
    return _json_ok({"id": new_id, "risk": after}, 201)


@bp.route("/api/companies/<int:cid>/audit-risk-register/<int:rid>", methods=["GET", "OPTIONS"])
@require_auth
def get_audit_risk(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    row = aar_data.get_audit_risk(cid, rid)
    if not row:
        return _json_err("Audit risk not found.", 404)
    member, err = _require_engagement_access(payload, cid, row["engagement_id"], db_service)
    if err:
        return err
    return _json_ok(row)


@bp.route("/api/companies/<int:cid>/audit-risk-register/<int:rid>", methods=["PATCH", "OPTIONS"])
@require_auth
def update_audit_risk(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted.", 403)
    existing = aar_data.get_audit_risk(cid, rid)
    if not existing:
        return _json_err("Audit risk not found.", 404)
    member, err = _require_engagement_access(payload, cid, existing["engagement_id"], db_service)
    if err:
        return err
    body = _body_json()
    fields = {k: v for k, v in body.items() if k not in ("id", "engagement_id", "company_id")}
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        aar_data.update_audit_risk(cid, rid, fields, actor, cur=cur)
        after = aar_data.get_audit_risk(cid, rid, cur=cur)
        _audit_aar(cid, actor, "update_risk", ENTITY, rid,
                   entity_ref=f"engagement={existing['engagement_id']}",
                   before=existing, after=after, message="Audit risk updated", cur=cur)
    return _json_ok({"risk": after})


@bp.route("/api/companies/<int:cid>/audit-risk-register/<int:rid>/status", methods=["POST", "OPTIONS"])
@require_auth
def set_audit_risk_status(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted.", 403)
    existing = aar_data.get_audit_risk(cid, rid)
    if not existing:
        return _json_err("Audit risk not found.", 404)
    member, err = _require_engagement_access(payload, cid, existing["engagement_id"], db_service)
    if err:
        return err
    body = _body_json()
    status = str(body.get("status") or "").strip().lower()
    if status not in _RISK_STATUSES:
        return _json_err(f"Invalid status. Allowed: {sorted(_RISK_STATUSES)}.", 400)
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        aar_data.set_audit_risk_status(cid, rid, status, actor, cur=cur)
        after = aar_data.get_audit_risk(cid, rid, cur=cur)
        _audit_aar(cid, actor, "set_risk_status", ENTITY, rid,
                   entity_ref=f"engagement={existing['engagement_id']}",
                   before=existing, after=after,
                   message=f"Risk status -> {status}", cur=cur)
    return _json_ok({"risk": after})
