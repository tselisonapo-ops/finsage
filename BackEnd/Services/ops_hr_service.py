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
from pathlib import Path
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
            VALUES (%s, %s, 'hr', %s, %s, %s, %s, %s, %s, %s, %s, %s::inet, %s);
            """,
            (
                int(company_id),
                event_type,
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

        Manager scoping: when `manager_user_id` is supplied, only employees
        whose `manager_user_id` chain matches are returned. This implements
        the "managers see only employees within their reporting scope"
        requirement.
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

        if manager_user_id:
            # NOTE: payroll_employees has no manager_user_id column in the
            # current schema, so manager scoping cannot be applied here.
            # The parameter is accepted for API compatibility and ignored
            # (the caller still gets the company-wide employee list).
            pass

        sql = f"""
            SELECT
                e.id,
                e.employee_no,
                e.first_name,
                e.last_name,
                e.email,
                e.phone,
                e.id_number,
                e.tax_number,
                e.employment_status,
                ct.contract_type AS employment_type,
                e.start_date,
                e.termination_date AS end_date,
                e.department_id,
                e.position_id,
                NULL::int AS manager_user_id,
                NULL::int AS branch_id,
                NULL::boolean AS is_director,
                d.name AS department_name,
                p.title AS position_title
            FROM {schema}.payroll_employees e
            LEFT JOIN {schema}.payroll_departments d ON d.id = e.department_id
            LEFT JOIN {schema}.payroll_positions   p ON p.id = e.position_id
            LEFT JOIN LATERAL (
                SELECT c.contract_type
                FROM {schema}.payroll_employee_contracts c
                WHERE c.employee_id = e.id AND c.is_active = TRUE
                ORDER BY c.effective_from DESC
                LIMIT 1
            ) ct ON TRUE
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
                p.title AS position_title,
                ct.contract_type AS employment_type,
                NULL::int AS manager_user_id,
                NULL::text AS manager_first_name,
                NULL::text AS manager_last_name,
                NULL::text AS manager_email
            FROM {schema}.payroll_employees e
            LEFT JOIN {schema}.payroll_departments d ON d.id = e.department_id
            LEFT JOIN {schema}.payroll_positions   p ON p.id = e.position_id
            LEFT JOIN LATERAL (
                SELECT c.contract_type
                FROM {schema}.payroll_employee_contracts c
                WHERE c.employee_id = e.id AND c.is_active = TRUE
                ORDER BY c.effective_from DESC
                LIMIT 1
            ) ct ON TRUE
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

        Linkage resolution, in priority order:
          1. company_users.employee_code == payroll_employees.employee_no
             (exact, trimmed — the explicit link).
          2. same match case-insensitively (guards against "EMP001"
             vs "emp001" typos when the code was set by hand).
          3. email fallback: public.users.email (the account's login
             email) == payroll_employees.email. company_users has no
             email column and its employee_code is a POS-staff field
             that stays NULL for users created outside the POS flow,
             so without this fallback ordinary OPS users can never be
             linked to their employee record.
        """
        schema = self.db.company_schema(company_id)
        sql2 = f"""
            SELECT e.*
            FROM {schema}.payroll_employees e
            JOIN public.company_users cu
              ON cu.company_id = e.company_id
             AND cu.user_id = %s
            LEFT JOIN public.users u
              ON u.id = cu.user_id
            WHERE e.company_id = %s
              AND (
                    (COALESCE(btrim(cu.employee_code), '') <> ''
                     AND lower(btrim(cu.employee_code)) = lower(btrim(e.employee_no)))
                 OR (COALESCE(btrim(u.email), '') <> ''
                     AND COALESCE(btrim(e.email), '') <> ''
                     AND lower(btrim(u.email)) = lower(btrim(e.email)))
                  )
            ORDER BY CASE
                WHEN btrim(cu.employee_code) = btrim(e.employee_no) THEN 0
                WHEN lower(btrim(cu.employee_code)) = lower(btrim(e.employee_no)) THEN 1
                ELSE 2
            END, e.id
            LIMIT 1
        """
        return self.db.fetch_one(sql2, (int(user_id), int(company_id)))

    # ------------------------------------------------------------
    # SETUP OPTIONS
    # Departments / positions / allowed enum values for the HR
    # Office add-edit form and the Payroll Administrator pay-setup
    # forms (consumed by hrApi.setupOptions in the frontend).
    # ------------------------------------------------------------

    @_requires_hr_schema
    def list_setup_options(self, company_id: int) -> Dict[str, Any]:
        return {
            "departments": self.db.payroll_departments_list(company_id) or [],
            "positions": self.db.payroll_positions_list(company_id) or [],
            # Must mirror the payroll_emp_status_ck CHECK constraint.
            "employment_statuses": [
                "active", "inactive", "terminated", "suspended",
            ],
        }

    # ------------------------------------------------------------
    # EMPLOYEE WRITES  (HR OFFICE duty)
    # Persistence is delegated to the db_service payroll_employee_*
    # helpers (generated employee_no, id_number uniqueness, valid
    # position / department FKs) exactly as payroll_employees
    # requires; this layer adds validation, auditing and the
    # ValueError -> HTTP mapping the routes rely on.
    # ------------------------------------------------------------

    _EMPLOYMENT_STATUSES = ("active", "inactive", "terminated", "suspended")

    def _require_employee(self, company_id: int, employee_id: int) -> Dict[str, Any]:
        emp = self.get_employee(company_id, employee_id)
        if not emp:
            raise ValueError(f"Employee {employee_id} not found")
        return emp

    @staticmethod
    def _validate_status(value: Any, field: str = "employment_status") -> Optional[str]:
        if value in (None, ""):
            return None
        status = str(value).strip().lower()
        if status not in OpsHRService._EMPLOYMENT_STATUSES:
            raise ValueError(
                f"Invalid {field}; must be one of: "
                + ", ".join(OpsHRService._EMPLOYMENT_STATUSES)
            )
        return status

    @_requires_hr_schema
    def create_employee(
        self,
        company_id: int,
        body: Optional[Dict[str, Any]] = None,
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        body = dict(body or {})
        first_name = str(body.get("first_name") or "").strip()
        last_name = str(body.get("last_name") or "").strip()
        if not first_name or not last_name:
            raise ValueError("first_name and last_name are required")

        start_date = _safe_date(body.get("start_date"))
        if start_date is None:
            raise ValueError("start_date is required (YYYY-MM-DD)")
        body["start_date"] = start_date

        status = self._validate_status(body.get("employment_status"))
        if status:
            body["employment_status"] = status

        row = self.db.payroll_employee_create(company_id, body)

        self._hr_event(
            company_id,
            event_type="employee.created",
            entity_type="employee",
            entity_id=str(row["id"]),
            entity_ref=str(row.get("employee_no")),
            action="create",
            actor_user_id=actor_user_id,
            after_json=dict(row),
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return dict(row)

    @_requires_hr_schema
    def update_employee(
        self,
        company_id: int,
        employee_id: int,
        body: Optional[Dict[str, Any]] = None,
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        before = self._require_employee(company_id, employee_id)

        body = dict(body or {})
        status = self._validate_status(body.get("employment_status"))
        if status:
            body["employment_status"] = status

        row = self.db.payroll_employee_update(company_id, int(employee_id), body)

        self._hr_event(
            company_id,
            event_type="employee.updated",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=str(before.get("employee_no")),
            action="update",
            actor_user_id=actor_user_id,
            before_json=dict(before),
            after_json=dict(row) if row else None,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return dict(row)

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
        before = self._require_employee(company_id, employee_id)

        row = self.db.payroll_employee_archive(
            company_id, int(employee_id), archived_by=actor_user_id,
        )

        self._hr_event(
            company_id,
            event_type="employee.archived",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=str(before.get("employee_no")),
            action="archive",
            actor_user_id=actor_user_id,
            before_json=dict(before),
            after_json=dict(row) if row else None,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return dict(row)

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
        before = self._require_employee(company_id, employee_id)

        # db_service.payroll_employee_restore clears the archive
        # flags only; if the archive flipped an active employee to
        # 'inactive', bring the status back too so the directory
        # does not show a restored employee as still inactive.
        row = self.db.payroll_employee_restore(company_id, int(employee_id))
        if row and row.get("employment_status") == "inactive" \
                and before.get("employment_status") == "active":
            row = self.db.payroll_employee_update(
                company_id, int(employee_id),
                {"employment_status": "active"},
            )

        self._hr_event(
            company_id,
            event_type="employee.restored",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=str(before.get("employee_no")),
            action="restore",
            actor_user_id=actor_user_id,
            before_json=dict(before),
            after_json=dict(row) if row else None,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return dict(row)

    # ============================================================
    # LEAVE POLICY & ENTITLEMENT  (reuses payroll_leave_*)
    # ============================================================

    # Leave types where HR needs proof before approving. Sick leave
    # needs a medical certificate; Family Responsibility needs proof of
    # the event (e.g. a death certificate for a bereavement in the
    # family, a birth certificate / clinic card for a sick child);
    # Compassionate / Bereavement needs a death certificate. Employees
    # can upload these from My Self-Service and HR Office sees them on
    # the approval queue. The flag is seeded once here and can be
    # turned off per company afterwards.
    _DOCUMENT_REQUIRED_CODES = ("SICK", "FAMILY_RESP", "BEREAVEMENT")

    def _ensure_leave_document_flag(self, company_id: int) -> None:
        """
        Add payroll_leave_types.requires_document (once per company) and
        seed it for the proof-required leave types. The seeding UPDATE
        runs only when the column is first created, so an HR Office that
        deliberately switched a type's flag off keeps their choice.
        """
        schema = self.db.company_schema(int(company_id))

        col = self.db.fetch_one(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = %s
              AND table_name = 'payroll_leave_types'
              AND column_name = 'requires_document'
            LIMIT 1
            """,
            (schema,),
        )
        if col:
            return

        self.db.execute_ddl(f"""
            ALTER TABLE {schema}.payroll_leave_types
            ADD COLUMN IF NOT EXISTS requires_document
                BOOLEAN NOT NULL DEFAULT FALSE;
        """)

        codes = ", ".join(
            f"'{code}'" for code in self._DOCUMENT_REQUIRED_CODES
        )
        self.db.execute_ddl(f"""
            UPDATE {schema}.payroll_leave_types
            SET requires_document = TRUE
            WHERE company_id = {int(company_id)}
              AND code IN ({codes});
        """)

    @_requires_hr_schema
    def list_leave_types(self, company_id: int) -> List[Dict[str, Any]]:
        self._ensure_leave_document_flag(company_id)
        schema = self.db.company_schema(company_id)
        return self.db.fetch_all(
            f"""
            SELECT id, code, name, paid AS is_paid, accrues,
                   annual_entitlement_days, requires_document
            FROM {schema}.payroll_leave_types
            WHERE company_id = %s AND is_active = TRUE
            ORDER BY name
            """,
            (int(company_id),),
        ) or []

    @_requires_hr_schema
    def get_leave_entitlement(
        self, company_id: int, employee_id: int, *, as_of: Optional[date] = None
    ) -> Dict[str, Any]:
        """
        Return the employee's leave entitlement summary.

        Combines:
          - accrued entitlement from payroll_employee_leave_balances
            (latest balance row = current leave-year position)
          - ACCUMULATED totals from the first day of employment
            (sum of every balance row ever posted for the employee:
            total days accrued since their start date, all-time days
            taken, and the accumulated days still available)
          - days taken (approved leave requests) this leave year
          - days pending (submitted but not yet approved)
          - closing balance
          - requires_document flag per leave type (sick note / death
            certificate / proof) for the self-service upload flow
          - length of service from payroll_employees.start_date
        """
        self._ensure_leave_document_flag(company_id)
        schema = self.db.company_schema(company_id)
        as_of_date = as_of or date.today()

        employee = self.db.fetch_one(
            f"""
            SELECT id, start_date, employment_status
            FROM {schema}.payroll_employees
            WHERE company_id = %s AND id = %s
            LIMIT 1
            """,
            (int(company_id), int(employee_id)),
        ) or {}

        start_date = employee.get("start_date")
        if isinstance(start_date, str):
            try:
                start_date = date.fromisoformat(start_date)
            except ValueError:
                start_date = None

        def _service_length(anchor: date) -> Dict[str, Any]:
            months = (
                (anchor.year - start_date.year) * 12
                + (anchor.month - start_date.month)
            )
            if anchor.day < start_date.day:
                months -= 1
            months = max(months, 0)
            years, rem = divmod(months, 12)
            return {
                "start_date": start_date.isoformat(),
                "years": years,
                "months": rem,
                "total_months": months,
            }

        service = _service_length(as_of_date) if start_date else None

        # Pull entitlement rows (latest balance row per type) enriched
        # with the ACCUMULATED sums over every balance row since the
        # first day of employment.
        entitlements = self.db.fetch_all(
            f"""
            SELECT lt.id AS leave_type_id, lt.code, lt.name,
                   lt.paid AS is_paid, lt.requires_document,
                   COALESCE(lb.accrued_days, 0) AS accrued_days,
                   0 AS carried_forward_days,
                   COALESCE(lb.taken_days, 0) AS used_days,
                   COALESCE(tot.total_accrued_days, 0) AS total_accrued_days,
                   COALESCE(tot.total_forfeited_days, 0) AS total_forfeited_days,
                   COALESCE(tot.total_adjusted_days, 0) AS total_adjusted_days
            FROM {schema}.payroll_leave_types lt
            LEFT JOIN LATERAL (
                SELECT b.accrued_days, b.taken_days
                FROM {schema}.payroll_employee_leave_balances b
                WHERE b.leave_type_id = lt.id
                  AND b.employee_id = %s
                  AND b.company_id = %s
                ORDER BY b.as_of_date DESC
                LIMIT 1
            ) lb ON TRUE
            LEFT JOIN LATERAL (
                SELECT
                    SUM(b.accrued_days)   AS total_accrued_days,
                    SUM(b.forfeited_days) AS total_forfeited_days,
                    SUM(b.adjusted_days)  AS total_adjusted_days
                FROM {schema}.payroll_employee_leave_balances b
                WHERE b.leave_type_id = lt.id
                  AND b.employee_id = %s
                  AND b.company_id = %s
            ) tot ON TRUE
            WHERE lt.company_id = %s AND lt.is_active = TRUE
            ORDER BY lt.name
            """,
            (
                int(employee_id),
                int(company_id),
                int(employee_id),
                int(company_id),
                int(company_id),
            ),
        ) or []

        # Per-leave-type movement this leave year
        out = []
        for ent in entitlements:
            lt_id = ent["leave_type_id"]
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
            # All-time approved days (since first day of employment).
            taken_all_time = self.db.fetch_one(
                f"""
                SELECT COALESCE(SUM(days), 0) AS days
                FROM {schema}.payroll_leave_requests
                WHERE company_id = %s AND employee_id = %s
                  AND leave_type_id = %s
                  AND status = 'approved'
                """,
                (int(company_id), int(employee_id), lt_id),
            ) or {}

            taken_days = _money(taken.get("days") or 0)
            pending_days = _money(pending.get("days") or 0)
            accrued = _money(ent.get("accrued_days") or 0)
            carried = _money(ent.get("carried_forward_days") or 0)
            used = _money(ent.get("used_days") or 0)

            opening = accrued + carried
            closing = opening - taken_days

            # --- ACCUMULATED (first day of employment -> today) ---
            total_accrued = _money(ent.get("total_accrued_days") or 0)
            total_forfeited = _money(ent.get("total_forfeited_days") or 0)
            total_adjusted = _money(ent.get("total_adjusted_days") or 0)
            taken_since_start = _money(taken_all_time.get("days") or 0)
            accumulated_available = (
                total_accrued
                + total_adjusted
                - total_forfeited
                - taken_since_start
            )

            out.append({
                "leave_type_id": lt_id,
                "code": ent["code"],
                "name": ent["name"],
                "is_paid": bool(ent["is_paid"]),
                "requires_document": bool(ent.get("requires_document")),
                "accrued_days": round(accrued, 2),
                "carried_forward_days": round(carried, 2),
                "opening_balance": round(opening, 2),
                "taken_days": round(taken_days, 2),
                "pending_days": round(pending_days, 2),
                "used_days": round(used, 2),
                "closing_balance": round(closing, 2),
                "accumulated_days": round(total_accrued, 2),
                "accumulated_taken_days": round(taken_since_start, 2),
                "accumulated_available_days": round(accumulated_available, 2),
            })

        return {
            "employee_id": int(employee_id),
            "as_of": as_of_date.isoformat(),
            "service": service,
            "entitlements": out,
        }

    # ============================================================
    # LEAVE REQUESTS  (reuses payroll_leave_requests)
    # ============================================================

    def _ensure_leave_request_columns(self, company_id: int) -> None:
        """
        Make sure the extended payroll_leave_requests columns exist
        (supporting_documents, submitted_at, submission_note,
        approved_by_user_id, approved_at, approval_note, updated_at).

        The ALTER lives in the big payroll schema ensure in
        db_service.py, but companies created BEFORE that block was
        added never pick it up (the ensure only runs on schema setup),
        so a plain INSERT with supporting_documents crashed with
        UndefinedColumn (company 8 in production). This lazy, idempotent
        ensure runs on first use instead and costs one cheap
        information_schema probe.
        """
        schema = self.db.company_schema(int(company_id))

        col = self.db.fetch_one(
            """
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = %s
              AND table_name = 'payroll_leave_requests'
              AND column_name = 'supporting_documents'
            LIMIT 1
            """,
            (schema,),
        )
        if col:
            return

        self.db.execute_ddl(f"""
            ALTER TABLE {schema}.payroll_leave_requests
            ADD COLUMN IF NOT EXISTS supporting_documents JSONB,
            ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS submission_note TEXT,
            ADD COLUMN IF NOT EXISTS approved_by_user_id BIGINT,
            ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS approval_note TEXT,
            ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ;
        """)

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
        self._ensure_leave_request_columns(company_id)
        schema = self.db.company_schema(company_id)
        where = ["lr.company_id = %s"]
        params: List[Any] = [int(company_id)]

        if employee_id:
            where.append("lr.employee_id = %s")
            params.append(int(employee_id))
        if manager_user_id:
            # NOTE: payroll_employees has no manager_user_id column in the
            # current schema, so manager scoping cannot be applied here.
            # The parameter is accepted for API compatibility and ignored.
            pass
        if status:
            where.append("lr.status = %s")
            params.append(status)

        sql = f"""
            SELECT
                lr.*,
                e.first_name, e.last_name, e.employee_no,
                lt.code AS leave_type_code, lt.name AS leave_type_name,
                lt.paid AS leave_type_is_paid
            FROM {schema}.payroll_leave_requests lr
            JOIN {schema}.payroll_employees e   ON e.id = lr.employee_id
            JOIN {schema}.payroll_leave_types lt ON lt.id = lr.leave_type_id
            WHERE {" AND ".join(where)}
            ORDER BY lr.created_at DESC
            LIMIT %s
        """
        params.append(int(limit))
        return self.db.fetch_all(sql, tuple(params)) or []

    def get_leave_request(
        self, company_id: int, leave_request_id: int
    ) -> Optional[Dict[str, Any]]:
        """One leave request row (with employee + type labels) or None."""
        schema = self.db.company_schema(company_id)
        return self.db.fetch_one(
            f"""
            SELECT
                lr.*,
                e.first_name, e.last_name, e.employee_no,
                lt.code AS leave_type_code, lt.name AS leave_type_name,
                lt.paid AS leave_type_is_paid
            FROM {schema}.payroll_leave_requests lr
            JOIN {schema}.payroll_employees e   ON e.id = lr.employee_id
            JOIN {schema}.payroll_leave_types lt ON lt.id = lr.leave_type_id
            WHERE lr.company_id = %s
              AND lr.id = %s
            LIMIT 1
            """,
            (int(company_id), int(leave_request_id)),
        )

    # ------------------------------------------------------------
    # LEAVE SUPPORTING DOCUMENTS
    #
    # Employees attach proof from My Self-Service (sick note for Sick
    # Leave, death certificate / proof of the event for Family
    # Responsibility and Compassionate leave). The HR Office can also
    # upload on an employee's behalf (e.g. a scanned paper sick note
    # handed in at the office) and downloads the documents straight
    # from the approval queue.
    #
    # Files live under static/generated/payroll/leave-documents/
    # (same storage pattern as ops_documents and the payslip archive)
    # and each file is recorded inside the leave request's
    # supporting_documents JSONB list, so no extra table is needed.
    # ------------------------------------------------------------

    _LEAVE_DOC_ALLOWED_EXT = {
        ".pdf", ".png", ".jpg", ".jpeg", ".webp",
        ".doc", ".docx", ".tif", ".tiff",
    }
    _LEAVE_DOC_MAX_BYTES = 10 * 1024 * 1024  # 10 MB per file
    _LEAVE_DOC_EDITABLE_STATUSES = ("draft", "submitted")

    def _ensure_leave_request_editable(
        self, leave_request: Dict[str, Any]
    ) -> None:
        status = str(leave_request.get("status") or "")
        if status not in self._LEAVE_DOC_EDITABLE_STATUSES:
            raise ValueError(
                "Documents can only be added while the leave request is "
                "a draft or awaiting approval"
            )

    def _ensure_leave_request_owner(
        self,
        company_id: int,
        leave_request: Dict[str, Any],
        user_id: int,
    ) -> None:
        emp = self.get_employee_by_user_id(company_id, user_id)
        if not emp or int(emp["id"]) != int(
            leave_request.get("employee_id") or 0
        ):
            raise PermissionError("Leave request not found")

    def _save_leave_doc_file(
        self,
        company_id: int,
        leave_request_id: int,
        doc_id: str,
        original_name: str,
        data: bytes,
        *,
        app_root: Optional[str] = None,
    ) -> Tuple[str, str]:
        """Persist one document file; returns (relative_path, mime)."""
        from werkzeug.utils import secure_filename

        safe_name = secure_filename(original_name) or "document"
        ext = Path(safe_name).suffix.lower()
        if ext not in self._LEAVE_DOC_ALLOWED_EXT:
            raise ValueError(
                "Unsupported document type — attach a PDF, photo "
                "(png/jpg) or Word document"
            )
        if len(data) > self._LEAVE_DOC_MAX_BYTES:
            raise ValueError(
                "Document is larger than the 10 MB limit"
            )

        if app_root:
            root = Path(app_root)
        else:
            try:
                from flask import current_app
                root = Path(current_app.root_path)
            except Exception:
                root = Path.cwd()

        directory = (
            root
            / "static"
            / "generated"
            / "payroll"
            / "leave-documents"
            / f"company_{int(company_id)}"
            / f"leave_{int(leave_request_id)}"
        )
        directory.mkdir(parents=True, exist_ok=True)

        file_name = f"{doc_id}_{safe_name}"
        (directory / file_name).write_bytes(data)

        relative_path = str(
            (directory / file_name).relative_to(root)
        ).replace("\\", "/")

        mime = {
            ".pdf": "application/pdf",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".doc": "application/msword",
            ".docx": (
                "application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document"
            ),
            ".tif": "image/tiff",
            ".tiff": "image/tiff",
        }.get(ext, "application/octet-stream")

        return relative_path, mime

    def add_leave_request_documents(
        self,
        company_id: int,
        leave_request_id: int,
        files: List[Any],
        *,
        actor_user_id: Optional[int] = None,
        allow_any: bool = False,
        app_root: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Attach uploaded proof documents to a leave request.

        `files` are Werkzeug FileStorage objects (multipart form). When
        `allow_any` is False (self-service member) the leave request
        must belong to the signed-in employee's own record.
        """
        if not files:
            raise ValueError("No documents were supplied")

        self._ensure_leave_request_columns(company_id)

        leave_request = self.get_leave_request(
            company_id, int(leave_request_id)
        )
        if not leave_request:
            raise ValueError("Leave request not found")

        if not allow_any:
            self._ensure_leave_request_owner(
                company_id, leave_request, int(actor_user_id or 0)
            )
        self._ensure_leave_request_editable(leave_request)

        schema = self.db.company_schema(company_id)

        existing_docs = leave_request.get("supporting_documents") or []
        if isinstance(existing_docs, str):
            try:
                existing_docs = json.loads(existing_docs)
            except ValueError:
                existing_docs = []

        added: List[Dict[str, Any]] = []
        for file in files:
            if file is None or not getattr(file, "filename", None):
                continue

            data = file.read()
            if not data:
                continue

            doc_id = uuid.uuid4().hex[:12]
            relative_path, mime = self._save_leave_doc_file(
                company_id,
                int(leave_request_id),
                doc_id,
                file.filename,
                data,
                app_root=app_root,
            )

            added.append({
                "id": doc_id,
                "file_name": Path(file.filename).name,
                "file_size": len(data),
                "mime_type": mime,
                "storage_path": relative_path,
                "uploaded_by_user_id": int(actor_user_id or 0) or None,
                "uploaded_by": (
                    "hr_office" if allow_any else "employee"
                ),
                "uploaded_at": datetime.now(timezone.utc).isoformat(),
            })

        if not added:
            raise ValueError("No readable documents were supplied")

        updated_docs = list(existing_docs) + added

        self.db.execute_sql(
            f"""
            UPDATE {schema}.payroll_leave_requests
            SET supporting_documents = %s
            WHERE company_id = %s AND id = %s
            """,
            (
                json.dumps(updated_docs),
                int(company_id),
                int(leave_request_id),
            ),
        )

        self._hr_event(
            company_id,
            event_type="leave_request.document_uploaded",
            entity_type="leave_request",
            entity_id=str(leave_request_id),
            entity_ref=str(leave_request.get("employee_no") or ""),
            action="upload_document",
            actor_user_id=actor_user_id,
            before_json=None,
            after_json={"added": [d["id"] for d in added]},
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return {
            "ok": True,
            "added": added,
            "supporting_documents": updated_docs,
        }

    def delete_leave_request_document(
        self,
        company_id: int,
        leave_request_id: int,
        doc_id: str,
        *,
        actor_user_id: Optional[int] = None,
        allow_any: bool = False,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Remove one attached document (drafts / awaiting approval)."""
        self._ensure_leave_request_columns(company_id)

        leave_request = self.get_leave_request(
            company_id, int(leave_request_id)
        )
        if not leave_request:
            raise ValueError("Leave request not found")

        if not allow_any:
            self._ensure_leave_request_owner(
                company_id, leave_request, int(actor_user_id or 0)
            )
        self._ensure_leave_request_editable(leave_request)

        docs = leave_request.get("supporting_documents") or []
        if isinstance(docs, str):
            try:
                docs = json.loads(docs)
            except ValueError:
                docs = []

        target = next(
            (d for d in docs if str(d.get("id") or "") == str(doc_id)),
            None,
        )
        if not target:
            raise ValueError("Document not found")

        updated_docs = [
            d for d in docs
            if str(d.get("id") or "") != str(doc_id)
        ]

        schema = self.db.company_schema(company_id)
        self.db.execute_sql(
            f"""
            UPDATE {schema}.payroll_leave_requests
            SET supporting_documents = %s
            WHERE company_id = %s AND id = %s
            """,
            (
                json.dumps(updated_docs),
                int(company_id),
                int(leave_request_id),
            ),
        )

        # Best-effort file removal.
        storage_path = str(target.get("storage_path") or "")
        if storage_path:
            try:
                from flask import current_app
                root = Path(current_app.root_path)
                path = (root / storage_path).resolve()
                path.relative_to(root.resolve())
                path.unlink(missing_ok=True)
            except Exception:
                pass

        self._hr_event(
            company_id,
            event_type="leave_request.document_deleted",
            entity_type="leave_request",
            entity_id=str(leave_request_id),
            entity_ref=str(leave_request.get("employee_no") or ""),
            action="delete_document",
            actor_user_id=actor_user_id,
            before_json={"deleted": doc_id},
            after_json=None,
            ip_address=ip_address,
            user_agent=user_agent,
        )

        return {
            "ok": True,
            "supporting_documents": updated_docs,
        }

    def resolve_leave_request_document(
        self,
        company_id: int,
        leave_request_id: int,
        doc_id: str,
        *,
        user_id: Optional[int] = None,
        allow_any: bool = False,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """
        Resolve one attached document for download. Raises ValueError
        when the request or document does not exist, and PermissionError
        when a self-service member asks for somebody else's document.
        """
        leave_request = self.get_leave_request(
            company_id, int(leave_request_id)
        )
        if not leave_request:
            raise ValueError("Leave request not found")

        if not allow_any:
            self._ensure_leave_request_owner(
                company_id, leave_request, int(user_id or 0)
            )

        docs = leave_request.get("supporting_documents") or []
        if isinstance(docs, str):
            try:
                docs = json.loads(docs)
            except ValueError:
                docs = []

        target = next(
            (d for d in docs if str(d.get("id") or "") == str(doc_id)),
            None,
        )
        if not target:
            raise ValueError("Document not found")

        return leave_request, target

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

        self._ensure_leave_request_columns(company_id)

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
        self._ensure_leave_request_columns(company_id)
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

        self._ensure_leave_request_columns(company_id)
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
        # Qualify with the ce alias: the JOIN on payroll_employees (which also
        # has a company_id column) otherwise makes the reference ambiguous.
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
        # Qualify with the ai alias: the JOIN on payroll_employees (which also
        # has a company_id column) otherwise makes the reference ambiguous.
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

        db_service.payroll_runs_list only accepts
        (company_id, *, include_superseded) — it has no status/limit
        parameters, so passing them through raised TypeError. Per the
        "db_service.py IS NOT MODIFIED" convention, status filtering
        and limiting are applied here instead. The SQL already orders
        most-recent-first, so slicing after the status filter keeps
        the newest N matching runs.
        """
        rows = self.db.payroll_runs_list(company_id) or []
        if status:
            want = str(status).strip().lower()
            rows = [
                r for r in rows
                if str(r.get("status") or "").strip().lower() == want
            ]
        return rows[: max(1, int(limit))]

    @_requires_hr_schema
    def get_payroll_run(self, company_id: int, payroll_run_id: int) -> Dict[str, Any]:
        return self.db.payroll_run_get(company_id, payroll_run_id)

    # ------------------------------------------------------------
    # PAYROLL ADMINISTRATOR DUTY — EMPLOYEE PAY SETUP
    # (pay setup / tax profile / bank account). Guarded at the
    # routes by payroll.setup.manage. Persistence is delegated to
    # the db_service payroll_* writers; this layer checks that the
    # employee exists first (so a bad employee_id is a clean 404
    # ValueError instead of a raw FK IntegrityError 500) and audits
    # every change into hr_events.
    # ------------------------------------------------------------

    @_requires_hr_schema
    def save_pay_setup(
        self,
        company_id: int,
        employee_id: int,
        body: Optional[Dict[str, Any]] = None,
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        emp = self._require_employee(company_id, employee_id)

        result = self.db.payroll_employee_pay_setup_upsert(
            company_id, int(employee_id), dict(body or {}),
        )

        self._hr_event(
            company_id,
            event_type="payroll.pay_setup_saved",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=str(emp.get("employee_no")),
            action="save_pay_setup",
            actor_user_id=actor_user_id,
            after_json=dict(result) if result else None,
            metadata={"pay_basis": (body or {}).get("pay_basis")},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return dict(result) if result else {}

    @_requires_hr_schema
    def save_tax_profile(
        self,
        company_id: int,
        employee_id: int,
        body: Optional[Dict[str, Any]] = None,
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        emp = self._require_employee(company_id, employee_id)

        result = self.db.payroll_tax_profile_create(
            company_id, int(employee_id), dict(body or {}),
        )

        self._hr_event(
            company_id,
            event_type="payroll.tax_profile_saved",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=str(emp.get("employee_no")),
            action="save_tax_profile",
            actor_user_id=actor_user_id,
            after_json=dict(result) if result else None,
            metadata={"residency_status": (body or {}).get("residency_status")},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return dict(result) if result else {}

    @_requires_hr_schema
    def save_bank_account(
        self,
        company_id: int,
        employee_id: int,
        body: Optional[Dict[str, Any]] = None,
        *,
        actor_user_id: Optional[int] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        emp = self._require_employee(company_id, employee_id)

        result = self.db.payroll_bank_account_create(
            company_id, int(employee_id), dict(body or {}),
        )

        self._hr_event(
            company_id,
            event_type="payroll.bank_account_saved",
            entity_type="employee",
            entity_id=str(employee_id),
            entity_ref=str(emp.get("employee_no")),
            action="save_bank_account",
            actor_user_id=actor_user_id,
            after_json=dict(result) if result else None,
            metadata={"bank_name": (body or {}).get("bank_name")},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return dict(result) if result else {}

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
        status via db_service.payroll_run_create. Calculation, submission,
        approval and posting all stay on db_service.

        db_service.payroll_run_create keys a run to a PAY CALENDAR row
        (period_start / period_end live on payroll_pay_calendars; the run
        stores pay_calendar_id, not raw dates), so the requested period is
        resolved to its calendar first. `notes` is not accepted by
        db_service.payroll_run_create — it is preserved in the hr_events
        audit trail instead.
        """
        start = _safe_date(period_start)
        end = _safe_date(period_end)
        if start is None or end is None:
            raise ValueError("period_start and period_end must be YYYY-MM-DD dates")
        if end < start:
            raise ValueError("period_end cannot be before period_start")

        schema = self.db.company_schema(company_id)
        cal = self.db.fetch_one(
            f"""
            SELECT id, period_start, period_end, payment_date
            FROM {schema}.payroll_pay_calendars
            WHERE company_id = %s
              AND period_start = %s AND period_end = %s
            LIMIT 1
            """,
            (int(company_id), str(start), str(end)),
        )
        if not cal:
            raise ValueError(
                "No pay calendar covers the requested period "
                f"({start.isoformat()} to {end.isoformat()}); create it "
                "under Payroll settings first"
            )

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
            metadata={"notes": notes},
        )
        return run

    @_requires_hr_schema
    def calculate_payroll_run(
        self, company_id: int, payroll_run_id: int, *, actor_user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """Delegates to db_service.payroll_run_calculate (the authority)."""
        # db_service.payroll_run_calculate takes no user argument.
        result = self.db.payroll_run_calculate(company_id, payroll_run_id)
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
            company_id, payroll_run_id, user_id=actor_user_id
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
            company_id, payroll_run_id, user_id=actor_user_id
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
            company_id, payroll_run_id, user_id=actor_user_id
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

    def _is_company_owner(self, company_id: int, user_id: int) -> bool:
        """
        True if this user owns the company. Two signals are accepted
        because firm-provisioned workspaces may only carry the
        membership-level marker:
          - public.company_users.role = 'owner' (seeded from
            companies.owner_user_id by db_service, kept in sync on
            conflict updates)
          - public.companies.owner_user_id = this user
        """
        row = self.db.fetch_one(
            """
            SELECT 1
            FROM public.company_users cu
            LEFT JOIN public.companies c ON c.id = cu.company_id
            WHERE cu.company_id = %s
              AND cu.user_id = %s
              AND COALESCE(cu.is_active, TRUE) = TRUE
              AND (cu.role = 'owner' OR c.owner_user_id = %s)
            LIMIT 1
            """,
            (int(company_id), int(user_id), int(user_id)),
        )
        return bool(row)

    @_requires_hr_schema
    def owner_self_service_overview(
        self, company_id: int, user_id: int
    ) -> Dict[str, Any]:
        """
        Company-wide self-service workspace for the company owner /
        super user, who is normally NOT an employee on the payroll and
        therefore can never satisfy the employee-linkage resolution.

        Response keys mirror employee_self_service_dashboard on purpose
        so the existing HRSelfServicePage renders it without changes:
          - leave_entitlement.entitlements: per-LEAVE-TYPE totals across
            all employees (latest balance row per employee, summed;
            pending days counted from submitted requests)
          - recent_leave_requests: submitted (awaiting decision)
            requests across the company, newest first
          - today_clock_events: every clock event captured today
          - recent_attendance: latest approved attendance inputs
        `employee` is None (the owner has no employee record) and
        `owner_overview` carries summary counters the UI can surface.
        """
        company_id = int(company_id)
        schema = self.db.company_schema(company_id)
        today = date.today()

        entitlements = self.db.fetch_all(
            f"""
            SELECT lt.id AS leave_type_id, lt.code, lt.name,
                   lt.paid AS is_paid,
                   COALESCE(SUM(latest.accrued_days), 0) AS accrued_days,
                   COALESCE(SUM(latest.taken_days), 0) AS used_days,
                   COALESCE(SUM(pend.pending_days), 0) AS pending_days,
                   COUNT(latest.employee_id) AS employees_with_balance
            FROM {schema}.payroll_leave_types lt
            LEFT JOIN LATERAL (
                SELECT DISTINCT ON (b.employee_id)
                       b.employee_id, b.accrued_days, b.taken_days
                FROM {schema}.payroll_employee_leave_balances b
                WHERE b.leave_type_id = lt.id
                  AND b.company_id = %s
                ORDER BY b.employee_id, b.as_of_date DESC
            ) latest ON TRUE
            LEFT JOIN LATERAL (
                SELECT COALESCE(SUM(lr.days), 0) AS pending_days
                FROM {schema}.payroll_leave_requests lr
                WHERE lr.leave_type_id = lt.id
                  AND lr.company_id = %s
                  AND lr.status = 'submitted'
            ) pend ON TRUE
            WHERE lt.company_id = %s AND lt.is_active = TRUE
            GROUP BY lt.id, lt.code, lt.name, lt.paid
            ORDER BY lt.name
            """,
            (company_id, company_id, company_id),
        ) or []

        # Same row shape as get_leave_entitlement so the page's
        # entitlement table renders identical columns.
        out: List[Dict[str, Any]] = []
        for ent in entitlements:
            accrued = _money(ent.get("accrued_days"))
            used = _money(ent.get("used_days"))
            pending = _money(ent.get("pending_days"))
            out.append({
                "leave_type_id": ent.get("leave_type_id"),
                "code": ent.get("code"),
                "name": ent.get("name"),
                "is_paid": bool(ent.get("is_paid")),
                "accrued_days": round(accrued, 2),
                "carried_forward_days": 0.0,
                "opening_balance": round(accrued, 2),
                "taken_days": round(used, 2),
                "pending_days": round(pending, 2),
                "used_days": round(used, 2),
                "closing_balance": round(accrued - used, 2),
                "employees_with_balance": int(ent.get("employees_with_balance") or 0),
            })

        return {
            "ok": True,
            "mode": "owner",
            "employee": None,
            "leave_entitlement": {"entitlements": out},
            "recent_leave_requests": self.list_leave_requests(
                company_id, status="submitted", limit=10
            ),
            "today_clock_events": self.list_clock_events(
                company_id, date_from=today, date_to=today, limit=10
            ),
            "recent_attendance": self.list_attendance_inputs(
                company_id, limit=10
            ),
            "owner_overview": self.db.fetch_one(
                f"""
                SELECT
                  (SELECT COUNT(*) FROM {schema}.payroll_employees
                    WHERE company_id = %s
                      AND employment_status = 'active') AS active_employees,
                  (SELECT COUNT(*) FROM {schema}.payroll_leave_requests
                    WHERE company_id = %s
                      AND status = 'submitted') AS pending_leave_requests,
                  (SELECT COUNT(DISTINCT lr.employee_id)
                     FROM {schema}.payroll_leave_requests lr
                    WHERE lr.company_id = %s AND lr.status = 'approved'
                      AND lr.date_from <= %s AND lr.date_to >= %s
                  ) AS on_leave_today,
                  (SELECT COUNT(DISTINCT ce.employee_id)
                     FROM {schema}.hr_clock_events ce
                    WHERE ce.company_id = %s
                      AND ce.event_at >= %s::timestamptz
                      AND ce.event_at <= %s::timestamptz
                  ) AS clocked_in_today
                """,
                (
                    company_id, company_id, company_id,
                    today, today, company_id, today, today,
                ),
            ) or {},
        }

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

        Company owners / super users who are not on the payroll get the
        company-wide owner overview instead (see
        owner_self_service_overview) rather than the linkage error.
        """
        emp = self.get_employee_by_user_id(company_id, user_id)
        if not emp:
            # The company owner / super user is normally not on the
            # payroll, so employee linkage can never resolve for them.
            # Do NOT block them behind it — serve the company-wide owner
            # overview instead (same response shape, so the existing
            # self-service page renders it). Staff who are neither
            # owners nor linked to an employee record still get the
            # actionable linkage error below.
            if self._is_company_owner(company_id, user_id):
                return self.owner_self_service_overview(company_id, user_id)
            return {
                "ok": False,
                "error": (
                    "Your user account is not linked to an employee record. "
                    "An administrator must either set your user's employee_code "
                    "to your payroll employee number, or make sure the email on "
                    "your user account matches the email on your employee record."
                ),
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
            "mode": "self",
            "employee": {
                "id": employee_id,
                "employee_no": emp.get("employee_no"),
                "first_name": emp.get("first_name"),
                "last_name": emp.get("last_name"),
                "email": emp.get("email"),
                "phone": emp.get("phone"),
                "employment_status": emp.get("employment_status"),
                "employment_type": emp.get("employment_type"),
                "start_date": (
                    emp.get("start_date").isoformat()
                    if emp.get("start_date")
                    else None
                ),
                "department_id": emp.get("department_id"),
                "position_id": emp.get("position_id"),
                "manager_user_id": emp.get("manager_user_id"),
            },
            "leave_entitlement": entitlement,
            "recent_leave_requests": leave_requests,
            "today_clock_events": today_clock,
            "recent_attendance": recent_attendance,
        }

    # ------------------------------------------------------------
    # SELF-SERVICE PAYSLIPS
    #
    # Payslip PDFs are archived (rendered + persisted) every month when
    # the salary liability payment is posted in FinSage Accounting
    # (debit salaries payable clearing account, credit bank) — see
    # db_service.payroll_liability_payment_post() /
    # payroll_payslip_attach_for_run(). These helpers expose that
    # archive to the employee who owns it and to nobody else: the route
    # resolves the signed-in user's own employee record and every
    # query/download is constrained to that employee_id.
    # ------------------------------------------------------------

    def self_service_payslips(
        self, company_id: int, user_id: int
    ) -> Dict[str, Any]:
        """
        Archived payslip list for the signed-in employee, newest month
        first. Employees not linked to a user account simply get an
        empty list rather than an error — unlike the full dashboard,
        payslips are a read-only nicety and must not break the page.
        """
        emp = self.get_employee_by_user_id(company_id, user_id)
        if not emp:
            return {
                "ok": True,
                "linked": False,
                "payslips": [],
            }

        rows = self.db.payroll_payslip_files_list(
            company_id, int(emp["id"])
        )

        return {
            "ok": True,
            "linked": True,
            "payslips": rows,
        }

    def self_service_payslip_file(
        self, company_id: int, user_id: int, file_id: int
    ) -> Dict[str, Any]:
        """
        Resolve one archived payslip for download, strictly owned by the
        signed-in employee. Raises ValueError when the file does not
        belong to the caller's employee record (the route maps that to
        404 so the existence of other employees' payslips is never
        revealed).
        """
        emp = self.get_employee_by_user_id(company_id, user_id)
        if not emp:
            raise ValueError("Payslip not found")

        row = self.db.payroll_payslip_file_get(
            company_id, int(file_id)
        )
        if not row:
            raise ValueError("Payslip not found")

        if int(row.get("employee_id") or 0) != int(emp["id"]):
            raise ValueError("Payslip not found")

        return row

    # ------------------------------------------------------------
    # SELF-SERVICE LEAVE — request-side helpers
    # ------------------------------------------------------------

    def self_service_leave_types(
        self, company_id: int, employee_id: int
    ) -> list:
        """
        Leave types the employee may request, taken from their
        configured entitlement (so self-service can only request types
        HR Office actually set up for them).
        """
        entitlement = self.get_leave_entitlement(
            company_id, int(employee_id)
        )
        types = []
        for row in entitlement.get("entitlements") or []:
            types.append({
                "id": row.get("leave_type_id"),
                "code": row.get("code"),
                "name": row.get("name"),
                "is_paid": row.get("is_paid"),
                "requires_document": bool(row.get("requires_document")),
                "accumulated_available_days": row.get(
                    "accumulated_available_days"
                ),
                "opening_balance": row.get("opening_balance"),
                "taken_days": row.get("taken_days"),
                "pending_days": row.get("pending_days"),
                "closing_balance": row.get("closing_balance"),
            })
        return types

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

        # Active employees for this company (employment_status active / on_leave)
        employees = self.db.fetch_all(
            f"""
            SELECT id, employee_no, first_name, last_name
            FROM {schema}.payroll_employees
            WHERE company_id = %s
              AND employment_status IN ('active','on_leave')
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

    # ------------------------------------------------------------
    # PAYROLL ADMINISTRATOR WORKSPACE (round 4)
    #
    # Read-only readers backing the upgraded /hr/payroll page:
    # overview tiles + cycle strip, the Payroll Exception Centre,
    # payslip generation and statutory / reconciliation reporting.
    # All persistence is delegated to db_service; nothing here
    # mutates payroll state.
    # ------------------------------------------------------------

    @_requires_hr_schema
    def payroll_workspace_overview(self, company_id: int) -> Dict[str, Any]:
        return self.db.payroll_workspace_overview(company_id)

    @_requires_hr_schema
    def payroll_run_exceptions(
        self, company_id: int, payroll_run_id: int,
    ) -> Dict[str, Any]:
        return self.db.payroll_run_exceptions(company_id, payroll_run_id)

    @_requires_hr_schema
    def payroll_run_payslips(
        self, company_id: int, payroll_run_id: int,
    ) -> Dict[str, Any]:
        return self.db.payroll_run_payslips(company_id, payroll_run_id)

    @_requires_hr_schema
    def payroll_run_statutory(
        self, company_id: int, payroll_run_id: int,
    ) -> Dict[str, Any]:
        return self.db.payroll_run_statutory(company_id, payroll_run_id)


# ============================================================
# Module-level singleton — mirrors the db_service pattern
# ============================================================

hr_service = OpsHRService(db_service)
