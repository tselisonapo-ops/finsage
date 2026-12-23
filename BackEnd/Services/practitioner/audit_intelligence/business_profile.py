"""FinSage AI Audit Intelligence — business understanding engine (Phase 1).

Phase 1 of the preliminary-analytical-review upgrade (review §2, §4, §7 + §"one
analysis engine, two information channels"): before analysing financial
statements, the engine establishes WHAT the client does, selects the analytical
procedures that follow from that business model, and collects the OPERATIONAL
(non-financial) datasets the relationships need — from either information
channel:

  Channel A (integrated / provisioned): FinSage modules already hold the data
  (payroll employees, inventory transactions with quantities, fixed assets,
  customers…).  Channel B (uploaded documents): schedules, workbooks and
  statement text are parsed for the same operational facts.

Pure functions, no database imports — unit-testable like ingestion.py.  Every
collected dataset carries the information-status mechanism (review §4 /
follow-up §4):

  analysed                      sufficient information was available
  partially_analysed            some information, important elements missing
  awaiting_information          required information has not been provided
  reconciliation_required       sources disagree
  auditor_verification_required AI extraction/mapping needs auditor review

An ABSENT dataset is never treated as a satisfactory result — it is surfaced as
`awaiting_information` with the procedure that would obtain it.
"""
from __future__ import annotations

import re
from typing import Optional

INFORMATION_STATUSES = ("analysed", "partially_analysed", "awaiting_information",
                        "reconciliation_required", "auditor_verification_required")

ENGINE_REF = "business_profile_v1"

# ─────────────────────────────────────────────────────────────────────────────
# Industry registry: the operational drivers each business model is analysed
# through (review §2 — M10m of revenue means completely different things to a
# manufacturer, a retailer and a carrier).  Keywords drive INDUSTRY INFERENCE
# from account names / sheet names / document text; the auditor can always
# override the inferred classification.
# ─────────────────────────────────────────────────────────────────────────────
INDUSTRIES: dict[str, dict] = {
    "manufacturing": {
        "label": "Manufacturing",
        "model": "Produces goods from raw materials and sells them",
        "name_keywords": ("manufactur", "factory", "production", "textile", "steel",
                          "furniture", "food process", "beverage", "mill"),
        "account_keywords": ("raw material", "work in progress", "finished goods",
                             "production", "factory", "machine"),
        "text_keywords": ("production volume", "units produced", "capacity",
                          "raw materials", "wastage", "production line"),
        "drivers": ["production_volume", "raw_materials_consumed", "capacity_utilisation",
                    "units_sold", "headcount"],
    },
    "retail": {
        "label": "Retail / wholesale",
        "model": "Buys and resells goods; income follows sales volume and margin",
        "name_keywords": ("retail", "wholesale", "supermarket", "store", "trading",
                          "shop", "distribut"),
        "account_keywords": ("cost of sales", "purchases", "sales", "inventory"),
        "text_keywords": ("foot traffic", "average basket", "units sold", "sales per branch",
                          "gross margin by product"),
        "drivers": ["units_sold", "avg_selling_price", "stock_movements", "headcount"],
    },
    "transport_logistics": {
        "label": "Transport & logistics",
        "model": "Earns revenue from moving goods or people",
        "name_keywords": ("transport", "logistic", "freight", "haulage", "courier",
                          "shipping", "fleet"),
        "account_keywords": ("fuel", "kilometre", "mileage", "toll", "fleet",
                             "vehicle", "delivery"),
        "text_keywords": ("kilometres", "kilometers", "fuel consumption", "deliveries",
                          "fleet utilisation", "vehicles travelled"),
        "drivers": ["km_travelled", "fuel_litres", "deliveries", "fleet_size", "headcount"],
    },
    "construction": {
        "label": "Construction & engineering",
        "model": "Recognises revenue over contracts (IFRS 15 stage of completion)",
        "name_keywords": ("construction", "engineering", "civils", "building",
                          "roads", "contracting", "contractor", "contract"),
        "account_keywords": ("contract revenue", "contract asset", "contract work in progress",
                             "subcontractor", "variation order", "retention",
                             "site labour", "plant hire", "plant and machinery",
                             "certificates", "mobilisation"),
        "text_keywords": ("contracts", "projects", "stage of completion", "certificates",
                          "variations", "cost to complete", "contract price",
                          "revenue recognised", "retention", "mobilisation"),
        # structural markers that identify an IFRS 15 contractor even when the
        # generic trading vocabulary (cost of sales / inventory / purchases) is
        # present — contractors hold materials stores too (run #37 follow-up:
        # 'cost of sales' + 'inventory' outvoted contract assets/WIP and Apex
        # Engineering was profiled as retail)
        "strong_keywords": ("contract asset", "contract liabilities", "unbilled contract",
                            "contract work in progress", "retention", "variation order",
                            "stage of completion", "progress certificate", "certificates to date",
                            "cost to complete", "mobilisation advance", "site labour",
                            "plant hire", "subcontractor", "contract price",
                            "revenue recognised", "contracts wip"),
        "drivers": ["projects", "stock_movements", "headcount", "plant_utilisation"],
    },
    "hospitality": {
        "label": "Hospitality & accommodation",
        "model": "Earns revenue from occupancy and services",
        "name_keywords": ("hotel", "lodge", "hospitality", "resort", "guest house",
                          "restaurant", "catering"),
        "account_keywords": ("room revenue", "occupancy", "banquet", "bar sales",
                             "kitchen"),
        "text_keywords": ("occupancy", "room rate", "guests", "revpar", "covers"),
        "drivers": ["occupancy_rate", "avg_room_rate", "guests", "headcount"],
    },
    "agriculture": {
        "label": "Agriculture",
        "model": "Produces crops or livestock (IAS 41 / IFRS for SMEs §35)",
        "name_keywords": ("farm", "agricultur", "farming", "livestock", "dairy",
                          "poultry", "crop"),
        "account_keywords": ("livestock", "produce", "harvest", "fertiliser", "seed",
                             "hectare"),
        "text_keywords": ("hectares", "yield", "livestock", "mortality", "harvest"),
        "drivers": ["hectares", "yield", "livestock_units", "production_volume"],
    },
    "professional_services": {
        "label": "Professional services",
        "model": "Sells billable time and expertise",
        "name_keywords": ("consulting", "advisory", "accounting", "legal", "audit",
                          "architect", "agency", "it services", "software"),
        "account_keywords": ("fee income", "professional", "billable", "timesheet"),
        "text_keywords": ("billable hours", "timesheets", "engagements", "utilisation"),
        "drivers": ["headcount", "billable_hours", "avg_hourly_rate"],
    },
    "general": {
        "label": "General / not yet classified",
        "model": "Business model not yet established with the client",
        "name_keywords": (), "account_keywords": (), "text_keywords": (),
        "drivers": ["headcount", "units_sold"],
    },
}

