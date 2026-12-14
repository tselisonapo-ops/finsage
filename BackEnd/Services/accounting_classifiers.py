# BackEnd/Services/accounting_classifiers.py
from __future__ import annotations

from decimal import Decimal

import re
from typing import Any, Dict, List, Optional, Set, Tuple, Union, TYPE_CHECKING

# ============================================================
# Module constants / helpers
# ============================================================

BUCKET_BASE = {
    # Balance Sheet
    "BS_CA": 1000,
    "BS_NCA": 1100,
    "BS_CL": 2000,
    "BS_NCL": 2400,
    "BS_EQ": 3000,

    # Profit & Loss – Revenue
    "PL_REV": 4000,
    "PL_GNT": 4050,
    "PL_DON": 4100,
    "PL_OI": 4300,

    # Profit & Loss – Costs
    "PL_COS": 5000,
    "PL_OPEX": 6000,
    "PL_DA": 7100,
    "PL_FIN": 7200,

    # Profit & Loss – Adjustments
    "PL_ADJ": 8000,

    # ✅ Profit & Loss – Contra Revenue (shares 8000 range)
    "PL_REV_ADJ": 8000,
}

def _make_reporting_code(bucket: str, n: int) -> str:
    """
    Example:
      bucket="PL_OPEX", n=6002 -> "PL_OPEX_6002"
    """
    return f"{bucket}_{n}"


def _parse_reporting_code(code: str) -> Tuple[Optional[str], Optional[int]]:
    """
    Parse codes like PL_OPEX_6001 -> ("PL_OPEX", 6001)
    """
    if not code:
        return (None, None)
    m = re.match(r"^([A-Z_]+)_(\d+)$", str(code).strip())
    if not m:
        return (None, None)
    return (m.group(1), int(m.group(2)))

def _allocate_reporting_code(
    bucket: str,
    used_codes: set[str],
    preferred_numeric: Optional[int] = None,
) -> tuple[str, int]:
    base = BUCKET_BASE.get(bucket)
    if base is None:
        raise ValueError(f"Unsupported reporting bucket: {bucket}")

    used_numeric = set()

    for code in used_codes:
        fam, num = _parse_reporting_code(str(code))
        if fam == bucket and num is not None:
            used_numeric.add(int(num))

    if preferred_numeric is not None:
        n = int(preferred_numeric)

        if base <= n < base + 1000 and n not in used_numeric:
            return _make_reporting_code(bucket, n), n

    n = base

    while n in used_numeric:
        n += 1

    return _make_reporting_code(bucket, n), n
# ============================================================
# Text + basic field accessors
# ============================================================

def _norm_text(*parts: Any) -> str:
    """Lowercase, strip, join text parts for fuzzy matching."""
    return " ".join(str(p or "").strip().lower() for p in parts if p is not None)


def _tb_debit(row: Dict[str, Any]) -> float:
    """
    Supports both TB shapes:
      - debit/credit
      - debit_total/credit_total
    """
    v = row.get("debit_total")
    if v is None:
        v = row.get("debit")
    return float(v or 0.0)


def _tb_credit(row: Dict[str, Any]) -> float:
    v = row.get("credit_total")
    if v is None:
        v = row.get("credit")
    return float(v or 0.0)


def _account_code(row: Dict[str, Any]) -> str:
    return str(row.get("account") or row.get("account_code") or row.get("code") or "").strip()


def _account_name(row: Dict[str, Any]) -> str:
    # never return empty; fall back to code
    return str(
        row.get("account_name")
        or row.get("name")
        or row.get("account")
        or row.get("account_code")
        or row.get("code")
        or ""
    ).strip()


def _tb_key(row: Dict[str, Any]) -> str:
    """Stable key for TB rows."""
    return str(row.get("code") or row.get("account") or "").strip()


def _name(row: Dict[str, Any]) -> str:
    return str(row.get("name") or row.get("account_name") or _tb_key(row) or "").strip()


# ============================================================
# Standard / IFRS tag + row text
# ============================================================

def _std_tag(row: Dict[str, Any]) -> str:
    """
    Return standard/IFRS tag for an account if present.
    Supports multiple possible field names (including inside meta).
    """
    v = row.get("standard") or row.get("std_tag") or row.get("ifrs_tag")
    if isinstance(v, str) and v.strip():
        return v.strip()

    meta = row.get("meta") or {}
    v2 = meta.get("standard") or meta.get("std_tag") or meta.get("ifrs_tag")
    if isinstance(v2, str) and v2.strip():
        return v2.strip()

    return ""


def _row_text(row: Dict[str, Any]) -> str:
    """Normalized row text for matching."""
    return _norm_text(
        row.get("section"),
        row.get("category"),
        row.get("name"),
        row.get("account_name"),
        _std_tag(row),
    )


# ============================================================
# Core TB classifier (supports new code_family + legacy)
# ============================================================

def _parse_code_int(row: Dict[str, Any]) -> int:
    """
    Parse leading digits from code, supports:
      - "2105"
      - "BS_CA_1000" (returns 1000)
      - "1000_bank"  (returns 1000)
    """
    s = (_account_code(row) or _tb_key(row) or "").strip()
    digits = ""
    for ch in s:
        if ch.isdigit():
            digits += ch
        elif digits:
            break
    try:
        return int(digits) if digits else 0
    except Exception:
        return 0


def _code_family(row: Dict[str, Any]) -> str:
    """
    Returns canonical family if present:
      - row["code_family"] (preferred)
      - inferred from code like "BS_CA_1000" -> "BS_CA"
    """
    fam = (row.get("code_family") or "").upper().strip()
    if fam:
        return fam

    code = str(row.get("code") or row.get("account") or "").strip().upper()
    parts = code.split("_")
    # BS_CA_1000 -> BS_CA
    if len(parts) >= 2 and parts[0] in ("BS", "PL"):
        return f"{parts[0]}_{parts[1]}"
    return ""


def _classify_tb_row(row: Dict[str, Any]) -> str:
    """
    Returns one of:
      asset | liability | equity | revenue | cogs | expense | other
    """

    # 1) NEW SYSTEM — code_family (authoritative)
    family = _code_family(row) or ""   # <<< ensure not None

    if family.startswith("BS_"):
        if family in ("BS_CA", "BS_NCA"):
            return "asset"
        if family in ("BS_CL", "BS_NCL"):
            return "liability"
        if family == "BS_EQ":
            return "equity"

    if family.startswith("PL_"):
        if family.startswith(("PL_REV", "PL_GNT", "PL_DON", "PL_OI")):
            return "revenue"
        if family.startswith("PL_COS"):
            return "cogs"
        if family.startswith(("PL_OPEX", "PL_DA", "PL_FIN")):
            return "expense"
        if family.startswith("PL_ADJ"):
            return "other"

    # 2) LEGACY SAFETY — category + section heuristics
    sec = (row.get("section") or "").lower()
    cat = (row.get("category") or "").lower()
    nm = (row.get("name") or row.get("account_name") or "").lower()
    text = f"{sec} {cat} {nm}"

    if "asset" in cat:
        return "asset"
    if "liab" in cat:
        return "liability"
    if "equity" in cat:
        return "equity"

    if "income" in cat or "revenue" in cat or "sales" in cat:
        return "revenue"

    # 🔹 Cost of Sales - explicit category
    if "cost of sales" in cat or "cost of revenue" in cat or "cogs" in cat:
        return "cogs"
    
    # 🔹 Project Costs - construction/service business direct costs
    # These should be Cost of Sales, not Operating Expenses
    if "expense" in cat:
        if "cost of sales" in sec or "cost of revenue" in sec or "cogs" in sec:
            return "cogs"
        
        # Additional heuristics for project/construction costs in expense category
        # Check if this is a direct project cost that should be COGS
        project_cost_patterns = [
            "direct material", "materials consumed", "project materials",
            "direct labour", "direct labor", "project labour", "construction labour",
            "production labour", "production labor",
            "direct subcontractor", "subcontractor cost", "subcontracted cost",
            "equipment hire", "rental expense", "construction equipment",
            "project transport", "project fuel", "project consumables"
        ]
        for pattern in project_cost_patterns:
            if pattern in text:
                return "cogs"
        
        return "expense"

    # Keyword safety net
    if any(k in text for k in ("receivable", "inventory", "cash", "bank", "ppe")):
        return "asset"
    if any(k in text for k in ("payable", "loan", "overdraft", "provision", "deferred")):
        return "liability"
    if any(k in text for k in ("retained earnings", "share capital", "reserve")):
        return "equity"

    # 3) LEGACY NUMERIC FALLBACK (deprecated)
    code_int = _parse_code_int(row)

    if 1000 <= code_int < 2000:
        return "asset"
    if 2000 <= code_int < 3000:
        return "liability"
    if 3000 <= code_int < 4000:
        return "equity"
    if 4000 <= code_int < 5000:
        return "revenue"
    if 5000 <= code_int < 6000:
        return "cogs"
    if 6000 <= code_int < 8000:
        return "expense"

    return "other"


def is_revenue_adjustment(row: Dict[str, Any]) -> bool:
    fam = _code_family(row)
    if fam == "PL_ADJ":
        return True

    text = _row_text(row)
    return any(k in text for k in (
        "sales returns", "returns & allowances", "discount", "refund", "credit note"
    ))

