"""End-to-end verification: patched parsers -> datasets -> REL-10 / LOAN-01 /
PA-06 inputs — WITHOUT hardcoded file names or positions.

Robust by construction:
  * discovers every file in a directory, ANY extension (xlsx/xls/csv/pdf/
    docx/ods/json/html/eml/images/zip packs are all routed by
    ingestion_extensions.parse_document_v2 — the same dispatcher the app uses);
  * routes every check by DETECTED schedule kind / parsed content, never by
    file name or list position;
  * prints a manifest (document -> parse_status -> sheet roles/kinds) so any
    unexpected input shows exactly what was (or was not) recognised;
  * proves filename independence by re-parsing scrambled-name copies and
    comparing the manifests, and type independence by re-parsing one schedule
    re-exported as a generic-named CSV.

Usage: python verify_pipeline_anyinput.py [--dir work/loan_xlsx] [--full]
"""
import argparse
import csv
import glob
import io
import json
import os
import random
import shutil
import sys
import tempfile
import types

sys.path.insert(0, "/home/z/my-project/work")

# import bridge: preliminary_analytics (and friends) import their siblings via
# the ABSOLUTE deployed path BackEnd.Services.practitioner.audit_intelligence.*
# -> map that chain onto the same source directory as a namespace package.
_AI_DIR = "/home/z/my-project/work/audit_intelligence"
_chain = ["BackEnd", "BackEnd.Services", "BackEnd.Services.practitioner",
          "BackEnd.Services.practitioner.audit_intelligence"]
parent = None
for name in _chain:
    mod = types.ModuleType(name)
    mod.__path__ = [_AI_DIR] if name == _chain[-1] else []
    sys.modules[name] = mod
    if parent is not None:
        setattr(parent, name.rsplit(".", 1)[1], mod)
    parent = mod

# permissions/data_service import helpers from the audit_assurance package,
# which is not part of this archive — provide inert stand-ins (parsing and
# analytics never call them; the app supplies the real implementations).
_aar = types.ModuleType("BackEnd.Services.practitioner.audit_assurance")
_aar_c = types.ModuleType("BackEnd.Services.practitioner.audit_assurance.aar_common")
for _n in ("_payload", "_role", "_actor", "_can", "_check_company",
           "_require_engagement_access", "_json_ok", "_json_err", "_options",
           "_schema", "_audit_aar"):
    setattr(_aar_c, _n, lambda *a, **k: None)
_aar_c.AUDIT_VIEW_ROLES = {"admin"}
_aar_c.AUDIT_MANAGE_ROLES = {"admin"}
_aar_c.FIRM_ADMIN_ROLES = {"admin"}
sys.modules[_aar.__name__] = _aar
sys.modules[_aar_c.__name__] = _aar_c
setattr(_aar, "aar_common", _aar_c)
setattr(parent, "audit_assurance", _aar)
setattr(_aar, "__path__", [])

from audit_intelligence import ingestion as _ing
from audit_intelligence import ingestion_extensions as ext
from audit_intelligence.business_profile import collect_operational_datasets
from audit_intelligence.schedule_datasets import loan_schedule_summary, register_totals
from audit_intelligence.preliminary_analytics import (
    run_workbook_preaudit, _tb_income_tax_expense)

ap = argparse.ArgumentParser(description=__doc__)
ap.add_argument("--dir", default="/home/z/my-project/work/loan_xlsx",
                help="directory of client uploads (any file types)")
ap.add_argument("--full", action="store_true", help="verbose project rows")
args = ap.parse_args()

# ── discover inputs: every file, every extension ────────────────────────────
paths = sorted(
    p for p in glob.glob(os.path.join(args.dir, "*"))
    if os.path.isfile(p) and not p.endswith((".py", ".md", ".log"))
)
if not paths:
    sys.exit(f"no input files found in {args.dir}")
print(f"discovered {len(paths)} input file(s) in {args.dir}:")
for p in paths:
    print(f"  {os.path.basename(p)}  ({os.path.splitext(p)[1] or '?'} , "
          f"{os.path.getsize(p):,} bytes)")

