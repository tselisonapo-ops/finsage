# BackEnd/Services/commerce/connectors/sync_runner.py
"""
Synchronisation runner — executes one sync run for a channel.

    run_sync(company_id, channel_id, operations, trigger, actor_user_id)

Creates a commerce_sync_logs row, pulls/pushes through the adapter, writes
imported orders / listings / settlements into the company schema, updates
channel health and schedules retries with exponential backoff on failure.
Never raises into the caller — failures are data, not exceptions.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone

from BackEnd.Services.db_service import db_service
from BackEnd.Services.commerce.connectors.adapters import build_connector
from BackEnd.Services.commerce.connectors.base import ConnectorError
from BackEnd.Services.commerce.connectors.vault import get_credentials, CredentialVaultError

logger = logging.getLogger("finsage.commerce.engine")

# Provider API base. In production each provider has its real endpoint;
# the hosted prototype points every adapter at the embedded provider
# sandbox (same request/response shapes, no seller credentials available).
SANDBOX_PROVIDER_BASE = os.environ.get(
    "FINSAGE_PROVIDER_API_BASE", ""
).rstrip("/")

# Documented production bases (spec §3). Takealot resolves its two
# surfaces inside the connectors/takealot package from these constants —
# the placeholder https://api.takealot.com is gone.
PROVIDER_API_BASES = {
    "takealot": "https://seller-api.takealot.com",   # surfaces resolved in-package
    "shopify": "https://admin.shopify.com",
    "woocommerce": "https://store.example.com",
    "amazon": "https://sellingpartnerapi-eu.amazon.com",
    "shein": "https://open.sheincorp.com",
    "makro": "https://api.makro.co.za",
}


def provider_api_base(provider: str) -> str:
    if SANDBOX_PROVIDER_BASE:
        return f"{SANDBOX_PROVIDER_BASE}/{provider}"
    return PROVIDER_API_BASES.get(provider, "https://api.example.com")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _new_sync_log(schema: str, company_id: int, channel_id: int,
                  operation: str, trigger: str, existing_log_id: int | None = None) -> int:
    if existing_log_id:
        db_service.execute_sql(
            f"""
            UPDATE {schema}.commerce_sync_logs
            SET status = 'running', started_at = NOW(), finished_at = NULL,
                error_detail = NULL, retry_count = retry_count + 1
            WHERE id = %s
            """,
            (existing_log_id,),
        )
        return int(existing_log_id)
    row = db_service.fetch_one(
        f"""
        INSERT INTO {schema}.commerce_sync_logs (channel_id, operation, trigger, status)
        VALUES (%s, %s, %s, 'running') RETURNING id
        """,
        (channel_id, operation, trigger),
    )
    return int((row or {}).get("id") or 0)


def _finish_sync_log(schema: str, log_id: int, status: str, *, fetched=0, created=0,
                     updated=0, failed=0, error=None):
    db_service.execute_sql(
        f"""
        UPDATE {schema}.commerce_sync_logs
        SET status = %s, records_fetched = %s, records_created = %s,
            records_updated = %s, records_failed = %s,
            error_detail = %s, finished_at = NOW()
        WHERE id = %s
        """,
        (status, int(fetched), int(created), int(updated), int(failed),
         error, int(log_id)),
    )


class SyncRunner:
    def __init__(self, db):
        self.db = db

    # ── credentials ──────────────────────────────────────────────
    def _channel(self, company_id: int, channel_id: int) -> dict | None:
        schema = f"company_{int(company_id)}"
        return self.db.fetch_one(
            f"SELECT * FROM {schema}.commerce_channels WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(channel_id)),
        )

    def _credentials(self, channel: dict) -> dict:
        ref = channel.get("credential_vault_ref") or ""
        if not ref:
            raise ConnectorError("channel has no stored credentials — run the connection wizard")
        try:
            return get_credentials(ref)
        except CredentialVaultError as exc:
            raise ConnectorError(f"vault: {exc}")

    # ── main entry ───────────────────────────────────────────────
    def run_sync(self, company_id: int, channel_id: int,
                 operations: list[str] | None = None, trigger: str = "manual",
                 actor_user_id: int | None = None,
                 existing_log_id: int | None = None) -> dict:
        company_id = int(company_id)
        schema = f"company_{int(company_id)}"
        channel = self._channel(company_id, channel_id)
        if not channel:
            return {"ok": False, "error": "channel not found"}

        provider = str(channel.get("provider") or "").lower()
        # Customer-selected sync modules (spec §4 step 12): stored on the
        # channel by the wizard; fall back to the engine default.
        stored_modules = str(channel.get("sync_modules") or "").strip()
        operations = operations or (
            [m for m in stored_modules.split(",") if m.strip()]
            or ["orders", "inventory"]
        )

        if channel.get("status") != "connected":
            return {"ok": False, "error": "channel is not connected — complete the connection wizard first"}

        log_id = _new_sync_log(schema, company_id, channel_id, ",".join(operations), trigger, existing_log_id)

        fetched = created = updated = failed = 0
        errors: list[str] = []

        try:
            connector = build_connector(
                provider, self._credentials(channel), provider_api_base(provider),
                options={"stock_push_enabled": bool(channel.get("stock_push_enabled"))},
            )
        except (ConnectorError, CredentialVaultError) as exc:
            self._fail_channel(schema, company_id, channel_id, str(exc))
            _finish_sync_log(schema, log_id, "failed", error=str(exc))
            self._bump_rule(company_id, "sync")
            return {"ok": False, "sync_log_id": log_id, "error": str(exc)}

        for op in operations:
            try:
                if op == "orders":
                    counts = self._sync_orders(company_id, schema, channel, connector)
                elif op == "inventory":
                    counts = self._push_inventory(company_id, schema, channel, connector)
                elif op == "products":
                    counts = self._sync_products(company_id, schema, channel, connector)
                elif op == "settlements":
                    counts = self._sync_settlements(company_id, schema, channel, connector)
                elif op == "reprice":
                    counts = self._run_repricing(company_id, schema, channel,
                                                 connector, actor_user_id)
                else:
                    counts = {"fetched": 0, "created": 0, "updated": 0, "failed": 0,
                              "error": f"unknown operation '{op}'"}
                fetched += counts.get("fetched", 0)
                created += counts.get("created", 0)
                updated += counts.get("updated", 0)
                failed += counts.get("failed", 0)
                if counts.get("error"):
                    errors.append(counts["error"])
            except ConnectorError as exc:
                failed += 1
                errors.append(f"{op}: {exc}")

        status = "success"
        if errors and (created or updated or fetched):
            status = "partial"
        elif errors:
            status = "failed"

        # Channel health + next schedule.
        if status == "failed":
            self._fail_channel(schema, company_id, channel_id, "; ".join(errors)[:500])
        else:
            from BackEnd.Services.commerce.connectors.registry import get_provider
            meta = get_provider(provider) or {}
            intervals = meta.get("intervals") or {"orders": 5, "inventory_push": 5, "products": 30}
            minutes = int(intervals.get("orders", 5))
            self.db.execute_sql(
                f"""
                UPDATE {schema}.commerce_channels
                SET last_synced_at = NOW(), last_sync_status = %s,
                    last_error = NULL, consecutive_failures = 0,
                    next_retry_at = NULL,
                    next_sync_at = NOW() + INTERVAL '{minutes} minutes'
                WHERE company_id = %s AND id = %s
                """,
                (status, int(company_id), int(channel_id)),
            )

        _finish_sync_log(schema, log_id, status, fetched=fetched, created=created,
                         updated=updated, failed=failed,
                         error="; ".join(errors)[:500] or None)
        self._bump_rule(company_id, "sync")
        return {"ok": status != "failed", "sync_log_id": log_id, "status": status,
                "fetched": fetched, "created": created, "updated": updated,
                "failed": failed, "errors": errors}

    # ── failure bookkeeping ─────────────────────────────────────
    def _fail_channel(self, schema: str, company_id: int, channel_id: int, error: str):
        row = self.db.fetch_one(
            f"SELECT consecutive_failures FROM {schema}.commerce_channels WHERE company_id = %s AND id = %s",
            (int(company_id), int(channel_id)),
        ) or {}
        fails = int(row.get("consecutive_failures") or 0) + 1
        backoff_minutes = min(30, 1 * (2 ** max(0, fails - 1)))  # 1,2,4,8,16,30 cap
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_channels
            SET last_sync_status = 'failed', last_error = %s,
                consecutive_failures = %s,
                next_retry_at = NOW() + INTERVAL '{backoff_minutes} minutes'
            WHERE company_id = %s AND id = %s
            """,
            (error[:500], fails, int(company_id), int(channel_id)),
        )
        # Three consecutive failures escalate the channel to action_required
        # (visible in the connection health and the Command Centre alerts).
        if fails >= 3:
            self.db.execute_sql(
                f"""
                UPDATE {schema}.commerce_channels SET status = 'action_required'
                WHERE company_id = %s AND id = %s
                """,
                (int(company_id), int(channel_id)),
            )

    # ── orders import ────────────────────────────────────────────
    def _sync_orders(self, company_id: int, schema: str, channel: dict,
                     connector) -> dict:
        since = channel.get("last_synced_at") or (
            datetime.now(timezone.utc) - timedelta(days=30)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        orders = connector.fetch_orders(since)
        created = updated = reserved_items = 0
        provider = channel.get("provider")

        for o in orders:
            ref = o.get("external_order_ref")
            if not ref:
                continue
            existing = self.db.fetch_one(
                f"""
                SELECT id, status FROM {schema}.commerce_orders
                WHERE company_id = %s AND provider = %s AND external_order_ref = %s LIMIT 1
                """,
                (int(company_id), provider, str(ref)),
            )
            if existing:
                if o.get("status") and o.get("status") != existing.get("status"):
                    self.db.execute_sql(
                        f"UPDATE {schema}.commerce_orders SET status = %s, updated_at = NOW() WHERE id = %s",
                        (o["status"], int(existing["id"])),
                    )
                    self.db.execute_sql(
                        f"""
                        INSERT INTO {schema}.commerce_order_events (order_id, event, meta)
                        VALUES (%s, %s, %s)
                        """,
                        (int(existing["id"]),
                         f"Status updated to {str(o['status']).title()} via connector sync",
                         f"trigger: scheduled poll"),
                    )
                    updated += 1
                continue

            ext_created = o.get("external_created_at")
            order_number = f"ORD-{datetime.now(timezone.utc).strftime('%y%m%d')}-{str(ref)[-6:]}"
            row = self.db.fetch_one(
                f"""
                INSERT INTO {schema}.commerce_orders
                    (order_number, external_order_ref, provider, customer_name,
                     customer_email, destination, currency, total, fees, net,
                     status, fulfilment_status, items_count, external_created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        COALESCE(%s, NOW()))
                RETURNING id
                """,
                (
                    order_number,
                    str(ref), provider,
                    o.get("customer_name"), o.get("customer_email"),
                    o.get("destination"), o.get("currency") or "ZAR",
                    float(o.get("total") or 0), float(o.get("fees") or 0),
                    float(o.get("net") or 0),
                    o.get("status") or "processing",
                    o.get("fulfilment_status") or "Awaiting fulfilment",
                    sum(int((it or {}).get("qty") or 0) for it in o.get("items") or []),
                    str(ext_created) if ext_created else None,
                ),
            )
            order_id = int((row or {}).get("id") or 0)
            if not order_id:
                continue
            created += 1

            for it in o.get("items") or []:
                item = self.db.fetch_one(
                    f"""
                    SELECT id, sales_price FROM {schema}.inventory_items
                    WHERE company_id = %s AND LOWER(TRIM(sku)) = LOWER(TRIM(%s)) LIMIT 1
                    """,
                    (int(company_id), it.get("sku") or ""),
                )
                self.db.execute_sql(
                    f"""
                    INSERT INTO {schema}.commerce_order_items
                        (order_id, inventory_item_id, name, sku, qty, unit_price, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (order_id,
                     int(item["id"]) if item else None,
                     it.get("name"), it.get("sku"),
                     int(it.get("qty") or 0),
                     float(it.get("unit_price") or 0),
                     float(it.get("line_total") or 0)),
                )
                # Reserve stock for live orders against mapped inventory items.
                if item and o.get("status") in ("pending", "paid", "processing"):
                    qty = int(it.get("qty") or 0)
                    if qty > 0:
                        self.db.execute_sql(
                            f"""
                            INSERT INTO {schema}.commerce_stock_reservations
                                (inventory_item_id, order_id, qty, status, source)
                            VALUES (%s, %s, %s, 'active', 'marketplace_order')
                            """,
                            (int(item["id"]), order_id, qty),
                        )
                        reserved_items += 1

            display = provider.replace("_", " ", ).title() if provider else "marketplace"
            self.db.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_order_events (order_id, event, meta)
                VALUES (%s, %s, %s)
                """,
                (order_id, f"Order imported from {display}",
                 f"External ref {ref} · connector sync"),
            )
            # Phase 6 fee engine — expected fee breakdown at import.
            try:
                from BackEnd.Services.commerce.commerce_finance_service import (
                    CommerceFinanceService,
                )
                CommerceFinanceService(self.db).compute_order_fees(
                    company_id, {**o, "id": order_id,
                                 "order_number": order_number,
                                 "external_order_ref": ref,
                                 "provider": provider,
                                 "items_count": sum(int((it or {}).get("qty") or 0)
                                                    for it in o.get("items") or [])})
            except Exception:
                logger.warning("fee computation failed for order %s", order_id)
            self._bump_rule(company_id, "order_import")

        return {"fetched": len(orders), "created": created, "updated": updated,
                "failed": 0,
                "error": None if created + updated < len(orders) else None}

    # ── inventory sync ───────────────────────────────────────────
    def _push_inventory(self, company_id: int, schema: str, channel: dict,
                        connector) -> dict:
        """Inventory operation — direction depends on the channel's
        controlled opt-in (spec §8: read-only first).

        stock_push_enabled = FALSE (default): READ the marketplace's own
        stock picture for this channel's listings (offer stock levels)
        and store it on the listing rows as `external_stock` — visible
        side-by-side with FinSage's own ledger stock. Nothing is pushed.

        stock_push_enabled = TRUE (explicit opt-in): push available-to-
        sell (layers − reservations) through the adapter's documented
        writable fields."""
        if not channel.get("stock_push_enabled"):
            return self._read_marketplace_stock(company_id, schema, channel, connector)
        rows = self.db.fetch_all(
            f"""
            WITH onhand AS (
                SELECT item_id, SUM(qty_in - qty_out) AS on_hand
                FROM {schema}.inventory_layers WHERE company_id = %s GROUP BY item_id
            ),
            reserved AS (
                SELECT inventory_item_id AS item_id, SUM(qty) AS reserved
                FROM {schema}.commerce_stock_reservations
                WHERE company_id = %s AND status = 'active' GROUP BY inventory_item_id
            )
            SELECT cl.id, cl.external_product_id, i.sku,
                   MAX(COALESCE(o.on_hand,0) - COALESCE(r.reserved,0), 0) AS available
            FROM {schema}.commerce_channel_listings cl
            JOIN {schema}.inventory_items i ON i.id = cl.inventory_item_id
            LEFT JOIN onhand o ON o.item_id = i.id
            LEFT JOIN reserved r ON r.item_id = i.id
            WHERE cl.company_id = %s AND cl.channel_id = %s
              AND cl.listing_status IN ('published', 'Active')
            """,
            (int(company_id), int(company_id), int(company_id), int(channel["id"])),
        ) or []
        payload = [
            {"external_product_id": r.get("external_product_id"),
             "sku": r.get("sku"), "qty": int(float(r.get("available") or 0))}
            for r in rows if r.get("external_product_id")
        ]
        if not payload:
            return {"fetched": 0, "created": 0, "updated": 0, "failed": 0}
        result = connector.push_stock(payload)
        return {"fetched": len(payload), "created": 0,
                "updated": int(result.get("updated") or 0),
                "failed": int(result.get("failed") or 0)}

    def _read_marketplace_stock(self, company_id: int, schema: str,
                                channel: dict, connector) -> dict:
        """READ-ONLY inventory sync (default, spec §8): mirror the
        marketplace's own stock counts onto the channel's listings as
        `external_stock`. FinSage's inventory ledger is untouched — the
        two stock views stay side-by-side and no circular sync is
        possible because nothing is written back to the provider."""
        try:
            listings = connector.fetch_listings()
        except ConnectorError as exc:
            return {"fetched": 0, "created": 0, "updated": 0, "failed": 1,
                    "error": f"inventory read: {exc}"}
        by_sku = {str(l.get("sku") or "").upper(): l for l in listings if l.get("sku")}
        rows = self.db.fetch_all(
            f"""
            SELECT cl.id, cl.external_product_id, i.sku
            FROM {schema}.commerce_channel_listings cl
            JOIN {schema}.inventory_items i ON i.id = cl.inventory_item_id
            WHERE cl.company_id = %s AND cl.channel_id = %s
            """,
            (int(company_id), int(channel["id"])),
        ) or []
        updated = 0
        for r in rows:
            l = by_sku.get(str(r.get("sku") or "").upper())
            if not l:
                continue
            self.db.execute_sql(
                f"""
                UPDATE {schema}.commerce_channel_listings
                SET external_stock = %s, external_price = COALESCE(%s, external_price),
                    updated_at = NOW()
                WHERE id = %s
                """,
                (int(l.get("stock") or 0), float(l.get("price") or 0) or None,
                 int(r["id"])),
            )
            updated += 1
        return {"fetched": len(listings), "created": 0, "updated": updated,
                "failed": 0}

    # ── products / listings sync ─────────────────────────────────
    def _sync_products(self, company_id: int, schema: str, channel: dict,
                       connector) -> dict:
        listings = connector.fetch_listings()
        created = updated = 0
        for l in listings:
            sku = l.get("sku")
            if not sku:
                continue
            item = self.db.fetch_one(
                f"""
                SELECT id FROM {schema}.inventory_items
                WHERE company_id = %s AND LOWER(TRIM(sku)) = LOWER(TRIM(%s)) LIMIT 1
                """,
                (int(company_id), str(sku)),
            )
            if not item:
                continue
            status = "published" if str(l.get("status") or "").lower() in ("active", "live", "published") else "draft"
            existing = self.db.fetch_one(
                f"""
                SELECT id FROM {schema}.commerce_channel_listings
                WHERE company_id = %s AND channel_id = %s AND inventory_item_id = %s
                LIMIT 1
                """,
                (int(company_id), int(channel["id"]), int(item["id"])),
            )
            if existing:
                self.db.execute_sql(
                    f"""
                    UPDATE {schema}.commerce_channel_listings
                    SET external_product_id = %s, listing_status = %s,
                        external_price = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (str(l.get("external_product_id") or ""), status,
                     float(l.get("price") or 0), int(existing["id"])),
                )
                updated += 1
            else:
                self.db.execute_sql(
                    f"""
                    INSERT INTO {schema}.commerce_channel_listings
                        (channel_id, inventory_item_id, external_product_id,
                         listing_status, external_price)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (int(channel["id"]), int(item["id"]),
                     str(l.get("external_product_id") or ""), status,
                     float(l.get("price") or 0)),
                )
                created += 1
        return {"fetched": len(listings), "created": created, "updated": updated,
                "failed": 0}

    # ── settlements (providers that expose financials) ───────────
    def _sync_settlements(self, company_id: int, schema: str, channel: dict,
                          connector) -> dict:
        batches = connector.fetch_settlements()
        created = 0
        lines_merged = 0
        for b in batches:
            ref = b.get("external_ref")
            if not ref:
                continue
            existing = self.db.fetch_one(
                f"""
                SELECT id, status FROM {schema}.commerce_settlements
                WHERE company_id = %s AND provider = %s AND period_label = %s LIMIT 1
                """,
                (int(company_id), channel.get("provider"), str(b.get("period_label") or "")),
            )
            if existing:
                # Providers re-issue updated statements — refresh the
                # totals (posted batches are immutable) and merge new lines.
                if str(existing.get("status")) != "posted":
                    self.db.execute_sql(
                        f"""
                        UPDATE {schema}.commerce_settlements
                        SET gross = %s, fees = %s, net = %s,
                            received_at = CURRENT_TIMESTAMP
                        WHERE company_id = %s AND id = %s
                        """,
                        (float(b.get("gross") or 0), float(b.get("fees") or 0),
                         float(b.get("net") or 0), int(company_id), int(existing["id"])),
                    )
                lines_merged += self._merge_settlement_lines(
                    company_id, schema, int(existing["id"]), b.get("lines") or [])
                continue
            self.db.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_settlements
                    (channel_id, provider, period_label, gross, fees, net,
                     expected_net, status, received_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', CURRENT_TIMESTAMP)
                """,
                (int(channel["id"]), channel.get("provider"),
                 str(b.get("period_label") or ""),
                 float(b.get("gross") or 0), float(b.get("fees") or 0),
                 float(b.get("net") or 0), float(b.get("net") or 0)),
            )
            created += 1
            row = self.db.fetch_one(
                f"""
                SELECT id FROM {schema}.commerce_settlements
                WHERE company_id = %s AND provider = %s AND period_label = %s LIMIT 1
                """,
                (int(company_id), channel.get("provider"), str(b.get("period_label") or "")),
            )
            if row:
                lines_merged += self._merge_settlement_lines(
                    company_id, schema, int(row["id"]), b.get("lines") or [])
        return {"fetched": len(batches), "created": created,
                "updated": lines_merged, "failed": 0}

    def _merge_settlement_lines(self, company_id: int, schema: str,
                                settlement_id: int, lines: list) -> int:
        """Merge statement component lines; idempotent by external_ref."""
        if not lines:
            return 0
        known = {str(r.get("external_ref") or "")
                 for r in (self.db.fetch_all(
                     f"SELECT external_ref FROM {schema}.commerce_settlement_lines "
                     f"WHERE company_id = %s AND settlement_id = %s",
                     (int(company_id), int(settlement_id)),
                 ) or [])}
        merged = 0
        for ln in lines:
            ext = str(ln.get("external_ref") or "")
            # Lines without a ref (advertising, lump refunds) are merged
            # once per settlement by their type label.
            if not ext:
                ext = f"noref-{str(ln.get('line_type') or 'adjustment')}"
            if ext in known:
                continue
            self.db.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_settlement_lines
                    (settlement_id, line_type, fee_category, external_ref,
                     amount, matched, occurred_at)
                VALUES (%s, %s, %s, %s, %s, 0, %s)
                """,
                (int(settlement_id), str(ln.get("line_type") or "adjustment"),
                 str(ln.get("fee_category") or ""),
                 ext if str(ln.get("external_ref") or "") else None,
                 float(ln.get("amount") or 0),
                 ln.get("occurred_at") or None),
            )
            known.add(ext)
            merged += 1
        return merged

    # ── competitive repricing (Phase 6 pricing intelligence) ─────
    def _run_repricing(self, company_id: int, schema: str, channel: dict,
                       connector, actor_user_id: int | None) -> dict:
        """Observe competitor prices, then evaluate the active repricing
        rules for this channel. Runs inside every scheduled poll."""
        try:
            from BackEnd.Services.commerce.commerce_repricing_service import (
                CommerceRepricingService,
            )
            service = CommerceRepricingService(self.db)
            observed = service.observe_competitor_offers(company_id, channel, connector)
            scan = service.run_scan(company_id, channel_id=int(channel["id"]),
                                    connector_factory=lambda provider, ch: connector,
                                    actor_user_id=actor_user_id)
            return {"fetched": int(observed.get("fetched") or 0),
                    "created": int(observed.get("created") or 0),
                    "updated": int(scan.get("applied") or 0),
                    "failed": int(scan.get("failed") or 0),
                    "scan": {k: v for k, v in scan.items() if k != "errors"}}
        except Exception as exc:
            return {"fetched": 0, "created": 0, "updated": 0, "failed": 1,
                    "error": f"reprice: {exc}"}

    # ── automation rule run counters ─────────────────────────────
    def _bump_rule(self, company_id: int, rule_kind: str):
        schema = f"company_{int(company_id)}"
        name = {
            "order_import": "Order import workflow",
            "sync": "Sync failure alert",
        }.get(rule_kind)
        if not name:
            return
        try:
            self.db.execute_sql(
                f"""
                UPDATE {schema}.commerce_automation_rules
                SET runs = runs + 1, last_run_at = NOW()
                WHERE company_id = %s AND name = %s
                """,
                (int(company_id), name),
            )
        except Exception:
            pass


# ── reconciliation (spec: sync monitoring & reconciliation) ──────
def reconcile_channel(company_id: int, channel_id: int) -> dict:
    """Compare locally imported orders against the provider's order list
    for the last 30 days; report matched / missing / amount variances."""
    from BackEnd.Services.commerce.connectors.registry import get_provider
    runner = SyncRunner(db_service)
    schema = f"company_{int(company_id)}"
    channel = runner._channel(company_id, channel_id)
    if not channel:
        return {"ok": False, "error": "channel not found"}
    provider = str(channel.get("provider") or "").lower()
    try:
        connector = build_connector(provider, runner._credentials(channel),
                                    provider_api_base(provider))
        remote = connector.fetch_orders(
            (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        )
    except (ConnectorError, CredentialVaultError) as exc:
        return {"ok": False, "error": str(exc)}

    remote_by_ref = {str(o.get("external_order_ref")): o for o in remote
                     if o.get("external_order_ref")}
    local_rows = db_service.fetch_all(
        f"""
        SELECT external_order_ref, total FROM {schema}.commerce_orders
        WHERE company_id = %s AND provider = %s
          AND external_created_at >= NOW() - INTERVAL '30 days'
          AND external_order_ref IS NOT NULL
        """,
        (int(company_id), provider),
    ) or []
    local_by_ref = {str(r["external_order_ref"]): float(r.get("total") or 0)
                    for r in local_rows}

    matched = []
    missing_local = []
    amount_variances = []
    for ref, remote_order in remote_by_ref.items():
        if ref in local_by_ref:
            if abs(local_by_ref[ref] - float(remote_order.get("total") or 0)) > 0.01:
                amount_variances.append({
                    "ref": ref,
                    "local": local_by_ref[ref],
                    "provider": float(remote_order.get("total") or 0),
                })
            else:
                matched.append(ref)
        else:
            missing_local.append(ref)
    missing_remote = [ref for ref in local_by_ref if ref not in remote_by_ref]

    report = {
        "ok": True,
        "channel": channel.get("provider"),
        "window_days": 30,
        "provider_orders": len(remote_by_ref),
        "local_orders": len(local_by_ref),
        "matched": len(matched),
        "missing_local": missing_local,
        "missing_remote": missing_remote,
        "amount_variances": amount_variances,
        "generated_at": _now(),
    }
    # Persist the report summary as a sync-log row so monitoring shows it.
    db_service.execute_sql(
        f"""
        INSERT INTO {schema}.commerce_sync_logs
            (channel_id, operation, trigger, status, records_fetched,
             records_created, records_updated, records_failed, error_detail,
             started_at, finished_at)
        VALUES (%s, 'reconciliation', 'manual', %s, %s, 0, 0, %s, %s, NOW(), NOW())
        """,
        (int(channel_id),
         "success" if not (missing_local or amount_variances) else "partial",
         len(remote_by_ref),
         len(missing_local) + len(amount_variances),
         json.dumps({
             "matched": len(matched),
             "missing_local": missing_local[:20],
             "missing_remote": missing_remote[:20],
             "variances": amount_variances[:20],
         })[:500]),
    )
    return report


def create_sync_log_entry(company_id: int, channel_id: int, operation: str,
                          trigger: str = "manual") -> int:
    """Queue a sync job (status='queued'); the engine picks it up within
    ~2 seconds and flips the row to running."""
    schema = f"company_{int(company_id)}"
    row = db_service.fetch_one(
        f"""
        INSERT INTO {schema}.commerce_sync_logs (channel_id, operation, trigger, status)
        VALUES (%s, %s, %s, 'queued') RETURNING id
        """,
        (int(channel_id), operation, trigger),
    )
    return int((row or {}).get("id") or 0)
