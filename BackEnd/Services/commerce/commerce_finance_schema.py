# BackEnd/Services/commerce/commerce_finance_schema.py
"""
FinSage Commerce — Phase 6 (Financial integration) schema.

Same DDL conventions as commerce_schema.py / operations_schema.py:
idempotent CREATE TABLE IF NOT EXISTS inside the company schema,
PostgreSQL-style authored and translated by the sandbox/production SQL
layer. Also extends commerce_settlements / commerce_settlement_lines with
the columns the reconciliation and GL workflows need (idempotent ALTERs).

Financial integration tables:

    commerce_fee_events               expected per-order fee breakdown
                                      (commission, fulfilment, transaction,
                                      advertising) computed by the fee
                                      engine from the provider schedule
    commerce_reconciliation_exceptions  exception queue — unmatched
                                      settlement lines and amount
                                      variances waiting on finance
    commerce_gl_account_mappings      company-specific Commerce → GL
                                      account mapping (approval-controlled
                                      posting follows THESE accounts)
    commerce_gl_journals              posted journal headers (idempotent:
                                      UNIQUE per journal_type + source)
    commerce_gl_journal_lines         balanced journal lines

Competitive repricing tables (the "match the competitor, respect the
costs" pricing engine — spec Phase 8 intelligence pulled forward at
product-owner request):

    commerce_competitor_offers        competitor offers observed per
                                      platform (same listing/SKU, same
                                      marketplace) with price history stamp
    commerce_reprice_rules            repricing rules — strategy, undercut,
                                      margin floor, max change guard
    commerce_reprice_events           every evaluation: applied, proposed,
                                      blocked by cost floor / max change,
                                      or pushed to the channel
"""

from __future__ import annotations

import logging

logger = logging.getLogger("finsage.commerce")

_ENSURED: set[int] = set()


