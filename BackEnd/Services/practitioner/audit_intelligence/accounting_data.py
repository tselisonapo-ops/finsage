"""FinSage AI Audit Intelligence — unified audit data access layer (Phase 3).

Allows the analytical engine to read the EXISTING accounting records of the
client company (Mode A: integrated client audit) without exporting and
re-importing financial information, and without ever modifying them.

Tenancy model (verified against db_service.py):
    * The FIRM's own tables live in schema  company_<firm_cid>
    * The CLIENT workspace (target_company_id on the engagement) lives in
      schema company_<target_company_id>
    * This module ONLY issues SELECT statements against the CLIENT schema —
      every query passes through _assert_read_only_sql (structural guarantee).

Common internal representation (plan §3.3): every normalized row preserves
company_id, account code/name, dates, document/journal references, debit,
credit, source table and source record id, so every analytical result can be
traced back to the accounting records.

Reconciliation & validation (plan §3.4) happens before analysis and NEVER
corrects accounting information — discrepancies are recorded and surfaced.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import math
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Optional

from BackEnd.Services.practitioner.audit_intelligence.permissions import (
    _assert_read_only_sql, _resolve_audit_target,
)
from BackEnd.Services.practitioner.audit_assurance.aar_common import _schema

try:
    from BackEnd.Services.db_service import db_service
except Exception:  # pragma: no cover
    db_service = None  # type: ignore

# Hard bounds so a very large tenant cannot be pulled fully into memory.
MAX_LEDGER_ROWS = 60000
MAX_JOURNAL_HEADERS = 5000
MAX_JOURNAL_LINES = 30000
MAX_INVOICE_ROWS = 20000

# ─────────────────────────────────────────────────────────────────────────────
# Account classification
# ─────────────────────────────────────────────────────────────────────────────
CLASSIFICATIONS = [
    "revenue", "other_income", "cogs", "opex", "payroll", "depreciation",
    "finance_cost", "tax", "receivables", "inventory", "cash", "bank",
    "fixed_assets", "accum_depreciation", "payables", "loans", "provisions",
    "equity", "dividends", "contract_liabilities", "other",
]

_NAME_RULES = [
    # cost-of-sales keywords must be tested BEFORE the revenue rule, since
    # "cost of sales" contains "sales"
    (("cost of sales", "cost of goods", "cogs", "purchases"), "cogs"),
    # contract assets (construction WIP / unbilled work) are ASSETS whose names
    # contain "revenue"-adjacent wording ("unbilled contract revenue") — they
    # must be tested before the revenue rule or the debit balance lands in the
    # revenue class and understates profit by the full asset amount
    (("contract asset", "unbilled contract"), "receivables"),
    (("revenue", "sales", "turnover", "fee income"), "revenue"),
    (("other income", "interest received", "interest income", "commission received",
      "profit on disposal", "gain on disposal"), "other_income"),
    # contra-asset accounts must be tested BEFORE the depreciation rule, since
    # "accumulated depreciation" contains "depreciation" — matching the expense
    # rule first pushed credit-balance accumulated-depreciation accounts into
    # the depreciation EXPENSE class and overstated net profit by the full
    # contra-asset amount
    (("accumulat", "provision for deprec"), "accum_depreciation"),
    (("depreciation", "amortisation", "amortization"), "depreciation"),
    (("salary", "salaries", "wages", "payroll", "staff cost"), "payroll"),
    (("finance cost", "interest expense"), "finance_cost"),
    # "bank charges" sit with the admin expenses in the client's draft P&L —
    # keeping them in the finance_cost class made the draft-vs-records check
    # (PA-06) report a spurious 96,000 finance-cost difference. An explicit
    # EARLY rule is required: without it the cash rule ("bank") captures the
    # Bank charges EXPENSE account, inflating cash and net profit by 96,000.
    (("bank charge",), "opex"),
    (("tax expense", "income tax", "corporate tax", "vat payable", "vat receivable",
      "vat control"), "tax"),
    (("account receivable", "receivable", "debtors"), "receivables"),
    (("inventory", "stock"), "inventory"),
    (("loan", "borrowing", "debenture", "lease liab"), "loans"),
    # dividends are a distribution within equity (contra-equity debit) — keep
    # them OUT of the equity class so an unclosed TB's equity class is not
    # silently understated; the draft-vs-TB equity check closes on them
    (("dividend",), "dividends"),
    # contract liabilities / customer advances are presented as their OWN line
    # in draft statements ("Contract liabilities — advances received") —
    # lumping them into payables made the draft-vs-TB payables comparison
    # report a phantom difference equal to the advances (verified against the
    # Apex Engineering FY2026 documents: 2,848,385.00)
    (("contract liab", "advances received", "deferred income", "deferred revenue",
      "unearned"), "contract_liabilities"),
    # accrued expenses / accruals are ordinary current liabilities presented
    # within "Trade and other payables" (draft note 10) — the provisions rule
    # below captured them first and understated the payables class by the full
    # accrual amount (verified: 1,132,500.00 in the FY2026 construction TB).
    # Guarded against "accrued interest receivable"-style ASSET names.
    (("accrued", "accrual"), "payables"),
    (("account payable", "payable", "creditors"), "payables"),
    (("provision",), "provisions"),
    (("share capital", "retained earnings", "shareholder", "equity", "reserves", "drawings"), "equity"),
    (("bank", "cash at bank", "cash on hand", "petty cash", "call account", "deposit account"), "cash"),
    (("motor vehicle", "plant", "machinery", "equipment", "furniture", "building", "property"), "fixed_assets"),
    # generic operating expenses last: specific asset/liability keywords above
    # must win first ("inventory - materials & fuel" is not fuel expense), and
    # anything unmatched that names an expense item is an operating cost —
    # leaving them in 'other' silently overstated net profit for Mode B
    # workbooks whose expense accounts carry descriptive names
    (("rent", "audit fee", "professional fee", "insurance", "utilities", "telephone",
      "advertising", "donation", "sponsorship", "training", "welfare", "subscription",
      "licence", "travel", "printing", "stationery", "entertainment", "penalt",
      "sundry", "repairs", "maintenance", "fuel", "office", "consumable", "cleaning",
      "security", "marketing", "postage", "courier", "leasing", "hire fee",
      "bank charge"), "opex"),
]

# coa.section values commonly used by the platform (defensive lower-casing).
_SECTION_RULES = [
    (("revenue", "income"), "revenue"),
    (("cost of sales", "cogs"), "cogs"),
    (("operating expense", "expense", "opex"), "opex"),
    (("current asset", "ca"), "receivables"),   # refined by name rules
    (("fixed asset", "non-current asset", "nca"), "fixed_assets"),
    (("current liability", "cl"), "payables"),
    (("non-current liability", "ncl"), "loans"),
    (("equity",), "equity"),
]


def classify_account(code: str, name: str, coa_row: Optional[dict] = None,
                     manual: Optional[dict] = None) -> str:
    """Classify an account into an engine classification.

    Precedence: auditor manual mapping > coa.role > coa.section > code prefix >
    name keywords > 'other'. Transparent and explainable by design.
    """
    if manual and manual.get("classification") in CLASSIFICATIONS:
        return manual["classification"]
    code = str(code or "")
    name_l = str(name or "").lower()
    if coa_row:
        role = str(coa_row.get("role") or "").lower()
        if role in CLASSIFICATIONS:
            return role
        section = str(coa_row.get("section") or "").lower()
        for keys, cls in _SECTION_RULES:
            if any(k in section for k in keys):
                if cls != "receivables" or any(k in name_l for k in ("receivable", "debtor")):
                    if cls != "payables" or any(k in name_l for k in ("payable", "creditor")):
                        return cls
    up = code.upper()
    if up.startswith("PL_") or up.startswith("IS_"):
        # income statement — refine via name
        for keys, cls in _NAME_RULES:
            if any(k in name_l for k in keys):
                return cls
        return "opex"
    if up.startswith("BS_") or up.startswith("FB_"):
        for keys, cls in _NAME_RULES:
            if any(k in name_l for k in keys):
                return cls
        return "other"
    for keys, cls in _NAME_RULES:
        if any(k in name_l for k in keys):
            return cls
    return "other"


def _num(value) -> float:
    try:
        f = float(value)
        return 0.0 if math.isnan(f) or math.isinf(f) else f
    except (TypeError, ValueError):
        return 0.0


def _s(value) -> str:
    return str(value) if value is not None else ""


def client_schema(target_company_id: int) -> str:
    if db_service is not None and hasattr(db_service, "company_schema"):
        try:
            return db_service.company_schema(target_company_id)
        except Exception:
            pass
    return f"company_{int(target_company_id)}"


# ═════════════════════════════════════════════════════════════════════════════
# Read-only client data access
# ═════════════════════════════════════════════════════════════════════════════
class AccountingDataAccess:
    """Authorised, engagement-scoped, READ-ONLY access to a client's records."""

    def __init__(self, firm_company_id: int, engagement: dict):
        self.firm_company_id = int(firm_company_id)
        self.engagement = engagement or {}
        self.target_company_id = _resolve_audit_target(engagement)
        if not self.target_company_id:
            raise ValueError("This engagement has no linked client company workspace "
                             "(external audit mode: use the document ingestion pipeline).")
        self.schema = client_schema(self.target_company_id)

    # ── raw guarded read ─────────────────────────────────────────────────────
    def _read(self, sql: str, params=(), cur=None) -> list[dict]:
        _assert_read_only_sql(sql)
        sql = sql.replace("{schema}", self.schema)
        if cur is not None:
            cur.execute(sql, tuple(params))
            return [dict(r) for r in cur.fetchall()]
        return [dict(r) for r in (db_service.fetch_all(sql, tuple(params)) or [])]

    def _read_one(self, sql: str, params=(), cur=None) -> Optional[dict]:
        rows = self._read(sql, params, cur=cur)
        return rows[0] if rows else None

    # ── single-table helpers used by snapshots, validation and modules ───────
    def get_coa(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT code, name, section, category, subcategory, role, code_family, "
            "       is_contra, cf_bucket FROM {schema}.coa ORDER BY code", (), cur=cur)

    def get_trial_balance(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT account, debit_total, credit_total, closing_balance "
            "FROM {schema}.trial_balance ORDER BY account", (), cur=cur)

    def get_journal_bounds(self, cur=None) -> dict:
        row = self._read_one(
            "SELECT COUNT(*) AS n, COALESCE(MAX(id),0) AS max_id, MIN(date) AS min_date, "
            "       MAX(date) AS max_date FROM {schema}.journal", (), cur=cur)
        return row or {"n": 0, "max_id": 0, "min_date": None, "max_date": None}

    def get_ledger_bounds(self, cur=None) -> dict:
        row = self._read_one(
            "SELECT COUNT(*) AS n, COALESCE(MAX(id),0) AS max_id, MIN(date) AS min_date, "
            "       MAX(date) AS max_date FROM {schema}.ledger", (), cur=cur)
        return row or {"n": 0, "max_id": 0, "min_date": None, "max_date": None}

    def get_journals(self, date_from=None, date_to=None, max_id=None, limit=MAX_JOURNAL_HEADERS,
                     cur=None) -> list[dict]:
        sql = ("SELECT id, date, ref, description, gross_amount, net_amount, vat_amount, "
               "       is_reversal, reversal_of_journal_id, reversed_by_journal_id, "
               "       source, source_id, created_at "
               "FROM {schema}.journal WHERE 1=1")
        params: list = []
        if date_from:
            sql += " AND date >= %s"; params.append(date_from)
        if date_to:
            sql += " AND date <= %s"; params.append(date_to)
        if max_id:
            sql += " AND id <= %s"; params.append(int(max_id))
        sql += " ORDER BY date DESC, id DESC LIMIT %s"
        params.append(max(1, min(int(limit), MAX_JOURNAL_HEADERS)))
        return self._read(sql, params, cur=cur)

    def get_journal_lines(self, journal_ids: list[int], cur=None) -> dict[int, list[dict]]:
        """Lines grouped by journal_id (bounded)."""
        if not journal_ids:
            return {}
        ids = [int(j) for j in journal_ids][:4000]
        sql = ("SELECT id, journal_id, line_no, account_code, description, debit, credit, "
               "       source, source_id, created_at "
               f"FROM {{schema}}.journal_lines WHERE journal_id = ANY(%s) "
               f"ORDER BY journal_id, line_no LIMIT {MAX_JOURNAL_LINES}")
        rows = self._read(sql, (ids,), cur=cur)
        grouped: dict[int, list[dict]] = defaultdict(list)
        for r in rows:
            grouped[int(r["journal_id"])].append(r)
        return dict(grouped)

    def get_ledger_period(self, date_from, date_to, max_id=None, cur=None) -> list[dict]:
        sql = ("SELECT id, journal_id, date, ref, account, debit, credit, source, source_id, memo "
               "FROM {schema}.ledger WHERE date >= %s AND date <= %s")
        params: list = [date_from, date_to]
        if max_id:
            sql += " AND id <= %s"; params.append(int(max_id))
        sql += f" ORDER BY date, id LIMIT {MAX_LEDGER_ROWS}"
        return self._read(sql, params, cur=cur)

    def get_ledger_opening(self, before_date, max_id=None, cur=None) -> list[dict]:
        sql = ("SELECT account, COALESCE(SUM(debit),0) AS d, COALESCE(SUM(credit),0) AS c "
               "FROM {schema}.ledger WHERE date < %s")
        params: list = [before_date]
        if max_id:
            sql += " AND id <= %s"; params.append(int(max_id))
        sql += " GROUP BY account"
        return self._read(sql, params, cur=cur)

    def get_invoices(self, date_from=None, date_to=None, cur=None) -> list[dict]:
        sql = ("SELECT id, number, customer_id, invoice_date, due_date, currency, "
               "       subtotal_amount, vat_amount, total_amount, status, posted_journal_id, "
               "       reversed_journal_id, reversed_at, writeoff_journal_id, created_at "
               "FROM {schema}.invoices WHERE 1=1")
        params: list = []
        if date_from:
            sql += " AND invoice_date >= %s"; params.append(date_from)
        if date_to:
            sql += " AND invoice_date <= %s"; params.append(date_to)
        sql += f" ORDER BY invoice_date DESC LIMIT {MAX_INVOICE_ROWS}"
        return self._read(sql, params, cur=cur)

    def get_receipts(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, customer_id, receipt_date, amount, reference, status, created_at "
            f"FROM {{schema}}.receipts ORDER BY receipt_date DESC LIMIT {MAX_INVOICE_ROWS}",
            (), cur=cur)

    def get_vendor_payments(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, vendor_id, payment_date, amount, reference, status, created_at "
            f"FROM {{schema}}.vendor_payments ORDER BY payment_date DESC LIMIT {MAX_INVOICE_ROWS}",
            (), cur=cur)

    def get_customers(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, name, payment_terms, credit_limit, on_hold, is_active "
            "FROM {schema}.customers ORDER BY id", (), cur=cur)

    def get_vendors(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, name, payment_terms, on_hold, is_active "
            "FROM {schema}.vendors ORDER BY id", (), cur=cur)

    def get_bank_transactions(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, bank_account_id, tx_date, description, reference, amount, direction, "
            "       matched_journal_id, status "
            "FROM {schema}.bank_transactions ORDER BY tx_date LIMIT 20000", (), cur=cur)

    def get_assets(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, asset_code, asset_name, asset_class, category, acquisition_date, "
            "       cost, residual_value, depreciation_method, useful_life_months, status, "
            "       disposed_date, asset_account_code, accum_dep_account_code, dep_expense_account_code "
            "FROM {schema}.assets ORDER BY id", (), cur=cur)

    def get_inventory_items(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, sku, name, category, sales_price, purchase_cost, track_stock, is_active "
            "FROM {schema}.inventory_items ORDER BY id", (), cur=cur)

    def get_inventory_tx(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, tx_date, tx_type, status, ref, source, source_id, posted_journal_id "
            "FROM {schema}.inventory_tx ORDER BY tx_date LIMIT 20000", (), cur=cur)

    def get_inventory_tx_lines(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, tx_id, line_no, item_id, qty, unit_cost, unit_price, batch_no "
            "FROM {schema}.inventory_tx_lines LIMIT 50000", (), cur=cur)

    def get_stocktake_lines(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, session_id, item_id, system_qty, counted_qty, variance_qty, "
            "       variance_value, status "
            "FROM {schema}.inventory_stocktake_lines LIMIT 20000", (), cur=cur)

    def get_payroll_employees(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, employee_no, first_name, last_name, email, phone, id_number, "
            "       tax_number, start_date, termination_date, employment_status "
            "FROM {schema}.payroll_employees ORDER BY id LIMIT 20000", (), cur=cur)

    def get_payroll_runs(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, period_start, period_end, payment_date, status, gross_pay, "
            "       total_deductions, net_pay, posted_journal_id "
            "FROM {schema}.payroll_runs ORDER BY period_end LIMIT 2000", (), cur=cur)

    def get_payroll_run_employees(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, payroll_run_id, employee_id, basic_pay, gross_pay, "
            "       total_deductions, net_pay, status "
            "FROM {schema}.payroll_run_employees LIMIT 100000", (), cur=cur)

    def get_payroll_run_lines(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, payroll_run_id, employee_id, line_type, description, amount, "
            "       gl_account_code "
            "FROM {schema}.payroll_run_lines LIMIT 100000", (), cur=cur)

    def get_payroll_bank_accounts(self, cur=None) -> list[dict]:
        return self._read(
            "SELECT id, employee_id, bank_name, account_number, is_primary "
            "FROM {schema}.payroll_employee_bank_accounts LIMIT 50000", (), cur=cur)

    # ════════════════════════════════════════════════════════════════════════
    # Normalisation: period trial balances from the general ledger
    # ════════════════════════════════════════════════════════════════════════
    def build_period_tb(self, period_start, period_end, max_id=None, cur=None) -> dict:
        """Construct a period trial balance from the ledger with opening balances.

        Returns {"rows": [{account_code, account_name, opening, debit, credit, closing}],
                 "meta": {ledger_start, opening_source}}.
        closing = opening + debit - credit.
        """
        coa_names = {r["code"]: r.get("name") for r in self.get_coa(cur=cur)}
        mov_sql = ("SELECT account, COALESCE(SUM(debit),0) AS d, COALESCE(SUM(credit),0) AS c "
                   "FROM {schema}.ledger WHERE date >= %s AND date <= %s")
        mov_params: list = [period_start, period_end]
        if max_id:
            mov_sql += " AND id <= %s"
            mov_params.append(int(max_id))
        mov_sql += " GROUP BY account ORDER BY account"
        movements = self._read(mov_sql, mov_params, cur=cur)
        opening_rows = self.get_ledger_opening(period_start, max_id=max_id, cur=cur)
        opening_map = {r["account"]: _num(r["d"]) - _num(r["c"]) for r in opening_rows}
        min_date_row = self.get_ledger_bounds(cur=cur)
        ledger_start = min_date_row.get("min_date")
        rows = []
        for m in movements:
            acc = _s(m["account"])
            d, c = _num(m["d"]), _num(m["c"])
            opening = opening_map.get(acc, 0.0)
            rows.append({
                "account_code": acc,
                "account_name": coa_names.get(acc) or acc,
                "opening": round(opening, 2),
                "debit": round(d, 2),
                "credit": round(c, 2),
                "closing": round(opening + d - c, 2),
            })
        meta = {"opening_source": "ledger_cumulative_before_period"}
        if ledger_start and str(ledger_start) > str(period_start):
            meta["warning"] = (f"Ledger history starts {ledger_start}; opening balances for "
                               f"period starting {period_start} are estimated from available history.")
        return {"rows": rows, "meta": meta}

    def load_comparative_tbs(self, period_end, granularity="monthly", count=None,
                             max_id=None, cur=None) -> dict:
        """Auto-derived monthly / quarterly / FY comparative trial balances.

        Builds ledger-derived trial balances for the N period ends preceding
        period_end (plan §3.2: monthly and quarterly comparative periods).
        Results are indicative aggregates — each period carries its own
        opening-balance meta, and discrepancies flow through validate(), never
        corrected here.
        """
        count = count or {"monthly": 12, "quarterly": 4, "fy": 3}.get(granularity, 12)
        ends = derive_comparative_period_ends(period_end, granularity, count)
        out: dict[str, list[dict]] = {}
        meta: dict[str, dict] = {}
        for end in ends:
            start = _period_start_for(end, granularity)
            built = self.build_period_tb(start, end, max_id=max_id, cur=cur)
            out[str(end)] = built["rows"]
            meta[str(end)] = {"period_start": str(start), **(built.get("meta") or {})}
        return {"granularity": granularity, "period_ends": ends,
                "trial_balances": out, "meta": meta}

    # ════════════════════════════════════════════════════════════════════════
    # Validation / reconciliation (plan §3.4) — never corrects, only reports
    # ════════════════════════════════════════════════════════════════════════
    def validate(self, period_start=None, period_end=None, max_id=None, cur=None) -> dict:
        checks: list[dict] = []

        tb = self.get_trial_balance(cur=cur)
        # Resolve account codes to the authoritative descriptions in the client's
        # existing chart of accounts. Keep codes in the payload for traceability.
        coa_by_code = {
            _s(row.get("code")): row
            for row in self.get_coa(cur=cur)
            if _s(row.get("code"))
        }

        def _account_details(code):
            code = _s(code)
            coa_row = coa_by_code.get(code) or {}
            return {
                "account": code,
                "account_name": _s(coa_row.get("name")) or code,
            }

        td = round(sum(_num(r["debit_total"]) for r in tb), 2)
        tc = round(sum(_num(r["credit_total"]) for r in tb), 2)
        checks.append({
            "check": "trial_balance_debit_credit_equality",
            "detail": f"debits {td:,.2f} vs credits {tc:,.2f}",
            "difference": round(td - tc, 2),
            "ok": abs(td - tc) < 0.01,
        })

        jb = self.get_journal_bounds(cur=cur)
        jr = self._read_one(
            "SELECT COALESCE(SUM(debit),0) AS d, COALESCE(SUM(credit),0) AS c "
            "FROM {schema}.journal_lines", (), cur=cur) or {}
        jd, jc = round(_num(jr.get("d")), 2), round(_num(jr.get("c")), 2)
        checks.append({
            "check": "journal_lines_debit_credit_equality",
            "detail": f"debits {jd:,.2f} vs credits {jc:,.2f} across {jb.get('n')} journals",
            "difference": round(jd - jc, 2),
            "ok": abs(jd - jc) < 0.01,
        })

        # GL totals vs TB totals (whole-history comparison)
        lg = self._read_one(
            "SELECT COALESCE(SUM(debit),0) AS d, COALESCE(SUM(credit),0) AS c "
            "FROM {schema}.ledger {maxid}".replace("{maxid}", "WHERE id <= %s" if max_id else ""),
            ([int(max_id)] if max_id else []), cur=cur) or {}
        ld, lc = round(_num(lg.get("d")), 2), round(_num(lg.get("c")), 2)
        checks.append({
            "check": "ledger_vs_trial_balance_totals",
            "detail": f"ledger debits {ld:,.2f} / credits {lc:,.2f} vs TB {td:,.2f} / {tc:,.2f}",
            "difference": round((ld - lc) - (td - tc), 2),
            "ok": abs((ld - lc) - (td - tc)) < 0.01,
        })

        # financial statement balances vs TB: revenue class must be credit-normal etc.
        neg_tb = [r for r in tb if _num(r["closing_balance"]) < 0]
        checks.append({
            "check": "trial_balance_negative_balances",
            "detail": f"{len(neg_tb)} accounts with negative closing balances",
            # Preserve the original code-only field for API compatibility.
            "accounts": [r["account"] for r in neg_tb[:20]],
            "account_details": [_account_details(r["account"]) for r in neg_tb[:20]],
            "ok": len(neg_tb) == 0,
        })

        if period_end:
            period_start_eff = period_start or (str(period_end)[:4] + "-01-01")
            ptb = self.build_period_tb(period_start_eff, period_end, max_id=max_id, cur=cur)
            tb_map = {r["account"]: _num(r["closing_balance"]) for r in tb}
            mismatches = []
            for row in ptb["rows"]:
                expected = tb_map.get(row["account_code"])
                if expected is not None and abs(expected - row["closing"]) > 0.01:
                    account_info = _account_details(row["account_code"])
                    mismatches.append({
                        "account": account_info["account"],
                        "account_name": account_info["account_name"],
                        "tb": expected, "ledger_derived": row["closing"],
                        "difference": round(expected - row["closing"], 2),
                    })
            checks.append({
                "check": "period_tb_vs_trial_balance_closing",
                "period": f"{period_start_eff}..{period_end}",
                "detail": f"{len(mismatches)} accounts differ between ledger-derived closing "
                          f"balances and the trial_balance table",
                "mismatches": mismatches[:25],
                "ok": len(mismatches) == 0,
            })
            if ptb["meta"].get("warning"):
                checks.append({
                    "check": "opening_balance_history",
                    "detail": ptb["meta"]["warning"],
                    "ok": False,
                })

        # unsupported account mappings: journal lines referencing unknown accounts
        unknown = self._read(
            "SELECT DISTINCT jl.account_code FROM {schema}.journal_lines jl "
            "LEFT JOIN {schema}.coa c ON c.code = jl.account_code "
            "WHERE c.code IS NULL LIMIT 50", (), cur=cur)
        checks.append({
            "check": "unsupported_account_mappings",
            "detail": f"{len(unknown)} account codes on journal lines not present in the chart of accounts",
            # Keep the existing accounts array and add descriptions separately.
            "accounts": [_s(u.get("account_code")) for u in unknown],
            "account_details": [_account_details(u.get("account_code")) for u in unknown],
            "ok": len(unknown) == 0,
        })

        failed = [c for c in checks if not c.get("ok")]
        return {
            "target_company_id": self.target_company_id,
            "schema": self.schema,
            "checks": checks,
            "all_ok": len(failed) == 0,
            "discrepancy_count": len(failed),
        }

    # ════════════════════════════════════════════════════════════════════════
    # Unified dataset for the analytics engine (Mode A)
    # ════════════════════════════════════════════════════════════════════════
    def load_dataset(self, period_start, period_end, prior_period_ends=None,
                     max_journal_id=None, max_ledger_id=None, cur=None,
                     comparative_granularity: Optional[str] = None) -> dict:
        """Load the unified, validated dataset consumed by analytics.engine.

        Everything is SQL-aggregated where possible; journals are bounded by the
        snapshot's captured max ids so results are reproducible (plan §4.1).
        """
        coa = self.get_coa(cur=cur)
        coa_map = {r["code"]: r for r in coa}
        manual = self._load_manual_mappings(cur=cur)

        current_tb = [
            {"account_code": _s(r["account"]),
             "account_name": (coa_map.get(r["account"]) or {}).get("name") or _s(r["account"]),
             "debit": _num(r["debit_total"]), "credit": _num(r["credit_total"]),
             "balance": _num(r["closing_balance"])}
            for r in self.get_trial_balance(cur=cur)
        ]

        prior_tbs = {}
        if prior_period_ends:
            for pend in prior_period_ends[:4]:
                p_start = _fy_start(pend)
                built = self.build_period_tb(p_start, pend, max_id=max_ledger_id, cur=cur)
                prior_tbs[str(pend)] = built["rows"]

        journals = self.get_journals(date_from=None, date_to=period_end,
                                     max_id=max_journal_id, cur=cur)
        grouped = self.get_journal_lines([j["id"] for j in journals], cur=cur)
        for j in journals:
            j["lines"] = grouped.get(int(j["id"]), [])

        fy_start = _fy_start(period_end)
        validation = self.validate(period_start=fy_start, period_end=period_end,
                                   max_id=max_ledger_id, cur=cur)

        comparatives: dict = {}
        if comparative_granularity:
            try:
                comparatives = self.load_comparative_tbs(
                    period_end, granularity=comparative_granularity,
                    max_id=max_ledger_id, cur=cur)
            except Exception as exc:
                comparatives = {"granularity": comparative_granularity,
                                "error": str(exc), "trial_balances": {}}

        return {
            "mode": "integrated",
            "firm_company_id": self.firm_company_id,
            "target_company_id": self.target_company_id,
            "schema": self.schema,
            "period_start": str(fy_start),
            "period_end": str(period_end),
            "prior_period_ends": [str(p) for p in (prior_period_ends or [])],
            "coa_map": {k: {"name": v.get("name"), "section": v.get("section"),
                            "category": v.get("category"), "role": v.get("role"),
                            "code_family": v.get("code_family")} for k, v in coa_map.items()},
            "manual_mappings": manual,
            "trial_balance": current_tb,
            "prior_trial_balances": prior_tbs,
            "comparative_trial_balances": comparatives,
            "journals": journals,
            "journal_bounds": self.get_journal_bounds(cur=cur),
            "validation": validation,
        }

    def load_module_extras(self, cur=None) -> dict:
        """Additional populations for the advanced risk modules (Phase 9)."""
        out: dict = {}
        for key, fn in (
            ("invoices", self.get_invoices), ("receipts", self.get_receipts),
            ("vendor_payments", self.get_vendor_payments), ("customers", self.get_customers),
            ("vendors", self.get_vendors), ("bank_transactions", self.get_bank_transactions),
            ("assets", self.get_assets), ("inventory_items", self.get_inventory_items),
            ("inventory_tx", self.get_inventory_tx),
            ("inventory_tx_lines", self.get_inventory_tx_lines),
            ("inventory_stocktake_lines", self.get_stocktake_lines),
            ("payroll_employees", self.get_payroll_employees),
            ("payroll_runs", self.get_payroll_runs),
            ("payroll_run_employees", self.get_payroll_run_employees),
            ("payroll_run_lines", self.get_payroll_run_lines),
            ("payroll_bank_accounts", self.get_payroll_bank_accounts),
        ):
            try:
                out[key] = fn(cur=cur)
            except Exception as exc:  # a tenant may not have every module populated
                out[key] = []
                out[f"{key}_error"] = str(exc)
        return out

    def _load_manual_mappings(self, cur=None) -> dict:
        """Auditor manual classifications from the FIRM schema."""
        if db_service is None:
            return {}
        sch = _schema(db_service, self.firm_company_id)
        try:
            rows = db_service.fetch_all(
                f"SELECT account_code, classification FROM {sch}.audit_ai_account_mappings "
                f"WHERE engagement_id=%s AND company_id=%s",
                (self.engagement.get("id"), self.firm_company_id),
            ) or []
            return {r["account_code"]: {"classification": r["classification"]} for r in rows}
        except Exception:
            return {}


