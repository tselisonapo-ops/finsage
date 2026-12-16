"""Drafting orchestrator: stage catalog, generation, storage, promotion.

Connects the three workflows at every documentation point:

    * generates a document for any stage from the engagement's own data
      (context_builder -> isa_wording) with industry-standard wording
    * stores every generation in audit_document_drafts (versioned drafts,
      content hash, source inputs) so nothing is silently overwritten
    * promotes an approved report draft into audit_reports (or a management
      letter into management_letters), after which the existing AAR
      authorise -> issue flow (signatures, immutable versions) takes over
    * registers issued reports as engagement deliverables so Workflow 1's
      deliverables register and final review see audit output
    * exposes the audit-deliverable summary used by final_deliverables_review
"""
from __future__ import annotations

import json
import hashlib
import re
from datetime import date

from BackEnd.Services.practitioner.report_drafting import isa_wording, opinion_engine
from BackEnd.Services.practitioner.report_drafting.context_builder import build_context

_DRAFTS_TABLE = "audit_document_drafts"

# ─────────────────────────────────────────────────────────────────────────────
# Stage catalog: every stage of the pipeline and the documents it drafts.
# per_object=True -> generated per procedure / finding (id required).
# ─────────────────────────────────────────────────────────────────────────────
STAGE_CATALOG = [
    {
        "stage": "acceptance",
        "label": "Acceptance & Setup",
        "isa": "ISA 210",
        "documents": [
            {"doc_type": "engagement_letter", "label": "Engagement letter",
             "per_object": False, "promotes_to": None},
        ],
    },
    {
        "stage": "planning",
        "label": "Planning",
        "isa": "ISA 300 / ISA 320",
        "documents": [
            {"doc_type": "audit_strategy_memo", "label": "Audit strategy & planning memorandum",
             "per_object": False, "promotes_to": None},
            {"doc_type": "materiality_memo", "label": "Materiality memorandum",
             "per_object": False, "promotes_to": None},
        ],
    },
    {
        "stage": "risk_assessment",
        "label": "Risk Assessment",
        "isa": "ISA 315 / ISA 330",
        "documents": [
            {"doc_type": "risk_assessment_memo", "label": "Risk assessment & response memorandum",
             "per_object": False, "promotes_to": None},
        ],
    },
    {
        "stage": "fieldwork",
        "label": "Fieldwork & Evidence",
        "isa": "ISA 330 / ISA 450",
        "documents": [
            {"doc_type": "procedure_working_paper", "label": "Procedure working paper",
             "per_object": "procedure", "promotes_to": None},
            {"doc_type": "finding_writeup", "label": "Finding write-up (5 elements)",
             "per_object": "finding", "promotes_to": None},
        ],
    },
    {
        "stage": "evaluation",
        "label": "Evaluation & Correction",
        "isa": "ISA 450",
        "documents": [
            {"doc_type": "misstatement_schedule", "label": "Summary of misstatements schedule",
             "per_object": False, "promotes_to": None},
        ],
    },
    {
        "stage": "completion",
        "label": "Completion",
        "isa": "ISA 330 / ISA 450 / ISA 570",
        "documents": [
            {"doc_type": "conclusion_memo", "label": "Completion & conclusion memorandum",
             "per_object": False, "promotes_to": None},
        ],
    },
    {
        "stage": "reporting",
        "label": "Reporting",
        "isa": "ISA 700 / 705 / 706 / 701 / ISA 265",
        "documents": [
            {"doc_type": "audit_report", "label": "Independent auditor's report",
             "per_object": False, "promotes_to": "audit_reports"},
            {"doc_type": "management_letter", "label": "Management letter",
             "per_object": False, "promotes_to": "management_letters"},
        ],
    },
]

_DRAFT_STATUSES = {"draft", "reviewed", "approved", "promoted", "superseded"}

# firm schemas whose drafts table has been ensured this process
_ENSURED: set = set()


# ─────────────────────────────────────────────────────────────────────────────
# schema
# ─────────────────────────────────────────────────────────────────────────────

