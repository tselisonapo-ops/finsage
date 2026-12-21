"""AI Audit Intelligence — loan amortisation + document-schedule unit tests.

Covers the fixes verified against the Apex Engineering FY2026 documents:
    * classification: accruals → payables (draft note 10 includes them),
      contract liabilities → their own class (draft presents them separately),
      dividends → their own class (unclosed-TB equity closure),
      accrued-receivable guard, provisions unchanged
    * schedule_datasets: loan schedule section split (month reset per tranche),
      summary block extraction, per-row footing, register asset extraction
      with junk-row rejection
    * LOAN-01: pass path (schedule ties to TB + split agrees) and flag path
      (draft current portion disagrees with the schedule projection)

Run:  python3 BackEnd/Services/practitioner/audit_intelligence/tests/test_loan_and_schedules.py
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[5]
for p in (str(REPO_ROOT), str(REPO_ROOT / "BackEnd")):
    if p not in sys.path:
        sys.path.insert(0, p)

# ── stub `flask` so aar_common imports without the runtime stack ─────────────
flask_stub = types.ModuleType("flask")


class _G:
    current_user = None


def _jsonify(x):
    return x


class _Resp:
    def __init__(self, *a, **k):
        self.status_code = 200

    def headers(self):
        return {}


flask_stub.g = _G()
flask_stub.jsonify = _jsonify
flask_stub.make_response = lambda *a, **k: _Resp()
flask_stub.request = types.SimpleNamespace(jwt_payload=None, args={}, get_json=lambda **k: {})
sys.modules.setdefault("flask", flask_stub)
sys.modules.setdefault("flask_login", types.ModuleType("flask_login"))


# ── defensive stub for audit_assurance.aar_common (exists in the full app;
#    only fills the gap when this test file runs outside the runtime stack) ──
if "BackEnd.Services.practitioner.audit_assurance.aar_common" not in sys.modules:
    _pkg_aa = types.ModuleType("BackEnd.Services.practitioner.audit_assurance")
    _pkg_common = types.ModuleType(
        "BackEnd.Services.practitioner.audit_assurance.aar_common")
    _pkg_common._schema = lambda *a, **k: None
    _pkg_common._content_hash = lambda *a, **k: "stubhash"
    _pkg_common._to_json = lambda v: v
    _pkg_common._payload = lambda *a, **k: {}
    _pkg_common._role = lambda *a, **k: ""
    _pkg_common._actor = lambda *a, **k: 0
    _pkg_common._can = lambda *a, **k: True
    _pkg_common._check_company = lambda *a, **k: True

    def _pkg_any(name):
        # uppercase module constants are role sets (iterable)
        return set() if name.isupper() else (lambda *a, **k: None)
    _pkg_common.__getattr__ = _pkg_any
    sys.modules["BackEnd.Services.practitioner.audit_assurance"] = _pkg_aa
    sys.modules["BackEnd.Services.practitioner.audit_assurance.aar_common"] = _pkg_common

from BackEnd.Services.practitioner.audit_intelligence.accounting_data import (  # noqa: E402
    classify_account,
)
from BackEnd.Services.practitioner.audit_intelligence.schedule_datasets import (  # noqa: E402
    assets_from_dataset, loan_schedule_summary, register_totals,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import class_total  # noqa: E402
from BackEnd.Services.practitioner.audit_intelligence.analytics import tests_modules  # noqa: E402


class ClassificationTests(unittest.TestCase):
    def test_accruals_are_payables(self):
        # draft note 10 "Trade and other payables" includes accrued expenses —
        # the old provisions rule understated the payables class by 1,132,500.00
        self.assertEqual(classify_account("2100", "Accrued expenses"), "payables")
        self.assertEqual(classify_account("2110", "Accrual - leave pay"), "payables")
        self.assertEqual(classify_account("2120", "Accrual - staff bonus"), "payables")

    def test_accrued_receivable_guard(self):
        self.assertEqual(classify_account("1300", "Accrued interest receivable"),
                         "receivables")

    def test_contract_liabilities_own_class(self):
        # lumping advances received into payables created a phantom draft-vs-TB
        # payables difference of 2,848,385.00
        self.assertEqual(classify_account("2020", "Contract liabilities - advances received"),
                         "contract_liabilities")
        self.assertEqual(classify_account("2030", "Deferred income"), "contract_liabilities")

    def test_dividends_own_class(self):
        self.assertEqual(classify_account("3200", "Dividends - ordinary (interim)"),
                         "dividends")

    def test_provisions_unchanged(self):
        self.assertEqual(classify_account("2250", "Provision for doubtful debts"),
                         "provisions")


def _class(net):
    # net is stored credit-normalised (payables/loans positive; a debit-normal
    # class like dividends stores its debit as negative)
    return {"accounts": [], "net": net}


def _classified(loans=0.0, finance=0.0):
    return {"loans": _class(loans), "finance_cost": _class(finance)}


class _Amort:
    """Builds a footing-consistent monthly amortisation row."""

    def __init__(self, opening, installment, rate_month, drawdown=0.0, ref="LN-2300"):
        self.o, self.i, self.r, self.d, self.ref = opening, installment, rate_month, drawdown, ref

    def row(self, month_no):
        interest = round(self.o * self.r, 2)
        capital = round(self.i - interest, 2)
        closing = round(self.o + self.d - capital, 2)
        r = {"month": f"{month_no:02d} - 2026", "opening": self.o,
             "drawdown": self.d, "interest 11.5%/12": interest,
             "installment": self.i, "capital repaid": capital,
             "closing": closing, "reference": f"{self.ref}-{month_no:02d}"}
        self.o = closing
        return r


def _loan_chunk(rows, totals=None):
    return {"sheet": "Loan Amortisation", "kind": "loan_schedule",
            "schedule": {"headers": ["month", "opening", "drawdown", "interest",
                                     "installment", "capital repaid", "closing",
                                     "reference"],
                         "rows": rows, "totals": totals or {}},
            "rows": []}


class LoanScheduleSummaryTests(unittest.TestCase):
    def test_sections_split_on_month_reset_and_summary_block(self):
        a = _Amort(100000.0, 5000.0, 0.115 / 12)
        rows = [a.row(m) for m in (1, 2)]
        # same account ref, month resets → second tranche/section
        b = _Amort(50000.0, 3000.0, 0.115 / 12, drawdown=50000.0)
        rows += [b.row(m) for m in (1, 2)]
        close_total = round(rows[-1]["closing"] + rows[1]["closing"], 2)
        interest_total = round(sum(r["interest 11.5%/12"] for r in rows), 2)
        capital_total = round(sum(r["capital repaid"] for r in rows), 2)
        inst_total = round(sum(r["installment"] for r in rows), 2)
        totals = {"Total interest charged FY2026 — drawdown": interest_total,
                  "Total capital repaid FY2026 — drawdown": capital_total,
                  "Total installments paid (agrees to TB cash 1000) — drawdown": inst_total}
        rows = rows + [
            {"month": "Borrowings at 31 December 2026 (TB 2300 + 2310)", "opening": close_total},
            {"month": "Current portion (capital due 2027, per projection)", "opening": capital_total},
            {"month": "Non-current portion", "opening": round(close_total - capital_total, 2)},
        ]
        ds = {"schedules": {"supporting_schedule": [_loan_chunk(rows, totals)]}}
        s = loan_schedule_summary(ds)
        self.assertIsNotNone(s)
        self.assertEqual(len(s["sections"]), 2)          # month reset → 2 sections
        self.assertEqual(s["sections"][0]["account_ref"], "LN-2300")
        self.assertEqual(s["sections"][1]["account_ref"], "LN-2300")
        self.assertEqual(s["closing_total"], close_total)
        self.assertEqual(s["interest_total"], interest_total)
        self.assertEqual(s["capital_total"], capital_total)
        self.assertEqual(s["installments_total"], inst_total)
        self.assertEqual(s["current_portion"], capital_total)
        self.assertEqual(s["non_current_portion"], round(close_total - capital_total, 2))
        self.assertEqual(s["foot_errors"], [])

    def test_section_total_rows_do_not_clobber_summary(self):
        rows = []
        a = _Amort(100000.0, 5000.0, 0.115 / 12)
        rows += [a.row(m) for m in (1, 2)]
        rows.append({k: "TOTAL 2026" if k == "month" else "" for k in rows[0]})
        totals = {"TOTAL 2026 — closing": 999999.99,   # per-section total, must be skipped
                  "Total interest charged FY2026 — drawdown": 1878.68}
        ds = {"schedules": {"supporting_schedule": [_loan_chunk(rows, totals)]}}
        s = loan_schedule_summary(ds)
        self.assertEqual(s["interest_total"], 1878.68)
        self.assertNotEqual(s.get("borrowings_total"), 999999.99)


def _register_chunk(rows):
    return {"sheet": "Fixed Asset Register", "kind": "asset_register",
            "schedule": {"headers": ["asset code", "class", "description",
                                     "cost", "dep. charge 2026", "disposal details"],
                         "rows": rows, "totals": {}},
            "rows": []}


class RegisterExtractionTests(unittest.TestCase):
    def test_assets_parsed_and_junk_rejected(self):
        rows = [
            {"asset code": "FA-001", "class": "Land & buildings",
             "description": "Land - industrial erf", "cost": 2000000.0,
             "dep. charge 2026": 0.0, "disposal details": ""},
            {"asset code": "FA-002", "class": "Land & buildings",
             "description": "Workshop buildings", "cost": 2850000.0,
             "dep. charge 2026": 57000.0, "disposal details": ""},
            {"asset code": "FA-090", "class": "Plant & machinery",
             "description": "CAT 428 TLB backhoe loader", "cost": 2600000.0,
             "dep. charge 2026": 390000.0,
             "disposal details": "Disposed 2026-08-31; proceeds 215000"},
            # junk rows from the register's own roll-forward/allocation blocks
            {"asset code": "Cost at 31 Dec 2026", "class": "",
             "description": "14950000.0", "cost": 460000.0,
             "dep. charge 2026": None, "disposal details": ""},
            {"asset code": "Office assets depreciation -> admin", "class": "",
             "description": "", "cost": 97000.0,
             "dep. charge 2026": None, "disposal details": ""},
            {"asset code": "FA-010", "class": "Plant & machinery",
             "description": "negative cost row", "cost": -221041.67,
             "dep. charge 2026": None, "disposal details": ""},
        ]
        ds = {"schedules": {"supporting_schedule": [_register_chunk(rows)]}}
        assets = assets_from_dataset(ds)
        self.assertEqual(len(assets), 3)                       # junk rejected
        t = register_totals(ds)
        self.assertEqual(t["gross_cost"], 4850000.0)           # active only
        self.assertEqual(t["depreciable_cost"], 2850000.0)     # land excluded by NAME
        self.assertEqual(t["depreciation_charge"], 447000.0)   # incl. disposed asset


class LoanAmortisationTestTests(unittest.TestCase):
    def _dataset(self, current_portion, draft_current=None):
        a = _Amort(100000.0, 5000.0, 0.115 / 12)
        rows = [a.row(m) for m in (1, 2)]
        closing = rows[-1]["closing"]
        interest = round(sum(r["interest 11.5%/12"] for r in rows), 2)
        capital = round(sum(r["capital repaid"] for r in rows), 2)
        inst = round(sum(r["installment"] for r in rows), 2)
        totals = {"Total interest charged FY2026 — drawdown": interest,
                  "Total capital repaid FY2026 — drawdown": capital,
                  "Total installments paid — drawdown": inst}
        rows += [{"month": "Borrowings at 31 December 2026 (TB 2300 + 2310)",
                  "opening": closing},
                 {"month": "Current portion (capital due 2027, per projection)",
                  "opening": current_portion}]
        ds = {"period_end": "2026-12-31",
              "schedules": {"supporting_schedule": [_loan_chunk(rows, totals)]},
              "draft_statements": [{"role": "draft_financial_position", "items": [
                  {"label": "Borrowings - current portion (note 12)",
                   "values": {"current": draft_current if draft_current is not None
                              else current_portion}}]}]}
        return ds, closing, interest

    def test_pass_when_schedule_ties_and_split_agrees(self):
        ds, closing, interest = self._dataset(4079.65)
        res = tests_modules.test_loan_amortisation(ds, _classified(closing, interest))
        self.assertEqual(res["status"], "pass")
        self.assertIn("agree", res["message"])

    def test_flag_when_draft_split_disagrees(self):
        ds, closing, interest = self._dataset(4079.65, draft_current=999999.99)
        res = tests_modules.test_loan_amortisation(ds, _classified(closing, interest))
        self.assertEqual(res["status"], "flag")
        self.assertIn("current portion", res["message"].lower())
        fig = res["metrics"]
        self.assertEqual(fig["draft_current_portion"], 999999.99)
        self.assertLess(fig["schedule_current_portion"], fig["draft_current_portion"])

    def test_flag_when_tb_does_not_tie(self):
        ds, closing, interest = self._dataset(4079.65)
        res = tests_modules.test_loan_amortisation(
            ds, _classified(closing + 5000.0, interest))
        self.assertEqual(res["status"], "flag")
        self.assertIn("closing borrowings", res["message"].lower())

    def test_skipped_without_schedule(self):
        res = tests_modules.test_loan_amortisation({"period_end": "2026-12-31"},
                                                   _classified(100.0, 100.0))
        self.assertEqual(res["status"], "skipped")


class ClassTotalSemanticsTests(unittest.TestCase):
    def test_credit_normal_classes_come_back_positive(self):
        self.assertEqual(class_total({"payables": _class(6818078.85)}, "payables"),
                         6818078.85)
        # a debit-normal class (dividends) comes back NEGATIVE — the PA-06
        # equity closure subtracts its absolute value
        self.assertEqual(class_total({"dividends": _class(-400000.0)}, "dividends"),
                         -400000.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
