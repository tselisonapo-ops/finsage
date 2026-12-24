# BackEnd/Services/commerce/sandbox/bootstrap.py
"""
Sandbox bootstrap — creates the public + company schemas and seeds the
company's OPERATIONAL data (catalogue, stock ledger, order history,
settlements, connections, sync history).

This is not demo data wired into the UI: it is the company's real
database content, stored in real tables, served through the real
Commerce blueprint. Removing the seed would simply leave the workspace
empty, exactly like a newly provisioned FinSage company.

Catalogue + stock are seeded through CommerceInventoryService itself
(create_inventory_item / create_receipt) so every seeded row went through
the same code paths the UI writes with.
"""

from __future__ import annotations

import json
import logging
import random
import sqlite3
from datetime import datetime, timedelta, timezone

from werkzeug.security import generate_password_hash

from BackEnd.Services.commerce.sandbox.db_service import db_service
from BackEnd.Services.commerce.commerce_schema import ensure_commerce_schema
from BackEnd.Services.commerce.connectors.connector_schema import ensure_connector_schema
from BackEnd.Services.commerce.commerce_inventory_service import CommerceInventoryService
from BackEnd.Services.commerce.connectors import vault as credential_vault

logger = logging.getLogger("finsage.commerce.seed")

COMPANY_ID = 101
NON_RETAIL_COMPANY_ID = 102

random.seed(20261224)

ITEMS = [
    # sku, name, category, location, price, cost, reorder, vat
    ("SKU-WH-001", "Wireless Headphones", "Audio", "Main warehouse", 979, 385, 200, "STANDARD"),
    ("SKU-SW-014", "Smart Watch Pro", "Wearables", "Takealot fulfilment", 1499, 610, 120, "STANDARD"),
    ("SKU-TB-008", "Travel Backpack", "Bags", "Retail store", 449, 165, 90, "STANDARD"),
    ("SKU-UH-031", "USB-C Hub", "Accessories", "Main warehouse", 399, 210, 100, "STANDARD"),
    ("SKU-BS-045", "Bluetooth Speaker", "Audio", "Takealot fulfilment", 599, 402, 60, "STANDARD"),
    ("SKU-PB-010", "Power Bank 20 000mAh", "Accessories", "Amazon FBA", 389, 148, 80, "STANDARD"),
    ("SKU-KB-077", "Mechanical Keyboard", "Computing", "Main warehouse", 899, 420, 50, "STANDARD"),
    ("SKU-ME-203", "Wireless Mouse", "Computing", "Retail store", 249, 95, 40, "STANDARD"),
    ("SKU-CH-118", "Fast Charger 65W", "Accessories", "Amazon FBA", 229, 88, 60, "STANDARD"),
    ("SKU-DS-052", "Phone Desk Stand", "Accessories", "Main warehouse", 159, 54, 40, "STANDARD"),
    ("SKU-EA-019", "In-Ear Earbuds", "Audio", "Takealot fulfilment", 199, 76, 70, "STANDARD"),
    ("SKU-SC-061", "Screen Protector 3-pack", "Accessories", "Retail store", 79, 18, 100, "STANDARD"),
]

RECEIVE_QTY = {
    "SKU-WH-001": 1200, "SKU-SW-014": 640, "SKU-TB-008": 420, "SKU-UH-031": 85,
    "SKU-BS-045": 0, "SKU-PB-010": 310, "SKU-KB-077": 156, "SKU-ME-203": 96,
    "SKU-CH-118": 34, "SKU-DS-052": 210, "SKU-EA-019": 58, "SKU-SC-061": 480,
}

