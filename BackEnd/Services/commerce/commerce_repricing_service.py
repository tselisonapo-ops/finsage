# BackEnd/Services/commerce/commerce_repricing_service.py
"""
FinSage Commerce — Competitive repricing engine.

The scenario this implements (product owner, 24 Dec 2026):

    Two sellers offer the same branded appliance (say a blender at R350)
    on the same platform. When party B drops their price, party A's
    price must follow automatically — BUT costs always win: the engine
    never reprices below the margin floor computed from the item's cost.

How it works:

    1. OBSERVE  — every channel sync pulls the platform's competitor
       offers for our listings (connector.fetch_competitor_offers) and
       upserts them in commerce_competitor_offers with price-drift
       tracking (previous_price, price_changed_at).
    2. EVALUATE — for every active rule and every affected listing, the
       best (lowest) competitor price on the SAME platform sets the
       target:
             match            → competitor price
             undercut_pct     → competitor × (1 − undercut)
             undercut_amount  → competitor − amount
       A price drop is followed automatically; a competitor raising
       their price is only followed when rule.follow_rises is on.
    3. PROTECT  — the floor is max(cost × (1 + min_margin_pct/100),
       rule.min_price). If the target breaches the floor the price is
       clamped to the floor (event action=applied_floor /
       blocked_floor) — never a loss-making price.
    4. GUARD    — max_change_pct caps how far one scan may move a
       price (safety against a scraping glitch).
    5. APPLY    — auto_apply rules write the new listing price and push
       it to the marketplace through connector.update_price; rules with
       auto_apply off only propose (approval workflow).
    6. RECORD   — every evaluation lands in commerce_reprice_events
       with the competitor, old price, proposed/applied price and the
       reason — the full audit trail for pricing decisions.
"""

from __future__ import annotations

import logging

from BackEnd.Services.commerce.commerce_service import provider_display

logger = logging.getLogger("finsage.commerce.repricing")

STRATEGIES = ("match", "undercut_pct", "undercut_amount")


class RepricingError(Exception):
    """Domain validation failure — routes surface it as a 400."""


def _money(value) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


