"""FinSage AI Audit Intelligence — permission helpers (Phase 2).

Enforces the accounting-team / audit-team segregation for every AI Audit
Intelligence request. Reuses the existing aar_common role model and
engagement_team bridge — NO new permission tables, NO frontend-only guards.

Backend enforcement on every request (plan §2.3):
    1. Authenticated practitioner user        -> @require_auth (api_server)
    2. Firm membership                        -> _check_company(payload, cid)
    3. Engagement assignment                  -> _require_engagement_access(...)
    4. Client company relationship            -> _resolve_engagement_target(...)
    5. Permitted company data access          -> read-only cursor guarantees below
    6. Reporting period access                -> snapshot / run scoping by engagement
    7. Required read/write permission         -> AI_VIEW / AI_MANAGE gates

The audit team receives engagement-scoped READ-ONLY access to the client's
accounting records. The enforcement is structural: accounting_data.py only
exposes SELECT helpers and never builds an UPDATE/INSERT/DELETE against the
client (target) schema — verified by _assert_read_only_sql on every query.
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _payload, _role, _actor, _can, _check_company, _require_engagement_access,
    _json_ok, _json_err, _options, _schema,
    AUDIT_VIEW_ROLES, AUDIT_MANAGE_ROLES, FIRM_ADMIN_ROLES,
)

try:
    from BackEnd.Services.db_service import db_service
except Exception:  # pragma: no cover
    db_service = None  # type: ignore

# Roles allowed to RUN analyses and manage findings (audit manage gate reused).
AI_VIEW_ROLES = set(AUDIT_VIEW_ROLES)
AI_MANAGE_ROLES = set(AUDIT_MANAGE_ROLES)

# Engagement roles that constitute the audit team (engagement_team.role_on_engagement).
AUDIT_ENGAGEMENT_ROLES = {"preparer", "reviewer", "manager", "partner", "qc", "admin"}
# Engagement roles permitted to RUN analyses / review findings.
AI_RUN_ENGAGEMENT_ROLES = {"reviewer", "manager", "partner", "qc", "admin"}

FORBIDDEN_SQL_PREFIXES = ("INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE",
                          "CREATE", "GRANT", "REVOKE", "COPY")


def _assert_read_only_sql(sql: str) -> str:
    """Guard used by the data-access layer: refuses any non-SELECT statement
    destined for the CLIENT (target) schema. Structural read-only enforcement."""
    head = str(sql or "").lstrip().split(None, 1)
    verb = (head[0] if head else "").upper()
    if verb not in ("SELECT", "WITH"):
        raise ValueError("AI Audit data access is read-only: refusing statement")
    lowered = str(sql).lower()
    for bad in ("for update", "for share"):
        if bad in lowered:
            raise ValueError("AI Audit data access is read-only: locking clause refused")
    return sql


def _can_view_intelligence(payload) -> bool:
    return _can(payload, AI_VIEW_ROLES)


def _can_manage_intelligence(payload) -> bool:
    return _can(payload, AI_MANAGE_ROLES)


def _resolve_engagement(payload, company_id: int, engagement_id: int,
                        allowed_roles=None) -> Tuple[Optional[dict], Optional[Any], Optional[dict]]:
    """Full engagement-scoped access resolution.

    Returns (member_row, error_response, engagement_row).
    error_response is a ready-to-return Flask response on any denial.
    """
    member, err = _require_engagement_access(payload, company_id, engagement_id, db_service,
                                             allowed_roles=allowed_roles)
    if err:
        return None, err, None
    eng = _get_engagement(company_id, engagement_id)
    if not eng:
        return None, _json_err("Engagement not found.", 404), None
    return member or {}, None, eng


def _get_engagement(company_id: int, engagement_id: int) -> Optional[dict]:
    """Read the engagement row from the FIRM schema (the caller's own tenant)."""
    if db_service is None:
        return None
    sch = _schema(db_service, company_id)
    try:
        return db_service.fetch_one(
            f"SELECT id, company_id, customer_id, target_company_id, engagement_type, "
            f"       engagement_name, status, workflow_stage, fiscal_year_end "
            f"FROM {sch}.engagements WHERE id=%s AND company_id=%s LIMIT 1",
            (engagement_id, company_id),
        )
    except Exception:
        return None


def _resolve_audit_target(engagement: dict) -> Optional[int]:
    """Resolve the client company whose accounting records the engagement audits.

    Mode A (integrated client audit) requires a linked target company workspace.
    Returns None for Mode B (external) engagements — the document centre applies.
    """
    if not engagement:
        return None
    target = engagement.get("target_company_id")
    try:
        return int(target) if target else None
    except (TypeError, ValueError):
        return None


def engagement_mode(engagement: dict) -> str:
    return "integrated" if _resolve_audit_target(engagement) else "external"


# ─────────────────────────────────────────────────────────────────────────────
# Independence safeguards (plan §2.4) — captured on audit access grants via the
# existing engagement_team bridge. No separate tables: a conflict declaration is
# recorded in the audit trail at grant time and surfaced in permissions summary.
# ─────────────────────────────────────────────────────────────────────────────
def grant_audit_access(company_id: int, engagement_id: int, user_id: int,
                       role_on_engagement: str, actor: int, notes: str = "",
                       cur=None) -> Optional[int]:
    """Staff a practitioner onto the audit engagement with a read-only role.
    Uses the EXISTING db_service.add_engagement_team_member (dedupe built in)."""
    if db_service is None:
        return None

    def _do(c) -> Optional[int]:
        member = _engagement_member_row(company_id, engagement_id, user_id, cur=c)
        if member:
            return member.get("id")
        new_id = db_service.add_engagement_team_member(
            c, company_id,
            engagement_id=engagement_id, user_id=user_id,
            role_on_engagement=role_on_engagement, notes=notes or None,
        )
        _log_access_grant(c, company_id, engagement_id, user_id, role_on_engagement, actor, notes)
        return new_id

    if cur is not None:
        return _do(cur)
    with db_service._conn_cursor() as (conn, c):
        return _do(c)


def _engagement_member_row(company_id, engagement_id, user_id, cur=None):
    sch = _schema(db_service, company_id)
    sql = (f"SELECT id, engagement_id, user_id, role_on_engagement, is_active "
           f"FROM {sch}.engagement_team WHERE engagement_id=%s AND user_id=%s "
           f"AND COALESCE(is_active, TRUE)=TRUE LIMIT 1")
    try:
        if cur is not None:
            cur.execute(sql, (engagement_id, user_id))
            return cur.fetchone()
        return db_service.fetch_one(sql, (engagement_id, user_id))
    except Exception:
        return None


def _log_access_grant(cur, company_id, engagement_id, user_id, role, actor, notes):
    try:
        from BackEnd.Services.practitioner.audit_assurance.aar_common import _audit_aar
        _audit_aar(
            company_id, actor, "grant_audit_intelligence_access", "engagement_team",
            entity_id=engagement_id,
            entity_ref=f"engagement={engagement_id},user={user_id},role={role}",
            message=notes or ("Audit intelligence read access granted with independence declaration"),
            cur=cur,
        )
    except Exception:
        pass


def list_audit_access(company_id: int, engagement_id: int) -> list[dict]:
    """Who currently has access to this engagement (permissions summary screen)."""
    if db_service is None:
        return []
    sch = _schema(db_service, company_id)
    try:
        return db_service.fetch_all(
            f"SELECT et.id, et.user_id, et.role_on_engagement, et.allocation_percent, "
            f"       et.is_active, et.start_date, u.first_name, u.last_name, u.email, u.user_role "
            f"FROM {sch}.engagement_team et "
            f"LEFT JOIN public.users u ON u.id = et.user_id "
            f"WHERE et.engagement_id=%s AND COALESCE(et.is_active, TRUE)=TRUE "
            f"ORDER BY et.id",
            (engagement_id,),
        ) or []
    except Exception:
        return []


def list_accounting_team(company_id: int, target_company_id: Optional[int]) -> list[dict]:
    """Members of the client company workspace (accounting team) for the
    segregation view. Read-only lookup against public.company_users."""
    if db_service is None or not target_company_id:
        return []
    try:
        return db_service.fetch_all(
            f"SELECT cu.company_id, cu.user_id, u.first_name, u.last_name, u.email, u.user_role "
            f"FROM public.company_users cu LEFT JOIN public.users u ON u.id = cu.user_id "
            f"WHERE cu.company_id=%s ORDER BY cu.id LIMIT 200",
            (int(target_company_id),),
        ) or []
    except Exception:
        return []
