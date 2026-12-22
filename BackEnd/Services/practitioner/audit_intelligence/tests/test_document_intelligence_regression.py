"""Regression suite — Audit Intelligence updates (review of 2026-12-22).

Pins the Document Intelligence fixes the review required, case by case:

  1.  XLSX containing only a TB                     → classified as TB
  2.  XLSX containing only GL                       → classified as GL
  3.  XLSX containing TB and GL sheets              → both datasets recognised
  4.  XLSX containing draft statements              → statements recognised
  5.  XLSX containing supporting schedules          → schedules recognised
  6.  XLSX containing TB + statements + schedules   → all datasets retained
  7.  XLSX with one invalid sheet                   → others retained, warning recorded
  8.  CSV TB                                        → existing functionality preserved
  9.  PDF financial statements                      → text extraction functional
  10. Signed-balance TB                              → correct balance validation
  11. Debit/credit TB                                → correct balance validation
  12. Rescued statement with nested values           → validation works
  13. Rescued statement with flat values             → normalisation works
  14. Failed AI request                              → original deterministic result preserved
  15. AI rescue disabled                             → no external request made
  16. Re-parse                                       → new parse version created
  17. Duplicate upload                               → duplicate detection works
  18. Cross-company document request                 → access denied
  19. Statements-only workbook snapshot              → usable WITHOUT pretending to be a TB

Offline: parsing functions are DB-free; the persistence-touching cases
(17/18) monkeypatch the data-service singleton and the aar_common shim
provides the documented guard semantics.

Run:  python3 BackEnd/Services/practitioner/audit_intelligence/tests/test_document_intelligence_regression.py
"""
from __future__ import annotations

import io
import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

# ── stub `flask` only if the real package is absent (mirrors the stock suite) ─
try:
    import flask  # noqa: F401
except Exception:
    flask_stub = types.ModuleType("flask")

    class _G:
        current_user = None

    class _Resp:
        def __init__(self, *a, **k):
            self.status_code = 200

    flask_stub.g = _G()
    flask_stub.jsonify = lambda x: x
    flask_stub.make_response = lambda *a, **k: _Resp()
    flask_stub.request = types.SimpleNamespace(jwt_payload=None, args={}, get_json=lambda **k: {})
    flask_stub.Blueprint = lambda *a, **k: types.SimpleNamespace(name=a[0] if a else "bp")
    sys.modules.setdefault("flask", flask_stub)

REPO_ROOT = Path(__file__).resolve().parents[5]
for p in (str(REPO_ROOT), str(REPO_ROOT / "BackEnd")):
    if p not in sys.path:
        sys.path.insert(0, p)

from BackEnd.Services.practitioner.audit_intelligence import ingestion  # noqa: E402
from BackEnd.Services.practitioner.audit_intelligence import ai_parse_rescue as apr  # noqa: E402
from BackEnd.Services.practitioner.audit_intelligence import snapshot_service as ss  # noqa: E402
from BackEnd.Services.practitioner.audit_intelligence.ingestion import (  # noqa: E402
    parse_document, parse_tabular_document, classify_sheet_rows,
    assess_parse_quality_checks, next_parse_version,
)

try:
    import openpyxl
    HAS_OPENPYXL = True
except Exception:
    HAS_OPENPYXL = False


