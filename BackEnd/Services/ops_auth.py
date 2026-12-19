"""
BackEnd/Services/ops_auth.py
============================

Auth guards for FinSage Nexus (OPS).

Three independent external-user contexts exist:

    require_auth                       -> FinSage ERP users (JWT)
    require_ops_access                 -> FinSage Nexus internal users
    require_ops_permission(code)       -> action-level OPS permission check
    require_vendor_portal_auth         -> vendor portal external users
    require_customer_portal_auth       -> customer portal external users (NEW)
    require_finsage_accounting_access  -> FinSage ERP accounting hand-off
    require_inquiry_token_auth         -> token-gated inquiry links

IMPORTANT
---------
The customer portal guard is intentionally SEPARATE from the vendor portal
guard. They share session/token utilities where useful, but they must NOT
share identities, authorisation rules or URLs. A customer can never access
another customer's quotations, invoices or statements — every query is
constrained by the authenticated `customer_id` and `company_id`.

The session is looked up from `ops_customer_portal_sessions` via
`db_service.get_ops_customer_portal_session_context`. If that table/method
does not yet exist on your db_service, add it (or wire a stub) — but keep
the lookup signature identical to the vendor portal pattern so the rest of
the auth layer stays consistent.
"""

from functools import wraps
from flask import g, jsonify, request, current_app
from BackEnd.Services.db_service import db_service
from BackEnd.Services.ops_access import (
    OPS_SELF_SERVICE_PERMISSIONS,
    compute_ops_access,
)


# ============================================================
# FinSage Nexus internal access
# ============================================================
#
# Access model (see ops_access.py for the single source of truth):
#
#   require_ops_access        any active core-scope member passes;
#                             the access context is cached on g so
#                             downstream guards reuse it.
#   require_ops_permission    effective-permission check. Users with
#                             an explicit OPS configuration get exactly
#                             those permissions; FinSage accounting
#                             roles (owner, admin, cfo, manager, senior,
#                             accountant, clerk, bookkeeper) are wildcard
#                             full access; everybody else keeps only the
#                             self-service baseline (HR self-service +
#                             own requests + account page).
#   require_ops_full_access   hard gate for pages that must never be
#                             visible to self-service users (overview,
#                             finance metadata, ...).


def _ops_user_id():
    user = getattr(g, "current_user", {}) or {}
    return int(
        user.get("id")
        or user.get("user_id")
        or getattr(g, "user_id", None)
        or 0
    )


def _ops_access_context(company_id):
    """Compute (and cache on g) the OPS access context for this request."""
    access = getattr(g, "ops_access", None)
    if access is not None and access.get("_company_id") == int(company_id):
        return access

    user_id = _ops_user_id()
    access = compute_ops_access(company_id, user_id)

    if access is None:
        # Legacy fallback: an OPS flag without a company_users row.
        try:
            legacy = bool(db_service.user_has_ops_access(company_id, user_id))
        except Exception:
            legacy = False

        if legacy:
            access = {
                "level": "self_service",
                "is_full": False,
                "permissions": set(OPS_SELF_SERVICE_PERMISSIONS),
                "role": "viewer",
                "via": "legacy_flag",
                "membership": None,
            }
        else:
            return None

    access = dict(access)
    access["_company_id"] = int(company_id)
    g.ops_access = access
    return access


def require_ops_access(fn):
    @wraps(fn)
    def wrapper(company_id, *args, **kwargs):
        user_id = _ops_user_id()

        if not user_id:
            return jsonify({
                "error": "FinSage Nexus authentication required"
            }), 401

        access = _ops_access_context(company_id)

        if access is None:
            return jsonify({
                "error": "You do not have access to FinSage Nexus"
            }), 403

        return fn(company_id, *args, **kwargs)

    return wrapper


def require_ops_full_access(fn):
    """Only full-access users (accounting roles or explicit OPS grants)
    may pass. Self-service members are rejected."""
    @wraps(fn)
    def wrapper(company_id, *args, **kwargs):
        user_id = _ops_user_id()

        if not user_id:
            return jsonify({
                "error": "FinSage Nexus authentication required"
            }), 401

        access = _ops_access_context(company_id)

        if access is None:
            return jsonify({
                "error": "You do not have access to FinSage Nexus"
            }), 403

        if not access.get("is_full"):
            return jsonify({
                "error": (
                    "This area of FinSage Nexus requires a FinSage "
                    "accounting role."
                ),
                "code": "OPS_FULL_ACCESS_REQUIRED",
                "access_level": access.get("level"),
            }), 403

        return fn(company_id, *args, **kwargs)

    return wrapper


def require_ops_permission(permission_code: str):
    def decorator(fn):
        @wraps(fn)
        def wrapper(company_id, *args, **kwargs):
            user_id = _ops_user_id()

            if not user_id:
                return jsonify({"error": "Authentication required"}), 401

            access = _ops_access_context(company_id)

            if access is None:
                return jsonify({
                    "error": "You do not have access to FinSage Nexus"
                }), 403

            permissions = access.get("permissions")

            current_app.logger.debug(
                f"User {user_id} OPS access for company {company_id}: "
                f"level={access.get('level')} via={access.get('via')} "
                f"role={access.get('role')}"
            )
            current_app.logger.debug(f"Checking permission: {permission_code}")

            # Wildcard (None) = automatic full access for FinSage
            # accounting roles without an explicit configuration.
            if permissions is None or permission_code in permissions:
                return fn(company_id, *args, **kwargs)

            return jsonify({
                "error": "You do not have permission to perform this action",
                "permission": permission_code,
                "required": permission_code,
                "available": sorted(permissions),
                "access_level": access.get("level"),
            }), 403

        return wrapper
    return decorator


