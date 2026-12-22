"""FinSage AI Audit Intelligence — core financial analytics (Phase 6).

Deterministic horizontal / vertical / ratio analysis over a unified dataset.
ALL numerical calculations are performed by trusted Python here — the LLM layer
never calculates or invents balances (plan §6, §10.6). Every figure keeps its
account-code provenance so results are reproducible and traceable.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.accounting_data import (
    CLASSIFICATIONS, classify_account,
)

# Account classes treated as debit / credit normal for balance presentation.
DEBIT_NORMAL = {"receivables", "inventory", "cash", "bank", "fixed_assets",
                "cogs", "opex", "payroll", "depreciation", "finance_cost", "tax"}
CREDIT_NORMAL = {"revenue", "other_income", "payables", "loans", "provisions",
                 "equity", "accum_depreciation"}

MOVEMENT_PCT_THRESHOLD = 10.0    # % movement considered notable
MOVEMENT_ABS_RATIO = 0.02        # movement > 2% of prior total assets is notable


def _num(v) -> float:
    try:
        f = float(v)
        return 0.0 if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return 0.0


def signed_balance(row: dict) -> float:
    """Balance with natural sign: debit-normal positive, credit-normal negative
    presented as positive magnitude for credit-normal classes."""
    bal = _num(row.get("balance"))
    return bal


def classify_tb(tb_rows: list[dict], coa_map: dict, manual: Optional[dict] = None) -> dict:
    """Aggregate trial balance rows into engine classifications.

    Returns {classification: {"accounts": [...], "debit": x, "credit": y, "net": z}}.
    Net convention: debit-normal classes accumulate debit-credit; credit-normal
    accumulate credit-debit (so magnitudes are positive when healthy).
    """
    agg = defaultdict(lambda: {"accounts": [], "debit": 0.0, "credit": 0.0, "net": 0.0})
    for r in tb_rows or []:
        code = str(r.get("account_code") or "")
        name = r.get("account_name") or code
        cls = classify_account(code, name, coa_map.get(code), (manual or {}).get(code))
        d, c = _num(r.get("debit")), _num(r.get("credit"))
        slot = agg[cls]
        slot["accounts"].append({"account_code": code, "account_name": name,
                                 "debit": d, "credit": c,
                                 "balance": _num(r.get("balance"))})
        slot["debit"] += d
        slot["credit"] += c
        net = d - c if cls in DEBIT_NORMAL else c - d
        slot["net"] += net
    return dict(agg)


def class_total(classified: dict, cls: str) -> float:
    slot = classified.get(cls) or {}
    return round(_num(slot.get("net")), 2)


def compute_ratio_set(classified: dict, prior_classified: Optional[dict] = None,
                      finance_costs: Optional[float] = None,
                      current_borrowings: Optional[float] = None) -> dict:
    """Financial ratio suite (plan §6.3). Each ratio: {value, formula, inputs}.
    Missing inputs / zero denominators -> value None (never fabricates)."""
    revenue = class_total(classified, "revenue")
    other_income = class_total(classified, "other_income")
    cogs = class_total(classified, "cogs")
    opex = class_total(classified, "opex")
    payroll = class_total(classified, "payroll")
    depreciation = class_total(classified, "depreciation")
    finance_cost = finance_costs if finance_costs is not None else class_total(classified, "finance_cost")
    tax = class_total(classified, "tax")
    # The 'tax' class also carries balance-sheet taxation (VAT control,
    # income-tax payable/receivable). Only the P&L tax EXPENSE may enter the
    # net-profit / interest-coverage derivations: a VAT-control debit inside
    # the class overstated the charge and swung derived net profit (and with
    # it every margin ratio and the PA-06 equity closure) by the same amount.
    tax_expense = 0.0
    for a in (classified.get("tax") or {}).get("accounts") or []:
        nm = str(a.get("account_name") or "").lower()
        if (("income tax" in nm or "corporate tax" in nm or nm.startswith("taxation"))
                and ("expense" in nm or "charge" in nm)):
            tax_expense += abs(_num(a.get("debit")) - _num(a.get("credit")))
    tax_pl = round(tax_expense, 2) if tax_expense else tax
    receivables = class_total(classified, "receivables")
    inventory = class_total(classified, "inventory")
    cash = class_total(classified, "cash")
    payables = class_total(classified, "payables")
    loans = class_total(classified, "loans")
    provisions = class_total(classified, "provisions")
    contract_liabilities = class_total(classified, "contract_liabilities")
    fixed_assets = class_total(classified, "fixed_assets")
    accum_dep = class_total(classified, "accum_depreciation")
    equity = class_total(classified, "equity")

    total_assets = receivables + inventory + cash + fixed_assets - accum_dep
    current_assets = receivables + inventory + cash
    # F4: the TB loans class is credit-normalised and presented as NON-current,
    # but the draft SoFP carries the current portion of borrowings inside
    # current liabilities; the contract-liabilities class was likewise re-homed
    # out of payables by the classifier. Wire both in so working capital and the
    # current/quick/cash ratios agree to the draft statements
    # (Apex FY2026: +3,700,662.59 current borrowings -> WC 2,345,443.71).
    current_liabilities = (payables + provisions + contract_liabilities
                           + (current_borrowings or 0.0))
    gross_profit = revenue - cogs
    net_profit = gross_profit - opex - payroll - depreciation - finance_cost - tax_pl + other_income
    ppe_net = fixed_assets - accum_dep

    def ratio(value, formula, inputs=None):
        return {"value": (round(value, 4) if value is not None else None),
                "formula": formula, "inputs": inputs or {}}

    out = {
        "gross_profit_margin": ratio(
            (gross_profit / revenue) if revenue else None, "gross_profit / revenue"),
        "operating_profit_margin": ratio(
            ((gross_profit - opex - payroll - depreciation) / revenue) if revenue else None,
            "(gross_profit - operating_expenses) / revenue"),
        "net_profit_margin": ratio(
            (net_profit / revenue) if revenue else None, "net_profit / revenue"),
        "return_on_assets": ratio(
            (net_profit / total_assets) if total_assets else None, "net_profit / total_assets"),
        "return_on_equity": ratio(
            (net_profit / equity) if equity else None, "net_profit / equity"),
        "current_ratio": ratio(
            (current_assets / current_liabilities) if current_liabilities else None,
            "current_assets / current_liabilities"),
        "quick_ratio": ratio(
            ((current_assets - inventory) / current_liabilities) if current_liabilities else None,
            "(current_assets - inventory) / current_liabilities"),
        "cash_ratio": ratio(
            (cash / current_liabilities) if current_liabilities else None,
            "cash / current_liabilities"),
        "inventory_turnover": ratio(
            (cogs / inventory) if inventory else None, "cogs / inventory"),
        "inventory_days": ratio(
            (365.0 * inventory / cogs) if cogs else None, "365 x inventory / cogs"),
        "receivables_turnover": ratio(
            (revenue / receivables) if receivables else None, "revenue / receivables"),
        "days_sales_outstanding": ratio(
            (365.0 * receivables / revenue) if revenue else None, "365 x receivables / revenue"),
        "payables_days": ratio(
            (365.0 * payables / cogs) if cogs else None, "365 x payables / cogs"),
        "asset_turnover": ratio(
            (revenue / total_assets) if total_assets else None, "revenue / total_assets"),
        "debt_to_equity": ratio(
            ((loans + payables + provisions) / equity) if equity else None,
            "total_liabilities / equity"),
        "gearing": ratio(
            (loans / equity) if equity else None, "borrowings / equity"),
        "interest_coverage": ratio(
            ((net_profit + finance_cost + tax_pl) / finance_cost)
            if finance_cost and (net_profit + finance_cost + tax_pl) else None,
            "(net_profit + finance_cost + tax expense) / finance_cost"),
        "working_capital": ratio(
            (current_assets - current_liabilities) if current_assets or current_liabilities else None,
            "current_assets - current_liabilities"),
        "opex_ratio": ratio(
            ((opex + payroll) / revenue) if revenue else None,
            "(operating_expenses + payroll) / revenue"),
        "depreciation_to_ppe": ratio(
            (depreciation / ppe_net) if ppe_net else None, "depreciation / net_PPE"),
        "receivables_to_revenue": ratio(
            (receivables / revenue) if revenue else None, "receivables / revenue"),
        "inventory_to_current_assets": ratio(
            (inventory / current_assets) if current_assets else None,
            "inventory / current_assets"),
    }
    out["derived"] = {
        "revenue": round(revenue, 2), "cogs": round(cogs, 2),
        "gross_profit": round(gross_profit, 2), "opex": round(opex, 2),
        "payroll": round(payroll, 2), "depreciation": round(depreciation, 2),
        "finance_cost": round(finance_cost, 2), "tax": round(tax, 2),
        "tax_expense": round(tax_pl, 2),
        "net_profit": round(net_profit, 2), "total_assets": round(total_assets, 2),
        "current_assets": round(current_assets, 2),
        "current_liabilities": round(current_liabilities, 2),
        "receivables": round(receivables, 2), "inventory": round(inventory, 2),
        "cash": round(cash, 2), "payables": round(payables, 2),
        "loans": round(loans, 2), "equity": round(equity, 2),
        "net_ppe": round(ppe_net, 2), "provisions": round(provisions, 2),
        "contract_liabilities": round(contract_liabilities, 2),
        "current_borrowings": round(current_borrowings or 0.0, 2),
        "other_income": round(other_income, 2),
    }
    if prior_classified:
        out["prior_derived"] = compute_ratio_set(prior_classified)["derived"]
    return out


def horizontal_analysis(current_tb: list[dict], prior_tb: list[dict], coa_map: dict,
                        manual: Optional[dict] = None, total_assets_prior: float = 0.0) -> dict:
    """Horizontal (period-on-period) analysis per account (plan §6.1)."""
    prior_map = {str(r.get("account_code")): _num(r.get("balance")) for r in prior_tb or []}
    rows = []
    total_abs_movement = 0.0
    for r in current_tb or []:
        code = str(r.get("account_code") or "")
        cur_bal = _num(r.get("balance"))
        prior_bal = prior_map.get(code)
        if prior_bal is None:
            continue
        movement = cur_bal - prior_bal
        pct = (movement / abs(prior_bal) * 100.0) if abs(prior_bal) > 0.01 else None
        total_abs_movement += abs(movement)
        rows.append({
            "account_code": code,
            "account_name": r.get("account_name") or code,
            "classification": classify_account(code, r.get("account_name") or "",
                                               coa_map.get(code), (manual or {}).get(code)),
            "current": round(cur_bal, 2), "prior": round(prior_bal, 2),
            "movement": round(movement, 2),
            "movement_pct": round(pct, 2) if pct is not None else None,
        })
    rows.sort(key=lambda r: abs(r["movement"]), reverse=True)
    for r in rows:
        contribution = (abs(r["movement"]) / total_abs_movement * 100.0) if total_abs_movement else None
        r["contribution_pct"] = round(contribution, 2) if contribution is not None else None
        notable_abs = (total_assets_prior and abs(r["movement"]) > MOVEMENT_ABS_RATIO * total_assets_prior)
        notable_pct = r["movement_pct"] is not None and abs(r["movement_pct"]) >= MOVEMENT_PCT_THRESHOLD
        r["notable"] = bool(notable_abs or notable_pct)
    return {"rows": rows[:200], "movement_total": round(total_abs_movement, 2)}


def vertical_analysis(classified: dict) -> list[dict]:
    """Vertical analysis: each classification as % of revenue (plan §6.2)."""
    revenue = class_total(classified, "revenue") or 0.0
    out = []
    for cls in CLASSIFICATIONS:
        val = class_total(classified, cls)
        if not val and cls != "revenue":
            continue
        out.append({
            "classification": cls,
            "amount": round(val, 2),
            "pct_of_revenue": round((val / revenue * 100.0) if revenue else None, 2)
            if revenue else None,
        })
    return out


def safe_pct_change(current: float, prior: float) -> Optional[float]:
    if abs(prior) < 0.01:
        return None
    return round((current - prior) / abs(prior) * 100.0, 2)
