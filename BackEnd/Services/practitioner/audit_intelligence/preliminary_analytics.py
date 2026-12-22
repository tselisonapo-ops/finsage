"""Preliminary analytics (ISA 520) for document-only engagements.

Non-integrated clients have no trial-balance / general-ledger feed in Finsage —
their financial information arrives as UPLOADED DOCUMENTS (draft financial
statements with comparatives, PDF/DOCX/TXT). Until now the analysis engine ran
no financial analysis for these engagements: external-mode datasets carry no
trial balance, so only the non-financial keyword scan (GC-01) ever produced
findings.

This module closes that gap, deterministically and evidence-linked:

  1. EXTRACT   — parse the current-period and comparative figures out of the
                 uploaded documents' extracted text (label synonym matching,
                 two-column layout, current-period-first presentation).
  2. ANALYSE   — the pre-audit analysis the auditor performs before fieldwork:
                 ISA 520 preliminary analytics over the extracted figures
                 (horizontal movements materiality- AND percentage-significant,
                 common-size shifts, relationship consistency checks —
                 receivables vs revenue, inventory vs cost of sales, payables
                 vs cost of sales — ratio movements covering margins, liquidity,
                 gearing, interest cover, working-capital days, plus a balance
                 integrity check), the FINANCIAL half of the ISA 570
                 going-concern assessment (GC-02 — losses, negative working
                 capital, negative equity, strained interest cover, leverage;
                 GC-01 already reports the non-financial half), and a draft-FS
                 package completeness review (PA-05 — required statements,
                 notes, comparatives, going-concern disclosure).
  3. FLAG      — emit findings in the exact audit_ai_findings payload shape
                 (test ids GC-02, PA-01..PA-05) with supporting figures, ISA
                 refs, suggested procedures and alternative explanations, so
                 the existing review workflow (accept → procedures) applies.

Everything is deterministic (rule_based provider, like the rest of the engine).
Text extraction of arbitrary FS layouts is heuristic — every finding states the
extraction basis and the missing-evidence path to a machine-readable TB.
"""

