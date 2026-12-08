"""FinSage AAR — data service for the Audit & Assurance entities.

This module holds ALL the SQL for the AAR audit tables, so the route
blueprints stay thin (matching the existing convention where route files call
typed db_service methods and contain no raw SQL). It is exposed as the
singleton ``aar_data`` and mirrors the db_service method shape:

    list_<entity>(company_id, ...)        -> list[dict]
    get_<entity>(company_id, id)          -> dict | None
    create_<entity>(company_id, engagement_id, fields, actor) -> int (new id)
    update_<entity>(company_id, id, fields, actor) -> bool
    set_<entity>_status(company_id, id, status, actor) -> bool

Every method:
  * resolves the firm schema via db_service.company_schema(company_id)
  * scopes every query by company_id (tenancy guard)
  * accepts an optional ``cur`` so a route handler can run several ops + the
    audit log inside one ``db_service.transaction()``
  * uses %s placeholders (psycopg2 style) and RealDictCursor dict rows

Field whitelists prevent mass-assignment: only the columns listed for each
entity can be written by create/update.
"""
from __future__ import annotations

from typing import Any, Optional

from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _schema, _content_hash, _to_json,
)

try:
    from BackEnd.Services.db_service import db_service
except Exception:  # pragma: no cover — standalone import for tooling/tests
    db_service = None  # type: ignore


# ─────────────────────────────────────────────────────────────────────────────
# Field whitelists (mass-assignment protection)
# ─────────────────────────────────────────────────────────────────────────────
FIELDS = {
    "audit_plans": ["strategy", "scope", "approach", "timeline", "reporting_framework",
                    "materiality_reference", "plan_status"],
    "audit_materiality": ["benchmark", "benchmark_amount", "materiality_amount",
                          "performance_materiality", "specific_materiality", "percentage",
                          "basis_notes", "status"],
    "audit_risk_register": ["risk_type", "area", "description", "rating", "response",
                            "owner_user_id", "status"],
    "audit_procedures": ["risk_id", "assertion", "procedure_type", "description",
                         "sample_size", "sample_method", "status", "linked_working_paper_id",
                         "result_summary"],
    "audit_evidence": ["procedure_id", "evidence_type", "file_ref", "file_name",
                       "source_hash", "sufficiency", "appropriateness", "notes"],
    "audit_findings": ["procedure_id", "finding_type", "severity", "description",
                       "recommendation", "status"],
    "audit_adjustments": ["account_code", "account_name", "debit", "credit", "rationale", "status"],
    "audit_conclusions": ["going_concern", "subsequent_events", "misstatement_summary",
                          "uncorrected_misstatements", "evidence_sufficiency", "opinion_type",
                          "opinion_basis"],
    "audit_reports": ["report_type", "framework", "opinion_type", "content_json",
                      "status", "jurisdiction"],
    "management_letters": ["letter_type", "content_json", "status", "recipient"],
}

# tables that carry a `status` column (eligible for set_<entity>_status)
HAS_STATUS = {
    "audit_plans", "audit_materiality", "audit_risk_register", "audit_procedures",
    "audit_findings", "audit_adjustments", "audit_reports", "management_letters",
}


