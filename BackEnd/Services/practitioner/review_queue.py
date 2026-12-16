from flask import Blueprint, request, current_app, make_response, jsonify
from BackEnd.Services.auth_middleware import require_auth
from BackEnd.Services.practitioner.practitioner_engagements import _corsify, _json_ok, _json_err
from BackEnd.Services.db_service import db_service
from BackEnd.Services.assets.ppe_reporting import _audit_safe

review_queue_bp = Blueprint("review_queue", __name__)

# [integration-patch] unified review spine: audit objects join the practice queue
REVIEW_QUEUE_TYPES = {
    "reporting_item",
    "deliverable",
    "posting_activity",
    "monthly_close",
    "year_end",
    "signoff",
    "audit_procedure",
    "audit_finding",
    "audit_adjustment",
    "audit_report",
    "management_letter",
}

# [integration-patch] audit queue metadata: table + display columns + status machine
AUDIT_QUEUE_META = {
    "audit_procedure": {
        "table": "audit_procedures", "name_expr": "p.description",
        "detail_expr": "p.description", "priority_expr": "NULL",
        "statuses": {"planned", "in_progress", "completed", "waived"},
    },
    "audit_finding": {
        "table": "audit_findings", "name_expr": "COALESCE(p.description, f.finding_type)",
        "detail_expr": "f.description", "priority_expr": "f.severity",
        "statuses": {"open", "in_progress", "cleared", "waived"},
        "joins": "LEFT JOIN {schema}.audit_procedures p ON p.id = f.procedure_id",
    },
    "audit_adjustment": {
        "table": "audit_adjustments", "name_expr": "a.account_name",
        "detail_expr": "a.rationale", "priority_expr": "NULL",
        "statuses": {"proposed", "submitted", "posted"},
        "no_post_via_queue": True,
    },
    "audit_report": {
        "table": "audit_reports",
        "name_expr": "COALESCE(r.report_type, 'audit report') || ' - ' || COALESCE(UPPER(r.opinion_type), 'DRAFT')",
        "detail_expr": "r.report_type", "priority_expr": "NULL",
        "statuses": {"draft", "in_review", "approved"},
        "no_issue_via_queue": True,
    },
    "management_letter": {
        "table": "management_letters", "name_expr": "COALESCE(m.letter_type, 'management letter')",
        "detail_expr": "m.letter_type", "priority_expr": "NULL",
        "statuses": {"draft", "reviewed", "issued"},
    },
}

def _audit_set_status(cur, company_id, queue_type, source_id, status, updated_by_user_id):
    """Status dispatch into the AAR state machines (audit trail written by caller)."""
    import re as _re
    meta = AUDIT_QUEUE_META[queue_type]
    schema = db_service.company_schema(company_id)
    table = meta["table"]
    if not _re.match(r"^[a-z_]+$", table):
        raise ValueError("bad table")
    cur.execute(
        f"UPDATE {schema}.{table} SET status=%s, updated_by=%s, updated_at=NOW() "
        f"WHERE id=%s AND company_id=%s RETURNING id",
        (status, updated_by_user_id, source_id, company_id),
    )
    row = cur.fetchone()
    return (row["id"] if isinstance(row, dict) else row[0]) if row else None

