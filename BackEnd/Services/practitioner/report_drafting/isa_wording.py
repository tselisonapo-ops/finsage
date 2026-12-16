"""ISA-standard wording engine.

Pure functions: a context dict in, a document dict out. No DB, no Flask, no
I/O - trivially unit-testable and safe to call from any route or service.

Document shape::

    {
        "doc_type": "audit_report",
        "title": "Independent Auditor's Report",
        "subtitle": "...",
        "meta": {...},                      # small key/value header facts
        "sections": [
            {"heading": "Opinion", "paragraphs": ["...", ...],
             "table": {"columns": [...], "rows": [[...]]} | None},
        ],
        "footer": {"signatory": ..., "date": ..., ...},
    }

Missing context values degrade gracefully: optional narrative parts are
omitted, and identity fields that are genuinely unknown render as
"[TO BE COMPLETED: ...]" so a human must look at them before signature.
"""
from __future__ import annotations

from datetime import date

# ─────────────────────────────────────────────────────────────────────────────
# helpers
# ─────────────────────────────────────────────────────────────────────────────


def _s(value, default=""):
    if value is None:
        return default
    return str(value)


def _money(value):
    """Format a number as an amount string; None/'' -> 'nil'."""
    if value in (None, "", "nil"):
        return "nil"
    try:
        f = float(value)
    except (TypeError, ValueError):
        return _s(value)
    if f == 0:
        return "nil"
    return f"{f:,.2f}"


def _fmt_date(value):
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value.strftime("%d %B %Y")
    return _s(value)


def _period_label(eng):
    """'for the year ended 31 December 2025' style label."""
    end = _fmt_date(eng.get("period_end")) or _s(eng.get("fiscal_year"))
    if not end:
        return "for the period under audit"
    if _s(eng.get("period_start")):
        return f"for the period from {_fmt_date(eng.get('period_start'))} to {end}"
    return f"for the year ended {end}"


def _client(eng):
    return _s(eng.get("client_name")) or "[TO BE COMPLETED: client name]"


def _framework(eng):
    return _s(eng.get("framework")) or "International Financial Reporting Standards (IFRS)"


def _sec(heading, paragraphs, table=None):
    return {"heading": heading, "paragraphs": paragraphs, "table": table}


def _doc(doc_type, title, subtitle, sections, meta=None, footer=None):
    return {
        "doc_type": doc_type,
        "title": title,
        "subtitle": subtitle,
        "meta": meta or {},
        "sections": sections,
        "footer": footer or {},
    }


# ─────────────────────────────────────────────────────────────────────────────
# 1. Engagement letter (ISA 210) - stage: acceptance
# ─────────────────────────────────────────────────────────────────────────────


