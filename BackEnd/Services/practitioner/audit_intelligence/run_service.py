"""FinSage AI Audit Intelligence — analysis run orchestration.

Connects the pure analytics engine to persistence + the AI layer:
    1. resolve the engagement target / external documents (mode)
    2. load (or reuse) a data snapshot — bounds for Mode A, parsed data for B
    3. fetch approved materiality from the EXISTING AAR audit_materiality table
    4. execute the deterministic engine
    5. apply transparent risk scoring + AI explanations (rule-based default)
    6. persist run, test results and findings with full traceability

Runs are ASYNC by default since 2026-12-23 (AI Flow Improvement Review F-01/
F-02/F-03): execute_run queues the run and returns immediately; the worker
claims the row atomically (single-claimant guarantee), reports stage/progress
to the row the frontend polls, and keeps a heartbeat fresh while it works.
reap_stale_runs() fails runs whose worker died, so nothing sticks at
'running'. A per-engagement concurrency cap suppresses duplicate triggers.
`async_mode=False` (explicit) keeps the old synchronous behaviour for tests
and CLI scripts.
"""
from __future__ import annotations

import os
import threading
import traceback
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.accounting_data import (
    AccountingDataAccess, dataset_fingerprint,
)
# ── AI EXPLANATIONS: batched, structured, retried, circuit-broken ──
# The run path goes through explain_findings_for_run(): one batched chat call
# per AUDIT_AI_BATCH_SIZE findings (echoed refs re-associate results), strict
# JSON output validated before storage, model self-assessed confidence stored
# with ai_confidence_source='model', and a per-run circuit breaker that stops
# paying the provider timeout once it has failed twice. Rule-based fallback
# per finding — an AI outage degrades explanation quality, never the run.
# NOTE: the NVIDIA/Gemini/Groq "integration" in ai_copilot_bridge only
# annotates provider labels — the actual call always went through
# get_provider() (verified 2026-12-23); the run summary now records the real
# serving provider via get_audit_ai_status() instead of bridge internals.
from BackEnd.Services.practitioner.audit_intelligence.ai_copilot_bridge import (
    get_audit_run_summary,
    get_audit_ai_status,
)
from BackEnd.Services.practitioner.audit_intelligence.ai_explanations import (
    RunCircuitBreaker, explain_findings_for_run,  # run-path AI layer
    get_provider, RuleBasedProvider,  # kept for backward compatibility
)
from BackEnd.Services.practitioner.audit_intelligence.analytics.engine import (
    run_analysis, build_materiality_context, ENGINE_VERSION,
)
from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
# FIX 2026-12-14: `_resolve_engagement_target` does not exist in permissions.py
# (the function is `_resolve_audit_target`, and it is not used in this module
# anyway — `engagement_mode` is the only symbol needed). The dead import raised
# ImportError at boot, which register_aar_blueprints swallowed, leaving the
# routes_core blueprint unregistered (ai-audit/* -> 404).
from BackEnd.Services.practitioner.audit_intelligence.permissions import engagement_mode
from BackEnd.Services.practitioner.audit_intelligence.preliminary_analytics import (
    has_usable_financials, run_preliminary_analytics, run_workbook_preaudit,
)
from BackEnd.Services.practitioner.audit_intelligence.relationship_engine import (
    run_business_understanding,
)
from BackEnd.Services.practitioner.audit_intelligence.risk_engine import apply_risk_scoring
from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import create_snapshot

try:
    from BackEnd.Services.db_service import db_service
except Exception:  # pragma: no cover
    db_service = None  # type: ignore


def _load_materiality(firm_cid: int, engagement_id: int) -> dict:
    """Approved materiality from the existing AAR table (audit_materiality)."""
    try:
        from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
        rows = aar_data.list_audit_materiality(firm_cid, engagement_id) or []
        approved = [r for r in rows if (r.get("status") or "").lower() == "approved"]
        latest = (approved or rows)[0] if (approved or rows) else None
        return build_materiality_context(latest)
    except Exception:
        return {}