def _audit_queue_rows(cur, company_id, *, queue_type=None, engagement_id=None,
                      status=None, q=None, limit=100, offset=0):
    """Audit-side queue rows shaped like the practice-queue rows."""
    schema = db_service.company_schema(company_id)
    selected = [queue_type] if queue_type else list(AUDIT_QUEUE_META.keys())
    rows = []
    for qt in selected:
        meta = AUDIT_QUEUE_META[qt]
        alias = {"audit_procedure": "t", "audit_finding": "f",
                 "audit_adjustment": "a", "audit_report": "r",
                 "management_letter": "m"}[qt]
        joins = meta.get("joins", "").replace("{schema}", schema)
        where = [f"{alias}.company_id = %s"]
        params = [company_id]
        if engagement_id:
            where.append(f"{alias}.engagement_id = %s")
            params.append(engagement_id)
        if status:
            where.append(f"LOWER({alias}.status) = %s")
            params.append(status)
        if q:
            where.append(f"({meta['name_expr']} ILIKE %s OR {meta['detail_expr']} ILIKE %s)")
            params.extend([f"%{q}%", f"%{q}%"])
        table = meta["table"]
        if not _re.match(r"^[a-z_]+$", table):
            raise ValueError("bad table")
        sql = (
            f"SELECT {alias}.*, "
            f"{meta['name_expr']} AS item_name, "
            f"{meta['priority_expr']} AS priority, "
            f"e.customer_id, e.engagement_name, e.engagement_code, e.engagement_type, "
            f"e.status AS engagement_status, e.priority AS engagement_priority, "
            f"e.due_date AS engagement_due_date, c.name AS customer_name, "
            f"CONCAT(COALESCE(au.first_name, ''), CASE WHEN au.last_name IS NOT NULL AND au.last_name <> '' THEN ' ' || au.last_name ELSE '' END) AS assigned_user_name, "
            f"NULL::text AS reviewer_user_name "
            f"FROM {schema}.{table} {alias} "
            f"JOIN {schema}.engagements e ON e.id = {alias}.engagement_id "
            f"JOIN {schema}.customers c ON c.id = e.customer_id "
            f"{joins} "
            f"LEFT JOIN public.users au ON au.id = {alias}.created_by "
            f"WHERE " + " AND ".join(where) +
            f" ORDER BY {alias}.updated_at DESC NULLS LAST, {alias}.id DESC "
            f" LIMIT %s OFFSET %s"
        )
        qparams = params + [limit, offset]
        cur.execute(sql, tuple(qparams))
        for r in cur.fetchall():
            d = dict(r) if isinstance(r, dict) else dict(zip([c0[0] for c0 in cur.description], r))
            d["queue_type"] = qt
            rows.append(d)
    rows.sort(key=lambda x: (x.get("updated_at") is not None, x.get("updated_at")), reverse=True)
    return rows

def _audit_summary_counts(cur, company_id, engagement_id=None):
    """Open-item counts per audit queue type, merged into the queue summary."""
    schema = db_service.company_schema(company_id)
    out = {}
    for qt, meta in AUDIT_QUEUE_META.items():
        table = meta["table"]
        if not _re.match(r"^[a-z_]+$", table):
            raise ValueError("bad table")
        try:
            sql = f"SELECT status, COUNT(*) AS n FROM {schema}.{table} WHERE company_id=%s"
            params = [company_id]
            if engagement_id:
                sql += " AND engagement_id=%s"
                params.append(engagement_id)
            sql += " GROUP BY status"
            cur.execute(sql, tuple(params))
            per = {r["status"] if isinstance(r, dict) else r[0]:
                   (r["n"] if isinstance(r, dict) else r[1]) for r in cur.fetchall()}
            open_set = meta["statuses"] - {"completed", "cleared", "posted", "waived", "issued", "approved"}
            out[qt] = {"open": sum(n for s, n in per.items() if s in open_set), "by_status": per}
        except Exception as exc:
            out[qt] = {"open": 0, "by_status": {}, "error": str(exc)}
    out["audit_open_total"] = sum(v.get("open", 0) for k, v in out.items() if isinstance(v, dict) and "open" in v)
    return out

import re as _re



def _parse_int(value, default=None):
    try:
        if value in (None, "", "null"):
            return default
        return int(value)
    except Exception:
        return default


