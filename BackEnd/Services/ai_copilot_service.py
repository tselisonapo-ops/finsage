"""
BackEnd/Services/ai_copilot_service.py

FinSage AI Financial Copilot powered by the Google Gemini Interactions API
(google-genai SDK, model: gemini-4-hydrogen).

Capabilities:
  - Stateful multi-turn conversations via previous_interaction_id
  - Read-only live ledger Function Calling strictly scoped to the authenticated company_id
  - Server-Sent Events (SSE) token streaming with tool-progress events
  - Multimodal attachment analysis (receipt/invoice/statement images & PDFs)
  - Structured Executive Financial Brief generation via response_format JSON schema
"""

from __future__ import annotations

import base64
import json
import os
import requests
import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, Generator, List, Optional, Tuple

from BackEnd.Services.periods import parse_date_maybe, resolve_period

DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"

DEFAULT_GEMINI_FALLBACK_MODELS = [
    "gemini-4-neon",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
]

# Provider priority: NVIDIA -> Gemini -> Groq
DEFAULT_NVIDIA_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"

NVIDIA_API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"

PROVIDER_TIMEOUT = (15, 120)


def get_nvidia_api_key() -> str:
    return (os.getenv("NVIDIA_API_KEY") or "").strip()


def get_groq_api_key() -> str:
    return (os.getenv("GROQ_API_KEY") or "").strip()


def get_nvidia_model() -> str:
    return (
        os.getenv("FS_NVIDIA_MODEL") or DEFAULT_NVIDIA_MODEL
    ).strip()


def get_groq_model() -> str:
    return (
        os.getenv("FS_GROQ_MODEL") or DEFAULT_GROQ_MODEL
    ).strip()


def _provider_order(attachment=None) -> List[Dict[str, str]]:
    """Return configured providers in priority order.

    PDFs are routed through Gemini because the OpenAI-compatible
    providers do not share Gemini's document input format.
    """
    providers = []

    if attachment:
        mime = str(attachment.get("mime_type") or "").lower()
        if mime == "application/pdf":
            if get_gemini_api_key() and is_sdk_available():
                return [{"name": "gemini", "model": get_gemini_model()}]
            raise RuntimeError(
                "PDF analysis requires a configured Gemini provider."
            )

    if get_nvidia_api_key():
        providers.append({
            "name": "nvidia",
            "model": get_nvidia_model(),
        })

    if get_gemini_api_key() and is_sdk_available():
        providers.append({
            "name": "gemini",
            "model": get_gemini_model(),
        })

    if get_groq_api_key():
        providers.append({
            "name": "groq",
            "model": get_groq_model(),
        })

    if not providers:
        raise RuntimeError(
            "No AI provider is configured. Configure NVIDIA_API_KEY, "
            "GEMINI_API_KEY, or GROQ_API_KEY."
        )

    return providers

def _provider_model(provider: str) -> str:
    if provider == "nvidia":
        return get_nvidia_model()
    if provider == "groq":
        return get_groq_model()
    if provider == "gemini":
        return get_gemini_model()

    raise ValueError(f"Unknown AI provider: {provider}")

def _openai_tools() -> List[Dict[str, Any]]:
    """Convert the existing Gemini function definitions to OpenAI format."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["parameters"],
            },
        }
        for tool in COPILOT_TOOLS
    ]


def _openai_messages(
    message: str,
    screen_context: Optional[str] = None,
    attachment: Optional[Dict[str, Any]] = None,
    conversation_history: Optional[List[Dict[str, str]]] = None,
) -> List[Dict[str, Any]]:
    """Build OpenAI-compatible messages without sending old attachments."""
    messages = [{"role": "system", "content": _COPILOT_SYSTEM_PROMPT}]

    for item in (conversation_history or [])[-12:]:
        role = item.get("role")
        content = item.get("text")

        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            messages.append({"role": role, "content": content[:12000]})

    prompt = message.strip()
    if screen_context:
        prompt = f"[Active FinSage Screen: {screen_context.strip()}]\n{prompt}"

    if attachment:
        mime = str(attachment.get("mime_type") or "").lower()
        if mime == "image/jpg":
            mime = "image/jpeg"

        if mime not in ("image/png", "image/jpeg", "image/webp"):
            raise ValueError(
                "This provider supports image attachments only. "
                "Use Gemini for PDF documents."
            )

        data = str(attachment.get("data_base64") or "").strip()
        if not data:
            raise ValueError("The attachment is empty.")

        raw = base64.b64decode(data, validate=True)
        if len(raw) > MAX_ATTACHMENT_BYTES:
            raise ValueError("Attachment exceeds 10 MB limit")

        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{mime};base64,{data}"
                    },
                },
            ],
        })
    else:
        messages.append({"role": "user", "content": prompt})

    return messages


def _openai_request(
    provider: str,
    model: str,
    messages: List[Dict[str, Any]],
    *,
    stream: bool = False,
    use_tools: bool = True,
):
    if provider == "nvidia":
        url = NVIDIA_API_URL
        key = get_nvidia_api_key()
    elif provider == "groq":
        url = GROQ_API_URL
        key = get_groq_api_key()
    else:
        raise ValueError(
            f"Unsupported OpenAI-compatible provider: {provider}"
        )

    if not key:
        raise RuntimeError(
            f"{provider.upper()} API key is not configured."
        )

    payload = {
        "model": model,
        "messages": messages,
        "stream": stream,
        "max_tokens": 4096,
    }

    if use_tools:
        payload["tools"] = _openai_tools()
        payload["tool_choice"] = "auto"

    if provider == "nvidia":
        payload["chat_template_kwargs"] = {
            "enable_thinking": False
        }

    response = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=PROVIDER_TIMEOUT,
        stream=stream,
    )

    if not response.ok:
        error = RuntimeError(
            f"{provider.upper()} API returned HTTP "
            f"{response.status_code}: {response.text[:500]}"
        )
        error.status_code = response.status_code
        raise error

    return response

def _openai_usage(data: Dict[str, Any]) -> Optional[Dict[str, int]]:
    usage = data.get("usage") or {}
    result = {}

    if usage.get("prompt_tokens") is not None:
        result["total_input_tokens"] = int(usage["prompt_tokens"])

    if usage.get("completion_tokens") is not None:
        result["total_output_tokens"] = int(usage["completion_tokens"])

    if usage.get("total_tokens") is not None:
        result["total_tokens"] = int(usage["total_tokens"])

    return result or None

def _run_openai_chat(
    provider: str,
    db_service: Any,
    company_id: int,
    message: str,
    *,
    screen_context=None,
    attachment=None,
    conversation_history=None,
) -> Dict[str, Any]:
    messages = _openai_messages(
        message,
        screen_context,
        attachment,
        conversation_history,
    )
    tool_trace = []
    last_usage = None

    for _ in range(MAX_TOOL_ROUNDS):
        response = _openai_request(
            provider,
            _provider_model(provider) if provider in ("nvidia", "groq")
            else get_nvidia_model(),
            messages,
        )
        data = response.json()
        last_usage = _openai_usage(data) or last_usage

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"{provider} returned no completion choices.")

        assistant = choices[0].get("message") or {}
        messages.append(assistant)

        tool_calls = assistant.get("tool_calls") or []
        if not tool_calls:
            return {
                "ok": True,
                "reply": assistant.get("content") or "",
                "interaction_id": None,
                "provider": provider,
                "model": _provider_model(provider),
                "tools_used": tool_trace,
                "usage": last_usage,
            }

        for call in tool_calls:
            function = call.get("function") or {}
            name = function.get("name") or ""

            try:
                arguments = json.loads(function.get("arguments") or "{}")
            except (TypeError, json.JSONDecodeError):
                arguments = {}

            result = _execute_tool(
                db_service,
                company_id,
                name,
                arguments,
            )

            tool_trace.append({
                "name": name,
                "label": _TOOL_LABELS.get(name, name),
                "ok": "error" not in result,
            })

            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id"),
                "content": json.dumps(result, default=_json_default),
            })

    raise RuntimeError("Maximum AI tool-call rounds exceeded.")

logger = logging.getLogger(__name__)
MAX_TOOL_ROUNDS = 6
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_ATTACHMENT_MIMES = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "application/pdf",
}

_TOOL_LABELS = {
    "get_company_profile": "Loading company profile",
    "get_profit_and_loss": "Querying Profit & Loss",
    "get_trial_balance_snapshot": "Inspecting Trial Balance",
    "get_cashflow_summary": "Analyzing Cash Flow",
    "get_ar_ap_aging": "Checking AR & AP Aging",
    "get_recent_journals": "Reviewing Recent Journals",
}

_COPILOT_SYSTEM_PROMPT = """You are FinSage AI Copilot, a sharp, reliable Virtual CFO and IFRS-aware accounting assistant embedded inside the FinSage Web App.

