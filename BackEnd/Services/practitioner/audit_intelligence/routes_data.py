"""FinSage AI Audit Intelligence — data routes: document centre (Mode B),
account mappings and data validation endpoints."""
from __future__ import annotations

import os

from flask import Blueprint, current_app, request

from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _body_json, _query_str, _query_int,
    _payload, _actor, _check_company, _can_view_audit, _can_manage_audit,
    _audit_aar,
)
from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
from BackEnd.Services.practitioner.audit_intelligence.ingestion import (
    ingest_document, next_parse_version, DOCUMENT_CATEGORIES,
)
from BackEnd.Services.practitioner.audit_intelligence.permissions import (
    _resolve_engagement, _resolve_audit_target, engagement_mode,
)
from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
    create_external_snapshot, classify_document,
)
from BackEnd.Services.practitioner.audit_intelligence.accounting_data import (
    CLASSIFICATIONS,
    AccountingDataAccess,
)

bp = Blueprint("aar_intelligence_data_bp", __name__)

ENTITY = "audit_ai_document"


def _guard(cid: int, engagement_id: int, manage: bool = False):
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return None, None, None, denied
    if manage and not _can_manage_audit(payload):
        return None, None, None, _json_err("Not permitted to manage AI Audit data.", 403)
    if not manage and not _can_view_audit(payload):
        return None, None, None, _json_err("Not permitted to view AI Audit data.", 403)
    member, err, eng = _resolve_engagement(payload, cid, engagement_id)
    if err:
        return None, None, None, err
    return payload, member, eng, None


def _client_company_name(target_company_id) -> str | None:
    """Display name of the linked client (target) company for Mode A screens.

    target_company_id references public.companies; a missing row or a lookup
    failure simply returns None so the UI falls back to "client company #<id>".
    """
    if not target_company_id:
        return None
    try:
        from BackEnd.Services.practitioner.audit_intelligence.permissions import db_service
        row = db_service.fetch_one(
            "SELECT name FROM public.companies WHERE id=%s LIMIT 1",
            (int(target_company_id),),
        )
        return (row or {}).get("name") or None
    except Exception:
        return None


def _parser_availability() -> dict:
    """Which optional document parsers are importable on this server.

    Missing packages never block an upload (files are always stored + hashed)
    but leave PDF/DOCX/image documents in needs_review until installed, so the
    document centre reports them instead of failing with a truncated warning."""
    out = {}
    for key, mod in (("pdfplumber", "pdfplumber"), ("openpyxl", "openpyxl"),
                     ("docx", "docx"), ("pytesseract", "pytesseract")):
        try:
            __import__(mod)
            out[key] = True
        except Exception:
            out[key] = False
    return out


@bp.route("/api/companies/<int:cid>/ai-audit/data-sources", methods=["GET", "OPTIONS"])
def ai_data_sources(cid: int):
    """Mode status: integrated client link or external documents (plan §11.1 #2)."""
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        mode = engagement_mode(eng)
        out = {
            "mode": mode,
            "engagement_id": engagement_id,
            "target_company_id": eng.get("target_company_id"),
            "target_company_name": _client_company_name(eng.get("target_company_id")),
        }
        if mode == "integrated":
            try:
                access = AccountingDataAccess(cid, eng)
                out["validation"] = access.validate()
                out["journal_bounds"] = access.get_journal_bounds()
                out["ledger_bounds"] = access.get_ledger_bounds()
            except Exception as exc:
                out["validation"] = {"error": str(exc), "all_ok": False}
        else:
            docs = ai_data.list_documents(cid, engagement_id, compact=True)
            out["documents"] = [{
                "id": d.get("id"), "category": d.get("category"),
                "file_name": d.get("file_name"), "parse_status": d.get("parse_status"),
                "period_label": d.get("period_label"),
            } for d in docs]
            # classification reads parsed_summary when the compact list omits
            # data_json — a workbook with statements/schedules is recognised too
            parsed_tb = [d for d in docs
                         if classify_document(d)["kind"] in ("tb", "tb_gl")]
            out["parseable_documents"] = len(parsed_tb)
            out["validation"] = {
                "all_ok": bool(parsed_tb),
                "discrepancy_count": 0 if parsed_tb else 1,
                "checks": [{
                    "check": "parsed_trial_balance_available",
                    "ok": bool(parsed_tb),
                    "detail": "Upload and parse a trial balance (CSV/XLSX) to enable analysis."
                    if not parsed_tb else f"{len(parsed_tb)} parsed dataset(s) available.",
                }],
            }
        latest = ai_data.get_latest_snapshot(cid, engagement_id)
        out["latest_snapshot"] = {k: latest.get(k) for k in
                                  ("id", "snapshot_no", "mode", "period_end", "created_at")} if latest else None
        return _json_ok({"data_sources": out})
    except Exception as e:
        current_app.logger.exception("ai_data_sources failed")
        return _json_err(str(e), 500)