# standardized operational datasets: key → human label (+ the module that would
# hold it in an integrated engagement, for the missing-information requests)
OPERATIONAL_DATASETS: dict[str, dict] = {
    "headcount": {"label": "Employee headcount / movements",
                  "source_module": "HR / Payroll",
                  "request": "Current- and prior-period employee schedules, and reconcile "
                             "employee movements with payroll records."},
    "units_sold": {"label": "Units / quantities sold",
                   "source_module": "POS / Inventory",
                   "request": "Sales report with quantities sold (and returns) for the period."},
    "avg_selling_price": {"label": "Average selling price",
                          "source_module": "POS",
                          "request": "Price lists or sales report with unit prices."},
    "stock_movements": {"label": "Stock movements / stocktake results",
                        "source_module": "Inventory (OPS)",
                        "request": "Stock movement report or stocktake summary for the period."},
    "production_volume": {"label": "Production volume",
                          "source_module": "OPS",
                          "request": "Production report (units produced, wastage, capacity)."},
    "raw_materials_consumed": {"label": "Raw material consumption",
                               "source_module": "OPS / Inventory",
                               "request": "Materials consumption / wastage report."},
    "capacity_utilisation": {"label": "Capacity utilisation",
                             "source_module": "OPS",
                             "request": "Production capacity and utilisation schedule."},
    "km_travelled": {"label": "Kilometres travelled",
                     "source_module": "OPS / Fleet",
                     "request": "Fleet log or trip report with kilometres per vehicle."},
    "fuel_litres": {"label": "Fuel purchased / consumed (litres)",
                    "source_module": "OPS / Fleet",
                    "request": "Fuel purchase or consumption report (litres)."},
    "deliveries": {"label": "Number of deliveries",
                   "source_module": "OPS / Fleet",
                   "request": "Delivery report for the period."},
    "fleet_size": {"label": "Fleet size / vehicle register",
                   "source_module": "OPS / Fixed assets",
                   "request": "Vehicle register with usage data."},
    "occupancy_rate": {"label": "Occupancy rate",
                       "source_module": "OPS",
                       "request": "Occupancy statistics (room nights sold vs available)."},
    "avg_room_rate": {"label": "Average room rate",
                      "source_module": "POS / OPS",
                      "request": "Room rate statistics."},
    "guests": {"label": "Guest numbers",
               "source_module": "OPS",
               "request": "Guest arrival statistics."},
    "hectares": {"label": "Hectares under cultivation",
                 "source_module": "OPS",
                 "request": "Land / plantation schedule."},
    "yield": {"label": "Yield per hectare",
              "source_module": "OPS",
              "request": "Harvest and yield statistics."},
    "livestock_units": {"label": "Livestock units",
                        "source_module": "OPS",
                        "request": "Livestock register with births/deaths/movement."},
    "billable_hours": {"label": "Billable hours",
                       "source_module": "OPS / Timesheets",
                       "request": "Timesheet summary with billable hours."},
    "avg_hourly_rate": {"label": "Average hourly billing rate",
                        "source_module": "POS / Billing",
                        "request": "Standard billing rates."},
    "premises": {"label": "Premises / branches",
                 "source_module": "OPS / Fixed assets",
                 "request": "Schedule of occupied premises with rentals."},
    "projects": {"label": "Active contracts / projects",
                 "source_module": "OPS / Contracts",
                 "request": "Contract schedule with contract price, revenue recognised, "
                            "cost incurred and cost to complete."},
    "plant_utilisation": {"label": "Plant utilisation",
                          "source_module": "OPS",
                          "request": "Plant / equipment utilisation schedule."},
}

_NUM = re.compile(r"(\d[\d,\s]*(?:\.\d+)?)")

# trading vocabulary every goods-moving business carries (retail AND
# construction AND manufacturing) — weak evidence on its own; structural
# markers (strong_keywords) outvote it (run #37 follow-up: Apex Engineering
# was profiled retail because 'cost of sales' outvoted its contract assets)
_GENERIC_TRADE_WORDS = ("cost of sales", "sales", "inventory", "purchases")
_EMPLOYEE_RE = re.compile(
    r"(\d[\d,\s]*)\s*(?:permanent\s+|full[-\s]?time\s+|casual\s+)?employees?\b", re.I)


def _to_number(tok: str) -> Optional[float]:
    try:
        return float(tok.replace(",", "").replace(" ", ""))
    except (TypeError, ValueError):
        return None


def _sheet_text(rows: list[list[str]]) -> str:
    return " \n ".join(" | ".join(str(c or "") for c in r) for r in (rows or [])[:400]).lower()


