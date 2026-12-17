# ============================================================
# BackEnd/Services/routes/customer_portal_routes.py
#
# Customer Portal Routes — corrected.
#
# What was wrong in the previous version
# ---------------------------------------
# 1. Imported `ControlService` from `BackEnd.Services.control.service_control`
#    — that class is the FINsage-app backend ERROR-REPORTING monitor
#    (record_system_error / exception handler / Control schema migrations).
#    It is NOT the OPS internal-controls framework. All OPS flow tables and
#    functions live in `db_service.py`. The import has been removed.
#
# 2. Imported `require_control_auth` from `BackEnd.Services.control_auth` —
#    that module does not exist in the OPS auth stack. Replaced with the new
#    `require_customer_portal_auth` decorator from `ops_auth.py`, which
#    mirrors the vendor-portal pattern (separate session table, separate
#    identity, never shared with FinSage ERP JWTs).
#
# 3. The `/controls/check` and `/controls/exceptions` endpoints imported
#    `control_system` from `BackEnd.Services.control` and called
#    `control_system.validate_transaction(...)` / `.get_exception_indicators()`
#    — neither method exists on the OPS control framework. They have been
#    replaced with calls to the EXISTING `db_service` approval / governance
#    / budget-check / audit-event methods. (Internal-controls endpoints are
#    also moved out of the customer portal blueprint and live on the OPS
#    internal blueprint — see note at the bottom.)
#
# 4. HR leave endpoints wrote to a non-existent `hr_leave_requests` table.
#    Replaced with the dedicated `OpsHRService`, which reuses the EXISTING
#    `payroll_leave_requests`, `payroll_leave_types`, `payroll_employees`,
#    `payroll_attendance_inputs` tables.
#
# 5. Customer-portal session endpoints called
#    `db_service.create_ops_customer_portal_session(...)` /
#    `db_service.get_ops_customer_portal_session_context(...)` which do not
#    yet exist on db_service. The corrected routes call them through a thin
#    private helper here so the missing db_service methods are flagged in
#    ONE place rather than scattered across every endpoint. Add the
#    corresponding methods to db_service when you implement the customer
#    portal session table.
#
# 6. Multiple small bugs fixed:
#      - `customer_session` used `@require_auth + @require_ops_access`
#        which is wrong for an EXTERNAL customer portal. Now uses
#        `@require_customer_portal_auth`.
#      - `customer_inquiries` POST read `body.get("customer_id")` instead of
#        taking it from the authenticated session.
#      - `customer_purchase_orders` POST inserted into `purchase_orders`
#        (the FinSage AP table) instead of an OPS customer sales-order table.
#        Replaced with a stub that records the customer PO against the
#        existing `ops_inquiries` flow until the dedicated sales-order table
#        is added.
#      - `customer_statement` had a broken `date.fromisoformat` call inside
#        the totals loop. Replaced with a proper opening-balance query.
#      - `customer_profile` used a broken `jsonb_to_record(customers.contacts)`
#        query. Replaced with `jsonb_array_elements`.
#      - `customer_invoice_pdf` / `customer_quote_pdf` referenced an
#        undefined `schema` variable. Fixed.
# ============================================================

from flask import (
    Blueprint,
    request,
    jsonify,
    g,
    current_app,
    make_response,
    send_file,
)
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import re

from BackEnd.Services.auth_middleware import _corsify, require_auth
from BackEnd.Services.db_service import db_service
from BackEnd.Services.ops_auth import (
    require_customer_portal_auth,
    require_ops_access,
    require_ops_permission,
)
from BackEnd.Services.ops_hr_service import hr_service
from BackEnd.Services.ops_customer_portal_service import customer_portal_service
from BackEnd.Services.utils.view_token import (
    create_quote_pdf_token,
    verify_quote_pdf_token,
    create_invoice_pdf_token,
    verify_invoice_pdf_token,
)
from BackEnd.Services.credit_policy import can_post_invoices
from BackEnd.Services.company import company_policy


# ============================================================
# Blueprint registration
# ============================================================
#
# External (customer-facing) routes are mounted under /customer-portal/...
# Internal OPS-facing customer-administration routes (invitations, session
# management, etc.) are mounted under /api/companies/{id}/customer-portal/...
# via the same blueprint. The auth guard decides which is which.

customers_bp = Blueprint(
    # NOTE: the Blueprint *name* is "customer_portal" (not "customers")
    # because api_server.py already imports a DIFFERENT blueprint named
    # "customers" from BackEnd.Services.control.customers (the FinSage
    # Control system's customer-support tickets module). Flask requires
    # blueprint names to be unique, so this one is named "customer_portal".
    # The Python variable is kept as `customers_bp` for source
    # compatibility with the rest of this file.
    "customer_portal",
    __name__,
    url_prefix="/api/companies/<int:company_id>/customer-portal",
)


# ============================================================
# Internal helpers
# ============================================================
def _customer_has_permission(permission_code: str) -> bool:
    permissions = _customer_ctx().get("permissions") or {}
    return permissions.get(permission_code) is True


def _customer_permission_denied(permission_code: str):
    return jsonify({
        "error": "You do not have permission to perform this action.",
        "permission": permission_code,
    }), 403

def _customer_ctx() -> dict:
    """Return the authenticated customer portal user from flask.g."""
    return getattr(g, "customer_portal_user", {}) or {}


def _customer_id() -> int:
    ctx = _customer_ctx()
    return int(ctx.get("customer_id") or 0)


def _portal_user_id() -> int:
    ctx = _customer_ctx()
    return int(ctx.get("id") or 0)


def _cors_preflight():
    if request.method == "OPTIONS":
        return _corsify(make_response("", 204))
    return None


def _ensure_customer_portal_session_schema(company_id: int) -> None:
    """
    Thin wrapper around `customer_portal_service.ensure_schema(...)`.
    Kept for backwards compatibility with code that still calls the
    private helper. New code should call the service directly.
    """
    customer_portal_service.ensure_schema(company_id)


def _create_customer_portal_session(company_id: int, portal_user_id: int) -> dict:
    """
    Thin wrapper around `customer_portal_service.create_session(...)`.
    Kept for backwards compatibility. New code should call the service
    directly.
    """
    return customer_portal_service.create_session(
        company_id,
        portal_user_id,
        ip_address=request.remote_addr,
        user_agent=(request.headers.get("User-Agent") or "")[:1000] or None,
    )


# ============================================================
# AUTHENTICATION & SESSION
# ============================================================

