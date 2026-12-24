# BackEnd/Services/commerce/commerce_access.py
"""
FinSage Commerce — authorization layer.

Applies the same security philosophy as the POS app (require_pos_auth in
auth_middleware.py) but with an independent Commerce entitlement boundary:

    FinSage identity (require_auth)  →  company membership  →
    RETAIL-ONLY company check        →  Commerce subscription/entitlement  →
    Commerce permission (role map)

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

RETAIL_POS_MODES = {"retail"}


def company_is_retail_commerce(company_row: dict | None) -> bool:
    """True when the company qualifies for FinSage Commerce (retail only)."""
    if not company_row:
        return False

    industry = str(company_row.get("industry") or "").strip().lower()
    sub_industry = str(company_row.get("sub_industry") or "").strip().lower()
    meta = company_row.get("meta") if isinstance(company_row.get("meta"), dict) else {}
    profile = meta.get("industry_profile") if isinstance(meta.get("industry_profile"), dict) else {}

    pos_mode = str(
        profile.get("pos_mode")
        or company_row.get("pos_mode")
        or ""
    ).strip().lower()

    return (
        "retail" in industry
        or "e-commerce" in industry
        or "e-commerce" in sub_industry
        or "retail" in sub_industry
        or pos_mode in RETAIL_POS_MODES
    )


def fetch_company_row(company_id: int) -> dict | None:
    try:
        return db_service.fetch_one(
            """
            SELECT id, name, industry, sub_industry, currency, country, meta
            FROM public.companies
            WHERE id = %s
              AND is_active = TRUE
            LIMIT 1
            """,
            (int(company_id),),
        )
    except Exception:
        logger.exception("fetch_company_row failed for company %s", company_id)
        return None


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

    Wraps require_auth and adds, in order:
      1. company is retail (FinSage Commerce is retail-only);
      2. caller has a Commerce role (owner/admin implicit);
      3. caller holds the required Commerce permission (when given).

    Usage:
        @commerce_bp.route("/api/companies/<int:company_id>/commerce/dashboard")
        @require_commerce_access(permission="dashboard.view")
        def dashboard(company_id): ...
    """

    def decorator(fn):
        @wraps(fn)
        @require_auth
        def wrapper(company_id, *args, **kwargs):
            user = getattr(g, "current_user", None) or {}
            user_id = int(user.get("id") or user.get("user_id") or 0)

            # 1) Retail-only gate
            company = fetch_company_row(company_id)
            if not company:
                return _json_err("Company not found or inactive", 403, "commerce_company_inactive")

            if not company_is_retail_commerce(company):
                logger.info(
                    "COMMERCE DENIED (non-retail) company=%s industry=%s user=%s",
                    company_id, company.get("industry"), user_id,
                )
                return _json_err(
                    "FinSage Commerce is only available for retail companies.",
                    403,
                    "commerce_retail_only",
                )

            # 2) Commerce role
            role = resolve_commerce_role(company_id, user_id, user.get("user_role") or user.get("role"))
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

            return fn(company_id, *args, **kwargs)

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
    return {
        "role": role,
        "permissions": {"all": True} if role == "commerce_admin"
            else {p: True for p in commerce_permissions_for_role(role)},
        "company": {
            "id": int(company_id),
            "name": (getattr(g, "commerce_company", {}) or {}).get("name"),
            "industry": (getattr(g, "commerce_company", {}) or {}).get("industry"),
            "currency": (getattr(g, "commerce_company", {}) or {}).get("currency") or "ZAR",
        },
        "user": {
            "id": user.get("id"),
            "email": user.get("email"),
            "first_name": user.get("first_name"),
            "last_name": user.get("last_name"),
        },
    }
