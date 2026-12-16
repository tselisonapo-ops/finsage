"""Assemble the drafting context from the data the system already holds.

Reads (all in the FIRM schema company_<cid>, matching the AAR conventions):
    engagements, customers, public.users (team names),
    audit_materiality (approved), audit_risk_register, audit_procedures,
    audit_findings, audit_adjustments, audit_conclusions,
    audit_ai_findings (accepted analytics findings)

Every read is guarded: a missing table or empty dataset degrades to a default
value, so documents can always be generated from partial data - the document
itself says what is missing instead of crashing.

The resulting ctx dict feeds isa_wording.py directly:
    {
      "engagement": {...}, "materiality": {...}, "risks": [...],
      "procedures": [...], "findings": [...], "adjustments": [...],
      "misstatements": {...}, "conclusion": {...}, "ai_findings": [...],
    }
"""
from __future__ import annotations


def _sch(db_service, cid: int) -> str:
    try:
        return db_service.company_schema(cid)
    except Exception:
        return f"company_{int(cid)}"


def _rows(cur, sql, params=()):
    cur.execute(sql, params)
    got = cur.fetchall()
    if got and isinstance(got[0], dict):
        return got
    if got:
        return [dict(zip([d[0] for d in cur.description], r)) for r in got]
    return []


def _num(v):
    try:
        if v in (None, ""):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _detect_framework(text) -> str | None:
    t = (text or "").lower()
    if "ifrs" in t:
        return "International Financial Reporting Standards (IFRS)"
    if "ipsas" in t:
        return "International Public Sector Accounting Standards (IPSAS)"
    if "gaap" in t:
        return "Generally Accepted Accounting Principles (GAAP)"
    if "sme" in t and "ifrs" in t:
        return "IFRS for Small and Medium-sized Entities"
    return None


def _team_names(cur, sch, engagement) -> dict:
    names = {}
    for key, col in (("manager", "manager_user_id"), ("partner", "partner_user_id")):
        uid = engagement.get(col)
        if not uid:
            names[key] = None
            continue
        try:
            rows = _rows(cur, "SELECT first_name, last_name FROM public.users WHERE id=%s", (uid,))
            if rows:
                names[key] = " ".join(x for x in (rows[0].get("first_name"), rows[0].get("last_name")) if x) or None
            else:
                names[key] = None
        except Exception:
            names[key] = None
    return names


