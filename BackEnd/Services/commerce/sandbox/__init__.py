# BackEnd/Services/commerce/sandbox/__init__.py
"""
FinSage Commerce — SANDBOX RUNTIME PACKAGE.

Everything in this folder exists ONLY for the hosted sandbox deployment.
The canonical FinSage files at BackEnd/Services/ (db_service.py,
auth_middleware.py) are the PRODUCTION modules and are never modified or
executed here — production runs them against PostgreSQL.

The sandbox needs runnable implementations behind the SAME canonical
import paths the (unmodified) Commerce blueprint uses:

    from BackEnd.Services.db_service import db_service
    from BackEnd.Services.auth_middleware import _corsify, require_auth

install() points those canonical import paths at the sandbox
implementations that live in THIS folder. It must be called by the
sandbox host (api_server.py) BEFORE any Commerce blueprint import — it
is the only wiring the sandbox needs.

On a production FinSage server install() is never called; the canonical
imports resolve to the real modules and the Commerce blueprint runs
against PostgreSQL untouched.
"""

from __future__ import annotations

import sys

from BackEnd.Services.commerce.sandbox import auth_middleware as _sandbox_auth_middleware
from BackEnd.Services.commerce.sandbox import auth_service as _sandbox_auth_service
from BackEnd.Services.commerce.sandbox import company_context as _sandbox_company_context
from BackEnd.Services.commerce.sandbox import db_service as _sandbox_db_service

# Canonical path → sandbox implementation. The Commerce blueprint keeps
# importing the canonical paths; this mapping is the entire integration.
_CANONICAL_ALIASES = {
    "BackEnd.Services.db_service": _sandbox_db_service,
    "BackEnd.Services.auth_middleware": _sandbox_auth_middleware,
    "BackEnd.Services.auth_service": _sandbox_auth_service,
    "BackEnd.Services.company_context": _sandbox_company_context,
}

_INSTALLED = False


def install() -> None:
    """Wire the canonical import paths to the sandbox implementations.
    Idempotent; must run before the Commerce blueprints are imported."""
    global _INSTALLED
    if _INSTALLED:
        return

    import BackEnd.Services as _services_pkg

    for canonical, module in _CANONICAL_ALIASES.items():
        sys.modules[canonical] = module
        setattr(_services_pkg, canonical.rsplit(".", 1)[1], module)

    _INSTALLED = True


def db_service():
    """The sandbox database service singleton."""
    return _sandbox_db_service.db_service
