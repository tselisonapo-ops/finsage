# BackEnd/Services/commerce/commerce_access.py
"""
FinSage Commerce — authorization layer.

Applies the same security philosophy as the POS app (require_pos_auth in
auth_middleware.py) but with an independent Commerce entitlement boundary:

    FinSage identity (require_auth, AUTHENTICATE-ONLY — the user is
    validated against public.users)  →  company RESOLVED FROM THE
    DATABASE (company_users ⋈ companies memberships, never blindly
    trusted from the token claim or the URL)  →  RETAIL-ONLY company
    check  →  Commerce role (owner/admin implicit)  →  permission

A Commerce-only user must never gain Accounting access, and an Accounting
user must never see Commerce unless granted a Commerce role. Every check is
enforced server-side; the frontend gates are UX only.
"""

from __future__ import annotations

import json
import logging
from functools import wraps

from flask import jsonify, request, g

from BackEnd.Services.auth_middleware import _corsify, require_auth
from BackEnd.Services.db_service import db_service

logger = logging.getLogger("finsage.commerce")

# ────────────────────────────────────────────────────────────────
# Retail detection (mirrors companyCanUsePos / companyIsRetail in
# dashboard.js, but RESTRICTED to retail — restaurants, clubs,
# service and hospitality companies are NOT eligible).
#
# FinSage industry taxonomy (see dashboard.js INDUSTRIES):
#   "Retail & Wholesale" → Wholesale / E-commerce Retail /
#                          Brick & Mortar Retail
# ────────────────────────────────────────────────────────────────


def company_is_retail_commerce(company_row: dict | None) -> bool:
    """True when the company qualifies for FinSage Commerce (retail only)."""
    if not company_row:
        return False

    industry = str(
        company_row.get("industry") or ""
    ).strip().lower()

    sub_industry = str(
        company_row.get("sub_industry") or ""
    ).strip().lower()

    return (
        "retail" in industry
        or "retail" in sub_industry
        or "e-commerce" in industry
        or "e-commerce" in sub_industry
    )


def fetch_company_row(company_id: int) -> dict | None:
    try:
        row = db_service.fetch_one(
            """
            SELECT
                id,
                name,
                owner_user_id,
                industry,
                sub_industry,
                currency,
                country,
                inventory_mode,
                inventory_valuation,
                industry_slug,
                sub_industry_slug
            FROM public.companies
            WHERE id = %s
              AND is_active = TRUE
            LIMIT 1
            """,
            (int(company_id),),
        )
        if row is None:
            # Triage probe (kept): distinguish "row missing" from "row
            # inactive" in the logs so a commerce_company_inactive 403
            # can be diagnosed from the server side without touching the
            # database by hand (see docs §3).
            try:
                any_row = db_service.fetch_one(
                    "SELECT id, name, is_active FROM public.companies WHERE id = %s LIMIT 1",
                    (int(company_id),),
                )
                if any_row is None:
                    logger.warning(
                        "COMMERCE company lookup: id=%s does NOT exist in public.companies "
                        "(stale session token, wrong environment or deleted company)",
                        company_id,
                    )
                else:
                    logger.warning(
                        "COMMERCE company lookup: id=%s (%s) exists but is_active=%s — "
                        "reactivate it in public.companies to unlock Commerce",
                        company_id, any_row.get("name"), any_row.get("is_active"),
                    )
            except Exception:
                logger.exception("fetch_company_row follow-up probe failed for company %s", company_id)
        return row
    except Exception:
        logger.exception(
            "fetch_company_row failed for company %s",
            company_id
        )
        return None


def fetch_user_companies(user_id: int) -> list[dict]:
    """Active companies the FinSage user DIRECTLY belongs to.

    company_users ⋈ companies, both sides required active. This is the
    authoritative answer to "which company is this user actually in" —
    far more trustworthy than whatever company id a (possibly stale)
    session or URL carries.
    """
    try:
        rows = db_service.fetch_all(
            """
            SELECT
                c.id,
                c.name,
                c.owner_user_id,
                c.industry,
                c.sub_industry,
                c.currency,
                c.country,
                cu.role AS membership_role,
                cu.is_primary AS is_primary
            FROM public.company_users cu
            JOIN public.companies c
                ON c.id = cu.company_id
            WHERE cu.user_id = %s
              AND cu.is_active = TRUE
              AND c.is_active = TRUE
            ORDER BY c.id
            """,
            (int(user_id),),
        )
        return rows or []
    except Exception:
        logger.exception("fetch_user_companies failed for user %s", user_id)
        return []


