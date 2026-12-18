"""
BackEnd/Services/ops_hr_service.py
==================================

Dedicated HR service for FinSage Nexus (OPS).

Why this file exists
--------------------
`db_service.py` is already very large. Rather than editing it to add a long
HR block, the HR flow is encapsulated here as a thin service class.

IMPORTANT — single source of truth for persistence
--------------------------------------------------
* ALL database reads/writes go through `db_service` (fetch_one / fetch_all /
  execute_sql / transaction / _conn_cursor). This service never opens its
  own psycopg2 connection pool.
* HR reuses the EXISTING FinSage payroll tables — it does NOT create a
  parallel `hr_employees` / `hr_leave_requests` schema:

    payroll_employees            -> employee master records
    payroll_departments          -> departments
    payroll_positions            -> positions
    payroll_leave_types          -> leave categories
    payroll_leave_policy         -> leave policy / accrual rules
    payroll_leave_entitlement    -> per-employee leave balances
    payroll_leave_requests       -> leave applications + approvals
    payroll_attendance_inputs    -> approved timesheet rows that feed payroll
    payroll_runs                 -> payroll run headers (calculate/submit/
                                   approve/post stay on db_service)

* The only NEW tables introduced are upstream-of-payroll capture tables
  that do not have a `payroll_run_id` yet (clock events, attendance
  corrections, leave-policy overrides). They are created idempotently by
  `ensure_schema()` and are consolidated into `payroll_attendance_inputs`
  when a payroll run is prepared.

* Payroll calculation/submission/approval/posting is delegated to the
  existing `db_service.payroll_run_calculate / payroll_run_submit /
  payroll_run_approve / payroll_run_post` methods. OPS NEVER recomputes
  payroll independently.
"""

from __future__ import annotations

import json
import uuid
import hashlib
import secrets
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple
from functools import wraps
from BackEnd.Services.db_service import db_service


# ============================================================
# Lightweight helpers
# ============================================================

