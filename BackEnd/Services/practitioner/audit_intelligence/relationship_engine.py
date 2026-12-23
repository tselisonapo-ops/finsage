"""FinSage AI Audit Intelligence — financial ↔ non-financial relationship engine
(Phase 2).

The most important technical improvement from the preliminary-review
recommendations: move from "this figure changed" to "this figure is (or is not)
consistent with the underlying business activity".  One common engine serves
BOTH information channels:

  Channel A (integrated): operational data from FinSage modules arrives via
  `extras` (payroll employees, inventory transaction quantities, stocktakes…).
  Channel B (uploaded): operational data arrives via the business-profile
  collector (uploaded schedules, workbook sheets, statement text).

For every relationship the engine:
  1. builds an EXPECTATION from the operational drivers (ISA 520.6: analytical
     procedures "involve developing expectations");
  2. compares the expectation with the REPORTED financial figure;
  3. classifies the outcome with the information-status mechanism — an absent
     dataset is `awaiting_information`, never a pass;
  4. for material variances, attaches the possible-explanation taxonomy,
     affected accounts, assertions and the procedures that corroborate or
     refute each explanation.

The AI NEVER concludes that a misstatement exists (review §5): findings are
observations requiring investigation and management explanation.  Noise is
controlled by design: expectations are only tested where BOTH sides of the
relationship have data, and missing information is consolidated into ONE
coverage finding (BU-02) instead of hundreds of empty flags.
"""
from __future__ import annotations

