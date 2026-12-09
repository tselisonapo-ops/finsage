"""FinSage AAR — shared helpers used by every AAR route blueprint.

This module is the single source of truth for the conventions every AAR route
follows, so the route files themselves stay thin and consistent. It mirrors the
patterns already established in the existing Practitioner Suite:

  * ``_json_ok`` / ``_json_err``  — same envelope as practitioner_engagements.py
  * ``_corsify`` / ``_options``   — CORS preflight short-circuit
  * ``_can_*`` role gates         — read the normalized role from the JWT payload,
                                    the same approach the existing _can_* helpers use
  * ``_require_engagement_access`` — engagement-scoped access via engagement_team,
                                    the bridge the existing suite uses to staff a
                                    practitioner onto a client workspace
  * ``_audit_aar``                — writes the immutable audit_trail with module='audit'

All helpers are defensive: a missing role denies, a failed audit log never
breaks the business operation, and a missing engagement_team row still lets a
firm admin/owner through.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable, Optional, Tuple

from flask import g, jsonify, make_response, request

# db_service is the existing singleton (BackEnd.Services.db_service.db_service).
# Imported lazily so this module can be imported in test harnesses that stub it.
try:
    from BackEnd.Services.db_service import db_service as _db_service
except Exception:  # pragma: no cover — allows standalone import for tooling
    _db_service = None


# ─────────────────────────────────────────────────────────────────────────────
# Response helpers — match the existing {ok: true/false} envelope
# ─────────────────────────────────────────────────────────────────────────────
def _corsify(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = (
        "Content-Type, Authorization, X-FS-Engagement-Id"
    )
    resp.headers["Access-Control-Allow-Methods"] = (
        "GET, POST, PATCH, PUT, DELETE, OPTIONS"
    )
    return resp


def _json_ok(data: Any = None, status: int = 200):
    body: dict = {"ok": True}
    if isinstance(data, dict):
        body.update(data)
    elif data is not None:
        body["data"] = data
    resp = jsonify(body)
    resp.status_code = status
    return _corsify(resp)


def _json_err(message: str, status: int = 400, **extra):
    body: dict = {"ok": False, "error": message}
    body.update(extra)
    resp = jsonify(body)
    resp.status_code = status
    return _corsify(resp)


def _options():
    """Short-circuit a CORS preflight with 204 No Content."""
    return _corsify(make_response("", 204))


# ─────────────────────────────────────────────────────────────────────────────
# Role model — reuses the platform roles already defined in db_service.
# audit_senior / audit_assistant are NOT assumed to exist; the recommendation
# in the architecture document is to reuse senior_associate / audit_staff.
# ─────────────────────────────────────────────────────────────────────────────
AUDIT_VIEW_ROLES = {
    "audit_staff", "senior_associate", "audit_manager", "audit_partner",
    "engagement_partner", "quality_control_reviewer", "reviewer", "admin", "owner",
}
AUDIT_MANAGE_ROLES = {
    "audit_manager", "audit_partner", "engagement_partner", "admin", "owner",
}
# Partner-level: authorise and issue are the same gate in practice, kept
# separate so a future "issue only" role can be added without touching callers.
AUDIT_AUTHORISE_ROLES = {"audit_partner", "engagement_partner", "owner"}
AUDIT_ISSUE_ROLES = {"audit_partner", "engagement_partner", "owner"}
FINANCIAL_REPORTING_ROLES = {
    "fs_compiler", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner",
}
FIRM_ADMIN_ROLES = {"admin", "owner"}


def _payload(payload: Optional[dict] = None) -> dict:
    """Resolve the caller context by merging g.current_user and request.jwt_payload
    so both normalized DB context (user_role, company_id) and JWT claims
    (user_id, role, allowed_company_ids) are available to AAR guards."""
    merged: dict = {}
    cu = getattr(g, "current_user", None)
    if isinstance(cu, dict):
        merged.update(cu)
    try:
        jp = getattr(request, "jwt_payload", None)
        if isinstance(jp, dict):
            merged.update(jp)
    except RuntimeError:
        pass
    if isinstance(payload, dict):
        merged.update(payload)
    if merged.get("user_id") is None and merged.get("id") is not None:
        merged["user_id"] = merged["id"]
    if not merged.get("role") and merged.get("user_role"):
        merged["role"] = merged["user_role"]
    return merged


def _role(payload: Optional[dict] = None) -> str:
    """Normalized lower-case role from the payload (defensive)."""
    p = _payload(payload)
    for k in ("user_role", "company_role", "role", "normalized_role"):
        v = p.get(k)
        if v:
            return str(v).lower().strip()
    roles = p.get("roles") or []
    if roles:
        return str(roles[0]).lower().strip()
    return ""


def _actor(payload: Optional[dict] = None) -> int:
    """The acting user id."""
    p = _payload(payload)
    for k in ("user_id", "id", "sub"):
        v = p.get(k)
        if v:
            try:
                return int(v)
            except (TypeError, ValueError):
                return v
    return getattr(g, "user_id", None) or 0


def _can(payload: Optional[dict], allowed: Iterable[str]) -> bool:
    return _role(payload) in set(allowed)


def _can_view_audit(payload: Optional[dict] = None) -> bool:
    return _can(payload, AUDIT_VIEW_ROLES)


def _can_manage_audit(payload: Optional[dict] = None) -> bool:
    return _can(payload, AUDIT_MANAGE_ROLES)


def _can_authorise_report(payload: Optional[dict] = None) -> bool:
    return _can(payload, AUDIT_AUTHORISE_ROLES)


def _can_issue_report(payload: Optional[dict] = None) -> bool:
    return _can(payload, AUDIT_ISSUE_ROLES)


def _can_manage_financial_reporting(payload: Optional[dict] = None) -> bool:
    return _can(payload, FINANCIAL_REPORTING_ROLES)


# ─────────────────────────────────────────────────────────────────────────────
# Engagement-scoped access — engagement_team bridges a practitioner into the
# client workspace. Reuses db_service.user_has_delegated_company_access semantics
# but resolved at the engagement level so a practitioner staffed on one audit
# cannot read another engagement's evidence within the same firm.
# ─────────────────────────────────────────────────────────────────────────────
def _schema(db_service, company_id: int) -> str:
    if db_service is not None and hasattr(db_service, "company_schema"):
        try:
            return db_service.company_schema(company_id)
        except Exception:
            pass
    return f"company_{int(company_id)}"


def _engagement_member(db_service, company_id: int, engagement_id: int, user_id: int) -> Optional[dict]:
    """Return the caller's engagement_team row, or None."""
    if db_service is None:
        return None
    schema = _schema(db_service, company_id)
    sql = (
        f"SELECT id, engagement_id, user_id, role_on_engagement, is_active "
        f"FROM {schema}.engagement_team "
        f"WHERE engagement_id = %s AND user_id = %s AND COALESCE(is_active, TRUE) = TRUE "
        f"LIMIT 1"
    )
    try:
        return db_service.fetch_one(sql, (engagement_id, user_id))
    except Exception:
        return None


