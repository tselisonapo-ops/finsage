"""Offline test shim for BackEnd.Services.practitioner.audit_assurance.aar_common.

The audit_intelligence package imports a handful of helpers from aar_common
(schema resolution, JSON encoding, request-context accessors, role gates).
The real module lives in the deployed application tree, which is not part of
the regression-test sandbox; this shim reimplements the DOCUMENTED behaviour
with the same signatures so the pure layers (parsers, validators, snapshot
assembly) import cleanly outside the runtime stack.

Semantics mirrored from the real module's usage inside audit_intelligence:
  * _schema(db_service, company_id) -> "<schema prefix>" for the company
  * _to_json(value) -> JSON string or None
  * _payload() -> flask request JWT payload (request.jwt_payload)
  * _check_company(payload, cid) -> None when payload["company_id"] == cid,
    else a (payload, 403) error response — the tenancy guard
  * _can_view_audit / _can_manage_audit -> role membership checks
  * role constants: AUDIT_VIEW_ROLES / AUDIT_MANAGE_ROLES / FIRM_ADMIN_ROLES
"""
from __future__ import annotations

import hashlib
import json as _json

AUDIT_VIEW_ROLES = ("admin", "audit_partner", "audit_manager", "audit_staff",
                    "practitioner", "firm_admin")
AUDIT_MANAGE_ROLES = ("admin", "audit_partner", "audit_manager", "firm_admin")
FIRM_ADMIN_ROLES = ("admin", "firm_admin")


def _schema(db_service, company_id) -> str:
    """Company schema name; mirrors db_service.company_schema(company_id)."""
    try:
        return db_service.company_schema(int(company_id))
    except Exception:
        return f"company_{int(company_id)}"


def _to_json(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return _json.dumps(value, default=str)
    except Exception:
        return None


def _content_hash(payload) -> str:
    return hashlib.sha256(
        _json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _payload():
    """JWT payload attached to the flask request by the auth pass."""
    from flask import request
    return getattr(request, "jwt_payload", None) or {}


def _actor(payload) -> int | None:
    try:
        return int((payload or {}).get("sub") or (payload or {}).get("user_id") or 0) or None
    except (TypeError, ValueError):
        return None


def _role(payload) -> str:
    return str((payload or {}).get("role") or (payload or {}).get("roles") or "")


def _can(payload, roles) -> bool:
    role = _role(payload)
    if not role:
        roles_list = (payload or {}).get("roles") or []
        return any(r in roles for r in roles_list)
    return role in roles


def _check_company(payload, company_id: int):
    """Tenancy guard: None when the payload belongs to this company, else a
    403 JSON response (returned verbatim by every route's _guard)."""
    if int((payload or {}).get("company_id") or 0) != int(company_id):
        return _json_err("Not permitted to access this company.", 403)
    return None


def _can_view_audit(payload) -> bool:
    return _can(payload, AUDIT_VIEW_ROLES)


def _can_manage_audit(payload) -> bool:
    return _can(payload, AUDIT_MANAGE_ROLES)


def _require_engagement_access(payload, cid: int, engagement_id: int,
                               db_service=None, allowed_roles=None):
    """(member, error) pair; the shim grants the audit team / admins."""
    if not _can_view_audit(payload):
        return None, _json_err("Not permitted to view AI Audit data.", 403)
    return {"user_id": _actor(payload), "engagement_id": engagement_id}, None


def _json_ok(payload, status: int = 200):
    from flask import jsonify
    resp = jsonify(payload)
    resp.status_code = status
    return resp


def _json_err(message: str, status: int = 400):
    from flask import jsonify
    resp = jsonify({"error": message})
    resp.status_code = status
    return resp


def _options():
    from flask import make_response
    resp = make_response("", 204)
    return resp


def _body_json():
    from flask import request
    try:
        return request.get_json(silent=True) or {}
    except Exception:
        return {}


def _query_str(name: str, default=None):
    from flask import request
    return request.args.get(name, default)


def _query_int(name: str, default: int = 0) -> int:
    from flask import request
    try:
        return int(request.args.get(name, default) or 0)
    except (TypeError, ValueError):
        return default


def _audit_aar(cid, actor, action, entity, entity_id=None, entity_ref=None,
               before=None, after=None, message=None):
    """Audit-trail sink; tests capture calls via a module-level hook."""
    return {"action": action, "entity": entity, "entity_id": entity_id}