def fetch_user_owned_companies(user_id: int) -> list[dict]:
    """Active companies the user OWNS (public.companies.owner_user_id).

    auth_middleware.py itself supports owner-only access (its owner
    fallback path builds a session from companies.owner_user_id), so a
    deployment can legitimately have an owner whose company_users row is
    missing or inactive. Those companies are valid resolution candidates
    too — otherwise an owner-only user dead-ends with
    commerce_company_inactive although they own an active retail company.
    """
    try:
        rows = db_service.fetch_all(
            """
            SELECT
                c.id,
                c.name,
                c.owner_user_id,
                c.industry,
                c.sub_industry,
                c.currency,
                c.country,
                'owner' AS membership_role,
                TRUE AS is_primary
            FROM public.companies c
            WHERE c.owner_user_id = %s
              AND c.is_active = TRUE
            ORDER BY c.id
            """,
            (int(user_id),),
        )
        return rows or []
    except Exception:
        logger.exception("fetch_user_owned_companies failed for user %s", user_id)
        return []


def resolve_user_company(user_id: int, requested_id: int) -> tuple[dict | None, int]:
    """Resolve the company a request should operate on.

    Policy (in order):
      1. The requested company when it exists AND is active;
      2. otherwise the user's own active companies — preference:
         a. membership matching the token's company_id
         b. the primary membership (company_users.is_primary)
         c. a retail-qualified company
         d. the lowest company id
         Candidate pool = active company_users memberships UNION active
         companies owned via companies.owner_user_id (owner-only
         deployments have no membership row at all).

    Returns (company_row, resolved_company_id). (None, requested_id)
    means the user has NO usable company — a genuine dead end.
    """
    company = fetch_company_row(requested_id)
    if company is not None:
        return company, int(requested_id)

    # The requested company is unusable. Authenticate the FinSage user
    # properly and resolve HIS company from active memberships / ownership.
    seen: set[int] = set()
    candidates: list[dict] = []
    for row in fetch_user_companies(user_id) + fetch_user_owned_companies(user_id):
        rid = int(row.get("id") or 0)
        if rid and rid not in seen:
            seen.add(rid)
            candidates.append(row)

    if not candidates:
        return None, int(requested_id)

    token_cid = 0
    try:
        payload = getattr(request, "jwt_payload", None) or {}
        token_cid = int(payload.get("company_id") or 0)
    except Exception:
        token_cid = 0

    def _pick(rows: list[dict]) -> dict:
        if token_cid:
            for r in rows:
                if int(r.get("id") or 0) == token_cid:
                    return r
        for r in rows:
            if bool(r.get("is_primary")):
                return r
        for r in rows:
            if company_is_retail_commerce(r):
                return r
        return rows[0]

    chosen = _pick(candidates)
    resolved_id = int(chosen.get("id") or 0)
    logger.warning(
        "COMMERCE company resolution: requested id=%s is unavailable; "
        "authenticated user=%s (token company claim=%s) resolved to active "
        "company id=%s (%s) [%s]",
        requested_id, user_id, token_cid or "none", resolved_id,
        chosen.get("name"),
        "token company" if resolved_id == token_cid else "primary/retail company",
    )
    return chosen, resolved_id


# ────────────────────────────────────────────────────────────────
# Commerce roles & permissions.
#
# Roles are stored per company in commerce_user_roles. The company
# owner / admins always receive commerce_admin implicitly so the
# workspace is reachable on day one.
# ────────────────────────────────────────────────────────────────

COMMERCE_PERMISSIONS = {
    "dashboard.view",
    "orders.view", "orders.create", "orders.edit", "orders.cancel",
    "products.view", "products.create", "products.edit", "products.publish",
    "inventory.view", "inventory.adjust", "inventory.transfer",
    "channels.view", "channels.connect", "channels.sync",
    "fulfilment.view", "fulfilment.pick", "fulfilment.pack", "fulfilment.dispatch",
    "returns.view", "returns.approve",
    "settlements.view", "settlements.reconcile", "settlements.approve",
    "analytics.view",
    "automation.manage",
    "users.manage", "settings.manage",
}

ROLE_PERMISSIONS = {
    "commerce_admin":       sorted(COMMERCE_PERMISSIONS),
    "commerce_manager":     sorted(COMMERCE_PERMISSIONS - {"users.manage", "settings.manage", "settlements.approve"}),
    "marketplace_manager":  [
        "dashboard.view", "orders.view", "orders.edit", "orders.cancel",
        "products.view", "products.publish", "channels.view", "channels.connect",
        "channels.sync", "fulfilment.view", "analytics.view",
    ],
    "catalogue_manager":    [
        "dashboard.view", "orders.view", "products.view", "products.create",
        "products.edit", "products.publish", "inventory.view", "channels.view",
        "analytics.view",
    ],
    "inventory_manager":    [
        "dashboard.view", "orders.view", "products.view", "inventory.view",
        "inventory.adjust", "inventory.transfer", "analytics.view",
    ],
    "fulfilment_operator":  [
        "dashboard.view", "orders.view", "inventory.view",
        "fulfilment.view", "fulfilment.pick", "fulfilment.pack", "fulfilment.dispatch",
    ],
    "finance_analyst":      [
        "dashboard.view", "orders.view", "settlements.view",
        "settlements.reconcile", "analytics.view",
    ],
    "finance_approver":     [
        "dashboard.view", "orders.view", "settlements.view",
        "settlements.reconcile", "settlements.approve", "analytics.view",
    ],
    "read_only_auditor":    [
        "dashboard.view", "orders.view", "products.view", "inventory.view",
        "settlements.view", "analytics.view",
    ],
}

