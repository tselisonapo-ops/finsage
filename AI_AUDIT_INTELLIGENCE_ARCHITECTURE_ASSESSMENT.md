# AI Audit Intelligence - Phase 0 Architecture Assessment

## 1. Existing system summary

FinSage is a Flask monolith with a PostgreSQL-backed, per-company tenant model.
The Practitioner Suite and accounting application already share the same backend
and database provisioning mechanism.

The implementation should extend the existing Practitioner Suite. It should not
create a separate audit application or duplicate the accounting, engagement,
evidence, risk, or reporting layers.

## 2. Tenant and company architecture

- Each company uses a PostgreSQL schema named `company_<company_id>`.
- Practitioner firms and client companies are represented in `public.companies`.
- A firm schema contains firm customer records and the engagement tables.
- `engagements.target_company_id` links an engagement to the client's company.
- `engagement_team` links users to engagements and records an engagement role.
- AAR records and `financial_reports` are stored in the firm/company schema,
  while entity-specific accounting reads resolve the target client schema.
- `db_service.py` is the central schema, provisioning, and data-access service.

The primary engagement relationship is:

```text
public.companies (firm)
  -> firm_schema.customers
  -> firm_schema.engagements.target_company_id
  -> public.companies (client)
  -> company_<client_id>.* accounting records

firm_schema.engagement_team
  -> firm_schema.engagements
  -> public.users
```

## 3. Existing Practitioner and engagement services

Relevant backend modules:

- `BackEnd/Services/practitioner/practitioner_engagements.py`
- `BackEnd/Services/practitioner/engagement_ops.py`
- `BackEnd/Services/practitioner/practitioner_risk_independence.py`
- `BackEnd/Services/practitioner/client_overview_bp.py`
- `BackEnd/Services/practitioner/engagement_working_papers_routes.py`
- `BackEnd/Services/practitioner/audit_assurance/*.py`
- `BackEnd/Services/practitioner/financial_reporting/*.py`
- `BackEnd/Services/db_service.py`
- `BackEnd/migrations/aar_schema.py`

Key engagement tables in the firm schema include:

- `engagements`
- `engagement_team`
- `engagement_service_policies`
- `engagement_reporting_items`
- `engagement_deliverables`
- `engagement_posting_activity`
- `engagement_monthly_close_tasks`
- `engagement_year_end_tasks`
- `engagement_signoff_steps`
- `engagement_acceptance`
- `engagement_working_papers`
- `engagement_escalations`
- `engagement_override_log`
- `risk_independence_assessments` and its related detail tables

## 4. Existing AAR data model

The existing AAR implementation already provides the core audit entities:

- `audit_plans`
- `audit_materiality`
- `audit_risk_register`
- `audit_procedures`
- `audit_evidence`
- `audit_findings`
- `audit_adjustments`
- `audit_conclusions`
- `audit_reports`
- `management_letters`
- `financial_reports`
- `report_signatures`
- `report_versions`
- `report_templates`

These tables are linked to `engagements(id)` and are exposed through the
AAR route blueprints registered in `api_server.py`.

AI findings should integrate with existing `audit_risk_register`,
`audit_procedures`, `audit_evidence`, `audit_findings`, and
`engagement_working_papers`; they should not introduce a parallel risk or
workpaper system.

## 5. Existing accounting data model

The target client schema already contains reusable accounting structures.
The main confirmed sources are:

| Area | Existing source |
|---|---|
| Chart of accounts | `coa` |
| Journals | `journal` |
| Journal line detail | `journal_lines` |
| General ledger / posting detail | `ledger` |
| Trial balance snapshot | `trial_balance` |
| Customers | `customers` |
| Vendors | `vendors` |
| Sales invoices | `invoices` |
| Purchase bills | `bills` |
| Inventory locations and transactions | `inventory_locations`, `inventory_transactions` |
| Bank transactions | bank data services and tenant tables |
| Fixed assets | existing tenant asset and PPE structures |

`db_service.get_trial_balance()` and
`db_service.get_trial_balance_as_of()` are the canonical trial-balance
implementations. They derive balances from `ledger` and join `coa` rather than
querying a separate trial-balance-style presentation table.

## 6. Existing authentication and delegation model

The backend has:

- JWT authentication through `require_auth`.
- Native company membership checks.
- Delegated company-access tokens with `source_company_id`,
  `target_company_id`, `engagement_id`, and `access_scope`.
- Engagement validation in `engagement_team`.
- The AAR `_require_engagement_access()` helper.
- Per-role permission structures in `company_context.py`.
- Audit trail and the existing `audit_trail` table.

The delegated-access layer is the correct foundation for integrated-client
audit access. AI routes must resolve and validate both the firm and target
company and must remain engagement-scoped.

## 7. Confirmed reuse points

Phase 1 should reuse the following existing components:

1. `engagements` for firm-to-client engagement identity.
2. `engagement_team` for engagement membership.
3. Delegated workspace JWT/context construction.
4. Existing role normalization in `company_context.py`.
5. `require_auth` and the AAR engagement-access helpers.
6. `audit_trail` for immutable action history.
7. `audit_risk_register`, `audit_procedures`, `audit_evidence`,
   `audit_findings`, `audit_adjustments`, and `engagement_working_papers`.
