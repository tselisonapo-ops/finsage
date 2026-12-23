"""FinSage AI Audit Intelligence — AI reasoning layer (Phase 10, hardened).

Provider abstraction (plan §10.6): the analytical engine never hardcodes a
provider. Two implementations ship:

* RuleBasedProvider — deterministic template explanations built from the
  computed metrics. Always available, offline, fully auditable. This is the
  DEFAULT.
* LLMProvider — an OpenAI-compatible chat-completions endpoint configured via
  environment variables. It receives ONLY the computed metrics JSON (never raw
  client datasets, never personal data) and its output is clearly marked as AI
  interpretation. Any failure falls back to the rule-based provider.

Hardening (2026-12-23 — see AI Flow Improvement Review, findings F-04..F-06,
F-08):

* RETRY: every chat call retries transient failures (timeouts, connection
  errors, HTTP 429/5xx) with exponential backoff + jitter, honouring
  Retry-After. A hard per-attempt timeout still applies.
* CIRCUIT BREAKER: a per-run breaker stops calling the model after N
  consecutive failures — the rest of the run falls back to rule-based text
  immediately instead of paying the timeout for every finding. The run row
  records ai_status='circuit_open' so the UI can show an honest banner.
* STRUCTURED OUTPUT: explanations are requested as strict JSON
  ({explanation, alternative_explanations, suggested_next_step, confidence}),
  parsed tolerantly (fences stripped, outermost braces extracted) and
  validated; malformed output gets ONE retry, then the rule-based fallback.
* MODEL CONFIDENCE: the model self-assesses confidence (0..1); it is stored in
  ai_confidence with ai_confidence_source='model' so it is never confused with
  the deterministic rating proxy (ai_confidence_source='indicator').
* BATCHING: explain_findings() groups findings into one chat call per batch
  (echoed refs allow exact re-association), cutting N sequential requests to
  ceil(N / batch_size) and letting the run report progress per batch.

The AI explains and contextualises the deterministic results; it never
calculates balances.
"""
from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.request
from typing import Callable, Optional


class AuditAIProvider:
    name = "base"

    def explain_finding(self, finding: dict, context: Optional[dict] = None) -> dict:
        raise NotImplementedError

    def summarise_run(self, summary: dict) -> str:
        raise NotImplementedError


class RunCircuitBreaker:
    """Per-run circuit breaker for LLM availability.

    After ``threshold`` consecutive failures the breaker opens and every later
    call short-circuits to the rule-based fallback — one dead provider must not
    cost the run ``30s × findings`` of pure timeout. Callers surface
    ``opened`` (+ ``reason``) as the run's ai_status."""

    def __init__(self, threshold: int = 2):
        self.threshold = max(1, int(threshold))
        self.failures = 0
        self.opened = False
        self.reason = ""

    def record_success(self) -> None:
        self.failures = 0

    def record_failure(self, reason: str) -> None:
        self.failures += 1
        self.reason = str(reason or "llm_failure")[:120]
        if self.failures >= self.threshold:
            self.opened = True

    def allow(self) -> bool:
        return not self.opened