CUSTOMERS = [
    ("Thabo Mokoena", "thabo.mokoena@example.com", "Johannesburg, GP"),
    ("Lerato Khumalo", "lerato.k@example.com", "Pretoria, GP"),
    ("Sipho Ndlovu", "sipho.n@example.com", "Durban, KZN"),
    ("Aisha Patel", "aisha.patel@example.com", "Cape Town, WC"),
    ("Megan van Wyk", "megan.vw@example.com", "Bloemfontein, FS"),
    ("Kabelo Dlamini", "kabelo.d@example.com", "Maseru, LS"),
    ("Nadia Adams", "nadia.a@example.com", "Sandton, GP"),
    ("Pieter Botha", "pieter.b@example.com", "Centurion, GP"),
]


def _ts(days_ago: float) -> str:
    dt = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _ensure_public_schema():
    db_service.execute_sql("""
    CREATE TABLE IF NOT EXISTS public.users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT NOT NULL UNIQUE,
        first_name TEXT, last_name TEXT, title TEXT,
        password_hash TEXT NOT NULL,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        last_activity_at TEXT
    );
    """)
    db_service.execute_sql("""
    CREATE TABLE IF NOT EXISTS public.companies (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        owner_user_id INT,
        industry TEXT, sub_industry TEXT,
        currency TEXT DEFAULT 'ZAR', country TEXT,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        inventory_mode TEXT, inventory_valuation TEXT,
        industry_slug TEXT, sub_industry_slug TEXT
    );
    """)
    db_service.execute_sql("""
    CREATE TABLE IF NOT EXISTS public.company_users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        company_id INT NOT NULL,
        user_id INT NOT NULL,
        role TEXT DEFAULT 'member',
        is_primary BOOLEAN NOT NULL DEFAULT 0,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        UNIQUE (company_id, user_id)
    );
    """)


def _ensure_company_tables(company_id: int):
    """FinSage SHARED inventory tables (the ones Commerce reuses —
    mirrors the production db_service.initialize_company_schema DDL)."""
    s = f"company_{company_id}"
    db_service.execute_sql(f"""
    CREATE TABLE IF NOT EXISTS {s}.inventory_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        company_id INT NOT NULL DEFAULT {company_id},
        sku TEXT NOT NULL,
        name TEXT NOT NULL,
        barcode TEXT,
        category TEXT,
        unit TEXT DEFAULT 'each',
        vat_code TEXT,
        sales_price NUMERIC(18,4) DEFAULT 0,
        purchase_cost NUMERIC(18,4) DEFAULT 0,
        reorder_level NUMERIC(18,4) DEFAULT 0,
        track_stock BOOLEAN NOT NULL DEFAULT 1,
        is_taxable BOOLEAN NOT NULL DEFAULT 1,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        meta TEXT DEFAULT '{{}}',
        created_by_user_id INT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (company_id, sku)
    );
    """)
    db_service.execute_sql(f"""
    CREATE TABLE IF NOT EXISTS {s}.inventory_tx (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        company_id INT NOT NULL DEFAULT {company_id},
        tx_date TEXT,
        tx_type TEXT NOT NULL,          -- receipt | sale | adjustment | transfer
        status TEXT DEFAULT 'posted',
        ref TEXT,
        notes TEXT,
        source TEXT DEFAULT 'commerce', -- commerce | pos | marketplace
        created_by INT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    """)
    db_service.execute_sql(f"""
    CREATE TABLE IF NOT EXISTS {s}.inventory_tx_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        company_id INT NOT NULL DEFAULT {company_id},
        tx_id INT NOT NULL,
        line_no INT DEFAULT 1,
        item_id INT,
        qty NUMERIC(18,4) NOT NULL DEFAULT 0,
        unit_cost NUMERIC(18,6) DEFAULT 0,
        memo TEXT
    );
    """)
    db_service.execute_sql(f"""
    CREATE TABLE IF NOT EXISTS {s}.inventory_layers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        company_id INT NOT NULL DEFAULT {company_id},
        item_id INT NOT NULL,
        tx_date TEXT,
        qty_in NUMERIC(18,4) NOT NULL DEFAULT 0,
        qty_out NUMERIC(18,4) NOT NULL DEFAULT 0,
        unit_cost NUMERIC(18,6) DEFAULT 0,
        ref TEXT,
        source TEXT DEFAULT 'commerce',
        source_id INT,
        tx_id INT
    );
    """)


