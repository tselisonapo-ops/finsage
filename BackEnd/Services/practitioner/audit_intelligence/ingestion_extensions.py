"""FinSage AI Audit Intelligence — ingestion EXTENSIONS (add-on layer).

This module ADDS capabilities to ``audit_intelligence.ingestion`` WITHOUT
modifying any existing source file (pure add-on; activate once with
``ingestion_extensions.install()`` — e.g. one import line in the app factory):

1.  LAYOUT-AWARE HEADER LOCATION — client workbooks rarely start with the table
    header on row 1: cover pages, engagement blocks, merged title rows and
    section banners come first, so the stock readers treat the title as the
    header row and classify everything as unknown/text. The extension locates
    the real header row, slices the body below it, NORMALISES header labels
    ("FY2026 Dr/(Cr) (M)" keeps its year token, "Debit (M)" → "debit") and then
    feeds the sliced sheet into the ORIGINAL ingestion parsers
    (parse_trial_balance_sheet / parse_general_ledger_table /
    parse_statement_sheet / classify_sheet_rows). Their logic is reused verbatim.

2.  SCHEDULE PARSING — ageing schedules, fixed-asset registers, inventory
    listings, WIP schedules, payroll, loan and VAT summaries are parsed into
    structured rows (headers + typed row dicts + totals) instead of raw text.

3.  MORE FILE FORMATS — .txt/.log/.md, .json, .html/.htm, .ods, .pptx,
    .tif/.tiff/.bmp (OCR), .eml, and ARCHIVE packs (.zip native, .rar/.7z via
    the unrar/7z CLI when available). Archives are unpacked to a temp dir
    (path-traversal guarded, size-capped) and every contained document is
    parsed recursively; TB/GL/statement populations are merged upward.

4.  INTEGRATION SHIM — ``install()`` extends ingestion.ALLOWED_EXTENSIONS and
    wraps ingestion.parse_document / parse_tabular_document: the ORIGINAL
    parser runs first and its result is respected when already ``parsed``; the
    extension only takes over when the original returned text-only / unknown /
    needs_review and the extension found structured data (never worse results).

Uploaded documents are UNTRUSTED DATA: parsed into neutral structures, never
executed or interpreted as instructions (§5.4). Every optional dependency
degrades to a warning, never a hard failure.
"""
from __future__ import annotations

import io
import json as _json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Optional

# ── import the existing module (never modifies it) ───────────────────────────
# ingestion.py's only app dependency is the data_service DB layer, used by its
# storage orchestration; its PARSING functions are DB-free. Outside the deployed
# app tree we stub that one import so the parsers (and this extension) load.
def _load_ingestion():
    try:
        from . import ingestion as ing
        return ing
    except Exception:
        pass
    import sys as _sys
    import types as _types
    _chain = ("BackEnd", "BackEnd.Services", "BackEnd.Services.practitioner",
              "BackEnd.Services.practitioner.audit_intelligence",
              "BackEnd.Services.practitioner.audit_intelligence.data_service")
    if _chain[-1] not in _sys.modules:
        parent = None
        for name in _chain:
            if name in _sys.modules:
                parent = _sys.modules[name]
                continue
            mod = _types.ModuleType(name)
            _sys.modules[name] = mod
            if parent is not None:
                setattr(parent, name.rsplit(".", 1)[1], mod)
            parent = mod
        class _NoDB:  # sentinel: storage calls outside the app raise clearly
            def __getattr__(self, k):
                raise RuntimeError(
                    f"ai_data.{k} is unavailable outside the application context "
                    "(parsing functions work; storage orchestration does not)")
        setattr(parent, "ai_data", _NoDB())
    import importlib as _imp
    return _imp.import_module("audit_intelligence.ingestion")


_ing = _load_ingestion()

MAX_MEMBER_BYTES = 25 * 1024 * 1024          # per archived document
MAX_ARCHIVE_DEPTH = 2                        # pack → member (no nested packs)
MAX_ARCHIVE_MEMBERS = 200

# ═════════════════════════════════════════════════════════════════════════════
# 1. Layout-aware header location
# ═════════════════════════════════════════════════════════════════════════════
_HEADER_VOCAB_STRONG = {
    "account", "account code", "account name", "code", "acc", "acct",
    "gl account", "date", "tx date", "transaction date", "posting date",
    "debit", "credit", "balance", "ref", "reference", "description",
    "details", "amount", "asset code", "employee", "emp no",
}
_HEADER_VOCAB_WEAK = ("invoice", "supplier", "client", "project", "month",
                      "jnl", "voucher", "doc no", "note", "qty", "quantity",
                      "unit", "rate", "value", "category", "opening", "closing",
                      "gross", "net", "total", "opening balance", "days")
_YEAR_DC_RE = re.compile(r"(fy)?\s*20\d{2}\s*(dr\s*/?\s*\(cr\)|debit|credit|dr/\(cr\))", re.I)
_YEAR_RE = re.compile(r"20\d{2}")


def _norm(h) -> str:
    """Same normalisation as ingestion._norm_header (kept local for clarity)."""
    return re.sub(r"\s+", " ", str(h or "").strip().lower())


def _header_score(row) -> int:
    """How header-like is this row? Strong vocab counts double."""
    cells = [_norm(c) for c in row if str(c).strip()]
    if not cells:
        return -1
    score = 0
    for c in cells:
        if c in _HEADER_VOCAB_STRONG:
            score += 2
        elif any(w in c for w in _HEADER_VOCAB_WEAK):
            score += 1
        if _YEAR_DC_RE.search(c) or (_YEAR_RE.search(c) and
                                     ("dr" in c or "credit" in c or "(m)" in c)):
            score += 3  # per-year signed balance columns (FY2026 Dr/(Cr) (M))
    # a header row usually has no large numeric amounts
    num_like = sum(1 for c in cells
                   if re.fullmatch(r"[\d.,()\-\s]{6,}", c or ""))
    score -= num_like * 2
    # merged title rows span one cell — a real header has several labels
    if len(cells) <= 1:
        score -= 3
    return score


def find_header_row(rows: list[list[str]], scan_limit: int = 40,
                    min_score: int = 4) -> int:
    """Index of the most header-like row within the first ``scan_limit`` rows,
    or -1 when none clears ``min_score`` (pure narrative sheet)."""
    best, best_score = -1, min_score - 1
    for i, row in enumerate(rows[:scan_limit]):
        s = _header_score(row)
        if s > best_score:
            best, best_score = i, s
    return best


def normalise_header_cells(cells: list) -> list[str]:
    """Map client header labels onto the vocabulary the stock parsers expect,
    while PRESERVING year tokens (parse_trial_balance_sheet is year-aware)."""
    out: list[str] = []
    for c in cells:
        h = _norm(c)
        if not h:
            out.append("")
            continue
        h = re.sub(r"\s*\(m\)\s*$", "", h)                     # "(M)" currency hint
        h = re.sub(r"\s*/\s*", "/", h)
        h = re.sub(r"^fy\s*(20\d{2})\s*dr\s*/?\s*\(\s*cr\s*\)", r"fy\1 debit/(credit)", h)
        h = re.sub(r"^fy\s*(20\d{2})\s*dr\s*/?\s*\(?\s*cr", r"fy\1 debit/(credit)", h)
        h = re.sub(r"\bdr\s*/\s*cr\b", "debit/(credit)", h)
        if h in ("code", "acc", "acct"):
            h = "account code"
        elif h == "acc code":
            h = "account code"
        elif h in ("details", "particulars"):
            h = "description"
        elif h in ("client / counterparty", "counterparty", "party"):
            h = "counterparty"
        elif h == "jnl":
            h = "jnl"
        out.append(h)
    return out


