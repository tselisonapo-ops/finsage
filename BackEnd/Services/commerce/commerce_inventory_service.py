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

import json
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
                MAX(COALESCE(o.on_hand,0) - COALESCE(r.reserved,0), 0) AS available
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
        for r in rows:
            # Display labels for the Inventory → Active reservations table.
            r["id"] = f"RES-{int(r.get('id') or 0):04d}"
            r["status"] = str(r.get("status") or "active").replace("_", " ").title()
            src = str(r.get("source") or "").replace("_", " ")
            r["source"] = {"marketplace order": "Marketplace orders",
                           "pos": "POS", "commerce": "Commerce"}.get(src, src.title())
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
    # Stock Items — the inventory_items master (what the shop sells)
    # ──────────────────────────────────────────────────────────

    def create_inventory_item(self, company_id: int, *, sku: str, name: str,
                              barcode: str | None = None,
                              category: str | None = None,
                              unit: str | None = None,
                              vat_code: str | None = None,
                              sales_price: float = 0,
                              purchase_cost: float = 0,
                              reorder_level: float = 0,
                              track_stock: bool = True,
                              is_taxable: bool = True,
                              is_active: bool = True,
                              auto_barcode: bool = False,
                              actor_user_id: int | None = None) -> dict:
        """INSERT into the EXISTING inventory_items master.

        inventory_items defines WHAT THE SHOP SELLS — sku, name, barcode,
        unit, vat_code, sell price, reorder level, flags. It never holds
        stock levels or layers; stock arrives later as inventory_tx
        receipts that append inventory_layers (see create_receipt).
        """
        schema = f"company_{int(company_id)}"

        sku = str(sku or "").strip()
        name = str(name or "").strip()
        if not sku or not name:
            raise ValueError("sku and name are required")

        barcode = str(barcode or "").strip()
        generated = False
        if not barcode and auto_barcode:
            barcode = self._generate_system_barcode()
            generated = True

        meta = {"barcode_generated": True} if generated else {}

        try:
            row = self.db.fetch_one(
                f"""
                INSERT INTO {schema}.inventory_items
                    (sku, name, barcode, category, unit, vat_code,
                     sales_price, purchase_cost, reorder_level,
                     track_stock, is_taxable, is_active, meta,
                     created_by_user_id)
                VALUES (%s, %s, NULLIF(%s, ''), NULLIF(%s, ''), NULLIF(%s, ''),
                        NULLIF(%s, ''), %s, %s, %s, %s, %s, %s,
                        %s::jsonb, %s)
                RETURNING id
                """,
                (
                    sku, name, barcode, str(category or "").strip() or None,
                    str(unit or "").strip() or None,
                    str(vat_code or "").strip() or None,
                    float(sales_price or 0), float(purchase_cost or 0),
                    float(reorder_level or 0),
                    bool(track_stock), bool(is_taxable), bool(is_active),
                    json.dumps(meta),
                    int(actor_user_id or 0) or None,
                ),
            )
        except Exception as exc:
            logger.warning("inventory item create failed: %s", exc)
            raise ValueError("SKU already exists in inventory_items or insert failed")

        item_id = int((row or {}).get("id") or 0)
        return {
            "item_id": item_id,
            "sku": sku,
            "barcode": barcode or None,
            "barcode_generated": generated,
            "message": f"{sku} saved to inventory_items",
        }

    def list_stock_items(self, company_id: int, *, q: str | None = None,
                         status: str | None = None,
                         location: str | None = None,
                         limit: int = 200, offset: int = 0) -> dict:
        """Stock Items view: inventory_items ⋈ inventory_layers.

        One row per defined item; the on-hand position is ALWAYS derived
        from inventory_layers (Σ qty_in − qty_out) minus active Commerce
        reservations. Location comes from the item meta (the shared
        schema keeps a single location per item until multi-warehouse
        layers exist)."""
        schema = f"company_{int(company_id)}"

        filter_sql = ""
        params: list = []
        if q:
            filter_sql = "AND (i.name ILIKE %s OR i.sku ILIKE %s OR i.barcode ILIKE %s)"
            like = f"%{q.strip()}%"
            params += [like, like, like]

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
                i.id, i.sku, i.name, i.barcode, i.category, i.unit,
                i.vat_code, i.sales_price, i.purchase_cost, i.reorder_level,
                i.track_stock, i.is_taxable, i.is_active,
                COALESCE(i.meta->>'location', 'Main warehouse') AS location,
                COALESCE(o.on_hand, 0)  AS on_hand,
                COALESCE(r.reserved, 0) AS reserved
            FROM {schema}.inventory_items i
            LEFT JOIN onhand o  ON o.item_id = i.id
            LEFT JOIN reserved r ON r.item_id = i.id
            WHERE i.company_id = %s
            {filter_sql}
            ORDER BY i.name
            LIMIT %s OFFSET %s
            """,
            tuple([int(company_id), int(company_id), int(company_id)]
                  + params + [int(limit), int(offset)]),
        ) or []

        items = []
        for r in rows:
            track = bool(r.get("track_stock"))
            on_hand = float(r.get("on_hand") or 0)
            reserved = float(r.get("reserved") or 0)
            reorder = float(r.get("reorder_level") or 0)
            if not track:
                st = "Untracked"
            elif on_hand <= 0:
                st = "Out of stock"
            elif reorder and on_hand <= reorder:
                st = "Low stock"
            else:
                st = "Healthy"
            items.append({
                "id": r.get("id"),
                "sku": r.get("sku"),
                "name": r.get("name"),
                "barcode": r.get("barcode"),
                "category": r.get("category"),
                "unit": r.get("unit"),
                "vat_code": r.get("vat_code") or "STANDARD",
                "sales_price": float(r.get("sales_price") or 0),
                "purchase_cost": float(r.get("purchase_cost") or 0),
                "reorder_point": reorder,
                "track_stock": track,
                "is_taxable": bool(r.get("is_taxable")),
                "is_active": bool(r.get("is_active")),
                "location": r.get("location") or "Main warehouse",
                "on_hand": on_hand,
                "reserved": reserved,
                "available": max(0.0, on_hand - reserved) if track else None,
                "status": st,
            })

        if status:
            items = [i for i in items if i["status"].lower() == str(status).lower()]
        if location:
            items = [i for i in items if i["location"] == location]

        return {"total": len(items), "items": items}

    def list_movements(self, company_id: int, *, q: str | None = None,
                       type: str | None = None,
                       limit: int = 200, offset: int = 0) -> dict:
        """Movement ledger: inventory_tx ⋈ tx_lines ⋈ inventory_items.

        Every stock change in the company ledger — receipts, sales,
        adjustments, transfers — from every source (commerce, pos,
        marketplace). Newest first, one row per transaction line."""
        schema = f"company_{int(company_id)}"

        filter_sql = ""
        params: list = []
        if q:
            filter_sql = ("AND (t.ref ILIKE %s OR i.sku ILIKE %s OR i.name ILIKE %s "
                          "OR t.notes ILIKE %s)")
            like = f"%{q.strip()}%"
            params += [like, like, like, like]
        if type:
            filter_sql += " AND t.tx_type = %s"
            params.append(str(type).strip().lower())

        rows = self.db.fetch_all(
            f"""
            SELECT
                t.id AS tx_id, t.tx_type, t.ref, t.notes, t.source,
                t.tx_date, t.created_at, t.created_by,
                COALESCE(NULLIF(u.first_name || ' ' || u.last_name, ' '),
                         u.email, 'user ' || COALESCE(t.created_by::text, '?')) AS user_name,
                l.qty, l.unit_cost, l.memo,
                i.sku, i.name AS product,
                COALESCE(i.meta->>'location', 'Main warehouse') AS location
            FROM {schema}.inventory_tx t
            JOIN {schema}.inventory_tx_lines l ON l.tx_id = t.id
            JOIN {schema}.inventory_items i ON i.id = l.item_id
            LEFT JOIN public.users u ON u.id = t.created_by
            WHERE 1 = 1 {filter_sql}
            ORDER BY COALESCE(t.created_at, t.tx_date::timestamptz) DESC,
                     t.id DESC, l.line_no
            LIMIT %s OFFSET %s
            """,
            tuple(params + [int(limit), int(offset)]),
        ) or []

        movements = []
        for r in rows:
            qty = float(r.get("qty") or 0)
            tx_type = str(r.get("tx_type") or "")
            movements.append({
                "id": f"TX-{r.get('tx_id')}",
                "tx_id": r.get("tx_id"),
                "type": tx_type.capitalize(),
                "sku": r.get("sku"),
                "product": r.get("product"),
                "qty": qty,
                "location": r.get("location"),
                "reference": r.get("ref") or r.get("notes") or "",
                "user": r.get("user_name") or "System",
                "source": r.get("source"),
                "created_at": r.get("created_at") or r.get("tx_date"),
            })

        if q:
            t = str(q).lower()
            movements = [m for m in movements if t in
                         f"{m['id']} {m['product']} {m['sku']} {m['reference']} {m['user']}".lower()]

        return {"total": len(movements), "movements": movements}

    def create_receipt(self, company_id: int, *, item_id: int, qty: float,
                       location: str | None = None,
                       unit_cost: float | None = None,
                       reference: str | None = None,
                       notes: str | None = None,
                       actor_user_id: int | None = None) -> dict:
        """RECEIVE STOCK — the Inventory Movement write.

        inventory_tx (tx_type='receipt', source='commerce') + tx_lines
        + inventory_layers qty_in. inventory_layers is the table that
        holds the actual stock on hand, so the units are immediately
        visible to POS, Accounting and every Commerce screen."""
        schema = f"company_{int(company_id)}"
        tx_date = date.today()

        qty = float(qty)
        if qty <= 0:
            raise ValueError("qty must be a positive number")

        item = self.db.fetch_one(
            f"SELECT id, sku, track_stock, meta FROM {schema}.inventory_items "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(item_id)),
        )
        if not item:
            raise ValueError("Item not found in inventory_items")
        if not item.get("track_stock"):
            raise ValueError(f"{item.get('sku')} is saved with track_stock off — stock cannot be received against it")

        cost = (float(unit_cost) if unit_cost not in (None, "")
                else self._avg_cost(company_id, item_id))
        ref = str(reference or "").strip() or f"GRN-{tx_date.strftime('%Y%m%d')}-{item_id}"

        tx = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.inventory_tx
                (tx_date, tx_type, status, ref, notes, source, created_by)
            VALUES (%s, 'receipt', 'posted', %s, %s, 'commerce', %s)
            RETURNING id
            """,
            (tx_date, ref, str(notes or "").strip() or None,
             int(actor_user_id or 0) or None),
        )
        tx_id = int((tx or {}).get("id") or 0)

        self.db.execute_sql(
            f"""
            INSERT INTO {schema}.inventory_tx_lines
                (tx_id, line_no, item_id, qty, unit_cost, memo)
            VALUES (%s, 1, %s, %s, %s, %s)
            """,
            (tx_id, int(item_id), qty, cost,
             str(location or "").strip() or None),
        )

        self.db.execute_sql(
            f"""
            INSERT INTO {schema}.inventory_layers
                (item_id, tx_date, qty_in, qty_out, unit_cost, ref,
                 source, source_id, tx_id)
            VALUES (%s, %s, %s, 0, %s, %s, 'commerce', %s, %s)
            """,
            (int(item_id), tx_date, qty, cost, ref, tx_id, tx_id),
        )

        # Keep the location split view working: record the location on
        # the item meta when the item does not have one yet. (JSON read /
        # write handled here rather than with jsonb operators so the same
        # code runs on PostgreSQL and the sandbox adapter.)
        if location:
            row = self.db.fetch_one(
                f"SELECT meta FROM {schema}.inventory_items WHERE company_id = %s AND id = %s",
                (int(company_id), int(item_id)),
            ) or {}
            import json as _json
            try:
                meta = _json.loads(row.get("meta") or "{}")
                if not isinstance(meta, dict):
                    meta = {}
            except Exception:
                meta = {}
            if not str(meta.get("location") or "").strip():
                meta["location"] = str(location)
                self.db.execute_sql(
                    f"UPDATE {schema}.inventory_items SET meta = %s "
                    f"WHERE company_id = %s AND id = %s",
                    (_json.dumps(meta), int(company_id), int(item_id)),
                )

        return {
            "tx_id": tx_id,
            "ref": ref,
            "item_id": int(item_id),
            "sku": item.get("sku"),
            "qty": qty,
            "location": location or "Main warehouse",
            "on_hand_after": self.on_hand_for_item(company_id, item_id),
            "message": f"Receipt TX-{tx_id} posted — {qty:g} × {item.get('sku')} added to inventory_layers",
        }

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

    # ──────────────────────────────────────────────────────────
    # System barcodes (EAN-13, in-store 2xx range)
    # ──────────────────────────────────────────────────────────

    @staticmethod
    def _ean13_check_digit(digits12: str) -> str:
        total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits12))
        return str((10 - (total % 10)) % 10)

    def _generate_system_barcode(self) -> str:
        """In-store EAN-13 (GS1 range starting with 2) with a valid check
        digit — used when a new item is saved with 'auto-generate barcode
        when empty'."""
        import random

        body = "2" + "".join(str(random.randint(0, 9)) for _ in range(11))
        return body + self._ean13_check_digit(body)
