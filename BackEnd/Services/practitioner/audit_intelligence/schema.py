"""FinSage AI Audit Intelligence — schema migration runner.

Creates the audit_ai_* tables inside a given FIRM's per-company Postgres schema
(company_<firm_id>). Mirrors financial_reporting/aar_schema.py exactly:

    * substitutes {schema} and {company_id} into the DDL via str.replace
      (NOT str.format — the DDL contains literal '{}'::jsonb)
    * splits on ';' outside $$ blocks, runs each statement through
      db_service.execute_ddl(...) (lock_timeout 60s, no statement timeout)
    * idempotent — safe to re-run on every release, never aborts the app

Usage:

    from BackEnd.Services.practitioner.audit_intelligence.schema import (
        ensure_audit_intelligence_schema,
    )
    ensure_audit_intelligence_schema(db_service, firm_company_id)
"""
from __future__ import annotations

from pathlib import Path

_SCHEMA_SQL_PATH = Path(__file__).resolve().parent / "ai_schema.sql"

# Entities created by this migration, in dependency order. Exposed so callers
# (e.g. a health endpoint) can verify coverage.
AI_TABLES = [
    "audit_ai_data_snapshots", "audit_ai_analysis_runs", "audit_ai_test_results",
    "audit_ai_findings", "audit_ai_evidence_links", "audit_ai_change_events",
    "audit_ai_account_mappings", "audit_ai_review_history", "audit_ai_documents",
    "audit_ai_samples",
]

ENGINE_VERSION = "1.0.0"


def _split_statements(ddl: str) -> list[str]:
    """Split DDL into runnable statements ($$-aware). Mirrors aar_schema.py."""
    out = []
    for line in ddl.splitlines():
        in_str = False
        cut = len(line)
        i = 0
        while i < len(line):
            ch = line[i]
            if ch == "'":
                in_str = not in_str
            elif ch == "-" and i + 1 < len(line) and line[i + 1] == "-" and not in_str:
                cut = i
                break
            i += 1
        out.append(line[:cut])
    ddl = "\n".join(out)

    statements: list[str] = []
    buf: list[str] = []
    in_dollar = False
    i = 0
    n = len(ddl)
    while i < n:
        if ddl[i:i + 2] == "$$":
            in_dollar = not in_dollar
            buf.append("$$")
            i += 2
            continue
        ch = ddl[i]
        if ch == ";" and not in_dollar:
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def ensure_audit_intelligence_schema(db_service, company_id: int) -> dict:
    """Create / upgrade the audit_ai_* tables in the firm schema for company_id.

    Returns a status report suitable for logging or a health endpoint. Never
    raises on idempotent re-runs.
    """
    if hasattr(db_service, "company_schema"):
        try:
            schema = db_service.company_schema(company_id)
        except Exception:
            schema = f"company_{int(company_id)}"
    else:
        schema = f"company_{int(company_id)}"

    ddl = _SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    ddl = ddl.replace("{schema}", schema).replace("{company_id}", str(int(company_id)))
    statements = _split_statements(ddl)

    created, skipped, errors = [], [], []
    for stmt in statements:
        head = " ".join(stmt.split(None, 4)[:4])
        try:
            if hasattr(db_service, "execute_ddl"):
                db_service.execute_ddl(stmt)
            else:  # fallback for test harnesses / minimal db_service shims
                with db_service._conn_cursor(ddl=True) as (conn, cur):
                    cur.execute(stmt)
                    conn.commit()
            created.append(head)
        except Exception as exc:  # noqa: BLE001 — migration must not abort the app
            msg = str(exc).lower()
            if "already exists" in msg or "duplicate_object" in msg:
                skipped.append(head)
            else:
                errors.append(f"{head}: {exc}")

    return {
        "schema": schema,
        "company_id": company_id,
        "tables_expected": len(AI_TABLES),
        "statements_run": len(created),
        "skipped": skipped,
        "errors": errors,
    }
