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
  is a no-op wrapper around ``parse_document``.
* Endpoint config is shared with ``ai_explanations.py`` (``AUDIT_AI_API_BASE``,
  ``AUDIT_AI_API_KEY``, ``AUDIT_AI_MODEL``) plus
  ``AUDIT_AI_RESCUE_TIMEOUT_SECONDS`` (default 90 — table extraction needs
  more tokens than a finding narrative).
* Data protection (plan §10.6 carve-out): unlike the explanation prompts,
  which contain only computed metrics, a rescue prompt necessarily contains
  the DOCUMENT CONTENT itself. That is why the whole layer is opt-in —
  deploying it means client document data leaves the process for the
  configured endpoint, so ``AUDIT_AI_API_BASE`` must be a firm-approved
  endpoint.
* Every failure path returns the original parse result unchanged. A rescue
  attempt is always recorded in ``parsed_summary["rescue"]`` so the document
  centre can show what happened.

Scope (v1): trial balances and draft financial statements — the analytics
backbone. General-ledger reconstruction and supporting-schedule recovery stay
deterministic-only: journals need entry-level double-entry coherence that is
unsafe to repair from a single LLM pass.
"""
import json
import os
import re
import urllib.request
from typing import Optional

# ─────────────────────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────────────────────

PARSER_NAME = "llm_rescue_v1"
_TEXT_CAP = 20_000        # characters of parsed_text sent to the endpoint
_MIN_ROWS = 3             # a rescued table needs at least this many rows
_BAL_TOL = 0.01           # exact arithmetic tolerance
_SOFT_TOL_PCT = 0.005     # soft acceptance band (0.5%) → accept with warning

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


def _chat(system: str, user: str) -> Optional[str]:
    """OpenAI-compatible chat completion (same env config as ai_explanations)."""
    api_base = os.getenv("AUDIT_AI_API_BASE", "").rstrip("/")
    api_key = os.getenv("AUDIT_AI_API_KEY", "")
    if not (api_base and api_key):
        return None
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
    try:
        with urllib.request.urlopen(req, timeout=_rescue_timeout()) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            if choices:
                return (choices[0].get("message") or {}).get("content")
    except Exception:
        return None
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Quality gate — when is a deterministic parse worth rescuing?
# ─────────────────────────────────────────────────────────────────────────────

def _name_matches(name: str, kind: str) -> bool:
    low = (name or "").lower()
    return any(h in low for h in _NAME_HINTS.get(kind, ()))


def _tb_imbalance(result: dict) -> Optional[tuple]:
    """(debits, credits) when a parsed TB fails to balance, else None."""
    data = (result or {}).get("data_json") or {}
    rows = data.get("trial_balance") or []
    if not rows:
        return None
    debit = round(sum(float(r.get("debit") or 0.0) for r in rows), 2)
    credit = round(sum(float(r.get("credit") or 0.0) for r in rows), 2)
    return (debit, credit) if abs(debit - credit) > _BAL_TOL else None


def assess_parse_quality(file_name: str, result: dict) -> dict:
    """Decide whether the deterministic parse is worth an LLM rescue pass.

    Fires on: a failed/empty parse of a financial-looking document, a
    name-vs-content mismatch (a 'Trial Balance' file with 0 TB rows), or a
    parsed trial balance that does not balance. Never fires for ledgers —
    journal reconstruction is out of scope for rescue v1."""
    status = str((result or {}).get("parse_status") or "").lower()
    summary = (result or {}).get("parsed_summary") or {}
    totals = summary.get("totals") or {}
    data = (result or {}).get("data_json") or {}
    reasons: list = []

    financial_name = (_name_matches(file_name, "trial_balance")
                      or _name_matches(file_name, "statements"))
    if financial_name and status in ("failed", "skipped", "no_financial_content"):
        reasons.append(f"parse_status={status} on a financial document")
    if _name_matches(file_name, "trial_balance") and not (data.get("trial_balance")
                                                          or totals.get("trial_balance_rows")):
        reasons.append("file named as a trial balance but 0 rows parsed")
    if _name_matches(file_name, "statements") and status == "parsed" \
            and not (data.get("draft_statements") or totals.get("statements_found")):
        reasons.append("file named as financial statements but no statements parsed")
    imbalance = _tb_imbalance(result)
    if imbalance:
        reasons.append(f"parsed trial balance does not balance "
                       f"(debits {imbalance[0]:,.2f} vs credits {imbalance[1]:,.2f})")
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
    """→ (ok, accepted_rows, warnings). Rows: {account_name, debit, credit}.

    Accepts when the extracted TB balances exactly, or within the 0.5% soft
    band (rounding rows in client exports); anything looser is rejected —
    a hallucinated row is indistinguishable from a wrong one."""
    warnings: list = []
    clean: list = []
    for r in rows or []:
        if not isinstance(r, dict) or not str(r.get("account_name") or "").strip():
            continue
        debit = _num(r.get("debit"))
        credit = _num(r.get("credit"))
        if debit is None and credit is None:
            continue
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


def _pl_check(items: list) -> Optional[str]:
    """Cross-foot the P&L when all key lines are present; None = pass."""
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
    if len(by_key) < 4:
        return None  # not enough structure to check — not a failure
    problems = []
    if {"revenue", "cost_of_sales", "pbt"} <= set(by_key):
        pass  # full opex reconstruction is presentation-dependent — skip
    if {"pbt", "tax", "profit"} <= set(by_key):
        exp = round(by_key["pbt"] - abs(by_key["tax"]), 2)
        if abs(exp - by_key["profit"]) > _BAL_TOL:
            problems.append(f"profit for the year {by_key['profit']:,.2f} does not equal "
                            f"profit before tax {by_key['pbt']:,.2f} − tax {abs(by_key['tax']):,.2f}")
    return "; ".join(problems) or None


def _bs_check(items: list) -> Optional[str]:
    """Assets = liabilities + equity when the presentation gives totals to
    check against; None = not checkable (not a failure).

    Presentations seen in the wild: (a) TOTAL ASSETS vs TOTAL EQUITY AND
    LIABILITIES — two sides; (b) Total liabilities + Total equity vs
    Total assets. Without one of those pairs there is nothing to verify."""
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
    pairs = []
    if ta is not None and tel is not None:
        pairs.append((ta, tel, "assets", "total equity and liabilities"))
    if ta is not None and teliab is not None and te is not None:
        pairs.append((ta, teliab + te, "assets", "liabilities+equity"))
    if not pairs:
        return None
    for lhs, rhs, l_name, r_name in pairs:
        diff = round(abs(lhs - rhs), 2)
        scale = max(abs(lhs), abs(rhs), 1.0)
        if diff <= _BAL_TOL:
            continue
        if diff <= scale * _SOFT_TOL_PCT:
            return f"statement of financial position out by {diff:,.2f} — within 0.5% soft band"
        return f"does not balance: {l_name} {lhs:,.2f} vs {r_name} {rhs:,.2f}"
    return None


def statements_invariants(statements: dict) -> tuple:
    """→ (accepted_statements, warnings, rejected_roles)."""
    accepted, warnings, rejected = {}, [], []
    role_checks = {"draft_income_statement": _pl_check,
                   "draft_financial_position": _bs_check}
    for role, st in (statements or {}).items():
        if role not in ("draft_income_statement", "draft_financial_position",
                        "draft_cash_flows"):
            continue
        items = (st or {}).get("items") or []
        if len(items) < _MIN_ROWS:
            rejected.append(role)
            warnings.append(f"{role}: fewer than 3 line items recovered")
            continue
        check = role_checks.get(role)
        problem = check(items) if check else None
        if problem and "soft band" not in problem:
            rejected.append(role)
            warnings.append(f"{role}: {problem}")
            continue
        if problem:  # soft-band warning — accepted with the caveat
            warnings.append(f"{role}: {problem}")
        clean_items = []
        for i in items:
            label = str(i.get("label") or "").strip()
            values = i.get("values") or {}
            cur = _num(values.get("current"))
            pri = _num(values.get("prior"))
            if not label or (cur is None and pri is None):
                continue  # a labelled line with no numbers is noise
            clean_items.append({"label": label,
                                "values": {"current": cur, "prior": pri}})
        accepted[role] = {"sheet": str(st.get("sheet") or role),
                          "items": clean_items or items,
                          "current_year": st.get("current_year"),
                          "prior_year": st.get("prior_year")}
    return accepted, warnings, rejected


# ─────────────────────────────────────────────────────────────────────────────
# LLM pass
# ─────────────────────────────────────────────────────────────────────────────

_RESCUE_SYSTEM = (
    "You recover accounting tables from a raw text dump of an accounting "
    "document. Reply with STRICT JSON only — no prose, no markdown fences.\n"
    "Schema:\n"
    '{"trial_balance": [{"account_code": str|null, "account_name": str, '
    '"debit": number, "credit": number}] | null,\n'
    ' "statements": {"draft_income_statement" | "draft_financial_position" | '
    '"draft_cash_flows": {"sheet": str, "current_year": int|null, '
    '"prior_year": int|null, "items": [{"label": str, "current": number|null, '
    '"prior": number|null}]}} | null}\n'
    "Rules: signed balances in the source become debit (positive) or credit "
    "(negative) — debit and credit must both be non-negative numbers; numbers "
    "are plain numbers (no commas, no parentheses); include EVERY data row, "
    "never totals rows; omit a section entirely if the document has none. "
    "The trial balance columns must balance and the statements must foot — "
    "copy values exactly as printed."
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


def _run_rescue(parsed_text: str) -> Optional[dict]:
    capped = parsed_text[:_TEXT_CAP]
    suffix = "\n…[truncated]" if len(parsed_text) > _TEXT_CAP else ""
    raw = _chat(_RESCUE_SYSTEM, capped + suffix)
    if not raw:
        return None
    return _extract_json(raw)


def _rescued_envelope(orig: dict, tb_rows: list, statements: dict,
                      warnings: list, sheet_meta: list) -> dict:
    data_json = dict(orig.get("data_json") or {})
    if tb_rows:
        data_json["trial_balance"] = tb_rows
    if statements:
        data_json["draft_statements"] = statements
    data_json.setdefault("journals", [])
    data_json.setdefault("schedules", {})
    data_json["sheets"] = sheet_meta
    summary = {
        "parser": PARSER_NAME,
        "rescued": True,
        "sheets": sheet_meta,
        "totals": {
            "trial_balance_rows": len(tb_rows),
            "journals": 0,
            "statements_found": sorted(statements or {}),
            "schedules_found": [],
        },
        "warnings": list(warnings),
    }
    return {"parse_status": "parsed",
            "parsed_summary": summary,
            "data_json": data_json,
            "parsed_text": orig.get("parsed_text"),
            "parsed_format": orig.get("parsed_format")}


def rescue_parse(file_name: str, result: dict) -> dict:
    """Attempt the LLM rescue pass for one parse result.

    Returns the ORIGINAL result untouched unless the rescue produced output
    that passed the invariants. An attempt (successful or not) is recorded in
    ``parsed_summary["rescue"]``."""
    gate = assess_parse_quality(file_name, result)
    attempt = {"attempted": True, "gate_reasons": gate["reasons"],
               "accepted": False}
    try:
        parsed_text = str(result.get("parsed_text") or "")
        if not parsed_text.strip():
            attempt["accepted"] = False
            attempt["reason"] = "no parsed text to send"
            return _with_rescue_note(result, attempt)
        data = _run_rescue(parsed_text)
        if not data:
            attempt["reason"] = "no usable JSON from the endpoint"
            return _with_rescue_note(result, attempt)

        warnings: list = []
        accepted_tb, tb_rows = False, []
        tb_payload = data.get("trial_balance")
        if isinstance(tb_payload, list) and tb_payload:
            ok, tb_rows, tb_warns = tb_invariants(tb_payload)
            warnings.extend(tb_warns)
            accepted_tb = ok
            if not ok:
                tb_rows = []
        accepted_st, statements = False, {}
        st_payload = data.get("statements")
        if isinstance(st_payload, dict) and st_payload:
            statements, st_warns, _rejected = statements_invariants(st_payload)
            warnings.extend(st_warns)
            accepted_st = bool(statements)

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
    gate fires and the layer is enabled."""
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
    rescue. Pure function; never raises."""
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
                      "document to attempt the LLM rescue",
        })
    except Exception:
        return result
