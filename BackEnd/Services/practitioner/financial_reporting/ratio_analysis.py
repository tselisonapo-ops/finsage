"""FinSage AAR — financial ratio computation (no Blueprint).

Pure-Python ratio engine used by the Financial Reporting ``/ratio-analysis``
endpoint. Reads statement figures from
``financial_data.get_financial_statements(...)`` defensively and computes the
standard management-report ratios. Every ratio is returned as
``{value: float|None, formula: str}``; a missing input figure or a zero
denominator yields ``value=None`` rather than a division-by-zero error.

All arithmetic is performed in code here (never in-head) so each ratio is
auditable and re-computable from the source figures.
"""
from __future__ import annotations

from typing import Any, Optional


def _to_float(value: Any) -> Optional[float]:
    """Best-effort numeric coercion. Non-numeric / None -> None."""
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN guard
        return None
    return f


def _amount(entry: Any) -> Optional[float]:
    """Extract a numeric amount from a figures-dict entry (dict or scalar)."""
    if entry is None:
        return None
    if isinstance(entry, dict):
        return _to_float(entry.get("amount"))
    return _to_float(entry)


def _figure(figures: dict, key_candidates=(), label_substrs=()) -> Optional[float]:
    """Look up a statement figure by explicit key, then by label substring.

    The client-schema statement table is an integration boundary whose exact
    line codes are not guaranteed, so we try a set of conventional keys and
    fall back to a case-insensitive label match. Returns None when no figure
    can be resolved.
    """
    if not figures:
        return None
    # 1) explicit key match
    for k in key_candidates:
        if k in figures:
            amt = _amount(figures[k])
            if amt is not None:
                return amt
    # 2) label-substring match across all entries
    subs = [s.lower() for s in label_substrs if s]
    if subs:
        for entry in figures.values():
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("label") or entry.get("line_label") or "").lower()
            if not label:
                continue
            if any(s in label for s in subs):
                amt = _amount(entry)
                if amt is not None:
                    return amt
    return None


def _ratio(value: Optional[float], formula: str) -> dict:
    """Package a ratio result. ``value`` is rounded to 4 dp when present."""
    return {
        "value": (round(value, 4) if value is not None else None),
        "formula": formula,
    }


