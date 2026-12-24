# BackEnd/Services/commerce/sandbox/sqlite_adapter.py
"""
FinSage db_service — SANDBOX ADAPTER (SQLite).

Sandbox-only SQLite adapter living in the Commerce sandbox package. It
is wired behind the canonical import path (BackEnd.Services.db_service)
by sandbox.install() at host startup — the production db_service.py at
BackEnd/Services/ is never modified or executed here, and on a
production server nothing imports this module (the singleton below is
created lazily, so even importing this file opens no SQLite file).

On a production FinSage deployment that module is the full PostgreSQL
service (266k-line db_service.py, psycopg2, `finspher_ifrs_master` with
one schema per company). The Commerce blueprint only uses a small,
stable surface of that service:

    db_service.execute_sql(sql, params)   → DDL / INSERT / UPDATE
    db_service.fetch_one(sql, params)     → dict | None
    db_service.fetch_all(sql, params)     → list[dict]
    db_service._conn_cursor()             → (conn, cursor) context

This adapter implements EXACTLY that surface against SQLite so the
Commerce blueprint (commerce_schema.py, commerce_service.py,
commerce_inventory_service.py — all UNMODIFIED production code) can run
end-to-end in a hosted sandbox. PostgreSQL dialect constructs used by
the blueprint are translated on the fly:

    %s                        → ?
    ILIKE                     → LIKE (ASCII case-insensitive in SQLite)
    NOW()                     → CURRENT_TIMESTAMP
    NOW() - INTERVAL 'N unit' → datetime('now','-N unit')
    date_trunc('day', x)      → DATE(x)
    date_trunc('month', x)    → DATE(x, 'start of month')
    ::type casts              → stripped (NUMERIC/JSONB/TEXT/...)
    col->>'key'               → json_extract(col, '$.key')
    SERIAL/BIGSERIAL PK       → INTEGER PRIMARY KEY AUTOINCREMENT
    TIMESTAMPTZ / JSONB       → TEXT

Schemas map to attached database files: `public` → public.db and
`company_{id}` → company_{id}.db (same one-schema-per-company isolation
model as the production database).
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime

# ── Location of the sandbox databases ────────────────────────────
DATA_DIR = os.environ.get(
    "FINSAGE_SANDBOX_DATA",
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
        , "sandbox", "data"),
)


def _as_sqlite_param(v):
    """Bind date/datetime as ISO strings (SQLite has no native types)."""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, (dict, list)):
        import json
        return json.dumps(v)
    if isinstance(v, bool):
        return int(v)
    return v


# ── Dialect translation ──────────────────────────────────────────
_RE_CAST = re.compile(r"::[a-zA-Z_]+(\(\s*\d+\s*(,\s*\d+\s*)?\))?")
_RE_INTERVAL_SUB = re.compile(
    r"(datetime\('now'\)|CURRENT_TIMESTAMP|NOW\(\))\s*-\s*INTERVAL\s+'(\d+)\s+(day|month|year|hour|minute|minute)s?'",
    re.IGNORECASE,
)
_RE_INTERVAL_ADD = re.compile(
    r"(datetime\('now'\)|CURRENT_TIMESTAMP|NOW\(\))\s*\+\s*INTERVAL\s+'(\d+)\s+(day|month|year|hour|minute|minute)s?'",
    re.IGNORECASE,
)
_RE_DATE_TRUNC_DAY = re.compile(r"date_trunc\s*\(\s*'day'\s*,", re.IGNORECASE)
_RE_DATE_TRUNC_MONTH = re.compile(r"date_trunc\s*\(\s*'month'\s*,", re.IGNORECASE)
_RE_JSON_ARROW = re.compile(r"([A-Za-z_][\w\.]*)->>'([A-Za-z_]+)'")
_RE_SERIAL_PK = re.compile(r"\b(BIG)?SERIAL\s+PRIMARY\s+KEY", re.IGNORECASE)
_RE_TYPE_NAMES = re.compile(r"\b(TIMESTAMPTZ|JSONB)\b", re.IGNORECASE)
_RE_DEFAULT_NOW = re.compile(r"DEFAULT\s+NOW\(\)", re.IGNORECASE)
_RE_NOW = re.compile(r"\bNOW\(\)", re.IGNORECASE)
_RE_SCHEMA_TOKEN = re.compile(r"\b(company_\d+|public)\.")
_RE_INDEX_SCHEMA = re.compile(
    r"(CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?)(\w+)\s+ON\s+(company_\d+|public)\.",
    re.IGNORECASE,
)
_RE_REFERENCES_SCHEMA = re.compile(
    r"(REFERENCES\s+)(company_\d+|public)\.",
    re.IGNORECASE,
)
_RE_ILIKE = re.compile(r"\bILIKE\b", re.IGNORECASE)
_RE_PH = re.compile(r"%s")


def translate_sql(sql: str) -> str:
    """Translate the PostgreSQL constructs used by the Commerce blueprint
    into SQLite. Statement-level, idempotent, order-sensitive."""
    out = sql

    # Bound-parameter placeholders (%s → ?) FIRST.
    out = _RE_PH.sub("?", out)

    # date_trunc FIRST (it may wrap NOW()).
    out = _RE_DATE_TRUNC_DAY.sub("DATE(", out)

    # INTERVAL arithmetic on NOW().
    def _interval_sub(m):
        return f"datetime('now','-{m.group(2)} {m.group(3)}s')"

    def _interval_add(m):
        return f"datetime('now','+{m.group(2)} {m.group(3)}s')"

    out = _RE_INTERVAL_SUB.sub(_interval_sub, out)
    out = _RE_INTERVAL_ADD.sub(_interval_add, out)

    # Remaining bare NOW().
    out = _RE_NOW.sub("CURRENT_TIMESTAMP", out)

    # Month truncation on an arbitrary expression → DATE(expr,'start of month').
    out = re.sub(
        r"date_trunc\s*\(\s*'month'\s*,\s*([^)]+)\)",
        r"DATE(\1,'start of month')",
        out,
        flags=re.IGNORECASE,
    )

    # JSON arrow operator.
    out = _RE_JSON_ARROW.sub(r"json_extract(\1,'$.\2')", out)

    # Casts.
    out = _RE_CAST.sub("", out)

    # Case-insensitive LIKE.
    out = _RE_ILIKE.sub("LIKE", out)

    # DDL only.
    if re.search(r"\bCREATE\s+(TABLE|INDEX|UNIQUE)", out, re.IGNORECASE):
        out = _RE_SERIAL_PK.sub("INTEGER PRIMARY KEY AUTOINCREMENT", out)
        out = _RE_TYPE_NAMES.sub("TEXT", out)
        out = _RE_DEFAULT_NOW.sub("DEFAULT CURRENT_TIMESTAMP", out)
        # SQLite executes CREATE INDEX against the ATTACHED database and
        # does not accept schema-qualified TABLE names there — the schema
        # moves onto the INDEX name instead:
        #   CREATE INDEX idx ON company_1.t(...)  → CREATE INDEX company_1.idx ON t(...)
        out = _RE_INDEX_SCHEMA.sub(r"\1\3.\2 ON ", out)
        # Foreign keys must reference tables in the SAME database — the
        # schema qualifier is dropped (tables are created qualified, so
        # unqualified references resolve inside the same attached schema).
        out = _RE_REFERENCES_SCHEMA.sub(r"\1", out)

    return out


class SandboxDbService:
    """Single-connection SQLite service with the production db_service
    surface (execute_sql / fetch_one / fetch_all / _conn_cursor)."""

    def __init__(self, data_dir: str | None = None):
        self.data_dir = data_dir or DATA_DIR
        os.makedirs(self.data_dir, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            os.path.join(self.data_dir, "finsage_sandbox.db"),
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.isolation_level = None  # autocommit; DDL friendly
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._attached: set[str] = set()

    # ── schema attach ────────────────────────────────────────────
    def _ensure_attach(self, sql: str) -> None:
        for token in set(_RE_SCHEMA_TOKEN.findall(sql)):
            if token in self._attached:
                continue
            if token == "public":
                path = os.path.join(self.data_dir, "public.db")
            else:
                path = os.path.join(self.data_dir, f"{token}.db")
            if not os.path.exists(path):
                # Create an empty file so ATTACH succeeds even before bootstrap.
                sqlite3.connect(path).close()
            self._conn.execute(f"ATTACH DATABASE ? AS {token}", (path,))
            self._attached.add(token)

    # ── production surface ───────────────────────────────────────
    @contextmanager
    def _conn_cursor(self):
        with self._lock:
            yield self._conn, self._conn.cursor()

    def execute_sql(self, sql: str, params: tuple | list | None = None):
        with self._lock:
            self._ensure_attach(sql)
            q = translate_sql(sql)
            args = [_as_sqlite_param(p) for p in (params or [])]
            cur = self._conn.cursor()
            try:
                if args:
                    cur.execute(q, args)
                else:
                    cur.execute(q)
            except (sqlite3.OperationalError, sqlite3.ProgrammingError):
                # Multi-statement scripts (DDL) → executescript without params.
                self._conn.executescript(q)
                cur = self._conn.cursor()
            self._conn.commit()
            return cur

    def _rows_to_dicts(self, cur):
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchall()
        out = []
        for row in rows:
            rec = {}
            for i, c in enumerate(cols):
                v = row[i]
                # Normalise datetimes for JSON/JS consumers.
                if isinstance(v, str) and re.fullmatch(
                    r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", v
                ):
                    v = v.replace(" ", "T") + "Z"
                rec[c] = v
            out.append(rec)
        return out

    def fetch_one(self, sql: str, params: tuple | list | None = None) -> dict | None:
        with self._lock:
            self._ensure_attach(sql)
            q = translate_sql(sql)
            args = [_as_sqlite_param(p) for p in (params or [])]
            cur = self._conn.execute(q, args)
            rows = self._rows_to_dicts(cur)
            return rows[0] if rows else None

    def fetch_all(self, sql: str, params: tuple | list | None = None) -> list[dict]:
        with self._lock:
            self._ensure_attach(sql)
            q = translate_sql(sql)
            args = [_as_sqlite_param(p) for p in (params or [])]
            cur = self._conn.execute(q, args)
            return self._rows_to_dicts(cur)


# Lazy singleton — created on first attribute access so that importing
# this module (e.g. from the sandbox package __init__) never opens a
# SQLite file on a production server.
_instance: "SandboxDbService | None" = None


def __getattr__(name: str):
    if name == "db_service":
        global _instance
        if _instance is None:
            _instance = SandboxDbService()
        return _instance
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
