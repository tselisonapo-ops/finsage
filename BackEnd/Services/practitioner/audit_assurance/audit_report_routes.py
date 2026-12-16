"""FinSage AAR — formal auditor report routes.

Blueprint ``aar_audit_report_bp``. Follows the existing Practitioner Suite
conventions exactly (mirrors findings_routes.py):

  * Blueprint with no url_prefix; full path in the @bp.route decorator
  * company-scoped under /api/companies/<int:cid>/audit-reports
  * @require_auth on every handler; OPTIONS short-circuited to 204
  * _check_company (wraps _deny_if_wrong_company) enforces tenancy
  * role gate via _can_view_audit / _can_manage_audit /
    _can_authorise_report / _can_issue_report
  * engagement-scoped access via _require_engagement_access; partner-level
    allowed_roles for authorise / issue (separation of duties)
  * mutations run inside db_service.transaction() and write the audit_trail
    through _audit_aar(... cur=cur ...) so the log joins the transaction
  * issued reports are immutable: PATCH / authorise / issue refuse once issued
  * issuance is atomic: the immutable report_versions row, the status flip
    and the audit log all commit inside ONE transaction
  * issuance requires at least one authorising signature first
  * _json_ok / _json_err response envelope
"""
from __future__ import annotations

from flask import Blueprint, g, request

from BackEnd.Services.auth_middleware import require_auth
from BackEnd.Services.db_service import db_service
from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _body_json, _actor,
    _check_company, _require_engagement_access,
    _can_view_audit, _can_manage_audit,
    _can_authorise_report, _can_issue_report, _audit_aar,
)
from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data

bp = Blueprint("aar_audit_report_bp", __name__)

ENTITY = "audit_report"
# Partner-level engagement_team roles permitted to authorise / issue a report.
# The JWT-level gate (_can_authorise_report / _can_issue_report) is identical
# for both acts; the engagement-team gate below is the separation-of-duties
# check that the acting partner is actually staffed on this engagement.
_PARTNER_ROLES = {"partner", "engagement_partner", "audit_partner"}


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


