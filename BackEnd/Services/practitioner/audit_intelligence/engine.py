"""FinSage AI Audit Intelligence — analysis engine orchestrator (Phases 6-9).

Runs every deterministic analytical test against a unified dataset and produces:
    * uniform test results (audit_ai_test_results rows)
    * finding payloads for flagged tests (audit_ai_findings rows)
    * a transparent summary

The engine is pure: it receives the dataset dict (integrated or external mode)
plus optional extras and materiality context, and returns plain structures.
Routes handle persistence, permissions and AI explanations.
"""
from __future__ import annotations

from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.analytics.common import make_result
from BackEnd.Services.practitioner.audit_intelligence.analytics import tests_financial, tests_ledger, tests_modules
from BackEnd.Services.practitioner.audit_intelligence.analytics import tests_payroll, tests_inventory
from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import (
    classify_tb, compute_ratio_set,
)
from BackEnd.Services.practitioner.audit_intelligence.schedule_datasets import (
    current_borrowings_from_dataset,
)

ENGINE_VERSION = "1.0.0"

MODULES = ("financial", "revenue", "expense", "earnings_quality", "trend",
           "journal_entry", "transactions", "statistics", "modules")

DEFAULT_MODULE_SET = ["financial", "revenue", "expense", "earnings_quality", "trend",
                      "journal_entry", "transactions", "statistics", "modules"]


def run_analysis(dataset: dict, extras: Optional[dict] = None,
                 module_set: Optional[list[str]] = None) -> dict:
    """Execute the analytical engine. Returns {results, findings, summary}."""
    extras = dict(extras or {})
    module_set = [m for m in (module_set or DEFAULT_MODULE_SET) if m in MODULES] or DEFAULT_MODULE_SET
    dataset.setdefault("materiality", {})
    # expose classified dict to transaction tests for account context
    dataset["_classified"] = None  # set below after classification

    coa_map = dataset.get("coa_map") or {}
    manual = dataset.get("manual_mappings") or {}
    tb = dataset.get("trial_balance") or []
    prior_tbs = dataset.get("prior_trial_balances") or {}

    classified = classify_tb(tb, coa_map, manual)
    dataset["_classified"] = classified
    prior_classified = None
    prior_classifieds: dict = {}
    for pend, rows in prior_tbs.items():
        prior_classifieds[pend] = classify_tb(rows, coa_map, manual)
    # the immediately preceding period is the primary comparator
    if prior_classifieds:
        first_prior = sorted(prior_classifieds.keys())[0]
        prior_classified = prior_classifieds[first_prior]

    # F4 completion: the current portion of borrowings lives inside the
    # credit-normalised loans class on the TB, but the draft SoFP presents it
    # as a CURRENT liability. Wire it from the draft items (or the loan
    # schedule's split) into the liquidity side so working capital and the
    # current/quick/cash ratios agree to the draft statements
    # (Apex FY2026: 3,700,662.59 -> working capital 2,345,443.71).
    current_borrowings = current_borrowings_from_dataset(dataset)

    ratios = compute_ratio_set(classified, prior_classified,
                               current_borrowings=current_borrowings)
    horizontal = None
    if prior_tbs:
        first_prior_key = sorted(prior_tbs.keys())[0]
        from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import horizontal_analysis
        prior_total_assets = (prior_classified and
                              compute_ratio_set(prior_classified)["derived"]["total_assets"]) or 0.0
        horizontal = horizontal_analysis(tb, prior_tbs[first_prior_key], coa_map, manual,
                                         prior_total_assets)
    vertical = None
    from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import vertical_analysis
    vertical = vertical_analysis(classified)

    results: list[dict] = []
    extras = dict(extras or {})  # external-mode runs get {} — data-dependent tests skip cleanly

    def run(fn, *args, **kwargs):
        try:
            results.append(fn(*args, **kwargs))
        except Exception as exc:  # a failing test must not abort the run
            results.append(make_result(getattr(fn, "__name__", "unknown"),
                                       getattr(fn, "__name__", "unknown"), "engine",
                                       "error", message=f"Test raised: {exc}"))

    # ── Phase 6/7 financial tests ────────────────────────────────────────────
    if "financial" in module_set or "revenue" in module_set:
        run(tests_financial.test_revenue_growth, dataset, classified, prior_classified)
        run(tests_financial.test_receivables_vs_revenue, dataset, classified, prior_classified)
        run(tests_financial.test_revenue_vs_cash, dataset, classified, extras, prior_classified)
        run(tests_financial.test_year_end_sales, dataset, classified, extras)
    if "financial" in module_set or "expense" in module_set:
        run(tests_financial.test_depreciation_vs_ppe, dataset, classified, prior_classified)
        run(tests_financial.test_expense_ratio_anomalies, dataset, classified, prior_classified)
        run(tests_financial.test_provision_declines, dataset, classified, prior_classified)
    if "financial" in module_set or "earnings_quality" in module_set:
        run(tests_financial.test_earnings_quality, dataset, classified, prior_classified)
        run(tests_financial.test_beneish_mscore, dataset, classified, prior_classified)
    if "financial" in module_set or "trend" in module_set:
        run(tests_financial.test_multiyear_trends, dataset, classified, prior_classifieds)

    # ── Phase 8 ledger / JE tests ────────────────────────────────────────────
    if "journal_entry" in module_set:
        run(tests_ledger.test_manual_journals_to_revenue, dataset, classified)
        run(tests_ledger.test_year_end_journals, dataset)
        run(tests_ledger.test_round_number_journals, dataset)
        run(tests_ledger.test_journals_without_description, dataset)
        run(tests_ledger.test_quick_reversals, dataset)
        run(tests_ledger.test_unusual_posting_behaviour, dataset)
        run(tests_ledger.test_dormant_account_activity, dataset, coa_map)
    if "transactions" in module_set:
        run(tests_ledger.test_duplicate_invoices, dataset, extras)
        run(tests_ledger.test_duplicate_supplier_payments, dataset, extras)
        run(tests_ledger.test_split_transactions, dataset, extras)
    if "statistics" in module_set:
        run(tests_ledger.test_statistical_anomalies, dataset)
        run(tests_ledger.test_isolation_forest_anomalies, dataset, extras)

    # ── Phase 9 advanced modules ─────────────────────────────────────────────
    if "modules" in module_set:
        run(tests_modules.test_fixed_assets, dataset, classified, extras, prior_classified)
        run(tests_modules.test_loan_amortisation, dataset, classified, prior_classified)
        run(tests_modules.test_receivables_ageing, dataset, classified, extras)
        run(tests_modules.test_customer_concentration, dataset, classified, extras)
        run(tests_modules.test_supplier_concentration, dataset, extras)
        run(tests_modules.test_inventory_analysis, dataset, classified, extras, prior_classified)
        run(tests_modules.test_payroll_indicators, dataset, classified, prior_classified)
        run(tests_modules.test_bank_reconciliation, dataset, classified, extras)
        run(tests_modules.test_unusual_transfers, dataset, classified, extras)
        run(tests_modules.test_related_party_indicators, dataset, classified)
        run(tests_modules.test_going_concern, dataset, classified, prior_classified)
        run(tests_modules.test_estimates, dataset, classified, prior_classified)
        # Phase 13 extensions — payroll deep analytics + inventory movements
        run(tests_payroll.test_duplicate_employee_identifiers, dataset, extras)
        run(tests_payroll.test_shared_bank_accounts, dataset, extras)
        run(tests_payroll.test_net_pay_outliers, dataset, extras)
        run(tests_payroll.test_unposted_payroll_runs, dataset, extras)
        run(tests_payroll.test_headcount_vs_expense, dataset, classified, extras, prior_classified)
        run(tests_inventory.test_negative_stock, dataset, extras)
        run(tests_inventory.test_stocktake_variances, dataset, extras)
        run(tests_inventory.test_unit_cost_anomalies, dataset, extras)

    findings = [r["finding"] for r in results if r.get("finding")]

    # ── risk scoring + AI explanations are layered on by the service layer ───
    summary = _summarise(results, findings, dataset, ratios, horizontal)
    return {
        "engine_version": ENGINE_VERSION,
        "results": results,
        "findings": findings,
        "summary": summary,
        "ratios": ratios,
        "horizontal_analysis": horizontal,
        "vertical_analysis": vertical,
    }