class CommerceRepricingService:
    def __init__(self, db_service):
        self.db = db_service

    # ══════════════════════════════════════════════════════════
    # Observe — competitor price feed from the connector
    # ══════════════════════════════════════════════════════════

    def observe_competitor_offers(self, company_id: int, channel: dict,
                                  connector) -> dict:
        """Pull the platform's competitor offers for our listings and
        upsert them. Called from the connector sync ('reprice' op)."""
        schema = f"company_{int(company_id)}"
        provider = str(channel.get("provider") or "").lower()
        offers = connector.fetch_competitor_offers()
        created = updated = 0
        for off in offers or []:
            ext_id = str(off.get("competitor_offer_id") or "").strip()
            if not ext_id:
                continue
            sku = str(off.get("sku") or "").strip()
            price = _money(off.get("price"))
            listing_id = None
            if sku:
                listing = self.db.fetch_one(
                    f"""
                    SELECT cl.id, cl.external_price FROM {schema}.commerce_channel_listings cl
                    JOIN {schema}.inventory_items i ON i.id = cl.inventory_item_id
                    WHERE cl.company_id = %s AND cl.channel_id = %s
                      AND LOWER(TRIM(i.sku)) = LOWER(TRIM(%s)) LIMIT 1
                    """,
                    (int(company_id), int(channel["id"]), sku),
                )
                listing_id = int((listing or {}).get("id") or 0) or None

            existing = self.db.fetch_one(
                f"""
                SELECT id, price FROM {schema}.commerce_competitor_offers
                WHERE company_id = %s AND provider = %s
                  AND competitor_offer_id = %s LIMIT 1
                """,
                (int(company_id), provider, ext_id),
            )
            if existing:
                old = _money(existing.get("price"))
                changed = abs(old - price) > 0.009
                if changed:
                    self.db.execute_sql(
                        f"""
                        UPDATE {schema}.commerce_competitor_offers
                        SET price = %s, previous_price = %s,
                            price_changed_at = CURRENT_TIMESTAMP,
                            our_sku = %s, our_listing_id = COALESCE(%s, our_listing_id),
                            title = COALESCE(%s, title),
                            competitor_name = COALESCE(%s, competitor_name),
                            observed_at = CURRENT_TIMESTAMP
                        WHERE company_id = %s AND id = %s
                        """,
                        (price, old, sku or None, listing_id, off.get("title"),
                         off.get("competitor_name"),
                         int(company_id), int(existing["id"])),
                    )
                else:
                    self.db.execute_sql(
                        f"""
                        UPDATE {schema}.commerce_competitor_offers
                        SET our_sku = %s, our_listing_id = COALESCE(%s, our_listing_id),
                            observed_at = CURRENT_TIMESTAMP
                        WHERE company_id = %s AND id = %s
                        """,
                        (sku or None, listing_id, int(company_id), int(existing["id"])),
                    )
                updated += 1
            else:
                self.db.execute_sql(
                    f"""
                    INSERT INTO {schema}.commerce_competitor_offers
                        (channel_id, provider, our_sku, our_listing_id,
                         competitor_name, competitor_offer_id, title, price,
                         match_method, match_status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'auto', 'exact')
                    """,
                    (int(channel["id"]), provider, sku or None, listing_id,
                     off.get("competitor_name"), ext_id, off.get("title"), price),
                )
                created += 1
        return {"fetched": len(offers or []), "created": created,
                "updated": updated}

    # ══════════════════════════════════════════════════════════
    # Rules
    # ══════════════════════════════════════════════════════════

    def rules(self, company_id: int, *, active_only: bool = False) -> dict:
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"""
            SELECT r.*, c.provider AS channel_provider, c.seller_name AS channel_name
            FROM {schema}.commerce_reprice_rules r
            LEFT JOIN {schema}.commerce_channels c ON c.id = r.channel_id
            WHERE r.company_id = %s
            ORDER BY r.is_active DESC, r.created_at DESC
            """,
            (int(company_id),),
        ) or []
        if active_only:
            rows = [r for r in rows if r.get("is_active")]
        for r in rows:
            r["channel"] = (provider_display(r.get("channel_provider"))
                            if r.get("channel_id") else None)
            r["min_margin_pct"] = float(r.get("min_margin_pct") or 0)
            r["max_change_pct"] = float(r.get("max_change_pct") or 0)
            r["undercut_value"] = _money(r.get("undercut_value"))
            r["min_price"] = _money(r.get("min_price")) or None
            r["label"] = f"RR-{int(r.get('id') or 0):03d}"
        return {"rules": rows}

    def create_rule(self, company_id: int, *, name: str, scope: str = "channel",
                    strategy: str = "match", undercut_value: float = 0.0,
                    min_margin_pct: float = 10.0, min_price: float | None = None,
                    max_change_pct: float = 20.0, channel_id: int | None = None,
                    sku: str = "", follow_rises: bool = False,
                    auto_apply: bool = True,
                    actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        name = str(name or "").strip()
        if not name:
            raise RepricingError("A rule name is required")
        scope = str(scope or "channel")
        if scope not in ("global", "channel", "product"):
            raise RepricingError("scope must be global, channel or product")
        strategy = str(strategy or "match")
        if strategy not in STRATEGIES:
            raise RepricingError("strategy must be match, undercut_pct or undercut_amount")
        undercut_value = _money(undercut_value)
        if strategy == "undercut_pct" and not (0 < undercut_value <= 50):
            raise RepricingError("undercut_pct needs an undercut between 0 and 50 percent")
        if strategy == "undercut_amount" and undercut_value <= 0:
            raise RepricingError("undercut_amount needs a positive amount")
        min_margin_pct = max(0.0, min(float(min_margin_pct or 0), 500))
        max_change_pct = max(0.0, min(float(max_change_pct or 0), 100))
        if max_change_pct <= 0:
            raise RepricingError("max_change_pct must be positive — it is the safety guard")

        if scope == "channel":
            channel_id = int(channel_id or 0)
            if not channel_id:
                raise RepricingError("channel scope requires a channel")
            exists = self.db.fetch_one(
                f"SELECT id FROM {schema}.commerce_channels "
                f"WHERE company_id = %s AND id = %s LIMIT 1",
                (int(company_id), channel_id),
            )
            if not exists:
                raise RepricingError(f"Channel {channel_id} not found")
        else:
            channel_id = None
        if scope == "product":
            sku = str(sku or "").strip()
            if not sku:
                raise RepricingError("product scope requires a SKU")
        else:
            sku = None

        row = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.commerce_reprice_rules
                (name, scope, channel_id, sku, strategy, undercut_value,
                 min_margin_pct, min_price, max_change_pct, follow_rises,
                 auto_apply, is_active, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE, %s)
            RETURNING id
            """,
            (name, scope, channel_id, sku, strategy, undercut_value,
             min_margin_pct, min_price, max_change_pct,
             1 if follow_rises else 0, 1 if auto_apply else 0,
             int(actor_user_id or 0) or None),
        )
        rule_id = int((row or {}).get("id") or 0)
        return {"id": rule_id, "label": f"RR-{rule_id:03d}", "name": name}

    def update_rule(self, company_id: int, rule_id: int, *, payload: dict) -> dict:
        schema = f"company_{int(company_id)}"
        existing = self.db.fetch_one(
            f"SELECT id FROM {schema}.commerce_reprice_rules "
            f"WHERE company_id = %s AND id = %s LIMIT 1",
            (int(company_id), int(rule_id)),
        )
        if not existing:
            raise RepricingError(f"Rule {rule_id} not found")
        sets, params = [], []
        if "is_active" in payload:
            sets.append("is_active = %s")
            params.append(1 if payload.get("is_active") else 0)
        if "auto_apply" in payload:
            sets.append("auto_apply = %s")
            params.append(1 if payload.get("auto_apply") else 0)
        if "follow_rises" in payload:
            sets.append("follow_rises = %s")
            params.append(1 if payload.get("follow_rises") else 0)
        if "min_margin_pct" in payload:
            v = max(0.0, min(float(payload.get("min_margin_pct") or 0), 500))
            sets.append("min_margin_pct = %s")
            params.append(v)
        if "max_change_pct" in payload:
            v = max(0.0, min(float(payload.get("max_change_pct") or 0), 100))
            if v <= 0:
                raise RepricingError("max_change_pct must be positive")
            sets.append("max_change_pct = %s")
            params.append(v)
        if "min_price" in payload:
            sets.append("min_price = %s")
            params.append(_money(payload.get("min_price")) or None)
        if "name" in payload and str(payload.get("name") or "").strip():
            sets.append("name = %s")
            params.append(str(payload["name"]).strip())
        if not sets:
            raise RepricingError("Nothing to update")
        sets.append("updated_at = NOW()")
        params.extend([int(company_id), int(rule_id)])
        self.db.execute_sql(
            f"UPDATE {schema}.commerce_reprice_rules SET {', '.join(sets)} "
            f"WHERE company_id = %s AND id = %s",
            tuple(params),
        )
        return {"id": int(rule_id), "updated": True}

    def delete_rule(self, company_id: int, rule_id: int) -> dict:
        schema = f"company_{int(company_id)}"
        self.db.execute_sql(
            f"DELETE FROM {schema}.commerce_reprice_rules "
            f"WHERE company_id = %s AND id = %s",
            (int(company_id), int(rule_id)),
        )
        return {"id": int(rule_id), "deleted": True}

    # ══════════════════════════════════════════════════════════
    # The scan — evaluate every affected listing
    # ══════════════════════════════════════════════════════════

    def run_scan(self, company_id: int, *, channel_id: int | None = None,
                 connector_factory=None, actor_user_id: int | None = None) -> dict:
        """Evaluate all active rules against the latest observed competitor
        prices. connector_factory(provider, channel) → connector is used
        to push applied prices to the marketplace (manual scans from the
        Pricing screen and scheduled syncs share this code path)."""
        schema = f"company_{int(company_id)}"
        rules = [r for r in self.rules(company_id, active_only=True)["rules"]]
        if not rules:
            return {"evaluations": 0, "applied": 0, "proposed": 0,
                    "blocked": 0, "failed": 0, "message": "No active repricing rules"}

        channels = self.db.fetch_all(
            f"""
            SELECT id, provider, seller_name, status, credential_vault_ref
            FROM {schema}.commerce_channels
            WHERE company_id = %s
            """ + (" AND id = %s" if channel_id else ""),
            ((int(company_id), int(channel_id)) if channel_id
             else (int(company_id),)),
        ) or []
        connected = [c for c in channels if str(c.get("status")) == "connected"]

        totals = {"evaluations": 0, "applied": 0, "proposed": 0,
                  "blocked": 0, "failed": 0, "no_change": 0}
        push_errors: list[str] = []

        for channel in connected:
            provider = str(channel.get("provider") or "").lower()
            applicable_rules = []
            for r in rules:
                if r["scope"] == "channel" and int(r.get("channel_id") or 0) != int(channel["id"]):
                    continue
                applicable_rules.append(r)
            if not applicable_rules:
                continue

            listings = self.db.fetch_all(
                f"""
                SELECT cl.id, cl.external_product_id, cl.external_price,
                       cl.listing_status, i.id AS item_id, i.sku, i.name,
                       i.sales_price, i.purchase_cost
                FROM {schema}.commerce_channel_listings cl
                JOIN {schema}.inventory_items i ON i.id = cl.inventory_item_id
                WHERE cl.company_id = %s AND cl.channel_id = %s
                  AND cl.listing_status IN ('published', 'Active')
                """,
                (int(company_id), int(channel["id"])),
            ) or []
            if not listings:
                continue

            competitor_rows = self.db.fetch_all(
                f"""
                SELECT our_sku, our_listing_id, competitor_name, price
                FROM {schema}.commerce_competitor_offers
                WHERE company_id = %s AND provider = %s
                  AND match_status <> 'ignored' AND price > 0
                """,
                (int(company_id), provider),
            ) or []
            by_sku: dict[str, list[dict]] = {}
            for row in competitor_rows:
                sku_key = str(row.get("our_sku") or "").upper()
                if sku_key:
                    by_sku.setdefault(sku_key, []).append(row)

            connector = None
            if connector_factory:
                try:
                    connector = connector_factory(provider, channel)
                except Exception as exc:
                    push_errors.append(f"{provider}: {exc}")
                    continue

            for listing in listings:
                rule = self._rule_for(applicable_rules, listing)
                if not rule:
                    continue
                sku_key = str(listing.get("sku") or "").upper()
                competitors = by_sku.get(sku_key) or []
                if not competitors:
                    continue
                best = min(competitors, key=lambda c: _money(c.get("price")))
                result = self._evaluate_and_apply(
                    company_id, channel, listing, rule, best,
                    connector=connector, actor_user_id=actor_user_id)
                key = result["action"]
                if key == "applied_floor":
                    totals["applied"] += 1
                elif key in ("applied", "proposed", "blocked", "failed"):
                    totals[key] += 1
                else:
                    totals["no_change"] += 1
                totals["evaluations"] += 1

        totals["errors"] = push_errors
        return totals

    def _rule_for(self, rules: list[dict], listing: dict) -> dict | None:
        """Product-scope rule beats channel-scope beats global."""
        sku = str(listing.get("sku") or "")
        for scope in ("product", "channel", "global"):
            for r in rules:
                if r["scope"] != scope:
                    continue
                if scope == "product" and str(r.get("sku") or "").upper() != sku.upper():
                    continue
                return r
        return None

    def _evaluate_and_apply(self, company_id: int, channel: dict,
                            listing: dict, rule: dict, best_competitor: dict,
                            *, connector=None,
                            actor_user_id: int | None = None) -> dict:
        schema = f"company_{int(company_id)}"
        sku = str(listing.get("sku") or "")
        product_name = listing.get("name") or sku
        current = _money(listing.get("external_price")) or _money(listing.get("sales_price"))
        cost = _money(listing.get("purchase_cost"))
        competitor_price = _money(best_competitor.get("price"))
        competitor_name = best_competitor.get("competitor_name") or "competitor"

        def _record(action: str, proposed, applied, reason: str) -> dict:
            self.db.execute_sql(
                f"""
                INSERT INTO {schema}.commerce_reprice_events
                    (rule_id, listing_id, channel_id, provider, sku, product_name,
                     competitor_name, competitor_price, our_cost, old_price,
                     proposed_price, applied_price, action, reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (int(rule.get("id") or 0) or None,
                 int(listing.get("id") or 0) or None,
                 int(channel["id"]), channel.get("provider"), sku, product_name,
                 competitor_name, competitor_price,
                 cost or None, current or None,
                 _money(proposed) if proposed is not None else None,
                 _money(applied) if applied is not None else None,
                 action, reason),
            )
            return {"action": action, "sku": sku, "proposed": proposed,
                    "applied": applied, "reason": reason}

        # Only react to competitor price DROPS (the product-owner
        # scenario) unless the rule explicitly follows rises too.
        if competitor_price >= current and not rule.get("follow_rises"):
            return _record("no_change", None, None,
                           f"{competitor_name} at R{competitor_price:.2f} is not below our "
                           f"R{current:.2f} — nothing to match")

        strategy = str(rule.get("strategy") or "match")
        undercut = _money(rule.get("undercut_value"))
        if strategy == "match":
            target = competitor_price
            reason = f"Match {competitor_name} at R{competitor_price:.2f}"
        elif strategy == "undercut_pct":
            target = competitor_price * (1 - undercut / 100.0)
            reason = (f"Undercut {competitor_name} (R{competitor_price:.2f}) "
                      f"by {undercut:g}%")
        else:
            target = competitor_price - undercut
            reason = f"Undercut {competitor_name} by R{undercut:.2f}"
        target = _money(target)

        # COST PROTECTION — the floor always wins.
        floor = 0.0
        floor_parts = []
        if cost > 0:
            margin_floor = round(cost * (1 + float(rule.get("min_margin_pct") or 0) / 100.0), 2)
            floor = margin_floor
            floor_parts.append(f"cost R{cost:.2f} + {float(rule.get('min_margin_pct') or 0):g}% margin")
        if rule.get("min_price"):
            floor = max(floor, _money(rule.get("min_price")))
            floor_parts.append(f"rule minimum R{_money(rule['min_price']):.2f}")

        proposed = target
        blocked_floor = False
        if floor > 0 and proposed < floor:
            proposed = floor
            blocked_floor = True
            reason += (f" — CLAMPED to the cost floor (R{floor:.2f}): "
                       + " ≥ ".join(floor_parts))

        # Max-change guard — one scan may not move the price too far.
        max_change = float(rule.get("max_change_pct") or 0)
        clamped = False
        if max_change > 0 and current > 0:
            limit = round(current * (1 + max_change / 100.0), 2)
            floor_limit = round(current * (1 - max_change / 100.0), 2)
            if proposed > limit:
                proposed = limit
                clamped = True
            elif proposed < floor_limit:
                proposed = floor_limit
                clamped = True
            if clamped:
                reason += f" — capped at ±{max_change:g}% per scan"

        proposed = _money(proposed)
        if abs(proposed - current) <= 0.009:
            return _record("no_change", proposed, None,
                           f"Already at the target price R{proposed:.2f}")

        if blocked_floor and proposed >= current:
            # Floor is ABOVE the current price (cost rose / competitor
            # undercut deep) — applying it would RAISE the price. That is
            # the margin protection doing its job; raise only when the
            # current price would be loss-making (below the floor).
            if current < floor:
                pass  # continue — apply the floor (stop selling at a loss)
            else:
                return _record("blocked_floor", proposed, None, reason)

        if not rule.get("auto_apply"):
            return _record("proposed", proposed, None,
                           reason + " — awaiting pricing approval")

        # Apply: listing price + push to the marketplace.
        self.db.execute_sql(
            f"""
            UPDATE {schema}.commerce_channel_listings
            SET external_price = %s, updated_at = NOW()
            WHERE company_id = %s AND id = %s
            """,
            (proposed, int(company_id), int(listing["id"])),
        )
        pushed = False
        push_error = ""
        if connector is not None and listing.get("external_product_id"):
            try:
                result = connector.update_price([{
                    "external_product_id": listing.get("external_product_id"),
                    "sku": sku,
                    "price": proposed,
                }])
                pushed = int((result or {}).get("updated") or 0) > 0
                push_error = "; ".join(result.get("errors") or []) if isinstance(result, dict) else ""
            except Exception as exc:
                push_error = str(exc)
        if listing.get("external_product_id") and connector is not None and not pushed:
            return _record("failed", proposed, None,
                           f"{reason} — channel push failed: {push_error or 'provider rejected'}")

        action = "applied_floor" if blocked_floor else "applied"
        return _record(action, proposed, proposed, reason)

    # ══════════════════════════════════════════════════════════
    # Read models for the Pricing workspace
    # ══════════════════════════════════════════════════════════

    def competitor_watch(self, company_id: int, *, q: str = "",
                         limit: int = 60) -> dict:
        """Our listing price vs the lowest competitor on each platform."""
        schema = f"company_{int(company_id)}"
        filter_sql = ""
        filter_params: list = []
        if q:
            filter_sql += " AND (i.sku ILIKE %s OR i.name ILIKE %s)"
            like = f"%{q}%"
            filter_params.extend([like, like])
        rows = self.db.fetch_all(
            f"""
            SELECT cl.id AS listing_id, cl.external_price AS our_price,
                   cl.listing_status, i.sku, i.name AS product,
                   i.purchase_cost AS cost, c.provider, c.seller_name AS channel_name,
                   (SELECT MIN(o.price) FROM {schema}.commerce_competitor_offers o
                      WHERE o.company_id = %s AND o.provider = c.provider
                        AND o.our_listing_id = cl.id
                        AND o.match_status <> 'ignored' AND o.price > 0) AS best_competitor,
                   (SELECT o2.competitor_name FROM {schema}.commerce_competitor_offers o2
                      WHERE o2.company_id = %s AND o2.provider = c.provider
                        AND o2.our_listing_id = cl.id
                        AND o2.match_status <> 'ignored' AND o2.price > 0
                      ORDER BY o2.price ASC LIMIT 1) AS best_competitor_name,
                   (SELECT COUNT(*) FROM {schema}.commerce_competitor_offers o3
                      WHERE o3.company_id = %s AND o3.provider = c.provider
                        AND o3.our_listing_id = cl.id
                        AND o3.match_status <> 'ignored') AS tracked_competitors,
                   (SELECT MAX(o4.observed_at) FROM {schema}.commerce_competitor_offers o4
                      WHERE o4.company_id = %s AND o4.provider = c.provider
                        AND o4.our_listing_id = cl.id) AS last_observed
            FROM {schema}.commerce_channel_listings cl
            JOIN {schema}.inventory_items i ON i.id = cl.inventory_item_id
            JOIN {schema}.commerce_channels c ON c.id = cl.channel_id
            WHERE cl.company_id = %s {filter_sql}
            ORDER BY i.name, c.provider
            LIMIT %s
            """,
            # Bound in PLACEHOLDER ORDER: the four SELECT subqueries and
            # the WHERE company_id all precede the search filter in the
            # SQL text.
            tuple([int(company_id)] * 5 + filter_params +
                  [int(limit)]),
        ) or []
        out = []
        for r in rows:
            cost = _money(r.get("cost"))
            ours = _money(r.get("our_price"))
            best = _money(r.get("best_competitor")) or None
            delta = round(ours - best, 2) if best else None
            margin_at_ours = round((ours - cost) / ours * 100, 1) if ours and cost else None
            margin_at_match = round((best - cost) / best * 100, 1) if best and cost else None
            out.append({
                **r,
                "channel": provider_display(r.get("provider")),
                "our_price": ours,
                "cost": cost,
                "best_competitor": best,
                "best_competitor_name": r.get("best_competitor_name"),
                "delta": delta,
                "position": ("we_are_cheaper" if (delta or 0) < 0
                             else "match" if (delta or 0) <= 0.01
                             else "we_are_dearer" if best else "no_competitor"),
                "margin_at_ours": margin_at_ours,
                "margin_at_match": margin_at_match,
                "tracked_competitors": int(r.get("tracked_competitors") or 0),
            })
        return {"rows": out}

    def competitor_offers(self, company_id: int, *, sku: str = "",
                          limit: int = 120) -> dict:
        schema = f"company_{int(company_id)}"
        params: list = [int(company_id)]
        filter_sql = ""
        if sku:
            filter_sql += " AND o.our_sku = %s"
            params.append(str(sku))
        rows = self.db.fetch_all(
            f"""
            SELECT o.*, i.name AS product_name, i.purchase_cost AS our_cost
            FROM {schema}.commerce_competitor_offers o
            LEFT JOIN {schema}.inventory_items i
                   ON i.company_id = o.company_id
                  AND LOWER(TRIM(i.sku)) = LOWER(TRIM(o.our_sku))
            WHERE o.company_id = %s {filter_sql}
            ORDER BY o.observed_at DESC, o.price ASC
            LIMIT %s
            """,
            tuple(params + [int(limit)]),
        ) or []
        for r in rows:
            r["price"] = _money(r.get("price"))
            r["previous_price"] = _money(r.get("previous_price")) or None
            r["our_cost"] = _money(r.get("our_cost")) or None
            r["channel"] = provider_display(r.get("provider"))
        return {"offers": rows}

    def reprice_events(self, company_id: int, *, limit: int = 80) -> dict:
        schema = f"company_{int(company_id)}"
        rows = self.db.fetch_all(
            f"""
            SELECT e.*, r.name AS rule_name
            FROM {schema}.commerce_reprice_events e
            LEFT JOIN {schema}.commerce_reprice_rules r ON r.id = e.rule_id
            WHERE e.company_id = %s
            ORDER BY e.created_at DESC
            LIMIT %s
            """,
            (int(company_id), int(limit)),
        ) or []
        for r in rows:
            for f in ("competitor_price", "our_cost", "old_price",
                      "proposed_price", "applied_price"):
                r[f] = _money(r.get(f)) or None
            r["channel"] = provider_display(r.get("provider"))
        counts = self.db.fetch_all(
            f"SELECT action, COUNT(*) AS n FROM {schema}.commerce_reprice_events "
            f"WHERE company_id = %s GROUP BY action",
            (int(company_id),),
        ) or []
        return {"events": rows,
                "counts": {str(c["action"]): int(c["n"] or 0) for c in counts}}

    def pricing_dashboard(self, company_id: int) -> dict:
        """KPI strip for the Competitive pricing screen."""
        schema = f"company_{int(company_id)}"
        rules_active = self.db.fetch_one(
            f"SELECT COUNT(*) AS n FROM {schema}.commerce_reprice_rules "
            f"WHERE company_id = %s AND is_active = TRUE",
            (int(company_id),),
        ) or {}
        tracked = self.db.fetch_one(
            f"SELECT COUNT(*) AS n FROM {schema}.commerce_competitor_offers "
            f"WHERE company_id = %s",
            (int(company_id),),
        ) or {}
        cheaper = self.db.fetch_one(
            f"""
            SELECT COUNT(*) AS n FROM {schema}.commerce_competitor_offers o
            JOIN {schema}.commerce_channel_listings cl ON cl.id = o.our_listing_id
            WHERE o.company_id = %s AND o.price < cl.external_price
            """,
            (int(company_id),),
        ) or {}
        events = self.reprice_events(company_id, limit=200)
        counts = events["counts"]
        return {
            "kpis": {
                "active_rules": int(rules_active.get("n") or 0),
                "tracked_competitors": int(tracked.get("n") or 0),
                "competitors_cheaper": int(cheaper.get("n") or 0),
                "applied": counts.get("applied", 0) + counts.get("applied_floor", 0),
                "proposed": counts.get("proposed", 0),
                "blocked_floor": counts.get("blocked_floor", 0),
                "failed": counts.get("failed", 0),
            },
            "counts": counts,
        }
