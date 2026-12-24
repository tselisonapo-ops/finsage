# BackEnd/Services/commerce/

FinSage Commerce backend package — a dedicated Commerce service layer
inside the existing Flask application.

Modules
-------
- `commerce_access.py`          Authorization layer: `require_commerce_access`,
                                `require_commerce_permission`, retail-only gate,
                                Commerce role/permission resolution.
- `commerce_schema.py`          Idempotent company-schema DDL for the Commerce
                                overlay tables (commerce_*). NEVER duplicates the
                                existing inventory tables — Commerce reads
                                `{schema}.inventory_items` / `inventory_layers`
                                / `inventory_tx` directly.
- `commerce_inventory_service.py`  CommerceInventoryService — the new service
                                class for inventory flows. Reads stock from the
                                EXISTING inventory tables and writes Commerce
                                reservations + stock adjustments (through
                                `inventory_tx`, source='commerce').
- `commerce_service.py`         CommerceService — dashboard, orders, catalogue,
                                channels, settlements, analytics queries.
- `commerce_routes.py`          Flask blueprint: /api/companies/<int:company_id>/commerce/...

Registration (one line in api_server.py, next to the other blueprints):

    from BackEnd.Services.commerce.commerce_routes import commerce_bp
    app.register_blueprint(commerce_bp)