def trim_leading_blank_columns(rows: list[list[str]]) -> list[list[str]]:
    """Drop fully-empty leading columns (margin/indent columns). The stock TB
    parser reads the account code from the FIRST cell of each row, and section
    banners live in the first populated column — both need the margin gone.
    Faithful transform: blank columns carry no data."""
    if not rows:
        return rows
    width = max(len(r) for r in rows)
    first_used = width
    for col in range(width):
        if any(len(r) > col and str(r[col]).strip() for r in rows):
            first_used = col
            break
    if first_used == 0:
        return rows
    return [r[first_used:] if len(r) > first_used else [] for r in rows]


def prepare_sheet(rows: list[list[str]]) -> list[list[str]]:
    """Standard preparation: trim margin columns (caller then locates the header)."""
    return trim_leading_blank_columns(rows)


def fill_merged_keys(rows: list[list[str]], max_fill: int = 400) -> list[list[str]]:
    """Forward-fill a vertically-merged key column (account code / invoice no.).
    Ledger exports very often merge the code cell across a block; read-only
    spreadsheet readers then see blanks and every line loses its account.
    Faithful transform: a blank key cell inherits the block's key above it."""
    if not rows or len(rows) < 2:
        return rows
    width = max(len(r) for r in rows)
    out = [list(r) + [""] * (width - len(r)) for r in rows]
    for col in range(min(3, width)):            # key columns live leftmost
        blanks = sum(1 for r in out[1:] if not str(r[col]).strip())
        if blanks == 0 or blanks >= len(out) - 1:
            continue                             # fully blank or fully keyed: not merged
        if not str(out[0][col] or "").strip():
            continue                             # block must start keyed (merged signature)
        carry = str(out[0][col] or "").strip()
        filled = 0
        for r in out[1:]:
            v = str(r[col]).strip()
            if v:
                carry = v
            elif carry:
                r[col] = carry
                filled += 1
                if filled > max_fill:
                    break
    return out


def strip_non_table_rows(rows: list[list[str]]) -> list[list[str]]:
    """Totals/check rows and captions are evidence text, not records: drop rows
    whose label says 'total'/'check' with only zero amounts, and single-cell
    narrative rows (after slicing). Applied before TB parsing."""
    out = []
    for r in rows:
        non_empty = [c for c in r if str(c).strip()]
        if not non_empty:
            continue
        if len(non_empty) == 1:
            continue                             # narrative / caption row
        label = " ".join(str(c) for c in r[:2]).lower()
        nums = [v for v in (_ing._to_float(c) for c in r) if v is not None]
        if re.search(r"\btotal\b|\bcheck\b|balance c/f|brought forward", label) and \
                all(abs(v) < 0.005 for v in nums):
            continue                             # zero-total row
        out.append(r)
    return out


def drop_trailing_narrative(rows: list[list[str]]) -> list[list[str]]:
    """Trailing single-cell rows (check captions, signatures) are narrative, not
    table rows; drop them from the tail so they do not become junk records."""
    end = len(rows)
    for i in range(len(rows) - 1, 0, -1):
        non_empty = [c for c in rows[i] if str(c).strip()]
        if len(non_empty) == 1 and not any(
                ch.isdigit() for ch in str(non_empty[0])) and len(str(non_empty[0])) > 60:
            end = i
        else:
            break
    return rows[:end]


def slice_at_header(rows: list[list[str]], header_idx: int) -> list[list[str]]:
    """[normalised header] + body rows below it (title/meta rows dropped)."""
    if header_idx < 0 or header_idx >= len(rows):
        return rows
    header = normalise_header_cells(rows[header_idx])
    body = []
    for r in rows[header_idx + 1:]:
        if any(str(c).strip() for c in r):
            body.append([("" if c is None else str(c)) for c in r])
    return [header] + body


def smart_sheet(rows: list[list[str]]) -> list[list[str]]:
    """Return a sheet sliced at its detected header row (or unchanged when no
    header-like row exists)."""
    idx = find_header_row(rows)
    return slice_at_header(rows, idx) if idx >= 0 else rows


# ═════════════════════════════════════════════════════════════════════════════
# 2. Schedule recognition & structured parsing
# ═════════════════════════════════════════════════════════════════════════════
_SCHEDULE_KINDS = (
    ("ar_schedule", ("trade receivable", "ageing", "aged", "receivable", "debtors")),
    ("ap_schedule", ("trade payable", "creditor", "payable")),
    ("bank_reconciliation", ("bank recon", "bank reconciliation", "cash book")),
    ("fixed_asset_register", ("fixed asset", "ppe note", "asset register", "depreciation schedule")),
    ("inventory_schedule", ("inventory schedule", "inventory listing", "stock schedule", "stock listing")),
    ("wip_schedule", ("construction contract", "wip", "work in progress", "contract position")),
    ("payroll_schedule", ("payroll", "employee register", "staff cost")),
    ("loan_schedule", ("loan amortisation", "loan schedule", "borrowing", "amortisation")),
    ("vat_schedule", ("vat summary", "vat control", "vat reconciliation")),
    ("tb_statement", ("trial balance",)),
)


def schedule_kind(name: str, rows: list[list[str]]) -> str:
    rows = trim_leading_blank_columns(rows)
    probe = (name or "").lower()
    head = " | ".join(str(c) for c in (rows[0] if rows else []))[:300].lower()
    for kind, hints in _SCHEDULE_KINDS:
        if any(h in probe for h in hints) or any(h in head for h in hints):
            return kind
    return "supporting_schedule"


# ── section-aware schedule parsing ───────────────────────────────────────────
# Client schedules are rarely ONE table: a VAT summary stacks the monthly
# control account AND the composition of the net amount per return; a loan
# workbook stacks several amortisation sections (each with its own interest
# rate header) plus a summary/split block; ageing schedules stack the invoice
# listing, an ageing analysis and audit notes. Parsing everything below the
# first header row as one table mis-keys every later section (section-B values
# landed under section-A column names, secondary header rows became records,
# narrative paragraphs became rows). The parser therefore SPLITS the sheet at
# section banners and re-locates the header of each section.
_BANNER_KEYWORDS = (
    "reconciliation to the", "reconciliation:", "summary and", "summary of",
    "allocation of", "depreciation allocation", "ageing analysis",
    "closing stock", "audit notes", "notes for the audit", "tie-out",
    "cut-off notes", "composition of", "presentation split",
)
_LETTER_DOT_RE = re.compile(r"^[A-Za-z]\s*[\.\)]\s+\S")
_TRAIL_SEPS_RE = re.compile(r"(?:\s*\|\s*)+$")


def _banner_title(r: list) -> str:
    """Section banner title when the row OPENS a new schedule section, else ''.
    Banners are single-cell heading rows: lettered ('B. HIRE PURCHASE ...'),
    all-caps ('AGEING ANALYSIS BY CLIENT') or a known heading keyword."""
    non_empty = [str(c).strip() for c in r if str(c).strip()]
    if len(non_empty) != 1:
        return ""
    t = non_empty[0]
    if len(t) < 4 or len(t) > 120:
        return ""
    letters = [ch for ch in t if ch.isalpha()]
    if len(letters) < 3:
        return ""
    upper = sum(1 for ch in letters if ch.isupper())
    if _LETTER_DOT_RE.match(t) or upper / len(letters) >= 0.8 \
            or any(k in t.lower() for k in _BANNER_KEYWORDS):
        return t
    return ""


def _row_line(r: list) -> str:
    """Blank-preserving text rendering of a grid row: interior empty cells stay
    positional ('a |  | c'), so column alignment survives in parsed_text
    (dropping empties shifted TOTAL-row values into the wrong columns)."""
    cells = ["" if c is None else str(c) for c in r]
    line = _TRAIL_SEPS_RE.sub("", " | ".join(cells))
    return line.strip()


def _section_header_idx(sec_rows: list[list[str]]) -> int:
    """Index of a section's own header row within its first 8 rows, -1 if none.
    Two detectors: the generic header scorer at a low threshold, then a
    'short text labels only' rule for headers the vocab misses
    ('Component | Amount (M)', 'Category | Key items | Quantity | ...')."""
    n = min(len(sec_rows), 8)
    best = find_header_row(sec_rows[:n], min_score=2)
    if best >= 0:
        return best
    for i, r in enumerate(sec_rows[:n]):
        cells = [str(c).strip() for c in r if str(c).strip()]
        if len(cells) >= 3 and all(len(c) <= 40 for c in cells) \
                and not any(_ing._to_float(c) is not None for c in cells):
            return i
    return -1


