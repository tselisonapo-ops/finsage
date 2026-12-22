"""LLM-assisted parse rescue (plan §5.2 extension).

The deterministic reader (ingestion.py / ingestion_extensions.py) stays the
PRIMARY parser for every upload — audit findings must be reproducible and
re-performable, and only deterministic parsing guarantees that. This module
is a FALLBACK for the documents the rules cannot structure: an unusual
statement layout, a scanned PDF whose OCR yields garbage, a trial-balance
export with headers the header sets have never seen. For those, a one-off
LLM pass with a strict JSON schema can recover the tables — but NOTHING the
LLM returns is trusted until it passes arithmetic invariants (a trial balance
must balance; a statement of financial position must balance; the P&L must
foot). A response that fails the invariants is discarded and the original
deterministic result is kept untouched.

Opt-in and fail-open by design:

* ``AUDIT_AI_PARSE_RESCUE=1`` switches the layer on; without it this module
  is a no-op wrapper around ``parse_document``. ``rescue_parse()`` enforces
  the check ITSELF (it does not rely on callers going through
  ``parse_document_with_rescue``), so a direct call site cannot bypass the
  opt-in gate.
* Endpoint config is shared with ``ai_explanations.py`` (``AUDIT_AI_API_BASE``,
  ``AUDIT_AI_API_KEY``, ``AUDIT_AI_MODEL``) plus
  ``AUDIT_AI_RESCUE_TIMEOUT_SECONDS`` (default 90 — table extraction needs
  more tokens than a finding narrative) and
  ``AUDIT_AI_RESCUE_MAX_RESPONSE_BYTES`` (default 4 MB — the response is read
  capped and oversized payloads are refused before parsing).
* Data protection (plan §10.6 carve-out): unlike the explanation prompts,
  which contain only computed metrics, a rescue prompt necessarily contains
  the DOCUMENT CONTENT itself. That is why the whole layer is opt-in —
  deploying it means client document data leaves the process for the
  configured endpoint, so ``AUDIT_AI_API_BASE`` must be a firm-approved
  endpoint. The trace record (``parsed_summary["rescue"]``) stores the
  provider HOST, model name, prompt version and input/output SHA-256 hashes —
  never the API key and never the document content itself.
* Every failure path returns the original parse result unchanged. A rescue
  attempt is always recorded in ``parsed_summary["rescue"]`` so the document
  centre can show what happened.
* Model output is DATA ONLY: it is parsed as JSON, passed through arithmetic
  invariants and merged as datasets. It never reaches SQL, never modifies
  engagement records directly, and never decides whether the evidence is
  reliable — that remains the auditor's call (human review before acceptance).

Scope (v1): trial balances and draft financial statements — the analytics
backbone. General-ledger reconstruction and supporting-schedule recovery stay
deterministic-only: journals need entry-level double-entry coherence that is
unsafe to repair from a single LLM pass.

v1.1 fixes (Audit Intelligence review, 2026-12):
  * statement items are NORMALISED before validation — the prompt now asks
    for the nested ``{"label", "values": {"current", "prior"}}`` shape the
    validators always expected, and ``normalise_statement_item`` upgrades a
    flat ``{"label", "current", "prior"}`` response defensively;
  * arithmetic validation distinguishes passed / failed / not_checkable /
    warning; the P&L branch actually checks gross profit and reconstructs
    PBT from presented income and expense lines instead of the previous
    no-op branch;
  * signed-balance trial balances (one balance column, debits positive /
    credits negative) are detected and validated with the correct rule;
  * ``_rescued_envelope`` PRESERVES the deterministic summary (layout, sheet
    classifications, original warnings, dataset totals) and appends the
    rescue information; rescued datasets stay distinguishable under
    ``data_json["rescued_datasets"]`` and only promote to the top-level keys
    the deterministic parse left empty;
  * response-size cap, provider/model/prompt-version recording and
    input/output hashes for traceability.
"""
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from typing import Optional

# ─────────────────────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────────────────────

PARSER_NAME = "llm_rescue_v1"
PROMPT_VERSION = "rescue_prompt_v2"
_TEXT_CAP = 20_000        # characters of parsed_text sent to the endpoint
_MIN_ROWS = 3             # a rescued table needs at least this many rows
_BAL_TOL = 0.01           # exact arithmetic tolerance
_SOFT_TOL_PCT = 0.005     # soft acceptance band (0.5%) → accept with warning
_DEFAULT_MAX_RESPONSE_BYTES = 4 * 1024 * 1024

_NAME_HINTS = {
    "trial_balance": ("trial balance", "trial_balance", "tb_"),
    "statements": ("financial statement", "draft afs", "afs", "statement",
                   "income statement", "financial position"),
    "ledger": ("general ledger", "ledger", "_gl", "gl_"),
}