_DRAFTS_DDL = """
CREATE TABLE IF NOT EXISTS {schema}.audit_document_drafts (
    id BIGSERIAL PRIMARY KEY,
    company_id BIGINT NOT NULL,
    engagement_id BIGINT NOT NULL,
    doc_type VARCHAR(64) NOT NULL,
    stage VARCHAR(32),
    title VARCHAR(255),
    opinion_type VARCHAR(24),
    content_json JSONB,
    content_hash VARCHAR(64),
    source_inputs JSONB,
    status VARCHAR(24) NOT NULL DEFAULT 'draft',
    promoted_object VARCHAR(64),
    promoted_object_id BIGINT,
    generated_by BIGINT,
    created_by BIGINT,
    updated_by BIGINT,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
"""


def ensure_drafting_schema(db_service, cid: int) -> dict:
    """Idempotent per-firm DDL for the drafting table (same pattern as aar_schema)."""
    global _ENSURED
    if cid in _ENSURED:
        return {"schema": db_service.company_schema(cid), "statements": 0, "cached": True}
    schema = db_service.company_schema(cid)
    ddl = _DRAFTS_DDL.replace("{schema}", schema)
    executed = 0
    for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
        try:
            db_service.execute_ddl(stmt)
            executed += 1
        except Exception:
            pass  # table may already exist in a compatible shape
    _ENSURED.add(cid)
    return {"schema": schema, "statements": executed}


# ─────────────────────────────────────────────────────────────────────────────
# generation
# ─────────────────────────────────────────────────────────────────────────────

_GENERATORS = {
    "engagement_letter": isa_wording.engagement_letter,
    "audit_strategy_memo": isa_wording.audit_strategy_memo,
    "materiality_memo": isa_wording.materiality_memo,
    "risk_assessment_memo": isa_wording.risk_assessment_memo,
    "procedure_working_paper": isa_wording.procedure_writeup,
    "finding_writeup": isa_wording.finding_writeup,
    "misstatement_schedule": isa_wording.misstatement_schedule,
    "conclusion_memo": isa_wording.conclusion_memo,
    "audit_report": isa_wording.audit_report,
    "management_letter": isa_wording.management_letter,
}


def _catalog_entry(doc_type: str) -> dict | None:
    for st in STAGE_CATALOG:
        for d in st["documents"]:
            if d["doc_type"] == doc_type:
                return {**d, "stage": st["stage"], "stage_label": st["label"], "isa": st["isa"]}
    return None


def _content_hash(content: dict) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()[:64]


def _opinion_ctx(ctx: dict, opinion_type: str | None, opinion_basis: str | None = None) -> dict:
    """Fill ctx['opinion'] from the opinion engine (or a user override)."""
    rec = opinion_engine.recommend_opinion(ctx)
    chosen = (opinion_type or "").strip().lower()
    if chosen in ("unqualified", "clean"):
        chosen = "unmodified"
    if chosen and chosen in opinion_engine.OPINION_TYPES and chosen != rec["opinion_type"]:
        rec = dict(rec)
        rec["opinion_type"] = chosen
        rec["opinion_label"] = opinion_engine.OPINION_TYPES[chosen]["label"]
        rec["override"] = True
        if opinion_basis:
            rec["basis_paragraphs"] = [opinion_basis]
    ctx = dict(ctx)
    ctx["opinion"] = {
        "type": rec["opinion_type"],
        "basis": rec["opinion_label"] + " — " + (opinion_engine.OPINION_TYPES[rec["opinion_type"]]["isa"]),
        "basis_paragraphs": rec.get("basis_paragraphs") or [],
        "kam": ctx.get("kam") or [],
        "going_concern_note": rec.get("going_concern_note"),
        "recommendation_inputs": rec.get("inputs"),
        "rationale": rec.get("rationale"),
    }
    ctx["_opinion_recommendation"] = rec
    return ctx


def _filter_per_object(ctx: dict, doc_type: str, object_id: int | None) -> dict:
    """For per-object docs, pick the single procedure/finding by id."""
    if object_id is None:
        return ctx
    ctx = dict(ctx)
    if doc_type == "procedure_working_paper":
        ctx["procedure"] = next((p for p in ctx.get("procedures") or [] if p.get("id") == object_id), {})
    elif doc_type == "finding_writeup":
        f = next((x for x in ctx.get("findings") or [] if x.get("id") == object_id), None)
        if f is None:
            f = next((x for x in ctx.get("ai_findings") or [] if x.get("id") == object_id), {})
        ctx["finding"] = f or {}
    return ctx