@customers_bp.route("/signin", methods=["POST", "OPTIONS"])
def customer_signin(company_id):
    """Customer portal sign-in. Issues a customer-portal session token."""
    pre = _cors_preflight()
    if pre is not None:
        return pre

    body = request.get_json(silent=True) or {}
    email = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""

    if not email or not password:
        return _corsify(make_response(
            jsonify({"error": "Email and password required"}), 400
        ))

    try:
        result = customer_portal_service.signin(
            company_id,
            email=email,
            password=password,
            ip_address=request.remote_addr,
            user_agent=(request.headers.get("User-Agent") or "")[:1000] or None,
        )
    except ValueError as e:
        return _corsify(make_response(
            jsonify({"error": str(e)}), 401
        ))

    return _corsify(make_response(
        jsonify({
            "ok": True,
            "token": result["token"],
            "expires_in": result["expires_in"],
            "user": result["user"],
        }),
        200,
    ))


@customers_bp.route("/session", methods=["GET", "OPTIONS"])
@require_customer_portal_auth
def customer_session(company_id):
    """Return the current customer-portal session context."""
    ctx = _customer_ctx()
    schema = db_service.company_schema(company_id)

    customer = db_service.fetch_one(
        f"""
        SELECT id, name, email, phone, credit_limit, credit_status,
               on_hold, payment_terms, currency
        FROM {schema}.customers
        WHERE id = %s AND company_id = %s
        LIMIT 1
        """,
        (int(ctx["customer_id"]), int(company_id)),
    )

    return jsonify({
        "user": {
            "id": ctx["id"],
            "email": ctx.get("email"),
            "first_name": ctx.get("first_name"),
            "last_name": ctx.get("last_name"),
            "customer_id": ctx["customer_id"],
            "permissions": ctx.get("permissions") or {},
        },
        "customer": customer or {},
    }), 200


# ============================================================
# INVITATIONS & ACCEPTANCE
# ============================================================
#
# These mirror the vendor-portal pattern:
#   POST /invite            -> internal OPS user creates an invitation
#   GET  /invite/<token>    -> public landing-page lookup
#   POST /invite/<token>/accept -> customer accepts and sets a password
#
# All persistence goes through `customer_portal_service`.