def _require_engagement_access(
    payload: Optional[dict],
    company_id: int,
    engagement_id: int,
    db_service=None,
    allowed_roles: Optional[Iterable[str]] = None,
) -> Tuple[Optional[dict], Optional[Any]]:
    """Check the caller is staffed on the engagement.

    Returns ``(member_row, error_response)``. On success ``error_response`` is
    None and ``member_row`` is the engagement_team row (or an empty dict for a
    firm admin/owner without an explicit team row). On failure ``member_row``
    is None and ``error_response`` is a ready-to-return Flask response.
    """
    db = db_service or _db_service
    actor = _actor(payload)
    member = _engagement_member(db, company_id, engagement_id, actor)
    if not member:
        if _role(payload) in FIRM_ADMIN_ROLES:
            return ({}, None)
        return (None, _json_err("You are not staffed on this engagement.", 403))
    if allowed_roles:
        role_on = str(member.get("role_on_engagement") or "").lower().strip()
        if role_on and role_on not in set(allowed_roles):
            return (None, _json_err("Your engagement role does not permit this action.", 403))
    return (member, None)


# ─────────────────────────────────────────────────────────────────────────────
# Company access — wraps the existing _deny_if_wrong_company guard from
# invoice_routes. Defensive: if the guard or its import is unavailable, falls
# back to a payload company_id comparison so the route still enforces tenancy.
# ─────────────────────────────────────────────────────────────────────────────
def _check_company(payload: Optional[dict], company_id: int, engagement_id: Optional[int] = None):
    """Return a denial Flask response if the caller may not access
    ``company_id``, else None."""
    p = _payload(payload)
    try:
        from BackEnd.Services.routes.invoice_routes import _deny_if_wrong_company  # type: ignore
        denied = _deny_if_wrong_company(
            p,
            int(company_id),
            db_service=_db_service,
            engagement_id=engagement_id,
        )
        if denied:
            return _corsify(make_response(denied))
        return None
    except Exception:
        pid = p.get("company_id")
        if pid is not None:
            try:
                if int(pid) != int(company_id):
                    return _json_err("Wrong company.", 403)
            except (TypeError, ValueError):
                pass
        return None


