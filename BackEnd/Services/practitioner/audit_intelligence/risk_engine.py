"""FinSage AI Audit Intelligence — risk scoring, assertion mapping, ISA library.

Transparent, explainable methodology (plan §10.2-10.4):

* Risk rating = f(impact vs materiality, indicator count, fraud relevance,
  data reliability) — the formula is documented and deterministic. The AI
  confidence score is kept SEPARATE from the auditor's assessed risk.
* Assertion mapping from risk category to the affected financial statement
  assertions (plan §10.3).
* A controlled ISA reference library with paragraph-level references (§10.4).
* Suggested audit procedures per risk category (§12.2) — auditors can modify,
  approve and assign them.
"""
from __future__ import annotations

from typing import Optional

RATING_ORDER = ["critical", "high", "medium", "low", "informational"]

# ── Assertion mapping (plan §10.3) ───────────────────────────────────────────
ASSERTION_MAP = {
    "revenue_recognition": ["occurrence", "accuracy", "cut-off", "presentation"],
    "cut_off": ["cut-off", "occurrence"],
    "expense_understatement": ["completeness", "cut-off", "accuracy"],
    "receivables": ["existence", "valuation", "rights and obligations"],
    "payables": ["completeness", "valuation", "rights and obligations"],
    "inventory": ["existence", "valuation", "completeness"],
    "fixed_assets": ["existence", "valuation", "rights and obligations"],
    "payroll": ["completeness", "accuracy", "cut-off"],
    "bank_cash": ["existence", "completeness", "accuracy"],
    "journal_entry": ["occurrence", "accuracy", "cut-off", "classification"],
    "transactions": ["occurrence", "completeness", "accuracy"],
    "statistics": ["occurrence", "accuracy"],
    "user_behaviour": ["occurrence"],
    "documentation": ["classification", "presentation"],
    "earnings_quality": ["occurrence", "valuation", "completeness"],
    "trend_analysis": ["occurrence", "valuation", "completeness"],
    "related_parties": ["rights and obligations", "valuation", "presentation"],
    "going_concern": ["presentation", "valuation"],
    "estimates": ["valuation", "presentation"],
    "business_risk": ["occurrence", "valuation", "presentation"],
    "general": ["occurrence", "completeness", "accuracy"],
}

# ── Controlled ISA library (plan §10.4) — paragraph refs preserved ───────────
ISA_LIBRARY = {
    "ISA 200": "Overall objectives of the independent auditor (2007, clarified standard)",
    "ISA 230": "Audit documentation",
    "ISA 240": "The auditor's responsibilities relating to fraud in an audit of financial statements",
    "ISA 250": "Consideration of laws and regulations in an audit of financial statements",
    "ISA 260": "Communication with those charged with governance",
    "ISA 265": "Communicating deficiencies in internal control to those charged with governance and management",
    "ISA 315": "Identifying and assessing the risks of material misstatement (Revised 2019)",
    "ISA 320": "Materiality in planning and performing an audit",
    "ISA 330": "The auditor's responses to assessed risks",
    "ISA 450": "Evaluation of misstatements identified during the audit",
    "ISA 500": "Audit evidence",
    "ISA 501": "Audit evidence — specific considerations for selected items",
    "ISA 505": "External confirmations",
    "ISA 520": "Analytical procedures",
    "ISA 530": "Audit sampling",
    "ISA 540": "Auditing accounting estimates and related disclosures (Revised 2019)",
    "ISA 550": "Related parties",
    "ISA 560": "Subsequent events",
    "ISA 570": "Going concern (Revised 2015)",
    "ISA 580": "Written representations",
}

DEFAULT_PROCEDURES = [
    "Discuss the indicator with management and corroborate the explanation with evidence.",
    "Extend substantive procedures over the affected accounts.",
]

CATEGORY_PROCEDURES = {
    "revenue_recognition": [
        "Test a sample of revenue transactions to dispatch/delivery evidence (occurrence).",
        "Perform cut-off testing on the last and first five transactions of adjacent periods.",
        "Reconcile revenue to VAT returns and subsequent cash receipts.",
    ],
    "expense_understatement": [
        "Perform a search for unrecorded liabilities (subsequent payments review).",
        "Investigate accounts with declining balances against business activity.",
    ],
    "receivables": [
        "Age the receivables and test the expected credit loss assumptions.",
        "Confirm risk-selected balances directly with customers (ISA 505).",
    ],
    "payables": [
        "Reconcile supplier statements to the ledger.",
        "Search for unrecorded liabilities using subsequent payments.",
    ],
    "inventory": [
        "Attend the physical count and reconcile to the ledger.",
        "Test net realisable value against post-year-end selling prices.",
    ],
    "fixed_assets": [
        "Reconcile the asset register to the ledger; verify additions to invoices.",
        "Recalculate depreciation and review changes in useful lives.",
    ],
    "payroll": [
        "Reconcile payroll expense to the payroll registers and related liabilities.",
    ],
    "bank_cash": [
        "Re-perform the year-end bank reconciliation for each account.",
        "Review stale reconciling items and post-year-end clearing.",
    ],
    "journal_entry": [
        "Inspect support and approvals for the flagged journal entries.",
        "Corroborate the entries' business substance with independent evidence.",
    ],
    "transactions": [
        "Trace the flagged transactions to underlying documents and authorisations.",
    ],
    "earnings_quality": [
        "Construct the cash flow statement and reconcile to reported earnings.",
        "Review large accruals and their post-year-end reversals.",
    ],
    "going_concern": [
        "Obtain management's 12-month cash flow forecast and assess its assumptions.",
        "Review loan covenant compliance and available facilities.",
    ],
    "related_parties": [
        "Obtain a complete related-party listing and assess transaction terms.",
    ],
    "estimates": [
        "Test the assumptions behind the changed estimates and perform a retrospective review.",
    ],
    "trend_analysis": [
        "Corroborate the flagged trend with external data and management discussion.",
    ],
    "cut_off": [
        "Match year-end transactions to delivery evidence and post-year-end reversals.",
    ],
    "business_risk": [
        "Assess the flagged concentration for valuation and going-concern implications.",
    ],
    "documentation": [
        "Enquire about the purpose of the undocumented records and complete the audit trail.",
    ],
    "statistics": [
        "Inspect the flagged statistical outliers and confirm their business substance.",
    ],
    "user_behaviour": [
        "Discuss the posting patterns with the responsible users and review approvals.",
    ],
}