def engagement_letter(ctx) -> dict:
    eng = ctx.get("engagement") or {}
    client = _client(eng)
    period = _period_label(eng)
    fw = _framework(eng)
    today = _fmt_date(ctx.get("report_date") or date.today())
    partner = _s((eng.get("team") or {}).get("partner")) or "[TO BE COMPLETED: engagement partner]"

    sections = [
        _sec("Introduction", [
            f"We are pleased to confirm our acceptance and our understanding of this audit "
            f"engagement by means of this letter. Our audit will be conducted with the "
            f"objective of our expressing an opinion on the financial statements of {client} "
            f"{period}.",
        ]),
        _sec("The scope of our audit", [
            f"We will audit the financial statements of {client}, which comprise the statement "
            f"of financial position as at {(_fmt_date(eng.get('period_end')) or '[TO BE COMPLETED: period end]')}, "
            f"and the statement of profit or loss and other comprehensive income, the statement "
            f"of changes in equity and the statement of cash flows {period}, and notes to the "
            f"financial statements, including a summary of significant accounting policies.",
            "In our audit we will comply with International Standards on Auditing (ISAs). Those "
            "Standards require that we comply with ethical requirements and plan and perform the "
            f"audit to obtain reasonable assurance about whether the financial statements are free "
            f"from material misstatement, whether caused by error or fraud. Our audit will be "
            f"performed on the basis that the financial statements have been prepared in "
            f"accordance with {fw}.",
            "An audit involves performing procedures to obtain audit evidence about the amounts "
            "and disclosures in the financial statements. The procedures selected depend on our "
            "judgment, including the assessment of the risks of material misstatement, whether "
            "due to fraud or error. An audit also includes evaluating the appropriateness of "
            "accounting policies used and the reasonableness of accounting estimates made, as "
            "well as evaluating the overall presentation of the financial statements.",
            "Because of the inherent limitations of an audit, together with the inherent "
            "limitations of internal control, there is an unavoidable risk that some material "
            "misstatements may not be detected, even though the audit is properly planned and "
            "performed in accordance with the ISAs.",
        ]),
        _sec("Responsibilities of management and identification of applicable financial reporting framework", [
            f"Our audit will be conducted on the assumption that you will fulfil your management "
            f"responsibilities. Management is responsible for the preparation and fair presentation "
            f"of the financial statements in accordance with {fw}, for such internal control as "
            f"management determines is necessary to enable the preparation of financial statements "
            f"that are free from material misstatement, whether due to error or fraud, for "
            f"identifying and ensuring that the entity complies with the laws and regulations "
            f"applicable to its activities, and for the accuracy and completeness of the accounting "
            f"records and related information upon which the financial statements are based.",
        ]),
        _sec("Responsibilities of the auditor", [
            "We will conduct our audit in accordance with ISAs and will provide you with an "
            "independent auditor's report thereon. Our report will state our opinion on the "
            "financial statements and, where required, communicate other matters arising from "
            "the audit. We will also communicate to you, in a management letter or otherwise, "
            "significant deficiencies in internal control identified during the audit, together "
            "with other matters of interest.",
        ]),
        _sec("Access to records and information", [
            "You will provide us, in sufficient time, with all records and information, including "
            "electronic records, that we require for the proper performance of our audit, and will "
            "provide unrestricted access to persons within the entity from whom we determine it "
            "necessary to obtain audit evidence.",
        ]),
        _sec("Fees", [
            f"Our fees for the audit are based on the time required by the individuals assigned to "
            f"the engagement plus direct expenses. [TO BE COMPLETED: fee basis and amount]. The "
            f"fee is exclusive of statutory value added tax and disbursements.",
        ]),
        _sec("Confirmation of engagement", [
            "Please sign and return the attached copy of this letter to let us know that it is in "
            "accordance with your understanding of the terms of the audit engagement. If the terms "
            "of this letter are not consistent with your understanding, or if you require further "
            "information, please write to us.",
        ]),
    ]
    meta = {
        "Client": client,
        "Period": period.strip("for the "),
        "Framework": fw,
        "Date of letter": today,
    }
    return _doc(
        "engagement_letter",
        "Engagement Letter",
        f"Audit engagement terms - {client}",
        sections,
        meta=meta,
        footer={"prepared_by": partner, "date": today,
                "note": "Signed for and on behalf of the auditor: " + partner},
    )


# ─────────────────────────────────────────────────────────────────────────────
# 2. Audit strategy & planning memorandum (ISA 300) - stage: planning
# ─────────────────────────────────────────────────────────────────────────────


def audit_strategy_memo(ctx) -> dict:
    eng = ctx.get("engagement") or {}
    client = _client(eng)
    period = _period_label(eng)
    mat = ctx.get("materiality") or {}
    risks = ctx.get("risks") or []
    team = eng.get("team") or {}

    risk_lines = []
    for r in risks:
        risk_lines.append(
            f"Risk {(_s(r.get('ref')) or '-')} ({_s(r.get('rating')) or 'unrated'}): "
            f"{_s(r.get('area'))} - {_s(r.get('description'))}"
        )

    sections = [
        _sec("Engagement background", [
            f"This memorandum records the overall audit strategy and the audit plan for the audit "
            f"of {client} {period}, prepared in accordance with ISA 300 (Planning an Audit of "
            f"Financial Statements). The strategy establishes the scope, timing and direction of "
            f"the audit and guides the development of the more detailed audit plan.",
        ]),
        _sec("Understanding the entity and its environment", [
            f"The audit team has obtained an understanding of {client} and its environment, "
            f"including its internal control, sufficient to identify and assess the risks of "
            f"material misstatement, whether due to fraud or error (ISA 315 (Revised)). The "
            f"applicable financial reporting framework is {_framework(eng)}.",
        ]),
        _sec("Materiality", [
            f"Overall materiality has been set at {_money(mat.get('overall'))} "
            f"({_s(mat.get('basis')) or 'a benchmark judged appropriate for the entity'}), "
            f"performance materiality at {_money(mat.get('performance'))}, and the clearly "
            f"trivial threshold at {_money(mat.get('clearly_trivial'))}, subject to approval "
            f"recorded in the materiality memorandum (ISA 320).",
        ]),
        _sec("Significant risks identified at planning", [
            "The following significant risks and their planned responses were carried into the "
            "audit plan:" if risk_lines else
            "No significant risks beyond normal inherent risk were identified at the date of "
            "this memorandum.",
        ] + risk_lines),
        _sec("Audit resourcing and timing", [
            f"The engagement team is led by {_s(team.get('manager')) or '[TO BE COMPLETED: manager]'} "
            f"under the responsibility of {_s(team.get('partner')) or '[TO BE COMPLETED: partner]'}. "
            f"Fieldwork is scheduled to follow the completion of the client's year-end close, and "
            f"analytics over full populations are run before detailed testing so that detailed "
            f"procedures are directed to the risks that the analytics identified.",
        ]),
    ]
    return _doc(
        "audit_strategy_memo",
        "Audit Strategy and Planning Memorandum",
        f"{client} - {period.strip('for the ')}",
        sections,
        meta={"Client": client, "Period": period.strip("for the "),
              "Standard": "ISA 300 - Planning an Audit of Financial Statements"},
    )


