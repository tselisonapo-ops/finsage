"""
BackEnd/Services/ops_budget_rule_routes.py
==========================================

Budget rule UPDATE / DELETE endpoints for FinSage Nexus (ops).

The ops blueprint already exposes:

    GET  /api/companies/<cid>/ops/budget-rules          (budget.view)
    POST /api/companies/<cid>/ops/budget-rules          (budget.rules.manage)

This module completes the settings flow with:

    PATCH  /api/companies/<cid>/ops/budget-rules/<rule_id>   (budget.rules.manage)
    DELETE /api/companies/<cid>/ops/budget-rules/<rule_id>   (budget.rules.manage)

It is a SEPARATE blueprint so nothing in the existing 6k-line
ops_routes.py has to change. Register it in api_server.py:

    from BackEnd.Services.ops_budget_rule_routes import budget_rule_ops_bp
    app.register_blueprint(budget_rule_ops_bp)

Column values are validated against the CHECK constraints that
already exist on {schema}.ops_budget_rules:

    control_mode IN ('none','warn','block','escalate')
    budget_basis  IN ('month','ytd','full_period')
"""

from flask import Blueprint, jsonify, request, g

from BackEnd.Services.auth_middleware import require_auth
from BackEnd.Services.ops_auth import require_ops_permission
from BackEnd.Services.db_service import db_service

budget_rule_ops_bp = Blueprint(
    "ops_budget_rule_routes",
    __name__,
    url_prefix="/api/companies/<int:company_id>/ops",
)

# Allowed updatable columns (mirrors the INSERT column list in
# ops_routes.create_budget_rule, minus company_id/created_by).
_UPDATABLE_FIELDS = {
    "name": str,
    "request_type_id": int,
    "account_code": str,
    "department_id": int,
    "branch_id": int,
    "project_id": int,
    "cost_center_id": int,
    "require_budget_check": bool,
    "control_mode": str,
    "budget_basis": str,
    "tolerance_amount": float,
    "tolerance_percent": float,
    "require_finance_review": bool,
    "finance_role_code": str,
    "priority": int,
    "is_active": bool,
}

_CONTROL_MODES = {"none", "warn", "block", "escalate"}
_BUDGET_BASES = {"month", "ytd", "full_period"}


def _uid():
    user = getattr(g, "current_user", {}) or {}
    return int(user.get("id") or user.get("user_id") or 0)


def _audit_meta():
    forwarded = request.headers.get("X-Forwarded-For")
    ip = (
        forwarded.split(",")[0].strip()
        if forwarded
        else request.remote_addr
    )
    return {
        "ip_address": ip,
        "user_agent": request.headers.get("User-Agent"),
    }


def _clean_rule_payload(body: dict):
    """Normalise and validate the PATCH payload."""
    body = body or {}
    data = {}

    for field, cast in _UPDATABLE_FIELDS.items():
        if field not in body:
            continue
        value = body.get(field)

        if value is None:
            if cast in (int, float):
                # Nullable FK columns may be cleared; numeric
                # controls fall back to 0.
                if field in (
                    "request_type_id",
                    "department_id",
                    "branch_id",
                    "project_id",
                    "cost_center_id",
                ):
                    data[field] = None
                else:
                    data[field] = 0
            elif cast == str:
                data[field] = ""
            else:
                data[field] = False
            continue

        try:
            if cast is int:
                data[field] = int(value)
            elif cast is float:
                data[field] = float(value)
            elif cast is bool:
                data[field] = bool(value)
            else:
                data[field] = str(value).strip()
        except (TypeError, ValueError):
            raise ValueError(f"Invalid value for '{field}'.")

    # Free-text nullable fields: blank string -> NULL
    for fk_field in (
        "request_type_id",
        "department_id",
        "branch_id",
        "project_id",
        "cost_center_id",
        "account_code",
    ):
        if data.get(fk_field) == "":
            data[fk_field] = None

    if "name" in data and not data["name"]:
        raise ValueError("Rule name cannot be empty.")

    if "control_mode" in data and data["control_mode"] not in _CONTROL_MODES:
        raise ValueError(
            "control_mode must be one of: "
            + ", ".join(sorted(_CONTROL_MODES))
        )

    if "budget_basis" in data and data["budget_basis"] not in _BUDGET_BASES:
        raise ValueError(
            "budget_basis must be one of: "
            + ", ".join(sorted(_BUDGET_BASES))
        )

    if "tolerance_percent" in data and (
        data["tolerance_percent"] < 0 or data["tolerance_percent"] > 100
    ):
        raise ValueError("Tolerance percent must be between 0 and 100.")

    if "tolerance_amount" in data and data["tolerance_amount"] < 0:
        raise ValueError("Tolerance amount cannot be negative.")

    if not data:
        raise ValueError("No updatable fields supplied.")

    return data


def _fetch_rule(schema, company_id, rule_id):
    return db_service.fetch_one(
        f"""
        SELECT *
        FROM {schema}.ops_budget_rules
        WHERE company_id=%s AND id=%s
        LIMIT 1;
        """,
        (int(company_id), int(rule_id)),
    )


@budget_rule_ops_bp.patch("/budget-rules/<int:rule_id>")
@require_auth
@require_ops_permission("budget.rules.manage")
def update_budget_rule(company_id, rule_id):
    schema = db_service.company_schema(company_id)

    before = _fetch_rule(schema, company_id, rule_id)
    if not before:
        return jsonify({"error": "Budget rule not found."}), 404

    try:
        data = _clean_rule_payload(
            request.get_json(silent=True) or {}
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    sets = ", ".join(f"{col}=%s" for col in data)
    vals = list(data.values())
    vals.append(int(rule_id))

    row = db_service.fetch_one(
        f"""
        UPDATE {schema}.ops_budget_rules
        SET {sets}, updated_at=NOW()
        WHERE id=%s
        RETURNING *;
        """,
        tuple(vals),
    )

    try:
        db_service.append_ops_event(
            company_id,
            event_type="budget_rule.updated",
            module="budget",
            entity_type="ops_budget_rules",
            entity_id=int(rule_id),
            action="update",
            actor_user_id=_uid(),
            before_json=before,
            after_json=row,
            **_audit_meta(),
        )
    except Exception:
        # Audit must never break the response.
        pass

    return jsonify(row), 200


@budget_rule_ops_bp.delete("/budget-rules/<int:rule_id>")
@require_auth
@require_ops_permission("budget.rules.manage")
def delete_budget_rule(company_id, rule_id):
    schema = db_service.company_schema(company_id)

    before = _fetch_rule(schema, company_id, rule_id)
    if not before:
        return jsonify({"error": "Budget rule not found."}), 404

    row = db_service.fetch_one(
        f"""
        DELETE FROM {schema}.ops_budget_rules
        WHERE id=%s AND company_id=%s
        RETURNING id;
        """,
        (int(rule_id), int(company_id)),
    )

    if not row:
        return jsonify({"error": "Budget rule not found."}), 404

    try:
        db_service.append_ops_event(
            company_id,
            event_type="budget_rule.deleted",
            module="budget",
            entity_type="ops_budget_rules",
            entity_id=int(rule_id),
            action="delete",
            actor_user_id=_uid(),
            before_json=before,
            after_json=None,
            **_audit_meta(),
        )
    except Exception:
        pass

    return jsonify({"ok": True, "deleted_id": int(rule_id)}), 200
