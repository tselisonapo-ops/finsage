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
  closing balances, current/non-current split) for the LOAN-01 tie-out.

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


def _first_text(row: dict, *alternatives: str) -> str:
    """First non-empty value whose header contains ANY of the alternatives
    (OR semantics — _row_text's needles are AND)."""
    for alt in alternatives:
        v = _row_text(row, alt)
        if v:
            return v
    return ""


def _first_num(row: dict, *alternatives: str) -> Optional[float]:
    """_first_text for numeric columns (OR semantics)."""
    for alt in alternatives:
        v = _row_num(row, alt)
        if v is not None:
            return v
    return None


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
            # section-aware parsing keys the summary/split block under its own
            # section header ("Summary | Amount (M)" → {"summary": label,
            # "amount (m)": value}); accept those key names so the
            # borrowings / current / non-current split still resolves
            month = str(r.get("month") or r.get("period") or r.get("label")
                        or r.get("item") or r.get("summary") or "").strip()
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


def current_borrowings_from_dataset(dataset: dict) -> Optional[float]:
    """Current portion of borrowings for the F4 liquidity wiring.

    The TB loans class is credit-normalised and presented as NON-current, but
    the draft SoFP carries the current portion inside current liabilities. Read
    it from the draft statements first ("Current portion of …" borrowing /
    loan / lease lines), falling back to the loan amortisation schedule's own
    current/non-current split. None when neither source carries it — the caller
    decides the information status (never fabricates)."""
    # 1) draft statements: sum every current-portion borrowing-ish line
    # (FIX 2026-12-23, engagement 23 run #36: draft_statements arrives as a
    # LIST of {role, current_year, prior_year, items} entries from the snapshot
    # assembly — iterating .items() on it raised AttributeError and errored
    # GC-01 ('list' object has no attribute 'items'). Both storage shapes are
    # accepted via _iter_draft_statements.)
    total = 0.0
    found = False
    for _role, st in _iter_draft_statements(dataset or {}):
        if not isinstance(st, dict):
            continue
        cy = st.get("current_year")
        for it in st.get("items") or []:
            label = str((it or {}).get("label") or "").lower()
            # (?<!non-) so "Borrowings — NON-CURRENT portion (note 12)" is not
            # mistaken for the current portion (FIX 2026-12-23: the bare
            # substring matched inside "non-current portion" and inflated
            # current liabilities by the whole borrowings class)
            if not re.search(r"(?<!non-)current\s+portion", label) or not re.search(
                    r"borrow|loan|debt|lease liab", label):
                continue
            vals = (it or {}).get("values") or {}
            for key in (cy, str(cy) if cy is not None else None, "current"):
                v = vals.get(key) if key is not None else None
                if isinstance(v, (int, float)):
                    total += abs(float(v))
                    found = True
                    break
    if found:
        return round(total, 2)
    # 2) the loan amortisation schedule's own current/non-current split
    ls = loan_schedule_summary(dataset) or {}
    cp = (ls.get("summary_block") or {}).get("current_portion")
    if isinstance(cp, (int, float)):
        return round(abs(float(cp)), 2)
    return None


# ═════════════════════════════════════════════════════════════════════════════
# Prior-period comparatives (Mode B) — FIX 2026-12-23, engagement 23 run #36
# ═════════════════════════════════════════════════════════════════════════════
# The engine's comparative tests (REV-01/02, EXP-01/02/03, EQ-02, MY-01, the
# horizontal analysis and every prior-aware module test) only run when the
# dataset carries ``prior_trial_balances`` — and the external-mode loader
# hardcoded it to {}. Both sources needed to fix that already exist:
#
#   1. the year-aware TB parser stores each account's prior-year signed
#      balance (row["prior_balances"]["<year>"]) for 'FY2026 | FY2025' TB
#      sheets — _aggregate_tb now carries it through the snapshot;
#   2. the draft AFS comparatives (draft_statements items with a prior-year
#      value) which preliminary analytics already reads.
#
# These bridges turn them into TB-shaped rows (signed balance → debit/credit)
# so analytics.ratios.classify_tb's debit/credit-normal net convention works
# unchanged. No figures are invented: every value traces to a parsed document.


