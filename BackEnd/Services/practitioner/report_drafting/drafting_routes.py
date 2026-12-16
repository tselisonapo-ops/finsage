"""FinSage AAR - Report Drafting & Opinion routes.

Blueprint ``aar_drafting_bp``. Follows the Practitioner Suite conventions
exactly (mirrors audit_report_routes.py):

  * Blueprint with no url_prefix; full path in the @bp.route decorator
  * company-scoped under /api/companies/<int:cid>/drafting
  * @require_auth on every handler; OPTIONS short-circuited to 204
  * _check_company enforces tenancy; _require_engagement_access scopes to the
    engagement team
  * role gates: view = _can_view_audit; generate/promote = _can_manage_audit
  * mutations run inside db_service._conn_cursor and write the audit_trail
  * _json_ok / _json_err response envelope

Endpoints
  GET  /api/companies/<cid>/drafting/catalog?engagement_id=
       Stages x documents the workflow drafts at each stage, with the
       generation state of each (has drafts, latest status).
  GET  /api/companies/<cid>/drafting/opinion-recommendation?engagement_id=
       The ISA 705 recommendation computed from findings, misstatements,
       materiality and evidence state (with rationale + inputs).
  POST /api/companies/<cid>/drafting/generate
       {engagement_id, doc_type, opinion_type?, opinion_basis?, object_id?}
       -> generates the document with industry wording from system data and
       stores it as a draft (status 'draft').
  GET  /api/companies/<cid>/drafting/drafts?engagement_id=
  GET  /api/companies/<cid>/drafting/drafts/<id>            (full content)
  POST /api/companies/<cid>/drafting/drafts/<id>/status     {status}
  POST /api/companies/<cid>/drafting/drafts/<id>/promote
       Promotes an approved report/letter draft into audit_reports /
       management_letters (status 'draft'), after which the existing
       authorise -> issue flow (signatures, immutable versions) applies.
"""
from __future__ import annotations

import json

from flask import Blueprint, g, request

from BackEnd.Services.auth_middleware import require_auth
from BackEnd.Services.db_service import db_service
from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _body_json,
    _check_company, _require_engagement_access,
    _can_view_audit, _can_manage_audit,
)
from BackEnd.Services.practitioner.report_drafting import (
    drafting_service, isa_wording, opinion_engine,
)
from BackEnd.Services.practitioner.report_drafting.context_builder import build_context

bp = Blueprint("aar_drafting_bp", __name__)


def _payload() -> dict:
    return getattr(g, "current_user", None) or {}


def _actor(payload) -> int:
    try:
        return int(payload.get("id") or payload.get("user_id") or payload.get("sub") or 0)
    except (TypeError, ValueError):
        return 0


