"""FinSage AI Audit Intelligence — data service for the audit_ai_* entities.

This module holds ALL the SQL for the AI Audit Intelligence tables so the
route blueprints stay thin (matching the established convention where route
files call a typed data service and contain no raw SQL). Exposed as the
singleton ``ai_data``. Mirrors audit_assurance/aar_data_service.py:

    * resolves the firm schema via db_service.company_schema(company_id)
    * scopes EVERY query by company_id (tenancy guard)
    * accepts an optional ``cur`` so several ops + the audit trail can join the
      caller's ``db_service.transaction()``
    * uses %s placeholders and RealDictCursor dict rows
    * field whitelists prevent mass-assignment
"""
from __future__ import annotations

import json as _json_mod
from typing import Any, Optional

from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _schema, _content_hash, _to_json,
)

try:
    from BackEnd.Services.db_service import db_service
except Exception:  # pragma: no cover — standalone import for tooling/tests
    db_service = None  # type: ignore

try:
    from psycopg2.extras import Json as _Json
except Exception:  # pragma: no cover — pure unit-test env may lack psycopg2
    _Json = None  # type: ignore


def _adapt(vals):
    """Adapt Python params for psycopg2: dict/list → JSONB (no default adapter).

    Every JSONB column in the AI schema receives dict/list payloads; without
    this wrapper psycopg2 raises ProgrammingError("can't adapt type 'dict'").
    The dumps callback uses default=str so datetime.date / datetime /
    Decimal values coming back from (or going into) the DB stay serialisable —
    psycopg2's stock Json adapter would raise TypeError on a bare date.
    """
    if _Json is None:
        return list(vals)
    return [
        _Json(v, dumps=lambda o: _json_mod.dumps(o, default=str))
        if isinstance(v, (dict, list)) else v
        for v in vals
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Field whitelists (mass-assignment protection)
# ─────────────────────────────────────────────────────────────────────────────
FIELDS = {
    "audit_ai_data_snapshots": [
        "snapshot_no", "mode", "target_company_id", "period_start", "period_end",
        "prior_period_ends", "status", "record_counts", "content_hash",
        "source_meta", "data_json", "notes",
    ],
    "audit_ai_analysis_runs": [
        "snapshot_id", "mode", "status", "engine_version", "module_set",
        "params", "test_count", "summary", "error", "started_at", "finished_at",
        "stage", "progress_total", "progress_done", "heartbeat_at", "worker_id",
        "ai_status",
    ],
    "audit_ai_findings": [
        "run_id", "test_id", "finding_ref", "title", "risk_category", "risk_rating",
        "description", "accounts_affected", "period_label", "financial_impact",
        "supporting_figures", "source_refs", "assertions", "isa_refs", "explanation",
        "alternative_explanations", "suggested_procedures", "missing_evidence",
        "ai_confidence", "ai_provider", "ai_model", "review_status", "reviewer_user_id",
        "reviewed_at", "review_notes", "conclusion", "assigned_to", "audit_risk_id",
        "procedure_ids", "workpaper_id", "ai_confidence_source", "suggested_next_step",
    ],
    "audit_ai_documents": [
        "category", "file_name", "file_path", "mime_type", "size_bytes", "sha256",
        "period_label", "parse_status", "parsed_summary", "data_json", "notes",
        "parsed_text", "parsed_format",
    ],
    "audit_ai_account_mappings": [
        "account_code", "account_name", "classification", "is_manual",
        "confidence", "mapped_by",
    ],
}

REVIEW_STATUSES = {
    "unreviewed", "accepted", "rejected", "needs_evidence", "escalated", "converted",
}
RISK_RATINGS = {"critical", "high", "medium", "low", "informational"}


class IntelligenceDataService:
    """All AI-audit-entity persistence. Stateless except for the db_service ref."""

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
            cur.execute(sql, tuple(_adapt(params)))
            return None
        return db_service.execute_sql(sql, _adapt(params), commit=commit)

    # ── generic CRUD primitives ──────────────────────────────────────────────
    def _create_row(self, company_id, table, engagement_id, fields, actor, allowed, cur=None):
        sch = self._sch(company_id)
        clean = {k: v for k, v in (fields or {}).items() if k in allowed}
        cols = ["company_id", "engagement_id", "created_by", "updated_by"] + list(clean.keys())
        vals = [company_id, engagement_id, actor, actor] + list(clean.values())
        placeholders = ",".join(["%s"] * len(cols))
        sql = f"INSERT INTO {sch}.{table} ({','.join(cols)}) VALUES ({placeholders}) RETURNING id"
        if cur is not None:
            cur.execute(sql, tuple(_adapt(vals)))
            row = cur.fetchone()
            return row["id"] if row else None
        return db_service.execute_sql(sql, _adapt(vals))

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

    def _list_rows(self, company_id, table, where_sql="", params=(), order="id DESC",
                   cur=None, limit=None, offset=0):
        sch = self._sch(company_id)
        sql = (f"SELECT * FROM {sch}.{table} "
               f"WHERE company_id=%s AND COALESCE(is_active, TRUE)=TRUE")
        p: list = [company_id]
        if where_sql:
            sql += " AND " + where_sql
            p += list(params)
        sql += f" ORDER BY {order}"
        if limit:
            sql += f" LIMIT {max(1, min(int(limit), 500))}"
            if offset:
                sql += f" OFFSET {max(0, int(offset))}"
        return self._fetch_all(sql, p, cur=cur)

    def _get_row(self, company_id, table, row_id, cur=None):
        sch = self._sch(company_id)
        return self._fetch_one(
            f"SELECT * FROM {sch}.{table} WHERE id=%s AND company_id=%s",
            (row_id, company_id), cur=cur,
        )

    # ════════════════════════════════════════════════════════════════════════
    # Snapshots
    # ════════════════════════════════════════════════════════════════════════
    def list_snapshots(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "audit_ai_data_snapshots",
                               "engagement_id=%s", [engagement_id],
                               order="snapshot_no DESC", cur=cur)

    def get_snapshot(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_ai_data_snapshots", row_id, cur=cur)

    def get_latest_snapshot(self, company_id, engagement_id, cur=None):
        return self._fetch_one(
            f"SELECT * FROM {self._sch(company_id)}.audit_ai_data_snapshots "
            f"WHERE company_id=%s AND engagement_id=%s AND COALESCE(is_active,TRUE)=TRUE "
            f"ORDER BY snapshot_no DESC LIMIT 1",
            (company_id, engagement_id), cur=cur,
        )

    def get_previous_snapshot(self, company_id, engagement_id, snapshot_no, cur=None):
        """Latest snapshot with a snapshot_no LOWER than the given one.

        get_latest_snapshot() returns the compared snapshot itself whenever it
        is the newest version, which silently compared a snapshot against
        itself; change detection needs the previous version instead."""
        return self._fetch_one(
            f"SELECT * FROM {self._sch(company_id)}.audit_ai_data_snapshots "
            f"WHERE company_id=%s AND engagement_id=%s AND snapshot_no<%s "
            f"AND COALESCE(is_active,TRUE)=TRUE "
            f"ORDER BY snapshot_no DESC LIMIT 1",
            (company_id, engagement_id, int(snapshot_no or 0)), cur=cur,
        )

    def next_snapshot_no(self, company_id, engagement_id, cur=None) -> int:
        row = self._fetch_one(
            f"SELECT COALESCE(MAX(snapshot_no),0)+1 AS n FROM {self._sch(company_id)}.audit_ai_data_snapshots "
            f"WHERE company_id=%s AND engagement_id=%s",
            (company_id, engagement_id), cur=cur,
        )
        return int((row or {}).get("n") or 1)

    def create_snapshot(self, company_id, engagement_id, fields, actor, cur=None):
        f = dict(fields or {})
        f.setdefault("snapshot_no", self.next_snapshot_no(company_id, engagement_id, cur=cur))
        f.setdefault("status", "ready")
        return self._create_row(company_id, "audit_ai_data_snapshots", engagement_id,
                                f, actor, FIELDS["audit_ai_data_snapshots"], cur=cur)

    # ════════════════════════════════════════════════════════════════════════
    # Analysis runs
    # ════════════════════════════════════════════════════════════════════════
    def list_runs(self, company_id, engagement_id, cur=None, limit=100):
        return self._list_rows(company_id, "audit_ai_analysis_runs",
                               "engagement_id=%s", [engagement_id],
                               order="id DESC", cur=cur, limit=limit)

    def get_run(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_ai_analysis_runs", row_id, cur=cur)

    def create_run(self, company_id, engagement_id, fields, actor, cur=None):
        f = dict(fields or {})
        f.setdefault("status", "queued")
        return self._create_row(company_id, "audit_ai_analysis_runs", engagement_id,
                                f, actor, FIELDS["audit_ai_analysis_runs"], cur=cur)

    def update_run(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "audit_ai_analysis_runs", row_id, fields,
                                actor, FIELDS["audit_ai_analysis_runs"], cur=cur)

    def mark_run_started(self, company_id, row_id, actor, cur=None):
        sch = self._sch(company_id)
        self._exec(
            f"UPDATE {sch}.audit_ai_analysis_runs SET status='running', started_at=NOW(), "
            f"updated_by=%s, updated_at=NOW() WHERE id=%s AND company_id=%s",
            (actor, row_id, company_id), cur=cur,
        )
        return True

    # ── run lifecycle: claim / heartbeat / stage / reaper (2026-12-23) ────────
    # The old model was a bare daemon thread with no liveness signal: a crashed
    # worker left the row at 'running' forever, nothing reported progress, and
    # nothing stopped two servers from executing the same queued run. These
    # helpers give the runs table the three properties a durable mini-queue
    # needs: an atomic claim, a heartbeat, and a reaper.
    def claim_run(self, company_id, row_id, worker_id, actor, cur=None) -> bool:
        """Atomically transition queued -> running (single claimer wins).

        The WHERE clause is the queue guard: only one worker's UPDATE can move
        a row out of 'queued', so duplicate workers (retries, two app servers)
        cannot double-execute one run."""
        sch = self._sch(company_id)
        row = self._fetch_one(
            f"UPDATE {sch}.audit_ai_analysis_runs "
            f"SET status='running', started_at=NOW(), worker_id=%s, "
            f"    heartbeat_at=NOW(), stage='loading', updated_by=%s, updated_at=NOW() "
            f"WHERE id=%s AND company_id=%s AND status='queued' "
            f"RETURNING id",
            (str(worker_id)[:80], actor, row_id, company_id), cur=cur,
        )
        return bool(row)

    def touch_run_heartbeat(self, company_id, row_id, cur=None) -> bool:
        sch = self._sch(company_id)
        self._exec(
            f"UPDATE {sch}.audit_ai_analysis_runs SET heartbeat_at=NOW() "
            f"WHERE id=%s AND company_id=%s AND status='running'",
            (row_id, company_id), cur=cur,
        )
        return True

    def mark_run_stage(self, company_id, row_id, stage, done=None, total=None,
                       cur=None) -> bool:
        """Report execution stage + optional AI-explanation progress to the row
        the frontend polls (GET /runs/<id> returns SELECT *)."""
        sch = self._sch(company_id)
        sets = ["stage=%s", "heartbeat_at=NOW()", "updated_at=NOW()"]
        vals: list = [str(stage or "")[:30]]
        if done is not None:
            sets.append("progress_done=%s"); vals.append(int(done))
        if total is not None:
            sets.append("progress_total=%s"); vals.append(int(total))
        vals += [row_id, company_id]
        self._exec(
            f"UPDATE {sch}.audit_ai_analysis_runs SET {','.join(sets)} "
            f"WHERE id=%s AND company_id=%s AND status='running'",
            vals, cur=cur,
        )
        return True

    def reap_stale_runs(self, company_id, stale_minutes: int = 10, actor=0, cur=None) -> int:
        """Fail runs whose worker stopped heartbeating (crash / lost process).

        Legacy rows provisioned before heartbeat_at existed have it NULL — for
        those the reaper falls back to started_at, so pre-upgrade stuck runs
        heal too. Returns the number of rows reaped."""
        sch = self._sch(company_id)
        row = self._fetch_one(
            f"WITH reaped AS ( "
            f"  UPDATE {sch}.audit_ai_analysis_runs "
            f"  SET status='failed', error=%s, finished_at=NOW(), "
            f"      updated_by=%s, updated_at=NOW() "
            f"  WHERE company_id=%s AND status='running' "
            f"    AND COALESCE(heartbeat_at, started_at) < NOW() - (%s || ' minutes')::interval "
            f"  RETURNING id) "
            f"SELECT COUNT(*) AS n FROM reaped",
            ("Worker terminated mid-run — re-run required (stale heartbeat).",
             actor, company_id, str(int(stale_minutes))), cur=cur,
        )
        return int((row or {}).get("n") or 0)

    def count_active_runs(self, company_id, engagement_id, cur=None) -> int:
        row = self._fetch_one(
            f"SELECT COUNT(*) AS n FROM {self._sch(company_id)}.audit_ai_analysis_runs "
            f"WHERE company_id=%s AND engagement_id=%s "
            f"AND status IN ('queued','running')",
            (company_id, engagement_id), cur=cur,
        )
        return int((row or {}).get("n") or 0)

    def mark_run_finished(self, company_id, row_id, actor, summary, test_count, cur=None,
                          error=None):
        sch = self._sch(company_id)
        status = "failed" if error else "completed"
        self._exec(
            f"UPDATE {sch}.audit_ai_analysis_runs SET status=%s, finished_at=NOW(), "
            f"summary=%s, test_count=%s, error=%s, updated_by=%s, updated_at=NOW() "
            f"WHERE id=%s AND company_id=%s",
            (status, _to_json(summary) or "{}", test_count, error, actor, row_id, company_id),
            cur=cur,
        )
        return True

    def list_test_results(self, company_id, run_id, cur=None):
        sch = self._sch(company_id)
        return self._fetch_all(
            f"SELECT * FROM {sch}.audit_ai_test_results WHERE run_id=%s AND company_id=%s "
            f"ORDER BY id ASC",
            (run_id, company_id), cur=cur,
        )

    def create_test_results(self, company_id, engagement_id, run_id, rows, cur=None):
        """Bulk-insert test result rows for a run (single statement)."""
        sch = self._sch(company_id)
        clean_rows = []
        for r in rows or []:
            clean_rows.append((
                company_id, engagement_id, run_id,
                str(r.get("test_id") or "")[:16],
                str(r.get("test_name") or "")[:200],
                str(r.get("module") or "general")[:40],
                str(r.get("status") or "flag")[:12],
                str(r.get("severity") or "informational")[:16],
                _to_json(r.get("metrics") or {}) or "{}",
                r.get("sample_size"),
                r.get("message"),
                _to_json(r.get("details") or {}) or "{}",
            ))
        if not clean_rows:
            return 0
        sql = (
            f"INSERT INTO {sch}.audit_ai_test_results "
            f"(company_id, engagement_id, run_id, test_id, test_name, module, status, "
            f" severity, metrics, sample_size, message, details) "
            f"VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
        )
        if cur is not None:
            cur.executemany(sql, clean_rows)
        else:
            with db_service._conn_cursor() as (conn, c):
                c.executemany(sql, clean_rows)
        return len(clean_rows)

    # ════════════════════════════════════════════════════════════════════════
    # Findings
    # ════════════════════════════════════════════════════════════════════════
    def list_findings(self, company_id, engagement_id, run_id=None, risk_rating=None,
                      risk_category=None, review_status=None, cur=None, limit=200, offset=0):
        sch = self._sch(company_id)
        where = "engagement_id=%s"
        params: list = [engagement_id]
        if run_id:
            where += " AND run_id=%s"; params.append(run_id)
        if risk_rating and risk_rating in RISK_RATINGS:
            where += " AND risk_rating=%s"; params.append(risk_rating)
        if risk_category:
            where += " AND risk_category=%s"; params.append(risk_category)
        if review_status and review_status in REVIEW_STATUSES:
            where += " AND review_status=%s"; params.append(review_status)
        sql = (f"SELECT * FROM {sch}.audit_ai_findings "
               f"WHERE company_id=%s AND {where} AND COALESCE(is_active,TRUE)=TRUE "
               f"ORDER BY CASE risk_rating WHEN 'critical' THEN 1 WHEN 'high' THEN 2 "
               f"WHEN 'medium' THEN 3 WHEN 'low' THEN 4 ELSE 5 END, id DESC "
               f"LIMIT {max(1, min(int(limit), 500))} OFFSET {max(0, int(offset))}")
        return self._fetch_all(sql, [company_id] + params, cur=cur)

    def get_finding(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_ai_findings", row_id, cur=cur)

    def deactivate_superseded_findings(self, company_id, engagement_id, run_id,
                                       keep_refs, actor, cur=None):
        """Archive run-generated findings from EARLIER runs that this run did
        not reproduce.

        finding_ref hashes the supporting figures, so when a test's inputs
        change (e.g. the same test now runs on parsed trial-balance data
        instead of a text-only snapshot) it produces a NEW ref and a NEW row
        while the stale row from the earlier run stays active — the Findings
        screen then shows both, with the old row carrying its outdated text.
        Rows kept: this run's own findings (any ref) and every manually
        created finding (run_id IS NULL — auditor-created items are never
        touched). Returns the number of rows archived."""
        sch = self._sch(company_id)
        refs = [str(r) for r in (keep_refs or []) if r]
        if refs:
            placeholders = ",".join(["%s"] * len(refs))
            where_refs = f"AND finding_ref NOT IN ({placeholders})"
            params = [company_id, engagement_id, run_id, actor] + refs
        else:
            where_refs = ""
            params = [company_id, engagement_id, run_id, actor]
        cur.execute(
            f"UPDATE {sch}.audit_ai_findings "
            f"SET is_active=FALSE, updated_at=NOW(), updated_by=%s "
            f"WHERE company_id=%s AND engagement_id=%s AND run_id IS NOT NULL "
            f"AND run_id<>%s AND COALESCE(is_active,TRUE)=TRUE {where_refs}",
            params)
        return cur.rowcount

    def find_finding_by_ref(self, company_id, engagement_id, finding_ref, cur=None):
        """Active finding carrying this deterministic reference.

        finding_ref hashes engagement + test + supporting figures, so identical
        re-runs reproduce the same ref — the dedupe key that keeps re-runs from
        duplicating findings."""
        return self._fetch_one(
            f"SELECT * FROM {self._sch(company_id)}.audit_ai_findings "
            f"WHERE company_id=%s AND engagement_id=%s AND finding_ref=%s "
            f"AND COALESCE(is_active,TRUE)=TRUE ORDER BY id DESC LIMIT 1",
            (company_id, engagement_id, finding_ref), cur=cur,
        )

    def create_finding(self, company_id, engagement_id, fields, actor, cur=None):
        f = dict(fields or {})
        f.setdefault("review_status", "unreviewed")
        if not f.get("finding_ref"):
            f["finding_ref"] = self._finding_ref(company_id, engagement_id, f, cur=cur)
        return self._create_row(company_id, "audit_ai_findings", engagement_id,
                                f, actor, FIELDS["audit_ai_findings"], cur=cur)

    def _finding_ref(self, company_id, engagement_id, fields, cur=None) -> str:
        base = f"AI-{company_id}-{engagement_id}-{fields.get('test_id') or 'X'}"
        h = _content_hash({
            "engagement": engagement_id, "test_id": fields.get("test_id"),
            "title": fields.get("title"), "figures": fields.get("supporting_figures"),
        })[:12].upper()
        return f"{base}-{h}"

    def finding_ref_for(self, company_id, engagement_id, fields, cur=None) -> str:
        """Deterministic finding_ref for a CANDIDATE finding (public wrapper).

        The analytics engine does not set finding_ref on its findings, so the
        persistence layer must compute the ref BEFORE the dedupe lookup —
        otherwise identical re-runs skip the lookup and create_finding
        generates the same ref again on a NEW row (the production duplication
        bug of 2026-12-21: runs 12-16 each re-inserted GC-01 / BU-02)."""
        return self._finding_ref(company_id, engagement_id, fields, cur=cur)

    def update_finding(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "audit_ai_findings", row_id, fields,
                                actor, FIELDS["audit_ai_findings"], cur=cur)

    def record_review(self, company_id, engagement_id, finding_id, action, actor,
                      notes=None, cur=None):
        """Append-only review history row. Never updates — audit trail integrity."""
        sch = self._sch(company_id)
        return self._exec(
            f"INSERT INTO {sch}.audit_ai_review_history "
            f"(company_id, engagement_id, finding_id, action, actor, notes) "
            f"VALUES (%s,%s,%s,%s,%s,%s)",
            (company_id, engagement_id, finding_id, action, actor, notes), cur=cur,
        )

    def list_review_history(self, company_id, finding_id, cur=None):
        sch = self._sch(company_id)
        return self._fetch_all(
            f"SELECT * FROM {sch}.audit_ai_review_history WHERE finding_id=%s AND company_id=%s "
            f"ORDER BY id ASC",
            (finding_id, company_id), cur=cur,
        )

    # ── evidence links ───────────────────────────────────────────────────────
    def list_evidence_links(self, company_id, finding_id=None, engagement_id=None, cur=None):
        sch = self._sch(company_id)
        where, params = "company_id=%s", [company_id]
        if finding_id:
            where += " AND finding_id=%s"; params.append(finding_id)
        if engagement_id:
            where += " AND engagement_id=%s"; params.append(engagement_id)
        return self._fetch_all(
            f"SELECT * FROM {sch}.audit_ai_evidence_links WHERE {where} "
            f"AND COALESCE(is_active,TRUE)=TRUE ORDER BY id DESC",
            params, cur=cur,
        )

    def create_evidence_link(self, company_id, engagement_id, finding_id, fields, actor, cur=None):
        sch = self._sch(company_id)
        f = dict(fields or {})
        sql = (f"INSERT INTO {sch}.audit_ai_evidence_links "
               f"(company_id, engagement_id, finding_id, evidence_type, source_kind, "
               f" document_id, source_ref, notes, created_by) "
               f"VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id")
        params = (company_id, engagement_id, finding_id,
                  f.get("evidence_type"), str(f.get("source_kind") or "transaction")[:20],
                  f.get("document_id"), _to_json(f.get("source_ref") or {}),
                  f.get("notes"), actor)
        if cur is not None:
            cur.execute(sql, params)
            row = cur.fetchone()
            return row["id"] if row else None
        return db_service.execute_sql(sql, params)

    # ── change events ────────────────────────────────────────────────────────
    def list_change_events(self, company_id, engagement_id, unassessed_only=False, cur=None):
        where, params = "engagement_id=%s", [engagement_id]
        if unassessed_only:
            where += " AND impact_assessed=FALSE"
        return self._list_rows(company_id, "audit_ai_change_events", where, params,
                               order="id DESC", cur=cur)

    def get_change_event(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_ai_change_events", row_id, cur=cur)

    def create_change_events(self, company_id, engagement_id, rows, cur=None):
        sch = self._sch(company_id)
        clean = []
        for r in rows or []:
            clean.append((
                company_id, engagement_id,
                r.get("from_snapshot_id"), r.get("to_snapshot_id"),
                str(r.get("change_type") or "balance_change")[:30],
                _to_json(r.get("account_codes") or []) or "[]",
                r.get("summary"), _to_json(r.get("metrics") or {}) or "{}",
                _to_json(r.get("affected_findings") or []) or "[]",
            ))
        if not clean:
            return 0
        sql = (f"INSERT INTO {sch}.audit_ai_change_events "
               f"(company_id, engagement_id, from_snapshot_id, to_snapshot_id, change_type, "
               f" account_codes, summary, metrics, affected_findings) "
               f"VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)")
        if cur is not None:
            cur.executemany(sql, clean)
        else:
            with db_service._conn_cursor() as (conn, c):
                c.executemany(sql, clean)
        return len(clean)

    def update_change_event(self, company_id, row_id, fields, actor, cur=None):
        allowed = {"impact_assessed", "impact_notes", "affected_findings", "acknowledged_by", "acknowledged_at"}
        return self._update_row(company_id, "audit_ai_change_events", row_id, fields,
                                actor, allowed, cur=cur)

    # ── account mappings ─────────────────────────────────────────────────────
    def list_account_mappings(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "audit_ai_account_mappings",
                               "engagement_id=%s", [engagement_id], order="account_code", cur=cur)

    def upsert_account_mapping(self, company_id, engagement_id, account_code, fields,
                               actor, cur=None):
        sch = self._sch(company_id)
        f = dict(fields or {})
        existing = self._fetch_one(
            f"SELECT id FROM {sch}.audit_ai_account_mappings "
            f"WHERE engagement_id=%s AND account_code=%s AND company_id=%s",
            (engagement_id, account_code, company_id), cur=cur,
        )
        if existing:
            self._exec(
                f"UPDATE {sch}.audit_ai_account_mappings SET account_name=%s, classification=%s, "
                f"is_manual=TRUE, confidence=%s, mapped_by=%s, updated_at=NOW() "
                f"WHERE id=%s AND company_id=%s",
                (f.get("account_name"), f.get("classification") or "other",
                 f.get("confidence"), actor, existing["id"], company_id), cur=cur,
            )
            return existing["id"]
        return self._exec(
            f"INSERT INTO {sch}.audit_ai_account_mappings "
            f"(company_id, engagement_id, account_code, account_name, classification, "
            f" is_manual, confidence, mapped_by) VALUES (%s,%s,%s,%s,%s,TRUE,%s,%s) RETURNING id",
            (company_id, engagement_id, account_code, f.get("account_name"),
             f.get("classification") or "other", f.get("confidence"), actor), cur=cur,
        )

    # ── documents (Mode B) ───────────────────────────────────────────────────
    # Compact list columns: parsed_summary (layout/totals/sheets/warnings/
    # quality_assessment) is small and carries everything the document centre
    # needs for classification; data_json and parsed_text can be MEGABYTES for
    # a large general ledger, so the list endpoint omits them (review §2:
    # full data_json only on the detail endpoint).
    DOCUMENT_LIST_COLUMNS = (
        "id", "company_id", "engagement_id", "category", "file_name",
        "mime_type", "size_bytes", "sha256", "period_label", "parse_status",
        "parsed_summary", "parsed_format", "notes", "archived", "is_active",
        "created_by", "updated_by", "created_at", "updated_at",
    )

    def list_documents(self, company_id, engagement_id, category=None, cur=None,
                       compact=False):
        where, params = "engagement_id=%s", [engagement_id]
        if category:
            where += " AND category=%s"; params.append(category)
        if compact:
            rows = self._list_rows(company_id, "audit_ai_documents", where, params,
                                   order="id DESC", cur=cur)
            return [{k: r.get(k) for k in self.DOCUMENT_LIST_COLUMNS if k in r}
                    for r in rows]
        return self._list_rows(company_id, "audit_ai_documents", where, params,
                               order="id DESC", cur=cur)

    def get_document(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_ai_documents", row_id, cur=cur)

    def create_document(self, company_id, engagement_id, fields, actor, cur=None):
        f = dict(fields or {})
        f.setdefault("parse_status", "pending")
        return self._create_row(company_id, "audit_ai_documents", engagement_id,
                                f, actor, FIELDS["audit_ai_documents"], cur=cur)

    def update_document(self, company_id, row_id, fields, actor, cur=None):
        return self._update_row(company_id, "audit_ai_documents", row_id, fields,
                                actor, FIELDS["audit_ai_documents"], cur=cur)

    # ── audit samples (Phase 13) ─────────────────────────────────────────────
    def list_samples(self, company_id, engagement_id, cur=None):
        return self._list_rows(company_id, "audit_ai_samples",
                               "engagement_id=%s", [engagement_id],
                               order="id DESC", cur=cur)

    def get_sample(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "audit_ai_samples", row_id, cur=cur)

    def create_sample(self, company_id, engagement_id, fields, actor, cur=None):
        return self._create_row(company_id, "audit_ai_samples", engagement_id,
                                dict(fields or {}), actor,
                                ["snapshot_id", "population_type", "selection_method",
                                 "population_size", "population_value",
                                 "tolerable_misstatement", "expected_misstatement",
                                 "confidence_factor", "sample_size", "sampling_interval",
                                 "seed", "selection_meta", "items", "status", "notes"],
                                cur=cur)

    def update_sample(self, company_id, row_id, fields, actor, cur=None):
        allowed = {"population_value", "sample_size", "sampling_interval", "evaluation",
                   "status", "notes"}
        return self._update_row(company_id, "audit_ai_samples", row_id, fields,
                                actor, allowed, cur=cur)

    # ════════════════════════════════════════════════════════════════════════
    # Overview roll-up for the intelligence dashboard
    # ════════════════════════════════════════════════════════════════════════
    def get_intelligence_summary(self, company_id, engagement_id, cur=None) -> dict:
        sch = self._sch(company_id)
        out: dict = {}
        row = self._fetch_one(
            f"SELECT COUNT(*) AS n FROM {sch}.audit_ai_analysis_runs "
            f"WHERE engagement_id=%s AND company_id=%s AND COALESCE(is_active,TRUE)=TRUE",
            (engagement_id, company_id), cur=cur,
        )
        out["total_runs"] = int((row or {}).get("n") or 0)
        last_run = self._fetch_one(
            f"SELECT id, status, finished_at, engine_version, summary FROM {sch}.audit_ai_analysis_runs "
            f"WHERE engagement_id=%s AND company_id=%s ORDER BY id DESC LIMIT 1",
            (engagement_id, company_id), cur=cur,
        )
        out["last_run"] = dict(last_run) if last_run else None
        last_snap = self.get_latest_snapshot(company_id, engagement_id, cur=cur)
        out["latest_snapshot"] = {k: last_snap[k] for k in
                                  ("id", "snapshot_no", "mode", "period_end", "created_at", "record_counts")
                                  } if last_snap and all(k in last_snap for k in
                                  ("id", "snapshot_no", "mode", "period_end", "created_at")) else (
            dict(last_snap) if last_snap else None)
        # findings by rating
        rows = self._fetch_all(
            f"SELECT risk_rating, review_status, COUNT(*) AS n FROM {sch}.audit_ai_findings "
            f"WHERE engagement_id=%s AND company_id=%s AND COALESCE(is_active,TRUE)=TRUE "
            f"GROUP BY risk_rating, review_status",
            (engagement_id, company_id), cur=cur,
        )
        by_rating: dict = {}
        unreviewed = 0
        reviewed = 0
        for r in rows or []:
            rating = r.get("risk_rating") or "informational"
            n = int(r.get("n") or 0)
            by_rating[rating] = by_rating.get(rating, 0) + n
            if (r.get("review_status") or "unreviewed") == "unreviewed":
                unreviewed += n
            else:
                reviewed += n
        out["findings_by_rating"] = by_rating
        out["unreviewed_findings"] = unreviewed
        out["reviewed_findings"] = reviewed
        out["total_findings"] = unreviewed + reviewed
        # test count
        row = self._fetch_one(
            f"SELECT COUNT(*) AS n FROM {sch}.audit_ai_test_results tr "
            f"JOIN {sch}.audit_ai_analysis_runs r ON r.id = tr.run_id "
            f"WHERE r.engagement_id=%s AND r.company_id=%s",
            (engagement_id, company_id), cur=cur,
        )
        out["total_tests"] = int((row or {}).get("n") or 0)
        # change events needing assessment
        row = self._fetch_one(
            f"SELECT COUNT(*) AS n FROM {sch}.audit_ai_change_events "
            f"WHERE engagement_id=%s AND company_id=%s AND impact_assessed=FALSE",
            (engagement_id, company_id), cur=cur,
        )
        out["unassessed_changes"] = int((row or {}).get("n") or 0)
        return out


# Singleton, mirroring `db_service = DatabaseService(...)` in db_service.py.
ai_data = IntelligenceDataService()