# ─────────────────────────────────────────────────────────────────────────────
# Industry inference
# ─────────────────────────────────────────────────────────────────────────────
def infer_industry(*, revenue_labels: list[str] = None, account_names: list[str] = None,
                   sheet_names: list[str] = None, sheet_roles: list[str] = None,
                   text: str = "") -> dict:
    """Score each industry against the available signals and return
    {industry, label, confidence, evidence}.

    Weights (review — run #37 follow-up):
      * strong structural keywords (``strong_keywords``): 0.30 each, capped
        1.0 — IFRS 15 contract markers etc. identify the business MODEL;
      * revenue-label keyword hits: 0.35, but only 0.12 when the hit is a
        GENERIC trading word (cost of sales / sales / inventory / purchases —
        every goods-moving business carries those, contractors and
        manufacturers included);
      * account/sheet/text hits keep the original weights.
    Confidence bands: >= 0.45 high (auditor can rely on the inference, still
    confirms), 0.2-0.45 medium (confirm with the client), < 0.2 low → 'general'.
    """
    revenue_labels = [str(x or "").lower() for x in (revenue_labels or [])]
    account_names = [str(x or "").lower() for x in (account_names or [])]
    sheet_names = [str(x or "").lower() for x in (sheet_names or [])]
    text_l = str(text or "").lower()
    blob = " \n ".join(revenue_labels + account_names + sheet_names) + " \n " + text_l
    scores: dict[str, float] = {}
    evidence: dict[str, list[str]] = {}
    for key, spec in INDUSTRIES.items():
        if key == "general":
            continue
        score, ev = 0.0, []
        strong = spec.get("strong_keywords") or ()
        for label in revenue_labels:
            if any(kw in label for kw in strong):
                score += 0.30
                ev.append(f"revenue line '{label.strip()}' carries a structural "
                          f"{key} marker")
                continue
            for kw in spec["name_keywords"] + spec["account_keywords"]:
                if kw in label:
                    score += 0.12 if kw in _GENERIC_TRADE_WORDS else 0.35
                    ev.append(f"revenue line '{label.strip()}' mentions '{kw}'")
                    break
        hits = 0
        for name in account_names:
            if any(kw in name for kw in strong):
                hits += 2  # strong markers count double toward the cap
                if hits <= 6:
                    ev.append(f"account '{name.strip()}' carries a structural {key} marker")
                continue
            for kw in spec["account_keywords"]:
                if kw in name:
                    hits += 1
                    if hits <= 3:
                        ev.append(f"account '{name.strip()}' mentions '{kw}'")
                    break
        score += min(0.5, hits * 0.08)
        hits = 0
        for name in sheet_names:
            if any(kw in name for kw in strong):
                hits += 2
                if hits <= 6:
                    ev.append(f"sheet '{name.strip()}' matches a structural {key} marker")
                continue
            for kw in spec["name_keywords"] + spec["account_keywords"]:
                if kw in name:
                    hits += 1
                    if hits <= 3:
                        ev.append(f"sheet '{name.strip()}' matches '{kw}'")
                    break
        score += min(0.4, hits * 0.15)
        thits = 0
        for kw in tuple(strong) + tuple(spec["text_keywords"]):
            if kw in text_l:
                thits += 1
                if thits <= 3:
                    idx = text_l.find(kw)
                    ev.append(f"text: '...{text_l[max(0, idx-30):idx+len(kw)+30].strip()}...'")
        score += min(0.4, thits * 0.1)
        scores[key], evidence[key] = round(score, 2), ev[:6]
    best = max(scores, key=lambda k: scores[k]) if scores else "general"
    if scores.get(best, 0.0) < 0.2:
        return {"industry": "general", "label": INDUSTRIES["general"]["label"],
                "confidence": scores.get(best, 0.0), "evidence": evidence.get(best, []),
                "alternatives": sorted(((k, v) for k, v in scores.items() if v > 0),
                                       key=lambda kv: -kv[1])[:3]}
    return {"industry": best, "label": INDUSTRIES[best]["label"],
            "confidence": scores[best], "evidence": evidence.get(best, []),
            "alternatives": sorted(((k, v) for k, v in scores.items() if v > 0),
                                   key=lambda kv: -kv[1])[:3]}


# ─────────────────────────────────────────────────────────────────────────────
# Operational dataset collection — Channel A (modules) and Channel B (documents)
# ─────────────────────────────────────────────────────────────────────────────
def _dataset(status: str, value=None, source: str = "", provenance=None,
             confidence: float = 0.0, note: str = "") -> dict:
    return {"status": status, "value": value, "source": source,
            "provenance": provenance or [], "confidence": confidence, "note": note}


_WIP_LABEL_FIELDS = (
    ("contract revenue for the year", "revenue_for_year"),
    ("cost of sales for the year", "cost_of_sales_for_year"),
    ("gross profit", "gross_profit_for_year"),
    ("revenue recognised to date", "revenue_recognised_to_date"),
    ("progress certificates issued to date", "certificates_to_date"),
    ("certificates issued to date", "certificates_to_date"),
    ("costs incurred to date", "costs_incurred_to_date"),
    ("client / contract value", "contract_price"),
    ("contract value / % complete", "prior_contract_value"),
    ("% complete", "pct_complete"),
    ("retention held by client", "retention_held"),
    ("retention receivable held", "prior_retention"),
    ("mobilisation advance outstanding", "mobilisation_advance"),
    ("unbilled work done", "unbilled_contract_asset"),
)


