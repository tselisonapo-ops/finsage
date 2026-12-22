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
from datetime import datetime, timezone
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data

PARSER_VERSION = "ingestion_v2.1"  # deterministic parser quality layer (review §6)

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
    """Entry point: parse an uploaded CSV/XLSX into unified structures.

    CSV (and legacy single-table behaviour) keeps the one-layout classification;
    XLSX workbooks are parsed SHEET BY SHEET — an audit test pack with a trial
    balance, ledgers, schedules and draft statements in one file yields all of
    them, not just the active sheet. The result carries the standard quality
    assessment and parse metadata (review §6)."""
    result = _parse_tabular_document_impl(file_name, file_bytes)
    return _with_parse_metadata(result)


def _parse_tabular_document_impl(file_name: str, file_bytes: bytes) -> dict:
    ext = os.path.splitext(file_name or "")[1].lower()
    if ext == ".csv":
        rows = _read_csv(file_bytes)
    elif ext in (".xlsx", ".xls"):
        wb = parse_workbook(file_bytes)
        usable = bool(wb["trial_balance"] or wb["journals"] or wb["draft_statements"])
        # Accurate diagnostics: "No sheets with content detected" used to be the
        # DEFAULT message whenever parsing itself raised no warnings — shown
        # even when sheets WERE read and classified. Report what happened.
        warns = list(wb["warnings"])
        if not wb["sheets"]:
            warns.append("No sheets with content detected")
        elif not usable and not wb["schedules"]:
            warns.append(
                "Sheets were read (" + "; ".join(
                    f"{s.get('sheet')}: {s.get('role')}" for s in wb["sheets"])
                + ") but no trial balance, general ledger or draft-statement "
                  "layout was recognised — see the per-sheet roles")
        summary = {
            "layout": "workbook",
            "sheets": wb["sheets"],
            "warnings": warns,
            "totals": {
                "trial_balance_rows": len(wb["trial_balance"]),
                "journals": len(wb["journals"]),
                "statements_found": sorted(wb["draft_statements"] or {}),
                "schedules_found": sorted(wb["schedules"] or {}),
            },
        }
        return {"parse_status": "parsed" if usable else ("text_parsed" if wb["parsed_text"] else "needs_review"),
                "parsed_summary": summary,
                "data_json": {"trial_balance": wb["trial_balance"],
                              "journals": wb["journals"],
                              "draft_statements": wb["draft_statements"],
                              "sheets": wb["sheets"],
                              "schedules": wb["schedules"]} if (usable or wb["schedules"]) else None,
                "parsed_text": wb["parsed_text"] or None,
                "parsed_format": ext.lstrip(".")}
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
# Multi-sheet workbook parsing. Audit test packs arrive as ONE workbook with a
# sheet per statement/schedule; the previous reader took only the ACTIVE sheet
# and classified the whole document as one layout — a 10-sheet pack parsed to
# needs_review with zero data. Every sheet is now read, classified and parsed
# into the structure it actually is.
# ═════════════════════════════════════════════════════════════════════════════
SHEET_ROLES = ("trial_balance", "general_ledger", "transaction_register",
               "draft_income_statement", "draft_financial_position",
               "draft_cash_flows", "notes", "supporting_schedule",
               "empty", "unknown")

_YEAR_TOKEN_RE = re.compile(r"20\d{2}")
_DATE_HEADERS = {"date", "tx date", "transaction date", "posting date"}
_SCHEDULE_NAME_HINTS = ("ageing", "aged", "ppe", "fixed asset", "wip", "register",
                        "schedule", "listing", "payroll", "inventory list",
                        "loan", "lease", "bank recon")


def _cell_str(v) -> str:
    """Cell value → string; datetimes → ISO date (workbook dates are evidence)."""
    if v is None:
        return ""
    if hasattr(v, "isoformat") and not isinstance(v, str):
        return str(v)[:10]
    return str(v)