# ─────────────────────────────────────────────────────────────────────────────
# 3. Materiality memorandum (ISA 320) - stage: planning
# ─────────────────────────────────────────────────────────────────────────────


def materiality_memo(ctx) -> dict:
    eng = ctx.get("engagement") or {}
    mat = ctx.get("materiality") or {}
    client = _client(eng)
    overall = mat.get("overall")
    perf = mat.get("performance")
    trivial = mat.get("clearly_trivial")
    basis = _s(mat.get("basis")) or "a benchmark judged appropriate in the circumstances of the entity"

    rows = [
        ["Overall materiality", _money(overall), "Errors below this amount are not expected to influence the economic decisions of users"],
        ["Performance materiality", _money(perf), "Set to reduce to an acceptably low level the probability that the aggregate of uncorrected and undetected misstatements exceeds overall materiality"],
        ["Clearly trivial threshold", _money(trivial), "Misstatements below this amount are clearly trivial and will not be accumulated"],
    ]
    sections = [
        _sec("Purpose", [
            "This memorandum documents the determination of materiality for the audit, in "
            "accordance with ISA 320 (Materiality in Planning and Performing an Audit). "
            "Materiality is used in identifying and assessing the risks of material "
            "misstatement, in determining the nature, timing and extent of further audit "
            "procedures, and in evaluating the effect of uncorrected misstatements on the "
            "financial statements.",
        ]),
        _sec("Benchmark selection", [
            f"The benchmark selected is {basis}. This benchmark reflects the common information "
            f"needs of users of {_client(eng)}'s financial statements and the stability of the "
            f"entity's operations.",
        ]),
        _sec("Determination of materiality levels", [
            "Materiality has been determined as follows:",
        ], {"columns": ["Level", "Amount", "Basis / use"], "rows": rows}),
        _sec("Revision of materiality", [
            "Materiality will be revised if the auditor becomes aware of information during the "
            "audit that would have led to a different determination had the information been "
            "available at planning, and the effect of the revision on the audit strategy and "
            "partially completed audit procedures will be evaluated (ISA 320.12-13).",
        ]),
    ]
    return _doc(
        "materiality_memo",
        "Materiality Memorandum",
        f"{client} - determination of materiality",
        sections,
        meta={"Client": client, "Overall materiality": _money(overall),
              "Performance materiality": _money(perf)},
    )


# ─────────────────────────────────────────────────────────────────────────────
# 4. Risk assessment & response memorandum (ISA 315 / 330) - stage: risk_assessment
# ─────────────────────────────────────────────────────────────────────────────


def risk_assessment_memo(ctx) -> dict:
    eng = ctx.get("engagement") or {}
    risks = ctx.get("risks") or []
    client = _client(eng)

    rows = []
    for r in risks:
        rows.append([
            _s(r.get("ref")) or "-",
            _s(r.get("area")) or "-",
            _s(r.get("description")) or "-",
            (_s(r.get("rating")) or "unrated").upper(),
            _s(r.get("response")) or "Response to be planned",
            _s(r.get("status")) or "open",
        ])
    sections = [
        _sec("Purpose", [
            f"This memorandum documents the identification and assessment of the risks of "
            f"material misstatement for {client}, performed in accordance with ISA 315 "
            f"(Revised 2019) (Identifying and Assessing the Risks of Material Misstatement), "
            f"and the planned responses required by ISA 330 (The Auditor's Responses to "
            f"Assessed Risks).",
        ]),
        _sec("Source of the assessment", [
            "Risks recorded in the risk register below originate from the engagement's own "
            "analytics: full-population scans of the accounting records (AI Audit Intelligence) "
            "produce scored anomalies which, once reviewed and accepted by the engagement team, "
            "are carried into the register so that every planned procedure is traceable to an "
            "assessed risk.",
        ]),
        _sec("Risk register and planned responses", [
            "Each significant risk must carry at least one planned procedure before fieldwork "
            "may conclude; the system's readiness report enforces this coverage rule.",
        ], {"columns": ["Ref", "Area", "Description", "Rating", "Planned response", "Status"],
            "rows": rows} if rows else None),
    ]
    if not rows:
        sections[-1]["paragraphs"].append(
            "The risk register is currently empty. Run AI Audit Intelligence over the closed "
            "books, review and accept its findings, and convert accepted findings into risk "
            "register entries so that this memorandum can be completed."
        )
    return _doc(
        "risk_assessment_memo",
        "Risk Assessment and Response Memorandum",
        f"{client} - ISA 315 / ISA 330",
        sections,
        meta={"Client": client, "Risks recorded": str(len(risks))},
    )