def generate_document(db_service, cid: int, engagement_id: int, doc_type: str, actor: int,
                      *, opinion_type: str | None = None, opinion_basis: str | None = None,
                      object_id: int | None = None, extra_ctx: dict | None = None) -> dict:
    """Generate a document, store it as a draft row, write the audit trail.

    Returns {draft_id, doc, opinion_recommendation}.
    """
    gen = _GENERATORS.get(doc_type)
    if not gen:
        raise ValueError(f"Unknown doc_type '{doc_type}'.")
    entry = _catalog_entry(doc_type)

    try:
        ensure_drafting_schema(db_service, cid)
    except Exception:
        pass  # a broken DDL must not block generation; the store path errors visibly

    ctx = build_context(db_service, cid, engagement_id)
    if extra_ctx:
        for k, v in extra_ctx.items():
            if v is not None:
                ctx[k] = v
    ctx = _filter_per_object(ctx, doc_type, object_id)
    if doc_type in ("audit_report", "conclusion_memo"):
        ctx = _opinion_ctx(ctx, opinion_type, opinion_basis)

    doc = gen(ctx)
    doc["doc_type"] = doc_type
    if entry:
        doc["stage"] = entry["stage"]

    title = doc.get("title") or doc_type
    plain = isa_wording.render_plain(doc)
    h = _content_hash(doc)

    # Supersede any prior active draft of the same type/object.
    schema = db_service.company_schema(cid)
    with db_service._conn_cursor() as (conn, cur):
        try:
            cur.execute(
                f"UPDATE {schema}.audit_document_drafts SET status='superseded', updated_by=%s, "
                f"updated_at=NOW() WHERE company_id=%s AND engagement_id=%s AND doc_type=%s "
                f"AND status IN ('draft','reviewed','approved') AND (%s IS NULL OR promoted_object_id=%s)",
                (actor, cid, engagement_id, doc_type, object_id, object_id),
            )
        except Exception:
            pass

        cur.execute(
            f"""INSERT INTO {schema}.audit_document_drafts
                (company_id, engagement_id, doc_type, stage, title, opinion_type,
                 content_json, content_hash, source_inputs, status, promoted_object_id,
                 generated_by, created_by, updated_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'draft',%s,%s,%s,%s)
                RETURNING id""",
            (cid, engagement_id, doc_type, (entry or {}).get("stage"), title[:255],
             (doc.get("meta") or {}).get("Opinion") and ((doc.get("meta") or {}).get("Opinion") or "").lower() or None,
             json.dumps(doc, default=str), h,
             json.dumps({
                 "materiality": ctx.get("materiality") or {},
                 "misstatement_total": (ctx.get("misstatements") or {}).get("uncorrected_total"),
                 "risk_count": len(ctx.get("risks") or []),
                 "procedure_count": len(ctx.get("procedures") or []),
                 "finding_count": len(ctx.get("findings") or []),
                 "adjustment_count": len(ctx.get("adjustments") or []),
                 "opinion_recommendation": (ctx.get("_opinion_recommendation") or {}).get("opinion_type"),
             }, default=str),
             object_id, actor, actor, actor,
         )
        )
        row = cur.fetchone()
        draft_id = row["id"] if isinstance(row, dict) else row[0]

        _trail(cur, cid, actor, "drafting_generate", _DRAFTS_TABLE, draft_id,
               entity_ref=f"engagement={engagement_id},doc={doc_type}",
               after={"doc_type": doc_type, "title": title, "content_hash": h,
                      "opinion": (doc.get("meta") or {}).get("Opinion")},
               message=f"Generated {doc_type} draft from engagement data")

    return {"draft_id": draft_id, "doc": doc, "plain_text": plain,
            "opinion_recommendation": ctx.get("_opinion_recommendation")}


