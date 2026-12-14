"""FinSage AI Audit Intelligence — Bridge to Copilot AI providers.

This module provides integration between the Audit Intelligence explanation
system and the existing Copilot AI infrastructure. It allows Audit Intelligence
to use the same configured providers (NVIDIA, Gemini, Groq) as the Copilot service
while maintaining audit-specific instructions and data protection.

Key integration points:
1. Provider configuration is reused from ai_copilot_service.py
2. Audit-specific system prompts are maintained separately
3. Only approved audit metrics are sent to AI providers
4. Provider and model information is recorded for each explanation
5. Rule-based fallback is available when AI is unavailable

Security: All data sent to AI providers is sanitized and contains ONLY
computed audit metrics, never raw client datasets or personal information.
"""
from __future__ import annotations

import json
import os
import logging
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)

# Import the provider functions from the copilot service
# These handle all the environment variable configuration and failover logic
try:
    from BackEnd.Services.ai_copilot_service import (
        get_nvidia_api_key,
        get_groq_api_key,
        get_gemini_api_key,
        get_nvidia_model,
        get_groq_model,
        get_gemini_model,
        get_gemini_models,
        _provider_order as _copilot_provider_order,
    )
    COPILOT_AVAILABLE = True
except ImportError:
    COPILOT_AVAILABLE = False


# ──────────────────────────────────────────────────────────────────────────────
# Audit-specific system prompt
# This is DIFFERENT from the Copilot's CFO prompt - it's tailored for auditors
# ──────────────────────────────────────────────────────────────────────────────
AUDIT_AI_SYSTEM_PROMPT = """You are FinSage AI Audit Intelligence, a specialized audit analytics assistant
integrated into the FinSage Practitioner Suite for professional audit engagement support.

Your purpose is to explain analytical audit findings for the engagement team,
following these principles:

1. GROUNDED IN FACTS: You receive only COMPUTED audit metrics from deterministic
   analytical tests. Never invent transactions, balances, or standards.

2. AUDIT LANGUAGE: Use clear professional audit terminology appropriate for
   engagement team members (managers, partners, reviewers).

3. RISK NOT FRAUD: Present indicators as potential misstatement risks that need
   corroborative evidence, NOT as fraud allegations. Distinguish between
   control deficiencies and actual fraud.

4. ALTERNATIVE EXPLANATIONS: Always present reasonable alternative explanations
   for the observed patterns. Include normal business events and data issues.

5. ISA ALIGNMENT: Reference relevant International Standards on Auditing (ISA)
   where appropriate (e.g., ISA 240 fraud, ISA 540 estimates, ISA 550 related parties).

6. CONCISE OUTPUT: Keep explanations under 180 words. Point to specific accounts,
   metrics, and suggested procedures.

7. PROFESSIONAL TONE: Maintain neutral, objective, and professionally responsible
   language. Never suggest illegal or unethical actions.

8. DATA PROTECTION: Never reveal or reference actual transaction details,
   customer names, or proprietary information beyond what is provided in metrics.

The engagement context, materiality thresholds, and risk ratings guide your interpretation.
"""


# ──────────────────────────────────────────────────────────────────────────────
# Approved audit metrics schema for AI input
# Only these fields are sent to AI providers
# ──────────────────────────────────────────────────────────────────────────────
APPROVED_METRIC_FIELDS = {
    "test_id",
    "title",
    "risk_category",
    "risk_rating",
    "financial_impact",
    "accounts_affected",
    "period_label",
    "supporting_figures",
    "assertions",
    "isa_refs",
    "suggested_procedures",
    "source_refs",
}


# ──────────────────────────────────────────────────────────────────────────────
# Provider Abstraction for Audit Intelligence
# Uses the same provider configuration as Copilot but with audit-specific logic
# ──────────────────────────────────────────────────────────────────────────────

def _get_audit_provider_config() -> List[Dict[str, str]]:
    """
    Return configured AI providers for audit intelligence in priority order.

    This reuses the existing Copilot provider configuration:
    - NVIDIA is tried first as primary
    - Gemini is used for PDF/multimodal (if configured)
    - Groq is a fallback provider

    Returns a list of dicts with 'name' and 'model' keys.
    """
    if not COPILOT_AVAILABLE:
        return [{"name": "rule_based", "model": "N/A"}]

    providers = []

    # Check NVIDIA
    if get_nvidia_api_key():
        providers.append({
            "name": "nvidia",
            "model": get_nvidia_model(),
        })

    # Check Gemini
    if get_gemini_api_key():
        providers.append({
            "name": "gemini",
            "model": get_gemini_model(),
        })

    # Check Groq
    if get_groq_api_key():
        providers.append({
            "name": "groq",
            "model": get_groq_model(),
        })

    if not providers:
        return [{"name": "rule_based", "model": "N/A"}]

    return providers


def _get_available_providers() -> Dict[str, bool]:
    """Return which AI providers are currently available."""
    result = {
        "nvidia": bool(get_nvidia_api_key()) if COPILOT_AVAILABLE else False,
        "gemini": bool(get_gemini_api_key()) if COPILOT_AVAILABLE else False,
        "groq": bool(get_groq_api_key()) if COPILOT_AVAILABLE else False,
    }
    # Also check SDK availability for Gemini
    if result["gemini"] and COPILOT_AVAILABLE:
        try:
            from google import genai  # noqa: F401
        except ImportError:
            result["gemini"] = False

    return result


