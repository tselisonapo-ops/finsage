"""FinSage AI Audit Intelligence — advanced audit risk modules (Phase 9).

Fixed assets, receivables, payables, inventory, payroll indicators, bank and
cash, related parties, going concern and accounting estimates. Each module
produces documented risks with relevant assertions, supporting calculations and
suggested procedures (plan §9).
"""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.analytics.common import (
    _num, make_result, finding_payload, pct,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import (
    class_total, compute_ratio_set,
)
from BackEnd.Services.practitioner.audit_intelligence.schedule_datasets import (
    assets_from_dataset, current_borrowings_from_dataset, loan_schedule_summary,
)

ISA_ESTIMATES = [{"standard": "ISA 540", "reference": "par. 5-14",
                  "note": "auditing accounting estimates and related disclosures"}]
ISA_GC = [{"standard": "ISA 570", "reference": "par. 8-18",
           "note": "going concern"}]
ISA_RP = [{"standard": "ISA 550", "reference": "par. 10-20",
           "note": "related parties"}]
ISA_AR = [{"standard": "ISA 505", "reference": "par. 5-14",
           "note": "external confirmations"}]


# ─────────────────────────────────────────────────────────────────────────────
# 9.1 Fixed assets
# ─────────────────────────────────────────────────────────────────────────────
def test_fixed_assets(dataset: dict, classified: dict, extras: dict,
                      prior_classified: Optional[dict]) -> dict:
    tid = "FA-01"
    assets = extras.get("assets") or []
    register_source = "module"
    if not assets:
        # Mode B engagements: the register arrives as an UPLOADED document and
        # never populated extras["assets"] — FA-01 then reported "no asset
        # register exists" against a register the client had actually provided
        assets = assets_from_dataset(dataset)
        register_source = "document_register"
    cur_ppe = class_total(classified, "fixed_assets")
    cur_dep_exp = class_total(classified, "depreciation")
    metrics = {"asset_register_count": len(assets),
               "ppe_balance": cur_ppe, "depreciation_expense": cur_dep_exp,
               "register_source": register_source}
    issues = []
    active_assets = [a for a in assets if str(a.get("status") or "").lower()
                     not in ("disposed", "sold", "written_off", "retired")]
    register_cost = round(sum(_num(a.get("cost")) for a in active_assets), 2)
    if assets and cur_ppe and register_cost and abs(register_cost - cur_ppe) / max(cur_ppe, 1) > 0.10:
        issues.append(f"Asset register gross cost ({register_cost:,.2f}) differs from the "
                      f"PPE trial balance ({cur_ppe:,.2f})")
    if cur_ppe and not assets:
        issues.append("Trial balance reports fixed assets but no asset register exists")
    if assets and cur_dep_exp and prior_classified:
        pri_dep = class_total(prior_classified, "depreciation")
        pri_ppe = class_total(prior_classified, "fixed_assets")
        if pri_ppe and pri_dep and cur_ppe >= pri_ppe and cur_dep_exp < pri_dep * 0.9:
            issues.append("Depreciation expense fell while the asset base grew (useful-life or "
                          "residual-value changes suspected)")
    metrics["register_gross_cost"] = register_cost
    metrics["active_assets"] = len(active_assets)
    if issues:
        sev = "high" if len(issues) >= 2 else "medium"
        sample = sorted(active_assets, key=lambda a: -_num(a.get("cost")))[:10]
        return make_result(
            tid, "Fixed asset analysis", "fixed_assets", "flag", sev,
            {**metrics, "issues": issues},
            message="; ".join(issues),
            sample_size=len(active_assets),
            details={"largest_assets": [{"id": a.get("id"), "code": a.get("asset_code"),
                                         "name": a.get("asset_name"),
                                         "cost": _num(a.get("cost")),
                                         "life_months": a.get("useful_life_months"),
                                         "status": a.get("status")} for a in sample]},
            finding=finding_payload(
                tid, "Fixed asset register inconsistencies", "fixed_assets", sev,
                "; ".join(issues) + ". These conditions affect the valuation and existence "
                "assertions for PPE and the accuracy of depreciation.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("fixed_assets", {}).get("accounts") or [])][:10],
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=round(abs(register_cost - cur_ppe), 2) if register_cost and cur_ppe else None,
                supporting_figures=metrics,
                source_refs=[{"source_table": "assets", "source_id": a.get("id"),
                              "document_ref": a.get("asset_code")} for a in sample],
                assertions=["existence", "valuation", "rights_and_obligations"],
                isa_refs=ISA_ESTIMATES,
                suggested_procedures=[
                    "Reconcile the fixed asset register to the general ledger and TB.",
                    "Recalculate depreciation on a sample; inspect useful-life changes.",
                    "Physically inspect a sample of significant assets (existence).",
                ],
                missing_evidence="Asset register, depreciation schedule, disposal records.",
                alternative_explanations=["Register includes assets acquired after the TB cut-off.",
                                          "Capital WIP not yet transferred to the register."],
                ai_confidence=65.0))
    return make_result(tid, "Fixed asset analysis", "fixed_assets", "pass", metrics=metrics,
                       message="Fixed asset register is consistent with the ledger.")


# ─────────────────────────────────────────────────────────────────────────────
# 9.1b Loan amortisation schedules (document tie-out, LOAN-01)
# ─────────────────────────────────────────────────────────────────────────────
def test_loan_amortisation(dataset: dict, classified: dict,
                           prior_classified: Optional[dict] = None) -> dict:
    """LOAN-01 — loan amortisation schedule vs TB and draft presentation.

    Ties the schedule's own totals to the classified TB (closing balances →
    loans class, interest charged → finance-cost class), checks the schedule
    foots month by month, and compares the schedule's current-portion
    projection to the draft SoFP's 'Borrowings — current portion' line (a
    mismatch there is a genuine presentation/accuracy finding that TB-only
    analysis cannot see)."""
    tid = "LOAN-01"
    summary = loan_schedule_summary(dataset)
    loans = class_total(classified, "loans") if classified else None
    finance = class_total(classified, "finance_cost") if classified else None
    if not summary or not (loans or finance):
        return make_result(tid, "Loan amortisation tie-out", "loans", "skipped",
                           message="No loan amortisation schedule in the snapshot, "
                                   "or no classified borrowings/finance costs to tie out.")

    issues: list = []
    notes: list = []
    metrics = {"schedule_source": summary.get("source_documents") or [],
               "schedule_sections": [
                   {k: sec.get(k) for k in ("account_ref", "months", "opening", "closing",
                                            "drawdowns", "interest", "capital_repaid",
                                            "installments")}
                   for sec in summary.get("sections") or []],
               "schedule_foot_errors": summary.get("foot_errors") or []}

    closing = summary.get("borrowings_total") or summary.get("closing_total")
    if closing is not None and loans:
        diff = round(abs(closing) - abs(loans), 2)
        metrics["closing_borrowings"] = abs(closing)
        metrics["tb_loans_class"] = abs(loans)
        if abs(diff) > max(1.0, 0.01 * abs(loans)):
            issues.append(f"Schedule closing borrowings ({abs(closing):,.2f}) disagree "
                          f"with the TB loans class ({abs(loans):,.2f}) by {diff:,.2f}")
        else:
            notes.append(f"Closing borrowings agree to the TB loans class ({abs(loans):,.2f})")

    interest = summary.get("interest_total")
    if interest is not None and finance:
        diff = round(abs(interest) - abs(finance), 2)
        metrics["schedule_interest"] = abs(interest)
        metrics["tb_finance_cost_class"] = abs(finance)
        if abs(diff) > max(1.0, 0.01 * abs(finance)):
            issues.append(f"Schedule interest charged ({abs(interest):,.2f}) disagrees "
                          f"with the TB finance-cost class ({abs(finance):,.2f}) by {diff:,.2f}")
        else:
            notes.append(f"Interest charged agrees to TB finance costs ({abs(finance):,.2f})")

    # current/non-current split: schedule 2027 projection vs draft presentation
    draft_current = None
    for st in (dataset.get("draft_statements") or []):
        if st.get("role") != "draft_financial_position":
            continue
        for it in st.get("items") or []:
            if str(it.get("label") or "").lower().startswith("borrowings - current"):
                v = (it.get("values") or {}).get("current")
                if v is not None:
                    draft_current = abs(float(v))
    sched_current = summary.get("current_portion")
    if sched_current is not None and draft_current is not None:
        diff = round(draft_current - abs(sched_current), 2)
        metrics["draft_current_portion"] = draft_current
        metrics["schedule_current_portion"] = abs(sched_current)
        metrics["current_portion_difference"] = diff
        if abs(diff) > max(1.0, 0.01 * draft_current):
            issues.append(
                f"Draft presents the current portion of borrowings as {draft_current:,.2f} "
                f"but the amortisation schedule's next-year capital projection supports "
                f"{abs(sched_current):,.2f} — current portion "
                f"{'overstated' if diff > 0 else 'understated'} by {abs(diff):,.2f}")
        else:
            notes.append("Current/non-current split agrees to the schedule projection")
    for e in (summary.get("foot_errors") or [])[:3]:
        issues.append(f"Schedule does not foot: {e}")

    if issues:
        sev = "high" if any("disagree" in i for i in issues) else "medium"
        return make_result(
            tid, "Loan amortisation tie-out", "loans", "flag", sev,
            {**metrics, "issues": issues},
            message="; ".join(issues),
            finding=finding_payload(
                tid, "Loan amortisation schedule does not fully agree to the "
                "records / draft presentation", "loans", sev,
                "; ".join(issues) + ". The amortisation schedule is the primary "
                "evidence for borrowings balances, interest accrual and the "
                "current/non-current split (IAS 1 presentation).",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("loans", {}).get("accounts") or [])][:10],
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures={**metrics, "notes": notes},
                assertions=["accuracy", "valuation", "presentation"],
                isa_refs=[{"standard": "ISA 520", "reference": "par. 4-6",
                           "note": "analytical procedures — schedule vs records"},
                          {"standard": "ISA 500", "reference": "par. 8-11",
                           "note": "evidence reliability — lender schedules and "
                                   "confirmations"},
                          {"standard": "ISA 710", "reference": "par. 6-9",
                           "note": "presentation consistency with the draft SoFP"}],
                suggested_procedures=[
                    "Obtain direct loan confirmations from the lender and agree "
                    "closing balances to the schedule.",
                    "Recompute the 2027 capital projection used for the current-"
                    "portion split and agree the split to the draft SoFP.",
                    "Reperform interest accruals per facility rate and check "
                    "repricing dates.",
                    "Inspect facility agreements for new tranches drawn in the year.",
                ],
                missing_evidence="Facility agreements and lender confirmations.",
                alternative_explanations=[
                    "Draft split uses a different instalment projection basis.",
                    "Rounding between the schedule and the statement presentation.",
                    "Extra borrowings drawn/closed after the schedule was prepared."],
                ai_confidence=70.0))
    return make_result(tid, "Loan amortisation tie-out", "loans", "pass", metrics=metrics,
                       message="Loan amortisation schedule agrees to the TB and the "
                               "draft presentation. " + "; ".join(notes))


