"""FinSage AI Audit Intelligence — journal entry & transaction intelligence (Phase 8).

Transaction-level audit testing: manual journals to revenue, year-end
adjustments, round numbers, missing descriptions, quick reversals, unusual
posting behaviour, dormant accounts, duplicate invoices/payments and
statistical anomalies. Transparent accounting rules first; statistical methods
only where they add value (plan §8.4).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.analytics.common import (
    _num, make_result, finding_payload, z_scores, iqr_bounds,
)
from BackEnd.Services.practitioner.audit_intelligence.accounting_data import classify_account

MANUAL_SOURCES = {"manual", None, "", "journal", "adjustment"}

ISA_JE = [{"standard": "ISA 240", "reference": "par. 31-32",
           "note": "journal entry testing in response to fraud risk"},
          {"standard": "ISA 330", "reference": "par. 8-10",
           "note": "responses to assessed risks"}]


def _jdate(j) -> Optional[date]:
    try:
        return date.fromisoformat(str(j.get("date") or "")[:10])
    except ValueError:
        return None


def _id_key(v):
    """Journal id/ref as a lookup key (FIX 2026-12-23, engagement 23 run #36:
    JE-05 errored with "invalid literal for int()" on every external GL whose
    journals carry string refs like 'AP-26-0001'). Numeric ids coerce to int
    so 7 and '7' match; non-numeric refs keep their string form."""
    if v is None:
        return None
    s = str(v).strip()
    if s.isdigit():
        return int(s)
    return s


def _journal_amount(j) -> float:
    lines = j.get("lines") or []
    d = sum(_num(l.get("debit")) for l in lines)
    c = sum(_num(l.get("credit")) for l in lines)
    return round((d + c) / 2.0, 2)


def _is_manual(j) -> bool:
    return str(j.get("source") or "").strip().lower() in MANUAL_SOURCES


def _journal_refs(journals, limit=25) -> list[dict]:
    out = []
    for j in journals[:limit]:
        out.append({"source_table": "journal", "source_id": j.get("id"),
                    "document_ref": j.get("ref"), "date": str(j.get("date"))})
    return out


# ─────────────────────────────────────────────────────────────────────────────
# 8.1 Journal entry testing
# ─────────────────────────────────────────────────────────────────────────────
def test_manual_journals_to_revenue(dataset: dict, classified: dict) -> dict:
    tid = "JE-01"
    revenue_codes = {a["account_code"] for a in
                     (classified.get("revenue", {}).get("accounts") or [])}
    other_income_codes = {a["account_code"] for a in
                          (classified.get("other_income", {}).get("accounts") or [])}
    targets = revenue_codes | other_income_codes
    flagged = []
    for j in dataset.get("journals") or []:
        if not _is_manual(j):
            continue
        if any(str(l.get("account_code")) in targets for l in (j.get("lines") or [])):
            flagged.append(j)
    metrics = {"manual_journals_total": sum(1 for j in dataset.get("journals") or [] if _is_manual(j)),
               "manual_journals_to_revenue": len(flagged),
               "revenue_account_count": len(targets)}
    if flagged:
        total = round(sum(_journal_amount(j) for j in flagged), 2)
        sev = "high" if len(flagged) >= 5 or total > (dataset.get("materiality") or {}).get("overall", 0) else "medium"
        sample = flagged[:10]
        return make_result(
            tid, "Manual journals posted to revenue accounts", "journal_entry", "flag", sev, metrics,
            message=f"{len(flagged)} manual journal(s) touch revenue accounts "
                    f"(total value {total:,.2f}).",
            sample_size=len(flagged),
            details={"journals": [{"id": j.get("id"), "date": str(j.get("date")),
                                   "ref": j.get("ref"), "description": j.get("description"),
                                   "amount": _journal_amount(j)} for j in sample]},
            finding=finding_payload(
                tid, "Manual journal entries posted directly to revenue", "journal_entry", sev,
                f"{len(flagged)} manual journal(s) posted to "
                f"revenue or other income accounts with a combined value of {total:,.2f}. Manual "
                "revenue journals bypass billing controls and are a recognised fraud-testing "
                "priority.",
                accounts_affected=sorted(targets)[:20],
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=total,
                supporting_figures=metrics,
                source_refs=_journal_refs(sample),
                assertions=["occurrence", "accuracy", "cut_off"],
                isa_refs=ISA_JE,
                suggested_procedures=[
                    "Obtain explanations for each manual revenue journal and inspect support.",
                    "Verify authorisation/approval of manual adjustments.",
                    "Extend testing to all journals affecting revenue within the period.",
                ],
                missing_evidence="Journal support and approvals.",
                alternative_explanations=["Legitimate year-end accrual corrections.",
                                          "Allocation of revenue across entities or periods."],
                ai_confidence=72.0))
    return make_result(tid, "Manual journals posted to revenue accounts", "journal_entry",
                       "pass", metrics=metrics,
                       message="No manual journals were posted to revenue accounts.")


def test_year_end_journals(dataset: dict) -> dict:
    tid = "JE-02"
    pe = dataset.get("period_end")
    try:
        period_end = date.fromisoformat(str(pe)[:10])
    except (TypeError, ValueError):
        return make_result(tid, "Large year-end journals", "journal_entry", "skipped",
                           message="No reporting period end available.")
    window_start = period_end - timedelta(days=14)
    amounts = [_journal_amount(j) for j in dataset.get("journals") or []]
    avg = (sum(amounts) / len(amounts)) if amounts else 0.0
    materiality = (dataset.get("materiality") or {}).get("overall") or 0.0
    threshold = max(materiality * 0.5, avg * 5.0, 1.0)
    flagged = []
    for j in dataset.get("journals") or []:
        d = _jdate(j)
        if d and d >= window_start and _journal_amount(j) >= threshold:
            flagged.append(j)
    metrics = {"window_days": 14, "threshold": round(threshold, 2),
               "year_end_journal_count": len(flagged),
               "year_end_journal_value": round(sum(_journal_amount(j) for j in flagged), 2)}
    if flagged:
        flagged.sort(key=_journal_amount, reverse=True)
        sev = "high" if len(flagged) >= 5 else "medium"
        return make_result(
            tid, "Large year-end journals", "journal_entry", "flag", sev, metrics,
            message=f"{len(flagged)} large journal(s) posted within 14 days of the reporting "
                    f"date (threshold {threshold:,.2f}).",
            sample_size=len(flagged),
            details={"journals": [{"id": j.get("id"), "date": str(j.get("date")),
                                   "ref": j.get("ref"), "description": j.get("description"),
                                   "amount": _journal_amount(j)} for j in flagged[:10]]},
            finding=finding_payload(
                tid, "Large journals posted immediately before the reporting date",
                "journal_entry", sev,
                f"{len(flagged)} journal(s) exceeding {threshold:,.2f} were posted in the last "
                "14 days of the year. Year-end adjustments materially change reported results "
                "and require substantiation.",
                accounts_affected=sorted({str(l.get("account_code")) for j in flagged[:50]
                                          for l in (j.get("lines") or [])})[:20],
                period_label=str(pe or ""),
                financial_impact=metrics["year_end_journal_value"],
                supporting_figures=metrics,
                source_refs=_journal_refs(flagged),
                assertions=["cut_off", "occurrence", "accuracy"],
                isa_refs=ISA_JE,
                suggested_procedures=[
                    "Inspect support and approvals for each large year-end journal.",
                    "Re-perform the accounting logic of estimated adjustments.",
                    "Check whether the same entries reversed shortly after year-end.",
                ],
                missing_evidence="Adjustment workings and management approvals.",
                alternative_explanations=["Routine period-end close entries.",
                                          "Auditor-recommended adjustments from the prior year."],
                ai_confidence=70.0))
    return make_result(tid, "Large year-end journals", "journal_entry", "pass", metrics=metrics,
                       message="No large journals near the reporting date.")


def test_round_number_journals(dataset: dict) -> dict:
    tid = "JE-03"
    flagged = []
    for j in dataset.get("journals") or []:
        amt = _journal_amount(j)
        if amt >= 10000 and amt % 1000 == 0:
            lines_ok = all((_num(l.get("debit")) % 100 == 0 and _num(l.get("credit")) % 100 == 0)
                           for l in (j.get("lines") or []))
            if lines_ok:
                flagged.append(j)
    metrics = {"journal_count": len(flagged),
               "total_value": round(sum(_journal_amount(j) for j in flagged), 2)}
    if len(flagged) >= 3:
        sev = "medium" if len(flagged) < 10 else "high"
        return make_result(
            tid, "Round-number journals", "journal_entry", "flag", sev, metrics,
            message=f"{len(flagged)} journal(s) consist entirely of round-number amounts.",
            sample_size=len(flagged),
            details={"journals": [{"id": j.get("id"), "date": str(j.get("date")),
                                   "amount": _journal_amount(j),
                                   "description": j.get("description")} for j in flagged[:10]]},
            finding=finding_payload(
                tid, "Unusual prevalence of round-number journal entries", "journal_entry", sev,
                f"{len(flagged)} journals are wholly composed of round amounts — fabricated or "
                "estimated entries frequently use round numbers.",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=_journal_refs(flagged),
                assertions=["occurrence", "accuracy"],
                isa_refs=ISA_JE,
                suggested_procedures=["Inspect the support for each round-number entry.",
                                      "Assess whether estimates are supported by workings."],
                alternative_explanations=["Manual allocations often use round amounts.",
                                          "FX rounding in low-precision currencies."],
                ai_confidence=55.0))
    return make_result(tid, "Round-number journals", "journal_entry", "pass", metrics=metrics,
                       message="Round-number journals are not prevalent.")


def test_journals_without_description(dataset: dict) -> dict:
    tid = "JE-04"
    flagged = [j for j in dataset.get("journals") or []
               if not str(j.get("description") or "").strip()
               and all(not str(l.get("description") or "").strip()
                       for l in (j.get("lines") or []))]
    metrics = {"count": len(flagged)}
    if len(flagged) >= 3:
        sev = "medium" if len(flagged) >= 10 else "low"
        return make_result(
            tid, "Journals without descriptions", "journal_entry", "flag", sev, metrics,
            message=f"{len(flagged)} journal(s) have no description at header or line level.",
            sample_size=len(flagged),
            details={"journal_ids": [j.get("id") for j in flagged[:20]]},
            finding=finding_payload(
                tid, "Journal entries recorded without descriptions", "documentation", sev,
                f"{len(flagged)} journals lack any description, weakening the audit trail "
                "(ISA 230 documentation expectations and entry-level traceability).",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=_journal_refs(flagged),
                assertions=["classification", "presentation"],
                isa_refs=ISA_JE,
                suggested_procedures=["Enquire about the purpose of undescribed entries."],
                alternative_explanations=["Bulk imports missing a description column."],
                ai_confidence=50.0))
    return make_result(tid, "Journals without descriptions", "journal_entry", "pass",
                       metrics=metrics, message="Journal descriptions are complete.")


def test_quick_reversals(dataset: dict) -> dict:
    tid = "JE-05"
    by_id = {_id_key(j.get("id")): j for j in dataset.get("journals") or []}
    flagged = []
    for j in dataset.get("journals") or []:
        if not j.get("reversal_of_journal_id"):
            continue
        orig = by_id.get(_id_key(j.get("reversal_of_journal_id")))
        if not orig:
            continue
        d1, d2 = _jdate(orig), _jdate(j)
        if d1 and d2 and 0 <= (d2 - d1).days <= 30:
            flagged.append((orig, j))
    metrics = {"quick_reversal_count": len(flagged),
               "total_value": round(sum(_journal_amount(o) for o, _ in flagged), 2)}
    if flagged:
        sev = "high" if len(flagged) >= 5 else "medium"
        return make_result(
            tid, "Journals posted and reversed shortly afterwards", "journal_entry", "flag", sev, metrics,
            message=f"{len(flagged)} journal(s) were reversed within 30 days of posting.",
            sample_size=len(flagged),
            details={"pairs": [{"original_id": o.get("id"), "reversal_id": r.get("id"),
                                "original_date": str(o.get("date")),
                                "reversal_date": str(r.get("date")),
                                "amount": _journal_amount(o)} for o, r in flagged[:10]]},
            finding=finding_payload(
                tid, "Post-and-reverse journal pattern", "journal_entry", sev,
                f"{len(flagged)} journal(s) were posted and reversed within 30 days. "
                "In-and-out entries can mask the true economics of a transaction or inflate "
                "period-end balances.",
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=metrics["total_value"],
                supporting_figures=metrics,
                source_refs=_journal_refs([o for o, _ in flagged]),
                assertions=["occurrence", "cut_off"],
                isa_refs=ISA_JE,
                suggested_procedures=["Inspect both legs of each quick reversal.",
                                      "Assess whether balances at the reporting date were temporarily inflated."],
                alternative_explanations=["Error correction soon after posting.",
                                          "Cash-flow presentation adjustments."],
                ai_confidence=62.0))
    return make_result(tid, "Journals posted and reversed shortly afterwards", "journal_entry",
                       "pass", metrics=metrics, message="No quick reversals.")


def test_unusual_posting_behaviour(dataset: dict) -> dict:
    """Uses created_at timestamps where available (weekend / late-night posting)."""
    tid = "JE-06"
    flagged = []
    for j in dataset.get("journals") or []:
        created = str(j.get("created_at") or "")
        if len(created) < 16:
            continue
        try:
            dt = datetime.fromisoformat(created.replace("Z", "+00:00").replace(" ", "T"))
        except ValueError:
            continue
        weekend = dt.weekday() >= 5
        late_night = dt.hour >= 22 or dt.hour <= 4
        if (weekend or late_night) and _journal_amount(j) >= 10000:
            flagged.append((j, "weekend" if weekend else "late_night", dt))
    metrics = {"flagged_postings": len(flagged)}
    if len(flagged) >= 3:
        sev = "medium"
        return make_result(
            tid, "Unusual posting behaviour", "journal_entry", "flag", sev, metrics,
            message=f"{len(flagged)} material journal(s) were created outside normal business hours.",
            sample_size=len(flagged),
            details={"postings": [{"id": j.get("id"), "created_at": str(j.get("created_at")),
                                   "pattern": pat, "amount": _journal_amount(j)}
                                  for j, pat, _ in flagged[:10]]},
            finding=finding_payload(
                tid, "Material journals created outside normal business hours", "user_behaviour",
                "medium",
                f"{len(flagged)} material journal(s) were created on weekends or late at night. "
                "This is a behavioural indicator only — it does not establish misuse (plan §8.3).",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=_journal_refs([j for j, _, _ in flagged]),
                assertions=["occurrence"],
                isa_refs=ISA_JE,
                suggested_procedures=["Discuss posting times with the responsible users."],
                alternative_explanations=["Time-zone differences in timestamps.",
                                          "Month-end close sessions outside office hours."],
                ai_confidence=45.0))
    return make_result(tid, "Unusual posting behaviour", "journal_entry", "pass", metrics=metrics,
                       message="Posting behaviour shows no unusual pattern.")


def test_dormant_account_activity(dataset: dict, coa_map: dict) -> dict:
    tid = "JE-07"
    pe = dataset.get("period_end")
    try:
        period_end = date.fromisoformat(str(pe)[:10])
    except (TypeError, ValueError):
        return make_result(tid, "Dormant account activity", "journal_entry", "skipped",
                           message="No reporting period end available.")
    window_start = period_end - timedelta(days=45)
    active_early: set[str] = set()
    active_late: set[str] = set()
    for j in dataset.get("journals") or []:
        d = _jdate(j)
        if not d:
            continue
        for l in (j.get("lines") or []):
            code = str(l.get("account_code") or "")
            if not code:
                continue
            if d < window_start:
                active_early.add(code)
            else:
                active_late.add(code)
    dormant = active_late - active_early
    flagged = sorted(dormant)[:30]
    metrics = {"dormant_accounts_activated_at_year_end": len(dormant)}
    if len(dormant) >= 5:
        sev = "medium" if len(dormant) < 15 else "high"
        return make_result(
            tid, "Dormant account activity", "journal_entry", "flag", sev, metrics,
            message=f"{len(dormant)} account(s) with no activity all year received entries "
                    "in the last 45 days.",
            sample_size=len(dormant),
            details={"accounts": [{"account_code": c,
                                   "account_name": (coa_map.get(c) or {}).get("name") or c}
                                  for c in flagged]},
            finding=finding_payload(
                tid, "Dormant accounts activated at year-end", "journal_entry", sev,
                f"{len(dormant)} previously dormant accounts received postings near the "
                "reporting date. Entries to dormant accounts are a recognised journal-entry "
                "risk indicator (ISA 240 A21-A23).",
                accounts_affected=flagged,
                period_label=str(pe or ""),
                supporting_figures=metrics,
                assertions=["occurrence", "classification"],
                isa_refs=ISA_JE,
                suggested_procedures=["Inspect the year-end entries to each dormant account."],
                alternative_explanations=["New account opened for a genuine new transaction type.",
                                          "Reclassification exercise."],
                ai_confidence=60.0))
    return make_result(tid, "Dormant account activity", "journal_entry", "pass", metrics=metrics,
                       message="No dormant accounts activated near year-end.")


# ─────────────────────────────────────────────────────────────────────────────
# 8.2 Transaction anomaly detection
# ─────────────────────────────────────────────────────────────────────────────
def test_duplicate_invoices(dataset: dict, extras: dict) -> dict:
    tid = "TX-01"
    invoices = extras.get("invoices") or []
    # FIX 2026-12-24 (engagement 23 run #38): the uploaded AR-ageing schedule
    # names customers and amounts; when it also carries invoice dates its
    # rows can join the duplicate-window population (an unpaid duplicate is
    # exactly the pattern the ageing snapshot preserves). Rows without dates
    # can never satisfy the window check, so they must NOT silently enter a
    # population whose pass/fail depends on dates — the skip then says so.
    if not invoices:
        ageing_rows = extras.get("receivable_ageing_invoices") or []
        dated = [r for r in ageing_rows
                 if str(r.get("invoice_date") or "")[:10]]
        if dated:
            invoices = [{"customer_id": r.get("customer"),
                         "total_amount": r.get("amount"),
                         "invoice_date": r.get("invoice_date"),
                         "number": r.get("invoice_no") or r.get("customer")}
                        for r in dated]
    if not invoices:
        # FIX 2026-12-23 (run #36 honesty): with no invoice population the old
        # code fell through to a vacuous "pass" — absent data must read as
        # information status, never as a satisfactory result.
        ageing_rows = extras.get("receivable_ageing_invoices") or []
        if ageing_rows:
            return make_result(
                tid, "Duplicate sales invoices", "transactions", "skipped",
                message="Ageing schedule carries customers and amounts but no "
                        "invoice dates — duplicate-window matching not possible.")
        return make_result(tid, "Duplicate sales invoices", "transactions", "skipped",
                           message="No customer-attributed invoices data available.")
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for inv in invoices:
        amt = round(_num(inv.get("total_amount")), 2)
        cust = inv.get("customer_id")
        if amt <= 0:
            continue
        groups[(cust, amt)].append(inv)
    duplicates = {k: v for k, v in groups.items() if len(v) >= 2
                  and _same_window(v, 14)}
    metrics = {"invoice_count": len(invoices), "duplicate_groups": len(duplicates)}
    if duplicates:
        sample = []
        for (cust, amt), v in list(duplicates.items())[:10]:
            sample.append({"customer_id": cust, "amount": amt,
                           "invoice_numbers": [i.get("number") for i in v],
                           "dates": [str(i.get("invoice_date")) for i in v]})
        sev = "high" if len(duplicates) >= 10 else "medium"
        return make_result(
            tid, "Duplicate sales invoices", "transactions", "flag", sev, metrics,
            message=f"{len(duplicates)} group(s) of same-customer same-amount invoices within 14 days.",
            sample_size=len(duplicates),
            details={"groups": sample},
            finding=finding_payload(
                tid, "Potential duplicate sales invoices", "transactions", sev,
                "Multiple invoices with identical customer and amount issued within 14 days "
                "of each other may be duplicated billing (revenue overstatement) or split "
                "deliveries requiring corroboration.",
                accounts_affected=[a["account_code"] for a in
                                   ((dataset.get("_classified") or {}).get("revenue", {}).get("accounts") or [])][:10],
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=[{"source_table": "invoices", "source_id": i.get("id"),
                              "document_ref": i.get("number")}
                             for v in list(duplicates.values())[:5] for i in v],
                assertions=["occurrence", "accuracy"],
                isa_refs=ISA_JE,
                suggested_procedures=["Inspect the underlying delivery evidence for each duplicate group."],
                alternative_explanations=["Instalment billing of one contract.",
                                          "Standing recurring charges."],
                ai_confidence=58.0))
    return make_result(tid, "Duplicate sales invoices", "transactions", "pass", metrics=metrics,
                       message="No duplicate invoice patterns.")


def test_duplicate_supplier_payments(dataset: dict, extras: dict) -> dict:
    tid = "TX-02"
    payments = extras.get("vendor_payments") or []
    if not payments:
        # FIX 2026-12-23 (run #36 honesty): empty population was a vacuous pass
        return make_result(tid, "Duplicate supplier payments", "transactions", "skipped",
                           message="No vendor payment data available.")
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for p in payments:
        amt = round(_num(p.get("amount")), 2)
        v = p.get("vendor_id")
        if amt <= 0:
            continue
        groups[(v, amt)].append(p)
    duplicates = {k: v for k, v in groups.items() if len(v) >= 2 and _same_window(v, 60)}
    metrics = {"payment_count": len(payments), "duplicate_groups": len(duplicates)}
    if duplicates:
        sample = [{"vendor_id": v, "amount": amt,
                   "references": [p.get("reference") for p in pay],
                   "dates": [str(p.get("payment_date")) for p in pay]}
                  for (v, amt), pay in list(duplicates.items())[:10]]
        sev = "high" if len(duplicates) >= 10 else "medium"
        return make_result(
            tid, "Duplicate supplier payments", "transactions", "flag", sev, metrics,
            message=f"{len(duplicates)} group(s) of same-vendor same-amount payments within 60 days.",
            sample_size=len(duplicates),
            details={"groups": sample},
            finding=finding_payload(
                tid, "Potential duplicate supplier payments", "transactions", sev,
                "Identical payments to the same vendor within 60 days may indicate duplicate "
                "payment of one invoice, split purchases or unrecorded liabilities.",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=[{"source_table": "vendor_payments", "source_id": p.get("id"),
                              "document_ref": p.get("reference")}
                             for v in list(duplicates.values())[:5] for p in v],
                assertions=["occurrence", "completeness"],
                isa_refs=ISA_JE,
                suggested_procedures=["Match each payment to the underlying supplier invoice."],
                alternative_explanations=["Rent or subscription instalments.",
                                          "Recurring identical service charges."],
                ai_confidence=58.0))
    return make_result(tid, "Duplicate supplier payments", "transactions", "pass", metrics=metrics,
                       message="No duplicate payment patterns.")


def _same_window(items: list[dict], days: int) -> bool:
    dates = []
    for i in items:
        d = str(i.get("invoice_date") or i.get("payment_date") or "")[:10]
        try:
            dates.append(date.fromisoformat(d))
        except ValueError:
            return False
    if len(dates) < 2:
        return False
    span = (max(dates) - min(dates)).days
    return span <= days and len(set(dates)) >= 1


def test_split_transactions(dataset: dict, extras: dict) -> dict:
    tid = "TX-03"
    payments = extras.get("vendor_payments") or []
    if len(payments) < 10:
        return make_result(tid, "Split transaction patterns", "transactions", "skipped",
                           message="Insufficient payment data.")
    # Just-below-threshold clustering: 3+ payments to one vendor on the same day
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for p in payments:
        groups[(p.get("vendor_id"), str(p.get("payment_date"))[:10])].append(p)
    splits = {k: v for k, v in groups.items() if len(v) >= 3
              and all(abs(_num(v[0].get("amount")) - _num(x.get("amount"))) /
                      max(_num(v[0].get("amount")), 1) < 0.05 for x in v[1:])}
    metrics = {"split_groups": len(splits)}
    if splits:
        sev = "medium"
        return make_result(
            tid, "Split transaction patterns", "transactions", "flag", sev, metrics,
            message=f"{len(splits)} vendor/day group(s) with 3+ near-identical payments.",
            sample_size=len(splits),
            details={"groups": [{"vendor_id": v, "date": d,
                                 "count": len(items),
                                 "amounts": [round(_num(x.get("amount")), 2) for x in items]}
                                for (v, d), items in list(splits.items())[:10]]},
            finding=finding_payload(
                tid, "Payments split into multiple near-identical amounts", "transactions", "medium",
                "Splitting a transaction into several just-similar payments can circumvent "
                "approval thresholds (plan §8.2).",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=[{"source_table": "vendor_payments", "source_id": p.get("id")}
                             for items in list(splits.values())[:3] for p in items],
                assertions=["occurrence", "completeness"],
                isa_refs=ISA_JE,
                suggested_procedures=["Review the approval trail for the grouped payments."],
                alternative_explanations=["Batch processing of identical instalments."],
                ai_confidence=50.0))
    return make_result(tid, "Split transaction patterns", "transactions", "pass", metrics=metrics,
                       message="No split-transaction patterns.")


# ─────────────────────────────────────────────────────────────────────────────
# 8.4 Statistical anomaly detection
# ─────────────────────────────────────────────────────────────────────────────
def test_statistical_anomalies(dataset: dict) -> dict:
    tid = "STAT-01"
    journals = dataset.get("journals") or []
    if len(journals) < 20:
        return make_result(tid, "Statistical journal anomalies", "statistics", "skipped",
                           message="Population too small for statistical analysis.")
    pairs = z_scores([_journal_amount(j) for j in journals])
    outliers = [j for j, (v, z) in zip(journals, pairs) if abs(z) >= 3.0]
    bounds = iqr_bounds([_journal_amount(j) for j in journals])
    iqr_outliers = []
    if bounds:
        iqr_outliers = [j for j in journals
                        if _journal_amount(j) > bounds["upper"] or _journal_amount(j) < bounds["lower"]]
    metrics = {"population": len(journals),
               "z_score_outliers": len(outliers),
               "iqr_outliers": len(iqr_outliers),
               "iqr_upper": round(bounds["upper"], 2) if bounds else None}
    if outliers or iqr_outliers:
        sev = "medium"
        combined = {j.get("id"): j for j in (outliers + iqr_outliers)}
        sample = sorted(combined.values(), key=_journal_amount, reverse=True)[:10]
        return make_result(
            tid, "Statistical journal anomalies", "statistics", "flag", sev, metrics,
            message=f"{len(outliers)} z-score outlier(s) and {len(iqr_outliers)} IQR outlier(s) "
                    "in the journal population.",
            sample_size=len(combined),
            details={"journals": [{"id": j.get("id"), "date": str(j.get("date")),
                                   "amount": _journal_amount(j),
                                   "description": j.get("description")} for j in sample]},
            finding=finding_payload(
                tid, "Statistically unusual journal amounts", "statistics", sev,
                "Statistical analysis (z-score >= 3 and interquartile-range outliers) identified "
                "journals whose amounts are unusual for this population. Statistical outliers "
                "are indicators only and require corroboration (plan §8.4).",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=_journal_refs(sample),
                assertions=["occurrence", "accuracy"],
                isa_refs=ISA_JE,
                suggested_procedures=["Inspect the largest statistical outliers and confirm their business substance."],
                alternative_explanations=["Genuine large but legitimate transactions."],
                ai_confidence=55.0))
    return make_result(tid, "Statistical journal anomalies", "statistics", "pass", metrics=metrics,
                       message="No statistical outliers in the journal population.")


# ─────────────────────────────────────────────────────────────────────────────
# 8.5 Isolation-forest anomalies (plan §8.4 statistical methods; added 2026-12-13)
# ─────────────────────────────────────────────────────────────────────────────
def test_isolation_forest_anomalies(dataset: dict, extras: Optional[dict] = None) -> dict:
    """STAT-02: isolation-forest scoring of journal amounts (plan §8.4).

    Complements STAT-01 (z-score + IQR) with a multivariate-resistant isolation
    score. Deterministic (seeded); numpy when available, a pure-Python tree
    builder otherwise. Requires >= 40 journals. Outlier scores are indicators
    for corroboration only.
    """
    tid = "STAT-02"
    from BackEnd.Services.practitioner.audit_intelligence.analytics.iforest import (
        HAS_NUMPY, IsolationForest,
    )
    journals = [j for j in (dataset.get("journals") or []) if _journal_amount(j) > 0]
    # FIX 2026-12-24 (run #38): the production server ships without numpy, so
    # STAT-02 skipped on every external run. iforest.py now falls back to a
    # deterministic pure-Python tree builder — the test no longer depends on
    # numpy; only a small population still skips.
    impl = "isolation_forest(n_trees=100, subsample<=256, seed=42, numpy)" if HAS_NUMPY \
        else "isolation_forest(n_trees=100, subsample<=256, seed=42, pure-python)"
    if len(journals) < 40:
        return make_result(tid, "Isolation-forest journal anomalies", "statistics",
                           "skipped",
                           message=f"Population too small for isolation scoring ({len(journals)} < 40).")
    forest = IsolationForest(n_trees=100, sample_size=min(256, len(journals)), seed=42)
    scores = forest.fit_scores([_journal_amount(j) for j in journals])
    flagged_idx = [i for i, s in enumerate(scores) if float(s) >= 0.62]
    metrics = {"population": len(journals),
               "method": impl,
               "score_threshold": 0.62,
               "flagged": len(flagged_idx),
               "max_score": round(float(max(scores)), 4) if len(scores) else None}
    if flagged_idx:
        sample_idx = sorted(flagged_idx, key=lambda i2: _journal_amount(journals[i2]),
                            reverse=True)[:10]
        sample = [journals[i2] for i2 in sample_idx]
        sev = "medium" if len(flagged_idx) <= max(3, int(len(journals) * 0.1)) else "high"
        return make_result(
            tid, "Isolation-forest journal anomalies", "statistics", "flag", sev, metrics,
            message=f"{len(flagged_idx)} journal(s) isolated as statistically unusual "
                    "(isolation score >= 0.62).",
            sample_size=len(flagged_idx),
            details={"journals": [{"id": j.get("id"), "date": str(j.get("date")),
                                   "amount": _journal_amount(j),
                                   "isolation_score": round(float(scores[i2]), 4),
                                   "description": j.get("description")}
                                  for i2, j in zip(sample_idx, sample)]},
            finding=finding_payload(
                tid, "Journals isolated as statistically unusual", "statistics", sev,
                "Isolation-forest scoring identified journals that are easily isolated from "
                "the amount distribution (score >= 0.62). As with all statistical screens, "
                "results are indicators requiring corroboration of business substance "
                "(plan §8.4).",
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=max((_journal_amount(journals[i]) for i in flagged_idx),
                                     default=0.0),
                supporting_figures=metrics,
                source_refs=_journal_refs(sample),
                assertions=["occurrence", "accuracy"],
                isa_refs=ISA_JE,
                suggested_procedures=[
                    "Inspect the isolated journals and confirm their business substance.",
                    "Corroborate the largest isolated amounts with independent evidence.",
                ],
                alternative_explanations=["Genuine large but legitimate transactions."],
                ai_confidence=55.0))
    return make_result(tid, "Isolation-forest journal anomalies", "statistics", "pass",
                       metrics=metrics,
                       message="No journals isolated above the anomaly threshold.")
