# BackEnd/Services/commerce/commerce_operations_service.py
"""
FinSage Commerce — Phase 5 (Complete commerce operations) service layer.

Real warehouse workflow entities, replacing the Phase 2/3 derived-view
fulfilment queue:

    • Fulfilment runs — create → pick (per-line) → pack (per-line) →
      dispatch (carrier + tracking, stock decrement via the EXISTING
      inventory ledger) → complete. Cancels release reservations.
    • Returns & refunds — RMA lifecycle: requested → approved/rejected →
      receiving → received → refunded. Resellable receipts restock through
      inventory_tx (source='commerce'); refunds are capped by the order
      total minus refunds already recorded.
    • Pricing rules — channel / product / store-wide prices that overlay
      the base item price (sales_price) and the listing external_price.

All stock writes go through CommerceInventoryService so the on-hand
balance and every FinSage report that reads stock stay correct — the
same "Commerce writes the stock truth" decision as Phase 2.
"""

from __future__ import annotations

import logging
from datetime import date

from BackEnd.Services.commerce.commerce_service import provider_display

logger = logging.getLogger("finsage.commerce")

# Fulfilment pipeline (DB status → UI stage label)
FULFILMENT_STAGES = {
    "picking":    "Picking",
    "picked":     "Ready to pack",
    "packing":    "Packing",
    "packed":     "Ready to dispatch",
    "dispatched": "In transit",
    "completed":  "Completed",
    "cancelled":  "Cancelled",
}
ACTIVE_FULFILMENT_STATUSES = ("picking", "picked", "packing", "packed", "dispatched")

RETURN_STATUSES = {
    "requested": "Requested",
    "approved":  "Approved",
    "rejected":  "Rejected",
    "receiving": "Receiving",
    "received":  "Received",
    "refunded":  "Refunded",
}

PRICE_SCOPES = ("global", "channel", "product")
PRICE_RULE_TYPES = ("channel_price", "sale", "markdown")
RETURN_CONDITIONS = ("resellable", "damaged", "quarantine")


class OperationsError(Exception):
    """Domain validation failure — routes surface it as a 400."""


def _stage_label(status: str | None) -> str:
    return FULFILMENT_STAGES.get(str(status or ""), "Picking")


def _pence(value) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


