"""FinSage AI Audit Intelligence — findings routes: investigation, review
actions, evidence links and AAR conversion (Phase 12 integration).

Human approval requirements (plan §3.6, §12.1):
    * review actions are recorded in append-only review history
    * conversion into formal audit risks / procedures / workpapers is a
      DELIBERATE action gated by AI_MANAGE roles — AI findings never become
      approved audit conclusions automatically
"""
from __future__ import annotations

from flask import Blueprint, current_app, request

from BackEnd.Services.practitioner.audit_assurance.aar_common import (
    _json_ok, _json_err, _options, _body_json, _query_str, _query_int,
    _payload, _actor, _check_company, _can_view_audit, _can_manage_audit,
    _audit_aar,
)
from BackEnd.Services.practitioner.audit_intelligence.data_service import (
    ai_data, REVIEW_STATUSES,
)
from BackEnd.Services.practitioner.audit_intelligence.permissions import (
    _resolve_engagement, AI_RUN_ENGAGEMENT_ROLES,
)

bp = Blueprint("aar_intelligence_findings_bp", __name__)

ENTITY = "audit_ai_finding"


def _guard(cid: int, engagement_id: int, manage: bool = False):
    payload = _payload()
    denied = _check_company(payload, cid)
    if denied:
        return None, None, None, denied
    if manage and not _can_manage_audit(payload):
        return None, None, None, _json_err("Not permitted to manage AI findings.", 403)
    if not manage and not _can_view_audit(payload):
        return None, None, None, _json_err("Not permitted to view AI findings.", 403)
    member, err, eng = _resolve_engagement(payload, cid, engagement_id,
                                           allowed_roles=AI_RUN_ENGAGEMENT_ROLES if manage else None)
    if err:
        return None, None, None, err
    return payload, member, eng, None


# ═════════════════════════════════════════════════════════════════════════
# engagement_working_papers section enum (2026-12-24 fix)
# ─────────────────────────────────────────────────────────────────────────
# engagement_working_papers.paper_section carries a per-company CHECK
# constraint (company_<id>_eng_wp_section_chk) whose allowed values mirror
# the Working Papers module UI:
#
#   planning, cash, receivables, payables, revenue, expenses, payroll,
#   tax, ppe, equity, fs, completion, other
#
# Filing AI draft workpapers under "audit_intelligence" violates that
# constraint (psycopg2.errors.CheckViolation → HTTP 500 on
# POST /ai-audit/findings/<id>/workpaper). AI workpapers must therefore be
# mapped onto one of the values above, defaulting to "other".
_WP_TEST_PREFIX_SECTION = {
    "REV": "revenue", "REC": "receivables", "AR": "receivables",
    "AP": "payables", "PAY": "payroll", "EXP": "expenses",
    "TX": "tax", "TAX": "tax", "VAT": "tax",
    "BK": "cash", "BANK": "cash", "CASH": "cash",
    "PPE": "ppe", "FA": "ppe", "DEP": "ppe",
    "EQ": "equity", "GC": "fs", "MY": "fs", "FS": "fs",
    "REL": "fs", "JE": "other",
}

_WP_AREA_KEYWORDS = (
    ("revenue", "revenue"), ("sales", "revenue"),
    ("receivable", "receivables"), ("debtor", "receivables"),
    ("payable", "payables"), ("creditor", "payables"),
    ("payroll", "payroll"), ("salary", "payroll"), ("wage", "payroll"),
    ("tax", "tax"), ("vat", "tax"),
    ("bank", "cash"), ("cash", "cash"),
    ("property", "ppe"), ("plant", "ppe"), ("equipment", "ppe"),
    ("depreciation", "ppe"), ("fixed asset", "ppe"),
    ("equity", "equity"), ("share capital", "equity"), ("retained", "equity"),
    ("inventory", "fs"), ("stock", "fs"),
)


def _wp_section_for_finding(finding: dict) -> str:
    """Map an AI finding onto a paper_section value the per-company CHECK
    constraint actually allows (falls back to the generic "other").

    Scoring: each affected account votes once, the risk category votes once,
    and the test-id prefix (the engine's own classification) votes +2.
    Ties resolve to the earliest signal — accounts first, so e.g. a REL
    relationship test whose accounts all sit in revenue is filed under
    "revenue", not the generic statement-level "fs".
    """
    scores: dict = {}
    order: list = []

    def _vote(section: str, weight: int) -> None:
        if section not in scores:
            scores[section] = 0
            order.append(section)
        scores[section] += weight

    for account in (finding.get("accounts_affected") or []):
        low = str(account).lower()
        for kw, section in _WP_AREA_KEYWORDS:
            if kw in low:
                _vote(section, 1)
                break
    low_cat = str(finding.get("risk_category") or "").lower()
    for kw, section in _WP_AREA_KEYWORDS:
        if kw in low_cat:
            _vote(section, 1)
            break
    test_id = str(finding.get("test_id") or "").strip().upper()
    if test_id:
        prefix = test_id.split("-")[0]
        if prefix in _WP_TEST_PREFIX_SECTION:
            _vote(_WP_TEST_PREFIX_SECTION[prefix], 2)
    if not scores:
        return "other"
    best = max(scores.values())
    for section in order:
        if scores[section] == best:
            return section
    return "other"


