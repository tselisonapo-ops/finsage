"""Shared helpers for analytical test modules."""
from __future__ import annotations

import math
from typing import Optional


def _num(v) -> float:
    try:
        f = float(v)
        return 0.0 if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return 0.0


def make_result(test_id: str, test_name: str, module: str, status: str,
                severity: str = "informational", metrics: Optional[dict] = None,
                sample_size: Optional[int] = None, message: str = "",
                details: Optional[dict] = None, finding: Optional[dict] = None) -> dict:
    """Uniform analytical test result (see analytics/__init__.py docstring)."""
    return {
        "test_id": test_id,
        "test_name": test_name,
        "module": module,
        "status": status,
        "severity": severity if status == "flag" else (
            "informational" if status in ("pass", "skipped") else severity),
        "metrics": metrics or {},
        "sample_size": sample_size,
        "message": message,
        "details": details or {},
        "finding": finding,
    }


def finding_payload(test_id: str, title: str, risk_category: str, risk_rating: str,
                    description: str, accounts_affected=None, period_label: str = "",
                    financial_impact: Optional[float] = None,
                    supporting_figures: Optional[dict] = None,
                    source_refs=None, assertions=None, isa_refs=None,
                    suggested_procedures=None, missing_evidence: str = "",
                    alternative_explanations=None, ai_confidence: Optional[float] = None) -> dict:
    """Finding payload structure (plan §10.5 — 16 fields)."""
    return {
        "test_id": test_id,
        "title": title,
        "risk_category": risk_category,
        "risk_rating": risk_rating,
        "description": description,
        "accounts_affected": accounts_affected or [],
        "period_label": period_label,
        "financial_impact": financial_impact,
        "supporting_figures": supporting_figures or {},
        "source_refs": source_refs or [],
        "assertions": assertions or [],
        "isa_refs": isa_refs or [],
        "suggested_procedures": suggested_procedures or [],
        "missing_evidence": missing_evidence,
        "alternative_explanations": alternative_explanations or [],
        "ai_confidence": ai_confidence,
    }


def pct(current: float, prior: float) -> Optional[float]:
    if abs(prior) < 0.01:
        return None
    return round((current - prior) / abs(prior) * 100.0, 2)


def z_scores(values):
    """Population z-scores for a numeric list (statistical anomaly detection)."""
    vals = [_num(v) for v in values if v is not None]
    n = len(vals)
    if n < 3:
        return []
    mean = sum(vals) / n
    var = sum((x - mean) ** 2 for x in vals) / n
    sd = math.sqrt(var)
    if sd < 1e-9:
        return [(v, 0.0) for v in vals]
    return [(v, (v - mean) / sd) for v in vals]


def iqr_bounds(values):
    vals = sorted(_num(v) for v in values if v is not None)
    if len(vals) < 4:
        return None
    def q(p):
        idx = p * (len(vals) - 1)
        lo = int(math.floor(idx))
        hi = min(lo + 1, len(vals) - 1)
        frac = idx - lo
        return vals[lo] + (vals[hi] - vals[lo]) * frac
    q1, q3 = q(0.25), q(0.75)
    iqr = q3 - q1
    return {"q1": q1, "q3": q3, "iqr": iqr,
            "lower": q1 - 1.5 * iqr, "upper": q3 + 1.5 * iqr}
