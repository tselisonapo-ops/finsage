"""FinSage AI Audit Intelligence.

An extension of the existing Practitioner Suite (NOT a separate application).
Analyses client accounting records, identifies potential risks of material
misstatement, performs automated analytical procedures and feeds reviewed
findings into the existing Audit Assurance Report (AAR) workflow.

Sub-modules:
    schema.py            — idempotent per-firm DDL (audit_ai_* tables)
    data_service.py      — ALL SQL for the audit_ai_* tables (ai_data singleton)
    permissions.py       — audit-team read-only enforcement helpers
    accounting_data.py   — Mode A unified read-only accounting data access
    ingestion.py         — Mode B external document ingestion + parsers
    snapshot_service.py  — data snapshots, comparison and change detection
    analytics/           — deterministic analytical test library (pure Python)
    risk_engine.py       — transparent risk scoring, assertion mapping, ISA refs
    ai_explanations.py   — AI provider abstraction (rule-based default)
    routes_*.py          — Flask blueprints registered by api_server.py
    ingestion_extensions — OPTIONAL add-on layer: layout-aware header location,
                           merged-cell fill, structured schedule parsing, more
                           formats (activates itself below)

Activation of the ingestion extension layer happens HERE, at package import,
not only in document_lifecycle.register(): the extension used to depend on a
manual ``install()`` call that nothing in the boot sequence made, so every
upload kept being parsed by the stock parsers. Those treat the first row of a
worksheet as the header — a workbook whose first rows are cover/title text
(company name, engagement block) classifies every sheet as ``unknown``, the
trial balance / general ledger / draft statements never reach the snapshot, and
the analytical tests run on zeros. install() is idempotent and the original
parser result is always respected (the extension only upgrades results when it
finds MORE structure), so activating at import time is safe for boot and tests.
"""
try:
    from . import ingestion_extensions as _ingestion_extensions
    EXTENSION_REPORT = _ingestion_extensions.install()
except Exception as _exc:  # parsing must never block application boot
    EXTENSION_REPORT = {"error": str(_exc)}
