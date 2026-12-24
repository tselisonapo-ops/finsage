# BackEnd/Services/commerce/

FinSage Commerce backend package — a dedicated Commerce service layer
inside the existing Flask application.

Modules
-------
- `commerce_access.py`          Authorization layer: `require_commerce_access`,
                                `require_commerce_permission`, retail-only gate,
                                Commerce role/permission resolution.

                                Company resolution policy (v2): the middleware
                                first authenticates the FinSage user
                                (require_auth), then resolves the company a
                                request operates on. The URL company id is
                                honoured when it exists and is active; when it
                                does not, the middleware falls back to the
                                user's OWN active membership
                                (`public.company_users ⋈ public.companies`,
                                both is_active) — preference: token company →
                                primary membership → retail-qualified → lowest
                                id. Handlers receive the RESOLVED company id,
                                and the /access descriptor reports
                                `resolved_from` + `user_companies` so the
                                frontend can heal a stale company context. A
                                user with no active memberships still gets 403
                                `commerce_company_inactive`.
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

Phase 5 addition — commerce_operations_* (Complete commerce operations)
-----------------------------------------------------------------------
- `commerce_operations_schema.py`   Company-schema DDL: fulfilment runs,
    fulfilment lines, returns (RMA), return lines, refunds, price rules.
- `commerce_operations_service.py`  CommerceOperationsService — fulfilment
    pipeline (create → pick → pack → dispatch → complete; dispatch posts
    stock through inventory_tx source='commerce' and consumes
    reservations), RMA lifecycle (requested → approved/rejected →
    receiving → received → refunded; resellable receipts restock),
    capped refunds, pricing rules + effective-price overlay.
- `commerce_operations_routes.py`   Blueprint /api/companies/<cid>/commerce/
    fulfilment/*, returns/*, pricing/* — register next to commerce_bp.

Register in api_server.py:

    from BackEnd.Services.commerce.commerce_operations_routes import commerce_operations_bp
    app.register_blueprint(commerce_operations_bp)   # Phase 5 operations engine

Phase 5b — sandbox runtime package (commerce/sandbox/)
------------------------------------------------------
The canonical FinSage files at BackEnd/Services/ (db_service.py,
auth_middleware.py) are the PRODUCTION modules — never modified, never
executed in the sandbox. Everything the sandbox needs to run the
UNMODIFIED Commerce blueprint lives in `commerce/sandbox/` (deliberately
renamed so no file here collides with a production Services file):

- `sandbox/sqlite_adapter.py`    SQLite adapter with the production
    surface (execute_sql / fetch_one / fetch_all); PostgreSQL constructs
    translated on the fly; schemas → attached SQLite files. Lazy
    singleton — importing it opens no SQLite file (safe to keep installed
    on a production server, where nothing ever uses it).
- `sandbox/commerce_auth_middleware.py`  sandbox require_auth + _corsify —
    the Commerce backend composes these through its own decorator
    (commerce_access.require_commerce_access); on production the REAL
    auth_middleware (which already exposes _corsify + require_auth) is
    used directly and this shim is never imported.
- `sandbox/commerce_auth_service.py`     Commerce app user auth:
    JWT issue/decode + login_user / refresh_session /
    clear_refresh_cookie. Imports the CANONICAL db_service, so it runs
    against PostgreSQL on the VPS and against the adapter in the sandbox.
- `sandbox/commerce_auth_routes.py`      Blueprint with the Commerce app's
    dedicated auth endpoints (POST /api/auth/login, /api/auth/refresh,
    /api/auth/logout). The sandbox host registers it; a production
    api_server that carries the routes inline just imports the functions
    from commerce_auth_service.py and skips this blueprint.
- `sandbox/sandbox_bootstrap.py`         re-export of the canonical
    bootstrap module (ensure_sandbox_ready).
- `sandbox/__init__.py`          install() — points the canonical import
    paths (BackEnd.Services.db_service / auth_middleware / auth_service)
    at these implementations before any Commerce import. Submodules load
    INSIDE install() in a safe order; importing the package alone loads
    nothing.

api_server.py does NOTHING beyond wiring: install() + blueprint
registration + static hosting. On a production FinSage server,
install() is never called and the blueprint runs against PostgreSQL.