# ─────────────────────────────────────────────────────────────────────────────
# 1. List reports (engagement_id optional from query)
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/audit-reports", methods=["GET", "OPTIONS"])
@require_auth
def list_audit_reports(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view audit reports.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    if engagement_id:
        member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
        if err:
            return err
    rows = aar_data.list_audit_reports(cid, engagement_id)
    return _json_ok({"items": rows, "count": len(rows)})


# ─────────────────────────────────────────────────────────────────────────────
# 2. Create report
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/audit-reports", methods=["POST", "OPTIONS"])
@require_auth
def create_audit_report(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted to create audit reports.", 403)
    body = _body_json()
    engagement_id = body.get("engagement_id")
    if not engagement_id:
        return _json_err("engagement_id is required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    actor = _actor(payload)
    # status is NOT settable here — it defaults to 'draft' inside
    # create_audit_report and only advances via the authorise / issue flows.
    fields = {k: v for k, v in body.items() if k not in ("engagement_id", "status")}
    with db_service.transaction() as (conn, cur):
        new_id = aar_data.create_audit_report(cid, engagement_id, fields, actor, cur=cur)
        after = aar_data.get_audit_report(cid, new_id, cur=cur)
        _audit_aar(cid, actor, "create_report", ENTITY, new_id,
                   entity_ref=f"engagement={engagement_id}", before=None, after=after,
                   message="Audit report created", cur=cur)
    return _json_ok({"id": new_id, "report": after}, 201)


# ─────────────────────────────────────────────────────────────────────────────
# 3. Get report
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/audit-reports/<int:rid>", methods=["GET", "OPTIONS"])
@require_auth
def get_audit_report(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    report = aar_data.get_audit_report(cid, rid)
    if not report:
        return _json_err("Audit report not found.", 404)
    member, err = _require_engagement_access(payload, cid, report["engagement_id"], db_service)
    if err:
        return err
    return _json_ok(report)


# ─────────────────────────────────────────────────────────────────────────────
# 4. Update report (immutable once issued)
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/audit-reports/<int:rid>", methods=["PATCH", "OPTIONS"])
@require_auth
def update_audit_report(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted.", 403)
    existing = aar_data.get_audit_report(cid, rid)
    if not existing:
        return _json_err("Audit report not found.", 404)
    member, err = _require_engagement_access(payload, cid, existing["engagement_id"], db_service)
    if err:
        return err
    # Issued reports are immutable — update_audit_report already refuses these,
    # but we surface a clear 409 here so callers know to create a new version.
    if existing.get("status") == "issued":
        return _json_err("Issued reports are immutable. Create a new version instead.", 409)
    body = _body_json()
    # status is excluded so the lock state only advances via authorise / issue.
    fields = {k: v for k, v in body.items()
              if k not in ("id", "engagement_id", "company_id", "status")}
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        aar_data.update_audit_report(cid, rid, fields, actor, cur=cur)
        after = aar_data.get_audit_report(cid, rid, cur=cur)
        _audit_aar(cid, actor, "update_report", ENTITY, rid,
                   entity_ref=f"engagement={existing['engagement_id']}",
                   before=existing, after=after, message="Audit report updated", cur=cur)
    return _json_ok({"report": after})


# ─────────────────────────────────────────────────────────────────────────────
# 5. Preview (PDF rendering is delegated to the financial_reporting report_builder)
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/audit-reports/<int:rid>/preview", methods=["GET", "OPTIONS"])
@require_auth
def preview_audit_report(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    report = aar_data.get_audit_report(cid, rid)
    if not report:
        return _json_err("Audit report not found.", 404)
    member, err = _require_engagement_access(payload, cid, report["engagement_id"], db_service)
    if err:
        return err
    # Do NOT render a PDF here — that is the report_builder module's job.
    return _json_ok({
        "report": report,
        "preview_url": None,
        "note": ("PDF rendering is performed by the report_builder module; "
                 "call /api/companies/<cid>/financial-reports/<id>/preview "
                 "for rendered PDF."),
    })


# ─────────────────────────────────────────────────────────────────────────────
# 6. Authorise — partner signature capture (separation of duties)
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/audit-reports/<int:rid>/authorise", methods=["POST", "OPTIONS"])
@require_auth
def authorise_audit_report(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_authorise_report(payload):
        return _json_err("Not permitted to authorise audit reports.", 403)
    report = aar_data.get_audit_report(cid, rid)
    if not report:
        return _json_err("Audit report not found.", 404)
    # _require_engagement_access returns the caller's engagement_team row as its
    # first element — we read role_on_engagement straight off it.
    member, err = _require_engagement_access(
        payload, cid, report["engagement_id"], db_service, allowed_roles=_PARTNER_ROLES,
    )
    if err:
        return err
    actor = _actor(payload)
    role_on_engagement = (member or {}).get("role_on_engagement") or ""
    body = _body_json()
    credential_ref = body.get("credential_ref") or ""
    # X-Forwarded-For may carry a client,proxy chain — take the first hop.
    fwd = request.headers.get("X-Forwarded-For")
    if fwd:
        ip_address = fwd.split(",")[0].strip()
    else:
        ip_address = request.remote_addr or ""
    # Issued reports are immutable — no further signatures may be attached.
    if report.get("status") == "issued":
        return _json_err("Issued reports are immutable and cannot be authorised.", 409)
    with db_service.transaction() as (conn, cur):
        signature_id = aar_data.add_report_signature(
            cid, rid, actor, role_on_engagement, credential_ref, ip_address, cur=cur,
        )
        after = aar_data.get_audit_report(cid, rid, cur=cur)
        _audit_aar(cid, actor, "authorise_report", ENTITY, rid,
                   entity_ref=f"engagement={report['engagement_id']}",
                   before=report, after=after,
                   message="Report authorised (signature captured)", cur=cur)
    return _json_ok({"signature_id": signature_id, "report": after})


# ─────────────────────────────────────────────────────────────────────────────
# 7. Issue — atomic immutable archive + status flip + audit log
#    The report_versions row, the status='issued' flip and the audit_trail entry
#    all commit inside ONE transaction.
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/audit-reports/<int:rid>/issue", methods=["POST", "OPTIONS"])
@require_auth
def issue_audit_report(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_issue_report(payload):
        return _json_err("Not permitted to issue audit reports.", 403)
    report = aar_data.get_audit_report(cid, rid)
    if not report:
        return _json_err("Audit report not found.", 404)
    member, err = _require_engagement_access(
        payload, cid, report["engagement_id"], db_service, allowed_roles=_PARTNER_ROLES,
    )
    if err:
        return err
    # Refuse if already issued.
    if report.get("status") == "issued":
        return _json_err("Report is already issued.", 409)
    # Issuance requires at least one authorising signature first.
    signatures = aar_data.list_report_signatures(cid, rid)
    if not signatures:
        return _json_err("Report must be authorised before issuance", 409)
    body = _body_json()
    reason = body.get("reason") or ""
    actor = _actor(payload)
    with db_service.transaction() as (conn, cur):
        version_no = aar_data.issue_audit_report(cid, rid, actor, reason, cur=cur)
        if version_no is None:
            # Race / already-issued between our check and the transaction.
            return _json_err("Could not issue report (missing or already issued).", 409)
        after = aar_data.get_audit_report(cid, rid, cur=cur)
        versions = aar_data.list_report_versions(cid, rid, cur=cur)
        _audit_aar(cid, actor, "issue_report", ENTITY, rid,
                   entity_ref=f"engagement={report['engagement_id']}",
                   before=report, after=after,
                   message=f"Report issued (version {version_no})", cur=cur)
        # [integration-patch] return lane: the issued report joins the deliverables register
        try:
            from BackEnd.Services.practitioner.report_drafting.drafting_service import (
                register_report_deliverable,
            )
            register_report_deliverable(
                db_service, cid, report["engagement_id"], actor,
                deliverable_name=f"Audit report ({(after.get('opinion_type') or 'draft').upper()} opinion, v{version_no})",
                deliverable_type="audit_output",
                source_table="audit_reports", source_id=rid, cur=cur,
            )
        except Exception:
            pass  # registration must never fail issuance
    return _json_ok({"report": after, "version_no": version_no, "versions": versions})


# ─────────────────────────────────────────────────────────────────────────────
# 8. List immutable versions
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/audit-reports/<int:rid>/versions", methods=["GET", "OPTIONS"])
@require_auth
def list_report_versions(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    report = aar_data.get_audit_report(cid, rid)
    if not report:
        return _json_err("Audit report not found.", 404)
    member, err = _require_engagement_access(payload, cid, report["engagement_id"], db_service)
    if err:
        return err
    rows = aar_data.list_report_versions(cid, rid)
    return _json_ok({"items": rows, "count": len(rows)})


# ─────────────────────────────────────────────────────────────────────────────
# 9. List authorising signatures
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/audit-reports/<int:rid>/signatures", methods=["GET", "OPTIONS"])
@require_auth
def list_report_signatures(cid, rid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    report = aar_data.get_audit_report(cid, rid)
    if not report:
        return _json_err("Audit report not found.", 404)
    member, err = _require_engagement_access(payload, cid, report["engagement_id"], db_service)
    if err:
        return err
    rows = aar_data.list_report_signatures(cid, rid)
    return _json_ok({"items": rows, "count": len(rows)})
