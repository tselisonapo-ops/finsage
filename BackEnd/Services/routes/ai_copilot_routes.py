
"""
BackEnd/Services/routes/ai_copilot_routes.py

Flask blueprint exposing the Gemini-powered FinSage AI Financial Copilot:
  GET  /api/companies/<cid>/ai-copilot/status
  POST /api/companies/<cid>/ai-copilot/chat
  POST /api/companies/<cid>/ai-copilot/chat/stream
  POST /api/companies/<cid>/ai-copilot/brief
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from flask import (
    Blueprint,
    Response,
    current_app,
    jsonify,
    request,
    stream_with_context,
)

from BackEnd.Services.ai_copilot_service import (
    generate_executive_brief,
    get_copilot_status,
    run_copilot_chat,
    stream_copilot_chat,
)
from BackEnd.Services.auth_middleware import require_auth
from BackEnd.Services.db_service import db_service


ai_copilot_bp = Blueprint("ai_copilot", __name__)


def _parse_chat_payload(
    body: Dict[str, Any],
) -> tuple[
    str,
    Optional[str],
    Optional[str],
    Optional[Dict[str, Any]],
    list[Dict[str, Any]],
]:
    message = str(body.get("message") or "").strip()
    previous_interaction_id = (
        str(body.get("previous_interaction_id") or "").strip() or None
    )
    screen_context = str(body.get("screen_context") or "").strip() or None

    attachment = body.get("attachment")
    if not isinstance(attachment, dict):
        attachment = None

    conversation_history = body.get("conversation_history") or []

    if not isinstance(conversation_history, list):
        conversation_history = []

    conversation_history = [
        item for item in conversation_history[-12:]
        if isinstance(item, dict)
        and item.get("role") in ("user", "assistant")
        and isinstance(item.get("text"), str)
    ]

    return (
        message,
        previous_interaction_id,
        screen_context,
        attachment,
        conversation_history,
    )

@ai_copilot_bp.route(
    "/api/companies/<int:company_id>/ai-copilot/status",
    methods=["GET", "OPTIONS"],
)
@require_auth
def ai_copilot_status(company_id: int):
    return jsonify(get_copilot_status()), 200


@ai_copilot_bp.route(
    "/api/companies/<int:company_id>/ai-copilot/chat",
    methods=["POST", "OPTIONS"],
)
@require_auth
def ai_copilot_chat(company_id: int):
    body = request.get_json(silent=True) or {}

    if not isinstance(body, dict):
        return jsonify({
            "ok": False,
            "error": "Invalid request body",
        }), 400

    (
        message,
        previous_interaction_id,
        screen_context,
        attachment,
        conversation_history,
    ) = _parse_chat_payload(body)

    if not message:
        return jsonify({
            "ok": False,
            "error": "Message is required",
        }), 400

    try:
        result = run_copilot_chat(
            db_service,
            company_id,
            message,
            previous_interaction_id=previous_interaction_id,
            screen_context=screen_context,
            attachment=attachment,
            conversation_history=conversation_history,
        )
        return jsonify(result), 200

    except RuntimeError:
        current_app.logger.exception(
            "[AI_COPILOT] AI provider configuration/runtime failure for company_id=%s",
            company_id,
        )
        return jsonify({
            "ok": False,
            "error": "AI Copilot is not currently available. Check the AI provider configuration.",
            "code": "AI_PROVIDER_NOT_CONFIGURED",
        }), 503

    except ValueError as exc:
        return jsonify({
            "ok": False,
            "error": str(exc),
        }), 400

    except Exception:
        current_app.logger.exception(
            "[AI_COPILOT] Chat failed for company_id=%s",
            company_id,
        )
        return jsonify({
            "ok": False,
            "error": "AI Copilot encountered an unexpected error. Please try again.",
        }), 502


@ai_copilot_bp.route(
    "/api/companies/<int:company_id>/ai-copilot/chat/stream",
    methods=["POST", "OPTIONS"],
)
@require_auth
def ai_copilot_chat_stream(company_id: int):
    body = request.get_json(silent=True) or {}

    if not isinstance(body, dict):
        return jsonify({
            "ok": False,
            "error": "Invalid request body",
        }), 400

    (
        message,
        previous_interaction_id,
        screen_context,
        attachment,
        conversation_history,
    ) = _parse_chat_payload(body)

    if not message:
        return jsonify({
            "ok": False,
            "error": "Message is required",
        }), 400

    def generate():
        try:
            for item in stream_copilot_chat(
                db_service,
                company_id,
                message,
                previous_interaction_id=previous_interaction_id,
                screen_context=screen_context,
                attachment=attachment,
                conversation_history=conversation_history,
            ):
                yield f"data: {json.dumps(item, default=str)}\n\n"
        except RuntimeError:
            current_app.logger.exception(
                "[AI_COPILOT] Stream configuration/runtime failure for company_id=%s",
                company_id,
            )
            yield (
                "data: "
                + json.dumps({
                    "type": "error",
                    "error": "AI Copilot is not currently available.",
                    "code": "AI_PROVIDER_NOT_CONFIGURED",
                })
                + "\n\n"
            )

        except ValueError as exc:
            yield (
                "data: "
                + json.dumps({
                    "type": "error",
                    "error": str(exc),
                })
                + "\n\n"
            )

        except Exception:
            current_app.logger.exception(
                "[AI_COPILOT] Stream failed for company_id=%s",
                company_id,
            )
            yield (
                "data: "
                + json.dumps({
                    "type": "error",
                    "error": "AI Copilot encountered an unexpected error. Please try again.",
                })
                + "\n\n"
            )

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@ai_copilot_bp.route(
    "/api/companies/<int:company_id>/ai-copilot/brief",
    methods=["POST", "OPTIONS"],
)
@require_auth
def ai_copilot_brief(company_id: int):
    body = request.get_json(silent=True) or {}

    if not isinstance(body, dict):
        return jsonify({
            "ok": False,
            "error": "Invalid request body",
        }), 400

    preset = str(body.get("preset") or "ytd").strip().lower()

    allowed_presets = {
        "this_month",
        "prev_month",
        "this_quarter",
        "prev_quarter",
        "ytd",
        "this_year",
        "prev_year",
    }

    if preset not in allowed_presets:
        preset = "ytd"

    try:
        result = generate_executive_brief(
            db_service,
            company_id,
            preset=preset,
        )
        return jsonify(result), 200

    except RuntimeError:
        current_app.logger.exception(
            "[AI_COPILOT] Brief configuration/runtime failure for company_id=%s",
            company_id,
        )
        return jsonify({
            "ok": False,
            "error": "Executive brief generation is not currently available.",
            "code": "AI_PROVIDER_NOT_CONFIGURED",
        }), 503

    except ValueError as exc:
        return jsonify({
            "ok": False,
            "error": str(exc),
        }), 404

    except Exception:
        current_app.logger.exception(
            "[AI_COPILOT] Executive brief failed for company_id=%s",
            company_id,
        )
        return jsonify({
            "ok": False,
            "error": "Executive brief generation encountered an unexpected error.",
        }), 502
