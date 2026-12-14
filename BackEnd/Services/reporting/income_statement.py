from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from BackEnd.Services.company_context import get_company_context
from BackEnd.Services.industry_profiles import get_industry_profile
from BackEnd.Services import accounting_classifiers as ac
from . import reporting_helpers as rh


def get_pnl_full_v2(
    self,
    company_id: int,
    date_from: date,
    date_to: date,
    template: str = "ifrs",
    basis: str = "external",
    compare: str = "none",
    cols_mode: int = 1,
    detail: str = "summary",
    ctx: Optional[Dict[str, Any]] = None,
    prior_from: Optional[date] = None,
    prior_to: Optional[date] = None,
    comparison_ranges: Optional[List[Tuple[date, date]]] = None,
    comparison_years: int = 1,
    **_unused: Any,
) -> Dict[str, Any]:
    """
    IAS 1-style multi-tier P&L with optional Manufacturing Account section.
    - basis is always treated as 'external'
    - cols_mode is always 1 (Amount / Prior / Delta)
    - detail controls line density: summary | mid | full
    - when is_manufacturing is True, renders a Manufacturing Account before Revenue
    """

    # -----------------------------
    # Context from DB
    # -----------------------------
    ctx = ctx or get_company_context(self, company_id)
    if not ctx:
        ctx = {}

    currency = ctx.get("currency") or "USD"
    company_name = ctx.get("name") or ctx.get("company_name") or ""

    organization_type = (
        ctx.get("organization_type")
        or ctx.get("organisation_type")
        or "private_company"
    ).strip().lower()

    org_labels = rh.org_statement_labels(organization_type)

    industry = ctx.get("industry") or org_labels.get("industry") or ""
    sub_industry = ctx.get("sub_industry") or ""
    prof = ctx.get("industry_profile") or get_industry_profile(industry, sub_industry)
    
    # Project ledger settings for construction businesses
    show_project_ledger = bool(prof.get("show_project_ledger", False))
    project_ledger_enabled = show_project_ledger

    template = (template or "ifrs").lower()
    if template not in ("ifrs", "npo"):
        template = "ifrs"

    basis = (basis or "external").lower()
    if basis not in ("external", "management"):
        basis = "external"

    compare = (compare or "none").lower()
    if compare not in ("none", "prior_period", "prior_year", "multi_year"):
        compare = "none"

    detail = (detail or "summary").lower()
    DETAIL_MAP = {
        "summary": "summary",
        "ias1": "summary",
        "collapsed": "summary",
        "mid": "semi",
        "semi": "semi",
        "semi-detailed": "semi",
        "semidetailed": "semi",
        "full": "full",
        "detailed": "full",
    }
    mode = DETAIL_MAP.get(detail, "summary")

    cols_mode = 1

    # -----------------------------
    # Industry switches
    # -----------------------------
    uses_cogs = bool(prof.get("uses_cogs", False))
    is_service_only = bool(prof.get("is_service_only", False))
    show_cogs = uses_cogs and not is_service_only

    # Manufacturing detection
    pnl_layout_key = (prof.get("pnl_layout") or "").strip().lower()
    is_manufacturing = bool(
        prof.get("is_manufacturing")
        or prof.get("uses_manufacturing")
        or pnl_layout_key in ("manufacturing", "manufacturing_multi_step", "factory")
    )
    
    # Construction detection (project_wip layout)
    is_construction = pnl_layout_key == "project_wip"

    inventory_method = (prof.get("inventory_method") or "perpetual").lower()

    # -----------------------------
    # TB rows for current + comparisons
    # -----------------------------
    cur_rows = self.get_pnl_trial_balance_movement(company_id, date_from, date_to) or []

    if comparison_ranges is None:
        comparison_ranges = []

        if compare == "multi_year":
            try:
                comparison_years = int(comparison_years or 1)
            except Exception:
                comparison_years = 1

            comparison_years = max(1, min(comparison_years, 10))

            for i in range(1, comparison_years):
                comparison_ranges.append((
                    rh.shift_year(date_from, i),
                    rh.shift_year(date_to, i),
                ))

        elif compare != "none":
            if prior_from and prior_to:
                comparison_ranges.append((prior_from, prior_to))
            else:
                pf, pt = rh.build_compare_range(date_from, date_to, compare)
                if pf and pt:
                    comparison_ranges.append((pf, pt))

    comparison_rows_by_key: Dict[str, List[Dict[str, Any]]] = {}
    comparison_labels_by_key: Dict[str, str] = {}

    for idx, (pf, pt) in enumerate(comparison_ranges, start=1):
        key = "pri" if idx == 1 else f"p{idx}"
        comparison_rows_by_key[key] = self.get_pnl_trial_balance_movement(company_id, pf, pt) or []
        comparison_labels_by_key[key] = rh.label_period(pf, pt)

    has_prior = len(comparison_ranges) > 0
    pri_from, pri_to = comparison_ranges[0] if has_prior else (None, None)
    pri_rows = comparison_rows_by_key.get("pri", []) if has_prior else []

    cur_label = rh.label_period(date_from, date_to)
    pri_label = comparison_labels_by_key.get("pri", "") if has_prior else ""

    # -----------------------------
    # Columns
    # -----------------------------
    columns = [{"key": "cur", "label": "Current"}]

    if has_prior:
        columns.append({"key": "pri", "label": "Prior"})
        for idx in range(2, len(comparison_ranges) + 1):
            columns.append({"key": f"p{idx}", "label": f"Prior {idx}"})
        columns.append({"key": "delta", "label": "Δ"})

    # -----------------------------
    # Helpers
    # -----------------------------
    def _row_key(r: Dict[str, Any]) -> str:
        return str(r.get("code") or r.get("account") or "").strip()

    def _pnl_contrib(r: Dict[str, Any]) -> float:
        kind = ac._classify_tb_row(r)
        dr = float(r.get("debit") or r.get("debit_total") or 0.0)
        cr = float(r.get("credit") or r.get("credit_total") or 0.0)

        if kind == "revenue":
            return cr - dr
        if kind in ("cogs", "expense"):
            return -(dr - cr)

        text = ac._row_text(r)
        if any(k in text for k in ("income", "interest received", "other income", "gain")):
            return cr - dr
        return -(dr - cr)

    def _emit(code: str, name: str, values: Dict[str, float], meta: Optional[dict] = None) -> Dict[str, Any]:
        out = {"code": code or "", "name": name or "", "values": values}
        if meta:
            out["meta"] = meta
        return out

    def _is_manufacturing_row(r: Dict[str, Any]) -> bool:
        if not is_manufacturing:
            return False

        raw = r.get("raw_row") or {}

        role = str(
            r.get("role")
            or raw.get("role")
            or ""
        ).strip().lower()

        if role in (
            "direct_materials_cost",
            "direct_labour_cost",
            "direct_labor_cost",
            "direct_subcontractor_cost",
            "manufacturing_overhead",
            "manufacturing_wip",
        ):
            return True

        code = _row_key(r).upper()

        if code.startswith("PL_MFG_") or code.startswith("MFG_"):
            return True

        # Manufacturing production-cost accounts may arrive from the
        # trial balance without their COA role. Fall back to the
        # account's descriptive fields in that case.
        text = " ".join(
            str(r.get(k) or raw.get(k) or "")
            for k in (
                "name",
                "account_name",
                "description",
                "category",
                "subcategory",
                "section",
                "standard",
            )
        ).strip().lower()

        if any(x in text for x in (
            "direct material",
            "materials consumed",
            "material consumed",
            "direct labour",
            "direct labor",
            "production labour",
            "production labor",
            "direct production wage",
            "production line wage",
            "direct subcontractor",
            "subcontracted production",
            "subcontracted manufacturing",
            "manufacturing overhead",
            "production overhead",
            "factory overhead",
            "manufacturing cost",
            "production cost",
        )):
            return True

        return False

    def _is_finance_cost(r: Dict[str, Any]) -> bool:
        """Check if an expense is a finance cost (interest, lease, etc.)"""
        k = ac._classify_tb_row(r)
        if k not in ("expense", "finance"):
            return False

        text = ac._row_text(r).lower()

        # Interest Receivable is a balance sheet asset, not a finance cost
        if "interest receivable" in text:
            return False

        # Depreciation is NOT a finance cost - it's operating expense
        if "depreciation" in text or "depreciates" in text:
            return False

        # Keywords that indicate finance costs
        finance_keywords = [
            "interest expense", "interest paid", "interest on",
            "loan interest", "lease interest", "finance charge",
            "borrowing cost", "finance cost"
        ]

        # Lease amortization can be finance cost under IFRS 16
        if "lease amortization" in text or "right-of-use amortization" in text:
            return True

        return any(kw in text for kw in finance_keywords)

    def _is_wip_account(r: Dict[str, Any]) -> bool:
        """Check if an account is WIP that should not appear in P&L"""
        text = ac._row_text(r).lower()
        wip_keywords = [
            "work in progress", "work-in-progress", "wip",
            "construction in progress", "cip", "inventories",
            "project inventory", "contract costs"
        ]
        return any(kw in text for kw in wip_keywords)

    def _is_pnl_row(r: Dict[str, Any]) -> bool:
        if _is_manufacturing_row(r):
            return True
        # WIP is balance sheet, not P&L
        if _is_wip_account(r):
            return False
        k = ac._classify_tb_row(r)
        return k in ("revenue", "cogs", "expense", "other", "finance")

    cur_rows = [r for r in cur_rows if _is_pnl_row(r)]
    pri_rows = [r for r in pri_rows if _is_pnl_row(r)] if has_prior else []

    def _group_rows(rows: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        groups = {
            "manufacturing": [],
            "revenue": [],
            "cogs": [],
            "expense": [],
            "finance": [],
            "other": [],
        }
        for r in rows:
            if _is_manufacturing_row(r):
                groups["manufacturing"].append(r)
                continue
            # Skip WIP in P&L
            if _is_wip_account(r):
                continue
            k = ac._classify_tb_row(r)
            # Move finance costs to separate section
            if _is_finance_cost(r):
                groups["finance"].append(r)
                continue
            # For construction, upgrade project costs from expense to cogs
            if k == "expense":
                text = ac._row_text(r).lower()
                project_patterns = [
                    "direct material", "materials consumed", "project materials",
                    "direct labour", "direct labor", "project labour",
                    "direct subcontractor", "subcontractor cost",
                    "equipment hire", "project transport", "project fuel",
                    "project consumables", "construction equipment"
                ]
                if any(p in text for p in project_patterns):
                    k = "cogs"
            if k in groups:
                groups[k].append(r)
        return groups

    def _is_tax(r: Dict[str, Any]) -> bool:
        text = ac._row_text(r)
        tag = (ac._std_tag(r) or "").lower()
        code = str(r.get("code") or r.get("account") or "").strip()

        if any(x in text for x in ("vat", "gst", "output vat", "input vat", "value added")):
            return False
        if code in ("1410", "2310"):
            return False

        if "income tax" in text or "corporate tax" in text or "ias 12" in tag:
            return True
        return False

    def _without_tax(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [r for r in rows if not _is_tax(r)]

    cur_tax_rows = [r for r in cur_rows if _is_tax(r)]
    cur_g = _group_rows(_without_tax(cur_rows))
    pri_g = _group_rows(_without_tax(pri_rows)) if has_prior else {
        "manufacturing": [], "revenue": [], "cogs": [], "expense": [], "other": [], "finance": []
    }

    # Perpetual filter for external view
    if show_cogs and inventory_method == "perpetual":
        def keep_cogs_row(r):
            code = str(r.get("code") or r.get("account") or "")
            if code.startswith("PL_COS_"):
                return True
            b = ac._pnl_bucket(r, prof)
            return b not in ("PURCHASES", "PURCHASE_DISCOUNTS", "PURCHASE_RETURNS", "INV_BEGIN", "INV_END", "FREIGHT_IN")

        cur_g["cogs"] = [r for r in cur_g["cogs"] if keep_cogs_row(r)]
        if has_prior:
            pri_g["cogs"] = [r for r in pri_g["cogs"] if keep_cogs_row(r)]

    # -----------------------------
    # Comparison maps
    # -----------------------------
    comparison_by_code: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for key, rows_for_key in comparison_rows_by_key.items():
        comparison_by_code[key] = {
            _row_key(r): r for r in (rows_for_key or [])
        }

    def _vals_multi(cur_amt: float, comparison_amounts: Optional[Dict[str, float]] = None) -> Dict[str, float]:
        v = {"cur": float(cur_amt)}
        comparison_amounts = comparison_amounts or {}

        if has_prior:
            pri_amt = float(comparison_amounts.get("pri", 0.0))
            v["pri"] = pri_amt

            for idx in range(2, len(comparison_ranges) + 1):
                k = f"p{idx}"
                v[k] = float(comparison_amounts.get(k, 0.0))

            v["delta"] = float(v["cur"] - v["pri"])

        return v

    def _line_amounts_from_rows(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], float]:
        ranked = sorted(rows, key=lambda r: abs(_pnl_contrib(r)), reverse=True)
        show = ranked[:8] if mode == "semi" else ranked

        lines: List[Dict[str, Any]] = []
        for r in show:
            code = _row_key(r)
            name = r.get("name") or code

            if show_cogs and inventory_method == "perpetual":
                if (
                    code.startswith("PL_COS_")
                    and (name or "").strip().lower() in ("purchases", "purchase", "inventory purchases")
                ):
                    name = "Cost of sales"

            cur_amt = _pnl_contrib(r)
            comparison_amounts: Dict[str, float] = {}

            if has_prior:
                for key, by_code in comparison_by_code.items():
                    comparison_row = by_code.get(code)
                    comparison_amounts[key] = (
                        _pnl_contrib(comparison_row) if comparison_row else 0.0
                    )

            v = _vals_multi(cur_amt, comparison_amounts)
            if not rh.line_has_amount({"values": v}):
                continue

            lines.append(_emit(code, name, v, meta={
                "section": r.get("section"),
                "category": r.get("category"),
            }))

        total = float(sum(_pnl_contrib(r) for r in rows))
        return lines, total

    # -----------------------------
    # Group totals
    # -----------------------------
    pnl_labels = prof.get("pnl_labels") or {}
    cogs_label = pnl_labels.get("cogs") or ("Cost of sales" if show_cogs else "Cost of revenue")

    mfg_lines, mfg_total   = _line_amounts_from_rows(cur_g["manufacturing"])
    rev_lines, rev_total   = _line_amounts_from_rows(cur_g["revenue"])
    cogs_lines, cogs_total = _line_amounts_from_rows(cur_g["cogs"])
    exp_lines, exp_total   = _line_amounts_from_rows(cur_g["expense"])
    fin_lines, fin_total   = _line_amounts_from_rows(cur_g.get("finance", []))
    oth_lines, oth_total   = _line_amounts_from_rows(cur_g["other"])

    def _total_for_group(key: str, group_name: str) -> float:
        rows_for_key = comparison_rows_by_key.get(key, []) or []
        rows_for_key = [r for r in rows_for_key if _is_pnl_row(r)]
        tax_filtered = _without_tax(rows_for_key)
        grouped = _group_rows(tax_filtered)
        return float(sum(_pnl_contrib(r) for r in grouped.get(group_name, [])))

    def _tax_total_for_key(key: str) -> float:
        rows_for_key = comparison_rows_by_key.get(key, []) or []
        rows_for_key = [r for r in rows_for_key if _is_pnl_row(r)]
        return float(sum(_pnl_contrib(r) for r in rows_for_key if _is_tax(r)))

    mfg_totals_cmp: Dict[str, float] = {}
    rev_totals_cmp: Dict[str, float] = {}
    cogs_totals_cmp: Dict[str, float] = {}
    exp_totals_cmp: Dict[str, float] = {}
    fin_totals_cmp: Dict[str, float] = {}
    oth_totals_cmp: Dict[str, float] = {}
    tax_totals_cmp: Dict[str, float] = {}

    if has_prior:
        for idx in range(1, len(comparison_ranges) + 1):
            key = "pri" if idx == 1 else f"p{idx}"
            mfg_totals_cmp[key] = _total_for_group(key, "manufacturing")
            rev_totals_cmp[key] = _total_for_group(key, "revenue")
            cogs_totals_cmp[key] = _total_for_group(key, "cogs")
            exp_totals_cmp[key] = _total_for_group(key, "expense")
            fin_totals_cmp[key] = _total_for_group(key, "finance")
            oth_totals_cmp[key] = _total_for_group(key, "other")
            tax_totals_cmp[key] = _tax_total_for_key(key)

    tax_cur = float(sum(_pnl_contrib(r) for r in cur_tax_rows))

    def _calc_comparison_totals() -> Dict[str, Dict[str, float]]:
        out: Dict[str, Dict[str, float]] = {}
        if not has_prior:
            return out

        for idx in range(1, len(comparison_ranges) + 1):
            k = "pri" if idx == 1 else f"p{idx}"

            rev = rev_totals_cmp.get(k, 0.0)
            cogs = cogs_totals_cmp.get(k, 0.0)
            exp = exp_totals_cmp.get(k, 0.0)
            fin = fin_totals_cmp.get(k, 0.0)
            oth = oth_totals_cmp.get(k, 0.0)
            tax = tax_totals_cmp.get(k, 0.0)

            gross = rev + cogs  # Always use COGS
            op_profit = gross + exp
            pbt = op_profit + oth - fin  # Subtract finance costs
            net = pbt + tax

            out[k] = {
                "revenue": rev,
                "cogs": cogs,
                "gross_profit": gross,
                "operating_expenses": exp,
                "operating_profit": op_profit,
                "finance_costs": fin,
                "other": oth,
                "profit_before_tax": pbt,
                "tax": tax,
                "net": net,
            }

        return out

    cmp_totals = _calc_comparison_totals()
    gross_cur = rev_total + cogs_total  # Always include COGS for construction businesses
    op_profit_cur = gross_cur + exp_total
    pbt_cur = op_profit_cur + oth_total - fin_total  # Subtract finance costs
    net_cur = pbt_cur + tax_cur
    net_pri = cmp_totals.get("pri", {}).get("net", 0.0)

    def _comparison_amounts_for(total_key: str) -> Dict[str, float]:
        out: Dict[str, float] = {}
        if not has_prior:
            return out
        for idx in range(1, len(comparison_ranges) + 1):
            k = "pri" if idx == 1 else f"p{idx}"
            out[k] = float(cmp_totals.get(k, {}).get(total_key, 0.0))
        return out

    # -----------------------------
    # Sections Assembly
    # -----------------------------
    out_sections: List[Dict[str, Any]] = []

    def _section(
        key: str,
        label: str,
        lines: List[Dict[str, Any]],
        total_cur: float,
        comparison_amounts: Optional[Dict[str, float]] = None,
    ):
        totals = _vals_multi(total_cur, comparison_amounts if has_prior else None)
        out_sections.append({
            "key": key,
            "label": label,
            "lines": lines,
            "totals": totals,
        })

    # ✅ 1. Manufacturing Account Section (Precedes Revenue)
    if is_manufacturing:
        _section(
            "manufacturing_account",
            "Manufacturing Account (Cost of Production)",
            mfg_lines,
            abs(mfg_total),
            {k: abs(v) for k, v in mfg_totals_cmp.items()},
        )

    # 2. Revenue
    _section(
        "revenue",
        "Revenue",
        rev_lines,
        rev_total,
        rev_totals_cmp,
    )

    # 3. Cost of Sales & Gross Profit
    if show_cogs:
        _section(
            "cogs",
            cogs_label,
            cogs_lines,
            cogs_total,
            cogs_totals_cmp,
        )
        _section(
            "gross_profit",
            org_labels["gross_profit"],
            [],
            gross_cur,
            _comparison_amounts_for("gross_profit"),
        )
    else:
        _section(
            "gross_profit",
            org_labels["total_income"],
            [],
            rev_total,
            rev_totals_cmp,
        )

    # 4. Operating Expenses
    _section(
        "operating_expenses",
        org_labels["total_expenses"],
        exp_lines,
        exp_total,
        exp_totals_cmp,
    )

    # 5. Operating Profit (before finance costs)
    _section(
        "operating_profit",
        org_labels["operating_income"],
        [],
        op_profit_cur,
        _comparison_amounts_for("operating_profit"),
    )

    # 6. Finance Costs
    if fin_total != 0 or fin_lines:
        _section(
            "finance_costs",
            "Finance costs",
            fin_lines,
            fin_total,
            fin_totals_cmp,
        )

    # 7. Other Income/Expenses & Profit Before Tax
    _section(
        org_labels["operating_income"],
        [],
        op_profit_cur,
        _comparison_amounts_for("operating_profit"),
    )

    # 8. Other Income/Expenses & Profit Before Tax
    _section(
        "other",
        "Other income/(expense)",
        oth_lines,
        oth_total,
        oth_totals_cmp,
    )
    _section(
        "profit_before_tax",
        org_labels["profit_before_tax"],
        [],
        pbt_cur,
        _comparison_amounts_for("profit_before_tax"),
    )

    # 8. Tax
    net_values = _vals_multi(net_cur, _comparison_amounts_for("net"))
    if abs(tax_cur) > 1e-9 or any(abs(v or 0.0) > 1e-9 for v in tax_totals_cmp.values()):
        tax_lines, _ = _line_amounts_from_rows(cur_tax_rows)
        _section(
            "tax",
            org_labels["tax"],
            tax_lines,
            tax_cur,
            tax_totals_cmp,
        )

    # -----------------------------
    # Comparison periods metadata
    # -----------------------------
    comparison_periods = []
    if has_prior:
        for idx, (pf, pt) in enumerate(comparison_ranges, start=1):
            k = "pri" if idx == 1 else f"p{idx}"
            comparison_periods.append({
                "key": k,
                "from": pf.isoformat(),
                "to": pt.isoformat(),
                "label": comparison_labels_by_key.get(k, rh.label_period(pf, pt)),
            })

    labels = {"cur": cur_label}
    if has_prior:
        labels["pri"] = pri_label
        for idx in range(2, len(comparison_ranges) + 1):
            k = f"p{idx}"
            labels[k] = comparison_labels_by_key.get(k, "")

    # -----------------------------
    # Statement response
    # -----------------------------
    return {
        "meta": {
            "company_id": company_id,
            "company_name": company_name,
            "currency": currency,
            "statement": "pnl",
            "statement_title": org_labels["statement_title"],
            "organization_type": organization_type,
            "template": template,
            "basis": basis,
            "detail": mode,
            "compare": compare if has_prior else "none",
            "cols_mode": cols_mode,
            "layout": "manufacturing_pnl" if is_manufacturing else "multi_tier_pnl",
            "industry_profile": prof,
            "period": {"from": date_from.isoformat(), "to": date_to.isoformat()},
            "prior_period": {"from": pri_from.isoformat(), "to": pri_to.isoformat()} if has_prior else None,
            "comparison_periods": comparison_periods,
            "labels": labels,
        },
        "columns": columns,
        "sections": out_sections,
        "net_result": {
            "label": org_labels["net_result"],
            "values": dict(net_values),
            "amount": float(net_cur),
            "prior_amount": float(net_pri) if has_prior else None,
        },
    }

    return stmt