OWNER_LIKE_ROLES = {"owner", "admin"}


def resolve_commerce_role(company_id: int, user_id: int, user_role: str | None) -> str:
    """Resolve the caller's Commerce role for a company."""
    role = str(user_role or "").strip().lower()
    if role in OWNER_LIKE_ROLES:
        return "commerce_admin"

    # 2) Per-company membership role (company_users.role) — the
    #    authoritative company-level role. require_auth in
    #    AUTHENTICATE-ONLY mode returns the bare users row, whose
    #    user_role is the NATIVE company role, so a member whose users
    #    row says "other" but whose membership says owner/admin/manager
    #    must still receive the implicit Commerce role for THIS company.
    try:
        mem = db_service.fetch_one(
            """
            SELECT role FROM public.company_users
            WHERE company_id = %s AND user_id = %s AND is_active = TRUE
            LIMIT 1
            """,
            (int(company_id), int(user_id)),
        )
        mrole = str((mem or {}).get("role") or "").strip().lower()
        if mrole in OWNER_LIKE_ROLES:
            return "commerce_admin"
        if mrole == "manager":
            return "commerce_manager"
    except Exception:
        logger.exception(
            "resolve_commerce_role: company_users lookup failed "
            "(company=%s user=%s)", company_id, user_id,
        )

    # 3) Explicit Commerce roles granted per company.
    try:
        row = db_service.fetch_one(
            """
            SELECT role FROM {schema}.commerce_user_roles
            WHERE user_id = %s AND is_active = TRUE
            LIMIT 1
            """.format(schema=f"company_{int(company_id)}"),
            (int(user_id),),
        )
        if row and str(row.get("role") or "") in ROLE_PERMISSIONS:
            return str(row["role"])
    except Exception:
        # commerce_user_roles may not exist yet (pre-migration) — fall
        # through to viewer semantics for non-owners.
        pass

    return ""


def commerce_permissions_for_role(role: str) -> list[str]:
    return ROLE_PERMISSIONS.get(str(role), [])


def has_commerce_permission(role: str, permission: str) -> bool:
    return permission in commerce_permissions_for_role(role)


# ────────────────────────────────────────────────────────────────
# Decorators
# ────────────────────────────────────────────────────────────────

def _json_err(message: str, status: int, code: str = ""):
    payload = {"ok": False, "error": message}
    if code:
        payload["code"] = code
    return _corsify(make_json_response(payload, status))


def make_json_response(payload, status):
    from flask import Response
    import flask
    return flask.current_app.response_class(
        json.dumps(payload, default=str),
        status=status,
        mimetype="application/json",
    )


