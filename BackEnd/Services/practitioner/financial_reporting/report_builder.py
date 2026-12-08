"""FinSage AAR — PDF assembly for the Financial Reporting module.

Produces a management financial report PDF from a ``financial_reports`` row,
using the existing ReportLab platypus stack that ``report_bp`` already uses
elsewhere in the Practitioner Suite.

NOTE on fonts / branding: the heading and body fonts here intentionally use
ReportLab's built-in ``Helvetica`` family so the module imports cleanly with
no external font dependency. When wiring this into the live app, swap the
``_H1 / _H2 / _BODY`` styles for the firm-branded font registration used by
``report_bp`` (typically Noto Sans SC / Noto Serif SC registered via
``reportlab.pdfbase.pdfmetrics.registerFont``) so the output is visually
consistent with the rest of the platform's report output.

ReportLab is imported defensively at module top: a missing reportlab install
sets ``REPORTLAB_AVAILABLE = False`` and ``render_financial_report_pdf``
returns a small placeholder PDF body explaining the missing dependency,
rather than crashing the import.
"""
from __future__ import annotations

import io
import traceback
from typing import Any, Optional

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    )
    REPORTLAB_AVAILABLE = True
except Exception:  # pragma: no cover — reportlab optional at import time
    REPORTLAB_AVAILABLE = False
    colors = None  # type: ignore
    A4 = None  # type: ignore
    ParagraphStyle = None  # type: ignore
    getSampleStyleSheet = None  # type: ignore
    mm = None  # type: ignore
    SimpleDocTemplate = None  # type: ignore
    Paragraph = None  # type: ignore
    Spacer = None  # type: ignore
    Table = None  # type: ignore
    TableStyle = None  # type: ignore


# ─────────────────────────────────────────────────────────────────────────────
# Style helpers — built lazily so a missing reportlab never breaks the call.
# ─────────────────────────────────────────────────────────────────────────────
def _styles():
    base = getSampleStyleSheet() if REPORTLAB_AVAILABLE else None
    h1 = ParagraphStyle(  # type: ignore[call-arg]
        name="FinsageH1", parent=getattr(base, "Heading1", None) if base else None,
        fontName="Helvetica-Bold", fontSize=18, leading=22,
        spaceBefore=6, spaceAfter=10, textColor=(colors.HexColor("#1a2b4a")
                                                 if REPORTLAB_AVAILABLE else None),
    )
    h2 = ParagraphStyle(  # type: ignore[call-arg]
        name="FinsageH2", parent=getattr(base, "Heading2", None) if base else None,
        fontName="Helvetica-Bold", fontSize=12.5, leading=16,
        spaceBefore=10, spaceAfter=5, textColor=(colors.HexColor("#1a2b4a")
                                                 if REPORTLAB_AVAILABLE else None),
    )
    body = ParagraphStyle(  # type: ignore[call-arg]
        name="FinsageBody", parent=getattr(base, "BodyText", None) if base else None,
        fontName="Helvetica", fontSize=9.5, leading=13,
        spaceBefore=2, spaceAfter=6,
    )
    note = ParagraphStyle(  # type: ignore[call-arg]
        name="FinsageNote", parent=body if body else None,
        fontName="Helvetica-Oblique", fontSize=8.5, leading=11,
        textColor=(colors.HexColor("#666666") if REPORTLAB_AVAILABLE else None),
    )
    return {"h1": h1, "h2": h2, "body": body, "note": note}


def _fmt(value: Any) -> str:
    """Render a figure / value for a table cell."""
    if value is None:
        return "—"
    if isinstance(value, (int, float)):
        try:
            return f"{value:,.2f}"
        except Exception:
            return str(value)
    return str(value)


def _section_heading(story, title, st):
    story.append(Paragraph(title, st["h2"]))


def _kv_table(rows, col_widths=None):
    """Two-column key/value table."""
    data = [[r[0], _fmt(r[1])] for r in rows]
    tbl = Table(data, colWidths=col_widths or (55 * mm, 110 * mm))
    tbl.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#333333")),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#eef2f7")),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return tbl


def _data_table(header, rows, col_widths=None):
    data = [header] + [[_fmt(c) for c in r] for r in rows]
    tbl = Table(data, colWidths=col_widths, repeatRows=1)
    tbl.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1a2b4a")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.white, colors.HexColor("#f5f7fa")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return tbl