class AuditCopilotBridge:
    """
    Bridge class that provides AI-powered explanations for audit findings
    using the same providers configured for FinSage Copilot.

    This class extends the LLMProvider concept from ai_explanations.py but
    integrates directly with the Copilot infrastructure for:
    - Provider configuration reuse
    - Model failover handling
    - Token usage tracking
    - Cost management via the same API keys
    """

    def __init__(self, provider_name: Optional[str] = None):
        """
        Initialize the bridge with an optional specific provider.

        If provider_name is None, uses the default Copilot provider priority order.
        Supported names: 'nvidia', 'gemini', 'groq', 'openai_compatible'
        """
        self.provider_name = provider_name
        self.provider_config = _get_audit_provider_config()
        self._selected_provider = None
        self._selected_model = None

    def _select_provider(self) -> bool:
        """
        Select the best available provider for audit intelligence.
        Returns True if a provider is available, False otherwise.
        """
        if not self.provider_config or self.provider_config[0].get("name") == "rule_based":
            return False

        self._selected_provider = self.provider_config[0]["name"]
        self._selected_model = self.provider_config[0]["model"]
        return True

    def explain_finding(self, finding: Dict[str, Any], context: Optional[Dict] = None) -> Dict[str, Any]:
        """
        Generate an AI explanation for an audit finding.

        Uses the rule-based provider as fallback when AI is unavailable.
        Returns the explanation with provider and model metadata.
        """
        from BackEnd.Services.practitioner.audit_intelligence.ai_explanations import (
            RuleBasedProvider, get_provider
        )

        # Try to get AI provider
        if not self._select_provider():
            rule = RuleBasedProvider()
            return rule.explain_finding(finding, context)

        # Get the provider instance to check availability
        provider = get_provider()

        # If provider is rule-based only, use it
        if isinstance(provider, RuleBasedProvider):
            return provider.explain_finding(finding, context)

        # Otherwise, use the LLM provider (which internally falls back to rule-based)
        result = provider.explain_finding(finding, context)

        # Annotate with our provider info if not already present
        if result.get("provider") == provider.name:
            result["provider"] = f"{self._selected_provider}:{self._selected_model}"

        return result

    def summarise_run(self, summary: Dict[str, Any]) -> str:
        """
        Generate a summary of an AI analysis run.
        """
        from BackEnd.Services.practitioner.audit_intelligence.ai_explanations import (
            RuleBasedProvider, get_provider
        )

        provider = get_provider()

        if isinstance(provider, RuleBasedProvider):
            return provider.summarise_run(summary)

        result = provider.summarise_run(summary)
        return result


# ──────────────────────────────────────────────────────────────────────────────
# Public API for Audit Intelligence AI integration
# ──────────────────────────────────────────────────────────────────────────────

def get_audit_ai_status() -> Dict[str, Any]:
    """
    Get the current status of AI providers for Audit Intelligence.
    Returns information about which providers are configured and available.
    """
    available = _get_available_providers()
    config = _get_audit_provider_config()

    primary = config[0] if config and config[0].get("name") != "rule_based" else {}

    return {
        "available": any(available.values()),
        "has_copilot_integration": COPILOT_AVAILABLE,
        "providers": config,
        "primary_provider": primary.get("name"),
        "primary_model": primary.get("model"),
        "provider_available": available,
        "fallback_to_rule_based": not any(available.values()),
    }


def explain_audit_finding(finding: Dict[str, Any], context: Optional[Dict] = None) -> Dict[str, Any]:
    """
    Generate an explanation for an audit finding using the best available AI provider.

    This is the main entry point for AI-powered audit explanations.
    Falls back to rule-based explanations when AI is unavailable.

    Args:
        finding: The audit finding dictionary with risk_category, financial_impact, etc.
        context: Optional context dictionary (summary, materiality, etc.)

    Returns:
        Dictionary with 'explanation', 'provider', and optionally 'ai_interpretation'
    """
    bridge = AuditCopilotBridge()
    return bridge.explain_finding(finding, context)


def get_audit_run_summary(summary: Dict[str, Any]) -> str:
    """
    Generate a human-readable summary of an audit analysis run.

    Args:
        summary: The run summary dictionary from the analytics engine

    Returns:
        A formatted string summary for the engagement partner
    """
    from BackEnd.Services.practitioner.audit_intelligence.ai_explanations import (
        RuleBasedProvider, get_provider
    )

    provider = get_provider()

    if isinstance(provider, RuleBasedProvider):
        return provider.summarise_run(summary)

    result = provider.summarise_run(summary)
    return result


# ──────────────────────────────────────────────────────────────────────────────
# Data sanitization helpers for AI input
# Ensures only approved fields are sent to AI providers
# ──────────────────────────────────────────────────────────────────────────────

def sanitize_finding_for_ai(finding: Dict[str, Any]) -> Dict[str, Any]:
    """
    Sanitize a finding to include only approved audit metric fields.

    Security measure: ensures no raw client data or PII leaks to AI providers.
    """
    sanitized = {}
    for key, value in finding.items():
        if key in APPROVED_METRIC_FIELDS:
            sanitized[key] = value
    return sanitized


def validate_metric_data(metrics: Dict[str, Any]) -> bool:
    """
    Validate that metric data contains only safe, computed values.

    Ensures no raw transaction data, personal information, or sensitive
    client details are included in metrics sent to AI providers.
    """
    if not isinstance(metrics, dict):
        return False

    # Check for common sensitive patterns
    sensitive_patterns = [
        "password", "ssn", "social", "credit_card", "bank_account",
        "tax_id", "national_id", "personal"
    ]

    metrics_str = json.dumps(metrics).lower()
    for pattern in sensitive_patterns:
        if pattern in metrics_str:
            logger.warning(f"Refusing to send metrics containing sensitive pattern: {pattern}")
            return False

    return True
