"""
BackEnd/Services/ops_access.py
==============================

Single source of truth for FinSage Nexus (OPS) access resolution.

WHY THIS MODULE EXISTS
----------------------
Before this module, every FinSage Nexus sign-in path in api_server.py
required the signing-in user to be the PRIMARY owner of a company
(``company_users.is_primary = TRUE`` falling back to
``companies.owner_user_id`` / ``membership_kind = 'primary'``).  Regular
company members (invited accountants, clerks, HR staff, general
employees, ...) failed with:

    OPS_NO_PRIMARY_COMPANY
    "No primary company is available for FinSage Nexus."

This module replaces that rule with the product rule agreed for
FinSage Nexus:

1.  COMPANY RESOLUTION (auto-pick)
    Any active core-scope membership qualifies. Preference order:
      a) ``is_primary = TRUE`` membership
      b) membership whose company is owned by the user, or
         ``membership_kind = 'primary'``
      c) first remaining active core-scope membership (by company_id)
      d) legacy owner whose ``company_users`` row is missing

2.  ACCESS LEVELS
    "full"
        Users whose normalized FinSage role is an accounting role
        (OPS_FULL_ACCESS_ROLES) get the whole OPS app automatically.
        So do users with an explicit OPS permission configuration —
        explicit grants ALWAYS win, even for non-accounting roles
        (e.g. an HR manager granted ``team.view`` in Team & Access).
    "self_service"
        Everybody else (viewer, production_worker, ...).  They may
        sign in to FinSage Nexus but only see:
          * HR self-service
          * their own Requests page
          * their user account page (Settings > My account)

3.  EFFECTIVE PERMISSIONS
      explicit permission set exists   -> explicit set (plus the
          self-service baseline for non-accounting roles)
      accounting role, no explicit set -> None  (= wildcard: every
          ``require_ops_permission`` check passes, so accounting roles
          never have to be hand-configured in the OPS roles tables)
      otherwise                        -> the self-service baseline

All db_service calls are wrapped defensively: if the optional OPS
tables are not migrated yet for a company, the role-based result is
returned instead of raising, so sign-in can never 500 because of a
missing permission table.
"""

from BackEnd.Services.db_service import db_service
from BackEnd.Services.company_context import normalize_role

# ------------------------------------------------------------
# FinSage accounting roles that automatically receive full OPS
# ------------------------------------------------------------
OPS_FULL_ACCESS_ROLES = {
    "owner",
    "admin",
    "cfo",
    "manager",
    "senior",
    "accountant",
    "clerk",
    "bookkeeper",
}

# ------------------------------------------------------------
# Permission baseline every OPS member keeps: the HR self-service
# pages, their own Requests page, and the read-only reference data
# the request form needs (departments / branches / request types).
# ------------------------------------------------------------
OPS_SELF_SERVICE_PERMISSIONS = {
    "setup.view",           # read-only setup metadata for the request form
    "requests.view_own",
    "requests.create",
    "requests.update_own",
    "requests.submit",
    "documents.view",       # attachments + requisition payload of OWN requests
    "documents.export",     # export own requisition document
    "documents.download",   # download own generated documents
}

_ACCESS_LEVEL_FULL = "full"
_ACCESS_LEVEL_SELF_SERVICE = "self_service"

_MEMBERSHIP_COLUMNS = """
    cu.company_id,
    cu.role,
    cu.access_scope,
    cu.membership_kind,
    cu.is_primary,
    cu.product_access,
    cu.ops_is_active
"""


# ------------------------------------------------------------
# Low-level helpers (defensive db_service wrappers)
# ------------------------------------------------------------

def _fetch_one(sql, params):
    try:
        return db_service.fetch_one(sql, params)
    except Exception:
        return None


def _fetch_all(sql, params):
    try:
        return db_service.fetch_all(sql, params) or []
    except Exception:
        return []


def _safe_call(fn, *args):
    """Call a db_service helper; any failure (missing table / column
    migration) degrades to 'not configured' instead of raising."""
    try:
        return fn(*args)
    except Exception:
        return None


# ------------------------------------------------------------
# 1) COMPANY RESOLUTION (auto-pick)
# ------------------------------------------------------------