def _parse_wip_schedule(rows: list[list[str]]) -> list[dict]:
    """Construction contract schedule → per-project rows.

    Two client layouts are recognised:
    * row-per-project ("Mahlaseli-style"): a header row carrying Project /
      Contract price / Revenue recognised / Cost incurred columns, one project
      per row;
    * TRANSPOSED (Apex-style): attribute labels down the first column and one
      column per contract ("P1 Ha Thetsane Access Road | P2 ... | Total"),
      usually stacked in sections (contract position, movement for the year,
      comparative position, TB tie-out).
    Both return the SAME record shape; extra fields are additive. The
    transposed path ignores the 'Total' column, the comparative section and
    billing-basis contracts (no contract value — e.g. plant hire billed on
    invoicing): their revenue is NOT contract revenue (TB 4000) and must not
    enter the REL-10 contract-revenue tie-out.
    """
    header = [str(c or "").strip().lower() for c in (rows[0] if rows else [])]

    def col(pred, default=None):
        return next((i for i, h in enumerate(header) if pred(h)), default)

    i_code = col(lambda h: "project code" in h or h in ("code", "project"))
    i_rev = col(lambda h: "revenue recognised" in h)
    i_cost = col(lambda h: "cost incurred" in h and "2024" not in h)
    i_price = col(lambda h: "contract price" in h or "approved value" in h)
    i_note = col(lambda h: "audit note" in h or "margin" in h)
    out: list[dict] = []
    if i_code is not None:                       # row-per-project layout
        for r in (rows or [])[1:]:
            code = str(r[i_code]).strip() if (i_code is not None and i_code < len(r)) else ""
            if not code or not re.search(r"[A-Za-z0-9]", code):
                continue
            def num(idx):
                if idx is None or idx >= len(r):
                    return None
                s = str(r[idx] or "").replace(",", "").replace("(", "-").replace(")", "")
                try:
                    return float(s)
                except ValueError:
                    return None
            out.append({
                "project": code,
                "contract_price": num(i_price),
                "revenue_recognised": num(i_rev),
                "cost_incurred": num(i_cost),
                "note": str(r[i_note]).strip() if (i_note is not None and i_note < len(r)) else "",
            })
        if out:
            return out
        # fall through: header text not the expected layout → try transposed
    return _parse_wip_schedule_transposed(rows)


_PROJ_CODE_RE = re.compile(r"^\s*(P\d{1,2})\b", re.I)


def _parse_wip_schedule_transposed(rows: list[list[str]]) -> list[dict]:
    """Transposed contract schedule (labels in col 0, one column per contract)
    → per-project records with the same shape as the row-per-project path."""
    projects: dict[str, dict] = {}
    names: dict[str, str] = {}
    colmap: dict[int, str] = {}
    skipping = False                            # inside a comparative section
    pending_comparative = False                 # banner seen, header not yet
    for r in (rows or []):
        cells = [str(c or "").strip() for c in r]
        non_empty = [c for c in cells if c]
        if not non_empty:
            continue
        joined = " ".join(non_empty).lower()
        # a contract-column header row: cells starting with a project code
        # (≥2 codes, or one code plus a Total column — comparative sections
        # carry a single contract column)
        code_cells = {i: _PROJ_CODE_RE.match(c).group(1).upper()
                      for i, c in enumerate(cells)
                      if c and _PROJ_CODE_RE.match(c)}
        has_total_col = any(c.lower().startswith("total") for c in non_empty)
        if len(code_cells) >= 2 or (code_cells and has_total_col):
            skipping = "comparative" in joined or pending_comparative
            pending_comparative = False
            if not skipping:
                colmap = {i: code for i, code in code_cells.items()
                          if not cells[i].lower().startswith("total")}
                for i, code in code_cells.items():
                    nm = re.sub(r"^\s*P\d{1,2}\b", "", cells[i], flags=re.I)
                    nm = re.sub(r"\(M\)\s*$", "", nm, flags=re.I).strip(" .,-")
                    if nm and code not in names:
                        names[code] = nm
            continue
        if re.search(r"comparativ\w*\s+(position|period|balances?)\b", joined):
            pending_comparative = True     # section banner above its header
            continue                       # (engagement lines say 'comparatives:
                                           #  FY2025' — those are NOT the section)
        if skipping or not colmap:
            continue
        label = non_empty[0].lower().strip()
        field = next((f for k, f in _WIP_LABEL_FIELDS if label.startswith(k)), None)
        if field is None:
            continue
        for i, code in colmap.items():
            if i >= len(cells):
                continue
            s = cells[i].replace(",", "").replace("(", "-").replace(")", "")
            try:
                v = float(s)
            except ValueError:
                continue
            projects.setdefault(code, {})[field] = v
    if not projects:
        return []
    out: list[dict] = []
    for code in sorted(projects):
        d = projects[code]
        price = d.get("contract_price")
        rec: dict = {
            "project": code,
            "project_name": names.get(code, ""),
            "contract_price": price,
            "pct_complete": d.get("pct_complete"),
            "revenue_recognised_to_date": d.get("revenue_recognised_to_date"),
            "certificates_to_date": d.get("certificates_to_date"),
            "costs_incurred_to_date": d.get("costs_incurred_to_date"),
            "retention_held": d.get("retention_held"),
            "mobilisation_advance": d.get("mobilisation_advance"),
            "unbilled_contract_asset": d.get("unbilled_contract_asset"),
            "revenue_for_year": d.get("revenue_for_year"),
            "cost_of_sales_for_year": d.get("cost_of_sales_for_year"),
            "gross_profit_for_year": d.get("gross_profit_for_year"),
        }
        if price:
            # contract-basis: tie the YEAR's activity to the reported
            # contract revenue (REL-10 compares against TB 4000 for the year)
            rec["revenue_recognised"] = d.get("revenue_for_year")
            rec["cost_incurred"] = d.get("cost_of_sales_for_year")
            rec["note"] = ""
        else:
            # billing-basis contract (no contract value): its revenue is
            # plant-hire/minor-works invoicing, NOT contract revenue — keep
            # it visible but OUT of the contract-revenue tie-out
            rec["revenue_recognised"] = None
            rec["cost_incurred"] = d.get("cost_of_sales_for_year")
            rec["billing_revenue"] = d.get("revenue_for_year")
            rec["note"] = ("no contract value on the schedule — billing-basis "
                           "revenue (plant hire / minor works), excluded from the "
                           "contract-revenue tie-out")
        out.append(rec)
    return out