def ensure_finance_schema(db_service, company_id: int) -> bool:
    """Idempotently create the Phase 6 finance + repricing tables."""
    company_id = int(company_id)
    if company_id in _ENSURED:
        return True

    schema = f"company_{company_id}"
    ddl = f"""

    -- ── commerce_fee_events (Phase 6 fee engine) ───────────────
    -- Expected marketplace fee breakdown per order. Written at order
    -- import from the provider fee schedule; matched against real
    -- settlement fee lines during reconciliation.
    CREATE TABLE IF NOT EXISTS {schema}.commerce_fee_events (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        order_id INT NOT NULL,
        order_number TEXT NOT NULL,
        provider TEXT NULL,
        external_order_ref TEXT NULL,
        fee_type TEXT NOT NULL,           -- commission|fulfilment|transaction|advertising|other
        basis_amount NUMERIC(18,2) NOT NULL DEFAULT 0,
        rate NUMERIC(9,5) NULL,
        amount NUMERIC(18,2) NOT NULL DEFAULT 0,
        currency TEXT NOT NULL DEFAULT 'ZAR',
        status TEXT NOT NULL DEFAULT 'expected',   -- expected|invoiced|reconciled
        settlement_line_id INT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS {schema}_idx_fee_events_order
        ON {schema}.commerce_fee_events(company_id, order_id);
    CREATE INDEX IF NOT EXISTS {schema}_idx_fee_events_type
        ON {schema}.commerce_fee_events(company_id, fee_type, status);

    -- ── commerce_reconciliation_exceptions (Phase 6) ───────────
    -- Settlement differences enter the exception queue (spec §5 —
    -- "Settlement differences should enter an exception queue").
    CREATE TABLE IF NOT EXISTS {schema}.commerce_reconciliation_exceptions (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        settlement_id INT NULL,
        settlement_line_id INT NULL,
        provider TEXT NULL,
        reason TEXT NOT NULL DEFAULT 'unmatched',
                 -- unmatched|amount_variance|missing_order|duplicate_refund|manual_review
        external_ref TEXT NULL,
        line_type TEXT NULL,
        expected_amount NUMERIC(18,2) NULL,
        reported_amount NUMERIC(18,2) NULL,
        detail TEXT NULL,
        status TEXT NOT NULL DEFAULT 'open',       -- open|resolved|accepted|written_off
        resolved_by INT NULL,
        resolution_note TEXT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        resolved_at TIMESTAMPTZ NULL
    );
    CREATE INDEX IF NOT EXISTS {schema}_idx_recon_exc_status
        ON {schema}.commerce_reconciliation_exceptions(company_id, status, created_at DESC);

    -- ── commerce_gl_account_mappings (Phase 6) ─────────────────
    -- GL posting follows company-specific account mappings (spec §5 —
    -- never post without configured mappings and approval).
    CREATE TABLE IF NOT EXISTS {schema}.commerce_gl_account_mappings (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        mapping_key TEXT NOT NULL,        -- revenue|commission|fulfilment|advertising|transaction|fees_other|refunds|marketplace_receivable|settlement_clearing
        account_code TEXT NOT NULL,
        account_name TEXT NOT NULL,
        updated_by INT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE (company_id, mapping_key)
    );

    -- ── commerce_gl_journals (Phase 6) ─────────────────────────
    -- Idempotent postings: one settlement approves → ONE journal.
    -- UNIQUE (company_id, journal_type, source_id) makes re-approval
    -- attempts no-ops (accounting postings MUST be idempotent).
    CREATE TABLE IF NOT EXISTS {schema}.commerce_gl_journals (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        journal_no TEXT NOT NULL,
        journal_type TEXT NOT NULL DEFAULT 'settlement',  -- settlement|refund|fee_adjustment
        source_id INT NULL,
        source_label TEXT NULL,
        memo TEXT NULL,
        total_debit NUMERIC(18,2) NOT NULL DEFAULT 0,
        total_credit NUMERIC(18,2) NOT NULL DEFAULT 0,
        currency TEXT NOT NULL DEFAULT 'ZAR',
        status TEXT NOT NULL DEFAULT 'posted',
        posted_by INT NULL,
        posted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE UNIQUE INDEX IF NOT EXISTS {schema}_gl_journal_source_uniq
        ON {schema}.commerce_gl_journals(company_id, journal_type, source_id);

    CREATE TABLE IF NOT EXISTS {schema}.commerce_gl_journal_lines (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        journal_id INT NOT NULL,
        line_no INT NOT NULL DEFAULT 1,
        account_code TEXT NOT NULL,
        account_name TEXT NULL,
        debit NUMERIC(18,2) NOT NULL DEFAULT 0,
        credit NUMERIC(18,2) NOT NULL DEFAULT 0,
        memo TEXT NULL
    );
    CREATE INDEX IF NOT EXISTS {schema}_gl_journal_lines_j
        ON {schema}.commerce_gl_journal_lines(journal_id);

    -- ═══ Competitive repricing (Phase 8 intelligence — early) ═══

    -- ── commerce_competitor_offers ─────────────────────────────
    -- Competitor offers observed on the SAME platform for the same
    -- listing/SKU ("party B reduces their blender price on Takealot").
    CREATE TABLE IF NOT EXISTS {schema}.commerce_competitor_offers (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        channel_id INT NULL,
        provider TEXT NOT NULL,
        our_sku TEXT NULL,
        our_listing_id INT NULL,
        competitor_name TEXT NULL,
        competitor_offer_id TEXT NULL,
        title TEXT NULL,
        price NUMERIC(18,2) NOT NULL DEFAULT 0,
        previous_price NUMERIC(18,2) NULL,
        price_changed_at TIMESTAMPTZ NULL,
        match_method TEXT NOT NULL DEFAULT 'auto',  -- auto|manual
        match_status TEXT NOT NULL DEFAULT 'exact', -- exact|similar|ignored
        url TEXT NULL,
        observed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS {schema}_idx_comp_offers_sku
        ON {schema}.commerce_competitor_offers(company_id, provider, our_sku);
    CREATE UNIQUE INDEX IF NOT EXISTS {schema}_comp_offers_uniq
        ON {schema}.commerce_competitor_offers(company_id, provider, competitor_offer_id);

    -- ── commerce_reprice_rules ─────────────────────────────────
    CREATE TABLE IF NOT EXISTS {schema}.commerce_reprice_rules (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        name TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT 'channel',      -- global|channel|product
        channel_id INT NULL,
        sku TEXT NULL,
        strategy TEXT NOT NULL DEFAULT 'match',     -- match|undercut_pct|undercut_amount
        undercut_value NUMERIC(18,2) NOT NULL DEFAULT 0,
        min_margin_pct NUMERIC(6,2) NOT NULL DEFAULT 10,   -- floor over cost
        min_price NUMERIC(18,2) NULL,               -- absolute floor override
        max_change_pct NUMERIC(6,2) NOT NULL DEFAULT 20,   -- per-scan guard
        follow_rises BOOLEAN NOT NULL DEFAULT FALSE,
        auto_apply BOOLEAN NOT NULL DEFAULT TRUE,   -- FALSE → propose only
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        created_by INT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS {schema}_idx_reprice_rules_scope
        ON {schema}.commerce_reprice_rules(company_id, is_active);

    -- ── commerce_reprice_events ────────────────────────────────
    -- Every evaluation is recorded: applied, proposed, blocked by the
    -- cost floor or the max-change guard, or failed at the channel.
    CREATE TABLE IF NOT EXISTS {schema}.commerce_reprice_events (
        id SERIAL PRIMARY KEY,
        company_id INT NOT NULL DEFAULT {company_id},
        rule_id INT NULL,
        listing_id INT NULL,
        channel_id INT NULL,
        provider TEXT NULL,
        sku TEXT NOT NULL,
        product_name TEXT NULL,
        competitor_name TEXT NULL,
        competitor_price NUMERIC(18,2) NULL,
        our_cost NUMERIC(18,2) NULL,
        old_price NUMERIC(18,2) NULL,
        proposed_price NUMERIC(18,2) NULL,
        applied_price NUMERIC(18,2) NULL,
        action TEXT NOT NULL,             -- applied|applied_floor|proposed|blocked_floor|blocked_max_change|no_change|failed
        reason TEXT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS {schema}_idx_reprice_events_recent
        ON {schema}.commerce_reprice_events(company_id, created_at DESC);
    """

    alter_statements = [
        # Settlement reconciliation + GL workflow columns.
        f"ALTER TABLE {schema}.commerce_settlements ADD COLUMN expected_net NUMERIC(18,2) NULL",
        f"ALTER TABLE {schema}.commerce_settlements ADD COLUMN matched_lines INT NOT NULL DEFAULT 0",
        f"ALTER TABLE {schema}.commerce_settlements ADD COLUMN exception_count INT NOT NULL DEFAULT 0",
        f"ALTER TABLE {schema}.commerce_settlements ADD COLUMN received_at TIMESTAMPTZ NULL",
        f"ALTER TABLE {schema}.commerce_settlements ADD COLUMN approved_by INT NULL",
        f"ALTER TABLE {schema}.commerce_settlements ADD COLUMN approved_at TIMESTAMPTZ NULL",
        f"ALTER TABLE {schema}.commerce_settlements ADD COLUMN notes TEXT NULL",
        f"ALTER TABLE {schema}.commerce_settlements ADD COLUMN updated_at TIMESTAMPTZ NULL",
        # Fee categorisation on settlement lines.
        f"ALTER TABLE {schema}.commerce_settlement_lines ADD COLUMN fee_category TEXT NULL",
        f"ALTER TABLE {schema}.commerce_settlement_lines ADD COLUMN occurred_at TIMESTAMPTZ NULL",
    ]

    try:
        db_service.execute_sql(ddl)
        for stmt in alter_statements:
            try:
                db_service.execute_sql(stmt)
            except Exception:
                pass  # column already exists
        _ENSURED.add(company_id)
        logger.info("Phase 6 finance schema ensured for company_%s", company_id)
        return True
    except Exception:
        logger.exception("ensure_finance_schema failed for company %s", company_id)
        return False
