"""Supporting-schedule → analytics dataset bridges (Mode B uploads).

The snapshot dataset carries parsed supporting schedules (asset register,
loan amortisation, payroll, …) under ``dataset["schedules"]`` as chunks of
``{document_id, file_name, category, sheet, kind, schedule, rows}``. These
helpers turn the generic chunks into the typed populations the analytical
tests consume:

* ``assets_from_dataset``  → the fixed-asset register as the asset shape the
  integrated module feeds FA-01 (so an UPLOADED register satisfies the
  "no asset register exists" check instead of triggering it);
* ``register_totals``      → register gross / depreciable (excl. land) cost
  and the register's depreciation charge for the relationship engine's
  plausibility bands (admin-only TB depreciation lines understate the true
  charge when site/plant depreciation is embedded in cost of sales);
* ``loan_schedule_summary`` → per-loan-account amortisation totals plus the
  schedule's own summary block (interest charged, capital repaid, installments,
  closing balances, current/non-current split) for the LOAN-01 tie-out;
* ``current_borrowings_from_dataset`` → the current portion of borrowings for
  the liquidity side (F4): the draft SoFP's own "Borrowings - current portion"
  line first (it also carries accrued interest and other current financing the
  amortisation principal split omits), falling back to the schedule's
  summary_block current_portion.

All extraction is defensive: any missing column yields None and the caller
decides the information status. No arithmetic here beyond simple sums.
"""
from typing import Optional
import re


def schedule_chunks(dataset: dict, kind_substr: Optional[str] = None) -> list:
    """Schedule chunks carried in the Mode B dataset, optionally filtered by
    kind substring (e.g. "loan", "asset")."""
    chunks = []
    for _role, chs in ((dataset or {}).get("schedules") or {}).items():
        for ch in (chs or []):
            if not isinstance(ch, dict):
                continue
            if kind_substr is None or kind_substr in str(ch.get("kind") or "").lower():
                chunks.append(ch)
    return chunks


def _row_num(row: dict, *needles: str, exclude: tuple = ()) -> Optional[float]:
    """First numeric cell whose (lower-cased) header contains all needles."""
    for k, v in (row or {}).items():
        kl = str(k).lower()
        if all(n in kl for n in needles) and not any(x in kl for x in exclude):
            if isinstance(v, (int, float)):
                return float(v)
    return None


def _row_text(row: dict, *needles: str) -> str:
    for k, v in (row or {}).items():
        kl = str(k).lower()
        if all(n in kl for n in needles):
            return str(v or "").strip()
    return ""


def _is_land(asset: dict) -> bool:
    # the asset NAME decides ("Land — Ha Thetsane industrial erf" vs
    # "Workshop, offices & stores buildings") — the CLASS column of a mixed
    # register ("Land & buildings") would wrongly exclude depreciable buildings
    name = str(asset.get("asset_name") or "").lower()
    return bool(re.search(r"\bland\b", name)) and "building" not in name


def assets_from_dataset(dataset: dict) -> list:
    """Fixed-asset register rows → integrated-module asset shape.

    Recognises register documents by schedule kind ("asset_register") or sheet
    name; rows without a cost are skipped (title/total rows). Disposal details
    mark the asset disposed (excluded from the active register cost)."""
    assets: list = []
    
    for ch in schedule_chunks(dataset, "asset"):
        sched = ch.get("schedule") or {}
        for r in (sched.get("rows") or []):
            # asset rows carry a short asset code ("FA-001"); the register's
            # own roll-forward/allocation blocks underneath the table put
            # multi-word labels ("Cost at 31 Dec 2026", "Carrying amount…")
            # in the same column — reject anything with whitespace or that
            # is not a compact code so the register cost tie-out stays clean
            code = (_row_text(r, "asset code") or _row_text(r, "code")).strip()
            if not code or re.search(r"\s", code) or not re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9]*(-[A-Za-z0-9]+)*", code):
                continue
            cost = _row_num(r, "cost", exclude=("nbv", "accum"))
            if cost is None or cost <= 0:
                continue
            desc = _row_text(r, "description") or _row_text(r, "asset name")
            disposal = _row_text(r, "disposal")
            disposed = bool(disposal) and disposal.lower() not in ("-", "none", "nil", "n/a")
            assets.append({
                "asset_code": code,
                "asset_name": desc,
                "class": _row_text(r, "class"),
                "cost": cost,
                "depreciation_charge": _row_num(r, "charge"),
                "status": "disposed" if disposed else "active",
                "disposal_details": disposal,
                "source": "document_register",
            })
    return assets