def resolve_ops_membership(user_id):
    """
    Auto-pick the company a FinSage Nexus sign-in should enter.

    Preference order:
      1. active membership flagged ``is_primary`` (core scope)
      2. active core-scope membership of an owned company, or one with
         ``membership_kind = 'primary'``
      3. first remaining active core-scope membership (by company_id)
         -- THE FIX: regular members no longer need to be the primary
            owner to enter FinSage Nexus.
      4. legacy company owner whose ``company_users`` row is missing.

    Returns the membership row (dict) or None.
    """
    uid = int(user_id or 0)
    if not uid:
        return None

    # 1) primary membership
    row = _fetch_one(
        f"""
        SELECT {_MEMBERSHIP_COLUMNS}
        FROM public.company_users cu
        WHERE cu.user_id = %s
          AND cu.is_active = TRUE
          AND cu.is_primary = TRUE
          AND COALESCE(cu.access_scope, 'core') = 'core'
        ORDER BY
            CASE WHEN cu.membership_kind = 'primary'
                 THEN 0 ELSE 1 END,
            cu.company_id
        LIMIT 1
        """,
        (uid,),
    )
    if row:
        return row

    # 2) owned company / primary membership_kind
    row = _fetch_one(
        f"""
        SELECT {_MEMBERSHIP_COLUMNS}
        FROM public.company_users cu
        JOIN public.companies c
          ON c.id = cu.company_id
        WHERE cu.user_id = %s
          AND cu.is_active = TRUE
          AND COALESCE(cu.access_scope, 'core') = 'core'
          AND (
              c.owner_user_id = cu.user_id
              OR cu.membership_kind = 'primary'
          )
        ORDER BY
            CASE WHEN c.owner_user_id = cu.user_id
                 THEN 0 ELSE 1 END,
            CASE WHEN cu.membership_kind = 'primary'
                 THEN 0 ELSE 1 END,
            cu.company_id
        LIMIT 1
        """,
        (uid,),
    )
    if row:
        return row

    # 3) any active core-scope membership (regular members)
    row = _fetch_one(
        f"""
        SELECT {_MEMBERSHIP_COLUMNS}
        FROM public.company_users cu
        WHERE cu.user_id = %s
          AND cu.is_active = TRUE
          AND COALESCE(cu.access_scope, 'core') = 'core'
        ORDER BY cu.company_id
        LIMIT 1
        """,
        (uid,),
    )
    if row:
        return row

    # 4) legacy owner with no company_users row at all
    row = _fetch_one(
        """
        SELECT
            c.id AS company_id,
            'owner' AS role,
            'core' AS access_scope,
            'primary' AS membership_kind,
            TRUE AS is_primary,
            NULL AS product_access,
            NULL AS ops_is_active
        FROM public.companies c
        WHERE c.owner_user_id = %s
        ORDER BY c.id
        LIMIT 1
        """,
        (uid,),
    )
    return row


def get_membership_for_company(company_id, user_id):
    """
    The user's active core-scope membership for ONE company.
    Used by the per-request guards (the URL company must match).
    Falls back to company ownership when the membership row is absent.
    """
    cid = int(company_id or 0)
    uid = int(user_id or 0)
    if not cid or not uid:
        return None

    row = _fetch_one(
        f"""
        SELECT {_MEMBERSHIP_COLUMNS}
        FROM public.company_users cu
        WHERE cu.company_id = %s
          AND cu.user_id = %s
          AND cu.is_active = TRUE
          AND COALESCE(cu.access_scope, 'core') = 'core'
        LIMIT 1
        """,
        (cid, uid),
    )
    if row:
        return row

    return _fetch_one(
        """
        SELECT
            c.id AS company_id,
            'owner' AS role,
            'core' AS access_scope,
            'primary' AS membership_kind,
            TRUE AS is_primary,
            NULL AS product_access,
            NULL AS ops_is_active
        FROM public.companies c
        WHERE c.id = %s
          AND c.owner_user_id = %s
        LIMIT 1
        """,
        (cid, uid),
    )