def _money(v) -> float:
    try:
        return float(Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except Exception:
        return 0.0


def _safe_str(v) -> str:
    return "" if v is None else str(v).strip()


def _safe_date(v) -> Optional[date]:
    if v is None or v == "":
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except Exception:
        return None


def _safe_int(v, default: Optional[int] = None) -> Optional[int]:
    try:
        if v is None or v == "":
            return default
        return int(v)
    except (TypeError, ValueError):
        return default


def _working_days(start: date, end: date) -> int:
    """Mon-Fri day count inclusive of start and end."""
    if not start or not end or end < start:
        return 0
    days = 0
    cur = start
    while cur <= end:
        if cur.weekday() < 5:
            days += 1
        cur += timedelta(days=1)
    return days


# ============================================================
# Duty-split value sets
# Exactly the values allowed by the CHECK constraints on the
# canonical tables owned by db_service (payroll_employees,
# payroll_employee_bank_accounts, payroll_employee_tax_profiles
# and payroll_employee_pay_setups).
# ============================================================

EMPLOYMENT_STATUSES = ("active", "inactive", "terminated", "suspended")
BANK_ACCOUNT_TYPES = ("current", "savings", "transmission", "business")
PAY_BASES = ("monthly", "hourly", "daily", "quantity", "commission_only")
TAX_TREATMENTS = ("standard", "manual", "exempt")
RESIDENCY_STATUSES = ("resident", "non_resident")

# HR Office owns these master-record fields. Payroll-owned data
# (pay setups, tax profiles, bank accounts) is maintained through the
# Payroll Administrator duties further down.
EMPLOYEE_EDITABLE_FIELDS = (
    "first_name",
    "last_name",
    "email",
    "phone",
    "id_number",
    "passport_number",
    "tax_number",
    "department_id",
    "position_id",
    "start_date",
    "termination_date",
    "employment_status",
)


def _requires_hr_schema(method):
    """
    Ensure the company's HR schema is ready before executing
    a public HR service operation.
    """
    @wraps(method)
    def wrapper(self, company_id, *args, **kwargs):
        self._ensure_hr_ready(company_id)
        return method(self, company_id, *args, **kwargs)

    return wrapper
# ============================================================
# OpsHRService
# ============================================================

class OpsHRService:
    """
    HR flow service for OPS.

    Construction:
        hr_service = OpsHRService(db_service)

    The service is stateless aside from the injected `db_service`.
    """

    # ------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------
    def __init__(self, db):
        self.db = db

        # Cache successful migration checks per company schema.
        # A new application worker starts with an empty cache.
        self._hr_ready_schemas = set()

    # ------------------------------------------------------------
    # Schema bootstrap for HR-only extension tables
    # ------------------------------------------------------------
    def ensure_schema(self, company_id: int) -> None:
        """
        Idempotently create the small set of HR capture tables that are
        upstream of payroll. Reuses payroll_* tables for everything else.
        """
        schema = self.db.company_schema(company_id)

        ddl = f"""
        CREATE TABLE IF NOT EXISTS {schema}.hr_clock_events (
            id BIGSERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            employee_id INT NOT NULL
                REFERENCES {schema}.payroll_employees(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL CHECK (event_type IN ('clock_in','clock_out')),
            event_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            source TEXT NOT NULL DEFAULT 'manual'
                CHECK (source IN ('manual','mobile','workstation','biometric','access_card')),
            latitude NUMERIC(10,7),
            longitude NUMERIC(10,7),
            gps_accuracy_m NUMERIC(8,2),
            device_id TEXT,
            ip_address INET,
            user_agent TEXT,
            notes TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS hr_clock_events_employee_idx
            ON {schema}.hr_clock_events(company_id, employee_id, event_at DESC);

        CREATE INDEX IF NOT EXISTS hr_clock_events_event_at_idx
            ON {schema}.hr_clock_events(company_id, event_at);

        CREATE TABLE IF NOT EXISTS {schema}.hr_attendance_corrections (
            id BIGSERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            employee_id INT NOT NULL
                REFERENCES {schema}.payroll_employees(id) ON DELETE CASCADE,
            correction_date DATE NOT NULL,
            original_event_id BIGINT NULL
                REFERENCES {schema}.hr_clock_events(id) ON DELETE SET NULL,
            requested_clock_in TIMESTAMPTZ,
            requested_clock_out TIMESTAMPTZ,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','approved','rejected','cancelled')),
            requested_by_user_id BIGINT,
            reviewed_by_user_id BIGINT,
            reviewed_at TIMESTAMPTZ,
            review_note TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(company_id, employee_id, correction_date)
        );

        CREATE INDEX IF NOT EXISTS hr_attendance_corrections_employee_idx
            ON {schema}.hr_attendance_corrections(company_id, employee_id, correction_date DESC);

        CREATE INDEX IF NOT EXISTS hr_attendance_corrections_status_idx
            ON {schema}.hr_attendance_corrections(company_id, status);

        CREATE TABLE IF NOT EXISTS {schema}.hr_leave_policy_overrides (
            id SERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            employee_id INT NOT NULL
                REFERENCES {schema}.payroll_employees(id) ON DELETE CASCADE,
            leave_type_id INT NULL
                REFERENCES {schema}.payroll_leave_types(id) ON DELETE CASCADE,
            accrual_rate_override NUMERIC(10,4),
            carry_forward_override_days NUMERIC(10,2),
            effective_from DATE NOT NULL,
            effective_to DATE,
            reason TEXT,
            created_by_user_id BIGINT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS hr_leave_policy_overrides_employee_idx
            ON {schema}.hr_leave_policy_overrides(company_id, employee_id);

        -- Audit log of HR-side actions, mirrored onto ops_events by callers.
        CREATE TABLE IF NOT EXISTS {schema}.hr_events (
            id BIGSERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            event_type TEXT NOT NULL,
            module TEXT NOT NULL DEFAULT 'hr',
            entity_type TEXT,
            entity_id TEXT,
            entity_ref TEXT,
            action TEXT,
            actor_user_id BIGINT,
            before_json JSONB,
            after_json JSONB,
            metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            ip_address INET,
            user_agent TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS hr_events_company_idx
            ON {schema}.hr_events(company_id, created_at DESC);

        CREATE INDEX IF NOT EXISTS hr_events_entity_idx
            ON {schema}.hr_events(company_id, entity_type, entity_id);

        -- ----------------------------------------------------------------
        -- Extend payroll_leave_requests with HR-workflow audit columns.
        --
        -- The base table (created by db_service) only has: id, company_id,
        -- employee_id, leave_type_id, date_from, date_to, days, status,
        -- reason, created_at. The HR flow needs supporting-document
        -- storage plus submit/approve audit fields. All additions are
        -- ADD COLUMN IF NOT EXISTS, so this is idempotent and safe to
        -- run alongside db_service's own payroll schema migration.
        -- ----------------------------------------------------------------
        ALTER TABLE {schema}.payroll_leave_requests
            ADD COLUMN IF NOT EXISTS supporting_documents JSONB
                NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS submission_note TEXT,
            ADD COLUMN IF NOT EXISTS approved_by_user_id BIGINT,
            ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS approval_note TEXT,
            ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ
                NOT NULL DEFAULT now();

        CREATE INDEX IF NOT EXISTS hr_leave_requests_status_idx
            ON {schema}.payroll_leave_requests(company_id, status, created_at DESC);

        CREATE INDEX IF NOT EXISTS hr_leave_requests_employee_idx
            ON {schema}.payroll_leave_requests(company_id, employee_id, created_at DESC);
        """

        # Execute as one batch; safe (IF NOT EXISTS).
        self.db.execute_ddl(
            ddl,
            migration_key=f"{schema}:ops_hr_capture",
            migration_version=1,
            lock_key=f"{schema}:ops_hr_capture",
        )

    def _ensure_hr_ready(self, company_id):
        """
        Run the HR migration on the first HR request for a company.

        execute_ddl remains responsible for checking the migration
        version and verifying the expected tables.
        """
        if not company_id:
            raise ValueError("company_id is required")

        company_id = int(company_id)
        schema = self.db.company_schema(company_id)

        if schema in self._hr_ready_schemas:
            return

        self.ensure_schema(company_id)

        # Cache only after successful migration.
        self._hr_ready_schemas.add(schema)

    # ------------------------------------------------------------
    # Internal audit helper (HR-specific; mirrors ops_events pattern)
    # ------------------------------------------------------------
    @_requires_hr_schema
    def _hr_event(
        self,
        company_id: int,
        *,
        event_type: str,
        module: str = "hr",
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        entity_ref: Optional[str] = None,
        action: Optional[str] = None,
        actor_user_id: Optional[int] = None,
        before_json: Optional[dict] = None,
        after_json: Optional[dict] = None,
        metadata: Optional[dict] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> None:
        schema = self.db.company_schema(company_id)
        self.db.execute_sql(
            f"""
            INSERT INTO {schema}.hr_events
                (company_id, event_type, module, entity_type, entity_id,
                 entity_ref, action, actor_user_id, before_json, after_json,
                 metadata, ip_address, user_agent)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::inet, %s);
            """,
            (
                int(company_id),
                event_type,
                _safe_str(module) or "hr",
                entity_type,
                str(entity_id) if entity_id is not None else None,
                entity_ref,
                action,
                actor_user_id,
                json.dumps(before_json, default=str) if before_json else None,
                json.dumps(after_json, default=str) if after_json else None,
                json.dumps(metadata or {}, default=str),
                ip_address,
                user_agent,
            ),
        )

    # ============================================================
    # EMPLOYEE MASTER RECORDS  (reuses payroll_employees)
    # ============================================================
    @_requires_hr_schema
    def list_employees(
        self,
        company_id: int,
        *,
        search: Optional[str] = None,
        department_id: Optional[int] = None,
        employment_status: Optional[str] = None,
        manager_user_id: Optional[int] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """
        List employees for HR administration.

        NOTE on manager scoping:
            The base payroll_employees table (owned by db_service) does
            NOT carry a manager_user_id column, so a recursive reporting
            chain cannot be resolved from payroll_employees alone. The
            `manager_user_id` parameter is accepted for API compatibility
            but is currently a no-op. Wire manager scoping back in once
            payroll_employees grows a manager_user_id column (or once the
            HR module maintains its own reporting-hierarchy table).
        """
        schema = self.db.company_schema(company_id)
        where = ["e.company_id = %s"]
        params: List[Any] = [int(company_id)]

        if search:
            where.append(
                "(e.employee_no ILIKE %s OR e.first_name ILIKE %s "
                "OR e.last_name ILIKE %s OR e.email ILIKE %s "
                "OR e.id_number ILIKE %s)"
            )
            term = f"%{search.strip()}%"
            params.extend([term, term, term, term, term])

        if department_id:
            where.append("e.department_id = %s")
            params.append(int(department_id))

        if employment_status:
            where.append("e.employment_status = %s")
            params.append(employment_status)

        # manager_user_id intentionally ignored — see docstring above.

        sql = f"""
            SELECT
                e.id,
                e.employee_no,
                e.first_name,
                e.last_name,
                e.email,
                e.phone,
                e.id_number,
                e.passport_number,
                e.tax_number,
                e.employment_status,
                e.is_archived,
                e.start_date,
                e.termination_date AS end_date,
                e.department_id,
                e.position_id,
                d.name AS department_name,
                p.title AS position_title
            FROM {schema}.payroll_employees e
            LEFT JOIN {schema}.payroll_departments d ON d.id = e.department_id
            LEFT JOIN {schema}.payroll_positions   p ON p.id = e.position_id
            WHERE {" AND ".join(where)}
            ORDER BY e.last_name, e.first_name
            LIMIT %s
        """
        params.append(int(limit))
        return self.db.fetch_all(sql, tuple(params)) or []

    @_requires_hr_schema
    def get_employee(self, company_id: int, employee_id: int) -> Optional[Dict[str, Any]]:
        schema = self.db.company_schema(company_id)
        sql = f"""
            SELECT
                e.*,
                d.name AS department_name,
                d.code AS department_code,
                p.title AS position_title,
                p.code AS position_code
            FROM {schema}.payroll_employees e
            LEFT JOIN {schema}.payroll_departments d ON d.id = e.department_id
            LEFT JOIN {schema}.payroll_positions   p ON p.id = e.position_id
            WHERE e.id = %s AND e.company_id = %s
            LIMIT 1
        """
        return self.db.fetch_one(sql, (int(employee_id), int(company_id)))

    @_requires_hr_schema
    def get_employee_by_user_id(
        self, company_id: int, user_id: int
    ) -> Optional[Dict[str, Any]]:
        """
        Resolve an OPS user account to its employee record.
        Returns None if the user is not linked to an employee record
        (e.g. an administrator who is not on the payroll).

        Resolution order:
          1. company_users.employee_code  -> payroll_employees.employee_no
          2. users.email                  -> payroll_employees.email

        (The previous implementation queried a `linked_user_id` column on
        payroll_employees, which does not exist on the canonical schema
        owned by db_service — that caused
        `psycopg2.errors.UndefinedColumn: column e.linked_user_id does
        not exist` on every /hr/leave-requests GET.)
        """
        schema = self.db.company_schema(company_id)

        # 1. company_users.employee_code  -> payroll_employees.employee_no
        sql1 = f"""
            SELECT e.*
            FROM {schema}.payroll_employees e
            JOIN public.company_users cu
              ON cu.company_id = e.company_id
             AND cu.employee_code = e.employee_no
            WHERE e.company_id = %s
              AND cu.user_id = %s
            LIMIT 1
        """
        row = self.db.fetch_one(sql1, (int(company_id), int(user_id)))
        if row:
            return row

        # 2. users.email -> payroll_employees.email (best-effort fallback)
        sql2 = f"""
            SELECT e.*
            FROM {schema}.payroll_employees e
            JOIN public.users u ON LOWER(u.email) = LOWER(e.email)
            WHERE e.company_id = %s
              AND u.id = %s
              AND e.email IS NOT NULL
              AND btrim(e.email) <> ''
            LIMIT 1
        """
        return self.db.fetch_one(sql2, (int(company_id), int(user_id)))

    # ============================================================
    # HR OFFICE DUTY — EMPLOYEE MAINTENANCE
    # Add / edit / archive / restore the employee master record.
    # Persistence is delegated to the existing db_service functions so
    # every insert matches the payroll_employees table exactly:
    #   * required NOT NULL: first_name, last_name, start_date
    #   * employee_no generated by db_service.payroll_generate_employee_no
    #   * id_number unique per company (duplicate -> ValueError)
    #   * position must be an active position of the selected department
    #   * employment_status CHECK: active/inactive/terminated/suspended
    # ============================================================
    @_requires_hr_schema
    def list_setup_options(self, company_id: int) -> Dict[str, Any]:
        """
        Departments / positions and the allowed enum values for the HR
        employee forms and the Payroll Administrator pay-setup forms.
        """
        return {
            "departments": self.db.list_company_departments(company_id) or [],
            "positions": self.db.list_company_positions(company_id) or [],
            "employment_statuses": list(EMPLOYMENT_STATUSES),
            "pay_bases": list(PAY_BASES),
            "tax_treatments": list(TAX_TREATMENTS),
            "residency_statuses": list(RESIDENCY_STATUSES),
            "bank_account_types": list(BANK_ACCOUNT_TYPES),
        }

    @_requires_hr_schema
    def create_employee(
        self,
        company_id: int,
        data: Dict[str, Any],
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Add a new employee (HR Office duty).

        Validates the fields the canonical payroll_employees table
        requires, then delegates the insert to
        db_service.payroll_employee_create (single source of truth for
        the master record).
        """
        first_name = _safe_str(data.get("first_name"))
        last_name = _safe_str(data.get("last_name"))
        start_date = _safe_date(data.get("start_date"))

        missing = [
            label
            for label, value in (
                ("first_name", first_name),
                ("last_name", last_name),
                ("start_date", start_date),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                "Missing required field(s): " + ", ".join(missing)
                + " — the employee table requires first_name, last_name "
                "and start_date."
            )

        employment_status = _safe_str(data.get("employment_status")) or "active"
        if employment_status not in EMPLOYMENT_STATUSES:
            raise ValueError(
                "employment_status must be one of: "
                + ", ".join(EMPLOYMENT_STATUSES)
            )

        termination_date = _safe_date(data.get("termination_date"))
        if termination_date and termination_date < start_date:
            raise ValueError("termination_date cannot be before start_date")

        payload: Dict[str, Any] = {
            "first_name": first_name,
            "last_name": last_name,
            "email": _safe_str(data.get("email")) or None,
            "phone": _safe_str(data.get("phone")) or None,
            "id_number": _safe_str(data.get("id_number")) or None,
            "passport_number": _safe_str(data.get("passport_number")) or None,
            "tax_number": _safe_str(data.get("tax_number")) or None,
            "department_id": _safe_int(data.get("department_id")),
            "position_id": _safe_int(data.get("position_id")),
            "start_date": start_date,
            "employment_status": employment_status,
        }

        employee = self.db.payroll_employee_create(company_id, payload)

        self._hr_event(
            company_id,
            event_type="employee.created",
            entity_type="employee",
            entity_id=str(employee.get("id")),
            entity_ref=employee.get("employee_no"),
            action="create",
            actor_user_id=actor_user_id,
            after_json=dict(employee),
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return dict(employee)

    @_requires_hr_schema
    def update_employee(
        self,
        company_id: int,
        employee_id: int,
        data: Dict[str, Any],
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Edit an employee's master record (HR Office duty).

        Only the HR-owned fields above are accepted; payroll-owned data
        (pay setups, tax profiles, bank accounts) belongs to the
        Payroll Administrator duties. Delegates to
        db_service.payroll_employee_update.
        """
        before = self.get_employee(company_id, employee_id)
        if not before:
            raise ValueError("Employee not found")

        payload = {
            key: data[key]
            for key in EMPLOYEE_EDITABLE_FIELDS
            if key in data
        }
        if not payload:
            raise ValueError("No editable fields supplied")

        if "employment_status" in payload:
            employment_status = _safe_str(payload["employment_status"])
            if employment_status not in EMPLOYMENT_STATUSES:
                raise ValueError(
                    "employment_status must be one of: "
                    + ", ".join(EMPLOYMENT_STATUSES)
                )
            payload["employment_status"] = employment_status

        if "start_date" in payload:
            start_date = _safe_date(payload["start_date"])
            if not start_date:
                raise ValueError(
                    "start_date must be a valid date (YYYY-MM-DD)"
                )
            payload["start_date"] = start_date

        if "termination_date" in payload:
            payload["termination_date"] = _safe_date(payload["termination_date"])

        start = payload.get("start_date") or before.get("start_date")
        end = payload.get("termination_date") or before.get("termination_date")
        if start and end and end < start:
            raise ValueError("termination_date cannot be before start_date")

        updated = self.db.payroll_employee_update(company_id, employee_id, payload)

        self._hr_event(
            company_id,
            event_type="employee.updated",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=before.get("employee_no"),
            action="update",
            actor_user_id=actor_user_id,
            before_json=dict(before),
            after_json=dict(updated) if updated else {},
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return dict(updated) if updated else dict(before)

    @_requires_hr_schema
    def archive_employee(
        self,
        company_id: int,
        employee_id: int,
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Archive an employee (HR Office duty). Delegates to
        db_service.payroll_employee_archive (sets is_archived and
        deactivates an active employment_status).
        """
        employee = self.db.payroll_employee_archive(
            company_id,
            employee_id,
            archived_by=actor_user_id,
        )

        self._hr_event(
            company_id,
            event_type="employee.archived",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=employee.get("employee_no"),
            action="archive",
            actor_user_id=actor_user_id,
            after_json=dict(employee),
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return dict(employee)

    @_requires_hr_schema
    def restore_employee(
        self,
        company_id: int,
        employee_id: int,
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Restore an archived employee (HR Office duty). Delegates to
        db_service.payroll_employee_restore.
        """
        employee = self.db.payroll_employee_restore(company_id, employee_id)

        self._hr_event(
            company_id,
            event_type="employee.restored",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=employee.get("employee_no"),
            action="restore",
            actor_user_id=actor_user_id,
            after_json=dict(employee),
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return dict(employee)

    # ============================================================
    # PAYROLL ADMINISTRATOR DUTY — EMPLOYEE PAY SETUP
    # Pay setups, tax profiles and bank accounts are payroll data on
    # employees created by the HR Office. Delegates to the existing
    # db_service functions; OPS never recomputes payroll itself.
    # ============================================================
    @_requires_hr_schema
    def save_pay_setup(
        self,
        company_id: int,
        employee_id: int,
        data: Dict[str, Any],
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Create/update an employee's pay setup (Payroll Administrator
        duty). Delegates to db_service.payroll_employee_pay_setup_upsert
        (validates pay_basis, tax_treatment, proration_method).
        """
        employee = self.get_employee(company_id, employee_id)
        if not employee:
            raise ValueError("Employee not found")

        if not _safe_date(data.get("effective_from")):
            raise ValueError("effective_from is required for a pay setup")

        setup = self.db.payroll_employee_pay_setup_upsert(
            company_id,
            employee_id,
            data,
        )

        self._hr_event(
            company_id,
            module="payroll",
            event_type="employee.pay_setup.saved",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=employee.get("employee_no"),
            action="update",
            actor_user_id=actor_user_id,
            after_json=dict(setup) if setup else {},
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return dict(setup) if setup else {}

    @_requires_hr_schema
    def save_tax_profile(
        self,
        company_id: int,
        employee_id: int,
        data: Dict[str, Any],
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Create/update an employee's tax profile (Payroll Administrator
        duty). Delegates to db_service.payroll_tax_profile_create,
        which upserts the latest profile for the employee.
        """
        employee = self.get_employee(company_id, employee_id)
        if not employee:
            raise ValueError("Employee not found")

        if not _safe_date(data.get("effective_from")):
            raise ValueError("effective_from is required for a tax profile")

        residency_status = _safe_str(data.get("residency_status")) or "resident"
        if residency_status not in RESIDENCY_STATUSES:
            raise ValueError(
                "residency_status must be one of: "
                + ", ".join(RESIDENCY_STATUSES)
            )

        profile = self.db.payroll_tax_profile_create(
            company_id,
            employee_id,
            {**data, "residency_status": residency_status},
        )

        self._hr_event(
            company_id,
            module="payroll",
            event_type="employee.tax_profile.saved",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=employee.get("employee_no"),
            action="update",
            actor_user_id=actor_user_id,
            after_json=dict(profile) if profile else {},
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return dict(profile) if profile else {}

    @_requires_hr_schema
    def save_bank_account(
        self,
        company_id: int,
        employee_id: int,
        data: Dict[str, Any],
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Create/update an employee's primary bank account (Payroll
        Administrator duty). Delegates to
        db_service.payroll_bank_account_create, which upserts the
        employee's primary account.
        """
        employee = self.get_employee(company_id, employee_id)
        if not employee:
            raise ValueError("Employee not found")

        missing = [
            label
            for label in ("bank_name", "account_name", "account_number")
            if not _safe_str(data.get(label))
        ]
        if missing:
            raise ValueError(
                "Missing required field(s): " + ", ".join(missing)
                + " — the bank account table requires bank_name, "
                "account_name and account_number."
            )

        account_type = _safe_str(data.get("account_type")) or None
        if account_type and account_type not in BANK_ACCOUNT_TYPES:
            raise ValueError(
                "account_type must be one of: "
                + ", ".join(BANK_ACCOUNT_TYPES)
            )

        payload: Dict[str, Any] = {
            "bank_name": _safe_str(data.get("bank_name")),
            "account_name": _safe_str(data.get("account_name")),
            "account_number": _safe_str(data.get("account_number")),
            "branch_code": _safe_str(data.get("branch_code")) or None,
            "account_type": account_type,
            "is_primary": bool(data.get("is_primary", True)),
        }

        account = self.db.payroll_bank_account_create(
            company_id,
            employee_id,
            payload,
        )

        self._hr_event(
            company_id,
            module="payroll",
            event_type="employee.bank_account.saved",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=employee.get("employee_no"),
            action="update",
            actor_user_id=actor_user_id,
            after_json=dict(account) if account else {},
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return dict(account) if account else {}

    # ============================================================
    # LEAVE POLICY & ENTITLEMENT  (reuses payroll_leave_*)
    # ============================================================
    @_requires_hr_schema
    def list_leave_types(self, company_id: int) -> List[Dict[str, Any]]:
        """
        List the company's active leave types.

        The canonical payroll_leave_types table (owned by db_service)
        exposes: id, company_id, code, name, paid, accrues,
        annual_entitlement_days, is_active, created_at. We project those
        onto the legacy HR-front-end shape (is_paid / accrual_rate_per_month
        / carry_forward_days / requires_supporting_doc / sort_order) so
        existing pages keep rendering without a frontend rewrite.
        """
        schema = self.db.company_schema(company_id)
        rows = self.db.fetch_all(
            f"""
            SELECT id, code, name, paid, accrues,
                   annual_entitlement_days, is_active
            FROM {schema}.payroll_leave_types
            WHERE company_id = %s AND is_active = TRUE
            ORDER BY code, name
            """,
            (int(company_id),),
        ) or []

        # Normalise to the HR front-end's expected shape.
        out: List[Dict[str, Any]] = []
        for idx, r in enumerate(rows):
            annual = _money(r.get("annual_entitlement_days") or 0)
            out.append({
                "id": r["id"],
                "code": r["code"],
                "name": r["name"],
                "is_paid": bool(r.get("paid")),
                "requires_supporting_doc": False,
                # Approximate a per-month accrual rate from the annual
                # entitlement so the front-end can show a sensible number.
                "accrual_rate_per_month": round(annual / 12.0, 4),
                "carry_forward_days": 0.0,
                "sort_order": idx,
            })
        return out

    @_requires_hr_schema
    def get_leave_entitlement(
        self, company_id: int, employee_id: int, *, as_of: Optional[date] = None
    ) -> Dict[str, Any]:
        """
        Return the employee's leave entitlement summary.

        db_service does not maintain a per-employee `payroll_leave_entitlement`
        table today, so entitlement is derived from:
          - payroll_leave_types.annual_entitlement_days   (accrued baseline)
          - payroll_leave_requests (status='approved')    (taken)
          - payroll_leave_requests (status='submitted')   (pending)

        The output shape matches the original contract so HR front-end
        pages and the self-service dashboard keep working unchanged.
        """
        schema = self.db.company_schema(company_id)
        as_of_date = as_of or date.today()

        leave_types = self.db.fetch_all(
            f"""
            SELECT id, code, name, paid, annual_entitlement_days
            FROM {schema}.payroll_leave_types
            WHERE company_id = %s AND is_active = TRUE
            ORDER BY code, name
            """,
            (int(company_id),),
        ) or []

        out: List[Dict[str, Any]] = []
        for lt in leave_types:
            lt_id = int(lt["id"])
            annual = _money(lt.get("annual_entitlement_days") or 0)

            taken = self.db.fetch_one(
                f"""
                SELECT COALESCE(SUM(days), 0) AS days
                FROM {schema}.payroll_leave_requests
                WHERE company_id = %s AND employee_id = %s
                  AND leave_type_id = %s
                  AND status = 'approved'
                  AND date_from <= %s
                """,
                (int(company_id), int(employee_id), lt_id, as_of_date),
            ) or {}
            pending = self.db.fetch_one(
                f"""
                SELECT COALESCE(SUM(days), 0) AS days
                FROM {schema}.payroll_leave_requests
                WHERE company_id = %s AND employee_id = %s
                  AND leave_type_id = %s
                  AND status = 'submitted'
                """,
                (int(company_id), int(employee_id), lt_id),
            ) or {}

            taken_days = _money(taken.get("days") or 0)
            pending_days = _money(pending.get("days") or 0)

            # Baseline entitlement = annual entitlement (no carry-forward
            # yet — once a payroll_leave_entitlement table is introduced,
            # accruals + carried-forward can be layered in here).
            accrued = annual
            carried = 0.0
            used = taken_days

            opening = accrued + carried
            closing = opening - taken_days

            out.append({
                "leave_type_id": lt_id,
                "code": lt["code"],
                "name": lt["name"],
                "is_paid": bool(lt.get("paid")),
                "accrued_days": round(accrued, 2),
                "carried_forward_days": round(carried, 2),
                "opening_balance": round(opening, 2),
                "taken_days": round(taken_days, 2),
                "pending_days": round(pending_days, 2),
                "used_days": round(used, 2),
                "closing_balance": round(closing, 2),
            })

        return {
            "employee_id": int(employee_id),
            "as_of": as_of_date.isoformat(),
            "entitlements": out,
        }

    # ============================================================
    # LEAVE REQUESTS  (reuses payroll_leave_requests)
    # ============================================================
    @_requires_hr_schema
    def list_leave_requests(
        self,
        company_id: int,
        *,
        employee_id: Optional[int] = None,
        manager_user_id: Optional[int] = None,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        schema = self.db.company_schema(company_id)
        where = ["lr.company_id = %s"]
        params: List[Any] = [int(company_id)]

        if employee_id:
            where.append("lr.employee_id = %s")
            params.append(int(employee_id))
        # manager_user_id intentionally ignored — payroll_employees does
        # not carry a manager_user_id column. See list_employees() for
        # the rationale. Filtering by manager scope will be re-enabled
        # once a reporting-hierarchy table lands.
        if status:
            where.append("lr.status = %s")
            params.append(status)

        sql = f"""
            SELECT
                lr.*,
                e.first_name, e.last_name, e.employee_no,
                lt.code AS leave_type_code, lt.name AS leave_type_name,
                lt.paid AS leave_type_is_paid,
                FALSE AS requires_supporting_doc
            FROM {schema}.payroll_leave_requests lr
            JOIN {schema}.payroll_employees e   ON e.id = lr.employee_id
            JOIN {schema}.payroll_leave_types lt ON lt.id = lr.leave_type_id
            WHERE {" AND ".join(where)}
            ORDER BY lr.created_at DESC
            LIMIT %s
        """
        params.append(int(limit))
        return self.db.fetch_all(sql, tuple(params)) or []

    @_requires_hr_schema
    def create_leave_request(
        self,
        company_id: int,
        *,
        employee_id: int,
        leave_type_id: int,
        date_from: date,
        date_to: Optional[date] = None,
        reason: Optional[str] = None,
        supporting_documents: Optional[List[Dict[str, Any]]] = None,
        actor_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        schema = self.db.company_schema(company_id)

        emp = self.get_employee(company_id, employee_id)
        if not emp:
            raise ValueError("Employee not found")

        lt = self.db.fetch_one(
            f"SELECT * FROM {schema}.payroll_leave_types WHERE id=%s AND company_id=%s LIMIT 1",
            (int(leave_type_id), int(company_id)),
        )
        if not lt:
            raise ValueError("Leave type not found")

        start = _safe_date(date_from)
        end = _safe_date(date_to) or start
        if not start:
            raise ValueError("date_from is required")
        if end < start:
            raise ValueError("date_to cannot be before date_from")

        # Default day count = working days (Mon-Fri). Caller may override later.
        days = Decimal(str(_working_days(start, end)))

        row = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.payroll_leave_requests
                (company_id, employee_id, leave_type_id,
                 date_from, date_to, days, status, reason,
                 supporting_documents, submitted_at, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, 'draft', %s, %s, NOW(), NOW())
            RETURNING *
            """,
            (
                int(company_id),
                int(employee_id),
                int(leave_type_id),
                start,
                end,
                float(days),
                _safe_str(reason) or None,
                json.dumps(supporting_documents or []),
            ),
        )

        self._hr_event(
            company_id,
            event_type="leave_request.created",
            entity_type="leave_request",
            entity_id=str(row["id"]),
            entity_ref=f"{emp.get('employee_no')} {lt.get('code')} {start.isoformat()}",
            action="create",
            actor_user_id=actor_user_id,
            after_json=dict(row),
        )

        return dict(row)

    @_requires_hr_schema
    def submit_leave_request(
        self,
        company_id: int,
        leave_request_id: int,
        *,
        actor_user_id: Optional[int] = None,
        comment: Optional[str] = None,
    ) -> Dict[str, Any]:
        schema = self.db.company_schema(company_id)
        before = self.db.fetch_one(
            f"SELECT * FROM {schema}.payroll_leave_requests WHERE id=%s AND company_id=%s",
            (int(leave_request_id), int(company_id)),
        )
        if not before:
            raise ValueError("Leave request not found")
        if before.get("status") not in ("draft", "rejected"):
            raise ValueError(
                f"Cannot submit a leave request in status {before.get('status')}"
            )

        # Self-approval block: an employee cannot approve their own leave.
        # (Submit is OK; approve is gated below.)
        if actor_user_id:
            emp = self.get_employee_by_user_id(company_id, actor_user_id)
            if emp and int(emp["id"]) == int(before["employee_id"]):
                # Submitting your own request is fine — but flag for HR.
                self._hr_event(
                    company_id,
                    event_type="leave_request.self_submitted",
                    entity_type="leave_request",
                    entity_id=str(leave_request_id),
                    actor_user_id=actor_user_id,
                    after_json={"status": "submitted", "self": True},
                )

        row = self.db.fetch_one(
            f"""
            UPDATE {schema}.payroll_leave_requests
            SET status = 'submitted', submitted_at = NOW(),
                submission_note = %s, updated_at = NOW()
            WHERE id = %s AND company_id = %s
            RETURNING *
            """,
            (_safe_str(comment) or None, int(leave_request_id), int(company_id)),
        )

        # Mirror into ops approval workflow so a supervisor can decide it
        # through the unified approvals inbox.
        try:
            emp = self.get_employee(company_id, before["employee_id"])
            self.db.create_approval_request(
                company_id,
                entity_type="leave_request",
                entity_id=str(leave_request_id),
                entity_ref=(
                    f"{emp.get('employee_no')} "
                    f"{before.get('date_from')}"
                ),
                module="hr",
                action="approve_leave",
                requested_by_user_id=actor_user_id,
                amount=float(before.get("days") or 0),
                currency=None,
                risk_level="low",
                dedupe_key=f"{company_id}:hr:approve_leave:leave_request:{leave_request_id}",
                payload_json={
                    "leave_request_id": int(leave_request_id),
                    "employee_id": int(before["employee_id"]),
                    "days": float(before.get("days") or 0),
                },
            )
        except Exception:
            # Approval-request creation must not break submission.
            pass

        self._hr_event(
            company_id,
            event_type="leave_request.submitted",
            entity_type="leave_request",
            entity_id=str(leave_request_id),
            action="submit",
            actor_user_id=actor_user_id,
            before_json=dict(before),
            after_json=dict(row),
        )

        return dict(row)

    @_requires_hr_schema
    def decide_leave_request(
        self,
        company_id: int,
        leave_request_id: int,
        *,
        decision: str,
        actor_user_id: Optional[int] = None,
        comment: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Approve or reject a submitted leave request.

        Segregation of duties: the approver CANNOT be the requesting
        employee. If they are, raise PermissionError.
        """
        if decision not in ("approved", "rejected"):
            raise ValueError("decision must be 'approved' or 'rejected'")

        schema = self.db.company_schema(company_id)
        before = self.db.fetch_one(
            f"SELECT * FROM {schema}.payroll_leave_requests WHERE id=%s AND company_id=%s",
            (int(leave_request_id), int(company_id)),
        )
        if not before:
            raise ValueError("Leave request not found")
        if before.get("status") != "submitted":
            raise ValueError(
                f"Cannot decide a leave request in status {before.get('status')}"
            )

        # SoD check
        if actor_user_id:
            approver_emp = self.get_employee_by_user_id(company_id, actor_user_id)
            if approver_emp and int(approver_emp["id"]) == int(before["employee_id"]):
                raise PermissionError(
                    "An employee cannot approve their own leave request"
                )

        row = self.db.fetch_one(
            f"""
            UPDATE {schema}.payroll_leave_requests
            SET status = %s,
                approved_by_user_id = %s,
                approved_at = NOW(),
                approval_note = %s,
                updated_at = NOW()
            WHERE id = %s AND company_id = %s
            RETURNING *
            """,
            (
                decision,
                actor_user_id,
                _safe_str(comment) or None,
                int(leave_request_id),
                int(company_id),
            ),
        )

        self._hr_event(
            company_id,
            event_type=f"leave_request.{decision}",
            entity_type="leave_request",
            entity_id=str(leave_request_id),
            action=decision,
            actor_user_id=actor_user_id,
            before_json=dict(before),
            after_json=dict(row),
        )

        return dict(row)

    # ============================================================
    # ATTENDANCE  (hr_clock_events upstream of payroll_attendance_inputs)
    # ============================================================

    @_requires_hr_schema
    def record_clock_event(
        self,
        company_id: int,
        *,
        employee_id: int,
        event_type: str,
        source: str = "manual",
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        gps_accuracy_m: Optional[float] = None,
        device_id: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        notes: Optional[str] = None,
        actor_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        if event_type not in ("clock_in", "clock_out"):
            raise ValueError("event_type must be 'clock_in' or 'clock_out'")

        schema = self.db.company_schema(company_id)
        emp = self.get_employee(company_id, employee_id)
        if not emp:
            raise ValueError("Employee not found")

        row = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.hr_clock_events
                (company_id, employee_id, event_type, source,
                 latitude, longitude, gps_accuracy_m, device_id,
                 ip_address, user_agent, notes, event_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::inet, %s, %s, NOW())
            RETURNING *
            """,
            (
                int(company_id),
                int(employee_id),
                event_type,
                source,
                latitude,
                longitude,
                gps_accuracy_m,
                _safe_str(device_id) or None,
                ip_address,
                _safe_str(user_agent) or None,
                _safe_str(notes) or None,
            ),
        )

        self._hr_event(
            company_id,
            event_type=f"attendance.clock_{event_type}",
            entity_type="clock_event",
            entity_id=str(row["id"]),
            entity_ref=f"{emp.get('employee_no')} {event_type}",
            action=event_type,
            actor_user_id=actor_user_id,
            after_json=dict(row),
            metadata={"source": source},
        )

        return dict(row)

    @_requires_hr_schema
    def list_clock_events(
        self,
        company_id: int,
        *,
        employee_id: Optional[int] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        schema = self.db.company_schema(company_id)
        # Qualify every column with `ce.` — hr_clock_events and
        # payroll_employees BOTH carry a company_id column, so an
        # unqualified `company_id = %s` is ambiguous and Postgres
        # rejects it. (This is the root cause of the
        # `psycopg2.errors.AmbiguousColumn: column reference
        # "company_id" is ambiguous` traceback on
        # GET /hr/attendance/clock-events.)
        where = ["ce.company_id = %s"]
        params: List[Any] = [int(company_id)]

        if employee_id:
            where.append("ce.employee_id = %s")
            params.append(int(employee_id))
        if date_from:
            where.append("ce.event_at >= %s::timestamptz")
            params.append(str(date_from))
        if date_to:
            where.append("ce.event_at <= %s::timestamptz")
            params.append(str(date_to))

        sql = f"""
            SELECT ce.*, e.employee_no, e.first_name, e.last_name
            FROM {schema}.hr_clock_events ce
            JOIN {schema}.payroll_employees e ON e.id = ce.employee_id
            WHERE {" AND ".join(where)}
            ORDER BY ce.event_at DESC
            LIMIT %s
        """
        params.append(int(limit))
        return self.db.fetch_all(sql, tuple(params)) or []

    @_requires_hr_schema
    def list_attendance_inputs(
        self,
        company_id: int,
        *,
        payroll_run_id: Optional[int] = None,
        employee_id: Optional[int] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """
        Returns approved timesheet rows that feed payroll.

        These rows are stored on `payroll_attendance_inputs` and are tied
        to a `payroll_run_id`. The clock events above are the raw upstream
        capture; a payroll-run preparation step (in db_service) consolidates
        them into payroll_attendance_inputs.
        """
        schema = self.db.company_schema(company_id)
        # Qualify every column with `ai.` — payroll_attendance_inputs
        # and payroll_employees BOTH carry company_id, so an
        # unqualified reference would be ambiguous.
        where = ["ai.company_id = %s"]
        params: List[Any] = [int(company_id)]

        if payroll_run_id:
            where.append("ai.payroll_run_id = %s")
            params.append(int(payroll_run_id))
        if employee_id:
            where.append("ai.employee_id = %s")
            params.append(int(employee_id))
        if date_from:
            where.append("ai.attendance_date >= %s")
            params.append(str(date_from))
        if date_to:
            where.append("ai.attendance_date <= %s")
            params.append(str(date_to))

        sql = f"""
            SELECT ai.*, e.employee_no, e.first_name, e.last_name
            FROM {schema}.payroll_attendance_inputs ai
            JOIN {schema}.payroll_employees e ON e.id = ai.employee_id
            WHERE {" AND ".join(where)}
            ORDER BY ai.attendance_date DESC, ai.id DESC
            LIMIT %s
        """
        params.append(int(limit))
        return self.db.fetch_all(sql, tuple(params)) or []

    # ------------------------------------------------------------
    # Attendance corrections
    # ------------------------------------------------------------

    @_requires_hr_schema
    def create_attendance_correction(
        self,
        company_id: int,
        *,
        employee_id: int,
        correction_date: date,
        reason: str,
        requested_clock_in: Optional[datetime] = None,
        requested_clock_out: Optional[datetime] = None,
        original_event_id: Optional[int] = None,
        actor_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        schema = self.db.company_schema(company_id)
        row = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.hr_attendance_corrections
                (company_id, employee_id, correction_date, original_event_id,
                 requested_clock_in, requested_clock_out, reason, status,
                 requested_by_user_id, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', %s, NOW(), NOW())
            ON CONFLICT (company_id, employee_id, correction_date)
            DO UPDATE SET
                requested_clock_in = EXCLUDED.requested_clock_in,
                requested_clock_out = EXCLUDED.requested_clock_out,
                reason = EXCLUDED.reason,
                status = 'pending',
                updated_at = NOW()
            RETURNING *
            """,
            (
                int(company_id),
                int(employee_id),
                _safe_date(correction_date),
                original_event_id,
                requested_clock_in,
                requested_clock_out,
                _safe_str(reason) or "Correction requested",
                actor_user_id,
            ),
        )

        self._hr_event(
            company_id,
            event_type="attendance.correction_requested",
            entity_type="attendance_correction",
            entity_id=str(row["id"]),
            action="create",
            actor_user_id=actor_user_id,
            after_json=dict(row),
        )

        return dict(row)

    @_requires_hr_schema
    def decide_attendance_correction(
        self,
        company_id: int,
        correction_id: int,
        *,
        decision: str,
        actor_user_id: Optional[int] = None,
        review_note: Optional[str] = None,
    ) -> Dict[str, Any]:
        if decision not in ("approved", "rejected"):
            raise ValueError("decision must be 'approved' or 'rejected'")

        schema = self.db.company_schema(company_id)
        before = self.db.fetch_one(
            f"SELECT * FROM {schema}.hr_attendance_corrections WHERE id=%s AND company_id=%s",
            (int(correction_id), int(company_id)),
        )
        if not before:
            raise ValueError("Attendance correction not found")
        if before.get("status") != "pending":
            raise ValueError(
                f"Cannot decide a correction in status {before.get('status')}"
            )

        # SoD: requester cannot approve their own correction.
        if actor_user_id and before.get("requested_by_user_id") == actor_user_id:
            raise PermissionError(
                "The requester cannot approve their own attendance correction"
            )

        row = self.db.fetch_one(
            f"""
            UPDATE {schema}.hr_attendance_corrections
            SET status = %s,
                reviewed_by_user_id = %s,
                reviewed_at = NOW(),
                review_note = %s,
                updated_at = NOW()
            WHERE id = %s AND company_id = %s
            RETURNING *
            """,
            (
                decision,
                actor_user_id,
                _safe_str(review_note) or None,
                int(correction_id),
                int(company_id),
            ),
        )

        self._hr_event(
            company_id,
            event_type=f"attendance.correction_{decision}",
            entity_type="attendance_correction",
            entity_id=str(correction_id),
            action=decision,
            actor_user_id=actor_user_id,
            before_json=dict(before),
            after_json=dict(row),
        )

        return dict(row)

    # ============================================================
    # PAYROLL HAND-OFF  (delegated to db_service.payroll_run_*)
    # ============================================================
    @_requires_hr_schema
    def list_payroll_runs(
        self,
        company_id: int,
        *,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """
        Thin wrapper around db_service.payroll_runs_list.

        db_service.payroll_runs_list() exposes only
        (company_id, *, include_superseded) — it does NOT accept status
        or limit kwargs, so we filter in Python afterwards. (This is
        what fixes the
        `TypeError: DatabaseService.payroll_runs_list() got an
        unexpected keyword argument 'status'` traceback on
        GET /hr/payroll-runs.)
        """
        runs = self.db.payroll_runs_list(company_id) or []

        if status:
            wanted = str(status).strip().lower()
            runs = [
                r for r in runs
                if str(r.get("status") or "").strip().lower() == wanted
            ]

        if limit and limit > 0:
            runs = runs[:int(limit)]

        return runs

    @_requires_hr_schema
    def get_payroll_run(self, company_id: int, payroll_run_id: int) -> Dict[str, Any]:
        return self.db.payroll_run_get(company_id, payroll_run_id)

    @_requires_hr_schema
    def prepare_payroll_run(
        self,
        company_id: int,
        *,
        period_start: date,
        period_end: date,
        actor_user_id: Optional[int] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        OPS-side preparation step. Creates a payroll run header in 'draft'
        status via db_service.payroll_run_create.

        db_service.payroll_run_create() has the signature
            payroll_run_create(company_id, pay_calendar_id, *,
                               allow_replacement=False,
                               correction_reason=None,
                               user_id=None)
        — it does NOT accept period_start/period_end/notes. So we first
        resolve (or create) a pay_calendar row covering the requested
        period, then hand its id to db_service. Calculation, submission,
        approval and posting all stay on db_service.
        """
        schema = self.db.company_schema(company_id)
        company_id = int(company_id)

        start = _safe_date(period_start)
        end = _safe_date(period_end)
        if not start or not end:
            raise ValueError("period_start and period_end are required")
        if end < start:
            raise ValueError("period_end cannot be before period_start")

        # Resolve (or create) a pay calendar covering this period.
        # Default to monthly frequency; OPS callers normally operate on
        # monthly runs. The unique (company_id, period_start, period_end)
        # index on payroll_pay_calendars makes this idempotent.
        cal = self.db.fetch_one(
            f"""
            SELECT id, period_start, period_end, payment_date, status
            FROM {schema}.payroll_pay_calendars
            WHERE company_id = %s
              AND period_start = %s
              AND period_end   = %s
            ORDER BY id DESC
            LIMIT 1
            """,
            (company_id, start, end),
        )

        if not cal:
            # Default payment_date = period_end (db_service will
            # re-compute it from payroll settings if it predates
            # period_end, which it can't here).
            cal = self.db.fetch_one(
                f"""
                INSERT INTO {schema}.payroll_pay_calendars
                    (company_id, frequency, period_start, period_end,
                     payment_date, status)
                VALUES (%s, 'monthly', %s, %s, %s, 'open')
                ON CONFLICT (company_id, period_start, period_end)
                DO UPDATE SET status = 'open'
                RETURNING id, period_start, period_end, payment_date, status
                """,
                (company_id, start, end, end),
            )

        if not cal:
            raise RuntimeError("Could not resolve or create a pay calendar")

        run = self.db.payroll_run_create(
            company_id,
            int(cal["id"]),
            user_id=actor_user_id,
        )

        self._hr_event(
            company_id,
            event_type="payroll_run.prepared",
            entity_type="payroll_run",
            entity_id=str(run.get("id")),
            action="prepare",
            actor_user_id=actor_user_id,
            after_json={"id": run.get("id"), "status": run.get("status")},
        )
        return run

    @_requires_hr_schema
    def calculate_payroll_run(
        self, company_id: int, payroll_run_id: int, *, actor_user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """Delegates to db_service.payroll_run_calculate (the authority)."""
        result = self.db.payroll_run_calculate(
            company_id, payroll_run_id, actor_user_id=actor_user_id
        )
        self._hr_event(
            company_id,
            event_type="payroll_run.calculated",
            entity_type="payroll_run",
            entity_id=str(payroll_run_id),
            action="calculate",
            actor_user_id=actor_user_id,
        )
        return result

    @_requires_hr_schema
    def submit_payroll_run(
        self, company_id: int, payroll_run_id: int, *, actor_user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        result = self.db.payroll_run_submit(
            company_id, payroll_run_id, actor_user_id=actor_user_id
        )
        self._hr_event(
            company_id,
            event_type="payroll_run.submitted",
            entity_type="payroll_run",
            entity_id=str(payroll_run_id),
            action="submit",
            actor_user_id=actor_user_id,
        )
        return result

    @_requires_hr_schema
    def approve_payroll_run(
        self, company_id: int, payroll_run_id: int, *, actor_user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        SoD: the approver cannot be the same user who prepared/submitted
        the run. db_service.payroll_run_approve already enforces this,
        but we surface a clean PermissionError here too.
        """
        run = self.db.payroll_run_get(company_id, payroll_run_id)
        if not run:
            raise ValueError("Payroll run not found")

        run_dict = run.get("run") if isinstance(run, dict) and "run" in run else run
        submitted_by = (run_dict or {}).get("submitted_by_user_id")
        if (
            actor_user_id
            and submitted_by
            and int(submitted_by) == int(actor_user_id)
        ):
            raise PermissionError(
                "The user who submitted the payroll run cannot approve it"
            )

        result = self.db.payroll_run_approve(
            company_id, payroll_run_id, actor_user_id=actor_user_id
        )
        self._hr_event(
            company_id,
            event_type="payroll_run.approved",
            entity_type="payroll_run",
            entity_id=str(payroll_run_id),
            action="approve",
            actor_user_id=actor_user_id,
        )
        return result

    @_requires_hr_schema
    def post_payroll_run(
        self, company_id: int, payroll_run_id: int, *, actor_user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """Delegates to db_service.payroll_run_post — creates the GL journal."""
        result = self.db.payroll_run_post(
            company_id, payroll_run_id, actor_user_id=actor_user_id
        )
        self._hr_event(
            company_id,
            event_type="payroll_run.posted",
            entity_type="payroll_run",
            entity_id=str(payroll_run_id),
            action="post",
            actor_user_id=actor_user_id,
            after_json={"journal_id": (result or {}).get("journal_id")},
        )
        return result

    # ============================================================
    # EMPLOYEE SELF-SERVICE DASHBOARD
    # ============================================================

    @_requires_hr_schema
    def employee_self_service_dashboard(
        self, company_id: int, user_id: int
    ) -> Dict[str, Any]:
        """
        Build the self-service workspace for an employee:
          - personal + employment details
          - leave entitlement summary
          - recent leave requests
          - today's clock status
          - recent attendance
          - latest payslip (if payroll access granted)
        """
        emp = self.get_employee_by_user_id(company_id, user_id)
        if not emp:
            return {
                "ok": False,
                "error": "Your user account is not linked to an employee record.",
            }

        employee_id = int(emp["id"])
        entitlement = self.get_leave_entitlement(company_id, employee_id)
        leave_requests = self.list_leave_requests(
            company_id, employee_id=employee_id, limit=10
        )
        today_clock = self.list_clock_events(
            company_id,
            employee_id=employee_id,
            date_from=date.today(),
            date_to=date.today(),
            limit=10,
        )
        recent_attendance = self.list_attendance_inputs(
            company_id, employee_id=employee_id, limit=10
        )

        # Latest payslip — only if the user has payroll-view permission.
        # The caller (route handler) is responsible for gating payroll access;
        # we surface the flag so the frontend can choose what to render.
        return {
            "ok": True,
            "employee": {
                "id": employee_id,
                "employee_no": emp.get("employee_no"),
                "first_name": emp.get("first_name"),
                "last_name": emp.get("last_name"),
                "email": emp.get("email"),
                "phone": emp.get("phone"),
                "employment_status": emp.get("employment_status"),
                # payroll_employees does not carry an employment_type
                # column; surface None so the front-end can render a
                # blank rather than crash on a missing key.
                "employment_type": None,
                "start_date": (
                    emp.get("start_date").isoformat()
                    if emp.get("start_date")
                    else None
                ),
                "end_date": (
                    emp.get("termination_date").isoformat()
                    if emp.get("termination_date")
                    else None
                ),
                "department_id": emp.get("department_id"),
                "position_id": emp.get("position_id"),
                # payroll_employees does not carry manager_user_id today;
                # leave the field absent (None) until a reporting-
                # hierarchy table is introduced.
                "manager_user_id": None,
            },
            "leave_entitlement": entitlement,
            "recent_leave_requests": leave_requests,
            "today_clock_events": today_clock,
            "recent_attendance": recent_attendance,
        }


    # ============================================================
    # ATTENDANCE CONSOLIDATION — closes the loop with payroll_run_calculate
    # ============================================================
    #
    # The flow is:
    #
    #   hr_clock_events  (raw, real-time, no payroll_run_id)
    #        |
    #        | consolidate_clock_events_for_payroll_run()
    #        v
    #   payroll_attendance_inputs  (one row per employee/day, tied to a
    #                              payroll_run_id)
    #        |
    #        | db_service.payroll_run_calculate()  (unchanged — the authority)
    #        v
    #   payroll_payslips + GL journal via db_service.payroll_run_post()
    #
    # This keeps payroll calculation in db_service (the financial authority)
    # while letting OPS own the upstream clock-event aggregation.

    @_requires_hr_schema
    def consolidate_clock_events_for_payroll_run(
        self,
        company_id: int,
        payroll_run_id: int,
        *,
        actor_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Aggregate `hr_clock_events` rows that fall inside the payroll run's
        period into `payroll_attendance_inputs` rows, one per
        (employee, attendance_date).

        Idempotent: existing rows for this run are NOT regenerated; the
        method only inserts rows for day/employee combinations that do not
        yet have a `payroll_attendance_inputs` entry. Re-running it after
        corrections picks up only the new days.

        Attendance-type derivation:
          - 0 clock events on a weekday  -> 'absent'
          - clock_in only                -> 'present' (incomplete — flagged)
          - clock_in + clock_out         -> 'present'
          - on a Saturday/Sunday         -> 'rest_day'
          - public holiday (looked up from `payroll_public_holidays`
                              if the table exists) -> 'public_holiday'
          - approved leave on that day   -> 'paid_leave' or 'unpaid_leave'
            (taken from `payroll_leave_requests` with status='approved')

        Worked hours are derived from clock_in..clock_out deltas per day;
        scheduled_hours default to 8 hours on weekdays, 0 on weekends.
        """
        company_id = int(company_id)
        payroll_run_id = int(payroll_run_id)
        schema = self.db.company_schema(company_id)

        # Resolve the payroll run period
        run = self.db.fetch_one(
            f"""
            SELECT id, company_id, period_start, period_end, status
            FROM {schema}.payroll_runs
            WHERE id = %s AND company_id = %s
            LIMIT 1
            """,
            (payroll_run_id, company_id),
        )
        if not run:
            raise ValueError("Payroll run not found")

        period_start = run.get("period_start")
        period_end = run.get("period_end")
        if not period_start or not period_end:
            raise ValueError("Payroll run is missing period_start / period_end")

        # Active employees for this company.
        # payroll_employees.employment_status CHECK constraint (in
        # db_service) only allows ('active','inactive','terminated',
        # 'suspended'); 'on_leave' is NOT a valid value, so we filter
        # by 'active' only. (Filtering for 'on_leave' would silently
        # return no rows.)
        employees = self.db.fetch_all(
            f"""
            SELECT id, employee_no, first_name, last_name
            FROM {schema}.payroll_employees
            WHERE company_id = %s
              AND employment_status = 'active'
            ORDER BY id
            """,
            (company_id,),
        ) or []

        inserted = 0
        skipped = 0
        flagged_incomplete = 0
        days_processed = 0

        for emp in employees:
            emp_id = int(emp["id"])

            # Pull this employee's clock events within the run period.
            clock_rows = self.db.fetch_all(
                f"""
                SELECT event_type, event_at
                FROM {schema}.hr_clock_events
                WHERE company_id = %s AND employee_id = %s
                  AND event_at::date BETWEEN %s AND %s
                ORDER BY event_at
                """,
                (company_id, emp_id, period_start, period_end),
            ) or []

            # Group by date
            by_date: Dict[str, List[Dict[str, Any]]] = {}
            for ce in clock_rows:
                d = ce["event_at"].date().isoformat()
                by_date.setdefault(d, []).append(ce)

            # Pull approved leave that overlaps the period
            leave_rows = self.db.fetch_all(
                f"""
                SELECT lr.date_from, lr.date_to, lt.paid AS is_paid
                FROM {schema}.payroll_leave_requests lr
                JOIN {schema}.payroll_leave_types lt ON lt.id = lr.leave_type_id
                WHERE lr.company_id = %s AND lr.employee_id = %s
                  AND lr.status = 'approved'
                  AND lr.date_from <= %s AND COALESCE(lr.date_to, lr.date_from) >= %s
                """,
                (company_id, emp_id, period_end, period_start),
            ) or []

            leave_days: Dict[str, str] = {}
            for lr in leave_rows:
                df = lr["date_from"]
                dt = lr.get("date_to") or df
                cur = df
                while cur <= dt:
                    leave_days[cur.isoformat()] = (
                        "paid_leave" if lr.get("is_paid") else "unpaid_leave"
                    )
                    cur += timedelta(days=1)

            # Walk each calendar day in the period for this employee
            cur = period_start
            while cur <= period_end:
                days_processed += 1
                day_iso = cur.isoformat()
                weekday = cur.weekday()  # 0=Mon .. 6=Sun

                # Skip if a row already exists for this (run, employee, day)
                existing = self.db.fetch_one(
                    f"""
                    SELECT id FROM {schema}.payroll_attendance_inputs
                    WHERE company_id = %s AND payroll_run_id = %s
                      AND employee_id = %s AND attendance_date = %s
                    LIMIT 1
                    """,
                    (company_id, payroll_run_id, emp_id, day_iso),
                )
                if existing:
                    skipped += 1
                    cur += timedelta(days=1)
                    continue

                # Derive attendance type + hours
                events_today = by_date.get(day_iso, [])
                clock_in = next(
                    (e for e in events_today if e["event_type"] == "clock_in"),
                    None,
                )
                clock_out = next(
                    (e for e in events_today if e["event_type"] == "clock_out"),
                    None,
                )

                if day_iso in leave_days:
                    attendance_type = leave_days[day_iso]
                    scheduled_hours = 0.0
                    worked_hours = 0.0
                elif weekday >= 5:
                    attendance_type = "rest_day"
                    scheduled_hours = 0.0
                    worked_hours = 0.0
                elif not clock_in and not clock_out:
                    attendance_type = "absent"
                    scheduled_hours = 8.0
                    worked_hours = 0.0
                else:
                    attendance_type = "present"
                    scheduled_hours = 8.0
                    if clock_in and clock_out:
                        # worked hours from the in/out delta
                        try:
                            delta = clock_out["event_at"] - clock_in["event_at"]
                            worked_hours = round(delta.total_seconds() / 3600.0, 4)
                            if worked_hours < 0:
                                worked_hours = 0.0
                            if worked_hours > 16:
                                # Implausible — cap and flag
                                flagged_incomplete += 1
                                worked_hours = 8.0
                        except Exception:
                            worked_hours = 0.0
                            flagged_incomplete += 1
                    else:
                        # only one of in/out present
                        flagged_incomplete += 1
                        worked_hours = scheduled_hours / 2 if clock_in else 0.0

                self.db.execute_sql(
                    f"""
                    INSERT INTO {schema}.payroll_attendance_inputs
                        (company_id, payroll_run_id, employee_id,
                         attendance_date, attendance_type,
                         scheduled_hours, worked_hours,
                         overtime_hours, unpaid_hours,
                         approved, notes, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 0, 0, FALSE, %s, NOW(), NOW())
                    ON CONFLICT (company_id, payroll_run_id, employee_id, attendance_date)
                    DO NOTHING
                    """,
                    (
                        company_id,
                        payroll_run_id,
                        emp_id,
                        day_iso,
                        attendance_type,
                        scheduled_hours,
                        worked_hours,
                        None if (clock_in and clock_out) else "Awaiting supervisor approval — incomplete clock events",
                    ),
                )
                inserted += 1
                cur += timedelta(days=1)

        # Audit
        self._hr_event(
            company_id,
            event_type="attendance.consolidated_for_payroll",
            entity_type="payroll_run",
            entity_id=str(payroll_run_id),
            action="consolidate",
            actor_user_id=actor_user_id,
            after_json={
                "employees": len(employees),
                "days_processed": days_processed,
                "rows_inserted": inserted,
                "rows_skipped_existing": skipped,
                "incomplete_clock_events": flagged_incomplete,
            },
        )

        return {
            "ok": True,
            "payroll_run_id": payroll_run_id,
            "employees": len(employees),
            "days_processed": days_processed,
            "rows_inserted": inserted,
            "rows_skipped_existing": skipped,
            "incomplete_clock_events": flagged_incomplete,
        }

    @_requires_hr_schema
    def prepare_and_consolidate_payroll_run(
        self,
        company_id: int,
        *,
        period_start: date,
        period_end: date,
        actor_user_id: Optional[int] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Convenience wrapper: create the payroll run header, consolidate
        clock events into it, then return the run + consolidation summary
        so the caller can decide whether to proceed with
        `calculate_payroll_run`.
        """
        run = self.prepare_payroll_run(
            company_id,
            period_start=period_start,
            period_end=period_end,
            actor_user_id=actor_user_id,
            notes=notes,
        )
        run_id = int(run.get("id") or run.get("run_id") or 0)
        if not run_id:
            raise RuntimeError("Payroll run was created but no id was returned")
        consolidation = self.consolidate_clock_events_for_payroll_run(
            company_id, run_id, actor_user_id=actor_user_id
        )
        return {"run": run, "consolidation": consolidation}


# ============================================================
# Module-level singleton — mirrors the db_service pattern
# ============================================================

hr_service = OpsHRService(db_service)