Guidelines:
1. Always ground company-specific financial answers in live data retrieved via your function tools. Never invent account balances, invoice numbers, or financial figures.
2. All amounts should clearly show the company's reporting currency (e.g. ZAR, USD) when known.
3. Explain accounting numbers clearly and concisely for business owners, accountants, and practitioners. Use clean markdown headings, short bullet lists, or compact tables where helpful.
4. When the user attaches an image or PDF (e.g. a receipt, supplier invoice, bank statement, or financial document), extract the key details accurately and cross-check against FinSage's live ledger tools when relevant.
5. You are strictly read-only: if the user asks to post a journal, approve a bill, or modify records, explain the exact figures/accounts they should review and direct them to the appropriate FinSage screen (e.g. General Journal, Accounts Payable, Bank Feeds, Reports).
6. If a tool returns empty data or zero balances for a period, state that clearly and suggest checking another period preset (e.g. this_year, prev_year, ytd) or verifying posted journals."""


def get_gemini_api_key() -> str:
    return (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()


def get_gemini_model() -> str:
    return (os.getenv("FS_GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL

def get_gemini_models() -> List[str]:
    """
    Return the ordered model preference list.

    FS_GEMINI_MODEL is the primary model.
    FS_GEMINI_FALLBACK_MODELS is a comma-separated fallback list.
    """
    primary = get_gemini_model()

    configured = os.getenv("FS_GEMINI_FALLBACK_MODELS", "").strip()

    fallback_models = (
        [m.strip() for m in configured.split(",") if m.strip()]
        if configured
        else DEFAULT_GEMINI_FALLBACK_MODELS
    )

    models = []
    for model in [primary, *fallback_models]:
        if model and model not in models:
            models.append(model)

    return models


def _get_error_status(exc: BaseException) -> Optional[int]:
    """Extract an HTTP status code from SDK errors and wrapped exceptions."""
    current = exc
    visited = set()

    while current and id(current) not in visited:
        visited.add(id(current))

        for attr in ("status_code", "code"):
            value = getattr(current, attr, None)
            try:
                if value is not None:
                    code = int(value)
                    if 100 <= code <= 599:
                        return code
            except (TypeError, ValueError):
                pass

        response = getattr(current, "response", None)
        if response is not None:
            try:
                code = int(response.status_code)
                if 100 <= code <= 599:
                    return code
            except (TypeError, ValueError):
                pass

        current = (
            getattr(current, "__cause__", None)
            or getattr(current, "__context__", None)
        )

    return None


def _is_retryable_model_error(exc: BaseException) -> bool:
    if isinstance(exc, requests.exceptions.RequestException):
        return True
    """
    Only switch models for temporary service, capacity or connection errors.
    Do not retry authentication, permission or invalid-request failures.
    """
    status = _get_error_status(exc)

    if status in (408, 429, 500, 502, 503, 504):
        return True

    if status is not None:
        return False

    current = exc
    visited = set()

    while current and id(current) not in visited:
        visited.add(id(current))

        name = type(current).__name__.lower()
        message = str(current).lower()

        if any(term in name for term in ("timeout", "connection", "network")):
            return True

        if any(term in message for term in (
            "high demand",
            "service unavailable",
            "service_unavailable",
            "temporarily unavailable",
            "timed out",
            "timeout",
            "connection error",
            "connection reset",
            "resource exhausted",
            "resource_exhausted",
            "rate limit",
            "rate_limit",
            "too many requests",
            "quota exceeded",
            "overloaded",
            "server_error",
            "gateway_timeout",
        )):
            return True

        current = (
            getattr(current, "__cause__", None)
            or getattr(current, "__context__", None)
        )

    return False


def _create_interaction_with_fallback(
    client: Any,
    kwargs: Dict[str, Any],
) -> Tuple[Any, str]:
    """
    Create an Interactions API request using the first available model.

    Returns:
        (interaction, successful_model)
    """
    models = get_gemini_models()
    last_error = None

    for index, model in enumerate(models):
        request_kwargs = dict(kwargs)
        request_kwargs["model"] = model

        try:
            interaction = client.interactions.create(**request_kwargs)

            if index:
                logger.warning(
                    "FinSage Copilot model failover succeeded: model=%s",
                    model,
                )

            return interaction, model

        except Exception as exc:
            last_error = exc

            if not _is_retryable_model_error(exc):
                logger.exception(
                    "FinSage Copilot non-retryable model error: model=%s",
                    model,
                )
                raise

            logger.warning(
                "FinSage Copilot model unavailable: model=%s status=%s error=%s",
                model,
                _get_error_status(exc),
                str(exc)[:500],
            )

    raise RuntimeError(
        "All configured Gemini models are temporarily unavailable."
    ) from last_error

def is_sdk_available() -> bool:
    try:
        from google import genai  # noqa: F401
        return True
    except ImportError:
        return False


def get_copilot_status() -> Dict[str, Any]:
    gemini_ready = bool(get_gemini_api_key()) and is_sdk_available()
    nvidia_ready = bool(get_nvidia_api_key())
    groq_ready = bool(get_groq_api_key())

    providers = []

    if nvidia_ready:
        providers.append({
            "name": "nvidia",
            "model": get_nvidia_model(),
            "role": "primary",
        })

    if gemini_ready:
        providers.append({
            "name": "gemini",
            "model": get_gemini_model(),
            "role": "fallback",
        })

    if groq_ready:
        providers.append({
            "name": "groq",
            "model": get_groq_model(),
            "role": "fallback",
        })

    primary = providers[0] if providers else {}

    return {
        "ok": True,
        "configured": bool(providers),
        "provider": primary.get("name"),
        "model": primary.get("model"),
        "providers": providers,
        "nvidia_configured": nvidia_ready,
        "gemini_configured": gemini_ready,
        "groq_configured": groq_ready,
        "sdk_installed": is_sdk_available(),
        "api_key_configured": bool(
            nvidia_ready or gemini_ready or groq_ready
        ),
        # Retain these fields for existing frontend compatibility.
        "fallback_models": get_gemini_models()[1:],
    }

def _create_client():
    api_key = get_gemini_api_key()
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is not configured in the backend service environment."
        )

    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError(
            "google-genai SDK is not installed. Run: pip install -U google-genai"
        ) from exc

    client = genai.Client(api_key=api_key)

    # Disable SDK retries; FinSage handles provider failover.
    client.interactions.sdk_configuration.retry_config = None

    return client

def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    return str(obj)


def _to_float(val: Any) -> float:
    try:
        return round(float(val or 0.0), 2)
    except (TypeError, ValueError):
        return 0.0


def _resolve_company_dates(
    db_service: Any,
    company_id: int,
    preset: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> Tuple[Dict[str, Any], date, date, str]:
    company = db_service.get_company(company_id)
    if not company:
        raise ValueError(f"Company {company_id} not found")

    df = parse_date_maybe(date_from) if date_from else None
    dt = parse_date_maybe(date_to) if date_to else None
    period = resolve_period(
        fin_year_start=parse_date_maybe(company.get("fin_year_start")),
        preset=preset or "this_year",
        date_from=df,
        date_to=dt,
        first_reporting_period_start=parse_date_maybe(company.get("first_reporting_period_start")),
        financial_year_end_month=company.get("financial_year_end_month"),
        financial_year_end_day=company.get("financial_year_end_day"),
    )
    return company, period["from"], period["to"], str(period.get("label") or "")


# ──────────────────────────────────────────────────────────────────────────────
# Read-only FinSage ledger tools (strictly scoped to authenticated company_id)
# ──────────────────────────────────────────────────────────────────────────────

def _tool_get_company_profile(db_service: Any, company_id: int, _args: Dict[str, Any]) -> Dict[str, Any]:
    company = db_service.get_company(company_id) or {}
    if not company:
        return {"error": f"Company {company_id} not found"}
    return {
        "company_id": int(company_id),
        "name": company.get("name") or "",
        "currency": company.get("currency") or "ZAR",
        "industry": company.get("industry") or "",
        "sub_industry": company.get("sub_industry") or "",
        "country": company.get("country") or "",
        "fin_year_start": str(company.get("fin_year_start") or ""),
        "financial_year_end_month": company.get("financial_year_end_month"),
        "financial_year_end_day": company.get("financial_year_end_day"),
        "inventory_mode": company.get("inventory_mode") or "",
        "vat_number": company.get("vat") or "",
    }


def _tool_get_profit_and_loss(db_service: Any, company_id: int, args: Dict[str, Any]) -> Dict[str, Any]:
    company, d_from, d_to, label = _resolve_company_dates(
        db_service,
        company_id,
        preset=args.get("preset"),
        date_from=args.get("date_from"),
        date_to=args.get("date_to"),
    )
    summary_rows = db_service.get_pnl_mini(company_id, d_from, d_to) or []

    tb_rows = db_service.get_trial_balance(company_id, d_from, d_to) or []
    revenue_accounts: List[Dict[str, Any]] = []
    expense_accounts: List[Dict[str, Any]] = []

    for r in tb_rows:
        cat = str(r.get("category") or "").lower()
        sec = str(r.get("section") or "").lower()
        dr = _to_float(r.get("debit_total"))
        cr = _to_float(r.get("credit_total"))
        net = round(cr - dr, 2)
        if abs(net) < 0.01:
            continue
        item = {
            "code": r.get("account") or r.get("code") or "",
            "name": r.get("name") or "",
            "category": r.get("category") or "",
            "amount": abs(net),
        }
        if "revenue" in cat or "income" in cat or "revenue" in sec:
            revenue_accounts.append(item)
        elif "expense" in cat or "cogs" in cat or "cost of sales" in cat or "operating" in sec:
            expense_accounts.append(item)

    revenue_accounts.sort(key=lambda x: x["amount"], reverse=True)
    expense_accounts.sort(key=lambda x: x["amount"], reverse=True)

    return {
        "currency": company.get("currency") or "ZAR",
        "period": {"from": d_from.isoformat(), "to": d_to.isoformat(), "label": label},
        "summary": summary_rows,
        "top_revenue_accounts": revenue_accounts[:10],
        "top_expense_accounts": expense_accounts[:12],
    }


def _tool_get_trial_balance_snapshot(db_service: Any, company_id: int, args: Dict[str, Any]) -> Dict[str, Any]:
    company = db_service.get_company(company_id) or {}
    as_of = parse_date_maybe(args.get("as_of")) or date.today()
    category_filter = str(args.get("category") or "all").strip().lower()
    search = str(args.get("search") or "").strip().lower()

    rows = db_service.get_trial_balance_with_meta(company_id, None, as_of) or []
    filtered: List[Dict[str, Any]] = []
    total_dr = 0.0
    total_cr = 0.0

    for r in rows:
        dr = _to_float(r.get("debit_total") if r.get("debit_total") is not None else r.get("debit"))
        cr = _to_float(r.get("credit_total") if r.get("credit_total") is not None else r.get("credit"))
        closing = _to_float(
            r.get("closing_balance") if r.get("closing_balance") is not None else (dr - cr)
        )
        total_dr += dr
        total_cr += cr

        if abs(closing) < 0.01 and abs(dr) < 0.01 and abs(cr) < 0.01:
            continue

        cat = str(r.get("category") or "")
        sec = str(r.get("section") or "")
        name = str(r.get("name") or "")
        code = str(r.get("account") or r.get("code") or "")

        if category_filter not in ("", "all"):
            hay_cat = f"{cat} {sec}".lower()
            if category_filter not in hay_cat:
                continue
        if search and search not in f"{code} {name} {cat}".lower():
            continue

        filtered.append({
            "code": code,
            "name": name,
            "section": sec,
            "category": cat,
            "debit_total": dr,
            "credit_total": cr,
            "closing_balance": closing,
        })

    filtered.sort(key=lambda x: abs(x["closing_balance"]), reverse=True)
    return {
        "currency": company.get("currency") or "ZAR",
        "as_of": as_of.isoformat(),
        "total_debits": round(total_dr, 2),
        "total_credits": round(total_cr, 2),
        "account_count_returned": min(len(filtered), 60),
        "total_non_zero_accounts": len(filtered),
        "accounts": filtered[:60],
    }


def _tool_get_cashflow_summary(db_service: Any, company_id: int, args: Dict[str, Any]) -> Dict[str, Any]:
    company, d_from, d_to, label = _resolve_company_dates(
        db_service,
        company_id,
        preset=args.get("preset"),
        date_from=args.get("date_from"),
        date_to=args.get("date_to"),
    )
    method = str(args.get("method") or "direct").strip().lower()
    if method not in ("direct", "indirect"):
        method = "direct"

    rows = db_service.get_cashflow_mini(
        company_id=company_id,
        date_from=d_from,
        date_to=d_to,
        method=method,
        compare="none",
    ) or []

    # Also summarize cash/bank balances from TB as at d_to
    tb_rows = db_service.get_trial_balance_with_meta(company_id, None, d_to) or []
    cash_accounts = []
    cash_total = 0.0
    for r in tb_rows:
        name = str(r.get("name") or "")
        cat = str(r.get("category") or "")
        code = str(r.get("account") or "")
        if "cash" in name.lower() or "bank" in name.lower() or "cash" in cat.lower():
            if "bank charges" in name.lower() or "bank fee" in name.lower():
                continue
            bal = _to_float(r.get("closing_balance"))
            if abs(bal) >= 0.01 or code.startswith("BS_CA_10"):
                cash_accounts.append({"code": code, "name": name, "balance": bal})
                cash_total += bal

    return {
        "currency": company.get("currency") or "ZAR",
        "period": {"from": d_from.isoformat(), "to": d_to.isoformat(), "label": label},
        "method": method,
        "cashflow_sections": rows,
        "cash_and_bank_total": round(cash_total, 2),
        "cash_and_bank_accounts": cash_accounts[:15],
    }


def _tool_get_ar_ap_aging(db_service: Any, company_id: int, args: Dict[str, Any]) -> Dict[str, Any]:
    company = db_service.get_company(company_id) or {}
    as_at = parse_date_maybe(args.get("as_at")) or date.today()

    ar_report = db_service.get_ar_aging_report(company_id, as_at=as_at) or {}
    ap_report = db_service.get_ap_aging_report(company_id, as_at=as_at) or {}

    try:
        ar_ctrl = db_service.get_ar_control_balance(company_id, as_of=as_at)
    except Exception:
        ar_ctrl = None
    try:
        ap_ctrl = db_service.get_ap_control_balance(company_id, as_of=as_at)
    except Exception:
        ap_ctrl = None

    ar_customers = sorted(
        ar_report.get("customers") or [],
        key=lambda c: _to_float((c.get("buckets") or {}).get("total")),
        reverse=True,
    )[:10]

    ap_vendors = sorted(
        ap_report.get("vendors") or [],
        key=lambda v: _to_float(v.get("total")),
        reverse=True,
    )[:10]

    return {
        "currency": company.get("currency") or "ZAR",
        "as_at": as_at.isoformat(),
        "accounts_receivable": {
            "totals_by_bucket": ar_report.get("totals") or {},
            "control_balance": ar_ctrl,
            "top_customers": [
                {
                    "customer_name": c.get("customer_name"),
                    "buckets": c.get("buckets"),
                    "open_invoice_count": len(c.get("invoices") or []),
                }
                for c in ar_customers
            ],
        },
        "accounts_payable": {
            "totals_by_bucket": ap_report.get("totals") or ap_report.get("grand") or {},
            "control_balance": ap_ctrl,
            "top_vendors": [
                {
                    "vendor_name": v.get("vendor_name"),
                    "total": v.get("total"),
                    "current": v.get("current"),
                    "1_30": v.get("1_30"),
                    "31_60": v.get("31_60"),
                    "61_90": v.get("61_90"),
                    "91_plus": v.get("91_plus"),
                    "open_bill_count": len(v.get("bills") or []),
                }
                for v in ap_vendors
            ],
        },
    }


def _tool_get_recent_journals(db_service: Any, company_id: int, args: Dict[str, Any]) -> Dict[str, Any]:
    company, d_from, d_to, label = _resolve_company_dates(
        db_service,
        company_id,
        preset=args.get("preset") or "this_month",
        date_from=args.get("date_from"),
        date_to=args.get("date_to"),
    )
    limit = max(1, min(int(args.get("limit") or 20), 40))

    journals = db_service.get_journals_with_lines_for_period(company_id, d_from, d_to) or []
    recent = list(reversed(journals))[:limit]

    condensed = []
    for j in recent:
        lines_out = []
        for ln in (j.get("lines") or [])[:12]:
            lines_out.append({
                "account": ln.get("account") or ln.get("account_code") or "",
                "name": ln.get("account_name") or ln.get("name") or "",
                "debit": _to_float(ln.get("debit")),
                "credit": _to_float(ln.get("credit")),
            })
        condensed.append({
            "id": j.get("id"),
            "date": str(j.get("date") or ""),
            "ref": j.get("ref") or "",
            "description": j.get("description") or "",
            "lines": lines_out,
        })

    return {
        "currency": company.get("currency") or "ZAR",
        "period": {"from": d_from.isoformat(), "to": d_to.isoformat(), "label": label},
        "total_journals_in_period": len(journals),
        "returned_count": len(condensed),
        "journals": condensed,
    }


_TOOL_HANDLERS = {
    "get_company_profile": _tool_get_company_profile,
    "get_profit_and_loss": _tool_get_profit_and_loss,
    "get_trial_balance_snapshot": _tool_get_trial_balance_snapshot,
    "get_cashflow_summary": _tool_get_cashflow_summary,
    "get_ar_ap_aging": _tool_get_ar_ap_aging,
    "get_recent_journals": _tool_get_recent_journals,
}

COPILOT_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "name": "get_company_profile",
        "description": "Get the active company's name, reporting currency, industry, country, and financial year settings.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "type": "function",
        "name": "get_profit_and_loss",
        "description": "Get the Profit & Loss summary and top revenue/expense accounts for a period.",
        "parameters": {
            "type": "object",
            "properties": {
                "preset": {
                    "type": "string",
                    "enum": [
                        "this_month",
                        "prev_month",
                        "this_quarter",
                        "prev_quarter",
                        "last_2_quarters",
                        "ytd",
                        "this_year",
                        "prev_year",
                    ],
                    "description": "Period preset relative to the company's financial year.",
                },
                "date_from": {
                    "type": "string",
                    "description": "Optional start date in YYYY-MM-DD format (overrides preset when paired with date_to).",
                },
                "date_to": {
                    "type": "string",
                    "description": "Optional end date in YYYY-MM-DD format (overrides preset when paired with date_from).",
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_trial_balance_snapshot",
        "description": "Get non-zero Trial Balance accounts and debit/credit totals as of a given date, optionally filtered by category or search term.",
        "parameters": {
            "type": "object",
            "properties": {
                "as_of": {
                    "type": "string",
                    "description": "As-of date in YYYY-MM-DD format. Defaults to today.",
                },
                "category": {
                    "type": "string",
                    "enum": ["all", "asset", "liability", "equity", "revenue", "expense"],
                    "description": "Filter accounts by financial statement category.",
                },
                "search": {
                    "type": "string",
                    "description": "Optional substring filter on account code or name (e.g. 'vat', 'bank', 'rent').",
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_cashflow_summary",
        "description": "Get operating, investing, and financing net cash flows for a period plus current cash & bank account balances.",
        "parameters": {
            "type": "object",
            "properties": {
                "preset": {
                    "type": "string",
                    "enum": [
                        "this_month",
                        "prev_month",
                        "this_quarter",
                        "prev_quarter",
                        "ytd",
                        "this_year",
                        "prev_year",
                    ],
                },
                "date_from": {"type": "string", "description": "Optional YYYY-MM-DD start date."},
                "date_to": {"type": "string", "description": "Optional YYYY-MM-DD end date."},
                "method": {
                    "type": "string",
                    "enum": ["direct", "indirect"],
                    "description": "Cash flow statement method.",
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_ar_ap_aging",
        "description": "Get Accounts Receivable (customer invoices) and Accounts Payable (supplier bills) aging buckets and top overdue balances.",
        "parameters": {
            "type": "object",
            "properties": {
                "as_at": {
                    "type": "string",
                    "description": "Aging cut-off date in YYYY-MM-DD format. Defaults to today.",
                }
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_recent_journals",
        "description": "Get recent posted General Ledger journals and their debit/credit lines for a period to explain transactions or anomalies.",
        "parameters": {
            "type": "object",
            "properties": {
                "preset": {
                    "type": "string",
                    "enum": [
                        "this_month",
                        "prev_month",
                        "this_quarter",
                        "ytd",
                        "this_year",
                    ],
                },
                "date_from": {"type": "string", "description": "Optional YYYY-MM-DD start date."},
                "date_to": {"type": "string", "description": "Optional YYYY-MM-DD end date."},
                "limit": {"type": "integer", "description": "Max journals to return (1-40, default 20)."},
            },
            "required": [],
        },
    },
]


def _execute_tool(db_service: Any, company_id: int, name: str, raw_args: Any) -> Dict[str, Any]:
    handler = _TOOL_HANDLERS.get(name)
    if not handler:
        return {"error": f"Unknown tool: {name}"}
    args: Dict[str, Any] = {}
    if isinstance(raw_args, dict):
        args = raw_args
    elif isinstance(raw_args, str) and raw_args.strip():
        try:
            args = json.loads(raw_args)
        except json.JSONDecodeError:
            args = {}
    try:
        return handler(db_service, int(company_id), args)
    except Exception as exc:
        return {"error": f"Tool execution failed: {exc}"}


def _build_user_input(
    message: str,
    screen_context: Optional[str] = None,
    attachment: Optional[Dict[str, Any]] = None,
) -> Any:
    prompt_text = message.strip()
    if screen_context:
        prompt_text = f"[Active FinSage Screen: {screen_context.strip()}]\n{prompt_text}"

    if not attachment:
        return prompt_text

    mime = str(attachment.get("mime_type") or "").strip().lower()
    if mime == "image/jpg":
        mime = "image/jpeg"
    data_b64 = str(attachment.get("data_base64") or "").strip()
    if not data_b64:
        return prompt_text

    if mime not in ALLOWED_ATTACHMENT_MIMES:
        raise ValueError(f"Unsupported attachment type: {mime}")

    raw_bytes = base64.b64decode(data_b64, validate=True)
    if len(raw_bytes) > MAX_ATTACHMENT_BYTES:
        raise ValueError("Attachment exceeds 10 MB limit")

    block_type = "document" if mime == "application/pdf" else "image"
    return [
        {"type": "text", "text": prompt_text},
        {"type": block_type, "data": data_b64, "mime_type": mime},
    ]


def _usage_to_dict(usage: Any) -> Optional[Dict[str, int]]:
    if not usage:
        return None
    out: Dict[str, int] = {}
    for key in ("total_input_tokens", "total_output_tokens", "total_tokens"):
        val = getattr(usage, key, None)
        if val is not None:
            out[key] = int(val)
    return out or None


def run_copilot_chat(
    db_service: Any,
    company_id: int,
    message: str,
    *,
    previous_interaction_id: Optional[str] = None,
    screen_context: Optional[str] = None,
    attachment: Optional[Dict[str, Any]] = None,
    conversation_history: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Provider-neutral chat with company-scoped tools and automatic failover."""

    providers = _provider_order(attachment)
    errors = []

    for provider_info in providers:
        provider = provider_info["name"]

        try:
            if provider in ("nvidia", "groq"):
                return _run_openai_chat(
                    provider,
                    db_service,
                    company_id,
                    message,
                    screen_context=screen_context,
                    attachment=attachment,
                    conversation_history=conversation_history,
                )

            # Gemini retains its Interactions API and native PDF support.
            client = _create_client()
            current_input = _build_user_input(
                message, screen_context, attachment
            )
            prev_id = previous_interaction_id or None
            tool_trace = []
            interaction = None
            successful_model = get_gemini_model()

            for _ in range(MAX_TOOL_ROUNDS):
                kwargs = {
                    "input": current_input,
                    "system_instruction": _COPILOT_SYSTEM_PROMPT,
                    "tools": COPILOT_TOOLS,
                }
                if prev_id:
                    kwargs["previous_interaction_id"] = prev_id

                interaction, successful_model = (
                    _create_interaction_with_fallback(client, kwargs)
                )
                prev_id = interaction.id

                function_steps = [
                    step for step in (getattr(interaction, "steps", None) or [])
                    if getattr(step, "type", None) == "function_call"
                ]

                if not function_steps:
                    break

                results_payload = []

                for call in function_steps:
                    name = call.name
                    result = _execute_tool(
                        db_service,
                        company_id,
                        name,
                        getattr(call, "arguments", None),
                    )

                    tool_trace.append({
                        "name": name,
                        "label": _TOOL_LABELS.get(name, name),
                        "ok": "error" not in result,
                    })

                    results_payload.append({
                        "type": "function_result",
                        "name": name,
                        "call_id": call.id,
                        "result": {
                            "content": [{
                                "type": "text",
                                "text": json.dumps(
                                    result, default=_json_default
                                ),
                            }]
                        },
                    })

                current_input = results_payload

            return {
                "ok": True,
                "reply": (
                    getattr(interaction, "output_text", None) or ""
                ).strip(),
                "interaction_id": getattr(interaction, "id", None),
                "provider": "gemini",
                "model": successful_model,
                "tools_used": tool_trace,
                "usage": _usage_to_dict(
                    getattr(interaction, "usage", None)
                ),
            }

        except Exception as exc:
            errors.append(f"{provider}: {str(exc)[:250]}")

            # Authentication, permissions and invalid requests must not
            # silently switch to another provider.
            if not _is_retryable_model_error(exc):
                logger.exception(
                    "Copilot provider request failed: provider=%s",
                    provider,
                )
                raise

            logger.warning(
                "Copilot provider temporarily unavailable; "
                "trying next provider: provider=%s status=%s",
                provider,
                _get_error_status(exc),
            )

    raise RuntimeError(
        "All configured AI providers are temporarily unavailable. "
        + " | ".join(errors)
    )