# ─────────────────────────────────────────────────────────────────────────────
# 9.2 Accounts receivable
# ─────────────────────────────────────────────────────────────────────────────
def test_receivables_ageing(dataset: dict, classified: dict, extras: dict) -> dict:
    """AR-01 — overdue receivables at the reporting date.

    Two accepted populations (FIX 2026-12-23, engagement 23 run #36):
      * ``extras["invoices"]`` — the integrated module's invoice listing;
      * ``extras["receivable_ageing_invoices"]`` — rows bridged from an
        uploaded AR-ageing schedule (customer, days_past_due, amount), when no
        invoice listing exists. The ageing buckets ARE the days-past-due
        information, so the overdue analysis is performed on them directly —
        no due dates are fabricated.
    """
    tid = "AR-01"
    pe = str(dataset.get("period_end") or "")
    invoices = extras.get("invoices") or []
    ageing_rows = extras.get("receivable_ageing_invoices") or []
    if not invoices and not ageing_rows:
        return make_result(tid, "Receivables ageing (overdue invoices)", "receivables", "skipped",
                           message="No invoice data or period end available.")
    if not pe:
        return make_result(tid, "Receivables ageing (overdue invoices)", "receivables", "skipped",
                           message="No invoice data or period end available.")
    from datetime import date
    try:
        period_end = date.fromisoformat(pe[:10])
    except ValueError:
        return make_result(tid, "Receivables ageing (overdue invoices)", "receivables", "skipped",
                           message="Invalid period end.")

    unpaid, overdue_amount, oldest_days = 0.0, 0.0, 0
    open_items: list = []
    if invoices:
        for inv in invoices:
            status = str(inv.get("status") or "").lower()
            if status not in ("posted", "sent", "partially_paid", "overdue", "unpaid", "open"):
                continue
            due = str(inv.get("due_date") or "")[:10]
            amt = _num(inv.get("total_amount"))
            unpaid += amt
            try:
                due_date = date.fromisoformat(due)
            except ValueError:
                continue
            days_over = (period_end - due_date).days
            if days_over > 0:
                overdue_amount += amt
                oldest_days = max(oldest_days, days_over)
                open_items.append({"id": inv.get("id"), "number": inv.get("number"),
                                   "customer_id": inv.get("customer_id"),
                                   "amount": amt, "days_overdue": days_over})
        source_ref_table = "invoices"
    else:
        # uploaded ageing schedule: each row already carries days past due
        for row in ageing_rows:
            amt = _num(row.get("amount"))
            days_over = int(_num(row.get("days_past_due") or 0))
            unpaid += amt
            if days_over > 0:
                overdue_amount += amt
                oldest_days = max(oldest_days, days_over)
                open_items.append({"id": row.get("source_document"), "number": row.get("customer"),
                                   "customer_id": row.get("customer"),
                                   "amount": amt, "days_overdue": days_over})
        source_ref_table = "document_ar_ageing"

    metrics = {"unpaid_invoice_total": round(unpaid, 2), "overdue_total": round(overdue_amount, 2),
               "overdue_pct": round(overdue_amount / unpaid * 100, 2) if unpaid else None,
               "oldest_days_overdue": oldest_days, "overdue_count": len(open_items)}
    if not invoices:
        metrics["source"] = "uploaded AR ageing schedule"
    open_items.sort(key=lambda x: -x["days_overdue"])
    overdue_pct = metrics["overdue_pct"] or 0.0
    if overdue_pct > 30.0 and overdue_amount > 0:
        sev = "high" if overdue_pct > 50.0 else "medium"
        return make_result(
            tid, "Receivables ageing (overdue invoices)", "receivables", "flag", sev, metrics,
            message=f"{overdue_pct:.1f}% of unpaid invoices are past due at the reporting date "
                    f"(oldest {oldest_days} days).",
            sample_size=len(open_items),
            details={"oldest_overdue": open_items[:15]},
            finding=finding_payload(
                tid, "Receivables with significant overdue balances", "receivables", sev,
                f"Overdue invoices total {_num(overdue_amount):,.2f} ({overdue_pct:.1f}% of the "
                f"unpaid population), with the oldest {oldest_days} days past due. Valuation "
                "(expected credit losses) and existence of long-outstanding balances need testing.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("receivables", {}).get("accounts") or [])][:10],
                period_label=pe,
                financial_impact=round(overdue_amount, 2),
                supporting_figures=metrics,
                source_refs=[{"source_table": source_ref_table, "source_id": i["id"],
                              "document_ref": i["number"]} for i in open_items[:10]],
                assertions=["valuation", "existence", "rights_and_obligations"],
                isa_refs=ISA_AR,
                suggested_procedures=[
                    "Obtain a formal ageing schedule and re-perform the ageing buckets.",
                    "Discuss and corroborate recoverability of the oldest balances.",
                    "Select long-outstanding balances for external confirmation (ISA 505).",
                ],
                missing_evidence="Customer confirmations, subsequent receipts, credit notes.",
                alternative_explanations=["Disputed invoices under negotiation.",
                                          "Customers with extended contractual terms."],
                ai_confidence=66.0))
    return make_result(tid, "Receivables ageing (overdue invoices)", "receivables", "pass",
                       metrics=metrics, message="Receivables ageing is acceptable.")