def _parse_payroll_schedule(rows: list[list[str]]) -> dict:
    """Payroll schedule → {headcount, gross_pay} (row-per-employee sheets)."""
    header = [str(c or "").strip().lower() for c in (rows[0] if rows else [])]
    i_gross = next((i for i, h in enumerate(header)
                    if "gross" in h or "total pay" in h or "salary" in h or "wage" in h), None)
    headcount, gross = 0, 0.0
    for r in (rows or [])[1:]:
        first = str(r[0] or "").strip() if r else ""
        if not first or "total" in first.lower():
            continue
        if re.search(r"[A-Za-z]{2,}", first) or re.match(r"\d{3,}", first):
            headcount += 1
        if i_gross is not None and i_gross < len(r):
            v = _to_number(str(r[i_gross]).replace(",", ""))
            if v is not None and abs(v) > 1:
                gross += v
    return {"headcount": headcount or None, "gross_pay": round(gross, 2) if gross else None}


def _parse_sales_schedule(rows: list[list[str]]) -> dict:
    """Sales schedule → {units, revenue}; tolerate title/banner rows.

    The first row containing both a quantity-like and value-like heading is
    treated as the header. This avoids relying on workbook sheet names or a
    fixed first-row layout.
    """
    if not rows:
        return {"units": None, "revenue": None, "has_qty_column": False}
    header_i, i_qty, i_amt = None, None, None
    sales_context = False
    for row_i, row in enumerate(rows[:30]):
        header = [str(c or "").strip().lower() for c in row]
        qty = next((i for i, h in enumerate(header)
                    if h in ("qty", "quantity", "units", "units sold", "no of units",
                             "quantity sold", "volume")
                    or "units sold" in h or "quantity" in h or h == "qty"), None)
        amt = next((i for i, h in enumerate(header)
                    if h in ("amount", "revenue", "sales", "total", "value",
                             "sales value", "line total", "net sales")
                    or any(k in h for k in ("amount", "revenue", "sales value",
                                            "line total", "net sales"))), None)
        if qty is not None and amt is not None and qty != amt:
            header_i, i_qty, i_amt = row_i, qty, amt
            header_text = " ".join(header)
            sales_context = any(token in header_text for token in
                                ("sales", "revenue", "invoice", "billing", "dispatch",
                                 "selling price", "unit price", "net sales", "line total"))
            break
    units, revenue = 0.0, 0.0
    if header_i is not None:
        for r in rows[header_i + 1:]:
            if not r:
                continue
            first = str(r[0] or "").strip().lower()
            if first.startswith(("grand total", "total")):
                continue
            if i_qty < len(r):
                v = _to_number(str(r[i_qty] or "").replace(",", ""))
                if v is not None:
                    units += v
            if i_amt < len(r):
                v = _to_number(str(r[i_amt] or "").replace(",", "")
                               .replace("(", "-").replace(")", ""))
                if v is not None:
                    revenue += v
    return {"units": round(units, 2) or None,
            "revenue": round(revenue, 2) or None,
            "has_qty_column": i_qty is not None,
            "has_sales_context": sales_context}


_INV_MOVE_TOKENS = ("opening", "purchases", "receipts", "issues", "closing",
                    "stocktake", "count")


def _parse_inventory_movements(rows: list[list[str]]) -> Optional[dict]:
    """Inventory schedule → movement / stocktake figures for the stock_movements
    dataset.

    Handles the common schedule shape (title rows, then a header with opening /
    purchases / issues / closing value columns, then categories, then totals,
    often followed by further sections such as closing-stock detail): the FIRST
    header row that carries movement tokens defines the columns, and only rows
    below it that look like data rows (label + numbers, not section captions)
    contribute. Returns None when no movement header exists — the caller then
    reports the dataset as awaiting_information, never as satisfied.
    """
    if not rows:
        return None
    hdr_i, cols = None, {}
    for i, r in enumerate(rows[:25]):
        cells = [str(c or "").strip().lower() for c in r]
        joined = " | ".join(cells)
        if sum(1 for t in _INV_MOVE_TOKENS if t in joined) < 2:
            continue
        col = {}
        for j, h in enumerate(cells):
            if "opening" in h:
                col["opening"] = j
            elif "purchases" in h or "receipts" in h:
                col["purchases"] = j
            elif "issue" in h or "consumed" in h or "used" in h:
                col["issues"] = j
            elif "closing" in h or "stock on hand" in h:
                col["closing"] = j
        if len(col) >= 2:
            hdr_i, cols = i, col
            break
    if hdr_i is None:
        return None
    sums = {k: 0.0 for k in ("opening", "purchases", "issues", "closing")}
    counted = 0
    for r in rows[hdr_i + 1:]:
        cells = [str(c or "").strip() for c in r]
        label = next((c for c in cells if c), "").lower()
        if not any(c for c in cells):
            continue
        if label.startswith(("total", "closing stock detail", "allocation")):
            break                         # schedule totals / next section
        nums = {}
        for k, j in cols.items():
            if j < len(cells):
                v = _to_number(str(cells[j]).replace(",", "")
                               .replace("(", "-").replace(")", ""))
                if v is not None:
                    nums[k] = v
        if not nums:
            continue                      # caption / new-section header row
        if label.startswith("total"):
            break                         # schedule totals — categories are done
        for k, v in nums.items():
            sums[k] += v
        if any("count" in c or "stocktake" in c for c in cells):
            counted += 1
    if not any(abs(v) > 0.009 for v in sums.values()):
        return None
    out = {k: round(v, 2) for k, v in sums.items() if abs(v) > 0.009}
    if counted:
        out["stocktake_lines"] = counted
    out.setdefault("stocktake_variance_value", 0.0)
    return out