def build_context(db_service, cid: int, engagement_id: int) -> dict:
    """Build the full drafting context for one engagement. Never raises."""
    ctx: dict = {"engagement": {}, "materiality": {}, "risks": [], "procedures": [],
                 "findings": [], "adjustments": [], "ai_findings": [],
                 "misstatements": {}, "conclusion": {}}
    sch = _sch(db_service, cid)
    with db_service._conn_cursor() as (conn, cur):
        # ── engagement + client ──
        try:
            rows = _rows(cur, f"""
                SELECT e.*, c.name AS customer_name, c.email AS customer_email
                FROM {sch}.engagements e
                LEFT JOIN {sch}.customers c ON c.id = e.customer_id
                WHERE e.id = %s AND e.company_id = %s
            """, (engagement_id, cid))
            if rows:
                e = rows[0]
                team = _team_names(cur, sch, e)
                ctx["engagement"] = {
                    "id": e.get("id"),
                    "code": e.get("engagement_code"),
                    "name": e.get("engagement_name"),
                    "engagement_type": e.get("engagement_type"),
                    "status": e.get("status"),
                    "workflow_stage": e.get("workflow_stage"),
                    "client_name": e.get("customer_name"),
                    "client_address": None,
                    "period_start": e.get("start_date"),
                    "period_end": e.get("end_date") or e.get("fiscal_year_end"),
                    "fiscal_year": e.get("fiscal_year_end"),
                    "scope_summary": e.get("scope_summary"),
                    "team": team,
                    "framework": (_detect_framework(e.get("scope_summary"))
                                  or _detect_framework(e.get("description"))),
                }
        except Exception:
            pass

        # ── materiality (approved preferred, else latest draft) ──
        try:
            rows = _rows(cur, f"""
                SELECT * FROM {sch}.audit_materiality
                WHERE engagement_id = %s AND COALESCE(is_active, TRUE) = TRUE
                ORDER BY (status = 'approved') DESC, id DESC LIMIT 1
            """, (engagement_id,))
            if rows:
                m = rows[0]
                ctx["materiality"] = {
                    "overall": _num(m.get("overall_amount") or m.get("materiality_amount") or m.get("overall")),
                    "performance": _num(m.get("performance_amount") or m.get("performance")),
                    "clearly_trivial": _num(m.get("clearly_trivial_amount") or m.get("clearly_trivial")),
                    "basis": m.get("basis") or m.get("benchmark"),
                    "status": m.get("status"),
                }
        except Exception:
            pass

        # ── risks ──
        try:
            rows = _rows(cur, f"""
                SELECT * FROM {sch}.audit_risk_register
                WHERE engagement_id = %s AND COALESCE(is_active, TRUE) = TRUE
                ORDER BY id
            """, (engagement_id,))
            for i, r in enumerate(rows, start=1):
                ctx["risks"].append({
                    "ref": r.get("risk_ref") or f"R-{i:02d}",
                    "area": r.get("area"),
                    "description": r.get("description"),
                    "rating": r.get("rating"),
                    "response": r.get("response"),
                    "status": r.get("status"),
                })
        except Exception:
            pass

        # ── procedures (with their risk ref) ──
        try:
            rows = _rows(cur, f"""
                SELECT p.*, rr.area AS risk_area
                FROM {sch}.audit_procedures p
                LEFT JOIN {sch}.audit_risk_register rr ON rr.id = p.risk_id
                WHERE p.engagement_id = %s AND COALESCE(p.is_active, TRUE) = TRUE
                ORDER BY p.id
            """, (engagement_id,))
            for i, p in enumerate(rows, start=1):
                ctx["procedures"].append({
                    "id": p.get("id"),
                    "ref": f"P-{i:02d}",
                    "risk_ref": p.get("risk_area") or "-",
                    "description": p.get("description"),
                    "procedure_type": p.get("procedure_type"),
                    "assertion": p.get("assertion"),
                    "sample_size": p.get("sample_size"),
                    "sample_method": p.get("sample_method"),
                    "result_summary": p.get("result_summary"),
                    "status": p.get("status"),
                })
        except Exception:
            pass

        # ── AAR findings ──
        try:
            rows = _rows(cur, f"""
                SELECT * FROM {sch}.audit_findings
                WHERE engagement_id = %s AND COALESCE(is_active, TRUE) = TRUE
                ORDER BY id
            """, (engagement_id,))
            for i, f in enumerate(rows, start=1):
                ctx["findings"].append({
                    "id": f.get("id"),
                    "ref": f"F-{i:02d}",
                    "title": f.get("title") or (f.get("description") or "")[:80],
                    "description": f.get("description"),
                    "criteria": f.get("criteria"),
                    "cause": f.get("cause"),
                    "effect": f.get("effect"),
                    "recommendation": f.get("recommendation"),
                    "severity": f.get("severity"),
                    "status": f.get("status"),
                    "source": "audit fieldwork",
                })
        except Exception:
            pass

        # ── accepted AI findings (analytics layer) ──
        try:
            rows = _rows(cur, f"""
                SELECT finding_ref, title, description, risk_category, risk_rating,
                       review_status
                FROM {sch}.audit_ai_findings
                WHERE engagement_id = %s AND review_status IN ('accepted','concluded')
                ORDER BY id
            """, (engagement_id,))
            for r in rows:
                ctx["ai_findings"].append({
                    "ref": r.get("finding_ref"),
                    "title": r.get("title"),
                    "description": r.get("description"),
                    "risk_category": r.get("risk_category"),
                    "risk_rating": r.get("risk_rating"),
                    "review_status": r.get("review_status"),
                })
        except Exception:
            pass

        # ── adjustments -> misstatement schedule (ISA 450) ──
        try:
            rows = _rows(cur, f"""
                SELECT * FROM {sch}.audit_adjustments
                WHERE engagement_id = %s AND COALESCE(is_active, TRUE) = TRUE
                ORDER BY id
            """, (engagement_id,))
            items, uncorrected = [], 0.0
            for i, a in enumerate(rows, start=1):
                status = (a.get("status") or "proposed").lower()
                debit = _num(a.get("debit")) or 0.0
                credit = _num(a.get("credit")) or 0.0
                amount = abs(debit - credit) or debit or credit
                desc = (f"{a.get('account_code') or ''} {a.get('account_name') or ''}".strip()
                        or a.get("rationale") or "audit adjustment")
                if status not in ("posted", "adjusted", "accepted"):
                    uncorrected += amount
                items.append({
                    "id": a.get("id"),
                    "ref": f"A-{i:02d}",
                    "description": desc,
                    "amount": amount,
                    "adjustment_status": "adjusted" if status in ("posted", "adjusted", "accepted") else "unadjusted",
                    "severity": "-",
                    "rationale": a.get("rationale"),
                    "status": status,
                })
            ctx["adjustments"] = items
            ctx["misstatements"] = {"items": items, "uncorrected_total": uncorrected}
        except Exception:
            ctx["misstatements"] = {"items": [], "uncorrected_total": 0.0}

        # ── conclusion (one per engagement) ──
        try:
            rows = _rows(cur, f"""
                SELECT * FROM {sch}.audit_conclusions
                WHERE engagement_id = %s AND COALESCE(is_active, TRUE) = TRUE
                ORDER BY id DESC LIMIT 1
            """, (engagement_id,))
            if rows:
                c = rows[0]
                ctx["conclusion"] = {
                    "going_concern": c.get("going_concern"),
                    "going_concern_basis": c.get("going_concern_notes") or c.get("going_concern_basis"),
                    "subsequent_events": c.get("subsequent_events"),
                    "misstatement_summary": c.get("misstatement_summary"),
                    "uncorrected_misstatements": c.get("uncorrected_misstatements"),
                    "evidence_sufficiency": c.get("evidence_sufficiency"),
                    "opinion_type": c.get("opinion_type"),
                    "opinion_basis": c.get("opinion_basis"),
                }
        except Exception:
            pass

    return ctx
