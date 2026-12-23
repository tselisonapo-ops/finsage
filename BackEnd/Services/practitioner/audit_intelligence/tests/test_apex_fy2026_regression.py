"""Regression fixture: Apex Engineering Contractors FY2026 (engagement 23, company 8).

Pins the engine results on the twelve ACTUAL client workbooks so the
findings-vs-data mismatch family of bugs cannot silently return:

  F1  snapshot schedules reach the run dataset (asset register parsed, 15 rows)
  F2  tax CONTROL accounts re-homed -> derived net profit == draft +175,467.45
  F3  PA-06 profit_for_year compared SIGNED -> 0 material differences
  F4  contract liabilities + current borrowings -> working capital 2,345,443.71
  F5  structural industry evidence -> construction (not retail)

The 12 workbooks are expected in $APEX_WORKBOOKS_DIR (or ./apex_fy2026_workbooks
next to the package) as uploaded to the external engagement:
  01_Draft_Financial_Statements_FY2026.xlsx ... 12_VAT_Summary_FY2026.xlsx
The test SKIPS when the workbooks are not present (CI without fixtures).
"""
import os
import sys
import unittest

sys.path.insert(0, "/home/z/my-project/scripts/engine_stub")

try:
    from BackEnd.Services.practitioner.audit_intelligence.ingestion_extensions import parse_workbook_v2
    from BackEnd.Services.practitioner.audit_intelligence import snapshot_service as ss
    from BackEnd.Services.practitioner.audit_intelligence import run_service
    from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import (
        classify_tb, class_total, compute_ratio_set)
    from BackEnd.Services.practitioner.audit_intelligence.schedule_datasets import (
        assets_from_dataset, current_borrowings_from_dataset)
    from BackEnd.Services.practitioner.audit_intelligence.preliminary_analytics import (
        run_workbook_preaudit)
except RuntimeError as exc:  # parsing functions importable; storage orchestration not
    raise unittest.SkipTest(f"engine imports unavailable offline: {exc}")

WORKBOOKS_DIR = os.environ.get("APEX_WORKBOOKS_DIR") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "apex_fy2026_workbooks")

# pinned from the actual client data (draft statements + trial balance)
DRAFT_NET_PROFIT = 175_467.45
DRAFT_CURRENT_ASSETS = 15_712_570.15
DRAFT_CURRENT_LIABILITIES = 13_367_126.44
DRAFT_WORKING_CAPITAL = 2_345_443.71
TB_TAX_EXPENSE = 73_822.49
REGISTER_GROSS_COST = 22_225_000.00
REGISTER_ASSET_COUNT = 15
SCHEDULE_INTEREST = 1_305_597.19
SCHEDULE_BORROWINGS = 15_130_097.19


@unittest.skipUnless(os.path.isdir(WORKBOOKS_DIR) and
                     any(f.endswith(".xlsx") for f in os.listdir(WORKBOOKS_DIR)),
                     f"Apex FY2026 workbooks not found in {WORKBOOKS_DIR}")