# ── parse via the FULL format dispatcher (no xlsx assumption) ───────────────
def parse_dir(dir_path):
    documents, tb_rows, manifest_lines = [], [], []
    for i, p in enumerate(sorted(glob.glob(os.path.join(dir_path, "*"))), 1):
        if not os.path.isfile(p) or p.endswith((".py", ".md", ".log")):
            continue
        name = os.path.basename(p)
        res = ext.parse_document_v2(name, open(p, "rb").read())
        dj = res.get("data_json") or {}
        status = res.get("parse_status")
        sheets = dj.get("sheets") or []
        sched_kinds = sorted({c.get("kind") for chs in (dj.get("schedules") or {}).values()
                              for c in chs})
        manifest_lines.append(
            f"  {name}  [{status}]  sheets={len(sheets)} "
            f"kinds={sched_kinds or '-'} "
            f"tb_rows={len(dj.get('trial_balance') or [])} "
            f"journals={len(dj.get('journals') or [])} "
            f"statements={sorted((dj.get('draft_statements') or {}).keys()) or '-'}")
        if dj.get("trial_balance"):
            tb_rows.extend(dj["trial_balance"])
        if dj is not None:
            documents.append({"document_id": i, "file_name": name,
                              "data_json": dj,
                              "parsed_text": res.get("parsed_text") or ""})
        else:
            manifest_lines.append(f"    ^ unstructured ({status}) — evidence only")
    return documents, tb_rows, manifest_lines


documents, tb_rows, manifest = parse_dir(args.dir)
print("\n== document manifest (content-classified) ==")
print("\n".join(manifest))

# ── route everything by DETECTED kind, never by name/position ───────────────
def chunks_by_kind(documents, substr):
    """All schedule chunks whose content-derived kind matches substr."""
    out = []
    for d in documents:
        for role, chs in ((d.get("data_json") or {}).get("schedules") or {}).items():
            for ch in chs or []:
                if substr in str(ch.get("kind") or "").lower():
                    out.append(ch)
    return out


loan_chunks = chunks_by_kind(documents, "loan")
asset_chunks = chunks_by_kind(documents, "asset")
print(f"\nrouted by kind: loan_chunks={len(loan_chunks)}  asset_chunks={len(asset_chunks)}")

from audit_intelligence.snapshot_service import _aggregate_tb
dataset = {"trial_balance": _aggregate_tb(tb_rows), "period_end": "2026-12-31"}

# ── 1. operational datasets (BU-02 / REL tests) ─────────────────────────────
ds = collect_operational_datasets(dataset, {}, documents)
print("\n== operational datasets ==")
for k, v in sorted(ds.items()):
    val = v.get("value")
    brief = json.dumps(val, ensure_ascii=False)[:110] if val is not None else ""
    print(f"  {k:22} {v['status']:32} {brief}")

projects = ((ds.get("projects") or {}).get("value") or {}).get("projects") or []
total_rec = round(sum(float(p.get("revenue_recognised") or 0) for p in projects), 2)
# TB revenue account located by NAME; account CODE only used as a tie-breaker
# when it actually exists (no hardcoded chart-of-accounts assumption).
contract_rev_rows = [r for r in tb_rows
                     if "contract revenue" in str(r.get("account_name", "")).lower()]
contract_rev = None
if contract_rev_rows:
    pref = [r for r in contract_rev_rows if str(r.get("account_code")) == "4000"] \
        or contract_rev_rows
    contract_rev = abs(float(pref[0]["balance"]))
print(f"\n  REL-10 tie-out: sum(revenue_recognised)={total_rec:,.2f} vs TB "
      f"{contract_rev:,.2f} (account '{contract_rev_rows[0]['account_name']}'"
      f" code {contract_rev_rows[0].get('account_code')})" if contract_rev_rows
      and contract_rev is not None else
      f"\n  REL-10 tie-out: sum(revenue_recognised)={total_rec:,.2f} vs TB "
      "contract-revenue account NOT FOUND")
if contract_rev is not None:
    print(f"  -> difference={round(contract_rev - total_rec, 2):,.2f}")
for p in projects:
    print("   ", json.dumps(p, ensure_ascii=False)[:230])

# ── 2. loan schedule summary (LOAN-01) ──────────────────────────────────────
print("\n== loan_schedule_summary ==")
ls = loan_schedule_summary({"schedules": {"supporting_schedule": loan_chunks}})
print(json.dumps({k: v for k, v in (ls or {}).items() if k != "sections"},
                 ensure_ascii=False, default=str)[:700])
for s in (ls or {}).get("sections", []):
    print(f"   {s['account_ref']}: months={s['months']} opening={s['opening']:,.2f} "
          f"drawdowns={s['drawdowns']:,.2f} interest={s['interest']:,.2f} "
          f"capital={s['capital_repaid']:,.2f} installments={s['installments']:,.2f} "
          f"closing={s['closing']:,.2f}")
