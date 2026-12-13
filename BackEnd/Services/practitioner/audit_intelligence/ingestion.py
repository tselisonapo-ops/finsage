"""FinSage AI Audit Intelligence — external document ingestion (Phase 5, Mode B).

Engagement-level document centre for clients whose accounting records are not
maintained in FinSage. Uploaded documents are UNTRUSTED DATA: they are parsed
into neutral tabular structures and never interpreted as instructions.

Supported formats: CSV, XLSX (openpyxl), and generic binary documents (PDF/DOCX/
images) which are stored + hashed for evidence but only text/table parsed when a
parser is available. Parsing validates file type and size, extracts tables,
identifies trial balance / general ledger layouts, maps accounts and validates
extracted totals — differences are flagged, never silently corrected (§5.4).

Pure parsing functions live here WITHOUT database imports so they are unit
testable; the storage orchestration uses the ai_data service.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data

ALLOWED_EXTENSIONS = {
    ".csv": "text/csv", ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel", ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB

DOCUMENT_CATEGORIES = [
    "financial_statements", "trial_balances", "general_ledgers",
    "accounts_receivable_schedules", "accounts_payable_schedules",
    "inventory_listings", "fixed_asset_registers", "depreciation_schedules",
    "payroll_reports", "bank_statements", "loan_agreements", "lease_agreements",
    "accounting_policies", "prior_audit_reports", "management_letters",
    "supporting_invoices_contracts", "other_relevant_documents",
]

UPLOAD_DIR_ENV = "FINSGAGE_AUDIT_AI_UPLOAD_DIR"
DEFAULT_UPLOAD_DIR = os.path.join("BackEnd", "uploads", "audit_ai")

_AMBIGUOUS_HEADERS = {"account", "acc", "code", "account code", "acct", "gl account"}
_DEBIT_HEADERS = {"debit", "debits", "dr", "debit amount"}
_CREDIT_HEADERS = {"credit", "credits", "cr", "credit amount"}
_BALANCE_HEADERS = {"balance", "closing balance", "closing", "net balance", "amount"}
_NAME_HEADERS = {"account name", "name", "description", "account description", "details"}


def _norm_header(h) -> str:
    return re.sub(r"\s+", " ", str(h or "").strip().lower())


def _to_float(value) -> Optional[float]:
    if value is None or value == "":
        return None
    s = str(value).replace(",", "").replace(" ", "").replace("(", "-").replace(")", "")
    if s.endswith("-"):
        s = "-" + s[:-1]
    try:
        return float(s)
    except ValueError:
        return None


def _read_csv(file_bytes: bytes) -> list[list[str]]:
    text = file_bytes.decode("utf-8-sig", errors="replace")
    return [row for row in csv.reader(io.StringIO(text)) if any(c.strip() for c in row)]


def _read_xlsx(file_bytes: bytes) -> list[list[str]]:
    openpyxl = _import_openpyxl()
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
    ws = wb.active
    rows: list[list[str]] = []
    for row in ws.iter_rows(values_only=True):
        if any(c is not None and str(c).strip() for c in row):
            rows.append(["" if c is None else str(c) for c in row])
    return rows


def _import_openpyxl():
    try:
        import openpyxl  # noqa
        return openpyxl
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("XLSX parsing requires the openpyxl package") from exc


def detect_layout(rows: list[list[str]]) -> str:
    """Classify a tabular document: trial_balance | general_ledger | unknown."""
    if not rows:
        return "unknown"
    header = [_norm_header(h) for h in rows[0]]
    has_debit = any(h in _DEBIT_HEADERS for h in header)
    has_credit = any(h in _CREDIT_HEADERS for h in header)
    has_account = any(h in _AMBIGUOUS_HEADERS for h in header)
    has_date = any(h in {"date", "tx date", "transaction date", "posting date"} for h in header)
    has_balance = any(h in _BALANCE_HEADERS for h in header)
    if has_account and has_debit and has_credit and not has_date:
        return "trial_balance"
    if has_account and has_date and (has_debit or has_credit):
        return "general_ledger"
    if has_account and has_balance and not has_date:
        return "trial_balance"
    return "unknown"


def parse_trial_balance_table(rows: list[list[str]]) -> dict:
    """Parse a trial balance table into the unified tb structure.

    Returns {trial_balance: [...], warnings: [...], totals: {...}}.
    Uncertain rows (missing amounts, unparseable numbers) are flagged for human
    review instead of dropped silently (§5.3 step 12).
    """
    if not rows:
        return {"trial_balance": [], "warnings": ["Empty document"], "totals": {}}
    header = [_norm_header(h) for h in rows[0]]
    idx = {}
    for i, h in enumerate(header):
        if h in _AMBIGUOUS_HEADERS and "account_code" not in idx:
            idx["account_code"] = i
        elif h in _NAME_HEADERS and "account_name" not in idx:
            idx["account_name"] = i
        elif h in _DEBIT_HEADERS and "debit" not in idx:
            idx["debit"] = i
        elif h in _CREDIT_HEADERS and "credit" not in idx:
            idx["credit"] = i
        elif h in _BALANCE_HEADERS and "balance" not in idx:
            idx["balance"] = i
    if "account_code" not in idx:
        # first non-empty column is assumed to be the account code
        idx["account_code"] = next((i for i, h in enumerate(header) if h), 0)
    warnings: list[str] = []
    tb_rows: list[dict] = []
    skipped = 0
    for r in rows[1:]:
        code = str(r[idx["account_code"]] or "").strip() if idx["account_code"] < len(r) else ""
        if not code or not re.search(r"[A-Za-z0-9]", code):
            skipped += 1
            continue
        debit = _to_float(r[idx["debit"]]) if "debit" in idx and idx["debit"] < len(r) else None
        credit = _to_float(r[idx["credit"]]) if "credit" in idx and idx["credit"] < len(r) else None
        balance = _to_float(r[idx["balance"]]) if "balance" in idx and idx["balance"] < len(r) else None
        if debit is None and credit is None and balance is None:
            warnings.append(f"Row '{code}' has no parseable amounts — flagged for review")
            continue
        name = str(r[idx["account_name"]]) if "account_name" in idx and idx["account_name"] < len(r) else code
        tb_rows.append({
            "account_code": code,
            "account_name": name.strip(),
            "debit": round(debit or 0.0, 2),
            "credit": round(credit or 0.0, 2),
            "balance": round(balance if balance is not None else (debit or 0.0) - (credit or 0.0), 2),
        })
    if skipped:
        warnings.append(f"{skipped} non-account rows (headers/blank/total lines) skipped")
    total_d = round(sum(r["debit"] for r in tb_rows), 2)
    total_c = round(sum(r["credit"] for r in tb_rows), 2)
    if abs(total_d - total_c) > 0.01:
        warnings.append(f"Trial balance does not balance: debits {total_d:,.2f} vs credits {total_c:,.2f}")
    return {
        "trial_balance": tb_rows,
        "warnings": warnings,
        "totals": {"debit": total_d, "credit": total_c, "rows": len(tb_rows)},
    }


def parse_general_ledger_table(rows: list[list[str]]) -> dict:
    """Parse a general ledger / journal export into unified journal structures."""
    if not rows:
        return {"journals": [], "warnings": ["Empty document"], "totals": {}}
    header = [_norm_header(h) for h in rows[0]]
    def col(candidates, default=None):
        for i, h in enumerate(header):
            if h in candidates:
                return i
        return default
    i_code = col(_AMBIGUOUS_HEADERS, 0)
    i_date = col({"date", "tx date", "transaction date", "posting date"})
    i_ref = col({"ref", "reference", "journal ref", "journal id", "document", "voucher", "doc no"})
    i_desc = col(_NAME_HEADERS)
    i_debit = col(_DEBIT_HEADERS)
    i_credit = col(_CREDIT_HEADERS)
    warnings: list[str] = []
    journals: dict[str, dict] = {}
    for n, r in enumerate(rows[1:], start=2):
        code = str(r[i_code] or "").strip() if i_code is not None and i_code < len(r) else ""
        if not code or not re.search(r"[A-Za-z0-9]", code):
            continue
        date_v = str(r[i_date]).strip()[:10] if i_date is not None and i_date < len(r) else ""
        ref = str(r[i_ref]).strip() if i_ref is not None and i_ref < len(r) else f"ROW-{n}"
        if not ref:
            ref = f"ROW-{n}"
        slot = journals.setdefault(ref, {
            "id": ref, "date": date_v, "ref": ref,
            "description": str(r[i_desc]).strip() if i_desc is not None and i_desc < len(r) else "",
            "source": "external_upload", "is_reversal": False, "lines": [],
        })
        if date_v and not slot["date"]:
            slot["date"] = date_v
        debit = _to_float(r[i_debit]) if i_debit is not None and i_debit < len(r) else 0.0
        credit = _to_float(r[i_credit]) if i_credit is not None and i_credit < len(r) else 0.0
        slot["lines"].append({
            "account_code": code,
            "description": str(r[i_desc]).strip() if i_desc is not None and i_desc < len(r) else "",
            "debit": round(debit or 0.0, 2),
            "credit": round(credit or 0.0, 2),
            "source": "external_upload", "source_id": n,
        })
    total_d = round(sum(l["debit"] for j in journals.values() for l in j["lines"]), 2)
    total_c = round(sum(l["credit"] for j in journals.values() for l in j["lines"]), 2)
    if abs(total_d - total_c) > 0.01:
        warnings.append(f"General ledger does not balance: debits {total_d:,.2f} vs credits {total_c:,.2f}")
    return {"journals": list(journals.values()), "warnings": warnings,
            "totals": {"debit": total_d, "credit": total_c, "journals": len(journals)}}


def parse_tabular_document(file_name: str, file_bytes: bytes) -> dict:
    """Entry point: parse an uploaded CSV/XLSX into unified structures."""
    ext = os.path.splitext(file_name or "")[1].lower()
    if ext == ".csv":
        rows = _read_csv(file_bytes)
    elif ext in (".xlsx", ".xls"):
        rows = _read_xlsx(file_bytes)
    else:
        return {"parse_status": "skipped",
                "parsed_summary": {"reason": f"{ext} documents are handled by parse_document(); "
                                             "tabular parsing supports CSV/XLSX"},
                "data_json": None}
    layout = detect_layout(rows)
    if layout == "trial_balance":
        parsed = parse_trial_balance_table(rows)
        parsed["layout"] = layout
        return {"parse_status": "parsed" if parsed["totals"].get("rows") else "needs_review",
                "parsed_summary": {"layout": layout, "warnings": parsed["warnings"],
                                   "totals": parsed["totals"]},
                "data_json": {"trial_balance": parsed["trial_balance"]}}
    if layout == "general_ledger":
        parsed = parse_general_ledger_table(rows)
        parsed["layout"] = layout
        return {"parse_status": "parsed" if parsed["totals"].get("journals") else "needs_review",
                "parsed_summary": {"layout": layout, "warnings": parsed["warnings"],
                                   "totals": parsed["totals"]},
                "data_json": {"journals": parsed["journals"]}}
    return {"parse_status": "needs_review",
            "parsed_summary": {"layout": "unknown",
                               "warnings": ["Document layout not recognised as a trial "
                                            "balance or general ledger — manual review required"]},
            "data_json": None}


# ═════════════════════════════════════════════════════════════════════════════
# Unstructured document parsing (plan §5.2): PDF text/tables, DOCX, image OCR.
# Every dependency is OPTIONAL — a missing library degrades to a clear warning,
# never a hard failure (uploaded files are always stored + hashed as evidence).
# ═════════════════════════════════════════════════════════════════════════════
MAX_PARSED_TEXT_CHARS = 200_000

_NUM_COL_SPLIT = re.compile(r"\s{2,}")          # pdf text → candidate table columns
_NUM_TOKEN = re.compile(r"^\(?-?[\d.,]+\)?-?$")  # amounts incl. 1,234.56 / (500.00)-


def _clip_text(text: str) -> str:
    text = (text or "").strip()
    if len(text) > MAX_PARSED_TEXT_CHARS:
        return text[:MAX_PARSED_TEXT_CHARS]
    return text


def _rows_from_lines(lines: list[str], min_cols: int = 2) -> list[list[str]]:
    """Whitespace-column heuristic for text-layer PDFs: a line with >= min_cols
    visual columns becomes a candidate table row."""
    rows = []
    for line in lines:
        cells = [c.strip() for c in _NUM_COL_SPLIT.split(line) if c.strip()]
        if len(cells) >= min_cols:
            rows.append(cells)
    return rows


def _read_pdf(file_bytes: bytes) -> tuple[str, list[list[str]], list[str]]:
    """Extract text + candidate table rows from a PDF.

    Preference: pdfplumber (text + real table extraction) -> pdfminer.six
    (text layer only, pure Python). Returns (text, rows, warnings).
    """
    warnings: list[str] = []
    try:
        import pdfplumber  # type: ignore
        text_parts: list[str] = []
        rows: list[list[str]] = []
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                text_parts.append(page.extract_text() or "")
                for tbl in (page.extract_tables() or []):
                    for raw in tbl:
                        cells = [("" if c is None else str(c)).strip() for c in (raw or [])]
                        if any(cells):
                            rows.append(cells)
        text = _clip_text("\n".join(text_parts))
        if not rows and text:
            rows = _rows_from_lines(text.splitlines())
        return text, rows, warnings
    except Exception:
        pass
    try:
        from pdfminer.high_level import extract_text  # type: ignore
        text = _clip_text(extract_text(io.BytesIO(file_bytes)) or "")
        return text, (_rows_from_lines(text.splitlines()) if text else []), warnings
    except Exception as exc:
        return "", [], [f"PDF text extraction unavailable: {exc}"]


def _read_docx(file_bytes: bytes) -> tuple[str, list[list[str]], list[str]]:
    """Extract paragraphs + tables from a DOCX via python-docx."""
    warnings: list[str] = []
    try:
        import docx as docx_mod  # type: ignore
        document = docx_mod.Document(io.BytesIO(file_bytes))
        parts = [p.text for p in document.paragraphs if p.text and p.text.strip()]
        rows: list[list[str]] = []
        for tbl in document.tables:
            for row in tbl.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    rows.append(cells)
        return _clip_text("\n".join(parts)), rows, warnings
    except Exception as exc:
        return "", [], [f"DOCX extraction unavailable: {exc}"]


def _read_image_text(file_bytes: bytes) -> tuple[str, list[str]]:
    """OCR for scanned images via tesseract (optional dependency)."""
    warnings: list[str] = []
    try:
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore
        image = Image.open(io.BytesIO(file_bytes))
        text = pytesseract.image_to_string(image) or ""
        return _clip_text(text), warnings
    except Exception as exc:
        return "", [f"OCR unavailable (install tesseract + pytesseract to enable): {exc}"]


def _text_numbers(text: str) -> list[float]:
    """Numeric tokens from extracted text (used by FS-vs-TB consistency checks)."""
    out = []
    for tok in re.findall(r"\(?-?[\d][\d.,]*\)?", text or ""):
        val = _to_float(tok)
        if val is not None and abs(val) > 0.009:
            out.append(round(val, 2))
    return out


def parse_document(file_name: str, file_bytes: bytes) -> dict:
    """Full-format entry point (plan §5.2): CSV/XLSX tabular parsing, PDF/DOCX
    text + table extraction with layout detection, image OCR. Returns the
    parse envelope {parse_status, parsed_summary, data_json, parsed_text,
    parsed_format} used by ingest_document and the re-parse endpoint."""
    ext = os.path.splitext(file_name or "")[1].lower()
    fmt = ext.lstrip(".") or None
    if ext in (".csv", ".xlsx", ".xls"):
        base = parse_tabular_document(file_name, file_bytes)
        base.setdefault("parsed_text", None)
        base.setdefault("parsed_format", fmt)
        return base

    warnings: list[str] = []
    if ext == ".pdf":
        text, rows, warns = _read_pdf(file_bytes)
        warnings.extend(warns)
    elif ext == ".docx":
        text, rows, warns = _read_docx(file_bytes)
        warnings.extend(warns)
    elif ext in (".png", ".jpg", ".jpeg"):
        text, warns = _read_image_text(file_bytes)
        rows, warnings = [], warnings + warns
        fmt = fmt + "_ocr" if text else fmt
    else:
        return {"parse_status": "skipped",
                "parsed_summary": {"reason": f"{ext} documents are stored as evidence only"},
                "data_json": None, "parsed_text": None, "parsed_format": fmt}

    # Tabular-layout detection on extracted rows (plan §5.3): if a parsed PDF/DOCX
    # turns out to be a trial balance or ledger export, analyse it like any upload.
    if rows:
        layout = detect_layout(rows)
        if layout == "trial_balance":
            parsed = parse_trial_balance_table(rows)
            if parsed["totals"].get("rows"):
                return {"parse_status": "parsed", "parsed_text": text or None,
                        "parsed_format": fmt,
                        "parsed_summary": {"layout": layout, "format": fmt,
                                           "text_chars": len(text or ""),
                                           "warnings": parsed["warnings"],
                                           "totals": parsed["totals"]},
                        "data_json": {"trial_balance": parsed["trial_balance"]}}
        if layout == "general_ledger":
            parsed = parse_general_ledger_table(rows)
            if parsed["totals"].get("journals"):
                return {"parse_status": "parsed", "parsed_text": text or None,
                        "parsed_format": fmt,
                        "parsed_summary": {"layout": layout, "format": fmt,
                                           "text_chars": len(text or ""),
                                           "warnings": parsed["warnings"],
                                           "totals": parsed["totals"]},
                        "data_json": {"journals": parsed["journals"]}}

    if text:
        return {"parse_status": "text_parsed", "parsed_text": text, "parsed_format": fmt,
                "parsed_summary": {"format": fmt, "text_chars": len(text),
                                   "layout": "unknown",
                                   "warnings": warnings + [
                                       "No trial-balance or general-ledger layout detected — "
                                       "text extracted for evidence and consistency checks only"]},
                "data_json": None}
    return {"parse_status": "needs_review", "parsed_text": None, "parsed_format": fmt,
            "parsed_summary": {"format": fmt, "layout": "unknown",
                               "warnings": warnings + [
                                   "No extractable text — the document is stored and hashed; "
                                   "manual review required"]},
            "data_json": None}


# ═════════════════════════════════════════════════════════════════════════════
# Storage orchestration (engagement-scoped, hashed, traceable)
# ═════════════════════════════════════════════════════════════════════════════
def validate_upload(file_name: str, file_bytes: bytes) -> Optional[str]:
    """Return an error string when the upload must be refused, else None."""
    ext = os.path.splitext(file_name or "")[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return f"File type {ext or '(none)'} is not supported. Allowed: " \
               + ", ".join(sorted(ALLOWED_EXTENSIONS))
    if len(file_bytes) == 0:
        return "Empty file."
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        return "File exceeds the 25 MB upload limit."
    # basic content sniffing: never execute, only store
    if file_bytes[:2] in (b"MZ", b"#!"):
        return "Executable content refused."
    return None


def storage_root() -> str:
    root = os.getenv(UPLOAD_DIR_ENV) or DEFAULT_UPLOAD_DIR
    os.makedirs(root, exist_ok=True)
    return root


def store_document(firm_company_id: int, engagement_id: int, doc_id: int,
                   file_name: str, file_bytes: bytes) -> str:
    """Engagement-scoped storage path: <root>/<firm>/<engagement>/<doc_id>_<name>."""
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", file_name or "document")
    folder = os.path.join(storage_root(), str(firm_company_id), str(engagement_id))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{doc_id}_{safe_name}")
    with open(path, "wb") as fh:
        fh.write(file_bytes)
    return path


def ingest_document(firm_company_id: int, engagement_id: int, actor: int, *,
                    category: str, file_name: str, file_bytes: bytes,
                    period_label: str = "", notes: str = "", auto_parse: bool = True,
                    cur=None) -> dict:
    """Validate + store + parse an uploaded document (plan §5.3 steps 1-12)."""
    if category not in DOCUMENT_CATEGORIES:
        category = "other_relevant_documents"
    err = validate_upload(file_name, file_bytes)
    if err:
        raise ValueError(err)
    sha = hashlib.sha256(file_bytes).hexdigest()
    mime = ALLOWED_EXTENSIONS[os.path.splitext(file_name or "")[1].lower()]
    doc_id = ai_data.create_document(firm_company_id, engagement_id, {
        "category": category, "file_name": file_name, "mime_type": mime,
        "size_bytes": len(file_bytes), "sha256": sha,
        "period_label": period_label or None, "notes": notes or None,
        "parse_status": "pending",
    }, actor, cur=cur)
    try:
        path = store_document(firm_company_id, engagement_id, doc_id, file_name, file_bytes)
    except Exception as exc:
        path = None
        ai_data.update_document(firm_company_id, doc_id, {
            "parse_status": "failed",
            "parsed_summary": {"error": f"storage failed: {exc}"},
        }, actor, cur=cur)
        raise
    result = {"parse_status": "pending", "parsed_summary": {}}
    if auto_parse:
        try:
            result = parse_document(file_name, file_bytes)
        except Exception as exc:
            result = {"parse_status": "failed",
                      "parsed_summary": {"error": str(exc)}, "data_json": None,
                      "parsed_text": None, "parsed_format": None}
    ai_data.update_document(firm_company_id, doc_id, {
        "file_path": path,
        "parse_status": result.get("parse_status") or "pending",
        "parsed_summary": result.get("parsed_summary") or {},
        "data_json": result.get("data_json"),
        "parsed_text": result.get("parsed_text"),
        "parsed_format": result.get("parsed_format"),
    }, actor, cur=cur)
    return ai_data.get_document(firm_company_id, doc_id, cur=cur) or {"id": doc_id}
