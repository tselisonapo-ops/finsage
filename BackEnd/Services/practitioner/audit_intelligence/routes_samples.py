"""FinSage AI Audit Intelligence — audit sampling routes (plan §8.5, Phase 13).

Auditor-driven, deterministic, reproducible samples over the engagement's
accounting populations:
    * population: journal headers | sales invoices | supplier payments |
      ledger lines | payroll run lines (Mode A) or parsed journals (Mode B)
    * selection: Monetary Unit Sampling (interval + documented seed) or
      seeded random record sampling
    * evaluation: MUS tainting-factor projection with upper bound vs the
      tolerable misstatement (ISA 530 language)

Samples are persisted in audit_ai_samples with the full selection working so
a reviewer can re-perform the selection from the seed.
"""
from __future__ import annotations

from flask import Blueprint, current_app, request

from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _body_json, _query_str, _query_int,
    _payload, _actor, _check_company, _can_view_audit, _can_manage_audit,
    _audit_aar,
)
from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
from BackEnd.Services.practitioner.audit_intelligence.permissions import (
    _resolve_engagement, _resolve_audit_target,
)
from BackEnd.Services.practitioner.audit_intelligence.accounting_data import (
    AccountingDataAccess,
)
from BackEnd.Services.practitioner.audit_intelligence.analytics import sampling

bp = Blueprint("aar_intelligence_samples_bp", __name__)

ENTITY = "audit_ai_sample"


def _guard(cid: int, engagement_id: int, manage: bool = False):
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return None, None, None, denied
    if manage and not _can_manage_audit(payload):
        return None, None, None, _json_err("Not permitted to manage audit samples.", 403)
    if not manage and not _can_view_audit(payload):
        return None, None, None, _json_err("Not permitted to view audit samples.", 403)
    member, err, eng = _resolve_engagement(payload, cid, engagement_id)
    if err:
        return None, None, None, err
    return payload, member, eng, None


def _build_population(cid: int, eng: dict, snapshot: Optional[dict],
                      population_type: str) -> list[dict]:
    """Pull the raw records for the requested population.

    Mode A reads the client records (read-only); Mode B reads the latest
    parsed snapshot. Ledger/payroll populations are bounded for memory safety.
    """
    if population_type == "journals" and not _resolve_audit_target(eng):
        data = (snapshot or {}).get("data_json") or {}
        return data.get("journals") or []
    if not _resolve_audit_target(eng):
        raise ValueError("This population requires an integrated client engagement "
                         "(Mode A) or, for journals, a parsed external snapshot.")
    access = AccountingDataAccess(cid, eng)
    if population_type == "journals":
        return access.get_journals(limit=5000)
    if population_type == "invoices":
        pe = str(eng.get("fiscal_year_end") or "")
        return access.get_invoices(date_from=f"{pe[:4]}-01-01", date_to=pe or None)
    if population_type == "vendor_payments":
        return access.get_vendor_payments()
    if population_type == "ledger":
        pe = str(eng.get("fiscal_year_end") or "")
        return access.get_ledger_period(f"{pe[:4]}-01-01", pe)
    if population_type == "payroll_lines":
        return access.get_payroll_run_lines()
    raise ValueError(f"Unsupported population type: {population_type}")