# ── Document centre (Mode B) ─────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/ai-audit/documents", methods=["GET", "POST", "OPTIONS"])
def ai_documents(cid: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id") or int(
            (request.form.get("engagement_id") or 0) if request.method == "POST" else 0)
        payload, member, eng, denied = _guard(cid, engagement_id,
                                              manage=(request.method == "POST"))
        if denied:
            return denied
        if request.method == "GET":
            category = _query_str("category")
            # COMPACT list (review §2): parsed_summary travels (it carries the
            # layout/totals/warnings/quality assessment the document centre
            # classifies from); data_json and parsed_text — megabytes for a
            # large general ledger — are served by the detail endpoint only.
            return _json_ok({"documents": ai_data.list_documents(cid, engagement_id,
                                                                 category=category or None,
                                                                 compact=True),
                             "categories": DOCUMENT_CATEGORIES,
                             "parsers": _parser_availability()})
        # POST — multipart upload
        if "file" not in request.files:
            return _json_err("A file part is required.", 400)
        f = request.files["file"]
        file_bytes = f.read()
        doc = ingest_document(
            cid, engagement_id, _actor(payload),
            category=request.form.get("category") or "other_relevant_documents",
            file_name=f.filename or "document",
            file_bytes=file_bytes,
            period_label=request.form.get("period_label") or "",
            notes=request.form.get("notes") or "",
        )
        _audit_aar(cid, _actor(payload), "upload_ai_document", ENTITY, doc.get("id"),
                   entity_ref=f"engagement={engagement_id}",
                   after={"file_name": doc.get("file_name"),
                          "sha256": doc.get("sha256"),
                          "parse_status": doc.get("parse_status")},
                   message="Document uploaded to the engagement document centre")
        return _json_ok({"document": doc}, 201)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        current_app.logger.exception("ai_documents failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/documents/<int:doc_id>", methods=["GET", "OPTIONS"])