def register_totals(dataset: dict) -> Optional[dict]:
    """Register aggregate for FA-01 / REL context; None when no register.

    ``depreciable_cost`` excludes land (not depreciated) so plausibility bands
    (depreciation %, repairs %) are measured against the asset base that
    actually carries the charges."""
    assets = assets_from_dataset(dataset)
    if not assets:
        return None
    active = [a for a in assets if a.get("status") != "disposed"]
    gross = round(sum(float(a["cost"]) for a in active), 2)
    depreciable = round(sum(float(a["cost"]) for a in active if not _is_land(a)), 2)
    # the year's depreciation CHARGE includes assets disposed during the year
    # (charged to the disposal date) — matching the draft PPE note total
    dep = round(sum(float(a.get("depreciation_charge") or 0.0) for a in assets), 2)
    return {
        "gross_cost": gross,
        "depreciable_cost": depreciable,
        "depreciation_charge": dep,
        "active_assets": len(active),
        "disposed_assets": len(assets) - len(active),
        "assets": assets,
        "source": "document_register",
    }


def loan_schedule_summary(dataset: dict) -> Optional[dict]:
    """Amortisation schedule → typed totals for the LOAN-01 tie-out.

    Sections are consecutive runs of monthly rows (a month number that does
    not increase opens a new section — one TB account can finance several
    schedules). Summary-block rows (label in the first column, amount in an
    adjacent numeric column) are picked up by label keyword. None when the
    dataset carries no loan schedule."""
    chunks = schedule_chunks(dataset, "loan")
    if not chunks:
        return None
    sections: list = []
    summary_block: dict = {}
    foot_errors: list = []
    for ch in chunks:
        sched = ch.get("schedule") or {}
        # the schedule's own summary/total block: parse_schedule_rows routes
        # "Total …" rows into `totals` keyed "<label> — <column>"; the summary
        # rows without a Total prefix (borrowings, current/non-current split)
        # stay in `rows`
        
        for tk, tv in (sched.get("totals") or {}).items():
            if not isinstance(tv, (int, float)):
                continue
            label, _sep, _col = str(tk).partition(" — ")
            tl = str(tk).lower()
            # skip per-section TOTAL rows ("TOTAL 2026") — they repeat per
            # section and the last one would clobber the document's own
            # summary block; section totals are recomputed from monthly rows
            if re.fullmatch(r"total\s*\d{0,4}", label.strip().lower()):
                continue
            if "interest" in tl and "charged" in tl:
                summary_block.setdefault("interest_total", tv)
            elif "capital repaid" in tl:
                summary_block.setdefault("capital_total", tv)
            elif "installment" in tl or "instalment" in tl:
                summary_block.setdefault("installments_total", tv)
        current: Optional[dict] = None
        prev_month_no: Optional[int] = None
        for r in (sched.get("rows") or []):
            month = str(r.get("month") or r.get("period") or "").strip()
            first4 = month[:2]
            is_monthly = len(month) >= 5 and first4.isdigit() and "-" in month
            # summary block rows: label in the first column, one numeric amount
            # anywhere in the row (column position varies between workbooks)
            label_lower = month.lower()
            amount = next((float(v) for k, v in (r or {}).items()
                           if isinstance(v, (int, float))), None) \
                if not is_monthly else None
            if not is_monthly and amount is not None:
                if "interest" in label_lower and "charged" in label_lower:
                    summary_block.setdefault("interest_total", amount)
                elif "capital repaid" in label_lower:
                    summary_block.setdefault("capital_total", amount)
                elif "installment" in label_lower or "instalment" in label_lower:
                    summary_block.setdefault("installments_total", amount)
                elif "borrowings at" in label_lower or "total borrowings" in label_lower:
                    summary_block.setdefault("borrowings_total", amount)
                elif "non-current portion" in label_lower:
                    summary_block.setdefault("non_current_portion", amount)
                elif "current portion" in label_lower:
                    summary_block.setdefault("current_portion", amount)
                continue
            if not is_monthly:
                continue
            month_no = int(first4)
            ref = str(r.get("reference") or "")
            account_ref = ref.rsplit("-", 1)[0] if "-" in ref else ref
            if current is None or (prev_month_no is not None and month_no <= prev_month_no) \
                    or current["account_ref"] != account_ref:
                current = {"account_ref": account_ref, "months": []}
                sections.append(current)
            current["months"].append(r)
            prev_month_no = month_no
        # per-section aggregation
    for sec in sections:
        rows = sec["months"]
        closing = _row_num(rows[-1], "closing")
        opening = _row_num(rows[0], "opening")
        drawdowns = round(sum(_row_num(r, "drawdown") or 0.0 for r in rows), 2)
        interest = round(sum(_row_num(r, "interest") or 0.0 for r in rows), 2)
        capital = round(sum(_row_num(r, "capital") or 0.0 for r in rows), 2)
        installments = round(sum(_row_num(r, "installment") or _row_num(r, "instalment")
                                 or 0.0 for r in rows), 2)
        sec.update({"opening": opening, "closing": closing, "drawdowns": drawdowns,
                    "interest": interest, "capital_repaid": capital,
                    "installments": installments, "months": len(rows)})
        # schedule foot: closing = opening + drawdowns − capital repaid;
        # capital repaid = installments − interest (amortisation identities)
        if closing is not None and opening is not None:
            exp_close = round(opening + drawdowns - capital, 2)
            if abs(exp_close - closing) > 0.02:
                foot_errors.append(
                    f"{sec['account_ref']}: closing {closing:,.2f} ≠ opening + "
                    f"drawdowns − capital ({exp_close:,.2f})")
        if capital is not None and installments and interest is not None:
            exp_cap = round(installments - interest, 2)
            if abs(exp_cap - capital) > 0.02:
                foot_errors.append(
                    f"{sec['account_ref']}: capital repaid {capital:,.2f} ≠ "
                    f"installments − interest ({exp_cap:,.2f})")
    if not sections and not summary_block:
        return None
    closings = round(sum(s["closing"] or 0.0 for s in sections if s["closing"]), 2)
    return {
        "sections": sections,
        "closing_total": closings,
        "summary_block": summary_block,
        "foot_errors": foot_errors,
        "interest_total": summary_block.get("interest_total")
        or round(sum(s["interest"] or 0.0 for s in sections), 2),
        "capital_total": summary_block.get("capital_total")
        or round(sum(s["capital_repaid"] or 0.0 for s in sections), 2),
        "installments_total": summary_block.get("installments_total")
        or round(sum(s["installments"] or 0.0 for s in sections), 2),
        "current_portion": summary_block.get("current_portion"),
        "non_current_portion": summary_block.get("non_current_portion"),
        "borrowings_total": summary_block.get("borrowings_total"),
        "source_documents": sorted({str(ch.get("file_name")) for ch in chunks}),
    }