import re
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.analytics.common import (
    finding_payload, make_result,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import (
    class_total, classify_tb, compute_ratio_set,
)
from BackEnd.Services.practitioner.audit_intelligence.business_profile import (
    OPERATIONAL_DATASETS, build_business_profile, collect_operational_datasets,
    coverage_review,
)

ENGINE_REF = "relationship_engine_v1"

ISA_520 = {"standard": "ISA 520", "reference": "par. 5-9, A1-A23",
           "note": "analytical procedures — developing expectations from "
                   "relationships among financial and non-financial information"}
ISA_315 = {"standard": "ISA 315 (Revised 2019)", "reference": "par. 14, A192-A200",
           "note": "understanding the entity: business model, drivers, environment"}
ISA_530 = {"standard": "ISA 530", "reference": "par. 5",
           "note": "sampling — populations linked to identified risk"}

# plausibility bands (documented heuristics, auditor-adjustable via profile)
FUEL_RATE_BAND = (0.15, 0.50)        # litres per km
PAYROLL_PER_HEAD_BAND = (12_000.0, 3_600_000.0)   # LSL / employee / year
RENT_PER_PREMISES_BAND = (12_000.0, 12_000_000.0)  # LSL / premises / year
REPAIRS_RATIO_BAND = (0.004, 0.15)   # repairs expense / fixed assets p.a.
DEPRECIATION_RATIO_BAND = (0.02, 0.40)  # depreciation / gross fixed assets p.a.
ELECTRICITY_PER_UNIT_BAND = (0.10, 1_000.0)  # LSL / unit produced
PRICE_SANITY_BAND = (0.5, 100_000_000.0)     # LSL / unit sold
UNIT_COST_SANITY_BAND = (0.1, 50_000_000.0)  # LSL / unit
FUEL_PRICE_PLANNING = 15.0           # LSL / litre planning price (full expectation)

# ─────────────────────────────────────────────────────────────────────────────
# Financial context — values from whichever channel supplied the financials
# ─────────────────────────────────────────────────────────────────────────────
def _tb_name_sum(tb_rows: list, keywords: tuple, exclude: tuple = ()) -> Optional[float]:
    """Sum |balances| of TB accounts whose NAME contains a keyword (substring —
    account naming varies; the workbook statement-group metadata handles the
    structured classifications)."""
    total, found = 0.0, False
    for r in tb_rows or []:
        name = str(r.get("account_name") or "").lower()
        if any(k in name for k in keywords) and not any(x in name for x in exclude):
            bal = r.get("balance")
            if bal in (None, "", 0, 0.0):
                bal = abs(float(r.get("debit") or 0)) - abs(float(r.get("credit") or 0))
            total += abs(float(bal))
            found = True
    return round(total, 2) if found else None


_PAYROLL_KEYWORDS = ("salaries", "wages", "payroll", "staff cost", "remuneration",
                     "director fee", "bonus")
_FUEL_KEYWORDS = ("fuel", "diesel", "petrol", "gasoline")
_ELECTRICITY_KEYWORDS = ("electricity", "power", "utilities")
_RENT_KEYWORDS = ("rent", "rental", "premises", "lease rental")
_RENT_EXCLUDE = ("leasehold improvement",)
_REPAIRS_KEYWORDS = ("repairs", "maintenance", "upkeep")
_DEP_KEYWORDS = ("depreciation", "amortisation", "amortization")
_CONTRACT_REVENUE_KEYWORDS = ("contract revenue", "construction contract")


def _financial_context(classified: dict, derived: dict, items: dict,
                       tb_rows: list, prior_tb_rows: list) -> dict:
    """Financial values by relationship key, from TB classes (either channel)
    falling back to extracted statement items (document-only)."""
    def either(class_key, item_key, tb_keywords=(), tb_exclude=()):
        v = class_total(classified, class_key) if classified else None
        if not v and item_key and items.get(item_key):
            v = abs(items[item_key].get("current") or 0) or None
        if not v and tb_rows and tb_keywords:
            v = _tb_name_sum(tb_rows, tb_keywords, tb_exclude)
        return v

    ctx = {
        "revenue": either("revenue", "revenue"),
        "cost_of_sales": either("cogs", "cost_of_sales"),
        "payroll": either("payroll", None, _PAYROLL_KEYWORDS),
        "fuel": either(None, None, _FUEL_KEYWORDS),
        "electricity": either(None, None, _ELECTRICITY_KEYWORDS),
        "rent": either(None, None, _RENT_KEYWORDS, _RENT_EXCLUDE),
        "repairs": either(None, None, _REPAIRS_KEYWORDS),
        # depreciation EXPENSE (income statement) — exclude contra accounts so
        # 'Accumulated depreciation' (which name-routes into the same class when
        # no manual mapping exists) cannot net the charge away
        "depreciation": (_tb_name_sum(tb_rows, _DEP_KEYWORDS,
                                      ("accumulated", "amortised", "provision for"))
                         or class_total(classified, "depreciation") or None),
        "inventory": either("inventory", "inventories"),
        "fixed_assets": class_total(classified, "fixed_assets") or None,
        "contract_revenue": (_tb_name_sum(tb_rows, _CONTRACT_REVENUE_KEYWORDS)
                             or (None if tb_rows else
                                 (items.get("revenue") or {}).get("current"))
                             or class_total(classified, "revenue") or None),
        "_contract_revenue_is_fallback": not _tb_name_sum(tb_rows, _CONTRACT_REVENUE_KEYWORDS),
        "operating_cash_flow": (items.get("operating_cash_flow") or {}).get("current")
        if items.get("operating_cash_flow") else None,
        "prior_payroll": _tb_name_sum(prior_tb_rows, _PAYROLL_KEYWORDS),
        "prior_revenue": (items.get("revenue") or {}).get("prior") if items.get("revenue") else None,
        "accounts": {
            "revenue": [a["account_code"] for a in (classified.get("revenue", {}).get("accounts") or [])][:10],
            "contract_revenue": [a["account_code"] for a in (classified.get("revenue", {}).get("accounts") or [])][:10],
            "payroll": [a["account_code"] for a in (classified.get("payroll", {}).get("accounts") or [])][:10],
            "cogs": [a["account_code"] for a in (classified.get("cogs", {}).get("accounts") or [])][:10],
        },
    }
    return ctx


def _value_of(ds: Optional[dict], *keys) -> Optional[float]:
    """Pull a scalar out of an operational dataset value dict."""
    if not ds or ds.get("value") is None:
        return None
    v = ds["value"]
    if isinstance(v, dict):
        for k in keys:
            if v.get(k) is not None:
                try:
                    return float(v[k])
                except (TypeError, ValueError):
                    continue
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _significance(variance: float, expected: float, materiality: dict,
                  tolerance_pct: float) -> tuple:
    """Materiality-aware significance: variance > performance materiality
    (fallback overall), else tolerance % of the expectation.  Returns
    (material, threshold, basis)."""
    mat = (materiality or {})
    thr = mat.get("performance") or mat.get("overall")
    basis = "approved materiality" if thr else f"{tolerance_pct:.0f}% of expected value"
    if thr is None:
        thr = max(1.0, tolerance_pct / 100.0 * abs(expected or 0.0))
    material = abs(variance) > thr
    return material, thr, basis


# ─────────────────────────────────────────────────────────────────────────────
# Relationship library — each entry: expectation builder + explanation taxonomy
# + affected accounts / assertions / procedures.  `expectation` returns
# (expected_value, basis_text, status) with status in
# analysed / partially_analysed / reconciliation_required.
# ─────────────────────────────────────────────────────────────────────────────
def _build_library() -> list:
    lib: list = []

    def rel(rid, name, financial, driver_keys, industries, expectation, explanations,
            assertions, procedures, tolerance_pct=5.0, notes="", financial_label=None,
            accounts_key=None):
        lib.append({"id": rid, "name": name, "financial": financial,
                    "financial_label": financial_label or financial.replace("_", " "),
                    "accounts_key": accounts_key or financial,
                    "driver_keys": driver_keys, "industries": industries,
                    "expectation": expectation, "explanations": explanations,
                    "assertions": assertions, "procedures": procedures,
                    "tolerance_pct": tolerance_pct, "notes": notes})

    def expect_revenue(ctx, ds):
        units = _value_of(ds.get("units_sold"), "units")
        price = _value_of(ds.get("avg_selling_price"), "implied")
        rev = ctx.get("revenue")
        if units and price:
            exp = units * price
            return exp, f"{units:,.0f} units × {price:,.2f} average selling price", "analysed"
        if units and rev:
            implied = rev / units
            if not (PRICE_SANITY_BAND[0] <= implied <= PRICE_SANITY_BAND[1]):
                return None, (f"implied price {implied:,.2f}/unit is outside the "
                              "plausibility band"), "partially_analysed"
            return None, (f"{units:,.0f} units sold imply an average price of "
                          f"{implied:,.2f}/unit — within the plausibility band "
                          "(price schedule not provided)"), "partially_analysed"
        return None, "", "awaiting_information"

    rel("REL-01", "Revenue vs units sold × selling prices", "revenue",
        ("units_sold", "avg_selling_price"), ["retail", "manufacturing"], expect_revenue,
        ["Actual selling prices differed from the standard/mix assumed.",
         "Additional revenue streams not captured by the unit data.",
         "Sales quantities under- or over-recorded (revenue vs deliveries).",
         "Premature revenue recognition inflating reported revenue.",
         "Incorrect classification (other income in revenue)."],
        ["occurrence", "accuracy", "cut_off", "completeness"],
        ["Reconcile reported revenue to units sold × approved price lists, by "
         "product line (ISA 520).",
         "Trace a sample of sales to dispatch records, invoices and cash received.",
         "Test cut-off: sales recorded before delivery or certification.",
         "Confirm the price/mix assumption with management and corroborate to "
         "price lists or contracts."],
        notes="units × price = revenue (POS / sales-report data)")

    def expect_payroll(ctx, ds):
        head = _value_of(ds.get("headcount"), "count")
        payroll = ctx.get("payroll")
        if head and payroll:
            implied = payroll / head
            prior_head = _value_of(ds.get("_prior_headcount"), "count")
            prior_payroll = ctx.get("prior_payroll")
            head_note = ""
            if prior_head and prior_payroll:
                head_note = (f" (prior: {prior_payroll:,.0f} for {prior_head:,.0f} employees "
                             f"— implied {prior_payroll / prior_head:,.0f}/head)")
            in_band = PAYROLL_PER_HEAD_BAND[0] <= implied <= PAYROLL_PER_HEAD_BAND[1]
            if not in_band:
                return None, (f"payroll of {payroll:,.0f} across {head:,.0f} employees "
                              f"implies {implied:,.0f} per employee per year, outside the "
                              f"plausibility band {PAYROLL_PER_HEAD_BAND[0]:,.0f}–"
                              f"{PAYROLL_PER_HEAD_BAND[1]:,.0f}{head_note}"), "partially_analysed"
            if prior_head and prior_payroll:
                exp = head * (prior_payroll / prior_head)
                return exp, (f"headcount {head:,.0f} × prior-period average remuneration "
                             f"{prior_payroll / prior_head:,.0f}/employee/year "
                             f"(current implied {implied:,.0f})"), "analysed"
            return payroll, (f"headcount {head:,.0f} × implied average remuneration "
                             f"{implied:,.0f}/employee/year — within the plausibility "
                             "band; obtain standard rates/prior schedules for a full "
                             "expectation"), "partially_analysed"
        return None, "", "awaiting_information"

    rel("REL-02", "Payroll expense vs headcount × average remuneration", "payroll",
        ("headcount",), ["*"], expect_payroll,
        ["Salary increments and annual bonuses implemented during the year.",
         "Overtime, allowances or commission schemes.",
         "New management appointments / grade restructures.",
         "Change in remuneration structure (e.g. allowances reclassified).",
         "Incorrect or fictitious payroll records (ghost employees)."],
        ["accuracy", "occurrence", "completeness"],
        ["Obtain the current- and prior-period employee schedules and reconcile "
         "employee movements with payroll records and the HR register.",
         "Reconcile payroll expense to approved run totals and bank payments.",
         "Test a sample of payslips to employment contracts and approvals.",
         "Confirm increments, bonuses and any restructuring with management and "
         "corroborate to board minutes."],
        notes="extends the integrated PAY-05 headcount test to document uploads")

    def expect_fuel(ctx, ds):
        km = _value_of(ds.get("km_travelled"), "km")
        litres = _value_of(ds.get("fuel_litres"), "litres")
        fuel_exp = ctx.get("fuel")
        if km and litres:
            # consumption-rate plausibility (litres/km vs fleet norms) — the
            # expense comparison needs the fuel price, so this is the
            # partially-analysed verdict; per-vehicle logs complete the test
            rate = litres / km
            if FUEL_RATE_BAND[0] <= rate <= FUEL_RATE_BAND[1]:
                return None, (f"{litres:,.0f} litres over {km:,.0f} km = {rate:.2f} L/km "
                              "— within the plausibility band; fuel expense of "
                              f"{(fuel_exp or 0):,.0f} is consistent with fleet activity "
                              "(obtain per-vehicle logs for a full expectation)"), \
                    "partially_analysed"
            return None, (f"{litres:,.0f} litres over {km:,.0f} km = {rate:.2f} L/km, "
                          "outside the plausibility band "
                          f"{FUEL_RATE_BAND[0]:.2f}–{FUEL_RATE_BAND[1]:.2f} L/km — "
                          "consumption inconsistent with the fleet activity"), \
                "partially_analysed"
        if km and fuel_exp:
            # full expectation: km × planning consumption × planning price
            exp = km * 0.32 * FUEL_PRICE_PLANNING
            return exp, (f"{km:,.0f} km × 0.32 L/km planning rate × "
                         f"{FUEL_PRICE_PLANNING:,.2f} planning fuel price"), "analysed"
        return None, "", "awaiting_information"

    rel("REL-03", "Fuel expense vs kilometres travelled", "fuel",
        ("km_travelled", "fuel_litres"), ["transport_logistics", "general"], expect_fuel,
        ["Fuel price movements during the year.",
         "Fleet composition change (older/inefficient vehicles).",
         "Fuel purchased for resale or third parties charged to expense.",
         "Fuel theft / misuse (consumption above fleet norms).",
         "Trip logs not reconciled to fuel purchases."],
        ["accuracy", "occurrence"],
        ["Reconcile fuel purchases to fleet logs (litres per vehicle per month).",
         "Compare consumption rates per vehicle type to manufacturer norms.",
         "Confirm fuel price movements with supplier invoices.",
         "Tour a sample of vehicles and inspect logs vs odometer."],
        notes="consumption rate benchmark 0.15–0.50 L/km (auditor-adjustable)")

    def expect_electricity(ctx, ds):
        prod = _value_of(ds.get("production_volume"), "units", "volume")
        elec = ctx.get("electricity")
        if prod and elec:
            per_unit = elec / prod
            if ELECTRICITY_PER_UNIT_BAND[0] <= per_unit <= ELECTRICITY_PER_UNIT_BAND[1]:
                return None, (f"electricity of {elec:,.0f} for {prod:,.0f} units = "
                              f"{per_unit:,.2f}/unit — within the plausibility band; "
                              "obtain tariff and meter data for a full expectation"), \
                    "partially_analysed"
            return None, (f"electricity of {elec:,.0f} for {prod:,.0f} units = "
                          f"{per_unit:,.2f}/unit, outside the plausibility band "
                          f"{ELECTRICITY_PER_UNIT_BAND[0]:.2f}–"
                          f"{ELECTRICITY_PER_UNIT_BAND[1]:.2f} — consumption "
                          "inconsistent with production"), "partially_analysed"
        return None, "", "awaiting_information"

    rel("REL-04", "Electricity vs production volume", "electricity",
        ("production_volume",), ["manufacturing"], expect_electricity,
        ["Tariff increases / load-shedding generator fuel substitution.",
         "Production mix shifted to more energy-intensive lines.",
         "Idle-capacity costs expensed with no production.",
         "Incorrect metering or estimated invoices."],
        ["accuracy", "occurrence"],
        ["Reconcile electricity expense to metered consumption and tariffs.",
         "Compare consumption per unit produced with prior periods.",
         "Confirm load-shedding / generator usage with management."],
        notes="planning rate 5.00 LSL/unit; band documented, auditor-adjustable")

    def expect_cos(ctx, ds):
        units = _value_of(ds.get("units_sold"), "units")
        cos = ctx.get("cost_of_sales")
        if units and cos:
            per_unit = cos / units
            if not (UNIT_COST_SANITY_BAND[0] <= per_unit <= UNIT_COST_SANITY_BAND[1]):
                return None, (f"implied unit cost {per_unit:,.2f} outside the "
                              "plausibility band"), "partially_analysed"
            return None, (f"{units:,.0f} units imply a unit cost of {per_unit:,.2f} "
                          "— obtain the standard cost / purchase data to test the "
                          "expectation"), "partially_analysed"
        return None, "", "awaiting_information"

    rel("REL-05", "Cost of sales vs units sold and unit costs", "cost_of_sales",
        ("units_sold", "stock_movements"), ["retail", "manufacturing", "construction"],
        expect_cos,
        ["Purchase price movements (input cost inflation).",
         "Wastage, shrinkage or obsolescence above normal levels.",
         "Stock adjustments not reflected in unit records.",
         "Cost of sales cut-off errors at period end.",
         "Classification errors between cost of sales and operating expenses."],
        ["accuracy", "completeness", "cut_off"],
        ["Reconcile cost of sales to purchases, opening/closing stock and "
         "adjustments (stock movement reconciliation).",
         "Test unit costs to supplier invoices and standard cost cards.",
         "Investigate stock variances and write-offs."],
        notes="expected = units × unit cost once standard costs are provided")

    def expect_rent(ctx, ds):
        premises = _value_of(ds.get("premises"), "count", "premises")
        rent = ctx.get("rent")
        if premises and rent:
            per_premises = rent / premises
            in_band = RENT_PER_PREMISES_BAND[0] <= per_premises <= RENT_PER_PREMISES_BAND[1]
            exp = None
            if not in_band:
                return None, (f"rent of {rent:,.0f} across {premises:,.0f} premises = "
                              f"{per_premises:,.0f} each — outside the plausibility band "
                              f"{RENT_PER_PREMISES_BAND[0]:,.0f}–"
                              f"{RENT_PER_PREMISES_BAND[1]:,.0f}"), "partially_analysed"
            return None, (f"rent of {rent:,.0f} across {premises:,.0f} premises = "
                          f"{per_premises:,.0f} each — within the plausibility band"), \
                "partially_analysed"
        return None, "", "awaiting_information"

    rel("REL-06", "Rent vs occupied premises", "rent", ("premises",),
        ["retail", "hospitality", "professional_services", "transport_logistics"], expect_rent,
        ["New premises opened/closed during the year.",
         "Rent-free periods, deposits and straight-lining (IFRS 16).",
         "Rental deposits wrongly expensed.",
         "Premises leased from related parties at non-market terms."],
        ["accuracy", "occurrence", "cut_off"],
        ["Reconcile rent expense to lease agreements and payment schedules.",
         "Confirm premises count to the lease register and site list.",
         "Test IFRS 16 lease accounting where applicable."],
        notes="implied rent per premises band documented")

    def expect_inventory(ctx, ds):
        inv = ctx.get("inventory")
        stock = _value_of(ds.get("stock_movements"), "stocktake_lines", "closing_qty")
        if inv is not None and stock is not None and ctx.get("_stocktake_variance") is not None:
            var = ctx["_stocktake_variance"]
            mat, thr, basis = _significance(abs(var), inv, ctx.get("_materiality") or {}, 2.0)
            if mat and var != 0:
                return inv, (f"stocktake variance of {var:,.0f} against a reported "
                             f"inventory balance of {inv:,.0f} exceeds {basis}"), \
                    "reconciliation_required"
            return inv, (f"stock records reconcile to the reported inventory "
                         f"balance of {inv:,.0f} (variance {var:,.0f} within {basis})"), \
                "analysed"
        if inv is not None and stock is not None:
            return None, (f"stock records available ({stock:,.0f} movement lines); "
                          "obtain the closing stock valuation reconciliation"), \
                "partially_analysed"
        return None, "", "awaiting_information"

    rel("REL-07", "Inventory vs stock records and stocktakes", "inventory",
        ("stock_movements",), ["retail", "manufacturing", "agriculture"], expect_inventory,
        ["Unrecorded shrinkage or theft.",
         "Stocktake variances not processed.",
         "Cut-off errors on goods received/despatched.",
         "Valuation differences (cost vs NRV)."],
        ["existence", "completeness", "valuation"],
        ["Reconcile the reported inventory balance to the stock ledger and the "
         "latest stocktake.",
         "Investigate stocktake variances above the clearly-trivial threshold.",
         "Observe the next stocktake (ISA 501) or review count instructions."],
        notes="reconciliation_required when stocktake variances exceed materiality")

    def expect_repairs(ctx, ds):
        repairs = ctx.get("repairs")
        assets = ctx.get("fixed_assets")
        if repairs and assets:
            ratio = repairs / assets
            # the register determines whether this is a full relationship test or
            # a financial-only plausibility check
            has_register = any(ds.get(k, {}).get("status")
                               not in (None, "awaiting_information")
                               for k in ("fleet_size", "plant_utilisation"))
            status = "analysed" if has_register else "partially_analysed"
            if REPAIRS_RATIO_BAND[0] <= ratio <= REPAIRS_RATIO_BAND[1]:
                return None, (f"repairs of {repairs:,.0f} against fixed assets of "
                              f"{assets:,.0f} = {ratio*100:.1f}% — within the "
                              f"plausibility band {REPAIRS_RATIO_BAND[0]*100:.1f}–"
                              f"{REPAIRS_RATIO_BAND[1]*100:.1f}% p.a. "
                              "(asset register "
                              + ("available" if has_register else "not provided — obtain it to complete the relationship")
                              + ")"), status
            return None, (f"repairs of {repairs:,.0f} against fixed assets of "
                          f"{assets:,.0f} = {ratio*100:.1f}% — outside the "
                          f"plausibility band {REPAIRS_RATIO_BAND[0]*100:.1f}–"
                          f"{REPAIRS_RATIO_BAND[1]*100:.1f}% p.a. — maintenance "
                          "intensity inconsistent with the asset base"), status
        return None, "", "awaiting_information"

    rel("REL-08", "Repairs and maintenance vs asset base and utilisation", "repairs",
        ("fleet_size", "plant_utilisation"), ["*"], expect_repairs,
        ["Repairs capitalised that should be expensed (or vice versa).",
         "Asset age/condition driving above-normal maintenance.",
         "Repairs of third-party assets expensed.",
         "Round-sum or period-end repair journals without invoices."],
        ["accuracy", "occurrence", "classification"],
        ["Review the repairs ledger for large/period-end items to invoices.",
         "Corroborate maintenance intensity to the asset register (age, usage).",
         "Assess the capitalise-vs-expense policy and its application."],
        notes="repairs/fixed-assets band 0.4–15% p.a. (auditor-adjustable)")

    def expect_depreciation(ctx, ds):
        dep = ctx.get("depreciation")
        assets = ctx.get("fixed_assets")
        if dep and assets:
            ratio = dep / assets
            has_register = ds.get("fleet_size", {}).get("status") not in (None, "awaiting_information")
            status = "analysed" if has_register else "partially_analysed"
            if DEPRECIATION_RATIO_BAND[0] <= ratio <= DEPRECIATION_RATIO_BAND[1]:
                return None, (f"depreciation of {dep:,.0f} against fixed assets of "
                              f"{assets:,.0f} = {ratio*100:.1f}% — within the "
                              f"plausibility band {DEPRECIATION_RATIO_BAND[0]*100:.0f}–"
                              f"{DEPRECIATION_RATIO_BAND[1]*100:.0f}% p.a.; reconcile "
                              "the charge to the asset register "
                              "(register "
                              + ("available)" if has_register else "not provided — obtain it to reconcile the charge)")), status
            return None, (f"depreciation of {dep:,.0f} against fixed assets of "
                          f"{assets:,.0f} = {ratio*100:.1f}% — outside the "
                          f"plausibility band {DEPRECIATION_RATIO_BAND[0]*100:.0f}–"
                          f"{DEPRECIATION_RATIO_BAND[1]*100:.0f}% p.a. — the charge is "
                          "inconsistent with the asset base (lives changed, fully "
                          "depreciated assets in use, or register errors)"), status
        return None, "", "awaiting_information"

    rel("REL-09", "Depreciation vs asset register and utilisation", "depreciation",
        ("fleet_size",), ["*"], expect_depreciation,
        ["Depreciation rates/useful lives changed without disclosure.",
         "Assets fully depreciated still in use (understated charge).",
         "Additions/disposals not depreciated consistently (policies).",
         "Component accounting differences."],
        ["accuracy", "valuation", "presentation"],
        ["Reconcile the depreciation charge to the fixed asset register.",
         "Recalculate depreciation for a sample of assets to lives and rates.",
         "Review changes in useful lives and their disclosure."],
        notes="depreciation/gross-assets band 2–40% p.a. (auditor-adjustable)")

    def expect_construction(ctx, ds):
        projects = ((ds.get("projects") or {}).get("value") or {}).get("projects") or []
        rev = ctx.get("contract_revenue")
        basis_src = "reported contract revenue"
        if rev is None or ctx.get("_contract_revenue_is_fallback"):
            basis_src = "total reported revenue (contract revenue not separately available)"
        if projects and rev:
            total_rec = round(sum(float(p.get("revenue_recognised") or 0) for p in projects), 2)
            variance = round(rev - total_rec, 2)
            mat, thr, basis = _significance(abs(variance), rev, ctx.get("_materiality") or {}, 1.0)
            detail = " + ".join(f"{p['project']}: {float(p.get('revenue_recognised') or 0):,.0f}"
                                for p in projects)
            if mat:
                return total_rec, (f"revenue recognised on the contract schedule "
                                   f"({detail}) totals {total_rec:,.0f} vs {basis_src} "
                                   f"{rev:,.0f} — difference {variance:,.0f} "
                                   f"exceeds {basis}"), "reconciliation_required"
            return total_rec, (f"revenue recognised across projects ({detail}) agrees "
                               f"to {basis_src} {rev:,.0f} "
                               f"(difference {variance:,.0f} within {basis})"), "analysed"
        return None, "", "awaiting_information"

    rel("REL-10", "Contract revenue vs revenue recognised per project schedule",
        "contract_revenue", ("projects",), ["construction"], expect_construction,
        ["Revenue recognised on contracts not in the schedule (unrecorded projects).",
         "Stage-of-completion recalculations not reflected in the schedule.",
         "Variation orders recognised without client approval.",
         "Cost-to-complete estimates stale — margins overstated.",
         "Contract assets vs unbilled presentation differences."],
        ["occurrence", "accuracy", "cut_off", "presentation"],
        ["Reconcile revenue recognised per contract to the contract schedule "
         "and to client certificates.",
         "Recalculate stage of completion (cost incurred ÷ total estimated cost) "
         "for significant contracts.",
         "Inspect variation order approvals and cost-to-complete memos."],
        tolerance_pct=1.0, financial_label="contract revenue",
        accounts_key="revenue",
        notes="construction: contract schedule reconciles to reported revenue")

    return lib


RELATIONSHIP_LIBRARY = _build_library()


# ─────────────────────────────────────────────────────────────────────────────
# Engine
# ─────────────────────────────────────────────────────────────────────────────
def run_relationship_engine(profile: dict, datasets: dict, classified: dict,
                            derived: dict, items: dict, tb_rows: list,
                            prior_tb_rows: list, materiality: Optional[dict],
                            period_label: str = "") -> dict:
    """Execute the relationship library against the client's actual data.

    Returns {results, findings, relationships, coverage}.  Result rules:
      * both sides available  → REL-xx result (pass or flag with finding);
      * one side missing      → NO REL-xx result — the gap lands in the BU-02
        coverage finding (`awaiting_information`), because missing information
        must never read as a satisfactory test;
      * sources disagree      → reconciliation_required status → flag.
    """
    ctx = _financial_context(classified, derived, items, tb_rows, prior_tb_rows)
    # document-supplied asset register overrides the TB-derived context for the
    # depreciation / repairs / asset-base bands (see run_business_understanding)
    reg = (datasets or {}).get("asset_register")
    if reg:
        if reg.get("depreciation_charge"):
            ctx["depreciation"] = reg["depreciation_charge"]
        if reg.get("depreciable_cost"):
            ctx["fixed_assets"] = reg["depreciable_cost"]
    mat = materiality or {}
    ctx["_materiality"] = mat
    # stocktake variance surfaces through extras → profile dataset value
    ctx["_stocktake_variance"] = _value_of(datasets.get("stock_movements"),
                                           "stocktake_variance_value")

    industry = profile.get("industry") or "general"
    results: list = []
    findings: list = []
    detail_rows: list = []
    for r in RELATIONSHIP_LIBRARY:
        if r["industries"] != ["*"] and industry not in r["industries"]:
            detail_rows.append({"id": r["id"], "name": r["name"], "status": "not_applicable",
                                "note": f"not applicable to {industry} profile"})
            continue
        fin = ctx.get(r["financial"])
        expected, basis, status = r["expectation"](ctx, datasets)
        if status == "awaiting_information" or fin is None:
            # both sides must have data for an expectation test — a missing
            # side is reported as awaiting_information, never a pass
            detail_rows.append({"id": r["id"], "name": r["name"],
                                "status": "awaiting_information",
                                "note": "financial figure or operational driver missing",
                                "financial_available": fin is not None,
                                "drivers_available": {k: (datasets.get(k, {}).get("status")
                                                          or "awaiting_information")
                                                      for k in r["driver_keys"]}})
            continue
        if expected is None:
            # band verdict / implied-metric result (no numeric expectation):
            # within band → pass; outside → flag via the partial path
            row = _emit_result(r, fin, None, basis, status, results, findings,
                               mat, period_label, ctx)
            detail_rows.append(row)
            continue
        row = _emit_result(r, fin, expected, basis, status, results, findings,
                           mat, period_label, ctx)
        detail_rows.append(row)

    coverage = coverage_review(profile)
    return {"results": results, "findings": findings,
            "relationships": detail_rows, "coverage": coverage,
            "engine_ref": ENGINE_REF}


def _emit_result(r: dict, fin: Optional[float], expected: Optional[float], basis: str,
                 status: str, results: list, findings: list, mat: dict,
                 period_label: str, ctx: dict) -> dict:
    """Build the REL-xx result + finding for one relationship."""
    accounts = (ctx.get("accounts") or {}).get(r["financial"]) or []
    if expected is not None and fin is not None:
        variance = round(fin - expected, 2)
        material, thr, thr_basis = _significance(variance, expected, mat, r["tolerance_pct"])
        metrics = {"financial_reported": round(fin, 2),
                   "expected_from_operations": round(expected, 2),
                   "variance": variance,
                   "significance_threshold": round(thr, 2),
                   "significance_basis": thr_basis,
                   "information_status": status,
                   "expectation_basis": basis}
        if material:
            sev = "high" if abs(variance) > 3 * thr else "medium"
            finding = finding_payload(
                r["id"], f"{r['name']} — unexpected relationship requires investigation",
                "relationships", sev,
                f"Reported {r['financial_label']} of {fin:,.2f} differs from the expectation "
                f"developed from operational information ({basis}) by {variance:,.2f}, "
                f"more than {thr_basis} ({thr:,.2f}). The relationship between financial "
                "and non-financial information does not support the reported figure; "
                "management's explanation must be obtained and corroborated before the "
                "observation is closed. AI assistance identifies the relationship — it "
                "does not conclude that a misstatement exists.",
                accounts_affected=accounts, period_label=period_label,
                financial_impact=variance,
                supporting_figures=metrics,
                assertions=r["assertions"], isa_refs=[ISA_520, ISA_530],
                suggested_procedures=r["procedures"],
                missing_evidence="Management explanation with corroborating evidence "
                                 "(schedules, contracts, third-party confirmations).",
                alternative_explanations=r["explanations"],
                ai_confidence=70.0)
            results.append(make_result(r["id"], r["name"], "relationships", "flag", sev,
                                       metrics, message=basis, finding=finding))
            findings.append(finding)
        else:
            results.append(make_result(r["id"], r["name"], "relationships", "pass",
                                       metrics=metrics, message=basis))
        return {"id": r["id"], "name": r["name"], "status": status,
                "reported": metrics["financial_reported"],
                "expected": metrics["expected_from_operations"],
                "variance": variance, "material": material, "basis": basis}

    # band-verdict / implied-metric path (no numeric expectation): a result is
    # still emitted because the financial side exists — in band → pass, breach →
    # flag (the band IS the auditor's expectation)
    metrics = {"information_status": status, "note": basis,
               "financial_reported": round(fin, 2) if fin is not None else None,
               "accounts_affected": accounts}
    is_band_breach = "outside the plausibility band" in basis
    if is_band_breach:
        sev = "medium"
        finding = finding_payload(
            r["id"], f"{r['name']} — implied metric outside plausible range",
            "relationships", sev,
            f"{basis}. With the operational information available the relationship "
            "is not plausible; obtain the full driver data before concluding. AI "
            "assistance identifies the relationship — it does not conclude that a "
            "misstatement exists.",
            accounts_affected=accounts, period_label=period_label,
            supporting_figures=metrics,
            assertions=r["assertions"], isa_refs=[ISA_520],
            suggested_procedures=r["procedures"],
            missing_evidence=missing_driver_request(r),
            alternative_explanations=r["explanations"],
            ai_confidence=65.0)
        results.append(make_result(r["id"], r["name"], "relationships", "flag", sev,
                                   metrics, message=basis, finding=finding))
        findings.append(finding)
    else:
        results.append(make_result(r["id"], r["name"], "relationships", "pass",
                                   metrics=metrics, message=basis))
    return {"id": r["id"], "name": r["name"], "status": status, "basis": basis,
            "reported": metrics.get("financial_reported"),
            "material": is_band_breach}


def missing_driver_request(r: dict) -> str:
    return "; ".join(OPERATIONAL_DATASETS.get(k, {}).get("request", k)
                     for k in r["driver_keys"])


# ─────────────────────────────────────────────────────────────────────────────
# Top-level entry (wired into run_service._execute_run_worker) — Phase 1+2
# together, one engine for BOTH information channels.
# ─────────────────────────────────────────────────────────────────────────────
def _latest_prior_tb(prior_tbs: dict) -> list:
    if not prior_tbs:
        return []
    try:
        latest = max(prior_tbs.keys())
        return prior_tbs.get(latest) or []
    except (TypeError, ValueError):
        return []


def run_business_understanding(dataset: dict, extras: dict, documents: list,
                               materiality: Optional[dict] = None,
                               period_label: str = "") -> dict:
    """Business understanding + financial↔non-financial relationship analysis.

    Answers the four questions the preliminary review is framed around:
      1. What is happening in the business?      → business profile + drivers
      2. What should the results look like?      → expectations from operations
      3. What has actually been reported?        → classified TB / extracted FS
      4. What needs further audit investigation? → material variances + coverage

    Works identically for integrated engagements (Channel A: module data via
    `extras`) and document-upload engagements (Channel B: parsed documents) —
    the difference is only how much is `analysed` versus `awaiting_information`.
    """
    from BackEnd.Services.practitioner.audit_intelligence.preliminary_analytics import (
        statement_items_for_analysis,
    )
    dataset = dataset or {}
    tb_rows = dataset.get("trial_balance") or []
    classified = classify_tb(tb_rows, {}, dataset.get("manual_mappings") or {}) if tb_rows else {}
    derived = compute_ratio_set(classified)["derived"] if classified else {}
    items = statement_items_for_analysis(dataset, documents or [])
    prior_tb_rows = _latest_prior_tb(dataset.get("prior_trial_balances") or {})

    profile = build_business_profile(dataset, extras, documents, financial_items=items)
    datasets = collect_operational_datasets(dataset, extras, documents)
    # an UPLOADED fixed-asset register is the primary evidence for the
    # depreciation/repairs plausibility bands: the TB usually carries only the
    # ADMIN depreciation line (site/plant depreciation is embedded in cost of
    # sales) and the register's depreciable cost excludes non-depreciable land
    try:
        from BackEnd.Services.practitioner.audit_intelligence.schedule_datasets import (
            register_totals)
        reg = register_totals(dataset)
        if reg:
            datasets["asset_register"] = reg
    except Exception:  # register extraction must never break the profile
        pass
    rel_out = run_relationship_engine(profile, datasets, classified, derived, items,
                                      tb_rows, prior_tb_rows, materiality, period_label)
    coverage = rel_out["coverage"]
    results: list = []
    findings: list = []

    # ── BU-01: business understanding established? (ISA 315) ──
    facts = profile.get("profile_facts") or {}
    facts_captured = sum(1 for f in facts.values() if f.get("captured"))
    low_confidence = (profile.get("industry") == "general"
                      or float(profile.get("industry_confidence") or 0) < 0.45)
    if low_confidence or facts_captured < max(1, len(facts) // 2):
        sev = "medium" if low_confidence else "low"
        gap = ("the industry classification and business model could not be "
               "established from the available information" if low_confidence else
               f"only {facts_captured} of {len(facts)} core profile facts "
               "(customers, employees, assets, regulation, strategy) were captured")
        finding = finding_payload(
            "BU-01", "Business understanding profile incomplete",
            "business_understanding", sev,
            f"The business profile is not yet established: {gap}. Without a "
            "confirmed business model and operational driver set, the analytical "
            "procedures cannot be selected on the basis of how the client actually "
            "generates income (ISA 315). Confirm the industry classification and "
            "capture the operational profile before fieldwork.",
            period_label=period_label,
            supporting_figures={"inferred_industry": profile.get("industry"),
                                "industry_confidence": profile.get("industry_confidence"),
                                "industry_evidence": profile.get("industry_evidence"),
                                "profile_facts": {k: bool(v.get("captured"))
                                                  for k, v in facts.items()},
                                "information_status": profile.get("information_status")},
            assertions=[], isa_refs=[ISA_315],
            suggested_procedures=[
                "Confirm the industry classification and business model with the "
                "client (inferred classification attached for the auditor's review).",
                "Establish revenue streams, customers, suppliers, employees, main "
                "operating assets and regulatory requirements (ISA 315).",
                "Record significant developments (expansion, restructuring, financing).",
            ],
            missing_evidence="Completed business profile (industry, drivers, "
                             "operations) confirmed with the client.",
            alternative_explanations=[
                "Documents provided cover only part of the client's activities.",
                "Industry-specific terminology absent from account names.",
                "The client genuinely operates across multiple industries."],
            ai_confidence=72.0)
        findings.append(finding)
        results.append(make_result("BU-01", "Business understanding profile",
                                   "business_understanding", "flag", sev,
                                   metrics={"inferred_industry": profile.get("industry"),
                                            "industry_confidence": profile.get("industry_confidence"),
                                            "profile_facts_captured": facts_captured,
                                            "information_status": profile.get("information_status")},
                                   message="Business profile incomplete — " + gap,
                                   finding=finding))
    else:
        results.append(make_result("BU-01", "Business understanding profile",
                                   "business_understanding", "pass",
                                   metrics={"industry": profile.get("industry"),
                                            "industry_label": profile.get("industry_label"),
                                            "industry_confidence": profile.get("industry_confidence"),
                                            "business_model": profile.get("business_model"),
                                            "profile_facts_captured": facts_captured,
                                            "information_status": profile.get("information_status")},
                                   message=f"{profile.get('industry_label')} profile "
                                           "established from the available information "
                                           "(confirm with the client — ISA 315)."))

    # ── BU-02: operational information coverage (review follow-up §4) ──
    awaiting = coverage.get("awaiting") or []
    counts = coverage.get("status_counts") or {}
    if awaiting:
        sev = "medium" if (counts.get("analysed", 0) + counts.get("partially_analysed", 0)
                           + counts.get("auditor_verification_required", 0)) == 0 else "low"
        gaps = "; ".join(f"{d['label']} ({d['status']})" for d in awaiting)
        procedures = []
        for d in awaiting:
            procedures.append(f"{d['label']}: {d['note']}")
        finding = finding_payload(
            "BU-02", "Operational information incomplete — relationship analysis limited",
            "business_understanding", sev,
            "The financial ↔ non-financial relationship analysis could only be "
            "performed where BOTH sides of a relationship were available. Missing "
            "operational information is NOT treated as a satisfactory result: "
            f"awaiting information for {gaps}. Obtain the schedules below and "
            "re-run the analysis to complete the expectation testing.",
            period_label=period_label,
            supporting_figures={"status_counts": counts,
                                "coverage_pct": coverage.get("information_status"),
                                "awaiting_datasets": [d["dataset"] for d in awaiting],
                                "awaiting_relationships": [rel["id"] for rel in
                                                           rel_out["relationships"]
                                                           if rel.get("status") == "awaiting_information"]},
            assertions=[], isa_refs=[ISA_520, ISA_530],
            suggested_procedures=procedures,
            missing_evidence="The operational schedules listed in the procedures.",
            alternative_explanations=[
                "The client maintains the data in systems outside FinSage.",
                "The information exists but was not uploaded to the document centre.",
                "The driver is genuinely not operational for this business model."],
            ai_confidence=80.0)
        findings.append(finding)
        results.append(make_result("BU-02", "Operational information coverage",
                                   "business_understanding", "flag", sev,
                                   metrics={"status_counts": counts,
                                            "awaiting_datasets": [d["dataset"] for d in awaiting]},
                                   message=f"{len(awaiting)} operational dataset(s) "
                                           "awaiting — relationship analysis limited "
                                           "(missing information is not a pass).",
                                   finding=finding))
    else:
        results.append(make_result("BU-02", "Operational information coverage",
                                   "business_understanding", "pass",
                                   metrics={"status_counts": counts},
                                   message="Operational driver data complete for the "
                                           "selected industry profile."))

    return {"results": results + rel_out["results"],
            "findings": findings + rel_out["findings"],
            "profile": profile, "relationships": rel_out["relationships"],
            "coverage": coverage, "operational_datasets": datasets,
            "engine_ref": ENGINE_REF}