def _read_xlsx_sheets(file_bytes: bytes) -> list[dict]:
    """Every non-empty sheet: [{name, rows: [[str, ...], ...]}]."""
    openpyxl = _import_openpyxl()
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
    sheets: list[dict] = []
    try:
        for ws in wb.worksheets:
            rows: list[list[str]] = []
            for row in ws.iter_rows(values_only=True):
                cells = [_cell_str(c) for c in row]
                if any(c.strip() for c in cells):
                    rows.append(cells)
            if rows:
                sheets.append({"name": str(ws.title or ""), "rows": rows})
    finally:
        wb.close()
    return sheets


def _body_labels(rows: list[list[str]]) -> list[str]:
    out = []
    for r in rows[1:]:
        label = str(r[0] or "").strip() if r else ""
        if label and re.search(r"[A-Za-z]", label):
            out.append(label.lower())
    return out


def classify_sheet_rows(name: str, rows: list[list[str]]) -> str:
    """Classify one worksheet into a SHEET_ROLE.

    Header-structure signals decide ledger layouts (TB/GL/transaction register);
    statement sheets are recognised by sheet NAME first, then by the labels of
    their line items — note/schedule sheets must not be mistaken for statements.
    """
    if not rows or not any(any(str(c).strip() for c in r) for r in rows):
        return "empty"
    header = [_norm_header(h) for h in rows[0]]
    joined_header = " ".join(header)
    nl = (name or "").strip().lower()
    labels = _body_labels(rows)
    has_date = any(h in _DATE_HEADERS for h in header)
    dc_cols = [h for h in header if "debit" in h or "credit" in h]
    has_account_col = "account" in joined_header

    if has_account_col and dc_cols and not has_date:
        return "trial_balance"
    if has_account_col and has_date and dc_cols:
        return "general_ledger"
    if has_date and any("amount" in h for h in header):
        return "transaction_register"

    if ("profit or loss" in nl or "income statement" in nl or "p&l" in nl
            or (any("revenue" in l for l in labels)
                and any("cost of sales" in l or "cost of revenue" in l
                        or "profit" in l for l in labels))):
        return "draft_income_statement"
    if ("cash flow" in nl
            or any("cash flow" in l or "operating activities" in l for l in labels)):
        return "draft_cash_flows"
    if ("financial position" in nl or "balance sheet" in nl
            or any(l.startswith(("current assets", "non-current assets",
                                 "current liabilities", "non-current liabilities",
                                 "total assets", "equity")) for l in labels)):
        return "draft_financial_position"
    if ("note" in nl
            or any("basis of preparation" in l or "accounting policies" in l
                   or "notes to the financial" in l for l in labels)):
        return "notes"
    if any(h in nl for h in _SCHEDULE_NAME_HINTS) or any(
            h in joined_header for h in ("gross balance", "net book value",
                                         "revenue recognised")):
        return "supporting_schedule"
    return "unknown"


def parse_statement_sheet(name: str, rows: list[list[str]]) -> dict:
    """Parse a draft-statement sheet into {items: [{label, values}], year_columns}.

    Column years come from header cells (FY2025 / FY2024 / 2025…); without year
    headers the numeric columns are read positionally (current, prior). Expense
    lines keep their signed (negative) presentation — downstream analysis
    consumes them as magnitudes.
    """
    header = rows[0] if rows else []
    # Section|Line-item layouts ("Current assets | Cash at bank | 1,250,000"):
    # the LINE ITEM is the label; the section is kept separately
    low_header = [_norm_header(h) for h in header]
    section_col = 0 if low_header and low_header[0] in (
        "section", "group", "category", "classification", "type", "statement group") else None
    label_col = None
    if section_col is not None:
        for i, h in enumerate(low_header[1:], start=1):
            if h and h not in ("section", "group", "category", "classification"):
                label_col = i
                break
    year_cols: dict[int, int] = {}
    for i, h in enumerate(header[1:], start=1):
        if label_col is not None and i == label_col:
            continue
        if section_col is not None and i == section_col:
            continue
        m = _YEAR_TOKEN_RE.search(_norm_header(h))
        if m:
            year_cols[i] = int(m.group(0))
    items: list[dict] = []
    for r in rows[1:]:
        if label_col is not None:
            label = str(r[label_col] or "").strip() if label_col < len(r) else ""
            section = str(r[section_col] or "").strip() if section_col is not None else ""
        else:
            label = _first_cell(r)
            section = ""
        if not label or not re.search(r"[A-Za-z]", label) or len(label) > 90:
            continue
        vals: dict = {}
        if year_cols:
            for i, yr in year_cols.items():
                v = _to_float(r[i]) if i < len(r) else None
                if v is not None:
                    vals[yr] = v
        else:
            start_i = (label_col + 1) if label_col is not None else 1
            nums = [v for v in (_to_float(c) for c in r[start_i:]) if v is not None]
            if nums:
                vals["current"] = nums[0]
                if len(nums) > 1:
                    vals["prior"] = nums[1]
        if vals:
            item = {"label": label, "values": vals}
            if section and section.lower() != label.lower():
                item["section"] = section
            items.append(item)
    years = sorted({y for it in items for y in it["values"] if isinstance(y, int)},
                   reverse=True)
    return {"sheet": name, "items": items,
            "current_year": years[0] if years else None,
            "prior_year": years[1] if len(years) > 1 else None,
            "positional": not years}


