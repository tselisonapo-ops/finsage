"""FinSage AI Audit Intelligence — document lifecycle (add-on layer).

Adds DELETE / UPDATE (replace + re-parse) / ARCHIVE (+ restore) operations for
the engagement document centre WITHOUT modifying any existing file:

    POST   /api/companies/<cid>/ai-audit/documents/<id>/update    multipart replace or metadata edit
    POST   /api/companies/<cid>/ai-audit/documents/<id>/archive   soft archive (hidden from lists, reversible)
    POST   /api/companies/<cid>/ai-audit/documents/<id>/restore   un-archive / un-delete
    DELETE /api/companies/<cid>/ai-audit/documents/<id>           soft delete (?permanent=true for hard delete)
    GET    /api/companies/<cid>/ai-audit/documents/<id>/versions  full version/audit history
    GET    /api/companies/<cid>/ai-audit/documents/archived       archived documents for an engagement

Audit-integrity rules (evidence is never silently destroyed):
    * UPDATE never overwrites stored bytes — the previous file stays on disk and
      every change is recorded in a new ``audit_ai_document_versions`` table
      (additive DDL, created idempotently per company schema on first use).
    * DELETE is a SOFT delete (is_active=FALSE, matching the is_active
      convention every ai_data list query already applies) and is reversible
      via /restore. ``?permanent=true`` performs a hard delete (row + stored
      files removed) and REFUSES when the document is referenced by an
      assembled snapshot or an evidence link — ``&force=true`` overrides, and
      the override is written to the AAR audit trail.
    * ARCHIVE (archived=TRUE + archived_at/by) hides a document from the active
      centre without touching evidence; archived documents are listed via
      /documents/archived. Archiving/soft-deleting both require manage
      permission, like upload and re-parse.

Routes live on THIS module's own blueprint (``bp`` — additive; routes_core /
routes_data keep theirs untouched). Activation — add ONE line to the
_INTELLIGENCE_BLUEPRINTS list in api_server.py:

    _INTELLIGENCE_BLUEPRINTS = [
        ...existing entries...
        "BackEnd.Services.practitioner.audit_intelligence.document_lifecycle:bp",
    ]

register_aar_blueprints() then registers the blueprint and its auth pass wraps
every endpoint with require_auth (plus the AI rate limiter) exactly like the
stock intelligence blueprints — no in-module @require_auth needed, and the
routes' internal _guard() provides the company/engagement RBAC.
The SQL here mirrors data_service.py conventions (schema scoping, %s
placeholders, cur-aware joins, CURRENT_TIMESTAMP defaults) so it runs on the
same PostgreSQL backend; a sqlite variant is included for standalone tests.
"""
from __future__ import annotations

import hashlib
import json as _json_mod
import os
import re

from flask import Blueprint

from BackEnd.Services.practitioner.audit_intelligence import routes_data as _rd
from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
from BackEnd.Services.practitioner.audit_intelligence.ingestion import (
    ALLOWED_EXTENSIONS, DOCUMENT_CATEGORIES, MAX_UPLOAD_BYTES,
    storage_root, validate_upload,
)

try:
    from BackEnd.Services.db_service import db_service
except Exception:  # pragma: no cover — standalone import for tooling/tests
    db_service = None  # type: ignore

ENTITY = "audit_ai_document"
_VERSION_RE = re.compile(r"^(\d+)_v(\d+)_")


# ── own blueprint (add-on #3) ────────────────────────────────────────────────
# Registered through the _INTELLIGENCE_BLUEPRINTS list in api_server.py; the
# register_aar_blueprints() pass then applies require_auth and the AI rate
# limiter to every endpoint below (same as routes_core / routes_data / …).
# The routes reuse routes_data helpers (_guard / _json_ok / _options / …) so
# RBAC, engagement scoping and CORS behave identically to the stock endpoints.
bp = Blueprint("aar_intelligence_document_lifecycle_bp", __name__)


