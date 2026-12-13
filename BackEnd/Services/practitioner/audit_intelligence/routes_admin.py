"""FinSage AI Audit Intelligence — permissions routes (Phase 2).

Team segregation management: audit access grants (with independence
declarations captured in the audit trail) and the accounting-vs-audit team
segregation view. All enforcement remains in permissions.py / the data layer.
"""
from __future__ import annotations

from flask import Blueprint, current_app, request

from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _body_json, _query_int,
    _payload, _actor, _check_company, _can_manage_audit, _can_view_audit,
    _audit_aar,
)
from BackEnd.Services.practitioner.audit_intelligence.permissions import (
    _resolve_engagement, grant_audit_access, list_audit_access,
    list_accounting_team, AUDIT_ENGAGEMENT_ROLES,
)

bp = Blueprint("aar_intelligence_admin_bp", __name__)


@bp.route("/api/companies/<int:cid>/ai-audit/permissions", methods=["GET", "OPTIONS"])
def ai_permissions(cid: int):
    """Segregation summary: audit engagement team vs the client's accounting team."""
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        if not engagement_id:
            return _json_err("engagement_id is required.", 400)
        payload = _payload()
        denied = _check_company(payload, cid)
        if denied:
            return denied
        if not _can_view_audit(payload):
            return _json_err("Not permitted.", 403)
        member, err, eng = _resolve_engagement(payload, cid, engagement_id)
        if err:
            return err
        return _json_ok({
            "permissions": {
                "audit_team": list_audit_access(cid, engagement_id),
                "accounting_team": list_accounting_team(cid, eng.get("target_company_id")),
                "target_company_id": eng.get("target_company_id"),
                "note": "The audit team's access is engagement-scoped and read-only; "
                        "enforced by backend services.",
            }
        })
    except Exception as e:
        current_app.logger.exception("ai_permissions failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/permissions/grant", methods=["POST", "OPTIONS"])
def ai_grant_access(cid: int):
    """Staff a practitioner onto the audit engagement with a read-only role.
    Records the independence declaration in the audit trail (plan §2.4)."""
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or 0)
        payload = _payload()
        denied = _check_company(payload, cid)
        if denied:
            return denied
        if not _can_manage_audit(payload):
            return _json_err("Only audit managers/partners or firm admins can grant audit access.", 403)
        member, err, eng = _resolve_engagement(payload, cid, engagement_id)
        if err:
            return err
        user_id = body.get("user_id")
        role = str(body.get("role_on_engagement") or "").strip().lower()
        if not user_id:
            return _json_err("user_id is required.", 400)
        if role not in AUDIT_ENGAGEMENT_ROLES:
            return _json_err(f"role_on_engagement must be one of: {', '.join(sorted(AUDIT_ENGAGEMENT_ROLES))}", 400)
        declaration = str(body.get("independence_declaration") or "").strip()
        if not declaration:
            return _json_err("independence_declaration is required (plan §2.4): confirm the "
                             "team member has no independence threats, or describe the "
                             "safeguards applied.", 400)
        actor = _actor(payload)
        member_id = grant_audit_access(
            cid, engagement_id, int(user_id), role, actor,
            notes=f"independence declaration: {declaration}"[:2000],
        )
        _audit_aar(cid, actor, "grant_audit_access", "engagement_team", member_id,
                   entity_ref=f"engagement={engagement_id},user={user_id},role={role}",
                   after={"independence_declaration": declaration[:500]},
                   message="Audit engagement access granted with independence declaration")
        return _json_ok({"team": list_audit_access(cid, engagement_id),
                         "member_id": member_id}, 201)
    except Exception as e:
        current_app.logger.exception("ai_grant_access failed")
        return _json_err(str(e), 500)