import re
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.analytics.common import (
    finding_payload, make_result, pct,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import (
    class_total, classify_tb, compute_ratio_set,
)

ENGINE_REF = "preliminary_analytics_v1"

# ─────────────────────────────────────────────────────────────────────────────
# Line-item catalogue: (key, section, kind, [label patterns])
# Order matters — specific labels BEFORE generic ones; first match wins.
# ─────────────────────────────────────────────────────────────────────────────
LINE_SPECS = [
    # combined totals that must NOT be captured as plain equity/liabilities
    ("skip", "bs", "skip", [r"^total (equity and liabilities|liabilities and equity)"]),
    # statement of profit or loss
    ("revenue", "pl", "item", [r"^revenue\b", r"^turnover\b", r"^fee income\b", r"^sales\b"]),
    ("cost_of_sales", "pl", "item", [r"^cost of (sales|revenue|services)"]),
    ("gross_profit", "pl", "subtotal", [r"^gross (profit|margin)\b"]),
    ("operating_expenses", "pl", "item", [r"^operating (expenses|costs)\b",
                                          r"^(admin(istration)?|general) (expenses|costs)\b",
                                          r"^other operating (expenses|costs)\b"]),
    ("operating_profit", "pl", "subtotal", [r"^operating profit\b", r"^profit from operations\b"]),
    ("finance_costs", "pl", "item", [r"^finance (costs|expenses|charges)\b", r"^interest expense\b"]),
    ("profit_before_tax", "pl", "subtotal", [r"^profit before (income )?tax\b",
                                             r"^loss before (income )?tax\b"]),
    ("income_tax", "pl", "item", [r"^income tax expense\b", r"^tax(ation)?\b"]),
    ("profit_for_year", "pl", "subtotal", [r"^profit for the (year|period)\b",
                                           r"^loss for the (year|period)\b",
                                           r"^net (profit|income)\b",
                                           # IFRS for SMEs single-statement
                                           # presentation: the bottom line is
                                           # labelled "Profit/(loss) and total
                                           # comprehensive income for the year"
                                           r"^profit (and|&) total comprehensive income\b",
                                           r"^loss (and|&) total comprehensive income\b"]),
    # statement of financial position — assets
    ("ppe", "bs", "item", [r"^property,? plant (and|&) equipment\b", r"^ppe\b",
                           r"^fixed assets\b"]),
    ("intangibles", "bs", "item", [r"^intangible assets?\b", r"^goodwill\b"]),
    ("inventories", "bs", "item", [r"^(inventories|inventory|stock(s| on hand)?)\b",
                                   r"^(contract )?work in progress\b",
                                   r"^(raw |direct )?materials inventory\b"]),
    ("contract_assets", "bs", "item", [r"^contract assets?\b",
                                       r"^unbilled (revenue|work)\b"]),
    ("prepayments", "bs", "item", [r"^(prepayments?|payments in advance)\b"]),
    ("receivables", "bs", "item", [r"^trade (and other )?receivables\b",
                                   r"^(accounts? )?receivable(s)?\b", r"^debtors\b"]),
    ("receivables_allowance", "bs", "item",
     [r"^allowance (for|against) (expected credit losses|doubtful debts|impairment"
      r"|credit losses)\b",
      r"^(less|less:) ?(allowance|provision) (for|against)\b"]),
    ("rou_assets", "bs", "item", [r"^right.?of.?use assets?\b"]),
    ("accum_depreciation", "bs", "item",
     [r"^accumulated (depreciation|amortisation|amortization)\b"]),
    ("cash", "bs", "item", [r"^cash (and cash equivalents|and bank balances|at bank)?\b",
                            r"^bank (balances|accounts?)\b", r"^petty cash\b"]),
    ("total_current_assets", "bs", "subtotal", [r"^total current assets\b"]),
    ("total_assets", "bs", "subtotal", [r"^total assets\b"]),
    # statement of financial position — equity & liabilities
    ("payables", "bs", "item", [r"^trade (and other )?payables\b",
                                r"^(accounts? )?payable(s)?\b", r"^creditors\b",
                                r"^(accrued (expenses|liabilities)|accruals)\b",
                                r"^(vat|paye|gst|sales tax|taxes) payable\b"]),
    ("borrowings", "bs", "item", [r"^(long.?term |short.?term )?(borrowings|loans?|debt)\b",
                                  r"^term (loan|borrowing)s?\b", r"^bank overdraft\b",
                                  r"^(current portion of )?lease liabilities\b",
                                  r"^(current portion of (loan|borrowing)s?)\b"]),
    ("provisions", "bs", "item", [r"^(provisions|contract liabilities|deferred income)\b"]),
    ("total_liabilities", "bs", "subtotal", [r"^total liabilities\b"]),
    ("share_capital", "bs", "item", [r"^(share capital|stated capital|ordinary share capital)\b"]),
    ("retained_earnings", "bs", "item", [r"^(retained (earnings|income|profits)|accumulated (profits|losses))\b"]),
    ("total_equity", "bs", "subtotal", [r"^(total equity|shareholders? (equity|funds)|members'? interest)\b"]),
    # statement of cash flows — going-concern-relevant cash generation
    ("operating_cash_flow", "cf", "item",
     [r"^net cash (from|generated by|used in) operating activities\b"]),
]

# Amount patterns — mutually exclusive so a column gap (any run of whitespace
# between two amounts) can never be swallowed into one token:
#   comma-grouped 48,500,000 · space-grouped 1 234 567 · plain 850 · parenthesised (2 400 000)
# A space only continues a token when followed by EXACTLY 3 digits (thousands).
_NUM_RE = re.compile(
    r"\((?:\d{1,3}(?: \d{3})+|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\)"
    r"|\d{1,3}(?: \d{3})+(?:\.\d+)?"
    r"|\d{1,3}(?:,\d{3})+(?:\.\d+)?"
    r"|\d+(?:\.\d+)?"
)
_YEAR_RANGE = range(1900, 2100)
# core items that make an extraction trustworthy for analytics
CORE_ITEMS = {"revenue", "profit_for_year", "cost_of_sales", "receivables",
              "inventories", "payables", "cash", "borrowings"}


def _to_number(token: str) -> Optional[float]:
    """'(2 400 000)' → -2400000.0 ; '48,500,000' → 48500000.0 ; else None."""
    neg = token.strip().startswith("(") and token.strip().endswith(")")
    s = token.strip("() ").replace(" ", "")
    if not s or s in {".", ","}:
        return None
    try:
        v = float(s.replace(",", ""))
    except ValueError:
        return None
    return -v if neg else v


def _line_numbers(remainder: str) -> list:
    """Numeric columns from the text after a matched label.

    Takes the LAST two plausible amounts (FS layout puts the columns at the
    end of the line), dropping four-digit year tokens and percentages so
    'Revenue (2026: 43,200,000)' and 'GP margin 27.4%' cannot corrupt values.
    """
    vals, years = [], []
    for m in _NUM_RE.finditer(remainder):
        tok = m.group(0)
        after = remainder[m.end():m.end() + 2]
        if after.lstrip().startswith("%"):
            continue  # percentage column, not an amount
        v = _to_number(tok)
        if v is None:
            continue
        # year tokens are only dropped while enough real amounts remain
        if (1900 <= abs(v) < 2100 and abs(v) == int(abs(v))
                and "," not in tok and " " not in tok.strip("()")):
            years.append(v)
            continue
        vals.append(v)
    if not vals and years:
        vals = years
    return vals[-2:]


def _match_line(line: str):
    low = line.strip().lower()
    if not low or len(low) > 90:
        return None  # headers/paragraphs are not line items
    for key, section, kind, patterns in LINE_SPECS:
        for pat in patterns:
            m = re.match(pat, low)
            if m:
                return key, section, kind, line.strip()[m.end():]
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Structured workbook statements — multi-sheet audit test packs arrive as XLSX
# with the draft statements in their own sheets (parsed by ingestion into
# data_json.draft_statements). Cell values are unambiguous, so repeated
# components are ACCUMULATED (Cash at bank + Petty cash), unlike the text path
# where the richest occurrence wins.
# ─────────────────────────────────────────────────────────────────────────────
_CREDIT_NORMAL_KEYS = {"payables", "borrowings", "provisions", "share_capital",
                       "retained_earnings", "total_equity", "total_liabilities"}
# the SoFP copy of the profit line (kept for PA-06's identity check, not as an
# equity item — drafts that show profit separately must not double-count equity)
_PROFIT_EQ_LABEL = re.compile(
    r"current year profit|profit for the (year|period)|net (profit|income)"
    r"|loss for the (year|period)")


def _collect_workbook_statements(documents: list) -> tuple:
    """Merge data_json.draft_statements across uploaded workbooks.

    Returns (statements: {role: {current_year, prior_year, items: [...]}} or None,
    sheet_roles: [{document_id, sheet, role, parse_status}])."""
    statements: dict = {}
    sheet_roles: list = []
    for doc in documents or []:
        data = doc.get("data_json") or {}
        doc_id = doc.get("document_id") or doc.get("id")
        for sh in data.get("sheets") or []:
            sheet_roles.append({"document_id": doc_id,
                                "file_name": doc.get("file_name"),
                                **{k: sh.get(k) for k in
                                   ("sheet", "role", "parse_status", "rows")}})
        for role, st in (data.get("draft_statements") or {}).items():
            if not st or not st.get("items"):
                continue
            slot = statements.setdefault(role, {
                "current_year": st.get("current_year"),
                "prior_year": st.get("prior_year"),
                "items": [],
            })
            for it in st.get("items") or []:
                match = next((e for e in slot["items"]
                              if e["label"].lower() == str(it.get("label") or "").lower()
                              and e.get("section") == it.get("section")), None)
                if match:
                    for yr, v in (it.get("values") or {}).items():
                        match["values"][yr] = round((match["values"].get(yr) or 0.0) + v, 2)
                else:
                    slot["items"].append({"label": str(it.get("label") or ""),
                                          "section": it.get("section"),
                                          "values": dict(it.get("values") or {})})
    return (statements or None), sheet_roles


def _statements_to_items(statements: dict, column_order: str = "current_first") -> dict:
    """Convert structured workbook statements into the engine `items` dict.

    Presentation conventions handled (documented in the module docstring):
      * draft income statements keep signed values (expenses negative);
      * SoFP credit sections (liabilities / equity) are flipped to positive
        magnitudes so ratio and going-concern math sees positive liabilities;
      * the SoFP copy of the profit line is captured separately as
        equity_current_year_profit — equity totals must not double-count it,
        but the balance-integrity check needs it for drafts that show profit
        outside retained earnings;
      * rows without section info fall back to sign conventions per class.
    """
    items: dict = {}

    def put(key, label, section, kind, role, cur, pri):
        if cur is None and pri is None:
            return
        prev = items.get(key)
        if prev:
            for col, v in (("current", cur), ("prior", pri)):
                if v is not None:
                    prev[col] = round((prev.get(col) or 0.0) + v, 2)
            return
        items[key] = {"label": label, "section": section, "kind": kind,
                      "source": "workbook_sheet", "source_role": role,
                      "current": cur, "prior": pri}

    for role in ("draft_income_statement", "draft_financial_position", "draft_cash_flows"):
        st = (statements or {}).get(role)
        if not st:
            continue
        cy, py = st.get("current_year"), st.get("prior_year")
        for it in st.get("items") or []:
            low = str(it.get("label") or "").lower()
            vals = it.get("values") or {}
            if cy is not None:
                cur = vals.get(cy)
                pri = vals.get(py) if py is not None else vals.get("prior")
            else:
                cur, pri = vals.get("current"), vals.get("prior")
            if column_order == "prior_first":
                cur, pri = pri, cur
            if role == "draft_cash_flows":
                # only the operating-cash-flow line feeds the analysis; the
                # cash-flow sheet's own cash balances must not pollute the
                # SoFP cash item
                hit_cf = _match_line(low)
                if not hit_cf or hit_cf[0] != "operating_cash_flow":
                    continue
                put("operating_cash_flow", it.get("label"), "cf", "item", role, cur, pri)
                continue
            if role == "draft_financial_position" and _PROFIT_EQ_LABEL.search(low):
                # keep the separate profit line out of equity; record it so the
                # balance check can complete unclosed presentations — its label
                # ('Current year profit') matches no LINE_SPECS pattern, so this
                # check must run BEFORE the label gate
                put("equity_current_year_profit", it.get("label"), it.get("section"),
                    "item", role, cur, pri)
                continue
            hit = _match_line(it.get("label") or "")
            if not hit or hit[0] == "skip":
                continue
            key, section, kind, _rest = hit
            if role == "draft_financial_position":
                sec = str(it.get("section") or "").lower()
                if any(s in sec for s in ("liabilit", "equity")):
                    cur = -cur if cur is not None else None
                    pri = -pri if pri is not None else None
                elif not sec and key in _CREDIT_NORMAL_KEYS:
                    if (cur or 0) < 0:
                        cur = -cur
                    if (pri or 0) < 0:
                        pri = -pri
            put(key, it.get("label"), section, kind, role, cur, pri)
    return _apply_contra_items(items)


def _apply_contra_items(items: dict) -> dict:
    """Contra lines reduce their base item: the draft presents receivables NET
    of the ECL allowance ('stated net of an allowance…'), so the allowance is
    netted into receivables for every downstream analysis."""
    alw = items.pop("receivables_allowance", None)
    if alw and items.get("receivables"):
        for col in ("current", "prior"):
            v = alw.get(col)
            if v is not None:
                base = items["receivables"]
                base[col] = round((base.get(col) or 0.0) - abs(v), 2)
    return items


def parse_financial_statements(documents: list, column_order: str = "current_first") -> dict:
    """Extract current + comparative figures from uploaded documents.

    Two sources, in priority order:
      1. structured workbook sheets (data_json.draft_statements from XLSX test
         packs) — unambiguous cell values, repeated components accumulated;
      2. extracted text lines of PDF/DOCX/TXT ('Label … <current> <prior>',
         IFRS presentation; column_order="prior_first" flips the columns).
    The text pass only fills line items the workbook sheets did not provide.
    """
    items: dict = {}
    sources: list = []
    workbook_statements, sheet_roles = _collect_workbook_statements(documents)
    if workbook_statements:
        items = _statements_to_items(workbook_statements, column_order)
        sources = sorted({str(s.get("document_id")) for s in sheet_roles
                          if s.get("role") in ("draft_income_statement",
                                               "draft_financial_position",
                                               "draft_cash_flows")})
    text_found = False
    for doc in documents or []:
        text = str(doc.get("parsed_text") or "")
        if not text.strip():
            continue
        text_found = True
        doc_id = doc.get("document_id") or doc.get("id")
        name = doc.get("file_name") or f"doc-{doc_id}"
        for line in text.splitlines():
            hit = _match_line(line)
            if not hit or hit[0] == "skip":
                continue
            key, section, kind, remainder = hit
            if key in items:
                continue  # structured workbook data wins over text extraction
            nums = _line_numbers(remainder)
            if not nums:
                continue
            cur, pri = (nums + [None, None])[:2]
            if column_order == "prior_first":
                cur, pri = pri, cur
            prev = items.get(key)
            # keep the richest occurrence (a repeated label with more columns
            # is the statement line; a later single-column hit is likely a note)
            if prev and (prev.get("prior") is not None or len(nums) < 2):
                continue
            items[key] = {"label": line.strip().split(remainder.strip() or "~")[0].strip(),
                          "section": section, "kind": kind,
                          "current": cur, "prior": pri,
                          "source_document_id": doc_id, "source_file": name}
            if doc_id not in sources:
                sources.append(doc_id)
    _apply_contra_items(items)
    core_found = CORE_ITEMS & set(items)
    source_kind = ("workbook_sheets" if workbook_statements
                   else "text_lines" if text_found else "none")
    return {
        "status": ("parsed" if items else
                   "no_financial_content" if text_found else "no_documents"),
        "source": source_kind,
        "items": items,
        "source_document_ids": sources,
        "core_items_found": sorted(core_found),
        "completeness": f"{len(core_found)}/{len(CORE_ITEMS)} core line items",
        "column_order": column_order,
        "sheet_roles": sheet_roles,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Analysis helpers
# ─────────────────────────────────────────────────────────────────────────────
def _g(items, key, col="current"):
    it = items.get(key)
    return it.get(col) if it else None


def _sum_or_none(*vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) if vals else None


def _sig_threshold(materiality: dict, revenue: Optional[float]) -> float:
    """Absolute significance = performance materiality, falling back to 75% of
    overall materiality, then to 2% of revenue (documented default)."""
    perf = (materiality or {}).get("performance")
    if perf:
        return float(perf)
    overall = (materiality or {}).get("overall")
    if overall:
        return float(overall) * 0.75
    return (revenue or 0.0) * 0.02 or 250_000.0


def _ratio_block(items: dict) -> dict:
    """Ratios computable from extracted FS lines — None when inputs missing.

    P&L expense lines arrive parenthesised (negative) from draft FS text, so
    cost of sales and finance costs are consumed as magnitudes (abs) in the
    margin/cover math; reported profits stay signed."""
    def div(a, b):
        return round(a / b, 4) if (a is not None and b) else None
    rev_c, rev_p = _g(items, "revenue"), _g(items, "revenue", "prior")
    cos_c, cos_p = _g(items, "cost_of_sales"), _g(items, "cost_of_sales", "prior")
    gp_c = _g(items, "gross_profit") or (
        rev_c - abs(cos_c) if (rev_c is not None and cos_c is not None) else None)
    gp_p = _g(items, "gross_profit", "prior") or (
        rev_p - abs(cos_p) if (rev_p is not None and cos_p is not None) else None)
    pbt_c, fc_c = _g(items, "profit_before_tax"), _g(items, "finance_costs")
    pbt_p, fc_p = _g(items, "profit_before_tax", "prior"), _g(items, "finance_costs", "prior")
    prof_c = _g(items, "profit_for_year")
    prof_p = _g(items, "profit_for_year", "prior")
    inv_c, rec_c = _g(items, "inventories"), _g(items, "receivables")
    inv_p, rec_p = _g(items, "inventories", "prior"), _g(items, "receivables", "prior")
    ca_c = _g(items, "total_current_assets") or _sum_or_none(inv_c, rec_c, _g(items, "cash"))
    ca_p = _g(items, "total_current_assets", "prior") or _sum_or_none(inv_p, rec_p, _g(items, "cash", "prior"))
    cl_c = _sum_or_none(_g(items, "payables"), _g(items, "provisions"))
    cl_p = _sum_or_none(_g(items, "payables", "prior"), _g(items, "provisions", "prior"))
    eq_c = (_g(items, "total_equity")
            or _sum_or_none(_g(items, "share_capital"), _g(items, "retained_earnings")))
    eq_p = (_g(items, "total_equity", "prior")
            or _sum_or_none(_g(items, "share_capital", "prior"), _g(items, "retained_earnings", "prior")))
    bor_c, bor_p = _g(items, "borrowings"), _g(items, "borrowings", "prior")
    pct_of = lambda v, base: round(v / base * 100.0, 2) if (v is not None and base) else None

    def _ebit(pbt, tax, prof):
        """PBT when stated; else profit-for-year + tax (abs — expense lines are
        parenthesised); else None — never 0, which would fake a 1.0x cover."""
        if pbt is not None:
            return pbt
        if prof is not None:
            return prof + abs(tax) if tax is not None else prof
        return None

    ebit_c = _ebit(pbt_c, _g(items, "income_tax"), prof_c)
    ebit_p = _ebit(pbt_p, _g(items, "income_tax", "prior"), prof_p)
    ratios = {
        "gross_margin_pct": {"current": pct_of(gp_c, rev_c), "prior": pct_of(gp_p, rev_p)},
        "net_margin_pct": {"current": pct_of(prof_c, rev_c), "prior": pct_of(prof_p, rev_p)},
        "operating_margin_pct": {"current": pct_of(_g(items, "operating_profit"), rev_c),
                                 "prior": pct_of(_g(items, "operating_profit", "prior"), rev_p)},
        "current_ratio": {"current": div(ca_c, cl_c), "prior": div(ca_p, cl_p)},
        "quick_ratio": {"current": div((ca_c - inv_c) if ca_c is not None else None, cl_c),
                        "prior": div((ca_p - inv_p) if ca_p is not None else None, cl_p)},
        "gearing_pct": {"current": pct_of(bor_c, ((bor_c or 0) + eq_c) or None),
                        "prior": pct_of(bor_p, ((bor_p or 0) + eq_p) or None)},
        "interest_cover_x": {
            "current": div((ebit_c + abs(fc_c)) if (fc_c and ebit_c is not None) else None,
                           abs(fc_c) if fc_c else None),
            "prior": div((ebit_p + abs(fc_p)) if (fc_p and ebit_p is not None) else None,
                         abs(fc_p) if fc_p else None)},
        "inventory_days": {"current": div(inv_c, abs(cos_c) / 365.0 if cos_c else None),
                           "prior": div(inv_p, abs(cos_p) / 365.0 if cos_p else None)},
        "receivable_days": {"current": div(rec_c, abs(rev_c) / 365.0 if rev_c else None),
                            "prior": div(rec_p, abs(rev_p) / 365.0 if rev_p else None)},
    }
    return ratios


def _balance_check(items: dict) -> dict:
    non_current = _sum_or_none(_g(items, "ppe"), _g(items, "intangibles"),
                               _g(items, "rou_assets"), _g(items, "accum_depreciation"))
    tca = (_g(items, "total_current_assets")
           or _sum_or_none(_g(items, "inventories"), _g(items, "receivables"),
                           _g(items, "cash"), _g(items, "prepayments"),
                           _g(items, "contract_assets")))
    # the draft's own total row wins; else non-current + current components
    # (contract assets and prepayments count once — they are current assets)
    assets = _g(items, "total_assets") or _sum_or_none(non_current, tca)
    liab = (_g(items, "total_liabilities")
            or _sum_or_none(_g(items, "payables"), _g(items, "borrowings"), _g(items, "provisions")))
    equity = (_g(items, "total_equity")
              or _sum_or_none(_g(items, "share_capital"), _g(items, "retained_earnings"),
                              _g(items, "equity_current_year_profit")))
    out = {"total_assets": assets, "total_liabilities": liab, "total_equity": equity}
    if assets is not None and liab is not None and equity is not None:
        gap = round(assets - (liab + equity), 2)
        out.update({"difference": gap,
                    "difference_pct_of_assets": round(abs(gap) / assets * 100.0, 2) if assets else None,
                    "balances": abs(gap) < 0.005 * max(abs(assets), 1.0)})
        ret_c, ret_p = _g(items, "retained_earnings"), _g(items, "retained_earnings", "prior")
        prof = _g(items, "profit_for_year")
        if ret_c is not None and ret_p is not None and prof is not None:
            out["retained_earnings_movement"] = round(ret_c - ret_p, 2)
            out["retained_movement_equals_profit"] = abs((ret_c - ret_p) - prof) < 0.01
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Flag builders
# ─────────────────────────────────────────────────────────────────────────────
# P&L headline results are flaggable despite being subtotals — a collapsed
# operating profit / PBT / profit for the year IS the fluctuation to investigate.
# Balance-sheet totals stay excluded (they merely aggregate the items below).
FLAGGABLE_SUBTOTALS = {"operating_profit", "profit_before_tax", "profit_for_year"}

# P&L expense lines arrive parenthesised; their movements are reported on the
# magnitude so an increase in cost reads as a POSITIVE movement — the signed
# difference (−480,000 for a cost increase) misleads the reader of the flag
EXPENSE_SIGNED = {"cost_of_sales", "operating_expenses", "finance_costs", "income_tax"}


def _horizontal_flags(items: dict, sig_abs: float, pct_threshold: float) -> list:
    flags = []
    rel_checks = [
        ("receivables", "revenue", "occurrence/valuation", 10.0,
         "receivables growth outpaces revenue growth — possible revenue timing, "
         "credit-term changes or uncollectible balances (ISA 240 revenue presumption)"),
        ("inventories", "cost_of_sales", "valuation", 10.0,
         "inventory growth outpaces cost of sales — possible obsolescence, "
         "write-down timing or volume build-up"),
        ("payables", "cost_of_sales", "completeness", -15.0,
         "payables growth lags cost of sales growth — possible unrecorded "
         "liabilities or supplier-term changes"),
    ]
    for key, section, kind, _pats in LINE_SPECS:
        if kind == "skip" or (kind == "subtotal" and key not in FLAGGABLE_SUBTOTALS):
            continue
        it = items.get(key)
        if not it or it.get("prior") is None or it.get("current") is None:
            continue
        cur, pri = float(it["current"]), float(it["prior"])
        if key in EXPENSE_SIGNED:
            movement = round(abs(cur) - abs(pri), 2)
            move_pct = pct(abs(cur), abs(pri))
        else:
            movement = round(cur - pri, 2)
            move_pct = pct(cur, pri)
        if abs(movement) < sig_abs:
            continue
        pct_significant = move_pct is None or abs(move_pct) >= pct_threshold
        if not pct_significant:
            continue
        flags.append({"item": key, "current": cur, "prior": pri,
                      "movement": movement, "movement_pct": move_pct,
                      "section": section,
                      "basis": f"movement {movement:,.0f} ≥ significance {sig_abs:,.0f} "
                               f"and {'' if move_pct is not None else 'prior base ≈ 0, '}"
                               f"{move_pct if move_pct is not None else 'n/a'}% ≥ {pct_threshold}%"})
    for num_key, den_key, _assert, gap_pp, note in rel_checks:
        n, d = items.get(num_key), items.get(den_key)
        if not n or not d or n.get("prior") is None or d.get("prior") is None:
            continue
        # growth compared on magnitudes: expense lines arrive parenthesised
        # (negative) and their growth direction would invert otherwise
        np_ = pct(abs(float(n["current"])), abs(float(n["prior"])))
        dp_ = pct(abs(float(d["current"])), abs(float(d["prior"])))
        if np_ is None or dp_ is None:
            continue
        diff = round(np_ - dp_, 2)
        # gap_pp > 0: num growth must OUTPACE den growth by ≥ gap_pp points;
        # gap_pp < 0 (payables vs cost of sales): num must LAG by ≥ |gap_pp|
        # points — the original single-sided condition inverted the lag check
        # and flagged every case where payables kept pace with cost of sales
        if (diff < gap_pp) if gap_pp >= 0 else (diff > gap_pp):
            continue
        flags.append({"item": f"{num_key}_vs_{den_key}", "current": n["current"],
                      "prior": n["prior"], "movement_pct": diff,
                      "section": "relationship", "basis": note})
    return flags


def _ratio_flags(ratios: dict) -> list:
    """Deterioration rules — each flag cites both periods (ISA 520.6)."""
    def pp(key, direction):
        c, p = ratios.get(key, {}).get("current"), ratios.get(key, {}).get("prior")
        if c is None or p is None:
            return None
        return round(c - p, 2) * (1 if direction == "up" else -1)

    def rel(key):
        c, p = ratios.get(key, {}).get("current"), ratios.get(key, {}).get("prior")
        if c is None or p in (None, 0):
            return None
        return round((c - p) / abs(p) * 100.0, 2)

    flags = []
    gm = pp("gross_margin_pct", "down")
    if gm is not None and gm >= 2.0:
        flags.append({"item": "gross_margin_pct", "current": ratios["gross_margin_pct"]["current"],
                      "prior": ratios["gross_margin_pct"]["prior"], "movement_pct": -gm,
                      "basis": f"gross margin contracted {gm:.2f}pp"})
    nm = pp("net_margin_pct", "down")
    if nm is not None and nm >= 2.0:
        flags.append({"item": "net_margin_pct", "current": ratios["net_margin_pct"]["current"],
                      "prior": ratios["net_margin_pct"]["prior"], "movement_pct": -nm,
                      "basis": f"net margin contracted {nm:.2f}pp"})
    ic = rel("interest_cover_x")
    if ic is not None and (ratios["interest_cover_x"]["current"] < 2.0 or ic <= -30.0):
        flags.append({"item": "interest_cover_x", "current": ratios["interest_cover_x"]["current"],
                      "prior": ratios["interest_cover_x"]["prior"], "movement_pct": ic,
                      "basis": "interest cover below 2.0x or deteriorated by more than 30%"})
    gr = pp("gearing_pct", "up")
    if gr is not None and gr >= 5.0:
        flags.append({"item": "gearing_pct", "current": ratios["gearing_pct"]["current"],
                      "prior": ratios["gearing_pct"]["prior"], "movement_pct": gr,
                      "basis": f"gearing increased {gr:.2f}pp"})
    dso = pp("receivable_days", "up")
    if dso is not None and dso >= 10.0:
        flags.append({"item": "receivable_days", "current": ratios["receivable_days"]["current"],
                      "prior": ratios["receivable_days"]["prior"], "movement_pct": dso,
                      "basis": f"collection period lengthened by {dso:.1f} days"})
    invd = pp("inventory_days", "up")
    if invd is not None and invd >= 10.0:
        flags.append({"item": "inventory_days", "current": ratios["inventory_days"]["current"],
                      "prior": ratios["inventory_days"]["prior"], "movement_pct": invd,
                      "basis": f"inventory holding period lengthened by {invd:.1f} days"})
    cr = rel("current_ratio")
    if cr is not None and cr <= -15.0:
        flags.append({"item": "current_ratio", "current": ratios["current_ratio"]["current"],
                      "prior": ratios["current_ratio"]["prior"], "movement_pct": cr,
                      "basis": "current ratio deteriorated by more than 15%"})
    return flags


def _severity(flag_count: int) -> str:
    return "critical" if flag_count >= 4 else "high" if flag_count >= 2 else "medium"


# ─────────────────────────────────────────────────────────────────────────────
# Finding builders (schema-exact audit_ai_findings payloads)
# ─────────────────────────────────────────────────────────────────────────────
_ISA_520 = {"standard": "ISA 520", "reference": "par. 4-6", "note": "analytical procedures"}
_ISA_330 = {"standard": "ISA 330", "reference": "par. 5-8", "note": "responding to assessed risks"}
_ISA_500 = {"standard": "ISA 500", "reference": "par. 8-11", "note": "evidence reliability"}
_ISA_240 = {"standard": "ISA 240", "reference": "par. 26", "note": "revenue presumption"}

PL_PROCEDURES = [
    "Inquire of management about each flagged fluctuation and corroborate the "
    "explanations with source evidence (ISA 520).",
    "Corroborate revenue and cost movements to invoices, cost records and "
    "board/management minutes.",
    "Expand substantive procedures over the flagged lines in line with the "
    "assessed risk (ISA 330).",
    "Assess whether flagged relationships indicate fraud risk factors (ISA 240).",
]
BS_PROCEDURES = [
    "Perform debtor ageing and post-year-end receipts testing on receivables.",
    "Test inventory valuation and obsolescence (stock counts, NRV evidence).",
    "Review new loan facility agreements and covenant compliance for the "
    "borrowings movement.",
    "Corroborate payables completeness with supplier statements and subsequent "
    "payments.",
]

PA_EXTRACT_NOTE = ("Figures were extracted from uploaded draft financial statement "
                   "documents by label matching — verify the extracted inputs against "
                   "the signed draft before relying on them (ISA 500).")


def _pl_finding(flags, ratios, extraction, materiality, period_label, threshold_pct):
    impact = max((abs(f["movement"]) for f in flags if f.get("movement") is not None), default=None)
    fig = {
        "indicator_count": len(flags),
        "significance_threshold_abs": round(float(materiality.get("performance") or 0.0), 2) or None,
        "percentage_threshold_pct": threshold_pct,
        "flags": flags,
        "income_statement_ratios": {k: v for k, v in ratios.items()
                                    if k.endswith(("margin_pct",))},
        "extraction_completeness": extraction["completeness"],
        "column_order": extraction["column_order"],
    }
    sev = _severity(len(flags))
    listing = "; ".join(f"{f['item']} {f.get('movement_pct') if f.get('movement_pct') is not None else ''}".strip()
                        for f in flags)
    return finding_payload(
        "PA-01", "Unusual fluctuations in the draft statement of profit or loss",
        "preliminary_analytics", sev,
        f"Preliminary analytics (ISA 520) on the draft financial statements extracted from "
        f"uploaded documents flag {len(flags)} significant income-statement item(s): {listing}. "
        "Each movement is significant against both the materiality-based absolute threshold and "
        "the percentage threshold. These fluctuations direct the audit strategy and require "
        "corroboration before the preliminary results are accepted.",
        period_label=period_label, financial_impact=impact,
        supporting_figures=fig,
        assertions=["occurrence", "accuracy", "cut_off"],
        isa_refs=[_ISA_520, _ISA_330, _ISA_240],
        suggested_procedures=PL_PROCEDURES,
        missing_evidence="Management's explanation per flagged item; corroborating invoices, "
                         "cost records and facility letters; machine-readable trial balance.",
        alternative_explanations=["Product-mix or pricing changes explaining margin shifts.",
                                  "One-off costs or accrual reversals recognised this year.",
                                  "Prior-period amounts restated without narrative disclosure."],
        ai_confidence=62.0), fig


def _bs_finding(flags, ratios, extraction, materiality, period_label, threshold_pct):
    impact = max((abs(f["movement"]) for f in flags if f.get("movement") is not None), default=None)
    fig = {
        "indicator_count": len(flags),
        "percentage_threshold_pct": threshold_pct,
        "flags": flags,
        "position_ratios": {k: v for k, v in ratios.items()
                            if not k.endswith("margin_pct")},
        "extraction_completeness": extraction["completeness"],
    }
    sev = _severity(len(flags))
    listing = "; ".join(
        (f"{f['item']} {f.get('movement_pct')}%" if f.get("movement_pct") is not None
         else f"{f['item']} {f.get('basis')}") for f in flags)
    return finding_payload(
        "PA-02", "Statement of financial position movements and ratio shifts",
        "preliminary_analytics", sev,
        f"Preliminary analytics (ISA 520) flag {len(flags)} significant statement-of-financial-"
        f"position item(s) or ratio deterioration(s): {listing}. Working-capital and funding "
        "movements of this size affect valuation and completeness assertions and feed the "
        "going-concern assessment.",
        period_label=period_label, financial_impact=impact,
        supporting_figures=fig,
        assertions=["valuation", "existence", "completeness"],
        isa_refs=[_ISA_520, _ISA_330],
        suggested_procedures=BS_PROCEDURES,
        missing_evidence="Debtor ageing, stock count results, supplier statements, facility "
                         "agreements; machine-readable trial balance.",
        alternative_explanations=["Seasonal working-capital build-up reversing after year end.",
                                  "New contracts or acquisitions changing the asset base.",
                                  "Capitalisation policy changes."],
        ai_confidence=62.0), fig


def _balance_finding(balance, extraction, period_label):
    gap = balance.get("difference") or 0.0
    sev = "high" if abs(balance.get("difference_pct_of_assets") or 0) >= 2.0 else "medium"
    fig = {
        "indicator_count": 1,
        "total_assets": balance.get("total_assets"),
        "total_liabilities": balance.get("total_liabilities"),
        "total_equity": balance.get("total_equity"),
        "difference": gap,
        "difference_pct_of_assets": balance.get("difference_pct_of_assets"),
        "retained_earnings_movement": balance.get("retained_earnings_movement"),
        "retained_movement_equals_profit": balance.get("retained_movement_equals_profit"),
    }
    return finding_payload(
        "PA-03", "Draft statement of financial position does not balance",
        "preliminary_analytics", sev,
        f"The extracted draft statement of financial position does not balance: total assets "
        f"{balance.get('total_assets'):,.0f} versus equity and liabilities "
        f"{(balance.get('total_liabilities') + balance.get('total_equity')):,.0f} — a difference "
        f"of {gap:,.0f} ({balance.get('difference_pct_of_assets')}% of total assets). A draft that "
        "does not balance indicates omitted accounts, duplicated totals or extraction error; "
        "analytics over it cannot be relied upon until reconciled.",
        period_label=period_label, financial_impact=abs(gap),
        supporting_figures=fig,
        assertions=["completeness", "presentation"],
        isa_refs=[_ISA_500, _ISA_520],
        suggested_procedures=[
            "Obtain a rebalanced draft or the underlying trial balance and reconcile the "
            "difference before relying on the draft.",
            "Check for omitted accounts, unposted accruals or double-counted totals.",
            "Confirm the difference is not a text-extraction error by comparing the source "
            "document line by line.",
        ],
        missing_evidence="Balanced draft FS or trial balance export.",
        alternative_explanations=["Rounding or presentation difference in the draft.",
                                  "Extraction error on a single line item."],
        ai_confidence=70.0), fig


def _sparse_finding(extraction, period_label, doc_count: int):
    return finding_payload(
        "PA-04", "Financial statement content not extractable from uploaded documents",
        "preliminary_analytics", "medium",
        f"{doc_count} document(s) were scanned but draft financial statement line items could "
        f"not be reliably extracted ({extraction['completeness']} core line items found). "
        "Preliminary analytics over unreliable inputs would be misleading — the analysis "
        "requires structured financial data.",
        period_label=period_label, financial_impact=None,
        supporting_figures={"indicator_count": 0,
                            "completeness": extraction["completeness"],
                            "status": extraction["status"],
                            "source_document_ids": extraction["source_document_ids"]},
        assertions=["completeness"],
        isa_refs=[_ISA_500, _ISA_520],
        suggested_procedures=[
            "Upload a machine-readable trial balance or general ledger export (CSV/XLSX) — "
            "the engine then runs the full financial test suite.",
            "Re-parse the financial statements with the server parsers (pdfplumber / "
            "python-docx) and re-run the analysis.",
            "Capture key figures manually via the snapshot's structured input.",
        ],
        missing_evidence="Machine-readable trial balance or correctly parsed FS text.",
        alternative_explanations=["Statements are scanned images requiring OCR.",
                                  "Statement layout uses non-standard labels."],
        ai_confidence=80.0), None


# ─────────────────────────────────────────────────────────────────────────────
# Going concern (GC-02) — FINANCIAL half of the ISA 570 assessment for
# document-only engagements. GC-01 already reports the non-financial signals
# (keyword scan + auditor-supplied indicators); with no trial balance its
# derived metrics are all zero, so the FINANCIAL indicators (losses, negative
# working capital, negative equity, strained interest cover…) were never
# computed for uploaded draft FS. This block computes them from the figures
# extracted by parse_financial_statements().
# ─────────────────────────────────────────────────────────────────────────────
_ISA_570 = {"standard": "ISA 570", "reference": "par. 8-18",
            "note": "going concern — events and conditions"}
_ISA_560 = {"standard": "ISA 560", "reference": "par. 5-8",
            "note": "subsequent events"}

GC_PROCEDURES = [
    "Obtain management's cash flow forecast covering at least 12 months from the "
    "reporting date and assess the assumptions behind it (ISA 570).",
    "Review loan facility letters, covenant compliance certificates and repayment "
    "schedules against the extracted borrowings and finance costs.",
    "Evaluate management's mitigating plans (debt restructuring, cost reduction, "
    "new funding) and the evidence supporting their feasibility.",
    "Perform subsequent-events review up to the report date for events that "
    "resolve or worsen the indicators (ISA 560).",
    "Obtain written representations on going concern and the completeness of the "
    "assessments made by management.",
]


def _gc_equity(items: dict) -> Optional[float]:
    return (_g(items, "total_equity")
            or _sum_or_none(_g(items, "share_capital"), _g(items, "retained_earnings")))


def _gc_working_capital(items: dict) -> Optional[float]:
    """Current assets (total line, else inventories+receivables+cash+prepayments
    +contract assets) minus current operating liabilities (payables+provisions).
    Extracted 'borrowings' mixes current and non-current facilities, so it is
    NOT forced into the current-liabilities side — the split is documented as a
    heuristic."""
    ca = (_g(items, "total_current_assets")
          or _sum_or_none(_g(items, "inventories"), _g(items, "receivables"),
                          _g(items, "cash"), _g(items, "prepayments"),
                          _g(items, "contract_assets")))
    cl = _sum_or_none(_g(items, "payables"), _g(items, "provisions"))
    if ca is None or cl is None:
        return None
    return round(ca - cl, 2)


def _gc_financial_indicators(items: dict, ratios: dict) -> tuple:
    """ISA 570 events-and-conditions indicators computable from the extracted
    figures. Returns (indicators, metrics) — mirrors GC-01's financial half."""
    indicators: list[str] = []
    prof_c = _g(items, "profit_for_year")
    prof_p = _g(items, "profit_for_year", "prior")
    equity = _gc_equity(items)
    wc = _gc_working_capital(items)
    cash = _g(items, "cash")
    ocf = _g(items, "operating_cash_flow")
    cr = ratios.get("current_ratio", {}).get("current")
    ic = ratios.get("interest_cover_x", {}).get("current")
    bor_c = _g(items, "borrowings")
    metrics: dict = {
        "profit_for_year": prof_c, "prior_profit_for_year": prof_p,
        "equity": equity, "working_capital": wc, "cash": cash,
        "operating_cash_flow": ocf,
        "current_ratio": cr, "interest_coverage": ic, "borrowings": bor_c,
        "negative_equity": equity is not None and equity < 0,
        "basis": "figures extracted from uploaded draft financial statements",
    }
    if prof_c is not None and prof_c < 0:
        indicators.append(f"Loss for the period ({prof_c:,.2f})")
    if prof_c is not None and prof_p is not None and prof_c < 0 and prof_p < 0:
        indicators.append("Losses repeated across consecutive periods")
    if equity is not None and equity < 0:
        indicators.append("Negative equity / net liabilities position")
    if wc is not None and wc < 0:
        indicators.append(f"Negative working capital ({wc:,.2f})")
    if cr is not None and cr < 1.0:
        indicators.append(f"Current ratio of {cr:.2f} is below 1.0")
    if ic is not None and ic < 1.5:
        indicators.append(f"Interest coverage of {ic:.2f}x is strained")
    if cash is not None and cash < 0:
        indicators.append("Bank balances overdrawn / net cash negative")
    if ocf is not None and ocf < 0:
        indicators.append(f"Net cash from operating activities is negative ({ocf:,.2f})")
    if (bor_c is not None and bor_c > 0 and equity is not None
            and equity > 0 and bor_c > 2.0 * equity):
        indicators.append("Borrowings exceed twice shareholders' equity "
                          "(highly leveraged position)")
    return indicators, metrics


def _gc_severity(financial_count: int, equity: Optional[float]) -> str:
    if financial_count >= 3 or (equity is not None and equity < 0):
        return "critical"
    return "high" if financial_count else "medium"


def _gc_finding(indicators, metrics, non_financial_signals, period_label):
    n_nf = len(non_financial_signals or [])
    sev = _gc_severity(len(indicators), metrics.get("equity"))
    impact_vals = [abs(v) for v in (metrics.get("profit_for_year"),
                                    metrics.get("working_capital"),
                                    metrics.get("equity")) if v is not None and v < 0]
    cross_ref = (f" {n_nf} non-financial going-concern signal(s) from the same "
                 f"documents are reported separately (GC-01)." if n_nf else
                 " No non-financial signals were detected in the documents (GC-01).")
    desc = (
        "; ".join(indicators)
        + f". These financial indicators were computed from the draft financial "
        f"statements extracted from uploaded documents (no trial balance is "
        f"available in this engagement).{cross_ref} An explicit ISA 570 "
        "assessment — management's evaluation, cash-flow forecasts, mitigating "
        "plans and their feasibility — is required before the audit opinion "
        "framework is set.")
    fig = dict(metrics)
    fig.update({"indicator_count": len(indicators),
                "non_financial_signal_count": n_nf,
                "indicators": indicators})
    return finding_payload(
        "GC-02", "Financial going-concern indicators in the uploaded draft "
                 "financial statements", "going_concern", sev, desc,
        period_label=period_label,
        financial_impact=round(max(impact_vals), 2) if impact_vals else None,
        supporting_figures=fig,
        assertions=["presentation", "valuation"],
        isa_refs=[_ISA_570, _ISA_560, _ISA_500],
        suggested_procedures=GC_PROCEDURES,
        missing_evidence="Management's cash-flow forecast, facility and covenant "
                         "compliance letters, board minutes, management "
                         "representations.",
        alternative_explanations=[
            "Post year-end facility renewal or recapitalisation already agreed.",
            "One-off trading shock in an otherwise profitable business.",
            "Prior-period loss includes a discontinued operation or restatement."],
        ai_confidence=68.0), fig


# ─────────────────────────────────────────────────────────────────────────────
# Draft-FS completeness review (PA-05) — pre-audit readiness. Before accepting
# a draft FS package the auditor checks it is COMPLETE: SoFP, P&L, cash flow
# statement, statement of changes in equity, notes/policies, comparatives and
# the going-concern disclosure. Missing components block reliance on the draft.
# ─────────────────────────────────────────────────────────────────────────────
_FS_COMPONENTS = [
    ("statement_of_financial_position",
     r"statement of (the )?financial position|balance sheet",
     "statement of financial position (IAS 1.54)"),
    ("profit_or_loss",
     r"statement of (profit or loss|comprehensive income)|income statement|"
     r"profit (and|&) loss",
     "statement of profit or loss (IAS 1.81)"),
    ("cash_flow_statement",
     r"statement of cash flows?|cash flow statement|cash flows? from operating",
     "statement of cash flows (IAS 7)"),
    ("changes_in_equity",
     r"statement of (changes|movements) in equity|movements? in shareholders?"
     r"('| ) equity",
     "statement of changes in equity (IAS 1.106)"),
    ("notes_and_policies",
     r"notes (to|forming part of)? ?(the )?financial statements|footnotes?"
     r"|accounting policies|basis of preparation",
     "notes and accounting policies"),
    ("going_concern_disclosure",
     r"going[ -]concern",
     "going-concern disclosure / note"),
]
# components whose ABSENCE is only flaggable when financial content exists —
# a plain memo mentioning "balance sheet" once is not a draft FS
_REQUIRED_FOR_FLAG = {"statement_of_financial_position", "profit_or_loss",
                      "cash_flow_statement", "notes_and_policies"}


def _fs_completeness(documents: list, extraction: dict) -> dict:
    """Detect which core FS components are present in the uploaded documents.

    Two evidence sources: text-label scans of parsed_text, and — for multi-sheet
    workbooks — the sheet roles detected at ingestion (a 'Cash Flows - Draft'
    sheet satisfies the cash-flow-statement requirement without any text match).
    """
    texts = [(str(d.get("parsed_text") or ""), d.get("file_name"))
             for d in (documents or [])]
    texts = [(t, n) for t, n in texts if t.strip()]
    found: dict = {}
    for key, pattern, label in _FS_COMPONENTS:
        for text, _name in texts:
            if re.search(pattern, text.lower()):
                found[key] = label
                break
    role_component = {
        "draft_financial_position": ("statement_of_financial_position",
                                     "statement of financial position (workbook sheet)"),
        "draft_income_statement": ("profit_or_loss",
                                   "statement of profit or loss (workbook sheet)"),
        "draft_cash_flows": ("cash_flow_statement",
                             "statement of cash flows (workbook sheet)"),
        "notes": ("notes_and_policies", "notes and accounting policies (workbook sheet)"),
    }
    for doc in (documents or []):
        for sh in ((doc.get("data_json") or {}).get("sheets") or []):
            comp = role_component.get(sh.get("role"))
            if comp:
                found.setdefault(comp[0], comp[1])
    has_prior = any(it.get("prior") is not None
                    for it in (extraction.get("items") or {}).values())
    if has_prior:
        found.setdefault("comparative_information",
                         "comparative (prior-period) figures")
    missing = [label for key, _p, label in _FS_COMPONENTS if key not in found]
    if not has_prior:
        missing.append("comparative (prior-period) figures (ISA 710)")
    return {"components_found": found,
            "missing_components": missing,
            "comparatives_present": has_prior,
            "documents_scanned": len(texts) or sum(
                1 for d in (documents or []) if (d.get("data_json") or {}).get("sheets"))}


def _completeness_finding(completeness: dict, extraction: dict, period_label):
    missing = completeness["missing_components"]
    found = completeness["components_found"]
    sev = "high" if len(missing) >= 3 else "medium"
    fig = {"indicator_count": len(missing),
           "components_found": sorted(found.values()),
           "missing_components": missing,
           "comparatives_present": completeness["comparatives_present"],
           "extraction_completeness": extraction["completeness"]}
    return finding_payload(
        "PA-05", "Draft financial statement package is incomplete for audit",
        "preliminary_analytics", sev,
        f"The uploaded documents do not contain {len(missing)} component(s) of a "
        f"complete draft FS package: {'; '.join(missing)}. A draft that is missing "
        "required statements, notes, comparatives or the going-concern disclosure "
        "cannot be relied on as a basis for audit planning — the missing components "
        "must be obtained before risk assessment and materiality are finalised "
        "(IAS 1 / ISA 710).",
        period_label=period_label, financial_impact=None,
        supporting_figures=fig,
        assertions=["completeness", "presentation"],
        isa_refs=[_ISA_520, {"standard": "ISA 710", "reference": "par. 5-11",
                             "note": "comparative information"},
                  {"standard": "IAS 1", "reference": "par. 54, 81, 106, 125",
                   "note": "complete set of financial statements"}],
        suggested_procedures=[
            "Request the complete draft FS package (SoFP, P&L, SOCIE, cash flow "
            "statement, notes with comparatives) before finalising the audit strategy.",
            "Agree comparative figures to the prior-period audited statements "
            "(ISA 710) once obtained.",
            "Review the going-concern disclosure against management's assessment "
            "and the financial indicators in GC-02.",
            "If components were provided in documents not uploaded here, add them "
            "and re-run the analysis.",
        ],
        missing_evidence="Complete draft financial statements with notes and comparatives.",
        alternative_explanations=[
            "Components exist but their labels were not recognised by text extraction.",
            "Statements are scanned images requiring OCR before sections are detectable.",
            "Components provided as separate documents not part of this upload."],
        ai_confidence=75.0), fig


# ─────────────────────────────────────────────────────────────────────────────
# Workbook pre-audit pass (PA-06) — multi-sheet test packs where the TB sheet
# ALSO parsed. The engine then runs the full financial test set on the parsed
# TB; this pass adds what the auditor still checks before fieldwork:
#   * the draft statements agree to the trial balance (ISA 520/500);
#   * the draft SoFP balances on its own stated (signed) basis;
#   * the draft-FS package is complete (PA-05, sheet-aware).
# ─────────────────────────────────────────────────────────────────────────────
_ISA_710 = {"standard": "ISA 710", "reference": "par. 9-12",
            "note": "comparative information — consistency with prior period"}


def _merge_dataset_statements(dataset: dict, documents: list) -> dict:
    """Draft statements from the snapshot dataset (frozen at assembly), falling
    back to the documents' own parsed data. Returns {role: statement}."""
    merged: dict = {}
    rows = dataset.get("draft_statements")
    if not rows:
        _st, _roles = _collect_workbook_statements(documents)
        return _st or {}
    for entry in rows or []:
        role = entry.get("role")
        if not role or not entry.get("items"):
            continue
        slot = merged.setdefault(role, {"current_year": entry.get("current_year"),
                                        "prior_year": entry.get("prior_year"),
                                        "items": []})
        for it in entry.get("items") or []:
            match = next((e for e in slot["items"]
                          if e["label"].lower() == str(it.get("label") or "").lower()
                          and e.get("section") == it.get("section")), None)
            if match:
                for yr, v in (it.get("values") or {}).items():
                    match["values"][yr] = round((match["values"].get(yr) or 0.0) + v, 2)
            else:
                slot["items"].append({"label": str(it.get("label") or ""),
                                      "section": it.get("section"),
                                      "values": dict(it.get("values") or {})})
    return merged


def _draft_signed_identity(sofp: dict) -> dict:
    """Signed-basis balance check of the raw draft SoFP (assets + liabilities +
    equity must sum to zero on the sheet's own stated convention)."""
    out: dict = {"checked_years": {}}
    if not sofp:
        return out
    cy, py = sofp.get("current_year"), sofp.get("prior_year")
    asset_side = sum(abs(v) for it in sofp.get("items") or []
                     if "asset" in str(it.get("section") or "").lower()
                     for v in [it["values"].get(cy)] if v is not None) or None
    for label, yr in (("current", cy), ("prior", py)):
        if yr is None:
            continue
        total = round(sum(v for it in sofp.get("items") or []
                          for v in [it["values"].get(yr)] if v is not None), 2)
        tol = max(1.0, 0.005 * (asset_side or 0.0))
        # likely sign-flip offender: a separately-presented profit line carrying
        # a POSITIVE sign inside credit-normal equity sections; else the largest
        # signed line
        profit_line = next(((it["label"], it["values"].get(yr))
                            for it in sofp.get("items") or []
                            if _PROFIT_EQ_LABEL.search(str(it.get("label") or "").lower())
                            and (it["values"].get(yr) or 0) > 0), None)
        largest = max(((it["label"], it["values"].get(yr))
                       for it in sofp.get("items") or [] if it["values"].get(yr) is not None),
                      key=lambda kv: abs(kv[1] or 0.0), default=(None, None))
        offender = profit_line or largest
        out["checked_years"][label] = {
            "year": yr, "signed_sum": total,
            "material": abs(total) > tol,
            "likely_offender": "profit_line_sign" if profit_line else "largest_line",
            "offender_line": {"label": offender[0], "value": offender[1]},
        }
    return out


def _pa06_finding(comparisons: list, identity: dict, extraction: dict, period_label):
    material = [c for c in comparisons if c["material"]]
    identity_material = [y for y, d in (identity.get("checked_years") or {}).items()
                         if d.get("material")]
    sev = "high" if (material and (len(material) >= 3 or identity_material)) else \
        "medium" if (material or identity_material) else "medium"
    if not material and not identity_material:
        return None, None
    parts = []
    if material:
        parts.append("The draft financial statements do not agree to the uploaded "
                     "trial balance for: " + "; ".join(
                         f"{c['item']} (draft {abs(c['draft']):,.0f} vs TB "
                         f"{abs(c['trial_balance']):,.0f}, difference {c['difference']:,.0f})"
                         for c in material) + ".")
    for y, d in (identity.get("checked_years") or {}).items():
        if d.get("material"):
            off = d.get("offender_line") or {}
            kind_label = ("the separately-presented profit line"
                          if d.get("likely_offender") == "profit_line_sign"
                          else "the largest line")
            parts.append(f"The draft statement of financial position does not balance "
                         f"on its own signed basis for {d.get('year')}: lines sum to "
                         f"{d['signed_sum']:,.0f} instead of zero ({kind_label}: "
                         f"{off.get('label')} {abs(off.get('value') or 0):,.0f} — check "
                         "whether the current-year profit presentation line carries the "
                         "opposite sign, or whether retained earnings already include "
                         "the profit so the separate line double-counts).")
    desc = (" ".join(parts) +
            " Draft-vs-records agreement is verified before the audit strategy is set "
            "because unrecorded closing entries or sign/presentation errors in the "
            "draft invalidate every downstream analytical test.")
    fig = {"indicator_count": len(material) + len(identity_material),
           "material_comparisons": [c["item"] for c in material],
           "comparisons": comparisons,
           "signed_balance_check": identity.get("checked_years") or {},
           "extraction_completeness": extraction["completeness"]}
    return finding_payload(
        "PA-06", "Draft statements do not agree to the uploaded trial balance",
        "preliminary_analytics", sev, desc,
        period_label=period_label, financial_impact=None,
        supporting_figures=fig,
        assertions=["accuracy", "completeness", "presentation"],
        isa_refs=[_ISA_520, _ISA_500, _ISA_710],
        suggested_procedures=[
            "Trace each differing draft line back to the trial balance and "
            "identify the reclassification, closing entry or error behind it.",
            "Confirm year-end closing entries were posted to retained earnings "
            "(the workbook TB still shows the profit lines unclosed).",
            "Agree the comparative column to the prior-period audited statements "
            "(ISA 710) once obtained.",
            "Verify the sign convention of presentation lines (e.g. 'Current "
            "year profit') against the signed-balance statement convention.",
            "Confirm the statement-group classifications used by the analysis "
            "with the auditor's own chart-of-account mapping.",
        ],
        missing_evidence="Reconciled draft-to-trial-balance working paper and "
                         "closing-entry journal.",
        alternative_explanations=[
            "Rounding or presentation differences between draft FS and TB views.",
            "Draft prepared before year-end closing entries were posted.",
            "Extraction mis-mapped a line whose label differs between the sheets."],
        ai_confidence=72.0), fig


def statement_items_for_analysis(dataset: dict, documents: list) -> dict:
    """Financial-statement items for the business-understanding / relationship
    layer: structured workbook statements when the dataset carries them (frozen
    at snapshot assembly — consistent with PA-06), else the text-extracted items.
    Integrated engagements (no documents) return {} — relationships use the
    classified trial balance instead."""
    dataset = dataset or {}
    statements = _merge_dataset_statements(dataset, documents or [])
    if statements:
        return _statements_to_items(statements, "current_first")
    return parse_financial_statements(documents or [])["items"]


def _tb_income_tax_expense(tb_rows: list) -> Optional[float]:
    """Sum of TB income-tax EXPENSE accounts (P&L charge only).

    The 'tax' classification class also carries balance-sheet taxation
    (VAT control, income-tax payable/receivable): comparing the draft's tax
    EXPENSE against that class total reported a spurious ~347k difference on
    engagement files where the only true expense line was TB 5400. None when
    the TB carries no expense-named tax account (class fallback still applies).
    """
    total: Optional[float] = None
    for r in tb_rows or []:
        name = str(r.get("account_name") or "").lower()
        if ("income tax" in name or name.startswith("taxation")
                or "corporate tax" in name) and \
                ("expense" in name or "charge" in name):
            v = r.get("balance")
            if isinstance(v, (int, float)):
                total = (total or 0.0) + abs(float(v))
    return round(total, 2) if total is not None else None


def run_workbook_preaudit(documents: list, dataset: dict,
                          materiality: Optional[dict] = None,
                          period_label: str = "") -> dict:
    """Pre-audit analysis for MULTI-SHEET WORKBOOK uploads where a trial balance
    sheet parsed (so the engine already runs the full financial test set).

    Adds the checks the auditor still performs before fieldwork:
      * PA-05 draft-FS package completeness (sheet-aware);
      * PA-06 draft statements vs trial balance (per-line agreement + the
        draft SoFP's own signed-basis balance check).

    Returns {"results", "findings", "extraction"} in engine shapes.
    """
    docs = documents or []
    statements = _merge_dataset_statements(dataset or {}, docs)
    sheet_roles = []
    for doc in docs:
        for sh in ((doc.get("data_json") or {}).get("sheets") or []):
            sheet_roles.append({"document_id": doc.get("document_id") or doc.get("id"),
                                "file_name": doc.get("file_name"),
                                **{k: sh.get(k) for k in
                                   ("sheet", "role", "parse_status", "rows")}})
    items = _statements_to_items(statements, "current_first")
    core_found = CORE_ITEMS & set(items)
    extraction = {
        "status": "parsed" if statements else "no_workbook_statements",
        "source": "workbook_sheets",
        "items": items,
        "core_items_found": sorted(core_found),
        "completeness": f"{len(core_found)}/{len(CORE_ITEMS)} core line items",
        "sheet_roles": sheet_roles,
    }
    results: list = []
    findings: list = []

    # ── PA-05 completeness (sheet-aware) ──
    completeness = _fs_completeness(docs, extraction)
    extraction["completeness_review"] = completeness
    if completeness["missing_components"]:
        f5, fig5 = _completeness_finding(completeness, extraction, period_label)
        findings.append(f5)
        results.append(make_result("PA-05", "Draft FS completeness review",
                                   "preliminary_analytics", "flag", f5["risk_rating"],
                                   fig5, message="Missing: "
                                   + "; ".join(completeness["missing_components"]),
                                   finding=f5))
    else:
        results.append(make_result("PA-05", "Draft FS completeness review",
                                   "preliminary_analytics", "pass",
                                   metrics={"components_found": sorted(completeness["components_found"].values()),
                                            "comparatives_present": completeness["comparatives_present"]},
                                   message="Draft FS package contains all core components."))

    # ── PA-06 draft statements vs trial balance ──
    tb_rows = (dataset or {}).get("trial_balance") or []
    comparisons: list = []
    identity: dict = {}
    if statements and tb_rows:
        classified = classify_tb(tb_rows, {}, (dataset or {}).get("manual_mappings") or {})
        derived = compute_ratio_set(classified)["derived"]

        def compare(item, draft_v, tb_v, note):
            if draft_v is None or tb_v is None:
                return
            diff = round(abs(draft_v) - abs(tb_v), 2)
            tol = max(1.0, 0.01 * abs(tb_v))
            comparisons.append({"item": item,
                                "draft": round(abs(draft_v), 2),
                                "trial_balance": round(abs(tb_v), 2),
                                "difference": diff,
                                "material": abs(diff) > tol,
                                "tolerance": round(tol, 2),
                                "basis": note})

        compare("revenue", _g(items, "revenue"), class_total(classified, "revenue"),
                "draft P&L revenue vs TB revenue class")
        compare("cost_of_sales", _g(items, "cost_of_sales"), class_total(classified, "cogs"),
                "draft cost of sales vs TB cost-of-sales class")
        compare("profit_for_year", _g(items, "profit_for_year"),
                derived.get("net_profit"),
                "draft profit for the year vs TB-derived net profit")
        compare("income_tax", _g(items, "income_tax"),
                _tb_income_tax_expense(tb_rows) if _tb_income_tax_expense(tb_rows) is not None
                else derived.get("tax"),
                "draft income tax expense vs TB income-tax expense accounts "
                "(taxation class fallback — the class also carries VAT control "
                "and income-tax PAYABLE balances, which are not the expense)")
        compare("finance_costs", _g(items, "finance_costs"),
                derived.get("finance_cost"),
                "draft finance costs vs TB finance-cost class")
        compare("cash", _g(items, "cash"), class_total(classified, "cash"),
                "draft cash balances vs TB cash class")
        compare("payables", _g(items, "payables"), class_total(classified, "payables"),
                "draft payables and accruals vs TB payables class")
        compare("contract_liabilities", _g(items, "provisions"),
                class_total(classified, "contract_liabilities"),
                "draft contract liabilities (advances received) vs TB "
                "contract-liabilities class — presented as its own draft line, "
                "kept out of the payables comparison")
        compare("borrowings", _g(items, "borrowings"), class_total(classified, "loans"),
                "draft borrowings (incl. leases and overdraft) vs TB loans class")
        compare("inventories", _g(items, "inventories"), class_total(classified, "inventory"),
                "draft inventories and contract WIP vs TB inventory class")
        # equity: compare like for like. The draft's retained-earnings line is
        # CLOSED (includes the year's profit less dividends); a workbook TB
        # still carries the P&L accounts unclosed and the dividend debit
        # outside equity — so close the TB the same way before comparing.
        # Closing on the TB's own derived profit avoids both a phantom
        # difference and a false agreement.
        tb_equity = class_total(classified, "equity")
        # class_total is credit-normalised: the dividend debit comes back
        # negative, so the closure subtracts its absolute value
        tb_dividends = abs(class_total(classified, "dividends") or 0.0)
        tb_profit = derived.get("net_profit")
        tb_unclosed = bool((class_total(classified, "revenue") or 0)) or bool(tb_dividends)
        if tb_unclosed and tb_profit is not None:
            tb_equity_cmp = round(tb_equity + tb_profit - tb_dividends, 2)
            equity_note = ("draft equity (share capital + closed retained earnings) vs "
                           "TB equity closed on the same basis — the TB is unclosed, so "
                           "the comparison adds derived net profit and deducts dividends")
        else:
            tb_equity_cmp = tb_equity
            equity_note = "draft equity (excl. the separate profit line) vs TB equity class"
        compare("equity", _sum_or_none(_g(items, "share_capital"),
                                       _g(items, "retained_earnings")),
                tb_equity_cmp, equity_note)

        identity = _draft_signed_identity(statements.get("draft_financial_position") or {})
        f6, fig6 = _pa06_finding(comparisons, identity, extraction, period_label)
        extraction["tb_consistency"] = {"comparisons": comparisons,
                                        "signed_balance_check": identity.get("checked_years") or {},
                                        "tb_class_totals": {c: class_total(classified, c)
                                                            for c in sorted(classified)},
                                        "derived_net_profit": derived.get("net_profit")}
        if f6:
            findings.append(f6)
            results.append(make_result("PA-06", "Draft statements vs trial balance",
                                       "preliminary_analytics", "flag", f6["risk_rating"],
                                       fig6, message=f"{sum(1 for c in comparisons if c['material'])} "
                                       f"material difference(s) between draft FS and TB"
                                       + (", draft SoFP does not balance"
                                          if any(d.get("material") for d in (identity.get("checked_years") or {}).values())
                                          else ""),
                                       details={"comparisons": comparisons},
                                       finding=f6))
        else:
            results.append(make_result("PA-06", "Draft statements vs trial balance",
                                       "preliminary_analytics", "pass",
                                       metrics={"comparisons": comparisons,
                                                "signed_balance_check": identity.get("checked_years") or {}},
                                       message="Draft statements agree to the uploaded "
                                               "trial balance and balance on their stated basis."))

    return {"results": results, "findings": findings, "extraction": extraction}


# ─────────────────────────────────────────────────────────────────────────────
# Public entry point (wired into run_service._execute_run_worker)
# ─────────────────────────────────────────────────────────────────────────────
def run_preliminary_analytics(documents: list, materiality: Optional[dict] = None,
                              period_label: str = "",
                              column_order: str = "current_first",
                              non_financial_indicators: Optional[list] = None) -> dict:
    """Pre-audit analysis over uploaded draft financial statements.

    Covers what the auditor does BEFORE fieldwork when no trial balance exists:
      * GC-02  financial going-concern indicators (ISA 570) from the extracted
               figures, consolidated with the document-derived non-financial
               signals GC-01 reports;
      * PA-01..PA-04 ISA 520 preliminary analytics (fluctuations, ratios,
               balance integrity, extraction failures);
      * PA-05  draft-FS package completeness review (pre-audit readiness).

    Returns {"results": [...], "findings": [...], "extraction": {...}} in the
    same shapes the analysis engine produces, so run_service can merge them.
    """
    extraction = parse_financial_statements(documents, column_order=column_order)
    results: list = []
    findings: list = []
    nf_signals = [n for n in (non_financial_indicators or [])
                  if isinstance(n, dict) and (n.get("type") or n.get("detail"))]
    if extraction["status"] == "no_documents":
        return {"results": results, "findings": findings, "extraction": extraction}

    # PA-05 runs whenever documents exist — a sparse upload is exactly the case
    # where the completeness review adds value
    completeness = _fs_completeness(documents, extraction)
    extraction["completeness_review"] = completeness

    if extraction["status"] == "no_financial_content" or len(extraction["core_items_found"]) < 4:
        f, _ = _sparse_finding(extraction, period_label, len(documents or []))
        findings.append(f)
        results.append(make_result("PA-04", "FS extraction completeness", "preliminary_analytics",
                                   "flag", "medium", {"completeness": extraction["completeness"]},
                                   message="Draft FS figures could not be reliably extracted.",
                                   details={"extraction": {k: extraction[k] for k in
                                                           ("status", "completeness",
                                                            "core_items_found")}},
                                   finding=f))
        if completeness["missing_components"]:
            f5, fig5 = _completeness_finding(completeness, extraction, period_label)
            findings.append(f5)
            results.append(make_result("PA-05", "Draft FS completeness review",
                                       "preliminary_analytics", "flag", f5["risk_rating"],
                                       fig5, message="Missing: "
                                       + "; ".join(completeness["missing_components"]),
                                       finding=f5))
        return {"results": results, "findings": findings, "extraction": extraction}

    items = extraction["items"]
    revenue = _g(items, "revenue")
    sig_abs = _sig_threshold(materiality, revenue)
    threshold_pct = 20.0
    ratios = _ratio_block(items)
    balance = _balance_check(items)

    # ── GC-02 financial going-concern assessment (ISA 570) ──
    gc_indicators, gc_metrics = _gc_financial_indicators(items, ratios)
    extraction["going_concern_assessment"] = {
        "financial_indicators": gc_indicators,
        "severity": _gc_severity(len(gc_indicators), gc_metrics.get("equity")),
        "non_financial_signal_count": len(nf_signals),
        "metrics": gc_metrics,
    }
    if gc_indicators:
        fg, figg = _gc_finding(gc_indicators, gc_metrics, nf_signals, period_label)
        findings.append(fg)
        results.append(make_result("GC-02", "Financial going-concern assessment",
                                   "going_concern", "flag", fg["risk_rating"], figg,
                                   message="; ".join(gc_indicators),
                                   details={"non_financial_signal_count": len(nf_signals)},
                                   finding=fg))
    else:
        pass_metrics = dict(gc_metrics)
        pass_metrics.update({"indicators": [], "indicator_count": 0,
                             "non_financial_signal_count": len(nf_signals)})
        results.append(make_result("GC-02", "Financial going-concern assessment",
                                   "going_concern", "pass", metrics=pass_metrics,
                                   message="No adverse financial going-concern "
                                           "indicators in the extracted draft FS "
                                           f"({len(nf_signals)} non-financial signal(s) "
                                           "reported separately by GC-01)."))

    pl_flags = [f for f in _horizontal_flags(items, sig_abs, threshold_pct)
                if f["section"] in ("pl", "relationship")]
    bs_flags = [f for f in _horizontal_flags(items, sig_abs, threshold_pct)
                if f["section"] == "bs"]
    ratio_flags = _ratio_flags(ratios)
    # margin ratios belong to the P&L finding; position/coverage ratios to the SoFP one
    ratio_pl = [f for f in ratio_flags if f["item"].endswith("margin_pct")]
    ratio_bs = [f for f in ratio_flags if not f["item"].endswith("margin_pct")]
    pl_all, bs_all = pl_flags + ratio_pl, bs_flags + ratio_bs

    if pl_all or bs_all:
        f1, fig1 = _pl_finding(pl_all, ratios, extraction, materiality or {},
                               period_label, threshold_pct)
        f2, fig2 = _bs_finding(bs_all, ratios, extraction,
                               materiality or {}, period_label, threshold_pct)
        findings += [f1, f2]
        results.append(make_result("PA-01", "P&L fluctuation analytics", "preliminary_analytics",
                                   "flag", f1["risk_rating"], fig1,
                                   message=f"{len(pl_all)} significant income-statement movement(s).",
                                   details={"flags": pl_all}, finding=f1))
        results.append(make_result("PA-02", "SoFP movement & ratio analytics", "preliminary_analytics",
                                   "flag", f2["risk_rating"], fig2,
                                   message=f"{len(bs_all)} significant position/"
                                           f"ratio movement(s).",
                                   details={"flags": bs_all}, finding=f2))
    else:
        results.append(make_result("PA-01", "P&L fluctuation analytics", "preliminary_analytics",
                                   "pass", metrics={"thresholds": {"abs": sig_abs, "pct": threshold_pct}},
                                   message="No significant income-statement fluctuations."))
        results.append(make_result("PA-02", "SoFP movement & ratio analytics", "preliminary_analytics",
                                   "pass", metrics={"thresholds": {"abs": sig_abs, "pct": threshold_pct}},
                                   message="No significant position or ratio deteriorations."))

    if balance.get("difference") is not None and not balance["balances"]:
        f3, fig3 = _balance_finding(balance, extraction, period_label)
        findings.append(f3)
        results.append(make_result("PA-03", "Balance integrity check", "preliminary_analytics",
                                   "flag", f3["risk_rating"], fig3,
                                   message=f"Draft FS difference {balance['difference']:,.0f}.",
                                   finding=f3))
    else:
        results.append(make_result("PA-03", "Balance integrity check", "preliminary_analytics",
                                   "pass", metrics=balance,
                                   message="Draft statement of financial position balances."))

    if completeness["missing_components"]:
        f5, fig5 = _completeness_finding(completeness, extraction, period_label)
        findings.append(f5)
        results.append(make_result("PA-05", "Draft FS completeness review",
                                   "preliminary_analytics", "flag", f5["risk_rating"],
                                   fig5, message="Missing: "
                                   + "; ".join(completeness["missing_components"]),
                                   finding=f5))
    else:
        results.append(make_result("PA-05", "Draft FS completeness review",
                                   "preliminary_analytics", "pass",
                                   metrics={"components_found": sorted(completeness["components_found"].values()),
                                            "comparatives_present": completeness["comparatives_present"]},
                                   message="Draft FS package contains all core components."))

    extraction["significance_threshold_abs"] = round(sig_abs, 2)
    extraction["percentage_threshold_pct"] = threshold_pct
    return {"results": results, "findings": findings, "extraction": extraction}


def has_usable_financials(dataset: dict) -> bool:
    """True when structured financial data (TB/GL upload or integration) already
    feeds the financial test modules — preliminary analytics then adds noise,
    not value."""
    ds = dataset or {}
    return bool(ds.get("trial_balance")) or len(ds.get("journals") or []) >= 5
