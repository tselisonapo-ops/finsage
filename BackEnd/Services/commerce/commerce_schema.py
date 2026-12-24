# BackEnd/Services/commerce/commerce_schema.py
"""
FinSage Commerce — company-schema DDL.

Creates ONLY the Commerce overlay tables inside each company schema
(finspher_ifrs_master → company_{id} conventions). The existing FinSage
inventory tables are REUSED, never duplicated:

    {schema}.inventory_items      ← master catalogue source for Commerce
    {schema}.inventory_layers     ← on-hand = SUM(qty_in − qty_out)
    {schema}.inventory_tx         ← stock movements (source='commerce')
    {schema}.inventory_tx_lines

Commerce adds these tables (idempotent, IF NOT EXISTS, legacy-safe — the
same DDL conventions used by db_service.initialize_company_schema):

    commerce_settings                company-level workspace config
    commerce_user_roles              Commerce role per user
    commerce_channels                marketplace connections
    commerce_channel_listings        SKU → external listing mapping
    commerce_orders                  consolidated marketplace orders
    commerce_order_items             order line items
    commerce_order_events            order status history
    commerce_stock_reservations      reserved quantities per order/line
    commerce_settlements             settlement batches
    commerce_settlement_lines        payout components
    commerce_sync_logs               synchronisation history
    commerce_audit_logs              Commerce-sensitive audit trail
"""

from __future__ import annotations

import logging

logger = logging.getLogger("finsage.commerce")

_ENSURED: set[int] = set()


