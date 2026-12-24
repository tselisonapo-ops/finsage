# BackEnd/Services/commerce/connectors/registry.py
"""
Connector registry — the standard connector architecture (spec §Phase 3).

Every marketplace is described ONCE here: the credential fields the
connection wizard collects, the operations the adapter supports, default
sync intervals and webhook capabilities. The wizard UI, the vault, the
sync runner and the monitoring screens all read this registry — adding a
marketplace (Phase 4 / Phase 7) means adding an adapter + one registry
entry.
"""

from __future__ import annotations

PROVIDER_REGISTRY = {
    "takealot": {
        "name": "Takealot",
        "region": "South Africa",
        "description": "Takealot Seller API — South Africa's largest marketplace.",
        "capabilities": ["orders", "listings", "inventory_push", "settlements"],
        "auth_type": "api_key",
        "credential_fields": [
            {"key": "api_key", "label": "Seller API key", "secret": True,
             "placeholder": "Paste your Takealot Seller API key"},
        ],
        "webhooks": True,
        "webhook_events": ["order.created", "order.updated", "offer.updated"],
        "intervals": {"orders": 5, "inventory_push": 5, "products": 30},
        "supports_settlements": True,
        "phase": 4,
    },
    "shopify": {
        "name": "Shopify",
        "region": "Global",
        "description": "Shopify Admin API — storefront, products, orders and refunds.",
        "capabilities": ["orders", "listings", "inventory_push", "products"],
        "auth_type": "access_token",
        "credential_fields": [
            {"key": "store_domain", "label": "Store domain", "secret": False,
             "placeholder": "your-store.myshopify.com"},
            {"key": "access_token", "label": "Admin API access token", "secret": True,
             "placeholder": "shpat_••••••••••••••••••••••••"},
        ],
        "webhooks": True,
        "webhook_events": ["order.created", "order.updated", "product.updated"],
        "intervals": {"orders": 5, "inventory_push": 5, "products": 30},
        "supports_settlements": False,
        "phase": 4,
    },
    "woocommerce": {
        "name": "WooCommerce",
        "region": "Global (self-hosted)",
        "description": "WooCommerce REST API — self-hosted storefront integration.",
        "capabilities": ["orders", "listings", "inventory_push"],
        "auth_type": "consumer_key",
        "credential_fields": [
            {"key": "store_url", "label": "Store URL", "secret": False,
             "placeholder": "https://shop.example.com"},
            {"key": "consumer_key", "label": "Consumer key", "secret": True,
             "placeholder": "ck_••••••••••••••••••••••••"},
            {"key": "consumer_secret", "label": "Consumer secret", "secret": True,
             "placeholder": "cs_••••••••••••••••••••••••"},
        ],
        "webhooks": True,
        "webhook_events": ["order.created", "order.updated"],
        "intervals": {"orders": 5, "inventory_push": 5, "products": 30},
        "supports_settlements": False,
        "phase": 4,
    },
    "amazon": {
        "name": "Amazon SP-API",
        "region": "Global",
        "description": "Amazon Selling Partner API — Phase 7 marketplace expansion.",
        "capabilities": ["orders", "inventory_push", "settlements"],
        "auth_type": "oauth",
        "credential_fields": [
            {"key": "client_id", "label": "LWA client ID", "secret": False,
             "placeholder": "amzn1.application-oa2-client.…"},
            {"key": "client_secret", "label": "LWA client secret", "secret": True,
             "placeholder": "amzn1.oa2-cs.v1.…"},
            {"key": "refresh_token", "label": "Refresh token", "secret": True,
             "placeholder": "Atzr|IwEBI…"},
        ],
        "webhooks": False,
        "webhook_events": [],
        "intervals": {"orders": 15, "inventory_push": 15, "products": 60},
        "supports_settlements": True,
        "phase": 7,
    },
    "shein": {
        "name": "SHEIN Open Platform",
        "region": "Global",
        "description": "SHEIN Open Platform — Phase 7 marketplace expansion.",
        "capabilities": ["orders", "listings"],
        "auth_type": "oauth",
        "credential_fields": [
            {"key": "app_key", "label": "App key", "secret": False, "placeholder": "Open platform app key"},
            {"key": "app_secret", "label": "App secret", "secret": True, "placeholder": "Open platform secret"},
        ],
        "webhooks": False,
        "webhook_events": [],
        "intervals": {"orders": 15, "inventory_push": 15, "products": 60},
        "supports_settlements": False,
        "phase": 7,
    },
    "makro": {
        "name": "Makro Marketplace",
        "region": "South Africa",
        "description": "Makro Marketplace — subject to approved seller API access.",
        "capabilities": ["orders", "listings"],
        "auth_type": "api_key",
        "credential_fields": [
            {"key": "seller_token", "label": "Seller token", "secret": True,
             "placeholder": "Issued after approved seller API access"},
        ],
        "webhooks": False,
        "webhook_events": [],
        "intervals": {"orders": 15, "inventory_push": 15, "products": 60},
        "supports_settlements": False,
        "phase": 7,
    },
}


def get_provider(provider: str) -> dict | None:
    return PROVIDER_REGISTRY.get(str(provider or "").lower())


def registry_for_frontend() -> list[dict]:
    """Provider catalogue for the connection wizard (no secrets)."""
    out = []
    for pid, meta in PROVIDER_REGISTRY.items():
        out.append({
            "id": pid,
            "name": meta["name"],
            "region": meta["region"],
            "description": meta["description"],
            "capabilities": meta["capabilities"],
            "auth_type": meta["auth_type"],
            "credential_fields": meta["credential_fields"],
            "webhooks": meta["webhooks"],
            "webhook_events": meta["webhook_events"],
            "intervals": meta["intervals"],
            "supports_settlements": meta["supports_settlements"],
            "phase": meta["phase"],
        })
    return out
