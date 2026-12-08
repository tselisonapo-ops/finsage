"""FinSage AAR — audit adjustment routes.

Blueprint ``aar_adjustments_bp``. Captures proposed audit adjustments and links
them to the general ledger through the EXISTING journal workflow:

    proposed -> submit (status='submitted') -> link-journal (draft)
                                          -> posted (once the journal is posted)

The submit handler does NOT post a journal; it returns the next_step pointer so
the caller creates a journal draft via the existing /api/companies/<cid>/journals
endpoint and then links it. Follows the same conventions as findings_routes.py.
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

bp = Blueprint("aar_adjustments_bp", __name__)

ENTITY = "audit_adjustment"

_NEXT_STEP_AFTER_SUBMIT = (
    "Create a journal draft via the existing "
    "/api/companies/<cid>/journals endpoint, then POST "
    "/audit-adjustments/<id>/link-journal with journal_draft_id."
)


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


@bp.route("/api/companies/<int:cid>/audit-adjustments", methods=["GET", "OPTIONS"])
@require_auth
def list_adjustments(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view audit adjustments.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    if not engagement_id:
        return _json_err("engagement_id is required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    rows = aar_data.list_audit_adjustments(cid, engagement_id)
    return _json_ok({"items": rows, "count": len(rows)})


@bp.route("/api/companies/<int:cid>/audit-adjustments", methods=["POST", "OPTIONS"])
@require_auth
def create_adjustment(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted to create audit adjustments.", 403)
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
        new_id = aar_data.create_audit_adjustment(cid, engagement_id, fields, actor, cur=cur)
        after = aar_data.get_audit_adjustment(cid, new_id, cur=cur)
        _audit_aar(cid, actor, "create_adjustment", ENTITY, new_id,
                   entity_ref=f"engagement={engagement_id}", before=None, after=after,
                   message="Audit adjustment created", cur=cur)
    return _json_ok({"id": new_id, "adjustment": after}, 201)


@bp.route("/api/companies/<int:cid>/audit-adjustments/<int:aid>", methods=["GET", "OPTIONS"])
@require_auth
def get_adjustment(cid, aid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    row = aar_data.get_audit_adjustment(cid, aid)
    if not row:
        return _json_err("Audit adjustment not found.", 404)
    member, err = _require_engagement_access(payload, cid, row["engagement_id"], db_service)
    if err:
        return err
    return _json_ok(row)


@bp.route("/api/companies/<int:cid>/audit-adjustments/<int:aid>", methods=["PATCH", "OPTIONS"])
@require_auth
def update_adjustment(cid, aid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted.", 403)
    existing = aar_data.get_audit_adjustment(cid, aid)
    if not existing:
        return _json_err("Audit adjustment not found.", 404)
    member, err = _require_engagement_access(payload, cid, existing["engagement_id"], db_service)
    if err:
        return err
    body = _body_json()
    fields = {k: v for k, v in body.items() if k not in ("id", "engagement_id", "company_id")}
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        aar_data.update_audit_adjustment(cid, aid, fields, actor, cur=cur)
        after = aar_data.get_audit_adjustment(cid, aid, cur=cur)
        _audit_aar(cid, actor, "update_adjustment", ENTITY, aid,
                   entity_ref=f"engagement={existing['engagement_id']}",
                   before=existing, after=after, message="Audit adjustment updated", cur=cur)
    return _json_ok({"adjustment": after})


@bp.route(
    "/api/companies/<int:cid>/audit-adjustments/<int:aid>/submit",
    methods=["POST", "OPTIONS"],
)
@require_auth
def submit_adjustment(cid, aid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted to submit audit adjustments.", 403)
    existing = aar_data.get_audit_adjustment(cid, aid)
    if not existing:
        return _json_err("Audit adjustment not found.", 404)
    if existing.get("status") != "proposed":
        return _json_err(
            "Only a 'proposed' adjustment can be submitted.", 409,
            current_status=existing.get("status"),
        )
    member, err = _require_engagement_access(payload, cid, existing["engagement_id"], db_service)
    if err:
        return err
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        # NOTE: submit does NOT post a journal. The journal draft is created via
        # the existing /api/companies/<cid>/journals endpoint, then linked with
        # POST /audit-adjustments/<id>/link-journal.
        aar_data.submit_audit_adjustment(cid, aid, actor, cur=cur)
        after = aar_data.get_audit_adjustment(cid, aid, cur=cur)
        _audit_aar(cid, actor, "submit_adjustment", ENTITY, aid,
                   entity_ref=f"engagement={existing['engagement_id']}",
                   before=existing, after=after,
                   message="Audit adjustment submitted for journal approval", cur=cur)
    return _json_ok({
        "id": aid,
        "status": "submitted",
        "next_step": _NEXT_STEP_AFTER_SUBMIT,
    })


@bp.route(
    "/api/companies/<int:cid>/audit-adjustments/<int:aid>/link-journal",
    methods=["POST", "OPTIONS"],
)
@require_auth
def link_adjustment_journal(cid, aid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted to link a journal to an audit adjustment.", 403)
    existing = aar_data.get_audit_adjustment(cid, aid)
    if not existing:
        return _json_err("Audit adjustment not found.", 404)
    member, err = _require_engagement_access(payload, cid, existing["engagement_id"], db_service)
    if err:
        return err
    body = _body_json()
    journal_draft_id = body.get("journal_draft_id")
    if not journal_draft_id:
        return _json_err("journal_draft_id is required.", 400)
    posted_journal_id = body.get("posted_journal_id")
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        aar_data.link_audit_adjustment_journal(
            cid, aid, journal_draft_id, posted_journal_id, actor, cur=cur
        )
        after = aar_data.get_audit_adjustment(cid, aid, cur=cur)
        _audit_aar(cid, actor, "link_adjustment_journal", ENTITY, aid,
                   entity_ref=f"engagement={existing['engagement_id']}",
                   before=existing, after=after,
                   message=f"Adjustment linked to journal draft={journal_draft_id}", cur=cur)
    return _json_ok({"adjustment": after})