def test_customer_concentration(dataset: dict, classified: dict, extras: dict) -> dict:
    tid = "AR-02"
    invoices = extras.get("invoices") or []
    pe = str(dataset.get("period_end") or "")
    year = pe[:4]
    totals: dict = defaultdict(float)
    for inv in invoices:
        d = str(inv.get("invoice_date") or "")[:4]
        if d != year:
            continue
        totals[inv.get("customer_id")] += _num(inv.get("total_amount"))
    basis = "annual invoicing"
    # FIX 2026-12-24 (engagement 23 run #38): an external-mode run holds no
    # invoice listing, but the uploaded AR-ageing schedule DOES show who owed
    # what at the reporting date — the right population for credit-risk
    # concentration. Fall back to it with the basis named; a balance
    # concentration is not an invoicing concentration and is never labelled
    # as one.
    if not totals:
        for row in extras.get("receivable_ageing_invoices") or []:
            cust = row.get("customer")
            if not cust:
                continue
            totals[cust] += _num(row.get("amount"))
        basis = "year-end outstanding balances (uploaded ageing schedule)"
    if not totals:
        return make_result(tid, "Customer concentration", "receivables", "skipped",
                           message="No invoice or receivable balance data available.")
    grand = sum(totals.values())
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    top1_share = ranked[0][1] / grand if grand else 0.0
    top3_share = sum(v for _, v in ranked[:3]) / grand if grand else 0.0
    customers = extras.get("customers") or []
    name_map = {c.get("id"): c.get("name") for c in customers}
    for row in extras.get("receivable_ageing_invoices") or []:
        cust = row.get("customer")
        if cust and cust not in name_map:
            name_map[cust] = cust
    metrics = {"year_total_invoiced": round(grand, 2),
               "top_customer_share": round(top1_share, 4),
               "top3_share": round(top3_share, 4),
               "population_basis": basis,
               "top_customer": ({"id": ranked[0][0], "name": name_map.get(ranked[0][0])} if ranked else None)}
    if top1_share > 0.30:
        sev = "high" if top1_share > 0.5 else "medium"
        pop_label = ("annual invoicing" if basis == "annual invoicing"
                     else "year-end outstanding receivables")
        return make_result(
            tid, "Customer concentration", "receivables", "flag", sev, metrics,
            message=f"Top customer represents {top1_share * 100:.1f}% of {pop_label}.",
            finding=finding_payload(
                tid, "High customer concentration", "business_risk", sev,
                f"A single customer accounts for {top1_share * 100:.1f}% of {pop_label}. "
                "Concentration raises revenue-recognition risk (management pressure) and "
                "going-concern exposure if the relationship ends.",
                period_label=pe,
                supporting_figures=metrics,
                assertions=["occurrence", "valuation", "presentation"],
                isa_refs=ISA_AR + ISA_GC,
                suggested_procedures=["Confirm the largest balances directly with the customer.",
                                      "Assess the customer's ability to pay and contract terms."],
                alternative_explanations=["Genuine single-client business model."],
                ai_confidence=55.0))
    return make_result(tid, "Customer concentration", "receivables", "pass", metrics=metrics,
                       message="Customer concentration is not elevated.")