# ---------------------------------------------------------------------------
# F4: current portion of borrowings for the liquidity side
# ---------------------------------------------------------------------------
_CURRENT_BORROWINGS_RE = re.compile(
    r"borrowings?\s*[-\u2013\u2014:]\s*current|current\s+portion\s+of\s+"
    r"borrow|borrowings?\s*\(\s*current|current\s+borrowings", re.I)


def current_borrowings_from_dataset(dataset: dict) -> Optional[float]:
    """Current portion of borrowings to present inside current_liabilities (F4).

    On the trial balance the whole loans class is credit-normalised, but the
    draft SoFP presents the current portion as a CURRENT liability. Omitting
    it overstated working capital (Apex FY2026: 6,046,106.30 vs the draft's
    2,345,443.71).

    Source order:
      1. the draft SoFP line "Borrowings - current portion (note 12)" — the
         client's own presentation, which also carries accrued interest and
         other current financing the amortisation principal split omits
         (Apex FY2026: 3,700,662.59 vs schedule principal 3,279,903.27);
      2. the loan amortisation schedule summary_block current_portion.

    None when neither source is present (e.g. integrated mode without a
    schedule) — the caller then keeps the pre-F4 behaviour.
    """
    for st in (dataset or {}).get("draft_statements") or []:
        if (st or {}).get("role") != "draft_financial_position":
            continue
        for it in (st.get("items") or []):
            if not isinstance(it, dict):
                continue
            if _CURRENT_BORROWINGS_RE.search(str(it.get("label") or "")):
                v = (it.get("values") or {}).get("current")
                if v is not None:
                    try:
                        return abs(float(v))
                    except (TypeError, ValueError):
                        pass
    try:
        ls = loan_schedule_summary(dataset) or {}
        cp = (ls.get("summary_block") or {}).get("current_portion")
        if cp is not None:
            return abs(float(cp))
    except Exception:
        pass
    return None