# ════════════════════════════════════════════════════════════════════════════
# Section builders — append flowables to the ``story`` list.
# ════════════════════════════════════════════════════════════════════════════
def _build_title_block(story, report, st):
    content = report.get("content_json") or {}
    company = content.get("company_name") or content.get("entity_name") or "the entity"
    period = (report.get("reporting_period")
              or f"{report.get('period_start') or ''} to {report.get('period_end') or ''}")
    story.append(Paragraph("Management Financial Report", st["h1"]))
    story.append(Paragraph(
        f"Reporting entity: <b>{company}</b><br/>"
        f"Reporting period: <b>{period}</b><br/>"
        f"Report format: {report.get('report_format', 'concise')} &nbsp;|&nbsp; "
        f"Status: {report.get('status', 'draft')} &nbsp;|&nbsp; "
        f"Version: {report.get('version_no', 1)}",
        st["body"]))
    if report.get("issued_at"):
        story.append(Paragraph(f"Issued at: {report.get('issued_at')}", st["note"]))
    story.append(Spacer(1, 6))


def _build_executive_summary(story, report, st):
    _section_heading(story, "Executive Summary", st)
    content = report.get("content_json") or {}
    summary = (content.get("executive_summary")
               or content.get("summary")
               or "Management has prepared the accompanying financial statements "
                  "for the reporting period. The statements present fairly, in all "
                  "material respects, the financial position of the entity and the "
                  "results of its operations and cash flows for the period, in "
                  "accordance with the stated basis of preparation.")
    story.append(Paragraph(summary, st["body"]))


def _build_financial_position(story, report, st):
    _section_heading(story, "Statement of Financial Position", st)
    content = report.get("content_json") or {}
    position = content.get("financial_position") or content.get("balance_sheet") or {}
    rows = []
    # position may be a dict of line items or a list of {label, amount}
    if isinstance(position, dict):
        for label, amount in position.items():
            rows.append([label, amount])
    elif isinstance(position, list):
        for item in position:
            if isinstance(item, dict):
                rows.append([item.get("label") or item.get("line") or "",
                             item.get("amount")])
            else:
                rows.append([str(item), None])
    if not rows:
        rows = [["Total assets", content.get("total_assets")],
                ["Total liabilities", content.get("total_liabilities")],
                ["Net assets / equity", content.get("total_equity")]]
    story.append(_data_table(["Line item", "Amount"], rows,
                             col_widths=(120 * mm, 45 * mm)))


def _build_cashflow_summary(story, report, st):
    _section_heading(story, "Statement of Cash Flows (summary)", st)
    content = report.get("content_json") or {}
    cf = content.get("cash_flow") or content.get("cash_flow_summary") or {}
    rows = []
    if isinstance(cf, dict):
        for label, amount in cf.items():
            rows.append([label, amount])
    elif isinstance(cf, list):
        for item in cf:
            if isinstance(item, dict):
                rows.append([item.get("label") or item.get("line") or "",
                             item.get("amount")])
    if not rows:
        rows = [["Net cash from operating activities", content.get("operating_cash_flow")],
                ["Net cash from investing activities", content.get("investing_cash_flow")],
                ["Net cash from financing activities", content.get("financing_cash_flow")],
                ["Net change in cash", content.get("net_cash_change")]]
    story.append(_data_table(["Cash flow line", "Amount"], rows,
                             col_widths=(120 * mm, 45 * mm)))


def _build_key_ratios(story, report, ratios, st):
    _section_heading(story, "Key Financial Ratios", st)
    rows = []
    if isinstance(ratios, dict):
        for name, r in ratios.items():
            if isinstance(r, dict):
                rows.append([name, r.get("value"), r.get("formula", "")])
            else:
                rows.append([name, r, ""])
    if not rows:
        rows = [["(no ratios computed)", None, ""]]
    story.append(_data_table(["Ratio", "Value", "Formula"], rows,
                             col_widths=(45 * mm, 35 * mm, 85 * mm)))


def _build_findings(story, report, st):
    _section_heading(story, "Findings & Recommendations", st)
    content = report.get("content_json") or {}
    findings = content.get("findings") or content.get("recommendations") or []
    if isinstance(findings, list) and findings:
        for i, f in enumerate(findings, 1):
            if isinstance(f, dict):
                title = f.get("title") or f.get("finding") or f"Finding {i}"
                detail = f.get("recommendation") or f.get("detail") or ""
                story.append(Paragraph(f"{i}. <b>{title}</b>", st["body"]))
                if detail:
                    story.append(Paragraph(detail, st["body"]))
            else:
                story.append(Paragraph(f"{i}. {f}", st["body"]))
    else:
        story.append(Paragraph(
            "No findings or recommendations were recorded for this report. "
            "Management should review the financial statements for completeness "
            "and accuracy prior to issue.", st["body"]))