# ─────────────────────────────────────────────────────────────────────────────
# 9.3 Accounts payable
# ─────────────────────────────────────────────────────────────────────────────
def test_supplier_concentration(dataset: dict, extras: dict) -> dict:
    tid = "AP-01"
    payments = extras.get("vendor_payments") or []
    totals: dict = defaultdict(float)
    for p in payments:
        totals[p.get("vendor_id")] += _num(p.get("amount"))
    basis = "vendor payments"
    # FIX 2026-12-24 (engagement 23 run #38): vendor-attributed payments are
    # often unavailable in external mode (ledger narrations name no supplier),
    # but the uploaded AP-ageing schedule shows who was owed what at the
    # reporting date — the right population for supplier dependence. Fall
    # back to it with the basis named (the AP schedule's kind was even
    # mis-stored as 'ar_schedule'; payables_ageing_rows resolves it).
    if not totals:
        for row in extras.get("payables_ageing_invoices") or []:
            sup = row.get("supplier")
            if not sup:
                continue
            totals[sup] += _num(row.get("amount"))
        basis = "year-end outstanding balances (uploaded AP ageing schedule)"
    if not totals:
        return make_result(tid, "Supplier concentration", "payables", "skipped",
                           message="No vendor payment or payables balance data available.")
    grand = sum(totals.values())
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    top1 = ranked[0][1] / grand if grand else 0.0
    vendors = extras.get("vendors") or []
    name_map = {v.get("id"): v.get("name") for v in vendors}
    metrics = {"payments_total": round(grand, 2), "top_supplier_share": round(top1, 4),
               "population_basis": basis,
               "top_supplier": {"id": ranked[0][0], "name": name_map.get(ranked[0][0])} if ranked else None}
    if top1 > 0.35:
        sev = "medium"
        pop_label = ("payments" if basis == "vendor payments"
                     else "year-end outstanding payables")
        return make_result(
            tid, "Supplier concentration", "payables", "flag", sev, metrics,
            message=f"Top supplier represents {top1 * 100:.1f}% of {pop_label}.",
            finding=finding_payload(
                tid, "High supplier concentration", "payables", sev,
                f"One supplier accounts for {top1 * 100:.1f}% of {pop_label} — assess completeness "
                "of recorded liabilities and the business's dependence on this supplier.",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                assertions=["completeness", "presentation"],
                isa_refs=ISA_RP + ISA_GC,
                suggested_procedures=["Reconcile the supplier statement to the ledger.",
                                      "Search for unrecorded liabilities at year-end."],
                alternative_explanations=["Sole-source supply agreements."],
                ai_confidence=50.0))
    return make_result(tid, "Supplier concentration", "payables", "pass", metrics=metrics,
                       message="Supplier concentration is acceptable.")