class AarDataService:
    """All AAR audit-entity persistence. Stateless except for the db_service ref."""

    # ── low-level shims (cur-aware) ──────────────────────────────────────────
    def _sch(self, company_id: int) -> str:
        return _schema(db_service, company_id)

    def _fetch_all(self, sql, params, cur=None):
        if cur is not None:
            cur.execute(sql, tuple(params))
            return list(cur.fetchall())
        return db_service.fetch_all(sql, tuple(params)) or []

    def _fetch_one(self, sql, params, cur=None):
        if cur is not None:
            cur.execute(sql, tuple(params))
            return cur.fetchone()
        return db_service.fetch_one(sql, tuple(params))

    def _exec(self, sql, params, cur=None, commit=True):
        if cur is not None:
            cur.execute(sql, tuple(params))
            return None
        return db_service.execute_sql(sql, tuple(params), commit=commit)

    # ── generic CRUD primitives ──────────────────────────────────────────────
    def _create_row(self, company_id, table, engagement_id, fields, actor, allowed, cur=None):
        sch = self._sch(company_id)
        clean = {k: v for k, v in (fields or {}).items() if k in allowed}
        cols = ["company_id", "engagement_id", "created_by", "updated_by"] + list(clean.keys())
        vals = [company_id, engagement_id, actor, actor] + list(clean.values())
        placeholders = ",".join(["%s"] * len(cols))
        sql = f"INSERT INTO {sch}.{table} ({','.join(cols)}) VALUES ({placeholders}) RETURNING id"
        if cur is not None:
            cur.execute(sql, tuple(vals))
            row = cur.fetchone()
            return row["id"] if row else None
        return db_service.execute_sql(sql, tuple(vals))

    def _update_row(self, company_id, table, row_id, fields, actor, allowed, cur=None):
        sch = self._sch(company_id)
        clean = {k: v for k, v in (fields or {}).items() if k in allowed}
        if not clean:
            return False
        sets = [f"{k}=%s" for k in clean] + ["updated_by=%s", "updated_at=NOW()"]
        vals = list(clean.values()) + [actor, row_id, company_id]
        sql = f"UPDATE {sch}.{table} SET {','.join(sets)} WHERE id=%s AND company_id=%s"
        self._exec(sql, vals, cur=cur)
        return True

    def _list_rows(self, company_id, table, where_sql="", params=(), order="id DESC", cur=None):
        sch = self._sch(company_id)
        sql = (f"SELECT * FROM {sch}.{table} "
               f"WHERE company_id=%s AND COALESCE(is_active, TRUE)=TRUE")
        p: list = [company_id]
        if where_sql:
            sql += " AND " + where_sql
            p += list(params)
        sql += f" ORDER BY {order}"
        return self._fetch_all(sql, p, cur=cur)

    def _get_row(self, company_id, table, row_id, cur=None):
        sch = self._sch(company_id)
        return self._fetch_one(
            f"SELECT * FROM {sch}.{table} WHERE id=%s AND company_id=%s",
            (row_id, company_id), cur=cur,
        )

    def _set_status(self, company_id, table, row_id, status, actor, cur=None,
                    extra_sets: Optional[dict] = None):
        sch = self._sch(company_id)
        sets = ["status=%s", "updated_by=%s", "updated_at=NOW()"]
        vals: list = [status, actor]
        if extra_sets:
            for k, v in extra_sets.items():
                sets.append(f"{k}=%s")
                vals.append(v)
        vals += [row_id, company_id]
        sql = f"UPDATE {sch}.{table} SET {','.join(sets)} WHERE id=%s AND company_id=%s"
        self._exec(sql, vals, cur=cur)
        return True

    # ════════════════════════════════════════════════════════════════════════
    # Engagement extension (audit workflow stage on the existing engagements row)
    # ════════════════════════════════════════════════════════════════════════
    AUDIT_STAGES = (
        "proposed", "accepted", "planning", "fieldwork",
        "evidence_review", "completion", "partner_approval", "issued",
    )

    def get_engagement_for_audit(self, company_id, engagement_id, cur=None):
        sch = self._sch(company_id)
        return self._fetch_one(
            f"SELECT id, company_id, customer_id, target_company_id, engagement_type, "
            f"       workflow_stage, status, fiscal_year_end "
            f"FROM {sch}.engagements WHERE id=%s AND company_id=%s",
            (engagement_id, company_id), cur=cur,
        )

    def set_engagement_workflow_stage(self, company_id, engagement_id, stage, actor, cur=None):
        if stage not in self.AUDIT_STAGES:
            return False
        sch = self._sch(company_id)
        self._exec(
            f"UPDATE {sch}.engagements SET workflow_stage=%s, updated_at=NOW() "
            f"WHERE id=%s AND company_id=%s",
            (stage, engagement_id, company_id), cur=cur,
        )
        return True

    # ════════════════════════════════════════════════════════════════════════
    # Per-entity CRUD — each entity is a thin wrapper over the generic primitives
    # ════════════════════════════════════════════════════════════════════════
    def list_audit_plans(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "audit_plans", "engagement_id=%s", [engagement_id], cur=cur)

    def get_audit_plan(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_plans", row_id, cur=cur)

    def create_audit_plan(self, company_id, engagement_id, fields, actor, cur=None):
        return self._create_row(company_id, "audit_plans", engagement_id, fields, actor, FIELDS["audit_plans"], cur=cur)

    def update_audit_plan(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "audit_plans", row_id, fields, actor, FIELDS["audit_plans"], cur=cur)

    def set_audit_plan_status(self, company_id, row_id, status, actor, cur=None):
        extra = {}
        if status == "approved":
            extra = {"approved_by": actor, "approved_at": "NOW()"}
        # NOTE: 'NOW()' passed as a literal string would be quoted by psycopg2;
        # for the approved_at we use a separate path to keep it a SQL function.
        if extra and "approved_at" in extra:
            self._set_status_approved(company_id, "audit_plans", row_id, status, actor)
            return True
        return self._set_status(company_id, "audit_plans", row_id, status, actor, cur=cur)

    def _set_status_approved(self, company_id, table, row_id, status, actor):
        sch = self._sch(company_id)
        self._exec(
            f"UPDATE {sch}.{table} SET status=%s, approved_by=%s, approved_at=NOW(), "
            f"updated_by=%s, updated_at=NOW() WHERE id=%s AND company_id=%s",
            (status, actor, actor, row_id, company_id),
        )

    # materiality
    def list_audit_materiality(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "audit_materiality", "engagement_id=%s", [engagement_id], cur=cur)

    def get_audit_materiality(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_materiality", row_id, cur=cur)

    def create_audit_materiality(self, company_id, engagement_id, fields, actor, cur=None):
        return self._create_row(company_id, "audit_materiality", engagement_id, fields, actor, FIELDS["audit_materiality"], cur=cur)

    def update_audit_materiality(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "audit_materiality", row_id, fields, actor, FIELDS["audit_materiality"], cur=cur)

    def set_audit_materiality_status(self, company_id, row_id, status, actor, cur=None):
        if status == "approved":
            self._set_status_approved(company_id, "audit_materiality", row_id, status, actor)
            return True
        return self._set_status(company_id, "audit_materiality", row_id, status, actor, cur=cur)

    # risk register
    def list_audit_risks(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "audit_risk_register", "engagement_id=%s", [engagement_id], cur=cur)

    def get_audit_risk(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_risk_register", row_id, cur=cur)

    def create_audit_risk(self, company_id, engagement_id, fields, actor, cur=None):
        return self._create_row(company_id, "audit_risk_register", engagement_id, fields, actor, FIELDS["audit_risk_register"], cur=cur)

    def update_audit_risk(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "audit_risk_register", row_id, fields, actor, FIELDS["audit_risk_register"], cur=cur)

    def set_audit_risk_status(self, company_id, row_id, status, actor, cur=None):
        extra = {"resolved_at": "NOW()"} if status in ("resolved", "closed") else None
        if extra:
            sch = self._sch(company_id)
            self._exec(
                f"UPDATE {sch}.audit_risk_register SET status=%s, resolved_at=NOW(), "
                f"updated_by=%s, updated_at=NOW() WHERE id=%s AND company_id=%s",
                (status, actor, row_id, company_id), cur=cur,
            )
            return True
        return self._set_status(company_id, "audit_risk_register", row_id, status, actor, cur=cur)

    # procedures
    def list_audit_procedures(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "audit_procedures", "engagement_id=%s", [engagement_id], cur=cur)

    def get_audit_procedure(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_procedures", row_id, cur=cur)

    def create_audit_procedure(self, company_id, engagement_id, fields, actor, cur=None):
        return self._create_row(company_id, "audit_procedures", engagement_id, fields, actor, FIELDS["audit_procedures"], cur=cur)

    def update_audit_procedure(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "audit_procedures", row_id, fields, actor, FIELDS["audit_procedures"], cur=cur)

    def set_audit_procedure_status(self, company_id, row_id, status, actor, cur=None):
        if status == "completed":
            sch = self._sch(company_id)
            self._exec(
                f"UPDATE {sch}.audit_procedures SET status=%s, completed_at=NOW(), completed_by=%s, "
                f"updated_by=%s, updated_at=NOW() WHERE id=%s AND company_id=%s",
                (status, actor, actor, row_id, company_id), cur=cur,
            )
            return True
        return self._set_status(company_id, "audit_procedures", row_id, status, actor, cur=cur)

    # evidence (no status column; soft-delete via is_active)
    def list_audit_evidence(self, company_id, engagement_id, procedure_id=None, cur=None):
        where, params = "engagement_id=%s", [engagement_id]
        if procedure_id:
            where += " AND procedure_id=%s"; params.append(procedure_id)
        return self._list_rows(company_id, "audit_evidence", where, params, cur=cur)

    def get_audit_evidence(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_evidence", row_id, cur=cur)

    def create_audit_evidence(self, company_id, engagement_id, fields, actor, cur=None):
        f = dict(fields or {})
        # auto-stamp obtained_at / obtained_by if not supplied
        f.setdefault("obtained_by", actor)
        return self._create_row(company_id, "audit_evidence", engagement_id, f, actor, FIELDS["audit_evidence"], cur=cur)

    def update_audit_evidence(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "audit_evidence", row_id, fields, actor, FIELDS["audit_evidence"], cur=cur)

    def deactivate_audit_evidence(self, company_id, row_id, actor, cur=None):
        sch = self._sch(company_id)
        self._exec(
            f"UPDATE {sch}.audit_evidence SET is_active=FALSE, updated_by=%s, updated_at=NOW() "
            f"WHERE id=%s AND company_id=%s",
            (actor, row_id, company_id), cur=cur,
        )
        return True

    # findings
    def list_audit_findings(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "audit_findings", "engagement_id=%s", [engagement_id], cur=cur)

    def get_audit_finding(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_findings", row_id, cur=cur)

    def create_audit_finding(self, company_id, engagement_id, fields, actor, cur=None):
        return self._create_row(company_id, "audit_findings", engagement_id, fields, actor, FIELDS["audit_findings"], cur=cur)

    def update_audit_finding(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "audit_findings", row_id, fields, actor, FIELDS["audit_findings"], cur=cur)

    def set_audit_finding_status(self, company_id, row_id, status, actor, cur=None):
        if status in ("cleared", "waived"):
            sch = self._sch(company_id)
            self._exec(
                f"UPDATE {sch}.audit_findings SET status=%s, cleared_at=NOW(), cleared_by=%s, "
                f"updated_by=%s, updated_at=NOW() WHERE id=%s AND company_id=%s",
                (status, actor, actor, row_id, company_id), cur=cur,
            )
            return True
        return self._set_status(company_id, "audit_findings", row_id, status, actor, cur=cur)

    # adjustments — the integration boundary
    def list_audit_adjustments(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "audit_adjustments", "engagement_id=%s", [engagement_id], cur=cur)

    def get_audit_adjustment(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_adjustments", row_id, cur=cur)

    def create_audit_adjustment(self, company_id, engagement_id, fields, actor, cur=None):
        return self._create_row(company_id, "audit_adjustments", engagement_id, fields, actor, FIELDS["audit_adjustments"], cur=cur)

    def update_audit_adjustment(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "audit_adjustments", row_id, fields, actor, FIELDS["audit_adjustments"], cur=cur)

    def submit_audit_adjustment(self, company_id, row_id, actor, cur=None):
        """Mark a proposed adjustment as submitted for journal approval.

        Does NOT post a journal entry. The route handler is expected to create a
        journal draft through the EXISTING journal endpoint and call
        link_audit_adjustment_journal() with the returned draft id. Posting then
        happens through the normal journal approval & posting workflow.
        """
        sch = self._sch(company_id)
        self._exec(
            f"UPDATE {sch}.audit_adjustments SET status='submitted', submitted_by=%s, "
            f"submitted_at=NOW(), updated_by=%s, updated_at=NOW() "
            f"WHERE id=%s AND company_id=%s AND status='proposed'",
            (actor, actor, row_id, company_id), cur=cur,
        )
        return True

    def link_audit_adjustment_journal(self, company_id, row_id, journal_draft_id, posted_journal_id, actor, cur=None):
        sch = self._sch(company_id)
        if posted_journal_id:
            self._exec(
                f"UPDATE {sch}.audit_adjustments SET journal_draft_id=%s, posted_journal_id=%s, "
                f"status='posted', posted_at=NOW(), updated_by=%s, updated_at=NOW() "
                f"WHERE id=%s AND company_id=%s",
                (journal_draft_id, posted_journal_id, actor, row_id, company_id), cur=cur,
            )
        else:
            self._exec(
                f"UPDATE {sch}.audit_adjustments SET journal_draft_id=%s, updated_by=%s, updated_at=NOW() "
                f"WHERE id=%s AND company_id=%s",
                (journal_draft_id, actor, row_id, company_id), cur=cur,
            )
        return True

    # conclusions (one per engagement; upsert)
    def list_audit_conclusions(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "audit_conclusions", "engagement_id=%s", [engagement_id], cur=cur)

    def get_audit_conclusion(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_conclusions", row_id, cur=cur)

    def upsert_audit_conclusion(self, company_id, engagement_id, fields, actor, cur=None):
        sch = self._sch(company_id)
        clean = {k: v for k, v in (fields or {}).items() if k in FIELDS["audit_conclusions"]}
        existing = self._fetch_one(
            f"SELECT id FROM {sch}.audit_conclusions WHERE engagement_id=%s AND company_id=%s "
            f"ORDER BY id DESC LIMIT 1",
            (engagement_id, company_id), cur=cur,
        )
        if existing:
            self._update_row(company_id, "audit_conclusions", existing["id"], clean, actor,
                             FIELDS["audit_conclusions"], cur=cur)
            # stamp concluded_by/at when an opinion is set
            if clean.get("opinion_type"):
                self._exec(
                    f"UPDATE {sch}.audit_conclusions SET concluded_by=%s, concluded_at=NOW() "
                    f"WHERE id=%s AND company_id=%s",
                    (actor, existing["id"], company_id), cur=cur,
                )
            return existing["id"]
        new_id = self._create_row(company_id, "audit_conclusions", engagement_id, clean, actor,
                                  FIELDS["audit_conclusions"], cur=cur)
        if clean.get("opinion_type"):
            self._exec(
                f"UPDATE {sch}.audit_conclusions SET concluded_by=%s, concluded_at=NOW() "
                f"WHERE id=%s AND company_id=%s",
                (actor, new_id, company_id), cur=cur,
            )
        return new_id

    # reports
    def list_audit_reports(self, company_id, engagement_id=None, cur=None):
        where, params = "", []
        if engagement_id:
            where, params = "engagement_id=%s", [engagement_id]
        return self._list_rows(company_id, "audit_reports", where, params, order="id DESC", cur=cur)

    def get_audit_report(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_reports", row_id, cur=cur)

    def create_audit_report(self, company_id, engagement_id, fields, actor, cur=None):
        f = dict(fields or {})
        f.setdefault("status", "draft")
        return self._create_row(company_id, "audit_reports", engagement_id, f, actor, FIELDS["audit_reports"], cur=cur)

    def update_audit_report(self, company_id, row_id, fields, actor, cur=None):
        """Issued reports are immutable — updates are refused once status='issued'."""
        existing = self.get_audit_report(company_id, row_id, cur=cur)
        if not existing:
            return False
        if existing.get("status") == "issued":
            return False
        return self._update_row(company_id, "audit_reports", row_id, fields, actor, FIELDS["audit_reports"], cur=cur)

    def set_audit_report_status(self, company_id, row_id, status, actor, cur=None):
        existing = self.get_audit_report(company_id, row_id, cur=cur)
        if not existing:
            return False
        if existing.get("status") == "issued":
            return False
        return self._set_status(company_id, "audit_reports", row_id, status, actor, cur=cur)

    # ── signatures ───────────────────────────────────────────────────────────
    def list_report_signatures(self, company_id, report_id, cur=None):
        sch = self._sch(company_id)
        return self._fetch_all(
            f"SELECT * FROM {sch}.report_signatures WHERE report_id=%s AND company_id=%s "
            f"ORDER BY signed_at ASC",
            (report_id, company_id), cur=cur,
        )

    def add_report_signature(self, company_id, report_id, signer_user_id, role_on_engagement,
                             credential_ref, ip_address, cur=None):
        sch = self._sch(company_id)
        sig_hash = _content_hash({"report_id": report_id, "signer": signer_user_id,
                                  "role": role_on_engagement, "ts": "now"})
        sql = (f"INSERT INTO {sch}.report_signatures "
               f"(company_id, report_id, signer_user_id, role_on_engagement, credential_ref, "
               f" signature_hash, ip_address) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id")
        params = (company_id, report_id, signer_user_id, role_on_engagement,
                  credential_ref, sig_hash, ip_address)
        if cur is not None:
            cur.execute(sql, params)
            row = cur.fetchone()
            return row["id"] if row else None
        return db_service.execute_sql(sql, params)

    # ── issue + immutable archive (transactional) ────────────────────────────
    def issue_audit_report(self, company_id, report_id, actor, reason, cur=None):
        """Lock the report: stamp content hash, write an immutable report_versions
        row, and set status='issued'. Must run inside db_service.transaction().
        Returns the new version_no, or None if the report is missing or already
        issued."""
        report = self.get_audit_report(company_id, report_id, cur=cur)
        if not report:
            return None
        if report.get("status") == "issued":
            return None
        sch = self._sch(company_id)
        content_json = report.get("content_json") or {}
        content_hash = _content_hash(content_json)
        prev_version = self._fetch_one(
            f"SELECT MAX(version_no) AS v FROM {sch}.report_versions "
            f"WHERE report_id=%s AND company_id=%s",
            (report_id, company_id), cur=cur,
        )
        prev_v = (prev_version or {}).get("v") or 0
        new_version = int(prev_v) + 1
        # carry the report's current version_no forward as the superseded one
        supersedes = report.get("version_no") or new_version
        self._exec(
            f"INSERT INTO {sch}.report_versions "
            f"(company_id, report_id, version_no, content_hash, content_json, reason, "
            f" supersedes_version_id, archived_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (company_id, report_id, new_version, content_hash,
             _to_json(content_json), reason, supersedes, actor), cur=cur,
        )
        self._exec(
            f"UPDATE {sch}.audit_reports SET status='issued', issued_at=NOW(), issued_by=%s, "
            f"version_no=%s, updated_by=%s, updated_at=NOW() WHERE id=%s AND company_id=%s",
            (actor, new_version, actor, report_id, company_id), cur=cur,
        )
        return new_version

    def list_report_versions(self, company_id, report_id, cur=None):
        sch = self._sch(company_id)
        return self._fetch_all(
            f"SELECT id, version_no, content_hash, reason, supersedes_version_id, "
            f"archived_at, archived_by FROM {sch}.report_versions "
            f"WHERE report_id=%s AND company_id=%s ORDER BY version_no DESC",
            (report_id, company_id), cur=cur,
        )

    # ── management letters ───────────────────────────────────────────────────
    def list_management_letters(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "management_letters", "engagement_id=%s", [engagement_id], cur=cur)

    def get_management_letter(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "management_letters", row_id, cur=cur)

    def create_management_letter(self, company_id, engagement_id, fields, actor, cur=None):
        return self._create_row(company_id, "management_letters", engagement_id, fields, actor, FIELDS["management_letters"], cur=cur)

    def update_management_letter(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "management_letters", row_id, fields, actor, FIELDS["management_letters"], cur=cur)

    def set_management_letter_status(self, company_id, row_id, status, actor, cur=None):
        if status == "issued":
            sch = self._sch(company_id)
            self._exec(
                f"UPDATE {sch}.management_letters SET status=%s, issued_at=NOW(), issued_by=%s, "
                f"updated_by=%s, updated_at=NOW() WHERE id=%s AND company_id=%s",
                (status, actor, actor, row_id, company_id), cur=cur,
            )
            return True
        return self._set_status(company_id, "management_letters", row_id, status, actor, cur=cur)

    # ── report templates (jurisdiction-aware, firm-level) ────────────────────
    def list_report_templates(self, company_id, jurisdiction=None, engagement_type=None, cur=None):
        sch = self._sch(company_id)
        where, params = "company_id=%s AND COALESCE(is_active,TRUE)=TRUE", [company_id]
        if jurisdiction:
            where += " AND jurisdiction=%s"; params.append(jurisdiction)
        if engagement_type:
            where += " AND engagement_type=%s"; params.append(engagement_type)
        return self._fetch_all(
            f"SELECT * FROM {sch}.report_templates WHERE {where} ORDER BY jurisdiction, engagement_type",
            params, cur=cur,
        )

    def get_report_template(self, company_id, jurisdiction, engagement_type, cur=None):
        sch = self._sch(company_id)
        return self._fetch_one(
            f"SELECT * FROM {sch}.report_templates "
            f"WHERE company_id=%s AND jurisdiction=%s AND engagement_type=%s "
            f"AND COALESCE(is_active,TRUE)=TRUE LIMIT 1",
            (company_id, jurisdiction, engagement_type), cur=cur,
        )

    # ── engagement summary (roll-up for the audit engagements screen) ────────
    def get_audit_engagement_summary(self, company_id, engagement_id, cur=None):
        sch = self._sch(company_id)
        counts = {}
        for t in ("audit_plans", "audit_materiality", "audit_risk_register", "audit_procedures",
                  "audit_evidence", "audit_findings", "audit_adjustments", "audit_conclusions",
                  "audit_reports", "management_letters"):
            row = self._fetch_one(
                f"SELECT COUNT(*) AS n FROM {sch}.{t} "
                f"WHERE engagement_id=%s AND company_id=%s AND COALESCE(is_active,TRUE)=TRUE",
                (engagement_id, company_id), cur=cur,
            )
            counts[t] = int((row or {}).get("n") or 0)
        return counts


# Singleton, mirroring `db_service = DatabaseService(...)` in db_service.py.
aar_data = AarDataService()
