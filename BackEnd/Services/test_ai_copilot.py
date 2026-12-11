"""
Unit tests for BackEnd/Services/ai_copilot_service.py and
BackEnd/Services/routes/ai_copilot_routes.py.

Uses mocked google-genai client & db_service so tests run offline without
requiring live Postgres or Gemini API credentials.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from flask import Flask

# Ensure repo root is importable when executed directly
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from BackEnd.Services import ai_copilot_service as svc  # noqa: E402
from BackEnd.Services import receipt_scan_ai as receipt_ai  # noqa: E402

# Stub BackEnd.Services.db_service before importing routes so tests do not
# attempt a live PostgreSQL pool connection at module import time.
_stub_db_mod = SimpleNamespace(db_service=MagicMock())
sys.modules.setdefault("BackEnd.Services.db_service", _stub_db_mod)

from BackEnd.Services.routes import ai_copilot_routes as routes_mod  # noqa: E402


class _FakeDB:
    def __init__(self):
        self.calls = []

    def get_company(self, company_id: int):
        self.calls.append(("get_company", company_id))
        return {
            "id": company_id,
            "name": "Acme Trading (Pty) Ltd",
            "currency": "ZAR",
            "industry": "Retail",
            "sub_industry": "General",
            "country": "ZA",
            "fin_year_start": "2026-03-01",
            "first_reporting_period_start": None,
            "financial_year_end_month": 2,
            "financial_year_end_day": 28,
            "inventory_mode": "perpetual",
            "vat": "4123456789",
        }

    def get_pnl_mini(self, company_id: int, date_from, date_to):
        self.calls.append(("get_pnl_mini", company_id, date_from.isoformat(), date_to.isoformat()))
        return [
            {"label": "Revenue", "amount": 250000.0},
            {"label": "Operating Expenses", "amount": -140000.0},
            {"label": "Net Profit", "amount": 110000.0},
        ]

    def get_trial_balance(self, company_id: int, date_from=None, date_to=None):
        self.calls.append(("get_trial_balance", company_id))
        return [
            {"account": "IS_REV_4000", "name": "Sales Revenue", "category": "Revenue", "section": "Revenue", "debit_total": 0.0, "credit_total": 250000.0},
            {"account": "IS_EXP_5100", "name": "Rent Expense", "category": "Expense", "section": "Operating Expenses", "debit_total": 140000.0, "credit_total": 0.0},
        ]

    def get_trial_balance_with_meta(self, company_id: int, date_from=None, date_to=None):
        self.calls.append(("get_trial_balance_with_meta", company_id))
        return [
            {"account": "BS_CA_1000", "name": "Cash and Bank", "category": "Asset", "section": "Current Assets", "debit_total": 95000.0, "credit_total": 0.0, "closing_balance": 95000.0},
        ]

    def get_cashflow_mini(self, company_id: int, date_from=None, date_to=None, method="direct", compare="none"):
        self.calls.append(("get_cashflow_mini", company_id))
        return [
            {"section": "operating", "label": "Net cash from operating activities", "amount": 85000.0},
            {"section": "investing", "label": "Net cash from investing activities", "amount": -10000.0},
            {"section": "financing", "label": "Net cash from financing activities", "amount": 0.0},
        ]

    def get_ar_aging_report(self, company_id: int, *, as_at, customer_id=None):
        return {"totals": {"0_30": 15000.0, "31_60": 5000.0, "total": 20000.0}, "customers": []}

    def get_ap_aging_report(self, company_id: int, *, as_at, vendor_id=None):
        return {"totals": {"current": 8000.0, "1_30": 2000.0, "total": 10000.0}, "vendors": []}

    def get_ar_control_balance(self, company_id: int, *, as_of=None):
        return {"balance": 20000.0}

    def get_ap_control_balance(self, company_id: int, *, as_of=None):
        return {"balance": 10000.0}

    def get_journals_with_lines_for_period(self, company_id: int, date_from, date_to):
        return [{"id": 10, "date": "2026-11-15", "ref": "JNL-10", "description": "Office rent", "lines": []}]


class TestAICopilotService(unittest.TestCase):
    def test_status_unconfigured_vs_configured(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}, clear=False):
            st = svc.get_copilot_status()
            self.assertTrue(st["ok"])
            self.assertFalse(st["configured"])
            self.assertFalse(st["api_key_configured"])

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=False):
            st = svc.get_copilot_status()
            self.assertTrue(st["configured"])
            self.assertTrue(st["sdk_installed"])
            self.assertEqual(st["model"], "gemini-4-hydrogen")

    def test_run_copilot_chat_function_calling_loop(self):
        db = _FakeDB()
        fake_client = MagicMock()

        fc_step = SimpleNamespace(
            type="function_call",
            id="call_1",
            name="get_profit_and_loss",
            arguments={"preset": "ytd"},
        )
        turn1 = SimpleNamespace(id="int_1", steps=[fc_step], output_text="", usage=None)
        turn2 = SimpleNamespace(
            id="int_2",
            steps=[SimpleNamespace(type="model_output", content=[])],
            output_text="Net profit YTD is **ZAR 110,000.00** on revenue of ZAR 250,000.00.",
            usage=SimpleNamespace(total_input_tokens=100, total_output_tokens=25, total_tokens=125),
        )
        fake_client.interactions.create.side_effect = [turn1, turn2]

        with patch.object(
            svc,
            "_provider_order",
            return_value=[{"name": "gemini", "model": "gemini-4-hydrogen"}],
        ), patch.object(svc, "_create_client", return_value=fake_client):
            res = svc.run_copilot_chat(db, 42, "What is my YTD profit?")

        self.assertTrue(res["ok"])
        self.assertEqual(res["interaction_id"], "int_2")
        self.assertIn("110,000.00", res["reply"])
        self.assertEqual(len(res["tools_used"]), 1)
        self.assertEqual(res["tools_used"][0]["name"], "get_profit_and_loss")
        self.assertTrue(res["tools_used"][0]["ok"])

        # Verify company_id=42 was passed strictly to DB calls
        self.assertTrue(any(c[0] == "get_pnl_mini" and c[1] == 42 for c in db.calls))

        # Verify turn2 passed previous_interaction_id and matching function_result
        second_call_kwargs = fake_client.interactions.create.call_args_list[1].kwargs
        self.assertEqual(second_call_kwargs["previous_interaction_id"], "int_1")
        self.assertEqual(second_call_kwargs["input"][0]["type"], "function_result")
        self.assertEqual(second_call_kwargs["input"][0]["call_id"], "call_1")
        self.assertEqual(second_call_kwargs["input"][0]["name"], "get_profit_and_loss")

    def test_stream_copilot_chat_with_tool_and_text_deltas(self):
        db = _FakeDB()
        fake_client = MagicMock()

        stream_turn1 = [
            SimpleNamespace(event_type="interaction.created", interaction=SimpleNamespace(id="int_s1")),
            SimpleNamespace(
                event_type="step.start",
                index=0,
                step=SimpleNamespace(type="function_call", id="call_s1", name="get_ar_ap_aging", arguments=None),
            ),
            SimpleNamespace(
                event_type="step.delta",
                index=0,
                delta=SimpleNamespace(type="arguments_delta", arguments='{"as_at": "2026-12-01"}'),
            ),
            SimpleNamespace(event_type="step.stop", index=0),
            SimpleNamespace(event_type="interaction.completed", interaction=SimpleNamespace(id="int_s1", usage=None)),
        ]
        stream_turn2 = [
            SimpleNamespace(event_type="interaction.created", interaction=SimpleNamespace(id="int_s2")),
            SimpleNamespace(event_type="step.start", index=0, step=SimpleNamespace(type="model_output")),
            SimpleNamespace(event_type="step.delta", index=0, delta=SimpleNamespace(type="text", text="AR total is ")),
            SimpleNamespace(event_type="step.delta", index=0, delta=SimpleNamespace(type="text", text="ZAR 20,000.00.")),
            SimpleNamespace(
                event_type="interaction.completed",
                interaction=SimpleNamespace(
                    id="int_s2",
                    usage=SimpleNamespace(total_input_tokens=50, total_output_tokens=15, total_tokens=65),
                ),
            ),
        ]
        fake_client.interactions.create.side_effect = [iter(stream_turn1), iter(stream_turn2)]

        with patch.object(
            svc,
            "_provider_order",
            return_value=[{"name": "gemini", "model": "gemini-4-hydrogen"}],
        ), patch.object(svc, "_create_client", return_value=fake_client):
            events = list(svc.stream_copilot_chat(db, 7, "Check AR aging"))

        types = [e["type"] for e in events]
        self.assertEqual(types, ["meta", "tool_call", "tool_result", "meta", "delta", "delta", "done"])
        self.assertEqual(events[-1]["interaction_id"], "int_s2")
        text = "".join(e["text"] for e in events if e["type"] == "delta")
        self.assertEqual(text, "AR total is ZAR 20,000.00.")

    def test_attachment_validation_and_multimodal_block(self):
        pdf_b64 = base64.b64encode(b"%PDF-1.4 fake").decode("ascii")
        blocks = svc._build_user_input(
            "Check this invoice",
            screen_context="ap",
            attachment={"mime_type": "application/pdf", "data_base64": pdf_b64},
        )
        self.assertIsInstance(blocks, list)
        self.assertEqual(blocks[0]["type"], "text")
        self.assertIn("[Active FinSage Screen: ap]", blocks[0]["text"])
        self.assertEqual(blocks[1]["type"], "document")
        self.assertEqual(blocks[1]["mime_type"], "application/pdf")

        with self.assertRaises(ValueError):
            svc._build_user_input(
                "Bad file",
                attachment={"mime_type": "application/x-msdownload", "data_base64": pdf_b64},
            )

    def test_generate_executive_brief(self):
        db = _FakeDB()
        fake_client = MagicMock()
        brief_json = {
            "headline": "Healthy profitability with strong cash coverage.",
            "health_status": "strong",
            "key_metrics": [
                {"label": "YTD Revenue", "value": "ZAR 250,000.00", "note": "Strong margin"},
            ],
            "risks_and_anomalies": ["ZAR 5,000 AR in 31-60 bucket"],
            "recommended_actions": ["Follow up on overdue customer invoices"],
        }
        fake_client.interactions.create.return_value = SimpleNamespace(
            output_text=json.dumps(brief_json),
            usage=SimpleNamespace(total_input_tokens=200, total_output_tokens=80, total_tokens=280),
        )

        with patch.object(
            svc,
            "_provider_order",
            return_value=[{"name": "gemini", "model": "gemini-4-hydrogen"}],
        ), patch.object(svc, "_create_client", return_value=fake_client):
            res = svc.generate_executive_brief(db, 42, preset="ytd")

        self.assertTrue(res["ok"])
        self.assertEqual(res["brief"]["health_status"], "strong")
        call_kwargs = fake_client.interactions.create.call_args.kwargs
        self.assertEqual(call_kwargs["response_format"]["mime_type"], "application/json")
        self.assertFalse(call_kwargs["store"])



class TestAICopilotRoutes(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)

        self.app.register_blueprint(routes_mod.ai_copilot_bp)
        self.client = self.app.test_client()

    def _with_mock_auth(self, user_company_id: int):
        def mock_user_context(user_id, company_id, delegated_fallback=None):
            if int(company_id) != int(user_company_id):
                return None

            return {
                "id": 1,
                "company_id": int(company_id),
                "user_role": "owner",
            }

        return patch(
            "BackEnd.Services.auth_middleware.decode_jwt",
            return_value={"sub": 1, "company_id": user_company_id},
        ), patch(
            "BackEnd.Services.auth_middleware.db_service.get_user_by_id",
            return_value={"id": 1, "is_active": True},
        ), patch(
            "BackEnd.Services.auth_middleware.db_service.execute_sql",
            return_value=None,
        ), patch(
            "BackEnd.Services.auth_middleware.db_service.get_user_context",
            side_effect=mock_user_context,
        ), patch(
            "BackEnd.Services.auth_middleware.db_service.fetch_one",
            return_value=None,
        )

    def test_status_and_cross_company_guard(self):
        p1, p2, p3, p4, p5 = self._with_mock_auth(10)
        with p1, p2, p3, p4, p5, patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
            r_ok = self.client.get(
                "/api/companies/10/ai-copilot/status",
                headers={"Authorization": "Bearer dummy"},
            )
            self.assertEqual(r_ok.status_code, 200)
            self.assertFalse(r_ok.get_json()["configured"])

            r_forbidden = self.client.get(
                "/api/companies/99/ai-copilot/status",
                headers={"Authorization": "Bearer dummy"},
            )
            self.assertEqual(r_forbidden.status_code, 403)

    def test_chat_validation_and_503_when_unconfigured(self):
        p1, p2, p3, p4, p5 = self._with_mock_auth(10)
        with p1, p2, p3, p4, p5, patch.dict(os.environ, {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}, clear=False):
            r_empty = self.client.post(
                "/api/companies/10/ai-copilot/chat",
                headers={"Authorization": "Bearer dummy"},
                json={"message": "   "},
            )
            self.assertEqual(r_empty.status_code, 400)

            r_unconf = self.client.post(
                "/api/companies/10/ai-copilot/chat",
                headers={"Authorization": "Bearer dummy"},
                json={"message": "Summarize P&L"},
            )
            self.assertEqual(r_unconf.status_code, 503)
            self.assertEqual(r_unconf.get_json()["code"], "AI_PROVIDER_NOT_CONFIGURED")

    def test_stream_and_brief_routes(self):
        p1, p2, p3, p4, p5 = self._with_mock_auth(10)
        fake_stream = iter([
            {"type": "meta", "interaction_id": "int_r1", "model": "gemini-4-hydrogen"},
            {"type": "delta", "text": "Hello "},
            {"type": "delta", "text": "FinSage"},
            {"type": "done", "interaction_id": "int_r1", "model": "gemini-4-hydrogen", "usage": None},
        ])
        fake_brief = {
            "ok": True,
            "preset": "ytd",
            "period": {"from": "2026-03-01", "to": "2026-12-02", "label": "2026-03-01 → 2026-12-02"},
            "currency": "ZAR",
            "model": "gemini-4-hydrogen",
            "brief": {
                "headline": "Solid YTD performance.",
                "health_status": "strong",
                "key_metrics": [],
                "risks_and_anomalies": [],
                "recommended_actions": [],
            },
            "usage": None,
        }
        with p1, p2, p3, p4, p5, patch.object(
            routes_mod, "stream_copilot_chat", return_value=fake_stream
        ), patch.object(
            routes_mod, "generate_executive_brief", return_value=fake_brief
        ):
            r_stream = self.client.post(
                "/api/companies/10/ai-copilot/chat/stream",
                headers={"Authorization": "Bearer dummy"},
                json={"message": "Hi"},
            )
            self.assertEqual(r_stream.status_code, 200)
            self.assertIn("text/event-stream", r_stream.content_type)
            body = r_stream.get_data(as_text=True)
            self.assertIn('"type": "delta"', body)
            self.assertIn('"text": "FinSage"', body)

            r_brief = self.client.post(
                "/api/companies/10/ai-copilot/brief",
                headers={"Authorization": "Bearer dummy"},
                json={"preset": "ytd"},
            )
            self.assertEqual(r_brief.status_code, 200)
            self.assertTrue(r_brief.get_json()["ok"])
            self.assertEqual(r_brief.get_json()["brief"]["health_status"], "strong")


class TestReceiptScanGemini(unittest.TestCase):
    def test_extract_document_uses_gemini_for_pdf_and_image(self):
        import tempfile

        sample_facts = {
            "doc_type": "supplier_invoice",
            "vendor": "Makro Wholesale",
            "vendor_vat_no": "4111222333",
            "doc_no": "INV-9001",
            "doc_date": "2026-11-28",
            "currency": "ZAR",
            "line_items": [{"description": "Office paper", "amount": 1150.0}],
            "subtotal": 1000.0,
            "tax_amount": 150.0,
            "total_amount": 1150.0,
            "vat_rate_percent": 15,
            "paid_by": "bank",
        }
        fake_client = MagicMock()
        fake_client.interactions.create.return_value = SimpleNamespace(
            output_text=json.dumps(sample_facts)
        )

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
            tf.write(b"%PDF-1.4 scanned-receipt")
            pdf_path = tf.name

        try:
            with patch.dict(
                os.environ,
                {"GEMINI_API_KEY": "test-key", "FS_RECEIPT_AI_PROVIDER": ""},
                clear=False,
            ), patch("google.genai.Client", return_value=fake_client):
                res = receipt_ai.extract_document(pdf_path, "application/pdf")
        finally:
            os.remove(pdf_path)

        self.assertEqual(res["engine"], "gemini")
        self.assertEqual(res["facts"]["vendor"], "Makro Wholesale")
        self.assertEqual(res["facts"]["total_amount"], 1150.0)
        self.assertFalse(res["needs_review"])

        call_kwargs = fake_client.interactions.create.call_args.kwargs
        self.assertEqual(call_kwargs["model"], "gemini-4-hydrogen")
        self.assertEqual(call_kwargs["input"][1]["type"], "document")
        self.assertEqual(call_kwargs["input"][1]["mime_type"], "application/pdf")
        self.assertEqual(call_kwargs["response_format"]["mime_type"], "application/json")

    def test_extract_document_skips_gemini_when_openai_provider_forced(self):
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test-key", "FS_RECEIPT_AI_PROVIDER": "openai_compatible"},
            clear=False,
        ):
            self.assertIsNone(receipt_ai._extract_via_gemini("nonexistent.png", "image/png"))


if __name__ == "__main__":
    unittest.main()
