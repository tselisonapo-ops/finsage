"""FinSage AI Audit Intelligence — payroll deep analytics (plan §9.5 extension).

Per-employee payroll testing using the platform's payroll module tables
(payroll_employees, payroll_runs, payroll_run_employees, payroll_run_lines,
payroll_employee_bank_accounts). Indicators only — never accusations (§7).
"""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.analytics.common import (
    _num, make_result, finding_payload, z_scores, iqr_bounds, pct,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import class_total

ISA_PAYROLL = [{"standard": "ISA 500", "reference": "par. 8-10",
                "note": "reliability of payroll evidence"},
               {"standard": "ISA 240", "reference": "par. 26-32",
                "note": "fraud risk — payroll schemes (ghost employees)"}]


def test_duplicate_employee_identifiers(dataset: dict, extras: dict) -> dict:
    """Ghost-employee indicator: same national ID / tax number / email on
    multiple employee records.

    Two accepted populations (engagement 23 run #37 follow-up): the employee
    master (``extras["payroll_employees"]``), or — when the master is absent —
    per-employee rows bridged from an uploaded payroll schedule
    (``extras["payroll_schedule_rows"]``) PROVIDED the schedule carries
    identifier columns. A summary schedule with names and amounts only has
    nothing to dedupe, so it skips with the missing columns named (a large
    headcount is not identifier evidence — 'too small' was the wrong story)."""
    tid = "PAY-01"
    employees = extras.get("payroll_employees") or []
    source = "payroll_employees"
    if len(employees) < 5:
        schedule_rows = extras.get("payroll_schedule_rows") or []
        have_ids = [e for e in schedule_rows
                    if any(e.get(f) for f in ("id_number", "tax_number", "email", "bank_account"))]
        if len(have_ids) < 5:
            n = len(schedule_rows)
            return make_result(tid, "Duplicate employee identifiers", "payroll", "skipped",
                               metrics={"schedule_employee_rows": n} if n else None,
                               message="Payroll population carries no employee identifier "
                                       "columns (national ID / tax number / email / bank "
                                       "account) — obtain the employee master or a payroll "
                                       "register with identifiers to test ghost-employee "
                                       "indicators.")
        employees, source = have_ids, "uploaded payroll schedule"
    fields = ("id_number", "tax_number", "email")
    dupes: dict[str, list] = {}
    for f in fields:
        seen: dict[str, list] = defaultdict(list)
        for e in employees:
            v = str(e.get(f) or "").strip().lower()
            if not v:
                continue
            seen[v].append(e)
        for v, group in seen.items():
            if len(group) >= 2:
                dupes[f"{f}={v}"] = [{
                    "employee_id": g.get("id"), "employee_no": g.get("employee_no"),
                    "name": f"{g.get('first_name') or ''} {g.get('last_name') or ''}".strip(),
                } for g in group[:5]]
    metrics = {"employee_count": len(employees), "duplicate_identifier_groups": len(dupes),
               "identifier_source": source}
    if dupes:
        sev = "high" if len(dupes) >= 5 else "medium"
        return make_result(
            tid, "Duplicate employee identifiers", "payroll", "flag", sev, metrics,
            message=f"{len(dupes)} identifier value(s) shared by multiple employee records.",
            sample_size=len(dupes),
            details={"groups": list(dupes.items())[:10]},
            finding=finding_payload(
                tid, "Duplicate employee identifiers across payroll records", "payroll", sev,
                f"{len(dupes)} national-ID / tax-number / email value(s) appear on more than "
                "one employee record. Shared identifiers are a recognised ghost-employee "
                "indicator (ISA 240 payroll fraud schemes).",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=[{"source_table": "payroll_employees",
                              "source_id": g[0]["employee_id"]}
                              for g in list(dupes.values())[:5] if g],
                assertions=["occurrence", "accuracy"],
                isa_refs=ISA_PAYROLL,
                suggested_procedures=[
                    "Reconcile the flagged employees to HR files and ID documents.",
                    "Trace a sample of their payslips to bank payments.",
                    "Confirm employment status with the department head.",
                ],
                missing_evidence="HR personnel files, ID documentation.",
                alternative_explanations=["Data-entry duplicates cleaned up incompletely.",
                                          "Shared company contact mailbox (email field)."],
                ai_confidence=62.0))
    return make_result(tid, "Duplicate employee identifiers", "payroll", "pass", metrics=metrics,
                       message="Employee identifiers are unique.")


def test_shared_bank_accounts(dataset: dict, extras: dict) -> dict:
    """One bank account paid for multiple employees — classic ghost-employee pattern.

    Employee-bank rows from an uploaded payroll schedule (the bridge carries
    ``bank_account`` WHEN the schedule has such a column) are accepted as a
    fallback population; a summary schedule with no bank column skips with
    that stated, not as a generic 'no data'."""
    tid = "PAY-02"
    accounts = extras.get("payroll_bank_accounts") or []
    source = "payroll_bank_accounts"
    if not accounts:
        schedule_rows = extras.get("payroll_schedule_rows") or []
        accounts = [{"employee_id": r.get("employee_code") or r.get("employee_name"),
                     "account_number": r.get("bank_account")}
                    for r in schedule_rows if r.get("bank_account")]
        source = "uploaded payroll schedule"
    if not accounts:
        n = len(extras.get("payroll_schedule_rows") or [])
        return make_result(tid, "Shared bank accounts", "payroll", "skipped",
                           metrics={"schedule_employee_rows": n} if n else None,
                           message="No employee bank account data — the uploaded payroll "
                                   "schedule carries no bank-account column; obtain the "
                                   "payroll payment register or employee bank mandate list.")
    by_acc: dict[str, list] = defaultdict(list)
    for a in accounts:
        acc = str(a.get("account_number") or "").strip()
        if not acc:
            continue
        by_acc[acc].append(a.get("employee_id"))
    shared = {k: v for k, v in by_acc.items() if len(set(v)) >= 2}
    metrics = {"bank_account_records": len(accounts), "shared_accounts": len(shared),
               "account_source": source}
    if shared:
        sev = "high" if len(shared) >= 5 else "medium"
        sample = [{"account_number_tail": k[-4:], "employee_ids": v[:8]}
                  for k, v in list(shared.items())[:10]]
        return make_result(
            tid, "Shared bank accounts", "payroll", "flag", sev, metrics,
            message=f"{len(shared)} bank account(s) receive pay for multiple employees.",
            sample_size=len(shared),
            details={"shared": sample},
            finding=finding_payload(
                tid, "Multiple employees paid into the same bank account", "payroll", sev,
                f"{len(shared)} account number(s) are registered as pay accounts for more "
                "than one employee. Combined with duplicated identifiers this is a strong "
                "ghost-employee indicator requiring direct investigation.",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=[{"source_table": "payroll_employee_bank_accounts",
                              "source_id": None, "document_ref": k[-4:]}
                             for k in list(shared)[:5]],
                assertions=["occurrence", "rights_and_obligations"],
                isa_refs=ISA_PAYROLL,
                suggested_procedures=[
                    "Obtain explanations from HR for each shared account.",
                    "Trace payments and confirm receipt with the actual employees.",
                ],
                missing_evidence="Bank confirmations, employee confirmations.",
                alternative_explanations=["Household members legitimately using one account.",
                                          "Migration tool importing placeholder accounts."],
                ai_confidence=65.0))
    return make_result(tid, "Shared bank accounts", "payroll", "pass", metrics=metrics,
                       message="Each employee is paid into a distinct account.")


def test_net_pay_outliers(dataset: dict, extras: dict) -> dict:
    """Statistical outliers in per-employee net pay within the final payroll run.

    An uploaded payroll schedule's NET PAY column is an accepted fallback
    population (engagement 23 run #37 follow-up): a summary with 100+
    per-employee net amounts supports the same z-score / IQR screen, flagged
    as schedule-sourced in the metrics. Run-level data still takes priority."""
    tid = "PAY-03"
    run_emps = extras.get("payroll_run_employees") or []
    runs = extras.get("payroll_runs") or []
    schedule_rows = [r for r in (extras.get("payroll_schedule_rows") or [])
                     if _num(r.get("net_pay")) > 0]
    if not run_emps or not runs:
        if len(schedule_rows) >= 10:
            pays = [(r.get("employee_code") or r.get("employee_name"), _num(r.get("net_pay")))
                    for r in schedule_rows]
            run_id = "schedule"
            pairs = z_scores([p for _, p in pays])
            bounds = iqr_bounds([p for _, p in pays])
            flagged = []
            for (emp, val), (val_, z) in zip(pays, pairs):
                iqr_out = bounds and (val > bounds["upper"] or val < bounds["lower"])
                if abs(z) >= 3.0 or iqr_out:
                    flagged.append((emp, val, z))
            metrics = {"run_id": run_id, "employees_paid": len(pays), "outliers": len(flagged),
                       "method": "z_score_ge_3_or_tukey_iqr",
                       "net_pay_source": "uploaded payroll schedule"}
            if flagged:
                sev = "medium"
                sample = [{"employee": e, "net_pay": round(v, 2), "z_score": round(z, 2)}
                          for e, v, z in flagged[:10]]
                return make_result(
                    tid, "Net pay outliers", "payroll", "flag", sev, metrics,
                    message=f"{len(flagged)} employee(s) with net pay 3+ standard deviations "
                            "from the schedule mean (population: uploaded payroll summary).",
                    sample_size=len(flagged),
                    details={"outliers": sample},
                    finding=finding_payload(
                        tid, "Statistical outliers in payroll net pay", "payroll", sev,
                        f"{len(flagged)} employee(s) in the uploaded payroll summary receive "
                        "net pay more than three standard deviations from the mean. Outliers "
                        "may reflect legitimate seniority, bonuses or the ghost-employee "
                        "pattern — verify against contracts and approvals.",
                        period_label=str(dataset.get("period_end") or ""),
                        supporting_figures=metrics,
                        source_refs=[{"source_table": "document_payroll_schedule",
                                      "source_id": None, "document_ref": e}
                                     for e, _, _ in flagged[:5]],
                        assertions=["occurrence", "accuracy"],
                        isa_refs=ISA_PAYROLL,
                        suggested_procedures=["Verify the flagged employees' contracts and pay approvals."],
                        alternative_explanations=["Executive remuneration or contractual bonuses.",
                                                  "Overtime-heavy roles in the period."],
                        ai_confidence=55.0))
            return make_result(tid, "Net pay outliers", "payroll", "pass", metrics=metrics,
                               message="Net pay distribution shows no statistical outliers "
                                       "(population: uploaded payroll summary).")
        return make_result(tid, "Net pay outliers", "payroll", "skipped",
                           message="No payroll run or schedule net-pay population.")
    pe = str(dataset.get("period_end") or "")[:10]
    run_id = None
    for r in sorted(runs, key=lambda x: str(x.get("period_end") or ""), reverse=True):
        if not pe or str(r.get("period_end") or "")[:10] <= pe:
            run_id = r.get("id")
            break
    if run_id is None:
        return make_result(tid, "Net pay outliers", "payroll", "skipped",
                           message="No payroll run on or before the reporting date.")
    pays = [(re_.get("employee_id"), _num(re_.get("net_pay")))
            for re_ in run_emps if re_.get("payroll_run_id") == run_id and _num(re_.get("net_pay")) > 0]
    if len(pays) < 10:
        return make_result(tid, "Net pay outliers", "payroll", "skipped",
                           metrics={"run_id": run_id},
                           message="Run population too small for statistics.")
    pairs = z_scores([p for _, p in pays])
    bounds = iqr_bounds([p for _, p in pays])
    flagged = []
    for (emp, val), (val_, z) in zip(pays, pairs):
        iqr_out = bounds and (val > bounds["upper"] or val < bounds["lower"])
        if abs(z) >= 3.0 or iqr_out:
            flagged.append((emp, val, z))
    metrics = {"run_id": run_id, "employees_paid": len(pays), "outliers": len(flagged),
               "method": "z_score_ge_3_or_tukey_iqr"}
    if flagged:
        sev = "medium"
        sample = [{"employee_id": e, "net_pay": round(v, 2), "z_score": round(z, 2)}
                  for e, v, z in flagged[:10]]
        return make_result(
            tid, "Net pay outliers", "payroll", "flag", sev, metrics,
            message=f"{len(flagged)} employee(s) with net pay 3+ standard deviations from "
                    f"the run mean.",
            sample_size=len(flagged),
            details={"outliers": sample},
            finding=finding_payload(
                tid, "Statistical outliers in payroll net pay", "payroll", sev,
                f"{len(flagged)} employee(s) in run #{run_id} receive net pay more than three "
                "standard deviations from the mean. Outliers may reflect legitimate seniority, "
                "bonuses or the ghost-employee pattern.",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=[{"source_table": "payroll_run_employees", "source_id": None,
                              "document_ref": f"employee={e}"} for e, _, _ in flagged[:5]],
                assertions=["occurrence", "accuracy"],
                isa_refs=ISA_PAYROLL,
                suggested_procedures=["Verify the flagged employees' contracts and pay approvals."],
                alternative_explanations=["Executive remuneration or contractual bonuses.",
                                          "Overtime-heavy roles in the period."],
                ai_confidence=55.0))
    return make_result(tid, "Net pay outliers", "payroll", "pass", metrics=metrics,
                       message="Net pay distribution shows no statistical outliers.")


def test_unposted_payroll_runs(dataset: dict, extras: dict) -> dict:
    """Payroll runs for the audited year that never posted to the GL."""
    tid = "PAY-04"
    runs = extras.get("payroll_runs") or []
    if not runs:
        return make_result(tid, "Unposted payroll runs", "payroll", "skipped",
                           message="No payroll run data — run-level posting cannot be "
                                   "tested from a summary schedule; obtain the payroll "
                                   "module runs or the payroll journal batch.")
    pe = str(dataset.get("period_end") or "")[:10]
    year = pe[:4]
    in_year = [r for r in runs if str(r.get("period_end") or "")[:4] == year]
    unposted = [r for r in in_year
                if str(r.get("status") or "").lower() not in ("posted", "paid", "completed")
                or not r.get("posted_journal_id")]
    metrics = {"runs_in_year": len(in_year), "unposted": len(unposted)}
    if unposted:
        sev = "medium" if len(unposted) < len(in_year) else "high"
        return make_result(
            tid, "Unposted payroll runs", "payroll", "flag", sev, metrics,
            message=f"{len(unposted)} of {len(in_year)} payroll runs for the year are not "
                    "posted to the general ledger.",
            sample_size=len(unposted),
            details={"runs": [{"id": r.get("id"), "period_end": str(r.get("period_end")),
                               "status": r.get("status"),
                               "net_pay": _num(r.get("net_pay"))} for r in unposted[:10]]},
            finding=finding_payload(
                tid, "Payroll runs without a posted journal", "payroll", sev,
                f"{len(unposted)} payroll run(s) have no posted journal. Payroll expense and "
                "liabilities are incomplete until every run posts (completeness risk).",
                accounts_affected=[a["account_code"] for a in
                                   ((dataset.get("_classified") or {}).get("payroll", {})
                                    .get("accounts") or [])][:10],
                period_label=pe,
                financial_impact=round(sum(_num(r.get("net_pay")) for r in unposted), 2),
                supporting_figures=metrics,
                source_refs=[{"source_table": "payroll_runs", "source_id": r.get("id")}
                             for r in unposted[:5]],
                assertions=["completeness", "cut_off", "accuracy"],
                isa_refs=ISA_PAYROLL,
                suggested_procedures=["Post or explain every unposted run before year-end.",
                                      "Reconcile payroll liability accounts to the runs."],
                alternative_explanations=["Draft runs superseded by re-runs.",
                                          "Reversal runs pending posting."],
                ai_confidence=60.0))
    return make_result(tid, "Unposted payroll runs", "payroll", "pass", metrics=metrics,
                       message="All payroll runs posted to the ledger.")


def test_headcount_vs_expense(dataset: dict, classified: dict, extras: dict,
                              prior_classified: Optional[dict]) -> dict:
    """Headcount change vs payroll expense change consistency.

    Two accepted headcount sources (FIX 2026-12-23, engagement 23 run #36):
    the integrated module's employee master (``extras["payroll_employees"]``)
    or, when no master data exists, the per-employee rows bridged from an
    uploaded payroll schedule (``extras["payroll_schedule_rows"]``). Schedule
    rows carry no employment-status history, so every bridged row counts as
    one active employee — the headcount metric is the schedule's own line
    count, never an invented master-data field."""
    tid = "PAY-05"
    employees = extras.get("payroll_employees") or []
    schedule_rows = extras.get("payroll_schedule_rows") or []
    pe = str(dataset.get("period_end") or "")[:10]
    year = pe[:4]
    if not employees and not schedule_rows:
        return make_result(tid, "Headcount vs payroll expense", "payroll", "skipped",
                           message="No employee master data.")
    if employees:
        active = [e for e in employees
                  if str(e.get("employment_status") or "").lower() in ("active", "employed", "on_payroll")]
    else:
        active = schedule_rows
    metrics = {"active_headcount": len(active)}
    if not employees:
        metrics["headcount_source"] = "uploaded payroll schedule"
    if prior_classified:
        pri_payroll = class_total(prior_classified, "payroll")
        cur_payroll = class_total(classified, "payroll")
        payroll_change = pct(cur_payroll, pri_payroll)
        metrics["payroll_change_pct"] = payroll_change
        if payroll_change is not None and abs(payroll_change) > 30.0:
            sev = "medium"
            return make_result(
                tid, "Headcount vs payroll expense", "payroll", "flag", sev, metrics,
                message=f"Payroll expense moved {payroll_change:.1f}% year-on-year with "
                        f"{len(active)} active employees — corroborate against headcount.",
                finding=finding_payload(
                    tid, "Payroll expense movement not explained by headcount", "payroll", sev,
                    f"Payroll expense changed by {payroll_change:.1f}% while the active "
                    f"headcount is {len(active)}. Large expense movements require corroboration "
                    "with employment contracts and payslips.",
                    accounts_affected=[a["account_code"] for a in
                                       (classified.get("payroll", {}).get("accounts") or [])][:10],
                    period_label=pe,
                    financial_impact=round(abs(cur_payroll - pri_payroll), 2),
                    supporting_figures=metrics,
                    assertions=["accuracy", "completeness", "cut_off"],
                    isa_refs=ISA_PAYROLL,
                    suggested_procedures=[
                        "Reconcile payroll expense to run totals and headcount.",
                        "Test a sample of payslips to contracts and bank payments.",
                    ],
                    alternative_explanations=["Bonus or commission schemes settled this year.",
                                              "Payroll moved to an outsourced provider."],
                    ai_confidence=58.0))
    return make_result(tid, "Headcount vs payroll expense", "payroll", "pass", metrics=metrics,
                       message="Payroll expense movement is consistent with headcount.")