def _parse_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _deny_if_wrong_company(
    payload,
    company_id: int,
    *,
    db_service,
    engagement_id: int | None = None,
):
    role = (payload.get("role") or "").strip().lower()
    if role == "admin":
        return None

    user_id = payload.get("user_id") or payload.get("sub")
    try:
        user_id = int(user_id) if user_id is not None else None
    except Exception:
        user_id = None

    if not user_id:
        return jsonify({"ok": False, "error": "AUTH|missing_user_id"}), 401

    try:
        target_company_id = int(company_id)
    except Exception:
        return jsonify({"ok": False, "error": "AUTH|invalid_company_id"}), 400

    token_company_id = payload.get("token_company_id", payload.get("company_id"))
    try:
        token_company_id = int(token_company_id) if token_company_id is not None else None
    except Exception:
        token_company_id = None

    allowed_company_ids = (
        payload.get("token_allowed_company_ids")
        or payload.get("allowed_company_ids")
        or []
    )
    try:
        allowed_company_ids = [int(x) for x in allowed_company_ids]
    except Exception:
        allowed_company_ids = []

    # direct access
    if target_company_id == token_company_id:
        return None

    if target_company_id in allowed_company_ids:
        return None

    # delegated access through engagement workspaces
    candidate_home_company_ids = []
    if token_company_id is not None:
        candidate_home_company_ids.append(token_company_id)

    for cid in allowed_company_ids:
        if cid not in candidate_home_company_ids:
            candidate_home_company_ids.append(cid)

    for home_company_id in candidate_home_company_ids:
        try:
            with db_service._conn_cursor() as (_, cur):
                delegated_ok = db_service.user_has_delegated_company_access(
                    cur,
                    user_id=user_id,
                    company_id=home_company_id,
                    target_company_id=target_company_id,
                    engagement_id=engagement_id,
                )
            if delegated_ok:
                return None
        except Exception as e:
            print("DELEGATED ACCESS CHECK FAILED", {
                "user_id": user_id,
                "home_company_id": home_company_id,
                "target_company_id": target_company_id,
                "engagement_id": engagement_id,
                "error": str(e),
            })

    return jsonify({"ok": False, "error": "Access denied for this company"}), 403


def _can_manage_review_queue(payload: dict) -> bool:
    role = (payload.get("user_role") or payload.get("role") or "").strip().lower()
    access_level = (payload.get("access_level") or "").strip().lower()

    return role in {
        "admin",
        "manager",
        "partner",
        "reviewer",
        "supervisor",
    } or access_level in {
        "admin",
        "manager",
        "partner",
        "reviewer",
    }

def _review_queue_audit(
    *,
    cur,
    company_id: int,
    payload: dict,
    action: str,
    entity_id,
    entity_ref: str | None = None,
    before_json: dict | None = None,
    after_json: dict | None = None,
    message: str | None = None,
):
    _audit_safe(
        company_id=company_id,
        payload=payload,
        module="review_queue",
        action=action,
        entity_type="review_queue_item",
        entity_id=str(entity_id),
        entity_ref=entity_ref,
        before_json=before_json,
        after_json=after_json,
        message=message,
        cur=cur,
    )

def _queue_item_ref(row: dict | None, queue_type: str, source_id: int) -> str:
    row = row or {}
    return (
        row.get("item_name")
        or row.get("deliverable_name")
        or row.get("task_name")
        or row.get("step_name")
        or row.get("description")
        or row.get("reference_no")
        or f"{queue_type}:{source_id}"
    )

def _validate_queue_type(queue_type: str):
    qt = (queue_type or "").strip().lower()
    if qt not in REVIEW_QUEUE_TYPES:
        return None
    return qt


@review_queue_bp.route("/api/companies/<int:cid>/review-queue/summary", methods=["GET", "OPTIONS"])
@require_auth
def review_queue_summary_route(cid: int):
    if request.method == "OPTIONS":
        return _corsify(make_response("", 204))

    try:
        company_id = int(cid)
        payload = request.jwt_payload or {}

        engagement_id = _parse_int(request.args.get("engagement_id"))

        deny = _deny_if_wrong_company(
            payload,
            int(company_id),
            db_service=db_service,
            engagement_id=engagement_id,
        )
        if deny:
            return deny

        customer_id = _parse_int(request.args.get("customer_id"))
        current_user_id = _parse_int(payload.get("id"))

        with db_service._conn_cursor() as (conn, cur):
            row = db_service.get_review_queue_summary(
                cur,
                company_id,
                customer_id=customer_id,
                engagement_id=engagement_id,
                current_user_id=current_user_id,
            )
            # [integration-patch] merge audit open-item counts into the queue summary
            try:
                audit_counts = _audit_summary_counts(cur, company_id, engagement_id=engagement_id)
            except Exception:
                audit_counts = {}

        row = dict(row or {})
        row["audit"] = audit_counts
        return _json_ok({"row": row})

    except Exception as e:
        current_app.logger.exception("review_queue_summary_route failed")
        return _json_err(str(e), 500)