def collect_operational_datasets(dataset: dict, extras: dict, documents: list) -> dict:
    """Collect the standardized operational datasets from BOTH channels.

    Returns {dataset_key: {status, value, source, provenance, confidence, note}}.
    Every key the industry drivers need is always PRESENT — status tells the
    auditor whether it was available (analysed) or missing (awaiting_information).
    """
    out: dict = {}
    extras = extras or {}
    docs = documents or []

    def put(key, status, value=None, source="", provenance=None, confidence=0.0, note=""):
        out[key] = _dataset(status, value, source, provenance, confidence, note)

    # ── Channel A: integrated modules (read-only, engagement-scoped) ──
    employees = extras.get("payroll_employees") or []
    active = [e for e in employees
              if str(e.get("employment_status") or "").lower()
              in ("active", "employed", "on_payroll")]
    if active:
        put("headcount", "analysed", {"count": len(active)},
            source="payroll_employees module", confidence=0.9,
            note="Active employees on the payroll master at period end.")
    # sales quantities: inventory transaction lines (qty × unit price)
    tx_lines = extras.get("inventory_tx_lines") or []
    if tx_lines:
        units = sum(float(l.get("qty") or 0) for l in tx_lines
                    if str(l.get("tx_type") or "").lower() in ("sale", "sales", "issue", ""))
        prices = [float(l.get("unit_price") or 0) for l in tx_lines if l.get("unit_price")]
        if units:
            put("units_sold", "analysed", {"units": round(units, 2)},
                source="inventory_tx_lines module", confidence=0.85,
                note="Quantities from inventory transaction lines (sales/issues).")
        if prices:
            put("avg_selling_price", "partially_analysed",
                {"implied": round(sum(prices) / len(prices), 2)},
                source="inventory_tx_lines module", confidence=0.6,
                note="Average of line unit prices — confirm it reflects actual mix.")
    if extras.get("inventory_stocktake_lines"):
        var = sum(float(l.get("variance_value") or 0) for l in extras["inventory_stocktake_lines"])
        put("stock_movements", "analysed",
            {"stocktake_lines": len(extras["inventory_stocktake_lines"]),
             "stocktake_variance_value": round(var, 2)},
            source="inventory_stocktake_lines module", confidence=0.85,
            note="Stocktake variances from the inventory module.")
    if extras.get("assets"):
        put("fleet_size", "partially_analysed",
            {"asset_register_rows": len(extras["assets"])},
            source="assets module", confidence=0.6,
            note="Asset register rows — confirm which constitute the operating fleet.")
    if extras.get("customers"):
        put("_integrated_customers", "analysed",
            {"customers": len(extras["customers"])},
            source="customers module", confidence=0.9)
    # prior-period headcount for the payroll expectation (Channel A): employees
    # active at the PRIOR period end (started before it, not yet terminated)
    pe = str((dataset or {}).get("period_end") or "")[:10]
    if pe and employees:
        try:
            prior_end = f"{int(pe[:4]) - 1}{pe[4:]}"
            prior_active = [e for e in employees
                            if str(e.get("start_date") or "")[:10] <= prior_end
                            and (not e.get("termination_date")
                                 or str(e.get("termination_date"))[:10] > prior_end)]
            if prior_active:
                put("_prior_headcount", "analysed", {"count": len(prior_active)},
                    source="payroll_employees module (prior period end)", confidence=0.85)
        except (TypeError, ValueError):
            pass

    # ── Channel B: uploaded documents (schedules + sheet text + statement text) ──
    wb_schedules = {}
    typed_schedules = {}
    for d in docs:
        for s in ((d.get("data_json") or {}).get("schedules") or {}).values():
            for entry in s:
                sheet = entry.get("sheet") or ""
                wb_schedules.setdefault(sheet, []).extend(entry.get("rows") or [])
                typed = (entry.get("schedule") or {}).get("rows") or []
                if typed:
                    typed_schedules.setdefault(sheet, []).extend(typed)

    def _payroll_from_typed(rows):
        """Employee register from section-aware typed rows: headcount = unique
        employee codes, gross = the register's gross-pay column. Section banners,
        monthly summaries, reconciliation blocks and totals never enter the
        typed rows, so the raw-grid heuristic's over-count (titles, notes and
        the directors' block counted as employees) cannot recur."""
        ids, gross = [], 0.0
        for r in rows or []:
            eid = ""
            for k, v in (r or {}).items():
                kl = str(k).lower()
                if ("emp no" in kl or "employee no" in kl or "employee code" in kl
                        or "employee id" in kl) and str(v or "").strip():
                    eid = str(v).strip()
                    break
            if not eid or "total" in eid.lower():
                continue
            ids.append(eid)
            for k, v in (r or {}).items():
                kl = str(k).lower().strip()
                if kl in ("gross", "gross pay", "gross pay (m)", "gross salary",
                          "gross wages") and isinstance(v, (int, float)):
                    gross += float(v)
        if not ids:
            return None
        return {"headcount": len(set(ids)),
                "gross_pay": round(gross, 2) if gross else None}

    sales_units = 0.0
    sales_revenue = 0.0
    sales_found = False
    sales_provenance = []
    for sheet_name, rows in wb_schedules.items():
        low = str(sheet_name).lower()
        text = _sheet_text(rows)
        # Classify by the actual column structure first; sheet titles are only
        # hints. Clients commonly call these "Revenue Analysis", "Billing",
        # "Dispatch", or "Project Sales", not "Sales Report".
        sales = _parse_sales_schedule(rows)
        sales_context = any(token in low for token in
                            ("sales", "revenue", "billing", "invoice", "dispatch",
                             "turnover", "order"))
        if (sales.get("has_qty_column")
                and (sales.get("has_sales_context") or sales_context)
                and (sales.get("units") or sales.get("revenue"))):
            sales_units += float(sales.get("units") or 0)
            sales_revenue += float(sales.get("revenue") or 0)
            sales_found = True
            sales_provenance.extend(
                [{"document": d.get("file_name"), "sheet": sheet_name}
                 for d in docs
                 if any(e.get("sheet") == sheet_name
                        for group in ((d.get("data_json") or {}).get("schedules") or {}).values()
                        for e in group)])
            continue
        if "payroll" in low or "employee" in low or "staff" in low:
            parsed = _payroll_from_typed(typed_schedules.get(sheet_name) or [])
            if not (parsed and parsed.get("headcount")):
                parsed = _parse_payroll_schedule(rows)
            if parsed.get("headcount"):
                put("headcount", "auditor_verification_required",
                    {"count": parsed["headcount"], "gross_pay": parsed.get("gross_pay")},
                    source=f"uploaded sheet '{sheet_name}'", confidence=0.6,
                    provenance=[{"document": d.get("file_name"), "sheet": sheet_name}
                                for d in docs
                                if any((e.get("sheet") == sheet_name)
                                       for group in ((d.get("data_json") or {}).get("schedules") or {}).values()
                                       for e in group)][:1] or None,
                    note="Extracted from an uploaded schedule — verify against the "
                         "HR register (AI mapping requires auditor review).")
        elif any(k in low for k in ("inventory", "stock", "store")):
            parsed = _parse_inventory_movements(rows)
            if parsed:
                put("stock_movements", "auditor_verification_required", parsed,
                    source=f"uploaded sheet '{sheet_name}'", confidence=0.6,
                    note="Inventory movements / closing stock extracted from the "
                         "uploaded schedule — verify to count sheets and store "
                         "issue notes (AI extraction requires auditor review).")
        elif any(k in low for k in ("wip", "project", "contract")):
            parsed = _parse_wip_schedule(rows)
            if parsed:
                put("projects", "auditor_verification_required", {"projects": parsed},
                    source=f"uploaded sheet '{sheet_name}'", confidence=0.6,
                    note="Contract schedule extracted from the workbook — verify to "
                         "certificates and contract files.")
        elif any(k in low for k in ("fuel", "kilometre", "trip", "fleet")):
            litres = _to_number(_extract_number(text, r"(\d[\d,\s]*)\s*litres"))
            km = _to_number(_extract_number(text, r"(\d[\d,\s]*)\s*(?:km|kilometres|kilometers)"))
            if litres:
                put("fuel_litres", "auditor_verification_required", {"litres": litres},
                    source=f"uploaded sheet '{sheet_name}'", confidence=0.6)
            if km:
                put("km_travelled", "auditor_verification_required", {"km": km},
                    source=f"uploaded sheet '{sheet_name}'", confidence=0.6)

    if sales_found:
        put("units_sold", "auditor_verification_required",
            {"units": round(sales_units, 2), "revenue": round(sales_revenue, 2) or None},
            source="uploaded sales/quantity schedules", provenance=sales_provenance,
            confidence=0.65,
            note="Quantities aggregated from uploaded schedules by detected column "
                 "structure; auditor should reconcile to invoices/dispatch records.")
        if sales_revenue and sales_units:
            put("avg_selling_price", "partially_analysed",
                {"implied": round(sales_revenue / sales_units, 2)},
                source="uploaded sales/quantity schedules",
                provenance=sales_provenance, confidence=0.6,
                note="Implied average selling price (aggregated schedule revenue ÷ "
                     "aggregated units); confirm product/service mix and returns.")

    # statement-text extraction (notes often state operational facts)
    texts = " \n ".join(str(d.get("parsed_text") or "") for d in docs).lower()
    if "headcount" not in out:
        for m in _EMPLOYEE_RE.finditer(texts):
            v = _to_number(m.group(1))
            # narrative mentions ("timesheets incomplete for 2 employees") are
            # NOT headcount data: require a plausible workforce size and reject
            # matches inside exception/incompleteness phrasing
            context = texts[max(0, m.start() - 24):m.start()]
            if (v and v >= 3 and not any(k in context for k in
                                         ("incomplete", "missing", "without",
                                          "except", "shortfall", "only"))):
                put("headcount", "auditor_verification_required", {"count": v},
                    source="document text", confidence=0.5,
                    note="Headcount mentioned in the documents — obtain the employee "
                         "schedule and reconcile movements with payroll.")
                break
    if "fuel_litres" not in out:
        litres = _to_number(_extract_number(texts, r"(\d[\d,\s]*)\s*litres"))
        if litres:
            put("fuel_litres", "partially_analysed", {"litres": litres},
                source="document text", confidence=0.5)
    if "km_travelled" not in out:
        km = _to_number(_extract_number(texts, r"(\d[\d,\s]*)\s*(?:km|kilometres|kilometers)\b"))
        if km:
            put("km_travelled", "partially_analysed", {"km": km},
                source="document text", confidence=0.5)
    return out