def ensure_commerce_schema(db_service, company_id: int) -> bool:
    """Idempotently create Commerce tables in company_{id}. Safe to call on
    every request (fast no-op after the first success per process)."""
    company_id = int(company_id)
    if company_id in _ENSURED:
        return True

    schema = f"company_{company_id}"
    ddl = f"""

    -- ── commerce_settings ──────────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_settings (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        workspace_name TEXT NULL,
        default_currency TEXT NULL DEFAULT 'ZAR',
        timezone TEXT NULL DEFAULT 'Africa/Maseru',
        order_poll_minutes INT NOT NULL DEFAULT 5,
        inventory_sync_minutes INT NOT NULL DEFAULT 5,
        product_sync_minutes INT NOT NULL DEFAULT 30,
        sync_retry_policy TEXT NOT NULL DEFAULT 'exponential_backoff',
        account_mappings JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        notifications JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        updated_by INT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    -- ── commerce_user_roles ────────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_user_roles (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        user_id INT NOT NULL,
        role TEXT NOT NULL,
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        granted_by INT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE (company_id, user_id)
    );

    -- ── commerce_channels (marketplace connections) ────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_channels (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        provider TEXT NOT NULL,                       -- takealot|shopify|amazon|shein|makro|woocommerce
        seller_name TEXT NULL,
        status TEXT NOT NULL DEFAULT 'pending',       -- pending|connected|action_required|disconnected
        credential_vault_ref TEXT NULL,               -- encrypted-at-rest reference; NEVER store raw keys
        scopes JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        auto_sync BOOLEAN NOT NULL DEFAULT TRUE,
        last_synced_at TIMESTAMPTZ NULL,
        last_sync_status TEXT NULL,
        created_by INT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS {schema}_commerce_channels_company_idx
        ON {schema}.commerce_channels(company_id, provider);

    -- ── commerce_channel_listings (central SKU ↔ marketplace) ──
    CREATE TABLE IF NOT EXISTS {schema}.commerce_channel_listings (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        channel_id INT NOT NULL REFERENCES {schema}.commerce_channels(id) ON DELETE CASCADE,
        inventory_item_id INT NOT NULL REFERENCES {schema}.inventory_items(id),  -- REUSES existing item master
        external_product_id TEXT NULL,
        external_variant_id TEXT NULL,
        listing_status TEXT NOT NULL DEFAULT 'draft',  -- draft|published|needs_attention|archived
        external_price NUMERIC(18,4) NULL,
        channel_fees_pct NUMERIC(6,3) NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE (company_id, channel_id, inventory_item_id, external_variant_id)
    );

    -- ── commerce_orders ────────────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_orders (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        order_number TEXT NOT NULL,                   -- FinSage internal id (ORD-xxxxxxx)
        external_order_ref TEXT NULL,                 -- marketplace order id (NEVER globally unique alone)
        channel_id INT NULL REFERENCES {schema}.commerce_channels(id),
        provider TEXT NULL,
        customer_name TEXT NULL,
        customer_email TEXT NULL,
        destination TEXT NULL,
        currency TEXT NULL,
        total NUMERIC(18,2) NOT NULL DEFAULT 0,
        fees NUMERIC(18,2) NOT NULL DEFAULT 0,
        net NUMERIC(18,2) NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'pending',       -- pending|paid|processing|shipped|completed|cancelled
        fulfilment_status TEXT NULL,
        items_count INT NOT NULL DEFAULT 0,
        external_created_at TIMESTAMPTZ NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS {schema}_commerce_orders_company_idx
        ON {schema}.commerce_orders(company_id, created_at DESC);
    -- External id unique per company + provider + seller account context:
    CREATE UNIQUE INDEX IF NOT EXISTS {schema}_commerce_orders_ext_uniq
        ON {schema}.commerce_orders(company_id, provider, external_order_ref)
        WHERE external_order_ref IS NOT NULL AND external_order_ref <> '';

    CREATE TABLE IF NOT EXISTS {schema}.commerce_order_items (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        order_id INT NOT NULL REFERENCES {schema}.commerce_orders(id) ON DELETE CASCADE,
        inventory_item_id INT NULL REFERENCES {schema}.inventory_items(id),
        name TEXT NULL,
        sku TEXT NULL,
        qty NUMERIC(18,4) NOT NULL DEFAULT 0,
        unit_price NUMERIC(18,4) NOT NULL DEFAULT 0,
        line_total NUMERIC(18,2) NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    CREATE TABLE IF NOT EXISTS {schema}.commerce_order_events (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        order_id INT NOT NULL REFERENCES {schema}.commerce_orders(id) ON DELETE CASCADE,
        event TEXT NOT NULL,
        meta TEXT NULL,
        actor_user_id INT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS {schema}_commerce_order_events_idx
        ON {schema}.commerce_order_events(company_id, order_id, created_at);

    -- ── commerce_stock_reservations ────────────────────────────
    -- Overlay on the EXISTING inventory ledger: available =
    --   SUM(inventory_layers.qty_in − qty_out) − SUM(reservations.qty)
    CREATE TABLE IF NOT EXISTS {schema}.commerce_stock_reservations (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        inventory_item_id INT NOT NULL REFERENCES {schema}.inventory_items(id),
        order_id INT NULL REFERENCES {schema}.commerce_orders(id),
        qty NUMERIC(18,4) NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',        -- active|released|consumed
        source TEXT NOT NULL DEFAULT 'marketplace_order',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        released_at TIMESTAMPTZ NULL
    );
    CREATE INDEX IF NOT EXISTS {schema}_commerce_resv_idx
        ON {schema}.commerce_stock_reservations(company_id, inventory_item_id, status);

    -- ── commerce_settlements ───────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_settlements (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        channel_id INT NULL REFERENCES {schema}.commerce_channels(id),
        provider TEXT NULL,
        period_label TEXT NULL,
        gross NUMERIC(18,2) NOT NULL DEFAULT 0,
        fees NUMERIC(18,2) NOT NULL DEFAULT 0,
        net NUMERIC(18,2) NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'pending',       -- pending|reconciled|posted
        posted_journal_id INT NULL,
        reconciled_at TIMESTAMPTZ NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    CREATE TABLE IF NOT EXISTS {schema}.commerce_settlement_lines (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        settlement_id INT NOT NULL REFERENCES {schema}.commerce_settlements(id) ON DELETE CASCADE,
        line_type TEXT NULL,                          -- sale|fee|refund|adjustment|commission
        external_ref TEXT NULL,
        amount NUMERIC(18,2) NOT NULL DEFAULT 0,
        matched_tx_id INT NULL,
        matched BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    -- ── commerce_sync_logs ─────────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_sync_logs (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        channel_id INT NULL REFERENCES {schema}.commerce_channels(id) ON DELETE CASCADE,
        operation TEXT NOT NULL,                      -- orders|inventory|products|settlements
        trigger TEXT NOT NULL DEFAULT 'manual',       -- webhook|scheduled|manual
        status TEXT NOT NULL DEFAULT 'running',       -- running|success|failed|partial
        records_fetched INT NOT NULL DEFAULT 0,
        records_created INT NOT NULL DEFAULT 0,
        records_updated INT NOT NULL DEFAULT 0,
        records_failed INT NOT NULL DEFAULT 0,
        retry_count INT NOT NULL DEFAULT 0,
        error_detail TEXT NULL,
        started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        finished_at TIMESTAMPTZ NULL
    );

    -- ── commerce_audit_logs ────────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_audit_logs (
        id BIGSERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        actor_user_id INT NULL,
        action TEXT NOT NULL,
        entity_type TEXT NULL,
        entity_id TEXT NULL,
        detail JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        ip_address TEXT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS {schema}_commerce_audit_idx
        ON {schema}.commerce_audit_logs(company_id, created_at DESC);

    """

    try:
        db_service.execute_sql(ddl)
        _ENSURED.add(company_id)
        logger.info("Commerce schema ensured for company %s", company_id)
        return True
    except Exception:
        logger.exception("ensure_commerce_schema failed for company %s", company_id)
        return False


def record_commerce_audit(db_service, company_id: int, actor_user_id: int,
                          action: str, entity_type: str = "", entity_id: str = "",
                          detail: dict | None = None, ip_address: str = "") -> None:
    """Append-only audit helper. Never raises into the request path."""
    try:
        schema = f"company_{int(company_id)}"
        db_service.execute_sql(
            f"""
            INSERT INTO {schema}.commerce_audit_logs
                (actor_user_id, action, entity_type, entity_id, detail, ip_address)
            VALUES (%s, %s, %s, %s, %s::jsonb, %s)
            """,
            (
                int(actor_user_id or 0) or None,
                action,
                entity_type,
                str(entity_id or ""),
                (detail or {}) and __import__("json").dumps(detail, default=str) or "{}",
                ip_address or "",
            ),
        )
    except Exception:
        logger.exception("commerce audit write failed (company %s)", company_id)