def rescue_enabled() -> bool:
    return os.getenv("AUDIT_AI_PARSE_RESCUE", "").strip().lower() in ("1", "true", "yes")


def _rescue_timeout() -> int:
    try:
        return int(os.getenv("AUDIT_AI_RESCUE_TIMEOUT_SECONDS", "90"))
    except ValueError:
        return 90


def _max_response_bytes() -> int:
    try:
        return max(1024, int(os.getenv("AUDIT_AI_RESCUE_MAX_RESPONSE_BYTES",
                                       str(_DEFAULT_MAX_RESPONSE_BYTES))))
    except ValueError:
        return _DEFAULT_MAX_RESPONSE_BYTES


def _provider_meta() -> dict:
    """Endpoint identity for the trace record — the HOST only, never the key."""
    try:
        base = os.getenv("AUDIT_AI_API_BASE", "")
        return {"provider_host": urllib.parse.urlparse(base).hostname or "",
                "model": os.getenv("AUDIT_AI_MODEL", "gpt-4o-mini"),
                "prompt_version": PROMPT_VERSION}
    except Exception:
        return {"provider_host": "", "model": os.getenv("AUDIT_AI_MODEL", "gpt-4o-mini"),
                "prompt_version": PROMPT_VERSION}


def _chat(system: str, user: str) -> tuple[Optional[str], dict]:
    """OpenAI-compatible chat completion (same env config as ai_explanations).

    Returns (content, meta). ``meta`` carries the non-sensitive trace fields
    (provider host, model, prompt version, elapsed ms, response bytes) for the
    rescue record. The response is read with a byte cap — an oversized payload
    is refused instead of consuming memory. Returns (None, meta) on any
    failure; the API key never enters the meta dict or any log."""
    meta = _provider_meta()
    api_base = os.getenv("AUDIT_AI_API_BASE", "").rstrip("/")
    api_key = os.getenv("AUDIT_AI_API_KEY", "")
    if not (api_base and api_key):
        meta["reason"] = "endpoint not configured"
        return None, meta
    body = json.dumps({
        "model": os.getenv("AUDIT_AI_MODEL", "gpt-4o-mini"),
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": 0.0,
    }).encode("utf-8")
    req = urllib.request.Request(f"{api_base}/chat/completions", data=body, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    })
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=_rescue_timeout()) as resp:
            raw = resp.read(_max_response_bytes() + 1)
        meta["response_bytes"] = min(len(raw), _max_response_bytes())
        meta["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        if len(raw) > _max_response_bytes():
            meta["reason"] = "response exceeded the size limit"
            return None, meta
        data = json.loads(raw.decode("utf-8", errors="replace"))
        choices = data.get("choices") or []
        if choices:
            return (choices[0].get("message") or {}).get("content"), meta
        meta["reason"] = "no choices in response"
    except Exception as exc:
        meta["reason"] = f"endpoint error: {type(exc).__name__}"
    return None, meta


# ─────────────────────────────────────────────────────────────────────────────
# Quality gate — when is a deterministic parse worth rescuing?
# ─────────────────────────────────────────────────────────────────────────────

def _name_matches(name: str, kind: str) -> bool:
    low = (name or "").lower()
    return any(h in low for h in _NAME_HINTS.get(kind, ()))


def _tb_rows_of(result: dict) -> list:
    data = (result or {}).get("data_json")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            data = {}
    return (data or {}).get("trial_balance") or []


def _tb_row_format(rows: list) -> str:
    """"debit_credit" | "signed_balance" | "empty" — the validator must know
    which convention a trial balance uses before applying a balance rule."""
    has_dc = has_signed = False
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        d, c, b = r.get("debit"), r.get("credit"), r.get("balance")
        if d is not None or c is not None:
            has_dc = True
        elif b is not None:
            has_signed = True
    if has_dc:
        return "debit_credit"
    if has_signed:
        return "signed_balance"
    return "empty"


def _tb_imbalance(result: dict) -> Optional[tuple]:
    """(left, right, label) when a parsed TB fails its balance rule, else None.

    FORMAT-AWARE (review fix 4C): a debit/credit layout must have equal column
    totals; a signed single-balance layout must sum to zero. The old version
    only summed debit/credit columns and silently passed every signed-balance
    TB (0 vs 0)."""
    rows = _tb_rows_of(result)
    if not rows:
        return None
    fmt = _tb_row_format(rows)
    if fmt == "signed_balance":
        net = round(sum(float(r.get("balance") or 0.0) for r in rows), 2)
        return (net, 0.0, "signed net") if abs(net) > _BAL_TOL else None
    if fmt == "debit_credit":
        debit = round(sum(float(r.get("debit") or 0.0) for r in rows), 2)
        credit = round(sum(float(r.get("credit") or 0.0) for r in rows), 2)
        return (debit, credit, "debits vs credits") if abs(debit - credit) > _BAL_TOL else None
    return None


def assess_parse_quality(file_name: str, result: dict) -> dict:
    """Decide whether the deterministic parse is worth an LLM rescue pass.

    Fires on: a failed/empty parse of a financial-looking document, a
    name-vs-content mismatch (a 'Trial Balance' file with 0 TB rows), or a
    parsed trial balance that fails its balance rule (either presentation).
    Never fires for ledgers — journal reconstruction is out of scope for
    rescue v1."""
    status = str((result or {}).get("parse_status") or "").lower()
    summary = (result or {}).get("parsed_summary") or {}
    if isinstance(summary, str):
        try:
            summary = json.loads(summary)
        except Exception:
            summary = {}
    totals = summary.get("totals") or {}
    data = (result or {}).get("data_json") or {}
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            data = {}
    reasons: list = []

    financial_name = (_name_matches(file_name, "trial_balance")
                      or _name_matches(file_name, "statements"))
    if financial_name and status in ("failed", "skipped", "no_financial_content"):
        reasons.append(f"parse_status={status} on a financial document")
    if _name_matches(file_name, "trial_balance") and not (data.get("trial_balance")
                                                          or totals.get("trial_balance_rows")
                                                          or totals.get("rows")):
        reasons.append("file named as a trial balance but 0 rows parsed")
    if _name_matches(file_name, "statements") and status == "parsed" \
            and not (data.get("draft_statements") or totals.get("statements_found")):
        reasons.append("file named as financial statements but no statements parsed")
    imbalance = _tb_imbalance(result)
    if imbalance:
        left, right, label = imbalance
        reasons.append(
            f"parsed signed trial balance does not sum to zero (net {left:,.2f})"
            if label == "signed net" else
            f"parsed trial balance does not balance ({label}: {left:,.2f} vs {right:,.2f})")
    return {"needs_rescue": bool(reasons), "reasons": reasons}


# ─────────────────────────────────────────────────────────────────────────────
# Invariant validators — the gate the LLM output must pass
# ─────────────────────────────────────────────────────────────────────────────

def _num(v) -> Optional[float]:
    try:
        if v is None or str(v).strip() == "":
            return None
        s = str(v).strip().replace(",", "").replace(" ", "")
        neg = s.startswith("(") and s.endswith(")")
        f = float(s.strip("()"))
        return -f if neg else f
    except (TypeError, ValueError):
        return None


def tb_invariants(rows: list) -> tuple:
    """→ (ok, accepted_rows, warnings). Rows: {account_name, debit, credit} or
    signed {account_name, balance} (debits positive / credits negative).

    Accepts when the extracted TB balances exactly, or within the 0.5% soft
    band (rounding rows in client exports); anything looser is rejected —
    a hallucinated row is indistinguishable from a wrong one. Signed rows are
    converted to the debit/credit form so downstream consumers keep one shape."""
    warnings: list = []
    clean: list = []
    for r in rows or []:
        if not isinstance(r, dict) or not str(r.get("account_name") or "").strip():
            continue
        debit = _num(r.get("debit"))
        credit = _num(r.get("credit"))
        if debit is None and credit is None:
            # signed-balance presentation: one column, debit positive / credit negative
            balance = _num(r.get("balance"))
            if balance is None:
                continue
            debit, credit = (balance, 0.0) if balance >= 0 else (0.0, -balance)
        # liberal with signs: the schema demands non-negative debit/credit, but
        # a model that echoes the source's signed balances should not lose the
        # amount — a negative debit is a credit and vice versa
        if debit is not None and debit < 0:
            credit = (credit or 0.0) - debit
            debit = 0.0
        if credit is not None and credit < 0:
            debit = (debit or 0.0) - credit
            credit = 0.0
        debit = max(debit or 0.0, 0.0)
        credit = max(credit or 0.0, 0.0)
        clean.append({
            "account_code": str(r.get("account_code") or "").strip() or None,
            "account_name": str(r["account_name"]).strip(),
            "debit": round(debit, 2), "credit": round(credit, 2),
            "balance": round(debit - credit, 2),
        })
    if len(clean) < _MIN_ROWS:
        return False, [], ["fewer than 3 valid account rows"]
    debit = round(sum(r["debit"] for r in clean), 2)
    credit = round(sum(r["credit"] for r in clean), 2)
    diff = round(abs(debit - credit), 2)
    scale = max(abs(debit), abs(credit), 1.0)
    if diff <= _BAL_TOL:
        pass
    elif diff <= scale * _SOFT_TOL_PCT:
        warnings.append(f"rescued trial balance out by {diff:,.2f} "
                        f"(debits {debit:,.2f} vs credits {credit:,.2f}) — within 0.5% soft band")
    else:
        return False, [], [f"does not balance: debits {debit:,.2f} vs credits {credit:,.2f}"]
    return True, clean, warnings


_PL_TOTALS = {"revenue": ("revenue", "turnover", "sales"),
              "cost_of_sales": ("cost of sales", "cost of revenue"),
              "pbt": ("profit before", "loss before"),
              "tax": ("income tax", "taxation"),
              "profit": ("profit for the", "loss for the",
                         "profit and total comprehensive",
                         "loss and total comprehensive")}

# presented line items used to RECONSTRUCT profit before tax when the
# presentation does not give a directly cross-footable subtotal pair
_PL_EXPENSE_NEEDLES = ("cost", "expense", "expenses", "depreciation", "amortisation",
                       "amortization", "finance cost", "finance costs", "staff",
                       "salaries", "wages", "administrative", "administration",
                       "distribution", "selling", "marketing", "rent", "rates",
                       "insurance", "auditor", "repair", "travel", "motor",
                       "utilities", "impairment", "provision")
_PL_INCOME_NEEDLES = ("other income", "interest received", "interest income",
                      "dividend income", "gain on", "government grant")
_PL_HEADLINE_NEEDLES = ("revenue", "turnover", "sales", "gross profit", "gross loss",
                        "profit before", "loss before", "profit for the", "loss for the",
                        "income tax", "taxation", "total comprehensive")


def _pl_gp_check(items: list, by_key: dict) -> dict:
    """Gross profit = revenue − cost of sales, when a GP line is presented."""
    check = {"check": "gross_profit_equals_revenue_less_cost_of_sales",
             "status": "not_checkable", "detail": "gross profit line not presented"}
    if not {"revenue", "cost_of_sales"} <= set(by_key):
        check["detail"] = "revenue or cost of sales missing"
        return check
    gp = None
    for it in items:
        low = str(it.get("label") or "").lower()
        if low.startswith(("gross profit", "gross loss")):
            gp = _num((it.get("values") or {}).get("current"))
            break
    if gp is None:
        return check
    expected = round(by_key["revenue"] - abs(by_key["cost_of_sales"]), 2)
    diff = round(abs(expected - gp), 2)
    scale = max(abs(expected), abs(gp), 1.0)
    check.update({"expected": expected, "reported": gp})
    if diff <= _BAL_TOL:
        check["status"] = "passed"
    elif diff <= scale * _SOFT_TOL_PCT:
        check["status"] = "warning"
        check["detail"] = (f"gross profit {gp:,.2f} vs revenue − cost of sales "
                           f"{expected:,.2f} (out by {diff:,.2f}) — within 0.5% soft band")
    else:
        check["status"] = "failed"
        check["detail"] = (f"gross profit {gp:,.2f} does not equal revenue "
                           f"{by_key['revenue']:,.2f} − cost of sales "
                           f"{abs(by_key['cost_of_sales']):,.2f}")
    return check


def _pl_pbt_tax_check(by_key: dict) -> dict:
    """Profit for the year = profit before tax − tax (hard check)."""
    check = {"check": "profit_equals_pbt_less_tax", "status": "not_checkable",
             "detail": "PBT, tax or profit line missing"}
    if not {"pbt", "tax", "profit"} <= set(by_key):
        return check
    exp = round(by_key["pbt"] - abs(by_key["tax"]), 2)
    diff = round(abs(exp - by_key["profit"]), 2)
    scale = max(abs(exp), abs(by_key["profit"]), 1.0)
    check.update({"expected": exp, "reported": by_key["profit"]})
    if diff <= _BAL_TOL:
        check["status"] = "passed"
    elif diff <= scale * _SOFT_TOL_PCT:
        check["status"] = "warning"
        check["detail"] = (f"profit for the year {by_key['profit']:,.2f} vs PBT − tax "
                           f"{exp:,.2f} (out by {diff:,.2f}) — within 0.5% soft band")
    else:
        check["status"] = "failed"
        check["detail"] = (f"profit for the year {by_key['profit']:,.2f} does not equal "
                           f"profit before tax {by_key['pbt']:,.2f} − tax "
                           f"{abs(by_key['tax']):,.2f}")
    return check


def _pl_pbt_reconstruction(items: list, by_key: dict) -> dict:
    """Reconstruct PBT from the presented income and expense lines.

    Presentation-dependent by nature (subtotals, exceptional items and tax
    presentation all vary), so a mismatch is a WARNING for reviewer attention
    — never a hard failure. Only runs when the PBT line itself is present:
    without it there is nothing to reconcile against. Subtotals ("total
    operating expenses") and the headline lines are excluded so they are not
    double-counted."""
    check = {"check": "pbt_reconstruction_from_presented_lines",
             "status": "not_checkable", "detail": "PBT line missing"}
    if "pbt" not in by_key:
        return check
    if not {"revenue", "cost_of_sales"} <= set(by_key):
        check["detail"] = "revenue or cost of sales missing"
        return check
    # start from REVENUE and let the loop below subtract every presented
    # expense line (cost of sales included) — subtracting the cost_of_sales
    # total again here double-counted it (revenue − cos − cos − …)
    est = by_key["revenue"]
    used = 0
    for it in items:
        low = str(it.get("label") or "").lower()
        if not low or low.startswith("total") or low.startswith("profit") \
                or low.startswith("loss") \
                or any(low.startswith(n) for n in _PL_HEADLINE_NEEDLES):
            continue  # skip subtotals and the headline lines — double counting
        val = _num((it.get("values") or {}).get("current"))
        if val is None or abs(val) < 0.005:
            continue
        if any(n in low for n in _PL_EXPENSE_NEEDLES):
            est -= abs(val)
            used += 1
        elif any(n in low for n in _PL_INCOME_NEEDLES):
            est += abs(val)
            used += 1
    if not used:
        check["detail"] = "no reconstructable income/expense lines presented"
        return check
    diff = round(abs(est - by_key["pbt"]), 2)
    scale = max(abs(est), abs(by_key["pbt"]), 1.0)
    check.update({"expected": round(est, 2), "reported": by_key["pbt"], "lines_used": used})
    if diff <= _BAL_TOL:
        check["status"] = "passed"
    elif diff <= scale * _SOFT_TOL_PCT:
        check["status"] = "warning"
        check["detail"] = (f"reconstructed PBT {est:,.2f} vs reported {by_key['pbt']:,.2f} "
                           f"(out by {diff:,.2f}) — within 0.5% soft band")
    else:
        # presentation-dependent: reviewer attention, not automatic rejection
        check["status"] = "warning"
        check["detail"] = (f"reconstructed PBT {est:,.2f} does not match reported "
                           f"{by_key['pbt']:,.2f} (out by {diff:,.2f}) — the presentation "
                           f"may include lines the reconstruction cannot classify; "
                           f"review required")
    return check


def _aggregate_status(checks: list) -> str:
    if any(c.get("status") == "failed" for c in checks):
        return "failed"
    if any(c.get("status") == "warning" for c in checks):
        return "warning"
    if any(c.get("status") == "passed" for c in checks):
        return "passed"
    return "not_checkable"


def _pl_check(items: list) -> dict:
    """Cross-foot the P&L with the checks the presentation actually supports.

    Returns {status: passed|failed|warning|not_checkable, checks: [...]}. The
    old version declared the revenue/cost-of-sales/PBT branch as a bare
    ``pass`` — figures were reported as validated without any check."""
    by_key = {}
    for it in items:
        low = str(it.get("label") or "").lower()
        val = _num((it.get("values") or {}).get("current"))
        if val is None:
            continue
        for key, needles in _PL_TOTALS.items():
            if key not in by_key and any(low.startswith(n) for n in needles):
                by_key[key] = val
                break
    checks = [_pl_gp_check(items, by_key),
              _pl_pbt_tax_check(by_key),
              _pl_pbt_reconstruction(items, by_key)]
    return {"statement": "draft_income_statement", "checks": checks,
            "status": _aggregate_status(checks)}


def _bs_check(items: list) -> dict:
    """Assets = liabilities + equity when the presentation gives totals to
    check against. Presentations seen in the wild: (a) TOTAL ASSETS vs TOTAL
    EQUITY AND LIABILITIES — two sides; (b) Total liabilities + Total equity
    vs Total assets. Without one of those pairs there is nothing to verify
    (not_checkable is NOT a pass)."""
    ta = teliab = te = tel = None
    for it in items:
        low = str(it.get("label") or "").lower()
        val = _num((it.get("values") or {}).get("current"))
        if val is None:
            continue
        if ta is None and low.startswith("total assets"):
            ta = val
        elif tel is None and low.startswith("total equity and liabilities"):
            tel = val
        elif teliab is None and low.startswith("total liabilities"):
            teliab = val
        elif te is None and low.startswith("total equity"):
            te = val
    checks: list = []
    if ta is not None and tel is not None:
        diff = round(abs(ta - tel), 2)
        scale = max(abs(ta), abs(tel), 1.0)
        status = ("passed" if diff <= _BAL_TOL
                  else "warning" if diff <= scale * _SOFT_TOL_PCT else "failed")
        entry = {"check": "assets_equals_total_equity_and_liabilities",
                 "status": status, "expected": tel, "reported": ta}
        if status != "passed":
            entry["detail"] = (f"total assets {ta:,.2f} vs total equity and liabilities "
                               f"{tel:,.2f} (out by {diff:,.2f})"
                               + (" — within 0.5% soft band" if status == "warning" else ""))
        checks.append(entry)
    if ta is not None and teliab is not None and te is not None:
        rhs = round(teliab + te, 2)
        diff = round(abs(ta - rhs), 2)
        scale = max(abs(ta), abs(rhs), 1.0)
        status = ("passed" if diff <= _BAL_TOL
                  else "warning" if diff <= scale * _SOFT_TOL_PCT else "failed")
        entry = {"check": "assets_equals_liabilities_plus_equity",
                 "status": status, "expected": rhs, "reported": ta}
        if status != "passed":
            entry["detail"] = (f"total assets {ta:,.2f} vs liabilities {teliab:,.2f} "
                               f"+ equity {te:,.2f} (out by {diff:,.2f})"
                               + (" — within 0.5% soft band" if status == "warning" else ""))
        checks.append(entry)
    if not checks:
        checks.append({"check": "balance_sheet_equation", "status": "not_checkable",
                       "detail": "no checkable total pair presented"})
    return {"statement": "draft_financial_position", "checks": checks,
            "status": _aggregate_status(checks)}


def normalise_statement_item(item):
    """→ {"label", "values": {"current", "prior"}} | None.

    The v1 prompt asked the model for a FLAT item {"label", "current", "prior"}
    while every validator read the nested "values" object — a perfectly
    schema-obedient response was therefore dropped line by line and the
    statement failed the invariants. Both shapes are now accepted: nested
    values pass through, flat items are upgraded defensively. Non-dict items
    and label-less items yield None."""
    if not isinstance(item, dict):
        return None
    values = item.get("values")
    if not isinstance(values, dict):
        values = {"current": item.get("current"), "prior": item.get("prior")}
    label = str(item.get("label") or "").strip()
    if not label:
        return None
    out = {"label": label,
           "values": {"current": values.get("current"), "prior": values.get("prior")}}
    if item.get("section"):
        out["section"] = str(item.get("section"))
    return out


def statements_invariants(statements: dict) -> tuple:
    """→ (accepted_statements, warnings, rejected_roles).

    Every item is normalised first (flat or nested). A statement is rejected
    only when a check explicitly FAILS its arithmetic; 'warning' results are
    accepted with the caveat recorded, and 'not_checkable' is accepted but
    NEVER reported as validated — the validation result travels with the
    statement so downstream consumers know what was actually checked."""
    accepted, warnings, rejected = {}, [], []
    role_checks = {"draft_income_statement": _pl_check,
                   "draft_financial_position": _bs_check}
    for role, st in (statements or {}).items():
        if role not in ("draft_income_statement", "draft_financial_position",
                        "draft_cash_flows"):
            continue
        raw_items = (st or {}).get("items") or []
        items = [n for n in (normalise_statement_item(i) for i in raw_items) if n]
        if len(items) < _MIN_ROWS:
            rejected.append(role)
            warnings.append(f"{role}: fewer than 3 valid line items recovered")
            continue
        check = role_checks.get(role)
        result = check(items) if check else {"status": "not_checkable", "checks": []}
        if result["status"] == "failed":
            rejected.append(role)
            warnings.append(f"{role}: " + "; ".join(
                c.get("detail") for c in result["checks"] if c.get("status") == "failed"))
            continue
        if result["status"] == "warning":
            warnings.append(f"{role}: " + "; ".join(
                c.get("detail") for c in result["checks"] if c.get("status") == "warning"))
        clean_items = []
        for i in items:
            cur = _num(i["values"].get("current"))
            pri = _num(i["values"].get("prior"))
            if cur is None and pri is None:
                continue  # a labelled line with no numbers is noise
            clean_items.append({"label": i["label"],
                                "values": {"current": cur, "prior": pri}})
        accepted[role] = {"sheet": str(st.get("sheet") or role),
                          "items": clean_items or items,
                          "current_year": st.get("current_year"),
                          "prior_year": st.get("prior_year"),
                          "validation": result}
    return accepted, warnings, rejected


# ─────────────────────────────────────────────────────────────────────────────
# LLM pass
# ─────────────────────────────────────────────────────────────────────────────

_RESCUE_SYSTEM = (
    "You recover accounting tables from a raw text dump of an accounting "
    "document. Reply with STRICT JSON only — no prose, no markdown fences.\n"
    "Schema:\n"
    '{"trial_balance": [{"account_code": str|null, "account_name": str, '
    '"debit": number|null, "credit": number|null, "balance": number|null}] | null,\n'
    ' "statements": {"draft_income_statement" | "draft_financial_position" | '
    '"draft_cash_flows": {"sheet": str, "current_year": int|null, '
    '"prior_year": int|null, "items": [{"label": str, "values": '
    '{"current": number|null, "prior": number|null}}]}} | null}\n'
    "Rules: a trial balance row uses EITHER non-negative debit and credit "
    "amounts OR a single signed balance (debit positive, credit negative) "
    "copied exactly from the source; statement line items always carry the "
    "nested values object; numbers are plain numbers (no commas, no "
    "parentheses); include EVERY data row, never totals rows; omit a section "
    "entirely if the document has none. The trial balance must balance and "
    "the statements must foot — copy values exactly as printed."
)


def _extract_json(text: Optional[str]) -> Optional[dict]:
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.M)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start:end + 1], strict=False)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _run_rescue(parsed_text: str) -> tuple[Optional[dict], dict]:
    capped = parsed_text[:_TEXT_CAP]
    suffix = "\n…[truncated]" if len(parsed_text) > _TEXT_CAP else ""
    prompt_input = capped + suffix
    raw, meta = _chat(_RESCUE_SYSTEM, prompt_input)
    # traceability: hash exactly what went out and what came back
    try:
        meta["input_sha256"] = hashlib.sha256(prompt_input.encode("utf-8")).hexdigest()
        if raw:
            meta["output_sha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    except Exception:
        pass
    if not raw:
        return None, meta
    return _extract_json(raw), meta


def _rescued_envelope(orig: dict, tb_rows: list, statements: dict,
                      warnings: list, sheet_meta: list) -> dict:
    """Build the rescued parse envelope WITHOUT discarding the deterministic
    result (review fix 4D). The original summary's layout, sheet
    classifications, dataset totals and warnings are preserved and the rescue
    information is APPENDED; rescued datasets live under
    ``data_json["rescued_datasets"]`` so deterministic and rescued figures
    stay distinguishable, and only promote to the top-level keys the
    deterministic parse left empty."""
    orig_summary = dict(orig.get("parsed_summary") or {})
    if isinstance(orig_summary, str):
        try:
            orig_summary = json.loads(orig_summary)
        except Exception:
            orig_summary = {}
    orig_totals = dict(orig_summary.get("totals") or {})
    orig_warnings = list(orig_summary.get("warnings") or [])
    orig_sheets = list(orig_summary.get("sheets") or [])
    data_json = dict(orig.get("data_json") or {})
    if isinstance(data_json, str):
        try:
            data_json = json.loads(data_json)
        except Exception:
            data_json = {}
    if not isinstance(data_json, dict):
        data_json = {}
    if not orig_sheets:
        orig_sheets = list(data_json.get("sheets") or [])

    rescued: dict = {}
    tb_promoted = False
    if tb_rows:
        rescued["trial_balance"] = tb_rows
        # promote only when the deterministic parse produced NO trial balance —
        # never silently overwrite a deterministic extraction
        if not (data_json.get("trial_balance") or orig_totals.get("trial_balance_rows")
                or orig_totals.get("rows")):
            data_json["trial_balance"] = tb_rows
            tb_promoted = True
    st_promoted: list = []
    if statements:
        rescued["draft_statements"] = statements
        if not (data_json.get("draft_statements") or orig_totals.get("statements_found")):
            data_json["draft_statements"] = statements
            st_promoted = sorted(statements)
    data_json.setdefault("journals", [])
    data_json.setdefault("schedules", {})
    data_json["sheets"] = orig_sheets + list(sheet_meta)  # deterministic meta first
    data_json["rescued_datasets"] = rescued

    summary = dict(orig_summary)  # layout, sheets, parser totals, warnings survive
    summary.update({
        "parser": PARSER_NAME,
        "rescued": True,
        "totals": {
            "trial_balance_rows": int(orig_totals.get("trial_balance_rows")
                                      or orig_totals.get("rows") or 0)
                               or (len(tb_rows) if tb_rows else 0),
            "journals": int(orig_totals.get("journals") or 0)
                        or len(data_json.get("journals") or []),
            "statements_found": sorted(set(list(orig_totals.get("statements_found") or [])
                                           + list(statements or {}))),
            "schedules_found": orig_totals.get("schedules_found")
                               or sorted((data_json.get("schedules") or {}).keys()),
        },
        "warnings": orig_warnings + list(warnings),
        "rescue_datasets": sorted(rescued or {}),
        "rescue_promoted_top_level": {"trial_balance": tb_promoted,
                                      "draft_statements": st_promoted},
    })
    return {"parse_status": "parsed",
            "parsed_summary": summary,
            "data_json": data_json,
            "parsed_text": orig.get("parsed_text"),
            "parsed_format": orig.get("parsed_format")}


def rescue_parse(file_name: str, result: dict) -> dict:
    """Attempt the LLM rescue pass for one parse result.

    Enforces the feature-enabled check ITSELF (review fix 4E): a caller that
    imports ``rescue_parse`` directly cannot bypass the opt-in gate. Returns
    the ORIGINAL result untouched unless the rescue produced output that
    passed the invariants. An attempt (successful or not) is recorded in
    ``parsed_summary["rescue"]``."""
    if not rescue_enabled():
        return _with_rescue_note(result or {}, {
            "attempted": False, "accepted": False,
            "reason": "rescue layer is disabled (AUDIT_AI_PARSE_RESCUE not enabled)",
        })
    gate = assess_parse_quality(file_name, result)
    attempt = {"attempted": True, "gate_reasons": gate["reasons"], "accepted": False,
               "parser": PARSER_NAME, "prompt_version": PROMPT_VERSION,
               **_provider_meta()}
    try:
        parsed_text = str(result.get("parsed_text") or "")
        if not parsed_text.strip():
            attempt["reason"] = "no parsed text to send"
            return _with_rescue_note(result, attempt)
        data, req_meta = _run_rescue(parsed_text)
        for k, v in req_meta.items():
            if v is not None:
                attempt[k] = v
        if not data:
            attempt["reason"] = attempt.get("reason") or "no usable JSON from the endpoint"
            return _with_rescue_note(result, attempt)

        warnings: list = []
        accepted_tb, tb_rows = False, []
        tb_payload = data.get("trial_balance")
        if isinstance(tb_payload, list) and tb_payload:
            ok, tb_rows, tb_warns = tb_invariants(tb_payload)
            warnings.extend(tb_warns)
            accepted_tb = ok
            validation = attempt.setdefault("validation", {})
            validation["trial_balance"] = "passed" if ok else "failed"
            if not ok:
                tb_rows = []
        accepted_st, statements = False, {}
        st_payload = data.get("statements")
        if isinstance(st_payload, dict) and st_payload:
            statements, st_warns, _rejected = statements_invariants(st_payload)
            warnings.extend(st_warns)
            accepted_st = bool(statements)
            validation = attempt.setdefault("validation", {})
            validation["statements"] = {role: (st.get("validation") or {}).get("status")
                                        for role, st in statements.items()}
            if _rejected:
                validation["statements"].update({role: "failed" for role in _rejected})

        if not (accepted_tb or accepted_st):
            attempt["reason"] = ("all recovered sections failed the "
                                 "arithmetic invariants") if (tb_payload or st_payload) \
                else "response contained no trial balance or statements"
            return _with_rescue_note(result, attempt)

        sheet_meta = []
        if accepted_tb:
            sheet_meta.append({"sheet": "rescued_trial_balance", "role": "trial_balance",
                               "parse_status": "parsed", "rows_parsed": len(tb_rows),
                               "rescued": True})
        for role, st in (statements or {}).items():
            sheet_meta.append({"sheet": st["sheet"], "role": role,
                               "parse_status": "parsed",
                               "rows_parsed": len(st["items"]), "rescued": True})
        warnings.append(f"content recovered by {PARSER_NAME} from a failed "
                        "deterministic parse — figures verified against "
                        "arithmetic invariants; confirm against the source")
        attempt.update({"accepted": True, "trial_balance_rows": len(tb_rows),
                        "statements": sorted(statements or {})})
        return _with_rescue_note(
            _rescued_envelope(result, tb_rows, statements, warnings, sheet_meta),
            attempt)
    except Exception as exc:  # fail-open: never break the parse path
        attempt["reason"] = f"rescue error: {exc}"
        return _with_rescue_note(result, attempt)


def _with_rescue_note(result: dict, attempt: dict) -> dict:
    """Attach the rescue attempt record without disturbing anything else."""
    out = dict(result or {})
    summary = dict(out.get("parsed_summary") or {})
    summary["rescue"] = attempt
    out["parsed_summary"] = summary
    return out


def parse_document_with_rescue(file_name: str, file_bytes: bytes) -> dict:
    """Drop-in replacement for ``parse_document`` at the upload / re-parse
    call sites: deterministic parse first, LLM rescue only when the quality
    gate fires AND the layer is enabled (the enabled-check is also enforced
    inside ``rescue_parse`` itself)."""
    from BackEnd.Services.practitioner.audit_intelligence.ingestion import parse_document
    result = parse_document(file_name, file_bytes)
    if not rescue_enabled():
        return result
    gate = assess_parse_quality(file_name, result)
    if not gate["needs_rescue"]:
        return result
    return rescue_parse(file_name, result)


def attach_gate_note(file_name: str, result: dict) -> dict:
    """Rescue VISIBILITY for initial uploads (which stay deterministic-only —
    no endpoint call, no upload latency). When the layer is enabled and the
    quality gate fires, record WHY in parsed_summary so the document centre
    can point the auditor at the re-parse action, which does attempt the
    rescue when explicitly requested. Pure function; never raises."""
    try:
        if not rescue_enabled():
            return result
        gate = assess_parse_quality(file_name, result)
        if not gate["needs_rescue"]:
            return result
        return _with_rescue_note(result, {
            "attempted": False, "accepted": False,
            "gate_reasons": gate["reasons"],
            "reason": "initial upload is deterministic-only — re-parse this "
                      "document (with the AI-rescue option) to attempt the LLM rescue",
        })
    except Exception:
        return result