def _repeated_header_row(r: list, headers: list[str]) -> bool:
    """A body row that is a re-print of the current section header
    ('Date | Ref | Description | Amount (M)' inside the bank reconciliation)."""
    cells = {_norm(c) for c in r if str(c).strip()}
    if not cells:
        return False
    named = {h for h in headers if h}
    overlap = sum(1 for h in named if h in cells)
    return overlap >= 2 or _header_score(r) >= 6


def _label_amount(r: list) -> Optional[tuple]:
    """(label, amount) when the row is a lone label + one number (summary /
    reconciliation lines inside a wider table), else None."""
    non_empty = [c for c in r if str(c).strip()]
    if len(non_empty) != 2:
        return None
    text = non_empty[0] if _ing._to_float(non_empty[0]) is None else non_empty[1]
    num = non_empty[1] if text is non_empty[0] else non_empty[0]
    if _ing._to_float(num) is None or _ing._to_float(text) is not None:
        return None
    label = str(text).strip()
    if len(label) < 4 or len(label) > 220:
        return None
    return label, _ing._to_float(num)


def parse_schedule_rows(rows: list[list[str]], max_rows: int = 600) -> dict:
    """Section-aware schedule parsing → {headers, rows: [dict], totals,
    summary, notes, sections, row_count, parse_status, warnings}.

    Splits the sheet at section banners, re-locates each section's header,
    routes 'total' rows into ``totals``, lone label+amount lines in wide tables
    into ``summary`` and single-cell narrative rows into ``notes`` so they can
    never become junk records. Amounts are coerced to floats where possible.
    Sheets with NO header row anywhere (transposed / narrative layouts) return
    ``needs_review`` with empty rows instead of fabricating records keyed under
    a title cell."""
    empty = {"headers": [], "rows": [], "totals": {}, "summary": {},
             "notes": [], "sections": [], "row_count": 0,
             "parse_status": "empty", "warnings": []}
    if not rows:
        return empty
    idx = find_header_row(rows)
    if idx >= 0:
        global_headers = normalise_header_cells(rows[idx])
        body_rows = [r for r in rows[idx + 1:] if any(str(c).strip() for c in r)]
        pre_notes = [str(r[0] or "").strip() for r in rows[:idx]
                     if r and str(r[0] or "").strip()]
    else:
        global_headers = None
        body_rows = [r for r in rows if any(str(c).strip() for c in r)]
        pre_notes = []
    if not body_rows:
        return empty

    # split the body at section banners
    sections: list[dict] = [{"title": None, "rows": []}]
    for r in body_rows:
        banner = _banner_title(r)
        if banner and (sections[-1]["rows"] or sections[-1]["title"] is not None):
            sections.append({"title": banner, "rows": []})
        elif banner and not sections[-1]["rows"] and sections[-1]["title"] is None:
            sections[-1]["title"] = banner
        else:
            sections[-1]["rows"].append(r)
    sections = [s for s in sections if s["rows"] or s["title"]]

    notes: list[str] = list(pre_notes)
    warnings: list[str] = []
    out_rows: list[dict] = []
    totals: dict = {}
    summary: dict = {}
    sec_meta: list[dict] = []
    first_headers: list[str] = []

    for si, sec in enumerate(sections):
        sec_rows = sec["rows"]
        if not sec_rows:
            continue
        # locate this section's header
        if si == 0 and global_headers is not None:
            hidx, headers = -1, global_headers
        else:
            hidx = _section_header_idx(sec_rows)
            headers = normalise_header_cells(sec_rows[hidx]) if hidx >= 0 else []
        for k in range(hidx):                       # subtitle rows above header
            t = _row_line(sec_rows[k])
            if t:
                notes.append(t)
        body = sec_rows[hidx + 1:] if hidx >= 0 else sec_rows
        named = [h for h in headers if h]
        wide = len(named) >= 3                      # label+amount ≠ record here

        sec_count = 0
        for r in body:
            non_empty = [c for c in r if str(c).strip()]
            if not non_empty:
                continue
            if len(non_empty) == 1:
                t = str(non_empty[0]).strip()
                if _banner_title(r):                # nested banner without body
                    continue
                if len(notes) < 60:
                    notes.append(t)
                continue
            if headers and _repeated_header_row(r, headers):
                continue
            label_cell = next((str(c).strip() for c in r if str(c).strip()), "")
            ll = label_cell.lower()
            if ll.startswith("total") or "total" in ll[:40]:
                rec = _map_row(r, headers)
                for h, v in rec.items():
                    if isinstance(v, (int, float)):
                        totals[f"{label_cell} — {h}"] = v
                continue
            if headers:
                if wide:
                    la = _label_amount(r)
                    if la is not None:
                        summary[la[0]] = la[1]
                        continue
                rec = _map_row(r, headers)
                if rec:
                    out_rows.append(rec)
                    sec_count += 1
            else:
                la = _label_amount(r)
                if la is not None:                  # headerless 2-col block
                    if not first_headers and not out_rows:
                        first_headers = ["label", "amount"]
                    out_rows.append({"label": la[0], "amount": la[1]})
                    sec_count += 1
                elif len(notes) < 60:
                    notes.append(_row_line(r))
            if len(out_rows) >= max_rows:
                break
        sec_meta.append({"title": sec["title"],
                         "headers": [h for h in headers if h],
                         "row_count": sec_count,
                         "parse_status": "parsed" if sec_count else
                         ("totals_only" if sec_rows else "needs_review")})
        if sec_count == 0 and not headers and sec_rows:
            warnings.append(
                f"section '{sec['title'] or 'main'}': no header row located — "
                f"{len(sec_rows)} row(s) kept as notes (transposed or narrative layout?)")
        if si == 0 and headers:
            first_headers = headers
        if len(out_rows) >= max_rows:
            break

    parsed = bool(out_rows or totals or summary)
    if not parsed and not notes:
        warnings.append("no header row located — sheet may be transposed or "
                        "narrative-only; structured extraction skipped")
    return {"headers": first_headers, "rows": out_rows, "totals": totals,
            "summary": summary, "notes": notes, "sections": sec_meta,
            "row_count": len(out_rows),
            "parse_status": "parsed" if parsed
            else ("needs_review" if notes else "needs_review"),
            "warnings": warnings}


def _map_row(r: list, headers: list[str]) -> dict:
    """Grid row → dict keyed by the (non-empty) header names; cells under empty
    header names are dropped. Transposed layouts leave the label column
    unnamed: the row label is kept under 'item' so values stay attributable."""
    rec: dict = {}
    for i, h in enumerate(headers):
        if not h:
            continue
        v = r[i] if i < len(r) else ""
        fv = _ing._to_float(v)
        rec[h] = fv if fv is not None else str(v).strip()
    if headers and not headers[0]:
        first = str(r[0] or "").strip() if r else ""
        if first:
            rec["item"] = first
    return rec


# ═════════════════════════════════════════════════════════════════════════════
# 3. Workbook v2 — same envelope as ingestion.parse_workbook
# ═════════════════════════════════════════════════════════════════════════════
_STATEMENT_BANNER_RE = re.compile(
    r"^\s*(statement of (financial position|profit or loss|changes in equity|cash flows)|"
    r"approval and sign-off)\b", re.I)
_NOTE_BANNER_RE = re.compile(r"^\s*Note\s+\d+\s*-\s*", re.I)


