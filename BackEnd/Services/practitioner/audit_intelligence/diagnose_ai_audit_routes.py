#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
diagnose_ai_audit_routes_v2.py — FinSage AI-Audit 404/405 field diagnostic (v2)
===============================================================================
Extends the v1 script shipped inside audit_intelligence.rar with:

  * a verdict matrix that covers the CURRENT symptom pair
    (overview -> 405 MethodNotAllowed, runs -> 404 NotFound) and is
    order-agnostic, so it does not matter which URL produced which error;
  * repeated live probing (default 6 shots per path) to catch gunicorn
    workers running DIFFERENT code versions after a non-graceful deploy —
    the only single-host explanation for answers that flip between shots;
  * a stale-bytecode scan over the WHOLE audit_intelligence package
    (v1 only looked at routes_core.py);
  * the expected-methods table of the current build, so the live Allow
    header can be compared against what the code SHOULD serve.

Symptom under investigation (2026-12-22):
    GET /api/companies/8/ai-audit/runs?engagement_id=23       -> 404 NotFound
    GET /api/companies/8/ai-audit/overview?engagement_id=23   -> 405 MethodNotAllowed
Both JSON bodies ({"ok":false,"error":...,"type":"NotFound"|"MethodNotAllowed"})
match the app's own handle_any_exception (api_server.py, @app.errorhandler),
so the FinSage Flask app itself made both routing decisions — the proxy is
innocent.

FIELD FINDINGS (2026-12-22, live probing of finsage.finspheresolutions.com):
  * POST to ANY nonsense path under /api/... returns the SAME 405 JSON, while
    GET to it returns 404 — the deployed app carries a GET/OPTIONS-only
    catch-all fallback rule under /api. => every 405 on an /api path is
    FALLBACK NOISE, not evidence of a real ai-audit rule. The 404s are the
    true signal: the route genuinely does not exist in the live process.
  * GET /ai-audit/documents and /ai-audit/data-sources -> 401 (routes_data
    registered), GET /aar/health -> 401 (aar_health_bp registered), but every
    routes_core path (overview, runs, snapshots, ...) -> 404 => the
    audit_intelligence package PARTIALLY registered: routes_core failed to
    import/register and register_aar_blueprints() swallowed the error
    ("never break app boot"), leaving exactly one WARNING line in the log.
    The stale __pycache__ in the shipped package (routes_core.pyc built from
    a 2026-12-13 source 2 KB smaller than the current .py) shows bytecode and
    source drift apart on this project — a prime suspect for a broken import
    on the host.

Run it either on the production host (checks 1-3 need the backend importable)
or from anywhere with --base (check 4 needs only HTTP access):
    python3 diagnose_ai_audit_routes_v2.py --base https://finsage.finspheresolutions.com
    python3 diagnose_ai_audit_routes_v2.py --py /srv/finsage/BackEnd/Services/practitioner/audit_intelligence/routes_core.py