def _chat_with_retry(payload: dict, timeout: int, max_attempts: int) -> Optional[dict]:
    """POST an OpenAI-compatible /chat/completions with transient-failure retry.

    Retries (with exponential backoff + jitter) on: socket timeouts, connection
    errors, HTTP 429 and HTTP 5xx — the failures that clear on their own. HTTP
    4xx responses (bad request, bad key) fail fast: retrying cannot fix them.
    Returns the parsed response dict, or None when every attempt failed.
    """
    api_base = os.getenv("AUDIT_AI_API_BASE", "").rstrip("/")
    api_key = os.getenv("AUDIT_AI_API_KEY", "")
    if not api_base or not api_key:
        return None
    url = f"{api_base}/chat/completions"
    body = json.dumps(payload).encode("utf-8")
    last_err = ""
    for attempt in range(1, max_attempts + 1):
        req = urllib.request.Request(url, data=body, headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_err = f"HTTP {exc.code}"
            if exc.code == 429 or 500 <= exc.code < 600:
                # honour Retry-After when the provider sends one
                delay = 1.0
                try:
                    delay = float(exc.headers.get("Retry-After") or 1.0)
                except (TypeError, ValueError):
                    delay = 1.0
                if attempt < max_attempts:
                    time.sleep(min(max(delay, 0.5), 30.0))
                    continue
            break  # 4xx: not retryable
        except Exception as exc:  # timeout, URLError, JSON decode …
            last_err = str(exc)[:120]
            if attempt < max_attempts:
                time.sleep(min((2 ** (attempt - 1)) + random.uniform(0, 0.5), 15.0))
                continue
            break
    print(f"[audit_ai] chat failed after {attempt} attempt(s): {last_err}", flush=True)
    return None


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
        "receivables": "Receivables behaviour (growth, ageing or concentration) diverges from "
        "the revenue base. Valuation (expected credit losses) and existence of the "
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
            "confidence_source": "indicator",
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
# Structured-output plumbing (shared by single + batch explanation paths)
# ─────────────────────────────────────────────────────────────────────────────
EXPLANATION_SCHEMA_HINT = (
    'Return ONLY a JSON object with exactly these keys: '
    '{"explanation": string (<=180 words, professional audit language), '
    '"alternative_explanations": array of 2-3 short strings, '
    '"suggested_next_step": string (one concrete audit action), '
    '"confidence": number between 0 and 1 (how confident the model is in the '
    "primary explanation — not the audit risk)}."
)

_BATCH_SCHEMA_HINT = (
    "Return ONLY a JSON array with ONE object per input finding, in the same "
    "order, each object carrying: \"ref\" (echoed verbatim from the input), "
    '"explanation" (string, <=180 words, professional audit language), '
    '"alternative_explanations" (array of 2-3 short strings), '
    '"suggested_next_step" (string, one concrete audit action), '
    '"confidence" (number 0..1, confidence in the primary explanation).'
)


def _extract_json_text(text: str) -> Optional[str]:
    """Strip markdown fences and slice the outermost JSON value.

    Mirrors the tolerant extraction ai_parse_rescue uses for rescued
    datasets: providers wrap JSON in ```json fences or prefix commentary, so
    the parser cannot assume the response IS the JSON."""
    if not text:
        return None
    s = text.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else s[3:]
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
        s = s.strip()
    # The outermost JSON value starts at the EARLIEST opener — for a batch
    # response (a JSON array) the naive "first {" would slice the array into
    # two comma-separated objects and fail json.loads. Pick the earliest of
    # "[" / "{" and match it with the LAST closer of its kind.
    start_pos, opener, closer = min(
        ((p, o, c) for p, o, c in ((s.find("["), "[", "]"), (s.find("{"), "{", "}"))
         if p != -1),
        key=lambda t: t[0], default=(-1, "", ""))
    if start_pos != -1:
        end = s.rfind(closer)
        if end > start_pos:
            return s[start_pos:end + 1]
    return None


def _validate_explanation_obj(obj: dict) -> bool:
    if not isinstance(obj, dict):
        return False
    if not isinstance(obj.get("explanation"), str) or not obj.get("explanation").strip():
        return False
    alt = obj.get("alternative_explanations", [])
    if alt is not None and not isinstance(alt, list):
        return False
    conf = obj.get("confidence")
    if conf is not None and not isinstance(conf, (int, float)):
        return False
    return True


def _model_confidence_pct(obj: dict) -> Optional[float]:
    """Model self-assessed confidence (0..1) → the ai_confidence scale (0..100)."""
    conf = obj.get("confidence")
    if isinstance(conf, (int, float)) and 0.0 <= float(conf) <= 1.0:
        return round(float(conf) * 100.0, 2)
    return None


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
        AUDIT_AI_MAX_ATTEMPTS=3 (optional)
        AUDIT_AI_BATCH_SIZE=8 (optional, findings per explanation call)
        AUDIT_AI_MAX_TOKENS=2000 (optional, hard output cap per call)

    Data protection (plan §10.6): prompts contain ONLY the computed finding
    metrics — no client datasets, no personal information, no full ledgers.
    """
    name = "llm_openai_compatible"

    def __init__(self):
        self.api_base = os.getenv("AUDIT_AI_API_BASE", "").rstrip("/")
        self.api_key = os.getenv("AUDIT_AI_API_KEY", "")
        self.model = os.getenv("AUDIT_AI_MODEL", "gpt-4o-mini")
        self.timeout = int(os.getenv("AUDIT_AI_TIMEOUT_SECONDS", "30"))
        self.max_attempts = max(1, int(os.getenv("AUDIT_AI_MAX_ATTEMPTS", "3")))
        self.batch_size = max(1, int(os.getenv("AUDIT_AI_BATCH_SIZE", "8")))
        self.max_tokens = max(300, int(os.getenv("AUDIT_AI_MAX_TOKENS", "2000")))

    def available(self) -> bool:
        return bool(self.api_base and self.api_key)

    def _chat(self, system: str, user: str, max_tokens: Optional[int] = None) -> Optional[str]:
        if not self.available():
            return None
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": 0.2,
            "max_tokens": max_tokens or self.max_tokens,
        }
        data = _chat_with_retry(payload, self.timeout, self.max_attempts)
        if not isinstance(data, dict):  # tolerate proxies returning non-envelope bodies
            return None
        choices = data.get("choices") or []
        if choices:
            return (choices[0].get("message") or {}).get("content")
        return None

    # ── single finding ────────────────────────────────────────────────────────
    def explain_finding(self, finding: dict, context: Optional[dict] = None,
                        breaker: Optional[RunCircuitBreaker] = None) -> dict:
        rule = RuleBasedProvider().explain_finding(finding, context)
        if breaker is not None and not breaker.allow():
            fallback = dict(rule)
            fallback["fallback_reason"] = "circuit_open"
            return fallback
        system = (
            "You are an audit analytics assistant. You receive the COMPUTED metrics of an "
            "automated audit analytical test and must explain what the indicator could mean "
            "for the audit. RULES: never invent transactions, balances or standards; never "
            "state that fraud occurred; always present alternative legitimate explanations; "
            "keep the explanation under 180 words; write in professional audit language. "
            "The figures given are verified calculations from the accounting records. "
            + EXPLANATION_SCHEMA_HINT
        )
        user = json.dumps({
            "test": finding.get("test_id"), "title": finding.get("title"),
            "risk_category": finding.get("risk_category"),
            "computed_metrics": finding.get("supporting_figures") or {},
            "financial_impact": finding.get("financial_impact"),
            "accounts_affected": finding.get("accounts_affected"),
            "period": finding.get("period_label"),
            "run_context": {"data_mode": (context or {}).get("summary", {}).get("data_mode")},
        }, default=str)
        for attempt in (1, 2):  # one structured-output repair retry
            text = self._chat(system, user)
            raw = _extract_json_text(text or "")
            try:
                obj = json.loads(raw) if raw else None
            except Exception:
                obj = None
            if _validate_explanation_obj(obj or {}):
                if breaker is not None:
                    breaker.record_success()
                return {
                    "explanation": obj["explanation"].strip(),
                    "alternative_explanations": [
                        str(a) for a in (obj.get("alternative_explanations") or []) if str(a).strip()
                    ][:5] or rule["alternative_explanations"],
                    "suggested_next_step": str(obj.get("suggested_next_step") or "")[:600] or None,
                    "confidence": _model_confidence_pct(obj),
                    "confidence_source": "model",
                    "provider": f"{self.name}:{self.model}",
                    "model": self.model,
                    "ai_interpretation": True,
                }
        if breaker is not None:
            breaker.record_failure("invalid_or_missing_structured_output")
        fallback = dict(rule)
        fallback["fallback_reason"] = "invalid_output"
        return fallback

    # ── batched findings (run path) ───────────────────────────────────────────
    def explain_findings(self, findings: list, context: Optional[dict] = None,
                         breaker: Optional[RunCircuitBreaker] = None,
                         progress: Optional[Callable[[int, int], None]] = None) -> list:
        """Explain every finding in ceil(N/batch_size) chat calls.

        Each input is tagged with its test_id as ``ref`` and the model must echo
        it back, so results re-associate exactly even if the model reorders.
        Findings the model skipped (or failed batches) fall back to rule-based
        text individually — a partial AI run is still a complete run."""
        rule = RuleBasedProvider()
        out: list = [None] * len(findings)  # type: ignore[list-item]
        batch_size = max(1, int(getattr(self, "batch_size", 8)))
        total = len(findings)
        done = 0
        for start in range(0, total, batch_size):
            chunk = findings[start:start + batch_size]
            if breaker is not None and not breaker.allow():
                for i in range(start, start + len(chunk)):
                    fb = rule.explain_finding(findings[i], context)
                    fb["fallback_reason"] = "circuit_open"
                    out[i] = fb
                done += len(chunk)
                if progress:
                    progress(done, total)
                continue
            system = (
                "You are an audit analytics assistant. You receive COMPUTED metrics of "
                "automated audit analytical tests and must explain what each indicator "
                "could mean for the audit. RULES: never invent transactions, balances or "
                "standards; never state that fraud occurred; always present alternative "
                "legitimate explanations; write in professional audit language. "
                + _BATCH_SCHEMA_HINT
            )
            items = []
            for f in chunk:
                items.append({
                    "ref": str(f.get("test_id") or f"{f.get('risk_category')}/{id(f)%10000}"),
                    "title": f.get("title"),
                    "risk_category": f.get("risk_category"),
                    "computed_metrics": f.get("supporting_figures") or {},
                    "financial_impact": f.get("financial_impact"),
                    "period": f.get("period_label"),
                })
            max_tokens = min(8000, 600 * len(chunk) + 300)
            text = self._chat(system, json.dumps(items, default=str), max_tokens=max_tokens)
            parsed: dict = {}
            raw = _extract_json_text(text or "")
            try:
                arr = json.loads(raw) if raw else None
                if isinstance(arr, list):
                    for obj in arr:
                        if isinstance(obj, dict) and obj.get("ref") is not None:
                            if _validate_explanation_obj(obj):
                                parsed[str(obj["ref"])] = obj
            except Exception:
                parsed = {}
            for i, f in enumerate(chunk):
                ref = str(items[i]["ref"])
                obj = parsed.get(ref)
                if obj:
                    if breaker is not None:
                        breaker.record_success()
                    out[start + i] = {
                        "explanation": obj["explanation"].strip(),
                        "alternative_explanations": [
                            str(a) for a in (obj.get("alternative_explanations") or []) if str(a).strip()
                        ][:5] or rule.explain_finding(f, context)["alternative_explanations"],
                        "suggested_next_step": str(obj.get("suggested_next_step") or "")[:600] or None,
                        "confidence": _model_confidence_pct(obj),
                        "confidence_source": "model",
                        "provider": f"{self.name}:{self.model}",
                        "model": self.model,
                        "ai_interpretation": True,
                    }
                else:
                    if breaker is not None:
                        breaker.record_failure("missing_item_in_batch_response")
                    fb = rule.explain_finding(f, context)
                    fb["fallback_reason"] = "invalid_output"
                    out[start + i] = fb
                done += 1
                if progress:
                    progress(done, total)
        return out

    def summarise_run(self, summary: dict) -> str:
        rule = RuleBasedProvider().summarise_run(summary)
        system = ("You are an audit analytics assistant. Summarise the run results for the "
                  "engagement partner in under 120 words. Use ONLY the provided figures.")
        user = json.dumps(summary, default=str)
        text = self._chat(system, user, max_tokens=600)
        return text.strip() if text else rule


def explain_findings_for_run(findings: list, context: Optional[dict] = None,
                             breaker: Optional[RunCircuitBreaker] = None,
                             progress: Optional[Callable[[int, int], None]] = None) -> list:
    """Run-path entry point: batched explanations with graceful degradation.

    Dispatches to the LLM provider when one is configured; otherwise every
    finding gets the deterministic rule-based explanation. Never raises —
    explanation quality must never break a run."""
    provider = get_provider()
    if isinstance(provider, LLMProvider):
        try:
            return provider.explain_findings(findings, context,
                                             breaker=breaker, progress=progress)
        except Exception as exc:  # LLM path must never break the run
            if breaker is not None:
                breaker.record_failure(f"batch_pipeline_error: {exc}")
    rule = RuleBasedProvider()
    total = len(findings)
    out = []
    for i, f in enumerate(findings):
        exp = rule.explain_finding(f, context)
        if breaker is not None and not breaker.allow():
            exp["fallback_reason"] = "circuit_open"
        out.append(exp)
        if progress:
            progress(i + 1, total)
    return out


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
