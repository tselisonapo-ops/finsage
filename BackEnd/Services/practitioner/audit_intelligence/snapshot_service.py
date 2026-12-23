"""FinSage AI Audit Intelligence — snapshots and change monitoring (Phase 4).

Every audit analysis is tied to a clearly identifiable version of the client's
accounting records (plan §4.1):

    * Mode A (integrated): the snapshot stores population BOUNDS (max journal /
      ledger ids), record counts and a cryptographic fingerprint — it does NOT
      duplicate the client dataset. The analytics engine re-reads the live
      records bounded by those ids, so a run reproduces the snapshotted
      population.
    * Mode B (external): the parsed datasets themselves are stored in
      data_json (immutable upload version).

Snapshots are never overwritten — each create allocates the next snapshot_no.
Change detection (plan §4.3) compares two snapshots / live bounds and records
audit_ai_change_events; impact assessment maps affected accounts to findings.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.accounting_data import (
    AccountingDataAccess, dataset_fingerprint,
)
from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
from BackEnd.Services.practitioner.audit_intelligence.permissions import (
    _resolve_audit_target, engagement_mode,
)

try:
    from BackEnd.Services.db_service import db_service
except Exception:  # pragma: no cover
    db_service = None  # type: ignore


# ═════════════════════════════════════════════════════════════════════════════
# Document classification + evidence records (review §1 / §5).
#
# Four distinct concepts, no longer collapsed into one boolean:
#   Document       — the original file supplied by the client
#   Extraction     — what FinSage managed to retrieve from that file
#   Evidence dataset — the structured financial information extracted
#   Analytical evidence — the information a particular procedure actually uses
# The classification reads what the parser ACTUALLY extracted (data_json first,
# parsed_summary second — the compact list endpoint omits data_json) instead of
# recognising only the two legacy single-table layouts.
# ═════════════════════════════════════════════════════════════════════════════

def _as_obj(value) -> dict:
    """JSONB value → dict (psycopg2 returns dicts; sqlite/text paths str)."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            return {}
    return value if isinstance(value, dict) else {}


def _rows_present(value) -> bool:
    return isinstance(value, list) and len(value) > 0


def classify_document(doc: dict) -> dict:
    """Dataset-aware classification (backend mirror of the updated frontend
    lcDocEligibility / aiDocEligibility).

    Returns {"kind": tb | gl | tb_gl | statements | schedule | text | None,
             "dataset_types": [...]}. A workbook is NEVER labelled a trial
    balance just because it is a workbook — the label reflects content."""
    ps = _as_obj((doc or {}).get("parsed_summary"))
    totals = _as_obj(ps.get("totals"))
    data = _as_obj((doc or {}).get("data_json"))
    sheets = ps.get("sheets") if isinstance(ps.get("sheets"), list) else []
    if not sheets:
        sheets = data.get("sheets") if isinstance(data.get("sheets"), list) else []

    def sheet_has_rows(role: str) -> bool:
        return any(s.get("role") == role and int(s.get("rows_parsed") or 0) > 0
                   for s in sheets if isinstance(s, dict))

    has_tb = (int(totals.get("trial_balance_rows") or 0) > 0
              or int(totals.get("rows") or 0) > 0            # legacy CSV TB totals
              or _rows_present(data.get("trial_balance"))
              or sheet_has_rows("trial_balance"))
    has_gl = (int(totals.get("journals") or 0) > 0
              or _rows_present(data.get("journals"))
              or sheet_has_rows("general_ledger"))
    statements = data.get("draft_statements") or {}
    has_statements = (isinstance(statements, dict) and len(statements) > 0
                      or isinstance(totals.get("statements_found"), list)
                      and len(totals.get("statements_found") or []) > 0
                      or sheet_has_rows("draft_income_statement")
                      or sheet_has_rows("draft_financial_position")
                      or sheet_has_rows("draft_cash_flows"))
    schedules = data.get("schedules") or {}
    has_schedules = (isinstance(schedules, dict) and len(schedules) > 0
                     or isinstance(totals.get("schedules_found"), list)
                     and len(totals.get("schedules_found") or []) > 0
                     or sheet_has_rows("supporting_schedule"))

    if has_tb and has_gl:
        kind = "tb_gl"
    elif has_tb:
        kind = "tb"
    elif has_gl:
        kind = "gl"
    elif has_statements:
        kind = "statements"
    elif has_schedules:
        kind = "schedule"
    elif ps.get("text_chars") or (doc or {}).get("parsed_text"):
        kind = "text"
    else:
        kind = None

    dataset_types: list = []
    if kind in ("tb", "tb_gl"):
        dataset_types.append("trial_balance")
    if kind in ("gl", "tb_gl"):
        dataset_types.append("journals")
    if has_statements:
        dataset_types.append("draft_statements")
    if has_schedules:
        dataset_types.append("schedules")
    if kind == "text":
        dataset_types.append("text")
    return {"kind": kind, "dataset_types": dataset_types}


# Which analytical families can consume which dataset type. The engine still
# decides per test — this map keeps a schedule from being selected merely
# because it exists (review §5A: dataset-specific eligibility).
DATASET_ANALYSES = {
    "trial_balance": ["tb_analytics", "ratio_analysis", "fs_vs_tb_consistency"],
    "journals": ["ledger_tests", "journal_testing", "sampling"],
    "draft_statements": ["preaudit_analytics", "statement_invariants", "ratio_analysis"],
    "schedules": ["schedule_analytics"],
    "text": ["consistency_signals", "non_financial_indicators"],
}

DOCUMENT_TYPE_LABELS = {
    "tb": "trial_balance", "gl": "general_ledger", "tb_gl": "trial_balance_and_general_ledger",
    "statements": "draft_financial_statements", "schedule": "supporting_schedules",
    "text": "text_evidence", None: "unparsed",
}

_PERIOD_YEAR_RE = re.compile(r"(20\d{2})")

# explicit period-end dates in labels / file names: '31Dec2026', '31 Dec 26',
# '2026-12-31', '31-12-2026' — the reporting date the client names, preferred
# over the GL's last posting date (run #37 follow-up)
_EXPLICIT_DATE_RE = re.compile(
    r"(?:(20\d{2})-(\d{2})-(\d{2})"
    r"|(?<![0-9])(\d{1,2})\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s*(\d{2,4})"
    r"|(?<![0-9])(\d{1,2})-(\d{2})-(20\d{2}))", re.I)