# ── additive DDL (per company schema, idempotent) ────────────────────────────
_DDL_POSTGRES = (
    "ALTER TABLE {sch}.audit_ai_documents ADD COLUMN IF NOT EXISTS archived BOOLEAN DEFAULT FALSE",
    "ALTER TABLE {sch}.audit_ai_documents ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ NULL",
    "ALTER TABLE {sch}.audit_ai_documents ADD COLUMN IF NOT EXISTS archived_by INT NULL",
    """CREATE TABLE IF NOT EXISTS {sch}.audit_ai_document_versions (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {cid},
        engagement_id INT NOT NULL,
        document_id INT NOT NULL,
        version_no INT NOT NULL DEFAULT 1,
        action VARCHAR(20) NOT NULL DEFAULT 'update',
        file_name TEXT NOT NULL,
        file_path TEXT NULL,
        mime_type VARCHAR(120) NULL,
        size_bytes BIGINT NULL,
        sha256 VARCHAR(64) NULL,
        parse_status VARCHAR(20) NULL,
        notes TEXT NULL,
        created_by INT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    ("CREATE INDEX IF NOT EXISTS {sch}_ai_docver_idx "
     "ON {sch}.audit_ai_document_versions (document_id, version_no)"),
)
_DDL_SQLITE = (
    "ALTER TABLE {sch}.audit_ai_documents ADD COLUMN archived BOOLEAN DEFAULT FALSE",
    "ALTER TABLE {sch}.audit_ai_documents ADD COLUMN archived_at TIMESTAMP NULL",
    "ALTER TABLE {sch}.audit_ai_documents ADD COLUMN archived_by INT NULL",
    """CREATE TABLE IF NOT EXISTS {sch}.audit_ai_document_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        company_id INT NOT NULL DEFAULT {cid},
        engagement_id INT NOT NULL,
        document_id INT NOT NULL,
        version_no INT NOT NULL DEFAULT 1,
        action VARCHAR(20) NOT NULL DEFAULT 'update',
        file_name TEXT NOT NULL,
        file_path TEXT NULL,
        mime_type VARCHAR(120) NULL,
        size_bytes BIGINT NULL,
        sha256 VARCHAR(64) NULL,
        parse_status VARCHAR(20) NULL,
        notes TEXT NULL,
        created_by INT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    ("CREATE INDEX IF NOT EXISTS {sch}_ai_docver_idx "
     "ON {sch}.audit_ai_document_versions (document_id, version_no)"),
)
_SCHEMA_READY: set[int] = set()


def _dialect() -> str:
    return str(getattr(db_service, "dialect", "postgres") or "postgres").lower()