def get_finsage_role(company_id, user_id):
    """Normalized FinSage role for the user in this company."""
    mem = get_membership_for_company(company_id, user_id)
    role = str((mem or {}).get("role") or "").strip()
    return normalize_role(role or "viewer")


def user_can_enter_ops(company_id, user_id):
    """
    May this user enter FinSage Nexus for this company at all?
    Every active core-scope member (or owner) may; what they SEE is
    decided by their access level, not by this gate.
    """
    return get_membership_for_company(company_id, user_id) is not None


# ------------------------------------------------------------
# 2) + 3) ACCESS LEVEL + EFFECTIVE PERMISSIONS
# ------------------------------------------------------------

def _explicit_permissions(company_id, user_id):
    """Explicit OPS permission codes configured for this user
    (from OPS role assignments / Team & Access management)."""
    perms = _safe_call(
        db_service.get_ops_user_permissions,
        int(company_id),
        int(user_id),
    )
    if not perms:
        return set()
    try:
        return {str(p) for p in perms if p}
    except Exception:
        return set()


def _explicit_ops_flag(company_id, user_id):
    """Legacy boolean OPS switch (user_has_ops_access)."""
    result = _safe_call(
        db_service.user_has_ops_access,
        int(company_id),
        int(user_id),
    )
    return bool(result)


def compute_ops_access(company_id, user_id):
    """
    Resolve the OPS access context for one user in one company.

    Returns None when the user has no membership in the company,
    otherwise:
        {
            "level":       "full" | "self_service",
            "is_full":     bool,
            "permissions": set(...) | None,   # None = wildcard (full)
            "role":        normalized FinSage role,
            "via":         "role" | "explicit" | "flagged",
            "membership":  the membership row,
        }
    """
    uid = int(user_id or 0)
    cid = int(company_id or 0)
    if not uid or not cid:
        return None

    mem = get_membership_for_company(cid, uid)
    if mem is None:
        return None

    role = normalize_role(str(mem.get("role") or "").strip() or "viewer")
    explicit = _explicit_permissions(cid, uid)
    flagged = _explicit_ops_flag(cid, uid)

    if role in OPS_FULL_ACCESS_ROLES:
        # Accounting role -> automatic full OPS access.
        # An explicit permission configuration wins over the wildcard.
        if explicit:
            return {
                "level": _ACCESS_LEVEL_FULL,
                "is_full": True,
                "permissions": explicit,
                "role": role,
                "via": "explicit",
                "membership": mem,
            }
        return {
            "level": _ACCESS_LEVEL_FULL,
            "is_full": True,
            "permissions": None,   # None = wildcard: every OPS permission
            "role": role,
            "via": "role",
            "membership": mem,
        }

    if explicit:
        # Explicit grants always win for non-accounting roles too.
        # The self-service baseline is kept so the three personal
        # pages never disappear because of a narrower explicit set.
        return {
            "level": _ACCESS_LEVEL_FULL,
            "is_full": True,
            "permissions": explicit | set(OPS_SELF_SERVICE_PERMISSIONS),
            "role": role,
            "via": "explicit",
            "membership": mem,
        }

    if flagged:
        # Switched on for OPS but no permission codes configured yet:
        # treat as self-service until roles/permissions are assigned.
        return {
            "level": _ACCESS_LEVEL_SELF_SERVICE,
            "is_full": False,
            "permissions": set(OPS_SELF_SERVICE_PERMISSIONS),
            "role": role,
            "via": "flagged",
            "membership": mem,
        }

    # Plain member without accounting role and without explicit grant:
    # self-service only.
    return {
        "level": _ACCESS_LEVEL_SELF_SERVICE,
        "is_full": False,
        "permissions": set(OPS_SELF_SERVICE_PERMISSIONS),
        "role": role,
        "via": "role",
        "membership": mem,
    }


def effective_ops_permissions(company_id, user_id):
    """
    Effective permission set for ``require_ops_permission``.
    Returns a set of codes, or None for wildcard full access.
    Returns None-wildcard ONLY for accounting roles without an
    explicit configuration.
    """
    access = compute_ops_access(company_id, user_id)
    if access is None:
        return set()
    return access["permissions"]
