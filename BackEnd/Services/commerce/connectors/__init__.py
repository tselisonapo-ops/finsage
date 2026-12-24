# BackEnd/Services/commerce/connectors/__init__.py
"""FinSage Commerce — Phase 3 marketplace connector engine.

Reusable integration framework per the Product Design & Development
Blueprint (Phase 3 — Marketplace connector engine):

    registry.py      provider catalogue + capability metadata
    vault.py         encrypted credential store (vault refs only)
    connector_schema Phase 3 DDL (webhook events, sync columns, …)
    base.py          standard connector contract
    adapters.py      Takealot / Shopify / WooCommerce / Amazon / SHEIN / Makro
    sync_runner.py   synchronisation runs with retries + reconciliation
    webhooks.py      webhook intake (HMAC-verified) + event processing
    scheduler.py     background engine: scheduled sync, retries, queues
"""

from BackEnd.Services.commerce.connectors.registry import PROVIDER_REGISTRY  # noqa: F401