class DocumentLifecycleService:
    """Persistence for archive/restore/delete/version operations. Own SQL (the
    stock data_service.py stays untouched), same conventions and cur-awareness."""

    def _sch(self, company_id: int) -> str:
        from BackEnd.Services.practitioner.audit_assurance.aar_common import _schema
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

    # ── schema ────────────────────────────────────────────────────────────
    def ensure_schema(self, company_id: int, cur=None) -> None:
        """Idempotent additive migration for one company schema (cached)."""
        if company_id in _SCHEMA_READY:
            return
        sch = self._sch(company_id)
        for stmt in (_DDL_SQLITE if _dialect() == "sqlite" else _DDL_POSTGRES):
            try:
                self._exec(stmt.format(sch=sch, cid=int(company_id)), (), cur=cur)
            except Exception:
                # concurrent migration or older backend without IF NOT EXISTS:
                # verify column presence instead of failing the request
                try:
                    self._fetch_one(
                        f"SELECT archived FROM {sch}.audit_ai_documents LIMIT 1", (), cur=cur)
                except Exception:
                    raise
        _SCHEMA_READY.add(company_id)

    # ── version history ───────────────────────────────────────────────────
    def record_version(self, company_id, engagement_id, doc_id, action, fields,
                       actor, cur=None) -> int:
        sch = self._sch(company_id)
        row = self._fetch_one(
            f"SELECT COALESCE(MAX(version_no),0)+1 AS n FROM {sch}.audit_ai_document_versions "
            f"WHERE document_id=%s AND company_id=%s", (doc_id, company_id), cur=cur)
        version_no = int((row or {}).get("n") or 1)
        self._exec(
            f"INSERT INTO {sch}.audit_ai_document_versions "
            f"(company_id, engagement_id, document_id, version_no, action, file_name, "
            f" file_path, mime_type, size_bytes, sha256, parse_status, notes, created_by) "
            f"VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (company_id, engagement_id, doc_id, version_no, str(action)[:20],
             fields.get("file_name") or "", fields.get("file_path"),
             fields.get("mime_type"), fields.get("size_bytes"), fields.get("sha256"),
             fields.get("parse_status"), fields.get("notes"), actor), cur=cur)
        return version_no

    def list_versions(self, company_id, doc_id, cur=None):
        sch = self._sch(company_id)
        return self._fetch_all(
            f"SELECT * FROM {sch}.audit_ai_document_versions "
            f"WHERE document_id=%s AND company_id=%s ORDER BY version_no ASC, id ASC",
            (doc_id, company_id), cur=cur)

    # ── archive / restore ─────────────────────────────────────────────────
    def set_archived(self, company_id, doc_id, archived: bool, actor, cur=None) -> bool:
        sch = self._sch(company_id)
        if archived:
            # archived documents also drop out of every is_active-filtered list
            # (the stock data_service convention) while keeping their evidence
            sql = (f"UPDATE {sch}.audit_ai_documents SET archived=TRUE, "
                   f"is_active=FALSE, archived_at=CURRENT_TIMESTAMP, archived_by=%s, "
                   f"updated_by=%s, updated_at=CURRENT_TIMESTAMP "
                   f"WHERE id=%s AND company_id=%s")
            params = (actor, actor, doc_id, company_id)
        else:
            # restore: back to the active centre (archived=FALSE + is_active=TRUE)
            sql = (f"UPDATE {sch}.audit_ai_documents SET archived=FALSE, "
                   f"is_active=TRUE, archived_at=NULL, archived_by=NULL, updated_by=%s, "
                   f"updated_at=CURRENT_TIMESTAMP WHERE id=%s AND company_id=%s")
            params = (actor, doc_id, company_id)
        self._exec(sql, params, cur=cur)
        return True

    def set_deleted(self, company_id, doc_id, deleted: bool, actor, cur=None) -> bool:
        """Soft delete / undelete via the is_active convention."""
        sch = self._sch(company_id)
        self._exec(
            f"UPDATE {sch}.audit_ai_documents SET is_active=%s, updated_by=%s, "
            f"updated_at=CURRENT_TIMESTAMP WHERE id=%s AND company_id=%s",
            ((not deleted), actor, doc_id, company_id), cur=cur)
        return True

    def list_archived(self, company_id, engagement_id, cur=None):
        sch = self._sch(company_id)
        return self._fetch_all(
            f"SELECT * FROM {sch}.audit_ai_documents "
            f"WHERE company_id=%s AND engagement_id=%s "
            f"AND (COALESCE(archived, FALSE)=TRUE OR COALESCE(is_active, TRUE)=FALSE) "
            f"ORDER BY id DESC", (company_id, engagement_id), cur=cur)

    # ── reference guards ──────────────────────────────────────────────────
    def snapshot_references(self, company_id, engagement_id, doc_id, cur=None) -> list[int]:
        """Snapshot ids whose assembled data_json carries this document.
        JSON check runs Python-side so the query stays dialect-neutral."""
        sch = self._sch(company_id)
        rows = self._fetch_all(
            f"SELECT id, data_json FROM {sch}.audit_ai_data_snapshots "
            f"WHERE company_id=%s AND engagement_id=%s AND COALESCE(is_active,TRUE)=TRUE",
            (company_id, engagement_id), cur=cur)
        refs: list[int] = []
        for r in rows or []:
            dj = r.get("data_json")
            if isinstance(dj, str):
                try:
                    dj = _json_mod.loads(dj)
                except Exception:
                    dj = {}
            for d in ((dj or {}).get("documents") or []):
                if isinstance(d, dict) and int(d.get("document_id") or -1) == int(doc_id):
                    refs.append(int(r["id"]))
                    break
        return refs

    def evidence_link_count(self, company_id, doc_id, cur=None) -> int:
        sch = self._sch(company_id)
        row = self._fetch_one(
            f"SELECT COUNT(*) AS n FROM {sch}.audit_ai_evidence_links "
            f"WHERE document_id=%s AND company_id=%s AND COALESCE(is_active,TRUE)=TRUE",
            (doc_id, company_id), cur=cur)
        return int((row or {}).get("n") or 0)

    # ── stored-file removal (path-guarded) ────────────────────────────────
    def _safe_stored_path(self, path) -> str | None:
        """Only files inside the ingestion storage root may ever be removed."""
        if not path:
            return None
        try:
            root = os.path.realpath(storage_root())
            real = os.path.realpath(str(path))
            if real == root or not real.startswith(root + os.sep):
                return None
            return real
        except Exception:
            return None

    def remove_stored_files(self, company_id, engagement_id, doc_id, cur=None) -> list[str]:
        """Delete the document's stored files (current + historical versions)."""
        removed: list[str] = []
        sch = self._sch(company_id)
        doc = self._fetch_one(
            f"SELECT file_path FROM {sch}.audit_ai_documents WHERE id=%s AND company_id=%s",
            (doc_id, company_id), cur=cur)
        for path in [(doc or {}).get("file_path")] + [
                v.get("file_path") for v in self.list_versions(company_id, doc_id, cur=cur)]:
            real = self._safe_stored_path(path)
            if real and os.path.isfile(real):
                os.remove(real)
                removed.append(real)
        return removed

    # ── UPDATE: replace file / edit metadata ──────────────────────────────
    def update_document_file(self, company_id, engagement_id, doc_id, actor, *,
                             file_name=None, file_bytes=None, category=None,
                             period_label=None, notes=None, cur=None) -> dict:
        """Replace the stored file (never overwriting previous bytes) and
        re-parse, or edit metadata only. Every change is versioned."""
        doc = ai_data.get_document(company_id, doc_id, cur=cur)
        if not doc or int(doc.get("engagement_id") or 0) != int(engagement_id):
            raise ValueError("Document not found for this engagement.")
        if bool(doc.get("archived")) or doc.get("is_active") is False:
            raise ValueError("Archived or deleted documents must be restored before updating.")
        updates: dict = {}
        if category is not None:
            if category not in DOCUMENT_CATEGORIES:
                raise ValueError("Unknown document category.")
            updates["category"] = category
        if period_label is not None:
            updates["period_label"] = period_label or None
        if notes is not None:
            updates["notes"] = notes or None

        if file_bytes is not None:
            err = validate_upload(file_name, file_bytes)
            if err:
                raise ValueError(err)
            sha = hashlib.sha256(file_bytes).hexdigest()
            mime = ALLOWED_EXTENSIONS[os.path.splitext(file_name or "")[1].lower()]
            # historical bytes of THIS change first (old state), then store new
            old_version = self.record_version(company_id, engagement_id, doc_id, "update", {
                "file_name": doc.get("file_name"), "file_path": doc.get("file_path"),
                "mime_type": doc.get("mime_type"), "size_bytes": doc.get("size_bytes"),
                "sha256": doc.get("sha256"), "parse_status": doc.get("parse_status"),
                "notes": "replaced by document update",
            }, actor, cur=cur)
            safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", file_name or "document")
            folder = os.path.join(storage_root(), str(company_id), str(engagement_id))
            os.makedirs(folder, exist_ok=True)
            new_path = os.path.join(folder, f"{doc_id}_v{old_version + 1}_{safe_name}")
            with open(new_path, "wb") as fh:
                fh.write(file_bytes)
            updates.update({"file_name": file_name, "mime_type": mime,
                            "size_bytes": len(file_bytes), "sha256": sha,
                            "file_path": new_path, "parse_status": "pending"})
        if not updates:
            raise ValueError("Nothing to update: provide a file and/or category, "
                             "period_label or notes.")
        ai_data.update_document(company_id, doc_id, updates, actor, cur=cur)

        if file_bytes is not None:  # re-parse the replacement (extension-aware)
            # Parsing is a SEPARATE concern from the lifecycle (review §3): the
            # replacement is parsed DETERMINISTICALLY only — the AI rescue is a
            # deliberate action on the re-parse endpoint, never an implicit side
            # effect of a document update. The gate note records WHEN the rescue
            # layer would fire so the document centre can point the auditor there.
            from BackEnd.Services.practitioner.audit_intelligence.ingestion import (
                parse_document, next_parse_version)
            from BackEnd.Services.practitioner.audit_intelligence.ai_parse_rescue import (
                attach_gate_note)
            try:
                result = parse_document(file_name, file_bytes)
                summary = dict(result.get("parsed_summary") or {})
                meta = dict(summary.get("parse_metadata") or {})
                meta["parse_version"] = next_parse_version(doc.get("parsed_summary"))
                summary["parse_metadata"] = meta
                result["parsed_summary"] = summary
                result = attach_gate_note(file_name, result)
            except Exception as exc:
                result = {"parse_status": "failed",
                          "parsed_summary": {"error": str(exc)},
                          "data_json": None, "parsed_text": None, "parsed_format": None}
            ai_data.update_document(company_id, doc_id, {
                "parse_status": result.get("parse_status") or "pending",
                "parsed_summary": result.get("parsed_summary") or {},
                "data_json": result.get("data_json"),
                "parsed_text": result.get("parsed_text"),
                "parsed_format": result.get("parsed_format"),
            }, actor, cur=cur)
        else:
            self.record_version(company_id, engagement_id, doc_id, "meta", {
                "file_name": doc.get("file_name"),
                "file_path": doc.get("file_path"),
                "parse_status": doc.get("parse_status"),
                "notes": "metadata update: " + ", ".join(sorted(updates)),
            }, actor, cur=cur)
        return ai_data.get_document(company_id, doc_id, cur=cur) or {}

    # ── hard delete (guarded) ─────────────────────────────────────────────
    def hard_delete(self, company_id, engagement_id, doc_id, actor, *,
                    force: bool = False, cur=None) -> dict:
        """Permanently remove the document row, its version history and the
        stored files. Refuses while referenced by a snapshot or evidence link
        unless force=True (the override lands in the AAR audit trail)."""
        doc = ai_data.get_document(company_id, doc_id, cur=cur)
        if not doc or int(doc.get("engagement_id") or 0) != int(engagement_id):
            raise ValueError("Document not found for this engagement.")
        snap_refs = self.snapshot_references(company_id, engagement_id, doc_id, cur=cur)
        links = self.evidence_link_count(company_id, doc_id, cur=cur)
        blocked = []
        if snap_refs:
            blocked.append(f"assembled snapshot(s) {snap_refs}")
        if links:
            blocked.append(f"{links} evidence link(s)")
        if blocked and not force:
            raise ValueError(
                "Document is referenced by " + " and ".join(blocked) +
                ". Re-assemble the snapshot without it first, or pass force=true "
                "to delete anyway (recorded in the audit trail).")
        removed_files = self.remove_stored_files(company_id, engagement_id, doc_id, cur=cur)
        sch = self._sch(company_id)
        self._exec(f"DELETE FROM {sch}.audit_ai_document_versions "
                   f"WHERE document_id=%s AND company_id=%s", (doc_id, company_id), cur=cur)
        self._exec(f"DELETE FROM {sch}.audit_ai_documents "
                   f"WHERE id=%s AND company_id=%s", (doc_id, company_id), cur=cur)
        return {"deleted": True, "permanent": True, "snapshot_references": snap_refs,
                "evidence_links": links, "forced": bool(force and blocked),
                "files_removed": removed_files,
                "file_name": doc.get("file_name"), "sha256": doc.get("sha256")}


