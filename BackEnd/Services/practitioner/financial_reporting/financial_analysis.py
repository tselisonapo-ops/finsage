"""FinSage AAR — financial movement analysis (no Blueprint).

Pure-Python analysis functions used by the Financial Reporting routes to
flag period-over-period movements that warrant investigation. All arithmetic
is done here in code (never in-head) so the thresholds and percentages are
auditable and re-computable from the source trial balance.

The functions are defensive: an empty or unreadable trial balance yields
empty result lists and an explanatory summary, never an exception. The
heavy lifting is intentionally local to this module so the route handler in
``report_routes.py`` stays thin.
"""
from __future__ import annotations

from typing import Any, Optional


# Investigation thresholds — kept as module constants so they can be tuned in
# one place and surfaced in the summary narrative.
MOVEMENT_PCT_THRESHOLD = 10.0   # |movement| must exceed ±10%
MOVEMENT_ABS_THRESHOLD = 1000.0  # AND the absolute movement must exceed this


def _to_float(value: Any) -> float:
    """Best-effort numeric coercion. Non-numeric / None -> 0.0."""
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _account_balance(row: dict) -> float:
    """Net balance for a trial-balance row = debit − credit
    (debit-normal accounts read positive, credit-normal negative)."""
    return _to_float(row.get("debit")) - _to_float(row.get("credit"))


def analyze_movements(
    financial_data,
    company_id: int,
    target_company_id: int,
    period_end,
    prior_period_end: Optional[str] = None,
    cur=None,
) -> dict:
    """Compare the current-period trial balance against the prior period.

    Returns a dict with::

        {
          "unusual_movements": [ {account_code, account_name, prior_balance,
                                  current_balance, movement, movement_pct,
                                  explanation}, ... ],
          "significant_changes": [ {account_code, account_name, prior_balance,
                                     current_balance, movement, movement_pct}, ... ],
          "summary": "<human-readable narrative>"
        }

    Flagging rules:
      * an account is *unusual* when |movement_pct| > MOVEMENT_PCT_THRESHOLD
        AND |movement| > MOVEMENT_ABS_THRESHOLD;
      * an account is a *significant change* when |movement| >
        MOVEMENT_ABS_THRESHOLD (regardless of percentage).

    Defensive: if the current trial balance is empty, or no prior period is
    supplied, the movement lists are empty and the summary explains why.
    """
    empty = {"unusual_movements": [], "significant_changes": [], "summary": ""}

    current = financial_data.get_trial_balance(company_id, target_company_id,
                                               period_end, cur=cur) or []
    if not current:
        return {**empty,
                "summary": "No trial balance data available for the selected period."}

    if not prior_period_end:
        return {**empty,
                "summary": ("No prior period supplied; movement analysis requires a "
                            "comparative period to compute period-over-period change.")}

    prior = financial_data.get_trial_balance(company_id, target_company_id,
                                             prior_period_end, cur=cur) or []

    # index both periods by account code
    cur_map: dict = {}
    for r in current:
        code = str(r.get("account_code") or "").strip()
        if not code:
            continue
        cur_map[code] = {
            "name": r.get("account_name") or "",
            "balance": _account_balance(r),
        }
    prior_map: dict = {}
    for r in prior:
        code = str(r.get("account_code") or "").strip()
        if not code:
            continue
        prior_map[code] = {
            "name": r.get("account_name") or "",
            "balance": _account_balance(r),
        }

    unusual: list = []
    significant: list = []

    for code, c in cur_map.items():
        p = prior_map.get(code)
        if not p:
            # new account this period — no prior to compare; skip pct movement
            continue
        prior_bal = p["balance"]
        cur_bal = c["balance"]
        movement = cur_bal - prior_bal
        # movement percentage relative to the prior balance magnitude
        if abs(prior_bal) < 1e-9:
            pct = 0.0 if abs(movement) < 1e-9 else float("inf")
        else:
            pct = (movement / abs(prior_bal)) * 100.0

        if abs(movement) > MOVEMENT_ABS_THRESHOLD:
            significant.append({
                "account_code": code,
                "account_name": c["name"],
                "prior_balance": round(prior_bal, 2),
                "current_balance": round(cur_bal, 2),
                "movement": round(movement, 2),
                "movement_pct": (round(pct, 1) if pct != float("inf") else None),
            })

        # unusual = percentage AND absolute thresholds both breached
        pct_breach = (pct != float("inf")) and (abs(pct) > MOVEMENT_PCT_THRESHOLD)
        if pct_breach and abs(movement) > MOVEMENT_ABS_THRESHOLD:
            unusual.append({
                "account_code": code,
                "account_name": c["name"],
                "prior_balance": round(prior_bal, 2),
                "current_balance": round(cur_bal, 2),
                "movement": round(movement, 2),
                "movement_pct": round(pct, 1),
                "explanation": explain_unusual(code, c["name"], pct),
            })

    summary = (
        f"Analyzed {len(cur_map)} current-period accounts against "
        f"{len(prior_map)} prior-period accounts; flagged {len(unusual)} "
        f"unusual movements (|Δ%| > {MOVEMENT_PCT_THRESHOLD:.0f}% and "
        f"|Δ| > {MOVEMENT_ABS_THRESHOLD:.0f}) and {len(significant)} "
        f"significant absolute changes (|Δ| > {MOVEMENT_ABS_THRESHOLD:.0f})."
    )
    return {
        "unusual_movements": unusual,
        "significant_changes": significant,
        "summary": summary,
    }


def explain_unusual(account_code: str, account_name: str, movement_pct: float) -> str:
    """Short narrative template for a flagged account movement."""
    pct_text = f"{movement_pct:.1f}%" if movement_pct != float("inf") else "an infinite"
    direction = "increased" if movement_pct is not None and movement_pct > 0 else "decreased"
    return (
        f"Account {account_code} ({account_name}) {direction} by {pct_text} between "
        f"periods, which exceeds the {MOVEMENT_PCT_THRESHOLD:.0f}% investigation "
        f"threshold and warrants review for completeness, accuracy and classification."
    )