@review_queue_bp.route("/api/companies/<int:cid>/review-queue/items", methods=["GET", "OPTIONS"])
@require_auth
def review_queue_items_route(cid: int):
    if request.method == "OPTIONS":
        return _corsify(make_response("", 204))

    try:
        company_id = int(cid)
        payload = request.jwt_payload or {}

        engagement_id = _parse_int(request.args.get("engagement_id"))

        deny = _deny_if_wrong_company(
            payload,
            int(company_id),
            db_service=db_service,
            engagement_id=engagement_id,
        )
        if deny:
            return deny

        queue_type = request.args.get("queue_type")
        if queue_type:
            queue_type = _validate_queue_type(queue_type)
            if not queue_type:
                return _json_err("Invalid queue_type.", 400)

        customer_id = _parse_int(request.args.get("customer_id"))
        engagement_id = _parse_int(request.args.get("engagement_id"))
        status = (request.args.get("status") or "").strip().lower() or None
        priority = (request.args.get("priority") or "").strip().lower() or None
        mine_only = _parse_bool(request.args.get("mine_only"), False)
        q = (request.args.get("q") or "").strip() or None
        limit = _parse_int(request.args.get("limit"), 100)
        offset = _parse_int(request.args.get("offset"), 0)
        current_user_id = _parse_int(payload.get("id"))

        with db_service._conn_cursor() as (conn, cur):
            # [integration-patch] unified spine: audit queue types read from the AAR tables
            if queue_type in AUDIT_QUEUE_META:
                rows = _audit_queue_rows(
                    cur, company_id, queue_type=queue_type,
                    engagement_id=engagement_id, status=status, q=q,
                    limit=limit, offset=offset,
                )
            else:
                rows = db_service.list_review_queue_items(
                    cur,
                    company_id,
                    customer_id=customer_id,
                    engagement_id=engagement_id,
                    queue_type=queue_type,
                    status=status,
                    priority=priority,
                    mine_only=mine_only,
                    current_user_id=current_user_id,
                    q=q,
                    limit=limit,
                    offset=offset,
                )
                if queue_type is None:
                    try:
                        rows = list(rows or []) + _audit_queue_rows(
                            cur, company_id, queue_type=None,
                            engagement_id=engagement_id, status=status, q=q,
                            limit=limit, offset=0,
                        )
                    except Exception:
                        pass

        return _json_ok({"rows": rows or []})

    except Exception as e:
        current_app.logger.exception("review_queue_items_route failed")
        return _json_err(str(e), 500)


@review_queue_bp.route(
    "/api/companies/<int:cid>/review-queue/items/<string:queue_type>/<int:source_id>",
    methods=["GET", "OPTIONS"],
)
@require_auth
def review_queue_item_detail_route(cid: int, queue_type: str, source_id: int):
    if request.method == "OPTIONS":
        return _corsify(make_response("", 204))

    try:
        company_id = int(cid)
        payload = request.jwt_payload or {}

        engagement_id = _parse_int(request.args.get("engagement_id"))

        deny = _deny_if_wrong_company(
            payload,
            int(company_id),
            db_service=db_service,
            engagement_id=engagement_id,
        )
        if deny:
            return deny

        queue_type = _validate_queue_type(queue_type)
        if not queue_type:
            return _json_err("Invalid queue_type.", 400)

        with db_service._conn_cursor() as (conn, cur):
            row = db_service.get_review_queue_item_detail(
                cur,
                company_id,
                queue_type=queue_type,
                source_id=source_id,
            )

        if not row:
            return _json_err("Review queue item not found.", 404)

        return _json_ok({"row": row})

    except Exception as e:
        current_app.logger.exception("review_queue_item_detail_route failed")
        return _json_err(str(e), 500)