lifecycle = DocumentLifecycleService()


# ── routes on the EXISTING routes_data blueprint ─────────────────────────────
def _parse_lifecycle_body():
    """Engagement id + lifecycle flags from JSON body (POST/PUT) or query (DELETE)."""
    body = _rd._body_json() or {}
    engagement_id = int(body.get("engagement_id") or _rd._query_int("engagement_id") or 0)
    return body, engagement_id


@bp.route("/api/companies/<int:cid>/ai-audit/documents/archived",
              methods=["GET", "OPTIONS"])
def ai_documents_archived(cid: int):
    if _rd.request.method == "OPTIONS":
        return _rd._options()
    try:
        engagement_id = _rd._query_int("engagement_id")
        payload, member, eng, denied = _rd._guard(cid, engagement_id)
        if denied:
            return denied
        lifecycle.ensure_schema(cid)
        docs = lifecycle.list_archived(cid, engagement_id)
        return _rd._json_ok({"documents": [{
            "id": d.get("id"), "file_name": d.get("file_name"),
            "category": d.get("category"), "archived": bool(d.get("archived")),
            "archived_at": d.get("archived_at"),
            "is_active": d.get("is_active"),
            "parse_status": d.get("parse_status"),
        } for d in docs]})
    except Exception as e:
        _rd.current_app.logger.exception("ai_documents_archived failed")
        return _rd._json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/documents/<int:doc_id>/update",
              methods=["POST", "OPTIONS"])
