"""FinSage AAR — data service for the Financial Reporting entities.

This module holds ALL the SQL for the ``financial_reports`` table (and the
client-schema trial balance / financial statement reads), so the route
blueprints stay thin and contain no raw SQL — exactly the convention
established by ``aar_data_service.AarDataService``.

Exposed as the singleton ``financial_data``. Method shape mirrors the
db_service / AarDataService conventions:

    list_financial_reports(company_id, status=None, target_company_id=None, cur=None) -> list[dict]
    get_financial_report(company_id, id, cur=None)                              -> dict | None
    create_financial_report(company_id, fields, actor, cur=None)               -> new id
    update_financial_report(company_id, id, fields, actor, cur=None)           -> bool
    set_financial_report_status(company_id, id, status, actor, cur=None)       -> bool
    list_financial_report_versions(company_id, report_id, cur=None)            -> list[dict]
    get_trial_balance(company_id, target_company_id, period_end, cur=None)     -> list[dict]
    get_financial_statements(company_id, target_company_id, period_end, cur=None) -> dict

Every method:
  * resolves the firm schema via db_service.company_schema(company_id)
  * scopes every query by company_id (tenancy guard)
  * accepts an optional ``cur`` so a route handler can run several ops + the
    audit log inside one ``db_service.transaction()``
  * uses %s placeholders (psycopg2 style) and RealDictCursor dict rows

Field whitelist prevents mass-assignment: only the columns listed for
financial_reports can be written by create/update. ``engagement_id`` is part
of the whitelist because a financial report may be produced with or without an
audit engagement (the column is nullable on the table).
"""
from __future__ import annotations

import json as _json
from typing import Any, Optional

from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _schema, _content_hash, _to_json,
)

try:
    from BackEnd.Services.db_service import db_service
except Exception:  # pragma: no cover — standalone import for tooling/tests
    db_service = None  # type: ignore


# ─────────────────────────────────────────────────────────────────────────────
# Field whitelist (mass-assignment protection) — mirrors the FIELDS dict in
# aar_data_service. ``engagement_id`` is intentionally included because a
# financial report may or may not be tied to an engagement (nullable column).
# System-managed columns (version_no, issued_at, issued_by, created_by,
# updated_by, is_active) are NOT in the whitelist — they are stamped by the
# service layer, never by the caller.
# ─────────────────────────────────────────────────────────────────────────────
FIELDS = {
    "financial_reports": [
        "engagement_id", "target_company_id", "report_format",
        "reporting_period", "period_start", "period_end",
        "content_json", "status", "jurisdiction",
    ],
}

# Allowed status transitions for a financial report (matches the workflow
# stages described in the architecture doc: draft -> data_validated ->
# analysis_completed -> reviewed -> approved -> issued).
FINANCIAL_REPORT_STATUSES = {
    "draft", "data_validated", "analysis_completed",
    "reviewed", "approved", "issued",
}