# ============================================================
# Vendor portal external users
# ============================================================

def require_vendor_portal_auth(fn):
    @wraps(fn)
    def wrapper(company_id, *args, **kwargs):
        token = (
            request.headers.get("Authorization") or ""
        ).strip()

        if token.lower().startswith("bearer "):
            token = token[7:].strip()

        if not token:
            return jsonify({
                "error": "Vendor portal authentication required."
            }), 401

        schema = db_service.company_schema(company_id)
        token_hash = db_service._ops_portal_token_hash(token)

        row = db_service.fetch_one(
            f"""
            SELECT
                s.id AS session_id,
                u.*
            FROM {schema}.ops_vendor_portal_sessions s
            JOIN {schema}.ops_vendor_portal_users u
            ON u.id = s.portal_user_id
            WHERE s.token_hash = %s
            AND s.revoked_at IS NULL
            AND s.expires_at > NOW()
            AND u.status = 'active'
            LIMIT 1;
            """,
            (token_hash,),
        )

        if not row:
            return jsonify({
                "error": "Vendor portal session has expired."
            }), 401

        g.vendor_portal_user = dict(row)

        return fn(company_id, *args, **kwargs)

    return wrapper


# ============================================================
# Customer portal external users (NEW)
# ============================================================

def require_customer_portal_auth(fn):
    """
    Authenticate a customer portal external user.

    Session token is sent as:
        Authorization: Bearer <token>

    The token is resolved to a portal-user context via
    `customer_portal_service.get_session_context(company_id, token)`,
    which mirrors the vendor-portal session lookup pattern.

    On success, `g.customer_portal_user` is set with at least:

        {
            "id": <portal_user_id>,
            "session_id": <session_id>,
            "customer_id": <customer_id>,
            "company_id": <company_id>,
            "email": <email>,
            "first_name": ...,
            "last_name": ...,
            "permissions": {...},     # contact-level permissions
        }

    A customer can NEVER access another customer's data. The route
    handler must additionally verify that any customer_id / invoice_id /
    quote_id referenced in the request belongs to this `customer_id`.
    The guard also enforces that the session's company_id matches the
    URL company_id, so editing the URL cannot give access to another
    company's portal.
    """
    @wraps(fn)
    def wrapper(company_id, *args, **kwargs):
        # Local import to avoid a circular import at module load time
        # (ops_customer_portal_service imports db_service, which is
        # already imported above).
        from BackEnd.Services.ops_customer_portal_service import (
            customer_portal_service,
        )

        token = (request.headers.get("Authorization") or "").strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            return jsonify({
                "error": "Customer portal authentication required."
            }), 401

        ctx = customer_portal_service.get_session_context(int(company_id), token)
        if not ctx:
            return jsonify({
                "error": "Customer portal session has expired."
            }), 401

        # Defensive: company_id in the URL must match the session's
        # company_id. This prevents a customer from accessing another
        # company's portal by editing the URL.
        if int(ctx["company_id"]) != int(company_id):
            return jsonify({
                "error": "Customer portal session is not valid for this company."
            }), 403

        g.customer_portal_user = ctx
        return fn(company_id, *args, **kwargs)

    return wrapper


# ============================================================
# FinSage ERP accounting hand-off
# ============================================================

def require_finsage_accounting_access(fn):
    @wraps(fn)
    def wrapper(company_id, *args, **kwargs):
        user = getattr(g, "current_user", {}) or {}
        user_id = int(user.get("id") or user.get("user_id") or 0)

        if not user_id:
            return jsonify({"error": "Authentication required"}), 401

        if not db_service.user_has_finsage_accounting_access(company_id, user_id):
            return jsonify({
                "error": "Access denied: Only accountants and administrators with FinSage ERP access can perform asset and lease accounting handovers."
            }), 403

        return fn(company_id, *args, **kwargs)
    return wrapper


# ============================================================
# Token-gated inquiry links (no JWT required)
# ============================================================

def require_inquiry_token_auth(f):
    """
    Token-gated auth for external portal inquiry routes.
    Reads token from X-Inquiry-Token header or ?token= query param.
    Sets flask.g.inquiry and flask.g.inquiry_token.
    No JWT required.
    """
    from functools import wraps
    from flask import request, g, jsonify, current_app

    @wraps(f)
    def decorated(*args, **kwargs):
        token = request.headers.get("X-Inquiry-Token") or request.args.get("token")
        if not token:
            return jsonify({"error": "Inquiry token required"}), 401

        company_id = kwargs.get("company_id")
        if not company_id:
            return jsonify({"error": "Company ID required"}), 400

        from BackEnd.Services.db_service import db_service
        inquiry = db_service.get_ops_inquiry_by_token(int(company_id), token)
        if not inquiry:
            return jsonify({"error": "Invalid or unknown token"}), 401
        if inquiry.get("_expired"):
            return jsonify({"error": "Inquiry link has expired"}), 401

        g.inquiry = inquiry
        g.inquiry_token = token
        return f(*args, **kwargs)
    return decorated
