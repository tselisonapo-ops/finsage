"""FinSage AI Audit Intelligence — financial statement risk tests (Phase 7).

Deterministic tests for revenue recognition risk, expense understatement,
receivables / inventory manipulation, liability understatement, earnings
quality and multi-year trends. The engine produces RISK INDICATORS, never
accusations or automatic fraud conclusions (plan §7).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.analytics.common import (
    _num, make_result, finding_payload, pct, z_scores,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import (
    classify_tb, class_total, compute_ratio_set,
)

ISA_REVENUE = [{"standard": "ISA 240", "reference": "par. 26-32",
                "note": "fraud risk factors — revenue recognition presumption"},
               {"standard": "ISA 315", "reference": "par. 26",
                "note": "identified risks of material misstatement"}]
ISA_EXPENSE = [{"standard": "ISA 240", "reference": "par. 25",
                "note": "fraud risk — pressure to understate expenses"},
               {"standard": "ISA 500", "reference": "par. 8-10",
                "note": "audit evidence — reliability"}]
ISA_EQ = [{"standard": "ISA 520", "reference": "par. 5-9",
           "note": "analytical procedures"}]


def _fmt(x) -> str:
    return f"{_num(x):,.2f}"


# ─────────────────────────────────────────────────────────────────────────────
# 7.1 Revenue recognition risk
# ─────────────────────────────────────────────────────────────────────────────
def test_revenue_growth(dataset: dict, classified: dict, prior_classified: Optional[dict]) -> dict:
    tid = "REV-01"
    if not prior_classified:
        return make_result(tid, "Revenue growth vs prior year", "revenue", "skipped",
                           message="No prior-period data available.")
    cur_rev = class_total(classified, "revenue")
    prior_rev = class_total(prior_classified, "revenue")
    change = pct(cur_rev, prior_rev)
    metrics = {"current_revenue": round(cur_rev, 2), "prior_revenue": round(prior_rev, 2),
               "growth_pct": change}
    if change is not None and change > 20.0:
        sev = "high" if change > 50.0 else "medium"
        return make_result(
            tid, "Revenue growth vs prior year", "revenue", "flag", sev, metrics,
            message=f"Revenue grew {change:.1f}% year-on-year "
                    f"({_fmt(prior_rev)} -> {_fmt(cur_rev)}), exceeding the 20% indicator threshold.",
            details={"accounts": [a for a in (classified.get("revenue", {}).get("accounts") or [])][:20]},
            finding=finding_payload(
                tid, "Unusual revenue growth compared with the prior year", "revenue_recognition",
                sev,
                f"Revenue increased by {change:.1f}% ({_fmt(prior_rev)} to {_fmt(cur_rev)}). "
                "Rapid growth without corresponding evidence may indicate early recognition, "
                "fictitious sales or cut-off errors.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("revenue", {}).get("accounts") or [])][:20],
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=round(cur_rev - prior_rev, 2),
                supporting_figures={"current_revenue": round(cur_rev, 2),
                                    "prior_revenue": round(prior_rev, 2),
                                    "growth_pct": change},
                assertions=["occurrence", "accuracy", "cut-off"],
                isa_refs=ISA_REVENUE,
                suggested_procedures=[
                    "Obtain a revenue breakdown by month and by product/service line and "
                    "corroborate growth drivers with management.",
                    "Test a sample of year-end and large sales invoices to dispatch/delivery "
                    "evidence (occurrence and cut-off).",
                    "Perform subsequent receipts testing on revenue recognised near year-end.",
                    "Review credit notes issued after the reporting date for reversals of "
                    "year-end sales.",
                ],
                missing_evidence="Delivery notes, signed contracts, post-year-end cash receipts.",
                alternative_explanations=[
                    "Genuine business expansion or new contracts.",
                    "Price increases or new product lines.",
                    "Prior-year figure affected by an incomplete ledger history.",
                ],
                ai_confidence=70.0))
    return make_result(tid, "Revenue growth vs prior year", "revenue", "pass",
                       metrics=metrics,
                       message=f"Revenue movement of {change if change is not None else 'n/a'}% "
                               "is within the indicator threshold.")


def test_receivables_vs_revenue(dataset: dict, classified: dict,
                                prior_classified: Optional[dict]) -> dict:
    tid = "REV-02"
    if not prior_classified:
        return make_result(tid, "Receivables growth vs revenue growth", "revenue", "skipped",
                           message="No prior-period data available.")
    cur_ar = class_total(classified, "receivables")
    prior_ar = class_total(prior_classified, "receivables")
    cur_rev = class_total(classified, "revenue")
    prior_rev = class_total(prior_classified, "revenue")
    ar_growth = pct(cur_ar, prior_ar)
    rev_growth = pct(cur_rev, prior_rev)
    metrics = {"receivables_growth_pct": ar_growth, "revenue_growth_pct": rev_growth,
               "current_receivables": round(cur_ar, 2), "prior_receivables": round(prior_ar, 2),
               "dso_current": round(365 * cur_ar / cur_rev, 1) if cur_rev else None,
               "dso_prior": round(365 * prior_ar / prior_rev, 1) if prior_rev else None}
    if ar_growth is not None and rev_growth is not None and ar_growth > rev_growth + 10.0:
        sev = "high" if ar_growth > rev_growth + 25.0 else "medium"
        return make_result(
            tid, "Receivables growth vs revenue growth", "revenue", "flag", sev, metrics,
            message=f"Receivables grew {ar_growth:.1f}% while revenue grew {rev_growth:.1f}% — "
                    "collections are not keeping pace with billed revenue.",
            finding=finding_payload(
                tid, "Receivables growing faster than revenue", "revenue_recognition", sev,
                f"Receivables increased {ar_growth:.1f}% versus revenue growth of "
                f"{rev_growth:.1f}%. This pattern is associated with channel stuffing, "
                "early revenue recognition or collectability problems.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("receivables", {}).get("accounts") or [])][:20],
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=round(cur_ar - prior_ar, 2),
                supporting_figures=metrics,
                assertions=["occurrence", "valuation", "rights_and_obligations"],
                isa_refs=ISA_REVENUE + [{"standard": "ISA 550", "reference": "par. 12-14",
                                         "note": "related parties may explain unusual sales"}],
                suggested_procedures=[
                    "Perform receivables ageing and discuss long-outstanding balances.",
                    "Test subsequent cash receipts for year-end receivables.",
                    "Confirm a risk-based selection of year-end balances directly with customers.",
                    "Review post-year-end credit notes and sales returns.",
                ],
                missing_evidence="Receivables ageing schedule, subsequent receipts listing.",
                alternative_explanations=[
                    "Changed credit terms granted to customers.",
                    "A large contracted sale billed at year-end.",
                    "Customer payment pattern changes (seasonality).",
                ],
                ai_confidence=68.0))
    return make_result(tid, "Receivables growth vs revenue growth", "revenue", "pass",
                       metrics=metrics, message="Receivables growth is consistent with revenue growth.")


def test_revenue_vs_cash(dataset: dict, classified: dict, extras: dict,
                         prior_classified: Optional[dict]) -> dict:
    tid = "REV-03"
    # FIX 2026-12-24 (engagement 23 run #38): external-mode runs held no
    # module receipts, but the parsed GL journals DO describe collections —
    # each journal that debits cash and credits receivables settles customer
    # balances (schedule_datasets.ledger_receipts). Fall back to them with
    # the derivation named in the metrics.
    receipts = extras.get("receipts") or []
    basis = "integrated receipts module"
    if not receipts:
        receipts = extras.get("ledger_receipts") or []
        basis = "ledger cash-vs-receivables journals"
    cur_rev = class_total(classified, "revenue")
    if not receipts or not cur_rev:
        return make_result(tid, "Revenue vs cash collections", "revenue", "skipped",
                           message="No receipts data or no revenue — cash-conversion test not run.")
    pe = str(dataset.get("period_end") or "")
    year = int(pe[:4]) if pe[:4].isdigit() else None
    collections = 0.0
    for r in receipts:
        rd = str(r.get("receipt_date") or "")
        if year and rd[:4] == str(year):
            collections += _num(r.get("amount"))
    metrics = {"revenue": round(cur_rev, 2), "cash_collections_year": round(collections, 2),
               "collections_ratio": round(collections / cur_rev, 3) if cur_rev else None,
               "receipts_count": len(receipts), "receipts_basis": basis}
    ratio = metrics["collections_ratio"]
    if ratio is not None and ratio < 0.75:
        sev = "high" if ratio < 0.55 else "medium"
        return make_result(
            tid, "Revenue vs cash collections", "revenue", "flag", sev, metrics,
            message=f"Cash collections for the year are only {ratio * 100:.0f}% of recognised revenue.",
            finding=finding_payload(
                tid, "Revenue not supported by corresponding cash collections", "revenue_recognition",
                sev,
                f"Revenue of {_fmt(cur_rev)} was recognised while cash collections were only "
                f"{_fmt(collections)} ({ratio * 100:.0f}%). Persistent gaps between revenue and "
                "collections can indicate fictitious or premature revenue.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("revenue", {}).get("accounts") or [])][:10],
                period_label=pe,
                financial_impact=round(cur_rev - collections, 2),
                supporting_figures=metrics,
                assertions=["occurrence", "valuation"],
                isa_refs=ISA_REVENUE,
                suggested_procedures=[
                    "Reconcile revenue to VAT returns and bank deposits.",
                    "Test subsequent receipts for material year-end invoices.",
                    "Investigate large receivables without subsequent settlement.",
                ],
                missing_evidence="Bank statements, VAT returns, customer confirmations.",
                alternative_explanations=[
                    "Normal credit terms with year-end billing concentration.",
                    "Collections recorded in a different bank account not included in receipts.",
                ],
                ai_confidence=60.0))
    return make_result(tid, "Revenue vs cash collections", "revenue", "pass", metrics=metrics,
                       message="Cash collections are consistent with recognised revenue.")


def test_year_end_sales(dataset: dict, classified: dict, extras: dict) -> dict:
    tid = "REV-04"
    # FIX 2026-12-24 (engagement 23 run #38): when no invoice listing exists,
    # the GL revenue credits still form a dated billing population
    # (ledger_billing_entries — journal-level, no customer attribution). The
    # concentration arithmetic is valid on them; the basis is stated in the
    # metrics so the population is never mistaken for an invoice listing.
    invoices = extras.get("invoices") or []
    basis = "invoice listing"
    if not invoices:
        invoices = extras.get("ledger_billing_entries") or []
        basis = "ledger billing entries (journal-level)"
    if not invoices:
        return make_result(tid, "Year-end sales concentration", "revenue", "skipped",
                           message="No invoice or billing data available.")
    pe = str(dataset.get("period_end") or "")
    try:
        period_end = date.fromisoformat(pe[:10])
    except ValueError:
        return make_result(tid, "Year-end sales concentration", "revenue", "skipped",
                           message="Reporting period end not available.")
    window_end = period_end
    window_start = period_end - timedelta(days=30)
    last30_total, last7_total, year_total = 0.0, 0.0, 0.0
    last30_invoices = []
    for inv in invoices:
        d = str(inv.get("invoice_date") or "")[:10]
        amt = _num(inv.get("total_amount"))
        status = str(inv.get("status") or "").lower()
        if status in ("draft", "cancelled", "void"):
            continue
        year_total += amt
        try:
            inv_date = date.fromisoformat(d)
        except ValueError:
            continue
        if window_start <= inv_date <= window_end:
            last30_total += amt
            last30_invoices.append(inv)
            if (period_end - inv_date).days <= 7:
                last7_total += amt
    metrics = {
        "year_total_invoiced": round(year_total, 2),
        "last30_days_invoiced": round(last30_total, 2),
        "last7_days_invoiced": round(last7_total, 2),
        "last30_pct": round(last30_total / year_total * 100, 2) if year_total else None,
        "last7_pct": round(last7_total / year_total * 100, 2) if year_total else None,
        "invoice_count": len(invoices),
        "population_basis": basis,
    }
    pct30 = metrics["last30_pct"] or 0.0
    if pct30 > 25.0 and year_total > 0:
        sev = "high" if pct30 > 40.0 else "medium"
        sample = sorted(last30_invoices, key=lambda i: -_num(i.get("total_amount")))[:10]
        return make_result(
            tid, "Year-end sales concentration", "revenue", "flag", sev, metrics,
            message=f"{pct30:.1f}% of the year's invoicing occurred in the final 30 days.",
            sample_size=len(last30_invoices),
            details={"largest_last_30_days": [
                {"id": i.get("id"), "number": i.get("number"), "date": str(i.get("invoice_date")),
                 "amount": _num(i.get("total_amount")), "customer_id": i.get("customer_id")}
                for i in sample]},
            finding=finding_payload(
                tid, "Sales concentrated immediately before the reporting date", "cut_off", sev,
                f"{pct30:.1f}% of annual invoicing ({_fmt(last30_total)}) occurred in the last 30 "
                "days of the year. Year-end sales spikes are a recognised cut-off and "
                "fictitious-revenue risk indicator.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("revenue", {}).get("accounts") or [])][:10],
                period_label=pe,
                financial_impact=round(last30_total, 2),
                supporting_figures=metrics,
                source_refs=[{"source_table": "invoices", "source_id": i.get("id"),
                              "document_ref": i.get("number")} for i in sample],
                assertions=["cut_off", "occurrence"],
                isa_refs=ISA_REVENUE,
                suggested_procedures=[
                    "Test cut-off: match the last 30 days' invoices to dispatch/delivery records.",
                    "Verify subsequent credit notes and returns after year-end.",
                    "Confirm the largest year-end invoices with the relevant customers.",
                ],
                missing_evidence="Dispatch documents, customer confirmations, subsequent credits.",
                alternative_explanations=[
                    "Seasonal business cycle.",
                    "A single large contracted delivery completed at year-end.",
                ],
                ai_confidence=62.0))
    return make_result(tid, "Year-end sales concentration", "revenue", "pass", metrics=metrics,
                       message="No unusual year-end sales concentration.")


# ─────────────────────────────────────────────────────────────────────────────
# 7.2 Expense understatement risk
# ─────────────────────────────────────────────────────────────────────────────
def test_depreciation_vs_ppe(dataset: dict, classified: dict, prior_classified: Optional[dict]) -> dict:
    tid = "EXP-01"
    if not prior_classified:
        return make_result(tid, "Depreciation vs PPE movements", "expense", "skipped",
                           message="No prior-period data available.")
    cur_dep = class_total(classified, "depreciation")
    prior_dep = class_total(prior_classified, "depreciation")
    cur_ppe = class_total(classified, "fixed_assets")
    prior_ppe = class_total(prior_classified, "fixed_assets")
    dep_change = pct(cur_dep, prior_dep)
    ppe_change = pct(cur_ppe, prior_ppe)
    metrics = {"depreciation_current": round(cur_dep, 2), "depreciation_prior": round(prior_dep, 2),
               "depreciation_change_pct": dep_change,
               "ppe_current": round(cur_ppe, 2), "ppe_prior": round(prior_ppe, 2),
               "ppe_change_pct": ppe_change}
    if dep_change is not None and ppe_change is not None and dep_change < -5.0 and ppe_change > 5.0:
        sev = "high" if dep_change < -15.0 else "medium"
        return make_result(
            tid, "Depreciation vs PPE movements", "expense", "flag", sev, metrics,
            message=f"PPE grew {ppe_change:.1f}% while depreciation fell {dep_change:.1f}%.",
            finding=finding_payload(
                tid, "Depreciation decreased despite increased fixed assets", "expense_understatement",
                sev,
                f"PPE grew {ppe_change:.1f}% ({_fmt(prior_ppe)} -> {_fmt(cur_ppe)}) while the "
                f"depreciation charge moved {dep_change:.1f}%. Depreciation declining against a "
                "growing asset base suggests shortened recognition of asset costs, changed "
                "useful lives or capitalised expenses.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("depreciation", {}).get("accounts") or [])][:10]
                + [a["account_code"] for a in
                   (classified.get("fixed_assets", {}).get("accounts") or [])][:10],
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=round(max(prior_dep - cur_dep, 0.0), 2),
                supporting_figures=metrics,
                assertions=["accuracy", "valuation", "classification"],
                isa_refs=ISA_EXPENSE,
                suggested_procedures=[
                    "Recalculate depreciation for a sample of assets and compare with the register.",
                    "Enquire about useful-life or residual-value changes and assess justification.",
                    "Review capitalisation during the year for items that are repairs in substance.",
                ],
                missing_evidence="Fixed asset register, depreciation schedule, board minutes on policy changes.",
                alternative_explanations=[
                    "Assets acquired late in the year (pro-rata depreciation).",
                    "Fully depreciated assets still in use.",
                    "Disposals replaced by assets with longer lives.",
                ],
                ai_confidence=66.0))
    return make_result(tid, "Depreciation vs PPE movements", "expense", "pass", metrics=metrics,
                       message="Depreciation is consistent with the PPE base.")


def test_expense_ratio_anomalies(dataset: dict, classified: dict,
                                 prior_classified: Optional[dict]) -> dict:
    tid = "EXP-02"
    if not prior_classified:
        return make_result(tid, "Operating expense ratio anomalies", "expense", "skipped",
                           message="No prior-period data available.")
    cur = compute_ratio_set(classified)["derived"]
    pri = compute_ratio_set(prior_classified)["derived"]
    cur_ratio = (cur["opex"] + cur["payroll"]) / cur["revenue"] if cur["revenue"] else None
    pri_ratio = (pri["opex"] + pri["payroll"]) / pri["revenue"] if pri["revenue"] else None
    metrics = {"opex_ratio_current": round(cur_ratio, 4) if cur_ratio is not None else None,
               "opex_ratio_prior": round(pri_ratio, 4) if pri_ratio is not None else None,
               "revenue_current": cur["revenue"], "revenue_prior": pri["revenue"],
               "opex_current": cur["opex"], "opex_prior": pri["opex"]}
    if cur_ratio is not None and pri_ratio is not None and cur_ratio < pri_ratio - 0.05 and cur["revenue"] > pri["revenue"]:
        sev = "high" if cur_ratio < pri_ratio - 0.12 else "medium"
        saved = round((pri_ratio - cur_ratio) * cur["revenue"], 2)
        return make_result(
            tid, "Operating expense ratio anomalies", "expense", "flag", sev, metrics,
            message=f"Operating expense ratio fell from {pri_ratio * 100:.1f}% to "
                    f"{cur_ratio * 100:.1f}% of revenue while revenue grew.",
            finding=finding_payload(
                tid, "Operating expenses declined as a proportion of growing revenue",
                "expense_understatement", sev,
                f"The operating expense ratio improved abnormally ({pri_ratio * 100:.1f}% -> "
                f"{cur_ratio * 100:.1f}%). Expenses that fail to grow with activity may be "
                "deferred, capitalised or unrecorded (completeness risk).",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("opex", {}).get("accounts") or [])][:20],
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=saved,
                supporting_figures=metrics,
                assertions=["completeness", "cut_off", "accuracy"],
                isa_refs=ISA_EXPENSE,
                suggested_procedures=[
                    "Perform expense-wise horizontal analysis and investigate declining accounts.",
                    "Test accruals and payables completeness at year-end (search for unrecorded liabilities).",
                    "Compare expense categories with prior year and with business activity indicators.",
                ],
                missing_evidence="Supplier statements, unpaid invoice listings after year-end.",
                alternative_explanations=[
                    "Efficiency improvements, automation or headcount reduction.",
                    "One-off prior-year costs that did not recur.",
                ],
                ai_confidence=58.0))
    return make_result(tid, "Operating expense ratio anomalies", "expense", "pass", metrics=metrics,
                       message="Operating expense ratio is consistent with the prior year.")


def test_provision_declines(dataset: dict, classified: dict, prior_classified: Optional[dict]) -> dict:
    tid = "EXP-03"
    if not prior_classified:
        return make_result(tid, "Provision and allowance declines", "expense", "skipped",
                           message="No prior-period data available.")
    cur_prov = class_total(classified, "provisions")
    prior_prov = class_total(prior_classified, "provisions")
    cur_ar = class_total(classified, "receivables")
    prior_ar = class_total(prior_classified, "receivables")
    metrics = {"provisions_current": round(cur_prov, 2), "provisions_prior": round(prior_prov, 2),
               "receivables_current": round(cur_ar, 2), "receivables_prior": round(prior_ar, 2),
               "coverage_current": round(cur_prov / cur_ar, 4) if cur_ar else None,
               "coverage_prior": round(prior_prov / prior_ar, 4) if prior_ar else None}
    cov_c, cov_p = metrics["coverage_current"], metrics["coverage_prior"]
    if cov_c is not None and cov_p is not None and cov_c < cov_p * 0.7 and cur_ar >= prior_ar:
        sev = "medium"
        return make_result(
            tid, "Provision and allowance declines", "expense", "flag", sev, metrics,
            message=f"Provision coverage of receivables fell from {cov_p * 100:.1f}% to "
                    f"{cov_c * 100:.1f}% while receivables did not decrease.",
            finding=finding_payload(
                tid, "Bad debt / provision coverage declined while receivables grew",
                "expense_understatement", sev,
                f"Provisions fell from {_fmt(prior_prov)} to {_fmt(cur_prov)} while receivables "
                f"moved from {_fmt(prior_ar)} to {_fmt(cur_ar)}. Reduced allowances and provisions "
                "understate expense and overstate asset values.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("provisions", {}).get("accounts") or [])][:10],
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=round(max(prior_prov - cur_prov, 0.0), 2),
                supporting_figures=metrics,
                assertions=["valuation", "accuracy"],
                isa_refs=ISA_EXPENSE + [{"standard": "ISA 540", "reference": "par. 5-14",
                                         "note": "auditing accounting estimates"}],
                suggested_procedures=[
                    "Assess the expected credit loss model and its assumptions.",
                    "Age the receivables and test whether coverage reflects recoverability.",
                    "Review subsequent settlement of outstanding balances.",
                ],
                missing_evidence="Ageing analysis, ECL assumptions, subsequent receipts.",
                alternative_explanations=[
                    "Improved collection experience supported by data.",
                    "Write-offs during the year reducing both balances.",
                ],
                ai_confidence=60.0))
    return make_result(tid, "Provision and allowance declines", "expense", "pass", metrics=metrics,
                       message="Provision coverage is stable.")


# ─────────────────────────────────────────────────────────────────────────────
# 7.6 Earnings quality (incl. optional Beneish M-Score screening)
# ─────────────────────────────────────────────────────────────────────────────
def test_earnings_quality(dataset: dict, classified: dict, prior_classified: Optional[dict]) -> dict:
    tid = "EQ-01"
    cur = compute_ratio_set(classified)["derived"]
    net_profit = cur["net_profit"]
    revenue = cur["revenue"]
    receivables = cur["receivables"]
    inventory = cur["inventory"]
    cash = cur["cash"]
    payables = cur["payables"]
    total_assets = cur["total_assets"]

    # Cash-flow proxy: change in receivables + inventory (uses) vs payables + provisions (sources)
    if prior_classified:
        pri = compute_ratio_set(prior_classified)["derived"]
        d_ar = receivables - pri["receivables"]
        d_inv = inventory - pri["inventory"]
        d_ap = payables - pri["payables"]
        accruals = d_ar + d_inv - d_ap
        ocf_proxy = net_profit - accruals
    else:
        accruals, ocf_proxy = 0.0, net_profit

    metrics = {
        "net_profit": net_profit,
        "operating_cash_flow_proxy": round(ocf_proxy, 2),
        "accruals": round(accruals, 2),
        "accruals_to_assets": round(accruals / total_assets, 4) if total_assets else None,
        "ocf_to_net_profit": round(ocf_proxy / net_profit, 3) if net_profit else None,
        "receivables_movement": round(receivables - (prior_classified and compute_ratio_set(prior_classified)["derived"]["receivables"] or 0.0), 2),
    }
    flags = []
    if net_profit > 0 and metrics["ocf_to_net_profit"] is not None and metrics["ocf_to_net_profit"] < 0.5:
        flags.append("Operating cash flow (working-capital proxy) is less than half of reported profit")
    acc_ratio = metrics["accruals_to_assets"]
    if acc_ratio is not None and acc_ratio > 0.10:
        flags.append(f"Accruals are {acc_ratio * 100:.1f}% of total assets (high accrual intensity)")
    if flags:
        sev = "high" if len(flags) > 1 else "medium"
        return make_result(
            tid, "Earnings quality — cash conversion", "earnings_quality", "flag", sev, metrics,
            message="; ".join(flags),
            finding=finding_payload(
                tid, "Low earnings quality: profits not converting to operating cash flow",
                "earnings_quality", sev,
                f"Reported net profit of {_fmt(net_profit)} compares with an operating cash flow "
                f"proxy of {_fmt(ocf_proxy)}. Profits consistently above cash generation suggest "
                "aggressive accruals or revenue recognition.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("receivables", {}).get("accounts") or [])][:10],
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=round(max(net_profit - ocf_proxy, 0.0), 2),
                supporting_figures=metrics,
                assertions=["occurrence", "valuation", "completeness"],
                isa_refs=ISA_EQ,
                suggested_procedures=[
                    "Obtain or construct a cash flow statement and compare with reported earnings.",
                    "Review non-cash revenue items and accrual reversals after year-end.",
                    "Corroborate with bank statements and VAT settlements.",
                ],
                missing_evidence="Cash flow statement, bank reconciliations.",
                alternative_explanations=[
                    "Working-capital investment in a growth phase.",
                    "Timing differences from large year-end billings.",
                ],
                ai_confidence=64.0))
    return make_result(tid, "Earnings quality — cash conversion", "earnings_quality", "pass",
                       metrics=metrics, message="Earnings convert to cash at a healthy level.")


def test_beneish_mscore(dataset: dict, classified: dict, prior_classified: Optional[dict]) -> dict:
    """Optional Beneish M-Score screening (plan §7.6). Clearly labelled as a
    screening model with limitations — never presented as proof of manipulation."""
    tid = "EQ-02"
    if not prior_classified:
        return make_result(tid, "Beneish M-Score screening", "earnings_quality", "skipped",
                           message="Requires prior-year data; skipped.")
    cur = compute_ratio_set(classified)["derived"]
    pri = compute_ratio_set(prior_classified)["derived"]

    def g(d, k):
        return max(_num(d.get(k)), 1e-9) if d.get(k) else None

    cur_rev, pri_rev = cur["revenue"], pri["revenue"]
    cur_ar, pri_ar = cur["receivables"], pri["receivables"]
    cur_gp = cur["gross_profit"]
    pri_gp = pri["gross_profit"]
    cur_dep, pri_dep = cur["depreciation"], pri["depreciation"]
    cur_sga = cur["opex"] + cur["payroll"]
    pri_sga = pri["opex"] + pri["payroll"]
    cur_ta = max(cur["total_assets"], 1e-9)
    pri_ta = max(pri["total_assets"], 1e-9)
    # soft assets: everything except receivables, cash, net PPE
    cur_soft = max(cur_ta - cur_ar - cur["cash"] - cur["net_ppe"], 0.0)
    pri_soft = max(pri_ta - pri_ar - pri["cash"] - pri["net_ppe"], 0.0)
    cur_ocl = cur["loans"] + cur["payables"]
    pri_ocl = pri["loans"] + pri["payables"]
    acc_c = max(cur["net_profit"] - (cur["net_profit"] - (cur_ar - pri_ar) - (cur["inventory"] - pri["inventory"]) + (cur["payables"] - pri["payables"])), 0.0)
    acc_p = max(pri["net_profit"] - pri["net_profit"], 0.0)

    def safe_div(a, b):
        return (a / b) if b and abs(b) > 1e-9 else None

    dsri = safe_div(safe_div(cur_ar, cur_rev), safe_div(pri_ar, pri_rev))
    gmi = safe_div(safe_div(pri_gp, pri_rev or 1), safe_div(cur_gp, cur_rev or 1))
    aqi = safe_div(safe_div(cur_soft, cur_ta), safe_div(pri_soft, pri_ta))
    sgi = safe_div(cur_rev, pri_rev)
    depi = safe_div(safe_div(pri_dep, (pri_dep + pri_gp or 1)), safe_div(cur_dep, (cur_dep + cur_gp or 1)))
    sgai = safe_div(safe_div(cur_sga, cur_rev or 1), safe_div(pri_sga, pri_rev or 1))
    lvgi = safe_div(safe_div(cur_ocl, cur_ta), safe_div(pri_ocl, pri_ta))
    tata = safe_div(acc_c - acc_p, cur_ta)

    components = {"DSRI": dsri, "GMI": gmi, "AQI": aqi, "SGI": sgi,
                  "DEPI": depi, "SGAI": sgai, "LVGI": lvgi, "TATA": tata}
    available = {k: v for k, v in components.items() if v is not None}
    if len(available) < 6:
        return make_result(tid, "Beneish M-Score screening", "earnings_quality", "skipped",
                           metrics=components,
                           message=f"Only {len(available)}/8 components computable — skipped.")
    weights = {"DSRI": 0.920, "GMI": 0.528, "AQI": 0.404, "SGI": 0.892,
               "DEPI": 0.115, "SGAI": -0.172, "LVGI": 0.327, "TATA": 4.679}
    m = -4.84 + sum(weights[k] * v for k, v in available.items())
    metrics = {"m_score": round(m, 3), "components": {k: round(v, 4) for k, v in components.items() if v is not None},
               "threshold": -2.22, "components_available": f"{len(available)}/8"}
    if m > -2.22:
        sev = "high" if m > -1.78 else "medium"
        return make_result(
            tid, "Beneish M-Score screening", "earnings_quality", "flag", sev, metrics,
            message=f"Beneish M-Score of {m:.2f} is above the -2.22 screening threshold.",
            finding=finding_payload(
                tid, "Beneish M-Score screening model flags elevated manipulation risk",
                "earnings_quality", sev,
                f"The Beneish M-Score computed from the available accounting data is {m:.2f}, "
                "above the commonly used -2.22 screening threshold. IMPORTANT: this is a "
                "statistical screening model only. It does NOT establish that manipulation "
                "occurred; elevated scores also occur legitimately (e.g. after acquisitions, "
                "rapid growth or accounting policy changes).",
                accounts_affected=[],
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                assertions=["occurrence", "valuation", "presentation"],
                isa_refs=ISA_EQ,
                suggested_procedures=[
                    "Treat as a screening signal: investigate the individual components driving the score.",
                    "Corroborate with substantive procedures on the accounts behind the flagged components.",
                ],
                missing_evidence="Component-level corroboration.",
                alternative_explanations=[
                    "Legitimate growth, acquisitions or financing events.",
                    "Different accounting policies between periods.",
                ],
                ai_confidence=45.0))
    return make_result(tid, "Beneish M-Score screening", "earnings_quality", "pass", metrics=metrics,
                       message="Beneish M-Score is below the screening threshold.")


# ─────────────────────────────────────────────────────────────────────────────
# Multi-year trends (plan §6.5)
# ─────────────────────────────────────────────────────────────────────────────
def test_multiyear_trends(dataset: dict, classified: dict,
                          prior_classifieds: Optional[dict]) -> dict:
    """prior_classifieds: {period_end: classified_dict} — up to 4 prior years."""
    tid = "MY-01"
    prior = prior_classifieds or {}
    if len(prior) < 2:
        return make_result(tid, "Multi-year trend analysis", "trend", "skipped",
                           message=f"Only {len(prior)} prior year(s) available; multi-year "
                                   "trends need at least two.")
    years = sorted(prior.keys())
    series = {str(dataset.get("period_end")): compute_ratio_set(classified)["derived"]}
    for y in years:
        series[y] = compute_ratio_set(prior[y])["derived"]
    ordered = [series[k] for k in [str(dataset.get("period_end"))] + years if k in series]
    flags = []
    # persistent expense reductions (opex ratio declining every year)
    opex_ratios = [(d["opex"] + d["payroll"]) / d["revenue"] for d in ordered if d["revenue"]]
    if len(opex_ratios) >= 3 and all(opex_ratios[i] > opex_ratios[i + 1] for i in range(len(opex_ratios) - 1)):
        flags.append(f"Operating expense ratio declined for {len(opex_ratios)} consecutive years "
                     f"({' -> '.join(f'{r * 100:.1f}%' for r in opex_ratios)})")
    # increasing receivables intensity
    ar_ratios = [d["receivables"] / d["revenue"] for d in ordered if d["revenue"]]
    if len(ar_ratios) >= 3 and all(ar_ratios[i] < ar_ratios[i + 1] for i in range(len(ar_ratios) - 1)):
        flags.append(f"Receivables as % of revenue increased for {len(ar_ratios)} consecutive years "
                     f"({' -> '.join(f'{r * 100:.1f}%' for r in ar_ratios)})")
    # declining cash conversion
    margins = [d["net_profit"] / d["revenue"] for d in ordered if d["revenue"]]
    if len(margins) >= 3 and margins[0] > 0 and all(margins[i] > margins[i + 1] for i in range(len(margins) - 1)):
        flags.append(f"Net margin declined for {len(margins)} consecutive years "
                     f"({' -> '.join(f'{r * 100:.1f}%' for r in margins)})")
    metrics = {"years": list(series.keys()), "opex_ratio_series": [round(r, 4) for r in opex_ratios],
               "ar_ratio_series": [round(r, 4) for r in ar_ratios],
               "net_margin_series": [round(r, 4) for r in margins]}
    if flags:
        return make_result(tid, "Multi-year trend analysis", "trend", "flag", "medium", metrics,
                           message="; ".join(flags),
                           finding=finding_payload(
                               tid, "Multi-year trend patterns warranting audit attention",
                               "trend_analysis", "medium",
                               "Multi-year analysis identified persistent directional patterns: "
                               + "; ".join(flags) + ".",
                               period_label=str(dataset.get("period_end") or ""),
                               supporting_figures=metrics,
                               assertions=["occurrence", "valuation", "completeness"],
                               isa_refs=ISA_EQ,
                               suggested_procedures=[
                                   "Discuss the trend drivers with management and corroborate with external data.",
                                   "Extend analytical procedures over the flagged series.",
                               ],
                               alternative_explanations=["Structural business model changes.",
                                                         "Acquisitions or disposals across the period."],
                               ai_confidence=55.0))
    return make_result(tid, "Multi-year trend analysis", "trend", "pass", metrics=metrics,
                       message="No persistent adverse multi-year patterns detected.")
