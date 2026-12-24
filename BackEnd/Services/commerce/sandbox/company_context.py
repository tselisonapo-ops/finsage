# BackEnd/Services/company_context.py
"""
FinSage company context — SANDBOX IMPLEMENTATION.

Production exposes normalize_role() used by auth_middleware.py to map the
many FinSage role labels onto a canonical set. Commerce only relies on
the owner/admin/manager distinction.
"""

from __future__ import annotations

ROLE_SYNONYMS = {
    "owner": "owner",
    "administrator": "admin",
    "company_admin": "admin",
    "admin": "admin",
    "manager": "manager",
    "cfo": "cfo",
    "accountant": "accountant",
    "bookkeeper": "bookkeeper",
    "clerk": "clerk",
    "viewer": "viewer",
}


def normalize_role(role: str | None) -> str:
    r = str(role or "").strip().lower()
    return ROLE_SYNONYMS.get(r, r)
