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
