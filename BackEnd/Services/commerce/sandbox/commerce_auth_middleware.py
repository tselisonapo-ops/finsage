# BackEnd/Services/commerce/commerce_auth_middleware.py
"""
FinSage Commerce — auth middleware shim for SANDBOX HOSTING.

Implements the SAME surface the commerce package imports:

    _corsify(resp)                     — CORS headers (same-origin here)
    require_auth(require_company=...)  — authenticate-only mode used by
                                         require_commerce_access

On a production FinSage server this module is never imported: the
canonical BackEnd.Services.auth_middleware already exposes _corsify and
require_auth and is used directly. In the hosted sandbox,
sandbox.install() wires this implementation behind the canonical import
path so commerce_access.py runs unchanged.
"""

from __future__ import annotations

import json
from functools import wraps

from flask import request, jsonify, g, make_response, current_app

from BackEnd.Services.commerce.sandbox.commerce_auth_service import decode_jwt
from BackEnd.Services.db_service import db_service


def _corsify(resp):
    origin = request.headers.get("Origin")
    if origin:
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Credentials"] = "true"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    return resp


def require_auth(_f=None, *, require_company: bool = True):
    """Authenticate the Bearer token and load the user. In the Commerce
    blueprint it is always called with require_company=False — company
    resolution is owned by commerce_access.resolve_user_company()."""

    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if request.method == "OPTIONS":
                return _corsify(make_response("", 204))

            auth_header = request.headers.get("Authorization", "")
            if not auth_header.startswith("Bearer "):
                return _corsify(make_response(
                    jsonify({"error": "Missing or invalid Authorization header"}), 401
                ))

            token = auth_header.split(" ", 1)[1].strip()
            try:
                payload = decode_jwt(token)
            except Exception:
                return _corsify(make_response(
                    jsonify({"error": "Invalid or expired token"}), 401
                ))

            user_id = payload.get("sub") or payload.get("user_id")
            try:
                user_id = int(user_id)
            except Exception:
                return _corsify(make_response(
                    jsonify({"error": "Invalid token payload"}), 401
                ))

            account = db_service.fetch_one(
                "SELECT id, email, first_name, last_name, title, is_active "
                "FROM public.users WHERE id = %s LIMIT 1",
                (user_id,),
            )
            if not account:
                return _corsify(make_response(
                    jsonify({"error": "Invalid or inactive account"}), 401
                ))
            if account.get("is_active") is False:
                return _corsify(make_response(
                    jsonify({"error": "Account is inactive"}), 403
                ))

            g.user_id = user_id
            request.jwt_payload = payload

            try:
                db_service.execute_sql(
                    "UPDATE public.users SET last_activity_at = NOW() WHERE id = %s",
                    (user_id,),
                )
            except Exception:
                current_app.logger.exception("Failed to update last_activity_at")

            base = dict(account)
            base["user_role"] = "owner"  # sandbox users are workspace owners
            g.current_user = base

            rv = f(*args, **kwargs)
            return _corsify(make_response(rv))

        return wrapper

    if _f is None:
        return decorator
    return decorator(_f)