8. `db_service` tenant schema resolution and accounting queries.
9. Existing trial-balance, ledger, journal, journal-line, invoice, bill,
   inventory, bank, and asset services.
10. AAR route registration and data-service patterns.

## 8. Genuinely new components likely required

The following components do not appear to have an existing equivalent:

- `audit_ai_data_snapshots`
- `audit_ai_analysis_runs`
- `audit_ai_test_results`
- `audit_ai_findings`
- `audit_ai_evidence_links`
- `audit_ai_change_events`
- `audit_ai_account_mappings`
- `audit_ai_review_history`
- External document ingestion and parsed-data staging
- Unified internal accounting/document representation
- Background AI analysis execution
- Snapshot comparison and change-impact calculation
- Deterministic analytics engines that remain usable without an AI provider

The proposed names are starting points and require schema review during Phase
1 migration design.

## 9. Phase 0 implementation gaps

### 9.1 Segregation of accounting and audit roles

The role model names audit and accounting teams separately, but delegated
permissions need more conservative engagement-specific enforcement.

Current observations:

- `audit_staff` has `can_post_journals=False` in native role permissions.
- `audit_manager`, `audit_partner`, and `engagement_partner` currently have
  posting and accounting-management permissions in `company_context.py`.
- The delegated permission builder currently places several preparer roles,
  including `audit_staff`, `senior_associate`, and `reviewer`, into a set that
  grants `can_post_journals=True`, and manager/executive roles also receive
  broad posting and setup permissions.
- AAR routes are engagement-gated, but accounting mutations must independently
  enforce that audit roles cannot post, delete, or change client records.

Phase 1 must introduce an explicit audit-team/read-only permission set and
apply it to the client tenant, not merely hide controls in the frontend.

### 9.2 Trial-balance integration assumption

`financial_data_service.get_trial_balance()` currently assumes a presentation
table named `trial_balance` with `account_code`, `account_name`, `debit`,
`credit`, and `period_end` columns.

The actual canonical schema uses:

- `ledger.account`
- `ledger.date`
- `ledger.debit`
- `ledger.credit`
- `coa.code`
- `coa.name`
- `trial_balance.account`
- `trial_balance.debit_total`
- `trial_balance.credit_total`
- `trial_balance.closing_balance`

The financial reporting integration must call `db_service.get_trial_balance()`
or a validated adapter that understands these columns. It must not silently
fall back to an assumed standalone presentation table.

### 9.3 Engagement and company validation

AI routes must validate:

- authenticated firm user;
- firm membership;
- engagement belongs to the firm;
- engagement is active and valid for the requested operation;
- target company equals the engagement's `target_company_id`;
- active `engagement_team` membership or an explicit firm-admin exception;
- audit role versus accounting role;
- reporting period access;
- read-only versus mutation permission.

The existing AAR access helper is a reusable pattern, but every new AI route
must use it.

### 9.4 External document mode

No complete external-document ingestion layer was found in the reviewed
practitioner modules. Phase 1 or 5 should add engagement-scoped uploads,
parsing, validation, and normalized data staging.

## 10. Proposed AI architecture

```text
Flask Practitioner API
  -> audit_intelligence route layer
  -> engagement permission guard
  -> audit data access service
       -> existing db_service / ledger / TB / reporting reads
       -> external document ingestion adapter
  -> normalized audit dataset
  -> snapshot service
  -> deterministic analytics and risk engines
  -> optional AI explanation/service
  -> existing audit risk/procedure/evidence/workpaper tables
  -> audit_ai_* traceability tables
```

The analytics engine should be deterministic and explainable by default. An AI
model may explain findings and draft text, but it must not silently create or
override assertions, risk scores, materiality conclusions, evidence statuses,
or accounting changes.

## 11. Recommended implementation dependencies

1. Replace broad delegated posting permissions for audit-only roles.
2. Add a central engagement/target-company authorization guard.
3. Add canonical client-data adapters that use `ledger`, `coa`, and
   `db_service.get_trial_balance()`.
4. Define a normalized audit dataset and data-quality report.
5. Add snapshot metadata and immutable extraction hashes.
6. Add AI run, test, finding, evidence-link, change, mapping, and review tables.
7. Integrate AI findings into existing AAR tables.
8. Add external document ingestion after the internal audit-data path is stable.

## 12. Phase 0 completion criteria

Phase 0 is complete when the implementation plan is based on the actual
repository conventions and the following decisions are accepted:

- [x] Existing engagement model identified.
- [x] Existing target-company workspace model identified.
- [x] Existing delegated-access model identified.
- [x] Existing AAR tables and routes identified.
- [x] Existing accounting data sources identified.
- [x] Reusable components identified.
- [x] Known segregation and tenant-boundary gaps identified.
- [x] Correct trial-balance integration dependency identified.
- [x] Proposed AI architecture mapped to existing services.

Next implementation phase: tighten engagement-scoped read-only permissions,
then implement the Phase 1 audit-intelligence data model and traceability
foundation.