def _trail(cur, cid, actor, action, entity, entity_id, *, entity_ref="", before=None, after=None, message=""):
    """Audit-trail write (tolerant: the trail never blocks generation)."""
    try:
        from BackEnd.Services.practitioner.audit_assurance.aar_common import _audit_aar
        _audit_aar(cid, actor, action, entity, entity_id,
                   entity_ref=entity_ref, before=before, after=after,
                   message=message, cur=cur)
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# draft management
# ─────────────────────────────────────────────────────────────────────────────


def list_drafts(db_service, cid: int, engagement_id: int | None = None, limit: int = 100) -> list[dict]:
    schema = db_service.company_schema(cid)
    where = "company_id = %s" + (" AND engagement_id = %s" if engagement_id else "")
    params = [cid] + ([engagement_id] if engagement_id else [])
    with db_service._conn_cursor() as (conn, cur):
        cur.execute(
            f"SELECT id, engagement_id, doc_type, stage, title, opinion_type, status, "
            f"content_hash, promoted_object, promoted_object_id, generated_by, created_at, updated_at "
            f"FROM {schema}.audit_document_drafts WHERE {where} "
            f"AND COALESCE(is_active, TRUE) = TRUE ORDER BY updated_at DESC LIMIT %s",
            params + [limit],
        )
        rows = cur.fetchall()
    return [dict(r) for r in rows]


