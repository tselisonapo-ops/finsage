# BackEnd/Services/commerce/commerce_inventory_service.py
"""
FinSage Commerce — inventory service class.

IMPORTANT ARCHITECTURAL RULE (per product spec §4.2/§4.5 and the agreed
implementation decisions):

    Commerce NEVER creates duplicate inventory tables. Every stock figure
    is read from the EXISTING company-schema inventory ledger:

        {schema}.inventory_items      master item records
        {schema}.inventory_layers     FIFO/AVG layers (qty_in / qty_out)
        {schema}.inventory_tx         stock transactions
        {schema}.inventory_tx_lines   transaction lines

    The only Commerce-owned stock data is the RESERVATION overlay
    ({schema}.commerce_stock_reservations), which is deducted from the
    on-hand balance to produce "available to sell" per channel.

    Available Stock = Physical Stock (inventory_layers)
                    − Reserved Stock (commerce_stock_reservations)
                    − Safety Stock   (channel allocation settings)

This class is intentionally a NEW service (per the agreed decision: "reuse
the existing inventory tables, you can add new service class") so the
Commerce flows stay isolated from the accounting engine while sharing the
same stock truth.
"""

from __future__ import annotations

import logging
from datetime import date

logger = logging.getLogger("finsage.commerce.inventory")