def _period_key(year_token, period_end: str = "") -> str:
    """'2025' → a period-end label for the prior_trial_balances dict.

    The engine treats the keys as opaque labels (sorting + display), so a
    nominal 31 December close is fine; when the snapshot's own period_end
    parses, its month-day is reused so the label matches the client's year end."""
    y = str(year_token).strip()
    if not re.fullmatch(r"\d{4}", y):
        return y
    md = ""
    pe = str(period_end or "")
    if len(pe) >= 10 and pe[4] == "-" and pe[7] == "-":
        try:
            int(pe[5:7]); int(pe[8:10])
            md = pe[5:10]
        except ValueError:
            md = ""
    return f"{y}-{md or '12-31'}"


def _signed_prior_row(r: dict, year_token: str, value) -> Optional[dict]:
    """One prior-year TB row in the engine's row shape (signed balance)."""
    try:
        b = round(float(value), 2)
    except (TypeError, ValueError):
        return None
    d, c = (b, 0.0) if b >= 0 else (0.0, -b)
    return {"account_code": str(r.get("account_code") or ""),
            "account_name": r.get("account_name") or r.get("account") or "",
            "balance": b, "debit": round(d, 2), "credit": round(c, 2),
            "prior_year_token": str(year_token)}


def _prior_rows_from_tb_columns(tb_rows: list) -> dict:
    """Prior trial balances from the TB's own prior-year columns (source 1)."""
    out: dict = {}
    for r in tb_rows or []:
        if not isinstance(r, dict):
            continue
        columns: dict = {}
        pb = r.get("prior_balances")
        if isinstance(pb, dict):
            for k, v in pb.items():
                if isinstance(v, (int, float)):
                    columns[str(k)] = v
        for rk, rv in r.items():  # legacy singular keys ('prior_balance_2025')
            m = re.fullmatch(r"prior_balance_(\d{4})", str(rk))
            if m and isinstance(rv, (int, float)):
                columns.setdefault(m.group(1), rv)
        for yr, val in columns.items():
            row = _signed_prior_row(r, yr, val)
            if row:
                out.setdefault(yr, []).append(row)
    return out


# statement lines that must NEVER enter a prior TB (subtotals would
# double-count the classes they summarise)
_DRAFT_SUBTOTAL_RE = re.compile(
    r"\btotal\b|gross profit|operating profit|profit befor|profit for|"
    r"profit and|comprehensive income|earnings per|surplus for the", re.I)
_DRAFT_SOURCE_ROLES = ("draft_financial_position", "draft_income_statement")


def _iter_draft_statements(data: dict):
    """draft_statements stored either as a list of {role, statement-ish} dicts
    (snapshot shape) or a {role: statement} dict (older snapshots)."""
    ds = (data or {}).get("draft_statements") or []
    if isinstance(ds, dict):
        for role, st in ds.items():
            yield role, (st or {})
        return
    for entry in ds:
        if isinstance(entry, dict):
            yield entry.get("role") or entry.get("statement_role"), entry


def _draft_item_prior_value(item: dict, st: dict) -> Optional[float]:
    """The item's prior-year value: prior_year column key, else positional."""
    vals = item.get("values") or {}
    for key in (st.get("prior_year"), str(st.get("prior_year")), "prior"):
        if key is None:
            continue
        v = vals.get(key)
        if isinstance(v, (int, float)):
            return float(v)
    return None


_DRAFT_GP_RE = re.compile(r"\bgross\s+profit\b", re.I)
_DRAFT_NP_RE = re.compile(
    r"\bprofit(\s+(and|&)\s+.*\s+comprehensive\s+income)?\s+for\s+the\s+(year|period)\b", re.I)