# ─────────────────────────────────────────────────────────────────────────────
# 9.4 Inventory
# ─────────────────────────────────────────────────────────────────────────────
def test_inventory_analysis(dataset: dict, classified: dict, extras: dict,
                            prior_classified: Optional[dict]) -> dict:
    tid = "INV-01"
    inventory = class_total(classified, "inventory")
    cogs = class_total(classified, "cogs")
    revenue = class_total(classified, "revenue")
    items = extras.get("inventory_items") or []
    metrics = {"inventory_balance": inventory, "cogs": cogs,
               "inventory_turnover": round(cogs / inventory, 2) if inventory and cogs else None,
               "inventory_days": round(365 * inventory / cogs, 1) if inventory and cogs else None,
               "item_count": len(items),
               "inactive_items": sum(1 for i in items if not i.get("is_active"))}
    issues = []
    if prior_classified:
        pri_inv = class_total(prior_classified, "inventory")
        pri_rev = class_total(prior_classified, "revenue")
        inv_growth = pct(inventory, pri_inv)
        rev_growth = pct(revenue, pri_rev)
        metrics["inventory_growth_pct"] = inv_growth
        metrics["revenue_growth_pct"] = rev_growth
        if inv_growth is not None and rev_growth is not None and inv_growth > rev_growth + 15.0 and inventory > 0:
            issues.append(f"Inventory grew {inv_growth:.1f}% against revenue growth of "
                          f"{rev_growth:.1f}% — slow-moving or obsolete stock risk")
    if inventory and cogs and cogs / inventory < 1.0:
        issues.append("Annual cost of sales is lower than the inventory balance "
                      f"(turnover {metrics['inventory_turnover']}) — overvaluation risk")
    if issues:
        sev = "high" if len(issues) > 1 else "medium"
        return make_result(
            tid, "Inventory analysis", "inventory", "flag", sev, metrics,
            message="; ".join(issues),
            finding=finding_payload(
                tid, "Inventory valuation and movement anomalies", "inventory", sev,
                "; ".join(issues) + ". Inventory growing ahead of sales or turning less than "
                "once a year indicates overvaluation, obsolete stock or unrecorded write-downs.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("inventory", {}).get("accounts") or [])][:10],
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                assertions=["valuation", "existence"],
                isa_refs=ISA_ESTIMATES,
                suggested_procedures=[
                    "Test net realisable value of the slowest-moving items.",
                    "Observe the year-end physical count and reconcile to the ledger.",
                    "Review write-down policy and post-year-end selling prices.",
                ],
                missing_evidence="Stock count sheets, NRV calculations.",
                alternative_explanations=["Deliberate stock build for a launch or contract.",
                                          "Supplier price increases raising carrying value."],
                ai_confidence=62.0))
    return make_result(tid, "Inventory analysis", "inventory", "pass", metrics=metrics,
                       message="Inventory movement is consistent with sales.")


