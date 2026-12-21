"""Pre-audit analysis tests for document-only (non-provisioned) engagements.

Covers the new GC-02 (financial going concern, ISA 570) and PA-05 (draft-FS
completeness review) added to preliminary_analytics.py, plus the sign
normalisation of parenthesised P&L expense lines and the integration points
(risk scoring, rule-based explanations, GC-01 dataset path).

Run: python3 /home/z/my-project/scripts/test_preaudit.py
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

# stub `flask` so the pure analytics modules import without the runtime stack
# (same technique as BackEnd/Services/practitioner/audit_intelligence/tests)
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
sys.modules.setdefault("flask", flask_stub)

PKG = Path("/home/z/my-project/work/pkg")
for p in (str(PKG), str(PKG / "BackEnd")):
    if p not in sys.path:
        sys.path.insert(0, p)

from BackEnd.Services.practitioner.audit_intelligence.preliminary_analytics import (  # noqa: E402
    parse_financial_statements, run_preliminary_analytics,
)
from BackEnd.Services.practitioner.audit_intelligence.risk_engine import (  # noqa: E402
    apply_risk_scoring,
)
from BackEnd.Services.practitioner.audit_intelligence.ai_explanations import (  # noqa: E402
    RuleBasedProvider,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics.engine import (  # noqa: E402
    run_analysis,
)

FAILURES: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    status = "PASS" if cond else "FAIL"
    print(f"  [{status}] {label}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(label)


# ─────────────────────────────────────────────────────────────────────────────
# Synthetic uploaded documents
# ─────────────────────────────────────────────────────────────────────────────
STRESSED_FS = """ACME Trading Ltd
Draft Statement of profit or loss for the year ended 31 December 2026
Revenue 12,400,000 11,000,000
Cost of sales (9,300,000) (7,700,000)
Gross profit 3,100,000 3,300,000
Operating expenses (4,850,000) (3,900,000)
Operating profit (1,750,000) (600,000)
Finance costs (820,000) (450,000)
Loss before tax (2,570,000) (1,050,000)
Loss for the year (2,570,000) (1,050,000)
Draft Statement of financial position as at 31 December 2026
Property, plant and equipment 4,200,000 5,000,000
Inventories 900,000 1,200,000
Trade and other receivables 1,500,000 1,400,000
Cash and bank balances (150,000) 300,000
Total current assets 2,250,000 2,900,000
Total assets 6,450,000 7,900,000
Trade and other payables 3,800,000 3,100,000
Borrowings 4,600,000 3,900,000
Total liabilities 8,400,000 7,000,000
Share capital 1,000,000 1,000,000
Retained earnings (2,950,000) (100,000)
Total equity (1,950,000) 900,000
Notes to the financial statements
Going concern
The directors have prepared these draft financial statements on a going
concern basis despite the loss for the year; facility restructuring is under
discussion with the bank.
"""

HEALTHY_FS = """ACME Trading Ltd
Statement of profit or loss for the year ended 31 December 2026
Revenue 12,400,000 11,000,000
Cost of sales (8,120,000) (7,700,000)
Gross profit 4,280,000 3,300,000
Operating expenses (2,730,000) (2,250,000)
Operating profit 1,550,000 1,050,000
Finance costs (300,000) (350,000)
Profit before tax 1,250,000 700,000
Income tax expense (375,000) (210,000)
Profit for the year 875,000 490,000
Statement of financial position as at 31 December 2026
Property, plant and equipment 4,200,000 5,000,000
Inventories 1,100,000 1,200,000
Trade and other receivables 1,600,000 1,400,000
Cash and bank balances 850,000 300,000
Total current assets 3,550,000 2,900,000
Total assets 7,750,000 7,900,000
Trade and other payables 2,400,000 3,100,000
Provisions 200,000 250,000
Borrowings 3,000,000 3,900,000
Total liabilities 5,600,000 7,250,000
Share capital 1,000,000 1,000,000
Retained earnings 1,150,000 650,000
Total equity 2,150,000 1,650,000
Statement of cash flows for the year ended 31 December 2026
Cash flows from operating activities 1,010,000 640,000
Statement of changes in equity for the year ended 31 December 2026
Notes to the financial statements
Accounting policies
Going concern
The directors are not aware of material uncertainties affecting going concern.
"""

MEMO_DOC = """Internal memo — engagement planning.
Discussed the audit timetable with the client finance team.
No financial statements were provided in this document.
"""


def _docs(*texts):
    return [{"document_id": i + 1, "file_name": f"doc-{i + 1}.pdf", "parsed_text": t}
            for i, t in enumerate(texts)]


# ─────────────────────────────────────────────────────────────────────────────
def test_extraction_loss_labels():
    print("== Extraction: loss labels and signs ==")
    ex = parse_financial_statements(_docs(STRESSED_FS))
    check("status parsed", ex["status"] == "parsed", ex["status"])
    items = ex["items"]
    check("profit_for_year extracted as loss", items["profit_for_year"]["current"] == -2_570_000.0,
          str(items.get("profit_for_year")))
    check("prior-year loss extracted", items["profit_for_year"]["prior"] == -1_050_000.0)
    check("cost of sales parenthesised negative", items["cost_of_sales"]["current"] == -9_300_000.0)
    check("equity negative", items["total_equity"]["current"] == -1_950_000.0)
    check("core items >= 4", len(ex["core_items_found"]) >= 4, ex["completeness"])

    # column_order flip
    ex2 = parse_financial_statements(_docs(STRESSED_FS), column_order="prior_first")
    check("prior_first flips columns", ex2["items"]["revenue"]["current"] == 11_000_000.0)


def test_stressed_going_concern():
    print("== GC-02: financial going concern on stressed draft ==")
    out = run_preliminary_analytics(_docs(STRESSED_FS), materiality={"overall": 620_000.0},
                                    period_label="2026-12-31",
                                    non_financial_indicators=[
                                        {"type": "covenant_breach", "detail": "covenant breach discussion"},
                                        {"type": "litigation", "detail": "legal claim filed"}])
    ids = [r["test_id"] for r in out["results"]]
    check("GC-02 present in results", "GC-02" in ids, str(ids))
    check("PA-01..PA-05 all present",
          all(t in ids for t in ("PA-01", "PA-02", "PA-03", "PA-04", "PA-05")) or
          all(t in ids for t in ("PA-01", "PA-02", "PA-03", "PA-05")), str(ids))
    gc = next(r for r in out["results"] if r["test_id"] == "GC-02")
    check("GC-02 flagged", gc["status"] == "flag", gc["status"])
    check("GC-02 severity critical", gc["severity"] == "critical", gc["severity"])
    inds = gc["metrics"]["indicators"]
    check("loss indicator", any("Loss for the period" in i for i in inds), str(inds))
    check("repeated losses indicator", any("Losses repeated" in i for i in inds))
    check("negative equity indicator", any("Negative equity" in i for i in inds))
    check("negative working capital indicator", any("Negative working capital" in i for i in inds))
    check("current ratio indicator", any("Current ratio" in i for i in inds))
    check("interest cover indicator", any("Interest coverage" in i for i in inds))
    check("overdraft indicator", any("overdrawn" in i for i in inds))
    check("interest cover computed with sign fix", gc["metrics"]["interest_coverage"] is not None
          and gc["metrics"]["interest_coverage"] < 1.5, str(gc["metrics"]["interest_coverage"]))
    check("working capital -1.55m", gc["metrics"]["working_capital"] == -1_550_000.0,
          str(gc["metrics"]["working_capital"]))
    check("non-financial signals counted", gc["metrics"]["non_financial_signal_count"] == 2)
    check("description cross-references GC-01", "GC-01" in (gc["finding"]["description"] or ""))
    check("ISA 570 referenced", any(r.get("standard") == "ISA 570"
                                    for r in gc["finding"]["isa_refs"]))
    check("financial impact quantified", gc["finding"]["financial_impact"] == 2_570_000.0,
          str(gc["finding"]["financial_impact"]))

    # expense movements read as magnitudes (a cost increase is positive)
    pa1 = next(r for r in out["results"] if r["test_id"] == "PA-01")
    cos_flag = next((f for f in pa1["details"]["flags"] if f["item"] == "cost_of_sales"), None)
    check("cost of sales increase reads positive (+20.78%)",
          cos_flag is not None and cos_flag["movement_pct"] == 20.78,
          str(cos_flag))
    check("payables-keeps-pace is NOT flagged as lagging",
          not any(f["item"] == "payables_vs_cost_of_sales" for f in pa1["details"]["flags"]),
          str([f["item"] for f in pa1["details"]["flags"]]))

    # balance integrity: assets 6.45m = liabilities 8.4m + equity -1.95m
    pa3 = next(r for r in out["results"] if r["test_id"] == "PA-03")
    check("draft balances", pa3["status"] == "pass", pa3["message"])

    # completeness: cash flow + SOCIE missing from the stressed package
    pa5 = next((r for r in out["results"] if r["test_id"] == "PA-05"), None)
    check("PA-05 present", pa5 is not None)
    check("PA-05 flags missing statements", pa5 and pa5["status"] == "flag",
          pa5["message"] if pa5 else "missing")
    missing = pa5["metrics"]["missing_components"] if pa5 else []
    check("cash flow statement missing", any("cash flow" in m for m in missing), str(missing))
    check("changes in equity missing", any("changes in equity" in m for m in missing), str(missing))
    check("comparatives NOT missing (prior figures exist)",
          not any("comparative" in m for m in missing), str(missing))
    check("PA-05 severity medium (2 missing)", pa5 and pa5["severity"] == "medium", pa5["severity"] if pa5 else "")

    findings = {f["test_id"]: f for f in out["findings"]}
    check("GC-02 finding emitted", "GC-02" in findings)
    check("PA-05 finding emitted", "PA-05" in findings)
    check("extraction carries going_concern_assessment",
          "going_concern_assessment" in out["extraction"])
    check("extraction carries completeness_review",
          "completeness_review" in out["extraction"])


def test_healthy_going_concern():
    print("== GC-02/PA: healthy draft produces no false flags ==")
    out = run_preliminary_analytics(_docs(HEALTHY_FS), period_label="2026-12-31")
    gc = next(r for r in out["results"] if r["test_id"] == "GC-02")
    check("GC-02 passes on healthy figures", gc["status"] == "pass", gc["message"])
    check("no GC-02 financial indicators", not gc["metrics"]["indicators"])
    check("interest cover not faked to 1.0x",
          gc["metrics"]["interest_coverage"] is None or gc["metrics"]["interest_coverage"] > 1.5,
          str(gc["metrics"]["interest_coverage"]))
    pa1 = next(r for r in out["results"] if r["test_id"] == "PA-01")
    flag_items = [f["item"] for f in pa1["details"]["flags"]]
    check("PA-01 flags only favorable P&L movements on healthy draft",
          not any(i in ("gross_margin_pct", "net_margin_pct", "interest_cover_x")
                  for i in flag_items), str(flag_items))
    check("healthy P&L subtotal flags are favorable growth",
          all(f["movement_pct"] > 0 for f in pa1["details"]["flags"]
              if f["item"] in ("operating_profit", "profit_before_tax", "profit_for_year")),
          str([(f["item"], f["movement_pct"]) for f in pa1["details"]["flags"]]))
    check("expense movements reported on magnitude (cost up reads positive)",
          all(f["movement_pct"] > 0 for f in pa1["details"]["flags"]
              if f["item"] == "operating_expenses"),
          str([(f["item"], f["movement_pct"]) for f in pa1["details"]["flags"]]))
    pa3 = next(r for r in out["results"] if r["test_id"] == "PA-03")
    check("healthy draft balances", pa3["status"] == "pass", pa3["message"])
    pa5 = next(r for r in out["results"] if r["test_id"] == "PA-05")
    check("PA-05 passes with full package", pa5["status"] == "pass", pa5["message"])
    check("no PA-05 finding when complete",
          not any(f["test_id"] == "PA-05" for f in out["findings"]))
    check("no GC-02 finding when healthy",
          not any(f["test_id"] == "GC-02" for f in out["findings"]))


def test_memo_only_documents():
    print("== PA-04/PA-05: no financial content ==")
    out = run_preliminary_analytics(_docs(MEMO_DOC), period_label="2026-12-31")
    ids = [r["test_id"] for r in out["results"]]
    check("PA-04 sparse finding", "PA-04" in ids, str(ids))
    check("PA-05 completeness still reviewed", "PA-05" in ids, str(ids))
    pa5 = next(r for r in out["results"] if r["test_id"] == "PA-05")
    check("PA-05 severity high (many missing)", pa5["severity"] == "high", pa5["severity"])
    check("no GC-02 without extractable figures", "GC-02" not in ids, str(ids))
    check("empty upload returns nothing", run_preliminary_analytics([])["results"] == [])


def test_engine_and_scoring_integration():
    print("== Integration: engine GC-01 + scoring + explanations ==")
    # GC-01 still owns the non-financial half via the dataset
    dataset = {"mode": "external", "trial_balance": [], "journals": [],
               "non_financial_indicators": [{"type": "covenant_breach", "detail": "bank notice"}],
               "period_end": "2026-12-31"}
    outcome = run_analysis(dataset, extras={})
    gc01 = next(r for r in outcome["results"] if r.get("test_id") == "GC-01")
    check("GC-01 flags non-financial signals", gc01["status"] == "flag", gc01["message"])
    check("GC-01 title signals-only",
          "Non-financial" in (gc01["finding"]["title"] if gc01.get("finding") else ""),
          gc01.get("finding", {}).get("title", ""))

    # risk scoring + rule-based explanations over the new findings
    out = run_preliminary_analytics(_docs(STRESSED_FS), materiality={"overall": 620_000.0},
                                    non_financial_indicators=[])
    gc02 = next(f for f in out["findings"] if f["test_id"] == "GC-02")
    gc02 = apply_risk_scoring(dict(gc02), {"overall": 620_000.0})
    check("GC-02 survives scoring (critical)", gc02["risk_rating"] == "critical",
          gc02["risk_rating"])
    expl = RuleBasedProvider().explain_finding(gc02)
    check("GC-02 explanation mentions financial indicators",
          "Financial indicators" in expl["explanation"], expl["explanation"][:120])

    pa5 = next(f for f in out["findings"] if f["test_id"] == "PA-05")
    pa5 = apply_risk_scoring(dict(pa5), {})
    expl5 = RuleBasedProvider().explain_finding(pa5)
    check("PA-05 explanation is completeness-specific",
          "missing required components" in expl5["explanation"], expl5["explanation"][:120])
    check("PA-05 keeps medium rating", pa5["risk_rating"] == "medium", pa5["risk_rating"])

    # reproducibility of the finding payload (deterministic analysis)
    out2 = run_preliminary_analytics(_docs(STRESSED_FS), materiality={"overall": 620_000.0},
                                     non_financial_indicators=[])
    check("analysis is deterministic",
          [f["test_id"] for f in out["findings"]] == [f["test_id"] for f in out2["findings"]]
          and out["findings"][0]["supporting_figures"] == out2["findings"][0]["supporting_figures"])


def main():
    test_extraction_loss_labels()
    test_stressed_going_concern()
    test_healthy_going_concern()
    test_memo_only_documents()
    test_engine_and_scoring_integration()
    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s):")
        for f in FAILURES:
            print(f"  - {f}")
        sys.exit(1)
    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
