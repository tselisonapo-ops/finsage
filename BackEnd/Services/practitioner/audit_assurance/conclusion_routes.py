"""FinSage AAR — audit conclusion routes.

Blueprint ``aar_conclusion_bp``. The audit conclusion (going concern, subsequent
events, misstatement summary, uncorrected misstatements, evidence sufficiency,
opinion_type and opinion_basis) is a partner-level act, so the POST/PATCH
endpoints are gated on ``_can_authorise_report``. There is one conclusion per
engagement, persisted via ``aar_data.upsert_audit_conclusion``. There is no
separate ``set_status`` for conclusions; ``opinion_type`` is set through the
fields. Follows the same conventions as findings_routes.py.
"""
from __future__ import annotations

from flask import Blueprint, g, request

from BackEnd.Services.auth_middleware import require_auth
from BackEnd.Services.db_service import db_service
from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _body_json, _actor,
    _check_company, _require_engagement_access,
    _can_view_audit, _can_authorise_report, _audit_aar,
)
from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data

bp = Blueprint("aar_conclusion_bp", __name__)

ENTITY = "audit_conclusion"


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


@bp.route("/api/companies/<int:cid>/audit-conclusions", methods=["GET", "OPTIONS"])
@require_auth
def list_conclusions(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view audit conclusions.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    if not engagement_id:
        return _json_err("engagement_id is required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    rows = aar_data.list_audit_conclusions(cid, engagement_id)
    return _json_ok({"items": rows, "count": len(rows)})


@bp.route("/api/companies/<int:cid>/audit-conclusions", methods=["POST", "OPTIONS"])
@require_auth
def upsert_conclusion(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    # Opinion / conclusion is a partner-level authorisation act.
    if not _can_authorise_report(payload):
        return _json_err(
            "Not permitted to set the audit conclusion. Partner-level authorisation required.", 403
        )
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
        before_list = aar_data.list_audit_conclusions(cid, engagement_id, cur=cur)
        before = before_list[0] if before_list else None
        new_id = aar_data.upsert_audit_conclusion(cid, engagement_id, fields, actor, cur=cur)
        after = aar_data.get_audit_conclusion(cid, new_id, cur=cur)
        _audit_aar(cid, actor, "upsert_conclusion", ENTITY, new_id,
                   entity_ref=f"engagement={engagement_id}",
                   before=before, after=after,
                   message="Audit conclusion upserted", cur=cur)
    return _json_ok({"id": new_id, "conclusion": after})


@bp.route("/api/companies/<int:cid>/audit-conclusions/<int:ccid>", methods=["GET", "OPTIONS"])
@require_auth
def get_conclusion(cid, ccid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    row = aar_data.get_audit_conclusion(cid, ccid)
    if not row:
        return _json_err("Audit conclusion not found.", 404)
    member, err = _require_engagement_access(payload, cid, row["engagement_id"], db_service)
    if err:
        return err
    return _json_ok(row)


@bp.route("/api/companies/<int:cid>/audit-conclusions/<int:ccid>", methods=["PATCH", "OPTIONS"])
@require_auth
def update_conclusion(cid, ccid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    # PATCH goes through the same partner-level authorisation gate as POST.
    if not _can_authorise_report(payload):
        return _json_err(
            "Not permitted to update the audit conclusion. Partner-level authorisation required.", 403
        )
    existing = aar_data.get_audit_conclusion(cid, ccid)
    if not existing:
        return _json_err("Audit conclusion not found.", 404)
    engagement_id = existing["engagement_id"]
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    body = _body_json()
    fields = {k: v for k, v in body.items() if k not in ("id", "engagement_id", "company_id")}
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        # PATCH routes through upsert using the existing engagement_id so the
        # one-conclusion-per-engagement invariant is preserved.
        new_id = aar_data.upsert_audit_conclusion(cid, engagement_id, fields, actor, cur=cur)
        after = aar_data.get_audit_conclusion(cid, new_id, cur=cur)
        _audit_aar(cid, actor, "upsert_conclusion", ENTITY, new_id,
                   entity_ref=f"engagement={engagement_id}",
                   before=existing, after=after,
                   message="Audit conclusion updated", cur=cur)
    return _json_ok({"conclusion": after})