def ai_document_update(cid: int, doc_id: int):
    """Replace the file (multipart 'file') and/or edit category/period/notes.
    The previous file is versioned, never overwritten; the new file re-parses."""
    if _rd.request.method == "OPTIONS":
        return _rd._options()
    try:
        engagement_id = int((_rd.request.form.get("engagement_id") if _rd.request.form
                             else 0) or _rd._query_int("engagement_id") or 0)
        payload, member, eng, denied = _rd._guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        lifecycle.ensure_schema(cid)
        f = _rd.request.files.get("file")
        file_bytes = f.read() if f is not None else None
        if f is None and not (_rd.request.form.get("category")
                              or _rd.request.form.get("period_label")
                              or _rd.request.form.get("notes")):
            return _rd._json_err("Provide a replacement file and/or category, "
                                 "period_label or notes to update.", 400)
        doc = lifecycle.update_document_file(
            cid, engagement_id, doc_id, _rd._actor(payload),
            file_name=(f.filename if f is not None else None),
            file_bytes=file_bytes,
            category=_rd.request.form.get("category"),
            period_label=_rd.request.form.get("period_label"),
            notes=_rd.request.form.get("notes"))
        _rd._audit_aar(cid, _rd._actor(payload), "update_ai_document", ENTITY, doc_id,
                       entity_ref=f"engagement={engagement_id}",
                       after={"file_name": doc.get("file_name"),
                              "sha256": doc.get("sha256"),
                              "parse_status": doc.get("parse_status"),
                              "size_bytes": doc.get("size_bytes")},
                       message="Document updated (previous version retained)")
        return _rd._json_ok({"document": doc}, 200)
    except ValueError as e:
        return _rd._json_err(str(e), 400)
    except Exception as e:
        _rd.current_app.logger.exception("ai_document_update failed")
        return _rd._json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/documents/<int:doc_id>/archive",
              methods=["POST", "OPTIONS"])
