# BackEnd/Services/commerce/connectors/webhooks.py
"""
Webhook processing (spec §Phase 3 — "Webhook processing").

Providers POST signed events to the public endpoint

    POST /api/commerce/webhooks/<provider>/<channel_id>

The intake layer (commerce_connector_routes) verifies the HMAC-SHA256
signature against the channel's webhook_secret, stores the raw event in
commerce_webhook_events (idempotent by event_id) and hands it to
process_webhook_event() — which maps the event to a targeted connector
sync (order.created → orders pull, offer.updated → inventory push, …).
Failed processing retries with backoff through the scheduler.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging

from BackEnd.Services.db_service import db_service

logger = logging.getLogger("finsage.commerce.webhooks")

# Event type → connector operations (sync_runner.run_sync understands).
EVENT_OPERATION_MAP = {
    "order.created": ["orders"],
    "order.updated": ["orders"],
    "product.updated": ["products"],
    "offer.updated": ["inventory"],
}


def verify_signature(secret: str, raw_body: bytes, signature_header: str) -> bool:
    """HMAC-SHA256 over the raw body — constant-time compare."""
    if not secret or not signature_header:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    given = signature_header.strip().lower().replace("sha256=", "")
    return hmac.compare_digest(expected, given)


def record_event(company_id: int, channel_id: int, provider: str,
                 event_id: str, event_type: str, payload: dict,
                 signature_valid: bool) -> int:
    """Store the event (idempotent per channel+event_id). Returns row id
    (or the existing one when the event is a duplicate)."""
    schema = f"company_{int(company_id)}"
    if event_id:
        existing = db_service.fetch_one(
            f"""
            SELECT id FROM {schema}.commerce_webhook_events
            WHERE company_id = %s AND provider = %s AND event_id = %s LIMIT 1
            """,
            (int(company_id), provider, str(event_id)),
        )
        if existing:
            return int(existing["id"])
    row = db_service.fetch_one(
        f"""
        INSERT INTO {schema}.commerce_webhook_events
            (channel_id, provider, event_id, event_type, signature_valid,
             payload, processing_status)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (int(channel_id) or None, provider, str(event_id or ""),
         str(event_type or "unknown"), bool(signature_valid),
         json.dumps(payload, default=str)[:4000],
         "received" if signature_valid else "skipped"),
    )
    return int((row or {}).get("id") or 0)


def process_webhook_event(company_id: int, event_id_row: int) -> dict:
    """Map a verified event to its targeted sync. Reuses SyncRunner so the
    same import pipeline (orders, reservations, listings) runs as for
    scheduled polls — webhooks just make it instant."""
    schema = f"company_{int(company_id)}"
    ev = db_service.fetch_one(
        f"SELECT * FROM {schema}.commerce_webhook_events WHERE company_id = %s AND id = %s LIMIT 1",
        (int(company_id), int(event_id_row)),
    ) or {}
    if not ev or not ev.get("signature_valid"):
        return {"ok": False, "error": "event missing or signature invalid"}

    channel_id = ev.get("channel_id")
    event_type = str(ev.get("event_type") or "")
    operations = EVENT_OPERATION_MAP.get(event_type)
    if not operations:
        db_service.execute_sql(
            f"""
            UPDATE {schema}.commerce_webhook_events
            SET processing_status = 'skipped', error_detail = 'no operation mapped',
                processed_at = NOW(), attempts = attempts + 1
            WHERE id = %s
            """,
            (int(event_id_row),),
        )
        return {"ok": True, "processed": False, "reason": "unmapped event"}

    if not channel_id:
        db_service.execute_sql(
            f"""
            UPDATE {schema}.commerce_webhook_events
            SET processing_status = 'failed', error_detail = 'event has no channel',
                processed_at = NOW(), attempts = attempts + 1
            WHERE id = %s
            """,
            (int(event_id_row),),
        )
        return {"ok": False, "error": "no channel on event"}

    from BackEnd.Services.commerce.connectors.sync_runner import SyncRunner
    try:
        result = SyncRunner(db_service).run_sync(
            int(company_id), int(channel_id), operations=operations,
            trigger="webhook",
        )
    except Exception as exc:
        db_service.execute_sql(
            f"""
            UPDATE {schema}.commerce_webhook_events
            SET processing_status = 'failed', error_detail = %s,
                attempts = attempts + 1
            WHERE id = %s
            """,
            (str(exc)[:400], int(event_id_row)),
        )
        return {"ok": False, "error": str(exc)}

    status = "processed" if result.get("ok") else "failed"
    db_service.execute_sql(
        f"""
        UPDATE {schema}.commerce_webhook_events
        SET processing_status = %s, error_detail = %s,
            processed_at = NOW(), attempts = attempts + 1
        WHERE id = %s
        """,
        (status, (result.get("error") or "; ".join(result.get("errors") or ""))[:400] or None,
         int(event_id_row)),
    )
    return {"ok": bool(result.get("ok")), "processed": True, "sync": result}