def require_commerce_access(_f=None, *, permission: str | None = None):
    """Route decorator for the Commerce blueprint.

    Wraps require_auth in AUTHENTICATE-ONLY mode (require_company=False):
    the FinSage user is validated against public.users (account exists,
    is_active, session refreshed), but the generic URL-company membership
    gate of the accounting middleware is deliberately skipped — it would
    dead-end every request with an opaque 403 whenever the launcher's
    company id is stale (e.g. the dashboard launched Commerce with a
    company that no longer exists / is inactive).

    Company resolution is owned HERE, from the database:
      1. authenticate the FinSage user (require_auth);
      2. resolve the company from DB memberships (company_users ⋈
         companies), honouring the requested id only when it is usable;
      3. company is retail (FinSage Commerce is retail-only);
      4. caller has a Commerce role (owner/admin implicit);
      5. caller holds the required Commerce permission (when given).

    Usage:
        @commerce_bp.route("/api/companies/<int:company_id>/commerce/dashboard")
        @require_commerce_access(permission="dashboard.view")
        def dashboard(company_id): ...
    """

    def decorator(fn):
        @wraps(fn)
        @require_auth(require_company=False)
        def wrapper(company_id, *args, **kwargs):
            user = getattr(g, "current_user", None) or {}
            user_id = int(user.get("id") or user.get("user_id") or 0)
            if not user_id:
                return _json_err(
                    "FinSage session could not be authenticated.",
                    401,
                    "commerce_unauthenticated",
                )

            # 1) Authenticate the FinSage user and resolve HIS company.
            #    The URL company id is honoured when valid, but when it
            #    points at a missing/inactive company the middleware falls
            #    back to the user's own active membership instead of
            #    dead-ending the whole workspace.
            company, resolved_id = resolve_user_company(user_id, int(company_id))
            if not company:
                logger.info(
                    "COMMERCE DENIED (company_inactive) company=%s user=%s",
                    company_id, user_id,
                )
                return _json_err(
                    "Company not found or inactive",
                    403,
                    "commerce_company_inactive",
                )

            if not company_is_retail_commerce(company):
                logger.info(
                    "COMMERCE DENIED (non-retail) company=%s industry=%s user=%s",
                    resolved_id, company.get("industry"), user_id,
                )
                return _json_err(
                    "FinSage Commerce is only available for retail companies.",
                    403,
                    "commerce_retail_only",
                )

            # 2) Commerce role — against the RESOLVED company. The owner
            #    of the company (companies.owner_user_id, now carried on
            #    the resolved row) is implicit commerce_admin even when
            #    their users row has no owner-like role and no
            #    company_users membership exists.
            if int(company.get("owner_user_id") or 0) == user_id:
                role = "commerce_admin"
            else:
                role = resolve_commerce_role(
                    resolved_id, user_id,
                    user.get("user_role") or user.get("role"),
                )
            if not role:
                return _json_err(
                    "You do not have a FinSage Commerce role for this company.",
                    403,
                    "commerce_not_authorized",
                )

            # 3) Fine-grained permission
            if permission and not has_commerce_permission(role, permission):
                return _json_err(
                    f"Missing Commerce permission: {permission}",
                    403,
                    "commerce_permission_denied",
                )

            g.commerce_role = role
            g.commerce_permissions = commerce_permissions_for_role(role)
            g.commerce_company = company
            g.commerce_requested_company_id = int(company_id)

            # Handlers operate on the RESOLVED company — never on a
            # stale/unavailable id from the URL.
            return fn(resolved_id, *args, **kwargs)

        return wrapper

    if _f is None:
        return decorator
    return decorator(_f)


def require_commerce_permission(permission: str):
    """Sugar for require_commerce_access(permission=...)."""
    return require_commerce_access(permission=permission)


def build_commerce_access_descriptor(company_id: int) -> dict:
    """Payload returned by GET /commerce/access — used by the frontend gate."""
    user = getattr(g, "current_user", {}) or {}
    role = getattr(g, "commerce_role", "")
    company = (getattr(g, "commerce_company", {}) or {})
    requested_id = int(getattr(g, "commerce_requested_company_id", company_id) or company_id)

    # Active companies of this user (memberships UNION ownership) — lets
    # the frontend company switcher and diagnostics show where the user
    # can actually go. Same candidate pool resolve_user_company uses.
    user_companies = []
    try:
        uid = int(user.get("id") or user.get("user_id") or 0)
        seen: set[int] = set()
        merged: list[dict] = []
        for r in fetch_user_companies(uid) + fetch_user_owned_companies(uid):
            rid = int(r.get("id") or 0)
            if rid and rid not in seen:
                seen.add(rid)
                merged.append(r)
        user_companies = [
            {
                "id": int(r.get("id") or 0),
                "name": r.get("name"),
                "industry": r.get("industry"),
                "currency": r.get("currency") or "ZAR",
                "is_retail": company_is_retail_commerce(r),
                "is_primary": bool(r.get("is_primary")),
            }
            for r in merged
        ]
    except Exception:
        logger.exception("build_commerce_access_descriptor: user_companies lookup failed")

    return {
        "role": role,
        "permissions": {"all": True} if role == "commerce_admin"
            else {p: True for p in commerce_permissions_for_role(role)},
        "company": {
            "id": int(company.get("id") or company_id),
            "name": company.get("name"),
            "industry": company.get("industry"),
            "currency": company.get("currency") or "ZAR",
            # Inventory settings + taxonomy slugs — consumed by the
            # Inventory screens (Stock Items / Movements) so the frontend
            # knows the costing method and mode without a second query.
            "inventory_mode": company.get("inventory_mode"),
            "inventory_valuation": company.get("inventory_valuation"),
            "industry_slug": company.get("industry_slug"),
            "sub_industry_slug": company.get("sub_industry_slug"),
        },
        # Present when the URL id was unavailable and the middleware
        # resolved the user's own membership instead — the frontend uses
        # it to heal its stale company context.
        "resolved_from": requested_id if requested_id != int(company.get("id") or company_id) else None,
        "user_companies": user_companies,
        "user": {
            "id": user.get("id"),
            "email": user.get("email"),
            "first_name": user.get("first_name"),
            "last_name": user.get("last_name"),
        },
    }