def ai_document_detail(cid: int, doc_id: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        doc = ai_data.get_document(cid, doc_id)
        if not doc or int(doc.get("engagement_id") or 0) != engagement_id:
            return _json_err("Document not found.", 404)
        return _json_ok({"document": doc})
    except Exception as e:
        current_app.logger.exception("ai_document_detail failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/documents/<int:doc_id>/reparse",
          methods=["POST", "OPTIONS"])
def ai_document_reparse(cid: int, doc_id: int):
    """Re-parse a stored document (review §3 re-parse requirements).

    1-2. _guard verifies the user belongs to the company and the document
         belongs to the engagement.  3. the ORIGINAL stored bytes are read
    (never modified).  4. the deterministic parser always runs first.
    5-6. the LLM rescue runs only when EXPLICITLY requested (``rescue: true``
         in the body) AND the layer is enabled.  7. the rescue result has
         already passed the arithmetic invariants.  8. a NEW parse version is
         recorded (parse_metadata.parse_version + an audit_ai_document_versions
         row) — the previous extraction stays in the version history instead
         of being silently overwritten.  9-10. parser type, version, timestamp
         and warnings travel in parsed_summary; the updated document is
         returned. A failed rescue never erases a successful deterministic
         parse (ai_parse_rescue is fail-open)."""
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        doc = ai_data.get_document(cid, doc_id)
        if not doc or int(doc.get("engagement_id") or 0) != engagement_id:
            return _json_err("Document not found.", 404)
        want_rescue = bool(body.get("rescue"))
        if want_rescue:
            from BackEnd.Services.practitioner.audit_intelligence.ai_parse_rescue import (
                rescue_enabled, parse_document_with_rescue)
            if not rescue_enabled():
                return _json_err(
                    "AI rescue was requested but the layer is not enabled on this "
                    "server (AUDIT_AI_PARSE_RESCUE is off) — re-parse without the "
                    "rescue option, or enable the layer first.", 409)
        path = doc.get("file_path")
        if not path or not os.path.exists(path):
            return _json_err("Stored file is no longer available on the server.", 404)
        with open(path, "rb") as fh:
            file_bytes = fh.read()
        if want_rescue:
            result = parse_document_with_rescue(doc.get("file_name"), file_bytes)
        else:
            # deterministic only — the AI rescue is never implicit (review §3 #6)
            from BackEnd.Services.practitioner.audit_intelligence.ingestion import (
                parse_document)
            result = parse_document(doc.get("file_name"), file_bytes)
            from BackEnd.Services.practitioner.audit_intelligence.ai_parse_rescue import (
                attach_gate_note)
            result = attach_gate_note(doc.get("file_name"), result)
        # NEW parse version: bump the counter, never overwrite the previous history
        summary = dict(result.get("parsed_summary") or {})
        meta = dict(summary.get("parse_metadata") or {})
        parse_version = next_parse_version(doc.get("parsed_summary"))
        meta["parse_version"] = parse_version
        summary["parse_metadata"] = meta
        result["parsed_summary"] = summary
        actor = _actor(payload)
        ai_data.update_document(cid, doc_id, {
            "parse_status": result.get("parse_status") or "pending",
            "parsed_summary": result.get("parsed_summary") or {},
            "data_json": result.get("data_json"),
            "parsed_text": result.get("parsed_text"),
            "parsed_format": result.get("parsed_format"),
        }, actor)
        # version history row (best effort — the versions table is created by
        # the lifecycle blueprint's additive migration)
        try:
            from BackEnd.Services.practitioner.audit_intelligence.document_lifecycle import (
                lifecycle)
            lifecycle.ensure_schema(cid)
            lifecycle.record_version(cid, engagement_id, doc_id, "reparse", {
                "file_name": doc.get("file_name"),
                "file_path": doc.get("file_path"),
                "sha256": doc.get("sha256"),
                "parse_status": result.get("parse_status"),
                "notes": (f"parse version {parse_version} "
                          f"({'deterministic + AI rescue' if want_rescue else 'deterministic'}; "
                          f"{len(summary.get('warnings') or [])} warning(s))"),
            }, actor)
        except Exception:
            pass
        _audit_aar(cid, actor, "reparse_ai_document", ENTITY, doc_id,
                   entity_ref=f"engagement={engagement_id}",
                   after={"parse_status": result.get("parse_status"),
                          "parse_version": parse_version,
                          "rescue": bool(want_rescue)},
                   message="Document re-parsed"
                           + (" with the AI-rescue option" if want_rescue else ""))
        return _json_ok({"document": ai_data.get_document(cid, doc_id)})
    except Exception as e:
        current_app.logger.exception("ai_document_reparse failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/external-snapshot", methods=["POST", "OPTIONS"])
def ai_external_snapshot(cid: int):
    """Assemble a Mode B snapshot from parsed documents (plan §5 completion)."""
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or 0)
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        doc_ids = [int(d) for d in (body.get("document_ids") or []) if d]
        if not doc_ids:
            return _json_err("document_ids is required.", 400)
        snap = create_external_snapshot(
            cid, eng, _actor(payload),
            period_end=body.get("period_end") or eng.get("fiscal_year_end"),
            document_ids=doc_ids,
            notes=body.get("notes") or "",
        )
        _audit_aar(cid, _actor(payload), "create_ai_external_snapshot", "audit_ai",
                   snap.get("id"), entity_ref=f"engagement={engagement_id}",
                   after={"snapshot_no": snap.get("snapshot_no"),
                          "record_counts": snap.get("record_counts")},
                   message="External-mode snapshot assembled from parsed documents")
        return _json_ok({"snapshot": snap}, 201)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        current_app.logger.exception("ai_external_snapshot failed")
        return _json_err(str(e), 500)


# ── Account mappings ─────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/ai-audit/account-mappings", methods=["GET", "POST", "OPTIONS"])
def ai_account_mappings(cid: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json() if request.method == "POST" else {}
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id,
                                              manage=(request.method == "POST"))
        if denied:
            return denied
        if request.method == "GET":
            return _json_ok({"mappings": ai_data.list_account_mappings(cid, engagement_id),
                             "classifications": CLASSIFICATIONS})
        account_code = str(body.get("account_code") or "").strip()
        if not account_code:
            return _json_err("account_code is required.", 400)
        classification = body.get("classification")
        if classification not in CLASSIFICATIONS:
            return _json_err(f"classification must be one of: {', '.join(CLASSIFICATIONS)}", 400)
        actor = _actor(payload)
        with db_transaction() as (conn, cur):
            mapping_id = ai_data.upsert_account_mapping(
                cid, engagement_id, account_code, {
                    "account_name": body.get("account_name"),
                    "classification": classification,
                    "confidence": body.get("confidence"),
                }, actor, cur=cur)
        _audit_aar(cid, actor, "map_ai_account", "audit_ai_account_mapping", mapping_id,
                   entity_ref=f"engagement={engagement_id},code={account_code}",
                   after={"classification": classification},
                   message="Auditor account classification recorded")
        return _json_ok({"mappings": ai_data.list_account_mappings(cid, engagement_id)}, 201)
    except Exception as e:
        current_app.logger.exception("ai_account_mappings failed")
        return _json_err(str(e), 500)


def db_transaction():
    from BackEnd.Services.db_service import db_service
    return db_service.transaction()