# ─────────────────────────────────────────────────────────────────────────────
# 9.5 Payroll indicators
# ─────────────────────────────────────────────────────────────────────────────
def test_payroll_indicators(dataset: dict, classified: dict, prior_classified: Optional[dict]) -> dict:
    tid = "PR-01"
    payroll = class_total(classified, "payroll")
    if not payroll:
        return make_result(tid, "Payroll indicators", "payroll", "skipped",
                           message="No payroll expense classification identified.")
    metrics = {"payroll_expense": payroll}
    issues = []
    if prior_classified:
        pri_payroll = class_total(prior_classified, "payroll")
        pri_revenue = class_total(prior_classified, "revenue")
        revenue = class_total(classified, "revenue")
        metrics["payroll_prior"] = pri_payroll
        change = pct(payroll, pri_payroll)
        rev_change = pct(revenue, pri_revenue) if pri_revenue else None
        metrics["payroll_change_pct"] = change
        metrics["revenue_change_pct"] = rev_change
        if change is not None and change < -10.0:
            issues.append(f"Payroll expense fell {change:.1f}% — unrecorded payroll or "
                          "deferred salary costs possible")
    if issues:
        sev = "medium"
        return make_result(
            tid, "Payroll indicators", "payroll", "flag", sev, metrics,
            message="; ".join(issues),
            finding=finding_payload(
                tid, "Unusual payroll expense movement", "payroll", sev,
                "; ".join(issues) + ". Payroll must reconcile to employee numbers and "
                "payroll liabilities (plan §9.5).",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("payroll", {}).get("accounts") or [])][:10],
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                assertions=["completeness", "accuracy", "cut_off"],
                isa_refs=ISA_ESTIMATES,
                suggested_procedures=[
                    "Reconcile payroll expense to payroll registers and liabilities.",
                    "Test a sample of payroll payments to employees.",
                ],
                alternative_explanations=["Headcount reduction during the year.",
                                          "Outsourcing of payroll functions."],
                ai_confidence=55.0))
    return make_result(tid, "Payroll indicators", "payroll", "pass", metrics=metrics,
                       message="Payroll movement is consistent.")


# ─────────────────────────────────────────────────────────────────────────────
# 9.6 Bank and cash
# ─────────────────────────────────────────────────────────────────────────────
def test_bank_reconciliation(dataset: dict, classified: dict, extras: dict) -> dict:
    tid = "BK-01"
    txs = extras.get("bank_transactions") or []
    if not txs:
        return make_result(tid, "Bank transaction matching", "bank_cash", "skipped",
                           message="No bank transaction data.")
    unmatched = [t for t in txs if str(t.get("status") or "").lower() in ("unmatched", "pending", "")]
    unmatched_value = round(sum(_num(t.get("amount")) for t in unmatched), 2)
    metrics = {"transactions": len(txs), "unmatched": len(unmatched),
               "unmatched_value": unmatched_value,
               "unmatched_pct": round(len(unmatched) / len(txs) * 100, 2) if txs else None}
    unmatched_pct = metrics["unmatched_pct"] or 0.0
    if unmatched_pct > 20.0:
        sev = "high" if unmatched_pct > 40.0 else "medium"
        return make_result(
            tid, "Bank transaction matching", "bank_cash", "flag", sev, metrics,
            message=f"{unmatched_pct:.1f}% of bank transactions are not matched to the ledger.",
            sample_size=len(unmatched),
            details={"unmatched_sample": [{"id": t.get("id"), "date": str(t.get("tx_date")),
                                           "amount": _num(t.get("amount")),
                                           "description": t.get("description")}
                                          for t in unmatched[:15]]},
            finding=finding_payload(
                tid, "Bank-to-ledger reconciliation gaps", "bank_cash", sev,
                f"{len(unmatched)} of {len(txs)} bank transactions are unmatched. Bank-to-ledger "
                "reconciliation failures conceal unrecorded transactions or misstatements.",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("cash", {}).get("accounts") or [])][:10],
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=unmatched_value,
                supporting_figures=metrics,
                assertions=["completeness", "existence", "accuracy"],
                isa_refs=ISA_AR,
                suggested_procedures=[
                    "Obtain/re-perform the year-end bank reconciliation for each account.",
                    "Investigate stale reconciling items and unmatched transactions.",
                    "Test subsequent clearing of unmatched items.",
                ],
                missing_evidence="Bank statements and reconciliations.",
                alternative_explanations=["Feeds not yet run through matching.",
                                          "Direct bank charges pending posting."],
                ai_confidence=60.0))
    return make_result(tid, "Bank transaction matching", "bank_cash", "pass", metrics=metrics,
                       message="Bank matching coverage is adequate.")