"""
from __future__ import annotations

import argparse
import importlib
import os
import struct
import subprocess
import sys
import time

SEP = "=" * 78

# Methods the CURRENT (2026-12-22) routes_core.py declares for these paths.
EXPECTED = {
    "/api/companies/<int:cid>/ai-audit/overview": ["GET", "HEAD", "OPTIONS"],
    "/api/companies/<int:cid>/ai-audit/runs": ["GET", "HEAD", "POST", "OPTIONS"],
    "/api/companies/<int:cid>/ai-audit/snapshots": ["GET", "HEAD", "POST", "OPTIONS"],
    "/api/companies/<int:cid>/ai-audit/runs/<int:run_id>": ["GET", "HEAD", "OPTIONS"],
}

# One representative GET path per AAR blueprint: a 401 (auth) proves the
# blueprint registered; a 404 means it did not. This is what pinpoints WHICH
# blueprint failed, not just that "something" is missing.
BLUEPRINT_PROBES = [
    ("routes_core        (overview, runs, snapshots, change-events...)",
     "/api/companies/{cid}/ai-audit/overview"),
    ("routes_findings    (findings, reviews)",
     "/api/companies/{cid}/ai-audit/findings"),
    ("routes_data        (documents, data-sources, external-snapshot)",
     "/api/companies/{cid}/ai-audit/documents"),
    ("routes_admin       (permissions, grants)",
     "/api/companies/{cid}/ai-audit/permissions"),
    ("routes_samples     (samples, evaluations)",
     "/api/companies/{cid}/ai-audit/samples"),
    ("document_lifecycle (versions, archive, restore)",
     "/api/companies/{cid}/ai-audit/documents/archived"),
    ("aar_health_bp      (in api_server.py itself)",
     "/api/companies/{cid}/aar/health"),
]

# Nonsense path used to fingerprint the catch-all fallback rule.
CANARY = "/api/companies/{cid}/definitely-not-a-route-<canary>"


PATHS_TO_PROBE = ("/api/companies/{cid}/ai-audit/overview",
                  "/api/companies/{cid}/ai-audit/runs")


def head(title: str) -> None:
    print(f"\n{SEP}\n[{title}]\n{SEP}")


# ────────────────────────────────────────────────────────────────────
# [1] Import the full app and dump every ai-audit rule (server-side)
# ────────────────────────────────────────────────────────────────────
def check_url_map() -> None:
    head("1. ai-audit rules in the full Flask app URL map (server-side truth)")
    app = None
    for mod_name in ("api_server", "app", "wsgi", "application", "main"):
        try:
            mod = importlib.import_module(mod_name)
        except Exception as e:
            print(f"  importing {mod_name}: failed ({type(e).__name__}: {e})")
            continue
        for attr in ("app", "application", "flask_app", "create_app"):
            obj = getattr(mod, attr, None)
            if obj is None:
                continue
            if callable(obj) and attr == "create_app":
                try:
                    obj = obj()
                except Exception as e:
                    print(f"  create_app() call failed: {type(e).__name__}: {e}")
                    continue
            if hasattr(obj, "url_map"):
                app = obj
                print(f"  Flask app found: {mod_name}.{attr}")
                break
        if app is not None:
            break
    if app is None:
        print("  !! Could not locate the Flask app automatically (run from the")
        print("     repo root, or use --base to probe the live site instead).")
        return

    rules = [r for r in app.url_map.iter_rules() if "ai-audit" in str(r)]
    if not rules:
        print("  !! NO ai-audit rules in the URL map — the blueprints never")
        print("     registered. Grep the boot log for:")
        print('       "AAR registered:"      (api_server.py logs a summary)')
        print('       "AAR blueprint registration failed"')
        print("     register_aar_blueprints() swallows every ImportError, so a")
        print("     missing host dependency removes all routes without a crash.")
        return
    for r in sorted(rules, key=str):
        print(f"  {str(r):72s} methods={sorted(r.methods)}")
    for marker, expected in EXPECTED.items():
        got = [sorted(r.methods) for r in rules if str(r) == marker]
        if not got:
            print(f"  MISSING in live map: {marker}")
        elif sorted(set(got[0])) != sorted(set(expected)):
            print(f"  METHOD MISMATCH for {marker}: live={got[0]} expected={expected}")
    print("\n  >>> If this map already shows GET on both overview and runs, but the")
    print("      live site still answers 404/405, the process serving traffic is")
    print("      not the process you just imported — check workers/restarts (§5).")


# ────────────────────────────────────────────────────────────────────
# [2] Import the blueprints alone (isolate route definitions)
# ────────────────────────────────────────────────────────────────────
def check_blueprint_solo() -> None:
    head("2. Import routes_core / document_lifecycle blueprints alone")
    candidates = [
        ("BackEnd.Services.practitioner.audit_intelligence.routes_core", "ai-audit"),
        ("BackEnd.Services.practitioner.audit_intelligence.document_lifecycle", "ai-audit/documents"),
    ]
    any_ok = False
    for name, marker in candidates:
        try:
            mod = importlib.import_module(name)
            bp = getattr(mod, "bp")
            from flask import Flask
            tmp = Flask(__name__)
            tmp.register_blueprint(bp)
        except Exception as e:
            print(f"  {name}: FAILED -> {type(e).__name__}: {e}")
            continue
        rules = [r for r in tmp.url_map.iter_rules() if marker in str(r)]
        print(f"  {name}: ok, {len(rules)} rules:")
        for r in sorted(rules, key=str):
            print(f"    {str(r):70s} methods={sorted(r.methods)}")
        any_ok = True
    if any_ok:
        print("  >>> Solo registration working while check 1 misses routes  => the")
        print("      problem is the api_server registration path (swallowed")
        print("      ImportError, outdated _INTELLIGENCE_BLUEPRINTS manifest).")


# ────────────────────────────────────────────────────────────────────
# [3] Stale __pycache__ scan over the whole package (improved v1 check)
# ────────────────────────────────────────────────────────────────────
def check_stale_pyc(repo_hint: str | None) -> None:
    head("3. Stale-bytecode scan over the audit_intelligence package")
    pkg_dir = None
    for cand in ([repo_hint] if repo_hint else []) + [
        "BackEnd/Services/practitioner/audit_intelligence",
        "audit_intelligence",
        ".",
    ]:
        if cand and os.path.isdir(cand):
            pkg_dir = cand
            break
    if pkg_dir is None:
        try:
            out = subprocess.run(
                ["find", "/home", "/var/www", "/opt", "/srv", "-maxdepth", "8",
                 "-type", "d", "-name", "audit_intelligence", "2>/dev/null"],
                capture_output=True, text=True, timeout=30,
            ).stdout
            found = [l for l in out.splitlines() if l.strip()]
            if found:
                pkg_dir = found[0]
                print(f"  auto-discovered package: {pkg_dir}")
        except Exception:
            pass
    if not pkg_dir:
        print("  audit_intelligence package directory not found — skipping.")
        return

    stale, fresh, total = 0, 0, 0
    for root, _dirs, files in os.walk(pkg_dir):
        for fn in sorted(files):
            if not fn.endswith(".py"):
                continue
            py = os.path.join(root, fn)
            st = os.stat(py)
            cache = os.path.join(root, "__pycache__")
            base = fn[:-3]
            for cfn in (os.listdir(cache) if os.path.isdir(cache) else []):
                if not (cfn == base + ".pyc" or cfn.startswith(base + ".")):
                    continue
                if not cfn.endswith(".pyc"):
                    continue
                total += 1
                pyc = os.path.join(cache, cfn)
                with open(pyc, "rb") as f:
                    h = f.read(16)
                if len(h) < 16:
                    continue
                flags = struct.unpack("<I", h[4:8])[0]
                if flags & 0b1:
                    print(f"  {os.path.relpath(pyc, pkg_dir)}: hash-based pyc — "
                          f"cannot compare; delete it on every deploy")
                    stale += 1
                    continue
                mtime, size = struct.unpack("<II", h[8:16])
                if size != st.st_size:
                    print(f"  {os.path.relpath(pyc, pkg_dir)}: STALE  "
                          f"(compiled from size={size} @ "
                          f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(mtime))}; "
                          f"source is size={st.st_size} @ "
                          f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))})")
                    stale += 1
                else:
                    fresh += 1
    print(f"\n  scanned {total} .pyc files: {fresh} in sync, {stale} stale/foreign")
    if stale:
        print("  >>> On the server, stale pyc files mean the deployed bytecode is")
        print("      NOT the deployed source. Fix before restarting:")
        print("        find <repo> -name '__pycache__' -type d -prune -exec rm -rf {} +")
        print("      or deploy with PYTHONDONTWRITEBYTECODE=1 and let CPython")
        print("      recompile in memory.")


# ────────────────────────────────────────────────────────────────────
# [4] Live probing with repetition + verdict matrix (v2 core)
# ────────────────────────────────────────────────────────────────────
def _shot(sess, url):
    try:
        r = sess.get(url, timeout=20)
        btype = ""
        try:
            btype = r.json().get("type", "")
        except Exception:
            pass
        return r.status_code, btype
    except Exception as e:
        return -1, f"request failed: {e}"


def _shot_post(sess, url):
    try:
        r = sess.post(url, timeout=20, json={"engagement_id": 23})
        btype = ""
        try:
            btype = r.json().get("type", "")
        except Exception:
            pass
        return r.status_code, btype
    except Exception as e:
        return -1, f"request failed: {e}"


def probe_live(base: str, cid: int, engagement_id: int, shots: int) -> None:
    head(f"4. Live probing base={base}  ({shots} shots per path)")
    try:
        import requests
    except ImportError:
        print("  requests not installed; falling back to curl (single shot):")
        for p in PATHS_TO_PROBE:
            url = base + p.format(cid=cid) + f"?engagement_id={engagement_id}"
            subprocess.run(["curl", "-si", url])
        return

    sess = requests.Session()

    # ── 4a. Catch-all fingerprint: 405 on POST nonsense = fallback rule present
    canary_url = f"{base}{CANARY.format(cid=cid)}?cb={int(time.time()*1000)}"
    g_code, _ = _shot(sess, canary_url)
    p_code, _ = _shot_post(sess, canary_url)
    catch_all = (g_code == 404 and p_code == 405)
    print(f"  canary  GET  {CANARY.format(cid=cid)} -> {g_code}")
    print(f"  canary  POST {CANARY.format(cid=cid)} -> {p_code}")
    if catch_all:
        print("  => GET/OPTIONS-only CATCH-ALL fallback detected under /api.")
        print("     Every 405 on an /api path is FALLBACK NOISE; only 404s and")
        print("     401/403/400s carry information about ai-audit routes.")
    elif g_code == 404 and p_code == 404:
        print("  => no catch-all under /api; 405s (if any) are real routing answers.")

    # ── 4b. Which blueprints actually registered? (401 = present, 404 = absent)
    print(f"\n  Blueprint presence (GET with no auth: 401=registered, 404=missing):")
    for label, path in BLUEPRINT_PROBES:
        code, _ = _shot(sess, f"{base}{path.format(cid=cid)}?engagement_id={engagement_id}")
        state = {401: "REGISTERED (auth blocks anonymous probe)",
                 404: "MISSING from live URL map",
                 405: "path exists but GET not allowed (older build?)",
                 200: "REGISTERED and reachable anonymously"}.get(code, f"HTTP {code}")
        print(f"    [{code:>3}] {state:38s} {label}")

    # ── 4c. Repeat shots on the two reported paths (mixed-worker detector)
    results: dict[str, list[tuple[int, str]]] = {}
    for p in PATHS_TO_PROBE:
        path = p.format(cid=cid)
        url = f"{base}{path}?engagement_id={engagement_id}"
        results[path] = [_shot(sess, url) for _ in range(shots)]
        codes = sorted({c for c, _ in results[path]})
        print(f"\n  GET {path}?engagement_id={engagement_id}")
        print(f"    statuses over {shots} shots: {codes}")

    print("\n" + "-" * 78)
    print("VERDICT (v2, catch-all aware)")
    print("-" * 78)
    if catch_all:
        print("  * Disregard every 405 under /api — the catch-all fallback produces")
        print("    it for any method it does not serve (incl. POST to nonsense paths).")
        print("    Your 'overview -> 405' was this noise, not a real ai-audit rule.")
    for path, lst in results.items():
        codes = sorted({c for c, _ in lst})
        name = path.rsplit("/", 1)[-1]
        if any(c in (401, 403, 400) for c in codes):
            print(f"  * {name}: {codes} -> route exists, business logic ran.")
        elif 404 in codes:
            print(f"  * {name}: 404 -> NOT registered in the live process. The current")
            print("    source defines it in routes_core.py, so the live process failed")
            print("    to import/register that blueprint (or runs an older build).")
        elif all(c == 200 for c in codes):
            print(f"  * {name}: 200 -> healthy.")
    print("  * Next step on the host — find the swallowed import error:")
    print("      grep -E 'AAR (registered|blueprint registration failed)' <app log>")
    print("      python3 -c 'from BackEnd.Services.practitioner.audit_intelligence"
          " import routes_core'   # prints the real ImportError")
    if len({c for lst in results.values() for c, _ in lst}) > 1 or -1 in {c for lst in results.values() for c, _ in lst}:
        print("\n  !! Flapping statuses / transport errors across shots suggest")
        print("     mixed gunicorn workers (old + new code concurrently):")
        print("     do a full stop/start, not a soft reload.")
    print("-" * 78)


def epilog() -> None:
    head("5. Standard fix sequence for 'live build != source'")
    print("""  0. Identify the swallowed failure first (it is silent at boot):
       grep -E 'AAR (registered|blueprint registration failed)' <app log>
       python3 -c 'from BackEnd.Services.practitioner.audit_intelligence import routes_core'
     The import error names the real culprit: a missing host dependency, an
     incomplete deploy of the package, or stale/mismatched bytecode.
  1. Ship the current backend (api_server.py + the whole
     BackEnd/Services/practitioner/audit_intelligence/ package, with
     __pycache__ EXCLUDED from the artifact) to the host.
  2. On the host, purge bytecode caches:
       find <repo_root> -name '__pycache__' -type d -prune -exec rm -rf {} +
     (deleting .pyc WITHOUT deleting the stale .py that produced it is not
      enough — the source must be the new one too).
  3. Restart ALL workers so no old-code process survives:
       gunicorn: full stop/start (a HUP/reload can leave old workers up)
       systemd:  systemctl restart <service>
  4. Confirm from the boot log:
       grep -E 'AAR (registered|blueprint registration failed)' <log>
     Expect 'N blueprints, 0 skipped, 0 errors'.
  5. Verify:
       curl -si 'https://finsage.finspheresolutions.com/api/companies/8/ai-audit/overview?engagement_id=23'
       curl -si 'https://finsage.finspheresolutions.com/api/companies/8/ai-audit/runs?engagement_id=23'
     200 => fixed; 401/403/400 => route alive, auth/validation next;
     re-run this script for the full verdict.""")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--base", default=None,
                    help="live site base URL, e.g. https://finsage.finspheresolutions.com")
    ap.add_argument("--cid", type=int, default=8)
    ap.add_argument("--engagement-id", type=int, default=23)
    ap.add_argument("--shots", type=int, default=6,
                    help="live probes per path (detect mixed-version workers)")
    ap.add_argument("--py", dest="py", default=None,
                    help="path to the deployed routes_core.py for the stale-pyc scan")
    args = ap.parse_args()

    print(__doc__)
    if args.base:
        probe_live(args.base, args.cid, args.engagement_id, max(2, args.shots))
    else:
        print("  (--base not given; live probing skipped — run on the host or add --base)")
    check_url_map()
    check_blueprint_solo()
    check_stale_pyc(args.py)
    epilog()
    print(f"\n{SEP}\nDiagnostic complete. Keep the full output for the deploy ticket.\n{SEP}")


if __name__ == "__main__":
    main()