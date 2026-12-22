"""FinSage AI Audit Intelligence — re-parse + refresh uploaded documents.

Server-side equivalent of clicking "Re-parse" on every document of an
engagement: reads each stored file, re-parses it with the PATCHED parsers
(the same path the POST /documents/<id>/reparse endpoint uses) and updates the
stored parse_status / parsed_summary / data_json / parsed_text.

After refreshing, re-assemble the snapshot and execute a fresh analysis run so
the findings regenerate from the corrected parse (--rerun does both).

Usage A (inside the Flask app context — flask shell / a management command):
    from BackEnd.Services.practitioner.audit_intelligence.refresh_documents import (
        refresh_engagement_documents)
    report = refresh_engagement_documents(company_id=8, engagement_id=23, actor=8)
    # dry run first (no writes):
    refresh_engagement_documents(8, 23, actor=8, dry_run=True)

Usage B (CLI, needs the app factory on the path):
    python BackEnd/Services/practitioner/audit_intelligence/refresh_documents.py \
        --company-id 8 --engagement-id 23 --actor 8 [--dry-run] [--rerun]
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def _brief(result: dict) -> dict:
    """Compact fingerprint of a parse result for before/after comparison."""
    dj = result.get("data_json") or {}
    sched = {}
    for role, chunks in (dj.get("schedules") or {}).items():
        for ch in chunks or []:
            s = ch.get("schedule") or {}
            sched[f"{ch.get('sheet')}"] = {
                "rows": s.get("row_count"),
                "status": s.get("parse_status"),
                "totals": len(s.get("totals") or {}),
                "summary": len(s.get("summary") or {}),
                "notes": len(s.get("notes") or []),
                "sections": len(s.get("sections") or []),
            }
    return {"parse_status": result.get("parse_status"),
            "trial_balance_rows": len(dj.get("trial_balance") or []),
            "journals": len(dj.get("journals") or []),
            "statements": sorted((dj.get("draft_statements") or {}).keys()),
            "schedules": sched}


def refresh_engagement_documents(company_id: int, engagement_id: int, actor: int,
                                 dry_run: bool = False, rerun: bool = False) -> dict:
    from BackEnd.Services.db_service import db_service
    from BackEnd.Services.practitioner.audit_assurance.aar_common import _schema
    from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
    from BackEnd.Services.practitioner.audit_intelligence.ai_parse_rescue import (
        parse_document_with_rescue)
    from BackEnd.Services.practitioner.audit_intelligence import ingestion_extensions

    ingestion_extensions.install()            # idempotent; ensures v2 readers

    docs = ai_data.list_documents(company_id, engagement_id) or []
    out = {"company_id": company_id, "engagement_id": engagement_id,
           "dry_run": dry_run, "documents": [], "updated": 0, "skipped": 0}
    for doc in docs:
        path = doc.get("file_path") or ""
        entry = {"document_id": doc.get("id"), "file_name": doc.get("file_name"),
                 "category": doc.get("category")}
        if not path or not os.path.exists(path):
            entry["skipped"] = f"stored file unavailable: {path}"
            out["documents"].append(entry)
            out["skipped"] += 1
            continue
        with open(path, "rb") as fh:
            data = fh.read()
        before = _brief(doc if doc.get("parse_status") else {})
        before_doc = {"parse_status": doc.get("parse_status"),
                      "parsed_summary": doc.get("parsed_summary") or {},
                      "data_json": doc.get("data_json") or {},
                      "parsed_format": doc.get("parsed_format")}
        result = parse_document_with_rescue(doc.get("file_name"), data)
        entry["before"] = _brief(before_doc)
        entry["after"] = _brief(result)
        if not dry_run:
            ai_data.update_document(company_id, doc["id"], {
                "parse_status": result.get("parse_status") or "pending",
                "parsed_summary": result.get("parsed_summary") or {},
                "data_json": result.get("data_json"),
                "parsed_text": result.get("parsed_text"),
                "parsed_format": result.get("parsed_format"),
            }, actor)
            out["updated"] += 1
        else:
            out["skipped"] += 1
        out["documents"].append(entry)

    if rerun and not dry_run:
        from BackEnd.Services.practitioner.audit_intelligence.permissions import _get_engagement
        from BackEnd.Services.practitioner.audit_intelligence.run_service import execute_run
        eng = _get_engagement(company_id, engagement_id)
        if eng:
            run = execute_run(company_id, eng, actor,
                              snapshot_id=None, create_snapshot_if_missing=True)
            out["new_run"] = {"id": run.get("id"), "snapshot_id": run.get("snapshot_id"),
                              "status": run.get("status")}
        else:
            out["new_run"] = {"error": "engagement row not found — re-assemble the "
                                       "snapshot and run the analysis from the UI"}

    print(json.dumps(out, indent=1, default=str))
    return out


def _cli(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--company-id", type=int, required=True)
    ap.add_argument("--engagement-id", type=int, required=True)
    ap.add_argument("--actor", type=int, required=True, help="user id for the audit trail")
    ap.add_argument("--dry-run", action="store_true", help="parse + report, no DB writes")
    ap.add_argument("--rerun", action="store_true",
                    help="after refreshing, re-assemble the snapshot and execute a fresh run")
    args = ap.parse_args(argv)
    # requires the runtime stack (db_service); run inside the app environment
    refresh_engagement_documents(args.company_id, args.engagement_id, args.actor,
                                 dry_run=args.dry_run, rerun=args.rerun)
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