@review_queue_bp.route(
    "/api/companies/<int:cid>/review-queue/items/<string:queue_type>/<int:source_id>/status",
    methods=["POST", "OPTIONS"],
)
@require_auth
def review_queue_item_status_route(cid: int, queue_type: str, source_id: int):
    if request.method == "OPTIONS":
        return _corsify(make_response("", 204))

    try:
        company_id = int(cid)
        payload = request.jwt_payload or {}

        engagement_id = _parse_int(request.args.get("engagement_id"))

        deny = _deny_if_wrong_company(
            payload,
            int(company_id),
            db_service=db_service,
            engagement_id=engagement_id,
        )
        if deny:
            return deny

        if not _can_manage_review_queue(payload):
            return _json_err("You do not have permission to update review queue items.", 403)

        queue_type = _validate_queue_type(queue_type)
        if not queue_type:
            return _json_err("Invalid queue_type.", 400)

        body = request.get_json(silent=True) or {}
        status = (body.get("status") or "").strip().lower()
        completed_at = body.get("completed_at")

        if not status:
            return _json_err("status is required.", 400)

        # [integration-patch] audit queue status dispatch (state machines + guards)
        if queue_type in AUDIT_QUEUE_META:
            meta = AUDIT_QUEUE_META[queue_type]
            if status not in meta["statuses"]:
                return _json_err(
                    f"Invalid status '{status}' for {queue_type}. "
                    f"Allowed: {sorted(meta['statuses'])}.", 400)
            if status == "posted" and meta.get("no_post_via_queue"):
                return _json_err(
                    "Adjustments become posted through the linked journal in the "
                    "adjustment workflow so the books and the audit file stay in step.", 409)
            if status == "issued" and meta.get("no_issue_via_queue"):
                return _json_err(
                    "Reports are issued only through the authorise/issue flow with "
                    "captured signatures (separation of duties).", 409)
            with db_service._conn_cursor() as (conn, cur):
                updated_id = _audit_set_status(
                    cur, company_id, queue_type, source_id, status,
                    updated_by_user_id=_parse_int(payload.get("id")),
                )
                if not updated_id:
                    return _json_err("Review queue item not found.", 404)
                _review_queue_audit(
                    cur=cur,
                    company_id=company_id,
                    payload=payload,
                    action="set_review_queue_item_status",
                    entity_id=f"{queue_type}:{source_id}",
                    entity_ref=f"{queue_type}:{source_id}",
                    before_json=None,
                    after_json={"status": status},
                    message=f"Changed review queue item {queue_type}:{source_id} status to {status}",
                )
            return _json_ok({"row": {"queue_type": queue_type, "id": updated_id, "status": status}})

        with db_service._conn_cursor() as (conn, cur):
            before_row = db_service.get_review_queue_item_detail(
                cur,
                company_id,
                queue_type=queue_type,
                source_id=source_id,
            )
            if not before_row:
                return _json_err("Review queue item not found.", 404)

            updated_id = db_service.set_review_queue_item_status(
                cur,
                company_id,
                queue_type=queue_type,
                source_id=source_id,
                status=status,
                updated_by_user_id=_parse_int(payload.get("id")),
                completed_at=completed_at,
            )
            if not updated_id:
                return _json_err("Review queue item not found.", 404)

            row = db_service.get_review_queue_item_detail(
                cur,
                company_id,
                queue_type=queue_type,
                source_id=source_id,
            ) or {
                **before_row,
                "status": status,
                "completed_at": completed_at,
            }

            _review_queue_audit(
                cur=cur,
                company_id=company_id,
                payload=payload,
                action="set_review_queue_item_status",
                entity_id=f"{queue_type}:{source_id}",
                entity_ref=_queue_item_ref(row, queue_type, source_id),
                before_json=before_row,
                after_json=row,
                message=f"Changed review queue item {queue_type}:{source_id} status to {status}",
            )

        return _json_ok({"row": row})

    except Exception as e:
        current_app.logger.exception("review_queue_item_status_route failed")
        return _json_err(str(e), 500)

