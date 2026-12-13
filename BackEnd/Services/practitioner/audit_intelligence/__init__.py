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
"""