def _cf_bucket_from_text(name: str, category: str, section: str, subcategory: str = "", standard: str = "") -> str:
    t = " ".join([name or "", category or "", section or "", subcategory or "", standard or ""]).lower()

    # --- Cash & equivalents ---
    if any(k in t for k in ("petty cash", "cash & bank", "cash and bank", "cash at bank", "bank clearing", "suspense")):
        return "cash"

    # --- VAT / Tax working capital ---
    if "vat" in t and ("input" in t or "receivable" in t):
        return "vat_input"
    if "vat" in t and ("output" in t or "payable" in t):
        return "vat_output"
    if any(k in t for k in ("income tax payable", "provisional tax", "withholding", "paye")):
        return "tax_payable"
    if any(k in t for k in ("income tax receivable", "tax receivable")):
        return "tax_receivable"

    # --- Working capital ---
    if any(k in t for k in ("accounts receivable", "trade receivable", "debtors")) and "lease" not in t:
        return "receivables"
    if any(k in t for k in ("accounts payable", "trade payable", "creditor", "accrued", "accrual")):
        return "payables"
    if any(k in t for k in ("inventory", "stock", "closing stock", "opening stock")):
        return "inventory"
    if any(k in t for k in ("prepaid", "prepayment")):
        return "prepaids"
    if any(k in t for k in ("deposit paid", "deposits paid")):
        return "deposits_paid"
    if any(k in t for k in ("deferred revenue", "contract liability", "deferred income", "customer deposits")):
        return "deferred_revenue"

    # --- Debt / financing ---
    if "overdraft" in t:
        return "overdraft"
    if any(k in t for k in ("loan", "borrow", "debenture", "note payable", "hire purchase", "hp")):
        return "debt"

    # --- Leases ---
    if "lease liability" in t:
        return "lease_liability"
    if any(k in t for k in ("right-of-use", "right of use", "rou")):
        return "rou_asset"
    if "lease receivable" in t:
        return "lease_receivable"

    # --- Investing / capex ---
    if any(k in t for k in ("property, plant", "plant", "equipment", "ppe", "motor vehicle", "vehicles", "buildings", "land")):
        return "ppe"
    if any(k in t for k in ("intangible", "software license", "software licences", "goodwill")):
        return "intangible"
    if "investment property" in t:
        return "investment_property"
    if "long-term investment" in t or "investment" in t and "property" not in t:
        return "investment"

    # --- Non-cash addback hints (helps indirect later) ---
    if any(k in t for k in ("depreciation", "accumulated depreciation")):
        return "depreciation"
    if any(k in t for k in ("amortization", "amortisation", "accumulated amort")):
        return "amortization"

    return ""

def _cf_section_from_bucket(bucket: str) -> str:
    b = (bucket or "").lower()
    if b in ("cash",):
        return "none"

    if b in ("debt","overdraft","lease_liability","equity","dividends","owner_drawings","share_capital"):
        return "financing"

    if b in ("ppe","intangible","investment","investment_property","rou_asset","lease_receivable"):
        return "investing"

    # default for WC and everything else
    return "operating"

# ============================================================
# Signed amount rules (BS + P&L)
# ============================================================

def _bs_signed_amount(kind: str, row: Dict[str, Any]) -> float:
    """
    Balance Sheet sign convention:
      Assets:      debit - credit
      Liab/Equity: credit - debit
    """
    dr = _tb_debit(row)
    cr = _tb_credit(row)
    if kind == "asset":
        return dr - cr
    if kind in ("liability", "equity"):
        return cr - dr
    return 0.0


def _pnl_amount(row: Dict[str, Any]) -> float:
    """
    P&L sign convention (display-friendly):
      Revenue: credit - debit
      Costs/Expenses: debit - credit
    """
    kind = _classify_tb_row(row)
    dr = _tb_debit(row)
    cr = _tb_credit(row)
    if kind == "revenue":
        return cr - dr
    return dr - cr


# ============================================================
# Balance Sheet: IAS detectors & contra
# ============================================================

def _is_accum_dep_row(row: Dict[str, Any]) -> bool:
    text = _norm_text(row.get("category"), row.get("name"), row.get("account_name"))
    return ("accumulated" in text or "accum" in text) and ("depreciation" in text or "dep" in text)


def _is_ppe_row(row: Dict[str, Any]) -> bool:
    text = _norm_text(
        row.get("section"),
        row.get("category"),
        row.get("name"),
        row.get("account_name"),
        _std_tag(row),
    )
    tag = (_std_tag(row) or "").upper()

    # IAS-driven (strong)
    if "IAS 16" in tag:
        return True

    # Category / structure driven
    if any(k in text for k in (
        "property, plant and equipment",
        "property plant and equipment",
        "ppe",
        "fixed asset",
    )):
        return True

    # Soft fallback
    return any(k in text for k in ("plant", "machinery", "equipment", "vehicle", "motor"))


def _is_investment_property_row(row: Dict[str, Any]) -> bool:
    text = _row_text(row)
    tag = _std_tag(row).upper()
    if "IAS 40" in tag:
        return True
    return "investment property" in text


def _is_intangible_row(row: Dict[str, Any]) -> bool:
    text = _row_text(row)
    tag = _std_tag(row).upper()
    if "IAS 38" in tag:
        return True
    return any(k in text for k in ("intangible", "software", "licence", "license", "goodwill"))


def _is_biological_assets_row(row: Dict[str, Any]) -> bool:
    text = _row_text(row)
    tag = _std_tag(row).upper()
    if "IAS 41" in tag:
        return True
    return any(k in text for k in ("biological", "livestock", "crops", "agriculture", "bearer plants"))

def is_contra_row(row: Dict[str, Any]) -> bool:
    return _is_contra_row(row)


def _is_contra_row(row: dict) -> bool:
    """
    Contra detection WITHOUT numeric codes.
    Uses (in order):
      1) explicit is_contra flag (if present on COA)
      2) explicit 'contra-*' tokens in reporting_description/notes/description
      3) controlled section list
      4) strict keyword patterns gated by category
    """
    if not row:
        return False

    # 1) Explicit flag (source of truth)
    if bool(row.get("is_contra")):
        return True

    cat  = (row.get("category") or "").strip().lower()
    sec  = (row.get("section") or "").strip().lower()
    sub  = (row.get("reporting_description") or row.get("subcategory") or "").strip().lower()
    desc = (row.get("notes") or row.get("description") or "").strip().lower()
    name = (row.get("name") or row.get("account_name") or "").strip().lower()

    # ✅ Treat "Accumulated Depreciation" category as contra-asset bucket
    if "accumulated depreciation" in cat or "accum dep" in cat:
        return True

    # 2) Explicit tokens (precise)
    contra_tokens = ("contra-asset", "contra asset", "contra revenue", "contra inventory", "contra equity")
    if any(tok in sub for tok in contra_tokens) or any(tok in desc for tok in contra_tokens):
        return True

    # 3) Controlled sections (small and stable)
    contra_sections = {
        "accumulated depreciation",
        "accumulated amortization",
        "allowance for doubtful debts",
        "inventory write-down / obsolescence",
        "treasury stock",
        "accumulated depreciation - buildings",
        "accumulated depreciation - equipment",
    }
    if sec in contra_sections:
        return True

    # 4) Keyword fallback (strict + gated)
    if cat == "asset":
        if "accumulated depreciation" in name:
            return True
        if "accumulated amortization" in name or "accumulated amortisation" in name:
            return True

        # receivables allowances
        if name.startswith("allowance for ") and ("doubtful" in name or "impairment" in name or "ecl" in name):
            return True
        if "expected credit loss allowance" in name:
            return True

        # inventory contra
        if ("write-down" in name or "writedown" in name or "obsolescence" in name) and "inventory" in name:
            return True

    if cat == "equity":
        if "treasury stock" in name:
            return True

    if cat in ("adjustment", "income"):
        # only if clearly returns/allowances/discounts
        if ("returns" in name or "allowances" in name or "sales discount" in name) and ("contra" in sub or "contra" in desc):
            return True

    return False


def _pnl_bucket(row: Dict[str, Any], profile: Dict[str, Any]) -> str:
    kind = _classify_tb_row(row)
    text = _row_text(row)

    # Block BS rows
    if kind in ("asset", "liability", "equity"):
        return "IGNORE"

    # Exclude VAT/GST from P&L buckets
    if any(k in text for k in ("vat", "gst", "output vat", "input vat", "value added")):
        return "IGNORE"

    # Income tax only
    if ("income tax" in text) or ("corporate tax" in text) or ("ias 12" in text):
        return "TAX"

    # -------------------------
    # REVENUE (Sales + Deductions)
    # -------------------------
    if kind == "revenue":
        if any(k in text for k in ("discount", "return", "allowance", "rebate", "refund")):
            return "SALES_DEDUCTIONS"
        return "SALES"

    # -------------------------
    # TRADING / COGS (multi-step)
    # -------------------------
    if profile.get("uses_cogs") and kind == "cogs":
        # Inventory (begin/end)
        if "inventory" in text or "stock" in text:
            # Ending inventory / closing stock
            if any(k in text for k in ("ending", "closing", "close", "end of year", "year-end", "final")):
                return "INV_END"
            # Beginning inventory / opening stock
            if any(k in text for k in ("beginning", "opening", "open", "start", "b/f", "brought forward")):
                return "INV_BEGIN"
            # If you only have one inventory adjustment account, treat as ending by default (safer in practice)
            return "INV_END"

        # Purchases
        if "purchase" in text or "purchases" in text:
            if any(k in text for k in ("discount", "rebate")):
                return "PURCHASE_DISCOUNTS"
            if any(k in text for k in ("return", "returns", "allowance")):
                return "PURCHASE_RETURNS"
            return "PURCHASES"

        # Freight-in / carriage inwards
        if any(k in text for k in ("freight-in", "freight in", "carriage in", "carriage-in", "inbound freight", "import duty", "clearing")):
            return "FREIGHT_IN"

        # Some charts use "cost of sales" accounts for freight-in / purchases etc.
        # Keep unknown COGS here as fallback.
        return "COGS"

    # -------------------------
    # EXPENSES (Selling vs G&A)
    # -------------------------
    if kind == "expense":
        if any(k in text for k in ("selling", "distribution", "marketing", "advertising", "freight-out", "delivery", "commissions")):
            return "SELLING"
        return "GNA"

    # -------------------------
    # OTHER (interest, gains/losses, etc.)
    # -------------------------
    return "OTHER"



# ============================================================
# PPE grouping helper
# ============================================================

def _asset_group_name(name: str) -> str:
    s = (name or "").lower()
    if any(k in s for k in ("vehicle", "motor", "truck", "car", "bakkie")):
        return "Vehicles"
    if any(k in s for k in ("computer", "laptop", "server", "printer", "it")):
        return "IT Equipment"
    if any(k in s for k in ("furniture", "fittings", "fixtures")):
        return "Furniture & Fittings"
    if any(k in s for k in ("building", "office", "warehouse", "premises")):
        return "Buildings"
    if any(k in s for k in ("plant", "machine", "machinery", "equipment")):
        return "Plant & Equipment"
    return "Other PPE"


# ============================================================
# Cashflow helpers + cash position
# ============================================================