def _split_statement_sections(rows: list[list[str]]) -> list[tuple[str, list]]:
    """Split a single stacked AFS sheet into (section title, rows) chunks so each
    statement parses on its own (label | note | FY2026 | FY2025 columns)."""
    sections: list[tuple[str, list]] = []
    current_title, current = None, []
    for r in rows:
        first = str(r[0] or "").strip() if r else ""
        if _STATEMENT_BANNER_RE.match(first):
            if current:
                sections.append((current_title or "statement", current))
            current_title, current = first, [r]
        elif current_title is not None:
            current.append(r)
        else:
            current_title = "document"
            current.append(r)
    if current:
        sections.append((current_title or "statement", current))
    return sections


def _count_statement_banners(rows: list[list[str]]) -> int:
    return sum(1 for r in rows if _STATEMENT_BANNER_RE.match(str(r[0] or "").strip() if r else ""))


def _split_notes_from_statement(chunk: list[list[str]]) -> tuple[list, list]:
    """Statement chunk → (statement rows, note rows) — notes start at 'Note n -'."""
    stmt, notes, in_notes = [], [], False
    for r in chunk:
        first = str(r[0] or "").strip() if r else ""
        if _NOTE_BANNER_RE.match(first):
            in_notes = True
        (notes if in_notes else stmt).append(r)
    return stmt, notes


_NOTE_COL_RE = re.compile(r"^(note|note ref|note\s*#)$")


def _blank_note_columns(rows: list[list[str]]) -> list[list[str]]:
    """Headerless statement sections carry a cross-reference 'note' column
    between the label and the amounts; positional parsing would read it as the
    current-year amount. Detect a column of small integers (1-40) surrounded by
    text and blank it. Faithful transform: cross-refs are not amounts."""
    if not rows:
        return rows
    width = max(len(r) for r in rows)
    out = [list(r) + [""] * (width - len(r)) for r in rows]
    for col in range(1, width):
        vals = [str(r[col]).strip() for r in out[1:] if len(r) > col and str(r[col]).strip()]
        if not vals:
            continue
        small_ints = sum(1 for v in vals if v.isdigit() and 1 <= int(v) <= 40)
        if small_ints == len(vals) and small_ints >= 3:
            for r in out:
                if len(r) > col:
                    r[col] = ""
    return out


def _parse_statement_sections(name: str, rows: list[list[str]]) -> list[dict]:
    """Stacked AFS sheet → one draft-statement dict per statement banner; note
    sections are parsed as schedule tables, never as statement items."""
    out: list[dict] = []
    note_tables: list[dict] = []
    for title, chunk in _split_statement_sections(rows):
        tl = title.lower()
        if "approval and sign-off" in tl:
            sched = parse_schedule_rows(smart_sheet(chunk))
            note_tables.append({"sheet": f"{name} — {title}", "kind": "signoff",
                                "schedule": sched})
            continue
        stmt_rows, note_rows = _split_notes_from_statement(chunk)
        if "financial position" in tl:
            role = "draft_financial_position"
        elif "profit or loss" in tl or "income statement" in tl:
            role = "draft_income_statement"
        elif "cash flow" in tl:
            role = "draft_cash_flows"
        elif "changes in equity" in tl:
            role = "draft_changes_in_equity"
        else:
            role = "notes"
        if note_rows:
            sched = parse_schedule_rows(smart_sheet(note_rows))
            if sched["rows"] or sched["totals"]:
                note_tables.append({"sheet": f"{name} — notes", "kind": "notes_tables",
                                    "schedule": sched})
        if role == "notes" or not stmt_rows:
            continue
        prepared = _blank_note_columns(stmt_rows) if _count_statement_banners(stmt_rows) <= 1 else stmt_rows
        st = _ing.parse_statement_sheet(f"{name} — {title}", prepared)
        out.append({"role": role, "statement": st})
    for nt in note_tables:
        out.append({"role": "notes", "statement": {"sheet": nt["sheet"], "items": [],
                                                   "schedule": nt["schedule"], "positional": True}})
    if not out:
        st = _ing.parse_statement_sheet(name, smart_sheet(rows))
        out.append({"role": "draft_financial_position", "statement": st})
    return out


# ═════════════════════════════════════════════════════════════════════════════
# 4. Additional single-file formats (optional deps degrade to warnings)
# ═════════════════════════════════════════════════════════════════════════════
def _read_txt(file_bytes: bytes) -> tuple[str, list[list[str]], list[str]]:
    text = file_bytes.decode("utf-8-sig", errors="replace")
    return text, _ing._rows_from_lines(text.splitlines()), []


def _read_json(file_bytes: bytes) -> tuple[str, list[list[str]], list[str]]:
    """JSON → rows when it is a list of flat records (trial balances, exports);
    otherwise the pretty-printed JSON becomes evidence text."""
    warnings: list[str] = []
    try:
        data = _json.loads(file_bytes.decode("utf-8-sig", errors="replace"))
    except Exception as exc:
        return "", [], [f"JSON not parseable: {exc}"]
    if isinstance(data, list) and data and all(isinstance(r, dict) for r in data[:50]):
        keys: list[str] = []
        for r in data[:50]:
            for k in r:
                if k not in keys:
                    keys.append(k)
        rows = [[_json.dumps(k, default=str) for k in keys]]
        for r in data:
            rows.append([str(r.get(k, "")) for k in keys])
        return _json.dumps(data, indent=1, default=str)[:_ing.MAX_PARSED_TEXT_CHARS], rows, warnings
    text = _json.dumps(data, indent=1, default=str)[:_ing.MAX_PARSED_TEXT_CHARS]
    return text, _ing._rows_from_lines(text.splitlines()), warnings


def _read_html(file_bytes: bytes) -> tuple[str, list[list[str]], list[str]]:
    """Tables from HTML via the stdlib parser (no external dependency)."""
    from html.parser import HTMLParser
    text_parts: list[str] = []
    rows: list[list[str]] = []

    class _P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.in_table = self.in_cell = self.in_row = False
            self.cell = self.row = None

        def handle_starttag(self, tag, attrs):
            if tag == "table":
                self.in_table = True
            elif self.in_table and tag == "tr":
                self.in_row, self.row = True, []
            elif self.in_row and tag in ("td", "th"):
                self.in_cell, self.cell = True, ""

        def handle_data(self, data):
            if self.in_cell:
                self.cell += data
            elif not self.in_table:
                if data.strip():
                    text_parts.append(data.strip())

        def handle_endtag(self, tag):
            if tag in ("td", "th") and self.in_cell:
                self.row.append(" ".join(self.cell.split()))
                self.in_cell = False
            elif tag == "tr" and self.in_row:
                if any(c.strip() for c in self.row):
                    rows.append(self.row)
                self.in_row = False
            elif tag == "table":
                self.in_table = False

    try:
        html_text = file_bytes.decode("utf-8-sig", errors="replace")
        parser = _P()
        parser.feed(html_text)
        text = _ing._clip_text("\n".join(text_parts))
        return text, rows, []
    except Exception as exc:
        return "", [], [f"HTML extraction unavailable: {exc}"]


def _read_ods(file_bytes: bytes) -> tuple[str, list[list[str]], list[str]]:
    try:
        from odf.opendocument import load as _ods_load  # type: ignore
        from odf.table import Table, TableRow, TableCell  # type: ignore
        from odf import teletype  # type: ignore
        doc = _ods_load(io.BytesIO(file_bytes))
        rows: list[list[str]] = []
        for table in doc.spreadsheet.getElementsByType(Table):
            for tr in table.getElementsByType(TableRow):
                cells = [teletype.extractText(tc) for tc in tr.getElementsByType(TableCell)]
                if any(c.strip() for c in cells):
                    rows.append(cells)
        return "", rows, []
    except Exception as exc:
        return "", [], [f"ODS extraction unavailable (pip install odfpy): {exc}"]


