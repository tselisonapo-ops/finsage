# BackEnd/Services/commerce/sandbox/sandbox_bootstrap.py
"""
Sandbox access layer for the canonical bootstrap module.

The real bootstrap lives at BackEnd/Services/bootstrap_seed.py — that
canonical path is what the sandbox host's api_server.py imports
(`from BackEnd.Services import bootstrap_seed` → `ensure_all()`), and
this module never duplicates it. It only makes the same code reachable
through the commerce sandbox package (sandbox api_server.py calls
`ensure_sandbox_ready()` here) and guarantees ONE shared db_service
instance no matter which entry path runs first:

    * host imported its own canonical db_service already (e.g. a SQLite
      adapter at BackEnd/Services/db_service.py) → bootstrap_seed binds
      THAT instance — no second connection.
    * nothing canonical is live yet → sandbox.install() wires the
      canonical paths to the sandbox implementations first, then
      bootstrap_seed binds them.
"""

from __future__ import annotations

import sys

_canonical_db = sys.modules.get("BackEnd.Services.db_service")
if _canonical_db is None or not hasattr(_canonical_db, "fetch_all"):
    from BackEnd.Services.commerce.sandbox import install
    install()

from BackEnd.Services.bootstrap_seed import (  # noqa: E402
    COMPANY_ID,
    NON_RETAIL_COMPANY_ID,
    ensure_all,
    ensure_sandbox_ready,
    logger,
    sqlite_version,
)

__all__ = [
    "COMPANY_ID",
    "NON_RETAIL_COMPANY_ID",
    "ensure_all",
    "ensure_sandbox_ready",
    "logger",
    "sqlite_version",
]