_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7,
           "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}


def _explicit_period_dates(docs: list) -> list:
    """Explicit period-end dates ('31Dec2026' in a schedule file name, an ISO
    date in a period label) found across the snapshot's documents, as ISO
    strings. Only plausible period ENDS are kept (day >= 15 — a reporting
    date late in its month, avoiding day-of-posting noise)."""
    out: list = []
    for d in (docs or []):
        blob = f"{(d or {}).get('period_label') or ''} {(d or {}).get('file_name') or ''}"
        for m in _EXPLICIT_DATE_RE.finditer(blob):
            y = mo = dy = None
            if m.group(1):
                y, mo, dy = int(m.group(1)), int(m.group(2)), int(m.group(3))
            elif m.group(5):
                dy, mo, y = int(m.group(4)), _MONTHS.get(m.group(5).lower()), int(m.group(6))
                if y < 100:
                    y += 2000
            else:
                dy, mo, y = int(m.group(7)), int(m.group(8)), int(m.group(9))
            if not y or not mo or not dy or not (1 <= mo <= 12) or not (1 <= dy <= 31):
                continue
            if dy < 15:
                continue  # a reporting date sits late in its month
            try:
                from datetime import date as _d
                _d(y, mo, dy)
            except ValueError:
                continue
            out.append(f"{y:04d}-{mo:02d}-{dy:02d}")
    return out


def _doc_period_year(doc: dict) -> Optional[int]:
    years = _PERIOD_YEAR_RE.findall(str((doc or {}).get("period_label") or ""))
    return int(years[-1]) if years else None


def _period_check(doc: dict, period_end) -> Optional[str]:
    """match | mismatch | None (unknown — no label or no period_end year)."""
    doc_year = _doc_period_year(doc)
    pe_years = _PERIOD_YEAR_RE.findall(str(period_end or ""))
    if doc_year is None or not pe_years:
        return None
    return "match" if doc_year == int(pe_years[-1]) else "mismatch"


def build_evidence_record(doc: dict, *, included: bool = True,
                          exclusion_reason: Optional[str] = None,
                          duplicate_of: Optional[int] = None,
                          period_status: Optional[str] = None,
                          tb_dataset_excluded: bool = False) -> dict:
    """Structured evidence record for one selected document (review §5)."""
    cls = classify_document(doc)
    ps = _as_obj((doc or {}).get("parsed_summary"))
    meta = _as_obj(ps.get("parse_metadata"))
    qa = _as_obj(ps.get("quality_assessment"))
    fallback_validation = {"parsed": "passed", "text_parsed": "not_checkable",
                           "needs_review": "review_required", "failed": "failed",
                           "skipped": "not_checkable", "pending": "not_checkable"}
    validation_status = qa.get("status") or fallback_validation.get(
        str((doc or {}).get("parse_status")), "not_checkable")
    record = {
        "document_id": (doc or {}).get("id"),
        "document_name": (doc or {}).get("file_name"),
        "document_type": DOCUMENT_TYPE_LABELS.get(cls["kind"]),
        "source_format": (doc or {}).get("parsed_format")
                         or os.path.splitext(str((doc or {}).get("file_name") or ""))[1].lstrip(".") or None,
        "parser_method": "rescue" if ps.get("rescued") else "deterministic",
        "parse_version": int(meta.get("parse_version") or 1),
        "dataset_types": cls["dataset_types"],
        "validation_status": validation_status,
        "review_status": "pending",
        "included_in_snapshot": bool(included),
        "period_check": period_status,
        "analysis_capabilities": [a for t in cls["dataset_types"]
                                 for a in DATASET_ANALYSES.get(t, [])],
    }
    if exclusion_reason:
        record["exclusion_reason"] = exclusion_reason
    if duplicate_of is not None:
        record["duplicate_of"] = duplicate_of
    if tb_dataset_excluded:
        record["tb_dataset_excluded"] = True
    if qa.get("status") == "review_required":
        record["quality_warnings"] = (qa.get("review_requirements")
                                      or qa.get("warnings") or [])[:3]
    return record