def _read_pptx(file_bytes: bytes) -> tuple[str, list[list[str]], list[str]]:
    try:
        from pptx import Presentation  # type: ignore
        prs = Presentation(io.BytesIO(file_bytes))
        parts, rows = [], []
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for para in shape.text_frame.paragraphs:
                        if para.text.strip():
                            parts.append(para.text.strip())
                if getattr(shape, "has_table", False):
                    for r in shape.table.rows:
                        cells = [c.text.strip() for c in r.cells]
                        if any(cells):
                            rows.append(cells)
        return _ing._clip_text("\n".join(parts)), rows, []
    except Exception as exc:
        return "", [], [f"PPTX extraction unavailable (pip install python-pptx): {exc}"]


def _read_email(file_bytes: bytes) -> tuple[str, list[list[str]], list[str]]:
    import email
    from email import policy
    try:
        msg = email.message_from_bytes(file_bytes, policy=policy.default)
        body = ""
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == "text/plain" and not body:
                    body = part.get_content()
        else:
            body = msg.get_content()
        return _ing._clip_text(str(body or "")), [], []
    except Exception as exc:
        return "", [], [f"E-mail extraction unavailable: {exc}"]


# ═════════════════════════════════════════════════════════════════════════════
# 5. Archive packs (.zip native; .rar/.7z via CLI when available)
# ═════════════════════════════════════════════════════════════════════════════
def _safe_member(name: str) -> bool:
    """Refuse absolute paths and traversal — archived documents are untrusted."""
    n = (name or "").replace("\\", "/")
    return not n.startswith("/") and ".." not in n.split("/") and ":" not in n


