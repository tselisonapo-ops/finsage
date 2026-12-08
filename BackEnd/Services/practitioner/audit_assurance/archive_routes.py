"""FinSage AAR — issued report archive routes.

Blueprint ``aar_archive_bp``. Read-only surface over issued audit reports and
their immutable ``report_versions`` history. Issued reports are immutable, so
this blueprint only exposes GET handlers. Follows the same conventions as
findings_routes.py.
"""
from __future__ import annotations

from flask import Blueprint, g, request

from BackEnd.Services.auth_middleware import require_auth
from BackEnd.Services.db_service import db_service
from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _actor,
    _check_company, _require_engagement_access, _schema,
    _can_view_audit, _audit_aar,
)
from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data

bp = Blueprint("aar_archive_bp", __name__)

ENTITY = "report_archive"


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


@bp.route("/api/companies/<int:cid>/audit-archive", methods=["GET", "OPTIONS"])
@require_auth
def list_archive(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view the issued report archive.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    sch = _schema(db_service, cid)
    where = (
        "r.company_id=%s AND COALESCE(r.is_active, TRUE)=TRUE AND r.status='issued'"
    )
    params: list = [cid]
    if engagement_id:
        where += " AND r.engagement_id=%s"
        params.append(engagement_id)
    # LEFT JOIN LATERAL picks the single latest report_versions row per report
    # (highest version_no) without collapsing the audit_reports row.
    sql = (
        f"SELECT r.id, r.company_id, r.engagement_id, r.report_type, r.framework, "
        f"       r.opinion_type, r.jurisdiction, r.status, r.version_no AS current_version_no, "
        f"       r.issued_at, r.issued_by, "
        f"       rv.id AS latest_version_id, rv.version_no AS latest_version_no, "
        f"       rv.content_hash AS latest_content_hash, rv.reason AS latest_reason, "
        f"       rv.archived_at AS latest_archived_at, rv.archived_by AS latest_archived_by "
        f"FROM {sch}.audit_reports r "
        f"LEFT JOIN LATERAL ( "
        f"  SELECT v.id, v.version_no, v.content_hash, v.reason, "
        f"         v.archived_at, v.archived_by "
        f"  FROM {sch}.report_versions v "
        f"  WHERE v.report_id = r.id AND v.company_id = r.company_id "
        f"  ORDER BY v.version_no DESC LIMIT 1 "
        f") rv ON TRUE "
        f"WHERE {where} "
        f"ORDER BY r.id DESC"
    )
    try:
        rows = db_service.fetch_all(sql, tuple(params)) or []
    except Exception as exc:
        return _json_err("Failed to list the issued report archive.", 500, detail=str(exc))
    return _json_ok({"items": rows, "count": len(rows)})


@bp.route(
    "/api/companies/<int:cid>/audit-archive/<int:report_id>/versions",
    methods=["GET", "OPTIONS"],
)
@require_auth
def list_archive_versions(cid, report_id):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted to view the issued report archive.", 403)
    report = aar_data.get_audit_report(cid, report_id)
    if not report:
        return _json_err("Report not found.", 404)
    member, err = _require_engagement_access(payload, cid, report["engagement_id"], db_service)
    if err:
        return err
    versions = aar_data.list_report_versions(cid, report_id)
    return _json_ok({"report": report, "versions": versions, "count": len(versions)})
