# ============================================================
# BackEnd/Services/routes/hr_routes.py
#
# HR FLOW — single home for all HR routes.
#
# The HR endpoints used to live in customer_portal_routes.py as a
# "transitional shim". They have been MOVED here (same methods,
# same response shapes) and are now mounted on the INTERNAL OPS
# prefix /api/companies/{id}/ops/hr/... like every other OPS
# blueprint — HR is an internal function, not a customer-facing one,
# so it must not sit under the customer-portal namespace. The
# customer-portal blueprint no longer contains any HR code and the
# frontend hrBase() points at the ops prefix.
#
# Duty split (FinSage Nexus):
#   - HR OFFICE owns every duty relating to HR:
#       employee records (add / edit / archive), leave, attendance.
#   - PAYROLL ADMINISTRATOR owns every duty relating to payroll:
#       payroll runs and employee pay setup (contract / tax / bank).
#
# New duty endpoints (add employee / edit / archive / pay setup) are
# guarded with the new duty permission codes seeded by
# db_service.ensure_hr_payroll_duty_codes(). The moved legacy routes
# keep their original guards, except /hr/attendance/corrections/:id/
# decision which now requires `hr.attendance.manage` (HR Office duty)
# instead of the legacy `attendance.correction.approve` code.
#
# All handlers stay thin: validation, persistence (delegated to the
# existing db_service functions) and hr_events auditing live in
# OpsHRService (ops_hr_service.py). Employee records are therefore
# written exactly as the payroll_employees table requires (NOT NULL
# first_name / last_name / start_date, generated employee_no, unique
# id_number, valid department / position FKs, employment_status CHECK).
# ============================================================

from pathlib import Path

from flask import (
    Blueprint,
    current_app,
    jsonify,
    request,
    g,
    make_response,
    send_file,
)

from BackEnd.Services.auth_middleware import _corsify, require_auth
from BackEnd.Services.ops_auth import (
    require_ops_access,
    require_ops_permission,
)
from BackEnd.Services.ops_access import compute_ops_access
from BackEnd.Services.ops_hr_service import hr_service

hr_duties_bp = Blueprint(
    "hr_duties",
    __name__,
    # Internal OPS prefix, consistent with ops_bp
    # ("/api/companies/<int:company_id>/ops"). Do NOT mount HR under
    # the customer-portal namespace — those routes are guarded by
    # require_auth + require_ops_access (internal OPS users), not by
    # the customer-portal session auth.
    url_prefix="/api/companies/<int:company_id>/ops/hr",
)


# ------------------------------------------------------------
# Helpers
# ------------------------------------------------------------
def _cors_preflight():
    if request.method == "OPTIONS":
        return _corsify(make_response("", 204))
    return None


def _uid():
    user = getattr(g, "current_user", {}) or {}
    return int(user.get("id") or 0)


def _is_manager():
    user = getattr(g, "current_user", {}) or {}
    return user.get("role") in ("manager", "supervisor")


def _is_self_service(company_id):
    """
    True when the signed-in OPS user is a self-service member (no
    FinSage accounting role and no explicit OPS grant). Self-service
    members may only ever act on their OWN employee record: leave is
    requested for themselves and payslips are downloaded for
    themselves, regardless of what the request body / query says.
    """
    access = getattr(g, "ops_access", None) or compute_ops_access(
        company_id, _uid()
    )
    return bool(access and not access.get("is_full"))


def _own_employee_or_error(company_id):
    """
    Resolve the signed-in user's employee record, enforcing it for
    self-service members. Returns (employee, error_response) — exactly
    one of the two is truthy.
    """
    emp = hr_service.get_employee_by_user_id(company_id, _uid())
    if not emp:
        return None, (
            jsonify({
                "error": (
                    "Your user account is not linked to an employee "
                    "record. An administrator must either set your "
                    "user's employee_code to your payroll employee "
                    "number, or make sure the email on your user "
                    "account matches the email on your employee record."
                )
            }),
            403,
        )
    return emp, None