def _load_dataset_for_snapshot(firm_cid: int, engagement: dict, snapshot: dict,
                               comparative_granularity: Optional[str] = None) -> tuple:
    """Returns (dataset, extras). Integrated mode reads the client records bounded
    by the snapshot ids; external mode reads the snapshot's stored parsed data."""
    mode = snapshot.get("mode") or engagement_mode(engagement)
    if mode == "external":
        data = snapshot.get("data_json") or {}
        if isinstance(data, str):  # JSONB may arrive as a raw string
            try:
                import json as _json
                data = _json.loads(data or "{}")
            except Exception:
                data = {}
        # FIX 2026-12-23 (comparative tests skipped, engagement 23 run #36):
        # prior_trial_balances was hardcoded {} here, so REV-01/02, EXP-01/02/03,
        # EQ-02, MY-01 and the horizontal analysis all skipped with
        # "No prior-period data available" even though the uploaded TB
        # ('FY2026 vs FY2025') and the draft AFS comparatives carry FY-1
        # figures. Build the prior trial balances from those parsed sources
        # (TB prior-year columns first, draft comparatives as fallback) — the
        # engine then compares against FY-1 instead of skipping.
        try:
            from BackEnd.Services.practitioner.audit_intelligence.schedule_datasets import (
                prior_trial_balances_from_dataset,
            )
            prior_tbs, prior_ends = prior_trial_balances_from_dataset(data)
        except Exception:
            prior_tbs, prior_ends = {}, []
        # FIX 2026-12-23 (same run): extras were hardcoded {} for external
        # mode, so every transaction-level test (AR-01, PAY-05, INV-03, …)
        # skipped although the uploaded supporting schedules carry the
        # populations they need. Bridge what the schedules genuinely support;
        # tests whose inputs the schedules cannot provide (invoice listings,
        # receipts, bank transactions, payroll runs) still skip cleanly.
        try:
            from BackEnd.Services.practitioner.audit_intelligence.schedule_datasets import (
                build_external_extras,
            )
            extras = build_external_extras(data)
        except Exception:
            extras = {}
        dataset = {
            "mode": "external",
            "target_company_id": None,
            "period_end": str(snapshot.get("period_end") or ""),
            "prior_period_ends": prior_ends or snapshot.get("prior_period_ends") or [],
            "coa_map": {},
            "manual_mappings": data.get("manual_mappings") or {},
            "trial_balance": data.get("trial_balance") or [],
            "prior_trial_balances": prior_tbs,
            "journals": data.get("journals") or [],
            "validation": (data.get("reconciliation") or {}),
            "non_financial_indicators": data.get("non_financial_indicators") or [],
            "draft_statements": data.get("draft_statements") or [],
            "workbook_sheets": data.get("workbook_sheets") or [],
            # supporting schedules travel with the snapshot: without them
            # assets_from_dataset()/register_totals()/loan_schedule_summary()
            # starve and FA-01/REL-08/09/LOAN-01 analyse nothing (Apex FY2026:
            # register parsed, 15 rows, yet asset_register_count = 0)
            "schedules": data.get("schedules") or {},
            "materiality": {},
        }
        return dataset, extras
    access = AccountingDataAccess(firm_cid, engagement)
    meta = snapshot.get("source_meta") or {}
    dataset = access.load_dataset(
        _fy_start(snapshot.get("period_end")), snapshot.get("period_end"),
        prior_period_ends=snapshot.get("prior_period_ends") or [],
        max_journal_id=meta.get("max_journal_id"),
        max_ledger_id=meta.get("max_ledger_id"),
        comparative_granularity=comparative_granularity,
    )
    dataset["materiality"] = {}
    extras = access.load_module_extras()
    return dataset, extras