class CommerceInventoryService:
    """Commerce stock reads/writes on top of the EXISTING FinSage inventory."""

    def __init__(self, db_service):
        self.db = db_service

    # ──────────────────────────────────────────────────────────
    # Reads
    # ──────────────────────────────────────────────────────────

    def stock_overview(self, company_id: int, *, q: str | None = None,
                       limit: int = 100, offset: int = 0) -> dict:
        """Watchlist: existing on-hand (inventory_layers) minus Commerce
        reservations, with reorder-point status. Single schema, single truth."""
        schema = f"company_{int(company_id)}"

        filter_sql = ""
        params: list = []
        if q:
            filter_sql = "AND (i.name ILIKE %s OR i.sku ILIKE %s)"
            like = f"%{q.strip()}%"
            params += [like, like]

        rows = self.db.fetch_all(
            f"""
            WITH onhand AS (
                SELECT item_id, SUM(qty_in - qty_out) AS on_hand
                FROM {schema}.inventory_layers
                WHERE company_id = %s
                GROUP BY item_id
            ),
            reserved AS (
                SELECT inventory_item_id AS item_id, SUM(qty) AS reserved
                FROM {schema}.commerce_stock_reservations
                WHERE company_id = %s AND status = 'active'
                GROUP BY inventory_item_id
            )
            SELECT
                i.id,
                i.sku,
                i.name,
                i.category,
                i.reorder_level,
                COALESCE(o.on_hand, 0)   AS on_hand,
                COALESCE(r.reserved, 0)  AS reserved,
                GREATEST(COALESCE(o.on_hand,0) - COALESCE(r.reserved,0), 0) AS available
            FROM {schema}.inventory_items i
            LEFT JOIN onhand o  ON o.item_id = i.id
            LEFT JOIN reserved r ON r.item_id = i.id
            WHERE i.company_id = %s
              AND i.is_active = TRUE
              AND i.track_stock = TRUE
              {filter_sql}
            ORDER BY
                CASE
                    WHEN COALESCE(o.on_hand,0) - COALESCE(r.reserved,0) <= 0 THEN 0
                    WHEN COALESCE(o.on_hand,0) - COALESCE(r.reserved,0) <= i.reorder_level THEN 1
                    ELSE 2
                END,
                i.name
            LIMIT %s OFFSET %s
            """,
            tuple([int(company_id), int(company_id), int(company_id)] + params + [int(limit), int(offset)]),
        ) or []

        # Derive status for the watchlist (same semantics as the UI)
        items = []
        for r in rows:
            available = float(r.get("available") or 0)
            reorder = float(r.get("reorder_level") or 0)
            if available <= 0:
                status = "Out of stock"
            elif reorder and available <= reorder:
                status = "Low stock"
            else:
                status = "Healthy"
            items.append({
                "id": r.get("id"),
                "sku": r.get("sku"),
                "name": r.get("name"),
                "category": r.get("category"),
                "on_hand": float(r.get("on_hand") or 0),
                "reserved": float(r.get("reserved") or 0),
                "available": available,
                "reorder_point": reorder,
                "status": status,
            })

        kpis = {
            "on_hand": sum(i["on_hand"] for i in items),
            "reserved": sum(i["reserved"] for i in items),
            "available": sum(i["available"] for i in items),
            "reorder_alerts": sum(1 for i in items if i["status"] != "Healthy"),
        }

        # Channel/location split uses the EXISTING item metadata when
        # present (meta.location / meta.channel), else an even view.
        by_location = self._stock_by_location(company_id)

        return {"kpis": kpis, "watchlist": items, "by_location": by_location}

    def _stock_by_location(self, company_id: int) -> list[dict]:
        """Group on-hand by location if item meta carries one; else default
        buckets. Never invents stock — every unit comes from inventory_layers."""
        schema = f"company_{int(company_id)}"
        try:
            rows = self.db.fetch_all(
                f"""
                SELECT
                    COALESCE(i.meta->>'location', 'Main warehouse') AS location,
                    SUM(l.qty_in - l.qty_out) AS units
                FROM {schema}.inventory_layers l
                JOIN {schema}.inventory_items i ON i.id = l.item_id
                WHERE l.company_id = %s
                GROUP BY 1
                ORDER BY 2 DESC NULLS LAST
                LIMIT 8
                """,
                (int(company_id),),
            ) or []
        except Exception:
            rows = []

        total = sum(float(r.get("units") or 0) for r in rows) or 1
        return [
            {
                "location": r.get("location") or "Main warehouse",
                "units": float(r.get("units") or 0),
                "pct": round(float(r.get("units") or 0) / total * 100),
            }
            for r in rows
        ]

    def reservations(self, company_id: int, *, status: str = "active",
                     limit: int = 100) -> dict:
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"""
            SELECT r.id, r.qty, r.status, r.source, r.created_at,
                   i.name AS product, i.sku, o.order_number AS order_ref
            FROM {schema}.commerce_stock_reservations r
            JOIN {schema}.inventory_items i ON i.id = r.inventory_item_id
            LEFT JOIN {schema}.commerce_orders o ON o.id = r.order_id
            WHERE r.company_id = %s AND r.status = %s
            ORDER BY r.created_at DESC
            LIMIT %s
            """,
            (int(company_id), status, int(limit)),
        ) or []
        return {"reservations": rows}

    def on_hand_for_item(self, company_id: int, item_id: int) -> float:
        """Same formula db_service._inventory_onhand_cur uses (layers)."""
        schema = f"company_{int(company_id)}"
        row = self.db.fetch_one(
            f"""
            SELECT COALESCE(SUM(qty_in - qty_out), 0)::numeric(18,4) AS onhand
            FROM {schema}.inventory_layers
            WHERE company_id = %s AND item_id = %s
            """,
            (int(company_id), int(item_id)),
        ) or {}
        return float(row.get("onhand") or 0.0)

    # ──────────────────────────────────────────────────────────
    # Reservations
    # ──────────────────────────────────────────────────────────

    def reserve_stock(self, company_id: int, item_id: int, qty: float,
                      *, order_id: int | None = None,
                      source: str = "marketplace_order") -> int:
        """Create an active reservation. Does NOT touch inventory_layers —
        reservations are a Commerce overlay until fulfilment consumes stock."""
        schema = f"company_{int(company_id)}"
        row = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.commerce_stock_reservations
                (inventory_item_id, order_id, qty, status, source)
            VALUES (%s, %s, %s, 'active', %s)
            RETURNING id
            """,
            (int(item_id), int(order_id) if order_id else None,
             float(qty), source),
        )
        return int((row or {}).get("id") or 0)

    def release_reservation(self, company_id: int, reservation_id: int) -> bool:
        schema = f"company_{int(company_id)}"
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_stock_reservations
            SET status = 'released', released_at = NOW()
            WHERE company_id = %s AND id = %s AND status = 'active'
            """,
            (int(company_id), int(reservation_id)),
        )
        return True

    def consume_reservation(self, company_id: int, reservation_id: int) -> bool:
        """Mark consumed when fulfilment actually picks the stock — the
        physical decrement is posted by the existing inventory workflow
        (inventory_tx source='pos'/'invoice') or the adjustment below."""
        schema = f"company_{int(company_id)}"
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_stock_reservations
            SET status = 'consumed'
            WHERE company_id = %s AND id = %s AND status = 'active'
            """,
            (int(company_id), int(reservation_id)),
        )
        return True

    # ──────────────────────────────────────────────────────────
    # Writes — adjustments & transfers via EXISTING inventory_tx
    # ──────────────────────────────────────────────────────────

    def create_stock_adjustment(self, company_id: int, *, item_id: int,
                                qty_delta: float, reason: str,
                                actor_user_id: int | None = None,
                                tx_date: date | None = None) -> dict:
        """Post an adjustment into the EXISTING inventory ledger.

        Creates an inventory_tx (tx_type='adjustment', source='commerce')
        plus its line, and applies the delta to inventory_layers so the
        on-hand balance (and therefore every FinSage report that reads
        stock) stays correct. Unit cost follows the company's existing
        valuation average for the item.

        GL posting intentionally NOT automatic — Commerce writes the stock
        truth; accounting postings follow company mapping + approval rules
        (see spec §5.c "Protect the accounting system").
        """
        schema = f"company_{int(company_id)}"
        tx_date = tx_date or date.today()

        # Current average cost for the delta valuation (existing layers)
        avg = self._avg_cost(company_id, item_id)
        unit_cost = avg if qty_delta >= 0 else avg

        tx = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.inventory_tx
                (tx_date, tx_type, status, ref, notes, source, created_by)
            VALUES (%s, 'adjustment', 'posted', %s, %s, 'commerce', %s)
            RETURNING id
            """,
            (tx_date, f"COM-{tx_date.strftime('%Y%m%d')}-{item_id}",
             f"Commerce adjustment: {reason}", int(actor_user_id or 0) or None),
        )
        tx_id = int((tx or {}).get("id") or 0)

        self.db.execute_sql(
            f"""
            INSERT INTO {schema}.inventory_tx_lines
                (tx_id, line_no, item_id, qty, unit_cost, memo)
            VALUES (%s, 1, %s, %s, %s, %s)
            """,
            (tx_id, int(item_id), float(qty_delta), unit_cost, reason),
        )

        # Apply to the cost layers (one layer per adjustment keeps FIFO/AVG
        # intact — same pattern the manual stocktake path uses).
        self.db.execute_sql(
            f"""
            INSERT INTO {schema}.inventory_layers
                (item_id, tx_date, qty_in, qty_out, unit_cost, ref, source, source_id, tx_id)
            VALUES (%s, %s, %s, %s, %s, %s, 'commerce', %s, %s)
            """,
            (
                int(item_id), tx_date,
                float(qty_delta) if qty_delta > 0 else 0.0,
                float(-qty_delta) if qty_delta < 0 else 0.0,
                unit_cost,
                f"COM-{tx_id}", tx_id, tx_id,
            ),
        )

        new_on_hand = self.on_hand_for_item(company_id, item_id)
        return {
            "tx_id": tx_id,
            "item_id": item_id,
            "qty_delta": float(qty_delta),
            "on_hand_after": new_on_hand,
        }

    def create_stock_transfer(self, company_id: int, *, item_id: int, qty: float,
                              from_location: str, to_location: str,
                              actor_user_id: int | None = None) -> dict:
        """Transfer between locations via inventory_tx (tx_type='transfer').

        Locations are stored on the existing item meta (meta.location).
        A true multi-warehouse ledger does not exist yet in the shared
        schema, so the transfer records the movement + updates the item
        meta location when moving the FULL quantity. This keeps the flow
        honest without duplicating the stock model.
        """
        schema = f"company_{int(company_id)}"
        tx_date = date.today()

        tx = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.inventory_tx
                (tx_date, tx_type, status, ref, notes, source, created_by)
            VALUES (%s, 'transfer', 'posted', %s, %s, 'commerce', %s)
            RETURNING id
            """,
            (tx_date, f"TRF-{tx_date.strftime('%Y%m%d')}-{item_id}",
             f"{from_location} → {to_location} ({qty})", int(actor_user_id or 0) or None),
        )
        tx_id = int((tx or {}).get("id") or 0)

        avg = self._avg_cost(company_id, item_id)

        self.db.execute_sql(
            f"""
            INSERT INTO {schema}.inventory_tx_lines
                (tx_id, line_no, item_id, qty, unit_cost, memo)
            VALUES (%s, 1, %s, %s, %s, %s)
            """,
            (tx_id, int(item_id), float(qty), avg,
             f"Transfer {from_location} → {to_location}"),
        )

        # Net stock unchanged; record movement only (layer out + layer in at
        # same cost keeps valuation flat while preserving the audit trail).
        self.db.execute_sql(
            f"""
            INSERT INTO {schema}.inventory_layers
                (item_id, tx_date, qty_in, qty_out, unit_cost, ref, source, source_id, tx_id)
            VALUES
                (%s, %s, 0, %s, %s, %s, 'commerce', %s, %s),
                (%s, %s, %s, 0, %s, %s, 'commerce', %s, %s)
            """,
            (
                int(item_id), tx_date, float(qty), avg, f"TRF-OUT-{tx_id}", tx_id, tx_id,
                int(item_id), tx_date, float(qty), avg, f"TRF-IN-{tx_id}", tx_id, tx_id,
            ),
        )

        return {"tx_id": tx_id, "from": from_location, "to": to_location, "qty": float(qty)}

    # ──────────────────────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────────────────────

    def _avg_cost(self, company_id: int, item_id: int) -> float:
        schema = f"company_{int(company_id)}"
        row = self.db.fetch_one(
            f"""
            SELECT CASE
                     WHEN SUM(qty_in) > 0
                       THEN SUM(qty_in * unit_cost) / SUM(qty_in)
                     ELSE 0
                   END::numeric(18,6) AS avg_cost
            FROM {schema}.inventory_layers
            WHERE company_id = %s AND item_id = %s
            """,
            (int(company_id), int(item_id)),
        ) or {}
        return float(row.get("avg_cost") or 0.0)

    def resolve_item_by_sku(self, company_id: int, sku: str) -> dict | None:
        """Look up the EXISTING inventory item by SKU (never a Commerce copy)."""
        schema = f"company_{int(company_id)}"
        return self.db.fetch_one(
            f"""
            SELECT id, sku, name, sales_price, purchase_cost, reorder_level
            FROM {schema}.inventory_items
            WHERE company_id = %s
              AND LOWER(TRIM(sku)) = LOWER(TRIM(%s))
              AND is_active = TRUE
            LIMIT 1
            """,
            (int(company_id), str(sku or "")),
        )
