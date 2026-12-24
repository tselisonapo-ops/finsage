# BackEnd/Services/commerce/commerce_operations_schema.py
"""
FinSage Commerce — Phase 5 (Complete commerce operations) schema.

Adds the operations entities the fulfilment, returns and pricing
workflows need. Same DDL conventions as commerce_schema.py and
connector_schema.py: idempotent CREATE TABLE IF NOT EXISTS inside the
company schema, PostgreSQL-style authored and translated by the
sandbox/production SQL layer.

    commerce_fulfilments           warehouse fulfilment runs per order
    commerce_fulfilment_lines      per-SKU pick/pack/ship quantities
    commerce_returns               RMA cases (returns & refunds)
    commerce_return_lines          per-SKU return authorisations + receipts
    commerce_refunds               refund records linked to orders/RMAs
    commerce_price_rules           channel/product pricing rules
"""

from __future__ import annotations

import logging

logger = logging.getLogger("finsage.commerce")

_ENSURED: set[int] = set()


def ensure_operations_schema(db_service, company_id: int) -> bool:
    """Idempotently create the Phase 5 operations tables in company_{id}."""
    company_id = int(company_id)
    if company_id in _ENSURED:
        return True

    schema = f"company_{company_id}"
    ddl = f"""

    -- ── commerce_fulfilments ───────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_fulfilments (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        order_id INT NOT NULL,
        order_number TEXT NOT NULL,
        channel TEXT NULL,
        status TEXT NOT NULL DEFAULT 'awaiting',
        priority TEXT NOT NULL DEFAULT 'Normal',
        destination TEXT NULL,
        warehouse TEXT NULL DEFAULT 'Main warehouse',
        picker_user_id INT NULL,
        packed_user_id INT NULL,
        dispatched_user_id INT NULL,
        carrier TEXT NULL,
        tracking_number TEXT NULL,
        label_ref TEXT NULL,
        notes TEXT NULL,
        picked_at TIMESTAMPTZ NULL,
        packed_at TIMESTAMPTZ NULL,
        dispatched_at TIMESTAMPTZ NULL,
        completed_at TIMESTAMPTZ NULL,
        cancelled_at TIMESTAMPTZ NULL,
        cancel_reason TEXT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    -- ── commerce_fulfilment_lines ──────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_fulfilment_lines (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        fulfilment_id INT NOT NULL,
        order_item_id INT NULL,
        inventory_item_id INT NULL,
        sku TEXT NOT NULL,
        title TEXT NULL,
        qty_ordered INT NOT NULL DEFAULT 0,
        qty_picked INT NOT NULL DEFAULT 0,
        qty_packed INT NOT NULL DEFAULT 0,
        qty_shipped INT NOT NULL DEFAULT 0
    );

    CREATE INDEX IF NOT EXISTS {schema}_idx_fulfil_lines_fl
        ON {schema}.commerce_fulfilment_lines(fulfilment_id);

    -- ── commerce_returns ───────────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_returns (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        rma_number TEXT NOT NULL,
        order_id INT NOT NULL,
        order_number TEXT NOT NULL,
        channel TEXT NULL,
        status TEXT NOT NULL DEFAULT 'requested',
        reason TEXT NULL,
        resolution TEXT NOT NULL DEFAULT 'refund',
        customer_note TEXT NULL,
        internal_note TEXT NULL,
        restock BOOLEAN NOT NULL DEFAULT TRUE,
        currency TEXT NOT NULL DEFAULT 'ZAR',
        requested_total NUMERIC NOT NULL DEFAULT 0,
        refunded_total NUMERIC NOT NULL DEFAULT 0,
        requested_by INT NULL,
        decided_by INT NULL,
        requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        decided_at TIMESTAMPTZ NULL,
        completed_at TIMESTAMPTZ NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    -- ── commerce_return_lines ──────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_return_lines (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        return_id INT NOT NULL,
        order_item_id INT NULL,
        inventory_item_id INT NULL,
        sku TEXT NOT NULL,
        title TEXT NULL,
        unit_price NUMERIC NOT NULL DEFAULT 0,
        qty_returned INT NOT NULL DEFAULT 0,
        qty_received INT NOT NULL DEFAULT 0,
        item_condition TEXT NOT NULL DEFAULT 'resellable'
    );

    CREATE INDEX IF NOT EXISTS {schema}_idx_return_lines_rma
        ON {schema}.commerce_return_lines(return_id);

    -- ── commerce_refunds ───────────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_refunds (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        return_id INT NULL,
        order_id INT NOT NULL,
        order_number TEXT NOT NULL,
        channel TEXT NULL,
        amount NUMERIC NOT NULL DEFAULT 0,
        currency TEXT NOT NULL DEFAULT 'ZAR',
        method TEXT NOT NULL DEFAULT 'original_payment',
        provider_ref TEXT NULL,
        status TEXT NOT NULL DEFAULT 'recorded',
        reason TEXT NULL,
        processed_by INT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        processed_at TIMESTAMPTZ NULL
    );

    CREATE INDEX IF NOT EXISTS {schema}_idx_refunds_order
        ON {schema}.commerce_refunds(order_number);

    -- ── commerce_price_rules ───────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_price_rules (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        name TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT 'product',
        channel_id INT NULL,
        sku TEXT NULL,
        rule_type TEXT NOT NULL DEFAULT 'channel_price',
        price NUMERIC NOT NULL DEFAULT 0,
        compare_at NUMERIC NULL,
        starts_at TIMESTAMPTZ NULL,
        ends_at TIMESTAMPTZ NULL,
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        created_by INT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    CREATE INDEX IF NOT EXISTS {schema}_idx_price_rules_scope
        ON {schema}.commerce_price_rules(scope, sku);
    """

    for statement in [s for s in ddl.split(";") if s.strip()]:
        db_service.execute_sql(statement)

    logger.info("Phase 5 operations schema ensured for company_%s", company_id)
    _ENSURED.add(company_id)
    return True