def _tb_fingerprint(tb_rows: list) -> str:
    """Content fingerprint of a trial-balance dataset (duplicate detection
    beyond file hashes: the same TB re-exported under a different name)."""
    payload = sorted(
        (str(r.get("account_code") or r.get("account") or ""),
         round(float(r.get("balance") or 0.0), 2))
        for r in (tb_rows or []) if isinstance(r, dict))
    blob = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def create_snapshot(firm_company_id: int, engagement: dict, actor: int, *,
                    period_end, prior_period_ends=None, notes: str = "",
                    cur=None) -> dict:
    """Create an immutable snapshot of the client's accounting population.

    Mode A captures version bounds + hash; Mode B expects data_json supplied by
    the ingestion pipeline (external_parsed_snapshot).
    """
    mode = engagement_mode(engagement)
    snapshot_no = ai_data.next_snapshot_no(firm_company_id, engagement["id"], cur=cur)
    fields = {
        "snapshot_no": snapshot_no,
        "mode": mode,
        "period_end": period_end,
        "prior_period_ends": prior_period_ends or [],
        "status": "ready",
        "notes": notes or None,
        "target_company_id": _resolve_audit_target(engagement),
    }

    if mode == "integrated":
        access = AccountingDataAccess(firm_company_id, engagement)
        bounds = access.get_journal_bounds(cur=cur)
        ledger_bounds = access.get_ledger_bounds(cur=cur)
        counts = {
            "journals": int(bounds.get("n") or 0),
            "ledger_rows": int(ledger_bounds.get("n") or 0),
        }
        source_meta = {
            "max_journal_id": int(bounds.get("max_id") or 0),
            "max_ledger_id": int(ledger_bounds.get("max_id") or 0),
            "journal_min_date": str(bounds.get("min_date") or ""),
            "journal_max_date": str(bounds.get("max_date") or ""),
            "extraction_timestamp_note": "bounds captured at snapshot creation; "
                                         "analysis reads records with id <= captured max",
        }
        fingerprint_input = {
            "mode": mode,
            "target": fields["target_company_id"],
            "period_end": str(period_end or ""),
            "journals": counts["journals"],
            "max_journal_id": source_meta["max_journal_id"],
            "max_ledger_id": source_meta["max_ledger_id"],
        }
        import json as _json
        import hashlib as _hashlib
        content_hash = _hashlib.sha256(
            _json.dumps(fingerprint_input, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        fields.update({
            "record_counts": counts,
            "source_meta": source_meta,
            "content_hash": content_hash,
        })
    else:
        raise ValueError("External-mode snapshots are created from parsed documents "
                         "via create_external_snapshot().")

    new_id = ai_data.create_snapshot(firm_company_id, engagement["id"], fields, actor, cur=cur)
    return ai_data.get_snapshot(firm_company_id, new_id, cur=cur) or {"id": new_id, **fields}


def create_external_snapshot(firm_company_id: int, engagement: dict, actor: int, *,
                             period_end, document_ids: list[int], notes: str = "",
                             cur=None) -> dict:
    """Assemble a Mode B snapshot from parsed external documents.

    Merges the parsed trial_balance / journal populations from the given
    documents into one dataset stored in data_json (plan §5: both modes feed the
    same unified analytical engine).

    Evidence safeguards (review §5) — selection is no longer assumed suitable:
      * every selected document contributes a structured EVIDENCE RECORD
        (dataset types, parser method, parse version, validation status);
      * duplicate uploads (identical sha256, or the same TB content re-exported
        under a different file name) are detected and NOT included twice;
      * a document whose period label contradicts the snapshot period never
        silently becomes the primary trial balance (flagged; excluded when a
        matching-period TB exists);
      * the original uploaded files are never modified — evidence provenance
        (document id, file name, sha256, parse version) travels with the
        snapshot in ``data_json["evidence"]``.
    """
    tb_rows: list[dict] = []
    gl_rows: list[dict] = []
    merged_from: list[dict] = []
    fs_texts: list[dict] = []
    parsed_texts: list[dict] = []
    draft_statements: list[dict] = []
    workbook_sheets: list[dict] = []
    schedules: dict = {}
    evidence: list[dict] = []
    record_by_id: dict = {}
    recon_warnings: list[str] = []

    # pass 1 — fetch, classify, duplicate detection, period check
    included_docs: list[dict] = []
    seen_sha: dict[str, int] = {}
    for doc_id in document_ids or []:
        doc = ai_data.get_document(firm_company_id, doc_id, cur=cur)
        if not doc:
            record = {"document_id": doc_id, "document_name": None,
                      "included_in_snapshot": False,
                      "exclusion_reason": "document not found in this engagement"}
            evidence.append(record)
            continue
        cls = classify_document(doc)
        period_status = _period_check(doc, period_end)
        sha = doc.get("sha256")
        if sha and sha in seen_sha:
            record = build_evidence_record(
                doc, included=False, duplicate_of=seen_sha[sha],
                exclusion_reason=(f"duplicate of document #{seen_sha[sha]} "
                                  "(identical sha256) — its datasets are already "
                                  "in this snapshot"),
                period_status=period_status)
            evidence.append(record)
            recon_warnings.append(
                f"Document #{doc_id} ({doc.get('file_name')}) is a byte-identical "
                f"duplicate of document #{seen_sha[sha]} — included once, not twice.")
            continue
        if sha:
            seen_sha[sha] = doc_id
        record = build_evidence_record(doc, included=True, period_status=period_status)
        evidence.append(record)
        record_by_id[doc_id] = record
        included_docs.append(doc)
        if period_status == "mismatch":
            recon_warnings.append(
                f"Document #{doc_id} ({doc.get('file_name')}) carries period label "
                f"'{doc.get('period_label')}' which does not match the snapshot "
                f"period end {period_end} — verify before relying on it.")

    # a mismatched-period TB may not silently become the primary TB when a
    # matching-period TB exists among the selected documents
    matched_tb_docs = [d for d in included_docs
                       if classify_document(d)["kind"] in ("tb", "tb_gl")
                       and _period_check(d, period_end) != "mismatch"]
    primary_tb_exists = bool(matched_tb_docs)

    # pass 2 — merge the datasets of the INCLUDED documents (fingerprint dedupe)
    seen_tb_fp: dict[str, int] = {}
    for doc in included_docs:
        doc_id = doc.get("id")
        data = _as_obj(doc.get("data_json"))
        cls = classify_document(doc)

        doc_tb_rows = [dict(r) for r in (data.get("trial_balance") or [])]
        if doc_tb_rows:
            fp = _tb_fingerprint(doc_tb_rows)
            if fp in seen_tb_fp:
                record_by_id[doc_id]["tb_dataset_excluded"] = True
                record_by_id[doc_id]["exclusion_reason"] = (
                    f"trial balance content duplicates document "
                    f"#{seen_tb_fp[fp]} (same accounts and balances)")
                recon_warnings.append(
                    f"Document #{doc_id} ({doc.get('file_name')}) contains the same "
                    f"trial balance as document #{seen_tb_fp[fp]} — its TB dataset "
                    "is NOT merged twice.")
                doc_tb_rows = []
            elif cls["kind"] in ("tb", "tb_gl") and _period_check(doc, period_end) == "mismatch" \
                    and primary_tb_exists:
                record_by_id[doc_id]["tb_dataset_excluded"] = True
                record_by_id[doc_id]["exclusion_reason"] = (
                    "period label does not match the snapshot period — a "
                    "matching-period trial balance is available")
                recon_warnings.append(
                    f"Trial balance of document #{doc_id} ({doc.get('file_name')}) "
                    f"covers a different period ({doc.get('period_label')}) and was "
                    "NOT used as the primary trial balance.")
                doc_tb_rows = []
            else:
                seen_tb_fp[fp] = doc_id
        tb_rows.extend(doc_tb_rows)
        for r in (data.get("journals") or []):
            gl_rows.append(dict(r))
        # supporting schedules (asset register, loan amortisation, payroll…)
        # travel with the snapshot so FA-01 / REL-08/09 / LOAN-01 analyse the
        # document populations instead of reporting them missing
        for role, chunks in (data.get("schedules") or {}).items():
            for ch in (chunks or []):
                schedules.setdefault(role, []).append({
                    "document_id": doc_id,
                    "file_name": doc.get("file_name"),
                    "category": doc.get("category"),
                    **(ch or {})})
        # multi-sheet workbook: draft statements + per-sheet roles travel with
        # the snapshot so the pre-audit analysis can use them (PA-05/PA-06)
        for st_role, st in (data.get("draft_statements") or {}).items():
            if st and st.get("items"):
                draft_statements.append({"document_id": doc_id,
                                         "file_name": doc.get("file_name"),
                                         "role": st_role, **st})
        for sh in (data.get("sheets") or []):
            workbook_sheets.append({"document_id": doc_id,
                                    "sheet": sh.get("sheet"),
                                    "role": sh.get("role"),
                                    "parse_status": sh.get("parse_status")})
        merged_from.append({
            "document_id": doc_id,
            "file_name": doc.get("file_name"),
            "category": doc.get("category"),
            "sha256": doc.get("sha256"),
            "parse_version": (record_by_id[doc_id] or {}).get("parse_version"),
            "dataset_types": cls["dataset_types"],
        })
        if doc.get("parsed_text"):
            parsed_texts.append({"document_id": doc_id, "file_name": doc.get("file_name"),
                                 "parsed_text": doc.get("parsed_text")})
            if doc.get("category") == "financial_statements":
                fs_texts.append({"document_id": doc_id, "file_name": doc.get("file_name"),
                                 "text": doc.get("parsed_text")})

    if not tb_rows and not gl_rows and not parsed_texts:
        # A snapshot with no parsed datasets and no evidence text would render
        # empty and dead-end the Mode B workflow — refuse it with the fix
        # spelled out (the UI shows this message under the assemble button).
        raise ValueError("None of the selected documents contain parsed data yet. "
                         "Upload a trial balance or general ledger as CSV/XLSX — or install "
                         "the server parsers (pdfplumber / python-docx / pytesseract), "
                         "re-parse the documents, then assemble the snapshot.")

    tb_agg = _aggregate_tb(tb_rows)
    # FIX 2026-12-23 (engagement 23): with the assemble date left empty and no
    # engagement fiscal_year_end, period_end was stored NULL and the DB column
    # default made it TODAY — the run narrative, BU period_label and
    # period-sensitive checks then read the wrong date. Infer from the data:
    # the latest journal date (the GL export runs to period end), else the
    # latest year in the documents' period labels (→ 31 December).
    if not period_end:
        # run #37 follow-up: the GL's last posting date is NOT the period end
        # (an export through 23 December on a 31-December year end shifted the
        # reporting date). Prefer an explicit date in the documents' period
        # labels / file names ('31Dec2026', '31 Dec 26', '2026-12-31'), then
        # the latest journal date, then the latest period-label year.
        explicit = _explicit_period_dates(included_docs)
        if explicit:
            period_end = max(explicit)
        else:
            jdates = [str(j.get("date") or "") for j in _normalise_external_journals(gl_rows)]
            jdates = [d for d in jdates if d[:4].isdigit() and len(d) >= 10]
            if jdates:
                period_end = max(jdates)[:10]
            else:
                years = [int(y) for y in _PERIOD_YEAR_RE.findall(
                    " ".join(str((d or {}).get("period_label") or "") for d in included_docs))]
                if years:
                    period_end = f"{max(years)}-12-31"
    recon = reconcile_external_documents(tb_agg, merged_from, gl_rows, fs_texts)
    if recon_warnings:
        recon["warnings"] = recon_warnings  # duplicate / period findings (review §5)
    dataset = {
        "mode": "external",
        "target_company_id": None,
        "period_end": str(period_end or ""),
        "trial_balance": tb_agg,
        "journals": _normalise_external_journals(gl_rows),
        "documents": merged_from,
        "evidence": evidence,  # per-document provenance records (review §5)
        "reconciliation": recon,
        "non_financial_indicators": extract_non_financial_signals(parsed_texts),
    }
    if draft_statements:
        dataset["draft_statements"] = draft_statements
    if workbook_sheets:
        dataset["workbook_sheets"] = workbook_sheets
    if schedules:
        dataset["schedules"] = schedules
    # client-supplied statement-group metadata drives classification when the
    # workbook TB provides it (engine classify_account applies manual first)
    manual = _workbook_manual_classifications(tb_rows)
    if manual:
        dataset["manual_mappings"] = manual
    if draft_statements or workbook_sheets:
        dataset["record_counts_workbook"] = {
            "draft_statements": len(draft_statements),
            "workbook_sheets": len(workbook_sheets)}
    import hashlib as _hashlib
    import json as _json
    content_hash = _hashlib.sha256(
        _json.dumps({"tb": tb_agg, "docs": merged_from}, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()

    fields = {
        "snapshot_no": ai_data.next_snapshot_no(firm_company_id, engagement["id"], cur=cur),
        "mode": "external",
        "period_end": period_end,
        "status": "ready",
        "record_counts": {"trial_balance_accounts": len(tb_agg),
                          "journals": len(dataset["journals"]),
                          "documents": len(merged_from),
                          "draft_statements": len(draft_statements),
                          "documents_included": sum(1 for r in evidence
                                                    if r.get("included_in_snapshot")),
                          "documents_excluded": sum(1 for r in evidence
                                                    if not r.get("included_in_snapshot")
                                                    or r.get("tb_dataset_excluded"))},
        "content_hash": content_hash,
        "source_meta": {"documents": merged_from},
        "data_json": dataset,
        "notes": notes or None,
        "target_company_id": None,
    }
    new_id = ai_data.create_snapshot(firm_company_id, engagement["id"], fields, actor, cur=cur)
    return ai_data.get_snapshot(firm_company_id, new_id, cur=cur) or {"id": new_id, **fields}


def _workbook_manual_classifications(tb_rows: list[dict]) -> dict:
    """Workbook TBs that carry Type / Statement-group metadata are classified
    from that client-supplied structure (auditor-trusted) instead of name
    guessing — a construction TB's 'Direct materials' or 'Equipment hire income'
    defeat keyword rules but carry an explicit statement group.

    Returns {account_code: {"classification": cls, "source": ...}} for the
    engine's manual_mappings (classify_account applies manual first)."""
    manual: dict = {}
    for r in tb_rows or []:
        code = str(r.get("account_code") or "").strip()
        if not code:
            continue
        typ = str(r.get("type") or "").lower()
        grp = str(r.get("statement_group") or r.get("group") or "").lower()
        name = str(r.get("account_name") or "").lower()
        cls = None
        if "revenue" in grp or typ == "income":
            cls = "revenue"
        elif "cost of sales" in grp:
            cls = "cogs"
        elif "finance cost" in grp:
            cls = "finance_cost"
        elif "taxation" in grp and "payable" not in name:
            cls = "tax"
        elif "operating expenses" in grp or "overhead" in grp:
            cls = ("depreciation" if ("depreciation" in name or "amortisation" in name
                                      or "amortization" in name) else "opex")
        elif "equity" in grp or typ == "equity":
            cls = "equity"
        elif "non-current liabilities" in grp:
            cls = "loans"
        elif "current liabilities" in grp:
            cls = ("loans" if ("overdraft" in name or "lease liabilit" in name
                               or "loan" in name or "borrowing" in name) else "payables")
        elif "non-current assets" in grp:
            cls = ("accum_depreciation" if "accumulated" in name or "amortised" in name
                   else "fixed_assets")
        elif "current assets" in grp:
            if "allowance" in name or "provision for" in name:
                cls = "receivables" if ("receivable" in name or "credit loss" in name) \
                    else None
            elif "cash" in name or "bank" in name:
                cls = "cash"
            elif "receivable" in name or "contract asset" in name or "unbilled" in name:
                cls = "receivables"
            elif "inventory" in name or "wip" in name or "work in progress" in name:
                cls = "inventory"
        if cls:
            manual[code] = {"classification": cls,
                            "source": "workbook_statement_group"}
    return manual


def _aggregate_tb(tb_rows: list[dict]) -> list[dict]:
    agg: dict[str, dict] = {}
    for r in tb_rows:
        code = str(r.get("account_code") or r.get("account") or "").strip()
        if not code:
            continue
        slot = agg.setdefault(code, {
            "account_code": code,
            "account_name": r.get("account_name") or r.get("account") or code,
            "debit": 0.0, "credit": 0.0, "balance": 0.0,
        })
        d = float(r.get("debit") or 0.0)
        c = float(r.get("credit") or 0.0)
        if d == 0 and c == 0 and r.get("balance") is not None:
            # signed workbook TB rows ('FY2025 debit/(credit)') carry only the
            # balance: debits positive, credits negative — derive the columns
            b = float(r.get("balance") or 0.0)
            d, c = (b, 0.0) if b >= 0 else (0.0, -b)
        slot["debit"] += d
        slot["credit"] += c
        slot["balance"] += float(r.get("balance") if r.get("balance") is not None else (d - c))
        # FIX 2026-12-23 (comparative tests skipped, engagement 23 run #36):
        # the year-aware TB parser (parse_trial_balance_sheet) stores each
        # account's prior-year signed balance under row["prior_balances"]
        # ('FY2026 | FY2025' style sheets) — but the aggregation dropped it, so
        # the snapshot carried FY2025 figures nobody could read and every
        # prior-period test skipped with "No prior-period data available".
        # Aggregate the prior columns per year alongside the current balances;
        # run_service._load_dataset_for_snapshot turns them into
        # prior_trial_balances (see schedule_datasets.prior_trial_balances_...).
        prior = slot.setdefault("prior_balances", {})
        for pk, pv in (r.get("prior_balances") or {}).items():
            if isinstance(pv, (int, float)):
                prior[str(pk)] = round(prior.get(str(pk), 0.0) + float(pv), 2)
        for rk, rv in r.items():  # legacy singular keys ('prior_balance_2025')
            m = re.fullmatch(r"prior_balance_(\d{4})", str(rk))
            if m and isinstance(rv, (int, float)):
                prior[m.group(1)] = round(prior.get(m.group(1), 0.0) + float(rv), 2)
    for slot in agg.values():
        for k in ("debit", "credit", "balance"):
            slot[k] = round(slot[k], 2)
        if not slot.get("prior_balances"):
            slot.pop("prior_balances", None)  # only accounts WITH a prior column keep the key
    return sorted(agg.values(), key=lambda r: r["account_code"])


def _normalise_external_journals(gl_rows: list[dict]) -> list[dict]:
    """Normalise uploaded GL data into journal structures the engine understands.

    FIX 2026-12-23 (engagement 23 run #33 — findings-vs-data mismatch): two
    input shapes arrive here and only one was handled:
      * ALREADY-PARSED journal dicts (parse_workbook_v2 →
        parse_general_ledger_table): {"id","date","ref","description",
        "lines":[{account_code, debit, credit, …}]} — pass through with
        per-line normalisation. The old code read account_code/debit/credit
        from the TOP level (absent on journal dicts), so every snapshot
        journal became a single-line husk with an empty account code and
        0.0/0.0 amounts — all 725 of them — and every ledger test skipped
        while the GL-balance reconciliation passed vacuously (0 == 0).
      * flat GL rows (CSV / legacy path): one dict per line with the fields
        at the top level — grouped into journals by journal ref, as before.
    """
    by_ref: dict = {}
    for r in gl_rows or []:
        r = r or {}
        ref = str(r.get("journal_ref") or r.get("ref") or r.get("id") or len(by_ref) + 1)
        lines_in = r.get("lines")
        if lines_in:
            # already-parsed journal — keep its lines, never flatten it
            slot = by_ref.setdefault(ref, {
                "id": r.get("journal_id") or r.get("id") or ref,
                "date": str(r.get("date") or r.get("transaction_date") or ""),
                "ref": ref,
                "description": r.get("description") or r.get("memo") or "",
                "source": r.get("source") or "external_upload",
                "is_reversal": bool(r.get("is_reversal")),
                "lines": [],
            })
            if not slot["date"] and r.get("date"):
                slot["date"] = str(r.get("date"))
            for l in (lines_in or []):
                l = l or {}
                slot["lines"].append({
                    "account_code": str(l.get("account_code") or l.get("account") or "").strip(),
                    "description": l.get("description") or l.get("line_description") or "",
                    "debit": float(l.get("debit") or 0.0),
                    "credit": float(l.get("credit") or 0.0),
                    "source": l.get("source") or "external_upload",
                    "source_id": l.get("source_id"),
                })
            continue
        slot = by_ref.setdefault(ref, {
            "id": r.get("journal_id") or ref,
            "date": str(r.get("date") or r.get("transaction_date") or ""),
            "ref": ref,
            "description": r.get("description") or r.get("memo") or "",
            "source": r.get("source") or "external_upload",
            "is_reversal": bool(r.get("is_reversal")),
            "lines": [],
        })
        slot["lines"].append({
            "account_code": str(r.get("account_code") or r.get("account") or "").strip(),
            "description": r.get("line_description") or "",
            "debit": float(r.get("debit") or 0.0),
            "credit": float(r.get("credit") or 0.0),
            "source": "external_upload",
            "source_id": r.get("id"),
        })
    return list(by_ref.values())


def reconcile_external_documents(tb_rows: list[dict], merged_from: list[dict],
                                 gl_rows: list[dict], fs_texts: Optional[list[dict]] = None
                                 ) -> dict:
    """Document-to-data reconciliation for Mode B (plan §5.4). Differences are
    flagged, never silently accepted.

    Checks:
      * uploaded_tb_debit_credit_equality — the TB must balance
      * uploaded_gl_debit_credit_equality — the GL export must balance
      * uploaded_gl_vs_tb_account_consistency — per-account GL movements vs TB
        balances (a partially-exported ledger legitimately differs; the
        mismatch is reported, not corrected)
      * fs_vs_tb_totals — numeric totals found in extracted financial-statement
        text compared against TB summary totals (consistency signal; text
        extraction is best-effort and never authoritative)
    """
    total_d = round(sum(r["debit"] for r in tb_rows), 2)
    total_c = round(sum(r["credit"] for r in tb_rows), 2)
    checks = [{
        "check": "uploaded_tb_debit_credit_equality",
        "difference": round(total_d - total_c, 2),
        "ok": abs(total_d - total_c) < 0.01,
    }]
    # FIX 2026-12-23 (run #33): gl_rows may be nested journal dicts
    # (parse_general_ledger_table output) whose amounts live in r["lines"] —
    # reading r.get("debit") at the top level always yielded 0.0, so the GL
    # balance check passed vacuously (0 == 0) and per-account movements were
    # all zero. Sum over lines when present, fall back to flat rows.
    def _gl_amounts(rows) -> tuple:
        d = c = 0.0
        for r in rows or []:
            r = r or {}
            if r.get("lines"):
                for l in (r["lines"] or []):
                    l = l or {}
                    d += float(l.get("debit") or 0.0)
                    c += float(l.get("credit") or 0.0)
            else:
                d += float(r.get("debit") or 0.0)
                c += float(r.get("credit") or 0.0)
        return round(d, 2), round(c, 2)

    gl_d, gl_c = _gl_amounts(gl_rows)
    checks.append({
        "check": "uploaded_gl_debit_credit_equality",
        "difference": round(gl_d - gl_c, 2),
        "ok": abs(gl_d - gl_c) < 0.01,
    })
    # a GL export whose rows carry NO amounts must not pass vacuously (0 == 0)
    checks.append({
        "check": "uploaded_gl_amounts_present",
        "difference": round(gl_d + gl_c, 2),
        "ok": (not gl_rows) or bool(gl_d or gl_c),
    })

    # per-account GL movements vs TB balances (cross-document consistency)
    from BackEnd.Services.practitioner.audit_intelligence.ingestion import _text_numbers
    gl_by_account: dict[str, float] = {}
    for r in gl_rows:
        r = r or {}
        if r.get("lines"):
            for l in (r["lines"] or []):
                l = l or {}
                acc = str(l.get("account_code") or l.get("account") or "").strip()
                if not acc:
                    continue
                gl_by_account[acc] = gl_by_account.get(acc, 0.0) + \
                    float(l.get("debit") or 0.0) - float(l.get("credit") or 0.0)
            continue
        acc = str(r.get("account_code") or r.get("account") or "").strip()
        if not acc:
            continue
        gl_by_account[acc] = gl_by_account.get(acc, 0.0) + \
            float(r.get("debit") or 0.0) - float(r.get("credit") or 0.0)
    tb_by_account = {str(r.get("account_code") or "").strip(): float(r.get("balance") or 0.0)
                     for r in tb_rows}
    mismatches = []
    for acc, gl_net in gl_by_account.items():
        if acc in tb_by_account and abs(round(gl_net, 2) - round(tb_by_account[acc], 2)) > 0.01:
            mismatches.append({
                "account": acc,
                "gl_net_movement": round(gl_net, 2),
                "tb_balance": round(tb_by_account[acc], 2),
            })
    mismatches.sort(key=lambda m: -abs(m["gl_net_movement"] - m["tb_balance"]))
    if gl_by_account:
        checks.append({
            "check": "uploaded_gl_vs_tb_account_consistency",
            "detail": f"{len(mismatches)} of {len(gl_by_account)} GL accounts differ from the "
                      "uploaded trial balance (a partial ledger export legitimately "
                      "differs — differences are flagged, never corrected)",
            "mismatches": mismatches[:10],
            "mismatch_count": len(mismatches),
            "ok": len(mismatches) == 0,
        })

    signals: list[dict] = []
    for fs in (fs_texts or []):
        nums = _text_numbers(fs.get("text") or "")
        if not nums:
            signals.append({
                "document_id": fs.get("document_id"),
                "file_name": fs.get("file_name"),
                "status": "no_extractable_text",
            })
            continue
        targets = {"tb_total_debits": total_d, "tb_total_credits": total_c,
                   "tb_net_movement": round(total_d - total_c, 2)}
        matched = {}
        for name, target in targets.items():
            if target and any(abs(n - target) <= max(1.0, 0.005 * abs(target)) for n in nums):
                matched[name] = target
        signals.append({
            "document_id": fs.get("document_id"),
            "file_name": fs.get("file_name"),
            "status": "verified" if matched else "tb_totals_not_found",
            "matched_totals": matched,
            "detail": ("Financial-statement text contains the trial-balance totals — "
                       "consistency signal." if matched else
                       "Trial-balance totals were not found in the extracted financial-"
                       "statement text (presentation differs or extraction partial)."),
        })

    return {"checks": checks, "consistency_signals": signals,
            "all_ok": all(c["ok"] for c in checks),
            "documents": merged_from}


_NON_FINANCIAL_KEYWORDS = [
    ("litigation", "litigation"), ("lawsuit", "litigation"), ("legal claim", "litigation"),
    ("going concern", "going_concern_doubt"), ("going-concern", "going_concern_doubt"),
    ("material uncertainty", "going_concern_doubt"),
    ("covenant breach", "covenant_breach"), ("breach of covenant", "covenant_breach"),
    ("refinanc", "refinancing_risk"), ("loss of a major customer", "customer_loss"),
    ("major customer", "customer_loss"), ("regulatory action", "regulatory"),
]

# Going-concern language comes in two kinds: DOUBT language (ISA 570 signals)
# and the standard POSITIVE assertion every set of financial statements carries
# ("prepared on a going concern basis", "the directors are satisfied that the
# company will realise its assets..."). Only the doubt kind is a signal —
# matching the keyword alone flagged healthy companies whose basis-of-
# preparation note simply asserts continuity.
_GC_DOUBT_CUES = (
    "material uncertainty", "substantial doubt", "significant doubt",
    "going concern doubt", "doubts about", "doubt about",
    "may not be able to continue", "might not be able to continue",
    "not be able to continue", "unable to continue", "inability to continue",
    "question about its ability", "question exists", "question whether",
    "additional financing", "cease trading", "wind up", "wind-down",
    "liquidat", "bankrupt", "insolven", "default on", "event of default",
    "covenant breach", "breach of covenant", "demand repayment",
    "withdrawal of financial support", "not been renewed",
    "termination of support", "seek additional",
)
_GC_POSITIVE_CUES = (
    "going concern basis", "continue as a going concern",
    "continues as a going concern", "continuity of operations",
    "satisfied that", "adequate resources", "adequate facilities",
    "realise its assets and discharge its liabilities",
    "realize its assets and discharge its liabilities",
    "normal course of business", "at least twelve months",
    "twelve months from the reporting date", "no material uncertainty",
    "no going concern", "letter of support", "letter of continued support",
    "order book", "borrowing facilities", "contracted revenue",
)

# negated keyword occurrences ("no litigation", "not lost a major customer",
# "no material uncertainty") are reassurance, not signals
_NEGATION_BEFORE_RE = re.compile(r"\b(?:no|not|without|never|other than|free of)\s+[^.]{0,40}$")


def _first_affirmative_match(text: str, keyword: str) -> Optional[int]:
    """First occurrence of ``keyword`` NOT preceded by negation phrasing;
    None when every occurrence is negated."""
    scan = 0
    while True:
        idx = text.find(keyword, scan)
        if idx < 0:
            return None
        before = text[max(0, idx - 50): idx]
        if not _NEGATION_BEFORE_RE.search(before):
            return idx
        scan = idx + len(keyword)


def _sentence_snippet(text: str, start: int, end: int, limit: int = 240) -> str:
    """The sentence containing [start:end), whitespace-collapsed.

    Sentence boundaries read cleanly in a finding; the previous fixed ±char
    window produced fragments like "...only, consistent with Section 3.14(d)
    of IFRS for SMEs. Going concern: The directors ... continue as a..." that
    start mid-sentence and stop mid-phrase."""
    left = max(text.rfind(".", 0, start), text.rfind("!", 0, start),
               text.rfind("?", 0, start), text.rfind("\n", 0, start))
    ends = [p for p in (text.find(".", end), text.find("!", end),
                        text.find("?", end), text.find("\n", end)) if p != -1]
    right = min(ends) if ends else len(text) - 1
    sent = " ".join(text[left + 1:min(right + 1, len(text))].split())
    if len(sent) > limit:
        sent = sent[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + " ..."
    return f"... {sent}" if left + 1 > 0 else sent


def _cue_is_affirmative(context: str, cue: str) -> bool:
    """True when ``context`` contains ``cue`` WITHOUT a preceding negation
    ("no material uncertainty", "without substantial doubt" are reassurance,
    not signals)."""
    scan = 0
    while True:
        p = context.find(cue, scan)
        if p < 0:
            return False
        before = context[max(0, p - 12): p]
        if not re.search(r"\b(?:no|not|without|never|other than)\s*$", before):
            return True
        scan = p + len(cue)


def _gc_match_is_doubt(text: str, keyword: str) -> Optional[int]:
    """First occurrence of ``keyword`` whose surrounding context carries doubt
    language; None when every occurrence is positive/neutral boilerplate."""
    start = 0
    while True:
        idx = text.find(keyword, start)
        if idx < 0:
            return None
        context = text[max(0, idx - 120): idx + len(keyword) + 160]
        if any(_cue_is_affirmative(context, cue) for cue in _GC_DOUBT_CUES):
            return idx
        start = idx + len(keyword)
    return None


def extract_non_financial_signals(documents: list[dict]) -> list[dict]:
    """Scan extracted document text for going-concern-relevant non-financial
    signals (plan §9.8). Keyword-level SIGNALS only — never conclusions; the
    auditor assesses them under ISA 570.

    Going-concern matches are context-classified: doubt language near the
    keyword yields a signal, the standard positive continuity assertion in a
    basis-of-preparation note does NOT (it appears in every healthy set of
    financial statements and only manufactured noise). Snippets are full
    sentences, not character windows."""
    signals: list[dict] = []
    for doc in documents or []:
        text = str(doc.get("parsed_text") or "").lower()
        if not text:
            continue
        seen: set[str] = set()
        for keyword, sig_type in _NON_FINANCIAL_KEYWORDS:
            if keyword not in text or sig_type in seen:
                continue
            idx: Optional[int] = None
            if sig_type == "going_concern_doubt":
                idx = _gc_match_is_doubt(text, keyword)
                if idx is None:
                    continue     # positive/neutral mention only — not a signal
            elif sig_type == "customer_loss":
                idx = _first_affirmative_match(text, keyword)
                if idx is None:
                    continue
            elif sig_type == "litigation":
                idx = _first_affirmative_match(text, keyword)
                if idx is None:
                    continue
            else:
                idx = text.find(keyword)
            seen.add(sig_type)
            match_end = idx + len(keyword)
            snippet = _sentence_snippet(str(doc.get("parsed_text")), idx, match_end)
            signals.append({
                "type": sig_type,
                "detail": snippet,
                "source_document_id": doc.get("document_id"),
                "source_file": doc.get("file_name"),
            })
    return signals[:20]


# ═════════════════════════════════════════════════════════════════════════════
# Change detection (plan §4.3 / §4.4)
# ═════════════════════════════════════════════════════════════════════════════
def detect_changes(firm_company_id: int, engagement: dict, from_snapshot: Optional[dict],
                   to_snapshot: dict) -> list[dict]:
    """Detect accounting changes between two snapshots.

    For integrated mode the from-bounds come from the last snapshot (or zero) and
    the to-bounds from the new snapshot — journals with id > old max are NEW.
    Returns change-event rows ready for ai_data.create_change_events.
    """
    events: list[dict] = []
    if not to_snapshot:
        return events
    to_meta = to_snapshot.get("source_meta") or {}
    from_meta = (from_snapshot or {}).get("source_meta") or {}
    to_max_j = int(to_meta.get("max_journal_id") or 0)
    from_max_j = int(from_meta.get("max_journal_id") or 0)

    if _resolve_audit_target(engagement) and to_max_j > from_max_j and db_service is not None:
        try:
            access = AccountingDataAccess(firm_company_id, engagement)
            new_journals = access.get_journals(max_id=to_max_j, limit=500)
            new_journals = [j for j in new_journals if int(j["id"]) > from_max_j]
            if new_journals:
                # aggregate into a compact summary event per significant cluster
                total = round(sum(float(j.get("gross_amount") or 0.0) for j in new_journals), 2)
                reversals = [j for j in new_journals if j.get("is_reversal")]
                accounts: set[str] = set()
                grouped = access.get_journal_lines([j["id"] for j in new_journals[:500]])
                for lines in grouped.values():
                    for ln in lines:
                        accounts.add(str(ln.get("account_code") or ""))
                events.append({
                    "from_snapshot_id": (from_snapshot or {}).get("id"),
                    "to_snapshot_id": to_snapshot.get("id"),
                    "change_type": "new_journal",
                    "account_codes": sorted(accounts)[:50],
                    "summary": f"{len(new_journals)} new journal(s) recorded since snapshot "
                               f"{(from_snapshot or {}).get('id') or 'n/a'}; gross {total:,.2f}; "
                               f"{len(reversals)} reversal(s)",
                    "metrics": {"new_journal_count": len(new_journals),
                                "gross_amount": total,
                                "reversal_count": len(reversals),
                                "journal_ids": [j["id"] for j in new_journals[:200]]},
                })
        except Exception:
            pass

    # TB fingerprint change (any mode)
    from_hash = (from_snapshot or {}).get("content_hash")
    to_hash = to_snapshot.get("content_hash")
    from_no = (from_snapshot or {}).get("snapshot_no")
    to_no = to_snapshot.get("snapshot_no")
    if from_hash and to_hash and from_hash != to_hash:
        events.append({
            "from_snapshot_id": (from_snapshot or {}).get("id"),
            "to_snapshot_id": to_snapshot.get("id"),
            "change_type": "balance_change",
            "account_codes": [],
            "summary": f"Accounting population changed between snapshot #{from_no or '?'} "
                       f"and snapshot #{to_no or '?'} (content hash differs).",
            "metrics": {"from_hash": from_hash, "to_hash": to_hash},
        })

    if not events:
        if from_snapshot:
            events.append({
                "from_snapshot_id": from_snapshot.get("id"),
                "to_snapshot_id": to_snapshot.get("id"),
                "change_type": "balance_change",
                "account_codes": [],
                "summary": f"No accounting changes detected since snapshot #{from_no or '?'} "
                           "(content hash unchanged).",
                "metrics": {"no_change": True},
            })
        else:
            # First version of this population — there IS no previous snapshot,
            # so a "no changes since the previous snapshot" message would be
            # misleading; record the baseline explicitly.
            events.append({
                "from_snapshot_id": None,
                "to_snapshot_id": to_snapshot.get("id"),
                "change_type": "baseline",
                "account_codes": [],
                "summary": f"Initial snapshot #{to_no or '?'} — accounting baseline "
                           "established; no prior version exists to compare against.",
                "metrics": {"baseline": True, "no_change": True},
            })
    return events


def _engagement_team_user_ids(firm_company_id: int, engagement_id: int) -> list[int]:
    """Audit-team audience for change notifications (existing engagement_team bridge)."""
    if db_service is None:
        return []
    try:
        sch = db_service.company_schema(firm_company_id)
        rows = db_service.fetch_all(
            f"SELECT DISTINCT user_id FROM {sch}.engagement_team "
            f"WHERE engagement_id=%s AND company_id=%s",
            (engagement_id, firm_company_id),
        ) or []
        return sorted({int(r["user_id"]) for r in rows if r.get("user_id") is not None})
    except Exception:
        return []


def assess_change_impact(firm_company_id: int, engagement_id: int, event: dict) -> dict:
    """Impact assessment (plan §4.4): affected accounts -> findings -> procedures,
    workpapers and formal risks, plus the notification step for the audit team.

    Returns {affected_findings, affected_procedure_ids, workpaper_ids,
    audit_risk_ids, notification, needs_reassessment, notes}.
    """
    accounts = set(event.get("account_codes") or [])
    affected: list[dict] = []
    procedure_ids: list[int] = []
    workpaper_ids: list[int] = []
    risk_ids: list[int] = []
    findings = ai_data.list_findings(firm_company_id, engagement_id, limit=500) or []
    for f in findings:
        f_accounts = set(f.get("accounts_affected") or [])
        if accounts & f_accounts:
            affected.append({
                "finding_id": f.get("id"),
                "title": f.get("title"),
                "risk_rating": f.get("risk_rating"),
                "review_status": f.get("review_status"),
            })
            for pid in (f.get("procedure_ids") or []):
                if pid and pid not in procedure_ids:
                    procedure_ids.append(pid)
            if f.get("workpaper_id") and f["workpaper_id"] not in workpaper_ids:
                workpaper_ids.append(f["workpaper_id"])
            if f.get("audit_risk_id") and f["audit_risk_id"] not in risk_ids:
                risk_ids.append(f["audit_risk_id"])
    needs = bool(affected)
    to_no = (event or {}).get("to_snapshot_id")
    from_no = (event or {}).get("from_snapshot_id")
    notification = {
        "audience": "audit_team",
        "recipients": _engagement_team_user_ids(firm_company_id, engagement_id),
        "message": (f"Accounting records changed after snapshot {from_no or 'n/a'} "
                    f"(snapshot {to_no or 'n/a'}): {len(affected)} existing AI finding(s) "
                    f"cover the changed accounts and {len(procedure_ids)} procedure(s) "
                    "may need re-performance.") if affected
        else "Accounting records changed; no existing AI findings cover the changed accounts.",
        "requires_reassessment": needs,
        "email_dispatch": os.getenv("FINSGAGE_AUDIT_AI_NOTIFY_EMAIL", "0") == "1",
    }
    notes = ("Findings covering the changed accounts may require reassessment and repeat "
             "procedures; the affected procedures, workpapers and risk-register entries "
             "are listed for the audit team (plan §4.4)." if affected
             else "No existing AI findings cover the changed accounts.")
    return {
        "affected_findings": affected,
        "affected_procedure_ids": procedure_ids,
        "workpaper_ids": workpaper_ids,
        "audit_risk_ids": risk_ids,
        "notification": notification,
        "needs_reassessment": needs,
        "notes": notes,
    }