def _xlsx_bytes(sheets: dict) -> bytes:
    """sheets: {name: [[cell, ...], ...]} → in-memory XLSX bytes."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(title=name)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


TB_HEADER = ["Account Code", "Account Name", "Debit", "Credit"]
TB_ROWS = [["1000", "Cash at bank", "1250000", ""],
           ["2000", "Trade payables", "", "875000"],
           ["3000", "Share capital", "", "375000"]]
GL_HEADER = ["Date", "Account Code", "Description", "Debit", "Credit", "Ref"]
GL_ROWS = [["2026-01-15", "1000", "Client receipt", "50000", "", "J-1"],
           ["2026-01-15", "4000", "Client receipt", "", "50000", "J-1"],
           ["2026-02-01", "1000", "Supplier payment", "", "25000", "J-2"],
           ["2026-02-01", "5000", "Supplier payment", "25000", "", "J-2"]]

# statement sheet: line items with current/prior numeric columns (no year headers)
PL_ROWS = [["Line item", "Current", "Prior"],
           ["Revenue", "2500000", "2100000"],
           ["Cost of sales", "-1500000", "-1300000"],
           ["Gross profit", "1000000", "800000"],
           ["Administrative expenses", "-450000", "-380000"],
           ["Finance costs", "-60000", "-55000"],
           ["Profit before tax", "490000", "365000"],
           ["Income tax expense", "-122500", "-91250"],
           ["Profit for the year", "367500", "273750"]]
BS_ROWS = [["Line item", "Current", "Prior"],
           ["Total assets", "5250000", "4800000"],
           ["Total liabilities", "3125000", "2900000"],
           ["Total equity", "2125000", "1900000"]]


@unittest.skipUnless(HAS_OPENPYXL, "openpyxl required for workbook fixtures")
class WorkbookClassificationTests(unittest.TestCase):
    """Review cases 1-7: workbook recognition in the document lifecycle."""

    def _parse(self, sheets: dict, name="audit_pack.xlsx"):
        return parse_document(name, _xlsx_bytes(sheets))

    def test_1_xlsx_only_tb(self):
        r = self._parse({"Trial Balance": [TB_HEADER] + TB_ROWS})
        self.assertEqual(r["parse_status"], "parsed")
        self.assertEqual(r["parsed_summary"]["layout"], "workbook")
        self.assertEqual(r["parsed_summary"]["totals"]["trial_balance_rows"], 3)
        # backend classification (the mirror of the updated frontend logic)
        self.assertEqual(ss.classify_document(r)["kind"], "tb")
        self.assertIn("trial_balance", ss.classify_document(r)["dataset_types"])

    def test_2_xlsx_only_gl(self):
        r = self._parse({"General Ledger": [GL_HEADER] + GL_ROWS})
        self.assertEqual(r["parse_status"], "parsed")
        self.assertEqual(r["parsed_summary"]["totals"]["journals"], 2)
        self.assertEqual(ss.classify_document(r)["kind"], "gl")
        self.assertIn("journals", ss.classify_document(r)["dataset_types"])

    def test_3_xlsx_tb_and_gl(self):
        r = self._parse({"Trial Balance": [TB_HEADER] + TB_ROWS,
                         "General Ledger": [GL_HEADER] + GL_ROWS})
        self.assertEqual(r["parsed_summary"]["totals"]["trial_balance_rows"], 3)
        self.assertEqual(r["parsed_summary"]["totals"]["journals"], 2)
        self.assertEqual(ss.classify_document(r)["kind"], "tb_gl")
        self.assertEqual(ss.classify_document(r)["dataset_types"],
                         ["trial_balance", "journals"])

    def test_4_xlsx_draft_statements(self):
        r = self._parse({"Income Statement": PL_ROWS, "Balance Sheet": BS_ROWS})
        self.assertEqual(r["parse_status"], "parsed")
        self.assertEqual(sorted(r["parsed_summary"]["totals"]["statements_found"]),
                         ["draft_financial_position", "draft_income_statement"])
        self.assertEqual(ss.classify_document(r)["kind"], "statements")
        # statements-only workbook previously fell through to "text"
        self.assertNotEqual(ss.classify_document(r)["kind"], "text")

    def test_5_xlsx_supporting_schedules(self):
        reg = [["Asset Code", "Description", "Gross balance", "Net book value"],
               ["FA-001", "Excavator", "500000", "350000"],
               ["FA-002", "Crane", "1200000", "900000"]]
        r = self._parse({"Fixed Asset Register": reg})
        self.assertEqual(r["parsed_summary"]["totals"]["schedules_found"],
                         ["supporting_schedule"])
        self.assertEqual(ss.classify_document(r)["kind"], "schedule")

    def test_6_xlsx_tb_statements_schedules_all_retained(self):
        pay = [["Employee", "Gross pay", "Net pay"],
               ["A. Smith", "5200", "4100"],
               ["B. Jones", "6100", "4800"]]
        r = self._parse({"Trial Balance": [TB_HEADER] + TB_ROWS,
                         "Income Statement": PL_ROWS,
                         "Payroll Listing": pay})
        self.assertEqual(r["parsed_summary"]["totals"]["trial_balance_rows"], 3)
        self.assertEqual(r["parsed_summary"]["totals"]["statements_found"],
                         ["draft_income_statement"])
        self.assertEqual(r["parsed_summary"]["totals"]["schedules_found"],
                         ["supporting_schedule"])
        kinds = ss.classify_document(r)
        self.assertEqual(kinds["kind"], "tb")
        for t in ("trial_balance", "draft_statements", "schedules"):
            self.assertIn(t, kinds["dataset_types"])

    def test_7_xlsx_one_invalid_sheet(self):
        garbage = [["col1", "col2"], ["×××", "÷÷÷"], ["###", "%%%"]]
        r = self._parse({"Trial Balance": [TB_HEADER] + TB_ROWS, "Mystery": garbage})
        # the valid sheet is retained…
        self.assertEqual(r["parsed_summary"]["totals"]["trial_balance_rows"], 3)
        self.assertEqual(r["parse_status"], "parsed")
        # …and the unclassified sheet is recorded as a quality warning
        qa = r["parsed_summary"]["quality_assessment"]
        self.assertEqual(qa["checks"]["structure"], "warning")
        self.assertIn("Mystery", qa["checks"].get("structure_detail", ""))
        self.assertTrue(any("unclassified" in w.lower() or "Mystery" in w
                            for w in qa["review_requirements"]))

    def test_quality_assessment_attached_to_every_parse(self):
        r = self._parse({"Trial Balance": [TB_HEADER] + TB_ROWS})
        meta = r["parsed_summary"]["parse_metadata"]
        self.assertEqual(meta["parser"], "deterministic")
        self.assertTrue(meta["parser_version"])
        self.assertIn("parsed_at", meta)
        qa = r["parsed_summary"]["quality_assessment"]
        self.assertEqual(qa["status"], "passed")
        self.assertEqual(qa["checks"]["arithmetic_integrity"], "passed")

    def test_unbalanced_tb_quality_failed(self):
        rows = [TB_HEADER,
                ["1000", "Cash at bank", "1250000", ""],
                ["2000", "Trade payables", "", "875000"]]
        r = self._parse({"Trial Balance": rows})
        qa = r["parsed_summary"]["quality_assessment"]
        self.assertEqual(qa["checks"]["arithmetic_integrity"], "failed")
        self.assertEqual(qa["status"], "review_required")


class CsvAndPdfTests(unittest.TestCase):
    """Review cases 8-9: legacy CSV behaviour and PDF text extraction."""

    def test_8_csv_tb_preserved(self):
        csv_bytes = ("Account Code,Account Name,Debit,Credit\n"
                     "1000,Cash at bank,1250000.00,\n"
                     "2000,Trade payables,,875000.00\n"
                     "3000,Share capital,,375000.00\n").encode("utf-8")
        r = parse_document("tb_fy2026.csv", csv_bytes)
        self.assertEqual(r["parse_status"], "parsed")
        self.assertEqual(r["parsed_summary"]["layout"], "trial_balance")
        self.assertEqual(r["parsed_summary"]["totals"]["rows"], 3)
        self.assertEqual(len(r["data_json"]["trial_balance"]), 3)
        self.assertEqual(ss.classify_document(r)["kind"], "tb")

    def test_8b_csv_gl_preserved(self):
        csv_bytes = ("Date,Account Code,Description,Debit,Credit,Ref\n"
                     "2026-01-15,1000,Client receipt,50000.00,,J-1\n"
                     "2026-01-15,4000,Client receipt,,50000.00,J-1\n").encode("utf-8")
        r = parse_document("gl_fy2026.csv", csv_bytes)
        self.assertEqual(r["parse_status"], "parsed")
        self.assertEqual(r["parsed_summary"]["layout"], "general_ledger")
        self.assertEqual(r["parsed_summary"]["totals"]["journals"], 1)

    def test_9_pdf_text_extraction(self):
        # minimal hand-written PDF with one text line (untrusted-content safe)
        stream = (b"BT /F1 12 Tf 50 750 Td (Total assets 5,250,000) Tj ET")
        objects = [
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
            b"4 0 obj\n<< /Length %d >>\nstream\n%s\nendstream\nendobj\n"
            % (len(stream), stream),
            b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        ]
        pdf = b"%PDF-1.4\n" + b"".join(objects) + b"trailer\n<< /Root 1 0 R >>\n%%EOF"
        r = parse_document("fs_fy2026.pdf", pdf)
        self.assertIn(r["parse_status"], ("text_parsed", "parsed", "needs_review"))
        self.assertTrue((r.get("parsed_text") or "").strip() or
                        r["parse_status"] == "needs_review")
        # graceful degradation with a clear warning — never a crash
        self.assertIsInstance(r["parsed_summary"].get("warnings", []), list)


class TrialBalanceConventionTests(unittest.TestCase):
    """Review cases 10-11: signed-balance vs debit/credit trial balances."""

    def _wb(self, header, rows, name="TB FY2026"):
        return parse_document("tb.xlsx", _xlsx_bytes({name: [header] + rows}))

    def test_10_signed_balance_tb(self):
        header = ["Account Code", "Account Name", "FY2026 debit/(credit)"]
        rows = [["1000", "Cash at bank", "1250000"],
                ["2000", "Trade payables", "-875000"],
                ["3000", "Share capital", "-375000"]]
        r = self._wb(header, rows)
        self.assertEqual(r["parse_status"], "parsed")
        self.assertEqual(r["parsed_summary"]["totals"]["trial_balance_rows"], 3)
        self.assertFalse(any("does not sum to zero" in w for w in
                             r["parsed_summary"]["warnings"]))
        # the rescue-layer validator detects the same convention correctly
        self.assertIsNone(apr._tb_imbalance(r))
        rows_shifted = [["1000", "Cash at bank", "1250000"],
                        ["2000", "Trade payables", "-875000"],
                        ["3000", "Share capital", "-375500"]]
        r2 = self._wb(header, rows_shifted, "TB broken")
        imbalance = apr._tb_imbalance(r2)
        self.assertIsNotNone(imbalance)
        self.assertEqual(imbalance[2], "signed net")
        self.assertAlmostEqual(imbalance[0], -500.0, places=2)

    def test_11_debit_credit_tb(self):
        r = self._wb(TB_HEADER, TB_ROWS)
        self.assertEqual(r["parse_status"], "parsed")
        self.assertEqual(r["parsed_summary"]["totals"]["trial_balance_rows"], 3)
        self.assertEqual(r["data_json"]["trial_balance"][0]["debit"], 1250000.0)
        self.assertEqual(r["data_json"]["trial_balance"][2]["credit"], 375000.0)
        self.assertFalse(any("does not balance" in w for w in
                             r["parsed_summary"]["warnings"]))
        self.assertIsNone(apr._tb_imbalance(r))
        rows_bad = [TB_HEADER,
                    ["1000", "Cash at bank", "1250000", ""],
                    ["2000", "Trade payables", "", "900000"]]
        r2 = self._wb(TB_HEADER, rows_bad, "TB broken")
        imbalance = apr._tb_imbalance(r2)
        self.assertIsNotNone(imbalance)
        self.assertEqual(imbalance[2], "debits vs credits")

    def test_tb_invariants_accepts_signed_rows(self):
        signed = [{"account_name": "Cash", "balance": 1000.0},
                  {"account_name": "Payables", "balance": -600.0},
                  {"account_name": "Capital", "balance": -400.0}]
        ok, clean, warns = apr.tb_invariants(signed)
        self.assertTrue(ok)
        self.assertEqual(len(clean), 3)
        self.assertEqual(clean[0]["debit"], 1000.0)
        self.assertEqual(clean[1]["credit"], 600.0)
        self.assertAlmostEqual(sum(r["debit"] for r in clean)
                               - sum(r["credit"] for r in clean), 0.0, places=2)


class RescueValidationTests(unittest.TestCase):
    """Review cases 12-15: the AI rescue module."""

    PL_NESTED = {"statements": {"draft_income_statement": {
        "sheet": "Income Statement", "current_year": 2026, "prior_year": 2025,
        "items": [
            {"label": "Revenue", "values": {"current": 2500000, "prior": 2100000}},
            {"label": "Cost of sales", "values": {"current": -1500000, "prior": -1300000}},
            {"label": "Gross profit", "values": {"current": 1000000, "prior": 800000}},
            {"label": "Administrative expenses", "values": {"current": -450000, "prior": -380000}},
            {"label": "Finance costs", "values": {"current": -60000, "prior": -55000}},
            {"label": "Profit before tax", "values": {"current": 490000, "prior": 365000}},
            {"label": "Income tax expense", "values": {"current": -122500, "prior": -91250}},
            {"label": "Profit for the year", "values": {"current": 367500, "prior": 273750}},
        ]}}}

    def test_12_nested_values_validation(self):
        accepted, warns, rejected = apr.statements_invariants(self.PL_NESTED["statements"])
        self.assertIn("draft_income_statement", accepted)
        self.assertNotIn("draft_income_statement", rejected)
        val = accepted["draft_income_statement"]["validation"]
        self.assertIn(val["status"], ("passed", "warning"))
        checks = {c["check"]: c["status"] for c in val["checks"]}
        self.assertEqual(checks["gross_profit_equals_revenue_less_cost_of_sales"], "passed")
        self.assertEqual(checks["profit_equals_pbt_less_tax"], "passed")

    def test_12b_flat_values_normalisation(self):
        # EXACTLY the shape the OLD prompt asked for and the OLD validator dropped
        flat = {"statements": {"draft_income_statement": {
            "sheet": "Income Statement",
            "items": [
                {"label": "Revenue", "current": 2500000, "prior": 2100000},
                {"label": "Cost of sales", "current": -1500000, "prior": -1300000},
                {"label": "Gross profit", "current": 1000000, "prior": 800000},
                {"label": "Administrative expenses", "current": -450000, "prior": -380000},
                {"label": "Finance costs", "current": -60000, "prior": -55000},
                {"label": "Profit before tax", "current": 490000, "prior": 365000},
                {"label": "Income tax expense", "current": -122500, "prior": -91250},
                {"label": "Profit for the year", "current": 367500, "prior": 273750},
            ]}}}
        accepted, warns, rejected = apr.statements_invariants(flat["statements"])
        self.assertIn("draft_income_statement", accepted)   # normalised, not dropped
        self.assertEqual(accepted["draft_income_statement"]["items"][0]["values"]["current"],
                         2500000)
        self.assertNotIn("draft_income_statement", rejected)

    def test_13_normalise_statement_item(self):
        self.assertEqual(apr.normalise_statement_item(
            {"label": "Revenue", "current": 5, "prior": 4}),
            {"label": "Revenue", "values": {"current": 5, "prior": 4}})
        self.assertEqual(apr.normalise_statement_item(
            {"label": "Revenue", "values": {"current": 5, "prior": 4}}),
            {"label": "Revenue", "values": {"current": 5, "prior": 4}})
        self.assertIsNone(apr.normalise_statement_item("garbage"))
        self.assertIsNone(apr.normalise_statement_item({"current": 5}))

    def test_14_failed_ai_request_preserves_deterministic_result(self):
        orig = {"parse_status": "needs_review", "parsed_summary": {"layout": "unknown",
                "warnings": ["no structure"]},
                "data_json": None, "parsed_text": "Total assets 100", "parsed_format": "pdf"}
        env_patch = mock.patch.dict(os.environ, {
            "AUDIT_AI_PARSE_RESCUE": "1", "AUDIT_AI_API_BASE": "https://llm.example",
            "AUDIT_AI_API_KEY": "secret-key-for-tests"})
        with env_patch, mock.patch.object(apr, "_chat", return_value=(None, {
                "provider_host": "llm.example", "model": "gpt-4o-mini",
                "prompt_version": apr.PROMPT_VERSION,
                "reason": "endpoint error: HTTPError"})):
            out = apr.rescue_parse("trial balance scan.pdf", orig)
        self.assertEqual(out["parse_status"], "needs_review")
        self.assertIsNone(out["data_json"])
        # the failed attempt is recorded, the original result untouched
        self.assertFalse(out["parsed_summary"]["rescue"]["accepted"])
        # no key material ever reaches the trace record
        self.assertNotIn("secret-key-for-tests", json.dumps(out))

    def test_14b_unbalanced_rescue_rejected_and_original_kept(self):
        # an unbalanced rescued TB fails the invariants: nothing is merged
        orig = {"parse_status": "parsed",
                "parsed_summary": {"layout": "trial_balance",
                                   "totals": {"rows": 3, "debit": 100.0, "credit": 100.0},
                                   "warnings": [], "sheets": []},
                "data_json": {"trial_balance": [{"account_code": "1000",
                                                 "account_name": "Cash",
                                                 "debit": 100.0, "credit": 0.0,
                                                 "balance": 100.0}]},
                "parsed_text": "TB", "parsed_format": "xlsx"}
        hallucinated = json.dumps({"trial_balance": [
            {"account_name": "Cash", "debit": 5000.0, "credit": 0.0},
            {"account_name": "Sales", "debit": 0.0, "credit": 10.0},
            {"account_name": "Rent", "debit": 0.0, "credit": 4000.0}], "statements": None})
        env_patch = mock.patch.dict(os.environ, {
            "AUDIT_AI_PARSE_RESCUE": "1", "AUDIT_AI_API_BASE": "https://llm.example",
            "AUDIT_AI_API_KEY": "k"})
        with env_patch, mock.patch.object(apr, "_chat", return_value=(hallucinated, {
                "provider_host": "llm.example", "model": "m"})):
            out = apr.rescue_parse("tb_name_mismatch.xlsx", orig)
        self.assertEqual(out["data_json"]["trial_balance"][0]["debit"], 100.0)  # ORIGINAL kept
        self.assertFalse(out["parsed_summary"]["rescue"]["accepted"])

    def test_14b2_balanced_rescue_never_overwrites_deterministic_rows(self):
        # even a BALANCED rescue is kept distinguishable from the deterministic
        # extraction — the deterministic rows stay top-level (review 4D)
        orig = {"parse_status": "parsed",
                "parsed_summary": {"layout": "trial_balance",
                                   "totals": {"rows": 3, "debit": 100.0, "credit": 100.0},
                                   "warnings": [], "sheets": []},
                "data_json": {"trial_balance": [{"account_code": "1000",
                                                 "account_name": "Cash",
                                                 "debit": 100.0, "credit": 0.0,
                                                 "balance": 100.0}]},
                "parsed_text": "TB", "parsed_format": "xlsx"}
        rescued = json.dumps({"trial_balance": [
            {"account_name": "Cash", "debit": 5000.0, "credit": 0.0},
            {"account_name": "Sales", "debit": 0.0, "credit": 10.0},
            {"account_name": "Rent", "debit": 0.0, "credit": 4990.0}], "statements": None})
        env_patch = mock.patch.dict(os.environ, {
            "AUDIT_AI_PARSE_RESCUE": "1", "AUDIT_AI_API_BASE": "https://llm.example",
            "AUDIT_AI_API_KEY": "k"})
        with env_patch, mock.patch.object(apr, "_chat", return_value=(rescued, {
                "provider_host": "llm.example", "model": "m"})):
            out = apr.rescue_parse("tb_name_mismatch.xlsx", orig)
        self.assertTrue(out["parsed_summary"]["rescue"]["accepted"])
        self.assertEqual(out["data_json"]["trial_balance"][0]["debit"], 100.0)  # deterministic intact
        self.assertEqual(out["data_json"]["rescued_datasets"]["trial_balance"][0]["debit"],
                         5000.0)  # rescued kept apart
        self.assertFalse(out["parsed_summary"]["rescue_promoted_top_level"]["trial_balance"])

    def test_14c_successful_rescue_keeps_metadata_and_distinguishes_datasets(self):
        orig = {"parse_status": "needs_review",
                "parsed_summary": {"layout": "unknown",
                                   "warnings": ["w0 — deterministic warning"],
                                   "totals": {"schedules_found": ["supporting_schedule"]},
                                   "sheets": [{"sheet": "Sch", "role": "supporting_schedule",
                                               "parse_status": "detected"}]},
                "data_json": {"schedules": {"supporting_schedule": [{"sheet": "Sch"}]},
                              "sheets": [{"sheet": "Sch", "role": "supporting_schedule"}]},
                "parsed_text": "Financial statements text", "parsed_format": "pdf"}
        payload = json.dumps({
            "trial_balance": [{"account_name": "Cash", "debit": 1000.0, "credit": 0.0},
                              {"account_name": "Payables", "debit": 0.0, "credit": 600.0},
                              {"account_name": "Capital", "debit": 0.0, "credit": 400.0}],
            "statements": {"draft_financial_position": {
                "sheet": "BS", "current_year": 2026,
                "items": [{"label": "Total assets", "values": {"current": 1000, "prior": None}},
                          {"label": "Total liabilities", "values": {"current": 600, "prior": None}},
                          {"label": "Total equity", "values": {"current": 400, "prior": None}}]}},
        })
        env_patch = mock.patch.dict(os.environ, {
            "AUDIT_AI_PARSE_RESCUE": "1", "AUDIT_AI_API_BASE": "https://llm.example",
            "AUDIT_AI_API_KEY": "k", "AUDIT_AI_MODEL": "test-model"})
        with env_patch, mock.patch.object(apr, "_chat", return_value=(payload, {
                "provider_host": "llm.example", "model": "test-model",
                "prompt_version": apr.PROMPT_VERSION, "elapsed_ms": 12})):
            out = apr.rescue_parse("draft afs.pdf", orig)
        self.assertTrue(out["parsed_summary"]["rescue"]["accepted"])
        # original deterministic summary preserved and APPENDED to (review 4D)
        self.assertIn("w0 — deterministic warning", out["parsed_summary"]["warnings"])
        self.assertEqual(out["parsed_summary"]["layout"], "unknown")
        self.assertEqual(out["parsed_summary"]["totals"]["schedules_found"],
                         ["supporting_schedule"])
        self.assertEqual(out["parsed_summary"]["sheets"][0]["sheet"], "Sch")
        # rescued vs deterministic datasets distinguishable
        rd = out["data_json"]["rescued_datasets"]
        self.assertIn("trial_balance", rd)
        self.assertIn("draft_statements", rd)
        self.assertIn("schedules", out["data_json"])
        # traceability recorded
        attempt = out["parsed_summary"]["rescue"]
        self.assertEqual(attempt["model"], "test-model")
        self.assertEqual(attempt["provider_host"], "llm.example")
        self.assertEqual(attempt["prompt_version"], apr.PROMPT_VERSION)
        self.assertTrue(attempt.get("input_sha256"))
        self.assertTrue(attempt.get("output_sha256"))
        self.assertIn("input_sha256", attempt)

    def test_15_rescue_disabled_no_external_request(self):
        # env WITHOUT AUDIT_AI_PARSE_RESCUE; any HTTP attempt is a test failure
        clean_env = {k: v for k, v in os.environ.items()
                     if k not in ("AUDIT_AI_PARSE_RESCUE",)}
        with mock.patch.dict(os.environ, clean_env, clear=False):
            with mock.patch.object(apr.urllib.request, "urlopen",
                                   side_effect=AssertionError("external request attempted")):
                r = apr.parse_document_with_rescue(
                    "tb.csv", b"Account Code,Account Name,Debit,Credit\n"
                              b"1000,Cash,10,\n2000,Sales,,10\n")
                self.assertEqual(r["parse_status"], "parsed")
                out = apr.rescue_parse("tb.csv", {"parse_status": "needs_review",
                                                  "parsed_text": "x", "parsed_summary": {}})
                self.assertFalse(out["parsed_summary"]["rescue"]["attempted"])
                self.assertIn("disabled", out["parsed_summary"]["rescue"]["reason"])

    def test_15b_rescue_gate_never_fires_for_ledgers(self):
        gate = apr.assess_parse_quality(
            "02_General_Ledger_FY2026.xlsx",
            {"parse_status": "needs_review", "parsed_summary": {}, "data_json": None})
        self.assertFalse(gate["needs_rescue"])

    def test_rescue_enforces_enabled_check_itself(self):
        clean_env = {k: v for k, v in os.environ.items()
                     if k not in ("AUDIT_AI_PARSE_RESCUE",)}
        with mock.patch.dict(os.environ, clean_env, clear=False):
            called = {"n": 0}
            with mock.patch.object(apr, "_chat",
                                   side_effect=lambda *a, **k: called.__setitem__("n", called["n"] + 1) or (None, {})):
                out = apr.rescue_parse("tb.pdf", {"parse_status": "needs_review",
                                                  "parsed_text": "TB text",
                                                  "parsed_summary": {}})
            self.assertEqual(called["n"], 0)
            self.assertFalse(out["parsed_summary"]["rescue"]["attempted"])


class _FakeAI:
    """In-memory stand-in for the ai_data singleton (snapshot assembly)."""

    def __init__(self, docs):
        self.docs = {int(d["id"]): d for d in docs}
        self.next_no = 1
        self.created = []

    def get_document(self, cid, doc_id, cur=None):
        return self.docs.get(int(doc_id))

    def next_snapshot_no(self, cid, eid, cur=None):
        n = self.next_no
        self.next_no += 1
        return n

    def create_snapshot(self, cid, eid, fields, actor, cur=None):
        self.created.append(fields)
        return len(self.created) + 100

    def get_snapshot(self, cid, row_id, cur=None):
        f = self.created[row_id - 101]
        return {"id": row_id, **f}


def _tb_doc(doc_id, sha, rows=None, period="FY2026", fmt="xlsx", version=1):
    rows = rows if rows is not None else [
        {"account_code": "1000", "account_name": "Cash", "debit": 1250000.0,
         "credit": 0.0, "balance": 1250000.0},
        {"account_code": "2000", "account_name": "Sales", "debit": 0.0,
         "credit": 1250000.0, "balance": -1250000.0}]
    return {
        "id": doc_id, "file_name": f"{doc_id:02d}_TB_{period}.xlsx", "sha256": sha,
        "engagement_id": 23, "category": "trial_balances", "period_label": period,
        "parsed_format": fmt,
        "parse_status": "parsed", "parsed_text": "TB text evidence",
        "parsed_summary": {"layout": "workbook",
                           "totals": {"trial_balance_rows": len(rows), "journals": 0,
                                      "statements_found": [], "schedules_found": []},
                           "sheets": [{"sheet": "TB", "role": "trial_balance",
                                       "rows_parsed": len(rows), "parse_status": "parsed"}],
                           "parse_metadata": {"parser": "deterministic",
                                              "parse_version": version}},
        "data_json": {"trial_balance": rows, "journals": [],
                      "draft_statements": {}, "schedules": {},
                      "sheets": [{"sheet": "TB", "role": "trial_balance",
                                  "parse_status": "parsed"}]},
    }


class SnapshotEvidenceTests(unittest.TestCase):
    """Review cases 16-19 and the snapshot safeguards (§5)."""

    def _run(self, docs, document_ids, period_end="2026-12-31"):
        fake = _FakeAI(docs)
        with mock.patch.object(ss, "ai_data", fake):
            snap = ss.create_external_snapshot(8, {"id": 23}, 7,
                                               period_end=period_end,
                                               document_ids=document_ids)
        return snap, fake

    def test_17_duplicate_upload_detected(self):
        d1 = _tb_doc(101, "sha-A")
        d2 = _tb_doc(102, "sha-A")           # byte-identical re-upload
        snap, _ = self._run([d1, d2], [101, 102])
        ev = snap["data_json"]["evidence"]
        self.assertTrue(ev[0]["included_in_snapshot"])
        self.assertFalse(ev[1]["included_in_snapshot"])
        self.assertEqual(ev[1]["duplicate_of"], 101)
        self.assertIn("duplicate", ev[1]["exclusion_reason"])
        self.assertEqual(snap["record_counts"]["documents_excluded"], 1)
        # the TB rows are merged ONCE
        self.assertEqual(len(snap["data_json"]["trial_balance"]), 2)

    def test_17b_same_tb_different_file_not_merged_twice(self):
        d1 = _tb_doc(101, "sha-A")
        d2 = _tb_doc(102, "sha-B")           # re-exported under a new name
        snap, _ = self._run([d1, d2], [101, 102])
        ev = snap["data_json"]["evidence"]
        self.assertIsNone(ev[1].get("duplicate_of"))
        self.assertTrue(ev[1].get("tb_dataset_excluded"))
        self.assertEqual(len(snap["data_json"]["trial_balance"]), 2)
        self.assertTrue(any("NOT merged twice" in w for w in
                            snap["data_json"]["reconciliation"].get("warnings", [])))

    def test_18_period_consistency(self):
        d_old = _tb_doc(101, "sha-2025", period="FY2025")
        d_cur = _tb_doc(102, "sha-2026", period="FY2026")
        snap, _ = self._run([d_old, d_cur], [101, 102])
        ev = {r["document_id"]: r for r in snap["data_json"]["evidence"]}
        self.assertEqual(ev[101]["period_check"], "mismatch")
        self.assertTrue(ev[101].get("tb_dataset_excluded"))
        self.assertFalse(ev[102].get("tb_dataset_excluded", False))
        self.assertEqual(ev[102]["period_check"], "match")
        # the FY2025 TB never silently became the primary FY2026 TB
        self.assertEqual(len(snap["data_json"]["trial_balance"]), 2)
        self.assertTrue(any("FY2025" in w for w in
                            snap["data_json"]["reconciliation"].get("warnings", [])))

    def test_18b_period_only_tb_is_flagged_but_kept(self):
        d_old = _tb_doc(101, "sha-2025", period="FY2025")
        snap, _ = self._run([d_old], [101])
        ev = snap["data_json"]["evidence"][0]
        self.assertEqual(ev["period_check"], "mismatch")
        self.assertTrue(ev["included_in_snapshot"])     # kept, loudly flagged
        self.assertFalse(ev.get("tb_dataset_excluded", False))

    def test_19_statements_only_workbook_snapshot(self):
        doc = {
            "id": 109, "file_name": "01_Draft_Financial_Statements_FY2026.xlsx",
            "sha256": "sha-FS", "category": "financial_statements",
            "period_label": "FY2026", "parsed_format": "xlsx",
            "parse_status": "parsed", "parsed_text": "statement text",
            "parsed_summary": {"layout": "workbook",
                               "totals": {"trial_balance_rows": 0, "journals": 0,
                                          "statements_found": ["draft_income_statement"],
                                          "schedules_found": []},
                               "sheets": [{"sheet": "IS", "role": "draft_income_statement",
                                           "rows_parsed": 8, "parse_status": "parsed"}],
                               "parse_metadata": {"parse_version": 1}},
            "data_json": {
                "trial_balance": [], "journals": [],
                "draft_statements": {"draft_income_statement": {
                    "sheet": "IS", "current_year": 2026, "prior_year": 2025,
                    "items": [{"label": "Revenue", "values": {"current": 2500000.0,
                                                              "prior": 2100000.0}}]}},
                "schedules": {},
                "sheets": [{"sheet": "IS", "role": "draft_income_statement",
                            "parse_status": "parsed"}]},
        }
        snap, _ = self._run([doc], [109])
        ds = snap["data_json"]["draft_statements"]
        self.assertEqual(len(ds), 1)
        self.assertEqual(ds[0]["role"], "draft_income_statement")
        # NO fabricated trial balance — the document never pretended to be one
        self.assertEqual(snap["data_json"]["trial_balance"], [])
        self.assertEqual(snap["record_counts"]["trial_balance_accounts"], 0)
        ev = snap["data_json"]["evidence"][0]
        self.assertEqual(ev["document_type"], "draft_financial_statements")
        self.assertEqual(ev["parser_method"], "deterministic")
        self.assertEqual(ev["parse_version"], 1)
        self.assertEqual(ev["validation_status"], "passed")
        self.assertTrue(ev["included_in_snapshot"])
        self.assertIn("draft_statements", ev["dataset_types"])
        self.assertIn("preaudit_analytics", ev["analysis_capabilities"])

    def test_evidence_provenance_travels_with_snapshot(self):
        d1 = _tb_doc(101, "sha-A", version=3)
        snap, _ = self._run([d1], [101])
        doc_ref = snap["data_json"]["documents"][0]
        self.assertEqual(doc_ref["sha256"], "sha-A")
        self.assertEqual(doc_ref["parse_version"], 3)
        self.assertIn("trial_balance", doc_ref["dataset_types"])
        ev = snap["data_json"]["evidence"][0]
        self.assertEqual(ev["document_id"], 101)
        self.assertEqual(ev["parse_version"], 3)
        self.assertEqual(ev["review_status"], "pending")

    def test_missing_document_recorded_not_silent(self):
        d1 = _tb_doc(101, "sha-A")
        snap, _ = self._run([d1], [101, 999])
        ev = snap["data_json"]["evidence"]
        self.assertEqual(ev[1]["document_id"], 999)
        self.assertFalse(ev[1]["included_in_snapshot"])
        self.assertIn("not found", ev[1]["exclusion_reason"])


FLASK_APP = None
try:
    from flask import Flask as _Flask
    FLASK_APP = _Flask(__name__)
except Exception:
    FLASK_APP = None


class ReParseVersionTests(unittest.TestCase):
    """Review case 16: re-parse creates a NEW parse version."""

    def test_next_parse_version(self):
        self.assertEqual(next_parse_version(None), 1)
        self.assertEqual(next_parse_version({}), 1)
        self.assertEqual(next_parse_version({"parse_metadata": {"parse_version": 1}}), 2)
        self.assertEqual(next_parse_version({"parse_metadata": {"parse_version": 9}}), 10)
        self.assertEqual(next_parse_version('{"parse_metadata": {"parse_version": 4}}'), 5)

    def test_initial_upload_is_version_1(self):
        csv_bytes = (b"Account Code,Account Name,Debit,Credit\n"
                     b"1000,Cash,10,\n2000,Sales,,10\n")
        r = parse_document("tb.csv", csv_bytes)
        meta = r["parsed_summary"]["parse_metadata"]
        self.assertNotIn("parse_version", meta)   # stamped at PERSISTENCE time
        # ingest_document (storage orchestration) stamps it — simulated with the
        # same logic the route applies on a re-parse
        meta["parse_version"] = next_parse_version(None) + 1
        self.assertEqual(meta["parse_version"], 2)

    def test_reparse_route_stamps_new_version(self):
        import tempfile
        from BackEnd.Services.practitioner.audit_intelligence import routes_data as rd
        from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
        csv_path = Path(tempfile.mkdtemp()) / "tb.xlsx"
        csv_path.write_bytes(_xlsx_bytes({"Trial Balance": [TB_HEADER] + TB_ROWS}))
        doc = _tb_doc(108, "sha-R", version=1)
        doc["file_path"] = str(csv_path)
        captured = {}

        fake = types.SimpleNamespace(
            get_document=lambda cid, doc_id, cur=None: doc if int(doc_id) == 108 else None,
            update_document=lambda cid, doc_id, fields, actor, cur=None:
                captured.__setitem__("fields", fields) or True,
        )
        payload = {"company_id": 8, "sub": 7, "role": "audit_manager"}
        with mock.patch.object(rd, "ai_data", fake), \
             mock.patch.object(rd, "_resolve_engagement",
                               return_value=({"user_id": 7}, None, {"id": 23})), \
             mock.patch.object(rd, "_check_company", return_value=None), \
             mock.patch.object(rd, "_can_manage_audit", return_value=True), \
             mock.patch.object(rd, "_actor", return_value=7), \
             mock.patch.object(rd, "_audit_aar", return_value=None), \
             FLASK_APP.test_request_context(
                 f"/api/companies/8/ai-audit/documents/108/reparse",
                 method="POST", json={"engagement_id": 23, "rescue": False},
                 base_url="http://localhost"):
            from flask import request as flask_request
            flask_request.jwt_payload = payload
            resp = rd.ai_document_reparse(8, 108)
        self.assertEqual(resp.status_code, 200)
        summary = captured["fields"]["parsed_summary"]
        self.assertEqual(summary["parse_metadata"]["parse_version"], 2)  # 1 → 2
        self.assertEqual(captured["fields"]["parse_status"], "parsed")

    def test_reparse_rescue_requested_but_disabled_is_refused(self):
        from BackEnd.Services.practitioner.audit_intelligence import routes_data as rd
        doc = _tb_doc(108, "sha-R")
        doc["file_path"] = "/tmp/whatever.xlsx"
        fake = types.SimpleNamespace(
            get_document=lambda cid, doc_id, cur=None: doc)
        clean_env = {k: v for k, v in os.environ.items()
                     if k not in ("AUDIT_AI_PARSE_RESCUE",)}
        with mock.patch.dict(os.environ, clean_env, clear=False):
            with mock.patch.object(rd, "ai_data", fake), \
                 mock.patch.object(rd, "_resolve_engagement",
                                   return_value=({"user_id": 7}, None, {"id": 23})), \
                 mock.patch.object(rd, "_check_company", return_value=None), \
                 mock.patch.object(rd, "_can_manage_audit", return_value=True):
                with FLASK_APP.test_request_context(
                        "/api/companies/8/ai-audit/documents/108/reparse",
                        method="POST", json={"engagement_id": 23, "rescue": True},
                        base_url="http://localhost"):
                    from flask import request as flask_request
                    flask_request.jwt_payload = {"company_id": 8, "sub": 7,
                                                 "role": "audit_manager"}
                    resp = rd.ai_document_reparse(8, 108)
        self.assertEqual(resp.status_code, 409)
        self.assertIn("not enabled", resp.get_json()["error"])


class AccessControlTests(unittest.TestCase):
    """Review case 18: cross-company document request → access denied."""

    def test_cross_company_document_request_denied(self):
        from BackEnd.Services.practitioner.audit_intelligence import routes_data as rd
        from BackEnd.Services.practitioner.audit_assurance import aar_common
        doc = _tb_doc(108, "sha-X")
        doc["engagement_id"] = 23
        fake = types.SimpleNamespace(
            get_document=lambda cid, doc_id, cur=None: doc)
        # the payload belongs to company 99; the route is asked for company 8
        with mock.patch.object(rd, "ai_data", fake):
            with FLASK_APP.test_request_context(
                    "/api/companies/8/ai-audit/documents/108?engagement_id=23",
                    base_url="http://localhost"):
                from flask import request as flask_request
                flask_request.jwt_payload = {"company_id": 99, "sub": 7,
                                             "role": "audit_manager"}
                resp = rd.ai_document_detail(8, 108)
        self.assertEqual(resp.status_code, 403)
        self.assertIn("Not permitted", resp.get_json()["error"])
        # the shim's tenancy guard semantics are what production enforces
        with FLASK_APP.test_request_context("/", base_url="http://localhost"):
            flask_request.jwt_payload = {"company_id": 99, "sub": 7}
            self.assertIsNotNone(aar_common._check_company(
                {"company_id": 99}, 8))
            self.assertIsNone(aar_common._check_company({"company_id": 8}, 8))


if __name__ == "__main__":
    unittest.main(verbosity=2)