def _fy_start(period_end):
    try:
        return f"{int(str(period_end)[:4])}-01-01"
    except (TypeError, ValueError):
        return str(period_end)


def _external_snapshot_stale(firm_cid: int, engagement_id: int, snapshot: dict) -> tuple:
    """True when a Mode B snapshot predates the engagement's parsed documents.

    FIX 2026-12-23 (findings-vs-data mismatch, engagement 23 run #31): the
    document centre showed 12 parsed workbooks while the snapshot's data_json
    held no trial_balance / journals / schedules — the snapshot had been
    assembled before those documents existed. Three detection layers:
      1. dataset presence: the snapshot's record_counts say 0 trial-balance
         accounts / <5 journals although parsed TB/GL documents are active;
      2. dataset VALUE integrity (engagement 23 run #35): record_counts look
         complete (61 TB accounts, 725 journals) but the stored journals are
         empty husks — every line carries an empty account_code and 0.0/0.0
         amounts (the pre-fix _normalise_external_journals flattened nested
         parser journals). A GL document is active yet the snapshot's journal
         lines total ZERO — no ledger test can ever run on it.
      3. recency: any active document was updated after the snapshot was
         assembled (uploads, re-parses and updates all bump updated_at).
    Returns (stale, reason) — the reason is recorded on the run row's params.
    """
    try:
        from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
            classify_document)
    except Exception:
        return False, ""
    docs = ai_data.list_documents(firm_cid, engagement_id) or []
    active = [d for d in docs
              if d.get("is_active") and not d.get("archived") and d.get("id")]
    if not active:
        return False, ""
    kinds = []
    for d in active:
        try:
            kinds.append((classify_document(d) or {}).get("kind"))
        except Exception:
            continue
    has_tb_doc = any(k in ("tb", "tb_gl") for k in kinds)
    has_gl_doc = any(k in ("gl", "tb_gl") for k in kinds)
    counts = snapshot.get("record_counts") or {}
    try:
        snap_tb = int(counts.get("trial_balance_accounts") or 0)
        snap_gl = int(counts.get("journals") or 0)
    except (TypeError, ValueError):
        snap_tb, snap_gl = 0, 0
    if has_tb_doc and snap_tb == 0:
        return True, "snapshot has no trial balance although a parsed TB document is active"
    if has_gl_doc and snap_gl < 5:
        return True, "snapshot has no journals although a parsed GL document is active"
    if has_gl_doc and snap_gl:
        # husk detection: journals present in the counts but amountless in the
        # data_json — the snapshot was assembled by the pre-fix normaliser
        try:
            import json  # module scope has no json import; parse the DB row locally
            dj = snapshot.get("data_json")
            if isinstance(dj, str):
                dj = json.loads(dj or "{}")
            journals = (dj or {}).get("journals") or []
            total = 0.0
            for j in journals:
                for l in (j.get("lines") or []):
                    total += float(l.get("debit") or 0.0) + float(l.get("credit") or 0.0)
            if not total:
                return True, ("snapshot journals carry no account codes or amounts "
                              "(assembled by the pre-fix normaliser) although a parsed "
                              "GL document is active — rebuilding")
        except Exception:
            pass
    snap_built = str(snapshot.get("created_at") or "")
    newest_doc = max(str(d.get("updated_at") or d.get("created_at") or "") for d in active)
    if snap_built and newest_doc and newest_doc > snap_built:
        return True, "documents changed after the snapshot was assembled"
    return False, ""


# ── Defensive schema ensure (once per firm per process) ──────────────────────
# ensure_company_schema provisions the audit_ai_* tables, and api_server runs
# ensure_audit_intelligence_schema lazily per firm — but a run must never fail
# on a firm whose AI columns were provisioned by an older DDL copy (the two
# copies drifted before; the new run-observability columns ride the additive
# ALTERs in ai_schema.sql). Idempotent + memoized, so the per-run cost is a
# set lookup.
_ENSURE_SCHEMA_LOCK = threading.Lock()
_ENSURED_SCHEMAS: set = set()