def _draft_prior_subtotals(data: dict) -> dict:
    """The draft AFS's own PRIOR-year subtotals (gross profit, profit for the
    year) — the internal yardstick the synthesized prior TB must reconcile to."""
    out: dict = {}
    for role, st in _iter_draft_statements(data):
        if role not in _DRAFT_SOURCE_ROLES or not isinstance(st, dict):
            continue
        for it in (st.get("items") or []):
            if not isinstance(it, dict):
                continue
            label = str(it.get("label") or "").strip()
            if not label:
                continue
            prior_v = _draft_item_prior_value(it, st)
            if prior_v is None:
                continue
            if "gross_profit" not in out and _DRAFT_GP_RE.search(label):
                out["gross_profit"] = float(prior_v)
            elif "net_profit" not in out and _DRAFT_NP_RE.search(label) \
                    and not re.search(r"before|prior", label, re.I):
                out["net_profit"] = float(prior_v)
    return out


def _prior_rows_from_draft_statements(data: dict) -> dict:
    """Prior trial balances synthesized from the draft AFS comparatives
    (source 2 — fallback for TBs without prior-year columns).

    Each statement line classified with the engine's own classifier; the
    |prior| value is posted on the class's normal side (DEBIT_NORMAL /
    CREDIT_NORMAL) so classify_tb nets every class to a positive magnitude.

    Guards (engagement 23 run #37 follow-up — the positional column layout of
    a stacked AFS sheet fed doubled revenue / dropped expense classes into run
    #37's prior ratios):
      * a label seen in an earlier accepted statement is skipped (first wins —
        a line swallowed into two sections must not count twice);
      * the synthesized rows are class-totalled and RECONCILED to the draft's
        own prior-year subtotals (gross profit / profit for the year) before
        they are returned — a mismatch beyond 0.5% rejects the whole fallback
        ({}), because wrong comparatives are worse than honest skips."""
    from BackEnd.Services.practitioner.audit_intelligence.accounting_data import (
        classify_account,
    )
    from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import (
        CREDIT_NORMAL, DEBIT_NORMAL, classify_tb, class_total, compute_ratio_set,
    )
    out: dict = {}
    seq = 0
    seen_labels: set = set()
    for role, st in _iter_draft_statements(data):
        if role not in _DRAFT_SOURCE_ROLES or not isinstance(st, dict):
            continue  # changes-in-equity / notes roles would double-count
        for it in (st.get("items") or []):
            if not isinstance(it, dict):
                continue
            label = str(it.get("label") or "").strip()
            if not label or _DRAFT_SUBTOTAL_RE.search(label):
                continue
            key = re.sub(r"\s+", " ", label.lower())
            if key in seen_labels:
                continue  # first wins — never let one line enter two statements
            prior_v = _draft_item_prior_value(it, st)
            if not prior_v:
                continue
            cls = classify_account("", label)
            if cls not in DEBIT_NORMAL and cls not in CREDIT_NORMAL:
                continue  # 'other' — never feed an unclassified line
            seen_labels.add(key)
            seq += 1
            amount = round(abs(float(prior_v)), 2)
            debit_normal = cls in DEBIT_NORMAL
            row = {"account_code": f"DRF-{seq:03d}", "account_name": label,
                   "balance": amount if debit_normal else -amount,
                   "debit": amount if debit_normal else 0.0,
                   "credit": 0.0 if debit_normal else amount}
            out.setdefault(_period_key(str(st.get("prior_year") or "prior"),
                                      str((data or {}).get("period_end") or "")),
                           []).append(row)
    if out:
        subtotals = _draft_prior_subtotals(data)
        if subtotals:
            rows = next(iter(out.values()))
            derived = compute_ratio_set(classify_tb(rows, {}, {}))["derived"]
            tol_gp = max(abs(subtotals.get("gross_profit") or 0.0) * 0.005, 1.0)
            tol_np = max(abs(subtotals.get("net_profit") or 0.0) * 0.005, 1.0)
            gp_ok = ("gross_profit" not in subtotals) or (
                abs((derived.get("gross_profit") or 0.0)
                    - (subtotals.get("gross_profit") or 0.0)) <= tol_gp)
            np_ok = ("net_profit" not in subtotals) or (
                abs((derived.get("net_profit") or 0.0)
                    - (subtotals.get("net_profit") or 0.0)) <= tol_np)
            if not (gp_ok and np_ok):
                return {}  # synthesized comparatives do not reconcile — refuse them
    return out