def build_concise_report(story, report, analysis, ratios, st):
    """Append the concise (3-page-style) report flowables to ``story``."""
    _build_title_block(story, report, st)
    _build_executive_summary(story, report, st)
    _build_financial_position(story, report, st)
    _build_cashflow_summary(story, report, st)
    _build_key_ratios(story, report, ratios, st)
    _build_findings(story, report, st)
    # short analytical note when a movement analysis was supplied
    if isinstance(analysis, dict) and analysis.get("summary"):
        _section_heading(story, "Analytical Review", st)
        story.append(Paragraph(str(analysis.get("summary")), st["body"]))
        unusual = analysis.get("unusual_movements") or []
        if unusual:
            rows = [[u.get("account_code"), u.get("account_name"),
                     u.get("movement_pct"), u.get("movement")]
                    for u in unusual]
            story.append(_data_table(
                ["Account", "Name", "Δ%", "Δ Amount"], rows,
                col_widths=(30 * mm, 70 * mm, 25 * mm, 40 * mm)))


def build_detailed_report(story, report, analysis, ratios, st):
    """Append the detailed report flowables (concise sections + extras)."""
    # detailed includes everything the concise report has...
    build_concise_report(story, report, analysis, ratios, st)
    content = report.get("content_json") or {}

    # ...plus full financial statements
    _section_heading(story, "Full Financial Statements", st)
    full = content.get("full_statements") or content.get("statements") or {}
    if isinstance(full, dict) and full:
        for stmt_name, lines in full.items():
            story.append(Paragraph(f"<b>{stmt_name}</b>", st["body"]))
            rows = []
            if isinstance(lines, dict):
                rows = [[k, v] for k, v in lines.items()]
            elif isinstance(lines, list):
                for item in lines:
                    if isinstance(item, dict):
                        rows.append([item.get("label") or item.get("line") or "",
                                     item.get("amount")])
                    else:
                        rows.append([str(item), None])
            if rows:
                story.append(_data_table(["Line item", "Amount"], rows,
                                         col_widths=(120 * mm, 45 * mm)))
    else:
        story.append(Paragraph(
            "Full financial statements are referenced in the report's "
            "content payload; see the engagement working papers for the "
            "complete statement set.", st["body"]))

    # ...plus comparative analysis
    _section_heading(story, "Comparative Analysis", st)
    if isinstance(analysis, dict):
        story.append(Paragraph(str(analysis.get("summary", "")), st["body"]))
        sig = analysis.get("significant_changes") or []
        if sig:
            rows = [[s.get("account_code"), s.get("account_name"),
                     s.get("prior_balance"), s.get("current_balance"),
                     s.get("movement_pct"), s.get("movement")]
                    for s in sig]
            story.append(_data_table(
                ["Account", "Name", "Prior", "Current", "Δ%", "Δ Amount"], rows,
                col_widths=(22 * mm, 55 * mm, 22 * mm, 22 * mm, 18 * mm, 26 * mm)))
    else:
        story.append(Paragraph("No comparative analysis was supplied.", st["body"]))

    # ...plus account-by-account commentary
    _section_heading(story, "Account-by-Account Commentary", st)
    commentary = content.get("commentary") or content.get("account_commentary") or []
    if isinstance(commentary, list) and commentary:
        for c in commentary:
            if isinstance(c, dict):
                code = c.get("account_code") or c.get("code") or ""
                name = c.get("account_name") or c.get("name") or ""
                note = c.get("commentary") or c.get("note") or ""
                story.append(Paragraph(f"<b>{code} — {name}</b>: {note}", st["body"]))
            else:
                story.append(Paragraph(str(c), st["body"]))
    else:
        story.append(Paragraph(
            "No account-level commentary was recorded. Review the movement "
            "analysis above for accounts requiring explanation.", st["body"]))

    # ...plus supporting schedules
    _section_heading(story, "Supporting Schedules", st)
    schedules = content.get("schedules") or []
    if isinstance(schedules, list) and schedules:
        for i, sch in enumerate(schedules, 1):
            if isinstance(sch, dict):
                title = sch.get("title") or sch.get("name") or f"Schedule {i}"
                story.append(Paragraph(f"<b>{title}</b>", st["body"]))
                rows_data = sch.get("rows") or sch.get("lines") or []
                if isinstance(rows_data, list) and rows_data:
                    header = sch.get("columns") or ["Item", "Amount"]
                    rows = []
                    for r in rows_data:
                        if isinstance(r, dict):
                            rows.append([r.get("label") or r.get("item") or "",
                                         r.get("amount")])
                        elif isinstance(r, list):
                            rows.append(r)
                        else:
                            rows.append([str(r), None])
                    if rows:
                        story.append(_data_table(header, rows,
                                                 col_widths=(110 * mm, 55 * mm)))
            else:
                story.append(Paragraph(str(sch), st["body"]))
    else:
        story.append(Paragraph(
            "No supporting schedules were attached to this report.", st["body"]))