@bp.route("/api/companies/<int:cid>/ai-audit/findings", methods=["GET", "OPTIONS"])
def ai_findings(cid: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        rows = ai_data.list_findings(
            cid, engagement_id,
            run_id=_query_int("run_id") or None,
            risk_rating=_query_str("risk_rating"),
            risk_category=_query_str("risk_category"),
            review_status=_query_str("review_status"),
            limit=_query_int("limit", 200), offset=_query_int("offset"),
        )
        return _json_ok({"findings": rows})
    except Exception as e:
        current_app.logger.exception("ai_findings failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/findings/<int:finding_id>", methods=["GET", "OPTIONS"])
def ai_finding_detail(cid: int, finding_id: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        finding = ai_data.get_finding(cid, finding_id)
        if not finding or int(finding.get("engagement_id") or 0) != engagement_id:
            return _json_err("Finding not found.", 404)
        evidence = ai_data.list_evidence_links(cid, finding_id=finding_id)
        history = ai_data.list_review_history(cid, finding_id)
        return _json_ok({"finding": finding, "evidence": evidence,
                         "review_history": history})
    except Exception as e:
        current_app.logger.exception("ai_finding_detail failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/findings/<int:finding_id>/review",
          methods=["POST", "OPTIONS"])
def ai_finding_review(cid: int, finding_id: int):
    """Auditor interaction (plan §11.4): accept / reject / needs_evidence /
    escalate / assign / conclude. Append-only history + status update."""
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        finding = ai_data.get_finding(cid, finding_id)
        if not finding or int(finding.get("engagement_id") or 0) != engagement_id:
            return _json_err("Finding not found.", 404)
        action = str(body.get("action") or "").strip().lower()
        actor = _actor(payload)
        updates: dict = {}
        history_action = action or "note"

        if action == "accept":
            updates = {"review_status": "accepted", "reviewer_user_id": actor}
        elif action == "reject":
            if not body.get("notes"):
                return _json_err("A rejection reason (notes) is required.", 400)
            updates = {"review_status": "rejected", "reviewer_user_id": actor,
                       "review_notes": body.get("notes")}
        elif action == "needs_evidence":
            updates = {"review_status": "needs_evidence", "reviewer_user_id": actor,
                       "missing_evidence": body.get("missing_evidence") or finding.get("missing_evidence")}
        elif action == "escalate":
            updates = {"review_status": "escalated", "reviewer_user_id": actor,
                       "review_notes": body.get("notes")}
        elif action == "assign":
            if not body.get("assigned_to"):
                return _json_err("assigned_to is required.", 400)
            updates = {"assigned_to": int(body["assigned_to"])}
            history_action = "assign"
        elif action == "conclude":
            if not body.get("conclusion"):
                return _json_err("A conclusion is required.", 400)
            updates = {"conclusion": body["conclusion"],
                       "reviewer_user_id": actor, "review_status": "accepted"}
            history_action = "conclude"
        elif action == "note":
            pass
        else:
            return _json_err("Unknown action. Use accept|reject|needs_evidence|escalate|assign|conclude|note.", 400)
        if body.get("notes") and action not in ("reject", "escalate", "conclude"):
            updates["review_notes"] = body.get("notes")

        if updates:
            updates["reviewed_at"] = None  # cleared; stamp via SQL below
        with db_transaction() as (conn, cur):
            if updates:
                clean = {k: v for k, v in updates.items() if v is not None}
                clean["reviewer_user_id"] = actor
                ai_data.update_finding(cid, finding_id, clean, actor, cur=cur)
                cur.execute(
                    f"UPDATE {db_schema(cid)}.audit_ai_findings SET reviewed_at=NOW() "
                    f"WHERE id=%s AND company_id=%s", (finding_id, cid))
            ai_data.record_review(cid, engagement_id, finding_id,
                                  history_action, actor, notes=body.get("notes"), cur=cur)
            after = ai_data.get_finding(cid, finding_id, cur=cur)
        _audit_aar(cid, actor, f"ai_finding_{history_action}", ENTITY, finding_id,
                   entity_ref=f"engagement={engagement_id}",
                   before={"review_status": finding.get("review_status")},
                   after={"review_status": (after or {}).get("review_status")},
                   message=body.get("notes") or f"Finding {history_action}")
        return _json_ok({"finding": after})
    except Exception as e:
        current_app.logger.exception("ai_finding_review failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/findings/<int:finding_id>/evidence",
          methods=["GET", "POST", "OPTIONS"])
def ai_finding_evidence(cid: int, finding_id: int):
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json() if request.method == "POST" else {}
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id,
                                              manage=(request.method == "POST"))
        if denied:
            return denied
        if request.method == "GET":
            return _json_ok({"evidence": ai_data.list_evidence_links(cid, finding_id=finding_id)})
        finding = ai_data.get_finding(cid, finding_id)
        if not finding:
            return _json_err("Finding not found.", 404)
        actor = _actor(payload)
        with db_transaction() as (conn, cur):
            link_id = ai_data.create_evidence_link(
                cid, engagement_id, finding_id, {
                    "evidence_type": body.get("evidence_type"),
                    "source_kind": body.get("source_kind") or "transaction",
                    "document_id": body.get("document_id") or None,
                    "source_ref": body.get("source_ref") or {},
                    "notes": body.get("notes"),
                }, actor, cur=cur)
            after = ai_data.get_finding(cid, finding_id, cur=cur)
        _audit_aar(cid, actor, "link_ai_evidence", ENTITY, finding_id,
                   entity_ref=f"engagement={engagement_id},link={link_id}",
                   after={"source_kind": body.get("source_kind") or "transaction"},
                   message="Evidence linked to AI finding")
        return _json_ok({"link_id": link_id, "finding": after}, 201)
    except Exception as e:
        current_app.logger.exception("ai_finding_evidence failed")
        return _json_err(str(e), 500)


# ═════════════════════════════════════════════════════════════════════════════
# AAR integration (plan §12.1) — deliberate, review-gated conversions
# ═════════════════════════════════════════════════════════════════════════════
@bp.route("/api/companies/<int:cid>/ai-audit/findings/<int:finding_id>/convert-risk",
          methods=["POST", "OPTIONS"])
def ai_finding_convert_risk(cid: int, finding_id: int):
    """Convert a reviewed AI finding into a formal audit_risk_register entry."""
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        finding = ai_data.get_finding(cid, finding_id)
        if not finding:
            return _json_err("Finding not found.", 404)
        if finding.get("audit_risk_id"):
            # 2026-12-24 fix: idempotent success (HTTP 200) instead of 409 so
            # a double-click or retry after a partial failure is harmless.
            return _json_ok({"audit_risk_id": finding.get("audit_risk_id"),
                             "already_converted": True}, 200)
        from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
        actor = _actor(payload)
        rating = (finding.get("risk_rating") or "medium").replace("informational", "low")
        with db_transaction() as (conn, cur):
            risk_id = aar_data.create_audit_risk(cid, engagement_id, {
                "risk_type": "inherent",
                "area": (finding.get("risk_category") or "general").replace("_", " "),
                "description": (finding.get("title") or "") + " — from AI Audit Intelligence "
                               f"finding {finding.get('finding_ref')}. "
                               + (finding.get("description") or ""),
                "rating": rating if rating in ("high", "medium", "low") else "medium",
                "response": "; ".join((finding.get("suggested_procedures") or [])[:5]),
                "status": "open",
            }, actor, cur=cur)
            ai_data.update_finding(cid, finding_id, {
                "audit_risk_id": risk_id, "review_status": "converted",
                "reviewer_user_id": actor,
            }, actor, cur=cur)
            cur.execute(f"UPDATE {db_schema(cid)}.audit_ai_findings SET reviewed_at=NOW() "
                        f"WHERE id=%s AND company_id=%s", (finding_id, cid))
            ai_data.record_review(cid, engagement_id, finding_id, "convert_to_risk",
                                  actor, notes=f"audit_risk_register id={risk_id}", cur=cur)
        _audit_aar(cid, actor, "ai_finding_convert_risk", ENTITY, finding_id,
                   entity_ref=f"engagement={engagement_id},risk={risk_id}",
                   after={"audit_risk_id": risk_id},
                   message="AI finding converted to a formal audit risk")
        return _json_ok({"audit_risk_id": risk_id}, 201)
    except Exception as e:
        current_app.logger.exception("ai_finding_convert_risk failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/findings/<int:finding_id>/convert-procedures",
          methods=["POST", "OPTIONS"])
def ai_finding_convert_procedures(cid: int, finding_id: int):
    """Generate suggested audit_procedures rows from a finding (plan §12.2).
    Auditors can then modify, approve and assign them in the existing module."""
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        finding = ai_data.get_finding(cid, finding_id)
        if not finding:
            return _json_err("Finding not found.", 404)
        if finding.get("procedure_ids"):
            # 2026-12-24 fix: idempotent success (HTTP 200) instead of 409.
            return _json_ok({"procedure_ids": list(finding.get("procedure_ids") or []),
                             "already_generated": True}, 200)
        from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
        actor = _actor(payload)
        assertion = (finding.get("assertions") or ["accuracy"])[0]
        with db_transaction() as (conn, cur):
            proc_ids = []
            for i, desc in enumerate((finding.get("suggested_procedures") or [])[:10], start=1):
                pid = aar_data.create_audit_procedure(cid, engagement_id, {
                    "risk_id": finding.get("audit_risk_id") or None,
                    "assertion": assertion,
                    "procedure_type": "substantive_analytical",
                    "description": desc,
                    "status": "planned",
                }, actor, cur=cur)
                proc_ids.append(pid)
            ai_data.update_finding(cid, finding_id, {
                "procedure_ids": proc_ids,
            }, actor, cur=cur)
            ai_data.record_review(cid, engagement_id, finding_id, "generate_procedures",
                                  actor, notes=f"{len(proc_ids)} procedure(s) created", cur=cur)
        _audit_aar(cid, actor, "ai_finding_generate_procedures", ENTITY, finding_id,
                   entity_ref=f"engagement={engagement_id}",
                   after={"procedure_ids": proc_ids},
                   message="Suggested audit procedures generated from AI finding")
        return _json_ok({"procedure_ids": proc_ids}, 201)
    except Exception as e:
        current_app.logger.exception("ai_finding_convert_procedures failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/findings/<int:finding_id>/workpaper",
          methods=["POST", "OPTIONS"])
def ai_finding_workpaper(cid: int, finding_id: int):
    """Draft workpaper generation (plan §12.3) into the EXISTING
    engagement_working_papers module — clearly marked as a draft."""
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        finding = ai_data.get_finding(cid, finding_id)
        if not finding:
            return _json_err("Finding not found.", 404)
        if finding.get("workpaper_id"):
            # 2026-12-24 fix: idempotent success (HTTP 200) instead of 409.
            return _json_ok({"workpaper_id": finding.get("workpaper_id"),
                             "already_created": True}, 200)
        from BackEnd.Services.db_service import db_service
        actor = _actor(payload)
        paper_name = (f"[DRAFT] AI Finding {finding.get('finding_ref')}: "
                      f"{(finding.get('title') or 'Finding')[:80]}")
        notes = "\n".join([
            "=== AI Audit Intelligence — draft workpaper (pending auditor review) ===",
            f"Finding reference: {finding.get('finding_ref')}",
            f"Test: {finding.get('test_id')}   Risk category: {finding.get('risk_category')}",
            f"Risk rating: {finding.get('risk_rating')}   AI confidence: {finding.get('ai_confidence')}",
            "",
            "Objective: investigate the flagged analytical indicator and document the conclusion.",
            f"Description: {finding.get('description')}",
            f"Accounts affected: {', '.join((finding.get('accounts_affected') or [])[:10])}",
            f"Supporting figures: {finding.get('supporting_figures')}",
            f"Source references: {finding.get('source_refs')}",
            f"Assertions: {', '.join(finding.get('assertions') or [])}",
            f"ISA references: {finding.get('isa_refs')}",
            "",
            "Suggested procedures:",
            *[f"  {i}. {p}" for i, p in enumerate(finding.get("suggested_procedures") or [], 1)],
            "",
            f"Missing evidence: {finding.get('missing_evidence')}",
            f"Alternative explanations: {finding.get('alternative_explanations')}",
            f"AI provider: {finding.get('ai_provider', 'rule_based')}",
            f"AI model: {finding.get('ai_model', 'N/A')}",
            "",
            f"AI explanation: {finding.get('explanation')}",
            "",
            "Auditor conclusion: [to be completed after investigation]",
            "Reviewer comments: [pending]",
        ])
        with db_transaction() as (conn, cur):
            wp_id = db_service.create_engagement_working_paper(
                cur, cid,
                engagement_id=engagement_id,
                created_by_user_id=actor,
                paper_name=paper_name,
                paper_section=_wp_section_for_finding(finding),  # 2026-12-24 fix: was "audit_intelligence" (check-constraint violation)
                paper_type="working_paper",
                status="not_started",
                preparer_user_id=actor,
                notes=notes[:20000],
            )
            ai_data.update_finding(cid, finding_id, {
                "workpaper_id": wp_id,
            }, actor, cur=cur)
            ai_data.record_review(cid, engagement_id, finding_id, "generate_workpaper",
                                  actor, notes=f"engagement_working_papers id={wp_id}", cur=cur)
        _audit_aar(cid, actor, "ai_finding_generate_workpaper", ENTITY, finding_id,
                   entity_ref=f"engagement={engagement_id},wp={wp_id}",
                   after={"workpaper_id": wp_id},
                   message="Draft workpaper generated from AI finding")
        return _json_ok({"workpaper_id": wp_id}, 201)
    except Exception as e:
        current_app.logger.exception("ai_finding_workpaper failed")
        return _json_err(str(e), 500)


def db_transaction():
    from BackEnd.Services.db_service import db_service
    return db_service.transaction()


def db_schema(cid: int) -> str:
    from BackEnd.Services.db_service import db_service
    return db_service.company_schema(cid)


# ═════════════════════════════════════════════════════════════════════════
# Planning & Scope bridge (Stage 2) — 2026-12-24
# ─────────────────────────────────────────────────────────────────────────
# ISA 300 / 315 / 320: after the AI preliminary analysis has been reviewed
# (Stage 1), the accepted findings must land in the formal planning
# artifacts the AAR module already owns:
#
#   * audit_plans          — strategy / scope / approach (ISA 300)
#   * audit_materiality    — benchmark, overall, performance (ISA 320)
#   * audit_risk_register  — deduplicated formal risks (ISA 315)
#   * audit_procedures     — planned responses per risk (ISA 330)
#
# AI PROPOSES, THE AUDITOR APPROVES: everything created here is draft
# ("draft" materiality/plan, "planned" procedures, "open" risks). Plan and
# materiality approvals still flow through the existing
# /audit-plans/<id>/status and /audit-materiality/<id>/status endpoints,
# and POST .../planning/advance-stage only moves the engagement to
# "fieldwork" once the gate holds: plan approved + materiality approved +
# every accepted finding represented in the risk register.
#
# Registered on the existing blueprint so api_server.py needs NO changes.
import json
import re

PLANNING_IN_SCOPE_REVIEW = ("accepted", "converted")
_PERF_MATERIALITY_PCT = 0.75        # standard 50–75% band, stated in basis_notes
_PACK_PROCEDURES_PER_FINDING = 3    # bulk pack stays lean; per-finding flow allows 10

# ISA 320 benchmark ladder — first benchmark with a usable figure wins.
# Every figure comes from the latest COMPLETED run's persisted summary;
# nothing is invented (no figures → materiality proposal is skipped and the
# gate reports it).
_BENCHMARK_LADDER = {
    "profit_before_tax": ("profit", 0.05, "5% of profit before tax"),
    "revenue": ("revenue", 0.005, "0.5% of revenue"),
    "total_assets": ("total_assets", 0.01, "1% of total assets"),
}
_BENCHMARK_ORDER = ("profit_before_tax", "revenue", "total_assets")


def _norm_area(raw) -> str:
    """'revenue_recognition' → 'revenue recognition'; also the dedupe key."""
    return re.sub(r"\s+", " ", str(raw or "general").replace("_", " ")).strip().lower()


def _norm_title(raw, max_tokens: int = 10) -> str:
    toks = re.sub(r"[^a-z0-9 ]", " ", str(raw or "").lower()).split()
    return " ".join(toks[:max_tokens])


def _aar_rating(rating) -> str:
    """AI rating → AAR risk rating (register only accepts high/medium/low).

    critical maps UP to high (the single-finding flow's "else medium" would
    silently downgrade a critical finding); unknown values fall back to
    medium for parity with that flow.
    """
    r = str(rating or "").lower()
    if r in ("high", "medium", "low"):
        return r
    if r == "critical":
        return "high"
    if r == "informational":
        return "low"   # parity with the single-finding convert flow
    return "medium"


def _in_scope(f) -> bool:
    return str(f.get("review_status") or "").lower() in PLANNING_IN_SCOPE_REVIEW


def _coverage_for(cid: int, engagement_id: int) -> dict:
    """Coverage + planning state shared by all three planning endpoints."""
    findings = ai_data.list_findings(cid, engagement_id) or []
    in_scope = [f for f in findings if _in_scope(f)]
    risk_missing = [f for f in in_scope if not f.get("audit_risk_id")]
    proc_missing = [f for f in in_scope if not f.get("procedure_ids")]
    wp_missing = [f for f in in_scope if not f.get("workpaper_id")]
    coverage = {
        "total_findings": len(findings),
        "in_scope": len(in_scope),
        "risk_covered": len(in_scope) - len(risk_missing),
        "procedures_covered": len(in_scope) - len(proc_missing),
        "workpaper_covered": len(in_scope) - len(wp_missing),
        "uncovered": [{
            "finding_id": f.get("id"),
            "finding_ref": f.get("finding_ref"),
            "title": (f.get("title") or "")[:120],
            "risk_rating": f.get("risk_rating"),
            "missing": [k for k, ok in (
                ("risk", f.get("audit_risk_id")),
                ("procedures", f.get("procedure_ids")),
                ("workpaper", f.get("workpaper_id"))) if not ok],
        } for f in risk_missing[:50]],
        "ready": bool(in_scope) and not risk_missing,
    }

    from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
    plans = aar_data.list_audit_plans(cid, engagement_id) or []
    mats = aar_data.list_audit_materiality(cid, engagement_id) or []
    eng = aar_data.get_engagement_for_audit(cid, engagement_id) or {}
    latest_run = next((r for r in (ai_data.list_runs(cid, engagement_id, limit=5) or [])
                       if str(r.get("status") or "") == "completed"), None)
    planning = {
        "workflow_stage": eng.get("workflow_stage"),
        "plan": ({k: plans[0].get(k) for k in ("id", "status", "updated_at")}
                 if plans else None),
        "plan_approved": any(str(p.get("status") or "").lower() == "approved"
                             for p in plans),
        "materiality": ({k: mats[0].get(k) for k in
                         ("id", "status", "benchmark", "materiality_amount",
                          "performance_materiality")} if mats else None),
        "materiality_approved": any(str(m.get("status") or "").lower() == "approved"
                                    for m in mats),
        "latest_run": ({k: latest_run.get(k) for k in ("id", "status")}
                       if latest_run else None),
    }
    return {"coverage": coverage, "planning": planning}


def _financial_figures_from_run(run_row) -> dict | None:
    """Latest completed run's persisted summary → usable ISA 320 figures.

    Two summary shapes exist (run_service.mark_run_finished stores both):
      * external mode: summary.preliminary_analytics.items — labelled P&L /
        balance-sheet line items with current/prior columns;
      * integrated mode: summary.ratios.derived — classified-TB totals.
    Returns None when neither carries figures: the pack then skips the
    materiality proposal honestly instead of inventing a benchmark amount.
    """
    s = (run_row or {}).get("summary") or {}
    if isinstance(s, str):
        try:
            s = json.loads(s)
        except Exception:
            s = {}
    if not isinstance(s, dict):
        s = {}

    items = ((s.get("preliminary_analytics") or {}).get("items")) or {}

    def _cur(key):
        v = (items.get(key) or {}).get("current")
        try:
            return abs(float(v)) if v is not None else None
        except (TypeError, ValueError):
            return None

    figures = {"revenue": _cur("revenue"),
               "profit": None,
               "total_assets": _cur("total_assets")}
    for key in ("profit_before_tax", "profit_for_year"):
        figures["profit"] = _cur(key)
        if figures["profit"]:
            break

    if figures["revenue"] is None:
        derived = ((s.get("ratios") or {}).get("derived")) or {}

        def _dv(key):
            v = derived.get(key)
            try:
                return abs(float(v)) if v is not None else None
            except (TypeError, ValueError):
                return None

        figures["revenue"] = _dv("revenue")
        figures["profit"] = figures["profit"] or _dv("net_profit")
        figures["total_assets"] = figures["total_assets"] or _dv("total_assets")

    if not any(figures[k] for k in ("revenue", "profit", "total_assets")):
        return None
    figures["run_id"] = (run_row or {}).get("id")
    return figures


def _propose_materiality_figures(figures: dict, benchmark_override=None,
                                 pct_override=None) -> dict | None:
    """ISA 320 benchmark ladder → a draft audit_materiality row payload.

    Deterministic and fully disclosed in basis_notes; the auditor approves
    or edits through the existing materiality endpoints.

    pct_override is in PERCENT POINTS (5 = 5%, 0.5 = 0.5%), matching the
    value stored in the audit_materiality.percentage column; internally the
    math uses fractions (0.05).
    """
    order = _BENCHMARK_ORDER
    if benchmark_override:
        b = str(benchmark_override).strip().lower().replace(" ", "_")
        if b in _BENCHMARK_LADDER:
            order = (b,) + tuple(x for x in order if x != b)
    for bench in order:
        fig_key, default_pct, basis = _BENCHMARK_LADDER[bench]
        amount = figures.get(fig_key)
        if not amount or amount <= 0:
            continue
        pct = default_pct
        if pct_override is not None:
            try:
                pp = float(pct_override)          # percent points, e.g. 5 = 5%
                if pp > 0:
                    pct = pp / 100.0
            except (TypeError, ValueError):
                pct = default_pct
        overall = round(amount * pct, 2)
        # ladder basis text always reads "<x>% of <benchmark>"; rebuild the
        # leading percentage token (chained .replace() would corrupt "0.5%"
        # because it contains "5%").
        pct_txt = f"{pct * 100:g}%"
        basis_txt = f"{pct_txt} of {basis.split('% of ', 1)[1]}" \
            if "% of " in basis else basis
        return {
            "benchmark": bench,
            "benchmark_amount": round(amount, 2),
            "materiality_amount": overall,
            "performance_materiality": round(overall * _PERF_MATERIALITY_PCT, 2),
            "percentage": round(pct * 100, 4),   # percent points (5 = 5%)
            "basis_notes": (
                f"AI proposal: {basis_txt} (ISA 320), benchmark figure taken from the "
                f"latest completed analysis run (run #{figures.get('run_id')}). "
                f"Performance materiality set at 75% of overall materiality. "
                f"DRAFT — requires auditor review and approval."),
        }
    return None


def _draft_plan_fields(accepted: list, clusters: dict, mat_note: str) -> dict:
    """ISA 300 draft strategy/scope/approach from the accepted finding set."""
    n = len(accepted)
    n_areas = len(clusters)
    top = sorted(clusters.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    area_summary = "; ".join(
        f"{area} ({len(fs)} finding{'s' if len(fs) != 1 else ''})"
        for area, fs in top[:8]) or "no distinct areas"
    hot = [area for area, fs in top
           if any(str(f.get("risk_rating")) in ("critical", "high") for f in fs)]
    hot_txt = ("Highest-risk areas flagged: " + ", ".join(hot) + ". ") if hot else ""

    strategy = (
        f"Risk-focused strategy (ISA 330) driven by the AI Audit Intelligence "
        f"preliminary analysis: {n} accepted finding{'s' if n != 1 else ''} across "
        f"{n_areas} area{'s' if n_areas != 1 else ''} ({area_summary}). "
        f"{hot_txt}Audit effort concentrates on the flagged areas; balances without "
        f"AI indicators follow the standard substantive programme.")
    scope = (
        f"Scope derived from accepted AI findings by area: {area_summary}. "
        f"{mat_note}Areas not flagged by the engine remain in scope under the "
        f"standard programme; the risk register (ISA 315) is the authoritative "
        f"list of assessed risks.")
    approach = (
        "Substantive analytical procedures on AI-flagged areas, using the suggested "
        "procedures attached to each register risk; sample sizes and methods are set "
        "at fieldwork via the AI sampling screens (ISA 330 / 530). Workpapers open "
        "from the register; findings feed the conclusions and reporting stages.")
    timeline = "Fieldwork dates to be scheduled by the engagement manager on plan approval."
    return {"strategy": strategy, "scope": scope, "approach": approach,
            "timeline": timeline}


def _plan_column_types(cur, schema: str) -> dict:
    """information_schema lookup: column_name → data_type for audit_plans.

    Empty dict when the lookup itself fails — never block the pack on it.
    """
    try:
        cur.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema=%s AND table_name='audit_plans'", (schema,))
        return {str(r["column_name"]): str(r["data_type"] or "").lower()
                for r in (cur.fetchall() or [])}
    except Exception:
        return {}


def _coerce_plan_json_fields(cur, schema: str, fields: dict) -> dict:
    """Serialize audit_plans values the production JSONB columns accept.

    2026-12-25 fix (generate-pack HTTP 500): audit_plans.timeline is JSONB in
    the per-company schemas, so the plain narrative string from
    _draft_plan_fields() died with
        invalid input syntax for type json … Token "Fieldwork" is invalid
    PostgreSQL parses EVERY value written to a json/jsonb column as JSON.
    Strings destined for such a column are now stored as JSON string
    scalars — psycopg2 hands the exact same plain text back to readers, so
    screens that render plan.timeline as narrative keep working unchanged;
    dict/list values pass through natively (psycopg2 adapts them), None and
    non-json columns are untouched.

    If the information_schema lookup fails, "timeline" still defaults to
    JSONB (the production DDL fact that caused the incident): a quoted JSON
    scalar in a TEXT column is cosmetic, a 500 is not.
    """
    if not isinstance(fields, dict) or not fields:
        return fields
    types = _plan_column_types(cur, schema)
    if not types:
        types = {"timeline": "jsonb"}
    out = {}
    for k, v in fields.items():
        dtype = types.get(str(k))
        if (isinstance(v, str) and dtype and "json" in dtype):
            out[k] = json.dumps(v)
        else:
            out[k] = v
    return out


@bp.route("/api/companies/<int:cid>/ai-audit/planning/coverage",
          methods=["GET", "OPTIONS"])
def ai_planning_coverage(cid: int):
    """Planning-readiness snapshot for the findings screen chip (Stage 2)."""
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        return _json_ok(_coverage_for(cid, engagement_id))
    except Exception as e:
        current_app.logger.exception("ai_planning_coverage failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/planning/generate-pack",
          methods=["POST", "OPTIONS"])
def ai_planning_generate_pack(cid: int):
    """One action: accepted AI findings → draft planning pack (Stage 2).

    Single transaction: bulk risk-register sync (deduplicated), planned
    procedures for accepted findings, draft materiality (ISA 320 ladder over
    the latest run's persisted figures) and a draft audit plan (ISA 300),
    then the engagement moves to workflow_stage 'planning' (never a
    downgrade). All artifacts stay draft until the auditor approves them.
    """
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
        actor = _actor(payload)

        force_plan = bool(body.get("force_plan"))
        force_materiality = bool(body.get("force_materiality"))
        try:
            per_finding = max(1, min(int(body.get("procedures_per_finding")
                                         or _PACK_PROCEDURES_PER_FINDING), 10))
        except (TypeError, ValueError):
            per_finding = _PACK_PROCEDURES_PER_FINDING

        findings = ai_data.list_findings(cid, engagement_id) or []
        accepted = [f for f in findings if _in_scope(f)]
        if not accepted:
            return _json_err("No accepted AI findings yet — review findings first; "
                             "the planning pack converts accepted findings only.", 400)

        with db_transaction() as (conn, cur):
            # ── 1. risk register bulk sync (ISA 315), deduplicated ──────────
            existing_risks = aar_data.list_audit_risks(cid, engagement_id) or []
            risk_keys = set()
            for r in existing_risks:
                head = str(r.get("description") or "").split(" — from AI")[0]
                risk_keys.add((_norm_area(r.get("area")), _norm_title(head)))
            risks_created = risks_deduped = 0
            for f in accepted:
                if f.get("audit_risk_id"):
                    continue  # already converted through the single-finding flow
                key = (_norm_area(f.get("risk_category")),
                       _norm_title(f.get("title")))
                if key in risk_keys:
                    risks_deduped += 1
                    continue
                rating = _aar_rating(f.get("risk_rating"))
                risk_id = aar_data.create_audit_risk(cid, engagement_id, {
                    "risk_type": "inherent",
                    "area": _norm_area(f.get("risk_category")),
                    "description": (f"{f.get('title') or 'AI finding'} — from AI Audit "
                                    f"Intelligence finding {f.get('finding_ref')}. "
                                    + (f.get("description") or "")),
                    "rating": rating,
                    "response": "; ".join((f.get("suggested_procedures") or [])[:5]),
                    "status": "open",
                }, actor, cur=cur)
                risk_keys.add(key)
                risks_created += 1
                ai_data.update_finding(cid, f["id"], {
                    "audit_risk_id": risk_id, "review_status": "converted",
                    "reviewer_user_id": actor,
                }, actor, cur=cur)
                cur.execute(f"UPDATE {db_schema(cid)}.audit_ai_findings "
                            f"SET reviewed_at=NOW() WHERE id=%s AND company_id=%s",
                            (f["id"], cid))
                ai_data.record_review(cid, engagement_id, f["id"], "convert_to_risk",
                                      actor,
                                      notes=f"audit_risk_register id={risk_id} "
                                            f"(planning pack)", cur=cur)

            # ── 2. planned procedures for accepted findings (ISA 330) ───────
            procedures_created = 0
            for f in accepted:
                if f.get("procedure_ids"):
                    continue
                suggested = [p for p in (f.get("suggested_procedures") or []) if p]
                if not suggested:
                    continue
                assertion = (f.get("assertions") or ["accuracy"])[0]
                proc_ids = []
                for desc in suggested[:per_finding]:
                    pid = aar_data.create_audit_procedure(cid, engagement_id, {
                        "risk_id": f.get("audit_risk_id") or None,
                        "assertion": assertion,
                        "procedure_type": "substantive_analytical",
                        "description": desc,
                        "status": "planned",
                    }, actor, cur=cur)
                    proc_ids.append(pid)
                procedures_created += len(proc_ids)
                ai_data.update_finding(cid, f["id"], {"procedure_ids": proc_ids},
                                       actor, cur=cur)
                ai_data.record_review(cid, engagement_id, f["id"], "generate_procedures",
                                      actor,
                                      notes=f"{len(proc_ids)} planned procedure(s) "
                                            f"(planning pack)", cur=cur)

            # ── 3. draft materiality (ISA 320) from the latest run ──────────
            mats = aar_data.list_audit_materiality(cid, engagement_id) or []
            approved_mat = any(str(m.get("status") or "").lower() == "approved"
                               for m in mats)
            figures = _financial_figures_from_run(
                next((r for r in (ai_data.list_runs(cid, engagement_id, limit=5) or [])
                      if str(r.get("status") or "") == "completed"), None))
            mat_action, materiality_id, proposal = "skipped", None, None
            if approved_mat and not force_materiality:
                mat_action = "kept_approved_materiality"
                materiality_id = next(m["id"] for m in mats
                                      if str(m.get("status") or "").lower() == "approved")
            elif not figures:
                mat_action = "skipped_no_figures"
            else:
                proposal = _propose_materiality_figures(
                    figures,
                    benchmark_override=body.get("benchmark"),
                    pct_override=body.get("percentage"))
                if not proposal:
                    mat_action = "skipped_no_figures"
                elif mats and not approved_mat:
                    materiality_id = mats[0]["id"]
                    aar_data.update_audit_materiality(cid, materiality_id,
                                                      proposal, actor, cur=cur)
                    mat_action = "updated_draft_materiality"
                else:
                    materiality_id = aar_data.create_audit_materiality(
                        cid, engagement_id, dict(proposal, status="draft"),
                        actor, cur=cur)
                    mat_action = "created_draft_materiality"

            # ── 4. draft audit plan (ISA 300) ────────────────────────────────
            clusters: dict = {}
            for f in accepted:
                clusters.setdefault(_norm_area(f.get("risk_category")), []).append(f)
            mat_note = (f"Planning materiality draft: "
                        f"{proposal['benchmark']} benchmark, overall "
                        f"{proposal['materiality_amount']:,.2f} "
                        f"(materiality id {materiality_id}). "
                        if proposal else
                        "Planning materiality not yet proposed (no usable figures "
                        "from the latest analysis run). ")
            plans = aar_data.list_audit_plans(cid, engagement_id) or []
            approved_plan = any(str(p.get("status") or "").lower() == "approved"
                                for p in plans)
            plan_action, plan_id = "skipped", None
            if approved_plan and not force_plan:
                plan_action = "kept_approved_plan"
                plan_id = next(p["id"] for p in plans
                               if str(p.get("status") or "").lower() == "approved")
            else:
                plan_fields = _draft_plan_fields(accepted, clusters, mat_note)
                plan_fields["materiality_reference"] = (
                    f"audit_materiality id={materiality_id}" if materiality_id else None)
                if body.get("reporting_framework"):
                    plan_fields["reporting_framework"] = body.get("reporting_framework")
                # 2026-12-25 fix: audit_plans.timeline is JSONB in production —
                # serialize narrative values for json columns or the INSERT
                # dies with 'invalid input syntax for type json'.
                plan_fields = _coerce_plan_json_fields(cur, db_schema(cid),
                                                       plan_fields)
                if plans:
                    plan_id = plans[0]["id"]
                    aar_data.update_audit_plan(cid, plan_id, plan_fields,
                                               actor, cur=cur)
                    plan_action = "updated_draft_plan"
                else:
                    plan_id = aar_data.create_audit_plan(cid, engagement_id,
                                                         plan_fields, actor, cur=cur)
                    plan_action = "created_draft_plan"

            # ── 5. stage: proposed/accepted → planning (never a downgrade) ──
            eng_row = aar_data.get_engagement_for_audit(cid, engagement_id) or {}
            stage_now = str(eng_row.get("workflow_stage") or "").lower()
            stage_action = f"unchanged_{stage_now or 'none'}"
            if stage_now in ("proposed", "accepted", ""):
                aar_data.set_engagement_workflow_stage(cid, engagement_id,
                                                       "planning", actor, cur=cur)
                stage_action = "set_planning"

            result = {
                "plan_id": plan_id, "plan_action": plan_action,
                "materiality_id": materiality_id, "materiality_action": mat_action,
                "materiality": proposal,
                "risks_created": risks_created, "risks_deduped": risks_deduped,
                "procedures_created": procedures_created,
                "findings_in_scope": len(accepted),
                "workflow_stage": ("planning" if stage_action == "set_planning"
                                   else stage_now),
                "stage_action": stage_action,
                "next_steps": [
                    "Review and approve the draft audit plan "
                    "(POST /audit-plans/<id>/status status=approved).",
                    "Review and approve the draft materiality "
                    "(POST /audit-materiality/<id>/status status=approved).",
                    "Then advance to fieldwork (POST .../planning/advance-stage).",
                ],
            }
            _audit_aar(cid, actor, "ai_planning_pack_generated", ENTITY, None,
                       entity_ref=f"engagement={engagement_id}",
                       after={k: result[k] for k in
                              ("plan_id", "materiality_id", "risks_created",
                               "procedures_created", "workflow_stage")},
                       message="AI planning pack generated — Stage 2 planning & scope",
                       cur=cur)
        return _json_ok(result, 201)
    except Exception as e:
        current_app.logger.exception("ai_planning_generate_pack failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/planning/advance-stage",
          methods=["POST", "OPTIONS"])
def ai_planning_advance_stage(cid: int):
    """Stage gate: planning → fieldwork (ISA 300/315/320 sign-off).

    Validates the gate and returns the missing pieces as data so the UI can
    show exactly what is outstanding; nothing is half-advanced.
    """
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
        actor = _actor(payload)

        state = _coverage_for(cid, engagement_id)
        cov, planning = state["coverage"], state["planning"]
        missing = []
        if not planning.get("plan_approved"):
            missing.append("Audit plan has no approved version (approve a plan in "
                           "Planning, or generate the draft pack first).")
        if not planning.get("materiality_approved"):
            missing.append("Materiality has no approved version (approve a "
                           "materiality row in Risks & Materiality).")
        if not cov["in_scope"]:
            missing.append("No accepted AI findings in scope for this engagement.")
        elif cov["uncovered"]:
            refs = ", ".join(str(u.get("finding_ref") or u.get("finding_id"))
                             for u in cov["uncovered"][:10])
            missing.append(f"{len(cov['uncovered'])} accepted finding(s) still have "
                           f"no risk register entry: {refs}")
        if missing:
            return _json_ok({"ready": False, "missing": missing,
                             "workflow_stage": planning.get("workflow_stage")}, 200)

        aar_data.set_engagement_workflow_stage(cid, engagement_id, "fieldwork",
                                               actor)
        _audit_aar(cid, actor, "ai_planning_stage_advanced", ENTITY, None,
                   entity_ref=f"engagement={engagement_id}",
                   before={"workflow_stage": planning.get("workflow_stage")},
                   after={"workflow_stage": "fieldwork"},
                   message="Planning gate cleared — engagement advanced to fieldwork")
        return _json_ok({"ready": True, "workflow_stage": "fieldwork",
                         "coverage": cov}, 200)
    except Exception as e:
        current_app.logger.exception("ai_planning_advance_stage failed")
        return _json_err(str(e), 500)


# ═════════════════════════════════════════════════════════════════════════
# Fieldwork execution bridge (Stage 3) — 2026-12-25
# ─────────────────────────────────────────────────────────────────────────
# ISA 330 / 500 / 530: once the planning gate clears, workflow_stage is
# "fieldwork". This section turns the AI-generated planned procedures into
# an executable board and enforces the evidence_review gate:
#
#   GET  /ai-audit/fieldwork/overview                     progress snapshot
#         (procedures, evidence links, deviations, AI sample sets, gate)
#   POST /ai-audit/fieldwork/procedures/<id>/status       planned →
#         in_progress → completed (result_summary REQUIRED) / waived
#         (reason REQUIRED) — mirrors the AAR Procedures module statuses
#   POST /ai-audit/fieldwork/procedures/<id>/workpaper    draft workpaper
#         into engagement_working_papers + linked_working_paper_id
#         (idempotent: 200 already_created on retry)
#   POST /ai-audit/fieldwork/procedures/<id>/attach-sample copy an AI
#         sampling run's design onto the procedure (ISA 330 / 530)
#   POST /ai-audit/fieldwork/advance-stage                gate fieldwork →
#         evidence_review — every procedure executed, completed ones carry
#         a result summary AND evidence or a linked workpaper
#
# AI PROPOSES, THE AUDITOR EXECUTES: statuses live in the SAME
# audit_procedures rows the AAR module owns (planned / in_progress /
# completed / waived — identical to procedure_routes._PROCEDURE_STATUSES),
# so both screens always agree. Evidence attaching itself stays in the AAR
# evidence module (POST /audit-evidence, ISA 500); this board only counts
# links. Nothing here invents results — the gate refuses to advance while
# documentation is incomplete.
FIELDWORK_STAGE_LADDER = ("proposed", "accepted", "planning", "fieldwork",
                          "evidence_review", "completion", "partner_approval",
                          "issued")
FIELDWORK_PROC_STATUSES = ("planned", "in_progress", "completed", "waived")


def _stage_rank(stage) -> int:
    s = str(stage or "").strip().lower()
    return FIELDWORK_STAGE_LADDER.index(s) if s in FIELDWORK_STAGE_LADDER else -1


def _wp_section_for_procedure(proc: dict) -> str:
    """Map a procedure onto a paper_section value the per-company CHECK
    constraint allows — same keyword scoring as AI findings, fed from the
    procedure description (assertion/type words rarely name an area)."""
    pseudo = {
        "accounts_affected": [],
        "risk_category": " ".join(str(proc.get(k) or "") for k in
                                  ("assertion", "procedure_type", "description")),
        "test_id": "",
    }
    return _wp_section_for_finding(pseudo)


def _fieldwork_state_for(cid: int, engagement_id: int) -> dict:
    """Shared Stage 3 snapshot: procedures + evidence + deviations + AI
    samples + the evidence_review gate. Read-only; used by the board and
    the gate."""
    from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
    procedures = aar_data.list_audit_procedures(cid, engagement_id) or []
    evidence = aar_data.list_audit_evidence(cid, engagement_id) or []
    deviations = aar_data.list_audit_findings(cid, engagement_id) or []
    eng = aar_data.get_engagement_for_audit(cid, engagement_id) or {}
    stage = str(eng.get("workflow_stage") or "").strip().lower()

    ev_by_proc: dict = {}
    for e in evidence:
        ev_by_proc.setdefault(e.get("procedure_id"), []).append(e)
    dev_by_proc: dict = {}
    for d in deviations:
        dev_by_proc.setdefault(d.get("procedure_id"), []).append(d)

    # AI provenance: which procedure came from which accepted finding
    src_by_proc: dict = {}
    for f in (ai_data.list_findings(cid, engagement_id) or []):
        for pid in (f.get("procedure_ids") or []):
            src_by_proc[pid] = {"finding_id": f.get("id"),
                                "finding_ref": f.get("finding_ref"),
                                "test_id": f.get("test_id"),
                                "title": (f.get("title") or "")[:100]}

    counts = {s: 0 for s in FIELDWORK_PROC_STATUSES}
    counts["other"] = 0
    items = []
    for p in procedures:
        st = str(p.get("status") or "").strip().lower()
        counts[st if st in counts else "other"] += 1
        items.append({
            "id": p.get("id"),
            "description": p.get("description"),
            "assertion": p.get("assertion"),
            "procedure_type": p.get("procedure_type"),
            "status": p.get("status"),
            "sample_size": p.get("sample_size"),
            "sample_method": p.get("sample_method"),
            "risk_id": p.get("risk_id"),
            "linked_working_paper_id": p.get("linked_working_paper_id"),
            "result_summary_present": bool(str(p.get("result_summary") or "").strip()),
            "completed_at": p.get("completed_at"),
            "evidence_count": len(ev_by_proc.get(p.get("id")) or []),
            "deviation_count": len(dev_by_proc.get(p.get("id")) or []),
            "source_finding": src_by_proc.get(p.get("id")),
        })

    # ── gate: fieldwork → evidence_review (ISA 330 / 500 documentation) ──
    def _ids(rows) -> str:
        head = ", ".join(f"#{r.get('id')}" for r in rows[:12])
        return head + (f" (+{len(rows) - 12} more)" if len(rows) > 12 else "")

    missing = []
    if not procedures:
        missing.append("No procedures exist yet — generate the planning pack "
                       "or convert procedures from accepted findings first.")
    open_rows = [p for p in procedures
                 if str(p.get("status") or "").strip().lower()
                 in ("planned", "in_progress")]
    if open_rows:
        missing.append(f"{len(open_rows)} procedure(s) still planned or in "
                       f"progress: {_ids(open_rows)}.")
    no_result = [p for p in procedures
                 if str(p.get("status") or "").strip().lower() == "completed"
                 and not str(p.get("result_summary") or "").strip()]
    if no_result:
        missing.append(f"{len(no_result)} completed procedure(s) have no result "
                       f"summary: {_ids(no_result)}.")
    no_evidence = [p for p in procedures
                   if str(p.get("status") or "").strip().lower() == "completed"
                   and not (ev_by_proc.get(p.get("id")) or [])
                   and not p.get("linked_working_paper_id")]
    if no_evidence:
        missing.append(f"{len(no_evidence)} completed procedure(s) have neither "
                       f"evidence nor a linked workpaper (ISA 500): "
                       f"{_ids(no_evidence)}.")
    gate = {"ready": bool(procedures) and not missing, "missing": missing,
            "target_stage": "evidence_review"}

    # AI sample sets (trimmed — items/selection_meta can be huge)
    samples = []
    for s in (ai_data.list_samples(cid, engagement_id) or []):
        samples.append({k: s.get(k) for k in
                        ("id", "snapshot_id", "population_type", "selection_method",
                         "population_size", "sample_size", "sampling_interval",
                         "status")})

    deviation_items = [{
        "id": d.get("id"), "procedure_id": d.get("procedure_id"),
        "finding_type": d.get("finding_type"), "severity": d.get("severity"),
        "status": d.get("status"),
        "description": (d.get("description") or "")[:200],
    } for d in deviations[:50]]

    return {
        "workflow_stage": stage,
        "at_fieldwork_or_later": _stage_rank(stage) >= _stage_rank("fieldwork"),
        "procedures": {"total": len(procedures), "counts": counts,
                       "items": items},
        "deviations": {"total": len(deviations), "items": deviation_items},
        "samples": {"total": len(samples), "items": samples},
        "gate": gate,
    }


@bp.route("/api/companies/<int:cid>/ai-audit/fieldwork/overview",
          methods=["GET", "OPTIONS"])
def ai_fieldwork_overview(cid: int):
    """Stage 3 fieldwork board snapshot (read)."""
    if request.method == "OPTIONS":
        return _options()
    try:
        engagement_id = _query_int("engagement_id")
        payload, member, eng, denied = _guard(cid, engagement_id)
        if denied:
            return denied
        return _json_ok({"fieldwork": _fieldwork_state_for(cid, engagement_id)})
    except Exception as e:
        current_app.logger.exception("ai_fieldwork_overview failed")
        return _json_err(str(e), 500)


def _fieldwork_procedure_guard(cid: int, pid: int, body: dict):
    """Shared tenancy/permission guard for per-procedure actions.
    Returns (payload, procedure, engagement_id, error_response)."""
    from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
    try:
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id") or 0)
    except (TypeError, ValueError):
        engagement_id = 0
    payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
    if denied:
        return None, None, None, denied
    proc = aar_data.get_audit_procedure(cid, pid)
    if not proc or int(proc.get("engagement_id") or 0) != engagement_id:
        return None, None, None, _json_err(
            "Procedure not found for this engagement.", 404)
    return payload, proc, engagement_id, None


@bp.route("/api/companies/<int:cid>/ai-audit/fieldwork/procedures/<int:pid>/status",
          methods=["POST", "OPTIONS"])
def ai_fieldwork_procedure_status(cid: int, pid: int):
    """Execution status: planned → in_progress → completed | waived.

    completed requires a result_summary and waived requires a reason —
    ISA 330 documentation discipline enforced at the door, not after.
    """
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        payload, proc, engagement_id, denied = _fieldwork_procedure_guard(cid, pid, body)
        if denied:
            return denied
        from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
        actor = _actor(payload)
        status = str(body.get("status") or "").strip().lower()
        if status not in FIELDWORK_PROC_STATUSES:
            return _json_err(f"Invalid status. Allowed: "
                             f"{list(FIELDWORK_PROC_STATUSES)}.", 400)
        result_summary = body.get("result_summary")
        notes = body.get("notes")
        if status == "completed" and not str(result_summary or "").strip():
            return _json_err("A result summary is required when marking a "
                             "procedure completed.", 400)
        if status == "waived" and not str(notes or result_summary or "").strip():
            return _json_err("A waiver reason (notes) is required when "
                             "waiving a procedure.", 400)
        updates = {}
        if result_summary is not None:
            updates["result_summary"] = str(result_summary)[:20000]
        with db_transaction() as (conn, cur):
            if updates:
                aar_data.update_audit_procedure(cid, pid, updates, actor, cur=cur)
            aar_data.set_audit_procedure_status(cid, pid, status, actor, cur=cur)
            after = aar_data.get_audit_procedure(cid, pid, cur=cur)
            _audit_aar(cid, actor, "ai_fieldwork_procedure_status", "audit_procedure",
                       pid, entity_ref=f"engagement={engagement_id}",
                       before={"status": proc.get("status")},
                       after={"status": status,
                              "result_summary_set": bool(updates)},
                       message=f"Fieldwork: procedure #{pid} → {status}", cur=cur)
        return _json_ok({"procedure": after})
    except Exception as e:
        current_app.logger.exception("ai_fieldwork_procedure_status failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/fieldwork/procedures/<int:pid>/workpaper",
          methods=["POST", "OPTIONS"])
def ai_fieldwork_procedure_workpaper(cid: int, pid: int):
    """Draft workpaper for a procedure in the EXISTING
    engagement_working_papers module, linked via
    audit_procedures.linked_working_paper_id. Idempotent: retrying returns
    200 already_created instead of duplicating the paper."""
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        payload, proc, engagement_id, denied = _fieldwork_procedure_guard(cid, pid, body)
        if denied:
            return denied
        from BackEnd.Services.db_service import db_service
        from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
        actor = _actor(payload)
        if proc.get("linked_working_paper_id"):
            return _json_ok({"workpaper_id": proc.get("linked_working_paper_id"),
                             "already_created": True}, 200)
        paper_name = (f"[DRAFT] Procedure #{pid}: "
                      f"{(proc.get('description') or 'Audit procedure')[:70]}")
        notes = "\n".join([
            "=== Fieldwork — draft workpaper (pending auditor review) ===",
            f"Procedure: #{pid}   Type: {proc.get('procedure_type')}   "
            f"Assertion: {proc.get('assertion')}",
            f"Status: {proc.get('status')}   "
            f"Linked risk: {proc.get('risk_id') or '-'}",
            f"Sample: {proc.get('sample_size') or '-'} "
            f"({proc.get('sample_method') or 'no sample attached'})",
            "",
            "Objective:",
            str(proc.get("description") or ""),
            "",
            "Result summary: "
            f"{proc.get('result_summary') or '[to be recorded on completion]'}",
            "",
            str(body.get("notes") or "Preparer notes: [pending]"),
            "",
            "Reviewer comments: [pending]",
        ])
        with db_transaction() as (conn, cur):
            wp_id = db_service.create_engagement_working_paper(
                cur, cid,
                engagement_id=engagement_id,
                created_by_user_id=actor,
                paper_name=paper_name,
                paper_section=_wp_section_for_procedure(proc),
                paper_type="working_paper",
                status="not_started",
                preparer_user_id=actor,
                notes=notes[:20000],
            )
            aar_data.update_audit_procedure(cid, pid,
                                            {"linked_working_paper_id": wp_id},
                                            actor, cur=cur)
            _audit_aar(cid, actor, "ai_fieldwork_procedure_workpaper",
                       "audit_procedure", pid,
                       entity_ref=f"engagement={engagement_id},wp={wp_id}",
                       after={"workpaper_id": wp_id},
                       message=f"Draft workpaper generated for procedure #{pid}",
                       cur=cur)
        return _json_ok({"workpaper_id": wp_id}, 201)
    except Exception as e:
        current_app.logger.exception("ai_fieldwork_procedure_workpaper failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/fieldwork/procedures/<int:pid>/attach-sample",
          methods=["POST", "OPTIONS"])
def ai_fieldwork_procedure_attach_sample(cid: int, pid: int):
    """Copy an AI sampling run's design onto the procedure
    (audit_procedures.sample_size / sample_method — ISA 330 / 530).
    Re-attaching overwrites, so re-running a bigger sample just works."""
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        payload, proc, engagement_id, denied = _fieldwork_procedure_guard(cid, pid, body)
        if denied:
            return denied
        try:
            sample_id = int(body.get("sample_id"))
        except (TypeError, ValueError):
            return _json_err("A numeric sample_id is required.", 400)
        from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
        actor = _actor(payload)
        sample = ai_data.get_sample(cid, sample_id)
        if not sample or int(sample.get("engagement_id") or 0) != engagement_id:
            return _json_err("Sample set not found for this engagement.", 404)
        size = sample.get("sample_size")
        method = sample.get("selection_method")
        if size in (None, "") and method in (None, ""):
            return _json_err("That sample set has no sample size or selection "
                             "method to attach.", 400)
        with db_transaction() as (conn, cur):
            aar_data.update_audit_procedure(cid, pid, {
                "sample_size": size, "sample_method": method,
            }, actor, cur=cur)
            after = aar_data.get_audit_procedure(cid, pid, cur=cur)
            _audit_aar(cid, actor, "ai_fieldwork_attach_sample", "audit_procedure",
                       pid, entity_ref=f"engagement={engagement_id},sample={sample_id}",
                       before={"sample_size": proc.get("sample_size"),
                               "sample_method": proc.get("sample_method")},
                       after={"sample_size": size, "sample_method": method},
                       message=f"AI sample set #{sample_id} attached to procedure #{pid}",
                       cur=cur)
        return _json_ok({"procedure": after})
    except Exception as e:
        current_app.logger.exception("ai_fieldwork_procedure_attach_sample failed")
        return _json_err(str(e), 500)


@bp.route("/api/companies/<int:cid>/ai-audit/fieldwork/advance-stage",
          methods=["POST", "OPTIONS"])
def ai_fieldwork_advance_stage(cid: int):
    """Stage gate: fieldwork → evidence_review (ISA 330 / 500 sign-off).

    Validates the gate and returns the outstanding pieces as data so the UI
    can show exactly what is left; nothing is half-advanced. Re-running a
    cleared gate is idempotent (200 already_advanced).
    """
    if request.method == "OPTIONS":
        return _options()
    try:
        body = _body_json()
        engagement_id = int(body.get("engagement_id") or _query_int("engagement_id"))
        payload, member, eng, denied = _guard(cid, engagement_id, manage=True)
        if denied:
            return denied
        from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data
        actor = _actor(payload)
        state = _fieldwork_state_for(cid, engagement_id)
        stage = str(state.get("workflow_stage") or "").strip().lower()
        if stage == "evidence_review":
            return _json_ok({"ready": True, "already_advanced": True,
                             "workflow_stage": "evidence_review"}, 200)
        if stage != "fieldwork":
            return _json_err(f"Engagement is at workflow_stage "
                             f"'{stage or 'none'}' — the fieldwork gate only "
                             "advances from 'fieldwork' (clear the planning "
                             "gate first).", 409)
        gate = state.get("gate") or {}
        if not gate.get("ready"):
            return _json_ok({"ready": False,
                             "missing": gate.get("missing") or [],
                             "workflow_stage": stage}, 200)
        aar_data.set_engagement_workflow_stage(cid, engagement_id,
                                               "evidence_review", actor)
        _audit_aar(cid, actor, "ai_fieldwork_stage_advanced", ENTITY, None,
                   entity_ref=f"engagement={engagement_id}",
                   before={"workflow_stage": stage},
                   after={"workflow_stage": "evidence_review"},
                   message="Fieldwork gate cleared — engagement advanced to "
                           "evidence review")
        return _json_ok({"ready": True, "workflow_stage": "evidence_review",
                         "procedures": state.get("procedures", {}).get("counts")},
                        200)
    except Exception as e:
        current_app.logger.exception("ai_fieldwork_advance_stage failed")
        return _json_err(str(e), 500)