@bp.route("/api/companies/<int:cid>/ai-audit/samples", methods=["GET", "POST", "OPTIONS"])
def ai_samples(cid: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json() if request.method == "POST" else {}
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        if not engagement_id:
            return _json_err("engagement_id is required.", 400)
        payload, member, eng, denied = _guard(cid, engagement_id,
                                              manage=(request.method == "POST"))
        if denied:
            return denied
        if request.method == "GET":
            return _json_ok({"samples": ai_data.list_samples(cid, engagement_id)})

        population_type = str(body.get("population_type") or "").strip()
        method = str(body.get("selection_method") or "mus").strip().lower()
        if population_type not in sampling.POPULATION_TYPES:
            return _json_err(f"population_type must be one of: "
                             f"{', '.join(sampling.POPULATION_TYPES)}", 400)
        if method not in ("mus", "random"):
            return _json_err("selection_method must be 'mus' or 'random'.", 400)

        snapshot = ai_data.get_latest_snapshot(cid, engagement_id)
        records = _build_population(cid, eng, snapshot, population_type)
        population = sampling.build_population(population_type, records)

        actor = _actor(payload)
        seed = int(body.get("seed") or 1)
        selection_meta: dict = {}
        if method == "mus":
            try:
                tolerable = float(body.get("tolerable_misstatement") or 0) or None
                expected = float(body.get("expected_misstatement") or 0) or None
                conf = float(body.get("confidence_factor") or 3.0)
            except (TypeError, ValueError):
                return _json_err("tolerable_misstatement / expected_misstatement / "
                                 "confidence_factor must be numeric.", 400)
            if not tolerable:
                return _json_err("tolerable_misstatement is required for MUS selection "
                                 "(use the approved materiality or a fraction of it).", 400)
            try:
                sizing = sampling.mus_sample_size(population["total_value"], tolerable,
                                                  expected or 0.0, conf)
            except ValueError as ve:
                return _json_err(str(ve), 400)
            n = int(body.get("sample_size") or sizing["sample_size"])
            sel = sampling.mus_select(population, n, seed)
            selection_meta = {"sizing": sizing, "random_start": sel.get("random_start")}
            item_rows = sel["items"]
            sample_size = sel["sample_size"]
            interval = sel["sampling_interval"]
            population_value = population["total_value"]
        else:
            n = int(body.get("sample_size") or 0)
            if n <= 0:
                return _json_err("sample_size is required for random selection.", 400)
            sel = sampling.random_sample(population, n, seed)
            strat = sampling.stratify(population)
            selection_meta = {"stratification": strat["strata"]}
            item_rows = sel["items"]
            sample_size = sel["sample_size"]
            interval = None
            population_value = population["total_value"]

        # trim record payloads to the auditable reference set (traceability, not bulk)
        slim = []
        for it in item_rows:
            rec = it.get("record") or {}
            slim.append({
                "ref": it.get("ref"),
                "amount": it.get("amount"),
                "coverage": it.get("coverage"),
                "selection_method": it.get("selection_method"),
                "source_table": {"journals": "journal", "invoices": "invoices",
                                 "vendor_payments": "vendor_payments",
                                 "ledger": "ledger", "payroll_lines": "payroll_run_lines"
                                 }.get(population_type),
                "source_id": rec.get("id"),
                "date": str(rec.get("date") or rec.get("invoice_date")
                            or rec.get("payment_date") or rec.get("tx_date") or ""),
                "description": str(rec.get("description") or rec.get("memo") or "")[:200],
            })

        sample_id = ai_data.create_sample(cid, engagement_id, {
            "snapshot_id": (snapshot or {}).get("id"),
            "population_type": population_type,
            "selection_method": method,
            "population_size": population["size"],
            "population_value": population_value,
            "tolerable_misstatement": body.get("tolerable_misstatement"),
            "expected_misstatement": body.get("expected_misstatement"),
            "confidence_factor": body.get("confidence_factor"),
            "sample_size": sample_size,
            "sampling_interval": interval,
            "seed": seed,
            "selection_meta": selection_meta,
            "items": slim,
            "status": "selected",
        }, actor)
        _audit_aar(cid, actor, "create_ai_sample", ENTITY, sample_id,
                   entity_ref=f"engagement={engagement_id}",
                   after={"population_type": population_type, "method": method,
                          "sample_size": sample_size, "seed": seed},
                   message=f"{method.upper()} sample selected from {population_type} "
                           f"population ({population['size']} records)")
        return _json_ok({"sample": ai_data.get_sample(cid, sample_id)}, 201)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        current_app.logger.exception("ai_samples failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/samples/<int:sample_id>", methods=["GET", "OPTIONS"])
def ai_sample_detail(cid: int, sample_id: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        sample = ai_data.get_sample(cid, sample_id)
        if not sample or int(sample.get("engagement_id") or 0) != engagement_id:
            return _json_err("Sample not found.", 404)
        return _json_ok({"sample": sample})
    except Exception as e:
        current_app.logger.exception("ai_sample_detail failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/samples/<int:sample_id>/evaluate",
          methods=["POST", "OPTIONS"])
def ai_sample_evaluate(cid: int, sample_id: int):
    """Record audited amounts and evaluate the MUS projection (ISA 530)."""
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        sample = ai_data.get_sample(cid, sample_id)
        if not sample or int(sample.get("engagement_id") or 0) != engagement_id:
            return _json_err("Sample not found.", 404)
        if sample.get("selection_method") != "mus":
            return _json_err("MUS evaluation applies to monetary-unit samples.", 400)
        audited = {str(a.get("ref")): a.get("audited_amount")
                   for a in (body.get("audited") or []) if a.get("ref")}
        items = []
        for it in (sample.get("items") or []):
            it = dict(it)
            if it.get("ref") in audited:
                it["audited_amount"] = audited[it["ref"]]
            items.append(it)
        tolerable = float(sample.get("tolerable_misstatement") or 0) or None
        conf = float(sample.get("confidence_factor") or 3.0)
        evaluation = sampling.mus_evaluate(
            {"items": items, "sampling_interval": sample.get("sampling_interval")},
            tolerable or 0.0, conf)
        actor = _actor(payload)
        with db_transaction() as (conn, cur):
            ai_data.update_sample(cid, sample_id, {
                "items": items, "evaluation": evaluation,
                "status": "evaluated",
            }, actor, cur=cur)
        _audit_aar(cid, actor, "evaluate_ai_sample", ENTITY, sample_id,
                   entity_ref=f"engagement={engagement_id}",
                   after={"errors": evaluation.get("errors_found"),
                          "upper_bound": evaluation.get("upper_misstatement_bound")},
                   message=evaluation.get("conclusion"))
        return _json_ok({"evaluation": evaluation,
                         "sample": ai_data.get_sample(cid, sample_id)})
    except Exception as e:
        current_app.logger.exception("ai_sample_evaluate failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/samples/<int:sample_id>/status",
          methods=["POST", "OPTIONS"])
def ai_sample_status(cid: int, sample_id: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        sample = ai_data.get_sample(cid, sample_id)
        if not sample:
            return _json_err("Sample not found.", 404)
        status = str(body.get("status") or "").strip().lower()
        if status not in ("selected", "evaluated", "accepted", "extended"):
            return _json_err("status must be selected|evaluated|accepted|extended.", 400)
        actor = _actor(payload)
        with db_transaction() as (conn, cur):
            ai_data.update_sample(cid, sample_id, {
                "status": status, "notes": body.get("notes") or sample.get("notes"),
            }, actor, cur=cur)
        _audit_aar(cid, actor, "set_ai_sample_status", ENTITY, sample_id,
                   entity_ref=f"engagement={engagement_id}",
                   before={"status": sample.get("status")},
                   after={"status": status},
                   message=body.get("notes") or f"Sample status set to {status}")
        return _json_ok({"sample": ai_data.get_sample(cid, sample_id)})
    except Exception as e:
        current_app.logger.exception("ai_sample_status failed")
        return _json_err(str(e), 500)


def db_transaction():
    from BackEnd.Services.db_service import db_service
    return db_service.transaction()