class CommerceOperationsService:
    def __init__(self, db_service, inventory_service=None):
        self.db = db_service
        self.inv = inventory_service

    def _inv(self):
        if self.inv is None:
            from BackEnd.Services.commerce.commerce_inventory_service import (
                CommerceInventoryService,
            )
            self.inv = CommerceInventoryService(self.db)
        return self.inv

    # ══════════════════════════════════════════════════════════
    # Fulfilment — queue / board
    # ══════════════════════════════════════════════════════════

    def fulfilment_queue(self, company_id: int, *, status: str = "",
                         q: str = "", limit: int = 100) -> dict:
        schema = f"company_{int(company_id)}"
        params: list = [int(company_id)]
        filter_sql = ""
        if status:
            filter_sql += " AND f.status = %s"
            params.append(str(status))
        if q:
            filter_sql += (" AND (f.order_number ILIKE %s OR f.tracking_number ILIKE %s"
                           " OR o.customer_name ILIKE %s)")
            like = f"%{q}%"
            params.extend([like, like, like])

        rows = self.db.fetch_all(
            f"""
            SELECT f.id, f.order_number, f.status, f.priority, f.warehouse,
                   f.carrier, f.tracking_number, f.destination,
                   o.customer_name, o.provider, o.total, o.currency,
                   (SELECT COALESCE(SUM(l.qty_ordered), 0)
                      FROM {schema}.commerce_fulfilment_lines l
                      WHERE l.fulfilment_id = f.id) AS units,
                   (SELECT COALESCE(SUM(l.qty_picked), 0)
                      FROM {schema}.commerce_fulfilment_lines l
                      WHERE l.fulfilment_id = f.id) AS units_picked,
                   (SELECT COALESCE(SUM(l.qty_packed), 0)
                      FROM {schema}.commerce_fulfilment_lines l
                      WHERE l.fulfilment_id = f.id) AS units_packed,
                   f.created_at, f.dispatched_at
            FROM {schema}.commerce_fulfilments f
            LEFT JOIN {schema}.commerce_orders o ON o.id = f.order_id
            WHERE f.company_id = %s {filter_sql}
            ORDER BY CASE f.priority WHEN 'Express' THEN 0 WHEN 'High' THEN 1 ELSE 2 END,
                     f.created_at
            LIMIT %s
            """,
            tuple(params + [int(limit)]),
        ) or []

        for r in rows:
            r["stage"] = _stage_label(r.get("status"))
            r["channel"] = provider_display(r.get("provider"))
            r["total"] = _pence(r.get("total"))
            r["progress"] = _progress(r)
            r["label"] = f"FUL-{int(r.get('id') or 0):04d}"

        counts = {s: 0 for s in FULFILMENT_STAGES}
        for row in self.db.fetch_all(
            f"SELECT status, COUNT(*) AS n FROM {schema}.commerce_fulfilments "
            f"WHERE company_id = %s GROUP BY status",
            (int(company_id),),
        ) or []:
            counts[str(row["status"])] = int(row["n"] or 0)

        kpis = {
            "ready_to_pick": counts.get("picking", 0),
            "ready_to_pack": counts.get("picked", 0) + counts.get("packing", 0),
            "ready_to_dispatch": counts.get("packed", 0),
            "in_transit": counts.get("dispatched", 0),
            "completed": counts.get("completed", 0),
            "exceptions": counts.get("cancelled", 0),
        }
        return {"kpis": kpis, "stages": counts, "queue": rows}

    def fulfilment_detail(self, company_id: int, fulfilment_id: int) -> dict | None:
        schema = f"company_{int(company_id)}"
        run = self.db.fetch_one(
            f"""
            SELECT f.*, o.customer_name, o.provider, o.total AS order_total,
                   o.currency AS order_currency
            FROM {schema}.commerce_fulfilments f
            LEFT JOIN {schema}.commerce_orders o ON o.id = f.order_id
            WHERE f.company_id = %s AND f.id = %s LIMIT 1
            """,
            (int(company_id), int(fulfilment_id)),
        )
        if not run:
            return None
        lines = self.db.fetch_all(
            f"""
            SELECT id, sku, title, qty_ordered, qty_picked, qty_packed, qty_shipped
            FROM {schema}.commerce_fulfilment_lines
            WHERE company_id = %s AND fulfilment_id = %s ORDER BY id
            """,
            (int(company_id), int(fulfilment_id)),
        ) or []
        events = self.db.fetch_all(
            f"""
            SELECT event AS title, meta, created_at AS at
            FROM {schema}.commerce_order_events
            WHERE company_id = %s AND order_id = %s
              AND (meta ILIKE %s OR event ILIKE %s)
            ORDER BY created_at DESC LIMIT 20
            """,
            (int(company_id), int(run.get("order_id") or 0),
             f"%FUL-{int(fulfilment_id):04d}%", f"%FUL-{int(fulfilment_id):04d}%"),
        ) or []
        run = dict(run)
        run["stage"] = _stage_label(run.get("status"))
        run["label"] = f"FUL-{int(run.get('id') or 0):04d}"
        run["channel"] = provider_display(run.get("provider"))
        run["units"] = sum(int(l.get("qty_ordered") or 0) for l in lines)
        run["units_picked"] = sum(int(l.get("qty_picked") or 0) for l in lines)
        run["units_packed"] = sum(int(l.get("qty_packed") or 0) for l in lines)
        return {"fulfilment": run, "lines": lines, "events": events}

    def fulfilment_candidates(self, company_id: int, *, q: str = "",
                              limit: int = 25) -> dict:
        """Paid/processing orders with no active fulfilment run."""
        schema = f"company_{int(company_id)}"
        params: list = [int(company_id)]
        filter_sql = ""
        if q:
            filter_sql += " AND (o.order_number ILIKE %s OR o.customer_name ILIKE %s)"
            like = f"%{q}%"
            params.extend([like, like])
        rows = self.db.fetch_all(
            f"""
            SELECT o.id AS order_id, o.order_number, o.customer_name, o.destination,
                   o.provider, o.total, o.currency, o.items_count, o.created_at
            FROM {schema}.commerce_orders o
            WHERE o.company_id = %s
              AND o.status IN ('paid', 'processing')
              AND NOT EXISTS (
                    SELECT 1 FROM {schema}.commerce_fulfilments f
                    WHERE f.order_id = o.id
                      AND f.status IN ('picking', 'picked', 'packing', 'packed', 'dispatched')
              )
              {filter_sql}
            ORDER BY o.created_at
            LIMIT %s
            """,
            tuple(params + [int(limit)]),
        ) or []
        for r in rows:
            r["channel"] = provider_display(r.get("provider"))
            r["total"] = _pence(r.get("total"))
        return {"orders": rows}

    def create_fulfilment(self, company_id: int, *, order_number: str,
                          priority: str = "Normal", warehouse: str = "Main warehouse",
                          notes: str = "", actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        order = self.db.fetch_one(
            f"""
            SELECT * FROM {schema}.commerce_orders
            WHERE company_id = %s AND order_number = %s LIMIT 1
            """,
            (int(company_id), str(order_number)),
        )
        if not order:
            raise OperationsError(f"Order {order_number} not found")
        if str(order.get("status")) not in ("paid", "processing", "shipped"):
            raise OperationsError(
                f"Order {order_number} is {str(order.get('status')) or 'pending'} — "
                "only paid or processing orders can be fulfilled")
        existing = self.db.fetch_one(
            f"""
            SELECT id FROM {schema}.commerce_fulfilments
            WHERE company_id = %s AND order_id = %s
              AND status IN ('picking', 'picked', 'packing', 'packed', 'dispatched')
            LIMIT 1
            """,
            (int(company_id), int(order["id"])),
        )
        if existing:
            raise OperationsError(
                f"Order {order_number} already has an active fulfilment run")

        items = self.db.fetch_all(
            f"""
            SELECT id, sku, name, qty FROM {schema}.commerce_order_items
            WHERE company_id = %s AND order_id = %s ORDER BY id
            """,
            (int(company_id), int(order["id"])),
        ) or []
        if not items:
            raise OperationsError(f"Order {order_number} has no line items")

        priority = str(priority or "Normal").title()
        if priority not in ("Normal", "High", "Express"):
            priority = "Normal"

        run = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.commerce_fulfilments
                (order_id, order_number, channel, status, priority, destination,
                 warehouse, notes)
            VALUES (%s, %s, %s, 'picking', %s, %s, %s, %s)
            RETURNING id
            """,
            (int(order["id"]), str(order_number), str(order.get("provider") or ""),
             priority, str(order.get("destination") or ""), str(warehouse),
             str(notes or "")),
        )
        run_id = int((run or {}).get("id") or 0)

        for line in items:
            inv_item = self.db.fetch_one(
                f"SELECT id FROM {schema}.inventory_items "
                f"WHERE company_id = %s AND sku = %s LIMIT 1",
                (int(company_id), str(line.get("sku") or "")),
            )
            self.db.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_fulfilment_lines
                    (fulfilment_id, order_item_id, inventory_item_id, sku, title,
                     qty_ordered)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (run_id, int(line.get("id") or 0),
                 int((inv_item or {}).get("id") or 0) or None,
                 str(line.get("sku") or ""), str(line.get("name") or ""),
                 int(line.get("qty") or 0)),
            )

        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_orders
            SET fulfilment_status = 'Picking', updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (int(company_id), int(order["id"])),
        )
        self._order_event(company_id, order["id"],
                          f"Fulfilment run FUL-{run_id:04d} created",
                          f"priority {priority}; {len(items)} lines", actor_user_id)
        logger.info("FUL-%04d created for %s (company_%s)", run_id, order_number,
                    company_id)
        return {"id": run_id, "label": f"FUL-{run_id:04d}",
                "order_number": str(order_number), "lines": len(items)}

    # ── pick / pack ──────────────────────────────────────────────

    def _load_run(self, company_id: int, fulfilment_id: int) -> dict:
        schema = f"company_{int(company_id)}"
        run = self.db.fetch_one(
            f"SELECT * FROM {schema}.commerce_fulfilments "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(fulfilment_id)),
        )
        if not run:
            raise OperationsError(f"Fulfilment run {fulfilment_id} not found")
        return run

    def _apply_line_qtys(self, company_id: int, run: dict, field: str,
                         lines_payload: list, *, cap_field: str) -> list:
        """Validate + apply per-line quantities for pick (cap=qty_ordered)
        or pack (cap=qty_picked). Returns the updated lines."""
        schema = f"company_{int(company_id)}"
        by_id = {}
        for payload in lines_payload or []:
            try:
                by_id[int(payload.get("line_id"))] = int(payload.get("qty") or 0)
            except (TypeError, ValueError):
                raise OperationsError("line_id and integer qty are required")
        if not by_id:
            raise OperationsError("No line quantities supplied")

        rows = self.db.fetch_all(
            f"SELECT id, sku, qty_ordered, qty_picked, qty_packed "
            f"FROM {schema}.commerce_fulfilment_lines "
            f"WHERE company_id = %s AND fulfilment_id = %s",
            (int(company_id), int(run["id"])),
        ) or []
        rows_by_id = {int(r["id"]): r for r in rows}

        updates: list[tuple[int, int]] = []
        for line_id, qty in by_id.items():
            row = rows_by_id.get(line_id)
            if not row:
                raise OperationsError(f"Line {line_id} does not belong to this run")
            cap = int(row.get(cap_field) or 0)
            if qty < 0 or qty > cap:
                raise OperationsError(
                    f"Line {row.get('sku')}: qty must be between 0 and {cap}")
            updates.append((line_id, qty))

        for line_id, qty in updates:
            self.db.execute_sql(
                f"UPDATE {schema}.commerce_fulfilment_lines SET {field} = %s "
                f"WHERE company_id = %s AND id = %s",
                (qty, int(company_id), line_id),
            )

        lines = self.db.fetch_all(
            f"SELECT id, sku, title, qty_ordered, qty_picked, qty_packed "
            f"FROM {schema}.commerce_fulfilment_lines "
            f"WHERE company_id = %s AND fulfilment_id = %s ORDER BY id",
            (int(company_id), int(run["id"])),
        ) or []
        return lines

    def pick(self, company_id: int, fulfilment_id: int, *,
             lines: list, actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        run = self._load_run(company_id, fulfilment_id)
        if str(run.get("status")) not in ("picking", "picked"):
            raise OperationsError(
                f"Run is {_stage_label(run.get('status'))} — picking closed")
        lines = self._apply_line_qtys(company_id, run, "qty_picked", lines,
                                      cap_field="qty_ordered")
        fully_picked = all(
            int(l.get("qty_picked") or 0) >= int(l.get("qty_ordered") or 0)
            for l in lines)
        new_status = "picked" if fully_picked else "picking"
        picked_ts = "CURRENT_TIMESTAMP" if fully_picked else "NULL"
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_fulfilments
            SET status = %s, picker_user_id = %s, picked_at = {picked_ts},
                updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (new_status, int(actor_user_id or 0) or None,
             int(company_id), int(fulfilment_id)),
        )
        self._order_event(company_id, run.get("order_id"),
                          f"FUL-{int(fulfilment_id):04d} picking update",
                          f"{'all lines picked' if fully_picked else 'partial pick'}",
                          actor_user_id)
        return {"status": new_status, "stage": _stage_label(new_status),
                "fully_picked": fully_picked, "lines": lines}

    def pack(self, company_id: int, fulfilment_id: int, *,
             lines: list, actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        run = self._load_run(company_id, fulfilment_id)
        if str(run.get("status")) not in ("picked", "packing", "packed"):
            raise OperationsError(
                f"Run is {_stage_label(run.get('status'))} — pack after picking")
        lines = self._apply_line_qtys(company_id, run, "qty_packed", lines,
                                      cap_field="qty_picked")
        fully_packed = all(
            int(l.get("qty_packed") or 0) >= int(l.get("qty_picked") or 0)
            for l in lines) and any(int(l.get("qty_packed") or 0) > 0 for l in lines)
        new_status = "packed" if fully_packed else "packing"
        packed_ts = "CURRENT_TIMESTAMP" if fully_packed else "NULL"
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_fulfilments
            SET status = %s, packed_user_id = %s, packed_at = {packed_ts},
                updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (new_status, int(actor_user_id or 0) or None,
             int(company_id), int(fulfilment_id)),
        )
        self._order_event(company_id, run.get("order_id"),
                          f"FUL-{int(fulfilment_id):04d} packing update",
                          f"{'ready to dispatch' if fully_packed else 'partial pack'}",
                          actor_user_id)
        return {"status": new_status, "stage": _stage_label(new_status),
                "fully_packed": fully_packed, "lines": lines}

    # ── dispatch / complete / cancel ─────────────────────────────

    def dispatch(self, company_id: int, fulfilment_id: int, *, carrier: str,
                 tracking_number: str = "", label_ref: str = "",
                 actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        run = self._load_run(company_id, fulfilment_id)
        if str(run.get("status")) != "packed":
            raise OperationsError(
                f"Run is {_stage_label(run.get('status'))} — only ready-to-dispatch runs can ship")
        carrier = str(carrier or "").strip()
        if not carrier:
            raise OperationsError("A carrier is required to dispatch")

        lines = self.db.fetch_all(
            f"""
            SELECT id, sku, qty_packed, inventory_item_id
            FROM {schema}.commerce_fulfilment_lines
            WHERE company_id = %s AND fulfilment_id = %s AND qty_packed > 0
            """,
            (int(company_id), int(fulfilment_id)),
        ) or []

        # Physical stock decrement through the EXISTING inventory ledger
        # (same decision as the stocktake approval: inventory_tx source='commerce').
        posted = []
        for line in lines:
            item_id = int(line.get("inventory_item_id") or 0)
            if not item_id:
                logger.warning("FUL-%04d line %s has no inventory item — stock not posted",
                               int(fulfilment_id), line.get("sku"))
                continue
            result = self._inv().create_stock_adjustment(
                company_id, item_id=item_id,
                qty_delta=-float(int(line.get("qty_packed") or 0)),
                reason=f"Fulfilment FUL-{int(fulfilment_id):04d} dispatch "
                       f"({line.get('sku')})",
                actor_user_id=actor_user_id,
            )
            posted.append({"sku": line.get("sku"), **result})
            self.db.execute_sql(
                f"UPDATE {schema}.commerce_fulfilment_lines SET qty_shipped = qty_packed "
                f"WHERE company_id = %s AND id = %s",
                (int(company_id), int(line["id"])),
            )

        # Consume the order's active stock reservations (allocated at import).
        for resv in self.db.fetch_all(
            f"SELECT id FROM {schema}.commerce_stock_reservations "
            f"WHERE company_id = %s AND order_id = %s AND status = 'active'",
            (int(company_id), int(run.get("order_id") or 0)),
        ) or []:
            self._inv().consume_reservation(company_id, int(resv["id"]))

        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_fulfilments
            SET status = 'dispatched', carrier = %s, tracking_number = %s,
                label_ref = %s, dispatched_user_id = %s,
                dispatched_at = CURRENT_TIMESTAMP, updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (carrier, str(tracking_number or ""), str(label_ref or ""),
             int(actor_user_id or 0) or None, int(company_id), int(fulfilment_id)),
        )
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_orders
            SET fulfilment_status = 'In transit', updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (int(company_id), int(run.get("order_id") or 0)),
        )
        self._order_event(company_id, run.get("order_id"),
                          f"FUL-{int(fulfilment_id):04d} dispatched via {carrier}",
                          f"tracking {tracking_number or 'n/a'}; "
                          f"{len(posted)} stock postings", actor_user_id)
        return {"status": "dispatched", "stage": "In transit", "carrier": carrier,
                "tracking_number": str(tracking_number or ""), "stock_postings": posted}

    def complete(self, company_id: int, fulfilment_id: int, *,
                 actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        run = self._load_run(company_id, fulfilment_id)
        if str(run.get("status")) != "dispatched":
            raise OperationsError(
                f"Run is {_stage_label(run.get('status'))} — complete after dispatch")
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_fulfilments
            SET status = 'completed', completed_at = CURRENT_TIMESTAMP, updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (int(company_id), int(fulfilment_id)),
        )
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_orders
            SET fulfilment_status = 'Completed', status = 'completed', updated_at = NOW()
            WHERE company_id = %s AND id = %s AND status <> 'cancelled'
            """,
            (int(company_id), int(run.get("order_id") or 0)),
        )
        self._order_event(company_id, run.get("order_id"),
                          f"FUL-{int(fulfilment_id):04d} completed",
                          "delivered confirmation", actor_user_id)
        return {"status": "completed", "stage": "Completed"}

    def cancel(self, company_id: int, fulfilment_id: int, *, reason: str = "",
               actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        run = self._load_run(company_id, fulfilment_id)
        if str(run.get("status")) in ("completed", "cancelled"):
            raise OperationsError(
                f"Run is already {_stage_label(run.get('status'))}")
        for resv in self.db.fetch_all(
            f"SELECT id FROM {schema}.commerce_stock_reservations "
            f"WHERE company_id = %s AND order_id = %s AND status = 'active'",
            (int(company_id), int(run.get("order_id") or 0)),
        ) or []:
            self._inv().release_reservation(company_id, int(resv["id"]))
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_fulfilments
            SET status = 'cancelled', cancelled_at = CURRENT_TIMESTAMP,
                cancel_reason = %s, updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (str(reason or "Cancelled by operator"), int(company_id), int(fulfilment_id)),
        )
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_orders
            SET fulfilment_status = 'Cancelled', updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (int(company_id), int(run.get("order_id") or 0)),
        )
        self._order_event(company_id, run.get("order_id"),
                          f"FUL-{int(fulfilment_id):04d} cancelled",
                          str(reason or "no reason given"), actor_user_id)
        return {"status": "cancelled", "stage": "Cancelled"}

    # ══════════════════════════════════════════════════════════
    # Returns & refunds
    # ══════════════════════════════════════════════════════════

    def returns_list(self, company_id: int, *, status: str = "", q: str = "",
                     limit: int = 100) -> dict:
        schema = f"company_{int(company_id)}"
        params: list = [int(company_id)]
        filter_sql = ""
        if status:
            filter_sql += " AND r.status = %s"
            params.append(str(status))
        if q:
            filter_sql += " AND (r.rma_number ILIKE %s OR r.order_number ILIKE %s)"
            like = f"%{q}%"
            params.extend([like, like])
        rows = self.db.fetch_all(
            f"""
            SELECT r.id, r.rma_number, r.order_number, r.channel, r.status,
                   r.reason, r.resolution, r.restock, r.currency,
                   r.requested_total, r.refunded_total, r.requested_at,
                   o.customer_name,
                   (SELECT COALESCE(SUM(l.qty_returned), 0)
                      FROM {schema}.commerce_return_lines l
                      WHERE l.return_id = r.id) AS units
            FROM {schema}.commerce_returns r
            LEFT JOIN {schema}.commerce_orders o ON o.id = r.order_id
            WHERE r.company_id = %s {filter_sql}
            ORDER BY r.requested_at DESC
            LIMIT %s
            """,
            tuple(params + [int(limit)]),
        ) or []
        for r in rows:
            r["label"] = str(r.get("rma_number"))
            r["status_label"] = RETURN_STATUSES.get(str(r.get("status")), "Requested")
            r["requested_total"] = _pence(r.get("requested_total"))
            r["refunded_total"] = _pence(r.get("refunded_total"))

        counts = self.db.fetch_all(
            f"SELECT status, COUNT(*) AS n FROM {schema}.commerce_returns "
            f"WHERE company_id = %s GROUP BY status",
            (int(company_id),),
        ) or []
        by_status = {str(c["status"]): int(c["n"] or 0) for c in counts}
        month = self.db.fetch_one(
            f"""
            SELECT COALESCE(SUM(amount), 0) AS refunded
            FROM {schema}.commerce_refunds
            WHERE company_id = %s AND created_at >= date_trunc('month', NOW())
            """,
            (int(company_id),),
        ) or {}
        kpis = {
            "open": sum(n for s, n in by_status.items()
                        if s in ("requested", "approved", "receiving")),
            "awaiting_approval": by_status.get("requested", 0),
            "refunded_month": _pence(month.get("refunded")),
            "completed": by_status.get("received", 0) + by_status.get("refunded", 0),
        }
        return {"kpis": kpis, "returns": rows}

    def return_detail(self, company_id: int, return_id: int) -> dict | None:
        schema = f"company_{int(company_id)}"
        rma = self.db.fetch_one(
            f"""
            SELECT r.*, o.customer_name, o.total AS order_total, o.provider
            FROM {schema}.commerce_returns r
            LEFT JOIN {schema}.commerce_orders o ON o.id = r.order_id
            WHERE r.company_id = %s AND r.id = %s LIMIT 1
            """,
            (int(company_id), int(return_id)),
        )
        if not rma:
            return None
        lines = self.db.fetch_all(
            f"""
            SELECT id, sku, title, unit_price, qty_returned, qty_received, item_condition
            FROM {schema}.commerce_return_lines
            WHERE company_id = %s AND return_id = %s ORDER BY id
            """,
            (int(company_id), int(return_id)),
        ) or []
        refunds = self.db.fetch_all(
            f"""
            SELECT id, amount, currency, method, provider_ref, status, created_at
            FROM {schema}.commerce_refunds
            WHERE company_id = %s AND return_id = %s ORDER BY id
            """,
            (int(company_id), int(return_id)),
        ) or []
        rma = dict(rma)
        rma["status_label"] = RETURN_STATUSES.get(str(rma.get("status")), "Requested")
        rma["channel"] = provider_display(rma.get("provider"))
        rma["requested_total"] = _pence(rma.get("requested_total"))
        rma["refunded_total"] = _pence(rma.get("refunded_total"))
        return {"return": rma, "lines": lines, "refunds": refunds}

    def create_return(self, company_id: int, *, order_number: str,
                      lines: list, reason: str = "",
                      resolution: str = "refund", restock: bool = True,
                      customer_note: str = "",
                      actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        order = self.db.fetch_one(
            f"""
            SELECT * FROM {schema}.commerce_orders
            WHERE company_id = %s AND order_number = %s LIMIT 1
            """,
            (int(company_id), str(order_number)),
        )
        if not order:
            raise OperationsError(f"Order {order_number} not found")
        if str(order.get("status")) in ("pending", "cancelled"):
            raise OperationsError(
                f"Order {order_number} is {str(order.get('status'))} — returns apply to "
                "paid orders")
        resolution = str(resolution or "refund")
        if resolution not in ("refund", "replace", "store_credit"):
            raise OperationsError("resolution must be refund, replace or store_credit")

        if not lines:
            raise OperationsError("At least one return line is required")

        order_items = {
            int(i["id"]): i for i in (self.db.fetch_all(
                f"SELECT id, sku, name, qty, unit_price FROM {schema}.commerce_order_items "
                f"WHERE company_id = %s AND order_id = %s",
                (int(company_id), int(order["id"])),
            ) or [])
        }

        open_qty: dict[int, int] = {}
        for row in self.db.fetch_all(
            f"""
            SELECT l.order_item_id, COALESCE(SUM(l.qty_returned), 0) AS on_return
            FROM {schema}.commerce_return_lines l
            JOIN {schema}.commerce_returns r ON r.id = l.return_id
            WHERE r.company_id = %s AND r.order_id = %s
              AND r.status NOT IN ('rejected')
            GROUP BY l.order_item_id
            """,
            (int(company_id), int(order["id"])),
        ) or []:
            try:
                open_qty[int(row["order_item_id"])] = int(row["on_return"] or 0)
            except (TypeError, ValueError):
                continue

        prepared = []
        total = 0.0
        for payload in lines:
            try:
                item_id = int(payload.get("order_item_id"))
                qty = int(payload.get("qty") or 0)
            except (TypeError, ValueError):
                raise OperationsError("order_item_id and integer qty are required")
            item = order_items.get(item_id)
            if not item:
                raise OperationsError(
                    f"Line {item_id} does not belong to order {order_number}")
            already = open_qty.get(item_id, 0)
            allowed = int(item.get("qty") or 0) - already
            if qty <= 0 or qty > allowed:
                raise OperationsError(
                    f"{item.get('sku')}: qty must be between 1 and {allowed}")
            condition = str(payload.get("condition") or "resellable")
            if condition not in RETURN_CONDITIONS:
                condition = "resellable"
            unit_price = _pence(item.get("unit_price"))
            total += unit_price * qty
            prepared.append((item, qty, condition, unit_price))

        seq = self.db.fetch_one(
            f"""
            SELECT COUNT(*) + 1 AS n FROM {schema}.commerce_returns
            WHERE company_id = %s AND requested_at >= date_trunc('day', NOW())
            """,
            (int(company_id),),
        ) or {}
        rma_number = f"RM-{date.today():%Y%m%d}-{int(seq.get('n') or 1):04d}"

        rma = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.commerce_returns
                (rma_number, order_id, order_number, channel, status, reason,
                 resolution, customer_note, restock, currency, requested_total,
                 requested_by)
            VALUES (%s, %s, %s, %s, 'requested', %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (rma_number, int(order["id"]), str(order_number),
             str(order.get("provider") or ""), str(reason or ""),
             resolution, str(customer_note or ""), bool(restock),
             str(order.get("currency") or "ZAR"), round(total, 2),
             int(actor_user_id or 0) or None),
        )
        rma_id = int((rma or {}).get("id") or 0)
        for item, qty, condition, unit_price in prepared:
            inv_item = self.db.fetch_one(
                f"SELECT id FROM {schema}.inventory_items "
                f"WHERE company_id = %s AND sku = %s LIMIT 1",
                (int(company_id), str(item.get("sku") or "")),
            )
            self.db.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_return_lines
                    (return_id, order_item_id, inventory_item_id, sku, title,
                     unit_price, qty_returned, item_condition)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (rma_id, int(item["id"]),
                 int((inv_item or {}).get("id") or 0) or None,
                 str(item.get("sku") or ""), str(item.get("name") or ""),
                 unit_price, qty, condition),
            )
        logger.info("RMA %s created for %s (company_%s)", rma_number, order_number,
                    company_id)
        return {"id": rma_id, "rma_number": rma_number,
                "requested_total": round(total, 2), "lines": len(prepared)}

    def decide_return(self, company_id: int, return_id: int, *, approve: bool,
                      note: str = "", actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        rma = self.db.fetch_one(
            f"SELECT * FROM {schema}.commerce_returns "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(return_id)),
        )
        if not rma:
            raise OperationsError(f"RMA {return_id} not found")
        if str(rma.get("status")) != "requested":
            raise OperationsError(
                f"RMA {rma.get('rma_number')} is "
                f"{RETURN_STATUSES.get(str(rma.get('status')), 'closed')} — decision already made")
        new_status = "approved" if approve else "rejected"
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_returns
            SET status = %s, internal_note = %s, decided_by = %s,
                decided_at = CURRENT_TIMESTAMP, updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (new_status, str(note or ""), int(actor_user_id or 0) or None,
             int(company_id), int(return_id)),
        )
        return {"status": new_status,
                "status_label": RETURN_STATUSES[new_status],
                "rma_number": str(rma.get("rma_number"))}

    def receive_return(self, company_id: int, return_id: int, *,
                       lines: list, actor_user_id: int | None = None) -> dict:
        """Record received units per line. Resellable units restock through
        the EXISTING inventory ledger (source='commerce') when the RMA is
        flagged restock."""
        schema = f"company_{int(company_id)}"
        rma = self.db.fetch_one(
            f"SELECT * FROM {schema}.commerce_returns "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(return_id)),
        )
        if not rma:
            raise OperationsError(f"RMA {return_id} not found")
        if str(rma.get("status")) not in ("approved", "receiving"):
            raise OperationsError(
                f"RMA {rma.get('rma_number')} is "
                f"{RETURN_STATUSES.get(str(rma.get('status')), 'closed')} — "
                "only approved RMAs can receive stock")

        by_id = {}
        for payload in lines or []:
            try:
                by_id[int(payload.get("line_id"))] = (
                    int(payload.get("qty_received") or 0),
                    str(payload.get("condition") or ""),
                )
            except (TypeError, ValueError):
                raise OperationsError("line_id and integer qty_received are required")
        if not by_id:
            raise OperationsError("No received quantities supplied")

        rows = {
            int(r["id"]): r for r in (self.db.fetch_all(
                f"SELECT id, sku, qty_returned, qty_received, item_condition, "
                f"inventory_item_id FROM {schema}.commerce_return_lines "
                f"WHERE company_id = %s AND return_id = %s",
                (int(company_id), int(return_id)),
            ) or [])
        }

        restocked = []
        for line_id, (qty, condition) in by_id.items():
            row = rows.get(line_id)
            if not row:
                raise OperationsError(f"Line {line_id} does not belong to RMA {rma.get('rma_number')}")
            outstanding = int(row.get("qty_returned") or 0) - int(row.get("qty_received") or 0)
            if qty < 0 or qty > outstanding:
                raise OperationsError(
                    f"{row.get('sku')}: qty_received must be between 0 and {outstanding}")
            new_condition = condition if condition in RETURN_CONDITIONS else str(row.get("item_condition"))
            self.db.execute_sql(
                f"""
                UPDATE {schema}.commerce_return_lines
                SET qty_received = qty_received + %s, item_condition = %s
                WHERE company_id = %s AND id = %s
                """,
                (qty, new_condition, int(company_id), line_id),
            )
            if (qty > 0 and bool(rma.get("restock")) and new_condition == "resellable"
                    and int(row.get("inventory_item_id") or 0)):
                post = self._inv().create_stock_adjustment(
                    company_id, item_id=int(row["inventory_item_id"]),
                    qty_delta=float(qty),
                    reason=f"Return {rma.get('rma_number')} restock ({row.get('sku')})",
                    actor_user_id=actor_user_id,
                )
                restocked.append({"sku": row.get("sku"), **post})

        lines_now = self.db.fetch_all(
            f"SELECT qty_returned, qty_received FROM {schema}.commerce_return_lines "
            f"WHERE company_id = %s AND return_id = %s",
            (int(company_id), int(return_id)),
        ) or []
        fully = all(
            int(l.get("qty_received") or 0) >= int(l.get("qty_returned") or 0)
            for l in lines_now)
        any_received = any(int(l.get("qty_received") or 0) > 0 for l in lines_now)
        if fully:
            new_status = "received"
        elif any_received:
            new_status = "receiving"
        else:
            new_status = str(rma.get("status"))
        if new_status == "received" and _pence(rma.get("refunded_total")) >= _pence(rma.get("requested_total")) > 0:
            new_status = "refunded"
        completed_ts = "CURRENT_TIMESTAMP" if new_status == "received" else "NULL"
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_returns
            SET status = %s, completed_at = {completed_ts}, updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (new_status, int(company_id), int(return_id)),
        )
        return {"status": new_status,
                "status_label": RETURN_STATUSES[new_status],
                "restocked": restocked}

    def record_refund(self, company_id: int, return_id: int | None, *,
                      amount: float, method: str = "original_payment",
                      provider_ref: str = "", reason: str = "",
                      actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        rma = None
        if return_id:
            rma = self.db.fetch_one(
                f"SELECT * FROM {schema}.commerce_returns "
                f"WHERE company_id = %s AND id = %s LIMIT 1",
                (int(company_id), int(return_id)),
            )
            if not rma:
                raise OperationsError(f"RMA {return_id} not found")
            if str(rma.get("status")) == "rejected":
                raise OperationsError("A rejected RMA cannot be refunded")
        else:
            raise OperationsError("return_id is required")

        amount = _pence(amount)
        if amount <= 0:
            raise OperationsError("Refund amount must be positive")

        order = self.db.fetch_one(
            f"SELECT id, order_number, total, currency, provider "
            f"FROM {schema}.commerce_orders WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(rma.get("order_id") or 0)),
        )
        if not order:
            raise OperationsError("The RMA's order no longer exists")

        refunded = self.db.fetch_one(
            f"SELECT COALESCE(SUM(amount), 0) AS total FROM {schema}.commerce_refunds "
            f"WHERE company_id = %s AND order_id = %s",
            (int(company_id), int(order["id"])),
        ) or {}
        already = _pence(refunded.get("total"))
        cap = _pence(order.get("total"))
        if already + amount > cap + 0.009:
            raise OperationsError(
                f"Refund exceeds the order total — {already:.2f} of {cap:.2f} already refunded")

        method = str(method or "original_payment")
        if method not in ("original_payment", "store_credit", "manual"):
            raise OperationsError("method must be original_payment, store_credit or manual")

        refund = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.commerce_refunds
                (return_id, order_id, order_number, channel, amount, currency,
                 method, provider_ref, status, reason, processed_by, processed_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'processed', %s, %s,
                    CURRENT_TIMESTAMP)
            RETURNING id
            """,
            (int(return_id), int(order["id"]), str(order["order_number"]),
             str(order.get("provider") or ""), amount,
             str(order.get("currency") or "ZAR"), method,
             str(provider_ref or ""), str(reason or ""),
             int(actor_user_id or 0) or None),
        )
        refunded_total = _pence(rma.get("refunded_total")) + amount
        if refunded_total >= _pence(rma.get("requested_total")) > 0:
            new_status = "refunded"
        elif str(rma.get("status")) in ("requested",):
            new_status = "requested"  # refund before decision stays pending
        else:
            new_status = str(rma.get("status"))
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_returns
            SET refunded_total = %s, status = %s, updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (refunded_total, new_status, int(company_id), int(return_id)),
        )
        return {"refund_id": int((refund or {}).get("id") or 0),
                "amount": amount, "refunded_total": refunded_total,
                "return_status": new_status,
                "order_total": cap, "already_refunded": already}

    # ══════════════════════════════════════════════════════════
    # Pricing rules & listing management
    # ══════════════════════════════════════════════════════════

    def price_rules(self, company_id: int, *, active_only: bool = False) -> dict:
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"""
            SELECT p.id, p.name, p.scope, p.channel_id, p.sku, p.rule_type,
                   p.price, p.compare_at, p.starts_at, p.ends_at, p.is_active,
                   c.provider AS channel_provider, i.name AS product_name,
                   i.sales_price AS base_price
            FROM {schema}.commerce_price_rules p
            LEFT JOIN {schema}.commerce_channels c ON c.id = p.channel_id
            LEFT JOIN {schema}.inventory_items i ON i.sku = p.sku AND i.company_id = p.company_id
            WHERE p.company_id = %s
            ORDER BY p.is_active DESC, p.created_at DESC
            """,
            (int(company_id),),
        ) or []
        if active_only:
            rows = [r for r in rows if r.get("is_active")]
        for r in rows:
            r["channel"] = provider_display(r.get("channel_provider")) if r.get("channel_id") else None
            r["price"] = _pence(r.get("price"))
            r["compare_at"] = _pence(r.get("compare_at")) or None
            r["base_price"] = _pence(r.get("base_price"))
            r["label"] = f"PR-{int(r.get('id') or 0):03d}"
        return {"rules": rows}

    def create_price_rule(self, company_id: int, *, name: str, scope: str,
                          rule_type: str, price: float, channel_id: int | None = None,
                          sku: str = "", compare_at: float | None = None,
                          starts_at: str | None = None, ends_at: str | None = None,
                          actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        name = str(name or "").strip()
        if not name:
            raise OperationsError("A rule name is required")
        scope = str(scope or "product")
        rule_type = str(rule_type or "channel_price")
        if scope not in PRICE_SCOPES:
            raise OperationsError("scope must be global, channel or product")
        if rule_type not in PRICE_RULE_TYPES:
            raise OperationsError("rule_type must be channel_price, sale or markdown")
        price = _pence(price)
        if price <= 0:
            raise OperationsError("price must be positive")
        if scope == "channel":
            channel_id = int(channel_id or 0)
            if not channel_id:
                raise OperationsError("channel scope requires a channel")
            exists = self.db.fetch_one(
                f"SELECT id FROM {schema}.commerce_channels "
                f"WHERE company_id = %s AND id = %s LIMIT 1",
                (int(company_id), channel_id),
            )
            if not exists:
                raise OperationsError(f"Channel {channel_id} not found")
        else:
            channel_id = None
        if scope == "product":
            sku = str(sku or "").strip()
            if not sku:
                raise OperationsError("product scope requires a SKU")
        else:
            sku = None
        if compare_at is not None:
            compare_at = _pence(compare_at) or None

        row = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.commerce_price_rules
                (name, scope, channel_id, sku, rule_type, price, compare_at,
                 starts_at, ends_at, is_active, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE, %s)
            RETURNING id
            """,
            (name, scope, channel_id, sku, rule_type, price, compare_at,
             starts_at or None, ends_at or None,
             int(actor_user_id or 0) or None),
        )
        rule_id = int((row or {}).get("id") or 0)
        return {"id": rule_id, "label": f"PR-{rule_id:03d}", "name": name}

    def update_price_rule(self, company_id: int, rule_id: int, *,
                          is_active: bool | None = None,
                          price: float | None = None,
                          name: str | None = None,
                          ends_at: str | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        existing = self.db.fetch_one(
            f"SELECT id FROM {schema}.commerce_price_rules "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(rule_id)),
        )
        if not existing:
            raise OperationsError(f"Price rule {rule_id} not found")
        sets, params = [], []
        if is_active is not None:
            sets.append("is_active = %s")
            params.append(bool(is_active))
        if price is not None:
            p = _pence(price)
            if p <= 0:
                raise OperationsError("price must be positive")
            sets.append("price = %s")
            params.append(p)
        if name:
            sets.append("name = %s")
            params.append(str(name).strip())
        if ends_at is not None:
            sets.append("ends_at = %s")
            params.append(ends_at or None)
        if not sets:
            raise OperationsError("Nothing to update")
        sets.append("updated_at = NOW()")
        params.extend([int(company_id), int(rule_id)])
        self.db.execute_sql(
            f"UPDATE {schema}.commerce_price_rules SET {', '.join(sets)} "
            f"WHERE company_id = %s AND id = %s",
            tuple(params),
        )
        return {"id": int(rule_id), "updated": True}

    def delete_price_rule(self, company_id: int, rule_id: int) -> dict:
        schema = f"company_{int(company_id)}"
        self.db.execute_sql(
            f"DELETE FROM {schema}.commerce_price_rules "
            f"WHERE company_id = %s AND id = %s",
            (int(company_id), int(rule_id)),
        )
        return {"id": int(rule_id), "deleted": True}

    def pricing_preview(self, company_id: int, *, q: str = "",
                        limit: int = 60) -> dict:
        """Listing-level effective price: base (sales_price) overlaid by the
        best active rule — channel-specific beats product beats global."""
        schema = f"company_{int(company_id)}"
        params: list = [int(company_id), int(company_id), int(company_id),
                        int(company_id), int(company_id)]
        filter_sql = ""
        if q:
            filter_sql += " AND (i.sku ILIKE %s OR i.name ILIKE %s)"
            like = f"%{q}%"
            params.extend([like, like])
        rows = self.db.fetch_all(
            f"""
            SELECT i.id AS item_id, i.sku, i.name AS product,
                   i.sales_price AS base_price,
                   cl.id AS listing_id, cl.external_price,
                   cl.listing_status, c.provider, c.seller_name AS channel_name,
                   (SELECT MIN(p.price) FROM {schema}.commerce_price_rules p
                      WHERE p.company_id = %s AND p.is_active = TRUE
                        AND p.scope = 'global') AS global_price,
                   (SELECT MIN(p.price) FROM {schema}.commerce_price_rules p
                      WHERE p.company_id = %s AND p.is_active = TRUE
                        AND p.scope = 'product' AND p.sku = i.sku) AS product_price,
                   (SELECT MIN(p.price) FROM {schema}.commerce_price_rules p
                      WHERE p.company_id = %s AND p.is_active = TRUE
                        AND p.scope = 'channel' AND p.channel_id = cl.channel_id) AS channel_price
            FROM {schema}.inventory_items i
            LEFT JOIN {schema}.commerce_channel_listings cl
                   ON cl.inventory_item_id = i.id AND cl.company_id = %s
            LEFT JOIN {schema}.commerce_channels c ON c.id = cl.channel_id
            WHERE i.company_id = %s AND i.is_active = TRUE {filter_sql}
            ORDER BY i.name
            LIMIT %s
            """,
            tuple(params + [int(limit)]),
        ) or []
        out = []
        for r in rows:
            base = _pence(r.get("base_price"))
            candidates = [
                ("global", _pence(r.get("global_price"))),
                ("product", _pence(r.get("product_price"))),
                ("channel", _pence(r.get("channel_price"))),
            ]
            applicable = [(s, p) for s, p in candidates if p > 0]
            if applicable:
                source, effective = min(applicable, key=lambda t: t[1])
            else:
                source, effective = "base", base
            out.append({
                "sku": r.get("sku"), "product": r.get("product"),
                "channel": provider_display(r.get("provider")) if r.get("listing_id") else None,
                "listing_status": str(r.get("listing_status") or ""),
                "base_price": base,
                "effective_price": round(effective, 2),
                "price_source": source,
            })
        return {"rows": out}

    # ── shared helpers ───────────────────────────────────────────

    def _order_event(self, company_id: int, order_id, event: str,
                     meta: str, actor_user_id: int | None) -> None:
        if not order_id:
            return
        schema = f"company_{int(company_id)}"
        try:
            self.db.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_order_events
                    (order_id, event, meta, actor_user_id)
                VALUES (%s, %s, %s, %s)
                """,
                (int(order_id), str(event), str(meta or ""),
                 int(actor_user_id or 0) or None),
            )
        except Exception:  # event log must never break the workflow
            logger.warning("order event insert failed for order %s", order_id)


def _progress(row: dict) -> int:
    ordered = int(row.get("units") or 0)
    packed = int(row.get("units_packed") or 0)
    picked = int(row.get("units_picked") or 0)
    if str(row.get("status")) in ("completed",):
        return 100
    if str(row.get("status")) in ("dispatched",):
        return 90
    if ordered <= 0:
        return 0
    return min(99, int((max(picked, packed) / ordered) * 100))