def score_finding(impact: Optional[float], materiality: dict,
                  indicator_count: int = 1, fraud_relevant: bool = False,
                  data_reliability: str = "medium") -> str:
    """Transparent severity computation (plan §10.2).

    impact/materiality ratio drives the base rating; indicator count and fraud
    relevance escalate; poor data reliability escalates one level (less
    reliable evidence -> more risk of undetected misstatement).
    """
    base = "low"
    overall = materiality.get("overall") if isinstance(materiality, dict) else None
    if impact and overall and overall > 0:
        ratio = abs(impact) / overall
        if ratio >= 1.0:
            base = "critical"
        elif ratio >= 0.5:
            base = "high"
        elif ratio >= 0.15:
            base = "medium"
        elif ratio >= 0.05:
            base = "low"
        else:
            base = "informational"
    elif impact and abs(impact) > 100000:
        base = "high"
    elif impact and abs(impact) > 10000:
        base = "medium"

    if indicator_count >= 3 and base not in ("critical",):
        base = _escalate(base)
    if fraud_relevant and base in ("medium", "low", "informational"):
        base = _escalate(base)
    if data_reliability == "low" and base in ("medium", "low", "informational"):
        base = _escalate(base)
    return base


def _escalate(rating: str) -> str:
    idx = RATING_ORDER.index(rating) if rating in RATING_ORDER else 2
    return RATING_ORDER[max(idx - 1, 0)]


def resolve_assertions(category: str, override=None) -> list[str]:
    if override:
        return list(override)
    return list(ASSERTION_MAP.get(category, ASSERTION_MAP["general"]))


def resolve_isa_refs(category: str, override=None) -> list[dict]:
    if override:
        return [dict(o) for o in override if isinstance(o, dict)]
    pairs = {
        "revenue_recognition": [("ISA 240", "par. 26-32"), ("ISA 315", "par. 26"), ("ISA 450", "par. 5-8")],
        "expense_understatement": [("ISA 240", "par. 25"), ("ISA 500", "par. 8-10")],
        "receivables": [("ISA 505", "par. 5-14"), ("ISA 540", "par. 5-14")],
        "payables": [("ISA 500", "par. 8-10"), ("ISA 560", "par. 5-10")],
        "inventory": [("ISA 501", "par. 4-9"), ("ISA 540", "par. 5-14")],
        "fixed_assets": [("ISA 500", "par. 8-10"), ("ISA 540", "par. 5-14")],
        "journal_entry": [("ISA 240", "par. 31-32"), ("ISA 330", "par. 8-10")],
        "transactions": [("ISA 530", "par. 5-12")],
        "earnings_quality": [("ISA 520", "par. 5-9")],
        "going_concern": [("ISA 570", "par. 8-18")],
        "related_parties": [("ISA 550", "par. 10-20")],
        "estimates": [("ISA 540", "par. 5-14")],
        "cut_off": [("ISA 240", "par. 26-32"), ("ISA 330", "par. 8-10")],
        "statistics": [("ISA 520", "par. 5-9"), ("ISA 530", "par. 5-12")],
        "user_behaviour": [("ISA 240", "par. 31-32")],
        "documentation": [("ISA 230", "par. 6-8")],
        "trend_analysis": [("ISA 520", "par. 5-9")],
        "business_risk": [("ISA 315", "par. 26"), ("ISA 570", "par. 8-18")],
    }
    out = []
    for code, ref in pairs.get(category, [("ISA 500", "par. 8-10"), ("ISA 520", "par. 5-9")]):
        out.append({"standard": code, "reference": ref,
                    "note": ISA_LIBRARY.get(code, "")})
    return out


def resolve_procedures(category: str, override=None) -> list[str]:
    if override:
        return [str(o) for o in override]
    return list(CATEGORY_PROCEDURES.get(category, DEFAULT_PROCEDURES))


def apply_risk_scoring(finding: dict, materiality: dict) -> dict:
    """Normalise a finding payload: fill assertions/ISA refs/procedures defaults,
    recompute the rating transparently when impact is available. Mutates and
    returns the finding dict."""
    category = finding.get("risk_category") or "general"
    finding["risk_category"] = category
    if not finding.get("assertions"):
        finding["assertions"] = resolve_assertions(category)
    if not finding.get("isa_refs"):
        finding["isa_refs"] = resolve_isa_refs(category)
    if not finding.get("suggested_procedures"):
        finding["suggested_procedures"] = resolve_procedures(category)
    if finding.get("financial_impact") and materiality:
        finding["risk_rating"] = score_finding(
            float(finding["financial_impact"]),
            materiality,
            indicator_count=int(finding.get("supporting_figures", {}).get("indicator_count") or 1),
            fraud_relevant=category in ("revenue_recognition", "journal_entry",
                                        "expense_understatement", "cut_off"),
        )
    if not finding.get("risk_rating"):
        finding["risk_rating"] = "medium"
    return finding
