"""Reproduce FinSage document-reading bugs on the REAL uploaded workbooks."""
import json
import sys
import glob
import os

sys.path.insert(0, "/home/z/my-project/work")

from audit_intelligence import ingestion_extensions as ext

FILES = sorted(glob.glob("/home/z/my-project/work/loan_xlsx/*.xlsx"))

for path in FILES:
    name = os.path.basename(path)
    with open(path, "rb") as fh:
        res = ext.parse_workbook_envelope(fh.read(), "xlsx")
    sheets = res["parsed_summary"]["sheets"]
    print("=" * 100)
    print("FILE:", name, "| parse_status:", res["parse_status"])
    for s in sheets:
        print(f"  sheet={s['sheet']!r} role={s['role']} kind={s.get('schedule_kind')}"
              f" rows={s['rows']} rows_parsed={s.get('rows_parsed')} status={s['parse_status']}")
        print("    headers:", s.get("headers"))
    dj = res["data_json"] or {}
    scheds = dj.get("schedules") or {}
    for role, chunks in scheds.items():
        for ch in chunks:
            sched = ch.get("schedule") or {}
            hdrs = sched.get("headers")
            print(f"  -> schedule chunk sheet={ch.get('sheet')!r} kind={ch.get('kind')}"
                  f" row_count={sched.get('row_count')} status={sched.get('parse_status')}")
            print("     headers:", hdrs)
            rows = sched.get("rows") or []
            for i, r in enumerate(rows):
                # only print rows that look like junk (string values in numeric cols)
                vals = list(r.items())
                strs = [k for k, v in vals if isinstance(v, str) and v and k not in ("month", "reference",
                        "payment date", "employee", "name", "description", "component", "summary")]
                mark = "  <<< JUNK?" if strs else ""
                print(f"     [{i}] {json.dumps(r, ensure_ascii=False)[:220]}{mark}")
            print("     totals:", json.dumps(sched.get("totals"), ensure_ascii=False)[:600])