def _deny_company(payload: Optional[dict], company_id: int) -> Optional[dict]:
    """Alias kept for parity with the existing ``denied = _deny_if_wrong_company(...)``
    idiom. Returns the denial response (truthy) or None."""
    return _check_company(payload, company_id)


# ─────────────────────────────────────────────────────────────────────────────
# Audit trail — writes the existing audit_trail table with module='audit'.
# Defensive: prefers the existing _audit_safe(cur=...) helper so the log joins
# the caller's transaction; falls back to db_service.audit_log(...); a final
# fallback inserts directly. A logging failure is swallowed so it never breaks
# a business operation (the mutation itself is the source of truth).
# ─────────────────────────────────────────────────────────────────────────────
def _audit_aar(
    company_id: int,
    actor: int,
    action: str,
    entity_type: str,
    entity_id: Any = None,
    entity_ref: str = "",
    before: Any = None,
    after: Any = None,
    message: str = "",
    cur=None,
    db_service=None,
):
    db = db_service or _db_service
    before_json = _to_json(before)
    after_json = _to_json(after)
    # 1) preferred: in-transaction via the existing _audit_safe helper
    if cur is not None:
        try:
            from BackEnd.Services.assets.ppe_reporting import _audit_safe  # type: ignore
            _audit_safe(
                db_service=db, cur=cur, company_id=company_id, actor_user_id=actor,
                module="audit", action=action, entity_type=entity_type,
                entity_id=entity_id, entity_ref=entity_ref,
                before_json=before_json, after_json=after_json, message=message,
            )
            return
        except Exception:
            pass
    # 2) the documented singleton method
    try:
        db.audit_log(
            company_id, actor, "audit", action, entity_type, entity_id,
            before_json, after_json, message,
        )
        return
    except Exception:
        pass
    # 3) direct insert fallback (column names per the inspection of audit_trail)
    if cur is not None and db is not None:
        try:
            schema = _schema(db, company_id)
            cur.execute(
                f"INSERT INTO {schema}.audit_trail "
                f"(company_id, actor_user_id, module, action, entity_type, entity_id, "
                f" entity_ref, before_json, after_json, message, severity, source, created_at) "
                f"VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())",
                (company_id, actor, "audit", action, entity_type, entity_id,
                 entity_ref, before_json, after_json, message, "info", "aar"),
            )
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────────────────────
# Small shared utilities
# ─────────────────────────────────────────────────────────────────────────────
def _to_json(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, default=str)
    except Exception:
        return str(value)


def _content_hash(content: Any) -> str:
    """SHA-256 of the canonical JSON — used for immutable report versioning and
    evidence source hashing, mirroring the existing _note_hash / checksum_sha256
    pattern in db_service."""
    blob = _to_json(content) or ""
    if isinstance(blob, str):
        blob = blob.encode("utf-8", "replace")
    return hashlib.sha256(blob).hexdigest()


def _body_json() -> dict:
    """Best-effort JSON body from the current request (Flask get_json)."""
    from flask import request
    try:
        data = request.get_json(silent=True, force=False)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _query_int(name: str, default: int = 0) -> int:
    from flask import request
    try:
        return int(request.args.get(name, default))
    except (TypeError, ValueError):
        return default


def _query_str(name: str, default: str = "") -> str:
    from flask import request
    v = request.args.get(name, default)
    return v if v is not None else default