class TestApexFY2026Regression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import glob
        cls.parsed = {os.path.basename(p): parse_workbook_v2(open(p, "rb").read())
                      for p in sorted(glob.glob(os.path.join(WORKBOOKS_DIR, "*.xlsx")))}
        tb_rows, gl_rows, schedules, draft_statements, workbook_sheets, docs = \
            [], [], {}, [], [], []
        for i, (fn, data) in enumerate(sorted(cls.parsed.items()), start=58):
            docs.append({"id": i, "file_name": fn, "category": "other_relevant_documents",
                         "data_json": data, "parsed_text": data.get("parsed_text")})
            tb_rows += [dict(r) for r in (data.get("trial_balance") or [])]
            gl_rows += [dict(r) for r in (data.get("journals") or [])]
            for role, chunks in (data.get("schedules") or {}).items():
                for ch in (chunks or []):
                    schedules.setdefault(role, []).append(
                        {"document_id": i, "file_name": fn, **(ch or {})})
            for st_role, st in (data.get("draft_statements") or {}).items():
                if st and st.get("items"):
                    draft_statements.append({"document_id": i, "file_name": fn,
                                             "role": st_role, **st})
            for sh in (data.get("sheets") or []):
                workbook_sheets.append({"document_id": i, "sheet": sh.get("sheet"),
                                        "role": sh.get("role")})
        tb_agg = ss._aggregate_tb(tb_rows)
        snapshot_data_json = {
            "trial_balance": tb_agg,
            "journals": ss._normalise_external_journals(gl_rows),
            "draft_statements": draft_statements,
            "workbook_sheets": workbook_sheets,
            "schedules": schedules,
            "manual_mappings": ss._workbook_manual_classifications(tb_agg) or {},
        }
        # F1: the REAL loader must carry the snapshot schedules into the dataset
        cls.dataset, _ = run_service._load_dataset_for_snapshot(
            8, {"id": 23}, {"mode": "external", "period_end": "2026-12-31",
                            "prior_period_ends": [], "data_json": snapshot_data_json})
        cls.docs = docs
        cls.classified = classify_tb(cls.dataset["trial_balance"], {},
                                     cls.dataset["manual_mappings"])
        cls.derived = compute_ratio_set(
            cls.classified,
            current_borrowings=current_borrowings_from_dataset(cls.dataset))["derived"]

    def test_f1_schedules_reach_run_dataset(self):
        assets = assets_from_dataset(self.dataset)
        self.assertEqual(len(assets), REGISTER_ASSET_COUNT,
                         "snapshot schedules must reach the run dataset (F1)")

    def test_f2_tax_control_accounts_rehomed(self):
        self.assertAlmostEqual(class_total(self.classified, "tax"), TB_TAX_EXPENSE,
                               places=2, msg="tax class must hold the expense only (F2)")
        self.assertAlmostEqual(self.derived["net_profit"], DRAFT_NET_PROFIT,
                               places=2, msg="derived net profit must equal the draft (F2)")

    def test_f3_pa06_no_material_differences(self):
        wb = run_workbook_preaudit(self.docs, self.dataset, materiality={},
                                   period_label="2026-12-31")
        comps = ((wb.get("extraction") or {}).get("tb_consistency") or {}).get("comparisons") or []
        material = [c for c in comps if c["material"]]
        self.assertEqual(material, [],
                         f"PA-06 material differences must be 0, got {material}")
        profit = next((c for c in comps if c["item"] == "profit_for_year"), None)
        self.assertIsNotNone(profit)
        self.assertAlmostEqual(profit["difference"], 0.0, places=2,
                               msg="profit_for_year must be compared SIGNED (F3)")

    def test_f4_liquidity_agrees_to_draft(self):
        self.assertAlmostEqual(self.derived["current_assets"], DRAFT_CURRENT_ASSETS, places=2)
        self.assertAlmostEqual(self.derived["current_liabilities"],
                               DRAFT_CURRENT_LIABILITIES, places=2,
                               msg="contract liabilities + current borrowings in (F4)")
        wc = self.derived["current_assets"] - self.derived["current_liabilities"]
        self.assertAlmostEqual(wc, DRAFT_WORKING_CAPITAL, places=2,
                               msg="working capital must equal the draft (F4)")

    def test_f5_industry_is_construction(self):
        from BackEnd.Services.practitioner.audit_intelligence.relationship_engine import (
            run_business_understanding)
        import copy
        bu = run_business_understanding(copy.deepcopy(self.dataset), {}, self.docs,
                                        materiality={}, period_label="2026-12-31")
        prof = bu.get("profile") or {}
        self.assertEqual(prof.get("industry"), "construction",
                         "structural evidence must outweigh generic wording (F5)")
        rel09 = next((r for r in bu.get("relationships") or []
                      if r.get("id") == "REL-09"), {}) or {}
        basis = str(rel09.get("basis") or "")
        self.assertIn("10.5%", basis)
        self.assertIn("within the plausibility band", basis)

    def test_loan_schedule_ties_to_tb(self):
        from BackEnd.Services.practitioner.audit_intelligence.schedule_datasets import (
            loan_schedule_summary)
        ls = loan_schedule_summary(self.dataset) or {}
        sb = ls.get("summary_block") or {}
        self.assertAlmostEqual(float(sb.get("interest_total") or 0), SCHEDULE_INTEREST,
                               places=1, msg="schedule interest ties to TB finance cost")
        self.assertAlmostEqual(float(sb.get("borrowings_total") or 0), SCHEDULE_BORROWINGS,
                               places=1, msg="schedule closing ties to TB loans class")

    def test_asset_register_ties_to_tb(self):
        from BackEnd.Services.practitioner.audit_intelligence.schedule_datasets import (
            register_totals)
        rt = register_totals(self.dataset)
        self.assertAlmostEqual(rt["gross_cost"], REGISTER_GROSS_COST, places=2)