def _ensure_schema_once(firm_cid: int) -> None:
    if db_service is None or firm_cid in _ENSURED_SCHEMAS:
        return
    with _ENSURE_SCHEMA_LOCK:
        if firm_cid in _ENSURED_SCHEMAS:
            return
        try:
            from BackEnd.Services.practitioner.audit_intelligence.schema import (
                ensure_audit_intelligence_schema,
            )
            ensure_audit_intelligence_schema(db_service, firm_cid)
        except Exception:
            pass  # DDL best-effort: the idempotent ALTERs either applied or exist
        _ENSURED_SCHEMAS.add(firm_cid)


def execute_run(firm_cid: int, engagement: dict, actor: int, *,
                snapshot_id: Optional[int] = None, module_set=None,
                create_snapshot_if_missing: bool = True,
                async_mode: bool = False,
                comparative_granularity: Optional[str] = None,
                non_financial_indicators: Optional[list] = None) -> dict:
    """Create + execute an analysis run. Returns the run row (summary attached).

    async_mode=True (the route default since 2026-12-23): the run row is
    created with status='queued' and a worker thread executes it; the HTTP
    response returns immediately and the frontend watches the row. Duplicate
    triggers are suppressed while a queued/running run exists for the same
    engagement — the existing run is returned so the caller can watch it."""
    engagement_id = engagement["id"]
    mode = engagement_mode(engagement)

    # Reaper pass: fail runs whose worker died mid-run BEFORE deciding whether
    # a fresh run may start (otherwise a stuck 'running' row blocks the cap).
    try:
        ai_data.reap_stale_runs(firm_cid, stale_minutes=10, actor=actor)
    except Exception:
        pass  # reaping must never block a new run

    if async_mode:
        # Concurrency cap: one active run per engagement. The POST handler
        # surfaces the existing run, and the frontend's watcher picks it up.
        try:
            rows = ai_data.list_runs(firm_cid, engagement_id, limit=10) or []
            active = next((r for r in rows
                           if (r.get("status") or "") in ("queued", "running")), None)
            if active:
                suppressed = dict(active)
                suppressed["duplicate_suppressed"] = True
                return suppressed
        except Exception:
            pass  # cap check is advisory; never block the run

    snapshot = ai_data.get_snapshot(firm_cid, snapshot_id, cur=None) if snapshot_id else None
    if not snapshot:
        snapshot = ai_data.get_latest_snapshot(firm_cid, engagement_id)
    if not snapshot and create_snapshot_if_missing:
        period_end = engagement.get("fiscal_year_end")
        snapshot = create_snapshot(firm_cid, engagement, actor,
                                   period_end=period_end,
                                   prior_period_ends=[])
    if not snapshot:
        raise ValueError("No data snapshot available for this engagement — create one first.")

    # FIX 2026-12-23 (findings-vs-data mismatch): a Mode B run must never
    # analyse a snapshot assembled BEFORE the engagement's documents were
    # uploaded/parsed — the engine then sees an empty dataset (all financial
    # tests skip, only BU findings persist) while every document reads
    # "parsed". Detect staleness and rebuild the snapshot from the active
    # parsed documents; any failure falls back to the previous behaviour.
    _rebuild_note = None
    if (snapshot.get("mode") or mode) == "external":
        try:
            _stale, _why = _external_snapshot_stale(firm_cid, engagement_id, snapshot)
            if _stale:
                from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
                    create_external_snapshot)
                _doc_ids = [d.get("id") for d in
                            (ai_data.list_documents(firm_cid, engagement_id) or [])
                            if d.get("is_active") and not d.get("archived") and d.get("id")]
                if _doc_ids:
                    snapshot = create_external_snapshot(
                        firm_cid, engagement, actor,
                        period_end=(snapshot.get("period_end")
                                    or engagement.get("fiscal_year_end")),
                        document_ids=_doc_ids)
                    _rebuild_note = _why
        except Exception:
            pass  # auto-rebuild is additive — never block the run

    run_id = ai_data.create_run(firm_cid, engagement_id, {
        "snapshot_id": snapshot.get("id"),
        "mode": snapshot.get("mode") or mode,
        "status": "queued",
        "engine_version": ENGINE_VERSION,
        "module_set": module_set or [],
        "params": {
            "comparative_granularity": comparative_granularity or None,
            "non_financial_indicators": int(len(non_financial_indicators or [])),
            "snapshot_autorebuild": _rebuild_note,
        },
    }, actor)

    if async_mode:
        thread = threading.Thread(
            target=_execute_run_worker,
            args=(firm_cid, engagement, actor, run_id, snapshot, module_set,
                  comparative_granularity, non_financial_indicators),
            daemon=True,
            name=f"ai-audit-run-{run_id}",
        )
        thread.start()
        return ai_data.get_run(firm_cid, run_id) or {"id": run_id, "status": "queued"}
    return _execute_run_worker(firm_cid, engagement, actor, run_id, snapshot, module_set,
                               comparative_granularity, non_financial_indicators)