# ─────────────────────────────────────────────────────────────────────────────
# Stage catalog with generation state
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/drafting/catalog", methods=["GET", "OPTIONS"])
@require_auth
def drafting_catalog(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    if not engagement_id:
        return _json_err("engagement_id is required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err

    drafts = drafting_service.list_drafts(db_service, cid, engagement_id)
    latest: dict = {}
    for d in drafts:
        key = (d.get("doc_type"), d.get("promoted_object_id"))
        if key not in latest:
            latest[key] = d
    catalog = []
    for stage in drafting_service.STAGE_CATALOG:
        docs = []
        for d in stage["documents"]:
            lt = latest.get((d["doc_type"], None))
            docs.append({
                **d,
                "latest_draft": {
                    "id": lt.get("id"), "status": lt.get("status"),
                    "title": lt.get("title"), "opinion_type": lt.get("opinion_type"),
                    "updated_at": str(lt.get("updated_at")),
                } if lt else None,
            })
        catalog.append({"stage": stage["stage"], "label": stage["label"],
                        "isa": stage["isa"], "documents": docs})
    return _json_ok({"engagement_id": engagement_id, "stages": catalog,
                     "opinion_options": opinion_engine.options_catalog()})


# ─────────────────────────────────────────────────────────────────────────────
# Opinion recommendation (ISA 705 from the engagement's own data)
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/drafting/opinion-recommendation", methods=["GET", "OPTIONS"])
@require_auth
def opinion_recommendation(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    if not engagement_id:
        return _json_err("engagement_id is required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    ctx = build_context(db_service, cid, engagement_id)
    rec = opinion_engine.recommend_opinion(ctx)
    return _json_ok({
        "engagement_id": engagement_id,
        "recommendation": rec,
        "options": opinion_engine.options_catalog(),
    })


# ─────────────────────────────────────────────────────────────────────────────
# Generate a document (the core drafting action)
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/drafting/generate", methods=["POST", "OPTIONS"])
@require_auth
def generate_document(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted to generate documents.", 403)
    body = _body_json()
    engagement_id = body.get("engagement_id")
    doc_type = (body.get("doc_type") or "").strip()
    if not engagement_id or not doc_type:
        return _json_err("engagement_id and doc_type are required.", 400)
    member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
    if err:
        return err
    actor = _actor(payload)
    try:
        result = drafting_service.generate_document(
            db_service, cid, engagement_id, doc_type, actor,
            opinion_type=body.get("opinion_type"),
            opinion_basis=body.get("opinion_basis"),
            object_id=body.get("object_id"),
        )
        include_text = bool(body.get("include_plain_text"))
        out = {
            "draft_id": result["draft_id"],
            "doc": result["doc"],
            "opinion_recommendation": result["opinion_recommendation"],
        }
        if include_text:
            out["plain_text"] = result["plain_text"]
        return _json_ok(out, 201)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        return _json_err(str(e), 500)


# ─────────────────────────────────────────────────────────────────────────────
# Drafts: list / get / status / promote
# ─────────────────────────────────────────────────────────────────────────────
@bp.route("/api/companies/<int:cid>/drafting/drafts", methods=["GET", "OPTIONS"])
@require_auth
def list_drafts(cid):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    engagement_id = request.args.get("engagement_id", type=int)
    if engagement_id:
        member, err = _require_engagement_access(payload, cid, engagement_id, db_service)
        if err:
            return err
    rows = drafting_service.list_drafts(db_service, cid, engagement_id)
    return _json_ok({"items": rows, "count": len(rows)})


@bp.route("/api/companies/<int:cid>/drafting/drafts/<int:draft_id>", methods=["GET", "OPTIONS"])
@require_auth
def get_draft(cid, draft_id):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_view_audit(payload):
        return _json_err("Not permitted.", 403)
    draft = drafting_service.get_draft(db_service, cid, draft_id)
    if not draft:
        return _json_err("Draft not found.", 404)
    member, err = _require_engagement_access(payload, cid, draft["engagement_id"], db_service)
    if err:
        return err
    content = draft.get("content_json")
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except Exception:
            content = None
    draft["content_json"] = content
    return _json_ok({"draft": draft, "plain_text": isa_wording.render_plain(content) if content else None})


@bp.route("/api/companies/<int:cid>/drafting/drafts/<int:draft_id>/status", methods=["POST", "OPTIONS"])
@require_auth
def set_draft_status(cid, draft_id):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted.", 403)
    draft = drafting_service.get_draft(db_service, cid, draft_id)
    if not draft:
        return _json_err("Draft not found.", 404)
    member, err = _require_engagement_access(payload, cid, draft["engagement_id"], db_service)
    if err:
        return err
    body = _body_json()
    status = (body.get("status") or "").strip().lower()
    try:
        ok = drafting_service.set_draft_status(db_service, cid, draft_id, status, _actor(payload))
    except ValueError as e:
        return _json_err(str(e), 400)
    return _json_ok({"draft_id": draft_id, "status": status, "updated": ok})


@bp.route("/api/companies/<int:cid>/drafting/drafts/<int:draft_id>/promote", methods=["POST", "OPTIONS"])
@require_auth
def promote_draft(cid, draft_id):
    if request.method == "OPTIONS":
        return _options()
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return denied
    if not _can_manage_audit(payload):
        return _json_err("Not permitted.", 403)
    draft = drafting_service.get_draft(db_service, cid, draft_id)
    if not draft:
        return _json_err("Draft not found.", 404)
    member, err = _require_engagement_access(payload, cid, draft["engagement_id"], db_service)
    if err:
        return err
    try:
        result = drafting_service.promote_draft(db_service, cid, draft_id, _actor(payload))
    except LookupError as e:
        return _json_err(str(e), 404)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        return _json_err(str(e), 500)
    return _json_ok(result, 201)