class TestNormaliseExternalJournals(unittest.TestCase):
    """F6 (run #33 regression, engagement 23): parsed journals from
    parse_general_ledger_table are NESTED dicts ({"lines": [...]}) — the
    snapshot normaliser must keep their lines. It read the flat-GL-row schema
    only, so all 725 snapshot journals became single-line husks (empty
    account_code, 0.0/0.0 amounts): every ledger test skipped while the
    GL-balance reconciliation passed vacuously (0 == 0) and the run produced
    zero findings from a complete dataset. Needs no workbooks."""

    NESTED = [{
        "id": "AP-26-0001", "date": "2026-03-14", "ref": "AP-26-0001",
        "description": "Supplier invoice batch", "source": "external_upload",
        "is_reversal": False,
        "lines": [
            {"account_code": "5000", "description": "Materials invoice",
             "debit": 45_200.5, "credit": 0.0, "source": "external_upload",
             "source_id": 2},
            {"account_code": "2100", "description": "Trade creditors",
             "debit": 0.0, "credit": 45_200.5, "source": "external_upload",
             "source_id": 3},
        ],
    }]
    TB = [
        {"account_code": "1000", "account_name": "Bank", "debit": 100.0,
         "credit": 0.0, "balance": 100.0},
        {"account_code": "4000", "account_name": "Revenue", "debit": 0.0,
         "credit": 100.0, "balance": -100.0},
        # deliberately different from the nested GL net (+45,200.5) so the
        # per-account consistency check has a real mismatch to report
        {"account_code": "5000", "account_name": "Materials", "debit": 999.0,
         "credit": 0.0, "balance": 999.0},
    ]

    def test_f6_parsed_journal_lines_survive(self):
        from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
            _normalise_external_journals)
        out = {j["ref"]: j for j in _normalise_external_journals(self.NESTED)}
        self.assertIn("AP-26-0001", out)
        lines = out["AP-26-0001"]["lines"]
        self.assertEqual(len(lines), 2, "nested journal lines must not be flattened away")
        self.assertEqual(lines[0]["account_code"], "5000")
        self.assertEqual(lines[0]["debit"], 45_200.5)
        self.assertEqual(lines[1]["credit"], 45_200.5)

    def test_f6_flat_rows_still_group_by_ref(self):
        from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
            _normalise_external_journals)
        flat = [
            {"id": 1, "ref": "CSV-1", "date": "2026-06-01", "account_code": "1010",
             "debit": 300.0, "credit": 0.0},
            {"id": 2, "ref": "CSV-1", "date": "2026-06-01", "account_code": "1000",
             "debit": 0.0, "credit": 300.0},
        ]
        out = _normalise_external_journals(flat)
        self.assertEqual(len(out), 1)
        self.assertEqual(len(out[0]["lines"]), 2)

    def test_f6_reconciliation_sums_nested_lines(self):
        from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
            reconcile_external_documents)
        checks = {c["check"]: c for c in
                  reconcile_external_documents(self.TB, [], self.NESTED, [])["checks"]}
        self.assertTrue(checks["uploaded_gl_amounts_present"]["ok"])
        self.assertEqual(checks["uploaded_gl_debit_credit_equality"]["difference"], 0.0)
        # per-account movements must see the nested lines (5000: net +45200.5)
        cons = checks.get("uploaded_gl_vs_tb_account_consistency") or {}
        self.assertGreater(cons.get("mismatch_count", 0) + len(cons.get("mismatches", [])), 0,
                           "GL movements vs TB balances must be computed from nested lines")

    def test_f6_reconciliation_flags_amountless_gl(self):
        from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
            reconcile_external_documents)
        husks = [{"id": "OPEN", "date": "2026-01-01", "ref": "OPEN",
                  "lines": [{"account_code": "", "debit": 0.0, "credit": 0.0}]}]
        checks = {c["check"]: c for c in
                  reconcile_external_documents(self.TB, [], husks, [])["checks"]}
        self.assertFalse(checks["uploaded_gl_amounts_present"]["ok"],
                         "a GL export with rows but no amounts must not pass vacuously")


if __name__ == "__main__":
    unittest.main()