def _first_cell(row) -> str:
    return str(row[0] or "").strip() if row else ""


def parse_trial_balance_sheet(rows: list[list[str]]) -> dict:
    """Parse a TB sheet that may use per-year SIGNED balance columns
    ('FY2025 debit/(credit)') instead of plain debit/credit pairs.

    Returns the same {trial_balance, warnings, totals} shape as
    parse_trial_balance_table; rows carry prior_balance and any statement-group
    metadata so the draft-vs-TB analysis can trace classifications.
    """
    if not rows:
        return {"trial_balance": [], "warnings": ["Empty sheet"], "totals": {}}
    header = [_norm_header(h) for h in rows[0]]
    def col_of(pred, default=None):
        return next((i for i, h in enumerate(header) if pred(h)), default)
    i_code = col_of(lambda h: h in _AMBIGUOUS_HEADERS, 0)
    # name column: an explicit name header, else the column right after the code
    i_name = col_of(lambda h: h in _NAME_HEADERS)
    if i_name is None:
        nxt = header[i_code + 1] if (i_code is not None and i_code + 1 < len(header)) else ""
        if nxt and not _YEAR_TOKEN_RE.search(nxt) and "debit" not in nxt and "credit" not in nxt:
            i_name = i_code + 1
        else:
            i_name = col_of(lambda h: h and h not in _AMBIGUOUS_HEADERS
                            and not _YEAR_TOKEN_RE.search(h) and "debit" not in h
                            and "credit" not in h)
    year_amount_cols = [(i, int(_YEAR_TOKEN_RE.search(h).group(0)))
                        for i, h in enumerate(header) if _YEAR_TOKEN_RE.search(h)]
    plain_dc = [i for i, h in enumerate(header) if h in _DEBIT_HEADERS or h in _CREDIT_HEADERS]

    warnings: list[str] = []
    tb_rows: list[dict] = []
    for n, r in enumerate(rows[1:], start=2):
        code = _first_cell(r) if i_code is not None else ""
        if not code or not re.search(r"[A-Za-z0-9]", code):
            continue
        name_v = str(r[i_name]).strip() if (i_name is not None and i_name < len(r)) else code
        row_out: dict = {"account_code": code, "account_name": name_v}
        if plain_dc:
            i_d = next(i for i in plain_dc if header[i] in _DEBIT_HEADERS)
            i_c = next((i for i in plain_dc if header[i] in _CREDIT_HEADERS), None)
            debit = _to_float(r[i_d]) if i_d < len(r) else None
            credit = _to_float(r[i_c]) if (i_c is not None and i_c < len(r)) else None
            row_out.update({"debit": round(debit or 0.0, 2), "credit": round(credit or 0.0, 2),
                            "balance": round((debit or 0.0) - (credit or 0.0), 2)})
        elif year_amount_cols:
            for i, yr in year_amount_cols:
                v = _to_float(r[i]) if i < len(r) else None
                if v is None:
                    continue
                key = "balance" if not row_out.get("_year_order") else f"prior_balance_{yr}"
                # first (latest) year column is the current balance
                if "balance" not in row_out:
                    row_out["balance"] = round(v, 2)
                    row_out["balance_year"] = yr
                else:
                    row_out.setdefault("prior_balances", {})[str(yr)] = round(v, 2)
        else:
            # single unlabeled amount column
            nums = [v for v in (_to_float(c) for c in r) if v is not None]
            if not nums:
                warnings.append(f"Row '{code}' has no parseable amounts — flagged for review")
                continue
            row_out["balance"] = round(nums[0], 2)
        # metadata passthrough (Type / Statement group columns)
        for i, h in enumerate(header):
            if h in ("type", "statement group", "class", "group") and i < len(r) and str(r[i]).strip():
                row_out[h.replace(" ", "_")] = str(r[i]).strip()
        row_out.pop("_year_order", None)
        tb_rows.append(row_out)
    total = round(sum(float(r.get("balance") or 0.0) for r in tb_rows), 2)
    if plain_dc:
        total_d = round(sum(r["debit"] for r in tb_rows), 2)
        total_c = round(sum(r["credit"] for r in tb_rows), 2)
        if abs(total_d - total_c) > 0.01:
            warnings.append(f"Trial balance does not balance: debits {total_d:,.2f} "
                            f"vs credits {total_c:,.2f}")
        totals = {"debit": total_d, "credit": total_c}
    else:
        if abs(total) > 0.01:
            warnings.append(f"Signed trial balance does not sum to zero: net {total:,.2f}")
        totals = {"signed_total": total}
    totals["rows"] = len(tb_rows)
    return {"trial_balance": tb_rows, "warnings": warnings, "totals": totals}