class FinancialDataService:
    """All Financial Reporting persistence. Stateless except for the db_service ref.

    Mirrors ``AarDataService``: the same ``_fetch_all`` / ``_fetch_one`` /
    ``_exec`` / ``_update_row`` / ``_set_status`` / ``_list_rows`` / ``_get_row``
    cur-aware primitives, so a route handler can run a mutation + its audit log
    inside a single ``db_service.transaction()``.
    """

    # ── low-level shims (cur-aware) — identical to AarDataService ─────────────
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

    # ── generic CRUD primitives (copied from AarDataService) ──────────────────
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
    # financial_reports CRUD
    # ════════════════════════════════════════════════════════════════════════
    def list_financial_reports(self, company_id, status=None, target_company_id=None, cur=None):
        where, params = "", []
        if status:
            where += "status=%s"; params.append(status)
        if target_company_id:
            if where:
                where += " AND "
            where += "target_company_id=%s"; params.append(target_company_id)
        return self._list_rows(company_id, "financial_reports", where, params,
                               order="id DESC", cur=cur)

    def get_financial_report(self, company_id, row_id, cur=None):
        return self._get_row(company_id, "financial_reports", row_id, cur=cur)

    def create_financial_report(self, company_id, fields, actor, cur=None):
        """Insert a new financial_reports row and return its id.

        ``engagement_id`` lives inside ``fields`` (it is part of the whitelist)
        rather than as a positional arg, because the column is nullable and a
        financial report may be produced without an audit engagement. This
        differs slightly from ``AarDataService._create_row`` which always
        inserts a positional engagement_id; here we build the column list from
        the whitelist directly so engagement_id is a normal column.
        """
        sch = self._sch(company_id)
        f = dict(fields or {})
        f.setdefault("status", "draft")
        if not f.get("report_format"):
            f.setdefault("report_format", "concise")
        clean = {k: v for k, v in f.items() if k in FIELDS["financial_reports"]}
        cols = ["company_id", "created_by", "updated_by"] + list(clean.keys())
        vals = [company_id, actor, actor] + list(clean.values())
        placeholders = ",".join(["%s"] * len(cols))
        sql = (f"INSERT INTO {sch}.financial_reports ({','.join(cols)}) "
               f"VALUES ({placeholders}) RETURNING id")
        if cur is not None:
            cur.execute(sql, tuple(vals))
            row = cur.fetchone()
            return row["id"] if row else None
        return db_service.execute_sql(sql, tuple(vals))

    def update_financial_report(self, company_id, row_id, fields, actor, cur=None):
        """Update a financial report. Refuses once status='issued' (immutable)."""
        existing = self.get_financial_report(company_id, row_id, cur=cur)
        if not existing:
            return False
        if existing.get("status") == "issued":
            return False
        return self._update_row(company_id, "financial_reports", row_id, fields, actor,
                                FIELDS["financial_reports"], cur=cur)

    def set_financial_report_status(self, company_id, row_id, status, actor, cur=None):
        """Transition a financial report through its workflow statuses.

        Allowed: draft, data_validated, analysis_completed, reviewed, approved,
        issued. When transitioning to 'issued' the row is stamped with
        issued_at=NOW() and issued_by=actor (mirroring the audit_reports /
        management_letters issue path in AarDataService).
        """
        if status not in FINANCIAL_REPORT_STATUSES:
            return False
        existing = self.get_financial_report(company_id, row_id, cur=cur)
        if not existing:
            return False
        if existing.get("status") == "issued":
            # already issued — no further transitions
            return False
        if status == "issued":
            sch = self._sch(company_id)
            self._exec(
                f"UPDATE {sch}.financial_reports SET status=%s, issued_at=NOW(), issued_by=%s, "
                f"updated_by=%s, updated_at=NOW() WHERE id=%s AND company_id=%s",
                (status, actor, actor, row_id, company_id), cur=cur,
            )
            return True
        return self._set_status(company_id, "financial_reports", row_id, status, actor, cur=cur)

    # ════════════════════════════════════════════════════════════════════════
    # Version history — there is no separate versions table for financial
    # reports (unlike audit_reports which has report_versions). Instead the
    # version lineage is reconstructed from the report row itself plus the
    # audit_trail entries written by _audit_aar (module='audit',
    # entity_type='financial_report', entity_id=report_id).
    # ════════════════════════════════════════════════════════════════════════
    def list_financial_report_versions(self, company_id, report_id, cur=None):
        """Return ``[{version_no, content_hash, issued_at}]`` for a report.

        The current row is always returned as the latest version. Earlier
        versions are derived from audit_trail ``after_json`` snapshots when
        available. If the audit_trail schema or the after_json payload cannot
        be parsed, we degrade gracefully and return just the current version
        row — this is a known reconstruction path, not a hard failure.
        """
        report = self.get_financial_report(company_id, report_id, cur=cur)
        if not report:
            return []
        current_hash = _content_hash(report.get("content_json") or {})
        current = {
            "version_no": report.get("version_no") or 1,
            "content_hash": current_hash,
            "issued_at": report.get("issued_at"),
        }
        versions: list = [current]
        try:
            sch = self._sch(company_id)
            rows = self._fetch_all(
                f"SELECT action, after_json, created_at "
                f"FROM {sch}.audit_trail "
                f"WHERE module='audit' AND entity_type='financial_report' "
                f"  AND entity_id=%s AND company_id=%s "
                f"ORDER BY created_at ASC",
                (report_id, company_id), cur=cur,
            )
        except Exception:
            # audit_trail columns uncertain — return just the current version
            return versions
        derived: list = []
        for r in rows or []:
            try:
                after = r.get("after_json")
                if isinstance(after, str):
                    after = _json.loads(after)
                if not isinstance(after, dict):
                    continue
                vn = after.get("version_no")
                cj = after.get("content_json")
                ch = _content_hash(cj) if cj is not None else current_hash
                issued_at = after.get("issued_at") or r.get("created_at")
                derived.append({
                    "version_no": vn,
                    "content_hash": ch,
                    "issued_at": issued_at,
                })
            except Exception:
                continue
        # merge: dedupe by version_no, current row kept as the latest entry
        seen: set = set()
        out: list = []
        for v in derived + versions:
            vn = v.get("version_no")
            key = vn if vn is not None else id(v)
            if key in seen:
                continue
            seen.add(key)
            out.append(v)
        # stable order: None version_no first, then ascending version_no,
        # with the current (largest) version last.
        def _vk(v):
            vn = v.get("version_no")
            return -1 if vn is None else int(vn)
        out.sort(key=_vk)
        return out

    # ════════════════════════════════════════════════════════════════════════
    # Client-ledger reads (integration boundary)
    #
    # These read from the CLIENT schema ``company_<target_company_id>``
    # (resolved via _schema(db_service, target_company_id)) rather than the
    # firm schema. The exact trial_balance / financial statement table names
    # and columns must be confirmed against the live db_service for each
    # target company; the queries are wrapped in try/except so a schema
    # mismatch degrades to an empty result instead of a 500.
    # ════════════════════════════════════════════════════════════════════════
    def get_trial_balance(self, company_id, target_company_id, period_end, cur=None):
        """Read the CLIENT schema trial balance for the target company.

        Integration note: the exact ``trial_balance`` table name and column
        names (``account_code``, ``account_name``, ``debit``, ``credit``,
        ``period_end``) must be confirmed against the live db_service for the
        target company schema. The query aggregates debit/credit by account so
        a multi-row per-account layout still rolls up cleanly. On any schema
        mismatch we return ``[]`` so callers (movement analysis, ratio engine)
        degrade gracefully.
        """
        if not target_company_id:
            return []
        client_schema = _schema(db_service, target_company_id)
        sql = (
            f"SELECT account_code, account_name, "
            f"       SUM(COALESCE(debit,0)) AS debit, "
            f"       SUM(COALESCE(credit,0)) AS credit "
            f"FROM {client_schema}.trial_balance WHERE 1=1"
        )
        params: list = []
        if period_end:
            sql += " AND period_end <= %s"
            params.append(period_end)
        sql += " GROUP BY account_code, account_name ORDER BY account_code"
        try:
            return self._fetch_all(sql, params, cur=cur)
        except Exception:
            return []

    def get_financial_statements(self, company_id, target_company_id, period_end, cur=None):
        """Read financial statement line figures from the CLIENT schema.

        Returns a dict keyed by ``"<statement_type>.<line_code>"`` (or by
        ``account_code`` when falling back to a trial-balance roll-up). Each
        value is ``{label, amount, statement_type, line_code}``.

        Integration note: the exact statement table name (here assumed
        ``financial_statement_lines`` with columns ``statement_type``,
        ``line_code``, ``line_label``, ``amount`` and an optional
        ``period_end``) must be confirmed against the live db_service. If the
        table is absent or the columns differ we fall back to a trial-balance
        roll-up so ratio analysis can still attempt a computation.
        """
        if not target_company_id:
            return {}
        client_schema = _schema(db_service, target_company_id)
        figures: dict = {}
        # 1) preferred: a dedicated statement-lines table
        try:
            sql = (
                f"SELECT statement_type, line_code, line_label, amount "
                f"FROM {client_schema}.financial_statement_lines WHERE 1=1"
            )
            params: list = []
            if period_end:
                sql += " AND period_end <= %s"
                params.append(period_end)
            sql += " ORDER BY statement_type, line_code"
            rows = self._fetch_all(sql, params, cur=cur)
            for r in rows or []:
                key = f"{r.get('statement_type')}.{r.get('line_code')}"
                figures[key] = {
                    "label": r.get("line_label"),
                    "amount": r.get("amount"),
                    "statement_type": r.get("statement_type"),
                    "line_code": r.get("line_code"),
                }
        except Exception:
            rows = []
        # 2) fallback: roll the trial balance up by account_code
        if not figures:
            try:
                tb = self.get_trial_balance(company_id, target_company_id, period_end, cur=cur)
                for r in tb or []:
                    code = str(r.get("account_code") or "")
                    if not code:
                        continue
                    debit = float(r.get("debit") or 0)
                    credit = float(r.get("credit") or 0)
                    figures[code] = {
                        "label": r.get("account_name"),
                        "amount": debit - credit,
                        "statement_type": "trial_balance",
                        "line_code": code,
                    }
            except Exception:
                pass
        return figures


# Singleton, mirroring `aar_data = AarDataService()` in aar_data_service.py.
financial_data = FinancialDataService()