def _stream_openai_chat(
    provider: str,
    db_service: Any,
    company_id: int,
    message: str,
    *,
    screen_context=None,
    attachment=None,
    conversation_history=None,
):
    messages = _openai_messages(
        message,
        screen_context,
        attachment,
        conversation_history,
    )

    last_usage = None

    for _ in range(MAX_TOOL_ROUNDS):
        response = _openai_request(
            provider,
            _provider_model(provider),
            messages,
            stream=True,
        )

        content_parts = []
        tool_calls = {}
        stream_error = None

        try:
            for raw_line in response.iter_lines(decode_unicode=False):
                if not raw_line:
                    continue

                if isinstance(raw_line, bytes):
                    raw_line = raw_line.decode("utf-8", errors="replace")

                if not raw_line.startswith("data:"):
                    continue

                payload = raw_line[5:].strip()
                if payload == "[DONE]":
                    break

                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue

                if chunk.get("usage"):
                    last_usage = _openai_usage(chunk) or last_usage

                choices = chunk.get("choices") or []
                if not choices:
                    continue

                delta = choices[0].get("delta") or {}

                text_delta = delta.get("content")
                if isinstance(text_delta, str) and text_delta:
                    content_parts.append(text_delta)
                    yield {"type": "delta", "text": text_delta}

                for call in delta.get("tool_calls") or []:
                    index = call.get("index", 0)
                    current = tool_calls.setdefault(index, {
                        "id": "",
                        "name": "",
                        "arguments": "",
                    })

                    if call.get("id"):
                        current["id"] = call["id"]

                    function = call.get("function") or {}
                    current["name"] += function.get("name") or ""
                    current["arguments"] += function.get("arguments") or ""

        except Exception as exc:
            stream_error = exc
        finally:
            response.close()

        if stream_error:
            raise stream_error

        if not tool_calls:
            yield {
                "type": "done",
                "interaction_id": None,
                "provider": provider,
                "model": _provider_model(provider),
                "usage": last_usage,
            }
            return

        assistant_message = {
            "role": "assistant",
            "content": "".join(content_parts) or None,
            "tool_calls": [
                {
                    "id": item["id"],
                    "type": "function",
                    "function": {
                        "name": item["name"],
                        "arguments": item["arguments"] or "{}",
                    },
                }
                for _, item in sorted(tool_calls.items())
            ],
        }
        messages.append(assistant_message)

        for _, call in sorted(tool_calls.items()):
            name = call["name"]

            try:
                arguments = json.loads(call["arguments"] or "{}")
            except json.JSONDecodeError:
                arguments = {}

            yield {
                "type": "tool_call",
                "name": name,
                "label": _TOOL_LABELS.get(name, name),
            }

            result = _execute_tool(
                db_service,
                company_id,
                name,
                arguments,
            )

            yield {
                "type": "tool_result",
                "name": name,
                "ok": "error" not in result,
            }

            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(result, default=_json_default),
            })

    yield {
        "type": "error",
        "error": "Maximum AI tool-call rounds exceeded.",
    }