def parse_workbook(file_bytes: bytes) -> dict:
    """Parse EVERY sheet of an uploaded workbook into its own structure.

    Returns {sheets: [{sheet, role, rows, headers, parse_status}],
    trial_balance, journals, draft_statements: {role: statement},
    schedules: {role: [rows]}, parsed_text, warnings}.
    """
    sheets_in = _read_xlsx_sheets(file_bytes)
    warnings: list[str] = []
    sheets_meta: list[dict] = []
    tb_rows: list[dict] = []
    journals: list[dict] = []
    draft_statements: dict = {}
    schedules: dict = {}
    text_parts: list[str] = []
    for sh in sheets_in:
        name, rows = sh["name"], sh["rows"]
        role = classify_sheet_rows(name, rows)
        meta = {"sheet": name, "role": role, "rows": len(rows),
                "headers": [c.strip() for c in rows[0] if str(c).strip()][:10]
                if rows else [],
                "parse_status": "detected"}
        if role == "trial_balance":
            parsed = parse_trial_balance_sheet(rows)
            tb_rows.extend(parsed["trial_balance"])
            warnings.extend(f"{name}: {w}" for w in parsed["warnings"])
            meta["parse_status"] = "parsed" if parsed["trial_balance"] else "needs_review"
            meta["rows_parsed"] = len(parsed["trial_balance"])
        elif role == "general_ledger":
            parsed = parse_general_ledger_table(rows)
            journals.extend(parsed["journals"])
            warnings.extend(f"{name}: {w}" for w in parsed["warnings"])
            meta["parse_status"] = "parsed" if parsed["journals"] else "needs_review"
            meta["rows_parsed"] = sum(len(j["lines"]) for j in parsed["journals"])
        elif role in ("draft_income_statement", "draft_financial_position",
                      "draft_cash_flows"):
            parsed = parse_statement_sheet(name, rows)
            draft_statements[role] = parsed
            meta["parse_status"] = "parsed" if parsed["items"] else "needs_review"
            meta["rows_parsed"] = len(parsed["items"])
        elif role in ("transaction_register", "notes", "supporting_schedule"):
            schedules.setdefault(role, []).append({"sheet": name, "rows": rows[:400]})
            meta["parse_status"] = "detected"
        else:
            meta["parse_status"] = "unclassified"
        sheets_meta.append(meta)
        text_parts.append(f"=== Sheet: {name} [{role}] ===")
        for r in rows[:600]:
            line = " | ".join(c for c in r if str(c).strip()).strip()
            if line:
                text_parts.append(line)
    return {"sheets": sheets_meta,
            "trial_balance": tb_rows, "journals": journals,
            "draft_statements": draft_statements, "schedules": schedules,
            "parsed_text": _clip_text("\n".join(text_parts)),
            "warnings": warnings}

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