@review_queue_bp.route(
    "/api/companies/<int:cid>/review-queue/items/<string:queue_type>/<int:source_id>/assign",
    methods=["POST", "OPTIONS"],
)
@require_auth
def review_queue_item_assign_route(cid: int, queue_type: str, source_id: int):
    if request.method == "OPTIONS":
        return _corsify(make_response("", 204))

    try:
        company_id = int(cid)
        payload = request.jwt_payload or {}

        engagement_id = _parse_int(request.args.get("engagement_id"))

        deny = _deny_if_wrong_company(
            payload,
            int(company_id),
            db_service=db_service,
            engagement_id=engagement_id,
        )
        if deny:
            return deny

        if not _can_manage_review_queue(payload):
            return _json_err("You do not have permission to assign review queue items.", 403)

        queue_type = _validate_queue_type(queue_type)
        if not queue_type:
            return _json_err("Invalid queue_type.", 400)

        body = request.get_json(silent=True) or {}

        with db_service._conn_cursor() as (conn, cur):
            before_row = db_service.get_review_queue_item_detail(
                cur,
                company_id,
                queue_type=queue_type,
                source_id=source_id,
            )
            if not before_row:
                return _json_err("Review queue item not found.", 404)

            updated_id = db_service.assign_review_queue_item(
                cur,
                company_id,
                queue_type=queue_type,
                source_id=source_id,
                assigned_user_id=_parse_int(body.get("assigned_user_id")),
                reviewer_user_id=_parse_int(body.get("reviewer_user_id")),
                updated_by_user_id=_parse_int(payload.get("id")),
            )
            if not updated_id:
                return _json_err("Review queue item not found.", 404)

            row = db_service.get_review_queue_item_detail(
                cur,
                company_id,
                queue_type=queue_type,
                source_id=source_id,
            ) or {
                **before_row,
                "assigned_user_id": _parse_int(body.get("assigned_user_id")),
                "reviewer_user_id": _parse_int(body.get("reviewer_user_id")),
            }

            _review_queue_audit(
                cur=cur,
                company_id=company_id,
                payload=payload,
                action="assign_review_queue_item",
                entity_id=f"{queue_type}:{source_id}",
                entity_ref=_queue_item_ref(row, queue_type, source_id),
                before_json=before_row,
                after_json=row,
                message=f"Assigned review queue item {queue_type}:{source_id}",
            )

        return _json_ok({"row": row})

    except Exception as e:
        current_app.logger.exception("review_queue_item_assign_route failed")
        return _json_err(str(e), 500)

@review_queue_bp.route(
    "/api/companies/<int:cid>/review-queue/items/<string:queue_type>/<int:source_id>/deactivate",
    methods=["POST", "OPTIONS"],
)
@require_auth
def review_queue_item_deactivate_route(cid: int, queue_type: str, source_id: int):
    if request.method == "OPTIONS":
        return _corsify(make_response("", 204))

    try:
        company_id = int(cid)
        payload = request.jwt_payload or {}

        engagement_id = _parse_int(request.args.get("engagement_id"))

        deny = _deny_if_wrong_company(
            payload,
            int(company_id),
            db_service=db_service,
            engagement_id=engagement_id,
        )
        if deny:
            return deny

        if not _can_manage_review_queue(payload):
            return _json_err("You do not have permission to deactivate review queue items.", 403)

        queue_type = _validate_queue_type(queue_type)
        if not queue_type:
            return _json_err("Invalid queue_type.", 400)

        with db_service._conn_cursor() as (conn, cur):
            before_row = db_service.get_review_queue_item_detail(
                cur,
                company_id,
                queue_type=queue_type,
                source_id=source_id,
            )
            if not before_row:
                return _json_err("Review queue item not found.", 404)

            updated_id = db_service.deactivate_review_queue_item(
                cur,
                company_id,
                queue_type=queue_type,
                source_id=source_id,
                updated_by_user_id=_parse_int(payload.get("id")),
            )
            if not updated_id:
                return _json_err("Review queue item not found.", 404)

            row = db_service.get_review_queue_item_detail(
                cur,
                company_id,
                queue_type=queue_type,
                source_id=source_id,
            ) or {
                **before_row,
                "is_active": False,
            }

            _review_queue_audit(
                cur=cur,
                company_id=company_id,
                payload=payload,
                action="deactivate_review_queue_item",
                entity_id=f"{queue_type}:{source_id}",
                entity_ref=_queue_item_ref(row, queue_type, source_id),
                before_json=before_row,
                after_json=row,
                message=f"Deactivated review queue item {queue_type}:{source_id}",
            )

        return _json_ok({"row": row})

    except Exception as e:
        current_app.logger.exception("review_queue_item_deactivate_route failed")
        return _json_err(str(e), 500)