def _is_cash_bank(row: Dict[str, Any]) -> bool:
    meta = resolve_account_cf_meta(row)
    if meta["bucket"] == "cash":
        return True

    text = _norm_text(row.get("section"), row.get("category"), _account_name(row))
    cash_keywords = (
        "cash and bank", "cash & bank", "cash at bank", "bank account",
        "cash equivalents", "cash equivalent", "petty cash",
        "current account", "cheque account", "checking account",
    )
    if any(k in text for k in cash_keywords):
        return True

    code = _account_code(row)
    try:
        code_int = int(code)
    except (ValueError, TypeError):
        code_int = None

    if code_int is not None and 1000 <= code_int <= 1099:
        return True

    return False

def _is_overdraft(row: Dict[str, Any]) -> bool:
    meta = resolve_account_cf_meta(row)
    if meta["bucket"] == "overdraft":
        return True

    text = _norm_text(row.get("section"), row.get("category"), _account_name(row))
    if any(k in text for k in ("overdraft", "bank overdraft", "facility", "bank facility", "revolver")):
        return True

    code = _account_code(row)
    try:
        code_int = int(str(code).strip())
    except (ValueError, TypeError):
        return False

    if code_int == 2105:
        return True

    return 2100 <= code_int <= 2199

def _classify_cf_section(row: Dict[str, Any]) -> str:
    if _is_cash_bank(row):
        return "ignore"

    meta = resolve_account_cf_meta(row)
    section = (meta.get("section") or "").lower()
    if section in ("operating", "investing", "financing", "none"):
        return section

    return "operating"

def _classify_cf_section_from_tb(row: Dict[str, Any]) -> str:
    meta = resolve_account_cf_meta(row)
    section = (meta.get("section") or "").lower()
    if section in ("operating", "investing", "financing"):
        return section

    kind = _classify_tb_row(row)
    if kind == "equity":
        return "financing"

    return "operating"

def resolve_account_cf_meta(row: dict) -> dict:
    """
    Single source of truth for cashflow classification.
    """

    name = row.get("name") or row.get("account_name")
    category = row.get("category")
    section = row.get("section")
    subcategory = row.get("subcategory")
    standard = row.get("standard")

    # 1. Bucket
    bucket = row.get("cf_bucket") or _cf_bucket_from_text(
        name, category, section, subcategory, standard
    )

    # 2. Section
    section_cf = row.get("cf_section") or _cf_section_from_bucket(bucket)

    # 3. Role (for precision like depreciation, leases, loans)
    role = row.get("role") or _coa_role_from_text(
        name, section, category, subcategory, standard
    )

    return {
        "bucket": bucket,
        "section": section_cf,
        "role": role,
    }

def cash_position_amount(tb_rows: List[Dict[str, Any]]) -> Decimal:
    """
    Returns cash & cash equivalents position = (positive cash) - (overdraft)
    Convention: signed = dr - cr
    """
    cash_positive = Decimal("0")
    overdraft_total = Decimal("0")

    for r in tb_rows or []:
        dr = Decimal(str(r.get("debit_total") if r.get("debit_total") is not None else r.get("debit") or 0))
        cr = Decimal(str(r.get("credit_total") if r.get("credit_total") is not None else r.get("credit") or 0))

        signed = dr - cr

        if _is_cash_bank(r):
            if signed >= 0:
                cash_positive += signed
            else:
                overdraft_total += abs(signed)
            continue

        if _is_overdraft(r):
            if signed < 0:
                overdraft_total += abs(signed)
            else:
                overdraft_total += signed

    return cash_positive - overdraft_total

NORMAL_SIDE = {
    # Balance Sheet
    "BS_CA":  "debit",
    "BS_NCA": "debit",
    "BS_CL":  "credit",
    "BS_NCL": "credit",
    "BS_EQ":  "credit",

    # P&L
    "PL_REV":  "credit",
    "PL_GNT":  "credit",
    "PL_DON":  "credit",
    "PL_OI":   "credit",
    "PL_COS":  "debit",
    "PL_OPEX": "debit",
    "PL_DA":   "debit",
    "PL_FIN":  "debit",
    "PL_ADJ":  "debit",   # depends; but debit is safer default
}

# Which families can legitimately be negative/opposite?
ALLOW_OPPOSITE_BY_FAMILY = {
    # Allow contra-type / special accounts to go opposite if flagged as is_contra
    # but by default keep this false and use is_contra to override.
    "BS_CA":  False,
    "BS_NCA": False,
    "BS_CL":  False,
    "BS_NCL": False,
    "BS_EQ":  False,

    "PL_REV":  False,
    "PL_COS":  False,
    "PL_OPEX": False,
    "PL_DA":   False,
    "PL_FIN":  False,
    "PL_ADJ":  True,   # adjustments can go either way
}

def normal_balance_sign(row: dict) -> int:
    """
    Returns a multiplier to present balances as positive in their normal direction.
    Raw closing balance is assumed: closing = debit - credit.
    """
    fam = (row.get("code_family") or "").strip()
    side = NORMAL_SIDE.get(fam, "")  # 'debit' or 'credit'

    # Raw closing: debit-normal -> positive, credit-normal -> negative
    sign = +1 if side == "debit" else (-1 if side == "credit" else +1)

    # Contra accounts flip the normal sign
    if bool(row.get("is_contra")):
        sign *= -1

    return sign