def test_unusual_transfers(dataset: dict, classified: dict, extras: dict) -> dict:
    tid = "BK-02"
    txs = extras.get("bank_transactions") or []
    if len(txs) < 10:
        return make_result(tid, "Unusual cash movements", "bank_cash", "skipped",
                           message="Insufficient bank data.")
    withdrawals = [t for t in txs if str(t.get("direction") or "").lower() in ("out", "debit", "withdrawal")]
    withdrawals.sort(key=lambda t: -_num(t.get("amount")))
    top = withdrawals[:5]
    total_out = sum(_num(t.get("amount")) for t in withdrawals)
    metrics = {"total_withdrawn": round(total_out, 2),
               "largest_withdrawals": [{"id": t.get("id"), "date": str(t.get("tx_date")),
                                        "amount": _num(t.get("amount")),
                                        "description": t.get("description")} for t in top]}
    if total_out and top and _num(top[0].get("amount")) / max(total_out, 1) > 0.15:
        sev = "medium"
        return make_result(
            tid, "Unusual cash movements", "bank_cash", "flag", sev, metrics,
            message="A single withdrawal dominates cash outflows — inspect its support.",
            finding=finding_payload(
                tid, "Disproportionate single cash outflow", "bank_cash", "medium",
                f"The largest withdrawal ({_num(top[0].get('amount')):,.2f}) is "
                f"{_num(top[0].get('amount')) / max(total_out, 1) * 100:.1f}% of total cash outflows. "
                "Large unusual withdrawals require substantive corroboration.",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=[{"source_table": "bank_transactions", "source_id": t.get("id")}
                             for t in top],
                assertions=["occurrence", "rights_and_obligations"],
                isa_refs=ISA_AR,
                suggested_procedures=["Trace the withdrawal to its purpose and supporting documents."],
                alternative_explanations=["Loan repayments or tax settlements.",
                                          "Inter-company transfers."],
                ai_confidence=50.0))
    return make_result(tid, "Unusual cash movements", "bank_cash", "pass", metrics=metrics,
                       message="Cash outflows show no dominant unusual movement.")


# ─────────────────────────────────────────────────────────────────────────────
# 9.7 Related parties
# ─────────────────────────────────────────────────────────────────────────────
def test_related_party_indicators(dataset: dict, classified: dict) -> dict:
    tid = "RP-01"
    keywords = ("shareholder", "director", "owner", "intercompany", "inter-company",
                "related", "group", "holding", "subsidiary", "management fee")
    hits = []
    for cls in ("payables", "loans", "equity", "receivables", "opex"):
        for a in (classified.get(cls, {}).get("accounts") or []):
            nm = str(a.get("account_name") or "").lower()
            if any(k in nm for k in keywords):
                hits.append({"classification": cls, "account_code": a["account_code"],
                             "account_name": a.get("account_name"),
                             "balance": a.get("balance")})
    metrics = {"related_party_account_hits": len(hits)}
    if hits:
        sev = "medium"
        return make_result(
            tid, "Related party indicators", "related_parties", "flag", sev, metrics,
            message=f"{len(hits)} account(s) named or classified like related-party balances.",
            sample_size=len(hits),
            details={"accounts": hits[:15]},
            finding=finding_payload(
                tid, "Possible related-party balances identified", "related_parties", "medium",
                f"{len(hits)} accounts carry related-party indicators in their names. Related "
                "party transactions require identification, valuation assessment and disclosure "
                "testing (ISA 550).",
                accounts_affected=[h["account_code"] for h in hits[:20]],
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                assertions=["rights_and_obligations", "valuation", "presentation"],
                isa_refs=ISA_RP,
                suggested_procedures=[
                    "Obtain a related-party listing and confirm completeness.",
                    "Inspect terms of the identified balances and assess arm's length pricing.",
                    "Check IAS 24 disclosure completeness.",
                ],
                missing_evidence="Related-party register, transaction terms.",
                alternative_explanations=["Account naming conventions only (no related-party balances)."],
                ai_confidence=55.0))
    return make_result(tid, "Related party indicators", "related_parties", "pass", metrics=metrics,
                       message="No related-party account indicators.")