# ─────────────────────────────────────────────────────────────────────────────
# 5. Procedure working paper (ISA 330) - stage: fieldwork
# ─────────────────────────────────────────────────────────────────────────────


def procedure_writeup(ctx) -> dict:
    p = ctx.get("procedure") or {}
    eng = ctx.get("engagement") or {}
    title = _s(p.get("description")) or "Audit procedure"
    sections = [
        _sec("Objective and procedure", [
            f"{title}",
            f"Procedure type: {_s(p.get('procedure_type')) or 'substantive'}. "
            f"Assertion tested: {_s(p.get('assertion')) or 'as applicable'}. "
            f"Linked risk: {_s(p.get('risk_ref')) or 'unassigned'}.",
        ]),
        _sec("Sample and method", [
            f"Sample size: {_s(p.get('sample_size')) or 'not applicable'}; selection method: "
            f"{_s(p.get('sample_method')) or 'not applicable'}. Where sampling is used the "
            f"selection and evaluation follow ISA 530 (Audit Sampling).",
        ]),
        _sec("Work performed and results", [
            _s(p.get("result_summary")) or "Work performed and results to be recorded by the "
            "engagement team before this working paper can be marked complete.",
        ]),
    ]
    return _doc(
        "procedure_working_paper",
        "Audit Procedure Working Paper",
        f"{_client(eng)} - {title[:80]}",
        sections,
        meta={"Client": _client(eng), "Status": _s(p.get("status")) or "planned"},
    )


# ─────────────────────────────────────────────────────────────────────────────
# 6. Finding write-up - 5 elements (ISA 450 / 265) - stage: fieldwork
# ─────────────────────────────────────────────────────────────────────────────


def finding_writeup(ctx) -> dict:
    f = ctx.get("finding") or {}
    eng = ctx.get("engagement") or {}
    sev = (_s(f.get("severity")) or _s(f.get("risk_rating")) or "medium").lower()
    five = [
        ("Condition", _s(f.get("description")) or "The condition observed is to be described here."),
        ("Criteria", _s(f.get("criteria")) or "The criteria against which the condition was evaluated (applicable financial reporting framework, internal control expectations, laws or regulations)."),
        ("Cause", _s(f.get("cause")) or "The cause of the condition is to be established with the client."),
        ("Effect", _s(f.get("effect")) or f"The potential effect on the financial statements, measured against materiality of {_money((ctx.get('materiality') or {}).get('overall'))}."),
        ("Recommendation", _s(f.get("recommendation")) or "The recommendation to be agreed with management."),
    ]
    sections = [
        _sec("Finding summary", [
            f"{_s(f.get('ref')) or '-'} ({sev.upper()}): {_s(f.get('title')) or 'Audit finding'}. "
            f"Source: {_s(f.get('source')) or 'audit fieldwork'}. Status: {_s(f.get('status')) or 'open'}.",
        ]),
    ]
    for name, text in five:
        sections.append(_sec(name, [text]))
    amount = f.get("amount")
    if amount not in (None, "", 0, "0"):
        sections.append(_sec("Quantification", [
            f"The misstatement associated with this finding is quantified at {_money(amount)}, "
            f"which the engagement team evaluates against materiality and performance "
            f"materiality in the misstatement summary schedule (ISA 450).",
        ]))
    return _doc(
        "finding_writeup",
        "Audit Finding",
        f"{_client(eng)} - {(_s(f.get('title')) or 'Finding')[:80]}",
        sections,
        meta={"Client": _client(eng), "Severity": sev.upper(),
              "Status": _s(f.get("status")) or "open"},
    )


# ─────────────────────────────────────────────────────────────────────────────
# 7. Misstatement summary schedule (ISA 450) - stage: evaluation
# ─────────────────────────────────────────────────────────────────────────────