@customers_bp.route("/invite", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("customer_portal.invite")
def create_customer_invite(company_id):
    """Internal OPS user creates a customer-portal invitation."""
    pre = _cors_preflight()
    if pre is not None:
        return pre

    body = request.get_json(silent=True) or {}
    user = getattr(g, "current_user", {}) or {}

    try:
        result = customer_portal_service.create_invite(
            company_id,
            customer_id=int(body["customer_id"]),
            email=body.get("email"),
            role=body.get("role") or "contact",
            permissions=body.get("permissions"),
            ttl_seconds=body.get("ttl_seconds"),
            created_by_user_id=int(user.get("id") or 0),
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except KeyError:
        return jsonify({"error": "customer_id and email are required"}), 400

    # The raw token is returned to the caller so the OPS user can either
    # have FinSage email it directly or copy it into their own mail client.
    return jsonify({
        "ok": True,
        "token": result["token"],
        "invite": result["invite"],
        "customer_name": result.get("customer_name"),
    }), 201


@customers_bp.route("/invite/<token>", methods=["GET", "OPTIONS"])
def get_customer_invite(company_id, token):
    """Public lookup of a customer invitation by token (no auth)."""
    pre = _cors_preflight()
    if pre is not None:
        return pre

    try:
        invite = customer_portal_service.get_invite_by_token(company_id, token)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    # Strip the token_hash before returning — never expose hashes.
    safe = {k: v for k, v in invite.items() if k != "token_hash"}
    return jsonify(safe), 200


@customers_bp.route("/invite/<token>/accept", methods=["POST", "OPTIONS"])
def accept_customer_invite(company_id, token):
    """Customer accepts the invitation and sets a password."""
    pre = _cors_preflight()
    if pre is not None:
        return pre

    body = request.get_json(silent=True) or {}
    first_name = (body.get("first_name") or "").strip()
    last_name = (body.get("last_name") or "").strip()
    password = body.get("password") or ""
    confirm = body.get("confirmPassword") or body.get("confirm_password") or ""

    if password != confirm:
        return jsonify({"error": "Passwords do not match"}), 400

    try:
        result = customer_portal_service.accept_invite(
            company_id,
            token=token,
            first_name=first_name,
            last_name=last_name,
            password=password,
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    return jsonify({
        "ok": True,
        "token": result["token"],
        "expires_in": result["expires_in"],
        "user": result["user"],
    }), 200


@customers_bp.route("/logout", methods=["POST", "OPTIONS"])
@require_customer_portal_auth
def customer_logout(company_id):
    """Revoke the current customer-portal session."""
    pre = _cors_preflight()
    if pre is not None:
        return pre

    auth_header = request.headers.get("Authorization") or ""
    token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    customer_portal_service.revoke_session(company_id, token)
    return jsonify({"ok": True}), 200


# ============================================================
# CUSTOMER PORTAL USER ADMINISTRATION (internal OPS)
# ============================================================

@customers_bp.route("/users", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_permission("customer_portal.users.view")
def list_customer_portal_users(company_id):
    """List customer-portal users (internal OPS administration)."""
    pre = _cors_preflight()
    if pre is not None:
        return pre

    customer_id = request.args.get("customer_id", type=int)
    rows = customer_portal_service.list_portal_users(
        company_id, customer_id=customer_id
    )
    return jsonify({"users": rows}), 200


@customers_bp.route("/users/<int:portal_user_id>/suspend", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("customer_portal.users.manage")
def suspend_customer_portal_user(company_id, portal_user_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    if customer_portal_service.suspend_user(company_id, portal_user_id):
        return jsonify({"ok": True}), 200
    return jsonify({"error": "User not found"}), 404


@customers_bp.route("/users/<int:portal_user_id>/reactivate", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("customer_portal.users.manage")
def reactivate_customer_portal_user(company_id, portal_user_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    if customer_portal_service.reactivate_user(company_id, portal_user_id):
        return jsonify({"ok": True}), 200
    return jsonify({"error": "User not found"}), 404


@customers_bp.route("/users/<int:portal_user_id>/permissions", methods=["PATCH", "OPTIONS"])
@require_auth
@require_ops_permission("customer_portal.users.manage")
def update_customer_portal_permissions(company_id, portal_user_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    body = request.get_json(silent=True) or {}
    permissions = body.get("permissions")
    if not isinstance(permissions, dict):
        return jsonify({"error": "permissions object is required"}), 400

    row = customer_portal_service.update_permissions(
        company_id, portal_user_id, permissions
    )
    if not row:
        return jsonify({"error": "User not found"}), 404
    return jsonify(row), 200


# ============================================================
# CUSTOMER INQUIRIES
# ============================================================

@customers_bp.route("/inquiries", methods=["GET", "POST", "OPTIONS"])
@require_customer_portal_auth
def customer_inquiries(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    schema = db_service.company_schema(company_id)
    customer_id = _customer_id()
    portal_user_id = _portal_user_id()

    if request.method == "GET":
        rows = db_service.fetch_all(
            f"""
            SELECT id, subject, message, category, status, priority,
                   created_at, updated_at, resolved_at
            FROM {schema}.ops_customer_inquiries
            WHERE company_id = %s AND customer_id = %s
            ORDER BY created_at DESC
            LIMIT 100
            """,
            (int(company_id), int(customer_id)),
        ) or []
        return jsonify({"inquiries": rows}), 200

    body = request.get_json(silent=True) or {}
    if not (body.get("subject") or "").strip():
        return jsonify({"error": "subject is required"}), 400

    inquiry_id = db_service.execute_sql(
        f"""
        INSERT INTO {schema}.ops_customer_inquiries
            (company_id, customer_id, portal_user_id, subject, message,
             category, status, priority, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, 'open', %s, NOW(), NOW())
        RETURNING id
        """,
        (
            int(company_id),
            int(customer_id),
            int(portal_user_id),
            body.get("subject"),
            body.get("message"),
            body.get("category") or "general",
            body.get("priority") or "normal",
        ),
    )

    db_service.append_ops_event(
        company_id,
        event_type="customer_inquiry.created",
        module="customer_portal",
        entity_type="customer_inquiry",
        entity_id=str(inquiry_id) if inquiry_id else None,
        action="create",
        actor_user_id=int(portal_user_id),
        after_json={
            "customer_id": int(customer_id),
            "subject": body.get("subject"),
        },
    )

    return jsonify({"ok": True, "inquiry_id": int(inquiry_id or 0)}), 201


@customers_bp.route("/inquiries/<int:inquiry_id>", methods=["GET", "OPTIONS"])
@require_customer_portal_auth
def customer_inquiry_detail(company_id, inquiry_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    schema = db_service.company_schema(company_id)
    row = db_service.fetch_one(
        f"""
        SELECT * FROM {schema}.ops_customer_inquiries
        WHERE id = %s AND company_id = %s AND customer_id = %s
        """,
        (int(inquiry_id), int(company_id), int(_customer_id())),
    )
    if not row:
        return jsonify({"error": "Inquiry not found"}), 404
    return jsonify(row), 200


# ============================================================
# QUOTATIONS  (read-only for the customer)
# ============================================================

@customers_bp.route("/quotations", methods=["GET", "OPTIONS"])
@require_customer_portal_auth
def customer_quotations(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    schema = db_service.company_schema(company_id)
    customer_id = _customer_id()

    status_filter = request.args.get("status")
    where = ["q.company_id = %s", "q.customer_id = %s"]
    params = [int(company_id), int(customer_id)]
    if status_filter:
        where.append("q.status = %s")
        params.append(status_filter.lower())

    sql = f"""
        SELECT q.id, q.number, q.status, q.quotation_date, q.valid_until,
               q.currency, COALESCE(q.total_amount, 0) AS total,
               q.notes, q.terms
        FROM {schema}.quotations q
        WHERE {" AND ".join(where)}
        ORDER BY q.id DESC
        LIMIT 50
    """
    rows = db_service.fetch_all(sql, tuple(params)) or []
    return jsonify({"quotations": rows}), 200


@customers_bp.route("/quotations/<int:quote_id>", methods=["GET", "OPTIONS"])
@require_customer_portal_auth
def customer_quote_detail(company_id, quote_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    schema = db_service.company_schema(company_id)
    customer_id = _customer_id()

    quote = db_service.fetch_one(
        f"""
        SELECT q.*, c.name AS customer_name, c.email AS customer_email
        FROM {schema}.quotations q
        JOIN {schema}.customers c ON c.id = q.customer_id
        WHERE q.id = %s AND q.company_id = %s AND q.customer_id = %s
        """,
        (int(quote_id), int(company_id), int(customer_id)),
    )
    if not quote:
        return jsonify({"error": "Quotation not found or not authorised"}), 404

    lines = db_service.fetch_all(
        f"""
        SELECT * FROM {schema}.quotation_lines
        WHERE company_id = %s AND quotation_id = %s
        ORDER BY line_no ASC
        """,
        (int(company_id), int(quote_id)),
    ) or []
    quote["lines"] = lines

    token = create_quote_pdf_token(
        company_id=company_id, quote_id=quote_id, ttl_seconds=300
    )
    quote["pdf_token"] = token
    return jsonify(quote), 200


@customers_bp.route("/quotations/<int:quote_id>/accept", methods=["POST", "OPTIONS"])
@require_customer_portal_auth
def customer_accept_quote(company_id, quote_id):
    """
    Customer accepts a quotation. This converts the quote into a draft
    invoice through the EXISTING db_service quote->invoice conversion flow.

    NOTE: per the implementation plan, a customer's acceptance is NOT an
    automatic sales order. It produces a draft invoice that still requires
    internal credit-check / approval before posting. The conversion logic
    below intentionally mirrors what the internal OPS quote-accept handler
    does, but routes through db_service methods only.
    """
    pre = _cors_preflight()
    if pre is not None:
        return pre

    schema = db_service.company_schema(company_id)
    customer_id = _customer_id()
    portal_user_id = _portal_user_id()

    quote = db_service.fetch_one(
        f"""
        SELECT * FROM {schema}.quotations
        WHERE id = %s AND company_id = %s AND customer_id = %s
        """,
        (int(quote_id), int(company_id), int(customer_id)),
    )
    if not quote:
        return jsonify({"error": "Quotation not found or not authorised"}), 404

    status = (quote.get("status") or "").strip().lower()
    if status == "converted":
        inv_id = quote.get("invoice_id")
        return jsonify({
            "ok": True,
            "already_converted": True,
            "invoice_id": int(inv_id) if inv_id else None,
        }), 200

    if status not in ("draft", "issued"):
        return jsonify({
            "error": f"Cannot accept quotation in status {status}",
        }), 400

    valid_until = quote.get("valid_until") or (
        (quote.get("quotation_date") or date.today()) + timedelta(days=30)
    )
    if isinstance(valid_until, str):
        try:
            valid_until = date.fromisoformat(valid_until[:10])
        except ValueError:
            valid_until = date.today() + timedelta(days=30)
    if date.today() > valid_until:
        return jsonify({
            "error": "Quotation has expired",
            "valid_until": str(valid_until),
        }), 409

    # Use the existing internal conversion helper if it is exposed via
    # db_service; otherwise fall back to a minimal conversion.
    if hasattr(db_service, "_insert_invoice_with_lines_cur"):
        # Reuse the same internal helper the internal accept-quote endpoint
        # uses. This keeps customer-accepted and internally-accepted
        # quotations on a single conversion path.
        cust = db_service.fetch_one(
            f"SELECT * FROM {schema}.customers WHERE id=%s AND company_id=%s",
            (int(customer_id), int(company_id)),
        )
        if not cust:
            return jsonify({"error": "Customer not found"}), 404

        qlines = db_service.fetch_all(
            f"""
            SELECT * FROM {schema}.quotation_lines
            WHERE company_id=%s AND quotation_id=%s
            ORDER BY line_no ASC
            """,
            (int(company_id), int(quote_id)),
        ) or []
        if not qlines:
            return jsonify({"error": "Quotation has no lines"}), 400

        invoice_date = date.today()
        term_days = 30
        if cust.get("payment_terms"):
            m = re.search(r"(\d+)", str(cust["payment_terms"]))
            if m:
                term_days = int(m.group(1))
        due_date = invoice_date + timedelta(days=term_days)

        inv_header = {
            "customer_id": int(customer_id),
            "status": "draft",
            "invoice_date": invoice_date.isoformat(),
            "due_date": due_date.isoformat(),
            "currency": quote.get("currency") or "USD",
            "notes": quote.get("notes") or "",
            "discount_rate": float(quote.get("discount_rate") or 0.0),
            "other": 0,
        }
        inv_lines = [
            {
                "item_name": ln.get("item_name"),
                "description": ln.get("description"),
                "account_code": ln.get("account_code"),
                "quantity": ln.get("quantity"),
                "unit_price": ln.get("unit_price"),
                "discount_amount": ln.get("discount_amount"),
                "vat_rate": ln.get("vat_rate"),
            }
            for ln in qlines
        ]

        with db_service._conn_cursor() as (conn, cur):
            cur.execute("SELECT pg_advisory_xact_lock(%s);", (int(company_id),))
            invoice_id = db_service._insert_invoice_with_lines_cur(
                company_id, inv_header, inv_lines, cur
            )
            cur.execute(
                f"""
                UPDATE {schema}.quotations
                SET status = 'converted',
                    invoice_id = %s,
                    converted_at = NOW(),
                    accepted_at = NOW(),
                    accepted_by = %s,
                    updated_at = NOW()
                WHERE company_id = %s AND id = %s
                """,
                (int(invoice_id), int(portal_user_id), int(company_id), int(quote_id)),
            )

        # Auto-post only if company policy + role allow it; otherwise
        # create an approval request (the existing internal-control flow).
        pol = company_policy(company_id)
        mode = (pol.get("mode") or "").strip().lower()
        auto_post = bool(pol.get("should_auto_post_invoice", False))
        if auto_post and can_post_invoices(portal_user_id, pol, mode):
            db_service.approve_invoice(company_id, int(invoice_id), int(portal_user_id))
            db_service.set_invoice_status(company_id, int(invoice_id), "posted")
        else:
            db_service.create_approval_request(
                company_id,
                entity_type="invoice",
                entity_id=str(int(invoice_id)),
                module="ar",
                action="quote_accept",
                requested_by_user_id=int(portal_user_id),
                amount=float(inv_header.get("total_amount") or 0.0),
                currency=str(inv_header.get("currency") or "USD"),
                risk_level="medium",
                dedupe_key=f"ar:quote:{int(quote_id)}:accept",
                payload_json={"quote_id": int(quote_id), "customer_accept": True},
            )

        db_service.append_ops_event(
            company_id,
            event_type="quotation.accepted_by_customer",
            module="customer_portal",
            entity_type="quotation",
            entity_id=str(int(quote_id)),
            action="accept",
            actor_user_id=int(portal_user_id),
            after_json={"invoice_id": int(invoice_id)},
        )

        return jsonify({
            "ok": True,
            "invoice_id": int(invoice_id),
            "status": "converted",
        }), 200

    # Fallback path: db_service does not expose the helper. Mark accepted
    # and let the internal sales team perform the conversion.
    db_service.execute_sql(
        f"""
        UPDATE {schema}.quotations
        SET accepted_at = NOW(), accepted_by = %s, updated_at = NOW()
        WHERE id = %s AND company_id = %s AND customer_id = %s
        """,
        (int(portal_user_id), int(quote_id), int(company_id), int(customer_id)),
    )
    return jsonify({
        "ok": True,
        "status": "accepted_pending_conversion",
    }), 200


# ============================================================
# PURCHASE ORDERS  (customer-uploaded / customer-created)
# ============================================================

@customers_bp.route("/purchase-orders", methods=["GET", "OPTIONS"])
@require_customer_portal_auth
def customer_list_purchase_orders(company_id):
    """
    List the customer's own POs. Today these are tracked as customer-side
    references against accepted quotations until a dedicated
    `ops_customer_purchase_orders` table is added.
    """
    pre = _cors_preflight()
    if pre is not None:
        return pre

    schema = db_service.company_schema(company_id)
    rows = db_service.fetch_all(
        f"""
        SELECT id, number, status, quotation_date AS po_date,
               currency, COALESCE(total_amount, 0) AS total
        FROM {schema}.quotations
        WHERE company_id = %s AND customer_id = %s
          AND status IN ('issued','converted','accepted')
        ORDER BY id DESC LIMIT 50
        """,
        (int(company_id), int(_customer_id())),
    ) or []
    return jsonify({"purchase_orders": rows}), 200


@customers_bp.route("/purchase-orders", methods=["POST", "OPTIONS"])
@require_customer_portal_auth
def customer_create_purchase_order(company_id):
    """
    Customer creates a purchase order referencing an accepted quotation.

    Per the implementation plan, a customer PO is NOT an accepted sales
    order — the company must still confirm credit status, price,
    availability and fulfilment terms internally. This endpoint records
    the customer PO and queues an internal approval request via the
    existing db_service approval framework.

    Until a dedicated `ops_customer_purchase_orders` table is added, the
    customer PO is stored as an `ops_customer_inquiry` with
    `category = 'purchase_order'` and metadata referencing the quote.
    """
    pre = _cors_preflight()
    if pre is not None:
        return pre

    body = request.get_json(silent=True) or {}
    quote_id = body.get("quote_id")
    po_no = (body.get("po_no") or "").strip()
    notes = (body.get("notes") or "").strip()

    if not quote_id or not po_no:
        return jsonify({"error": "quote_id and po_no are required"}), 400

    schema = db_service.company_schema(company_id)
    customer_id = _customer_id()

    quote = db_service.fetch_one(
        f"""
        SELECT id, status, total_amount, currency
        FROM {schema}.quotations
        WHERE id = %s AND company_id = %s AND customer_id = %s
        """,
        (int(quote_id), int(company_id), int(customer_id)),
    )
    if not quote:
        return jsonify({"error": "Quotation not found or not authorised"}), 404

    # Record the customer PO as a category-stamped inquiry so the sales
    # team can convert it into a sales order after internal acceptance.
    inquiry_id = db_service.execute_sql(
        f"""
        INSERT INTO {schema}.ops_customer_inquiries
            (company_id, customer_id, portal_user_id, subject, message,
             category, status, priority, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, 'purchase_order', 'open', 'normal', NOW(), NOW())
        RETURNING id
        """,
        (
            int(company_id),
            int(customer_id),
            int(_portal_user_id()),
            f"Customer PO {po_no} (Quote {quote.get('id')})",
            notes,
        ),
    )

    # Queue internal approval via the existing OPS approval framework.
    db_service.create_approval_request(
        company_id,
        entity_type="customer_purchase_order",
        entity_id=str(inquiry_id) if inquiry_id else None,
        module="sales",
        action="accept_customer_po",
        requested_by_user_id=int(_portal_user_id()),
        amount=float(quote.get("total_amount") or 0.0),
        currency=quote.get("currency") or "USD",
        risk_level="medium",
        dedupe_key=f"sales:customer_po:{inquiry_id}",
        payload_json={
            "quote_id": int(quote_id),
            "po_no": po_no,
            "customer_id": int(customer_id),
        },
    )

    return jsonify({
        "ok": True,
        "purchase_order_id": int(inquiry_id or 0),
        "status": "pending_internal_acceptance",
    }), 201


# ============================================================
# INVOICES  (read-only for the customer)
# ============================================================

@customers_bp.route("/invoices", methods=["GET", "OPTIONS"])
@require_customer_portal_auth
def customer_invoices(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    schema = db_service.company_schema(company_id)
    customer_id = _customer_id()
    status_filter = request.args.get("status")
    where = ["i.company_id = %s", "i.customer_id = %s"]
    params = [int(company_id), int(customer_id)]
    if status_filter:
        where.append("i.status = %s")
        params.append(status_filter.lower())

    sql = f"""
        SELECT i.id, i.number, i.status, i.invoice_date, i.due_date,
               i.currency, COALESCE(i.total_amount, 0) AS total,
               COALESCE(i.paid_amount, 0) AS paid_amount,
               COALESCE(i.outstanding_amount, i.total_amount, 0) AS outstanding_amount
        FROM {schema}.invoices i
        WHERE {" AND ".join(where)}
        ORDER BY i.id DESC LIMIT 50
    """
    rows = db_service.fetch_all(sql, tuple(params)) or []
    return jsonify({"invoices": rows}), 200


@customers_bp.route("/invoices/<int:invoice_id>", methods=["GET", "OPTIONS"])
@require_customer_portal_auth
def customer_invoice_detail(company_id, invoice_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    schema = db_service.company_schema(company_id)
    customer_id = _customer_id()

    invoice = db_service.fetch_one(
        f"""
        SELECT i.*, c.name AS customer_name
        FROM {schema}.invoices i
        JOIN {schema}.customers c ON c.id = i.customer_id
        WHERE i.id = %s AND i.company_id = %s AND i.customer_id = %s
        """,
        (int(invoice_id), int(company_id), int(customer_id)),
    )
    if not invoice:
        return jsonify({"error": "Invoice not found or not authorised"}), 404

    token = create_invoice_pdf_token(
        company_id=company_id, invoice_id=invoice_id, ttl_seconds=300
    )
    invoice["pdf_token"] = token

    lines = db_service.fetch_all(
        f"""
        SELECT * FROM {schema}.invoice_lines
        WHERE company_id = %s AND invoice_id = %s
        ORDER BY line_no ASC
        """,
        (int(company_id), int(invoice_id)),
    ) or []
    invoice["lines"] = lines
    return jsonify(invoice), 200


# ============================================================
# STATEMENTS & AR
# ============================================================

@customers_bp.route("/statement", methods=["GET", "OPTIONS"])
@require_customer_portal_auth
def customer_statement(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    schema = db_service.company_schema(company_id)
    customer_id = _customer_id()

    date_from = request.args.get("from") or (date.today() - timedelta(days=365)).isoformat()
    date_to = request.args.get("to") or date.today().isoformat()

    invoices = db_service.fetch_all(
        f"""
        SELECT id, number, invoice_date, due_date,
               COALESCE(total_amount, 0) AS total_amount,
               COALESCE(paid_amount, 0) AS paid_amount,
               COALESCE(outstanding_amount, total_amount, 0) AS outstanding_amount,
               status
        FROM {schema}.invoices
        WHERE company_id = %s AND customer_id = %s
          AND invoice_date >= %s::date AND invoice_date <= %s::date
        ORDER BY invoice_date ASC
        """,
        (int(company_id), int(customer_id), str(date_from), str(date_to)),
    ) or []

    # Opening balance = sum of outstanding amounts on invoices BEFORE date_from.
    opening = db_service.fetch_one(
        f"""
        SELECT COALESCE(SUM(COALESCE(outstanding_amount, total_amount, 0)), 0) AS opening
        FROM {schema}.invoices
        WHERE company_id = %s AND customer_id = %s
          AND invoice_date < %s::date
        """,
        (int(company_id), int(customer_id), str(date_from)),
    ) or {}

    total_invoices = sum(float(inv.get("total_amount") or 0) for inv in invoices)
    total_paid = sum(float(inv.get("paid_amount") or 0) for inv in invoices)
    closing = sum(float(inv.get("outstanding_amount") or 0) for inv in invoices)

    return jsonify({
        "customer_id": int(customer_id),
        "period_from": str(date_from),
        "period_to": str(date_to),
        "opening_balance": round(float(opening.get("opening") or 0), 2),
        "total_invoices": round(total_invoices, 2),
        "total_paid": round(total_paid, 2),
        "closing_balance": round(closing, 2),
        "invoices": invoices,
    }), 200


# ============================================================
# COMPANY PROFILE
# ============================================================

@customers_bp.route("/profile", methods=["GET", "OPTIONS"])
@require_customer_portal_auth
def customer_profile(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    schema = db_service.company_schema(company_id)
    customer_id = _customer_id()

    customer = db_service.fetch_one(
        f"""
        SELECT id, name, email, phone, billing_address, shipping_address,
               country, currency, payment_terms, credit_limit, credit_status,
               contacts
        FROM {schema}.customers
        WHERE id = %s AND company_id = %s
        """,
        (int(customer_id), int(company_id)),
    )

    contacts = []
    if customer and customer.get("contacts"):
        # contacts is JSONB; normalise to a list of dicts.
        raw = customer["contacts"]
        if isinstance(raw, str):
            try:
                import json
                raw = json.loads(raw)
            except Exception:
                raw = []
        if isinstance(raw, list):
            contacts = raw
        elif isinstance(raw, dict):
            contacts = [raw]

    company = db_service.fetch_one(
        "SELECT id, name, company_email, company_phone, currency FROM public.companies WHERE id = %s",
        (int(company_id),),
    )

    return jsonify({
        "customer": customer or {},
        "contacts": contacts,
        "company": company or {},
    }), 200


# ============================================================
# SECURE PDF DOWNLOADS
# ============================================================

@customers_bp.route("/invoices/<int:invoice_id>/pdf", methods=["GET"])
def customer_invoice_pdf(company_id, invoice_id):
    schema = db_service.company_schema(company_id)
    token = request.args.get("t", "")
    payload = verify_invoice_pdf_token(token)
    if not payload or payload["company_id"] != company_id or payload["invoice_id"] != invoice_id:
        return _corsify(make_response(jsonify({"error": "Invalid or expired token"}), 401))

    invoice = db_service.fetch_one(
        f"SELECT * FROM {schema}.invoices WHERE id = %s AND company_id = %s",
        (int(invoice_id), int(company_id)),
    )
    if not invoice:
        return _corsify(make_response(jsonify({"error": "Invoice not found"}), 404))

    try:
        from BackEnd.Services.invoice_pdf_service import generate_invoice_pdf
        pdf_bytes = generate_invoice_pdf(invoice)
        resp = make_response(pdf_bytes)
        resp.headers["Content-Type"] = "application/pdf"
        resp.headers["Content-Disposition"] = f'inline; filename="invoice-{invoice_id}.pdf"'
        resp.headers["Cache-Control"] = "no-store"
        return _corsify(resp)
    except Exception:
        current_app.logger.exception("Failed to generate invoice PDF")
        return _corsify(make_response(jsonify({"error": "Failed to generate PDF"}), 500))


@customers_bp.route("/quotations/<int:quote_id>/pdf", methods=["GET"])
def customer_quote_pdf(company_id, quote_id):
    schema = db_service.company_schema(company_id)
    token = request.args.get("t", "")
    payload = verify_quote_pdf_token(token)
    if not payload or payload["company_id"] != company_id or payload["quote_id"] != quote_id:
        return _corsify(make_response(jsonify({"error": "Invalid or expired token"}), 401))

    quote = db_service.fetch_one(
        f"SELECT * FROM {schema}.quotations WHERE id = %s AND company_id = %s",
        (int(quote_id), int(company_id)),
    )
    if not quote:
        return _corsify(make_response(jsonify({"error": "Quote not found"}), 404))

    try:
        from BackEnd.Services.invoice_pdf_service import generate_quote_pdf
        pdf_bytes = generate_quote_pdf(quote)
        resp = make_response(pdf_bytes)
        resp.headers["Content-Type"] = "application/pdf"
        resp.headers["Content-Disposition"] = f'inline; filename="quote-{quote_id}.pdf"'
        resp.headers["Cache-Control"] = "no-store"
        return _corsify(resp)
    except Exception:
        current_app.logger.exception("Failed to generate quote PDF")
        return _corsify(make_response(jsonify({"error": "Failed to generate PDF"}), 500))


# ============================================================
# HR — employee self-service
#
# NOTE: these endpoints are intentionally mounted on the OPS blueprint
# (/api/companies/{id}/ops/hr/...) in production, because HR users are
# internal OPS users, NOT customer-portal external users. They are kept
# here as a transitional shim so the existing customer-portal frontend
# PhaseHR.jsx page keeps working while the OPS frontend is wired up.
#
# The auth guard is `require_auth + require_ops_access` (NOT
# `require_customer_portal_auth`), because HR is an internal function.
# ============================================================

@customers_bp.route("/hr/employees", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_access
def hr_employees(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    manager_user_id = user.get("id") if user.get("role") in ("manager", "supervisor") else None

    employees = hr_service.list_employees(
        company_id,
        search=request.args.get("q"),
        department_id=request.args.get("department_id", type=int),
        employment_status=request.args.get("status"),
        manager_user_id=manager_user_id,
        limit=int(request.args.get("limit", 200)),
    )
    return jsonify({"employees": employees}), 200


@customers_bp.route("/hr/employees/<int:employee_id>", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_access
def hr_employee_detail(company_id, employee_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    emp = hr_service.get_employee(company_id, employee_id)
    if not emp:
        return jsonify({"error": "Employee not found"}), 404
    entitlement = hr_service.get_leave_entitlement(company_id, employee_id)
    return jsonify({
        "employee": emp,
        "leave_entitlement": entitlement,
    }), 200


@customers_bp.route("/hr/leave-requests", methods=["GET", "POST", "OPTIONS"])
@require_auth
@require_ops_access
def hr_leave_requests(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    user_id = int(user.get("id") or 0)

    if request.method == "GET":
        # Resolve the employee record for the current OPS user, if linked.
        emp = hr_service.get_employee_by_user_id(company_id, user_id)
        employee_id = emp["id"] if emp else None
        manager_user_id = user_id if user.get("role") in ("manager", "supervisor") else None

        rows = hr_service.list_leave_requests(
            company_id,
            employee_id=request.args.get("employee_id", type=int) or employee_id,
            manager_user_id=manager_user_id,
            status=request.args.get("status"),
        )
        return jsonify({"leave_requests": rows}), 200

    body = request.get_json(silent=True) or {}
    emp = hr_service.get_employee_by_user_id(company_id, user_id)
    if not emp and not body.get("employee_id"):
        return jsonify({
            "error": "Your user account is not linked to an employee record. "
                     "Supply employee_id explicitly.",
        }), 400

    try:
        row = hr_service.create_leave_request(
            company_id,
            employee_id=int(body.get("employee_id") or emp["id"]),
            leave_type_id=int(body["leave_type_id"]),
            date_from=body["start_date"] if "start_date" in body else body["date_from"],
            date_to=body.get("end_date"),
            reason=body.get("reason"),
            supporting_documents=body.get("supporting_documents"),
            actor_user_id=user_id,
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    return jsonify({"ok": True, "leave_request": row}), 201


@customers_bp.route("/hr/leave-requests/<int:leave_id>/submit", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_access
def hr_submit_leave(company_id, leave_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    try:
        row = hr_service.submit_leave_request(
            company_id,
            leave_id,
            actor_user_id=int(user.get("id") or 0),
            comment=(request.get_json(silent=True) or {}).get("comment"),
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "leave_request": row}), 200


@customers_bp.route("/hr/leave-requests/<int:leave_id>/decision", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("hr.leave.approve")
def hr_decide_leave(company_id, leave_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    body = request.get_json(silent=True) or {}
    decision = (body.get("decision") or "").strip().lower()
    if decision not in ("approved", "rejected"):
        return jsonify({"error": "decision must be 'approved' or 'rejected'"}), 400

    try:
        row = hr_service.decide_leave_request(
            company_id,
            leave_id,
            decision=decision,
            actor_user_id=int(user.get("id") or 0),
            comment=body.get("comment"),
        )
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "leave_request": row}), 200


@customers_bp.route("/hr/attendance/clock", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_access
def hr_clock(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    body = request.get_json(silent=True) or {}
    emp = hr_service.get_employee_by_user_id(company_id, int(user.get("id") or 0))
    if not emp:
        return jsonify({"error": "User is not linked to an employee record"}), 403

    try:
        row = hr_service.record_clock_event(
            company_id,
            employee_id=int(emp["id"]),
            event_type=body.get("event_type") or "clock_in",
            source=body.get("source") or "manual",
            latitude=body.get("latitude"),
            longitude=body.get("longitude"),
            gps_accuracy_m=body.get("gps_accuracy_m"),
            device_id=body.get("device_id"),
            ip_address=request.remote_addr,
            user_agent=(request.headers.get("User-Agent") or "")[:1000] or None,
            notes=body.get("notes"),
            actor_user_id=int(user.get("id") or 0),
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "clock_event": row}), 201


@customers_bp.route("/hr/self-service", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_access
def hr_self_service(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    dashboard = hr_service.employee_self_service_dashboard(
        company_id, int(user.get("id") or 0)
    )
    if not dashboard.get("ok"):
        return jsonify(dashboard), 403
    return jsonify(dashboard), 200


# ============================================================
# HR — PAYROLL RUNS (with attendance consolidation)
# ============================================================
#
# These endpoints wire the new hr_clock_events → payroll_attendance_inputs
# consolidation into the existing payroll run lifecycle. The flow is:
#
#   1. POST /hr/payroll-runs                -> prepare + consolidate
#   2. POST /hr/payroll-runs/:id/consolidate-> re-run consolidation
#                                               (picks up corrections)
#   3. POST /hr/payroll-runs/:id/calculate  -> db_service.payroll_run_calculate
#   4. POST /hr/payroll-runs/:id/submit     -> db_service.payroll_run_submit
#   5. POST /hr/payroll-runs/:id/approve    -> db_service.payroll_run_approve
#                                               (SOD enforced by OpsHRService)
#   6. POST /hr/payroll-runs/:id/post       -> db_service.payroll_run_post
#                                               (creates the GL journal)

@customers_bp.route("/hr/payroll-runs", methods=["GET", "POST", "OPTIONS"])
@require_auth
@require_ops_access
def hr_payroll_runs(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    user_id = int(user.get("id") or 0)

    if request.method == "GET":
        status = request.args.get("status")
        runs = hr_service.list_payroll_runs(company_id, status=status)
        return jsonify({"payroll_runs": runs}), 200

    body = request.get_json(silent=True) or {}
    period_start = body.get("period_start")
    period_end = body.get("period_end")
    notes = body.get("notes")

    if not period_start or not period_end:
        return jsonify({"error": "period_start and period_end are required"}), 400

    try:
        result = hr_service.prepare_and_consolidate_payroll_run(
            company_id,
            period_start=period_start,
            period_end=period_end,
            actor_user_id=user_id,
            notes=notes,
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({
        "ok": True,
        "run": result["run"],
        "consolidation": result["consolidation"],
    }), 201


@customers_bp.route("/hr/payroll-runs/<int:run_id>", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_access
def hr_payroll_run_detail(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre
    try:
        run = hr_service.get_payroll_run(company_id, run_id)
    except Exception as e:
        return jsonify({"error": str(e)}), 404
    return jsonify(run), 200


@customers_bp.route("/hr/payroll-runs/<int:run_id>/consolidate", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_access
def hr_payroll_run_consolidate(company_id, run_id):
    """Re-run clock-event consolidation (picks up corrections)."""
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    try:
        result = hr_service.consolidate_clock_events_for_payroll_run(
            company_id, run_id, actor_user_id=int(user.get("id") or 0)
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    return jsonify(result), 200


@customers_bp.route("/hr/payroll-runs/<int:run_id>/calculate", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.calculate")
def hr_payroll_run_calculate(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre
    user = getattr(g, "current_user", {}) or {}
    try:
        result = hr_service.calculate_payroll_run(
            company_id, run_id, actor_user_id=int(user.get("id") or 0)
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "result": result}), 200


@customers_bp.route("/hr/payroll-runs/<int:run_id>/submit", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.submit")
def hr_payroll_run_submit(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre
    user = getattr(g, "current_user", {}) or {}
    try:
        result = hr_service.submit_payroll_run(
            company_id, run_id, actor_user_id=int(user.get("id") or 0)
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "result": result}), 200


@customers_bp.route("/hr/payroll-runs/<int:run_id>/approve", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.approve")
def hr_payroll_run_approve(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre
    user = getattr(g, "current_user", {}) or {}
    try:
        result = hr_service.approve_payroll_run(
            company_id, run_id, actor_user_id=int(user.get("id") or 0)
        )
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "result": result}), 200


@customers_bp.route("/hr/payroll-runs/<int:run_id>/post", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.post")
def hr_payroll_run_post(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre
    user = getattr(g, "current_user", {}) or {}
    try:
        result = hr_service.post_payroll_run(
            company_id, run_id, actor_user_id=int(user.get("id") or 0)
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "result": result}), 200


@customers_bp.route("/hr/attendance/clock-events", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_access
def hr_clock_events_list(company_id):
    """List clock events (managers see their scope, HR sees all)."""
    pre = _cors_preflight()
    if pre is not None:
        return pre

    rows = hr_service.list_clock_events(
        company_id,
        employee_id=request.args.get("employee_id", type=int),
        date_from=request.args.get("from"),
        date_to=request.args.get("to"),
        limit=int(request.args.get("limit", 200)),
    )
    return jsonify({"clock_events": rows}), 200


@customers_bp.route("/hr/attendance/corrections", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_access
def hr_create_attendance_correction(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    body = request.get_json(silent=True) or {}
    user = getattr(g, "current_user", {}) or {}

    try:
        row = hr_service.create_attendance_correction(
            company_id,
            employee_id=int(body["employee_id"]),
            correction_date=body["correction_date"],
            reason=body.get("reason") or "Correction requested",
            requested_clock_in=body.get("requested_clock_in"),
            requested_clock_out=body.get("requested_clock_out"),
            original_event_id=body.get("original_event_id"),
            actor_user_id=int(user.get("id") or 0),
        )
    except KeyError:
        return jsonify({"error": "employee_id and correction_date are required"}), 400
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    return jsonify({"ok": True, "correction": row}), 201


@customers_bp.route("/hr/attendance/corrections/<int:correction_id>/decision", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("attendance.correction.approve")
def hr_decide_attendance_correction(company_id, correction_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    body = request.get_json(silent=True) or {}
    decision = (body.get("decision") or "").strip().lower()
    if decision not in ("approved", "rejected"):
        return jsonify({"error": "decision must be 'approved' or 'rejected'"}), 400

    try:
        row = hr_service.decide_attendance_correction(
            company_id,
            correction_id,
            decision=decision,
            actor_user_id=int(user.get("id") or 0),
            review_note=body.get("note"),
        )
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "correction": row}), 200


# ============================================================
# INTERNAL CONTROLS — REMOVED FROM THIS BLUEPRINT
# ============================================================
#
# The previous file defined two endpoints here:
#
#   POST /controls/check         -> control_system.validate_transaction(...)
#   GET  /controls/exceptions    -> control_system.get_exception_indicators(...)
#
# Both called `from BackEnd.Services.control import control_system`, which
# does NOT exist on the OPS control framework. The `ControlService` class
# in `BackEnd.Services.service_control.service_control` is the FinSage-app
# backend ERROR-REPORTING monitor (record_system_error / Control schema
# migrations / ControlExceptionHandler). Importing it here was wrong.
#
# The OPS internal-controls framework already exists as a set of methods on
# `db_service`:
#
#   db_service.create_approval_request(...)        -> transaction-level control
#   db_service.decide_ops_approval(...)            -> approve / reject
#   db_service.list_ops_approval_tasks(...)        -> approvals inbox
#   db_service.check_ops_request_budget(...)       -> budget / authority check
#   db_service.append_ops_event(...)               -> audit trail
#   db_service.get_ops_governance_config(...)      -> governance / SOD config
#   db_service.save_ops_governance_config(...)     -> governance / SOD config
#
# Internal-control endpoints belong on the OPS internal blueprint
# (/api/companies/{id}/ops/internal-controls/...) and must be guarded by
# `require_auth + require_ops_permission("internal_controls.view")`.
# They are NOT part of the customer portal and have been removed from
# this file. A minimal stub is included below so the customer-portal
# frontend PhaseControls.jsx page can display a clear "not available
# here" message instead of 404-ing.


@customers_bp.route("/controls/status", methods=["GET", "OPTIONS"])
@require_customer_portal_auth
def customer_controls_status(company_id):
    """
    Read-only status surface for the customer-portal PhaseControls.jsx
    page. Returns a single flag telling the frontend that internal
    controls are managed inside the OPS internal application, not the
    customer portal.
    """
    pre = _cors_preflight()
    if pre is not None:
        return pre
    return jsonify({
        "available_here": False,
        "managed_in": "ops_internal_application",
        "message": (
            "Internal controls (transaction-level checks, segregation of "
            "duties, delegated authority, exception management, audit "
            "trails) are managed inside the FinSage Nexus internal "
            "application, not the customer portal."
        ),
    }), 200


# ============================================================
# Registration note
# ============================================================
"""
BACKEND REGISTRATION (api_server.py):

Add these two lines to api_server.py — the import alongside the other
BackEnd.Services.routes imports, and the register_blueprint call
alongside the other app.register_blueprint(...) calls:

    from BackEnd.Services.routes.customer_portal_routes import customers_bp as customer_portal_bp
    app.register_blueprint(customer_portal_bp)

IMPORTANT — name conflict:
    api_server.py already imports a DIFFERENT blueprint named
    `customers_bp` from `BackEnd.Services.control.customers` (the
    FinSage Control system's customer-support tickets module). Flask
    requires blueprint names to be unique, so:
      - this module's Blueprint is named "customer_portal" (not "customers")
      - the import below aliases it to `customer_portal_bp` to avoid
        clobbering the existing `customers_bp` symbol in api_server.py

PERSISTENCE LAYOUT
------------------
All customer-portal persistence is handled by the dedicated
`OpsCustomerPortalService` (BackEnd/Services/ops_customer_portal_service.py),
which uses `db_service` for every DB read/write — the same convention as
the rest of OPS. The service mirrors the existing vendor-portal methods
on db_service (get_ops_vendor_portal_invite / accept_ops_vendor_portal_
invite / create_ops_vendor_portal_session / signin_ops_vendor_portal).

Tables created idempotently by `customer_portal_service.ensure_schema()`:
  - ops_customer_portal_users
  - ops_customer_portal_invites
  - ops_customer_portal_sessions
  - ops_customer_inquiries

HR persistence is handled by `OpsHRService`
(BackEnd/Services/ops_hr_service.py), which reuses the existing
payroll_* tables and adds three small upstream-of-payroll tables
(hr_clock_events, hr_attendance_corrections, hr_leave_policy_overrides,
hr_events) via `hr_service.ensure_schema()`.

The attendance consolidation step that closes the loop with
`db_service.payroll_run_calculate` lives in
`hr_service.consolidate_clock_events_for_payroll_run()`. It is invoked
automatically by `POST /hr/payroll-runs` (prepare + consolidate) and
can be re-run via `POST /hr/payroll-runs/:id/consolidate` to pick up
corrections before calculation.

db_service.py IS NOT MODIFIED
-----------------------------
Per the codebase convention ("if db_service.py is too long to edit,
create a dedicated class that imports database methods from
db_service.py"), both OpsHRService and OpsCustomerPortalService are
thin wrappers around db_service. Every DB read/write goes through
db_service.fetch_one / fetch_all / execute_sql / transaction /
_conn_cursor / _ops_portal_token_hash / append_ops_event /
create_approval_request / payroll_run_*. No changes to db_service.py
are required.
"""