def ai_document_archive(cid: int, doc_id: int):
    if _rd.request.method == "OPTIONS":
        return _rd._options()
    try:
        body, engagement_id = _parse_lifecycle_body()
        payload, member, eng, denied = _rd._guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        lifecycle.ensure_schema(cid)
        doc = ai_data.get_document(cid, doc_id)
        if not doc or int(doc.get("engagement_id") or 0) != engagement_id:
            return _rd._json_err("Document not found.", 404)
        if doc.get("is_active") is False:
            return _rd._json_err("Document is deleted; restore it before archiving.", 409)
        lifecycle.set_archived(cid, doc_id, True, _rd._actor(payload))
        lifecycle.record_version(cid, engagement_id, doc_id, "archive",
                                 {"file_name": doc.get("file_name"),
                                  "file_path": doc.get("file_path"),
                                  "parse_status": doc.get("parse_status")},
                                 _rd._actor(payload))
        _rd._audit_aar(cid, _rd._actor(payload), "archive_ai_document", ENTITY, doc_id,
                       entity_ref=f"engagement={engagement_id}",
                       message="Document archived (hidden from the active centre, evidence retained)")
        return _rd._json_ok({"document": ai_data.get_document(cid, doc_id)})
    except Exception as e:
        _rd.current_app.logger.exception("ai_document_archive failed")
        return _rd._json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/documents/<int:doc_id>/restore",
              methods=["POST", "OPTIONS"])