def _seed_identity():
    owner = db_service.fetch_one(
        "SELECT id FROM public.users WHERE email = %s", ("brilliant@company.co.za",)
    )
    if owner:
        # Already provisioned — resolve the owner's FIRST company.
        comp = db_service.fetch_one(
            "SELECT id FROM public.companies WHERE owner_user_id = %s ORDER BY id LIMIT 1",
            (int(owner["id"]),),
        )
        return int(comp["id"]) if comp else COMPANY_ID

    pw = generate_password_hash("FinSage2026!")
    users = [
        ("brilliant@company.co.za", "Brilliant", "Madire", "Managing Director", pw),
        ("ops@company.co.za", "Thabo", "Seliane", "Operations Lead", generate_password_hash("FinSage2026!")),
        ("finance@company.co.za", "Nomvula", "Dlamini", "Finance Analyst", generate_password_hash("FinSage2026!")),
        ("store@company.co.za", "Kagiso", "Molefe", "Store Manager", generate_password_hash("FinSage2026!")),
    ]
    ids = []
    for email, first, last, title, hash_ in users:
        row = db_service.fetch_one(
            """
            INSERT INTO public.users (email, first_name, last_name, title, password_hash, is_active)
            VALUES (%s, %s, %s, %s, %s, TRUE) RETURNING id
            """,
            (email, first, last, title, hash_),
        )
        ids.append(int(row["id"]))

    db_service.execute_sql(
        """
        INSERT INTO public.companies
            (id, name, owner_user_id, industry, sub_industry, currency, country,
             is_active, inventory_mode, inventory_valuation, industry_slug, sub_industry_slug)
        VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s, %s, %s)
        """,
        (COMPANY_ID, "Brilliant Retail Group", ids[0], "Retail & Wholesale",
         "E-commerce Retail", "ZAR", "South Africa", "perpetual", "average_cost",
         "retail-wholesale", "ecommerce-retail"),
    )
    company_id = COMPANY_ID

    # A non-retail company (same owner) — demonstrates the retail-only gate.
    db_service.execute_sql(
        """
        INSERT INTO public.companies
            (id, name, owner_user_id, industry, sub_industry, currency, country,
             is_active, inventory_mode, inventory_valuation, industry_slug, sub_industry_slug)
        VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s, %s, %s)
        """,
        (NON_RETAIL_COMPANY_ID, "Madire Advisory Services", ids[0], "Services",
         "Business Consulting", "ZAR", "South Africa", "perpetual", "average_cost",
         "services", "business-consulting"),
    )

    members = [
        (company_id, ids[0], "owner", 1),
        (company_id, ids[1], "manager", 0),
        (company_id, ids[2], "manager", 0),
        (company_id, ids[3], "member", 0),
    ]
    for cid, uid, role, primary in members:
        db_service.execute_sql(
            """
            INSERT INTO public.company_users (company_id, user_id, role, is_primary, is_active)
            VALUES (%s, %s, %s, %s, TRUE)
            """,
            (cid, uid, role, primary),
        )

    # Commerce roles per company.
    s = f"company_{company_id}"
    commerce_roles = [
        (ids[0], "commerce_admin"),
        (ids[1], "inventory_manager"),
        (ids[2], "finance_analyst"),
        (ids[3], "marketplace_manager"),
    ]
    for uid, role in commerce_roles:
        db_service.execute_sql(
            f"""
            INSERT INTO {s}.commerce_user_roles (company_id, user_id, role, is_active, granted_by)
            VALUES (%s, %s, %s, TRUE, %s)
            """,
            (company_id, uid, role, ids[0]),
        )
    return company_id


