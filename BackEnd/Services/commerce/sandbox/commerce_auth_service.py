# BackEnd/Services/commerce/commerce_auth_service.py
"""
FinSage Commerce — commerce app user authentication.

Lives INSIDE the commerce package (commerce auth is owned by this
folder, not by the host's api_server). Provides decode_jwt plus the
login/refresh/logout functions the Commerce frontend's
commerceTokenManager.js consumes (`POST /api/auth/login`,
`POST /api/auth/refresh` with the HTTP-only refresh cookie, logout).

Runs UNCHANGED in both deployments — it only uses the canonical
`BackEnd.Services.db_service` import, which resolves to the production
PostgreSQL service on the VPS and to the sandbox SQLite adapter in the
hosted sandbox (wired there by sandbox.install()).

Access tokens: HS256 JWT, 15 minutes. Refresh token: separate JWT stored
in an HttpOnly cookie (7 days) — never exposed to JavaScript.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import jwt
from flask import request, jsonify
from werkzeug.security import check_password_hash

from BackEnd.Services.db_service import db_service

ACCESS_TTL_MIN = 15
REFRESH_TTL_DAYS = 7
COOKIE_NAME = "fs_refresh"


def _resolve_secret() -> str:
    """Signing secret — tokens issued here must verify under whatever
    middleware authenticates the Commerce blueprint (on production that
    is the canonical BackEnd.Services.auth_middleware, whose require_auth
    calls auth_service.decode_jwt). Resolution order:

      1. the host Flask app's SECRET_KEY config
      2. a module-level secret exposed by the production auth_service
      3. FINSAGE_SECRET_KEY env — set it to the production token secret
         if neither of the above matches
      4. sandbox default (hosted preview only)
    """
    try:
        from flask import current_app

        secret = current_app.config.get("SECRET_KEY")
        if secret:
            return str(secret)
    except RuntimeError:
        pass  # outside application context
    try:
        import BackEnd.Services.auth_service as _prod_auth

        for _name in ("SECRET_KEY", "JWT_SECRET", "JWT_SECRET_KEY", "SECRET"):
            _val = getattr(_prod_auth, _name, None)
            if isinstance(_val, str) and _val:
                return _val
    except Exception:
        pass
    return os.environ.get("FINSAGE_SECRET_KEY", "finsage-sandbox-secret-key")


def decode_jwt(token: str) -> dict:
    payload = jwt.decode(token, _resolve_secret(), algorithms=["HS256"])
    return payload


def _user_row(user_id: int) -> dict | None:
    return db_service.fetch_one(
        """
        SELECT id, email, first_name, last_name, title, is_active
        FROM public.users WHERE id = %s LIMIT 1
        """,
        (int(user_id),),
    )


def _primary_company_id(user_id: int) -> int | None:
    row = db_service.fetch_one(
        """
        SELECT c.id FROM public.company_users cu
        JOIN public.companies c ON c.id = cu.company_id
        WHERE cu.user_id = %s AND cu.is_active = TRUE AND c.is_active = TRUE
        ORDER BY cu.is_primary DESC, c.id ASC
        LIMIT 1
        """,
        (int(user_id),),
    ) or db_service.fetch_one(
        "SELECT id FROM public.companies WHERE owner_user_id = %s AND is_active = TRUE ORDER BY id LIMIT 1",
        (int(user_id),),
    )
    return int(row["id"]) if row else None


def issue_access_token(user: dict, company_id: int | None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user["id"]),
        "user_id": user["id"],
        "email": user.get("email"),
        "company_id": company_id,
        "typ": "access",
        "iat": now,
        "exp": now + timedelta(minutes=ACCESS_TTL_MIN),
    }
    return jwt.encode(payload, _resolve_secret(), algorithm="HS256")


def issue_refresh_token(user: dict, company_id: int | None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user["id"]),
        "company_id": company_id,
        "typ": "refresh",
        "iat": now,
        "exp": now + timedelta(days=REFRESH_TTL_DAYS),
    }
    return jwt.encode(payload, _resolve_secret(), algorithm="HS256")


def set_refresh_cookie(resp, token: str):
    resp.set_cookie(
        COOKIE_NAME,
        token,
        max_age=REFRESH_TTL_DAYS * 86400,
        httponly=True,
        samesite="Lax",
        path="/",
    )
    return resp


def clear_refresh_cookie(resp):
    resp.set_cookie(COOKIE_NAME, "", max_age=0, httponly=True, path="/")
    return resp


def serialize_user(user: dict, company_id: int | None = None) -> dict:
    name = " ".join(
        p for p in [user.get("first_name"), user.get("last_name")] if p
    ).strip()
    return {
        "id": user["id"],
        "email": user.get("email"),
        "first_name": user.get("first_name"),
        "last_name": user.get("last_name"),
        "name": name or user.get("email"),
        "title": user.get("title") or "",
        "company_id": company_id,
    }


def authenticate(email: str, password: str) -> dict | None:
    """Email + password → users row (or None). Password hashes follow the
    production werkzeug format."""
    row = db_service.fetch_one(
        "SELECT * FROM public.users WHERE LOWER(TRIM(email)) = LOWER(TRIM(%s)) LIMIT 1",
        (email or "",),
    )
    if not row:
        return None
    if not check_password_hash(row.get("password_hash") or "", password or ""):
        return None
    if row.get("is_active") is False:
        return None
    return row


def login_user(email: str, password: str):
    user = authenticate(email, password)
    if not user:
        return None

    company_id = _primary_company_id(user["id"])
    token = issue_access_token(user, company_id)
    refresh = issue_refresh_token(user, company_id)

    try:
        db_service.execute_sql(
            "UPDATE public.users SET last_activity_at = NOW() WHERE id = %s",
            (user["id"],),
        )
    except Exception:
        pass

    body = {
        "ok": True,
        "token": token,
        "user": serialize_user(user, company_id),
        "company_id": company_id,
    }
    resp = jsonify(body)
    return set_refresh_cookie(resp, refresh)


def refresh_session():
    raw = request.cookies.get(COOKIE_NAME) or ""
    if not raw:
        return None
    try:
        payload = decode_jwt(raw)
    except Exception:
        return None
    if payload.get("typ") != "refresh":
        return None

    user = _user_row(int(payload["sub"]))
    if not user or user.get("is_active") is False:
        return None

    company_id = payload.get("company_id") or _primary_company_id(user["id"])
    token = issue_access_token(user, company_id)
    refresh = issue_refresh_token(user, company_id)

    resp = jsonify({
        "ok": True,
        "token": token,
        "user": serialize_user(user, company_id),
    })
    return set_refresh_cookie(resp, refresh)
