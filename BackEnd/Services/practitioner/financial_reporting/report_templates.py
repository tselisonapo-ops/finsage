"""FinSage AAR — jurisdiction-aware report templates for Financial Reporting.

Holds the canonical management-financial-report template definitions for the
three operating jurisdictions of the FinSage AAR module — Lesotho (LS),
Botswana (BW) and South Africa (ZA). Each template declares the applicable
reporting frameworks, the ordered report sections, the opinion / basis-for-
preparation paragraphs, and the signing block.

The templates are deliberately realistic for a *management financial report*
(as opposed to a statutory audit opinion): they frame the report as a
compilation / management-prepared statement under IFRS or IFRS for SMEs, with
jurisdiction-specific regulator references (LRA / BURS / CIPC & IFRS adoption
notes).

Two helpers are exposed:

  * ``get_template(jurisdiction, report_format)``  -> dict
      Returns the template for a jurisdiction, with the ``report_sections``
      narrowed to those flagged for the requested ``report_format``
      (``concise`` or ``detailed``). Falls back to the LS template when the
      jurisdiction code is unknown.

  * ``seed_templates_sql()`` -> str
      Returns a single SQL string that idempotently INSERTs every template
      into the ``report_templates`` table (per-firm schema). Idempotency is
      achieved with ``WHERE NOT EXISTS`` keyed on
      ``(company_id, jurisdiction, engagement_type)`` so re-running the seed
      never duplicates rows. The string uses ``%s`` placeholders for the
      per-company ``company_id`` and ``{schema}`` is left as a literal token
      the caller substitutes (matching how ``aar_schema.sql`` is templated).
"""
from __future__ import annotations

from typing import Any