def misstatement_schedule(ctx) -> dict:
    eng = ctx.get("engagement") or {}
    mis = ctx.get("misstatements") or {}
    items = mis.get("items") or []
    total = mis.get("uncorrected_total")
    mat = ctx.get("materiality") or {}
    overall = mat.get("overall")
    perf = mat.get("performance")

    rows = []
    for it in items:
        rows.append([
            _s(it.get("ref")) or "-",
            _s(it.get("description")) or _s(it.get("title")) or "-",
            _money(it.get("amount")),
            _s(it.get("adjustment_status")) or "unadjusted",
            _s(it.get("severity")) or "-",
        ])
    try:
        ratio = (float(total or 0) / float(overall)) * 100 if overall else None
        ratio_txt = f"{ratio:.1f}% of overall materiality" if ratio is not None else "not calculable (materiality not set)"
    except (TypeError, ValueError, ZeroDivisionError):
        ratio_txt = "not calculable"
    sections = [
        _sec("Purpose", [
            "This schedule summarises misstatements identified during the audit and evaluates "
            "their effect in accordance with ISA 450 (Evaluation of Misstatements Identified "
            "during the Audit). Misstatements arise from differences identified by the audit "
            "analytics, from the audit findings and from adjustments proposed to management.",
        ]),
        _sec("Schedule of misstatements", [], {"columns": ["Ref", "Description", "Amount", "Adjustment status", "Severity"], "rows": rows} if rows else None),
        _sec("Evaluation against materiality", [
            f"Total uncorrected misstatements: {_money(total)} ({ratio_txt}).",
            f"Overall materiality: {_money(overall)}; performance materiality: {_money(perf)}.",
            "The engagement team evaluates whether the aggregate of uncorrected misstatements "
            "is material, and if material the financial statements must be adjusted or the "
            "opinion modified (ISA 450.13-14, ISA 705).",
        ]),
    ]
    if not rows:
        sections[1]["paragraphs"].append(
            "No misstatements have been recorded. Once audit findings carry amounts and "
            "adjustments remain unposted, they are listed here automatically."
        )
    return _doc(
        "misstatement_schedule",
        "Summary of Misstatements",
        f"{_client(eng)} - ISA 450 evaluation",
        sections,
        meta={"Client": _client(eng), "Uncorrected total": _money(total)},
    )


# ─────────────────────────────────────────────────────────────────────────────
# 8. Completion & conclusion memorandum (ISA 330/450/570) - stage: completion
# ─────────────────────────────────────────────────────────────────────────────


def conclusion_memo(ctx) -> dict:
    eng = ctx.get("engagement") or {}
    conc = ctx.get("conclusion") or {}
    mis = ctx.get("misstatements") or {}
    opinion = ctx.get("opinion") or {}
    client = _client(eng)
    gc = conc.get("going_concern")
    gc_basis = _s(conc.get("going_concern_basis")) or ""

    sections = [
        _sec("Completion review", [
            f"This memorandum records the engagement team's conclusions on the audit of "
            f"{client} {_period_label(eng)}, before the auditor's report is drafted, in "
            f"accordance with the ISAs (ISA 330, ISA 450 and, where relevant, ISA 570).",
        ]),
        _sec("Misstatements", [
            f"Uncorrected misstatements total {_money(mis.get('uncorrected_total'))} against "
            f"overall materiality of {_money((ctx.get('materiality') or {}).get('overall'))}. "
            f"The team's evaluation is recorded in the misstatement summary schedule.",
        ]),
        _sec("Sufficiency of audit evidence", [
            _s(conc.get("evidence_sufficiency")) or
            "The engagement team has obtained sufficient appropriate audit evidence on which "
            "to base the opinion. Where limitations exist they are described below and drive "
            "the type of opinion.",
        ]),
        _sec("Going concern", [
            (f"The team's conclusion on going concern is: {gc}. {gc_basis}" if gc is not None and gc_basis
             else (f"The team assessed going concern and concluded: {gc}." if gc is not None else
                    "The going concern assessment is to be completed by the engagement team (ISA 570).")),
        ]),
        _sec("Opinion", [
            f"Recommended opinion: {(_s(opinion.get('type')) or 'to be determined').upper()}. "
            f"{_s(opinion.get('basis')) or ''}".strip(),
        ]),
    ]
    return _doc(
        "conclusion_memo",
        "Completion and Conclusion Memorandum",
        f"{client} - conclusions before reporting",
        sections,
        meta={"Client": client, "Recommended opinion": _s(opinion.get("type")) or "TBD"},
    )


# ─────────────────────────────────────────────────────────────────────────────
# 9. Independent auditor's report (ISA 700 / 705 / 706 / 701 / 570 / 260)
#    stage: reporting
# ─────────────────────────────────────────────────────────────────────────────

