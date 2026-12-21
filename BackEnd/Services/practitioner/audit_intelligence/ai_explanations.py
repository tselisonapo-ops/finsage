"""FinSage AI Audit Intelligence — AI reasoning layer (Phase 10).

Provider abstraction (plan §10.6): the analytical engine never hardcodes a
provider. Two implementations ship:

* RuleBasedProvider — deterministic template explanations built from the
  computed metrics. Always available, offline, fully auditable. This is the
  DEFAULT.
* LLMProvider — an OpenAI-compatible chat-completions endpoint configured via
  environment variables. It receives ONLY the computed metrics JSON (never raw
  client datasets, never personal data) and its output is clearly marked as AI
  interpretation. Any failure falls back to the rule-based provider.

The AI explains and contextualises the deterministic results; it never
calculates balances and its confidence score is stored separately from the
auditor's assessed risk (plan §10.1, §3.3).
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Optional


class AuditAIProvider:
    name = "base"

    def explain_finding(self, finding: dict, context: Optional[dict] = None) -> dict:
        raise NotImplementedError

    def summarise_run(self, summary: dict) -> str:
        raise NotImplementedError


# ─────────────────────────────────────────────────────────────────────────────
# Rule-based provider (default, deterministic)
# ─────────────────────────────────────────────────────────────────────────────
class RuleBasedProvider(AuditAIProvider):
    name = "rule_based_v1"

    _CATEGORY_EXPLANATIONS = {
        "revenue_recognition": "Revenue movements flagged here are those inconsistent with "
        "underlying cash generation, receivables behaviour or year-end patterns. Revenue "
        "recognition is a presumed fraud risk area under ISA 240 and therefore any unusual "
        "pattern deserves corroboration with dispatch evidence and subsequent receipts.",
        "expense_understatement": "The flagged expense behaviour is inconsistent with business "
        "activity — expenses that fail to track activity can indicate deferral, capitalisation "
        "or incomplete recording, which directly affects profit measurement.",
        "journal_entry": "The flagged journals bypass or stress the normal control path. "
        "Journal entry testing is a direct response to fraud risk (ISA 240 par. 31-32); the "
        "entries listed carry their source references for direct inspection.",
        "earnings_quality": "Reported earnings and the underlying cash generation diverge. "
        "Accrual-intensive profits are more fragile than cash-backed profits and warrant "
        "additional evidence over the accrual components.",
        "going_concern": "Financial indicators associated with going-concern stress are "
        "present. ISA 570 requires an explicit assessment and documentation of management's "
        "plans and their feasibility.",
        "preliminary_analytics": "These flags come from ISA 520 preliminary analytics performed "
        "on the draft financial statements extracted from the uploaded documents — each "
        "movement is significant against both a materiality-based absolute threshold and a "
        "percentage threshold, and every flag cites the two periods compared. They direct the "
        "audit strategy: corroborate each explanation with source evidence and expand "
        "substantive testing where explanations are not supported.",
        "receivables": "Receivables behaviour (growth, ageing or concentration) is unusual "
        "against the revenue base. Valuation (expected credit losses) and existence of the "
        "flagged balances need direct testing.",
        "estimates": "The flagged movements relate to areas where management judgement sets "
        "the recorded amounts. ISA 540 requires testing the assumptions and a retrospective "
        "review of prior estimates.",
        "inventory": "Inventory movements are inconsistent with sales activity — overvaluation "
        "or obsolete stock risks affect both the statement of financial position and cost of "
        "sales.",
        "fixed_assets": "Fixed asset records and the ledger are not fully consistent; "
        "depreciation behaviour also warrants assumption testing under ISA 540.",
        "related_parties": "Account names suggest related-party balances. ISA 550 requires "
        "identification, terms assessment and disclosure testing — the auditor must confirm "
        "completeness of the related-party universe.",
        "bank_cash": "Bank data does not fully reconcile to the ledger. Completeness of "
        "recorded transactions depends on closing these gaps.",
        "transactions": "Duplicate or split transaction patterns were detected; these may be "
        "duplicated records, instalments, or attempts to bypass controls.",
        "statistics": "Statistical analysis identified outliers in the population. Statistical "
        "unusualness is an indicator only, not evidence of error.",
        "user_behaviour": "Posting behaviour differs from the normal pattern. This is a "
        "behavioural indicator and must not be interpreted as intent (plan §8.3).",
        "documentation": "Records lack descriptive audit-trail information, weakening "
        "traceability required for quality audit documentation.",
        "trend_analysis": "Multi-year patterns moved consistently in one direction, which can "
        "reflect genuine business change or persistent manipulation pressure.",
        "cut_off": "Transactions cluster around the reporting date. Cut-off testing against "
        "delivery evidence addresses both occurrence and period allocation.",
        "business_risk": "Concentration in a single counterparty increases both misstatement "
        "risk (management pressure) and business vulnerability.",
    }

    def explain_finding(self, finding: dict, context: Optional[dict] = None) -> dict:
        category = finding.get("risk_category") or "general"
        figures = finding.get("supporting_figures") or {}
        impact = finding.get("financial_impact")
        # PA-05 is a document-package completeness review, not a fluctuation
        # flag — the ISA 520 wording of the category explanation would mislabel it
        if finding.get("test_id") == "PA-05":
            base = ("The draft financial statement package extracted from the uploaded "
                    "documents is missing required components — statements, notes, "
                    "comparatives or the going-concern disclosure. An incomplete draft "
                    "cannot support reliable risk assessment, materiality or planning "
                    "conclusions; obtain the missing components before fieldwork (IAS 1, "
                    "ISA 710).")
        else:
            base = (self._going_concern_base(figures) if category == "going_concern"
                    else self._CATEGORY_EXPLANATIONS.get(
                        category,
                        "The flagged indicator departs from expected accounting relationships "
                        "and requires corroborative audit evidence before conclusions can "
                        "be drawn."))
        parts = [base]
        if impact:
            parts.append(f"The computed financial impact of the indicator is {impact:,.2f}, "
                         "derived entirely from the client's accounting records — see the "
                         "supporting figures for the exact calculation inputs.")
        # scalar inputs only: the dump previously included lists (indicator
        # snippets) and cut the remaining keys off mid-sentence
        scalar = {k: v for k, v in figures.items()
                  if isinstance(v, (int, float, str, bool))} if figures else {}
        if scalar:
            keys = list(scalar.keys())[:8]
            parts.append("Key computed inputs: " + ", ".join(
                f"{k}={scalar[k]}" for k in keys) + ".")
        return {
            "explanation": " ".join(parts),
            "alternative_explanations": finding.get("alternative_explanations") or [
                "Normal business events can produce this pattern.",
                "Data completeness issues in the source records.",
            ],
            "provider": self.name,
        }

    @staticmethod
    def _going_concern_base(figures: dict) -> str:
        """Going-concern explanations must not claim financial stress the data
        does not show: with every financial input at zero/None (e.g. text-only
        snapshots with no parsed trial balance) the flag is driven by
        non-financial signals only, and the wording has to say exactly that."""
        fin_keys = ("net_profit", "working_capital", "equity", "borrowings",
                    "interest_coverage")
        has_financial_data = any(figures.get(k) not in (None, 0, 0.0) for k in fin_keys)
        if has_financial_data:
            return ("Financial indicators associated with going-concern stress are "
                    "present. ISA 570 requires an explicit assessment and documentation of "
                    "management's plans and their feasibility.")
        nfi = int(figures.get("non_financial_indicator_count") or 0)
        if nfi:
            return (f"{nfi} non-financial going-concern signal(s) were identified in the "
                    "uploaded documents — litigation, covenant or going-concern language. "
                    "The current snapshot carries no usable trial-balance or general-ledger "
                    "data, so financial stress indicators (losses, negative working capital, "
                    "negative equity, interest cover) could not be quantified; upload the "
                    "trial balance or general ledger to complete the picture. ISA 570 "
                    "requires an explicit assessment and documentation of management's "
                    "plans and their feasibility.")
        return ("Going-concern indicators were flagged without an identifiable financial "
                "basis in the current snapshot. ISA 570 requires an explicit assessment "
                "and documentation of management's plans and their feasibility.")

    def summarise_run(self, summary: dict) -> str:
        counts = summary.get("findings_by_rating") or {}
        by_status = summary.get("tests_by_status") or {}
        text = (f"Analysis completed in {summary.get('data_mode') or 'unknown'} mode for period "
                f"ending {summary.get('period_end') or 'n/a'}. "
                f"{summary.get('tests_run') or 0} tests executed "
                f"({by_status.get('flag', 0)} flagged, {by_status.get('pass', 0)} passed, "
                f"{by_status.get('skipped', 0)} skipped, {by_status.get('error', 0)} errored), "
                f"producing {summary.get('findings_count') or 0} finding(s) — "
                f"{counts.get('critical', 0)} critical, {counts.get('high', 0)} high, "
                f"{counts.get('medium', 0)} medium, {counts.get('low', 0)} low. ")
        if summary.get("data_discrepancies"):
            text += (f"WARNING: {summary['data_discrepancies']} data reconciliation "
                     "discrepancy(ies) exist in the underlying records — resolve these before "
                     "relying on analytical results.")
        else:
            text += "Underlying data reconciliations passed."
        return text


# ─────────────────────────────────────────────────────────────────────────────
# LLM provider (optional; OpenAI-compatible endpoint via env config)
# ─────────────────────────────────────────────────────────────────────────────
class LLMProvider(AuditAIProvider):
    """Env config:
        AUDIT_AI_PROVIDER=openai_compatible
        AUDIT_AI_API_BASE=https://.../v1
        AUDIT_AI_API_KEY=...
        AUDIT_AI_MODEL=...
        AUDIT_AI_TIMEOUT_SECONDS=30 (optional)

    Data protection (plan §10.6): prompts contain ONLY the computed finding
    metrics — no client datasets, no personal information, no full ledgers.
    """
    name = "llm_openai_compatible"

    def __init__(self):
        self.api_base = os.getenv("AUDIT_AI_API_BASE", "").rstrip("/")
        self.api_key = os.getenv("AUDIT_AI_API_KEY", "")
        self.model = os.getenv("AUDIT_AI_MODEL", "gpt-4o-mini")
        self.timeout = int(os.getenv("AUDIT_AI_TIMEOUT_SECONDS", "30"))

    def available(self) -> bool:
        return bool(self.api_base and self.api_key)

    def _chat(self, system: str, user: str) -> Optional[str]:
        if not self.available():
            return None
        url = f"{self.api_base}/chat/completions"
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": 0.2,
        }).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                choices = data.get("choices") or []
                if choices:
                    return (choices[0].get("message") or {}).get("content")
        except Exception:
            return None
        return None

    def explain_finding(self, finding: dict, context: Optional[dict] = None) -> dict:
        rule = RuleBasedProvider().explain_finding(finding, context)
        system = (
            "You are an audit analytics assistant. You receive the COMPUTED metrics of an "
            "automated audit analytical test and must explain what the indicator could mean "
            "for the audit. RULES: never invent transactions, balances or standards; never "
            "state that fraud occurred; always present alternative legitimate explanations; "
            "keep under 180 words; write in professional audit language. "
            "The figures given are verified calculations from the accounting records."
        )
        user = json.dumps({
            "test": finding.get("test_id"), "title": finding.get("title"),
            "risk_category": finding.get("risk_category"),
            "computed_metrics": finding.get("supporting_figures") or {},
            "financial_impact": finding.get("financial_impact"),
            "accounts_affected": finding.get("accounts_affected"),
            "period": finding.get("period_label"),
        }, default=str)
        text = self._chat(system, user)
        if not text:
            return rule
        return {
            "explanation": text.strip(),
            "alternative_explanations": rule["alternative_explanations"],
            "provider": f"{self.name}:{self.model}",
            "ai_interpretation": True,
        }

    def summarise_run(self, summary: dict) -> str:
        rule = RuleBasedProvider().summarise_run(summary)
        system = ("You are an audit analytics assistant. Summarise the run results for the "
                  "engagement partner in under 120 words. Use ONLY the provided figures.")
        user = json.dumps(summary, default=str)
        text = self._chat(system, user)
        return text.strip() if text else rule


_provider: Optional[AuditAIProvider] = None


def get_provider() -> AuditAIProvider:
    """Factory: AUDIT_AI_PROVIDER=rule_based (default) | openai_compatible."""
    global _provider
    if _provider is not None:
        return _provider
    kind = os.getenv("AUDIT_AI_PROVIDER", "rule_based").strip().lower()
    if kind in ("openai_compatible", "openai", "llm"):
        provider = LLMProvider()
        if not provider.available():
            provider = RuleBasedProvider()
    else:
        provider = RuleBasedProvider()
    _provider = provider
    return provider


def reset_provider():
    """Test helper: clear the memoized provider."""
    global _provider
    _provider = None
