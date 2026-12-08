"""FinSage AAR — management letter routes.

Blueprint ``aar_management_letter_bp``. Management letters communicate internal
control and business recommendations to those charged with governance. Status
lifecycle is ``draft -> reviewed -> issued``. Follows the same conventions as
findings_routes.py.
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

bp = Blueprint("aar_management_letter_bp", __name__)

ENTITY = "management_letter"
_LETTER_STATUSES = {"draft", "reviewed", "issued"}


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


@bp.route("/api/companies/<int:cid>/management-letters", methods=["GET", "OPTIONS"])
@require_auth
def list_management_letters(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view management letters.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    if not engagement_id:
        return _json_err("engagement_id is required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    rows = aar_data.list_management_letters(cid, engagement_id)
    return _json_ok({"items": rows, "count": len(rows)})


@bp.route("/api/companies/<int:cid>/management-letters", methods=["POST", "OPTIONS"])
@require_auth
def create_management_letter(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted to create management letters.", 403)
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
        new_id = aar_data.create_management_letter(cid, engagement_id, fields, actor, cur=cur)
        after = aar_data.get_management_letter(cid, new_id, cur=cur)
        _audit_aar(cid, actor, "create_management_letter", ENTITY, new_id,
                   entity_ref=f"engagement={engagement_id}", before=None, after=after,
                   message="Management letter created", cur=cur)
    return _json_ok({"id": new_id, "letter": after}, 201)


@bp.route("/api/companies/<int:cid>/management-letters/<int:lid>", methods=["GET", "OPTIONS"])
@require_auth
def get_management_letter(cid, lid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    row = aar_data.get_management_letter(cid, lid)
    if not row:
        return _json_err("Management letter not found.", 404)
    member, err = _require_engagement_access(payload, cid, row["engagement_id"], db_service)
    if err:
        return err
    return _json_ok(row)


@bp.route("/api/companies/<int:cid>/management-letters/<int:lid>", methods=["PATCH", "OPTIONS"])
@require_auth
def update_management_letter(cid, lid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted.", 403)
    existing = aar_data.get_management_letter(cid, lid)
    if not existing:
        return _json_err("Management letter not found.", 404)
    member, err = _require_engagement_access(payload, cid, existing["engagement_id"], db_service)
    if err:
        return err
    body = _body_json()
    fields = {k: v for k, v in body.items() if k not in ("id", "engagement_id", "company_id")}
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        aar_data.update_management_letter(cid, lid, fields, actor, cur=cur)
        after = aar_data.get_management_letter(cid, lid, cur=cur)
        _audit_aar(cid, actor, "update_management_letter", ENTITY, lid,
                   entity_ref=f"engagement={existing['engagement_id']}",
                   before=existing, after=after, message="Management letter updated", cur=cur)
    return _json_ok({"letter": after})


@bp.route(
    "/api/companies/<int:cid>/management-letters/<int:lid>/status",
    methods=["POST", "OPTIONS"],
)
@require_auth
def set_management_letter_status(cid, lid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted.", 403)
    existing = aar_data.get_management_letter(cid, lid)
    if not existing:
        return _json_err("Management letter not found.", 404)
    member, err = _require_engagement_access(payload, cid, existing["engagement_id"], db_service)
    if err:
        return err
    body = _body_json()
    status = str(body.get("status") or "").strip().lower()
    if status not in _LETTER_STATUSES:
        return _json_err(f"Invalid status. Allowed: {sorted(_LETTER_STATUSES)}.", 400)
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        aar_data.set_management_letter_status(cid, lid, status, actor, cur=cur)
        after = aar_data.get_management_letter(cid, lid, cur=cur)
        _audit_aar(cid, actor, "set_management_letter_status", ENTITY, lid,
                   entity_ref=f"engagement={existing['engagement_id']}",
                   before=existing, after=after,
                   message=f"Management letter status -> {status}", cur=cur)
    return _json_ok({"letter": after})
