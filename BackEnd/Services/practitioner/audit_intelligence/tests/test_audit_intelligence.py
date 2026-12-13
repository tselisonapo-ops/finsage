"""AI Audit Intelligence — analytical engine unit tests.

Covers the PURE layers (plan Rule 7 — test before proceeding):
    * account classification + ratio/comparative analytics
    * external document parsers (trial balance, general ledger, layout)
    * upload validation
    * the deterministic analytical engine end-to-end on a synthetic dataset
    * risk scoring, assertion mapping and ISA resolution
    * the rule-based AI explanation provider

Run:  python3 BackEnd/Services/practitioner/audit_intelligence/tests/test_audit_intelligence.py
(The file stubs `flask` so the pure modules import cleanly without the runtime
stack; persistence-layer tests belong to integration testing on a real DB.)
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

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

REPO_ROOT = Path(__file__).resolve().parents[5]
for p in (str(REPO_ROOT), str(REPO_ROOT / "BackEnd")):
    if p not in sys.path:
        sys.path.insert(0, p)

from BackEnd.Services.practitioner.audit_intelligence.accounting_data import (  # noqa: E402
    classify_account,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import (  # noqa: E402
    classify_tb, compute_ratio_set, horizontal_analysis, class_total,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics import tests_ledger  # noqa: E402
from BackEnd.Services.practitioner.audit_intelligence.analytics import tests_modules  # noqa: E402
from BackEnd.Services.practitioner.audit_intelligence.analytics import tests_financial  # noqa: E402
from BackEnd.Services.practitioner.audit_intelligence.analytics.engine import run_analysis  # noqa: E402
from BackEnd.Services.practitioner.audit_intelligence.ingestion import (  # noqa: E402
    parse_trial_balance_table, parse_general_ledger_table, detect_layout,
    validate_upload, parse_tabular_document,
)
from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (  # noqa: E402
    _aggregate_tb, _normalise_external_journals, reconcile_external_documents,
)
from BackEnd.Services.practitioner.audit_intelligence.risk_engine import (  # noqa: E402
    score_finding, resolve_assertions, resolve_isa_refs, apply_risk_scoring,
)
from BackEnd.Services.practitioner.audit_intelligence.ai_explanations import (  # noqa: E402
    RuleBasedProvider,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics import tests_payroll  # noqa: E402
from BackEnd.Services.practitioner.audit_intelligence.analytics import tests_inventory  # noqa: E402


CREDIT_NORMAL_CODES = {"PL_4000", "BS_CL_2100", "BS_NCL_2500", "BS_CL_2300",
                       "BS_EQ_3000", "BS_NCA_1510"}


def tb_row(code, name, balance):
    """balance>0 means a positive closing balance in natural sign convention:
    debit-normal codes carry it as debit, credit-normal codes as credit."""
    if code in CREDIT_NORMAL_CODES:
        return {"account_code": code, "account_name": name,
                "debit": 0.0, "credit": abs(balance), "balance": -abs(balance)}
    return {"account_code": code, "account_name": name,
            "debit": abs(balance), "credit": 0.0, "balance": abs(balance)}


def make_dataset(*, revenue=1_000_000, prior_revenue=800_000, ar=150_000, prior_ar=100_000,
                 inv=80_000, prior_inv=70_000, cash=60_000, payables=90_000, loans=120_000,
                 equity=300_000, ppe=250_000, accum_dep=60_000, dep_exp=25_000, cogs=600_000,
                 opex=150_000, payroll=100_000, provisions=10_000, journals=None,
                 extra_current=None, extra_prior=None, period_end="2025-12-31"):
    current = [
        tb_row("PL_4000", "Sales revenue", -revenue),
        tb_row("PL_5000", "Cost of sales", cogs),
        tb_row("PL_6000", "Operating expenses", opex),
        tb_row("PL_7000", "Salaries and wages", payroll),
        tb_row("PL_7100", "Depreciation charge", dep_exp),
        tb_row("BS_CA_1100", "Trade receivables", ar),
        tb_row("BS_CA_1200", "Inventory", inv),
        tb_row("BS_CA_1000", "Bank and cash", cash),
        tb_row("BS_CL_2100", "Trade payables", payables),
        tb_row("BS_NCL_2500", "Bank loans", loans),
        tb_row("BS_CL_2300", "Provisions", provisions),
        tb_row("BS_EQ_3000", "Share capital and retained earnings", equity),
        tb_row("BS_NCA_1500", "Plant and equipment", ppe),
        tb_row("BS_NCA_1510", "Accumulated depreciation", accum_dep),
    ] + (extra_current or [])
    prior = [
        tb_row("PL_4000", "Sales revenue", -prior_revenue),
        tb_row("PL_5000", "Cost of sales", 480_000),
        tb_row("PL_6000", "Operating expenses", 140_000),
        tb_row("PL_7000", "Salaries and wages", 95_000),
        tb_row("PL_7100", "Depreciation charge", 24_000),
        tb_row("BS_CA_1100", "Trade receivables", prior_ar),
        tb_row("BS_CA_1200", "Inventory", prior_inv),
        tb_row("BS_CA_1000", "Bank and cash", 70_000),
        tb_row("BS_CL_2100", "Trade payables", 85_000),
        tb_row("BS_NCL_2500", "Bank loans", 130_000),
        tb_row("BS_CL_2300", "Provisions", 12_000),
        tb_row("BS_EQ_3000", "Share capital and retained earnings", 280_000),
        tb_row("BS_NCA_1500", "Plant and equipment", 230_000),
        tb_row("BS_NCA_1510", "Accumulated depreciation", 36_000),
    ] + (extra_prior or [])
    coa_map = {
        "PL_4000": {"name": "Sales revenue", "section": "REVENUE", "role": "revenue"},
        "BS_CA_1100": {"name": "Trade receivables", "section": "CURRENT ASSET", "role": "receivables"},
        "BS_CA_1200": {"name": "Inventory", "section": "CURRENT ASSET", "role": "inventory"},
        "BS_CA_1000": {"name": "Bank and cash", "section": "CURRENT ASSET", "role": "cash"},
        "BS_CL_2100": {"name": "Trade payables", "section": "CURRENT LIABILITY", "role": "payables"},
        "BS_NCL_2500": {"name": "Bank loans", "section": "NON-CURRENT LIABILITY", "role": "loans"},
        "BS_CL_2300": {"name": "Provisions", "section": "CURRENT LIABILITY", "role": "provisions"},
        "BS_EQ_3000": {"name": "Equity", "section": "EQUITY", "role": "equity"},
        "BS_NCA_1500": {"name": "Plant and equipment", "section": "NON-CURRENT ASSET", "role": "fixed_assets"},
        "BS_NCA_1510": {"name": "Accumulated depreciation", "section": "NON-CURRENT ASSET", "role": "accum_depreciation"},
        "PL_5000": {"name": "Cost of sales", "section": "COST OF SALES", "role": "cogs"},
        "PL_6000": {"name": "Operating expenses", "section": "OPERATING EXPENSE", "role": "opex"},
        "PL_7000": {"name": "Salaries and wages", "section": "OPERATING EXPENSE", "role": "payroll"},
        "PL_7100": {"name": "Depreciation charge", "section": "OPERATING EXPENSE", "role": "depreciation"},
    }
    return {
        "mode": "integrated",
        "target_company_id": 42,
        "period_end": period_end,
        "prior_period_ends": ["2024-12-31"],
        "coa_map": coa_map,
        "manual_mappings": {},
        "trial_balance": current,
        "prior_trial_balances": {"2024-12-31": prior},
        "journals": journals or [],
        "validation": {"all_ok": True, "discrepancy_count": 0},
    }


def jr(jid, date_str, lines, ref=None, desc="Journal", source=None, is_reversal=False,
       reversal_of=None, created_at="2025-06-15T10:00:00"):
    return {
        "id": jid, "date": date_str, "ref": ref or f"J-{jid}", "description": desc,
        "is_reversal": is_reversal, "reversal_of_journal_id": reversal_of,
        "reversed_by_journal_id": None, "source": source, "created_at": created_at,
        "lines": [{"account_code": a, "description": d, "debit": dr, "credit": cr,
                   "source": None, "source_id": None} for a, d, dr, cr in lines],
    }


class TestClassification(unittest.TestCase):
    def test_name_rules(self):
        self.assertEqual(classify_account("4000", "Sales revenue"), "revenue")
        self.assertEqual(classify_account("5000", "Cost of sales"), "cogs")
        self.assertEqual(classify_account("7100", "Depreciation charge"), "depreciation")
        self.assertEqual(classify_account("2100", "Accounts payable"), "payables")
        self.assertEqual(classify_account("2500", "Bank loans"), "loans")

    def test_coa_role_precedence(self):
        self.assertEqual(classify_account("9999", "Mystery", {"role": "inventory"}), "inventory")

    def test_manual_override_wins(self):
        self.assertEqual(classify_account("9999", "Suspense", None,
                                          {"classification": "other"}), "other")


class TestRatios(unittest.TestCase):
    def setUp(self):
        self.ds = make_dataset()
        self.classified = classify_tb(self.ds["trial_balance"], self.ds["coa_map"])
        self.prior = classify_tb(self.ds["prior_trial_balances"]["2024-12-31"], self.ds["coa_map"])

    def test_revenue_aggregation(self):
        self.assertEqual(class_total(self.classified, "revenue"), 1_000_000.0)

    def test_margin_ratios(self):
        r = compute_ratio_set(self.classified, self.prior)
        gm = r["gross_profit_margin"]["value"]
        self.assertIsNotNone(gm)
        self.assertAlmostEqual(gm, 0.40, places=2)
        self.assertEqual(r["derived"]["revenue"], 1_000_000.0)
        self.assertIn("prior_derived", r)

    def test_current_ratio(self):
        r = compute_ratio_set(self.classified)
        cr = r["current_ratio"]["value"]
        self.assertIsNotNone(cr)
        # CA = 150000 + 80000 + 60000 = 290000; CL = 90000 + 10000 = 100000
        self.assertAlmostEqual(cr, 2.90, places=2)

    def test_horizontal_flags_growth(self):
        h = horizontal_analysis(self.ds["trial_balance"],
                                self.ds["prior_trial_balances"]["2024-12-31"],
                                self.ds["coa_map"], {}, 600_000.0)
        rev = next(x for x in h["rows"] if x["account_code"] == "PL_4000")
        # credit-normal balances are stored negative in the TB convention, so
        # growth shows as a negative movement with the same magnitude
        self.assertAlmostEqual(abs(rev["movement"]), 200_000.0, places=1)
        self.assertAlmostEqual(abs(rev["movement_pct"]), 25.0, places=1)
        self.assertTrue(rev["notable"])


class TestParsers(unittest.TestCase):
    def test_detect_and_parse_trial_balance(self):
        rows = [
            ["Account", "Account name", "Debit", "Credit"],
            ["1000", "Bank", "10,000.00", ""],
            ["4000", "Revenue", "", "10,000.00"],
        ]
        self.assertEqual(detect_layout(rows), "trial_balance")
        out = parse_trial_balance_table(rows)
        self.assertEqual(len(out["trial_balance"]), 2)
        self.assertAlmostEqual(out["totals"]["debit"], 10000.0, places=2)
        self.assertEqual(out["warnings"], [])

    def test_unbalanced_tb_warns(self):
        rows = [["Account", "Debit", "Credit"],
                ["1000", "5,000", ""],
                ["4000", "", "4,000"]]
        out = parse_trial_balance_table(rows)
        self.assertTrue(any("does not balance" in w for w in out["warnings"]))

    def test_general_ledger_parse(self):
        rows = [
            ["Date", "Reference", "Account", "Description", "Debit", "Credit"],
            ["2025-03-01", "J-1", "1000", "Sale", "", "5,000"],
            ["2025-03-01", "J-1", "4000", "Sale", "5,000", ""],
            ["2025-03-02", "J-2", "5000", "Purchase", "1,200", ""],
            ["2025-03-02", "J-2", "2000", "Purchase", "", "1,200"],
        ]
        self.assertEqual(detect_layout(rows), "general_ledger")
        out = parse_general_ledger_table(rows)
        self.assertEqual(len(out["journals"]), 2)
        self.assertEqual(out["totals"]["journals"], 2)
        self.assertEqual(out["warnings"], [])

    def test_upload_validation(self):
        self.assertTrue(validate_upload("evil.exe", b"payload"))
        self.assertTrue(validate_upload("empty.csv", b""))
        self.assertTrue(validate_upload("big.csv", b"x" * (26 * 1024 * 1024)))
        self.assertIsNone(validate_upload("tb.csv", b"a,b\n1,2\n"))

    def test_external_aggregation(self):
        tb = [{"account_code": "1000", "debit": 100, "credit": 0, "balance": 100},
              {"account_code": "1000", "debit": 50, "credit": 0, "balance": 50}]
        agg = _aggregate_tb(tb)
        self.assertEqual(len(agg), 1)
        self.assertEqual(agg[0]["debit"], 150.0)
        gl = [{"journal_ref": "J1", "date": "2025-01-01", "account_code": "1000",
               "debit": 10, "credit": 0},
              {"journal_ref": "J1", "date": "2025-01-01", "account_code": "4000",
               "debit": 0, "credit": 10}]
        journals = _normalise_external_journals(gl)
        self.assertEqual(len(journals), 1)
        self.assertEqual(len(journals[0]["lines"]), 2)

    def test_parse_tabular_document_csv(self):
        out = parse_tabular_document("tb.csv", b"Account,Debit,Credit\n1000,100,\n4000,,100\n")
        self.assertEqual(out["parse_status"], "parsed")
        self.assertEqual((out["data_json"].get("trial_balance") or [{}])[0]["account_code"], "1000")


class TestEngine(unittest.TestCase):
    def _run(self, ds):
        return run_analysis(ds, extras={}, module_set=None)

    def test_clean_dataset_passes(self):
        out = self._run(make_dataset())
        self.assertEqual(out["summary"]["data_mode"], "integrated")
        flagged = {r["test_id"] for r in out["results"] if r["status"] == "flag"}
        # Revenue growth 25% > 20% threshold → REV-01 must flag
        self.assertIn("REV-01", flagged)
        # AR growth 50% vs revenue 25% → REV-02 must flag
        self.assertIn("REV-02", flagged)
        self.assertGreater(out["summary"]["findings_count"], 0)
        # every finding carries the §10.5 structure
        f = out["findings"][0]
        for key in ("title", "risk_category", "risk_rating", "description", "accounts_affected",
                    "supporting_figures", "assertions", "isa_refs", "suggested_procedures"):
            self.assertIn(key, f)

    def test_manual_journal_to_revenue_flags(self):
        ds = make_dataset(journals=[
            jr(1, "2025-12-30", [("PL_4000", "manual revenue", 0, 50_000),
                                 ("BS_CA_1100", "dr", 50_000, 0)], source="manual")
        ])
        out = self._run(ds)
        flagged = {r["test_id"] for r in out["results"] if r["status"] == "flag"}
        self.assertIn("JE-01", flagged)
        je01 = next(r for r in out["results"] if r["test_id"] == "JE-01")
        self.assertEqual(je01["metrics"]["manual_journals_to_revenue"], 1)

    def test_quick_reversal_and_round_numbers(self):
        ds = make_dataset(journals=[
            jr(1, "2025-05-01", [("BS_CA_1000", "", 40_000, 0), ("BS_NCL_2500", "", 0, 40_000)],
               desc="round loan drawdown"),
            jr(2, "2025-05-10", [("BS_NCL_2500", "", 40_000, 0), ("BS_CA_1000", "", 0, 40_000)],
               desc="reversal of 1", is_reversal=True, reversal_of=1),
            jr(3, "2025-07-01", [("BS_CA_1000", "", 25_000, 0), ("BS_EQ_3000", "", 0, 25_000)],
               desc="round capital injection"),
        ])
        out = self._run(ds)
        flagged = {r["test_id"] for r in out["results"] if r["status"] == "flag"}
        self.assertIn("JE-05", flagged)  # reversed within 30 days
        self.assertIn("JE-03", flagged)  # round numbers >= 10000

    def test_going_concern_critical(self):
        ds = make_dataset(revenue=100_000, cogs=180_000, opex=60_000, payroll=40_000,
                          cash=5_000, payables=150_000, equity=-50_000, loans=200_000,
                          dep_exp=5_000, ar=20_000, inv=10_000, provisions=2_000,
                          prior_revenue=110_000)
        out = self._run(ds)
        gc = next(r for r in out["results"] if r["test_id"] == "GC-01")
        self.assertEqual(gc["status"], "flag")
        self.assertEqual(gc["severity"], "critical")
        self.assertTrue(gc["finding"])

    def test_external_mode_runs(self):
        ds = make_dataset()
        ds["mode"] = "external"
        ds["journals"] = []
        out = self._run(ds)
        self.assertEqual(out["summary"]["data_mode"], "external")
        statuses = {r["status"] for r in out["results"]}
        self.assertIn("pass", statuses)

    def test_reproducibility(self):
        ds = make_dataset()
        a = self._run(dict(ds))
        b = self._run(dict(ds))
        self.assertEqual(a["summary"]["tests_run"], b["summary"]["tests_run"])
        fa = sorted((r["test_id"], r["status"]) for r in a["results"])
        fb = sorted((r["test_id"], r["status"]) for r in b["results"])
        self.assertEqual(fa, fb)


class TestRiskEngine(unittest.TestCase):
    def test_score_by_materiality(self):
        m = {"overall": 100_000}
        self.assertEqual(score_finding(150_000, m), "critical")
        self.assertEqual(score_finding(60_000, m), "high")
        self.assertEqual(score_finding(20_000, m), "medium")
        self.assertEqual(score_finding(8_000, m), "low")
        self.assertEqual(score_finding(1_000, m), "informational")

    def test_fraud_escalation(self):
        self.assertEqual(score_finding(8_000, {"overall": 100_000},
                                       fraud_relevant=True), "medium")

    def test_assertions_and_isa(self):
        a = resolve_assertions("revenue_recognition")
        self.assertIn("occurrence", a)
        refs = resolve_isa_refs("revenue_recognition")
        self.assertTrue(any(r["standard"] == "ISA 240" for r in refs))
        self.assertTrue(all(r.get("note") for r in refs))

    def test_apply_scoring_fills_defaults(self):
        f = {"title": "x", "risk_category": "journal_entry", "financial_impact": 150_000.0}
        out = apply_risk_scoring(f, {"overall": 100_000})
        self.assertEqual(out["risk_rating"], "critical")
        self.assertTrue(out["assertions"])
        self.assertTrue(out["isa_refs"])
        self.assertTrue(out["suggested_procedures"])


class TestAIProvider(unittest.TestCase):
    def test_rule_based_explanation(self):
        p = RuleBasedProvider()
        f = {"risk_category": "revenue_recognition", "financial_impact": 12_345.5,
             "supporting_figures": {"growth_pct": 25.0},
             "alternative_explanations": ["Genuine expansion"]}
        out = p.explain_finding(f)
        self.assertIn("12,345.50", out["explanation"])
        self.assertEqual(out["alternative_explanations"], ["Genuine expansion"])

    def test_rule_based_summary(self):
        p = RuleBasedProvider()
        s = {"data_mode": "integrated", "period_end": "2025-12-31", "tests_run": 20,
             "tests_by_status": {"pass": 15, "flag": 4, "skipped": 1, "error": 0},
             "findings_count": 4, "findings_by_rating": {"high": 2, "medium": 2},
             "data_discrepancies": 1}
        text = p.summarise_run(s)
        self.assertIn("discrepanc", text.lower())


class TestModuleExtras(unittest.TestCase):
    def test_fixed_assets_register_mismatch(self):
        ds = make_dataset()
        extras = {"assets": [{"id": 1, "cost": 999_999.0, "status": "active",
                              "asset_code": "A-1", "asset_name": "Machine",
                              "useful_life_months": 60}]}
        classified = classify_tb(ds["trial_balance"], ds["coa_map"])
        prior = classify_tb(ds["prior_trial_balances"]["2024-12-31"], ds["coa_map"])
        res = tests_modules.test_fixed_assets(ds, classified, extras, prior)
        self.assertEqual(res["status"], "flag")

    def test_duplicate_invoice_detection(self):
        ds = make_dataset()
        extras = {"invoices": [
            {"id": 1, "number": "INV-1", "customer_id": 7, "invoice_date": "2025-11-01",
             "total_amount": 25_000, "status": "posted"},
            {"id": 2, "number": "INV-2", "customer_id": 7, "invoice_date": "2025-11-05",
             "total_amount": 25_000, "status": "posted"},
        ]}
        res = tests_ledger.test_duplicate_invoices(ds, extras)
        self.assertEqual(res["status"], "flag")
        self.assertEqual(res["metrics"]["duplicate_groups"], 1)


class TestFinancialTests(unittest.TestCase):
    def setUp(self):
        self.ds = make_dataset()
        self.classified = classify_tb(self.ds["trial_balance"], self.ds["coa_map"])
        self.prior = classify_tb(self.ds["prior_trial_balances"]["2024-12-31"], self.ds["coa_map"])

    def test_year_end_concentration(self):
        extras = {"invoices": [
            {"id": i, "number": f"INV-{i}", "customer_id": 1,
             "invoice_date": f"2025-12-{str(1 + (i % 28)).zfill(2)}",
             "total_amount": 5_000, "status": "posted"} for i in range(30)]}
        res = tests_financial.test_year_end_sales(self.ds, self.classified, extras)
        self.assertEqual(res["status"], "flag")

    def test_beneish_skips_without_prior(self):
        res = tests_financial.test_beneish_mscore(self.ds, self.classified, None)
        self.assertEqual(res["status"], "skipped")

    def test_beneish_runs_with_prior(self):
        res = tests_financial.test_beneish_mscore(self.ds, self.classified, self.prior)
        self.assertIn(res["status"], ("pass", "flag"))
        self.assertIn("m_score", res["metrics"])

    def test_provision_decline_flags(self):
        res = tests_financial.test_provision_declines(self.ds, self.classified, self.prior)
        self.assertEqual(res["status"], "flag")


class TestSampling(unittest.TestCase):
    def _population(self, n=100, base=1000.0):
        from BackEnd.Services.practitioner.audit_intelligence.analytics.sampling import build_population
        return build_population("journals", [
            {"id": i, "ref": f"J-{i}", "gross_amount": base + (i % 7) * 137.5}
            for i in range(1, n + 1)])

    def test_mus_sample_size_formula(self):
        from BackEnd.Services.practitioner.audit_intelligence.analytics.sampling import mus_sample_size
        s = mus_sample_size(2_000_000, 200_000, 0.0, confidence_factor=3.0)
        # n = ceil(2,000,000 x 3 / 200,000) = 30
        self.assertEqual(s["sample_size"], 30)
        self.assertAlmostEqual(s["sampling_interval"], round(2_000_000 / 30, 2), places=1)

    def test_mus_size_rejects_bad_inputs(self):
        from BackEnd.Services.practitioner.audit_intelligence.analytics.sampling import mus_sample_size
        with self.assertRaises(ValueError):
            mus_sample_size(1_000_000, 0, 0)
        with self.assertRaises(ValueError):
            mus_sample_size(1_000_000, 100_000, 80_000)  # EM x 1.5 >= TM

    def test_mus_selection_is_deterministic_and_covers_value(self):
        from BackEnd.Services.practitioner.audit_intelligence.analytics.sampling import mus_select
        pop = self._population(100, 2000.0)  # total = 200,000 + variance
        a = mus_select(pop, 10, seed=42)
        b = mus_select(pop, 10, seed=42)
        c = mus_select(pop, 10, seed=43)
        self.assertEqual([i["ref"] for i in a["items"]], [i["ref"] for i in b["items"]])
        self.assertNotEqual([i["ref"] for i in a["items"]], [i["ref"] for i in c["items"]])
        self.assertEqual(a["sample_size"], 10)
        for it in a["items"]:
            self.assertTrue(it["coverage"] is not None)
        # no duplicate selection of the same record
        refs = [i["ref"] for i in a["items"]]
        self.assertEqual(len(refs), len(set(refs)))

    def test_mus_evaluation_projection_and_conclusion(self):
        from BackEnd.Services.practitioner.audit_intelligence.analytics.sampling import mus_select, mus_evaluate
        pop = self._population(100, 2000.0)
        sel = mus_select(pop, 10, seed=7)
        # one misstated item: book 2000, audited 1000 -> taint 0.5
        items = sel["items"]
        self.assertTrue(items)
        items[0]["audited_amount"] = items[0]["amount"] / 2
        ev_ok = mus_evaluate({"items": items, "sampling_interval": sel["sampling_interval"]}, 10_000_000)
        self.assertEqual(ev_ok["errors_found"], 1)
        self.assertEqual(ev_ok["items_evaluated"], 1)
        self.assertIn("accepted", ev_ok["conclusion"])
        ev_bad = mus_evaluate({"items": items, "sampling_interval": sel["sampling_interval"]}, 1.0)
        self.assertIn("NOT accepted", ev_bad["conclusion"])
        self.assertGreater(ev_bad["projected_misstatement"], 0)

    def test_random_sample_deterministic(self):
        from BackEnd.Services.practitioner.audit_intelligence.analytics.sampling import random_sample
        pop = self._population(50)
        a = random_sample(pop, 5, seed=11)
        b = random_sample(pop, 5, seed=11)
        c = random_sample(pop, 5, seed=12)
        self.assertEqual([i["ref"] for i in a["items"]], [i["ref"] for i in b["items"]])
        self.assertNotEqual([i["ref"] for i in a["items"]], [i["ref"] for i in c["items"]])

    def test_stratify(self):
        from BackEnd.Services.practitioner.audit_intelligence.analytics.sampling import stratify
        pop = self._population(30, 5000.0)
        st = stratify(pop)
        counts = sum(s["count"] for s in st["strata"])
        self.assertEqual(counts, 30)


class TestPayrollTests(unittest.TestCase):
    def _extras(self):
        employees = [
            {"id": 1, "employee_no": "E1", "id_number": "ID-1", "tax_number": "TAX-1",
             "email": "a@x.com", "employment_status": "active"},
            {"id": 2, "employee_no": "E2", "id_number": "ID-1", "tax_number": "TAX-2",
             "email": "b@x.com", "employment_status": "active"},   # duplicate ID-1
            {"id": 3, "employee_no": "E3", "id_number": "ID-3", "tax_number": "TAX-3",
             "email": "c@x.com", "employment_status": "active"},
        ] + [{"id": i, "employee_no": f"E{i}", "id_number": f"ID-{i}",
              "tax_number": f"TAX-{i}", "email": f"e{i}@x.com",
              "employment_status": "active"} for i in range(4, 10)]
        return {
            "payroll_employees": employees,
            "payroll_bank_accounts": [
                {"id": 1, "employee_id": 1, "account_number": "ACC-111"},
                {"id": 2, "employee_id": 2, "account_number": "ACC-111"},  # shared
                {"id": 3, "employee_id": 3, "account_number": "ACC-222"},
            ],
            "payroll_runs": [{"id": 501, "period_end": "2025-12-31", "status": "posted",
                              "posted_journal_id": 9001, "net_pay": 40000}],
            "payroll_run_employees": [{"id": 1, "payroll_run_id": 501,
                                       "employee_id": i,
                                       "net_pay": 5000.0 if i % 5 else 50000.0}
                                      for i in range(1, 11)],
        }

    def test_duplicate_identifiers_flag(self):
        res = tests_payroll.test_duplicate_employee_identifiers(make_dataset(), self._extras())
        self.assertEqual(res["status"], "flag")
        self.assertEqual(res["metrics"]["duplicate_identifier_groups"], 1)

    def test_shared_bank_accounts_flag(self):
        res = tests_payroll.test_shared_bank_accounts(make_dataset(), self._extras())
        self.assertEqual(res["status"], "flag")
        self.assertEqual(res["metrics"]["shared_accounts"], 1)

    def test_net_pay_outlier_flag(self):
        res = tests_payroll.test_net_pay_outliers(make_dataset(), self._extras())
        self.assertEqual(res["status"], "flag")
        self.assertEqual(res["metrics"]["outliers"], 2)

    def test_unposted_runs_flag(self):
        ex = self._extras()
        ex["payroll_runs"][0]["status"] = "draft"
        ex["payroll_runs"][0]["posted_journal_id"] = None
        res = tests_payroll.test_unposted_payroll_runs(make_dataset(), ex)
        self.assertEqual(res["status"], "flag")


class TestInventoryTests(unittest.TestCase):
    def _extras(self):
        txs = [
            {"id": 1, "tx_date": "2025-01-05", "tx_type": "receipt"},
            {"id": 2, "tx_date": "2025-02-05", "tx_type": "issue"},
            {"id": 3, "tx_date": "2025-03-05", "tx_type": "issue"},  # drives negative
        ]
        lines = [
            {"id": 1, "tx_id": 1, "item_id": 10, "qty": 100, "unit_cost": 10.0},
            {"id": 2, "tx_id": 2, "item_id": 10, "qty": 120, "unit_cost": 10.0},
            {"id": 3, "tx_id": 3, "item_id": 10, "qty": 5, "unit_cost": 10.0},
        ]
        stocktake = [
            {"id": 1, "item_id": 10, "system_qty": 100, "counted_qty": 95,
             "variance_qty": -5, "variance_value": -50.0},
        ]
        return {"inventory_tx": txs, "inventory_tx_lines": lines,
                "inventory_stocktake_lines": stocktake,
                "inventory_items": [{"id": 10, "name": "Widget"}]}

    def test_negative_stock_flag(self):
        res = tests_inventory.test_negative_stock(make_dataset(), self._extras())
        self.assertEqual(res["status"], "flag")
        self.assertEqual(res["metrics"]["items_going_negative"], 1)

    def test_stocktake_variance_flag(self):
        res = tests_inventory.test_stocktake_variances(make_dataset(), self._extras())
        self.assertEqual(res["status"], "flag")

    def test_unit_cost_anomalies(self):
        ex = {"inventory_tx": [{"id": 1, "tx_date": "2025-01-01", "tx_type": "receipt"}],
              "inventory_tx_lines": [
                  {"id": i, "tx_id": 1, "item_id": 5, "qty": 10, "unit_cost": 100.0}
                  for i in range(6)] + [
                  {"id": 99, "tx_id": 1, "item_id": 5, "qty": 10, "unit_cost": 9900.0}]}
        res = tests_inventory.test_unit_cost_anomalies(make_dataset(), ex)
        self.assertEqual(res["status"], "flag")
        self.assertEqual(res["metrics"]["cost_outliers"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)


# ═════════════════════════════════════════════════════════════════════════════
# Completion-pass tests (2026-12-13): PDF/DOCX parsing, OCR envelope, cross-
# document reconciliation, monthly/quarterly comparatives, isolation forest,
# change-impact procedures mapping, rate limiter, ISA library completeness.
# ═════════════════════════════════════════════════════════════════════════════
class TestComparativePeriods(unittest.TestCase):
    """Phase 3 completion: auto-derived monthly/quarterly/FY comparatives."""

    def test_month_ends_descending(self):
        from BackEnd.Services.practitioner.audit_intelligence.accounting_data import month_ends_before
        ends = month_ends_before("2025-12-31", 3)
        self.assertEqual(ends, ["2025-11-30", "2025-10-31", "2025-09-30"])

    def test_quarter_ends_cross_year(self):
        from BackEnd.Services.practitioner.audit_intelligence.accounting_data import quarter_ends_before
        ends = quarter_ends_before("2025-12-31", 5)
        self.assertEqual(ends, ["2025-09-30", "2025-06-30", "2025-03-31",
                                "2024-12-31", "2024-09-30"])

    def test_fy_ends_and_leap_anchor(self):
        from BackEnd.Services.practitioner.audit_intelligence.accounting_data import fy_ends_before
        self.assertEqual(fy_ends_before("2025-12-31", 2), ["2024-12-31", "2023-12-31"])
        self.assertEqual(fy_ends_before("2024-02-29", 2), ["2023-02-28", "2022-02-28"])

    def test_period_start_for_granularity(self):
        from BackEnd.Services.practitioner.audit_intelligence.accounting_data import _period_start_for
        self.assertEqual(_period_start_for("2025-09-30", "monthly"), "2025-09-01")
        self.assertEqual(_period_start_for("2025-09-30", "quarterly"), "2025-07-01")
        self.assertEqual(_period_start_for("2025-09-30", "fy"), "2025-01-01")

    def test_load_comparative_tbs_builds_each_period(self):
        from BackEnd.Services.practitioner.audit_intelligence.accounting_data import AccountingDataAccess
        access = AccountingDataAccess.__new__(AccountingDataAccess)
        access.firm_company_id, access.target_company_id, access.schema = 1, 2, "company_2"
        access.engagement = {}
        calls = []

        def fake_build(start, end, max_id=None, cur=None):
            calls.append((str(start), str(end)))
            return {"rows": [{"account_code": "1000", "account_name": "Cash",
                              "opening": 0.0, "debit": 10.0, "credit": 0.0,
                              "closing": 10.0}], "meta": {}}

        access.build_period_tb = fake_build  # instance override, no DB touched
        out = access.load_comparative_tbs("2025-12-31", "quarterly", 2)
        self.assertEqual(out["period_ends"], ["2025-09-30", "2025-06-30"])
        self.assertEqual(calls, [("2025-07-01", "2025-09-30"), ("2025-04-01", "2025-06-30")])
        self.assertIn("2025-09-30", out["trial_balances"])
        self.assertEqual(out["trial_balances"]["2025-09-30"][0]["closing"], 10.0)


class TestDocumentParsingPDFDOCX(unittest.TestCase):
    """Phase 5 completion: full-format parsing (PDF text, DOCX tables, OCR envelope)."""

    def _docx_tb_bytes(self) -> bytes:
        import docx as docx_mod
        import io as _io
        document = docx_mod.Document()
        table = document.add_table(rows=3, cols=3)
        for i, h in enumerate(["Account", "Debit", "Credit"]):
            table.rows[0].cells[i].text = h
        for r, (code, debit, credit) in enumerate([("1000", "1000.00", "0.00"),
                                                   ("2000", "0.00", "1000.00")], start=1):
            table.rows[r].cells[0].text = code
            table.rows[r].cells[1].text = debit
            table.rows[r].cells[2].text = credit
        buf = _io.BytesIO()
        document.save(buf)
        return buf.getvalue()

    def test_docx_trial_balance_parsed(self):
        from BackEnd.Services.practitioner.audit_intelligence.ingestion import parse_document
        result = parse_document("tb_export.docx", self._docx_tb_bytes())
        self.assertEqual(result["parse_status"], "parsed")
        self.assertEqual(result["parsed_summary"]["layout"], "trial_balance")
        self.assertEqual(len(result["data_json"]["trial_balance"]), 2)
        self.assertEqual(result["parsed_format"], "docx")

    def test_pdf_text_extracted_and_layout_flagged(self):
        from BackEnd.Services.practitioner.audit_intelligence.ingestion import parse_document
        try:
            from fpdf import FPDF
        except Exception:
            self.skipTest("fpdf2 not available for building the fixture")
        pdf = FPDF()
        pdf.add_page()
        pdf.set_font("Helvetica", size=14)
        pdf.cell(0, 10, "AUDIT INTELLIGENCE MARKER financial statements 2025")
        result = parse_document("statements.pdf", bytes(pdf.output()))
        self.assertEqual(result["parse_status"], "text_parsed")
        self.assertIn("AUDIT INTELLIGENCE MARKER", result["parsed_text"])
        self.assertEqual(result["parsed_format"], "pdf")
        self.assertTrue(result["parsed_summary"]["text_chars"] > 0)

    def test_pdf_garbage_degrades_with_warning(self):
        from BackEnd.Services.practitioner.audit_intelligence.ingestion import (
            parse_document, _read_pdf,
        )
        text, rows, warnings = _read_pdf(b"this is not a pdf")
        self.assertEqual(text, "")
        self.assertTrue(warnings)
        result = parse_document("broken.pdf", b"this is not a pdf")
        self.assertEqual(result["parse_status"], "needs_review")
        self.assertTrue(any("extraction" in w.lower() or "unavailable" in w.lower()
                            for w in result["parsed_summary"]["warnings"]))

    def test_image_ocr_envelope(self):
        from BackEnd.Services.practitioner.audit_intelligence.ingestion import parse_document
        import io as _io
        from PIL import Image
        buf = _io.BytesIO()
        Image.new("RGB", (40, 20), "white").save(buf, format="PNG")
        result = parse_document("scan.png", buf.getvalue())
        self.assertIn(result["parse_status"], ("text_parsed", "needs_review", "failed"))

    def test_text_numbers_helper(self):
        from BackEnd.Services.practitioner.audit_intelligence.ingestion import _text_numbers
        nums = _text_numbers("Revenue 1,234.50 and (500.00) and 2,000")
        self.assertIn(1234.50, nums)
        self.assertIn(-500.00, nums)
        self.assertIn(2000.0, nums)


class TestCrossDocumentReconciliation(unittest.TestCase):
    """Phase 5 completion: GL-vs-TB per-account and FS-text-vs-TB totals (§5.4)."""

    def test_balanced_gl_matches_tb(self):
        tb = [{"account_code": "1000", "debit": 5000.0, "credit": 0.0, "balance": 5000.0},
              {"account_code": "2000", "debit": 0.0, "credit": 5000.0, "balance": -5000.0}]
        gl = [{"account_code": "1000", "debit": 5000.0, "credit": 0.0},
              {"account_code": "2000", "debit": 0.0, "credit": 5000.0}]
        out = reconcile_external_documents(tb, [], gl)
        checks = {c["check"]: c for c in out["checks"]}
        self.assertTrue(checks["uploaded_tb_debit_credit_equality"]["ok"])
        self.assertTrue(checks["uploaded_gl_debit_credit_equality"]["ok"])
        self.assertTrue(checks["uploaded_gl_vs_tb_account_consistency"]["ok"])
        self.assertTrue(out["all_ok"])

    def test_partial_gl_differs_are_flagged_not_corrected(self):
        tb = [{"account_code": "1000", "debit": 5000.0, "credit": 0.0, "balance": 5000.0}]
        gl = [{"account_code": "1000", "debit": 1000.0, "credit": 0.0}]
        out = reconcile_external_documents(tb, [], gl)
        check = next(c for c in out["checks"]
                     if c["check"] == "uploaded_gl_vs_tb_account_consistency")
        self.assertFalse(check["ok"])
        self.assertEqual(check["mismatch_count"], 1)
        self.assertEqual(check["mismatches"][0]["account"], "1000")

    def test_fs_text_totals_verified_and_unverifiable(self):
        tb = [{"account_code": "1000", "debit": 5000.0, "credit": 0.0, "balance": 5000.0},
              {"account_code": "2000", "debit": 0.0, "credit": 5000.0, "balance": -5000.0}]
        verified = reconcile_external_documents(
            tb, [], [], fs_texts=[{"document_id": 7, "file_name": "fs.pdf",
                                   "text": "Total debits 5,000.00 Total credits 5,000.00"}])
        sig = verified["consistency_signals"][0]
        self.assertEqual(sig["status"], "verified")
        self.assertIn("tb_total_debits", sig["matched_totals"])
        none = reconcile_external_documents(tb, [], [], fs_texts=[
            {"document_id": 8, "file_name": "fs.pdf", "text": "Revenue 1,234.00"}])
        self.assertEqual(none["consistency_signals"][0]["status"], "tb_totals_not_found")
        empty = reconcile_external_documents(tb, [], [], fs_texts=[
            {"document_id": 9, "file_name": "fs.pdf", "text": ""}])
        self.assertEqual(empty["consistency_signals"][0]["status"], "no_extractable_text")


class TestNonFinancialSignalsAndGC(unittest.TestCase):
    """Phase 9 completion: going-concern non-financial document signals (§9.8)."""

    def test_signal_extraction(self):
        from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
            extract_non_financial_signals,
        )
        signals = extract_non_financial_signals([
            {"document_id": 4, "file_name": "prior.pdf",
             "parsed_text": "The directors noted a material uncertainty about going concern."},
            {"document_id": 5, "file_name": "empty.pdf", "parsed_text": ""},
        ])
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0]["type"], "going_concern_doubt")
        self.assertEqual(signals[0]["source_document_id"], 4)

    def test_gc_signals_only_flag_medium(self):
        dataset = make_dataset()
        dataset["non_financial_indicators"] = [
            {"type": "litigation", "detail": "pending lawsuit disclosed by management"}]
        classified = classify_tb(dataset["trial_balance"], dataset["coa_map"], {})
        result = tests_modules.test_going_concern(dataset, classified, None)
        self.assertEqual(result["status"], "flag")
        self.assertEqual(result["severity"], "medium")
        self.assertEqual(result["finding"]["title"], "Non-financial going-concern signals reported")

    def test_gc_financial_plus_non_financial(self):
        dataset = make_dataset(revenue=400_000, cogs=650_000, prior_revenue=900_000)
        dataset["non_financial_indicators"] = [{"type": "customer_loss", "detail": "major customer lost"}]
        classified = classify_tb(dataset["trial_balance"], dataset["coa_map"], {})
        result = tests_modules.test_going_concern(dataset, classified, None)
        self.assertEqual(result["status"], "flag")
        self.assertGreaterEqual(result["severity"], "high")
        self.assertIn("customer_loss", result["message"])


class TestIsolationForest(unittest.TestCase):
    """Phase 8 completion: deterministic isolation-forest scoring (§8.4)."""

    def test_outlier_scores_above_normal(self):
        from BackEnd.Services.practitioner.audit_intelligence.analytics.iforest import IsolationForest
        values = [100.0] * 100 + [9000.0]
        scores = IsolationForest(n_trees=50, sample_size=64, seed=7).fit_scores(values)
        self.assertGreater(float(scores[-1]), float(scores[0]))
        self.assertGreater(float(scores[-1]), 0.6)
        self.assertLessEqual(float(scores[0]), 0.62)

    def test_stat02_flags_outliers(self):
        journals = [jr(i, "2025-06-15", [("1000", "pay", 100.0, 0.0), ("2000", "rev", 0.0, 100.0)])
                    for i in range(1, 46)]
        journals += [jr(900 + i, "2025-06-30", [("1000", "big", 9000.0, 0.0), ("2000", "x", 0.0, 9000.0)])
                     for i in range(1, 4)]
        dataset = make_dataset(journals=journals)
        result = tests_ledger.test_isolation_forest_anomalies(dataset, {})
        self.assertEqual(result["status"], "flag")
        self.assertEqual(result["metrics"]["flagged"], 3)
        self.assertEqual(result["test_id"], "STAT-02")

    def test_stat02_skips_small_population(self):
        dataset = make_dataset(journals=[jr(i, "2025-06-15",
                                            [("1000", "p", 100.0, 0.0), ("2000", "r", 0.0, 100.0)])
                                         for i in range(1, 11)])
        result = tests_ledger.test_isolation_forest_anomalies(dataset, {})
        self.assertEqual(result["status"], "skipped")


class TestChangeImpactExtended(unittest.TestCase):
    """Phase 4 completion: impact maps to procedures, workpapers, risks + notify."""

    def setUp(self):
        from BackEnd.Services.practitioner.audit_intelligence import snapshot_service as ss
        self.ss = ss
        self._orig_list = ss.ai_data.list_findings
        self._orig_team = ss._engagement_team_user_ids

    def tearDown(self):
        self.ss.ai_data.list_findings = self._orig_list
        self.ss._engagement_team_user_ids = self._orig_team

    def test_impact_maps_procedures_workpapers_and_audience(self):
        self.ss.ai_data.list_findings = lambda *a, **k: [{
            "id": 11, "title": "Manual revenue journal", "risk_rating": "high",
            "review_status": "accepted", "accounts_affected": ["PL_4000"],
            "procedure_ids": [55, 56], "workpaper_id": 7, "audit_risk_id": 9,
        }]
        self.ss._engagement_team_user_ids = lambda *a, **k: [201, 202]
        impact = self.ss.assess_change_impact(1, 10, {
            "account_codes": ["PL_4000"], "change_type": "new_journal",
            "from_snapshot_id": 2, "to_snapshot_id": 3})
        self.assertEqual(impact["affected_procedure_ids"], [55, 56])
        self.assertEqual(impact["workpaper_ids"], [7])
        self.assertEqual(impact["audit_risk_ids"], [9])
        self.assertTrue(impact["needs_reassessment"])
        notif = impact["notification"]
        self.assertEqual(notif["recipients"], [201, 202])
        self.assertIn("1 existing AI finding", notif["message"])

    def test_no_affected_findings(self):
        self.ss.ai_data.list_findings = lambda *a, **k: []
        self.ss._engagement_team_user_ids = lambda *a, **k: []
        impact = self.ss.assess_change_impact(1, 10, {"account_codes": ["9999"],
                                                      "change_type": "balance_change"})
        self.assertFalse(impact["needs_reassessment"])
        self.assertEqual(impact["affected_procedure_ids"], [])


class TestRateLimiter(unittest.TestCase):
    """§12.6: token-bucket limiting for AI-audit endpoints."""

    def test_bucket_allows_burst_then_denies(self):
        from BackEnd.Services.practitioner.audit_intelligence.rate_limiter import TokenBucketLimiter
        limiter = TokenBucketLimiter(per_minute=60, burst=3)  # refill: 1 token/second
        for i in range(3):
            allowed, retry = limiter.allow("user-a", now=100.0 + 0.01 * i)
            self.assertTrue(allowed)
        allowed, retry = limiter.allow("user-a", now=100.03)
        self.assertFalse(allowed)
        self.assertGreater(retry, 0.0)
        allowed, _ = limiter.allow("user-b", now=100.03)  # other key unaffected
        self.assertTrue(allowed)

    def test_disabled_limiter_allows_all(self):
        from BackEnd.Services.practitioner.audit_intelligence.rate_limiter import TokenBucketLimiter
        limiter = TokenBucketLimiter(per_minute=0)
        for i in range(10):
            self.assertTrue(limiter.allow("k", now=1.0 + i)[0])

    def test_decorator_returns_429_envelope(self):
        from BackEnd.Services.practitioner.audit_intelligence import rate_limiter as rl
        # rate_limiter bound the stub `request` at import time — patch its namespace
        rl.request = types.SimpleNamespace(
            jwt_payload={"user_id": 77}, args={}, get_json=lambda **k: {},
            method="POST", remote_addr="10.0.0.9")
        rl._LIMITER = rl.TokenBucketLimiter(per_minute=2, burst=2)
        # stubbed flask jsonify returns a bare dict, so patch the error factory too
        self._orig_json_err = rl._json_err
        rl._json_err = lambda message, status=400, **extra: {
            "ok": False, "error": message, "status": status}
        calls = []
        try:
            @rl.ai_rate_limit
            def view(cid):
                calls.append(cid)
                return {"ok": True}

            self.assertEqual(view(1), {"ok": True})
            self.assertEqual(view(1), {"ok": True})
            denied = view(1)
            self.assertFalse(denied.get("ok"))
            self.assertEqual(denied.get("status"), 429)
            self.assertEqual(len(calls), 2)  # the 3rd request never reached the view
        finally:
            rl._json_err = self._orig_json_err
            rl._LIMITER = rl.TokenBucketLimiter()  # restore shared limiter


class TestIsaLibraryCompleteness(unittest.TestCase):
    """Completion: ISA 230 / ISA 501 notes resolve non-empty (§10.4)."""

    def test_isa230_and_isa501_notes(self):
        from BackEnd.Services.practitioner.audit_intelligence.risk_engine import ISA_LIBRARY
        self.assertIn("ISA 230", ISA_LIBRARY)
        self.assertIn("ISA 501", ISA_LIBRARY)
        refs = {r["standard"]: r["note"] for r in resolve_isa_refs("documentation")}
        self.assertTrue(refs["ISA 230"].strip())
        refs = {r["standard"]: r["note"] for r in resolve_isa_refs("inventory")}
        self.assertTrue(refs["ISA 501"].strip())