def _extract_number(text: str, pattern: str) -> str:
    m = re.search(pattern, text)
    return m.group(1) if m else ""


# ─────────────────────────────────────────────────────────────────────────────
# Business profile + coverage assessment
# ─────────────────────────────────────────────────────────────────────────────
def build_business_profile(dataset: dict, extras: dict, documents: list,
                           financial_items: Optional[dict] = None) -> dict:
    """Establish the structured Business Understanding profile (review §2).

    Returns the profile dict: industry (inferred + evidence), business model,
    operational drivers with their information status, coverage assessment, and
    the profile facts (customers, assets, regulation, strategy) that were or
    were not captured.  Mode records where each fact came from.
    """
    dataset = dataset or {}
    tb_rows = dataset.get("trial_balance") or []
    revenue_labels = [str(it.get("label") or "") for it in (financial_items or {}).values()
                      if it.get("section") == "pl"]
    if tb_rows:
        revenue_labels += [r.get("account_name") or "" for r in tb_rows
                           if float(r.get("balance") or 0) < 0 and _is_income_like(r)]
    account_names = [r.get("account_name") or "" for r in tb_rows][:60]
    sheet_names, sheet_roles = [], []
    for d in (documents or []):
        for sh in ((d.get("data_json") or {}).get("sheets") or []):
            sheet_names.append(sh.get("sheet") or "")
            sheet_roles.append(sh.get("role") or "")
        for s in ((d.get("data_json") or {}).get("schedules") or {}).values():
            for entry in s:
                sheet_names.append(entry.get("sheet") or "")
    texts = " \n ".join(str(d.get("parsed_text") or "") for d in (documents or []))
    if not texts and dataset.get("mode") == "integrated":
        texts = ""  # integrated: account names carry the signal
    inf = infer_industry(revenue_labels=revenue_labels, account_names=account_names,
                         sheet_names=sheet_names + sheet_roles, text=texts)
    industry = inf["industry"]
    spec = INDUSTRIES[industry]
    datasets = collect_operational_datasets(dataset, extras, documents)

    drivers = []
    for key in spec["drivers"]:
        ds = datasets.get(key)
        status = ds["status"] if ds else "awaiting_information"
        drivers.append({
            "dataset": key, "label": OPERATIONAL_DATASETS.get(key, {}).get("label", key),
            "status": status,
            "value": (ds or {}).get("value"),
            "source": (ds or {}).get("source"),
            "note": (ds or {}).get("note") or ("" if ds else
                     OPERATIONAL_DATASETS.get(key, {}).get(
                         "request", "Obtain the operational schedule from the client.")),
        })
    available = sum(1 for d in drivers if d["status"] in ("analysed", "partially_analysed",
                                                          "auditor_verification_required"))
    awaiting = len(drivers) - available
    # profile facts the auditor establishes (ISA 315) — captured where possible
    facts = {
        "business_model": {"captured": industry != "general",
                           "value": spec["model"] if industry != "general" else None},
        "customers": {"captured": bool(datasets.get("_integrated_customers"))
                      or any("ageing" in s.lower() or "customer" in s.lower()
                             for s in sheet_names),
                      "value": (datasets.get("_integrated_customers") or {}).get("value")},
        "employees": {"captured": any(d["dataset"] == "headcount"
                                      and d["status"] != "awaiting_information"
                                      for d in drivers)},
        "assets": {"captured": any("ppe" in s.lower() or "asset" in s.lower()
                                   for s in sheet_names)
                   or any("fixed_assets" in str(a) for a in [dataset.get("manual_mappings") or {}])},
        "regulation": {"captured": any(k in texts.lower() for k in
                                       ("licence", "license", "regulat", "covenant",
                                        "compliance", "permit")),
                       "value": None},
        "strategy": {"captured": any(k in texts.lower() for k in
                                     ("expansion", "restructuring", "refinanc", "acquisition",
                                      "new project", "tender")),
                     "value": None},
    }
    captured_facts = sum(1 for f in facts.values() if f.get("captured"))
    return {
        "engine_ref": ENGINE_REF,
        "industry": industry,
        "industry_label": spec["label"],
        "industry_confidence": inf["confidence"],
        "industry_evidence": inf["evidence"],
        "industry_alternatives": inf.get("alternatives", []),
        "business_model": spec["model"],
        "mode": dataset.get("mode") or "external",
        "operational_drivers": drivers,
        "coverage": {
            "drivers_available": available,
            "drivers_awaiting": awaiting,
            "coverage_pct": round(100.0 * available / max(1, len(drivers)), 1),
            "profile_facts_captured": f"{captured_facts}/{len(facts)}",
        },
        "profile_facts": facts,
        "information_status": "analysed" if awaiting == 0 and available > 0 else
        "partially_analysed" if available else "awaiting_information",
    }


def _is_income_like(row: dict) -> bool:
    name = str(row.get("account_name") or "").lower()
    grp = str(row.get("statement_group") or "").lower()
    return any(k in name for k in ("revenue", "income", "sales", "fees", "turnover")) \
        or grp in ("revenue", "other income")


def coverage_review(profile: dict) -> dict:
    """Data completeness assessment (review §7 / follow-up §4): what the
    analysis could and could not cover, with the obtaining procedures for the
    gaps.  MISSING INFORMATION IS NEVER A PASS."""
    drivers = profile.get("operational_drivers") or []
    awaiting = [d for d in drivers if d["status"] == "awaiting_information"]
    verify = [d for d in drivers if d["status"] == "auditor_verification_required"]
    partial = [d for d in drivers if d["status"] == "partially_analysed"]
    return {
        "status_counts": {
            "analysed": sum(1 for d in drivers if d["status"] == "analysed"),
            "partially_analysed": len(partial),
            "auditor_verification_required": len(verify),
            "awaiting_information": len(awaiting),
        },
        "awaiting": awaiting,
        "requires_verification": verify,
        "partial": partial,
        "industry": profile.get("industry"),
        "industry_confidence": profile.get("industry_confidence"),
        "information_status": profile.get("information_status"),
    }