def _audit_meta():
    forwarded = request.headers.get("X-Forwarded-For")
    ip = (forwarded.split(",")[0].strip() if forwarded else request.remote_addr)
    return {
        "ip_address": ip,
        "user_agent": (request.headers.get("User-Agent") or "")[:1000] or None,
    }


def _body():
    return request.get_json(silent=True) or {}


def _error_status(exc):
    """NotFound for missing entities, BadRequest for validation."""
    return 404 if "not found" in str(exc).lower() else 400


def _run(action):
    """Execute a service call, mapping ValueError to HTTP errors."""
    try:
        return action()
    except ValueError as e:
        return jsonify({"error": str(e)}), _error_status(e)


# ============================================================
# SETUP OPTIONS (departments + positions + allowed enum values)
# Used by the HR Office add/edit form and the Payroll Administrator
# pay-setup forms.
# ============================================================

@hr_duties_bp.route("/setup-options", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_permission("hr.employees.view")
def hr_setup_options(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre
    return jsonify(hr_service.list_setup_options(company_id)), 200


# ============================================================
# EMPLOYEE MASTER RECORDS
# Reads moved verbatim from customer_portal_routes.py; the write
# endpoints are the new HR Office duties.
# ============================================================

@hr_duties_bp.route("/employees", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_access
def hr_employees(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    manager_user_id = _uid() if _is_manager() else None

    employees = hr_service.list_employees(
        company_id,
        search=request.args.get("q"),
        department_id=request.args.get("department_id", type=int),
        employment_status=request.args.get("status"),
        manager_user_id=manager_user_id,
        limit=int(request.args.get("limit", 200)),
    )
    return jsonify({"employees": employees}), 200


@hr_duties_bp.route("/employees/<int:employee_id>", methods=["GET", "OPTIONS"])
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


# ------------------------------------------------------------
# HR OFFICE DUTY — ADD EMPLOYEE
# ------------------------------------------------------------

@hr_duties_bp.route("/employees", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("hr.employees.manage")
def hr_create_employee(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.create_employee(
        company_id,
        _body(),
        actor_user_id=_uid(),
        **_audit_meta(),
    ))
    if isinstance(result, tuple):
        return result
    return jsonify({"employee": result}), 201


# ------------------------------------------------------------
# HR OFFICE DUTY — EDIT EMPLOYEE
# ------------------------------------------------------------

@hr_duties_bp.route("/employees/<int:employee_id>", methods=["PATCH", "OPTIONS"])
@require_auth
@require_ops_permission("hr.employees.manage")
def hr_update_employee(company_id, employee_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.update_employee(
        company_id,
        employee_id,
        _body(),
        actor_user_id=_uid(),
        **_audit_meta(),
    ))
    if isinstance(result, tuple):
        return result
    return jsonify({"employee": result}), 200


# ------------------------------------------------------------
# HR OFFICE DUTY — ARCHIVE / RESTORE EMPLOYEE
# ------------------------------------------------------------

@hr_duties_bp.route("/employees/<int:employee_id>/archive", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("hr.employees.manage")
def hr_archive_employee(company_id, employee_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.archive_employee(
        company_id,
        employee_id,
        actor_user_id=_uid(),
        **_audit_meta(),
    ))
    if isinstance(result, tuple):
        return result
    return jsonify({"employee": result}), 200


@hr_duties_bp.route("/employees/<int:employee_id>/restore", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("hr.employees.manage")
def hr_restore_employee(company_id, employee_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.restore_employee(
        company_id,
        employee_id,
        actor_user_id=_uid(),
        **_audit_meta(),
    ))
    if isinstance(result, tuple):
        return result
    return jsonify({"employee": result}), 200


# ============================================================
# LEAVE  (moved verbatim from customer_portal_routes.py)
# ============================================================

@hr_duties_bp.route("/leave-requests", methods=["GET", "POST", "OPTIONS"])
@require_auth
@require_ops_access
def hr_leave_requests(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    user_id = int(user.get("id") or 0)
    self_service = _is_self_service(company_id)

    if request.method == "GET":
        # Resolve the employee record for the current OPS user, if linked.
        emp = hr_service.get_employee_by_user_id(company_id, user_id)
        employee_id = emp["id"] if emp else None
        manager_user_id = user_id if user.get("role") in ("manager", "supervisor") else None

        if self_service:
            # Self-service members only ever see their OWN leave
            # requests: an employee_id query param from them is ignored
            # and the list is forced onto their own employee record.
            # With no employee record the sentinel -1 matches nothing,
            # so the list is empty rather than the whole company's.
            employee_id = int(emp["id"]) if emp else -1
            manager_user_id = None
        else:
            employee_id = (
                request.args.get("employee_id", type=int) or employee_id
            )

        rows = hr_service.list_leave_requests(
            company_id,
            employee_id=employee_id,
            manager_user_id=manager_user_id,
            status=request.args.get("status"),
        )
        return jsonify({"leave_requests": rows}), 200

    body = request.get_json(silent=True) or {}

    if self_service:
        # Self-service members request leave for THEMSELVES only —
        # any employee_id in the body is discarded, never honoured.
        emp, error = _own_employee_or_error(company_id)
        if error is not None:
            return error
        target_employee_id = int(emp["id"])
    else:
        emp = hr_service.get_employee_by_user_id(company_id, user_id)
        if not emp and not body.get("employee_id"):
            return jsonify({
                "error": "Your user account is not linked to an employee record. "
                         "Supply employee_id explicitly.",
            }), 400
        target_employee_id = int(
            body.get("employee_id") or (emp["id"] if emp else 0)
        )

    try:
        row = hr_service.create_leave_request(
            company_id,
            employee_id=target_employee_id,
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


@hr_duties_bp.route("/leave-requests/<int:leave_id>/submit", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_access
def hr_submit_leave(company_id, leave_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}

    if _is_self_service(company_id):
        # The submitted draft must belong to the signed-in employee.
        emp, error = _own_employee_or_error(company_id)
        if error is not None:
            return error
        try:
            row = hr_service.get_leave_request(company_id, leave_id)
        except ValueError as e:
            return jsonify({"error": str(e)}), _error_status(e)
        if not row or int(row.get("employee_id") or 0) != int(emp["id"]):
            return jsonify({"error": "Leave request not found"}), 404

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


# ============================================================
# LEAVE SUPPORTING DOCUMENTS
#
# Proof for leave: sick note (Sick Leave), death certificate or proof
# of the event (Family Responsibility / Compassionate). Employees
# upload from My Self-Service; the HR Office can upload on an
# employee's behalf (scanned paper notes) and downloads everything
# from the approval queue. Self-service members may only touch
# documents of their OWN leave requests.
# ============================================================

@hr_duties_bp.route(
    "/leave-requests/<int:leave_id>/documents",
    methods=["POST", "OPTIONS"],
)
@require_auth
@require_ops_access
def hr_upload_leave_documents(company_id, leave_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    allow_any = not _is_self_service(company_id)

    files = request.files.getlist("files") or request.files.getlist("file")
    if not files:
        return jsonify({"error": "Attach at least one document."}), 400

    audit = _audit_meta()

    try:
        result = hr_service.add_leave_request_documents(
            company_id,
            leave_id,
            files,
            actor_user_id=int(user.get("id") or 0),
            allow_any=allow_any,
            app_root=current_app.root_path,
            ip_address=audit.get("ip_address"),
            user_agent=audit.get("user_agent"),
        )
    except PermissionError as e:
        # Hide the existence of other employees' leave requests.
        return jsonify({"error": str(e)}), 404
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    return jsonify(result), 201


@hr_duties_bp.route(
    "/leave-requests/<int:leave_id>/documents/<doc_id>/download",
    methods=["GET", "OPTIONS"],
)
@require_auth
@require_ops_access
def hr_download_leave_document(company_id, leave_id, doc_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    allow_any = not _is_self_service(company_id)

    try:
        _leave_request, doc = hr_service.resolve_leave_request_document(
            company_id,
            leave_id,
            doc_id,
            user_id=_uid(),
            allow_any=allow_any,
        )
    except PermissionError:
        return jsonify({"error": "Document not found."}), 404
    except ValueError as e:
        return jsonify({"error": str(e)}), 404

    storage_path = str(doc.get("storage_path") or "").strip()
    if not storage_path:
        return jsonify({"error": "Document file is missing."}), 404

    path = (Path(current_app.root_path) / storage_path).resolve()
    root = Path(current_app.root_path).resolve()

    try:
        path.relative_to(root)
    except ValueError:
        return jsonify({"error": "Invalid document path."}), 400

    if not path.exists():
        return jsonify({"error": "Document file is missing."}), 404

    return send_file(
        path,
        mimetype=doc.get("mime_type") or "application/octet-stream",
        as_attachment=True,
        download_name=doc.get("file_name") or path.name,
    )


@hr_duties_bp.route(
    "/leave-requests/<int:leave_id>/documents/<doc_id>",
    methods=["DELETE", "OPTIONS"],
)
@require_auth
@require_ops_access
def hr_delete_leave_document(company_id, leave_id, doc_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user = getattr(g, "current_user", {}) or {}
    allow_any = not _is_self_service(company_id)

    audit = _audit_meta()

    try:
        result = hr_service.delete_leave_request_document(
            company_id,
            leave_id,
            doc_id,
            actor_user_id=int(user.get("id") or 0),
            allow_any=allow_any,
            ip_address=audit.get("ip_address"),
            user_agent=audit.get("user_agent"),
        )
    except PermissionError as e:
        return jsonify({"error": str(e)}), 404
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    return jsonify(result), 200


@hr_duties_bp.route("/leave-requests/<int:leave_id>/decision", methods=["POST", "OPTIONS"])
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


# ============================================================
# ATTENDANCE  (moved verbatim from customer_portal_routes.py;
# the correction decision is now the HR Office duty
# `hr.attendance.manage`)
# ============================================================

@hr_duties_bp.route("/attendance/clock", methods=["POST", "OPTIONS"])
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


@hr_duties_bp.route("/attendance/clock-events", methods=["GET", "OPTIONS"])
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


@hr_duties_bp.route("/attendance/corrections", methods=["POST", "OPTIONS"])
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


@hr_duties_bp.route(
    "/attendance/corrections/<int:correction_id>/decision",
    methods=["POST", "OPTIONS"],
)
@require_auth
@require_ops_permission("hr.attendance.manage")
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
# SELF-SERVICE  (moved verbatim from customer_portal_routes.py)
# ============================================================

@hr_duties_bp.route("/self-service", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_access
def hr_self_service(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    dashboard = hr_service.employee_self_service_dashboard(company_id, _uid())
    if not dashboard.get("ok"):
        return jsonify(dashboard), 403
    return jsonify(dashboard), 200


# ============================================================
# SELF-SERVICE — LEAVE REQUESTER (employee side)
#
# The org-wide leave flow stays on /hr/leave for the internal HR
# Office. These endpoints serve the employee-facing "Request leave"
# page inside My Self-Service: the leave types they may request and
# their own requests only.
# ============================================================

@hr_duties_bp.route("/self-service/leave-types", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_access
def hr_self_service_leave_types(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    emp, error = _own_employee_or_error(company_id)
    if error is not None:
        return error

    return jsonify({
        "leave_types": hr_service.self_service_leave_types(
            company_id, int(emp["id"])
        ),
    }), 200


# ============================================================
# SELF-SERVICE — PAYSLIP ARCHIVE
#
# Payslips are attached automatically each month when the salary
# liability payment (debit salaries payable, credit bank) is posted in
# FinSage Accounting. Employees download their own copies here.
# ============================================================

@hr_duties_bp.route("/self-service/payslips", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_access
def hr_self_service_payslips(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = hr_service.self_service_payslips(company_id, _uid())
    return jsonify(result), 200


@hr_duties_bp.route(
    "/self-service/payslips/<int:file_id>/download",
    methods=["GET", "OPTIONS"],
)
@require_auth
@require_ops_access
def hr_self_service_payslip_download(company_id, file_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    try:
        row = hr_service.self_service_payslip_file(
            company_id, _uid(), file_id
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 404

    storage_path = str(row.get("storage_path") or "").strip()
    if not storage_path:
        return jsonify({"error": "Payslip file is missing."}), 404

    path = (Path(current_app.root_path) / storage_path).resolve()
    root = Path(current_app.root_path).resolve()

    try:
        path.relative_to(root)
    except ValueError:
        return jsonify({"error": "Invalid payslip path."}), 400

    if not path.exists():
        return jsonify({"error": "Payslip file is missing."}), 404

    return send_file(
        path,
        mimetype=row.get("mime_type") or "application/pdf",
        as_attachment=True,
        download_name=row.get("file_name") or path.name,
    )


# ============================================================
# PAYROLL RUNS (with attendance consolidation)
# Moved verbatim from customer_portal_routes.py. These are the
# PAYROLL ADMINISTRATOR duty: the lifecycle permissions below
# (payroll.calculate / submit / approve / post) all match the
# payroll.% wildcard granted to PAYROLL_ADMINISTRATOR by
# db_service.ensure_hr_payroll_duty_codes().
#
# The flow is:
#   1. POST /hr/payroll-runs                -> prepare + consolidate
#   2. POST /hr/payroll-runs/:id/consolidate-> re-run consolidation
#                                               (picks up corrections)
#   3. POST /hr/payroll-runs/:id/calculate  -> db_service.payroll_run_calculate
#   4. POST /hr/payroll-runs/:id/submit     -> db_service.payroll_run_submit
#   5. POST /hr/payroll-runs/:id/approve    -> db_service.payroll_run_approve
#                                               (SOD enforced by OpsHRService)
#   6. POST /hr/payroll-runs/:id/post       -> db_service.payroll_run_post
#                                               (creates the GL journal)
# ============================================================

@hr_duties_bp.route("/payroll-runs", methods=["GET", "POST", "OPTIONS"])
@require_auth
@require_ops_access
def hr_payroll_runs(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    user_id = _uid()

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


@hr_duties_bp.route("/payroll-runs/<int:run_id>", methods=["GET", "OPTIONS"])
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


@hr_duties_bp.route("/payroll-runs/<int:run_id>/consolidate", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_access
def hr_payroll_run_consolidate(company_id, run_id):
    """Re-run clock-event consolidation (picks up corrections)."""
    pre = _cors_preflight()
    if pre is not None:
        return pre

    try:
        result = hr_service.consolidate_clock_events_for_payroll_run(
            company_id, run_id, actor_user_id=_uid()
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    return jsonify(result), 200


@hr_duties_bp.route("/payroll-runs/<int:run_id>/calculate", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.calculate")
def hr_payroll_run_calculate(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre
    try:
        result = hr_service.calculate_payroll_run(
            company_id, run_id, actor_user_id=_uid()
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "result": result}), 200


@hr_duties_bp.route("/payroll-runs/<int:run_id>/submit", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.submit")
def hr_payroll_run_submit(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre
    try:
        result = hr_service.submit_payroll_run(
            company_id, run_id, actor_user_id=_uid()
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "result": result}), 200


@hr_duties_bp.route("/payroll-runs/<int:run_id>/approve", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.approve")
def hr_payroll_run_approve(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre
    try:
        result = hr_service.approve_payroll_run(
            company_id, run_id, actor_user_id=_uid()
        )
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "result": result}), 200


@hr_duties_bp.route("/payroll-runs/<int:run_id>/post", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.post")
def hr_payroll_run_post(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre
    try:
        result = hr_service.post_payroll_run(
            company_id, run_id, actor_user_id=_uid()
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "result": result}), 200


# ============================================================
# PAYROLL ADMINISTRATOR WORKSPACE (round 4)
#
# Read-only readers for the upgraded /hr/payroll page:
#   - workspace overview (tiles, cycle strip, pending approvals)
#   - Payroll Exception Centre (live pre-approval checks)
#   - payslip generation data
#   - statutory / deduction summary + bank payment schedule
#
# SEGREGATION OF DUTIES: everything below is VIEW-only and gated by
# payroll.runs.view / payroll.payslips / payroll.reports. Mutating
# the run lifecycle stays in the routes above — payroll.approve and
# payroll.post are granted ONLY to FINANCE_MANAGER / CFO (see the
# duty-code seeding in db_service.ensure_company_ops), so the
# Payroll Administrator can prepare and calculate payroll but can
# never approve it or authorise payment.
# ============================================================

@hr_duties_bp.route("/payroll/workspace", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.runs.view")
def hr_payroll_workspace(company_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.payroll_workspace_overview(company_id))
    if isinstance(result, tuple):
        return result
    return jsonify({"workspace": result}), 200


@hr_duties_bp.route("/payroll-runs/<int:run_id>/exceptions", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.exceptions")
def hr_payroll_run_exceptions(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.payroll_run_exceptions(company_id, run_id))
    if isinstance(result, tuple):
        return result
    return jsonify({"exceptions_report": result}), 200


@hr_duties_bp.route("/payroll-runs/<int:run_id>/payslips", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.payslips")
def hr_payroll_run_payslips(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.payroll_run_payslips(company_id, run_id))
    if isinstance(result, tuple):
        return result
    return jsonify({"payslips_report": result}), 200


@hr_duties_bp.route("/payroll-runs/<int:run_id>/statutory", methods=["GET", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.reports")
def hr_payroll_run_statutory(company_id, run_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.payroll_run_statutory(company_id, run_id))
    if isinstance(result, tuple):
        return result
    return jsonify({"statutory_report": result}), 200


# ============================================================
# PAYROLL ADMINISTRATOR DUTY — EMPLOYEE PAY SETUP
# (pay setup / tax profile / bank account). Guarded by
# payroll.setup.manage, NOT by any hr.* permission: the payroll
# administrator maintains payroll data on employees created by the
# HR Office.
# ============================================================

@hr_duties_bp.route("/employees/<int:employee_id>/pay-setup", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.setup.manage")
def hr_employee_pay_setup(company_id, employee_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.save_pay_setup(
        company_id,
        employee_id,
        _body(),
        actor_user_id=_uid(),
        **_audit_meta(),
    ))
    if isinstance(result, tuple):
        return result
    return jsonify({"pay_setup": result}), 200


@hr_duties_bp.route("/employees/<int:employee_id>/tax-profile", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.setup.manage")
def hr_employee_tax_profile(company_id, employee_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.save_tax_profile(
        company_id,
        employee_id,
        _body(),
        actor_user_id=_uid(),
        **_audit_meta(),
    ))
    if isinstance(result, tuple):
        return result
    return jsonify({"tax_profile": result}), 200


@hr_duties_bp.route("/employees/<int:employee_id>/bank-account", methods=["POST", "OPTIONS"])
@require_auth
@require_ops_permission("payroll.setup.manage")
def hr_employee_bank_account(company_id, employee_id):
    pre = _cors_preflight()
    if pre is not None:
        return pre

    result = _run(lambda: hr_service.save_bank_account(
        company_id,
        employee_id,
        _body(),
        actor_user_id=_uid(),
        **_audit_meta(),
    ))
    if isinstance(result, tuple):
        return result
    return jsonify({"bank_account": result}), 200