def prior_trial_balances_from_dataset(data: dict) -> tuple:
    """({period_key: [prior TB rows]}, [sorted period keys]) for Mode B runs.

    Prefers the trial balance's own prior-year columns (full account-level
    comparatives); falls back to the draft AFS comparatives when the TB has
    none. Returns ({}, []) when the snapshot carries no comparatives at all —
    the caller keeps the old skip behaviour (never fabricates)."""
    data = data or {}
    prior = _prior_rows_from_tb_columns(data.get("trial_balance") or [])
    if not prior:
        prior = _prior_rows_from_draft_statements(data)
    pe = str(data.get("period_end") or "")
    keyed = {_period_key(yr, pe): rows for yr, rows in prior.items()}
    return keyed, sorted(keyed.keys())


# ═════════════════════════════════════════════════════════════════════════════
# Module extras from supporting schedules (Mode B) — same run #36 follow-up
# ═════════════════════════════════════════════════════════════════════════════
# Integrated-mode runs feed the transaction-level tests from the client's
# modules (extras); external-mode runs returned {} so 17+ data-dependent tests
# skipped. The uploaded schedules genuinely support SOME of those populations
# and are bridged here under DEDICATED keys (never masquerading as richer data
# than they are — an ageing schedule is not an invoice listing, so REV-04 /
# TX-01 / AR-02 keep their honest skips):
#
#   * AR ageing schedule    → "receivable_ageing_invoices"  (AR-01 fallback)
#   * payroll schedule      → "payroll_schedule_rows"       (PAY-05 fallback)
#   * stocktake rows        → "inventory_stocktake_lines"   (INV-03 fallback)
#
# Tests consuming these keys: AR-01 and PAY-05 gained explicit fallbacks
# (analytics/tests_modules.py, analytics/tests_payroll.py); INV-03 already
# reads "inventory_stocktake_lines" as-is.

_AGEING_KIND_RE = re.compile(r"ar_schedule|ageing|aged|debtor", re.I)
_BUCKET_EXCLUDE_RE = re.compile(r"total|balance|grand|amount due", re.I)
_CURRENT_RE = re.compile(r"\bcurrent\b|\bnot due\b", re.I)
_BUCKET_NUM_RE = re.compile(r"\d{1,3}")


def receivables_ageing_rows(data: dict) -> list:
    """AR-ageing schedule rows → {customer, days_past_due, amount} lines.

    'Current / not yet due' buckets become days_past_due 0; day-labelled
    buckets take the bucket's older bound (conservative for the oldest-balance
    metric). 'total'/'balance' columns are excluded so balances never
    double-count with their buckets. Rows without a customer label and the
    schedule's own total rows are skipped."""
    out: list = []
    for ch in schedule_chunks(data):
        sched = ch.get("schedule") or {}
        kind = str(ch.get("kind") or "")
        sheet = str(ch.get("sheet") or "")
        if not (_AGEING_KIND_RE.search(kind) or _AGEING_KIND_RE.search(sheet)):
            continue
        for r in (sched.get("rows") or []):
            if not isinstance(r, dict):
                continue
            customer = (_row_text(r, "customer") or _row_text(r, "debtor")
                        or _row_text(r, "client") or _row_text(r, "account name"))
            if not customer or re.search(r"\btotal\b", customer, re.I):
                continue
            for k, v in r.items():
                kl = str(k).lower()
                if not isinstance(v, (int, float)) or v <= 0:
                    continue
                if _BUCKET_EXCLUDE_RE.search(kl):
                    continue  # the row's own total column
                if _CURRENT_RE.search(kl):
                    days = 0
                else:
                    nums = _BUCKET_NUM_RE.findall(kl)
                    # day-labelled buckets ('31 - 60 days', 'over 90', '60'):
                    # take the OLDER bound so the oldest-balance metric stays
                    # conservative; headers without any day number are not
                    # ageing buckets
                    days = int(nums[-1]) if nums else None
                if days is None:
                    continue
                out.append({"customer": customer,
                            "days_past_due": days,
                            "amount": round(float(v), 2),
                            "source": "document_ar_ageing",
                            "source_document": ch.get("file_name")})
    return out