def _coa_role_from_text(
    name: str | None,
    section: str | None,
    category: str | None,
    subcategory: str | None,
    standard: str | None,
    description: str | None = None,
) -> str:
    text = " ".join([
        (name or ""),
        (description or ""),
        (section or ""),
        (category or ""),
        (subcategory or ""),
        (standard or ""),
    ]).lower()

    sec = (section or "").lower()
    cat = (category or "").lower()
    sub = (subcategory or "").lower()

    def has_any(*terms: str) -> bool:
        return any(t in text for t in terms if t)
    # ----------------------------
    # helpers
    # ----------------------------
    name_text = (name or "").strip().lower()

    # Use account name and description for specific posting-role detection.
    # Do not let broad COA section/category labels determine a specific role.
    account_text = " ".join([
        (name or ""),
        (description or ""),
    ]).lower()

    is_accum = any(k in name_text for k in (
        "accumulated depreciation",
        "accum depreciation",
        "accum dep",
        "accumulated amortization",
        "accumulated amortisation",
        "accum amortization",
        "accum amortisation",
    ))

    is_depreciation_adjustment = any(k in name_text for k in (
        "depreciation adjustment",
        "depreciation adjustments",
    ))

    is_expense = (
        ("expense" in sec)
        or ("depreciation" in name_text)
        or ("depr" in name_text)
        or ("amortization" in name_text)
        or ("amortisation" in name_text)
    ) and not is_accum and not is_depreciation_adjustment

    is_asset = (
        ("asset" in sec)
        or ("accum" in text)
        or ("contra" in text)
    )

    is_liability = (
        "liability" in sec
        or "liab" in sec
        or "liability" in cat
        or "liab" in cat
        or "payable" in text
    )


    is_rou = (
        any(k in account_text for k in (
            "right-of-use",
            "right of use",
            "lease amort",
        ))
        or bool(re.search(r"\brou\b", account_text))
        or (
            "ifrs 16" in text
            and "lease" in account_text
        )
    )

    # ----------------------------
    # IAS 41 Agriculture
    # Must run before generic inventory, sales, fair-value and PPE rules
    # ----------------------------

    is_income = (
        "income" in sec
        or "revenue" in sec
        or "income" in cat
        or "revenue" in cat
    )

    is_ias41 = (standard or "").strip().upper() == "IAS 41"
    is_ias2 = (standard or "").strip().upper() == "IAS 2"

    # Biological assets
    if is_asset:
        if has_any(
            "biological asset",
            "biological assets",
            "growing crops",
            "growing horticultural crops",
            "growing fruit",
            "livestock - biological assets",
            "livestock biological assets",
            "livestock - mixed farming",
            "dairy herd - biological assets",
            "dairy herd biological assets",
            "poultry flocks - biological assets",
            "poultry flocks biological assets",
            "timber biological assets",
            "aquaculture biological assets",
            "bee colonies - biological assets",
            "bee colonies biological assets",
            "game and wildlife biological assets",
        ):
            if has_any(
                "non-current biological asset",
                "non current biological asset",
                "biological assets - non-current",
                "biological assets non-current",
                "biological assets noncurrent",
            ):
                return "ias41_biological_asset_noncurrent"

            if has_any(
                "growing crop",
                "growing crops",
                "crop farming",
                "crop operations",
            ):
                return "ias41_biological_asset_crops"

            if has_any(
                "dairy herd",
                "dairy animals",
            ):
                return "ias41_biological_asset_dairy"

            if has_any(
                "poultry flock",
                "broiler",
                "layer",
            ):
                return "ias41_biological_asset_poultry"

            if has_any(
                "timber biological",
                "trees and timber",
                "plantation",
                "forestry",
            ):
                return "ias41_biological_asset_forestry"

            if has_any(
                "aquaculture biological",
                "aquaculture stock",
                "fish and other aquatic",
            ):
                return "ias41_biological_asset_aquaculture"

            if has_any(
                "bee colonies",
                "bee colony",
            ):
                return "ias41_biological_asset_beekeeping"

            if has_any(
                "game and wildlife biological",
                "wildlife biological",
            ):
                return "ias41_biological_asset_wildlife"

            if has_any(
                "livestock",
                "animal",
            ):
                return "ias41_biological_asset_livestock"

            return "ias41_biological_asset_current"

        # Agricultural produce transferred to IAS 2 after harvest
        if is_ias2 and has_any(
            "agricultural produce inventory",
            "crop inventory",
            "crop produce inventory",
            "milk and dairy produce inventory",
            "eggs and poultry produce inventory",
            "nursery and horticultural produce inventory",
            "harvested fruit inventory",
            "harvested timber inventory",
            "harvested aquaculture produce inventory",
            "honey and apiary produce inventory",
            "harvested produce",
            "produce inventory",
        ):
            if has_any("milk", "dairy"):
                return "ias41_produce_inventory_dairy"

            if has_any("egg", "poultry"):
                return "ias41_produce_inventory_poultry"

            if has_any("fruit"):
                return "ias41_produce_inventory_fruit"

            if has_any("timber", "forestry"):
                return "ias41_produce_inventory_forestry"

            if has_any("aquaculture", "fish", "aquatic"):
                return "ias41_produce_inventory_aquaculture"

            if has_any("honey", "apiary"):
                return "ias41_produce_inventory_beekeeping"

            if has_any(
                "crop",
                "horticultural",
                "nursery",
            ):
                return "ias41_produce_inventory_crops"

            return "ias41_agricultural_produce_inventory"

        if has_any(
            "agricultural government grant receivable",
            "agriculture government grant receivable",
            "ias 41 grant receivable",
        ):
            return "ias41_government_grant_receivable"

    # IAS 41 fair-value and grant income
    if is_income:
        if has_any(
            "fair value gain on biological assets",
            "biological asset fair value gain",
            "gain on fair value of biological assets",
            "gain from changes in fair value less costs to sell",
        ):
            return "ias41_fair_value_gain"

        if has_any(
            "agricultural government grant income",
            "agriculture government grant income",
            "ias 41 government grant income",
            "agricultural grant income",
        ):
            return "ias41_government_grant_income"

        # Sub-industry produce and biological-asset sales
        if has_any(
            "crop produce sales",
            "mixed farming crop sales",
        ):
            return "ias41_crop_sales"

        if has_any(
            "livestock sales",
            "mixed farming livestock sales",
            "dairy livestock and cull sales",
        ):
            return "ias41_livestock_sales"

        if has_any(
            "milk and dairy produce sales",
        ):
            return "ias41_dairy_produce_sales"

        if has_any(
            "egg sales",
            "poultry and broiler sales",
        ):
            return "ias41_poultry_sales"

        if has_any(
            "horticultural produce sales",
        ):
            return "ias41_horticulture_sales"

        if has_any(
            "fruit sales",
        ):
            return "ias41_fruit_sales"

        if has_any(
            "timber and forestry produce sales",
        ):
            return "ias41_forestry_sales"

        if has_any(
            "aquaculture produce sales",
        ):
            return "ias41_aquaculture_sales"

        if has_any(
            "honey and apiary produce sales",
        ):
            return "ias41_beekeeping_sales"

        if has_any(
            "game and wildlife sales",
            "wildlife produce and agricultural income",
        ):
            return "ias41_wildlife_sales"

        if has_any(
            "agricultural support service revenue",
            "contract harvesting revenue",
        ):
            return "ias41_support_service_revenue"

        if has_any(
            "produce sales",
            "farmgate revenue",
            "agricultural produce sales",
        ):
            return "ias41_agricultural_sales"

    # IAS 41 losses and direct agricultural costs
    if is_expense or "adjustment" in sec:
        if has_any(
            "fair value loss on biological assets",
            "biological asset fair value loss",
            "loss on fair value of biological assets",
            "loss from changes in fair value less costs to sell",
        ):
            return "ias41_fair_value_loss"

        if has_any(
            "costs to sell biological assets",
            "cost to sell biological assets",
            "costs to sell agricultural produce",
            "incremental costs to sell",
        ):
            return "ias41_costs_to_sell"

        if has_any(
            "mortality and biological loss",
            "mortality loss",
            "biological loss",
            "livestock mortality",
            "poultry mortality",
            "aquaculture mortality",
        ):
            return "ias41_mortality_loss"

        if has_any(
            "harvest revaluation",
            "ias 41 valuation and harvest adjustment",
            "biological asset valuation adjustment",
        ):
            return "ias41_valuation_adjustment"

        # Crop farming
        if has_any(
            "seeds and planting materials",
            "mixed farming crop inputs",
            "horticultural seeds and seedlings",
            "orchard inputs",
        ):
            return "ias41_seed_planting_cost"

        if has_any(
            "fertiliser and soil treatments",
            "growing media and fertiliser",
            "orchard fertiliser and soil treatments",
            "fertilizer expense",
            "agricultural inputs expense",
        ):
            return "ias41_fertiliser_input_cost"

        if has_any(
            "crop protection chemicals",
            "horticultural crop protection",
            "orchard pest and disease control",
        ):
            return "ias41_crop_protection_cost"

        if has_any(
            "crop irrigation and water costs",
            "greenhouse and irrigation costs",
            "orchard irrigation costs",
        ):
            return "ias41_irrigation_cost"

        # Livestock, dairy, poultry, wildlife and aquaculture
        if has_any(
            "livestock feed",
            "mixed farming animal feed",
            "dairy feed and supplements",
            "poultry feed",
            "aquaculture feed",
            "bee feed and colony treatments",
            "wildlife feed and supplements",
        ):
            return "ias41_feed_cost"

        if has_any(
            "livestock breeding costs",
            "dairy veterinary and breeding costs",
            "mixed farming veterinary and breeding costs",
            "colony replacement and queen costs",
        ):
            return "ias41_breeding_cost"

        if has_any(
            "livestock veterinary and medicine costs",
            "poultry vaccination and veterinary costs",
            "aquaculture disease control",
            "wildlife veterinary and conservation costs",
            "veterinary costs",
        ):
            return "ias41_veterinary_health_cost"

        if has_any(
            "livestock transport and handling",
            "wildlife capture and relocation costs",
        ):
            return "ias41_biological_asset_handling_cost"

        # Dairy and poultry
        if has_any(
            "milking and dairy consumables",
        ):
            return "ias41_dairy_production_cost"

        if has_any(
            "poultry bedding and consumables",
        ):
            return "ias41_poultry_production_cost"

        # Forestry
        if has_any(
            "plantation establishment costs",
        ):
            return "ias41_plantation_establishment_cost"

        if has_any(
            "silviculture and plantation maintenance",
        ):
            return "ias41_silviculture_cost"

        if has_any(
            "forestry fire and pest control",
        ):
            return "ias41_forestry_protection_cost"

        if has_any(
            "timber harvesting and extraction costs",
        ):
            return "ias41_harvesting_cost"

        # Aquaculture
        if has_any(
            "water treatment and testing",
        ):
            return "ias41_aquaculture_water_cost"

        if has_any(
            "hatchery and stocking costs",
        ):
            return "ias41_hatchery_stocking_cost"

        # Beekeeping
        if has_any(
            "hive maintenance and apiary supplies",
        ):
            return "ias41_apiary_operating_cost"

        # Agricultural support services
        if has_any(
            "agricultural service consumables",
        ):
            return "ias41_support_consumables_cost"

        if has_any(
            "agricultural machinery operating costs",
        ):
            return "ias41_machinery_operating_cost"

        if has_any(
            "agricultural contract labour",
        ):
            return "ias41_contract_labour_cost"

        if has_any(
            "subcontracted agricultural services",
        ):
            return "ias41_subcontracted_service_cost"
        
    # --- AR / cash / bank / VAT ---
    if any(k in text for k in ("accounts receivable", "trade receivable", "debtors")):
        return "ar"

    # Cash & Bank / bank account control ONLY
    if (
        "cash & bank" in text
        or "cash and bank" in text
        or "cash equivalents" in text
        or "money held in bank accounts" in text
        or "bank accounts and petty cash" in text
    ):
        return "cash_bank"

    # Petty cash / cash account
    if "petty cash" in text:
        return "cash"

    # Do NOT classify bank charges as bank control
    if "bank charges" in text or "bank fees" in text:
        return ""

    if "vat receivable" in text or "refund due" in text:
        return "vat_receivable"

    if "vat payable" in text and "output" not in text:
        return "vat_payable"

    if "output vat" in text or "vat output" in text:
        return "vat_output"

    if "input vat" in text or "vat input" in text:
        return "vat_input"

    # ----------------------------
    # Inventory / WIP / Job costing roles
    # ----------------------------

    inventory_negative_terms = (
        "write-down", "writedown", "write down",
        "obsolescence", "obsolete", "allowance",
        "shrinkage", "loss", "adjustment",
        "depreciation", "amortization", "amortisation",
    )

    is_inventory_asset = (
        is_asset
        and not any(x in text for x in inventory_negative_terms)
        and has_any(
            "inventory",
            "inventories",
            "stock",
            "stockpile",
            "stockpiles",
            "spare parts",
            "spares",
            "consumables",
            "raw materials",
            "finished goods",
            "vehicle inventory",
            "parts inventory",
            "medicine inventory",
            "medical supplies",
            "fuel inventory",
            "uniforms",
            "protective gear",
            "textbook inventory",
            "stationery",
            "crop inventory",
            "produce inventory",
            "agricultural produce inventory",
            "harvested fruit inventory",
            "harvested timber inventory",
            "aquaculture produce inventory",
            "honey and apiary produce inventory",
            "milk and dairy produce inventory",
            "eggs and poultry produce inventory",
            "ore stockpiles",
            "refined metal inventory",
            "food inventory",
            "beverage inventory",
            "bar inventory",
            "catering inventory",
            "kitchen stock",
            "restaurant inventory",
            "ingredients",
            "ingredient inventory",
            "food supplies",
            "beverages",
            "drinks inventory",
        )
    )

    if is_inventory_asset:
        # --------------------------------------------------------------
        # Manufacturing / production WIP
        # --------------------------------------------------------------
        if has_any(
            "manufacturing wip",
            "manufacturing work in progress",
            "manufacturing work-in-progress",
            "production wip",
            "production work in progress",
            "production work-in-progress",
            "factory work in progress",
            "factory work-in-progress",
        ):
            return "manufacturing_wip"
        
        if has_any(
            "project work-in-progress",
            "project work in progress",
            "contract work in progress",
            "engineering projects",
            "unbilled time and costs",
        ):
            return "project_wip"

        if has_any("raw materials", "material inventory"):
            return "inventory_raw_materials"

        if has_any("finished goods"):
            return "inventory_finished_goods"

        if has_any("vehicle inventory"):
            return "inventory_vehicle"

        if has_any("parts inventory", "spare parts", "spares", "consumables"):
            return "inventory_spares_consumables"

        if has_any("medicine inventory", "medical supplies", "pharmaceuticals"):
            return "inventory_medical"

        if has_any("fuel inventory"):
            return "inventory_fuel"

        if has_any("uniforms", "protective gear"):
            return "inventory_uniforms"

        if has_any("textbook", "stationery", "books"):
            return "inventory_books_stationery"

        if has_any("crop inventory", "produce inventory", "harvested produce"):
            return "inventory_agriculture"

        if has_any("ore stockpiles", "concentrate", "refined metal"):
            return "inventory_mining"
        
        if has_any("food inventory", "ingredient inventory", "ingredients", "food supplies", "kitchen stock", "restaurant inventory"):
            return "inventory_food"

        if has_any("beverage inventory", "bar inventory", "beverages", "drinks inventory"):
            return "inventory_beverage"

        if has_any("catering inventory"):
            return "inventory_catering"

        return "inventory"

    # ----------------------------
    # Direct cost / COGS roles
    # ----------------------------
    if is_expense:
        if has_any(
            "direct labour",
            "direct labor",
            "production labour",
            "production labor",
            "direct production wages",
            "production line wages",
        ):
            return "direct_labour_cost"

        if has_any(
            "direct subcontractor",
            "direct subcontractor cost",
            "production subcontractor",
            "manufacturing subcontractor",
            "subcontracted production",
            "subcontracted manufacturing",
        ):
            return "direct_subcontractor_cost"
        
        if has_any(
            "direct materials",
            "material purchases",
            "materials consumed",
            "paint & panel materials",
            "essential medication expense",
            "learning materials expense",
            "uniforms & protective gear expense",
        ):
            return "direct_materials_cost"

        if any(term in account_text for term in (
            "cost of sales",
            "cost of goods sold",
            "cogs",
            "stock purchases",
        )):
            return "cogs"

        if has_any("subcontractor", "subcontractor payments", "direct subcontractor"):
            return "direct_subcontractor_cost"

        if has_any("food cost", "cost of food sales", "cost of meals", "restaurant food cost"):
            return "cogs_food"

        if has_any("beverage cost", "cost of bar sales", "cost of beverages", "bar cost of sales"):
            return "cogs_beverage"

        if has_any("cost of catering", "catering cost", "cost of catering & events", "food supplies and catering cogs"):
            return "cogs_catering"

        if has_any("cost of merchandise sold", "merchandise cost of sales"):
            return "cogs_merchandise"

    # ----------------------------
    # Payroll and IAS 19 roles
    # ----------------------------

    if is_expense:
        if has_any(
            "leave pay expense",
            "leave expense",
            "annual leave expense",
            "leave provision expense",
            "compensated absence expense",
        ):
            return "payroll_leave_expense"

        if has_any(
            "bonus expense",
            "bonuses expense",
            "staff bonus",
            "employee bonus",
            "profit-sharing expense",
            "profit sharing expense",
        ):
            return "payroll_bonus_expense"

        if has_any(
            "defined benefit expense",
            "defined-benefit expense",
            "defined benefit service cost",
            "employee benefit service cost",
            "pension service cost",
            "net defined benefit interest",
        ):
            return "payroll_defined_benefit_expense"

        if has_any(
            "other long-term employee benefit expense",
            "other long term employee benefit expense",
            "long-service award expense",
            "long service award expense",
            "jubilee award expense",
            "long-term disability benefit expense",
            "deferred bonus expense",
        ):
            return "payroll_long_term_benefit_expense"

        if has_any(
            "termination benefit expense",
            "termination benefits expense",
            "retrenchment expense",
            "severance expense",
            "early retirement expense",
        ):
            return "payroll_termination_benefit_expense"

        if has_any(
            "employer uif",
            "uif expense",
            "uif contribution expense",
        ):
            return "payroll_uif_expense"
    
        if has_any(
            "employer contribution",
            "employer pension",
            "employer provident",
            "employer medical",
            "payroll contributions expense",
            "defined contribution expense",
            "defined-contribution expense",
            "employee benefits expense",
        ):
            return "payroll_employer_contribution_expense"

        if has_any(
            "salaries & wages",
            "salaries and wages",
            "salary expense",
            "salaries expense",
            "wages expense",
            "payroll expense",
            "basic salary",
            "staff costs",
            "employee costs",
        ):
            return "payroll_salary_expense"

        if has_any(
            "commission expense",
            "sales commission",
            "employee commission",
        ):
            return "payroll_commission_expense"

    if is_asset and has_any(
        "employee salary advances receivable",
        "salary advances receivable",
        "salary advance receivable",
        "employee advances receivable",
        "employee advance receivable",
    ):
        return "employee_salary_advance_receivable"

    if is_asset and has_any(
        "employee salary advances receivable",
        "salary advances receivable",
        "salary advance receivable",
        "employee advances receivable",
        "employee advance receivable",
    ):
        return "employee_salary_advance_receivable"

    if is_liability:
        if has_any(
            "uif payable",
            "uif liability",
            "unemployment insurance payable",
            "unemployment insurance fund payable",
        ):
            return "payroll_uif_payable"

        if has_any(
            "leave pay provision",
            "leave provision",
            "annual leave provision",
            "leave liability",
            "compensated absence liability",
            "accrued leave",
        ):
            return "payroll_leave_provision"

        if has_any(
            "provision for bonuses",
            "bonus provision",
            "accrued bonus",
            "bonuses payable",
            "profit-sharing payable",
            "profit sharing payable",
        ):
            return "payroll_bonus_payable"

        if has_any(
            "defined contribution payable",
            "defined-contribution payable",
            "pension payable",
            "provident payable",
            "retirement fund payable",
            "retirement contribution payable",
        ):
            return "payroll_defined_contribution_payable"

        if has_any(
            "defined benefit obligation",
            "defined-benefit obligation",
            "defined benefit liability",
            "defined-benefit liability",
            "net defined benefit liability",
            "post-employment benefit liability",
            "post employment benefit liability",
        ):
            return "payroll_defined_benefit_liability"

        if has_any(
            "other long-term employee benefit liability",
            "other long term employee benefit liability",
            "long-service award provision",
            "long service award provision",
            "jubilee award provision",
            "deferred bonus liability",
        ):
            return "payroll_long_term_benefit_liability"

        if has_any(
            "termination benefit liability",
            "termination benefits payable",
            "retrenchment provision",
            "severance payable",
            "severance provision",
        ):
            return "payroll_termination_benefit_liability"

        if has_any(
            "paye",
            "pay as you earn",
            "paye withholding tax payable",
            "employee tax payable",
            "payroll tax payable",
        ):
            return "payroll_paye_payable"

        if has_any(
            "net salary payable",
            "net salaries payable",
            "wages payable",
            "salaries payable",
            "payroll payable",
        ):
            return "payroll_net_salary_payable"

        if has_any(
            "medical aid payable",
            "medical payable",
            "medical scheme payable",
        ):
            return "payroll_medical_aid_payable"

    if has_any(
        "payroll deductions payable",
        "employee deductions payable",
        "union fees payable",
        "employee loan deduction payable",
    ):
        return "payroll_other_deductions_payable"

    if is_asset and has_any(
        "defined benefit plan asset",
        "defined-benefit plan asset",
        "net defined benefit asset",
        "post-employment benefit asset",
        "post employment benefit asset",
    ):
        return "payroll_defined_benefit_asset"

    if "equity" in sec and has_any(
        "defined benefit remeasurement reserve",
        "defined-benefit remeasurement reserve",
        "employee benefit remeasurement reserve",
        "actuarial gain loss reserve",
        "actuarial gains and losses reserve",
        "ias 19 remeasurement reserve",
    ):
        return "payroll_defined_benefit_oci"
    # ----------------------------
    # IFRS 16 lessor accounting
    # Must run before generic accrual/deferral rules
    # ----------------------------

    if is_asset:
        if has_any(
            "lease receivable - current",
            "lease receivable current",
            "current lease receivable",
            "current portion of the net investment in finance leases",
            "net investment current",
            "current net investment in lease",
        ):
            return "lessor_net_investment_current"

        if has_any(
            "lease receivable - non-current",
            "lease receivable - non current",
            "lease receivable non-current",
            "lease receivable noncurrent",
            "non-current lease receivable",
            "noncurrent lease receivable",
            "non-current portion of the net investment in finance leases",
            "net investment non-current",
            "net investment noncurrent",
        ):
            return "lessor_net_investment_noncurrent"

        if has_any(
            "accrued lease income",
            "accrued rental asset",
            "operating lease accrued rent",
            "accrued rent receivable",
        ):
            return "lessor_accrued_rental"

        if has_any(
            "lease initial direct costs",
            "deferred initial direct cost",
            "deferred lease direct cost",
            "lessor initial direct cost asset",
            "initial direct costs incurred by a lessor",
        ):
            return "lessor_initial_direct_cost_asset"

    if is_liability:
        if has_any(
            "lease income received in advance",
            "deferred rental liability",
            "deferred lease income",
            "operating lease deferred rent",
            "rent received in advance",
        ):
            return "lessor_deferred_rental"

        # Non-current refundable lease security deposits received.
        if (
            has_any(
                "refundable lease deposits - non-current",
                "refundable lease deposits - non current",
                "non-current refundable lease deposits",
                "non current refundable lease deposits",
                "refundable lease security deposits - non-current",
                "refundable lease security deposits - non current",
                "refundable lease security deposits non-current",
                "non-current refundable lease security deposits",
                "non current refundable lease security deposits",
            )
            or (
                has_any(
                    "lease security deposit",
                    "refundable lease deposit",
                    "refundable security deposits received from lessees",
                    "rental security deposit",
                    "tenant deposit liability",
                )
                and (
                    "non-current" in cat
                    or "non current" in cat
                )
            )
        ):
            return "ifrs16_lessor_security_deposit_noncurrent"

        # Current refundable lease security deposits received.
        if has_any(
            "refundable lease deposits - current",
            "current refundable lease deposits",
            "refundable lease security deposits - current",
            "refundable lease security deposits current",
            "current refundable lease security deposits",
            "lease security deposit",
            "refundable lease deposit",
            "refundable security deposits received from lessees",
            "rental security deposit",
            "tenant deposit liability",
        ):
            return "ifrs16_lessor_security_deposit_current"

        # Fallback when the account name does not explicitly state classification.
        if has_any(
            "lease security deposit",
            "refundable lease deposit",
            "rental security deposit",
            "tenant deposit liability",
        ):
            if "non-current" in cat or "non current" in cat:
                return "ifrs16_lessor_security_deposit_noncurrent"

            return "ifrs16_lessor_security_deposit_current"
    # ------------------------------------------------------------
    # LESSOR SECURITY DEPOSIT -- BRANCH-SPECIFIC ROLES
    #
    # Three roles paired with the three treatment branches
    # resolved by preview_security_deposit_terms in
    # lessor_lease_engine.py:
    #
    #   Branch 1: tenant_beneficial_statutory
    #     -> interest_payable_to_tenant  (liability)
    #        Interest accruing to the lessee under RHA s4B or
    #        any other statutory/contractual tenant-beneficial
    #        regime. Day 1 credits this account when interest
    #        is recognised; settlement debits it together with
    #        the deposit liability.
    #
    #   Branch 2: contractual_interest_bearing
    #     -> lessor_security_deposit_finance_cost  (expense)
    #        Effective-interest accretion of the deposit
    #        liability over the lease term. Recognised
    #        periodically; the Day 1 entry does NOT touch this
    #        account.
    #
    #   Branch 3: interest_free_refundable
    #     -> lessor_deferred_security_deposit_credit  (liability)
    #        Deferred credit for the cash-vs-PV difference,
    #        releasable to lease income over the lease term.
    #        Used ONLY after an accountant has classified the
    #        difference as a deferred credit. The role is
    #        declared here so the COA can carry it explicitly;
    #        the classifier assigns it from text only when the
    #        account name unambiguously identifies it as such.
    # ------------------------------------------------------------

    # --- Branch 1: interest payable to tenant (liability) ---
    if is_liability and has_any(
        "interest payable to tenant",
        "interest payable to lessee",
        "tenant interest payable",
        "lessee interest payable",
        "accrued interest payable to tenant",
        "accrued interest payable to lessee",
        "security deposit interest payable to tenant",
        "security deposit interest payable to lessee",
    ):
        return "interest_payable_to_tenant"

    # --- Branch 2: deposit finance cost (expense) ---
    if is_expense and has_any(
        "security deposit finance cost",
        "security deposit interest expense",
        "deposit accretion expense",
        "interest expense on refundable deposit",
        "finance cost on security deposit",
        "interest accretion on refundable deposit",
    ):
        return "lessor_security_deposit_finance_cost"

    # --- Branch 3: deferred security deposit credit (liability) ---
    #
    # The classifier assigns this role ONLY when the account
    # name unambiguously identifies it as a deferred credit for
    # the deposit discount difference. The journal builder
    # never auto-posts to it; the accountant must explicitly
    # classify the difference as a deferred credit first.
    if is_liability and has_any(
        "deferred lease-related credit",
        "deferred lease related credit",
        "deferred security deposit credit",
        "deferred deposit credit",
        "deferred lease deposit credit",
        "security deposit deferred credit",
        "deferred lease consideration credit",
    ):
        return "lessor_deferred_security_deposit_credit"

    # ------------------------------------------------------------
    # LESSOR SECURITY DEPOSIT DISCOUNTING -- REMOVED
    # ------------------------------------------------------------
    #
    # The role `lessor_security_deposit_discount_gain` must NOT be
    # inferred from text. Whether the difference between cash
    # received and the present value of a refundable, interest-free
    # deposit is a Day-1 gain to the lessor depends on the legal
    # nature of the deposit, not on the account name:
    #
    #   1. Tenant-beneficial statutory deposit
    #      (e.g. South African residential deposit under the Rental
    #      Housing Act 50 of 1999 s4B): the deposit and accrued
    #      interest belong to the tenant. No discounting gain is
    #      recognised; interest accrues as a payable to the tenant.
    #
    #   2. Contractual interest-bearing deposit: the liability is
    #      measured on the contractual cash flows; interest
    #      accretes as a finance cost.
    #
    #   3. Interest-free refundable deposit: the liability is
    #      fair-valued under IFRS 9, and the cash-versus-PV
    #      difference is classified by substance (lease
    #      consideration, financing, or deferred credit). It is
    #      NEVER auto-posted to a lessor gain.
    #
    # Classification of the deposit requires the following six
    # metadata fields, captured on the lease -- not inferable from
    # the COA row:
    #     - asset_type           (residential | commercial | movable)
    #     - jurisdiction         (e.g. South Africa)
    #     - refundability        (refundable | non_refundable | partial)
    #     - interest_requirement (statutory | contractual | none)
    #     - interest_beneficiary (lessee | lessor)
    #     - repayment_date_and_permitted_deductions
    #
    # If an accountant explicitly sets
    # `role = 'lessor_security_deposit_discount_gain'` on a COA row
    # (manual override), that role is preserved by `_resolve_role`
    # -- but this classifier will never assign it automatically.
    # ------------------------------------------------------------

    # IFRS 16 disposal gain account
    # Only classify this account when its COA standard is IFRS 16.
    if (
        is_income
        and (standard or "").strip().upper() == "IFRS 16"
        and has_any("gain on disposal of assets")
    ):
        return "lessor_disposal_gain"
    
    if (
        "income" in sec
        or "revenue" in sec
        or "income" in cat
        or "revenue" in cat
    ):
        if has_any(
            "finance lease interest income",
            "finance lease income",
            "lessor finance income",
            "finance income on lease",
            "lease interest income",
            "finance income recognised on the net investment",
        ):
            return "lessor_finance_income"

        if has_any(
            "operating lease income",
            "lessor lease income",
            "rental income - leases",
            "lease rental income",
        ):
            return "lessor_lease_income"

        if has_any(
            "gain on finance lease commencement",
            "gain on lessor lease",
            "gain on lease disposal",
            "gain arising on disposal or finance lease commencement",
        ):
            return "lessor_disposal_gain"

    if is_expense:
        if has_any(
            "initial direct cost amortisation",
            "initial direct cost amortization",
            "lessor initial direct cost expense",
            "operating lease direct cost expense",
            "lease origination cost expense",
            "periodic recognition of lessor initial direct costs",
        ):
            return "lessor_initial_direct_cost_expense"

        if has_any(
            "loss on finance lease commencement",
            "loss on lessor lease",
            "loss on lease disposal",
        ):
            return "lessor_disposal_loss"
        
    # ----------------------------
    # Accruals & Deferrals
    # ----------------------------
    # Guard: asset-side customer deposit clearing must not become deferred income
    if is_asset and has_any(
        "customer deposits",
        "customer deposit",
        "receivable clearing",
        "customer deposits receivable clearing",
    ):
        return ""
    
    # Prepaid / deferred expense assets
    if is_asset:
        if has_any(
            "prepaid expense",
            "prepaid expenses",
            "prepayment",
            "prepayments",
            "prepaid insurance",
            "prepaid rent",
            "prepaid rental",
            "prepaid licence",
            "prepaid license",
            "prepaid subscription",
            "prepaid software",
            "prepaid project costs",
            "supplier advances",
            "vendor prepayment",
            "vendor prepayments",
            "advance to supplier",
            "advances to suppliers",
        ):
            return "prepaid_expense"

        if has_any(
            "deferred expense",
            "deferred expenses",
            "deferred cost",
            "deferred costs",
            "deferred contract cost",
            "deferred project cost",
            "deferred commission cost",
        ):
            return "deferred_expense"

        if has_any(
            "accrued income",
            "accrued revenue",
            "income accrued",
            "revenue accrued",
            "income receivable",
            "revenue receivable",
        ):
            return "accrued_income"

    # Deferred income / income received in advance
    if is_liability:
        if has_any(
            "deferred income",
            "deferred revenue",
            "contract liability",
            "unearned income",
            "unearned revenue",
            "income received in advance",
            "revenue received in advance",
            "fees received in advance",
            "subscriptions received in advance",
            "membership fees received in advance",
            "rent received in advance",
            "rental income received in advance",
            "service contracts received in advance",
            "course fees received in advance",
            "school fees received in advance",
            "customer advances",
            "customer deposits",
            "client deposits",
            "function deposits",
        ):
            return "deferred_income"

        if has_any(
            "accrued expense",
            "accrued expenses",
            "accruals",
            "expense accrued",
            "expenses accrued",
            "accrued utilities",
            "accrued wages",
            "accrued salaries",
            "accrued labour",
            "accrued maintenance",
            "accrued commission",
        ):
            return "accrued_expense"

    # Recognition expense roles
    if is_expense:
        if has_any("insurance expense", "insurance premiums", "fleet insurance", "professional indemnity insurance"):
            return "insurance_expense"

        if has_any("software subscription", "software tools", "software licenses", "software licences", "license fees", "licence fees"):
            return "software_subscription_expense"

        if has_any("professional subscriptions", "subscriptions expense", "membership subscription expense"):
            return "professional_subscription_expense"

        if has_any("repairs & maintenance", "repairs and maintenance", "maintenance expense", "cleaning & office maintenance"):
            return "maintenance_expense"

        if has_any("rent expense", "rental expense", "office rent", "premises rent"):
            return "rent_expense"

    # Recognition income roles
    if "income" in sec or "revenue" in sec or "income" in cat or "revenue" in cat:
        if has_any("rent income", "rental income", "facility rental income", "chair / booth rental income"):
            return "rent_income"

        if has_any("subscription revenue", "subscription income", "membership subscriptions"):
            return "subscription_income"

        if has_any("maintenance contract revenue", "maintenance revenue", "service contract revenue"):
            return "maintenance_income"

        if has_any("license sales", "licence sales", "license revenue", "licence revenue"):
            return "licence_income"

    # ----------------------------
    # POS / inventory cost of sales
    # ----------------------------
    # Only classify an account as inventory COGS when its actual
    # name or description identifies it as a cost-of-sales account.
    # Never use generic COA section/category labels for this role.
    if any(term in account_text for term in (
        "cost of goods sold",
        "cost of sales",
        "inventory cost of sales",
        "inventory cost",
        "merchandise cost of sales",
        "merchandise cost",
        "goods sold",
        "cogs",
    )):
        return "inventory_cost_of_sales"
    # ----------------------------
    # IFRS 15 / contract revenue
    # ----------------------------
    if has_any(
        "contract income",
        "contract revenue",
        "service income",
        "revenue recognized from contracts",
        "revenue recognition - ifrs 15",
        "revenue recognition ifrs 15",
        "e&m contract income",
        "residential contract income",
        "postpaid contract revenue",
        "revenue from contracts with customers",
        "ifrs 15 revenue",
        "ifrs15 revenue",
        "customer contract revenue",
        "service contract revenue",
        "project revenue",
        "construction contract revenue",
        "consulting contract revenue",
        "performance obligation revenue",
        "revenue from performance obligations",
    ):
        return "CONTRACT_REVENUE"
    
    # ----------------------------
    # POS / ordinary sales revenue
    # ----------------------------
    if (
        "income" in sec
        or "revenue" in sec
        or "income" in cat
        or "revenue" in cat
    ):
        if has_any(
            "sales revenue",
            "sale revenue",
            "retail sales",
            "retail revenue",
            "product sales",
            "goods sales",
            "merchandise sales",
            "parts sales",
            "vehicle sales revenue",
            "food sales",
            "beverage sales",
            "bar sales",
            "restaurant sales",
            "pos sales",
        ) and not has_any(
            "return",
            "discount",
            "rebate",
            "allowance",
            "commission",
            "interest",
            "lease",
            "rental",
        ):
            return "sales"
        
    # ----------------------------
    # IFRS 15 / contract liability
    # ----------------------------
    if is_liability and has_any(
        "deferred revenue",
        "deferred income",
        "contract liability",
        "unearned revenue",
        "customer advances",
        "advance from customer",
        "mobilisation advance",
        "mobilization advance",
        "revenue received but not yet earned",
        "income received in advance",
        "progress payment received in advance",
        "payments received in advance",
        "advance consideration",
        "customer advance",
        "customer deposit",
        "client deposit",
        "contract deposit",
        "deposit received",
        "deferred contract revenue",
        "contract deferred income",
        "billings in excess of revenue",
        "billings in excess of costs",
    ):
        return "CONTRACT_LIABILITY"
    # ----------------------------
    # IFRS 15 / contract asset
    # ----------------------------
    if has_any(
        "contract asset",
        "contract assets",
        "unbilled revenue",
        "unbilled income",
        "accrued contract income",
        "accrued project revenue",
        "accrued consulting revenue",
        "contract assets - postpaid",
        "postpaid contract revenue",
        "revenue earned not yet billed",
        "amounts due from customer",
        "amount due from customer",
        "conditional right to consideration",
        "right to consideration",
        "revenue asset",
        "work certified not billed",
        "work performed not billed",
        "wip receivable",
        "contract work in progress",
        "construction contract asset",
    ):
        return "CONTRACT_ASSET"

    # ----------------------------
    # POS / Sales contra revenue roles
    # ----------------------------
    if (
        "income" in sec
        or "revenue" in sec
        or "income" in cat
        or "revenue" in cat
        or "profit or loss" in sec
    ):
        if has_any(
            "sales returns",
            "sale returns",
            "returns and allowances",
            "sales allowances",
            "customer returns",
            "returned goods"
        ):
            return "sales_returns"

        if has_any(
            "sales discounts",
            "sale discounts",
            "discount allowed",
            "discounts allowed",
            "customer discounts",
            "pos discounts",
            "trade discounts"
        ):
            return "sales_discounts"
    # ----------------------------
    # IFRS 15 / contract revenue
    # ----------------------------
    # --- IFRS 15 fallback (industry revenue accounts) ---
    if (
        (standard or "").strip().upper() == "IFRS 15"
        and (
            "income" in sec
            or "revenue" in sec
            or "income" in cat
            or "revenue" in cat
        )
        and not has_any(
            "discount", "rebate", "returns", "allowance",
            "adjustment", "recovery", "grant", "subsidy",
            "commission income", "interest", "foreign exchange"
        )
    ):
        return "contract_revenue"

    # ----------------------------
    # IAS 36 impairment roles
    # ----------------------------

    if is_expense and has_any(
        "impairment loss - ppe",
        "ppe impairment loss",
        "asset impairment loss",
        "impairment loss on assets",
        "impairment expense",
        "loss on impairment",
    ):
        return "impairment_loss_ppe"

    if is_asset and has_any(
        "accumulated impairment - ppe",
        "accumulated impairment ppe",
        "accumulated impairment on assets",
        "asset impairment allowance",
    ):
        return "accumulated_impairment_ppe"

    if (
        "income" in sec
        or "revenue" in sec
        or "other income" in sec
    ) and has_any(
        "impairment reversal",
        "reversal of impairment",
        "impairment reversal income",
    ):
        return "impairment_reversal_income"
    # ----------------------------
    # IFRS 9 / Financial Instruments
    # ----------------------------

    # ============================================================
    # LOAN / BORROWING SUBLEDGER ROLES
    #
    # IMPORTANT:
    # These MUST run before generic IFRS 9 financial-liability and
    # interest-expense rules.
    #
    # The loan subledger requires distinct posting roles for:
    #   - current loan liability
    #   - non-current loan liability
    #   - accrued loan interest
    #   - loan interest expense
    #   - loan fees expense
    #   - deferred loan fees / transaction costs
    # ============================================================

    if is_liability:
        # --------------------------------------------------------
        # Current loan liability
        # --------------------------------------------------------
        if has_any(
            "loan payable - current",
            "loan payable current",
            "current loan payable",
            "current portion of loan",
            "current portion of loans",
            "short-term portion of loans",
            "short term portion of loans",
            "short-term loan payable",
            "short term loan payable",
        ):
            return "loan_payable_current"

        # --------------------------------------------------------
        # Non-current loan liability
        # --------------------------------------------------------
        if has_any(
            "loan payable - non-current",
            "loan payable - non current",
            "loan payable non-current",
            "loan payable non current",
            "loan payable noncurrent",
            "non-current loan payable",
            "non current loan payable",
            "noncurrent loan payable",
            "long-term borrowings",
            "long term borrowings",
            "long-term loan payable",
            "long term loan payable",
        ):
            return "loan_payable_noncurrent"

        # --------------------------------------------------------
        # Loan interest accrual
        #
        # Keep this separate from generic accrued expenses.
        # --------------------------------------------------------
        if has_any(
            "accrued interest",
            "interest payable",
            "accrued interest payable",
            "accrued loan interest",
            "loan interest payable",
            "loan interest accrued",
            "interest accrued on loans",
            "accrued borrowing interest",
        ):
            return "loan_accrued_interest"

    if is_expense:
        # --------------------------------------------------------
        # Lease interest MUST remain separate from loan interest.
        # --------------------------------------------------------
        if has_any(
            "lease interest",
            "interest on lease",
            "lease finance cost",
            "finance cost on lease",
        ):
            return "lease_interest_expense"

        # --------------------------------------------------------
        # Loan / borrowing interest expense
        # --------------------------------------------------------
        if has_any(
            "loan interest expense",
            "interest expense - loans",
            "interest expense - loan",
            "interest expense - loans & overdraft",
            "interest expense - loans and overdraft",
            "interest expense - deposits & borrowings",
            "interest expense - deposits and borrowings",
            "interest paid on loans",
            "interest paid on loans/overdrafts",
            "loan interest",
            "interest on loan",
            "interest on loans",
            "overdraft interest",
        ):
            if not has_any(
                "lease",
                "lease liability",
            ):
                return "loan_interest_expense"

        # --------------------------------------------------------
        # Loan fees
        # --------------------------------------------------------
        if has_any(
            "loan fee expense",
            "loan fees expense",
            "facility fee",
            "facility fees",
            "arrangement fee",
            "arrangement fees",
            "bank facility fee",
            "borrowing facility fee",
            "loan transaction fee expense",
        ):
            return "loan_fees_expense"

    if is_asset:
        # --------------------------------------------------------
        # Deferred loan transaction costs
        # --------------------------------------------------------
        if has_any(
            "deferred loan cost",
            "deferred loan costs",
            "deferred finance cost",
            "deferred finance costs",
            "loan transaction cost",
            "loan transaction costs",
            "debt issue cost",
            "debt issue costs",
            "borrowing cost asset",
            "deferred borrowing costs",
        ):
            return "loan_fees_asset"

    # ============================================================
    # GENERAL IFRS 9 RULES
    #
    # These intentionally come AFTER specialised loan roles.
    # ============================================================

    # ------------------------------------------------------------
    # ECL / impairment expense
    # ------------------------------------------------------------
    if is_expense or "adjustment" in sec or "other adjustments" in sec:
        if has_any(
            "expected credit loss",
            "ecl",
            "credit loss",
            "impairment - client receivables",
            "impairment - trade receivables",
            "bad debts & impairment",
            "bad debt expense",
            "doubtful debts expense",
        ):
            return "ifrs9_ecl_impairment_loss"

        if has_any(
            "bad debt write-off",
            "bad debts written off",
            "write off receivable",
            "write-off receivable",
        ):
            return "ifrs9_bad_debt_writeoff"

        if has_any(
            "fair value adjustment",
            "fair value gain",
            "fair value loss",
            "fair value movement",
            "trading book",
        ):
            return "ifrs9_fair_value_gain_loss_fvpl"

        if has_any(
            "modification gain",
            "financial instrument modification gain",
            "loan modification gain",
        ):
            return "ifrs9_modification_gain"

        if has_any(
            "modification loss",
            "financial instrument modification loss",
            "loan modification loss",
        ):
            return "ifrs9_modification_loss"

        if has_any(
            "derecognition gain",
            "financial instrument derecognition gain",
            "gain on derecognition",
        ):
            return "ifrs9_derecognition_gain"

        if has_any(
            "derecognition loss",
            "financial instrument derecognition loss",
            "loss on derecognition",
        ):
            return "ifrs9_derecognition_loss"

    # ------------------------------------------------------------
    # ECL allowance / financial assets
    # ------------------------------------------------------------
    if is_asset:
        if has_any(
            "allowance for doubtful debts",
            "allowance for expected credit losses",
            "allowance for ecl",
            "loss allowance",
            "impairment allowance",
            "allowance for impairment",
        ):
            return "ifrs9_ecl_allowance_trade_receivables"

        if has_any(
            "financial asset at amortised cost",
            "financial assets at amortised cost",
            "loans receivable",
            "note receivable",
            "notes receivable",
            "staff loan",
            "director loan receivable",
            "investment securities - amortised cost",
        ):
            return "ifrs9_financial_asset_amortised_cost"

        if has_any(
            "investment securities - fvoci",
            "financial asset at fvoci",
            "financial assets at fvoci",
            "fvoci investment",
        ):
            return "ifrs9_financial_asset_fvoci"

        if has_any(
            "financial asset at fvpl",
            "financial assets at fvpl",
            "trading investment",
            "trading securities",
        ):
            return "ifrs9_financial_asset_fvpl"

    # ------------------------------------------------------------
    # IFRS 9 interest income
    # ------------------------------------------------------------
    if (
        "income" in sec
        or "income" in cat
        or "other income" in sec
    ):
        if has_any(
            "interest income",
            "interest income - loans",
            "interest income - loans & advances",
            "interest income - investment securities",
        ):
            return "ifrs9_interest_income_amortised_cost"

    # ------------------------------------------------------------
    # Generic IFRS 9 interest expense
    #
    # Specialised loan and lease interest has already been caught
    # above. This is only the generic fallback.
    # ------------------------------------------------------------
    if is_expense:
        if has_any(
            "interest expense",
            "finance cost",
            "finance costs",
            "borrowing interest",
        ):
            if not has_any(
                "lease",
                "loan",
                "loans",
                "overdraft",
            ):
                return "ifrs9_interest_expense_amortised_cost"

    # ------------------------------------------------------------
    # Generic IFRS 9 financial liability
    #
    # Current/non-current loan liabilities have already been caught
    # above. This is only for other amortised-cost liabilities.
    # ------------------------------------------------------------
    if is_liability:
        if has_any(
            "financial liability at amortised cost",
            "financial liabilities at amortised cost",
            "borrowings",
            "deposit liability",
            "financial liability",
        ):
            return "ifrs9_financial_liability_amortised_cost"


    # ----------------------------
    # Asset-class detection
    # Use account name, description and subcategory.
    # Avoid broad section/category labels for specific asset classes.
    # ----------------------------
    class_text = " ".join([
        (name or ""),
        (description or ""),
        (subcategory or ""),
    ]).lower()

    def has_class_any(*terms: str) -> bool:
        return any(term in class_text for term in terms if term)

    def has_class_word(word: str) -> bool:
        return bool(re.search(
            rf"\b{re.escape(word)}\b",
            class_text,
        ))

    land_classification_text = " ".join([
        (name or ""),
        (subcategory or ""),
    ]).lower()

    is_land = bool(re.search(r"\bland\b", land_classification_text))

    is_bicycles = has_class_any(
        "bicycle",
        "bicycles",
        "bicycle fleet",
        "bicycle fleet equipment",
        "pedal cycle",
        "pedal cycles",
    )

    is_buildings = has_class_any(
        "building", "buildings", "premises", "warehouse"
    )

    is_furniture = has_class_any(
        "office furniture", "furniture", "fixtures",
        "fixtures & fittings", "fittings"
    )

    is_computers = has_class_any(
        "computer equipment", "computer", "server",
        "laptop", "it hardware", "it equipment"
    )

    is_office_equipment = has_class_any(
        "office equipment", "printer", "scanner",
        "photocopier", "copier", "projector"
    )

    is_heavy_vehicles = has_class_any(
        "lorry", "lorries", "truck", "trucks",
        "tipper", "heavy vehicle", "haulage vehicle",
        "haul truck", "dump truck"
    )

    is_motor_vehicles = (
        has_class_any(
            "motor vehicle", "motor vehicles",
            "motorbike", "motorbikes",
            "motorcycle", "motorcycles",
            "scooter", "scooters",
            "bakkie", "bakkies",
            "van", "vans",
            "pickup", "pick-up",
        )
        or has_class_word("car")
    ) and not is_bicycles

    is_construction_equipment = has_class_any(
        "construction equipment", "tlb", "backhoe",
        "back dipper", "grader", "loader", "dozer",
        "bulldozer", "crane", "cement mixer"
    )

    is_mining_equipment = has_class_any(
        "mining equipment", "mine equipment",
        "haul truck", "dump truck", "excavator",
        "crusher", "drill rig"
    )

    is_manufacturing_equipment = has_class_any(
        "manufacturing equipment", "production equipment",
        "factory equipment", "plant machinery",
        "machinery", "machine"
    )

    is_tools = has_class_any("tools", "small equipment")

    is_leasehold = has_class_any(
        "leasehold", "leasehold improvement",
        "leasehold improvements", "renovation"
    )

    is_intangible = has_class_any(
        "intangible", "software", "license",
        "licence", "trademark"
    )

    # ----------------------------
    # Expense side
    # ----------------------------
    if is_expense:
        if ("depreciation" in text or "depr" in text) and is_rou:
            return "depreciation_expense_rou"

        if ("amort" in text) and is_rou:
            return "amortisation_expense_rou"

        if "amort" in text and is_intangible:
            return "amortisation_expense"

        if ("depreciation" in text or "depr" in text) and not is_depreciation_adjustment:
            if is_buildings:
                return "depreciation_expense_buildings"
            if is_heavy_vehicles:
                return "depreciation_expense_heavy_vehicles"
            if is_motor_vehicles:
                return "depreciation_expense_motor_vehicles"
            if is_mining_equipment:
                return "depreciation_expense_mining_equipment"
            if is_construction_equipment:
                return "depreciation_expense_construction_equipment"
            if is_manufacturing_equipment:
                return "depreciation_expense_manufacturing_equipment"
            if is_computers:
                return "depreciation_expense_computer_equipment"
            if is_office_equipment:
                return "depreciation_expense_office_equipment"
            if is_furniture:
                return "depreciation_expense_office_furniture"
            if is_tools:
                return "depreciation_expense_tools"
            if is_leasehold:
                return "depreciation_expense_leasehold_improvements"
            return "depreciation_expense_ppe"

    # ----------------------------
    # Refundable deposits and financial assets
    # Must run before PPE asset classification.
    # Only classify deposits that represent a contractual
    # right to receive cash, not ordinary supplier prepayments.
    # ----------------------------

    deposit_text = " ".join([
        (name or ""),
        (description or ""),
        (subcategory or ""),
    ]).lower()

    is_refundable_cash_deposit = any(term in deposit_text for term in (
        "refundable security deposit",
        "refundable lease deposit",
        "refundable rental deposit",
        "security deposit paid",
        "security deposits paid",
        "deposit paid to landlord",
        "deposit refundable in cash",
        "recoverable cash deposit",
        "cash deposit recoverable",
    ))

    if is_asset and is_refundable_cash_deposit:
        return "ifrs9_financial_asset_amortised_cost"

    # ----------------------------
    # PPE asset cost side
    # ----------------------------
    if is_asset and not is_accum and not is_rou and not is_intangible:
        if is_land:
            return "ppe_land"
        if is_buildings:
            return "ppe_buildings"
        if is_heavy_vehicles:
            return "ppe_heavy_vehicles"
        if is_motor_vehicles:
            return "ppe_motor_vehicles"
        if is_mining_equipment:
            return "ppe_mining_equipment"
        if is_construction_equipment:
            return "ppe_construction_equipment"
        if is_manufacturing_equipment:
            return "ppe_plant_machinery"
        if is_computers:
            return "ppe_computer_equipment"
        if is_office_equipment:
            return "ppe_office_equipment"
        if is_furniture:
            return "ppe_furniture_fittings"
        if is_tools:
            return "ppe_tools"
    
    # ----------------------------
    # Asset contra side
    # ----------------------------
    if is_asset and is_accum:
        if is_rou:
            return "accumulated_depreciation_rou"

        if is_intangible:
            return "accumulated_amortization"

        if is_buildings:
            return "accumulated_depreciation_buildings"
        if is_heavy_vehicles:
            return "accumulated_depreciation_heavy_vehicles"
        if is_motor_vehicles:
            return "accumulated_depreciation_motor_vehicles"
        if is_mining_equipment:
            return "accumulated_depreciation_mining_equipment"
        if is_construction_equipment:
            return "accumulated_depreciation_construction_equipment"
        if is_manufacturing_equipment:
            return "accumulated_depreciation_manufacturing_equipment"
        if is_computers:
            return "accumulated_depreciation_computer_equipment"
        if is_office_equipment:
            return "accumulated_depreciation_office_equipment"
        if is_furniture:
            return "accumulated_depreciation_office_furniture"
        if is_tools:
            return "accumulated_depreciation_tools"
        if is_leasehold:
            return "accumulated_depreciation_leasehold_improvements"

        return "accumulated_depreciation_ppe"

    # ----------------------------
    # Equity
    # ----------------------------
    if "equity" in sec:

        if has_any(
            "ordinary share capital",
            "share capital",
            "members' interest",
            "member's interest"
        ):
            return "equity_share_capital"

        if has_any("preference share capital"):
            return "equity_preference_share_capital"

        if has_any("share premium"):
            return "equity_share_premium"

        if has_any(
            "owner's capital",
            "owners capital",
            "owner's contribution",
            "capital injection",
            "farm capital",
            "clinic capital",
            "retail capital",
            "contractor capital",
            "founder's capital",
            "engineering capital",
            "hospitality fund capital",
            "security services capital"
        ):
            return "equity_owner_capital"

        if has_any("drawings"):
            return "equity_drawings"

        if has_any("dividends declared"):
            return "equity_dividends"

        if has_any("retained earnings"):
            return "equity_retained_earnings"

        if has_any(
            "accumulated surplus",
            "accumulated fund",
            "net surplus"
        ):
            return "equity_accumulated_surplus"

        if has_any(
            "restricted fund",
            "restricted funds",
            "grant fund",
            "tech grants"
        ):
            return "equity_restricted_funds"

        if has_any(
            "regulatory reserves"
        ):
            return "equity_regulatory_reserve"

        if (
            has_any("revaluation reserve")
            and not has_any("deferred tax")
        ):
            return "equity_revaluation_reserve"

        if has_any("foreign currency translation reserve"):
            return "equity_fx_translation_reserve"

        if (
            has_any("oci reserve", "other comprehensive income reserve")
            and not has_any("deferred tax")
        ):
            return "equity_oci_reserve"

        if has_any(
            "current year surplus",
            "current year surplus / (deficit)"
        ):
            return "equity_current_year_surplus"

        return "equity_general"
    return ""