# ─────────────────────────────────────────────────────────────────────────────
# Jurisdiction template registry
#
# report_sections entries carry a ``formats`` list selecting which report
# formats include that section (``["concise","detailed"]`` or
# ``["detailed"]``). ``get_template`` narrows the list to the requested
# format so the caller gets exactly the sections it should render.
# ─────────────────────────────────────────────────────────────────────────────
JURISDICTION_TEMPLATES: dict = {
    "LS": {
        "name": "Lesotho — Management Financial Report",
        "jurisdiction": "LS",
        "frameworks": ["IFRS", "IFRS for SMEs"],
        "report_sections": [
            {"key": "title", "title": "Title & Reporting Entity",
             "formats": ["concise", "detailed"]},
            {"key": "basis", "title": "Basis of Preparation",
             "formats": ["concise", "detailed"]},
            {"key": "exec_summary", "title": "Executive Summary",
             "formats": ["concise", "detailed"]},
            {"key": "position", "title": "Statement of Financial Position",
             "formats": ["concise", "detailed"]},
            {"key": "performance", "title": "Statement of Comprehensive Income",
             "formats": ["concise", "detailed"]},
            {"key": "cashflow", "title": "Statement of Cash Flows (summary)",
             "formats": ["concise", "detailed"]},
            {"key": "ratios", "title": "Key Financial Ratios",
             "formats": ["concise", "detailed"]},
            {"key": "findings", "title": "Findings & Recommendations",
             "formats": ["concise", "detailed"]},
            {"key": "full_statements", "title": "Full Financial Statements",
             "formats": ["detailed"]},
            {"key": "comparative", "title": "Comparative Analysis",
             "formats": ["detailed"]},
            {"key": "commentary", "title": "Account-by-Account Commentary",
             "formats": ["detailed"]},
            {"key": "schedules", "title": "Supporting Schedules",
             "formats": ["detailed"]},
        ],
        "opinion_paragraphs": {
            "basis_for_preparation": (
                "These financial statements have been prepared by management of "
                "the entity in accordance with the International Financial "
                "Reporting Standard for Small and Medium-sized Entities (IFRS for "
                "SMEs), as adopted for use in the Kingdom of Lesotho. The "
                "statements are the responsibility of management; the practitioner "
                "has compiled them without performing an assurance engagement and "
                "expresses no assurance opinion or conclusion."
            ),
            "going_concern": (
                "Management has assessed the entity's ability to continue as a "
                "going concern for the foreseeable future and is not aware of any "
                "material uncertainty that may cast significant doubt on that "
                "ability, consistent with the Companies Act 2011 (Lesotho)."
            ),
            "compliance_note": (
                "The report has been prepared with reference to the Lesotho "
                "Revenue Authority (LRA) tax filing requirements and the Companies "
                "Act 2011 financial reporting obligations."
            ),
        },
        "signing_block": {
            "preparer_label": "Prepared by (Management Accountant)",
            "approver_label": "Approved by (Director / Officer)",
            "date_label": "Date of issue",
            "firm_stamp": "Management Financial Report — Kingdom of Lesotho",
        },
    },
    "BW": {
        "name": "Botswana — Management Financial Report",
        "jurisdiction": "BW",
        "frameworks": ["IFRS", "IFRS for SMEs"],
        "report_sections": [
            {"key": "title", "title": "Title & Reporting Entity",
             "formats": ["concise", "detailed"]},
            {"key": "basis", "title": "Basis of Preparation",
             "formats": ["concise", "detailed"]},
            {"key": "exec_summary", "title": "Executive Summary",
             "formats": ["concise", "detailed"]},
            {"key": "position", "title": "Statement of Financial Position",
             "formats": ["concise", "detailed"]},
            {"key": "performance", "title": "Statement of Comprehensive Income",
             "formats": ["concise", "detailed"]},
            {"key": "cashflow", "title": "Statement of Cash Flows (summary)",
             "formats": ["concise", "detailed"]},
            {"key": "ratios", "title": "Key Financial Ratios",
             "formats": ["concise", "detailed"]},
            {"key": "findings", "title": "Findings & Recommendations",
             "formats": ["concise", "detailed"]},
            {"key": "full_statements", "title": "Full Financial Statements",
             "formats": ["detailed"]},
            {"key": "comparative", "title": "Comparative Analysis",
             "formats": ["detailed"]},
            {"key": "commentary", "title": "Account-by-Account Commentary",
             "formats": ["detailed"]},
            {"key": "schedules", "title": "Supporting Schedules",
             "formats": ["detailed"]},
        ],
        "opinion_paragraphs": {
            "basis_for_preparation": (
                "These financial statements have been prepared by management of "
                "the entity in accordance with the International Financial "
                "Reporting Standards (IFRS) as adopted by the Botswana "
                "Accountancy Oversight Authority (BAOA) and the Companies Act "
                "(Cap 42:01). The practitioner has compiled the statements on "
                "behalf of management and expresses no assurance opinion."
            ),
            "going_concern": (
                "Management has assessed the entity's ability to continue as a "
                "going concern and is not aware of any material uncertainty "
                "that may cast significant doubt on that ability, having regard "
                "to the requirements of the Companies Act (Cap 42:01) of "
                "Botswana."
            ),
            "compliance_note": (
                "The report has been prepared with reference to the Botswana "
                "Unified Revenue Service (BURS) tax filing requirements and the "
                "BOA / BAOA financial reporting framework."
            ),
        },
        "signing_block": {
            "preparer_label": "Prepared by (Financial Controller)",
            "approver_label": "Approved by (Director)",
            "date_label": "Date of issue",
            "firm_stamp": "Management Financial Report — Republic of Botswana",
        },
    },
    "ZA": {
        "name": "South Africa — Management Financial Report",
        "jurisdiction": "ZA",
        "frameworks": ["IFRS", "IFRS for SMEs"],
        "report_sections": [
            {"key": "title", "title": "Title & Reporting Entity",
             "formats": ["concise", "detailed"]},
            {"key": "basis", "title": "Basis of Preparation",
             "formats": ["concise", "detailed"]},
            {"key": "exec_summary", "title": "Executive Summary",
             "formats": ["concise", "detailed"]},
            {"key": "position", "title": "Statement of Financial Position",
             "formats": ["concise", "detailed"]},
            {"key": "performance", "title": "Statement of Comprehensive Income",
             "formats": ["concise", "detailed"]},
            {"key": "cashflow", "title": "Statement of Cash Flows (summary)",
             "formats": ["concise", "detailed"]},
            {"key": "ratios", "title": "Key Financial Ratios",
             "formats": ["concise", "detailed"]},
            {"key": "findings", "title": "Findings & Recommendations",
             "formats": ["concise", "detailed"]},
            {"key": "full_statements", "title": "Full Financial Statements",
             "formats": ["detailed"]},
            {"key": "comparative", "title": "Comparative Analysis",
             "formats": ["detailed"]},
            {"key": "commentary", "title": "Account-by-Account Commentary",
             "formats": ["detailed"]},
            {"key": "schedules", "title": "Supporting Schedules",
             "formats": ["detailed"]},
        ],
        "opinion_paragraphs": {
            "basis_for_preparation": (
                "These financial statements have been prepared by management of "
                "the entity in accordance with the International Financial "
                "Reporting Standard for Small and Medium-sized Entities (IFRS "
                "for SMEs), as issued by the IASB and recognised for use in the "
                "Republic of South Africa by the Companies Act 71 of 2008 and "
                "SAICA. The statements are the responsibility of management; the "
                "practitioner has compiled them without performing an assurance "
                "engagement."
            ),
            "going_concern": (
                "Management has assessed the entity's ability to continue as a "
                "going concern for the foreseeable future and is not aware of "
                "any material uncertainty that may cast significant doubt on "
                "that ability, consistent with section 29 of the Companies Act "
                "71 of 2008 (South Africa)."
            ),
            "compliance_note": (
                "The report has been prepared with reference to the South "
                "African Revenue Service (SARS) tax filing requirements, the "
                "Companies Act 71 of 2008 financial reporting framework, and "
                "CIPC submission obligations."
            ),
        },
        "signing_block": {
            "preparer_label": "Prepared by (Management Accountant)",
            "approver_label": "Approved by (Director / Public Officer)",
            "date_label": "Date of issue",
            "firm_stamp": "Management Financial Report — Republic of South Africa",
        },
    },
}