# ═════════════════════════════════════════════════════════════════════════════
# Parser quality assessment (review §6). A document can be successfully
# PARSED without being RELIABLE enough for an audit procedure; this standard
# assessment says which dimension failed and is stored separately from the
# basic parse_status (inside parsed_summary["quality_assessment"], so it
# reaches the document centre through the same persistence path).
# ═════════════════════════════════════════════════════════════════════════════
_W_NUMERIC = ("no parseable amounts", "unparseable", "not a valid number")
_W_ARITHMETIC_FAIL = ("does not balance", "does not sum to zero")
_W_SKIPPED_ROWS = ("skipped",)

QUALITY_STATUSES = ("passed", "warning", "failed", "not_checkable")


def _wb_unclassified_sheets(sheets: list) -> list[str]:
    return [str(s.get("sheet")) for s in (sheets or [])
            if s.get("role") in ("unknown",) or s.get("parse_status") == "unclassified"]


def _duplicate_dataset_keys(data: dict) -> dict:
    """Duplicate account codes (TB) / journal refs (GL) in the parsed data."""
    out: dict = {}
    tb = data.get("trial_balance") or []
    codes: dict = {}
    for r in tb:
        code = str((r or {}).get("account_code") or "").strip()
        if code:
            codes[code] = codes.get(code, 0) + 1
    dup_codes = {k: n for k, n in codes.items() if n > 1}
    if dup_codes:
        out["trial_balance_duplicate_account_codes"] = dict(
            sorted(dup_codes.items(), key=lambda kv: -kv[1])[:10])
    journals = data.get("journals") or []
    refs: dict = {}
    for j in journals:
        ref = str((j or {}).get("ref") or (j or {}).get("id") or "").strip()
        if ref:
            refs[ref] = refs.get(ref, 0) + 1
    dup_refs = {k: n for k, n in refs.items() if n > 1}
    if dup_refs:
        out["journals_duplicate_refs"] = dict(
            sorted(dup_refs.items(), key=lambda kv: -kv[1])[:10])
    return out


def _period_coverage(data: dict) -> Optional[float]:
    """Fraction of GL journals carrying a parseable date (None = no GL data)."""
    journals = data.get("journals") or []
    if not journals:
        return None
    dated = sum(1 for j in journals if str((j or {}).get("date") or "").strip())
    return round(dated / len(journals), 4)