def get_draft(db_service, cid: int, draft_id: int) -> dict | None:
    schema = db_service.company_schema(cid)
    with db_service._conn_cursor() as (conn, cur):
        cur.execute(
            f"SELECT * FROM {schema}.audit_document_drafts WHERE id=%s AND company_id=%s",
            (draft_id, cid),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def set_draft_status(db_service, cid: int, draft_id: int, status: str, actor: int) -> bool:
    if status not in _DRAFT_STATUSES:
        raise ValueError(f"Invalid draft status '{status}'. Allowed: {sorted(_DRAFT_STATUSES)}")
    schema = db_service.company_schema(cid)
    with db_service._conn_cursor() as (conn, cur):
        cur.execute(
            f"UPDATE {schema}.audit_document_drafts SET status=%s, updated_by=%s, updated_at=NOW() "
            f"WHERE id=%s AND company_id=%s RETURNING id",
            (status, actor, draft_id, cid),
        )
        row = cur.fetchone()
        if not row:
            return False
        _trail(cur, cid, actor, "drafting_status", _DRAFTS_TABLE, draft_id,
               entity_ref=f"draft={draft_id}", after={"status": status},
               message=f"Draft {draft_id} -> {status}")
    return True


def promote_draft(db_service, cid: int, draft_id: int, actor: int) -> dict:
    """Promote an approved draft into its formal AAR object (report/letter).

    audit_report -> audit_reports row (status='draft'), management_letter ->
    management_letters row. The existing authorise/issue flow then governs
    signatures and immutable issuance.
    """
    draft = get_draft(db_service, cid, draft_id)
    if not draft:
        raise LookupError("Draft not found.")
    if draft.get("status") != "approved":
        raise ValueError("Only approved drafts can be promoted.")
    doc = draft.get("content_json")
    if isinstance(doc, str):
        doc = json.loads(doc)
    engagement_id = draft["engagement_id"]
    doc_type = draft["doc_type"]
    entry = _catalog_entry(doc_type)
    target = entry.get("promotes_to") if entry else None
    if not target:
        raise ValueError(f"Document type '{doc_type}' has no formal object to promote into.")

    from BackEnd.Services.practitioner.audit_assurance.aar_data_service import aar_data

    schema = db_service.company_schema(cid)
    with db_service._conn_cursor() as (conn, cur):
        if target == "audit_reports":
            meta = doc.get("meta") or {}
            new_id = aar_data.create_audit_report(cid, engagement_id, {
                "report_type": "audit_report",
                "framework": meta.get("Framework") or "IFRS",
                "opinion_type": (meta.get("Opinion") or "unmodified").lower(),
                "content_json": json.dumps(doc, default=str),
                "status": "draft",
                "jurisdiction": None,
            }, actor, cur=cur)
        elif target == "management_letters":
            new_id = aar_data.create_management_letter(cid, engagement_id, {
                "letter_type": "management_letter",
                "content_json": json.dumps(doc, default=str),
                "status": "draft",
                "recipient": "Those charged with governance",
            }, actor, cur=cur)
        else:
            raise ValueError(f"Unsupported promotion target '{target}'.")
        cur.execute(
            f"UPDATE {schema}.audit_document_drafts SET status='promoted', promoted_object=%s, "
            f"promoted_object_id=%s, updated_by=%s, updated_at=NOW() WHERE id=%s AND company_id=%s",
            (target, new_id, actor, draft_id, cid),
        )
        _trail(cur, cid, actor, "drafting_promote", _DRAFTS_TABLE, draft_id,
               entity_ref=f"engagement={engagement_id},{target}={new_id}",
               after={"target": target, "target_id": new_id},
               message=f"Draft {draft_id} promoted to {target} {new_id}")
    return {"target": target, "target_id": new_id, "draft_id": draft_id}


# ─────────────────────────────────────────────────────────────────────────────
# Workflow 1 integration: deliverables register + final review
# ─────────────────────────────────────────────────────────────────────────────

_AUDIT_DELIVERABLE_LABEL = {
    "audit_report": "Audit report",
    "management_letter": "Management letter",
}


def register_report_deliverable(db_service, cid: int, engagement_id: int, actor: int, *,
                                deliverable_name: str, deliverable_type: str,
                                notes: str = "", source_table: str = "", source_id: int | None = None,
                                cur=None) -> int | None:
    """Create the engagement_deliverables row for an issued audit document.

    Called by the patched issue route (audit_report_routes / management_letter
    routes) inside the issue transaction. Idempotent per (name, engagement).
    """
    schema = db_service.company_schema(cid)
    if cur is None:
        # Standalone path for direct API use; the issue route always passes its
        # own transaction cursor so this branch is not hit in production flow.
        with db_service._conn_cursor() as (conn, cur2):
            return register_report_deliverable(
                db_service, cid, engagement_id, actor,
                deliverable_name=deliverable_name, deliverable_type=deliverable_type,
                notes=notes, source_table=source_table, source_id=source_id, cur=cur2,
            )
    try:
        cur.execute(
            f"SELECT id FROM {schema}.engagement_deliverables "
            f"WHERE company_id=%s AND engagement_id=%s AND deliverable_name=%s "
            f"AND COALESCE(is_active, TRUE)=TRUE LIMIT 1",
            (cid, engagement_id, deliverable_name),
        )
        row = cur.fetchone()
        if row:
            return row["id"] if isinstance(row, dict) else row[0]
        deliverable_id = db_service.create_engagement_deliverable(
            cur, cid,
            engagement_id=engagement_id,
            deliverable_name=deliverable_name,
            deliverable_code=None,
            deliverable_type=deliverable_type or "audit_output",
            requested_from="audit",
            status="completed",
            priority="high",
            notes=notes or f"Audit deliverable issued from {source_table}#{source_id} "
                           f"via Report Drafting; review trail in audit_trail.",
            created_by_user_id=actor,
        )
        _trail(cur, cid, actor, "audit_deliverable_registered", "engagement_deliverables",
               deliverable_id,
               entity_ref=f"engagement={engagement_id},source={source_table}#{source_id}",
               after={"deliverable_name": deliverable_name, "source": f"{source_table}#{source_id}"},
               message=f"Issued audit document registered as deliverable: {deliverable_name}")
        return deliverable_id
    except Exception:
        # Never let deliverable registration break the issue flow's outer
        # transaction semantics for the caller to decide.
        raise


def audit_deliverables_summary(db_service, cid: int, engagement_id: int | None = None,
                               engagement_ids: list[int] | None = None) -> dict:
    """Audit-side deliverables view for final_deliverables_review enrichment.

    Returns counts and issued objects for the engagement(s): audit reports,
    management letters, financial reports, approved drafts and opinion
    readiness. All reads are guarded - a missing table yields an empty result.
    """
    schema = db_service.company_schema(cid)
    if not engagement_ids and engagement_id:
        engagement_ids = [engagement_id]
    out = {"items": [], "counts": {"audit_reports_issued": 0, "management_letters_issued": 0,
                                   "financial_reports_issued": 0, "approved_drafts": 0,
                                   "open_findings": 0, "unposted_adjustments": 0},
           "ready_for_signoff": False}
    if not engagement_ids:
        return out
    ph = ",".join(["%s"] * len(engagement_ids))
    items = []
    try:
        with db_service._conn_cursor() as (conn, cur):
            cur.execute(
                f"SELECT id, engagement_id, report_type, opinion_type, status, updated_at "
                f"FROM {schema}.audit_reports WHERE company_id=%s "
                f"AND engagement_id IN ({ph}) AND COALESCE(is_active, TRUE)=TRUE ORDER BY id DESC",
                [cid] + engagement_ids,
            )
            for r in cur.fetchall():
                d = dict(r)
                issued = (d.get("status") or "").lower() == "issued"
                items.append({"object": "audit_report", "id": d.get("id"),
                              "engagement_id": d.get("engagement_id"),
                              "label": f"Audit report ({(d.get('opinion_type') or '?').upper()} opinion)",
                              "status": d.get("status"), "updated_at": d.get("updated_at")})
                if issued:
                    out["counts"]["audit_reports_issued"] += 1
            cur.execute(
                f"SELECT id, engagement_id, status, updated_at FROM {schema}.management_letters "
                f"WHERE company_id=%s AND engagement_id IN ({ph}) AND COALESCE(is_active, TRUE)=TRUE",
                [cid] + engagement_ids,
            )
            for r in cur.fetchall():
                d = dict(r)
                items.append({"object": "management_letter", "id": d.get("id"),
                              "engagement_id": d.get("engagement_id"),
                              "label": "Management letter", "status": d.get("status"),
                              "updated_at": d.get("updated_at")})
                if (d.get("status") or "").lower() == "issued":
                    out["counts"]["management_letters_issued"] += 1
            cur.execute(
                f"SELECT id, engagement_id, status, updated_at FROM {schema}.financial_reports "
                f"WHERE company_id=%s AND engagement_id IN ({ph}) AND COALESCE(is_active, TRUE)=TRUE",
                [cid] + engagement_ids,
            )
            for r in cur.fetchall():
                d = dict(r)
                items.append({"object": "financial_report", "id": d.get("id"),
                              "engagement_id": d.get("engagement_id"),
                              "label": "Financial report", "status": d.get("status"),
                              "updated_at": d.get("updated_at")})
                if (d.get("status") or "").lower() == "issued":
                    out["counts"]["financial_reports_issued"] += 1
            cur.execute(
                f"SELECT COUNT(*) AS n FROM {schema}.audit_document_drafts "
                f"WHERE company_id=%s AND engagement_id IN ({ph}) AND status='approved'",
                [cid] + engagement_ids,
            )
            row = cur.fetchone()
            out["counts"]["approved_drafts"] = (row.get("n") if isinstance(row, dict) else row[0]) or 0
            cur.execute(
                f"SELECT COUNT(*) AS n FROM {schema}.audit_findings "
                f"WHERE company_id=%s AND engagement_id IN ({ph}) "
                f"AND status IN ('open','in_progress')",
                [cid] + engagement_ids,
            )
            row = cur.fetchone()
            out["counts"]["open_findings"] = (row.get("n") if isinstance(row, dict) else row[0]) or 0
            cur.execute(
                f"SELECT COUNT(*) AS n FROM {schema}.audit_adjustments "
                f"WHERE company_id=%s AND engagement_id IN ({ph}) "
                f"AND status NOT IN ('posted')",
                [cid] + engagement_ids,
            )
            row = cur.fetchone()
            out["counts"]["unposted_adjustments"] = (row.get("n") if isinstance(row, dict) else row[0]) or 0
    except Exception:
        pass
    out["items"] = items
    out["ready_for_signoff"] = (
        out["counts"]["open_findings"] == 0
        and out["counts"]["unposted_adjustments"] == 0
        and out["counts"]["audit_reports_issued"] > 0
    )
    return out