def ai_document_restore(cid: int, doc_id: int):
    """Un-archive and/or un-delete (is_active back to TRUE)."""
    if _rd.request.method == "OPTIONS":
        return _rd._options()
    try:
        body, engagement_id = _parse_lifecycle_body()
        payload, member, eng, denied = _rd._guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        lifecycle.ensure_schema(cid)
        doc = ai_data.get_document(cid, doc_id)
        if not doc or int(doc.get("engagement_id") or 0) != engagement_id:
            return _rd._json_err("Document not found.", 404)
        was_archived = bool(doc.get("archived"))
        was_deleted = doc.get("is_active") is False
        lifecycle.set_archived(cid, doc_id, False, _rd._actor(payload))
        lifecycle.set_deleted(cid, doc_id, False, _rd._actor(payload))
        if was_archived or was_deleted:
            lifecycle.record_version(cid, engagement_id, doc_id, "restore",
                                     {"file_name": doc.get("file_name"),
                                      "file_path": doc.get("file_path"),
                                      "parse_status": doc.get("parse_status")},
                                     _rd._actor(payload))
        _rd._audit_aar(cid, _rd._actor(payload), "restore_ai_document", ENTITY, doc_id,
                       entity_ref=f"engagement={engagement_id}",
                       message="Document restored to the active centre")
        return _rd._json_ok({"document": ai_data.get_document(cid, doc_id)})
    except Exception as e:
        _rd.current_app.logger.exception("ai_document_restore failed")
        return _rd._json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/documents/<int:doc_id>/versions",
              methods=["GET", "OPTIONS"])
def ai_document_versions(cid: int, doc_id: int):
    if _rd.request.method == "OPTIONS":
        return _rd._options()
    try:
        engagement_id = _rd._query_int("engagement_id")
        payload, member, eng, denied = _rd._guard(cid, engagement_id)
        if denied:
            return denied
        lifecycle.ensure_schema(cid)
        doc = ai_data.get_document(cid, doc_id)
        if not doc or int(doc.get("engagement_id") or 0) != engagement_id:
            return _rd._json_err("Document not found.", 404)
        return _rd._json_ok({"versions": lifecycle.list_versions(cid, doc_id)})
    except Exception as e:
        _rd.current_app.logger.exception("ai_document_versions failed")
        return _rd._json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/documents/<int:doc_id>",
              methods=["DELETE", "OPTIONS"])
