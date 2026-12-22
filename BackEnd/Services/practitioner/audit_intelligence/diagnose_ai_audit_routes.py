#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
diagnose_ai_audit_routes.py — FinSage AI-Audit 404/405 field diagnostic
=======================================================================
Purpose: pinpoint, on the production host (or any environment that can import
the backend), why GET /api/companies/<cid>/ai-audit/overview returns 404 while
GET /api/companies/<cid>/ai-audit/runs works.

Run from the repository root (the directory containing api_server.py):
    python3 /path/to/diagnose_ai_audit_routes.py [--base https://finsage.finspheresolutions.com]

Four independent, fault-tolerant checks:
  [1] Import the Flask app and print every ai-audit rule in its URL map with
      the allowed HTTP methods — the single authoritative source of truth.
  [2] Import audit_intelligence.routes_core alone and register its blueprint
      on a throwaway app — isolates route-definition problems from
      api_server registration problems.
  [3] Stale-bytecode check on routes_core.py (compares the source size/mtime
      recorded in __pycache__ .pyc headers against the actual .py).
  [4] (optional, --base) probe the live URLs with GET/OPTIONS and print the
      status codes and the Allow header; the Allow header of a 405 directly
      names the methods the live rule accepts.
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


def head(title: str) -> None:
    print(f"\n{SEP}\n[{title}]\n{SEP}")


# ────────────────────────────────────────────────────────────────────
# [1] Import the full app, list ai-audit rules
# ────────────────────────────────────────────────────────────────────
def check_url_map() -> None:
    head("1. ai-audit rules in the full Flask app URL map")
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
        print("  !! Could not locate the Flask app automatically. Run by hand:")
        print("     python3 -c \"from api_server import app; "
              "print([ (str(r), sorted(r.methods)) for r in app.url_map.iter_rules() if 'ai-audit' in str(r)])\"")
        return

    rules = [r for r in app.url_map.iter_rules() if "ai-audit" in str(r)]
    if not rules:
        print("  !! No ai-audit rules at all in the URL map — the blueprints were")
        print("     never registered. Check whether register_aar_blueprints() is")
        print("     called at boot and whether its try/except swallowed an")
        print("     ImportError (see the boot log lines 'AAR registered:' and")
        print("     'AAR blueprint registration failed').")
        return
    for r in sorted(rules, key=str):
        print(f"  {str(r):70s} methods={sorted(r.methods)}")
    has_overview = any("ai-audit/overview" in str(r) for r in rules)
    has_runs = any(str(r).rstrip('/').endswith("ai-audit/runs") for r in rules)
    print(f"\n  overview route present: {has_overview}")
    print(f"  runs     route present: {has_runs}")
    if has_runs and not has_overview:
        print("  >>> CONFIRMED: the live process has runs but not overview => the")
        print("      server is running a stale routes_core.py. Redeploy the latest")
        print("      code and restart the service (see report chapter 8).")


# ────────────────────────────────────────────────────────────────────
# [2] Import routes_core blueprint alone
# ────────────────────────────────────────────────────────────────────
def check_blueprint_solo() -> None:
    head("2. Import routes_core / document_lifecycle blueprints alone (validate the route definitions)")
    candidates = [
        ("BackEnd.Services.practitioner.audit_intelligence.routes_core", "ai-audit"),
        ("BackEnd.Services.practitioner.audit_intelligence.document_lifecycle", "ai-audit/documents"),
    ]
    any_ok = False
    for name, marker in candidates:
        try:
            mod = importlib.import_module(name)
        except Exception as e:
            print(f"  importing {name}: failed -> {type(e).__name__}: {e}")
            continue
        bp = getattr(mod, "bp", None)
        if bp is None:
            print(f"  imported {name}: ok, but no 'bp' blueprint object found")
            continue
        try:
            from flask import Flask
            tmp = Flask(__name__)
            tmp.register_blueprint(bp)
        except Exception as e:
            print(f"  registering {name}.bp: failed -> {type(e).__name__}: {e}")
            continue
        rules = [r for r in tmp.url_map.iter_rules() if marker in str(r)]
        print(f"  imported and registered {name}.bp: ok, {len(rules)} matching rules:")
        for r in sorted(rules, key=str):
            print(f"    {str(r):68s} methods={sorted(r.methods)}")
        any_ok = True
    if any_ok:
        print("  >>> If this succeeds while step 1 fails or misses routes, the")
        print("      problem is in the api_server registration path (a swallowed")
        print("      ImportError from an outdated dependency, or the blueprint list).")
        print("  >>> If document_lifecycle registers 6 rules here but they are absent")
        print("      from step 1's full-app map, the _INTELLIGENCE_BLUEPRINTS manifest")
        print("      in api_server.py is missing the document_lifecycle entry (report")
        print("      chapter 7.5).")
    else:
        print("  !! All candidate module names failed to import — run this script")
        print("     from the repository root.")


# ────────────────────────────────────────────────────────────────────
# [3] Stale __pycache__ check
# ────────────────────────────────────────────────────────────────────
def check_stale_pyc(repo_hint: str | None) -> None:
    head("3. Stale-bytecode check for routes_core.py")
    roots = []
    if repo_hint:
        roots.append(repo_hint)
    roots += [
        "BackEnd/Services/practitioner/audit_intelligence",
        "audit_intelligence",
        ".",
    ]
    py_path = None
    if repo_hint and os.path.isfile(repo_hint):
        py_path = repo_hint
    for root in (roots if not py_path else []):
        cand = os.path.join(root, "routes_core.py")
        if os.path.exists(cand):
            py_path = cand
            break
    if not py_path:
        try:
            out = subprocess.run(
                ["find", "/home", "/var/www", "/opt", "/srv", "-name", "routes_core.py",
                 "-path", "*audit_intelligence*", "2>/dev/null"],
                capture_output=True, text=True, timeout=30,
            ).stdout
            found = [l for l in out.splitlines() if l.strip()]
            if found:
                py_path = found[0]
                print(f"  auto-discovered: {py_path}")
        except Exception:
            pass
    if not py_path:
        print("  routes_core.py not found — skipping (use --py to point at it).")
        return

    st = os.stat(py_path)
    print(f"  source file: {py_path}")
    print(f"    actual size={st.st_size}  mtime={time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime))}")

    cache_dir = os.path.join(os.path.dirname(py_path), "__pycache__")
    if not os.path.isdir(cache_dir):
        print("    no __pycache__ directory (CPython recompiles on demand; no stale")
        print("    bytecode risk).")
        return
    for fn in sorted(os.listdir(cache_dir)):
        if not fn.startswith("routes_core."):
            continue
        pyc = os.path.join(cache_dir, fn)
        with open(pyc, "rb") as f:
            h = f.read(16)
        flags = struct.unpack("<I", h[4:8])[0]
        if flags & 0b1:
            print(f"    {fn}: hash-based pyc (cannot compare sizes; clean it on deploy)")
            continue
        mtime, size = struct.unpack("<II", h[8:16])
        stale = (size != st.st_size)
        print(f"    {fn}: compiled from source size={size}, mtime="
              f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(mtime))}"
              f"  -> {'STALE (does not match current .py)' if stale else 'in sync'}")
        if stale:
            print("      >>> On deploy, delete __pycache__ or regenerate with")
            print("          py_compile, especially if the deployment copies .pyc")
            print("          files instead of compiling on the server.")