def assess_parse_quality_checks(result: dict) -> dict:
    """Standard quality assessment over one parse envelope (review §6).

    Checks: extraction completeness, structural recognition, numeric
    integrity, arithmetic integrity, period integrity, duplicate detection,
    classification confidence and the reviewer requirements that follow.
    Each check is passed | warning | failed | not_checkable; the overall
    status aggregates them (a failed or warning dimension → review_required).
    """
    summary = (result or {}).get("parsed_summary") or {}
    if isinstance(summary, str):
        try:
            summary = json.loads(summary)
        except Exception:
            summary = {}
    warnings = [str(w) for w in (summary.get("warnings") or [])]
    data = (result or {}).get("data_json") or {}
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            data = {}
    if not isinstance(data, dict):
        data = {}
    parse_status = str((result or {}).get("parse_status") or "")
    layout = str(summary.get("layout") or "")
    sheets = summary.get("sheets") or []
    totals = summary.get("totals") or {}

    has_tb = bool(data.get("trial_balance") or totals.get("trial_balance_rows")
                  or totals.get("rows"))
    has_gl = bool(data.get("journals") or totals.get("journals"))
    has_statements = bool(data.get("draft_statements") or totals.get("statements_found"))
    has_schedules = bool(data.get("schedules") or totals.get("schedules_found"))
    has_tabular = has_tb or has_gl or has_statements or has_schedules

    checks: dict = {}

    # ── structural recognition ────────────────────────────────────────────
    if parse_status in ("failed",):
        checks["structure"] = "failed"
    elif layout in ("trial_balance", "general_ledger", "workbook") and (
            has_tabular or sheets):
        unclassified = _wb_unclassified_sheets(sheets)
        checks["structure"] = "warning" if unclassified else "passed"
        if unclassified:
            checks["structure_detail"] = (
                "unclassified sheet(s): " + ", ".join(unclassified[:8])
                + ("…" if len(unclassified) > 8 else ""))
    elif layout == "unknown" and parse_status in ("needs_review",):
        checks["structure"] = "failed"
        checks["structure_detail"] = "layout not recognised as a known financial structure"
    elif layout == "workbook" and not has_tabular:
        checks["structure"] = "warning"
        checks["structure_detail"] = "workbook read but no dataset recognised"
    else:
        checks["structure"] = "not_checkable"

    # ── numeric integrity ─────────────────────────────────────────────────
    numeric_problems = [w for w in warnings if any(k in w.lower() for k in _W_NUMERIC)]
    if numeric_problems:
        checks["numeric_integrity"] = "warning"
        checks["numeric_integrity_detail"] = numeric_problems[0]
    elif has_tabular:
        checks["numeric_integrity"] = "passed"
    else:
        checks["numeric_integrity"] = "not_checkable"

    # ── arithmetic integrity ──────────────────────────────────────────────
    arithmetic_failures = [w for w in warnings
                           if any(k in w.lower() for k in _W_ARITHMETIC_FAIL)]
    if arithmetic_failures:
        checks["arithmetic_integrity"] = "failed"
        checks["arithmetic_integrity_detail"] = arithmetic_failures[0]
    elif has_tb or has_gl:
        checks["arithmetic_integrity"] = "passed"
    else:
        checks["arithmetic_integrity"] = "not_checkable"

    # ── period integrity ──────────────────────────────────────────────────
    coverage = _period_coverage(data)
    if coverage is not None:
        if coverage >= 0.999:
            checks["period_integrity"] = "passed"
        elif coverage >= 0.8:
            checks["period_integrity"] = "warning"
            checks["period_integrity_detail"] = \
                f"only {coverage:.0%} of journals carry a parseable date"
        else:
            checks["period_integrity"] = "failed"
            checks["period_integrity_detail"] = \
                f"only {coverage:.0%} of journals carry a parseable date"
    elif has_statements and (data.get("draft_statements") or {}).get("current_year"):
        checks["period_integrity"] = "passed"
    else:
        checks["period_integrity"] = "not_checkable"

    # ── duplicate detection ───────────────────────────────────────────────
    dups = _duplicate_dataset_keys(data if isinstance(data, dict) else {})
    if dups:
        checks["duplicate_detection"] = "warning"
        checks["duplicate_detection_detail"] = "; ".join(
            f"{k}: {len(v)} key(s) repeated" for k, v in dups.items())
    elif has_tb or has_gl:
        checks["duplicate_detection"] = "passed"
    else:
        checks["duplicate_detection"] = "not_checkable"

    # ── classification confidence ─────────────────────────────────────────
    unclassified = _wb_unclassified_sheets(sheets)
    if layout == "unknown":
        checks["classification_confidence"] = "warning"
        checks["classification_confidence_detail"] = "no layout signal matched"
    elif unclassified:
        checks["classification_confidence"] = "warning"
        checks["classification_confidence_detail"] = \
            f"{len(unclassified)} sheet(s) could not be classified"
    elif has_tabular or sheets:
        checks["classification_confidence"] = "passed"
    else:
        checks["classification_confidence"] = "not_checkable"

    # ── extraction completeness ───────────────────────────────────────────
    skipped = [w for w in warnings if any(k in w.lower() for k in _W_SKIPPED_ROWS)]
    if parse_status in ("failed",):
        checks["extraction_completeness"] = "failed"
    elif skipped:
        checks["extraction_completeness"] = "warning"
        checks["extraction_completeness_detail"] = skipped[0]
    elif has_tabular:
        checks["extraction_completeness"] = "passed"
    else:
        checks["extraction_completeness"] = "not_checkable"

    statuses = [v for k, v in checks.items()
                if k in ("structure", "extraction_completeness", "numeric_integrity",
                         "arithmetic_integrity", "period_integrity",
                         "duplicate_detection", "classification_confidence")]
    if parse_status in ("failed",):
        overall = "failed"
    elif not has_tabular:
        overall = "not_checkable" if parse_status != "needs_review" else "review_required"
    elif "failed" in statuses or parse_status == "needs_review":
        overall = "review_required"
    elif "warning" in statuses or warnings:
        overall = "review_required"
    else:
        overall = "passed"

    return {
        "status": overall,
        "checks": checks,
        "warnings": warnings,
        "review_requirements": [
            w for w in warnings
            if any(k in w.lower() for k in _W_ARITHMETIC_FAIL + _W_NUMERIC)
        ] or (["Review the unclassified sheet(s) before relying on this document."]
              if unclassified else []),
    }


