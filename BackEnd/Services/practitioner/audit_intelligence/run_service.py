"""FinSage AI Audit Intelligence — analysis run orchestration.

Connects the pure analytics engine to persistence + the AI layer:
    1. resolve the engagement target / external documents (mode)
    2. load (or reuse) a data snapshot — bounds for Mode A, parsed data for B
    3. fetch approved materiality from the EXISTING AAR audit_materiality table
    4. execute the deterministic engine
    5. apply transparent risk scoring + AI explanations (rule-based default)
    6. persist run, test results and findings with full traceability

Runs are synchronous by default; `async=True` executes in a background thread
and the status can be polled via GET /runs/<id> (plan §3.5 — background jobs
for large analyses).
"""
from __future__ import annotations

import threading
import traceback
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.accounting_data import (
    AccountingDataAccess, dataset_fingerprint,
)
# ── AI EXPLANATION: Use the Copilot Bridge for provider integration ──
# This integrates with the existing AI providers (NVIDIA, Gemini, Groq)
# configured in ai_copilot_service.py, with rule-based fallback.
from BackEnd.Services.practitioner.audit_intelligence.ai_copilot_bridge import (
    explain_audit_finding,
    get_audit_run_summary,
    get_audit_ai_status,
    AuditCopilotBridge,
)
from BackEnd.Services.practitioner.audit_intelligence.ai_explanations import (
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
        dataset = {
            "mode": "external",
            "target_company_id": None,
            "period_end": str(snapshot.get("period_end") or ""),
            "prior_period_ends": snapshot.get("prior_period_ends") or [],
            "coa_map": {},
            "manual_mappings": data.get("manual_mappings") or {},
            "trial_balance": data.get("trial_balance") or [],
            "prior_trial_balances": {},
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
        return dataset, {}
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


def execute_run(firm_cid: int, engagement: dict, actor: int, *,
                snapshot_id: Optional[int] = None, module_set=None,
                create_snapshot_if_missing: bool = True,
                async_mode: bool = False,
                comparative_granularity: Optional[str] = None,
                non_financial_indicators: Optional[list] = None) -> dict:
    """Create + execute an analysis run. Returns the run row (summary attached)."""
    engagement_id = engagement["id"]
    mode = engagement_mode(engagement)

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

    run_id = ai_data.create_run(firm_cid, engagement_id, {
        "snapshot_id": snapshot.get("id"),
        "mode": snapshot.get("mode") or mode,
        "status": "queued",
        "engine_version": ENGINE_VERSION,
        "module_set": module_set or [],
        "params": {
            "comparative_granularity": comparative_granularity or None,
            "non_financial_indicators": int(len(non_financial_indicators or [])),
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
    try:
        ai_data.mark_run_started(firm_cid, run_id, actor)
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

        # ── AI EXPLANATION: Use Copilot Bridge ──
        # This integrates with NVIDIA/Gemini/Groq providers configured in ai_copilot_service.py
        # Falls back to rule-based if AI providers are unavailable
        bridge = AuditCopilotBridge()
        provider = get_provider()  # kept for backward compatibility reference

        results = outcome["results"]
        findings = []
        for f in outcome["findings"]:
            f = apply_risk_scoring(f, materiality)
            # Use the copilot bridge for AI-powered explanations
            explanation = explain_audit_finding(f, {"summary": outcome["summary"]})
            f["explanation"] = explanation.get("explanation")
            if explanation.get("alternative_explanations") and not f.get("alternative_explanations"):
                f["alternative_explanations"] = explanation["alternative_explanations"]
            if not f.get("ai_confidence"):
                f["ai_confidence"] = _confidence_for(f)
            # Record provider/model info for audit trail
            f["ai_provider"] = explanation.get("provider", "rule_based")
            f["ai_model"] = explanation.get("model") if isinstance(explanation.get("model"), str) else None
            findings.append(f)

        run_summary = dict(outcome["summary"])
        run_summary["narrative"] = get_audit_run_summary(outcome["summary"])
        run_summary["engine_version"] = outcome["engine_version"]
        run_summary["provider"] = bridge._selected_provider or "rule_based"
        run_summary["ai_model"] = bridge._selected_model
        run_summary["ratios"] = outcome.get("ratios")
        run_summary["horizontal_analysis"] = outcome.get("horizontal_analysis")
        run_summary["vertical_analysis"] = outcome.get("vertical_analysis")
        run_summary["dataset_fingerprint"] = dataset.get("fingerprint")
        run_summary["ai_status"] = get_audit_ai_status()
        run_summary["preliminary_analytics"] = outcome.get("preliminary_analytics")
        run_summary["business_profile"] = outcome.get("business_profile")
        run_summary["relationship_analysis"] = outcome.get("relationship_analysis")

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
                ai_data.mark_run_finished(firm_cid, run_id, actor, run_summary,
                                          len(results), cur=cur)
        else:  # pragma: no cover — test harness without db_service
            ai_data.create_test_results(firm_cid, engagement_id, run_id, results)
            for f in findings:
                f.pop("finding", None)
                f["run_id"] = run_id
                _persist_finding(firm_cid, engagement_id, f, actor)
            ai_data.mark_run_finished(firm_cid, run_id, actor, run_summary, len(results))
        return ai_data.get_run(firm_cid, run_id) or {"id": run_id, "status": "completed"}
    except Exception as exc:
        try:
            ai_data.mark_run_finished(firm_cid, run_id, actor, {}, 0, error=f"{exc}")
        except Exception:
            pass
        raise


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
        "suggested_procedures", "missing_evidence",
        "ai_confidence", "ai_provider", "ai_model",
    )}
    # financial_impact may legitimately become None (e.g. text-only snapshots)
    refresh["financial_impact"] = f.get("financial_impact")
    ai_data.update_finding(firm_cid, existing["id"], refresh, actor, cur=cur)
    return existing["id"]


def _confidence_for(finding: dict) -> float:
    """Deterministic AI confidence proxy — NOT audit risk (kept separate)."""
    base = {"critical": 80.0, "high": 72.0, "medium": 62.0,
            "low": 50.0, "informational": 40.0}.get(finding.get("risk_rating") or "medium", 55.0)
    if finding.get("source_refs"):
        base += 5.0
    return min(base, 95.0)