def _summarise(results: list[dict], findings: list[dict], dataset: dict,
               ratios: dict, horizontal: Optional[dict]) -> dict:
    by_status: dict = {}
    by_rating: dict = {}
    for r in results:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    for f in findings:
        by_rating[f.get("risk_rating") or "medium"] = by_rating.get(f.get("risk_rating") or "medium", 0) + 1
    validation = dataset.get("validation") or {}
    return {
        "tests_run": len(results),
        "tests_by_status": by_status,
        "findings_count": len(findings),
        "findings_by_rating": by_rating,
        "data_mode": dataset.get("mode"),
        "period_end": dataset.get("period_end"),
        "prior_periods": dataset.get("prior_period_ends") or [],
        "data_validation_ok": validation.get("all_ok"),
        "data_discrepancies": validation.get("discrepancy_count"),
        "headline_ratio": {
            "revenue": ratios.get("derived", {}).get("revenue"),
            "net_profit": ratios.get("derived", {}).get("net_profit"),
            "net_margin": (ratios.get("net_profit_margin") or {}).get("value"),
        },
    }


def build_materiality_context(materiality_row: Optional[dict]) -> dict:
    """From an approved audit_materiality row (AAR), build the engine context."""
    if not materiality_row:
        return {}
    overall = materiality_row.get("materiality_amount")
    perf = materiality_row.get("performance_materiality")
    try:
        overall = float(overall) if overall is not None else None
        perf = float(perf) if perf is not None else None
    except (TypeError, ValueError):
        overall, perf = None, None
    trivial = (overall * 0.05) if overall else None
    return {"overall": overall, "performance": perf, "clearly_trivial": trivial,
            "benchmark": materiality_row.get("benchmark")}