_OPINION_TITLES = {
    "unmodified": "Independent Auditor's Report",
    "qualified": "Independent Auditor's Report",
    "adverse": "Independent Auditor's Report",
    "disclaimer": "Independent Auditor's Report",
}


def _addressee(ctx):
    eng = ctx.get("engagement") or {}
    addr = _s(eng.get("client_address")) or "[TO BE COMPLETED: client address]"
    return f"To the Shareholders of {_client(eng)}\n{addr}"


def _basis_paragraph(ctx):
    eng = ctx.get("engagement") or {}
    return (
        f"We have audited the financial statements of {_client(eng)}, which comprise the "
        f"statement of financial position as at {(_fmt_date(eng.get('period_end')) or '[TO BE COMPLETED: period end]')}, "
        f"and the statement of profit or loss and other comprehensive income, the statement of "
        f"changes in equity and the statement of cash flows {_period_label(eng)}, and notes to "
        f"the financial statements, including a summary of significant accounting policies."
    )


def _responsibilities_sections(ctx):
    eng = ctx.get("engagement") or {}
    fw = _framework(eng)
    management = _sec("Responsibilities of management and those charged with governance for the financial statements", [
        "Management is responsible for the preparation and fair presentation of the financial "
        "statements in accordance with the applicable financial reporting framework, and for "
        "such internal control as management determines is necessary to enable the preparation "
        "of financial statements that are free from material misstatement, whether due to "
        "fraud or error.",
        "In preparing the financial statements, management is responsible for assessing the "
        "entity's ability to continue as a going concern, disclosing, as applicable, matters "
        "related to going concern and using the going concern basis of accounting unless "
        "management either intends to liquidate the entity or to cease operations, or has no "
        "realistic alternative but to do so.",
        "Those charged with governance are responsible for overseeing the entity's financial "
        "reporting process.",
    ])
    auditor = _sec("Auditor's responsibilities for the audit of the financial statements", [
        "Our objectives are to obtain reasonable assurance about whether the financial "
        "statements as a whole are free from material misstatement, whether due to fraud or "
        "error, and to issue an auditor's report that includes our opinion. Reasonable "
        "assurance is a high level of assurance but is not a guarantee that an audit conducted "
        "in accordance with ISAs will always detect a material misstatement when it exists.",
        "As part of an audit in accordance with ISAs, we exercise professional judgment and "
        "maintain professional skepticism throughout the audit. We also identify and assess "
        "the risks of material misstatement of the financial statements, whether due to fraud "
        "or error, design and perform audit procedures responsive to those risks, and obtain "
        "audit evidence that is sufficient and appropriate to provide a basis for our opinion. "
        "The risk of not detecting a material misstatement resulting from fraud is higher than "
        "for one resulting from error, as fraud may involve collusion, forgery, intentional "
        "omissions, misrepresentations, or the override of internal control.",
        "We communicate with those charged with governance regarding, among other matters, the "
        "planned scope and timing of the audit and significant audit findings, including any "
        "significant deficiencies in internal control that we identify during our audit.",
    ])
    fw_ref = _sec("Reference to the applicable financial reporting framework", [
        f"The financial statements have been prepared in accordance with {fw}.",
    ])
    return management, auditor, fw_ref