# ────────────────────────────────────────────────────────────────────
# [4] Live probing (optional, --base)
# ────────────────────────────────────────────────────────────────────
def probe_live(base: str, cid: int, engagement_id: int) -> None:
    head(f"4. Live probing base={base}")
    try:
        import requests
    except ImportError:
        print("  requests not installed; falling back to curl:")
        for u in (f"{base}/api/companies/{cid}/ai-audit/overview?engagement_id={engagement_id}",
                  f"{base}/api/companies/{cid}/ai-audit/runs?engagement_id={engagement_id}"):
            subprocess.run(["curl", "-si", u])
        return
    sess = requests.Session()
    for path in (f"/api/companies/{cid}/ai-audit/overview",
                 f"/api/companies/{cid}/ai-audit/runs"):
        url = f"{base}{path}?engagement_id={engagement_id}"
        try:
            r = sess.get(url, timeout=20)
        except Exception as e:
            print(f"  GET {url} -> request failed: {e}")
            continue
        print(f"  GET  {path} -> HTTP {r.status_code}")
        if r.status_code == 405:
            print(f"       Allow header: {r.headers.get('Allow')}  <- methods the live rule accepts")
        print(f"       first 200 chars: {r.text[:200].replace(chr(10), ' ')}")
        try:
            r2 = sess.options(url, timeout=20)
            print(f"  OPT  {path} -> HTTP {r2.status_code}  Allow={r2.headers.get('Allow')}")
        except Exception:
            pass
    print("\n  How to read the results:")
    print("   * 404 + type=NotFound  -> that method+path is not in the live URL map")
    print("                            (routing-level; not a business rejection)")
    print("   * 405 + Allow: ...     -> the path exists but the method is wrong;")
    print("                            Allow lists what the live rule accepts")
    print("   * 401/403/400          -> the route exists and business logic ran")
    print("                            (proof the deployed code is current)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--base", default=None,
                    help="live site base URL, e.g. https://finsage.finspheresolutions.com")
    ap.add_argument("--cid", type=int, default=8)
    ap.add_argument("--engagement-id", type=int, default=23)
    ap.add_argument("--py", dest="py", default=None,
                    help="path to routes_core.py if it cannot be located automatically")
    args = ap.parse_args()

    print(__doc__)
    check_url_map()
    check_blueprint_solo()
    check_stale_pyc(args.py)
    if args.base:
        probe_live(args.base, args.cid, args.engagement_id)
    print(f"\n{SEP}\nDiagnostic complete. Keep the full output plus the\n"
          f"register_aar_blueprints source when following up.\n{SEP}")


if __name__ == "__main__":
    main()