# ─────────────────────────────────────────────────────────────────────────────
# 9.8 Going concern
# ─────────────────────────────────────────────────────────────────────────────
def test_going_concern(dataset: dict, classified: dict, prior_classified: Optional[dict]) -> dict:
    tid = "GC-01"
    # F4: present the current portion of borrowings where the draft presents
    # it — inside current liabilities — so the going-concern liquidity
    # metrics agree to the draft SoFP (Apex FY2026: WC 6,046,106.30 ->
    # 2,345,443.71)
    derived = compute_ratio_set(
        classified, current_borrowings=current_borrowings_from_dataset(dataset))["derived"]
    net_profit = derived["net_profit"]
    working_capital = derived["current_assets"] - derived["current_liabilities"]
    equity = derived["equity"]
    loans = derived["loans"]
    finance_cost = derived["finance_cost"]
    ebit = net_profit + finance_cost + derived["tax"]
    interest_cover = (ebit / finance_cost) if finance_cost else None
    metrics = {"net_profit": net_profit, "working_capital": round(working_capital, 2),
               "equity": equity, "borrowings": loans,
               "interest_coverage": round(interest_cover, 2) if interest_cover else None,
               "net_assets_negative": equity < 0}
    indicators = []
    if net_profit < 0:
        indicators.append(f"Loss for the period ({net_profit:,.2f})")
    if working_capital < 0:
        indicators.append(f"Negative working capital ({working_capital:,.2f})")
    if equity < 0:
        indicators.append("Negative equity / net liabilities position")
    if interest_cover is not None and interest_cover < 1.5:
        indicators.append(f"Interest coverage of {interest_cover:.2f}x is strained")
    if prior_classified:
        pri = compute_ratio_set(prior_classified)["derived"]
        if pri["net_profit"] < 0 and net_profit < 0:
            indicators.append("Losses repeated across consecutive periods")
    # Non-financial going-concern indicators (plan §9.8): document-derived or
    # auditor-supplied signals carried in the dataset. SIGNALS only — the
    # auditor assesses them under ISA 570.
    non_financial = [n for n in (dataset.get("non_financial_indicators") or [])
                     if isinstance(n, dict) and (n.get("type") or n.get("detail"))]
    for n in non_financial:
        # normalise whitespace: document text carries hard line breaks, and a
        # raw [:160] slice produced mid-word fragments like "...e agreements;\n
        # loan covenant\ncalculations..." in the finding description. Snippets
        # are full sentences now (extract_non_financial_signals) — keep up to
        # 280 chars so a sentence is not re-truncated mid-phrase here.
        detail = " ".join(str(n.get("detail") or n.get("type")).split())[:280]
        indicators.append(f"Non-financial indicator ({n.get('type') or 'other'}): {detail}")
    metrics["indicators"] = indicators
    metrics["non_financial_indicator_count"] = len(non_financial)
    metrics["financial_indicator_count"] = len(indicators) - len(non_financial)
    if indicators:
        financial_count = len(indicators) - len(non_financial)
        if len(indicators) >= 3 or equity < 0:
            sev = "critical"
        elif financial_count == 0:
            sev = "medium"  # signals only, no adverse financial indicator yet
        else:
            sev = "high"
        title = ("Going concern indicators present" if financial_count
                 else "Non-financial going-concern signals reported")
        return make_result(
            tid, "Going concern indicators", "going_concern", "flag", sev, metrics,
            message="; ".join(indicators),
            finding=finding_payload(
                tid, title, "going_concern", sev,
                "; ".join(indicators) + ". These indicators require an explicit "
                "going-concern assessment and management representations (ISA 570).",
                period_label=str(dataset.get("period_end") or ""),
                # no quantifiable impact when the flag rests on non-financial
                # signals only (e.g. text-only snapshots) — 0.00 implied a
                # measured impact that does not exist
                financial_impact=(abs(min(net_profit, working_capital, 0.0))
                                  if financial_count else None),
                supporting_figures=metrics,
                assertions=["presentation", "valuation"],
                isa_refs=ISA_GC,
                suggested_procedures=[
                    "Obtain management's cash flow forecast covering at least 12 months from the reporting date.",
                    "Review loan covenants, facility letters and repayment schedules for breaches.",
                    "Evaluate management's mitigating plans and their feasibility.",
                    "Consider disclosure adequacy under the applicable reporting framework.",
                ],
                missing_evidence="Cash flow forecasts, covenant compliance certificates.",
                alternative_explanations=["Seasonal trough with a profitable full year.",
                                          "Supported by parent-company letters of support."],
                ai_confidence=70.0))
    return make_result(tid, "Going concern indicators", "going_concern", "pass", metrics=metrics,
                       message="No adverse going-concern financial indicators.")


# ─────────────────────────────────────────────────────────────────────────────
# 9.9 Accounting estimates
# ─────────────────────────────────────────────────────────────────────────────
def test_estimates(dataset: dict, classified: dict, prior_classified: Optional[dict]) -> dict:
    tid = "EST-01"
    cur = compute_ratio_set(classified)["derived"]
    issues: list[str] = []
    metrics: dict = {}
    if prior_classified:
        pri = compute_ratio_set(prior_classified)["derived"]
        if pri["depreciation"] and cur["depreciation"]:
            dep_change = pct(cur["depreciation"], pri["depreciation"])
            metrics["depreciation_change_pct"] = dep_change
            if dep_change is not None and abs(dep_change) > 25.0:
                issues.append(f"Depreciation charge changed by {dep_change:.1f}% — assumption "
                              "changes need justification (ISA 540)")
        if pri["provisions"] and cur["provisions"]:
            prov_change = pct(cur["provisions"], pri["provisions"])
            metrics["provision_change_pct"] = prov_change
            if prov_change is not None and abs(prov_change) > 40.0:
                issues.append(f"Provisions moved by {prov_change:.1f}% — estimate volatility")
    metrics["issues"] = issues
    if issues:
        sev = "medium"
        return make_result(
            tid, "Accounting estimate movements", "estimates", "flag", sev, metrics,
            message="; ".join(issues),
            finding=finding_payload(
                tid, "Material changes in accounting estimates", "estimates", sev,
                "; ".join(issues) + ". Estimate changes may reflect genuine events or "
                "management bias — test the assumptions behind them (ISA 540).",
                accounts_affected=[a["account_code"] for a in
                                   (classified.get("provisions", {}).get("accounts") or [])][:10],
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                assertions=["valuation", "presentation"],
                isa_refs=ISA_ESTIMATES,
                suggested_procedures=[
                    "Enquire about the drivers of each estimate change and inspect support.",
                    "Perform retrospective review of prior estimates against outcomes.",
                ],
                alternative_explanations=["Changed business conditions.",
                                          "Corrections of prior-period errors."],
                ai_confidence=58.0))
    return make_result(tid, "Accounting estimate movements", "estimates", "pass", metrics=metrics,
                       message="Estimate movements are within expected ranges.")