def _execute_run_worker(firm_cid: int, engagement: dict, actor: int,
                        run_id: int, snapshot: dict, module_set,
                        comparative_granularity: Optional[str] = None,
                        non_financial_indicators: Optional[list] = None) -> dict:
    engagement_id = engagement["id"]
    worker_id = f"{os.getpid()}:{threading.get_ident()}"
    _ensure_schema_once(firm_cid)

    # ── atomic claim: only ONE worker may move queued -> running ──
    # Duplicate threads (retry storms, two app servers) lose this UPDATE and
    # exit without re-executing the run.
    try:
        if not ai_data.claim_run(firm_cid, run_id, worker_id, actor):
            existing = ai_data.get_run(firm_cid, run_id)
            if existing and (existing.get("status") or "") != "queued":
                return existing  # already claimed / finished elsewhere
            # Legacy row that never existed in claimable state — fall through
            # to the legacy mark_run_started path below.
            ai_data.mark_run_started(firm_cid, run_id, actor)
    except Exception:
        # claim infrastructure unavailable (old DDL without worker_id): run
        # exactly as before rather than failing — observability is additive.
        ai_data.mark_run_started(firm_cid, run_id, actor)

    # ── heartbeat: proves the worker is alive while the run executes ──
    # reap_stale_runs() fails the row if this stops (worker crash, lost
    # process), converting the old stuck-forever failure into a visible,
    # retryable state.
    heartbeat_stop = threading.Event()

    def _heartbeat() -> None:
        while not heartbeat_stop.wait(5.0):
            try:
                ai_data.touch_run_heartbeat(firm_cid, run_id)
            except Exception:
                pass  # a missed beat is reaped only after 10 min of silence

    threading.Thread(target=_heartbeat, daemon=True,
                     name=f"ai-audit-heartbeat-{run_id}").start()

    try:
        try:
            ai_data.mark_run_stage(firm_cid, run_id, "loading")
        except Exception:
            pass  # stage reporting is additive observability
        dataset, extras = _load_dataset_for_snapshot(firm_cid, engagement, snapshot,
                                                     comparative_granularity)
        # auditor-supplied non-financial indicators (plan §9.8) merge with any
        # document-derived signals already present in the dataset
        supplied = list(non_financial_indicators or [])
        if supplied:
            existing = dataset.get("non_financial_indicators") or []
            dataset["non_financial_indicators"] = existing + supplied
        dataset["fingerprint"] = dataset_fingerprint(dataset)
        materiality = _load_materiality(firm_cid, engagement_id)
        dataset["materiality"] = materiality

        try:
            ai_data.mark_run_stage(firm_cid, run_id, "analytics")
        except Exception:
            pass
        outcome = run_analysis(dataset, extras=extras, module_set=module_set)

        # ── PRE-AUDIT ANALYTICS (ISA 520 + ISA 570 GC-02) — document-only ──
        # Non-integrated clients have no TB/GL feed: their financial information
        # arrives as uploaded documents (draft FS with comparatives). GC-01's
        # financial half cannot run on an empty classified TB, so the going
        # concern analysis for these engagements would only ever report the
        # non-financial signals. Parse the documents and run the pre-audit
        # analysis instead: GC-02 financial going-concern indicators (ISA 570)
        # consolidated with the document-derived signals, PA-01..PA-04 ISA 520
        # fluctuation/ratio analytics, PA-05 draft-FS completeness review.
        # Skipped when structured financials already feed the financial test
        # modules, and never allowed to break the run.
        if not has_usable_financials(dataset):
            try:
                docs = ai_data.list_documents(firm_cid, engagement_id) or []
                pa = run_preliminary_analytics(
                    docs, materiality=materiality,
                    period_label=str(dataset.get("period_end") or ""),
                    non_financial_indicators=dataset.get("non_financial_indicators") or [])
                outcome["results"].extend(pa["results"])
                outcome["findings"].extend(pa["findings"])
                outcome["preliminary_analytics"] = pa["extraction"]
            except Exception as exc:  # analytics enhancement must not fail the run
                outcome["preliminary_analytics"] = {"status": "error", "error": str(exc)}
        elif dataset.get("draft_statements") or dataset.get("workbook_sheets"):
            # ── WORKBOOK PRE-AUDIT PASS — TB sheet parsed, engine runs the full
            # financial set on it; add the checks the auditor still performs
            # before fieldwork: draft-FS completeness (PA-05) and draft-vs-TB
            # agreement incl. the draft's own signed-balance check (PA-06).
            try:
                docs = ai_data.list_documents(firm_cid, engagement_id) or []
                wb = run_workbook_preaudit(docs, dataset, materiality=materiality,
                                           period_label=str(dataset.get("period_end") or ""))
                outcome["results"].extend(wb["results"])
                outcome["findings"].extend(wb["findings"])
                outcome["preliminary_analytics"] = wb["extraction"]
            except Exception as exc:  # analytics enhancement must not fail the run
                outcome["preliminary_analytics"] = {"status": "error", "error": str(exc)}

        # ── BUSINESS UNDERSTANDING + RELATIONSHIP ENGINE (review Phase 1+2) ──
        # One engine for BOTH information channels: integrated module data
        # (extras) or uploaded documents. Always runs — the information-status
        # mechanism reports what is missing (awaiting_information) instead of
        # reading absent data as a satisfactory result. Never breaks the run.
        try:
            docs = ai_data.list_documents(firm_cid, engagement_id) or []
            bu = run_business_understanding(dataset, extras, docs,
                                            materiality=materiality,
                                            period_label=str(dataset.get("period_end") or ""))
            outcome["results"].extend(bu["results"])
            outcome["findings"].extend(bu["findings"])
            outcome["business_profile"] = bu["profile"]
            outcome["relationship_analysis"] = {
                "relationships": bu["relationships"],
                "coverage": bu["coverage"],
                "operational_datasets": bu["operational_datasets"],
            }
        except Exception as exc:  # analytics enhancement must not fail the run
            outcome["business_profile"] = {"status": "error", "error": str(exc)}

        try:
            ai_data.mark_run_stage(firm_cid, run_id, "risk_scoring")
        except Exception:
            pass
        scored = [apply_risk_scoring(f, materiality) for f in outcome["findings"]]

        # ── AI EXPLANATIONS: batched + structured + circuit-broken ──
        # One batched call per AUDIT_AI_BATCH_SIZE findings (was: one sequential
        # call per finding, each constructing a fresh bridge). Progress streams
        # into the run row the frontend polls.
        breaker = RunCircuitBreaker()
        provider = get_provider()  # kept for backward compatibility reference
        context = {"summary": outcome["summary"]}

        def _explanation_progress(done: int, total: int) -> None:
            try:
                ai_data.mark_run_stage(firm_cid, run_id, "ai_explanations",
                                       done=done, total=total)
            except Exception:
                pass

        explanations = explain_findings_for_run(scored, context, breaker=breaker,
                                                progress=_explanation_progress)
        findings = []
        for f, explanation in zip(scored, explanations):
            f["explanation"] = explanation.get("explanation")
            if explanation.get("alternative_explanations") and not f.get("alternative_explanations"):
                f["alternative_explanations"] = explanation["alternative_explanations"]
            if explanation.get("suggested_next_step"):
                f["suggested_next_step"] = explanation["suggested_next_step"]
            if explanation.get("confidence_source") == "model" and explanation.get("confidence") is not None:
                f["ai_confidence"] = explanation["confidence"]
                f["ai_confidence_source"] = "model"
            else:
                f["ai_confidence"] = _confidence_for(f)
                f["ai_confidence_source"] = "indicator"
            # Record provider/model info for audit trail
            f["ai_provider"] = explanation.get("provider", "rule_based")
            f["ai_model"] = explanation.get("model") if isinstance(explanation.get("model"), str) else None
            findings.append(f)

        ai_status = _ai_status_for(breaker, explanations)

        try:
            ai_data.mark_run_stage(firm_cid, run_id, "persisting")
        except Exception:
            pass

        status_report = get_audit_ai_status()
        run_summary = dict(outcome["summary"])
        run_summary["narrative"] = get_audit_run_summary(outcome["summary"])
        run_summary["engine_version"] = outcome["engine_version"]
        run_summary["provider"] = status_report.get("primary_provider") or (
            findings[0].get("ai_provider") if findings else "rule_based")
        run_summary["ai_model"] = status_report.get("primary_model") or (
            findings[0].get("ai_model") if findings else None)
        run_summary["ai_status"] = ai_status
        run_summary["ratios"] = outcome.get("ratios")
        run_summary["horizontal_analysis"] = outcome.get("horizontal_analysis")
        run_summary["vertical_analysis"] = outcome.get("vertical_analysis")
        run_summary["dataset_fingerprint"] = dataset.get("fingerprint")
        run_summary["ai_status_detail"] = status_report
        run_summary["preliminary_analytics"] = outcome.get("preliminary_analytics")
        run_summary["business_profile"] = outcome.get("business_profile")
        run_summary["relationship_analysis"] = outcome.get("relationship_analysis")

        # FIX 2026-12-23 (production, run #30): the persist block below reads a
        # bare `results` name that was never assigned — the engine returns the
        # test rows under outcome["results"].
        results = outcome.get("results") or []
        # persist: results + findings joined to the run (transactional)
        if db_service is not None:
            with db_service.transaction() as (conn, cur):
                ai_data.create_test_results(firm_cid, engagement_id, run_id, results, cur=cur)
                for f in findings:
                    f.pop("finding", None)
                    f["run_id"] = run_id  # findings are queried per-run (list_findings)
                    _persist_finding(firm_cid, engagement_id, f, actor, cur=cur)
                # supersede: archive earlier runs' findings this run did not
                # reproduce (their refs hash the figures — a changed figure
                # means a new row, and the stale row would otherwise keep
                # showing its outdated text next to the current one)
                ai_data.deactivate_superseded_findings(
                    firm_cid, engagement_id, run_id,
                    [f.get("finding_ref") for f in findings], actor, cur=cur)
                ai_data.update_run(firm_cid, run_id, {"ai_status": ai_status},
                                   actor, cur=cur)
                ai_data.mark_run_finished(firm_cid, run_id, actor, run_summary,
                                          len(results), cur=cur)
        else:  # pragma: no cover — test harness without db_service
            ai_data.create_test_results(firm_cid, engagement_id, run_id, results)
            for f in findings:
                f.pop("finding", None)
                f["run_id"] = run_id
                _persist_finding(firm_cid, engagement_id, f, actor)
            ai_data.update_run(firm_cid, run_id, {"ai_status": ai_status}, actor)
            ai_data.mark_run_finished(firm_cid, run_id, actor, run_summary, len(results))
        return ai_data.get_run(firm_cid, run_id) or {"id": run_id, "status": "completed"}
    except Exception as exc:
        try:
            ai_data.mark_run_finished(firm_cid, run_id, actor, {}, 0, error=f"{exc}")
        except Exception:
            pass
        raise
    finally:
        heartbeat_stop.set()  # stop the heartbeat loop (thread exits on next wait)