def audit_report(ctx) -> dict:
    """Render the full independent auditor's report for the chosen opinion.

    ctx['opinion'] supplies:
        type:        unmodified | qualified | adverse | disclaimer
        basis:       narrative basis paragraph(s) for the modification
        eom:         list of emphasis-of-matter items (ISA 706)
        kam:         list of key audit matters (ISA 701) - {title, description, response}
        going_concern_note: text when ISA 570 disclosure is required in a separate section
    """
    eng = ctx.get("engagement") or {}
    op = ctx.get("opinion") or {}
    otype = (_s(op.get("type")) or "unmodified").lower()
    if otype in ("unqualified", "clean"):
        otype = "unmodified"
    fw = _framework(eng)
    client = _client(eng)
    period_end = _fmt_date(eng.get("period_end")) or "[TO BE COMPLETED: period end]"
    auditor = _s(ctx.get("auditor_name")) or "[TO BE COMPLETED: audit firm name]"
    report_date = _fmt_date(ctx.get("report_date") or date.today())
    location = _s(ctx.get("auditor_location")) or "[TO BE COMPLETED: city]"
    partner = _s((eng.get("team") or {}).get("partner")) or "[TO BE COMPLETED: engagement partner]"

    sections = []
    # ── Opinion section (ISA 700.21-24; ISA 705 for modified opinions) ──
    if otype == "unmodified":
        op_paras = [
            _basis_paragraph(ctx),
            f"In our opinion, the accompanying financial statements present fairly, in all "
            f"material respects, the financial position of {client} as at {period_end}, and its "
            f"financial performance and its cash flows {(_period_label(eng))}, in accordance with {fw}.",
        ]
    elif otype == "qualified":
        op_paras = [
            _basis_paragraph(ctx),
            f"In our opinion, except for the possible effects of the matters described in the "
            f"Basis for Qualified Opinion section of our report, the accompanying financial "
            f"statements present fairly, in all material respects, the financial position of "
            f"{client} as at {period_end}, and its financial performance and its cash flows "
            f"{_period_label(eng)}, in accordance with {fw}.",
            "We believe that the audit evidence we have obtained is sufficient and appropriate "
            "to provide a basis for our qualified audit opinion.",
        ]
    elif otype == "adverse":
        op_paras = [
            _basis_paragraph(ctx),
            f"In our opinion, because of the significance of the matters described in the Basis "
            f"for Adverse Opinion section of our report, the accompanying financial statements "
            f"do not present fairly the financial position of {client} as at {period_end}, nor "
            f"its financial performance or its cash flows {_period_label(eng)}, in accordance "
            f"with {fw}.",
        ]
    else:  # disclaimer
        op_paras = [
            _basis_paragraph(ctx),
            f"We do not express an opinion on the accompanying financial statements of {client}. "
            f"Because of the significance of the matters described in the Basis for Disclaimer "
            f"of Opinion section of our report, we have not been able to obtain sufficient "
            f"appropriate audit evidence to provide a basis for an audit opinion on these "
            f"financial statements in accordance with {fw}.",
        ]
    sections.append(_sec("Opinion", op_paras))

    # ── Basis for Opinion (every report carries it, ISA 700.26) ──
    basis_head = {
        "unmodified": "Basis for Opinion",
        "qualified": "Basis for Qualified Opinion",
        "adverse": "Basis for Adverse Opinion",
        "disclaimer": "Basis for Disclaimer of Opinion",
    }[otype]
    basis_body = [
        f"We conducted our audit in accordance with International Standards on Auditing (ISAs). "
        f"Our responsibilities under those Standards are further described in the Auditor's "
        f"Responsibilities for the Audit of the Financial Statements section of our report. We "
        f"are independent of {client} in accordance with the ethical requirements that are "
        f"relevant to our audit of the financial statements, and we have fulfilled our other "
        f"ethical responsibilities in accordance with those requirements.",
    ]
    for extra in (op.get("basis_paragraphs") or []):
        basis_body.append(_s(extra))
    if otype == "unmodified":
        basis_body.append(
            "We believe that the audit evidence we have obtained is sufficient and appropriate "
            "to provide a basis for our opinion."
        )
    sections.append(_sec(basis_head, basis_body))

    # ── Going concern (ISA 570) when flagged ──
    if op.get("going_concern_note"):
        sections.append(_sec("Going Concern", [_s(op.get("going_concern_note"))]))

    # ── Key audit matters (ISA 701), not for disclaimer ──
    if otype != "disclaimer":
        kam = op.get("kam") or []
        if kam:
            kam_paras = [
                f"{_s(k.get('title'))}: {_s(k.get('description'))} "
                f"How the matter was addressed: {_s(k.get('response'))}."
                for k in kam
            ]
            sections.append(_sec("Key Audit Matters", [
                "Key audit matters are those matters that, in our professional judgment, were of "
                "most significance in our audit of the financial statements of the current "
                "period. These matters were addressed in the context of our audit of the "
                "financial statements as a whole, and in forming our opinion thereon, and we do "
                "not provide a separate opinion on these matters.",
            ] + kam_paras))

    # ── Responsibilities ──
    management, auditor_resp, fw_ref = _responsibilities_sections(ctx)
    sections.append(management)
    if otype == "disclaimer":
        sections.append(_sec("Auditor's Responsibilities for the Audit of the Financial Statements", [
            "Our responsibility is to conduct an audit in accordance with ISAs and to issue an "
            "auditor's report. However, because of the matters described in the Basis for "
            "Disclaimer of Opinion section of our report, we were not able to obtain sufficient "
            "appropriate audit evidence to provide a basis for an audit opinion on the "
            "financial statements.",
        ]))
        sections.append(fw_ref)
    else:
        sections.append(fw_ref)
        sections.append(auditor_resp)

    # ── Communication with those charged with governance (ISA 260) ──
    sections.append(_sec("Communication with those charged with governance", [
        "We have communicated with those charged with governance regarding, among other "
        "matters, the planned scope and timing of the audit and significant audit findings, "
        "including any significant deficiencies in internal control that we identified during "
        "our audit.",
    ]))

    meta = {
        "Client": client,
        "Period ended": period_end,
        "Framework": fw,
        "Opinion": otype.upper(),
        "Standard": "ISA 700 (Revised) with ISA 705 modifications as applicable",
    }
    return _doc(
        "audit_report",
        _OPINION_TITLES[otype],
        f"{client} - {_period_label(eng).strip('for the ')}",
        sections,
        meta=meta,
        footer={
            "auditor": auditor,
            "signatory": partner,
            "location": location,
            "date": report_date,
            "note": (f"{auditor}\n{location}\n{report_date}\n"
                     f"Signed by: {partner}"),
        },
    )


