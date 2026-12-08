"""FinSage AAR — financial reporting routes.

Blueprint ``aar_financial_report_bp``. Follows the existing Practitioner Suite
conventions exactly (mirrors ``findings_routes.py``):

  * Blueprint with no url_prefix; full path in the @bp.route decorator
  * company-scoped under /api/companies/<int:cid>/financial-reports
  * @require_auth on every handler; OPTIONS short-circuited to 204
  * _check_company (wraps _deny_if_wrong_company) enforces tenancy
  * role gate via _can_manage_financial_reporting (and _can_issue_report for
    the final 'issued' transition)
  * engagement-scoped access via _require_engagement_access ONLY where an
    engagement_id is present — financial reports may carry a null
    engagement_id (a report can be produced without an audit engagement), in
    which case we rely on _check_company + the role gate alone
  * mutations run inside db_service.transaction() and write the audit_trail
    through _audit_aar(... cur=cur ...) with entity_type='financial_report'
  * _json_ok / _json_err response envelope
"""
from __future__ import annotations

from flask import Blueprint, g, request

from BackEnd.Services.auth_middleware import require_auth
from BackEnd.Services.db_service import db_service
from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _body_json, _actor,
    _check_company, _require_engagement_access,
    _can_manage_financial_reporting, _can_issue_report, _audit_aar,
)
from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
from BackEnd.Services.practitioner.financial_reporting.financial_data_service import (
    financial_data,
)
from BackEnd.Services.practitioner.financial_reporting import (
    financial_analysis, ratio_analysis,
)
from BackEnd.Services.practitioner.financial_reporting.report_builder import (
    render_financial_report_pdf,
)

bp = Blueprint("aar_financial_report_bp", __name__)

ENTITY = "financial_report"
# Allowed status transitions for a financial report (must match
# FinancialDataService.FINANCIAL_REPORT_STATUSES).
_REPORT_STATUSES = {
    "draft", "data_validated", "analysis_completed",
    "reviewed", "approved", "issued",
}
# Fields the caller may set on create / update (must match the FIELDS whitelist
# in financial_data_service).
_REPORT_FIELDS = {
    "engagement_id", "target_company_id", "report_format",
    "reporting_period", "period_start", "period_end",
    "content_json", "status", "jurisdiction",
}


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


def _maybe_engagement_access(payload, cid, engagement_id):
    """If an engagement_id is present, enforce engagement-team membership.

    Returns ``error_response`` (a Flask response) on denial, or ``None`` on
    success / when there is no engagement_id to check. Financial reports may
    have a null engagement_id — in that case tenancy is enforced by
    _check_company + the role gate alone.
    """
    if not engagement_id:
        return None
    _member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    return err