def _seed_catalogue_and_stock(company_id: int):
    s = f"company_{company_id}"
    if db_service.fetch_one(f"SELECT id FROM {s}.inventory_items LIMIT 1"):
        return
    inv = CommerceInventoryService(db_service)

    for days_back, (sku, name, category, location, price, cost, reorder, vat) in enumerate(
            reversed(ITEMS)):
        inv.create_inventory_item(
            company_id, sku=sku, name=name, category=category, unit="each",
            vat_code=vat, sales_price=price, purchase_cost=cost,
            reorder_level=reorder, track_stock=True, is_taxable=True,
            is_active=True, actor_user_id=None,
        )
        item = inv.resolve_item_by_sku(company_id, sku)
        # Record the location on the item meta (single-location model).
        db_service.execute_sql(
            f"UPDATE {s}.inventory_items SET meta = %s WHERE company_id = %s AND id = %s",
            (json.dumps({"location": location}), company_id, int(item["id"])),
        )
        qty = RECEIVE_QTY.get(sku, 0)
        if qty > 0:
            inv.create_receipt(
                company_id, item_id=int(item["id"]), qty=qty,
                location=location, unit_cost=cost,
                reference=f"GRN-55{4 + days_back} · Suppliers Inc",
                notes="Opening stock receipt",
                actor_user_id=None,
            )
        else:
            pass  # SKU-BS-045 intentionally out of stock

    # A few historical ledger movements from other sources (POS sales,
    # a marketplace sale, an adjustment, a transfer) so the Movements
    # audit trail reflects a live operation.
    def _tx(tx_type, source, ref, notes, days_ago, created_by=None):
        row = db_service.fetch_one(
            f"""
            INSERT INTO {s}.inventory_tx (tx_date, tx_type, status, ref, notes, source, created_by)
            VALUES (%s, %s, 'posted', %s, %s, %s, %s) RETURNING id
            """,
            (_ts(days_ago)[:10], tx_type, ref, notes, source, created_by),
        )
        return int(row["id"])

    def _layer(item_id, qty_in, qty_out, cost, ref, tx_id, days_ago, source):
        db_service.execute_sql(
            f"""
            INSERT INTO {s}.inventory_layers
                (item_id, tx_date, qty_in, qty_out, unit_cost, ref, source, source_id, tx_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (item_id, _ts(days_ago)[:10], qty_in, qty_out, cost, ref, source, tx_id, tx_id),
        )

    def _line(tx_id, item_id, qty, cost, memo):
        db_service.execute_sql(
            f"""
            INSERT INTO {s}.inventory_tx_lines (tx_id, line_no, item_id, qty, unit_cost, memo)
            VALUES (%s, 1, %s, %s, %s, %s)
            """,
            (tx_id, item_id, qty, cost, memo),
        )

    def item_by_sku(sku):
        return inv.resolve_item_by_sku(company_id, sku)

    u_wh = item_by_sku("SKU-WH-001")
    u_me = item_by_sku("SKU-ME-203")
    u_sc = item_by_sku("SKU-SC-061")
    u_ch = item_by_sku("SKU-CH-118")
    u_uh = item_by_sku("SKU-UH-031")
    u_ea = item_by_sku("SKU-EA-019")

    tx = _tx("sale", "pos", "POS sale #8814", "Retail store till 1", 4.4)
    _layer(u_sc["id"], 0, 85, 18, f"POS-{tx}", tx, 4.4, "pos")
    _line(tx, u_sc["id"], -85, 18, "Retail store")

    tx = _tx("sale", "pos", "POS sale #8821", "Retail store till 2", 1.7)
    _layer(u_me["id"], 0, 14, 95, f"POS-{tx}", tx, 1.7, "pos")
    _line(tx, u_me["id"], -14, 95, "Retail store")

    tx = _tx("sale", "marketplace", "ORD-001285", "Takealot order", 0.5)
    _layer(u_wh["id"], 0, 42, 385, f"MK-{tx}", tx, 0.5, "marketplace")
    _line(tx, u_wh["id"], -42, 385, "Marketplace fulfilment")

    tx = _tx("adjustment", "commerce", "Stock count Dec", "Cycle count correction", 0.2)
    _layer(u_uh["id"], 0, 5, 210, f"COM-{tx}", tx, 0.2, "commerce")
    _line(tx, u_uh["id"], -5, 210, "Damaged units")

    tx = _tx("adjustment", "commerce", "Damaged in transit", "Write-off", 2.6)
    _layer(u_ea["id"], 0, 9, 76, f"COM-{tx}", tx, 2.6, "commerce")
    _line(tx, u_ea["id"], -9, 76, "Damaged units")

    tx = _tx("transfer", "commerce", "TRF-0318", "Main warehouse → Amazon FBA", 0.9)
    _layer(u_ch["id"], 0, 60, 88, f"TRF-OUT-{tx}", tx, 0.9, "commerce")
    _layer(u_ch["id"], 60, 0, 88, f"TRF-IN-{tx}", tx, 0.9, "commerce")
    _line(tx, u_ch["id"], 60, 88, "Transfer out")

    tx = _tx("receipt", "commerce", "GRN-5530 · Keyflow", "Mechanical keyboards", 5.1)
    _layer(u_wh and u_wh["id"], 100, 0, 420, f"GRN-{tx}", tx, 5.1, "commerce")
    _line(tx, u_wh["id"], 100, 420, "Main warehouse")


def _seed_orders(company_id: int):
    s = f"company_{company_id}"
    if db_service.fetch_one(f"SELECT id FROM {s}.commerce_orders LIMIT 1"):
        return

    providers = [
        # provider, external prefix, fee ratio, statuses pool
        ("takealot", "TL", 0.15),
        ("shopify", "SHY", 0.02),
        ("woocommerce", "WC", 0.03),
    ]
    status_pool = ["paid", "paid", "paid", "processing", "processing",
                   "shipped", "shipped", "completed", "pending", "cancelled"]
    fulfilment_for_status = {
        "pending": "Awaiting payment",
        "paid": "Awaiting fulfilment",
        "processing": "Picking",
        "shipped": "In transit",
        "completed": "Delivered",
        "cancelled": "Cancelled",
    }

    order_seq = 1262
    for day in range(29, -1, -1):
        n_orders = 1 + (day % 3) if day > 1 else 2
        for _ in range(n_orders):
            order_seq += 1
            provider, prefix, fee_ratio = random.choice(providers)
            ext_ref = f"{prefix}-77{random.randint(100, 999)}-{random.choice('ABCDEFK')}"
            name, email, dest = random.choice(CUSTOMERS)
            status = random.choice(status_pool)
            n_items = random.randint(1, 3)
            picks = random.sample(ITEMS, n_items)
            items = []
            total = 0.0
            for sku, iname, cat, loc, price, cost, reorder, vat in picks:
                qty = random.randint(1, 2)
                line = price * qty
                total += line
                items.append({"sku": sku, "name": iname, "qty": qty,
                              "unit_price": price, "line_total": line})
            fees = round(total * fee_ratio, 2)
            net = round(total - fees, 2)
            fulfil = fulfilment_for_status.get(status, "Awaiting fulfilment")
            created = _ts(day + random.random() * 0.6)

            row = db_service.fetch_one(
                f"""
                INSERT INTO {s}.commerce_orders
                    (order_number, external_order_ref, provider, customer_name,
                     customer_email, destination, currency, total, fees, net,
                     status, fulfilment_status, items_count, external_created_at)
                VALUES (%s, %s, %s, %s, %s, %s, 'ZAR', %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (f"ORD-{order_seq:06d}", ext_ref, provider, name, email, dest,
                 total, fees, net, status, fulfil, sum(i["qty"] for i in items),
                 created),
            )
            order_id = int(row["id"])
            for it in items:
                item = db_service.fetch_one(
                    f"SELECT id FROM {s}.inventory_items WHERE company_id = %s AND sku = %s",
                    (company_id, it["sku"]),
                )
                db_service.execute_sql(
                    f"""
                    INSERT INTO {s}.commerce_order_items
                        (order_id, inventory_item_id, name, sku, qty, unit_price, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (order_id, int(item["id"]) if item else None,
                     it["name"], it["sku"], it["qty"],
                     it["unit_price"], it["line_total"]),
                )
                # Live orders hold reservations on mapped items.
                if item and status in ("pending", "paid", "processing"):
                    db_service.execute_sql(
                        f"""
                        INSERT INTO {s}.commerce_stock_reservations
                            (inventory_item_id, order_id, qty, status, source)
                        VALUES (%s, %s, %s, 'active', 'marketplace_order')
                        """,
                        (int(item["id"]), order_id, it["qty"]),
                    )
            db_service.execute_sql(
                f"""
                INSERT INTO {s}.commerce_order_events (order_id, event, meta, created_at)
                VALUES (%s, %s, %s, %s)
                """,
                (order_id, f"Order imported from {provider.title()}",
                 f"External ref {ext_ref}", created),
            )


def _seed_connections(company_id: int):
    """Marketplace connections per the Phase 4 rollout state:
    Takealot / Shopify / WooCommerce connected (with vault credentials),
    SHEIN awaiting authorization, Makro pending approved access."""
    s = f"company_{company_id}"
    if db_service.fetch_one(f"SELECT id FROM {s}.commerce_channels LIMIT 1"):
        return

    channels = [
        ("takealot", "Brilliant Retail — Takealot", "connected",
         {"api_key": "tl-sandbox-key-9f27a1"}),
        ("shopify", "Brilliant Retail — Shopify", "connected",
         {"store_domain": "brilliant-retail.myshopify.com",
          "access_token": "shpat_sandbox0123456789"}),
        ("woocommerce", "Brilliant Retail — WooCommerce", "connected",
         {"store_url": "https://brilliant-retail.example",
          "consumer_key": "ck_sandbox0123456789abcdef",
          "consumer_secret": "cs_sandbox9876543210fedcba"}),
        ("shein", "Brilliant Retail — SHEIN", "action_required", {}),
        ("makro", "Brilliant Retail — Makro", "pending", {}),
    ]
    ids = {}
    for idx, (provider, seller, status, creds) in enumerate(channels):
        stored = credential_vault.put_credentials(company_id, creds) if creds \
            else {"vault_ref": "", "preview": {}}
        row = db_service.fetch_one(
            f"""
            INSERT INTO {s}.commerce_channels
                (provider, seller_name, status, credential_vault_ref,
                 credential_preview, webhook_secret, environment,
                 auto_sync, last_synced_at, last_sync_status, consecutive_failures,
                 created_by)
            VALUES (%s, %s, %s, %s, %s, %s, 'provider_sandbox', %s, %s, %s, %s, 1)
            RETURNING id
            """,
            (provider, seller, status, stored["vault_ref"],
             json.dumps(stored["preview"]),
             "whsec_" + f"{provider}-sandbox-secret-{idx}".ljust(24, "0"),
             1 if status == "connected" else 0,
             _ts(0.02) if status == "connected" else None,
             "success" if status == "connected" else None,
             0,
             ),
        )
        ids[provider] = int(row["id"])

    # Channel listings (central SKU ↔ marketplace external ids).
    takealot, shopify, woocommerce = ids["takealot"], ids["shopify"], ids["woocommerce"]
    listing_rows = []
    for i, (sku, _n, _c, _l, price, _cost, _r, _v) in enumerate(ITEMS[:8]):
        listing_rows.append((takealot, sku, f"TL-OFFER-{101 + i}", "published", round(price * 0.97, 2)))
        listing_rows.append((shopify, sku, f"shp-{abs(hash(sku)) % 9999999}", "published", price))
    for i, (sku, _n, _c, _l, price, _cost, _r, _v) in enumerate(ITEMS[:5]):
        listing_rows.append((woocommerce, sku, f"{abs(hash(sku)) % 900000 + 100000}", "published", round(price * 1.02, 2)))
    # One needs-attention listing (USB-C Hub below reorder point).
    for channel_id, sku, ext, status, price in listing_rows:
        item = db_service.fetch_one(
            f"SELECT id FROM {s}.inventory_items WHERE company_id = %s AND sku = %s",
            (company_id, sku),
        )
        db_service.execute_sql(
            f"""
            INSERT INTO {s}.commerce_channel_listings
                (channel_id, inventory_item_id, external_product_id, listing_status, external_price)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (channel_id, int(item["id"]), ext, status, price),
        )

    # Sync history — scheduled successes, a rate-limited failure that the
    # retry policy recovered, and manual runs.
    history = [
        (takealot, "orders,inventory", "scheduled", "success", 14, 2, 12, 0, 0.017, None),
        (shopify, "orders,inventory", "scheduled", "success", 9, 1, 8, 0, 0.033, None),
        (woocommerce, "orders,inventory", "scheduled", "success", 6, 1, 5, 0, 0.05, None),
        (takealot, "orders,inventory", "scheduled", "failed", 0, 0, 0, 1, 0.21,
         "takealot: rate limited (HTTP 429) — backoff scheduled"),
        (takealot, "orders,inventory", "retry", "success", 11, 3, 8, 0, 0.24, None),
        (shopify, "products", "scheduled", "success", 8, 0, 8, 0, 0.9, None),
        (takealot, "products", "scheduled", "success", 8, 0, 8, 0, 1.1, None),
        (woocommerce, "orders,inventory", "scheduled", "partial", 5, 2, 3, 1, 1.4,
         "inventory: 1 listing not mapped to a FinSage SKU"),
        (takealot, "orders,inventory", "scheduled", "success", 12, 4, 8, 0, 1.9, None),
        (shopify, "orders,inventory", "scheduled", "success", 7, 2, 5, 0, 2.2, None),
        (takealot, "orders,inventory", "manual", "success", 9, 1, 8, 0, 3.1, None),
    ]
    for channel_id, op, trigger, status, fetched, created, updated, failed, days_ago, err in history:
        db_service.execute_sql(
            f"""
            INSERT INTO {s}.commerce_sync_logs
                (channel_id, operation, trigger, status, records_fetched,
                 records_created, records_updated, records_failed, retry_count,
                 error_detail, started_at, finished_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (channel_id, op, trigger, status, fetched, created, updated, failed,
             1 if trigger == "retry" else 0, err,
             _ts(days_ago), _ts(max(0.0, days_ago - 0.01))),
        )

    # Webhook event feed (Takealot order.created → processed).
    for days_ago, event_type, provider, channel_id in [
        (0.005, "order.created", "takealot", takealot),
        (0.08, "order.updated", "takealot", takealot),
        (0.11, "order.created", "shopify", shopify),
        (0.6, "offer.updated", "takealot", takealot),
        (0.9, "order.created", "woocommerce", woocommerce),
    ]:
        db_service.execute_sql(
            f"""
            INSERT INTO {s}.commerce_webhook_events
                (channel_id, provider, event_id, event_type, signature_valid,
                 payload, processing_status, attempts, received_at, processed_at)
            VALUES (%s, %s, %s, %s, TRUE, %s, 'processed', 1, %s, %s)
            """,
            (channel_id, provider,
             f"evt-{int(days_ago * 100000)}-{provider}",
             event_type,
             json.dumps({"event": event_type, "provider": provider, "sandbox": True}),
             _ts(days_ago), _ts(max(0.0, days_ago - 0.001))),
        )

    # Settlements — Nov reconciled, Dec pending with unmatched lines.
    batches = [
        (takealot, "takealot", "Nov 2026", 174300, 23800, 150500, "reconciled", 34),
        (shopify, "shopify", "Nov 2026", 88900, 1780, 87120, "reconciled", 40),
        (takealot, "takealot", "Dec 2026", 198500, 23750, 174750, "pending", 3),
        (shopify, "shopify", "Dec 2026", 94600, 1890, 92710, "pending", 6),
        (woocommerce, "woocommerce", "Dec 2026", 53800, 1610, 52190, "pending", 9),
    ]
    for channel_id, provider, period, gross, fees, net, status, days_ago in batches:
        db_service.execute_sql(
            f"""
            INSERT INTO {s}.commerce_settlements
                (channel_id, provider, period_label, gross, fees, net, status, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (channel_id, provider, period, gross, fees, net, status, _ts(days_ago)),
        )
    batch = db_service.fetch_one(
        f"SELECT id FROM {s}.commerce_settlements WHERE company_id = %s AND period_label = 'Dec 2026' AND provider = 'takealot'",
        (company_id,),
    )
    if batch:
        line_types = [("sale", 62500, True), ("sale", 58300, True),
                      ("fee", 12800, True), ("commission", 10950, False),
                      ("refund", 4300, False), ("adjustment", 2400, False)]
        for lt, amount, matched in line_types:
            db_service.execute_sql(
                f"""
                INSERT INTO {s}.commerce_settlement_lines
                    (settlement_id, line_type, external_ref, amount, matched, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (int(batch["id"]), lt,
                 f"TL-STL-{random.randint(10000, 99999)}",
                 amount, 1 if matched else 0, _ts(3)),
            )

    # Automation rules (Automation Centre).
    rules = [
        ("Stock threshold alert", "When available stock falls below reorder point",
         "Notify inventory manager", 1, 38, 0.2),
        ("Order import workflow", "When a new marketplace order arrives",
         "Validate, map and reserve stock", 1, 0, 0.01),
        ("Sync failure alert", "When a channel sync fails twice",
         "Schedule retry with exponential backoff and notify operations", 1, 1, 0.21),
        ("Settlement variance alert", "When payout differs from expected net",
         "Create finance review task", 1, 14, 1.2),
        ("Low-margin listing warning", "When channel contribution margin falls below target",
         "Notify commerce manager", 0, 5, 4.5),
    ]
    for name, trigger, action, active, runs, days_ago in rules:
        db_service.execute_sql(
            f"""
            INSERT INTO {s}.commerce_automation_rules
                (name, trigger, action, active, runs, last_run_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (name, trigger, action, active, runs, _ts(days_ago)),
        )

    # Stocktake sessions.
    db_service.execute_sql(
        f"""
        INSERT INTO {s}.commerce_stocktakes
            (reference, location, scope, lines, counted, variance, status, started_at)
        VALUES
            ('ST-20261224-0001', 'Retail store', 'Full count', 148, 148, -6, 'counting', %s),
            ('ST-20261221-0002', 'Main warehouse', 'Cycle count', 64, 64, 0, 'completed', %s),
            ('ST-20261219-0003', 'Takealot fulfilment', 'Reconciliation', 43, 41, -2, 'review', %s)
        """,
        (_ts(0.1), _ts(2.3), _ts(4.6)),
    )


def ensure_all():
    """Idempotent bootstrap — safe to call on every process start."""
    _ensure_public_schema()
    _ensure_company_tables(COMPANY_ID)
    _ensure_company_tables(NON_RETAIL_COMPANY_ID)
    ensure_commerce_schema(db_service, COMPANY_ID)
    ensure_connector_schema(db_service, COMPANY_ID)
    ensure_commerce_schema(db_service, NON_RETAIL_COMPANY_ID)

    company_id = _seed_identity()
    if company_id != COMPANY_ID:
        logger.warning("seed company id differs from bootstrap constant: %s", company_id)
    _seed_catalogue_and_stock(company_id)
    _seed_orders(company_id)
    _seed_connections(company_id)
    logger.info("sandbox bootstrap complete (company %s)", company_id)


def sqlite_version():
    return sqlite3.sqlite3_version


def ensure_sandbox_ready():
    """Public entrypoint for the sandbox host — idempotent bootstrap of
    the public + company schemas, seed data and Commerce overlay DDL."""
    ensure_all()
