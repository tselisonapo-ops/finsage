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


def provider_display(provider: str | None) -> str:
    """Provider display label — 'takealot' → 'Takealot' (registry name)."""
    meta = MARKETPLACE_PROVIDERS.get(str(provider or "").lower())
    if meta:
        return meta["name"]
    return str(provider or "Direct").replace("_", " ").title()


def _iso(value):
    """date/datetime or already-string (SQLite adapter) → ISO string."""
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _pct_delta(current: float, prior: float) -> float:
    if prior <= 0:
        return 0.0
    return round((current - prior) / prior * 100, 1)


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

        # Prior 30-day window for the trend percentages on the Command Centre.
        prior = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS orders, COALESCE(SUM(total),0) AS gross,
                   COALESCE(SUM(net),0) AS net
            FROM {schema}.commerce_orders
            WHERE company_id = %s
              AND COALESCE(external_created_at, created_at) >= NOW() - INTERVAL '60 days'
              AND COALESCE(external_created_at, created_at) < NOW() - INTERVAL '30 days'
              AND status <> 'cancelled'
            """,
            (int(company_id),),
        ) or {}

        alerts = self._dashboard_alerts(company_id)

        return {
            "currency": currency,
            "kpis": {
                "orders": int(totals.get("orders") or 0),
                "gross_sales": gross_30,
                "net_proceeds": net_30,
                "aov": float(totals.get("aov") or 0),
                "connected_channels": sum(1 for c in channels if c.get("status") == "connected"),
                "total_channels": len(channels) or len(MARKETPLACE_PROVIDERS),
                "orders_trend": _pct_delta(int(totals.get("orders") or 0), int(prior.get("orders") or 0)),
                "sales_trend": _pct_delta(gross_30, float(prior.get("gross") or 0)),
                "profit_trend": _pct_delta(net_30, float(prior.get("net") or 0)),
            },
            "sales_trend": [
                {"date": _iso(r["day"]), "gross": float(r.get("gross") or 0),
                 "net": float(r.get("net") or 0)}
                for r in orders_30
            ],
            "channel_contribution": [
                {"channel": provider_display(c.get("channel")), "gross": float(c.get("gross") or 0),
                 "share": round(float(c.get("gross") or 0) / contrib_total * 100)}
                for c in contribution
            ],
            "channel_health": [
                {"provider": provider_display(c.get("provider")), "status": str(c.get("status") or "pending").replace("_", " ").title(),
                 "synced_at": c.get("last_synced_at")}
                for c in channels[:5]
            ],
            "recent_orders": recent,
            "alerts": alerts,
        }

    def _dashboard_alerts(self, company_id: int) -> list[dict]:
        """Command Centre alerts computed from LIVE workspace data."""
        schema = f"company_{int(company_id)}"
        alerts: list[dict] = []

        pending_channels = self.db.fetch_all(
            f"""
            SELECT provider, status FROM {schema}.commerce_channels
            WHERE company_id = %s AND status IN ('pending', 'action_required')
            """,
            (int(company_id),),
        ) or []
        for c in pending_channels:
            alerts.append({
                "severity": "warn",
                "title": f"{provider_display(c.get('provider'))} connection needs attention",
                "body": "Complete the connection wizard (credentials / authorization) to start importing orders.",
            })

        low = self.db.fetch_one(
            f"""
            WITH onhand AS (
                SELECT item_id, SUM(qty_in - qty_out) AS on_hand
                FROM {schema}.inventory_layers WHERE company_id = %s GROUP BY item_id
            ),
            reserved AS (
                SELECT inventory_item_id AS item_id, SUM(qty) AS reserved
                FROM {schema}.commerce_stock_reservations
                WHERE company_id = %s AND status = 'active'
                GROUP BY inventory_item_id
            )
            SELECT COUNT(*) AS n
            FROM {schema}.inventory_items i
            LEFT JOIN onhand o ON o.item_id = i.id
            LEFT JOIN reserved r ON r.item_id = i.id
            WHERE i.company_id = %s AND i.is_active = TRUE AND i.track_stock = TRUE
              AND COALESCE(o.on_hand, 0) - COALESCE(r.reserved, 0) <= i.reorder_level
            """,
            (int(company_id), int(company_id), int(company_id)),
        ) or {}
        if int(low.get("n") or 0) > 0:
            alerts.append({
                "severity": "danger",
                "title": f"{int(low['n'])} products at or below reorder point",
                "body": "Review the Inventory watchlist and replenish before the next marketplace push.",
            })

        unmatched = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS n FROM {schema}.commerce_settlement_lines
            WHERE company_id = %s AND matched = FALSE
            """,
            (int(company_id),),
        ) or {}
        if int(unmatched.get("n") or 0) > 0:
            alerts.append({
                "severity": "warn",
                "title": f"{int(unmatched['n'])} unmatched settlement transactions",
                "body": "Settlement lines are waiting for finance reconciliation before GL posting.",
            })

        retried = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS n FROM {schema}.commerce_sync_logs
            WHERE company_id = %s AND status = 'success' AND retry_count > 0
              AND started_at >= NOW() - INTERVAL '7 days'
            """,
            (int(company_id),),
        ) or {}
        if int(retried.get("n") or 0) > 0:
            alerts.append({
                "severity": "info",
                "title": f"{int(retried['n'])} sync jobs recovered after retry",
                "body": "The connector engine retried failed synchronisations with exponential backoff.",
            })

        return alerts[:6]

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
            where.append("LOWER(status) = LOWER(%s)")
            params.append(status)
        if channel:
            where.append("LOWER(provider) = LOWER(%s)")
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
            # Frontend field aliases + display-friendly status.
            r["external_ref"] = r.get("external_order_ref")
            r["channel"] = provider_display(r.get("channel"))
            r["status"] = str(r.get("status") or "").replace("_", " ").title()
            r["fulfilment_status"] = str(r.get("fulfilment_status") or "").replace("_", " ").title() or None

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
            f"SELECT id, name, sku, qty, unit_price, line_total FROM {schema}.commerce_order_items WHERE company_id=%s AND order_id=%s ORDER BY id",
            (int(company_id), order_id),
        ) or []
        events = self.db.fetch_all(
            f"SELECT event AS title, meta, created_at AS at FROM {schema}.commerce_order_events WHERE company_id=%s AND order_id=%s ORDER BY created_at",
            (int(company_id), order_id),
        ) or []
        if order:
            order = dict(order)
            order["status"] = str(order.get("status") or "").replace("_", " ").title()
            order["fulfilment_status"] = str(order.get("fulfilment_status") or "").replace("_", " ").title() or None
            order["channel"] = provider_display(order.get("provider"))
        return {"order": order, "items": items, "events": events,
                "payment": {"method": provider_display(order.get("provider") if order else None),
                            "status": order.get("status")}}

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
        for r in rows:
            r["channel"] = provider_display(r.get("channel"))
            # Display mapping: the DDL stores draft|published|needs_attention|archived.
            ls = str(r.get("listing_status") or "")
            r["listing_status"] = {"published": "Active", "draft": "Draft",
                                   "needs_attention": "Needs attention",
                                   "archived": "Archived"}.get(ls, ls.title())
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
            r["provider"] = provider_display(r.get("provider"))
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
            SELECT order_number AS order_label, provider AS channel, items_count AS items,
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
            r["order"] = r.pop("order_label")  # 'order' is a reserved word in SQL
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
        for b in batches:
            b["id"] = f"STL-{int(b.get('id') or 0):03d}"
            b["channel"] = provider_display(b.get("channel"))
            b["status"] = str(b.get("status") or "pending").replace("_", " ").title()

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
                   COALESCE(SUM(net),0) AS net_all,
                   COALESCE(SUM(fees),0) AS fees_all,
                   CASE WHEN COUNT(*) > 0 THEN COALESCE(SUM(total),0)/COUNT(*) ELSE 0 END AS aov,
                   SUM(CASE WHEN status IN ('cancelled') THEN 1 ELSE 0 END) AS cancelled
            FROM {schema}.commerce_orders
            WHERE company_id = %s
            """,
            (int(company_id),),
        ) or {}

        gross_kpis = float(kpis.get("gmv") or 0)
        net_kpis = float(kpis.get("net_all") or 0)
        cancelled = int(kpis.get("cancelled") or 0)
        total_orders = self.db.fetch_one(
            f"SELECT COUNT(*) AS n FROM {schema}.commerce_orders WHERE company_id = %s",
            (int(company_id),),
        ) or {}

        # Contribution margin = (net proceeds − product cost) / gross.
        # Product cost comes from the EXISTING inventory valuation
        # (inventory_items.purchase_cost × ordered qty).
        cost_row = self.db.fetch_one(
            f"""
            SELECT COALESCE(SUM(oi.qty * COALESCE(i.purchase_cost, 0)), 0) AS cogs
            FROM {schema}.commerce_order_items oi
            JOIN {schema}.commerce_orders o ON o.id = oi.order_id
            LEFT JOIN {schema}.inventory_items i ON i.id = oi.inventory_item_id
            WHERE oi.company_id = %s AND o.status <> 'cancelled'
            """,
            (int(company_id),),
        ) or {}
        cogs = float(cost_row.get("cogs") or 0)
        margin = round((net_kpis - cogs) / gross_kpis * 100, 1) if gross_kpis else 0
        margin = max(0.0, margin)
        return_rate = round(cancelled / max(1, int(total_orders.get("n") or 0)) * 100, 1)

        # Contribution margin per channel = (net − product cost) / gross.
        profitability_rows = self.db.fetch_all(
            f"""
            SELECT COALESCE(o.provider, 'Direct') AS channel,
                   COALESCE(SUM(o.total),0) AS gross,
                   COALESCE(SUM(o.net),0) AS net,
                   COALESCE(SUM(oi.qty * COALESCE(i.purchase_cost, 0)), 0) AS cogs
            FROM {schema}.commerce_orders o
            LEFT JOIN {schema}.commerce_order_items oi
                   ON oi.order_id = o.id AND oi.company_id = %s
            LEFT JOIN {schema}.inventory_items i ON i.id = oi.inventory_item_id
            WHERE o.company_id = %s AND o.status <> 'cancelled'
            GROUP BY 1 ORDER BY 2 DESC
            """,
            (int(company_id), int(company_id)),
        ) or []
        profitability = [
            {"channel": provider_display(r.get("channel")),
             "margin": max(0.0, round((float(r.get("net") or 0) - float(r.get("cogs") or 0))
                                      / float(r.get("gross") or 1) * 100, 1))
                       if float(r.get("gross") or 0) else 0}
            for r in profitability_rows
        ]

        return {
            "kpis": {
                "gmv": gross_kpis,
                "aov": float(kpis.get("aov") or 0),
                "margin": margin,
                "return_rate": return_rate,
            },
            "trend": [
                {"date": _iso(r["day"]), "gross": float(r.get("gross") or 0),
                 "net": float(r.get("net") or 0)}
                for r in trend
            ],
            "profitability": profitability,
            "top_products": top,
        }
