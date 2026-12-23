"""FinSage AI Audit Intelligence — core routes: overview, snapshots, change
events, analysis runs and on-demand financial analysis.

Conventions matched to the existing AAR route template:
    OPTIONS -> _check_company -> role gate -> _require_engagement_access ->
    transaction/operation -> _json_ok / _json_err, with the audit trail written
    on every mutation via aar_common._audit_aar.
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
    _resolve_engagement, engagement_mode,
)
from BackEnd.Services.practitioner.audit_intelligence.run_service import execute_run
from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
    create_snapshot, detect_changes, assess_change_impact,
)
from BackEnd.Services.practitioner.audit_intelligence.accounting_data import AccountingDataAccess

bp = Blueprint("aar_intelligence_core_bp", __name__)

ENTITY = "audit_ai"


def _guard(cid: int, engagement_id: int, manage: bool = False):
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return None, None, None, denied
    if manage and not _can_manage_audit(payload):
        return None, None, None, _json_err("Not permitted to manage AI Audit Intelligence.", 403)
    if not manage and not _can_view_audit(payload):
        return None, None, None, _json_err("Not permitted to view AI Audit Intelligence.", 403)
    member, err, eng = _resolve_engagement(payload, cid, engagement_id)
    if err:
        return None, None, None, err
    return payload, member, eng, None


@bp.route("/api/companies/<int:cid>/ai-audit/overview", methods=["GET", "OPTIONS"])
def ai_overview(cid: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        if not engagement_id:
            return _json_err("engagement_id is required.", 400)
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        summary = ai_data.get_intelligence_summary(cid, engagement_id)
        summary["mode"] = engagement_mode(eng)
        summary["engagement"] = {"id": eng["id"], "engagement_name": eng.get("engagement_name"),
                                 "target_company_id": eng.get("target_company_id"),
                                 "workflow_stage": eng.get("workflow_stage"),
                                 "fiscal_year_end": str(eng.get("fiscal_year_end") or "")}
        return _json_ok({"overview": summary})
    except Exception as e:
        current_app.logger.exception("ai_overview failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/snapshots", methods=["GET", "POST", "OPTIONS"])
def ai_snapshots(cid: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json() if request.method == "POST" else {}
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        if not engagement_id:
            return _json_err("engagement_id is required.", 400)
        payload, member, eng, denied = _guard(cid, engagement_id, manage=(request.method == "POST"))
        if denied:
            return denied
        if request.method == "GET":
            return _json_ok({"snapshots": ai_data.list_snapshots(cid, engagement_id)})
        # POST — create snapshot
        prior = body.get("prior_period_ends") or []
        snap = create_snapshot(cid, eng, _actor(payload),
                               period_end=body.get("period_end") or eng.get("fiscal_year_end"),
                               prior_period_ends=prior,
                               notes=body.get("notes") or "")
        actor = _actor(payload)
        _audit_aar(cid, actor, "create_ai_snapshot", ENTITY, snap.get("id"),
                   entity_ref=f"engagement={engagement_id}",
                   after={"snapshot_no": snap.get("snapshot_no"),
                          "content_hash": snap.get("content_hash")},
                   message="Audit data snapshot created")
        return _json_ok({"snapshot": snap}, 201)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        current_app.logger.exception("ai_snapshots failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/snapshots/<int:snap_id>", methods=["GET", "OPTIONS"])
def ai_snapshot_detail(cid: int, snap_id: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        snap = ai_data.get_snapshot(cid, snap_id)
        if not snap:
            return _json_err("Snapshot not found.", 404)
        include_data = _query_str("include_data") == "1"
        if not include_data and snap.get("data_json"):
            snap = dict(snap)
            snap["data_json"] = {"record_note": "omitted; pass include_data=1"}
        return _json_ok({"snapshot": snap})
    except Exception as e:
        current_app.logger.exception("ai_snapshot_detail failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/snapshots/<int:snap_id>/compare", methods=["POST", "OPTIONS"])
def ai_snapshot_compare(cid: int, snap_id: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        to_snap = ai_data.get_snapshot(cid, snap_id)
        if not to_snap:
            return _json_err("Snapshot not found.", 404)
        if body.get("from_snapshot_id"):
            from_snap = ai_data.get_snapshot(cid, int(body.get("from_snapshot_id") or 0))
            if from_snap and from_snap.get("id") == to_snap.get("id"):
                from_snap = None
        else:
            # "Compare vs previous": resolve the latest snapshot OTHER than the
            # one being compared. get_latest_snapshot() returned to_snap itself
            # whenever it was the newest version, so the comparison ran against
            # nothing and change events were recorded with from_snapshot_id NULL
            # even when an earlier snapshot existed.
            from_snap = ai_data.get_previous_snapshot(
                cid, engagement_id, to_snap.get("snapshot_no"))
        events = detect_changes(cid, eng, from_snap, to_snap)
        created = 0
        impact = []
        with db_transaction() as (conn, cur):
            created = ai_data.create_change_events(cid, engagement_id, events, cur=cur)
        for ev in events:
            # Impact mapping only makes sense for real accounting changes;
            # baseline / no-change events are informational.
            if not (ev.get("metrics") or {}).get("no_change"):
                impact.append(assess_change_impact(cid, engagement_id, ev))
        actor = _actor(payload)
        _audit_aar(cid, actor, "compare_ai_snapshots", ENTITY, snap_id,
                   entity_ref=f"engagement={engagement_id}",
                   message=f"Snapshot comparison produced {created} change event(s)")
        return _json_ok({"change_events_created": created, "events": events,
                         "impact": impact}, 201)
    except Exception as e:
        current_app.logger.exception("ai_snapshot_compare failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/change-events", methods=["GET", "OPTIONS"])
def ai_change_events(cid: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        rows = ai_data.list_change_events(cid, engagement_id,
                                          unassessed_only=_query_str("unassessed") == "1")
        return _json_ok({"change_events": rows})
    except Exception as e:
        current_app.logger.exception("ai_change_events failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/change-events/<int:event_id>/impact",
          methods=["POST", "OPTIONS"])
def ai_change_impact(cid: int, event_id: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        event = ai_data.get_change_event(cid, event_id)
        if not event:
            return _json_err("Change event not found.", 404)
        if (event.get("metrics") or {}).get("no_change"):
            # Informational event (baseline / no detected changes): there is no
            # accounting change to reassess, so skip the finding mapping (which
            # would only echo "no findings affected") and record the
            # acknowledgement.
            impact = {
                "affected_findings": [], "affected_procedure_ids": [],
                "workpaper_ids": [], "audit_risk_ids": [],
                "notification": {"audience": "audit_team", "recipients": [],
                                 "message": "Informational change event — no accounting "
                                            "changes detected; no reassessment required.",
                                 "requires_reassessment": False,
                                 "email_dispatch": False},
                "needs_reassessment": False,
                "notes": "Informational event — no accounting changes were detected, "
                         "so no impact assessment is required.",
            }
        else:
            impact = assess_change_impact(cid, engagement_id, event)
        actor = _actor(payload)
        with db_transaction() as (conn, cur):
            ai_data.update_change_event(cid, event_id, {
                "impact_assessed": True,
                "impact_notes": body.get("impact_notes") or impact.get("notes"),
                "affected_findings": impact.get("affected_findings"),
                "acknowledged_by": actor,
            }, actor, cur=cur)
        _audit_aar(cid, actor, "assess_ai_change_impact", ENTITY, event_id,
                   entity_ref=f"engagement={engagement_id}",
                   after={"affected": len(impact.get("affected_findings") or []),
                          "procedures": len(impact.get("affected_procedure_ids") or []),
                          "workpapers": len(impact.get("workpaper_ids") or []),
                          "notify_recipients": len((impact.get("notification") or {}).get("recipients") or [])},
                   message="Change impact assessed" + (
                       " — audit team notification recorded" if impact.get("affected_findings") else ""))
        return _json_ok({"impact": impact})
    except Exception as e:
        current_app.logger.exception("ai_change_impact failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/runs", methods=["GET", "POST", "OPTIONS"])
def ai_runs(cid: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json() if request.method == "POST" else {}
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        if not engagement_id:
            return _json_err("engagement_id is required.", 400)
        payload, member, eng, denied = _guard(cid, engagement_id, manage=(request.method == "POST"))
        if denied:
            return denied
        if request.method == "GET":
            return _json_ok({"runs": ai_data.list_runs(cid, engagement_id)})
        # Runs are ASYNC by default (2026-12-23): the POST returns the queued
        # run immediately and the worker executes it in the background — a run
        # holds no HTTP worker for minutes and the frontend polls the run row
        # for stage/progress (see aar_ai_screens.js aiWatchRun). Explicit
        # escape hatches: body {"sync": true} or {"async": false} restores the
        # old blocking behaviour (kept for CLI scripts / tests).
        sync_requested = bool(body.get("sync")) or body.get("async") is False
        run = execute_run(
            cid, eng, _actor(payload),
            snapshot_id=body.get("snapshot_id") or None,
            module_set=body.get("module_set") or None,
            async_mode=not sync_requested,
            comparative_granularity=(
                body.get("comparative_granularity")
                if body.get("comparative_granularity") in ("monthly", "quarterly", "fy")
                else None),
            non_financial_indicators=[
                dict(n) for n in (body.get("non_financial_indicators") or [])
                if isinstance(n, dict)
            ] or None,
        )
        actor = _actor(payload)
        _audit_aar(cid, actor, "run_ai_analysis", ENTITY, run.get("id"),
                   entity_ref=f"engagement={engagement_id},snapshot={run.get('snapshot_id')}",
                   after={"status": run.get("status"), "stage": run.get("stage")},
                   message="AI audit analysis run initiated")
        return _json_ok({"run": run}, 201)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        current_app.logger.exception("ai_runs failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/runs/<int:run_id>", methods=["GET", "OPTIONS"])
def ai_run_detail(cid: int, run_id: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        run = ai_data.get_run(cid, run_id)
        if not run:
            return _json_err("Run not found.", 404)
        results = ai_data.list_test_results(cid, run_id)
        findings = ai_data.list_findings(cid, engagement_id, run_id=run_id, limit=500)
        return _json_ok({"run": run, "test_results": results, "findings": findings})
    except Exception as e:
        current_app.logger.exception("ai_run_detail failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/financial-analysis", methods=["GET", "OPTIONS"])
def ai_financial_analysis(cid: int):
    """On-demand read-only ratio / horizontal / vertical analysis (no run needed)."""
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        if not eng.get("target_company_id"):
            return _json_err("Financial analysis requires an integrated client engagement "
                             "(Mode A). External mode analyses run from parsed snapshots.", 400)
        period_end = _query_str("period_end") or str(eng.get("fiscal_year_end") or "")
        if not period_end:
            return _json_err("period_end is required.", 400)
        prior = _query_str("prior_period_ends", "")
        prior_ends = [p for p in (prior.split(",") if prior else []) if p.strip()]
        access = AccountingDataAccess(cid, eng)
        dataset = access.load_dataset(_fy_start(period_end), period_end,
                                      prior_period_ends=prior_ends)
        from BackEnd.Services.practitioner.audit_intelligence.analytics.ratios import (
            classify_tb, compute_ratio_set, horizontal_analysis, vertical_analysis,
        )
        from BackEnd.Services.practitioner.audit_intelligence.schedule_datasets import (
            current_borrowings_from_dataset,
        )
        classified = classify_tb(dataset["trial_balance"], dataset["coa_map"],
                                 dataset["manual_mappings"])
        prior_classified = None
        if prior_ends:
            prior_classified = classify_tb(dataset["prior_trial_balances"].get(str(prior_ends[0])) or [],
                                           dataset["coa_map"], dataset["manual_mappings"])
        ratios = compute_ratio_set(classified, prior_classified,
                                   current_borrowings=current_borrowings_from_dataset(dataset))
        prior_tb = (
            dataset["prior_trial_balances"].get(str(prior_ends[0])) or []
            if prior_ends else []
        )

        horiz = horizontal_analysis(
            dataset["trial_balance"],
            prior_tb,
            dataset["coa_map"],
            dataset["manual_mappings"],
            prior_classified["derived"]["total_assets"] if prior_classified else 0.0
        )
        return _json_ok({
            "ratios": ratios,
            "horizontal": horiz,
            "vertical": vertical_analysis(classified),
            "validation": dataset["validation"],
            "period_end": period_end,
            "prior_period_ends": prior_ends,
        })
    except Exception as e:
        current_app.logger.exception("ai_financial_analysis failed")
        return _json_err(str(e), 500)


def _fy_start(period_end):
    try:
        return f"{int(str(period_end)[:4])}-01-01"
    except (TypeError, ValueError):
        return str(period_end)


def db_transaction():
    from BackEnd.Services.db_service import db_service
    return db_service.transaction()