def ai_document_delete(cid: int, doc_id: int):
    """Soft delete by default (reversible via /restore). ``?permanent=true``
    hard-deletes row + stored files, refusing while the document is referenced
    by an assembled snapshot or evidence link unless ``&force=true``."""
    if _rd.request.method == "OPTIONS":
        return _rd._options()
    try:
        engagement_id = _rd._query_int("engagement_id")
        payload, member, eng, denied = _rd._guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        lifecycle.ensure_schema(cid)
        doc = ai_data.get_document(cid, doc_id)
        if not doc or int(doc.get("engagement_id") or 0) != engagement_id:
            return _rd._json_err("Document not found.", 404)
        actor = _rd._actor(payload)
        permanent = (_rd.request.args.get("permanent") or "").lower() in ("1", "true", "yes")
        if permanent:
            force = (_rd.request.args.get("force") or "").lower() in ("1", "true", "yes")
            result = lifecycle.hard_delete(cid, engagement_id, doc_id, actor, force=force)
            _rd._audit_aar(cid, actor, "hard_delete_ai_document", ENTITY, doc_id,
                           entity_ref=f"engagement={engagement_id}",
                           before={"file_name": result.get("file_name"),
                                   "sha256": result.get("sha256")},
                           after={"forced": result.get("forced"),
                                  "snapshot_references": result.get("snapshot_references")},
                           message="Document PERMANENTLY deleted"
                                   + (" (force override)" if result.get("forced") else ""))
            return _rd._json_ok({"document": result})
        lifecycle.set_deleted(cid, doc_id, True, actor)
        lifecycle.record_version(cid, engagement_id, doc_id, "delete",
                                 {"file_name": doc.get("file_name"),
                                  "file_path": doc.get("file_path"),
                                  "parse_status": doc.get("parse_status")},
                                 actor)
        _rd._audit_aar(cid, actor, "delete_ai_document", ENTITY, doc_id,
                       entity_ref=f"engagement={engagement_id}",
                       before={"file_name": doc.get("file_name")},
                       message="Document deleted (soft — restorable via /restore)")
        return _rd._json_ok({"document": {"id": doc_id, "deleted": True,
                                          "restorable": True}})
    except ValueError as e:
        return _rd._json_err(str(e), 409)
    except Exception as e:
        _rd.current_app.logger.exception("ai_document_delete failed")
        return _rd._json_err(str(e), 500)


_REGISTERED = False


def register(app=None) -> dict:
    """Idempotent activation (tooling / tests / manual wiring).

    Preferred activation is the _INTELLIGENCE_BLUEPRINTS entry in api_server.py
    (document_lifecycle:bp) — the blueprint is then registered and wrapped with
    require_auth + the AI rate limiter by register_aar_blueprints() like every
    other intelligence blueprint. ``register(app)`` additionally registers the
    blueprint directly on the given app (skipped when already present) and
    installs the ingestion extensions so update/re-parse use the v2 readers.
    """
    global _REGISTERED
    report = {"already_registered": False, "routes": [
        "POST    /documents/<id>/update", "POST    /documents/<id>/archive",
        "POST    /documents/<id>/restore", "DELETE  /documents/<id>",
        "GET     /documents/<id>/versions", "GET     /documents/archived"]}
    if _REGISTERED:
        report["already_registered"] = True
    else:
        try:
            from BackEnd.Services.practitioner.audit_intelligence import ingestion_extensions
            report["ingestion_extensions"] = ingestion_extensions.install()
        except Exception as exc:  # extension optional for lifecycle operations
            report["ingestion_extensions"] = {"error": str(exc)}
        _REGISTERED = True
    if app is not None:
        try:
            if bp.name not in {b.name for b in getattr(app, "blueprints", {}).values()}:
                app.register_blueprint(bp)
                report["blueprint_registered"] = True
            else:
                report["blueprint_registered"] = False
        except Exception as exc:  # never break caller boot on registration issues
            report["blueprint_registered"] = False
            report["blueprint_error"] = str(exc)
    return report