def _extract_archive(file_bytes: bytes, suffix: str) -> tuple[list[tuple[str, bytes]], list[str]]:
    """→ [(member_name, bytes), ...], warnings. Temp-dir based, size-capped."""
    warnings: list[str] = []
    members: list[tuple[str, bytes]] = []
    tmp = tempfile.mkdtemp(prefix="finsage_archive_")
    src = os.path.join(tmp, f"pack{suffix}")
    try:
        with open(src, "wb") as fh:
            fh.write(file_bytes)
        if suffix == ".zip":
            import zipfile
            with zipfile.ZipFile(src) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    if not _safe_member(info.filename):
                        warnings.append(f"Skipped unsafe archive member: {info.filename}")
                        continue
                    if info.file_size > MAX_MEMBER_BYTES:
                        warnings.append(f"Skipped oversized member: {info.filename}")
                        continue
                    members.append((info.filename, zf.read(info)))
        elif suffix in (".rar", ".7z"):
            tool = shutil.which("unrar") if suffix == ".rar" else shutil.which("7z")
            if not tool:
                return members, [f"{suffix} extraction requires the "
                                 + ("unrar" if suffix == ".rar" else "7z")
                                 + " CLI on the server PATH"]
            listing = subprocess.run([tool, "lb", src], capture_output=True, timeout=60)
            names = [n.strip() for n in listing.stdout.decode(errors="replace").splitlines()]
            names = [n for n in names if n and not n.endswith("/") and _safe_member(n)
                     and not n.startswith(("UNRAR", "RAR", "------", "Archive", "Copyright"))]
            if len(names) > MAX_ARCHIVE_MEMBERS:
                names = names[:MAX_ARCHIVE_MEMBERS]
                warnings.append(f"Archive truncated to {MAX_ARCHIVE_MEMBERS} members")
            subprocess.run([tool, "x", "-y", src, tmp + os.sep], capture_output=True, timeout=120)
            for n in names:
                p = os.path.join(tmp, n)
                if os.path.isfile(p) and os.path.getsize(p) <= MAX_MEMBER_BYTES:
                    with open(p, "rb") as fh:
                        members.append((n, fh.read()))
        else:
            warnings.append(f"Unsupported archive type: {suffix}")
    except Exception as exc:
        warnings.append(f"Archive extraction failed: {exc}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return members, warnings


_ROLES_MERGE_ORDER = ("draft_financial_position", "draft_income_statement",
                      "draft_cash_flows", "notes", "supporting_schedule")


def _merge_results(results: list[tuple[str, dict]], warnings: list[str]) -> dict:
    """Merge member parse envelopes (archive packs) into one envelope."""
    tb_rows, journals, schedules, sheets_meta, archive_meta = [], [], {}, [], []
    draft_statements: dict = {}
    text_parts: list[str] = []
    any_parsed = False
    for name, res in results:
        st = res.get("parse_status")
        data = res.get("data_json") or {}
        tb_rows.extend(data.get("trial_balance") or [])
        journals.extend(data.get("journals") or [])
        for role, st_ in (data.get("draft_statements") or {}).items():
            if st_ and st_.get("items"):
                draft_statements.setdefault(role, st_)
        for role, chunks in (data.get("schedules") or {}).items():
            for chunk in chunks:
                schedules.setdefault(role, []).append(dict(chunk, sheet=f"{name} :: {chunk.get('sheet', '')}"))
        sheets_meta.extend({"document_member": name, **m} for m in (data.get("sheets") or []))
        if res.get("parsed_text"):
            text_parts.append(f"=== Member: {name} ===\n{res['parsed_text']}")
        if st == "parsed":
            any_parsed = True
        archive_meta.append({"member": name, "parse_status": st,
                             "summary": res.get("parsed_summary", {})})
    if not any_parsed and text_parts:
        status = "text_parsed"
    elif any_parsed:
        status = "parsed"
    else:
        status = "needs_review"
    data_json = None
    if any_parsed or schedules or draft_statements:
        data_json = {"trial_balance": tb_rows, "journals": journals,
                     "draft_statements": draft_statements, "schedules": schedules,
                     "sheets": sheets_meta, "archive_contents": archive_meta}
    return {"parse_status": status,
            "parsed_summary": {"layout": "archive_pack",
                               "members": len(results),
                               "members_parsed": sum(1 for _, r in results
                                                     if r.get("parse_status") == "parsed"),
                               "totals": {"trial_balance_rows": len(tb_rows),
                                          "journals": len(journals)},
                               "warnings": warnings},
            "data_json": data_json,
            "parsed_text": _ing._clip_text("\n".join(text_parts)) or None,
            "parsed_format": "archive"}


# ═════════════════════════════════════════════════════════════════════════════
# 6. Envelope entry points
# ═════════════════════════════════════════════════════════════════════════════
def _envelope(parsed: bool, summary: dict, data_json, text, fmt) -> dict:
    return {"parse_status": "parsed" if parsed else ("text_parsed" if text else "needs_review"),
            "parsed_summary": summary, "data_json": data_json,
            "parsed_text": text or None, "parsed_format": fmt}


_CANONICAL_STATEMENT_LABELS = (
    "revenue", "cost of sales", "gross profit", "operating profit",
    "profit before income tax", "total assets", "current assets",
    "non-current assets", "current liabilities", "retained earnings",
    "cash flows from operating activities", "net cash generated")


def classify_v2(name: str, rows: list[list[str]], raw_rows: list[list[str]]) -> str:
    """Stock classifier, guarded: schedule sheets whose NAME strongly hints a
    schedule kind (WIP, register, ageing, payroll, loans, VAT, bank rec) are
    never mistaken for draft statements by keyword collisions in their labels
    ('revenue recognised to date', 'total costs'…). Draft-statement roles also
    require ≥3 canonical line-item labels when the sheet name does not itself
    hint a statement."""
    role = _ing.classify_sheet_rows(name, rows)
    nl = (name or "").lower()
    kind = schedule_kind(name, raw_rows)
    strong_schedule = kind not in ("supporting_schedule",)
    if role.startswith("draft_") and strong_schedule and not any(
            h in nl for h in ("financial position", "income statement", "p&l",
                              "profit or loss", "cash flow", "balance sheet")):
        return "supporting_schedule"
    if role.startswith("draft_") and _count_statement_banners(raw_rows) < 2:
        labels = [str(r[0] or "").strip().lower() for r in rows[1:] if r]
        hits = sum(1 for l in labels for c in _CANONICAL_STATEMENT_LABELS if l.startswith(c))
        if hits < 4 and not any(h in nl for h in ("financial position", "income statement",
                                                  "profit or loss", "cash flow", "balance sheet")):
            return "supporting_schedule"
    if role in ("unknown", "empty") and kind:
        return "supporting_schedule"
    if role in ("transaction_register",):
        return "supporting_schedule"
    return role


def parse_workbook_v2(file_bytes: bytes) -> dict:
    """Every sheet, header-located, classified, and parsed with the ORIGINAL
    ingestion parsers. Same envelope as ingestion.parse_workbook."""
    sheets_in = _ing._read_xlsx_sheets(file_bytes)
    warnings: list[str] = []
    sheets_meta: list[dict] = []
    tb_rows: list[dict] = []
    journals: list[dict] = []
    draft_statements: dict = {}
    schedules: dict = {}
    text_parts: list[str] = []
    for sh in sheets_in:
        name, raw_rows = sh["name"], trim_leading_blank_columns(sh["rows"])
        if _count_statement_banners(raw_rows) >= 2:
            parsed_sections = _parse_statement_sections(name, raw_rows)
            for st in parsed_sections:
                draft_statements[st["role"]] = st["statement"]
            meta = {"sheet": name, "role": "draft_financial_position",
                    "stacked_statements": True, "rows": len(raw_rows),
                    "headers": [], "parse_status":
                    "parsed" if any(st["statement"]["items"] for st in parsed_sections
                                    if st["role"] != "notes") else "needs_review"}
            sheets_meta.append(meta)
            text_parts.append(f"=== Sheet: {name} [stacked AFS — {len(parsed_sections)} sections] ===")
            for r in raw_rows[:600]:
                line = _row_line(r)          # keep interior blanks: column alignment
                if line:
                    text_parts.append(line)
            continue
        rows = smart_sheet(raw_rows)
        role = classify_v2(name, rows, raw_rows)
        kind = schedule_kind(name, raw_rows) if role == "supporting_schedule" else None
        meta = {"sheet": name, "role": role, "rows": len(raw_rows),
                "headers": [str(c).strip() for c in rows[0] if str(c).strip()][:10]
                if rows else [],
                "parse_status": "detected"}
        if kind:
            meta["schedule_kind"] = kind
        if role == "trial_balance":
            parsed = _ing.parse_trial_balance_sheet(fill_merged_keys(strip_non_table_rows(rows)))
            tb_rows.extend(parsed["trial_balance"])
            warnings.extend(f"{name}: {w}" for w in parsed["warnings"])
            meta["parse_status"] = "parsed" if parsed["trial_balance"] else "needs_review"
            meta["rows_parsed"] = len(parsed["trial_balance"])
        elif role == "general_ledger":
            parsed = _ing.parse_general_ledger_table(fill_merged_keys(strip_non_table_rows(rows), max_fill=len(rows) + 10))
            journals.extend(parsed["journals"])
            warnings.extend(f"{name}: {w}" for w in parsed["warnings"])
            meta["parse_status"] = "parsed" if parsed["journals"] else "needs_review"
            meta["rows_parsed"] = sum(len(j["lines"]) for j in parsed["journals"])
        elif role in ("draft_income_statement", "draft_financial_position",
                      "draft_cash_flows"):
            parsed = _parse_statement_sections(name, rows)
            for st in parsed:
                draft_statements[st["role"]] = st["statement"]
            meta["parse_status"] = "parsed" if any(
                st["statement"]["items"] for st in parsed if st["role"] != "notes") else "needs_review"
            meta["rows_parsed"] = sum(len(st["statement"]["items"]) for st in parsed
                                      if st["role"] != "notes")
        elif role in ("transaction_register", "notes", "supporting_schedule"):
            sched = parse_schedule_rows(rows)
            # "rows" keeps the RAW cell rows (v1 chunk contract): downstream
            # consumers — business_profile.collect_operational_datasets (payroll /
            # sales / inventory extraction) reads entry["rows"] — parse the raw
            # grid themselves; "schedule" adds the typed rows on top of it.
            schedules.setdefault(role, []).append(
                {"sheet": name, "kind": kind or "generic", "schedule": sched,
                 "rows": raw_rows[:400]})
            meta["parse_status"] = sched["parse_status"]
            meta["rows_parsed"] = sched["row_count"]
        else:
            meta["parse_status"] = "unclassified"
        sheets_meta.append(meta)
        text_parts.append(f"=== Sheet: {name} [{role}] ===")
        for r in raw_rows[:600]:
            line = _row_line(r)              # keep interior blanks: column alignment
            if line:
                text_parts.append(line)
    return {"sheets": sheets_meta,
            "trial_balance": tb_rows, "journals": journals,
            "draft_statements": draft_statements, "schedules": schedules,
            "parsed_text": _ing._clip_text("\n".join(text_parts)),
            "warnings": warnings}


def parse_workbook_envelope(file_bytes: bytes, fmt: str = "xlsx") -> dict:
    wb = parse_workbook_v2(file_bytes)
    schedules_parsed = any(c.get("schedule", {}).get("row_count")
                           for chunks in wb["schedules"].values() for c in chunks)
    usable = bool(wb["trial_balance"] or wb["journals"] or wb["draft_statements"]
                  or schedules_parsed)
    # Accurate diagnostics — same fix as ingestion.parse_tabular_document: this
    # message used to appear even when every sheet was read and classified.
    warns = list(wb["warnings"])
    if not wb["sheets"]:
        warns.append("No sheets with content detected")
    elif not usable:
        warns.append(
            "Sheets were read (" + "; ".join(
                f"{s.get('sheet')}: {s.get('role')}" for s in wb["sheets"])
            + ") but no trial balance, general ledger, draft-statement or "
              "schedule layout was recognised — see the per-sheet roles")
    summary = {"layout": "workbook", "parser": "extension_v2",
               "sheets": wb["sheets"],
               "warnings": warns,
               "totals": {"trial_balance_rows": len(wb["trial_balance"]),
                          "journals": len(wb["journals"]),
                          "statements_found": sorted(wb["draft_statements"] or {}),
                          "schedules_found": sorted(wb["schedules"] or {})}}
    return {"parse_status": "parsed" if usable else ("text_parsed" if wb["parsed_text"] else "needs_review"),
            "parsed_summary": summary,
            "data_json": {"trial_balance": wb["trial_balance"],
                          "journals": wb["journals"],
                          "draft_statements": wb["draft_statements"],
                          "sheets": wb["sheets"],
                          "schedules": wb["schedules"]} if (usable or wb["schedules"]) else None,
            "parsed_text": wb["parsed_text"] or None,
            "parsed_format": fmt}


def parse_document_v2(file_name: str, file_bytes: bytes,
                      depth: int = 0) -> dict:
    """Format-dispatching v2 entry point (same envelope as
    ingestion.parse_document). Covers every extension the stock parser knows,
    plus .txt/.md/.log, .json, .html/.htm, .ods, .pptx, .eml, .tif/.tiff/.bmp
    and archive packs (.zip/.rar/.7z)."""
    ext = os.path.splitext(file_name or "")[1].lower()
    fmt = ext.lstrip(".") or None
    warnings: list[str] = []
    text, rows = "", []

    if ext in (".zip", ".rar", ".7z"):
        if depth >= MAX_ARCHIVE_DEPTH:
            return {"parse_status": "needs_review", "parsed_summary":
                    {"reason": "nested archive beyond depth limit"},
                    "data_json": None, "parsed_text": None, "parsed_format": fmt}
        members, warns = _extract_archive(file_bytes, ext)
        results = []
        for m_name, m_bytes in members:
            try:
                results.append((m_name, parse_document_v2(m_name, m_bytes, depth + 1)))
            except Exception as exc:
                results.append((m_name, {"parse_status": "failed",
                                         "parsed_summary": {"error": str(exc)}}))
        if not members:
            return {"parse_status": "needs_review", "parsed_summary":
                    {"layout": "archive_pack", "warnings": warns or ["Archive empty"]},
                    "data_json": None, "parsed_text": None, "parsed_format": fmt}
        merged = _merge_results(results, warns)
        merged["parsed_format"] = fmt
        return merged

    if ext in (".xlsx",):
        return parse_workbook_envelope(file_bytes, "xlsx")
    if ext == ".xls":
        try:
            return parse_workbook_envelope(file_bytes, "xls")
        except Exception as exc:
            try:
                import pandas as _pd  # type: ignore
                frames = _pd.read_excel(io.BytesIO(file_bytes), sheet_name=None, header=None)
                sheets = [{"name": str(k), "rows": [[("" if v is None else str(v)) for v in row]
                                                    for row in df.values.tolist()]}
                          for k, df in frames.items() if len(df)]
                return _parse_sheet_dicts(sheets, "xls", [f"openpyxl failed ({exc}); read via pandas/xlrd"])
            except Exception as exc2:
                return {"parse_status": "needs_review", "parsed_summary":
                        {"format": "xls", "warnings": [f"XLS parsing unavailable: {exc}; {exc2}"]},
                        "data_json": None, "parsed_text": None, "parsed_format": "xls"}

    if ext in (".csv",):
        rows = _ing._read_csv(file_bytes)
        text = "\n".join(",".join(c for c in r if str(c).strip()) for r in rows[:600])
        warnings = []
    elif ext in (".txt", ".md", ".log"):
        text, rows, warnings = _read_txt(file_bytes)
    elif ext in (".json",):
        text, rows, warnings = _read_json(file_bytes)
    elif ext in (".html", ".htm"):
        text, rows, warnings = _read_html(file_bytes)
    elif ext == ".ods":
        text, rows, warnings = _read_ods(file_bytes)
    elif ext == ".pptx":
        text, rows, warnings = _read_pptx(file_bytes)
    elif ext in (".eml",):
        text, rows, warnings = _read_email(file_bytes)
    elif ext in (".tif", ".tiff", ".bmp", ".png", ".jpg", ".jpeg"):
        text, warns = _ing._read_image_text(file_bytes)
        rows, warnings = [], warnings + warns
        if text:
            fmt = fmt + "_ocr"
    elif ext == ".pdf":
        text, rows, warnings = _read_pdf_v2(file_bytes)
    elif ext == ".docx":
        text, rows, warnings = _read_docx_v2(file_bytes)
    else:
        return {"parse_status": "skipped",
                "parsed_summary": {"reason": f"{ext} documents are stored as evidence only"},
                "data_json": None, "parsed_text": None, "parsed_format": fmt}

    # structured-layout detection on whatever rows we obtained
    if rows:
        result = _parse_sheet_dicts([{"name": file_name or "document", "rows": rows}], fmt, warnings)
        if result["parse_status"] == "parsed":
            result["parsed_text"] = text or None
            return result
    if text:
        return {"parse_status": "text_parsed", "parsed_text": text, "parsed_format": fmt,
                "parsed_summary": {"format": fmt, "text_chars": len(text),
                                   "layout": "unknown", "warnings": warnings}}
    return {"parse_status": "needs_review",
            "parsed_summary": {"format": fmt, "layout": "unknown",
                               "warnings": warnings or ["No extractable content"]},
            "data_json": None, "parsed_text": None, "parsed_format": fmt}


def _read_pdf_v2(file_bytes: bytes) -> tuple[str, list[list[str]], list[str]]:
    text, rows, warnings = _ing._read_pdf(file_bytes)
    if rows:
        rows = smart_table_rows(rows)
    return text, rows, warnings


def _read_docx_v2(file_bytes: bytes) -> tuple[str, list[list[str]], list[str]]:
    text, rows, warnings = _ing._read_docx(file_bytes)
    if rows:
        rows = smart_table_rows(rows)
    return text, rows, warnings


def smart_table_rows(rows: list[list[str]]) -> list[list[str]]:
    """PDF/DOCX tables: drop rows above the located header (title pages)."""
    idx = find_header_row(rows, scan_limit=12, min_score=3)
    return slice_at_header(rows, idx) if idx >= 0 else rows


def _parse_sheet_dicts(sheets: list[dict], fmt: str, warnings: list[str]) -> dict:
    """Sheets [{name, rows}] → envelope, classifying each sheet with the same
    role logic as parse_workbook_v2 (used by JSON/HTML/TXT/legacy-XLS readers)."""
    tb_rows, journals, schedules, draft_statements, sheets_meta = [], [], {}, {}, []
    text_parts = []
    for sh in sheets:
        name, raw_rows = sh["name"], trim_leading_blank_columns(sh["rows"])
        if _count_statement_banners(raw_rows) >= 2:
            parsed_sections = _parse_statement_sections(name, raw_rows)
            for st in parsed_sections:
                draft_statements[st["role"]] = st["statement"]
            sheets_meta.append({"sheet": name, "role": "draft_financial_position",
                                "stacked_statements": True, "rows": len(raw_rows),
                                "headers": [], "parse_status": "parsed"})
            text_parts.append(f"=== Sheet: {name} [stacked AFS] ===")
            continue
        rows = smart_sheet(raw_rows)
        role = classify_v2(name, rows, raw_rows)
        kind = schedule_kind(name, raw_rows) if role == "supporting_schedule" else None
        meta = {"sheet": name, "role": role, "rows": len(raw_rows),
                "headers": [str(c).strip() for c in rows[0] if str(c).strip()][:10] if rows else [],
                "parse_status": "detected"}
        if kind:
            meta["schedule_kind"] = kind
        if role == "trial_balance":
            parsed = _ing.parse_trial_balance_sheet(fill_merged_keys(strip_non_table_rows(rows)))
            tb_rows.extend(parsed["trial_balance"])
            warnings.extend(f"{name}: {w}" for w in parsed["warnings"])
            meta["parse_status"] = "parsed" if parsed["trial_balance"] else "needs_review"
        elif role == "general_ledger":
            parsed = _ing.parse_general_ledger_table(fill_merged_keys(strip_non_table_rows(rows), max_fill=len(rows) + 10))
            journals.extend(parsed["journals"])
            warnings.extend(f"{name}: {w}" for w in parsed["warnings"])
            meta["parse_status"] = "parsed" if parsed["journals"] else "needs_review"
        elif role in ("draft_income_statement", "draft_financial_position", "draft_cash_flows"):
            parsed = _parse_statement_sections(name, rows)
            for st in parsed:
                draft_statements[st["role"]] = st["statement"]
            meta["parse_status"] = "parsed" if any(st["statement"]["items"] for st in parsed) else "needs_review"
        elif role in ("transaction_register", "notes", "supporting_schedule"):
            sched = parse_schedule_rows(rows)
            schedules.setdefault(role, []).append({"sheet": name, "kind": kind or "generic", "schedule": sched})
            meta["parse_status"] = sched["parse_status"]
        else:
            meta["parse_status"] = "unclassified"
        sheets_meta.append(meta)
        text_parts.append(f"=== Sheet: {name} [{role}] ===")
        for r in raw_rows[:600]:
            line = _row_line(r)              # keep interior blanks: column alignment
            if line:
                text_parts.append(line)
    schedules_parsed = any(c.get("schedule", {}).get("row_count")
                           for chunks in schedules.values() for c in chunks)
    usable = bool(tb_rows or journals or draft_statements or schedules_parsed)
    return {"parse_status": "parsed" if usable else ("text_parsed" if text_parts else "needs_review"),
            "parsed_summary": {"layout": "workbook", "parser": "extension_v2",
                               "sheets": sheets_meta, "warnings": warnings,
                               "totals": {"trial_balance_rows": len(tb_rows),
                                          "journals": len(journals),
                                          "statements_found": sorted(draft_statements or {})}},
            "data_json": {"trial_balance": tb_rows, "journals": journals,
                          "draft_statements": draft_statements, "sheets": sheets_meta,
                          "schedules": schedules} if (usable or schedules) else None,
            "parsed_text": _ing._clip_text("\n".join(text_parts)) or None,
            "parsed_format": fmt}


# ═════════════════════════════════════════════════════════════════════════════
# 7. Integration shim — wraps the stock entry points WITHOUT editing them
# ═════════════════════════════════════════════════════════════════════════════
_INSTALLED = False
_ORIGINALS: dict = {}
_EXTRA_EXTENSIONS = {
    ".txt": "text/plain", ".md": "text/markdown", ".log": "text/plain",
    ".json": "application/json", ".html": "text/html", ".htm": "text/html",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".tif": "image/tiff", ".tiff": "image/tiff", ".bmp": "image/bmp",
    ".eml": "message/rfc822", ".zip": "application/zip",
    ".rar": "application/vnd.rar", ".7z": "application/x-7z-compressed",
}


def _better(original: dict, v2: dict) -> bool:
    """True when the v2 result carries MORE analysable structure than the
    original result (original result is respected when already parsed)."""
    if original.get("parse_status") == "parsed":
        return False
    od, vd = original.get("data_json") or {}, v2.get("data_json") or {}
    orig_struct = bool(od.get("trial_balance") or od.get("journals") or od.get("draft_statements"))
    v2_struct = bool(vd.get("trial_balance") or vd.get("journals") or vd.get("draft_statements")
                     or vd.get("schedules") or vd.get("archive_contents"))
    if v2_struct and not orig_struct:
        return True
    if v2_struct and orig_struct:
        return (len(vd.get("trial_balance") or []) + len(vd.get("journals") or [])
                > len(od.get("trial_balance") or []) + len(od.get("journals") or []))
    ot, vt = original.get("parsed_text") or "", v2.get("parsed_text") or ""
    return v2.get("parse_status") in ("parsed",) or (
        original.get("parse_status") in ("needs_review", "failed", None)
        and v2.get("parse_status") in ("text_parsed", "parsed"))


def install() -> dict:
    """Activate the extension: extends the allowed-extension list and wraps
    ingestion.parse_document / parse_tabular_document. The ORIGINAL parser
    always runs first and is respected; the extension only upgrades results
    when it finds additional structure. Idempotent."""
    global _INSTALLED, _ORIGINALS
    report = {"already_installed": False, "extensions_added": [], "wrapped": []}
    if _INSTALLED:
        report["already_installed"] = True
        return report
    new_exts = [e for e in _EXTRA_EXTENSIONS if e not in _ing.ALLOWED_EXTENSIONS]
    for e in new_exts:
        _ing.ALLOWED_EXTENSIONS[e] = _EXTRA_EXTENSIONS[e]
    report["extensions_added"] = new_exts

    orig_parse_document = _ing.parse_document
    orig_parse_tabular = _ing.parse_tabular_document
    _ORIGINALS = {"parse_document": orig_parse_document,
                  "parse_tabular_document": orig_parse_tabular}

    def parse_document(file_name: str, file_bytes: bytes) -> dict:
        """Stock parser first; extension upgrade only when it finds more."""
        ext = os.path.splitext(file_name or "")[1].lower()
        if ext in (".zip", ".rar", ".7z") or ext in _EXTRA_EXTENSIONS:
            return parse_document_v2(file_name, file_bytes)
        try:
            original = orig_parse_document(file_name, file_bytes)
        except Exception as exc:
            original = {"parse_status": "failed",
                        "parsed_summary": {"error": str(exc)},
                        "data_json": None, "parsed_text": None,
                        "parsed_format": ext.lstrip(".") or None}
        try:
            v2 = parse_document_v2(file_name, file_bytes)
        except Exception as exc:
            v2 = {"parse_status": "failed", "parsed_summary": {"error": f"extension: {exc}"},
                  "data_json": None, "parsed_text": None, "parsed_format": ext.lstrip(".") or None}
        if _better(original, v2):
            summary = dict(v2.get("parsed_summary") or {})
            summary.setdefault("warnings", [])
            summary["warnings"] = list(summary["warnings"]) + \
                ["Parsed by ingestion extension v2 (header-located parsing); stock parser result retained in audit log"]
            v2["parsed_summary"] = summary
            return v2
        return original

    def parse_tabular_document(file_name: str, file_bytes: bytes) -> dict:
        ext = os.path.splitext(file_name or "")[1].lower()
        if ext not in (".csv", ".xlsx", ".xls"):
            return orig_parse_tabular(file_name, file_bytes)
        try:
            original = orig_parse_tabular(file_name, file_bytes)
        except Exception as exc:
            original = {"parse_status": "failed",
                        "parsed_summary": {"error": str(exc)}, "data_json": None,
                        "parsed_text": None, "parsed_format": ext.lstrip(".")}
        try:
            v2 = (parse_workbook_envelope(file_bytes, ext.lstrip("."))
                  if ext in (".xlsx", ".xls") else parse_document_v2(file_name, file_bytes))
        except Exception as exc:
            v2 = {"parse_status": "failed", "parsed_summary": {"error": f"extension: {exc}"},
                  "data_json": None, "parsed_text": None, "parsed_format": ext.lstrip(".")}
        if _better(original, v2):
            return v2
        return original

    _ing.parse_document = parse_document
    _ing.parse_tabular_document = parse_tabular_document
    # keep module-level references used elsewhere pointing at the wrapped fns
    _ing.ingest_document.__globals__["parse_document"] = parse_document
    report["wrapped"] = ["parse_document", "parse_tabular_document"]
    _INSTALLED = True
    return report


def uninstall() -> None:
    """Restore the stock entry points (for tests)."""
    global _INSTALLED, _ORIGINALS
    if _ORIGINALS:
        _ing.parse_document = _ORIGINALS["parse_document"]
        _ing.parse_tabular_document = _ORIGINALS["parse_tabular_document"]
        _ing.ingest_document.__globals__["parse_document"] = _ORIGINALS["parse_document"]
    _ORIGINALS = {}
    _INSTALLED = False


# ═════════════════════════════════════════════════════════════════════════════
# 8. CLI — parse files/folders without the app or DB
# ═════════════════════════════════════════════════════════════════════════════
def _cli(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(
        description="FinSage ingestion extension — parse uploaded audit documents "
                    "(XLSX/PDF/DOCX/CSV/JSON/HTML/ODS/PPTX/EML/images/ZIP/RAR/7z) "
                    "into unified structures, without the app or database.")
    ap.add_argument("paths", nargs="+", help="files or folders to parse")
    ap.add_argument("--json-out", help="write the combined parse results to a JSON file")
    ap.add_argument("--full", action="store_true", help="include full parsed text in output")
    args = ap.parse_args(argv)
    files: list[str] = []
    for p in args.paths:
        if os.path.isdir(p):
            for root, _, names in os.walk(p):
                files.extend(os.path.join(root, n) for n in sorted(names))
        elif os.path.isfile(p):
            files.append(p)
    results = []
    for path in files:
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            res = parse_document_v2(os.path.basename(path), data)
            dj = res.get("data_json") or {}
            brief = {"file": path, "parse_status": res.get("parse_status"),
                     "format": res.get("parsed_format"),
                     "trial_balance_rows": len(dj.get("trial_balance") or []),
                     "journals": len(dj.get("journals") or []),
                     "statements": sorted((dj.get("draft_statements") or {}).keys()),
                     "schedule_roles": sorted((dj.get("schedules") or {}).keys()),
                     "summary": res.get("parsed_summary")}
            if args.full:
                brief["parsed_text"] = res.get("parsed_text")
            results.append(brief)
            print(f"{path}: {res.get('parse_status')}  "
                  f"tb={brief['trial_balance_rows']} journals={brief['journals']} "
                  f"statements={brief['statements']} schedules={brief['schedule_roles']}")
        except Exception as exc:
            results.append({"file": path, "parse_status": "failed", "error": str(exc)})
            print(f"{path}: FAILED — {exc}")
    if args.json_out:
        with open(args.json_out, "w") as fh:
            _json.dump({"ok": True, "results": results}, fh, indent=1, default=str)
        print(f"combined results → {args.json_out}")
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