def _ai_status_for(breaker: RunCircuitBreaker, explanations: list) -> str:
    """Honest machine-readable AI availability for the run (F-04: silent
    rule-based degradation is now visible to the frontend)."""
    if breaker.opened:
        return "circuit_open"
    if any(e.get("confidence_source") == "model" for e in explanations or []):
        return "ok"
    return "ai_unavailable"


def _persist_finding(firm_cid: int, engagement_id: int, f: dict, actor: int, cur=None) -> int:
    """Upsert a run finding by its deterministic finding_ref.

    Re-running an analysis over the same population reproduces identical
    findings (same ref — the ref hashes the supporting figures); inserting
    them again duplicated every row on every run and cluttered the Findings
    screen with identical GC/other entries. Refresh the AI content on the
    existing row instead — the auditor's review state (review_status,
    assignment, linked procedures / risk / workpaper) is preserved."""
    ref = f.get("finding_ref")
    if not ref:
        # FIX 2026-12-21 (production): the analytics engine does not set
        # finding_ref, so this lookup was silently skipped and EVERY re-run
        # re-inserted identical findings — create_finding regenerated the same
        # deterministic ref on a new row (runs 12-16 each duplicated GC-01 /
        # BU-02 on engagement 23). Compute the ref BEFORE the dedupe lookup so
        # identical re-runs refresh the existing row instead of duplicating it.
        ref = ai_data.finding_ref_for(firm_cid, engagement_id, f, cur=cur)
    existing = ai_data.find_finding_by_ref(firm_cid, engagement_id, ref, cur=cur) if ref else None
    if not existing:
        f["finding_ref"] = ref  # insert uses the SAME ref the lookup used
        return ai_data.create_finding(firm_cid, engagement_id, f, actor, cur=cur)
    refresh = {k: f.get(k) for k in (
        "run_id", "title", "risk_rating", "description", "accounts_affected",
        "period_label", "supporting_figures", "source_refs", "assertions",
        "isa_refs", "explanation", "alternative_explanations",
        "suggested_procedures", "missing_evidence", "suggested_next_step",
        "ai_confidence", "ai_confidence_source", "ai_provider", "ai_model",
    )}
    # financial_impact may legitimately become None (e.g. text-only snapshots)
    refresh["financial_impact"] = f.get("financial_impact")
    ai_data.update_finding(firm_cid, existing["id"], refresh, actor, cur=cur)
    return existing["id"]


def _confidence_for(finding: dict) -> float:
    """Deterministic AI confidence proxy — NOT audit risk (kept separate).

    Stored with ai_confidence_source='indicator' so the UI can always tell
    this apart from the model's self-assessed confidence (ai_confidence_source
    ='model')."""
    base = {"critical": 80.0, "high": 72.0, "medium": 62.0,
            "low": 50.0, "informational": 40.0}.get(finding.get("risk_rating") or "medium", 55.0)
    if finding.get("source_refs"):
        base += 5.0
    return min(base, 95.0)
