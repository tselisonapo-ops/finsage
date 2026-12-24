# BackEnd/Services/commerce/commerce_service.py
"""
FinSage Commerce — workspace data service.

Aggregates read models for the Command Centre, Orders, Catalogue, Channels,
Fulfilment, Settlements and Analytics screens. All queries are company-schema
scoped; external marketplace ids are never treated as globally unique.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("finsage.commerce")

# Marketplace fee/capability metadata (platform catalogue — provider level).
MARKETPLACE_PROVIDERS = {
    "takealot":    {"name": "Takealot",         "capabilities": "Orders, listings, stock and settlements"},
    "shopify":     {"name": "Shopify",          "capabilities": "Storefront, products, orders and refunds"},
    "amazon":      {"name": "Amazon SP-API",    "capabilities": "Orders, inventory and financial reports"},
    "shein":       {"name": "SHEIN Open Platform", "capabilities": "Orders, listings and logistics"},
    "makro":       {"name": "Makro Marketplace", "capabilities": "Subject to approved seller API access"},
    "woocommerce": {"name": "WooCommerce",      "capabilities": "Self-hosted storefront integration"},
}


class CommerceService:
    def __init__(self, db_service):
        self.db = db_service

    # ──────────────────────────────────────────────────────────
    # Dashboard
    # ──────────────────────────────────────────────────────────

    def dashboard(self, company_id: int, currency: str = "ZAR") -> dict:
        schema = f"company_{int(company_id)}"

        orders_30 = self.db.fetch_all(
            f"""
            SELECT date_trunc('day', COALESCE(external_created_at, created_at)) AS day,
                   SUM(total) AS gross, SUM(net) AS net, COUNT(*) AS orders
            FROM {schema}.commerce_orders
            WHERE company_id = %s
              AND COALESCE(external_created_at, created_at) >= NOW() - INTERVAL '30 days'
              AND status <> 'cancelled'
            GROUP BY 1 ORDER BY 1
            """,
            (int(company_id),),
        ) or []

        totals = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS orders, COALESCE(SUM(total),0) AS gross,
                   COALESCE(SUM(net),0) AS net,
                   CASE WHEN COUNT(*) > 0 THEN COALESCE(SUM(total),0)/COUNT(*) ELSE 0 END AS aov
            FROM {schema}.commerce_orders
            WHERE company_id = %s
              AND COALESCE(external_created_at, created_at) >= NOW() - INTERVAL '30 days'
              AND status <> 'cancelled'
            """,
            (int(company_id),),
        ) or {}

        contribution = self.db.fetch_all(
            f"""
            SELECT COALESCE(provider, 'Direct') AS channel,
                   COALESCE(SUM(total),0) AS gross
            FROM {schema}.commerce_orders
            WHERE company_id = %s
              AND COALESCE(external_created_at, created_at) >= NOW() - INTERVAL '30 days'
              AND status <> 'cancelled'
            GROUP BY 1 ORDER BY 2 DESC
            """,
            (int(company_id),),
        ) or []

        channels = self.db.fetch_all(
            f"""
            SELECT provider, status, last_synced_at
            FROM {schema}.commerce_channels
            WHERE company_id = %s
            ORDER BY status, provider
            """,
            (int(company_id),),
        ) or []

        recent = self.db.fetch_all(
            f"""
            SELECT order_number AS id, provider AS channel, customer_name AS customer,
                   total, status, COALESCE(external_created_at, created_at) AS created_at
            FROM {schema}.commerce_orders
            WHERE company_id = %s
            ORDER BY COALESCE(external_created_at, created_at) DESC
            LIMIT 5
            """,
            (int(company_id),),
        ) or []

        gross_30 = float(totals.get("gross") or 0)
        net_30 = float(totals.get("net") or 0)
        contrib_total = sum(float(c.get("gross") or 0) for c in contribution) or 1

        return {
            "currency": currency,
            "kpis": {
                "orders": int(totals.get("orders") or 0),
                "gross_sales": gross_30,
                "net_proceeds": net_30,
                "aov": float(totals.get("aov") or 0),
                "connected_channels": sum(1 for c in channels if c.get("status") == "connected"),
                "total_channels": len(channels) or len(MARKETPLACE_PROVIDERS),
            },
            "sales_trend": [
                {"date": r["day"].isoformat(), "gross": float(r.get("gross") or 0),
                 "net": float(r.get("net") or 0)}
                for r in orders_30
            ],
            "channel_contribution": [
                {"channel": c.get("channel"), "gross": float(c.get("gross") or 0),
                 "share": round(float(c.get("gross") or 0) / contrib_total * 100)}
                for c in contribution
            ],
            "channel_health": [
                {"provider": c.get("provider"), "status": str(c.get("status") or "pending").replace("_", " ").title(),
                 "synced_at": c.get("last_synced_at")}
                for c in channels[:5]
            ],
            "recent_orders": recent,
        }

    # ──────────────────────────────────────────────────────────
    # Orders
    # ──────────────────────────────────────────────────────────

    def orders(self, company_id: int, *, q: str = "", status: str = "",
               channel: str = "", limit: int = 50, offset: int = 0) -> dict:
        schema = f"company_{int(company_id)}"

        where = ["company_id = %s"]
        params: list = [int(company_id)]
        if q:
            where.append(
                "(order_number ILIKE %s OR COALESCE(external_order_ref,'') ILIKE %s "
                "OR COALESCE(customer_name,'') ILIKE %s)"
            )
            like = f"%{q.strip()}%"
            params += [like, like, like]
        if status:
            where.append("status = %s")
            params.append(status)
        if channel:
            where.append("provider = %s")
            params.append(channel)

        where_sql = " AND ".join(where)

        total = self.db.fetch_one(
            f"SELECT COUNT(*) AS n FROM {schema}.commerce_orders WHERE {where_sql}",
            tuple(params),
        ) or {}

        rows = self.db.fetch_all(
            f"""
            SELECT id, order_number AS id_label, external_order_ref, provider AS channel,
                   customer_name AS customer, customer_email, destination, currency,
                   total, fees, net, status, fulfilment_status, items_count,
                   COALESCE(external_created_at, created_at) AS created_at
            FROM {schema}.commerce_orders
            WHERE {where_sql}
            ORDER BY COALESCE(external_created_at, created_at) DESC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [int(limit), int(offset)]),
        ) or []

        for r in rows:
            r["id"] = r.get("id_label") or f"ORD-{r.get('id'):07d}"

        return {"total": int(total.get("n") or 0), "orders": rows}

    def order_detail(self, company_id: int, order_number: str) -> dict | None:
        schema = f"company_{int(company_id)}"
        order = self.db.fetch_one(
            f"""
            SELECT * FROM {schema}.commerce_orders
            WHERE company_id = %s AND order_number = %s LIMIT 1
            """,
            (int(company_id), str(order_number)),
        )
        if not order:
            return None

        order_id = order["id"]
        items = self.db.fetch_all(
            f"SELECT name, sku, qty, unit_price, line_total FROM {schema}.commerce_order_items WHERE company_id=%s AND order_id=%s ORDER BY id",
            (int(company_id), order_id),
        ) or []
        events = self.db.fetch_all(
            f"SELECT event AS title, meta, created_at AS at FROM {schema}.commerce_order_events WHERE company_id=%s AND order_id=%s ORDER BY created_at",
            (int(company_id), order_id),
        ) or []
        return {"order": order, "items": items, "events": events,
                "payment": {"method": order.get("provider"), "status": order.get("status")}}

    # ──────────────────────────────────────────────────────────
    # Catalogue
    # ──────────────────────────────────────────────────────────

    def products(self, company_id: int, *, q: str = "", limit: int = 100) -> dict:
        """Reads the EXISTING inventory_items master — one central SKU."""
        schema = f"company_{int(company_id)}"
        filter_sql = ""
        params: list = [int(company_id)]
        if q:
            filter_sql = "AND (name ILIKE %s OR sku ILIKE %s OR COALESCE(category,'') ILIKE %s)"
            like = f"%{q.strip()}%"
            params += [like, like, like]

        rows = self.db.fetch_all(
            f"""
            SELECT i.id, i.sku, i.name, COALESCE(i.category,'Uncategorised') AS category,
                   i.sales_price AS price, i.purchase_cost AS cost, i.is_active,
                   (SELECT COUNT(*) FROM {schema}.commerce_channel_listings cl
                     WHERE cl.company_id = i.company_id
                       AND cl.inventory_item_id = i.id
                       AND cl.listing_status = 'published') AS listings
            FROM {schema}.inventory_items i
            WHERE i.company_id = %s AND i.is_active = TRUE {filter_sql}
            ORDER BY i.name
            LIMIT %s
            """,
            tuple(params + [int(limit)]),
        ) or []

        for r in rows:
            available_hint = r.get("listings") or 0
            r["status"] = "Active" if r.pop("is_active", True) else "Archived"
            # Publish-ready products show channel count; items with zero
            # listings are surfaced for listing creation.
            if not available_hint:
                r["status"] = "Needs attention"

        return {"total": len(rows), "products": rows}

    def channel_listings(self, company_id: int) -> dict:
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"""
            SELECT cl.id, i.name AS product, i.sku AS master_sku,
                   c.provider AS channel, cl.external_product_id AS external_id,
                   cl.listing_status, cl.external_price AS price
            FROM {schema}.commerce_channel_listings cl
            JOIN {schema}.inventory_items i ON i.id = cl.inventory_item_id
            JOIN {schema}.commerce_channels c ON c.id = cl.channel_id
            WHERE cl.company_id = %s
            ORDER BY i.name
            LIMIT 200
            """,
            (int(company_id),),
        ) or []
        return {"listings": rows}

    # ──────────────────────────────────────────────────────────
    # Channels
    # ──────────────────────────────────────────────────────────

    def channels(self, company_id: int) -> dict:
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"""
            SELECT id, provider, seller_name, status, auto_sync, last_synced_at,
                   last_sync_status
            FROM {schema}.commerce_channels
            WHERE company_id = %s
            ORDER BY created_at
            """,
            (int(company_id),),
        ) or []
        for r in rows:
            meta = MARKETPLACE_PROVIDERS.get(str(r.get("provider") or "").lower(), {})
            r["capabilities"] = meta.get("capabilities", "Custom connector")
            r["status_label"] = str(r.get("status") or "pending").replace("_", " ").title()
        return {"channels": rows}

    def create_channel(self, company_id: int, *, provider: str, seller_name: str,
                       credential_ref: str, actor_user_id: int | None) -> int:
        schema = f"company_{int(company_id)}"
        row = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.commerce_channels
                (provider, seller_name, status, credential_vault_ref, created_by)
            VALUES (%s, %s, 'pending', %s, %s)
            RETURNING id
            """,
            (str(provider).lower(), seller_name, credential_ref or "", int(actor_user_id or 0) or None),
        )
        return int((row or {}).get("id") or 0)

    def queue_channel_sync(self, company_id: int, channel_id: int,
                           actor_user_id: int | None = None) -> dict:
        """Creates a sync log row; the connector engine (Phase 3) picks jobs up.
        Returns the job descriptor — never blocks the request on the API call."""
        schema = f"company_{int(company_id)}"
        row = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.commerce_sync_logs (channel_id, operation, trigger, status)
            SELECT id, 'orders', 'manual', 'queued'
            FROM {schema}.commerce_channels
            WHERE company_id = %s AND id = %s
            RETURNING id
            """,
            (int(company_id), int(channel_id)),
        )
        return {"sync_job_id": int((row or {}).get("id") or 0)}

    # ──────────────────────────────────────────────────────────
    # Fulfilment
    # ──────────────────────────────────────────────────────────

    def fulfilment_queue(self, company_id: int) -> dict:
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"""
            SELECT order_number AS order, provider AS channel, items_count AS items,
                   destination, fulfilment_status AS stage,
                   CASE WHEN total >= 2000 THEN 'High' ELSE 'Normal' END AS priority
            FROM {schema}.commerce_orders
            WHERE company_id = %s
              AND status IN ('paid', 'processing')
              AND (fulfilment_status IS NULL OR fulfilment_status NOT IN ('In transit','Completed','Cancelled'))
            ORDER BY created_at
            LIMIT 100
            """,
            (int(company_id),),
        ) or []

        stage_of = lambda s: (s or "Picking").title()
        for r in rows:
            r["stage"] = stage_of(r.get("stage"))

        kpis = {
            "ready_to_pick": sum(1 for r in rows if r["stage"] == "Picking"),
            "packing": sum(1 for r in rows if r["stage"] == "Packing"),
            "dispatched": sum(1 for r in rows if r["stage"] == "Dispatch"),
            "exceptions": 0,
        }
        return {"kpis": kpis, "queue": rows}

    # ──────────────────────────────────────────────────────────
    # Settlements
    # ──────────────────────────────────────────────────────────

    def settlements(self, company_id: int) -> dict:
        schema = f"company_{int(company_id)}"
        batches = self.db.fetch_all(
            f"""
            SELECT id, provider AS channel, period_label AS period, gross, fees, net, status
            FROM {schema}.commerce_settlements
            WHERE company_id = %s
            ORDER BY created_at DESC
            LIMIT 50
            """,
            (int(company_id),),
        ) or []

        totals = self.db.fetch_one(
            f"""
            SELECT
              COALESCE(SUM(CASE WHEN status = 'pending' THEN net ELSE 0 END),0) AS receivable,
              COALESCE(SUM(CASE WHEN created_at >= date_trunc('month', NOW()) THEN net ELSE 0 END),0) AS settled_month,
              COALESCE(SUM(CASE WHEN created_at >= date_trunc('month', NOW()) THEN fees ELSE 0 END),0) AS fees_month
            FROM {schema}.commerce_settlements
            WHERE company_id = %s
            """,
            (int(company_id),),
        ) or {}

        unmatched = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS n
            FROM {schema}.commerce_settlement_lines
            WHERE company_id = %s AND matched = FALSE
            """,
            (int(company_id),),
        ) or {}

        return {
            "kpis": {
                "receivable": float(totals.get("receivable") or 0),
                "settled_month": float(totals.get("settled_month") or 0),
                "fees_month": float(totals.get("fees_month") or 0),
                "unmatched": int(unmatched.get("n") or 0),
            },
            "batches": batches,
        }

    # ──────────────────────────────────────────────────────────
    # Analytics
    # ──────────────────────────────────────────────────────────

    def analytics(self, company_id: int) -> dict:
        schema = f"company_{int(company_id)}"

        trend = self.db.fetch_all(
            f"""
            SELECT date_trunc('day', COALESCE(external_created_at, created_at)) AS day,
                   SUM(total) AS gross, SUM(net) AS net
            FROM {schema}.commerce_orders
            WHERE company_id = %s
              AND COALESCE(external_created_at, created_at) >= NOW() - INTERVAL '30 days'
              AND status <> 'cancelled'
            GROUP BY 1 ORDER BY 1
            """,
            (int(company_id),),
        ) or []

        top = self.db.fetch_all(
            f"""
            SELECT oi.name, oi.sku, SUM(oi.qty) AS units, SUM(oi.line_total) AS revenue
            FROM {schema}.commerce_order_items oi
            JOIN {schema}.commerce_orders o ON o.id = oi.order_id
            WHERE oi.company_id = %s AND o.status <> 'cancelled'
            GROUP BY oi.name, oi.sku
            ORDER BY revenue DESC
            LIMIT 10
            """,
            (int(company_id),),
        ) or []

        kpis = self.db.fetch_one(
            f"""
            SELECT COALESCE(SUM(total),0) AS gmv,
                   CASE WHEN COUNT(*) > 0 THEN COALESCE(SUM(total),0)/COUNT(*) ELSE 0 END AS aov
            FROM {schema}.commerce_orders
            WHERE company_id = %s AND status <> 'cancelled'
            """,
            (int(company_id),),
        ) or {}

        return {
            "kpis": {
                "gmv": float(kpis.get("gmv") or 0),
                "aov": float(kpis.get("aov") or 0),
                "margin": 0,
                "return_rate": 0,
            },
            "trend": [
                {"date": r["day"].isoformat(), "gross": float(r.get("gross") or 0),
                 "net": float(r.get("net") or 0)}
                for r in trend
            ],
            "top_products": top,
        }