def payroll_schedule_rows(data: dict) -> list:
    """Payroll schedule rows → per-employee lines for the payroll tests.

    Only rows with an employee name/code qualify; identifier fields (id/tax
    number, bank account) are carried through WHEN the schedule has them so
    downstream tests can decide honestly — the bridge never invents them.
    Pay-amount columns (gross, net, PAYE, pension, months paid, role,
    department) are carried too so PAY-03's net-pay outlier statistics can run
    off a summary schedule (engagement 23 run #37 follow-up: the Apex summary
    carries 106 employees with net pay but no identifier columns — PAY-05 and
    PAY-03 can therefore analyse it, PAY-01/02 honestly cannot)."""
    out: list = []
    for ch in schedule_chunks(data, "payroll"):
        sched = ch.get("schedule") or {}
        for r in (sched.get("rows") or []):
            if not isinstance(r, dict):
                continue
            name = (_row_text(r, "employee name") or _row_text(r, "employee")
                    or _row_text(r, "staff name") or _row_text(r, "name"))
            code = _row_text(r, "employee code") or _row_text(r, "staff no") \
                or _row_text(r, "emp no") or _row_text(r, "payroll no")
            if not name and not code:
                continue
            if re.search(r"\btotal\b", f"{name} {code}", re.I):
                continue
            row = {"employee_code": code,
                   "employee_name": name or code,
                   "employment_status": "active",
                   "gross_pay": _row_num(r, "gross"),
                   "source": "document_payroll_schedule",
                   "source_document": ch.get("file_name")}
            for field, kind, needles in (
                    ("id_number", "text", ("id number", "national id", "national id no")),
                    ("tax_number", "text", ("tax number", "tin", "taxpin")),
                    ("bank_account", "text", ("bank account", "account number", "iban")),
                    ("net_pay", "num", ("net pay", "net")),
                    ("paye", "num", ("paye",)),
                    ("pension_employee", "num", ("pension employee",)),
                    ("months_paid", "num", ("months paid", "months")),
                    ("job_role", "text", ("role", "position", "designation")),
                    ("department", "text", ("dept", "department", "project"))):
                if kind == "num":
                    v = _first_num(r, *needles)
                else:
                    v = _first_text(r, *needles)
                if v not in (None, ""):
                    row[field] = v
            out.append(row)
    return out


_COUNT_NO_VARIANCE_RE = re.compile(
    r"no\s+var|nil|none|agree|no\s+diff|ok\b|balanced", re.I)
_COUNT_NOT_COUNTED_RE = re.compile(r"not\s+count|no\s+count|n/a|pending|outstanding", re.I)
_NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)")


def _count_check_variance(text: str):
    """A 'count check' TEXT column → (variance_value, counted?) for INV-03.

    'Counted - no variance' → (0.0, counted) — a real zero-variance result,
    not missing data. A numeric variance inside the text ('variance 1,200')
    → that value. 'Not counted' / blank → (None, False) — excluded honestly."""
    t = str(text or "").strip()
    if not t or _COUNT_NOT_COUNTED_RE.search(t):
        return None, False
    m = _NUM.search(t.replace(",", ""))
    if m and not _COUNT_NO_VARIANCE_RE.search(t):
        try:
            return round(float(m.group(1)), 2), True
        except ValueError:
            return None, False
    if _COUNT_NO_VARIANCE_RE.search(t):
        return 0.0, True
    return None, False


