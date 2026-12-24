# BackEnd/Services/commerce/commerce_auth_routes.py
"""
FinSage Commerce — auth blueprint.

The Commerce app's dedicated user authentication endpoints, hosted
inside the commerce package:

    POST /api/auth/login    email + password → access token + refresh cookie
    POST /api/auth/refresh  HttpOnly refresh cookie → new access token
    POST /api/auth/logout   clears the refresh cookie

The sandbox host (api_server.py at the workspace root) registers this
blueprint. On a production FinSage server whose api_server already
carries these routes inline, the blueprint is simply not registered —
the login_user / refresh_session / clear_refresh_cookie functions come
from commerce_auth_service.py either way.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request, make_response

from BackEnd.Services.commerce.sandbox.commerce_auth_middleware import _corsify
from BackEnd.Services.commerce.sandbox.commerce_auth_service import (
    clear_refresh_cookie,
    login_user,
    refresh_session,
)

commerce_auth_bp = Blueprint("commerce_auth", __name__)


@commerce_auth_bp.route("/api/auth/login", methods=["POST", "OPTIONS"])
def auth_login():
    if request.method == "OPTIONS":
        return _corsify(make_response("", 204))
    payload = request.get_json(silent=True) or {}
    result = login_user(str(payload.get("email") or ""),
                        str(payload.get("password") or ""))
    if result is None:
        return _corsify(make_response(
            jsonify({"ok": False, "error": "Invalid email or password"}), 401))
    return result


@commerce_auth_bp.route("/api/auth/refresh", methods=["POST", "OPTIONS"])
def auth_refresh():
    if request.method == "OPTIONS":
        return _corsify(make_response("", 204))
    result = refresh_session()
    if result is None:
        return _corsify(make_response(
            jsonify({"ok": False, "error": "No valid refresh session"}), 401))
    return result


@commerce_auth_bp.route("/api/auth/logout", methods=["POST", "OPTIONS"])
def auth_logout():
    resp = make_response(jsonify({"ok": True}))
    return clear_refresh_cookie(resp)