def _with_parse_metadata(result: dict) -> dict:
    """Attach the standard parse metadata + quality assessment to a parse
    envelope (single point so every entry path carries them)."""
    if not isinstance(result, dict):
        return result
    summary = dict(result.get("parsed_summary") or {})
    meta = dict(summary.get("parse_metadata") or {})
    meta.setdefault("parser", "deterministic")
    meta["parser_version"] = PARSER_VERSION
    try:
        meta["parsed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    except Exception:
        pass
    meta["warnings_count"] = len(summary.get("warnings") or [])
    summary["parse_metadata"] = meta
    try:
        summary["quality_assessment"] = assess_parse_quality_checks(
            {**result, "parsed_summary": summary})
    except Exception:
        # the assessment must never break the parse path itself
        summary.setdefault("quality_assessment", {"status": "not_checkable",
                                                  "checks": {}, "warnings": [],
                                                  "review_requirements": []})
    result["parsed_summary"] = summary
    return result


def next_parse_version(prev_summary) -> int:
    """Parse VERSION for the NEXT parse of a document (initial upload = 1;
    every re-parse allocates the next number so the history stays traceable)."""
    try:
        if isinstance(prev_summary, str):
            prev_summary = json.loads(prev_summary)
        meta = (prev_summary or {}).get("parse_metadata") or {}
        return int(meta.get("parse_version") or 0) + 1
    except Exception:
        return 1


def parse_document(file_name: str, file_bytes: bytes) -> dict:
    """Full-format entry point (plan §5.2): CSV/XLSX tabular parsing, PDF/DOCX
    text + table extraction with layout detection, image OCR. Returns the
    parse envelope {parse_status, parsed_summary, data_json, parsed_text,
    parsed_format} used by ingest_document and the re-parse endpoint. The
    envelope carries the standard quality assessment and parse metadata."""
    result = _parse_document_impl(file_name, file_bytes)
    return _with_parse_metadata(result)


def _parse_document_impl(file_name: str, file_bytes: bytes) -> dict:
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
        # rescue visibility only: initial uploads stay deterministic-only; the
        # pure helper records WHY when the (opt-in) rescue gate fired so the
        # document centre can point the auditor at the re-parse endpoint
        try:
            from BackEnd.Services.practitioner.audit_intelligence.ai_parse_rescue import (
                attach_gate_note)
            # the initial upload is parse VERSION 1 of this document (review §3:
            # re-parses allocate the next version instead of overwriting history)
            summary = dict(result.get("parsed_summary") or {})
            meta = dict(summary.get("parse_metadata") or {})
            meta["parse_version"] = 1
            summary["parse_metadata"] = meta
            result["parsed_summary"] = summary
            result = attach_gate_note(file_name, result)
        except Exception:
            pass
    ai_data.update_document(firm_company_id, doc_id, {
        "file_path": path,
        "parse_status": result.get("parse_status") or "pending",
        "parsed_summary": result.get("parsed_summary") or {},
        "data_json": result.get("data_json"),
        "parsed_text": result.get("parsed_text"),
        "parsed_format": result.get("parsed_format"),
    }, actor, cur=cur)
    return ai_data.get_document(firm_company_id, doc_id, cur=cur) or {"id": doc_id}