def stocktake_lines(data: dict) -> list:
    """Inventory schedule rows that carry per-item variance information →
    stocktake lines for INV-03. Two accepted shapes: numeric variance columns
    ('variance qty' / 'variance value'), or a TEXT 'count check' column whose
    'Counted - no variance' entries are real zero-variance count results
    (engagement 23 run #37 follow-up: the Apex schedule's counts agree — that
    is a testable result, not a skip)."""
    out: list = []
    for ch in schedule_chunks(data, "inventory"):
        sched = ch.get("schedule") or {}
        for r in (sched.get("rows") or []):
            if not isinstance(r, dict):
                continue
            item = (_first_text(r, "item", "description", "category", "stock code", "product")
                    or _row_text(r, "account name"))
            if not item or re.search(r"\btotal\b", item, re.I):
                continue
            vq = _row_num(r, "variance", exclude=("value", "amount"))
            vv = _row_num(r, "variance", "value")
            if vv is None:  # explicit None check — 0.0 variances are real data
                vv = _row_num(r, "variance", "amount")
            counted = None
            if vq is None and vv is None:
                cc = _first_text(r, "count check", "count result", "physical count",
                                 "count verification")
                vv, counted = _count_check_variance(cc)
                if not counted:
                    continue
            out.append({"item_id": item,
                        "variance_qty": vq,
                        "variance_value": vv,
                        "counted": counted if counted is not None else True,
                        "source": "document_stocktake",
                        "source_document": ch.get("file_name")})
    return out


def inventory_movement_rows(data: dict) -> list:
    """Inventory movement-schedule rows (opening / purchases / issues /
    closing per item) for INV-02's movement-integrity fallback.

    A summary schedule is not a transaction ledger, so the negative-stock
    ledger walk stays unavailable — but the movement ARITHMETIC (opening +
    purchases − issues = closing per item) is fully testable and the closing
    balances must stay positive. Rows without the four movement columns are
    skipped; the schedule's total rows are excluded (totals are recomputed)."""
    out: list = []
    for ch in schedule_chunks(data, "inventory"):
        sched = ch.get("schedule") or {}
        for r in (sched.get("rows") or []):
            if not isinstance(r, dict):
                continue
            item = (_first_text(r, "item", "description", "category", "stock code", "product")
                    or _row_text(r, "account name"))
            if not item or re.search(r"\btotal\b", item, re.I):
                continue
            opening = _first_num(r, "opening", "brought forward", "b/f", "opening balance")
            purchases = _first_num(r, "purchases", "receipts", "purchased")
            issues = _first_num(r, "issues", "issued", "consumption")
            closing = _first_num(r, "closing", "closing stock", "closing balance", "c/f")
            if opening is None and purchases is None and issues is None and closing is None:
                continue
            out.append({"item_id": item,
                        "opening": opening, "purchases": purchases,
                        "issues": issues, "closing": closing,
                        "source": "document_inventory_schedule",
                        "source_document": ch.get("file_name")})
    return out


def build_external_extras(data: dict) -> dict:
    """All schedule-derived module extras for a Mode B run, keyed so the
    analytical tests can consume them (keys omitted when the snapshot carries
    no such schedule — tests then keep their clean skips)."""
    extras: dict = {}
    ar = receivables_ageing_rows(data)
    if ar:
        extras["receivable_ageing_invoices"] = ar
    payroll = payroll_schedule_rows(data)
    if payroll:
        extras["payroll_schedule_rows"] = payroll
    stock = stocktake_lines(data)
    if stock:
        extras["inventory_stocktake_lines"] = stock
    movements = inventory_movement_rows(data)
    if movements:
        extras["inventory_movement_rows"] = movements
    return extras
