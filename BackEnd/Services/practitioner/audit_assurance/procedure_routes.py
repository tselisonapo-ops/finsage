"""FinSage AAR — audit procedures routes.

Blueprint ``aar_procedures_bp``. Follows the existing Practitioner Suite
conventions exactly:

  * Blueprint with no url_prefix; full path in the @bp.route decorator
  * company-scoped under /api/companies/<int:cid>/audit-procedures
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

bp = Blueprint("aar_procedures_bp", __name__)

ENTITY = "audit_procedure"
# Allowed status transitions for an audit procedure.
_PROCEDURE_STATUSES = {"planned", "in_progress", "completed", "waived"}


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


@bp.route("/api/companies/<int:cid>/audit-procedures", methods=["GET", "OPTIONS"])
@require_auth
def list_audit_procedures(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view audit procedures.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    if not engagement_id:
        return _json_err("engagement_id is required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    rows = aar_data.list_audit_procedures(cid, engagement_id)
    return _json_ok({"items": rows, "count": len(rows)})


@bp.route("/api/companies/<int:cid>/audit-procedures", methods=["POST", "OPTIONS"])
@require_auth
def create_audit_procedure(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted to create audit procedures.", 403)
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
        new_id = aar_data.create_audit_procedure(cid, engagement_id, fields, actor, cur=cur)
        after = aar_data.get_audit_procedure(cid, new_id, cur=cur)
        _audit_aar(cid, actor, "create_procedure", ENTITY, new_id,
                   entity_ref=f"engagement={engagement_id}", before=None, after=after,
                   message="Audit procedure created", cur=cur)
    return _json_ok({"id": new_id, "procedure": after}, 201)


@bp.route("/api/companies/<int:cid>/audit-procedures/<int:pid>", methods=["GET", "OPTIONS"])
@require_auth
def get_audit_procedure(cid, pid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    row = aar_data.get_audit_procedure(cid, pid)
    if not row:
        return _json_err("Audit procedure not found.", 404)
    member, err = _require_engagement_access(payload, cid, row["engagement_id"], db_service)
    if err:
        return err
    return _json_ok(row)


@bp.route("/api/companies/<int:cid>/audit-procedures/<int:pid>", methods=["PATCH", "OPTIONS"])
@require_auth
def update_audit_procedure(cid, pid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted.", 403)
    existing = aar_data.get_audit_procedure(cid, pid)
    if not existing:
        return _json_err("Audit procedure not found.", 404)
    member, err = _require_engagement_access(payload, cid, existing["engagement_id"], db_service)
    if err:
        return err
    body = _body_json()
    fields = {k: v for k, v in body.items() if k not in ("id", "engagement_id", "company_id")}
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        aar_data.update_audit_procedure(cid, pid, fields, actor, cur=cur)
        after = aar_data.get_audit_procedure(cid, pid, cur=cur)
        _audit_aar(cid, actor, "update_procedure", ENTITY, pid,
                   entity_ref=f"engagement={existing['engagement_id']}",
                   before=existing, after=after, message="Audit procedure updated", cur=cur)
    return _json_ok({"procedure": after})


@bp.route("/api/companies/<int:cid>/audit-procedures/<int:pid>/status", methods=["POST", "OPTIONS"])
@require_auth
def set_audit_procedure_status(cid, pid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted.", 403)
    existing = aar_data.get_audit_procedure(cid, pid)
    if not existing:
        return _json_err("Audit procedure not found.", 404)
    member, err = _require_engagement_access(payload, cid, existing["engagement_id"], db_service)
    if err:
        return err
    body = _body_json()
    status = str(body.get("status") or "").strip().lower()
    if status not in _PROCEDURE_STATUSES:
        return _json_err(f"Invalid status. Allowed: {sorted(_PROCEDURE_STATUSES)}.", 400)
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        aar_data.set_audit_procedure_status(cid, pid, status, actor, cur=cur)
        after = aar_data.get_audit_procedure(cid, pid, cur=cur)
        _audit_aar(cid, actor, "set_procedure_status", ENTITY, pid,
                   entity_ref=f"engagement={existing['engagement_id']}",
                   before=existing, after=after,
                   message=f"Procedure status -> {status}", cur=cur)
    return _json_ok({"procedure": after})