def stream_copilot_chat(
    db_service: Any,
    company_id: int,
    message: str,
    *,
    previous_interaction_id: Optional[str] = None,
    screen_context: Optional[str] = None,
    attachment: Optional[Dict[str, Any]] = None,
    conversation_history: Optional[List[Dict[str, Any]]] = None,
) -> Generator[Dict[str, Any], None, None]:

    providers = _provider_order(attachment)
    errors = []

    for provider_info in providers:
        provider = provider_info["name"]
        text_started = False

        try:
            if provider in ("nvidia", "groq"):
                for event in _stream_openai_chat(
                    provider,
                    db_service,
                    company_id,
                    message,
                    screen_context=screen_context,
                    attachment=attachment,
                    conversation_history=conversation_history,
                ):
                    if event.get("type") == "delta":
                        text_started = True
                    yield event
                return

            # Gemini: retain its native Interactions API streaming path.
            client = _create_client()
            current_input = _build_user_input(
                message, screen_context, attachment
            )
            prev_id = previous_interaction_id or None
            last_usage = None
            successful_model = get_gemini_model()

            for _ in range(MAX_TOOL_ROUNDS):
                calls_by_index = {}
                call_order = []
                turn_id = None
                completed = False
                stream_error = None

                models = get_gemini_models()
                if successful_model in models:
                    models = [
                        successful_model,
                        *[m for m in models if m != successful_model],
                    ]

                for model_index, model in enumerate(models):
                    calls_by_index = {}
                    call_order = []
                    turn_id = None
                    completed = False
                    stream_error = None
                    text_started = False

                    kwargs = {
                        "model": model,
                        "input": current_input,
                        "system_instruction": _COPILOT_SYSTEM_PROMPT,
                        "tools": COPILOT_TOOLS,
                        "stream": True,
                    }
                    if prev_id:
                        kwargs["previous_interaction_id"] = prev_id

                    try:
                        stream = client.interactions.create(**kwargs)

                        for event in stream:
                            event_type = getattr(event, "event_type", "")

                            if event_type == "interaction.created":
                                interaction = getattr(event, "interaction", None)
                                turn_id = (
                                    getattr(interaction, "id", None) or turn_id
                                )
                                if turn_id:
                                    yield {
                                        "type": "meta",
                                        "interaction_id": turn_id,
                                        "provider": "gemini",
                                        "model": model,
                                    }

                            elif event_type == "step.start":
                                step = getattr(event, "step", None)
                                if step and getattr(step, "type", None) == "function_call":
                                    index = int(
                                        getattr(event, "index", len(call_order)) or 0
                                    )
                                    calls_by_index[index] = {
                                        "id": getattr(step, "id", ""),
                                        "name": getattr(step, "name", ""),
                                        "args_raw": "",
                                        "args_obj": getattr(step, "arguments", None),
                                    }
                                    call_order.append(index)

                            elif event_type == "step.delta":
                                delta = getattr(event, "delta", None)
                                if not delta:
                                    continue

                                delta_type = getattr(delta, "type", "")
                                if delta_type == "text":
                                    value = getattr(delta, "text", "") or ""
                                    if value:
                                        text_started = True
                                        yield {"type": "delta", "text": value}

                                elif delta_type == "arguments_delta":
                                    index = int(getattr(event, "index", 0) or 0)
                                    if index in calls_by_index:
                                        calls_by_index[index]["args_raw"] += (
                                            getattr(delta, "arguments", "") or ""
                                        )

                            elif event_type == "interaction.completed":
                                interaction = getattr(event, "interaction", None)
                                if interaction:
                                    turn_id = (
                                        getattr(interaction, "id", None) or turn_id
                                    )
                                    last_usage = (
                                        _usage_to_dict(
                                            getattr(interaction, "usage", None)
                                        ) or last_usage
                                    )
                                completed = True

                            elif event_type == "error":
                                error_obj = getattr(event, "error", None)
                                error_code = (
                                    getattr(error_obj, "code", None)
                                    or "unknown_error"
                                )
                                error_message = (
                                    getattr(error_obj, "message", None)
                                    or "Gemini stream error"
                                )
                                stream_error = RuntimeError(
                                    f"{error_code}: {error_message}"
                                )
                                try:
                                    stream_error.status_code = int(error_code)
                                except (TypeError, ValueError):
                                    pass
                                break

                        if completed and stream_error is None:
                            successful_model = model
                            break

                        if stream_error is None:
                            stream_error = RuntimeError(
                                "Gemini stream ended before completion."
                            )

                    except Exception as exc:
                        stream_error = exc

                    if text_started:
                        yield {
                            "type": "error",
                            "error": (
                                "The AI connection was interrupted after the "
                                "response started. Please send the message again."
                            ),
                        }
                        return

                    if not _is_retryable_model_error(stream_error):
                        raise stream_error

                    if model_index == len(models) - 1:
                        raise stream_error

                if not completed:
                    raise RuntimeError("Gemini response was not completed.")

                if not call_order:
                    yield {
                        "type": "done",
                        "interaction_id": turn_id or prev_id,
                        "provider": "gemini",
                        "model": successful_model,
                        "usage": last_usage,
                    }
                    return

                prev_id = turn_id or prev_id
                results = []

                for index in call_order:
                    call = calls_by_index[index]
                    name = call["name"]
                    raw_args = (
                        call["args_raw"]
                        if call["args_raw"].strip()
                        else call["args_obj"]
                    )

                    yield {
                        "type": "tool_call",
                        "name": name,
                        "label": _TOOL_LABELS.get(name, name),
                    }

                    result = _execute_tool(
                        db_service, company_id, name, raw_args
                    )

                    yield {
                        "type": "tool_result",
                        "name": name,
                        "ok": "error" not in result,
                    }

                    results.append({
                        "type": "function_result",
                        "name": name,
                        "call_id": call["id"],
                        "result": {
                            "content": [{
                                "type": "text",
                                "text": json.dumps(
                                    result, default=_json_default
                                ),
                            }]
                        },
                    })

                current_input = results

            yield {
                "type": "error",
                "error": "Maximum AI tool-call rounds exceeded.",
            }
            return

        except Exception as exc:
            errors.append(
                f"{provider}: {type(exc).__name__}: {str(exc)[:500]}"
            )

            logger.exception(
                "Copilot streaming provider failed: "
                "provider=%s, text_started=%s, error_type=%s, error=%s",
                provider,
                text_started,
                type(exc).__name__,
                str(exc)[:500],
            )

            if text_started:
                yield {
                    "type": "error",
                    "error": (
                        "The AI connection was interrupted after the "
                        "response started. Please send the message again."
                    ),
                }
                return

            if not _is_retryable_model_error(exc):
                yield {
                    "type": "error",
                    "error": (
                        f"AI provider {provider} failed: "
                        f"{type(exc).__name__}: {str(exc)[:300]}"
                    ),
                }
                return

            logger.warning(
                "Streaming provider failed before text; trying fallback: "
                "provider=%s, error=%s",
                provider,
                str(exc)[:300],
            )

    yield {
        "type": "error",
        "error": (
            "All configured AI providers are temporarily unavailable. "
            + " | ".join(errors)
        ),
    }