# ─────────────────────────────────────────────────────────────────────────────
# 10. Management letter (ISA 265) - stage: reporting
# ─────────────────────────────────────────────────────────────────────────────


def management_letter(ctx) -> dict:
    eng = ctx.get("engagement") or {}
    findings = ctx.get("findings") or []
    client = _client(eng)
    period_end = _fmt_date(eng.get("period_end")) or "[TO BE COMPLETED: period end]"
    partner = _s((eng.get("team") or {}).get("partner")) or "[TO BE COMPLETED: engagement partner]"

    rows = []
    for f in findings:
        rows.append([
            _s(f.get("ref")) or "-",
            _s(f.get("title")) or _s(f.get("description"))[:80] or "-",
            (_s(f.get("severity")) or "-").upper(),
            _s(f.get("recommendation")) or "-",
        ])
    sections = [
        _sec("Purpose of this letter", [
            f"In planning and performing our audit of the financial statements of {client} as "
            f"at and for the year ended {period_end}, in accordance with International "
            f"Standards on Auditing (ISAs), we have considered {client}'s internal control in "
            f"order to determine the audit procedures that are appropriate in the "
            f"circumstances. This letter does not affect our report dated separately on the "
            f"financial statements.",
            "The purpose of this letter is to make you aware of matters which, in our "
            "professional judgment, may be relevant to your entity's financial statements and "
            "internal control. It is issued in accordance with ISA 265 (Communicating "
            "Deficiencies in Internal Control to Those Charged with Governance and "
            "Management).",
        ]),
        _sec("Significant deficiencies in internal control observed during the audit", [
            "Each deficiency below is stated with its significance and a recommendation for "
            "improvement. We would be pleased to discuss any of these matters with you.",
        ], {"columns": ["Ref", "Observation", "Significance", "Recommendation"], "rows": rows} if rows else None),
    ]
    if not rows:
        sections[1]["paragraphs"].append(
            "No significant deficiencies were identified during the current audit that warrant "
            "communication under ISA 265."
        )
    return _doc(
        "management_letter",
        "Management Letter",
        f"{client} - internal control observations",
        sections,
        meta={"Client": client, "Period ended": period_end, "Findings communicated": str(len(rows))},
        footer={"signatory": partner, "date": _fmt_date(ctx.get("report_date") or date.today())},
    )


# ─────────────────────────────────────────────────────────────────────────────
# flattener
# ─────────────────────────────────────────────────────────────────────────────


def render_plain(doc: dict) -> str:
    """Flatten a document dict to plain text (for previews, PDFs and .txt export)."""
    lines = [doc.get("title") or "", doc.get("subtitle") or "", ""]
    for k, v in (doc.get("meta") or {}).items():
        lines.append(f"{k}: {v}")
    if doc.get("meta"):
        lines.append("")
    for sec in doc.get("sections") or []:
        lines.append(sec.get("heading") or "")
        lines.append("")
        for p in sec.get("paragraphs") or []:
            lines.append(_s(p))
            lines.append("")
        t = sec.get("table")
        if t and t.get("rows"):
            cols = t.get("columns") or []
            widths = [max([len(_s(c))] + [len(_s(r[i])) for r in t["rows"] if i < len(r)])
                      for i, c in enumerate(cols)]
            lines.append("  ".join(_s(c).ljust(widths[i]) for i, c in enumerate(cols)))
            lines.append("  ".join("-" * widths[i] for i in range(len(cols))))
            for r in t["rows"]:
                lines.append("  ".join(_s(r[i]).ljust(widths[i]) if i < len(r) else ""
                                       for i in range(len(cols))))
            lines.append("")
    f = doc.get("footer") or {}
    if f:
        lines.append("")
        for k, v in f.items():
            lines.append(f"{k}: {_s(v)}")
    return "\n".join(lines).rstrip() + "\n"
