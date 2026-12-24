# BackEnd/Services/commerce/commerce_finance_service.py
"""
FinSage Commerce — Phase 6 (Financial integration) service layer.

    • Fee engine — expected per-order marketplace fee breakdown
      (commission, fulfilment charges, transaction fees, advertising)
      computed from the provider fee schedule at order import and on
      demand. Everything finance reports is built on these events.
    • Settlement import — statement rows (manual import or connector
      pull) land as settlement batches + component lines.
    • Reconciliation — each settlement line is matched to its order /
      fee event / refund by external reference and amount. Differences
      enter the exception queue; nothing is silently absorbed.
    • GL integration — approving a settlement posts ONE balanced,
      idempotent journal (UNIQUE per journal_type + source) through the
      company's configured account mappings. Re-approval is a no-op.
    • Channel profitability — gross → fees by category → refunds →
      COGS (existing inventory valuation) → contribution profit.

Design rules honoured (spec §5 / §10):
    * Marketplace orders are NOT invoices — GL posting happens only
      through approved settlement reconciliation with configured
      mappings.
    * Accounting postings are idempotent.
    * Settlement differences enter an exception queue.
    * Every approval / posting is audit-logged (routes layer).
"""

from __future__ import annotations

import json
import logging
from datetime import date

from BackEnd.Services.commerce.commerce_service import provider_display

logger = logging.getLogger("finsage.commerce")

# ── Provider fee schedules ───────────────────────────────────────
# The rate card the fee engine applies when a marketplace order is
# imported. Real platforms expose their own negotiated rates through
# settlement reports — the reconciliation step catches any drift.
PROVIDER_FEE_SCHEDULES: dict[str, dict] = {
    "takealot": {
        "label": "Takealot",
        "commission_pct": 0.15,
        "fulfilment_flat": 8.0,
        "fulfilment_per_unit": 2.0,
        "fulfilment_cap": 45.0,
        "transaction_pct": 0.0,
        "advertising_pct": 0.0,
    },
    "shopify": {
        "label": "Shopify",
        "commission_pct": 0.0,
        "fulfilment_flat": 0.0,
        "fulfilment_per_unit": 0.0,
        "fulfilment_cap": 0.0,
        "transaction_pct": 0.02,          # Shopify Payments (ZAR local cards)
        "advertising_pct": 0.0,
    },
    "woocommerce": {
        "label": "WooCommerce",
        "commission_pct": 0.0,
        "fulfilment_flat": 0.0,
        "fulfilment_per_unit": 0.0,
        "fulfilment_cap": 0.0,
        "transaction_pct": 0.03,          # payment gateway average
        "advertising_pct": 0.0,
    },
    "amazon": {"label": "Amazon", "commission_pct": 0.12, "fulfilment_flat": 6.0,
               "fulfilment_per_unit": 2.5, "fulfilment_cap": 60.0,
               "transaction_pct": 0.0, "advertising_pct": 0.0},
    "shein": {"label": "SHEIN", "commission_pct": 0.10, "fulfilment_flat": 0.0,
              "fulfilment_per_unit": 0.0, "fulfilment_cap": 0.0,
              "transaction_pct": 0.015, "advertising_pct": 0.0},
    "makro": {"label": "Makro", "commission_pct": 0.14, "fulfilment_flat": 0.0,
              "fulfilment_per_unit": 0.0, "fulfilment_cap": 0.0,
              "transaction_pct": 0.0, "advertising_pct": 0.0},
}

FEE_TYPES = ("commission", "fulfilment", "transaction", "advertising", "other")

# line_type on settlement lines → fee_event type (commission/fulfilment/...)
LINE_TYPE_FEE_MAP = {
    "commission": "commission",
    "fulfilment": "fulfilment",
    "fulfilment_fee": "fulfilment",
    "transaction": "transaction",
    "transaction_fee": "transaction",
    "advertising": "advertising",
    "storage": "other",
    "adjustment": "other",
    "fee": "other",          # unspecified fee — reconciled by amount
}

GL_MAPPING_DEFAULTS = [
    ("revenue",               "4000", "Sales revenue — marketplace"),
    ("refunds",               "4010", "Refunds & allowances"),
    ("commission",            "4200", "Marketplace commission"),
    ("fulfilment",            "4210", "Marketplace fulfilment charges"),
    ("advertising",           "4220", "Marketplace advertising"),
    ("transaction",           "4230", "Payment / transaction fees"),
    ("fees_other",            "4290", "Other marketplace fees"),
    ("marketplace_receivable", "1150", "Receivable — marketplaces"),
    ("settlement_clearing",   "1160", "Clearing — settlement batches"),
]


def _money(value) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


class FinanceError(Exception):
    """Domain validation failure — routes surface it as a 400."""