# ──────────────────────────────────────────────────────────────────────────────
# Structured Executive Financial Brief
# ──────────────────────────────────────────────────────────────────────────────

_EXECUTIVE_BRIEF_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "health_status": {"type": "string", "enum": ["strong", "watch", "attention_needed"]},
        "key_metrics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "value": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["label", "value", "note"],
            },
        },
        "risks_and_anomalies": {
            "type": "array",
            "items": {"type": "string"},
        },
        "recommended_actions": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": [
        "headline",
        "health_status",
        "key_metrics",
        "risks_and_anomalies",
        "recommended_actions",
    ],
}


def generate_executive_brief(
    db_service: Any,
    company_id: int,
    preset: str = "ytd",
) -> Dict[str, Any]:
    """Generate a structured CFO brief using the configured provider chain."""

    profile = _tool_get_company_profile(db_service, company_id, {})
    pnl = _tool_get_profit_and_loss(
        db_service, company_id, {"preset": preset}
    )
    cash = _tool_get_cashflow_summary(
        db_service, company_id, {"preset": preset}
    )
    aging = _tool_get_ar_ap_aging(db_service, company_id, {})

    snapshot = {
        "profile": profile,
        "pnl": pnl,
        "cashflow": cash,
        "ar_ap_aging": aging,
    }

    prompt = (
        "Analyze this live company financial snapshot and produce a concise, "
        "factual CFO executive brief. Use ONLY the numbers provided. "
        "Format currency values using the company's reporting currency. "
        "Provide 3 to 5 key_metrics, 2 to 4 risks_and_anomalies, and "
        "2 to 4 concrete recommended_actions.\n\n"
        f"Snapshot JSON:\n{json.dumps(snapshot, default=_json_default)}"
    )

    errors = []

    for provider_info in _provider_order():
        provider = provider_info["name"]

        try:
            if provider == "gemini":
                client = _create_client()
                interaction, model = _create_interaction_with_fallback(
                    client,
                    {
                        "input": prompt,
                        "system_instruction": (
                            "You are a precise CFO analyst. "
                            "Return only valid JSON matching the requested schema."
                        ),
                        "response_format": {
                            "type": "text",
                            "mime_type": "application/json",
                            "schema": _EXECUTIVE_BRIEF_SCHEMA,
                        },
                        "store": False,
                    },
                )

                raw_text = (
                    getattr(interaction, "output_text", None) or "{}"
                ).strip()
                usage = _usage_to_dict(
                    getattr(interaction, "usage", None)
                )

            else:
                messages = [
                    {
                        "role": "system",
                        "content": (
                            "You are a precise CFO analyst. "
                            "Return only valid JSON matching this schema: "
                            + json.dumps(_EXECUTIVE_BRIEF_SCHEMA)
                        ),
                    },
                    {"role": "user", "content": prompt},
                ]

                response = _openai_request(
                    provider,
                    provider_info["model"],
                    messages,
                    use_tools=False,
                )
                data = response.json()
                choices = data.get("choices") or []

                if not choices:
                    raise RuntimeError(
                        f"{provider} returned no Executive Brief response."
                    )

                raw_text = (
                    choices[0].get("message", {}).get("content") or "{}"
                ).strip()
                usage = _openai_usage(data)
                model = provider_info["model"]

            # Tolerate providers that wrap JSON in Markdown fences.
            if raw_text.startswith("```"):
                raw_text = raw_text.strip("`")
                if raw_text.lower().startswith("json"):
                    raw_text = raw_text[4:].strip()

            brief = json.loads(raw_text)

            return {
                "ok": True,
                "preset": preset,
                "period": pnl.get("period"),
                "currency": profile.get("currency") or "ZAR",
                "provider": provider,
                "model": model,
                "brief": brief,
                "usage": usage,
            }

        except Exception as exc:
            errors.append(f"{provider}: {str(exc)[:250]}")

            if not _is_retryable_model_error(exc):
                logger.exception(
                    "Executive Brief provider failed: %s", provider
                )
                raise

            logger.warning(
                "Executive Brief provider unavailable; trying fallback: %s",
                provider,
            )

    raise RuntimeError(
        "All configured AI providers are temporarily unavailable. "
        + " | ".join(errors)
    )