def _fy_start(period_end) -> str:
    """Financial-year start heuristic: 1 Jan of the period_end year."""
    try:
        y = int(str(period_end)[:4])
        return f"{y}-01-01"
    except (TypeError, ValueError):
        return str(period_end)


def _as_date(value) -> Optional[date]:
    try:
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _last_day_of_month(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def month_ends_before(period_end, count: int = 12) -> list[str]:
    """The `count` month-end dates immediately before period_end, descending."""
    anchor = _as_date(period_end)
    if anchor is None or count <= 0:
        return []
    year, month = anchor.year, anchor.month
    out: list[str] = []
    for _ in range(int(count)):
        month -= 1
        if month == 0:
            month, year = 12, year - 1
        out.append(_last_day_of_month(year, month).isoformat())
    return out


def quarter_ends_before(period_end, count: int = 4) -> list[str]:
    """The `count` calendar quarter-end dates before period_end, descending."""
    anchor = _as_date(period_end)
    if anchor is None or count <= 0:
        return []
    out: list[str] = []
    year, month_index = anchor.year, ((anchor.month - 1) // 3) * 3  # quarter start month
    for _ in range(int(count)):
        month_index -= 3
        if month_index < 0:
            month_index += 12
            year -= 1
        out.append(_last_day_of_month(year, month_index + 3).isoformat())
    return out


def fy_ends_before(period_end, count: int = 3) -> list[str]:
    """The `count` prior financial-year ends (same month/day as period_end),
    descending. 29 Feb anchors skip non-leap years."""
    anchor = _as_date(period_end)
    if anchor is None or count <= 0:
        return []
    out: list[str] = []
    for i in range(1, int(count) + 1):
        year = anchor.year - i
        try:
            out.append(date(year, anchor.month, anchor.day).isoformat())
        except ValueError:  # 29 Feb on a non-leap year
            out.append(date(year, anchor.month, 28).isoformat())
    return out


def derive_comparative_period_ends(period_end, granularity: str = "monthly",
                                   count: Optional[int] = None) -> list[str]:
    """Comparative period ends for a granularity: monthly|quarterly|fy."""
    count = count or {"monthly": 12, "quarterly": 4, "fy": 3}.get(granularity, 12)
    if granularity == "quarterly":
        return quarter_ends_before(period_end, count)
    if granularity == "fy":
        return fy_ends_before(period_end, count)
    return month_ends_before(period_end, count)


def _period_start_for(period_end, granularity: str = "monthly") -> str:
    """Intra-period start for a comparative end (month / quarter / FY start)."""
    d = _as_date(period_end)
    if d is None:
        return str(period_end)
    if granularity == "fy":
        return _fy_start(period_end)
    if granularity == "quarterly":
        q_month = ((d.month - 1) // 3) * 3 + 1
        return date(d.year, q_month, 1).isoformat()
    return date(d.year, d.month, 1).isoformat()


def dataset_fingerprint(dataset: dict) -> str:
    """Cryptographic hash of the analysed population (snapshot integrity)."""
    payload = {
        "target": dataset.get("target_company_id"),
        "period_end": dataset.get("period_end"),
        "tb": sorted([(r["account_code"], r["balance"]) for r in dataset.get("trial_balance", [])]),
        "journals": sorted(j["id"] for j in dataset.get("journals", [])),
    }
    blob = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()