# ════════════════════════════════════════════════════════════════════════════
# Entry point
# ════════════════════════════════════════════════════════════════════════════
def render_financial_report_pdf(financial_data, company_id, report_id) -> bytes:
    """Render a financial report to a PDF and return the bytes.

    Fetches the report row via ``financial_data.get_financial_report``; selects
    the concise or detailed builder based on ``report_format``; wraps the whole
    render in try/except and, on any failure, returns a minimal error PDF that
    contains the exception message and traceback so the caller always receives
    a valid PDF byte string.
    """
    if not REPORTLAB_AVAILABLE:
        # No reportlab installed — return a tiny placeholder PDF explaining it.
        return _placeholder_pdf("ReportLab is not installed; cannot render PDF.")

    try:
        report = financial_data.get_financial_report(company_id, report_id)
        if not report:
            return _placeholder_pdf(
                f"Financial report {report_id} not found for company {company_id}.")

        # the analysis + ratios are optional enrichment; compute defensively
        analysis: Any = {}
        ratios: Any = {}
        try:
            from BackEnd.Services.practitioner.financial_reporting import (
                financial_analysis, ratio_analysis,
            )
            target_company_id = report.get("target_company_id")
            period_end = report.get("period_end")
            if target_company_id and period_end:
                analysis = financial_analysis.analyze_movements(
                    financial_data, company_id, target_company_id, period_end)
                ratios = ratio_analysis.compute_ratios(
                    financial_data, company_id, target_company_id, period_end)
        except Exception:
            analysis = {}
            ratios = {}

        st = _styles()
        story: list = []
        fmt = (report.get("report_format") or "concise").lower()
        if fmt == "detailed":
            build_detailed_report(story, report, analysis, ratios, st)
        else:
            build_concise_report(story, report, analysis, ratios, st)

        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf, pagesize=A4,
            leftMargin=18 * mm, rightMargin=18 * mm,
            topMargin=18 * mm, bottomMargin=18 * mm,
            title="Management Financial Report",
            author="FinSage AAR",
        )
        doc.build(story)
        return buf.getvalue()
    except Exception as exc:
        tb = traceback.format_exc()
        return _placeholder_pdf(
            f"Failed to render financial report PDF: {exc}", detail=tb)


def _placeholder_pdf(message: str, detail: str = "") -> bytes:
    """Return a minimal valid PDF containing ``message`` (and optional detail).

    Hand-assembled so it works even when reportlab is missing or the main
    render failed before SimpleDocTemplate was constructed.
    """
    safe = message.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    detail_safe = detail.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") if detail else ""
    # build a tiny one-page PDF with the message as a text stream
    lines = [
        "%PDF-1.4",
        "1 0 obj",
        "<< /Type /Catalog /Pages 2 0 R >>",
        "endobj",
        "2 0 obj",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "endobj",
        "3 0 obj",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        "endobj",
        "4 0 obj",
        "<< /Length 0000 >>",
        "stream",
        "BT /F1 11 Tf 50 780 Td (" + safe + ") Tj ET",
    ]
    if detail_safe:
        lines.append("BT /F1 8 Tf 50 760 Td (" + detail_safe[:800] + ") Tj ET")
    lines += [
        "endstream",
        "endobj",
        "5 0 obj",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "endobj",
        "trailer",
        "<< /Root 1 0 R /Size 6 >>",
        "%%EOF",
    ]
    body = "\n".join(lines)
    # fix the content stream length placeholder
    stream_idx = body.index("stream\n") + len("stream\n")
    end_idx = body.index("\nendstream", stream_idx)
    stream = body[stream_idx:end_idx]
    body = body.replace("/Length 0000", f"/Length {len(stream):04d}", 1)
    return body.encode("latin-1", "replace")
