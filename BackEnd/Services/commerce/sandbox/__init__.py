# BackEnd/Services/commerce/sandbox/__init__.py
"""
FinSage Commerce — SANDBOX HOSTING PACKAGE.

Everything in this folder exists ONLY for the hosted sandbox deployment.
The canonical FinSage files at BackEnd/Services/ (db_service.py,
auth_middleware.py) are the PRODUCTION modules and are never modified or
executed here — production runs them against PostgreSQL.

The sandbox needs runnable implementations behind the SAME canonical
import paths the (unmodified) Commerce blueprint uses:

    from BackEnd.Services.db_service import db_service
    from BackEnd.Services.auth_middleware import _corsify, require_auth

install() points those canonical import paths at the sandbox
implementations that live in THIS folder:

    sqlite_adapter.py            SQLite db_service (lazy singleton)
    commerce_auth_middleware.py  sandbox require_auth + _corsify shim
    commerce_auth_service.py     commerce auth (also used on production
                                 via the commerce_auth_routes blueprint)

It must be called by the sandbox host (api_server.py) BEFORE any
Commerce blueprint import — it is the only wiring the sandbox needs.

The submodule imports happen INSIDE install(), in a deliberate order:
the SQLite adapter (stdlib-only) is loaded and aliased FIRST, so the
auth modules — which import the canonical db_service — bind the adapter
instead of the production file. Importing this package alone therefore
loads nothing and opens no SQLite file, even on a production server.

On a production FinSage server install() is never called; the canonical
imports resolve to the real modules and the Commerce blueprint runs
against PostgreSQL untouched.
"""

from __future__ import annotations

import sys

_INSTALLED = False


def install() -> None:
    """Wire the canonical import paths to the sandbox implementations.
    Idempotent; must run before the Commerce blueprints are imported."""
    global _INSTALLED
    if _INSTALLED:
        return

    import BackEnd.Services as _services_pkg

    # 1) SQLite adapter first — stdlib-only, safe everywhere. Aliasing the
    #    canonical db_service path BEFORE the auth modules load is what
    #    makes their `from BackEnd.Services.db_service import db_service`
    #    bind the adapter instead of the production PostgreSQL file.
    from BackEnd.Services.commerce.sandbox import sqlite_adapter as _sandbox_db_service

    sys.modules["BackEnd.Services.db_service"] = _sandbox_db_service
    setattr(_services_pkg, "db_service", _sandbox_db_service)

    # 2) Auth modules — safe to load now; they see the aliased db_service.
    from BackEnd.Services.commerce.sandbox import commerce_auth_service as _sandbox_auth_service
    from BackEnd.Services.commerce.sandbox import commerce_auth_middleware as _sandbox_auth_middleware

    sys.modules["BackEnd.Services.auth_middleware"] = _sandbox_auth_middleware
    setattr(_services_pkg, "auth_middleware", _sandbox_auth_middleware)
    sys.modules["BackEnd.Services.auth_service"] = _sandbox_auth_service
    setattr(_services_pkg, "auth_service", _sandbox_auth_service)

    _INSTALLED = True


def db_service():
    """The sandbox database service singleton (created lazily)."""
    from BackEnd.Services.commerce.sandbox import sqlite_adapter as _sandbox_db_service

    return _sandbox_db_service.db_service
