# BackEnd/Services/commerce/connectors/scheduler.py
"""
Connector engine background scheduler (spec §Phase 3 — "Scheduled
synchronisation" + "Error handling and retries").

A daemon thread that wakes every few seconds and:

  1. runs QUEUED sync jobs (manual "Sync now" / webhook follow-ups land
     here with status='queued');
  2. runs RETRY jobs — channels with next_retry_at in the past get their
     sync retried with exponential backoff (1 → 2 → 4 → … 30 min cap);
  3. runs SCHEDULED polls — connected channels with auto_sync on whose
     next_sync_at has passed are polled per the registry intervals.

All work goes through SyncRunner.run_sync, so scheduled, manual, retried
and webhook-triggered runs share one code path and one audit trail.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from datetime import datetime, timezone

from BackEnd.Services.db_service import db_service
from BackEnd.Services.commerce.connectors.connector_schema import ensure_connector_schema

logger = logging.getLogger("finsage.commerce.scheduler")

TICK_SECONDS = 2          # queued-job latency
SCHEDULE_TICKS = 8        # scheduled/retry scan every 8 ticks (16 s)

_state = {"thread": None, "stop": threading.Event(), "tick": 0}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _norm_ts(value) -> str:
    """Normalise a stored timestamp ('2026-12-24T09:00:00Z' or
    '2026-12-24 09:00:00') to the plain SQLite format for comparisons."""
    return str(value or "").replace("T", " ").replace("Z", "").strip()


def _companies_with_channels() -> list[int]:
    """Company schemas that exist on this host (sandbox data dir) and have
    a commerce_channels table with rows."""
    companies = []
    for path in Path(db_service.data_dir).glob("company_*.db"):
        token = path.stem
        try:
            db_service._ensure_attach(f"SELECT * FROM {token}.sqlite_master")
            row = db_service.fetch_one(
                f"SELECT company_id FROM {token}.commerce_channels LIMIT 1"
            )
            if row:
                companies.append(int(row["company_id"]))
        except Exception:
            continue
    return companies


def _run_queued_jobs(runner):
    """status='queued' sync logs — manual sync requests from the UI."""
    for path in Path(db_service.data_dir).glob("company_*.db"):
        token = path.stem
        try:
            db_service._ensure_attach(f"SELECT * FROM {token}.sqlite_master")
            jobs = db_service.fetch_all(
                f"""
                SELECT id, company_id, channel_id, operation FROM {token}.commerce_sync_logs
                WHERE status = 'queued' LIMIT 5
                """
            ) or []
        except Exception:
            continue
        for job in jobs:
            company_id = int(job["company_id"])
            schema = f"company_{company_id}"
            operations = [o for o in str(job.get("operation") or "orders").split(",") if o]
            runner.run_sync(
                company_id, int(job["channel_id"]), operations=operations,
                trigger="manual", existing_log_id=int(job["id"]),
            )


def _scan_scheduled(runner):
    """Auto-sync polls + retry queue for every company on this host."""
    for path in Path(db_service.data_dir).glob("company_*.db"):
        token = path.stem
        try:
            db_service._ensure_attach(f"SELECT * FROM {token}.sqlite_master")
            channels = db_service.fetch_all(
                f"""
                SELECT id, company_id, provider, auto_sync, status, next_sync_at, next_retry_at
                FROM {token}.commerce_channels
                WHERE status = 'connected' LIMIT 50
                """
            ) or []
        except Exception:
            continue

        now = _now()
        for ch in channels:
            company_id = int(ch["company_id"])
            cid = int(ch["id"])

            # 1) Retry queue (exponential backoff).
            if ch.get("next_retry_at") and _norm_ts(ch["next_retry_at"]) <= now:
                row = db_service.fetch_one(
                    f"SELECT company_id FROM {token}.commerce_channels WHERE company_id = %s AND id = %s",
                    (company_id, cid),
                )
                if row:
                    runner.run_sync(company_id, cid, operations=["orders", "inventory", "reprice"],
                                    trigger="retry")
                continue

            # 2) Scheduled poll (auto_sync enabled) — orders, inventory
            #    and the competitive repricing scan in one pass.
            if not ch.get("auto_sync"):
                continue
            if not ch.get("next_sync_at") or _norm_ts(ch["next_sync_at"]) <= now:
                runner.run_sync(company_id, cid, operations=["orders", "inventory", "reprice"],
                                trigger="scheduled")


def _loop():
    logger.info("connector engine scheduler started (tick=%ss)", TICK_SECONDS)
    from BackEnd.Services.commerce.connectors.sync_runner import SyncRunner

    runner = SyncRunner(db_service)
    while not _state["stop"].is_set():
        try:
            _state["tick"] += 1
            _run_queued_jobs(runner)
            if _state["tick"] % SCHEDULE_TICKS == 0:
                _scan_scheduled(runner)
        except Exception:
            logger.exception("scheduler tick failed")
        _state["stop"].wait(TICK_SECONDS)


def start_engine():
    """Idempotently start the background scheduler thread."""
    if _state["thread"] and _state["thread"].is_alive():
        return _state["thread"]
    _state["stop"].clear()
    t = threading.Thread(target=_loop, name="finsage-connector-engine", daemon=True)
    t.start()
    _state["thread"] = t
    return t


def stop_engine():
    _state["stop"].set()