def get_template(jurisdiction: str, report_format: str = "concise") -> dict:
    """Return the template for ``jurisdiction`` narrowed to ``report_format``.

    The returned dict is a shallow copy of the jurisdiction template with its
    ``report_sections`` filtered to those whose ``formats`` list includes the
    requested ``report_format``. An unknown jurisdiction falls back to ``LS``;
    an unknown report_format yields an empty sections list (defensive).
    """
    code = (jurisdiction or "").strip().upper()
    fmt = (report_format or "concise").strip().lower()
    tmpl = JURISDICTION_TEMPLATES.get(code) or JURISDICTION_TEMPLATES["LS"]
    narrowed = [s for s in tmpl.get("report_sections", [])
                if fmt in (s.get("formats") or [])]
    out = dict(tmpl)
    out["report_sections"] = narrowed
    out["requested_format"] = fmt
    return out


def seed_templates_sql() -> str:
    """Return a single idempotent SQL string seeding the report_templates rows.

    The string is templated for the per-firm schema: the caller substitutes
    ``{schema}`` (the firm schema name) and passes the ``company_id`` via the
    ``%s`` placeholder sequence. Idempotency uses ``WHERE NOT EXISTS`` keyed on
    ``(company_id, jurisdiction, engagement_type)`` so the seed is safe to
    re-run; this mirrors the per-company seed approach in ``aar_schema.sql``.

    Each template is seeded once per jurisdiction with ``engagement_type`` set
    to ``compilation`` (management financial reports are compilation
    engagements) and the full ``report_structure`` JSONB stored from the
    registry.
    """
    import json as _json

    lines: list = []
    lines.append(
        "-- Seed jurisdiction-aware management financial report templates.\n"
        "-- Idempotent: rows are only inserted when no row exists for the\n"
        "-- (company_id, jurisdiction, engagement_type) key.\n"
    )
    for code, tmpl in JURISDICTION_TEMPLATES.items():
        structure = _json.dumps({
            "name": tmpl["name"],
            "frameworks": tmpl["frameworks"],
            "report_sections": tmpl["report_sections"],
            "opinion_paragraphs": tmpl["opinion_paragraphs"],
            "signing_block": tmpl["signing_block"],
        })
        opinion_rules = _json.dumps({
            "frameworks": tmpl["frameworks"],
            "report_type": "management_compilation",
            "opinion": "no_assurance",
        })
        # Escape single quotes for safe SQL string literals
        def _sql_lit(s: str) -> str:
            return "'" + s.replace("'", "''") + "'"

        structure_lit = _sql_lit(structure)
        opinion_rules_lit = _sql_lit(opinion_rules)
        framework_lit = _sql_lit(tmpl["frameworks"][0])
        template_ref_lit = _sql_lit(f"finsage_mgmt_report_{code.lower()}")
        lines.append(
            "INSERT INTO {schema}.report_templates "
            "(company_id, jurisdiction, engagement_type, framework, template_ref, "
            " opinion_rules, report_structure, is_active) "
            "SELECT %s, " + _sql_lit(code) + ", 'compilation', " + framework_lit + ", "
            + template_ref_lit + ", " + opinion_rules_lit + "::jsonb, "
            + structure_lit + "::jsonb, TRUE "
            "WHERE NOT EXISTS ( "
            "  SELECT 1 FROM {schema}.report_templates "
            "  WHERE company_id = %s AND jurisdiction = " + _sql_lit(code) + " "
            "    AND engagement_type = 'compilation' "
            ");\n"
        )
    return "".join(lines)
