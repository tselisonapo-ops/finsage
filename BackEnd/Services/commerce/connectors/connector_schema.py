# BackEnd/Services/commerce/connectors/connector_schema.py
"""
Phase 3 connector-engine schema — extends the Phase 1/2 Commerce overlay.

Adds (idempotent, same DDL conventions as commerce_schema.py):

    commerce_webhook_events    verified inbound webhook events + processing state
    commerce_automation_rules  Automation Centre rules (run counters, toggles)
    commerce_stocktakes        stocktake sessions (count / review / approve)

and EXTENDS commerce_channels with connector-engine columns:
    environment, webhook_secret, credential_preview, last_error,
    consecutive_failures, next_retry_at, next_sync_at, credential_updated_at

Everything is created through db_service.execute_sql so it runs on the
production PostgreSQL service AND the sandbox adapter unchanged.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("finsage.commerce.connectors")

_ENSURED: set[int] = set()


def ensure_connector_schema(db_service, company_id: int) -> bool:
    company_id = int(company_id)
    if company_id in _ENSURED:
        return True
    schema = f"company_{company_id}"
    ddl = f"""

    -- ── commerce_webhook_events (Phase 3) ─────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_webhook_events (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        channel_id INT NULL,
        provider TEXT NULL,
        event_id TEXT NULL,
        event_type TEXT NULL,
        signature_valid BOOLEAN NOT NULL DEFAULT FALSE,
        payload TEXT NULL,
        processing_status TEXT NOT NULL DEFAULT 'received',  -- received|processed|failed|skipped
        error_detail TEXT NULL,
        attempts INT NOT NULL DEFAULT 0,
        received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        processed_at TIMESTAMPTZ NULL
    );
    CREATE INDEX IF NOT EXISTS {schema}_commerce_webhook_events_idx
        ON {schema}.commerce_webhook_events(company_id, received_at DESC);

    -- ── commerce_automation_rules (Automation Centre) ─────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_automation_rules (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        name TEXT NOT NULL,
        trigger TEXT NULL,
        action TEXT NULL,
        active BOOLEAN NOT NULL DEFAULT TRUE,
        runs INT NOT NULL DEFAULT 0,
        last_run_at TIMESTAMPTZ NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    -- ── commerce_stocktakes (count sessions) ──────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_stocktakes (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        reference TEXT NULL,
        location TEXT NULL,
        scope TEXT NULL,
        lines INT NOT NULL DEFAULT 0,
        counted INT NOT NULL DEFAULT 0,
        variance INT NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'counting',   -- counting|review|completed
        started_by INT NULL,
        started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        approved_at TIMESTAMPTZ NULL,
        approved_by INT NULL
    );

    """

    # Connector-engine columns on the EXISTING channels table (idempotent).
    alter_statements = [
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN environment TEXT NOT NULL DEFAULT 'provider_sandbox'",
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN webhook_secret TEXT NULL",
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN credential_preview TEXT NOT NULL DEFAULT '{{}}'",
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN last_error TEXT NULL",
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN consecutive_failures INT NOT NULL DEFAULT 0",
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN next_retry_at TIMESTAMPTZ NULL",
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN next_sync_at TIMESTAMPTZ NULL",
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN credential_updated_at TIMESTAMPTZ NULL",
        # Takealot connector spec (§4/§8): customer-selected sync modules,
        # last successful verification stamp, and the controlled stock-push
        # opt-in (read-only inventory by default).
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN sync_modules TEXT NULL",
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN last_verified_at TIMESTAMPTZ NULL",
        f"ALTER TABLE {schema}.commerce_channels ADD COLUMN stock_push_enabled BOOLEAN NOT NULL DEFAULT FALSE",
        # Marketplace-side stock mirror on channel listings (read-only
        # inventory sync, spec §8): the provider's own stock picture,
        # stored next to — never instead of — FinSage's ledger stock.
        f"ALTER TABLE {schema}.commerce_channel_listings ADD COLUMN external_stock INT NULL",
    ]

    try:
        db_service.execute_sql(ddl)
        for stmt in alter_statements:
            try:
                db_service.execute_sql(stmt)
            except Exception:
                pass  # column already exists
        _ENSURED.add(company_id)
        return True
    except Exception:
        logger.exception("connector schema ensure failed for company %s", company_id)
        return False