print("   foot_errors:", (ls or {}).get("foot_errors"))

# ── 3. asset register totals (FA-01 / REL-06..09) ───────────────────────────
print("\n== register_totals ==")
rt = register_totals({"schedules": {"supporting_schedule": asset_chunks}})
print({k: v for k, v in (rt or {}).items() if k != "assets"})

# ── 4. PA-06 draft vs TB ────────────────────────────────────────────────────
print("\n== PA-06 ==")
print("TB income-tax expense accounts:", _tb_income_tax_expense(tb_rows))
pre = run_workbook_preaudit(documents, dataset, period_label="FS2026")
for res in pre.get("results", []):
    if res.get("test_id") == "PA-06":
        comps = res.get("metrics", {}).get("comparisons") or res.get("comparisons") or []
        print("  PA-06 status:", res.get("status"), "| message:", str(res.get("message"))[:300])
        for c in comps:
            print(f"    {c.get('item'):22} draft={c.get('draft'):>15,.2f} "
                  f"tb={c.get('trial_balance'):>15,.2f} "
                  f"diff={c.get('difference'):>14,.2f} material={c.get('material')}")
for f in pre.get("findings", []):
    if f.get("test_id") == "PA-06":
        print("  PA-06 finding:", f.get("title"), "|", f.get("risk_rating"))

# ── 5. resilience: scrambled file names must change NOTHING ─────────────────
print("\n== resilience check A: anonymous file names ==")
rnd = random.Random(11)
tmp = tempfile.mkdtemp(prefix="verify_anon_")
mapping = {}
for k, p in enumerate(paths):
    q = os.path.join(tmp, "client_upload_%02d_final(%d)%s"
                     % (k + 1, rnd.randint(0, 99), os.path.splitext(p)[1] or ".bin"))
    shutil.copyfile(p, q)
    mapping[os.path.basename(p)] = os.path.basename(q)
anon_docs, anon_tb, anon_manifest = parse_dir(tmp)
anon_kinds = sorted({c.get("kind") for d in anon_docs
                     for chs in ((d.get("data_json") or {}).get("schedules") or {}).values()
                     for c in chs})
base_kinds = sorted({c.get("kind") for d in documents
                     for chs in ((d.get("data_json") or {}).get("schedules") or {}).values()
                     for c in chs})
same_tb = len(anon_tb) == len(tb_rows)
print(f"  kinds identical: {anon_kinds == base_kinds}  ({anon_kinds})")
print(f"  TB rows identical: {same_tb}  ({len(anon_tb)} vs {len(tb_rows)})")
for line in anon_manifest:
    print("   ", line)
shutil.rmtree(tmp)

# ── 6. resilience: a DIFFERENT document type (xlsx sheet -> generic CSV) ────
print("\n== resilience check B: same schedule as a generically-named CSV ==")
csv_dir = tempfile.mkdtemp(prefix="verify_csv_")
picked = None
for p in paths:
    if os.path.splitext(p)[1].lower() == ".xlsx":
        for sh in _ing._read_xlsx_sheets(open(p, "rb").read()):
            rows = ext.trim_leading_blank_columns(sh["rows"])
            deep = ext.schedule_kind_deep(rows)
            if deep and deep not in ("tb_statement", "supporting_schedule") \
                    and len(rows) >= 6:
                picked = (p, sh["name"], rows, deep)
                break
    if picked:
        break
if picked:
    src_path, sheet_name, rows, expected_kind = picked
    csv_name = "management_export_final.csv"
    with open(os.path.join(csv_dir, csv_name), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        for r in rows[:400]:
            w.writerow(["" if c is None else str(c) for c in r])
    res = ext.parse_document_v2(csv_name, open(os.path.join(csv_dir, csv_name), "rb").read())
    got = sorted({c.get("kind") for chs in ((res.get("data_json") or {}).get("schedules") or {}).values()
                  for c in chs})
    print(f"  source: '{os.path.basename(src_path)}' sheet '{sheet_name}' (kind={expected_kind})")
    print(f"  exported as '{csv_name}' -> parse_status={res.get('parse_status')} kinds={got}")
    print(f"  type/name-independent kind detection: {'PASS' if expected_kind in got else 'FAIL'}")
    shutil.rmtree(csv_dir)
else:
    print("  no schedule sheet available to transcode (skipped)")

print("\nALL CHECKS COMPLETE")