class CommerceFinanceService:
    def __init__(self, db_service):
        self.db = db_service

    # ══════════════════════════════════════════════════════════
    # Fee engine
    # ══════════════════════════════════════════════════════════

    def fee_schedule(self, provider: str) -> dict:
        return PROVIDER_FEE_SCHEDULES.get(
            str(provider or "").lower(), PROVIDER_FEE_SCHEDULES["takealot"])

    def compute_order_fees(self, company_id: int, order: dict,
                           *, replace_expected: bool = True) -> list[dict]:
        """(Re)compute the expected fee breakdown for one imported order.

        Expected rows (status='expected') are replaced; rows already
        invoiced or reconciled against a settlement are financial
        history and are never touched.
        """
        schema = f"company_{int(company_id)}"
        provider = str(order.get("provider") or "").lower()
        sched = self.fee_schedule(provider)
        total = _money(order.get("total"))
        units = 0
        try:
            units = int(order.get("items_count") or 0)
        except (TypeError, ValueError):
            units = 0

        existing = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS n FROM {schema}.commerce_fee_events
            WHERE company_id = %s AND order_id = %s AND status <> 'expected'
            """,
            (int(company_id), int(order.get("id") or 0)),
        ) or {}
        if int(existing.get("n") or 0) > 0:
            return []  # already invoiced/reconciled — leave history alone

        if replace_expected:
            self.db.execute_sql(
                f"DELETE FROM {schema}.commerce_fee_events "
                f"WHERE company_id = %s AND order_id = %s AND status = 'expected'",
                (int(company_id), int(order.get("id") or 0)),
            )

        events: list[dict] = []
        def _emit(fee_type: str, rate, amount: float):
            amount = _money(amount)
            if amount <= 0 and fee_type != "commission":
                return
            events.append({
                "company_id": int(company_id),
                "order_id": int(order["id"]),
                "order_number": str(order.get("order_number") or ""),
                "provider": provider,
                "external_order_ref": str(order.get("external_order_ref") or ""),
                "fee_type": fee_type,
                "basis_amount": total,
                "rate": rate,
                "amount": amount,
                "currency": str(order.get("currency") or "ZAR"),
                "status": "expected",
            })

        _emit("commission", sched["commission_pct"],
              total * sched["commission_pct"])
        if sched["fulfilment_per_unit"] or sched["fulfilment_flat"]:
            fulfilment = (sched["fulfilment_flat"]
                          + sched["fulfilment_per_unit"] * max(1, units))
            _emit("fulfilment", None, min(fulfilment, sched["fulfilment_cap"]))
        _emit("transaction", sched["transaction_pct"],
              total * sched["transaction_pct"])
        _emit("advertising", sched["advertising_pct"],
              total * sched["advertising_pct"])

        for e in events:
            self.db.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_fee_events
                    (order_id, order_number, provider, external_order_ref,
                     fee_type, basis_amount, rate, amount, currency, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'expected')
                """,
                (e["order_id"], e["order_number"], e["provider"],
                 e["external_order_ref"], e["fee_type"], e["basis_amount"],
                 e["rate"], e["amount"], e["currency"]),
            )
        return events

    def recompute_open_fees(self, company_id: int) -> dict:
        """Recompute expected fees for every order that has none yet."""
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"""
            SELECT o.* FROM {schema}.commerce_orders o
            WHERE o.company_id = %s AND o.status <> 'cancelled'
              AND NOT EXISTS (
                    SELECT 1 FROM {schema}.commerce_fee_events f
                    WHERE f.order_id = o.id AND f.company_id = o.company_id)
            """,
            (int(company_id),),
        ) or []
        created = 0
        for order in rows:
            created += len(self.compute_order_fees(company_id, order))
        return {"orders": len(rows), "fee_events": created}

    def fees_overview(self, company_id: int, *, days: int = 30) -> dict:
        """Fee analytics for the Transactions & Fees screen."""
        schema = f"company_{int(company_id)}"
        by_type = self.db.fetch_all(
            f"""
            SELECT fee_type, COUNT(*) AS events,
                   COALESCE(SUM(amount), 0) AS total
            FROM {schema}.commerce_fee_events
            WHERE company_id = %s AND created_at >= NOW() - INTERVAL '{int(days)} days'
            GROUP BY fee_type
            """,
            (int(company_id),),
        ) or []
        by_channel = self.db.fetch_all(
            f"""
            SELECT provider, fee_type, COALESCE(SUM(amount), 0) AS total
            FROM {schema}.commerce_fee_events
            WHERE company_id = %s AND created_at >= NOW() - INTERVAL '{int(days)} days'
            GROUP BY provider, fee_type
            """,
            (int(company_id),),
        ) or []
        status_row = self.db.fetch_one(
            f"""
            SELECT
              COALESCE(SUM(CASE WHEN status = 'expected' THEN amount ELSE 0 END), 0) AS expected,
              COALESCE(SUM(CASE WHEN status = 'invoiced' THEN amount ELSE 0 END), 0) AS invoiced,
              COALESCE(SUM(CASE WHEN status = 'reconciled' THEN amount ELSE 0 END), 0) AS reconciled,
              COUNT(*) AS n
            FROM {schema}.commerce_fee_events
            WHERE company_id = %s
            """,
            (int(company_id),),
        ) or {}

        types_out = []
        for r in by_type:
            types_out.append({
                "fee_type": r.get("fee_type"),
                "label": str(r.get("fee_type") or "").title(),
                "events": int(r.get("events") or 0),
                "total": _money(r.get("total")),
            })
        total_fees = sum(t["total"] for t in types_out)

        channels: dict[str, dict] = {}
        for r in by_channel:
            prov = str(r.get("provider") or "unknown")
            ch = channels.setdefault(prov, {"provider": prov,
                                            "channel": provider_display(prov),
                                            "total": 0.0, "breakdown": {}})
            amt = _money(r.get("total"))
            ch["breakdown"][r.get("fee_type")] = amt
            ch["total"] += amt

        gross_row = self.db.fetch_one(
            f"""
            SELECT COALESCE(SUM(total), 0) AS gross
            FROM {schema}.commerce_orders
            WHERE company_id = %s AND status <> 'cancelled'
              AND COALESCE(external_created_at, created_at) >= NOW() - INTERVAL '{int(days)} days'
            """,
            (int(company_id),),
        ) or {}
        gross = _money(gross_row.get("gross"))
        return {
            "days": int(days),
            "kpis": {
                "total_fees": round(total_fees, 2),
                "effective_rate": round(total_fees / gross * 100, 2) if gross else 0,
                "gross": gross,
                "expected": _money(status_row.get("expected")),
                "invoiced": _money(status_row.get("invoiced")),
                "reconciled": _money(status_row.get("reconciled")),
                "events": int(status_row.get("n") or 0),
            },
            "by_type": sorted(types_out, key=lambda t: -t["total"]),
            "by_channel": sorted(channels.values(), key=lambda c: -c["total"]),
        }

    def fee_events_list(self, company_id: int, *, q: str = "", fee_type: str = "",
                        status: str = "", limit: int = 100) -> dict:
        schema = f"company_{int(company_id)}"
        params: list = [int(company_id)]
        filter_sql = ""
        if q:
            filter_sql += " AND (f.order_number ILIKE %s OR f.external_order_ref ILIKE %s)"
            like = f"%{q}%"
            params.extend([like, like])
        if fee_type:
            filter_sql += " AND f.fee_type = %s"
            params.append(str(fee_type))
        if status:
            filter_sql += " AND f.status = %s"
            params.append(str(status))
        rows = self.db.fetch_all(
            f"""
            SELECT f.*, o.customer_name
            FROM {schema}.commerce_fee_events f
            LEFT JOIN {schema}.commerce_orders o ON o.id = f.order_id
            WHERE f.company_id = %s {filter_sql}
            ORDER BY f.created_at DESC, f.id DESC
            LIMIT %s
            """,
            tuple(params + [int(limit)]),
        ) or []
        for r in rows:
            r["amount"] = _money(r.get("amount"))
            r["basis_amount"] = _money(r.get("basis_amount"))
            r["channel"] = provider_display(r.get("provider"))
        return {"events": rows}

    # ══════════════════════════════════════════════════════════
    # Settlement import
    # ══════════════════════════════════════════════════════════

    def import_settlement(self, company_id: int, *, provider: str,
                          period_label: str, gross: float, fees: float,
                          net: float, lines: list | None = None,
                          channel_id: int | None = None,
                          source: str = "manual") -> dict:
        """Import (or refresh) a settlement batch + component lines.

        Idempotent per (company, provider, period_label): re-importing a
        period refreshes the totals and merges lines whose external_ref
        is new — mirrors how marketplaces re-issue updated statements.
        """
        schema = f"company_{int(company_id)}"
        provider = str(provider or "").lower()
        period_label = str(period_label or "").strip()
        if not period_label:
            raise FinanceError("A settlement period is required")

        existing = self.db.fetch_one(
            f"""
            SELECT id, status FROM {schema}.commerce_settlements
            WHERE company_id = %s AND provider = %s AND period_label = %s LIMIT 1
            """,
            (int(company_id), provider, period_label),
        )

        if existing:
            settlement_id = int(existing["id"])
            if str(existing.get("status")) == "posted":
                raise FinanceError(
                    f"Settlement {period_label} ({provider_display(provider)}) is "
                    "already approved and posted to the GL — it can no longer change")
            self.db.execute_sql(
                f"""
                UPDATE {schema}.commerce_settlements
                SET gross = %s, fees = %s, net = %s,
                    expected_net = %s, received_at = CURRENT_TIMESTAMP,
                    updated_at = NOW()
                WHERE company_id = %s AND id = %s
                """,
                (_money(gross), _money(fees), _money(net), _money(net),
                 int(company_id), settlement_id),
            )
        else:
            row = self.db.fetch_one(
                f"""
                INSERT INTO {schema}.commerce_settlements
                    (channel_id, provider, period_label, gross, fees, net,
                     expected_net, status, received_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', CURRENT_TIMESTAMP)
                RETURNING id
                """,
                (channel_id, provider, period_label, _money(gross), _money(fees),
                 _money(net), _money(net)),
            )
            settlement_id = int((row or {}).get("id") or 0)
            if not settlement_id:
                raise FinanceError("Settlement insert failed")

        merged = self._import_lines(company_id, settlement_id, lines or [])
        return {"id": settlement_id,
                "label": f"STL-{settlement_id:03d}",
                "provider": provider, "period": period_label,
                "lines_merged": merged, "source": source}

    def _import_lines(self, company_id: int, settlement_id: int,
                      lines: list) -> int:
        schema = f"company_{int(company_id)}"
        known = {str(r.get("external_ref") or "")
                 for r in (self.db.fetch_all(
                     f"SELECT external_ref FROM {schema}.commerce_settlement_lines "
                     f"WHERE company_id = %s AND settlement_id = %s",
                     (int(company_id), int(settlement_id)),
                 ) or [])}
        merged = 0
        for ln in lines or []:
            ext = str(ln.get("external_ref") or "")
            if ext and ext in known:
                continue
            line_type = str(ln.get("line_type") or "adjustment").lower()
            self.db.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_settlement_lines
                    (settlement_id, line_type, fee_category, external_ref,
                     amount, matched, occurred_at)
                VALUES (%s, %s, %s, %s, %s, 0, %s)
                """,
                (int(settlement_id), line_type,
                 str(ln.get("fee_category") or LINE_TYPE_FEE_MAP.get(line_type) or ""),
                 ext or None, _money(ln.get("amount")),
                 ln.get("occurred_at") or None),
            )
            known.add(ext)
            merged += 1
        return merged

    # ══════════════════════════════════════════════════════════
    # Reconciliation
    # ══════════════════════════════════════════════════════════

    def reconcile_settlement(self, company_id: int, settlement_id: int) -> dict:
        """Match every settlement line against local records.

        sale        → commerce_orders (external ref + amount)
        commission / fulfilment / transaction / advertising → fee events
        refund      → commerce_refunds (provider ref, else order + amount)
        adjustment  → accepted only through the exception queue
        Unmatched lines and amount variances open exception rows.
        """
        schema = f"company_{int(company_id)}"
        settlement = self.db.fetch_one(
            f"SELECT * FROM {schema}.commerce_settlements "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(settlement_id)),
        )
        if not settlement:
            raise FinanceError(f"Settlement {settlement_id} not found")
        if str(settlement.get("status")) == "posted":
            raise FinanceError("Settlement already approved and posted")

        lines = self.db.fetch_all(
            f"SELECT * FROM {schema}.commerce_settlement_lines "
            f"WHERE company_id = %s AND settlement_id = %s ORDER BY id",
            (int(company_id), int(settlement_id)),
        ) or []

        # Clear exceptions this settlement opened in earlier passes
        # (re-running reconciliation refreshes them).
        self.db.execute_sql(
            f"DELETE FROM {schema}.commerce_reconciliation_exceptions "
            f"WHERE company_id = %s AND settlement_id = %s AND status = 'open'",
            (int(company_id), int(settlement_id)),
        )

        matched = 0
        opened_exceptions = 0
        for ln in lines:
            line_id = int(ln["id"])
            amount = _money(ln.get("amount"))
            line_type = str(ln.get("line_type") or "").lower()
            ext = str(ln.get("external_ref") or "")

            match = None  # (kind, id)
            if line_type == "sale":
                match = self._match_sale(company_id, ext, amount)
            elif line_type == "refund":
                match = self._match_refund(company_id, settlement, ext, amount)
            elif line_type in ("commission", "fee", "fulfilment",
                               "fulfilment_fee", "transaction",
                               "transaction_fee", "advertising", "storage"):
                match = self._match_fee(company_id, settlement, ln, ext, amount)
            # 'adjustment' lines are provider-side corrections — they are
            # ALWAYS reviewed by finance (exception queue), never auto-matched.

            if match:
                self.db.execute_sql(
                    f"""
                    UPDATE {schema}.commerce_settlement_lines
                    SET matched = 1, matched_tx_id = %s
                    WHERE company_id = %s AND id = %s
                    """,
                    (int(match[1]), int(company_id), line_id),
                )
                if match[0] == "fee_event":
                    self.db.execute_sql(
                        f"""
                        UPDATE {schema}.commerce_fee_events
                        SET status = 'reconciled', settlement_line_id = %s,
                            updated_at = NOW()
                        WHERE company_id = %s AND id = %s
                        """,
                        (line_id, int(company_id), int(match[1])),
                    )
                matched += 1
            else:
                opened_exceptions += 1
                self.db.execute_sql(
                    f"""
                    INSERT INTO {schema}.commerce_reconciliation_exceptions
                        (settlement_id, settlement_line_id, provider, reason,
                         external_ref, line_type, expected_amount,
                         reported_amount, detail)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (int(settlement_id), line_id, settlement.get("provider"),
                     "unmatched" if line_type != "adjustment" else "manual_review",
                     ext or None, line_type,
                     self._expected_for(company_id, settlement, ln, amount),
                     amount,
                     f"{provider_display(settlement.get('provider'))} "
                     f"{settlement.get('period_label')} · {line_type} line"),
                )

        total_lines = len(lines)
        reconciled_ts = "CURRENT_TIMESTAMP" if opened_exceptions == 0 else "NULL"
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_settlements
            SET matched_lines = %s, exception_count = %s,
                status = %s, reconciled_at = {reconciled_ts}, updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (matched, opened_exceptions,
             "reconciled" if opened_exceptions == 0 else "pending",
             int(company_id), int(settlement_id)),
        )
        return {
            "id": int(settlement_id),
            "label": f"STL-{int(settlement_id):03d}",
            "lines": total_lines,
            "matched": matched,
            "exceptions_opened": opened_exceptions,
            "status": "reconciled" if opened_exceptions == 0 else "pending",
        }

    def _match_sale(self, company_id: int, ext_ref: str, amount: float):
        schema = f"company_{int(company_id)}"
        if ext_ref:
            order = self.db.fetch_one(
                f"""
                SELECT id, total FROM {schema}.commerce_orders
                WHERE company_id = %s AND external_order_ref = %s LIMIT 1
                """,
                (int(company_id), ext_ref),
            )
            if order and abs(_money(order.get("total")) - amount) <= 0.01:
                return ("order", order["id"])
            if order:
                return None  # amount variance → exception
        # No ref: match by exact amount on an unreconciled sale line
        order = self.db.fetch_one(
            f"""
            SELECT id, total FROM {schema}.commerce_orders
            WHERE company_id = %s AND ABS(total - %s) <= 0.01
              AND status <> 'cancelled'
            ORDER BY created_at DESC LIMIT 1
            """,
            (int(company_id), amount),
        )
        return ("order", order["id"]) if order else None

    def _match_fee(self, company_id: int, settlement: dict,
                   line: dict, ext_ref: str, amount: float):
        schema = f"company_{int(company_id)}"
        fee_type = LINE_TYPE_FEE_MAP.get(str(line.get("line_type") or "").lower(),
                                         "other")
        # 1) By external order ref → that order's expected fee event.
        if ext_ref:
            event = self.db.fetch_one(
                f"""
                SELECT id FROM {schema}.commerce_fee_events
                WHERE company_id = %s AND external_order_ref = %s
                  AND fee_type = %s AND ABS(amount - %s) <= 0.05
                  AND status IN ('expected', 'invoiced')
                LIMIT 1
                """,
                (int(company_id), ext_ref, fee_type, amount),
            )
            if event:
                return ("fee_event", event["id"])
        # 2) By amount within the same provider.
        event = self.db.fetch_one(
            f"""
            SELECT id FROM {schema}.commerce_fee_events
            WHERE company_id = %s AND provider = %s AND fee_type = %s
              AND ABS(amount - %s) <= 0.05 AND status IN ('expected', 'invoiced')
            ORDER BY created_at LIMIT 1
            """,
            (int(company_id), settlement.get("provider"), fee_type, amount),
        )
        if event:
            return ("fee_event", event["id"])
        # 3) Unspecified 'fee' lines can settle any fee event of that amount.
        if fee_type == "other":
            event = self.db.fetch_one(
                f"""
                SELECT id FROM {schema}.commerce_fee_events
                WHERE company_id = %s AND provider = %s
                  AND ABS(amount - %s) <= 0.05 AND status IN ('expected', 'invoiced')
                LIMIT 1
                """,
                (int(company_id), settlement.get("provider"), amount),
            )
            if event:
                return ("fee_event", event["id"])
        return None

    def _match_refund(self, company_id: int, settlement: dict,
                      ext_ref: str, amount: float):
        schema = f"company_{int(company_id)}"
        if ext_ref:
            refund = self.db.fetch_one(
                f"""
                SELECT id FROM {schema}.commerce_refunds
                WHERE company_id = %s AND provider_ref = %s LIMIT 1
                """,
                (int(company_id), ext_ref),
            )
            if refund:
                return ("refund", refund["id"])
        refund = self.db.fetch_one(
            f"""
            SELECT r.id FROM {schema}.commerce_refunds r
            WHERE r.company_id = %s AND r.channel = %s
              AND ABS(r.amount - %s) <= 0.01
            ORDER BY r.created_at DESC LIMIT 1
            """,
            (int(company_id), settlement.get("provider"), amount),
        )
        return ("refund", refund["id"]) if refund else None

    def _expected_for(self, company_id: int, settlement: dict,
                      line: dict, amount: float):
        """Best-known expected amount for an unmatched line (drives the
        variance view). Sales → the order's total; fees → the fee event."""
        schema = f"company_{int(company_id)}"
        ext = str(line.get("external_ref") or "")
        line_type = str(line.get("line_type") or "").lower()
        if line_type == "sale" and ext:
            order = self.db.fetch_one(
                f"SELECT total FROM {schema}.commerce_orders "
                f"WHERE company_id = %s AND external_order_ref = %s LIMIT 1",
                (int(company_id), ext),
            )
            if order:
                return _money(order.get("total"))
        fee_type = LINE_TYPE_FEE_MAP.get(line_type, "other")
        if ext:
            event = self.db.fetch_one(
                f"SELECT amount FROM {schema}.commerce_fee_events "
                f"WHERE company_id = %s AND external_order_ref = %s AND fee_type = %s LIMIT 1",
                (int(company_id), ext, fee_type),
            )
            if event:
                return _money(event.get("amount"))
        return None

    def exceptions_list(self, company_id: int, *, status: str = "open",
                        limit: int = 100) -> dict:
        schema = f"company_{int(company_id)}"
        params: list = [int(company_id)]
        if status and status != "all":
            params.append(str(status))
            status_sql = "AND e.status = %s"
        else:
            status_sql = ""
        rows = self.db.fetch_all(
            f"""
            SELECT e.*, s.period_label, s.provider AS settlement_provider
            FROM {schema}.commerce_reconciliation_exceptions e
            LEFT JOIN {schema}.commerce_settlements s ON s.id = e.settlement_id
            WHERE e.company_id = %s {status_sql}
            ORDER BY e.created_at DESC
            LIMIT %s
            """,
            tuple(params + [int(limit)]),
        ) or []
        open_row = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS n FROM {schema}.commerce_reconciliation_exceptions
            WHERE company_id = %s AND status = 'open'
            """,
            (int(company_id),),
        ) or {}
        value_row = self.db.fetch_one(
            f"""
            SELECT COALESCE(SUM(COALESCE(reported_amount, expected_amount, 0)), 0) AS v
            FROM {schema}.commerce_reconciliation_exceptions
            WHERE company_id = %s AND status = 'open'
            """,
            (int(company_id),),
        ) or {}
        for r in rows:
            r["expected_amount"] = _money(r.get("expected_amount")) or None
            r["reported_amount"] = _money(r.get("reported_amount")) or None
            r["channel"] = provider_display(r.get("settlement_provider") or r.get("provider"))
        return {"exceptions": rows,
                "open_count": int(open_row.get("n") or 0),
                "open_value": _money(value_row.get("v"))}

    def resolve_exception(self, company_id: int, exception_id: int, *,
                          action: str, note: str = "",
                          matched_order_id: int | None = None,
                          actor_user_id: int | None = None) -> dict:
        """Finance decision on an exception: accept (book the difference),
        write_off, or manual_match against a specific order."""
        schema = f"company_{int(company_id)}"
        exc = self.db.fetch_one(
            f"SELECT * FROM {schema}.commerce_reconciliation_exceptions "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(exception_id)),
        )
        if not exc:
            raise FinanceError(f"Exception {exception_id} not found")
        if str(exc.get("status")) != "open":
            raise FinanceError("Exception already resolved")

        if action == "manual_match":
            if not matched_order_id:
                raise FinanceError("manual_match requires an order id")
            order = self.db.fetch_one(
                f"SELECT id, order_number FROM {schema}.commerce_orders "
                f"WHERE company_id = %s AND id = %s LIMIT 1",
                (int(company_id), int(matched_order_id)),
            )
            if not order:
                raise FinanceError("Order not found for manual match")
            if exc.get("settlement_line_id"):
                self.db.execute_sql(
                    f"UPDATE {schema}.commerce_settlement_lines "
                    f"SET matched = 1, matched_tx_id = %s "
                    f"WHERE company_id = %s AND id = %s",
                    (int(order["id"]), int(company_id), int(exc["settlement_line_id"])),
                )
            new_status = "resolved"
            note = f"Manually matched to {order.get('order_number')}" + (
                f" — {note}" if note else "")
        elif action == "accept":
            new_status = "accepted"
        elif action == "write_off":
            new_status = "written_off"
        elif action == "reopen":
            new_status = "open"
        else:
            raise FinanceError("action must be accept, write_off, manual_match or reopen")

        if action != "reopen":
            self.db.execute_sql(
                f"""
                UPDATE {schema}.commerce_reconciliation_exceptions
                SET status = %s, resolved_by = %s, resolution_note = %s,
                    resolved_at = CURRENT_TIMESTAMP
                WHERE company_id = %s AND id = %s
                """,
                (new_status, int(actor_user_id or 0) or None,
                 str(note or ""), int(company_id), int(exception_id)),
            )
            # Settlement may now be fully clean.
            if exc.get("settlement_id"):
                remaining = self.db.fetch_one(
                    f"""
                    SELECT COUNT(*) AS n FROM {schema}.commerce_reconciliation_exceptions
                    WHERE company_id = %s AND settlement_id = %s AND status = 'open'
                    """,
                    (int(company_id), int(exc["settlement_id"])),
                ) or {}
                if int(remaining.get("n") or 0) == 0:
                    self.db.execute_sql(
                        f"""
                        UPDATE {schema}.commerce_settlements
                        SET status = 'reconciled', exception_count = 0,
                            reconciled_at = CURRENT_TIMESTAMP, updated_at = NOW()
                        WHERE company_id = %s AND id = %s AND status <> 'posted'
                        """,
                        (int(company_id), int(exc["settlement_id"])),
                    )
        else:
            self.db.execute_sql(
                f"""
                UPDATE {schema}.commerce_reconciliation_exceptions
                SET status = 'open', resolved_by = NULL, resolved_at = NULL,
                    resolution_note = %s
                WHERE company_id = %s AND id = %s
                """,
                (str(note or ""), int(company_id), int(exception_id)),
            )
        return {"id": int(exception_id), "status": new_status}

    # ══════════════════════════════════════════════════════════
    # GL integration — approval-controlled, idempotent posting
    # ══════════════════════════════════════════════════════════

    def gl_mappings(self, company_id: int) -> list[dict]:
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"SELECT mapping_key, account_code, account_name, updated_at "
            f"FROM {schema}.commerce_gl_account_mappings WHERE company_id = %s "
            f"ORDER BY account_code",
            (int(company_id),),
        ) or []
        if not rows:
            for key, code, name in GL_MAPPING_DEFAULTS:
                self.db.execute_sql(
                    f"""
                    INSERT INTO {schema}.commerce_gl_account_mappings
                        (mapping_key, account_code, account_name)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (company_id, mapping_key) DO NOTHING
                    """,
                    (key, code, name),
                )
            rows = self.db.fetch_all(
                f"SELECT mapping_key, account_code, account_name, updated_at "
                f"FROM {schema}.commerce_gl_account_mappings WHERE company_id = %s "
                f"ORDER BY account_code",
                (int(company_id),),
            ) or []
        return rows

    def update_gl_mapping(self, company_id: int, *, mapping_key: str,
                          account_code: str, account_name: str,
                          actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        valid_keys = {k for k, _c, _n in GL_MAPPING_DEFAULTS}
        if mapping_key not in valid_keys:
            raise FinanceError(f"Unknown mapping key '{mapping_key}'")
        account_code = str(account_code or "").strip()
        if not account_code:
            raise FinanceError("An account code is required")
        self.db.execute_sql(
            f"""
            INSERT INTO {schema}.commerce_gl_account_mappings
                (mapping_key, account_code, account_name, updated_by)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (company_id, mapping_key)
            DO UPDATE SET account_code = %s, account_name = %s,
                          updated_by = %s, updated_at = NOW()
            """,
            (mapping_key, account_code, str(account_name or mapping_key),
             int(actor_user_id or 0) or None,
             account_code, str(account_name or mapping_key),
             int(actor_user_id or 0) or None),
        )
        return {"mapping_key": mapping_key, "account_code": account_code}

    def approve_settlement(self, company_id: int, settlement_id: int, *,
                           actor_user_id: int | None = None,
                           memo: str = "") -> dict:
        """Approve a reconciled settlement and post its GL journal.

        Idempotent: the UNIQUE (company_id, journal_type, source_id)
        constraint means a settlement can only ever produce one journal —
        re-approval returns the existing posting instead of duplicating it.
        """
        schema = f"company_{int(company_id)}"
        settlement = self.db.fetch_one(
            f"SELECT * FROM {schema}.commerce_settlements "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(settlement_id)),
        )
        if not settlement:
            raise FinanceError(f"Settlement {settlement_id} not found")
        if str(settlement.get("status")) == "posted":
            journal = self.db.fetch_one(
                f"SELECT id, journal_no FROM {schema}.commerce_gl_journals "
                f"WHERE company_id = %s AND journal_type = 'settlement' "
                f"AND source_id = %s LIMIT 1",
                (int(company_id), int(settlement_id)),
            )
            return {"id": int(settlement_id),
                    "status": "posted",
                    "journal_id": int((journal or {}).get("id") or 0) or None,
                    "journal_no": (journal or {}).get("journal_no"),
                    "already_posted": True}
        if int(settlement.get("exception_count") or 0) > 0:
            raise FinanceError(
                "Settlement still has open reconciliation exceptions — "
                "resolve them in the exception queue before approval")

        # Idempotency probe before any writes.
        existing = self.db.fetch_one(
            f"SELECT id, journal_no FROM {schema}.commerce_gl_journals "
            f"WHERE company_id = %s AND journal_type = 'settlement' "
            f"AND source_id = %s LIMIT 1",
            (int(company_id), int(settlement_id)),
        )
        if existing:
            self.db.execute_sql(
                f"UPDATE {schema}.commerce_settlements SET status = 'posted', "
                f"posted_journal_id = %s, approved_by = %s, "
                f"approved_at = CURRENT_TIMESTAMP, updated_at = NOW() "
                f"WHERE company_id = %s AND id = %s",
                (int(existing["id"]), int(actor_user_id or 0) or None,
                 int(company_id), int(settlement_id)),
            )
            return {"id": int(settlement_id), "status": "posted",
                    "journal_id": int(existing["id"]),
                    "journal_no": existing.get("journal_no"),
                    "already_posted": True}

        mappings = {m["mapping_key"]: m for m in self.gl_mappings(company_id)}
        gross = _money(settlement.get("gross"))
        net = _money(settlement.get("net"))
        fees_total = _money(settlement.get("fees"))

        # Fee breakdown for the expense lines — from the fee events
        # reconciled against this settlement, falling back to the
        # provider schedule split when lines were statement-level only.
        fee_split = self._settlement_fee_split(company_id, settlement, fees_total)

        journal_lines = []
        # DR marketplace receivable (what should still land in the bank)
        recv = mappings.get("marketplace_receivable") or mappings["settlement_clearing"]
        journal_lines.append((recv, net, 0.0,
                              f"Net payout — {settlement.get('period_label')}"))
        # DR fee expenses by category
        for fee_type, amount in fee_split:
            if amount <= 0:
                continue
            m = mappings.get(fee_type) or mappings["fees_other"]
            journal_lines.append((m, amount, 0.0,
                                  f"{fee_type.title()} fees — {settlement.get('period_label')}"))
        # CR revenue (gross of the period)
        rev = mappings["revenue"]
        journal_lines.append((rev, 0.0, gross,
                              f"Gross marketplace sales — {settlement.get('period_label')}"))

        total_debit = round(sum(l[1] for l in journal_lines), 2)
        total_credit = round(sum(l[2] for l in journal_lines), 2)
        if abs(total_debit - total_credit) > 0.02:
            raise FinanceError(
                f"Journal would not balance (DR {total_debit:.2f} vs CR {total_credit:.2f}) "
                "— check the settlement totals before approving")

        label = f"STL-{int(settlement_id):03d}"
        seq = self.db.fetch_one(
            f"SELECT COUNT(*) + 1 AS n FROM {schema}.commerce_gl_journals "
            f"WHERE company_id = %s",
            (int(company_id),),
        ) or {}
        journal_no = f"GLJ-{date.today():%Y%m}-{int(seq.get('n') or 1):04d}"
        journal = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.commerce_gl_journals
                (journal_no, journal_type, source_id, source_label, memo,
                 total_debit, total_credit, currency, posted_by)
            VALUES (%s, 'settlement', %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (journal_no, int(settlement_id), label,
             str(memo or f"Marketplace settlement {label} · "
                         f"{provider_display(settlement.get('provider'))} "
                         f"{settlement.get('period_label')}"),
             total_debit, total_credit,
             str(settlement.get("currency") or "ZAR"),
             int(actor_user_id or 0) or None),
        )
        journal_id = int((journal or {}).get("id") or 0)
        if not journal_id:
            raise FinanceError("Journal insert failed (possibly a concurrent approval)")

        for i, (m, debit, credit, line_memo) in enumerate(journal_lines, start=1):
            self.db.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_gl_journal_lines
                    (journal_id, line_no, account_code, account_name,
                     debit, credit, memo)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (journal_id, i, m.get("account_code"), m.get("account_name"),
                 debit, credit, line_memo),
            )

        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_settlements
            SET status = 'posted', posted_journal_id = %s, approved_by = %s,
                approved_at = CURRENT_TIMESTAMP, updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (journal_id, int(actor_user_id or 0) or None,
             int(company_id), int(settlement_id)),
        )
        # Fee events reconciled against THIS settlement's lines move to
        # 'invoiced' — never touch other periods' events.
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_fee_events AS f
            SET status = 'invoiced', updated_at = NOW()
            WHERE f.company_id = %s AND f.status IN ('expected', 'reconciled')
              AND f.settlement_line_id IN (
                    SELECT l.id FROM {schema}.commerce_settlement_lines l
                    WHERE l.company_id = %s AND l.settlement_id = %s)
            """,
            (int(company_id), int(company_id), int(settlement_id)),
        )
        logger.info("GL journal %s posted for settlement %s (company_%s)",
                    journal_no, settlement_id, company_id)
        return {"id": int(settlement_id), "status": "posted",
                "journal_id": journal_id, "journal_no": journal_no,
                "total_debit": total_debit, "total_credit": total_credit}

    def _settlement_fee_split(self, company_id: int, settlement: dict,
                              fees_total: float) -> list[tuple[str, float]]:
        """Category split of a settlement's fees — reconciled fee events
        when available, otherwise the provider schedule proportions."""
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"""
            SELECT l.fee_category, l.line_type, COALESCE(SUM(l.amount), 0) AS total
            FROM {schema}.commerce_settlement_lines l
            WHERE l.company_id = %s AND l.settlement_id = %s
              AND l.line_type NOT IN ('sale', 'refund')
            GROUP BY l.fee_category, l.line_type
            """,
            (int(company_id), int(settlement.get("id") or 0)),
        ) or []
        split: dict[str, float] = {}
        known_total = 0.0
        for r in rows:
            cat = str(r.get("fee_category") or LINE_TYPE_FEE_MAP.get(
                str(r.get("line_type") or "").lower(), "other"))
            amt = _money(r.get("total"))
            split[cat] = split.get(cat, 0.0) + amt
            known_total += amt
        if known_total <= 0:
            sched = self.fee_schedule(settlement.get("provider"))
            weights = {
                "commission": sched["commission_pct"],
                "fulfilment": 1.0 if (sched["fulfilment_flat"] or sched["fulfilment_per_unit"]) else 0.0,
                "transaction": sched["transaction_pct"],
                "advertising": sched["advertising_pct"],
            }
            active = {k: v for k, v in weights.items() if v > 0}
            if not active:
                return [("fees_other", fees_total)]
            for k, w in active.items():
                split[k] = round(fees_total * w / sum(active.values()), 2)
            return sorted(split.items())
        # Scale whatever the statement lines say to the settlement's fee
        # total so the journal balances exactly (DR net + DR fees = CR gross).
        if abs(known_total - fees_total) > 0.01 and known_total > 0:
            factor = fees_total / known_total
            split = {k: round(v * factor, 2) for k, v in split.items()}
        # Absorb any rounding residue into 'other'.
        residue = round(fees_total - sum(split.values()), 2)
        if abs(residue) >= 0.01:
            split["other"] = round(split.get("other", 0.0) + residue, 2)
        return sorted(split.items())

    def gl_journals_list(self, company_id: int, *, limit: int = 50) -> dict:
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"""
            SELECT j.*, s.period_label, s.provider AS settlement_provider
            FROM {schema}.commerce_gl_journals j
            LEFT JOIN {schema}.commerce_settlements s
                   ON s.id = j.source_id AND j.journal_type = 'settlement'
            WHERE j.company_id = %s
            ORDER BY j.posted_at DESC
            LIMIT %s
            """,
            (int(company_id), int(limit)),
        ) or []
        for r in rows:
            r["total_debit"] = _money(r.get("total_debit"))
            r["total_credit"] = _money(r.get("total_credit"))
            r["channel"] = provider_display(r.get("settlement_provider"))
        return {"journals": rows}

    def journal_detail(self, company_id: int, journal_id: int) -> dict | None:
        schema = f"company_{int(company_id)}"
        journal = self.db.fetch_one(
            f"SELECT * FROM {schema}.commerce_gl_journals "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(journal_id)),
        )
        if not journal:
            return None
        lines = self.db.fetch_all(
            f"SELECT line_no, account_code, account_name, debit, credit, memo "
            f"FROM {schema}.commerce_gl_journal_lines "
            f"WHERE company_id = %s AND journal_id = %s ORDER BY line_no",
            (int(company_id), int(journal_id)),
        ) or []
        for l in lines:
            l["debit"] = _money(l.get("debit"))
            l["credit"] = _money(l.get("credit"))
        return {"journal": journal, "lines": lines}

    # ══════════════════════════════════════════════════════════
    # Channel profitability
    # ══════════════════════════════════════════════════════════

    def channel_profitability(self, company_id: int, *, days: int = 30) -> dict:
        """Gross → fees by category → refunds → COGS → contribution per
        channel. COGS reuses the EXISTING inventory valuation
        (inventory_items.purchase_cost) — no duplicate cost model."""
        schema = f"company_{int(company_id)}"
        window = f"COALESCE(o.external_created_at, o.created_at) >= NOW() - INTERVAL '{int(days)} days'"

        sales = self.db.fetch_all(
            f"""
            SELECT COALESCE(o.provider, 'direct') AS provider,
                   COALESCE(SUM(o.total), 0) AS gross,
                   COUNT(*) AS orders
            FROM {schema}.commerce_orders o
            WHERE o.company_id = %s AND o.status <> 'cancelled' AND {window}
            GROUP BY 1
            """,
            (int(company_id),),
        ) or []
        fees = self.db.fetch_all(
            f"""
            SELECT provider, fee_type, COALESCE(SUM(amount), 0) AS total
            FROM {schema}.commerce_fee_events
            WHERE company_id = %s AND created_at >= NOW() - INTERVAL '{int(days)} days'
            GROUP BY provider, fee_type
            """,
            (int(company_id),),
        ) or []
        refunds = self.db.fetch_all(
            f"""
            SELECT COALESCE(o.provider, 'direct') AS provider,
                   COALESCE(SUM(r.amount), 0) AS total
            FROM {schema}.commerce_refunds r
            JOIN {schema}.commerce_orders o ON o.id = r.order_id
            WHERE r.company_id = %s AND r.created_at >= NOW() - INTERVAL '{int(days)} days'
            GROUP BY 1
            """,
            (int(company_id),),
        ) or []
        cogs = self.db.fetch_all(
            f"""
            SELECT COALESCE(o.provider, 'direct') AS provider,
                   COALESCE(SUM(oi.qty * COALESCE(i.purchase_cost, 0)), 0) AS total
            FROM {schema}.commerce_order_items oi
            JOIN {schema}.commerce_orders o ON o.id = oi.order_id
            LEFT JOIN {schema}.inventory_items i ON i.id = oi.inventory_item_id
            WHERE oi.company_id = %s AND o.status <> 'cancelled' AND {window}
            GROUP BY 1
            """,
            (int(company_id),),
        ) or []

        channels: dict[str, dict] = {}
        for r in sales:
            prov = str(r.get("provider") or "direct")
            channels[prov] = {
                "provider": prov,
                "channel": provider_display(prov),
                "gross": _money(r.get("gross")),
                "orders": int(r.get("orders") or 0),
                "commission": 0.0, "fulfilment": 0.0, "transaction": 0.0,
                "advertising": 0.0, "other_fees": 0.0,
                "fees_total": 0.0, "refunds": 0.0, "cogs": 0.0,
                "net_proceeds": 0.0, "contribution": 0.0, "margin_pct": 0.0,
            }
        for r in fees:
            prov = str(r.get("provider") or "direct")
            ch = channels.setdefault(prov, {
                "provider": prov, "channel": provider_display(prov),
                "gross": 0.0, "orders": 0, "commission": 0.0, "fulfilment": 0.0,
                "transaction": 0.0, "advertising": 0.0, "other_fees": 0.0,
                "fees_total": 0.0, "refunds": 0.0, "cogs": 0.0,
                "net_proceeds": 0.0, "contribution": 0.0, "margin_pct": 0.0,
            })
            fee_type = str(r.get("fee_type") or "other")
            key = fee_type if fee_type in ("commission", "fulfilment",
                                           "transaction", "advertising") else "other_fees"
            amt = _money(r.get("total"))
            ch[key] += amt
            ch["fees_total"] += amt
        for r in refunds:
            prov = str(r.get("provider") or "direct")
            ch = channels.setdefault(prov, {
                "provider": prov, "channel": provider_display(prov),
                "gross": 0.0, "orders": 0, "commission": 0.0, "fulfilment": 0.0,
                "transaction": 0.0, "advertising": 0.0, "other_fees": 0.0,
                "fees_total": 0.0, "refunds": 0.0, "cogs": 0.0,
                "net_proceeds": 0.0, "contribution": 0.0, "margin_pct": 0.0,
            })
            ch["refunds"] += _money(r.get("total"))
        for r in cogs:
            prov = str(r.get("provider") or "direct")
            ch = channels.setdefault(prov, {
                "provider": prov, "channel": provider_display(prov),
                "gross": 0.0, "orders": 0, "commission": 0.0, "fulfilment": 0.0,
                "transaction": 0.0, "advertising": 0.0, "other_fees": 0.0,
                "fees_total": 0.0, "refunds": 0.0, "cogs": 0.0,
                "net_proceeds": 0.0, "contribution": 0.0, "margin_pct": 0.0,
            })
            ch["cogs"] += _money(r.get("total"))

        rows = []
        for ch in channels.values():
            ch["net_proceeds"] = round(ch["gross"] - ch["fees_total"], 2)
            ch["contribution"] = round(
                ch["gross"] - ch["fees_total"] - ch["refunds"] - ch["cogs"], 2)
            ch["margin_pct"] = round(
                ch["contribution"] / ch["gross"] * 100, 1) if ch["gross"] else 0.0
            rows.append(ch)
        rows.sort(key=lambda c: -c["gross"])

        totals = {
            "gross": round(sum(c["gross"] for c in rows), 2),
            "fees_total": round(sum(c["fees_total"] for c in rows), 2),
            "refunds": round(sum(c["refunds"] for c in rows), 2),
            "cogs": round(sum(c["cogs"] for c in rows), 2),
            "contribution": round(sum(c["contribution"] for c in rows), 2),
        }
        totals["margin_pct"] = round(
            totals["contribution"] / totals["gross"] * 100, 1) if totals["gross"] else 0.0
        return {"days": int(days), "channels": rows, "totals": totals}

    # ══════════════════════════════════════════════════════════
    # Finance overview (Finance workspace landing data)
    # ══════════════════════════════════════════════════════════

    def finance_overview(self, company_id: int) -> dict:
        schema = f"company_{int(company_id)}"
        receivable = self.db.fetch_one(
            f"""
            SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN net ELSE 0 END), 0) AS v
            FROM {schema}.commerce_settlements WHERE company_id = %s
            """,
            (int(company_id),),
        ) or {}
        exceptions = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS n FROM {schema}.commerce_reconciliation_exceptions
            WHERE company_id = %s AND status = 'open'
            """,
            (int(company_id),),
        ) or {}
        posted = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS n, COALESCE(SUM(total_credit), 0) AS v
            FROM {schema}.commerce_gl_journals WHERE company_id = %s
            """,
            (int(company_id),),
        ) or {}
        pending = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS n FROM {schema}.commerce_settlements
            WHERE company_id = %s AND status IN ('pending', 'reconciled')
            """,
            (int(company_id),),
        ) or {}
        fees_30 = self.fees_overview(company_id, days=30)
        profit = self.channel_profitability(company_id, days=30)
        return {
            "kpis": {
                "receivable": _money(receivable.get("v")),
                "open_exceptions": int(exceptions.get("n") or 0),
                "posted_journals": int(posted.get("n") or 0),
                "posted_value": _money(posted.get("v")),
                "pending_settlements": int(pending.get("n") or 0),
                "fees_30d": fees_30["kpis"]["total_fees"],
                "effective_rate": fees_30["kpis"]["effective_rate"],
                "contribution_30d": profit["totals"]["contribution"],
                "contribution_margin": profit["totals"]["margin_pct"],
            },
        }

    def settlement_detail(self, company_id: int, settlement_id: int) -> dict | None:
        schema = f"company_{int(company_id)}"
        s = self.db.fetch_one(
            f"SELECT * FROM {schema}.commerce_settlements "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(settlement_id)),
        )
        if not s:
            return None
        lines = self.db.fetch_all(
            f"SELECT * FROM {schema}.commerce_settlement_lines "
            f"WHERE company_id = %s AND settlement_id = %s ORDER BY id",
            (int(company_id), int(settlement_id)),
        ) or []
        exceptions = self.db.fetch_all(
            f"SELECT * FROM {schema}.commerce_reconciliation_exceptions "
            f"WHERE company_id = %s AND settlement_id = %s ORDER BY id",
            (int(company_id), int(settlement_id)),
        ) or []
        journal = None
        if s.get("posted_journal_id"):
            journal = self.journal_detail(company_id, int(s["posted_journal_id"]))
        for l in lines:
            l["amount"] = _money(l.get("amount"))
        for e in exceptions:
            e["expected_amount"] = _money(e.get("expected_amount")) or None
            e["reported_amount"] = _money(e.get("reported_amount")) or None
        return {"settlement": s, "lines": lines,
                "exceptions": exceptions, "journal": journal}