def compute_ratios(financial_data, company_id, target_company_id, period_end, cur=None) -> dict:
    """Compute the standard management-report ratio set.

    Returns a dict keyed by ratio name; each value is
    ``{value: float|None, formula: str}``. Missing figures or zero
    denominators produce ``value=None``.
    """
    fig = financial_data.get_financial_statements(
        company_id, target_company_id, period_end, cur=cur
    ) or {}

    # ── pull the individual figures (defensive, multi-key) ───────────────────
    current_assets = _figure(
        fig,
        key_candidates=("balance_sheet.current_assets", "bs.current_assets",
                        "current_assets", "BS_CA", "statement_of_position.current_assets"),
        label_substrs=("current asset", "current_assets"),
    )
    inventory = _figure(
        fig,
        key_candidates=("balance_sheet.inventory", "bs.inventory", "inventory",
                        "inventories", "BS_INV"),
        label_substrs=("inventor", "stock"),
    )
    receivables = _figure(
        fig,
        key_candidates=("balance_sheet.receivables", "bs.receivables", "receivables",
                        "trade_receivables", "accounts_receivable", "BS_AR"),
        label_substrs=("receivable", "debtor"),
    )
    cash = _figure(
        fig,
        key_candidates=("balance_sheet.cash", "bs.cash", "cash", "cash_and_equivalents",
                        "BS_CASH"),
        label_substrs=("cash", "bank"),
    )
    current_liabilities = _figure(
        fig,
        key_candidates=("balance_sheet.current_liabilities", "bs.current_liabilities",
                        "current_liabilities", "BS_CL", "statement_of_position.current_liabilities"),
        label_substrs=("current liabilit", "current_liabilities"),
    )
    total_assets = _figure(
        fig,
        key_candidates=("balance_sheet.total_assets", "bs.total_assets", "total_assets",
                        "BS_TA", "statement_of_position.total_assets"),
        label_substrs=("total asset", "total_assets"),
    )
    total_liabilities = _figure(
        fig,
        key_candidates=("balance_sheet.total_liabilities", "bs.total_liabilities",
                        "total_liabilities", "BS_TL"),
        label_substrs=("total liabilit", "total_liabilities"),
    )
    equity = _figure(
        fig,
        key_candidates=("balance_sheet.equity", "bs.equity", "equity",
                        "total_equity", "shareholders_equity", "BS_EQ"),
        label_substrs=("equit", "shareholder", "net asset"),
    )
    revenue = _figure(
        fig,
        key_candidates=("income_statement.revenue", "is.revenue", "revenue",
                        "sales", "turnover", "total_revenue"),
        label_substrs=("revenue", "turnover", "sales"),
    )
    cogs = _figure(
        fig,
        key_candidates=("income_statement.cogs", "is.cogs", "cogs",
                        "cost_of_sales", "cost_of_goods_sold"),
        label_substrs=("cost of sale", "cost of goods", "cogs"),
    )
    gross_profit = _figure(
        fig,
        key_candidates=("income_statement.gross_profit", "is.gross_profit",
                        "gross_profit", "gp"),
        label_substrs=("gross profit", "gross_profit"),
    )
    net_income = _figure(
        fig,
        key_candidates=("income_statement.net_income", "is.net_income",
                        "net_income", "net_profit", "profit_for_the_period",
                        "profit_after_tax"),
        label_substrs=("net profit", "net income", "profit for the period",
                       "profit after tax"),
    )

    # ── compute each ratio (guard every denominator) ─────────────────────────
    ratios: dict = {}

    # Current ratio = current assets / current liabilities
    if (current_assets is not None and current_liabilities is not None
            and current_liabilities != 0):
        ratios["current_ratio"] = _ratio(
            current_assets / current_liabilities,
            "Current Assets / Current Liabilities",
        )
    else:
        ratios["current_ratio"] = _ratio(None, "Current Assets / Current Liabilities")

    # Quick ratio = (current assets − inventory) / current liabilities
    if (current_assets is not None and current_liabilities is not None
            and current_liabilities != 0):
        inv = inventory or 0.0
        ratios["quick_ratio"] = _ratio(
            (current_assets - inv) / current_liabilities,
            "(Current Assets − Inventory) / Current Liabilities",
        )
    else:
        ratios["quick_ratio"] = _ratio(
            None, "(Current Assets − Inventory) / Current Liabilities")

    # Debt-to-equity = total liabilities / equity
    if (total_liabilities is not None and equity is not None and equity != 0):
        ratios["debt_to_equity"] = _ratio(
            total_liabilities / equity,
            "Total Liabilities / Equity",
        )
    else:
        ratios["debt_to_equity"] = _ratio(None, "Total Liabilities / Equity")

    # Gross margin = gross profit / revenue
    if gross_profit is None and revenue is not None and cogs is not None:
        gross_profit = revenue - cogs  # derive when not reported directly
    if (gross_profit is not None and revenue is not None and revenue != 0):
        ratios["gross_margin"] = _ratio(
            gross_profit / revenue,
            "Gross Profit / Revenue",
        )
    else:
        ratios["gross_margin"] = _ratio(None, "Gross Profit / Revenue")

    # Net margin = net income / revenue
    if (net_income is not None and revenue is not None and revenue != 0):
        ratios["net_margin"] = _ratio(
            net_income / revenue,
            "Net Income / Revenue",
        )
    else:
        ratios["net_margin"] = _ratio(None, "Net Income / Revenue")

    # Return on assets = net income / total assets
    if (net_income is not None and total_assets is not None and total_assets != 0):
        ratios["return_on_assets"] = _ratio(
            net_income / total_assets,
            "Net Income / Total Assets",
        )
    else:
        ratios["return_on_assets"] = _ratio(None, "Net Income / Total Assets")

    # Return on equity = net income / equity
    if (net_income is not None and equity is not None and equity != 0):
        ratios["return_on_equity"] = _ratio(
            net_income / equity,
            "Net Income / Equity",
        )
    else:
        ratios["return_on_equity"] = _ratio(None, "Net Income / Equity")

    # Asset turnover = revenue / total assets
    if (revenue is not None and total_assets is not None and total_assets != 0):
        ratios["asset_turnover"] = _ratio(
            revenue / total_assets,
            "Revenue / Total Assets",
        )
    else:
        ratios["asset_turnover"] = _ratio(None, "Revenue / Total Assets")

    # Inventory turnover = cost of goods sold / inventory
    if (cogs is not None and inventory is not None and inventory != 0):
        ratios["inventory_turnover"] = _ratio(
            cogs / inventory,
            "Cost of Goods Sold / Inventory",
        )
    else:
        ratios["inventory_turnover"] = _ratio(None, "Cost of Goods Sold / Inventory")

    # Receivables days = (receivables / revenue) × 365
    if (receivables is not None and revenue is not None and revenue != 0):
        ratios["receivables_days"] = _ratio(
            (receivables / revenue) * 365.0,
            "(Receivables / Revenue) × 365",
        )
    else:
        ratios["receivables_days"] = _ratio(None, "(Receivables / Revenue) × 365")

    return ratios
