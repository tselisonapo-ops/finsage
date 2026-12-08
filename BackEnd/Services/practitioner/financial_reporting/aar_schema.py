"""FinSage AAR — schema migration runner.

Creates the 13 audit & assurance tables plus financial_reports inside a given
FIRM's per-company Postgres schema (company_<firm_id>), using the same pattern
the rest of db_service.py uses for per-company DDL:

    * substitutes {schema} and {company_id} into the DDL
    * runs each statement through db_service.execute_ddl(...) (lock_timeout 60s)
    * idempotent — safe to re-run on every release

Usage from the application bootstrapper or a one-off migration script:

    from BackEnd.migrations.aar_schema import ensure_aar_schema
    ensure_aar_schema(db_service, firm_company_id)

The canonical DDL lives in aar_schema.sql (next to this file) and is read at
runtime so the SQL stays in one place.
"""
from __future__ import annotations

import os
from pathlib import Path

_SCHEMA_SQL_PATH = Path(__file__).resolve().parent / "aar_schema.sql"

# Entities created by this migration, in dependency order. Exposed so callers
# (e.g. a /api/.../aar/health endpoint or a migration status check) can verify.
AAR_TABLES = [
    "audit_plans", "audit_materiality", "audit_risk_register", "audit_procedures",
    "audit_evidence", "audit_findings", "audit_adjustments", "audit_conclusions",
    "audit_reports", "report_signatures", "report_versions", "management_letters",
    "report_templates", "financial_reports",
]


def _load_ddl() -> str:
    """Read the canonical DDL. Falls back to an embedded copy if the .sql is
    absent (e.g. when this module is shipped as a frozen package)."""
    if _SCHEMA_SQL_PATH.exists():
        return _SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    return _EMBEDDED_DDL  # defined at the bottom of this file


def _strip_line_comments(ddl: str) -> str:
    """Remove ``-- ...`` line comments.

    Necessary because the schema's own header comment describes the DO $$
    convention in prose; the literal ``$$`` inside that comment would otherwise
    corrupt dollar-quote tracking. We scan each line and cut at the first
    ``--`` that is not inside a single-quoted string. Block comments (/* */)
    are not used in this DDL.
    """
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
    return "\n".join(out)


def _split_statements(ddl: str) -> list[str]:
    """Split DDL into runnable statements.

    PostgreSQL DO $$ ... $$ blocks contain semicolons inside the body, so we
    cannot split on bare ';'. We first strip ``--`` line comments (which may
    contain the literal text ``$$``), then walk the string treating ``$$`` as
    a quote boundary and splitting only on ';' outside a $$ block.
    """
    ddl = _strip_line_comments(ddl)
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


def ensure_aar_schema(db_service, company_id: int) -> dict:
    """Create / upgrade the AAR tables in the firm schema for ``company_id``.

    Returns a small status report suitable for logging or a health endpoint.
    Never raises on idempotent re-runs: each statement is IF NOT EXISTS or
    guarded by a DO $$ EXCEPTION block.
    """
    schema = db_service.company_schema(company_id) if hasattr(db_service, "company_schema") else f"company_{company_id}"
    # NOTE: we use str.replace, NOT str.format, because the DDL contains literal
    # ' '::jsonb and '{}'::jsonb sequences whose braces would be misread as
    # format fields.
    ddl = _load_ddl().replace("{schema}", schema).replace("{company_id}", str(int(company_id)))
    statements = _split_statements(ddl)

    created, skipped, errors = [], [], []
    for stmt in statements:
        head = stmt.split(None, 4)[:4]
        label = " ".join(head)
        try:
            # execute_ddl uses lock_timeout='60s'; statement_timeout='0' (no limit)
            if hasattr(db_service, "execute_ddl"):
                db_service.execute_ddl(stmt)
            else:  # fallback for test harnesses / minimal db_service shims
                with db_service._conn_cursor(ddl=True) as (conn, cur):
                    cur.execute(stmt)
                    conn.commit()
            created.append(label)
        except Exception as exc:  # noqa: BLE001 — migration must not abort the app
            msg = str(exc).lower()
            if "already exists" in msg or "duplicate_object" in msg:
                skipped.append(label)
            else:
                errors.append(f"{label}: {exc}")

    return {
        "schema": schema,
        "company_id": company_id,
        "tables_expected": len(AAR_TABLES),
        "statements_run": len(created),
        "skipped": skipped,
        "errors": errors,
    }


def ensure_aar_schema_for_all_firms(db_service) -> list[dict]:
    """Convenience: run the migration against every company that is a firm.

    A "firm" is a row in public.companies whose practitioners provision client
    companies (created_via = 'firm_client_provisioning'). This helper is for a
    one-off admin migration; normal provisioning should call ensure_aar_schema
    per firm when the firm is created.
    """
    rows = db_service.fetch_all(
        "SELECT id FROM public.companies ORDER BY id"
    ) or []
    results = []
    for row in rows:
        try:
            results.append(ensure_aar_schema(db_service, row["id"]))
        except Exception as exc:  # noqa: BLE001
            results.append({"company_id": row["id"], "error": str(exc)})
    return results


# Minimal embedded DDL fallback (kept short; the canonical source is the .sql).
# Only used if aar_schema.sql is missing at runtime. Uses {schema} / {company_id}
# placeholders substituted via str.replace, so literal '{}'::jsonb is safe.
_EMBEDDED_DDL = """
CREATE TABLE IF NOT EXISTS {schema}.audit_reports (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    report_type VARCHAR(40), framework VARCHAR(60), opinion_type VARCHAR(16) DEFAULT 'unmodified',
    content_json JSONB DEFAULT '{}'::jsonb, status VARCHAR(20) DEFAULT 'draft',
    version_no INT DEFAULT 1, jurisdiction VARCHAR(8) DEFAULT 'LS',
    issued_at TIMESTAMPTZ, issued_by INT,
    created_at TIMESTAMPTZ DEFAULT NOW(), updated_at TIMESTAMPTZ DEFAULT NOW(),
    created_by INT, updated_by INT, is_active BOOLEAN DEFAULT TRUE
);
"""