# ─────────────────────────────────────────────────────────────────────────────
# Collection endpoints
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/financial-reports", methods=["GET", "OPTIONS"])
@require_auth
def list_financial_reports(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_financial_reporting(payload):
        return _json_err("Not permitted to manage financial reports.", 403)
    status = (request.args.get("status") or "").strip().lower() or None
    target_company_id = request.args.get("target_company_id", type=int) or None
    rows = financial_data.list_financial_reports(
        cid, status=status, target_company_id=target_company_id)
    return _json_ok({"items": rows, "count": len(rows)})


@bp.route("/api/companies/<int:cid>/financial-reports", methods=["POST", "OPTIONS"])
@require_auth
def create_financial_report(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_financial_reporting(payload):
        return _json_err("Not permitted to create financial reports.", 403)
    body = _body_json()
    engagement_id = body.get("engagement_id")
    err = _maybe_engagement_access(payload, cid, engagement_id)
    if err:
        return err
    # only whitelisted fields are forwarded to the data service
    fields = {k: v for k, v in body.items() if k in _REPORT_FIELDS}
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        new_id = financial_data.create_financial_report(cid, fields, actor, cur=cur)
        after = financial_data.get_financial_report(cid, new_id, cur=cur)
        _audit_aar(cid, actor, "create_financial_report", ENTITY, new_id,
                   entity_ref=(f"engagement={engagement_id}" if engagement_id
                               else f"target={body.get('target_company_id')}"),
                   before=None, after=after,
                   message="Financial report created", cur=cur)
    return _json_ok({"id": new_id, "report": after}, 201)


# ─────────────────────────────────────────────────────────────────────────────
# Templates — registered before the <int:rid> routes (the int converter would
# not match "templates" anyway, but explicit ordering keeps the routing clear).
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/financial-reports/templates", methods=["GET", "OPTIONS"])
@require_auth
def list_financial_report_templates(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_financial_reporting(payload):
        return _json_err("Not permitted to view report templates.", 403)
    jurisdiction = (request.args.get("jurisdiction") or "").strip().upper() or None
    engagement_type = (request.args.get("engagement_type") or "").strip().lower() or None
    rows = aar_data.list_report_templates(
        cid, jurisdiction=jurisdiction, engagement_type=engagement_type)
    return _json_ok({"items": rows, "count": len(rows)})


# ─────────────────────────────────────────────────────────────────────────────
# Item endpoints
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/financial-reports/<int:rid>", methods=["GET", "OPTIONS"])
@require_auth
def get_financial_report(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_financial_reporting(payload):
        return _json_err("Not permitted.", 403)
    row = financial_data.get_financial_report(cid, rid)
    if not row:
        return _json_err("Financial report not found.", 404)
    err = _maybe_engagement_access(payload, cid, row.get("engagement_id"))
    if err:
        return err
    return _json_ok(row)


@bp.route("/api/companies/<int:cid>/financial-reports/<int:rid>", methods=["PATCH", "OPTIONS"])
@require_auth
def update_financial_report(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_financial_reporting(payload):
        return _json_err("Not permitted.", 403)
    existing = financial_data.get_financial_report(cid, rid)
    if not existing:
        return _json_err("Financial report not found.", 404)
    if existing.get("status") == "issued":
        return _json_err("Issued financial reports are immutable.", 409)
    err = _maybe_engagement_access(payload, cid, existing.get("engagement_id"))
    if err:
        return err
    body = _body_json()
    fields = {k: v for k, v in body.items() if k in _REPORT_FIELDS}
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        ok = financial_data.update_financial_report(cid, rid, fields, actor, cur=cur)
        after = financial_data.get_financial_report(cid, rid, cur=cur)
        _audit_aar(cid, actor, "update_financial_report", ENTITY, rid,
                   entity_ref=(f"engagement={existing.get('engagement_id')}"
                               if existing.get("engagement_id")
                               else f"target={existing.get('target_company_id')}"),
                   before=existing, after=after,
                   message="Financial report updated", cur=cur)
    if not ok:
        return _json_err("Financial report could not be updated.", 409)
    return _json_ok({"report": after})


@bp.route("/api/companies/<int:cid>/financial-reports/<int:rid>/status", methods=["POST", "OPTIONS"])
@require_auth
def set_financial_report_status(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_financial_reporting(payload):
        return _json_err("Not permitted.", 403)
    existing = financial_data.get_financial_report(cid, rid)
    if not existing:
        return _json_err("Financial report not found.", 404)
    err = _maybe_engagement_access(payload, cid, existing.get("engagement_id"))
    if err:
        return err
    body = _body_json()
    status = str(body.get("status") or "").strip().lower()
    if status not in _REPORT_STATUSES:
        return _json_err(
            f"Invalid status. Allowed: {sorted(_REPORT_STATUSES)}.", 400)
    # issuing requires partner-level authority, on top of the manage gate
    if status == "issued" and not _can_issue_report(payload):
        return _json_err("Only an engagement / audit partner may issue a financial report.", 403)
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        ok = financial_data.set_financial_report_status(cid, rid, status, actor, cur=cur)
        after = financial_data.get_financial_report(cid, rid, cur=cur)
        _audit_aar(cid, actor, "set_financial_report_status", ENTITY, rid,
                   entity_ref=(f"engagement={existing.get('engagement_id')}"
                               if existing.get("engagement_id")
                               else f"target={existing.get('target_company_id')}"),
                   before=existing, after=after,
                   message=f"Financial report status -> {status}", cur=cur)
    if not ok:
        return _json_err("Financial report status could not be changed.", 409)
    return _json_ok({"report": after})


@bp.route("/api/companies/<int:cid>/financial-reports/<int:rid>/preview", methods=["GET", "OPTIONS"])
@require_auth
def preview_financial_report(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_financial_reporting(payload):
        return _json_err("Not permitted.", 403)
    row = financial_data.get_financial_report(cid, rid)
    if not row:
        return _json_err("Financial report not found.", 404)
    err = _maybe_engagement_access(payload, cid, row.get("engagement_id"))
    if err:
        return err
    # NOTE: actual PDF rendering is delegated to report_builder.render_financial_report_pdf().
    # We do NOT render the PDF here — the preview endpoint returns the report
    # payload plus a note pointing the client at the builder so the heavy work
    # stays off the synchronous request path.
    note = (
        "PDF rendering is delegated to "
        "BackEnd.Services.practitioner.financial_reporting.report_builder."
        "render_financial_report_pdf(financial_data, company_id, report_id), "
        "which returns the PDF bytes. Call it from a worker / download "
        "endpoint rather than this preview endpoint."
    )
    return _json_ok({"report": row, "note": note})


@bp.route("/api/companies/<int:cid>/financial-reports/<int:rid>/versions", methods=["GET", "OPTIONS"])
@require_auth
def list_financial_report_versions(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_financial_reporting(payload):
        return _json_err("Not permitted.", 403)
    existing = financial_data.get_financial_report(cid, rid)
    if not existing:
        return _json_err("Financial report not found.", 404)
    err = _maybe_engagement_access(payload, cid, existing.get("engagement_id"))
    if err:
        return err
    rows = financial_data.list_financial_report_versions(cid, rid)
    return _json_ok({"items": rows, "count": len(rows)})


# ─────────────────────────────────────────────────────────────────────────────
# Analysis endpoints
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/financial-analysis", methods=["GET", "OPTIONS"])
@require_auth
def financial_analysis_endpoint(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_financial_reporting(payload):
        return _json_err("Not permitted.", 403)
    target_company_id = request.args.get("target_company_id", type=int)
    if not target_company_id:
        return _json_err("target_company_id is required.", 400)
    period_end = request.args.get("period_end")
    if not period_end:
        return _json_err("period_end is required.", 400)
    prior_period_end = request.args.get("prior_period_end") or None
    tb = financial_data.get_trial_balance(cid, target_company_id, period_end)
    movements = financial_analysis.analyze_movements(
        financial_data, cid, target_company_id, period_end,
        prior_period_end=prior_period_end)
    return _json_ok({"trial_balance": tb, "movements": movements})


@bp.route("/api/companies/<int:cid>/ratio-analysis", methods=["GET", "OPTIONS"])
@require_auth
def ratio_analysis_endpoint(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_financial_reporting(payload):
        return _json_err("Not permitted.", 403)
    target_company_id = request.args.get("target_company_id", type=int)
    if not target_company_id:
        return _json_err("target_company_id is required.", 400)
    period_end = request.args.get("period_end")
    if not period_end:
        return _json_err("period_end is required.", 400)
    ratios = ratio_analysis.compute_ratios(
        financial_data, cid, target_company_id, period_end)
    return _json_ok({"ratios": ratios})
