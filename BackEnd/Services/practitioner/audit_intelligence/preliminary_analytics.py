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
  2. ANALYSE   — ISA 520 preliminary analytics over the extracted figures:
                 horizontal movements (materiality- AND percentage-significant),
                 common-size shifts, relationship consistency checks
                 (receivables vs revenue, inventory vs cost of sales, payables
                 vs cost of sales), ratio movements (margins, liquidity,
                 gearing, interest cover, working-capital days) and a balance
                 integrity check (assets = equity + liabilities).
  3. FLAG      — emit findings in the exact audit_ai_findings payload shape
                 (test ids PA-01..PA-04) with supporting figures, ISA refs,
                 suggested procedures and alternative explanations, so the
                 existing review workflow (accept → procedures) applies.

Everything is deterministic (rule_based provider, like the rest of the engine).
Text extraction of arbitrary FS layouts is heuristic — every finding states the
extraction basis and the missing-evidence path to a machine-readable TB.
"""

import re
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.analytics.common import (
    finding_payload, make_result, pct,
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
    ("profit_before_tax", "pl", "subtotal", [r"^profit before (income )?tax\b"]),
    ("income_tax", "pl", "item", [r"^income tax expense\b", r"^tax(ation)?\b"]),
    ("profit_for_year", "pl", "subtotal", [r"^profit for the (year|period)\b",
                                           r"^net (profit|income)\b"]),
    # statement of financial position — assets
    ("ppe", "bs", "item", [r"^property,? plant (and|&) equipment\b", r"^ppe\b",
                           r"^fixed assets\b"]),
    ("intangibles", "bs", "item", [r"^intangible assets?\b", r"^goodwill\b"]),
    ("inventories", "bs", "item", [r"^(inventories|inventory|stock(s| on hand)?)\b"]),
    ("receivables", "bs", "item", [r"^trade (and other )?receivables\b",
                                   r"^(accounts? )?receivable(s)?\b", r"^debtors\b"]),
    ("cash", "bs", "item", [r"^cash (and cash equivalents|and bank balances|at bank)?\b",
                            r"^bank (balances|accounts?)\b"]),
    ("total_current_assets", "bs", "subtotal", [r"^total current assets\b"]),
    ("total_assets", "bs", "subtotal", [r"^total assets\b"]),
    # statement of financial position — equity & liabilities
    ("payables", "bs", "item", [r"^trade (and other )?payables\b",
                                r"^(accounts? )?payable(s)?\b", r"^creditors\b"]),
    ("borrowings", "bs", "item", [r"^(long.?term |short.?term )?(borrowings|loans?|debt)\b"]),
    ("provisions", "bs", "item", [r"^(provisions|contract liabilities|deferred income)\b"]),
    ("total_liabilities", "bs", "subtotal", [r"^total liabilities\b"]),
    ("share_capital", "bs", "item", [r"^(share capital|stated capital|ordinary share capital)\b"]),
    ("retained_earnings", "bs", "item", [r"^(retained (earnings|income|profits)|accumulated (profits|losses))\b"]),
    ("total_equity", "bs", "subtotal", [r"^(total equity|shareholders? (equity|funds)|members'? interest)\b"]),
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


def parse_financial_statements(documents: list, column_order: str = "current_first") -> dict:
    """Extract current + comparative figures from uploaded document text.

    Layout assumption (documented, configurable): FS lines read
    'Label … <current> <prior>' — IFRS presentation. column_order="prior_first"
    flips the columns for Statements presented the other way round.
    """
    items: dict = {}
    sources: list = []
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
    core_found = CORE_ITEMS & set(items)
    return {
        "status": ("parsed" if items else
                   "no_financial_content" if text_found else "no_documents"),
        "items": items,
        "source_document_ids": sources,
        "core_items_found": sorted(core_found),
        "completeness": f"{len(core_found)}/{len(CORE_ITEMS)} core line items",
        "column_order": column_order,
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
    """Ratios computable from extracted FS lines — None when inputs missing."""
    def div(a, b):
        return round(a / b, 4) if (a is not None and b) else None
    rev_c, rev_p = _g(items, "revenue"), _g(items, "revenue", "prior")
    cos_c, cos_p = _g(items, "cost_of_sales"), _g(items, "cost_of_sales", "prior")
    gp_c = _g(items, "gross_profit") or (
        rev_c - cos_c if (rev_c is not None and cos_c is not None) else None)
    gp_p = _g(items, "gross_profit", "prior") or (
        rev_p - cos_p if (rev_p is not None and cos_p is not None) else None)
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
        "interest_cover_x": {"current": div(((pbt_c or 0) + (fc_c or 0)) if fc_c else None, fc_c),
                             "prior": div(((pbt_p or 0) + (fc_p or 0)) if fc_p else None, fc_p)},
        "inventory_days": {"current": div(inv_c, cos_c and cos_c / 365.0),
                           "prior": div(inv_p, cos_p and cos_p / 365.0)},
        "receivable_days": {"current": div(rec_c, rev_c and rev_c / 365.0),
                            "prior": div(rec_p, rev_p and rev_p / 365.0)},
    }
    return ratios


def _balance_check(items: dict) -> dict:
    assets = _g(items, "total_assets") or _sum_or_none(
        _g(items, "ppe"), _g(items, "intangibles"), _g(items, "total_current_assets"))
    liab = (_g(items, "total_liabilities")
            or _sum_or_none(_g(items, "payables"), _g(items, "borrowings"), _g(items, "provisions")))
    equity = (_g(items, "total_equity")
              or _sum_or_none(_g(items, "share_capital"), _g(items, "retained_earnings")))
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
        np_ = pct(n["current"], n["prior"])
        dp_ = pct(d["current"], d["prior"])
        if np_ is None or dp_ is None or (np_ - dp_) < gap_pp:
            continue
        flags.append({"item": f"{num_key}_vs_{den_key}", "current": n["current"],
                      "prior": n["prior"], "movement_pct": round(np_ - dp_, 2),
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
# Public entry point (wired into run_service._execute_run_worker)
# ─────────────────────────────────────────────────────────────────────────────
def run_preliminary_analytics(documents: list, materiality: Optional[dict] = None,
                              period_label: str = "",
                              column_order: str = "current_first") -> dict:
    """ISA 520 preliminary analytics over uploaded draft financial statements.

    Returns {"results": [...], "findings": [...], "extraction": {...}} in the
    same shapes the analysis engine produces, so run_service can merge them.
    """
    extraction = parse_financial_statements(documents, column_order=column_order)
    results: list = []
    findings: list = []
    if extraction["status"] == "no_documents":
        return {"results": results, "findings": findings, "extraction": extraction}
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
        return {"results": results, "findings": findings, "extraction": extraction}

    items = extraction["items"]
    revenue = _g(items, "revenue")
    sig_abs = _sig_threshold(materiality, revenue)
    threshold_pct = 20.0
    ratios = _ratio_block(items)
    balance = _balance_check(items)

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

    extraction["significance_threshold_abs"] = round(sig_abs, 2)
    extraction["percentage_threshold_pct"] = threshold_pct
    return {"results": results, "findings": findings, "extraction": extraction}


def has_usable_financials(dataset: dict) -> bool:
    """True when structured financial data (TB/GL upload or integration) already
    feeds the financial test modules — preliminary analytics then adds noise,
    not value."""
    ds = dataset or {}
    return bool(ds.get("trial_balance")) or len(ds.get("journals") or []) >= 5
