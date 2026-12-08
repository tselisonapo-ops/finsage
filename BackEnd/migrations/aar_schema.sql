-- ============================================================================
-- FinSage AAR — Database schema (reference DDL)
-- ----------------------------------------------------------------------------
-- 13 audit & assurance tables + 1 financial_reports table, all per-company.
-- In the live FinSage codebase these are created inside each FIRM's Postgres
-- schema (company_<firm_id>) by migrations/aar_schema.py::ensure_aar_schema(),
-- which substitutes {schema} and {company_id} and runs through
-- db_service.execute_ddl(...). This file is the canonical reference.
--
-- Conventions (mirrored from db_service.py):
--   * every table carries company_id INT NOT NULL DEFAULT {company_id}
--   * CREATE TABLE IF NOT EXISTS  +  ADD COLUMN IF NOT EXISTS  (idempotent)
--   * CHECK constraints guarded by DO $$ ... EXCEPTION WHEN duplicate_object
--   * engagements(id) is referenced by engagement-scoped tables
--   * all money columns NUMERIC(18,2); JSONB for flexible content
-- ============================================================================

-- ----------------------------------------------------------------------------
-- audit_plans — audit strategy and plan per engagement
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.audit_plans (
    id                    SERIAL PRIMARY KEY,
    company_id            INT NOT NULL DEFAULT {company_id},
    engagement_id         INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    strategy              TEXT,
    scope                 TEXT,
    approach              TEXT,
    timeline              JSONB DEFAULT '{}'::jsonb,
    reporting_framework   VARCHAR(80) DEFAULT 'IFRS',
    materiality_reference VARCHAR(120),
    plan_status           VARCHAR(24) DEFAULT 'draft',
    version_no            INT DEFAULT 1,
    approved_by           INT,
    approved_at           TIMESTAMPTZ,
    created_at            TIMESTAMPTZ DEFAULT NOW(),
    updated_at            TIMESTAMPTZ DEFAULT NOW(),
    created_by            INT,
    updated_by            INT,
    is_active             BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_audit_plans_engagement ON {schema}.audit_plans (engagement_id);

-- ----------------------------------------------------------------------------
-- audit_materiality — overall, performance and specific materiality
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.audit_materiality (
    id                       SERIAL PRIMARY KEY,
    company_id               INT NOT NULL DEFAULT {company_id},
    engagement_id            INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    benchmark                VARCHAR(60),           -- revenue, total_assets, profit_before_tax, equity
    benchmark_amount         NUMERIC(18,2),
    materiality_amount       NUMERIC(18,2),
    performance_materiality  NUMERIC(18,2),
    specific_materiality     NUMERIC(18,2),
    percentage               NUMERIC(6,2),
    basis_notes              TEXT,
    status                   VARCHAR(24) DEFAULT 'draft',
    approved_by              INT,
    approved_at              TIMESTAMPTZ,
    created_at               TIMESTAMPTZ DEFAULT NOW(),
    updated_at               TIMESTAMPTZ DEFAULT NOW(),
    created_by               INT,
    updated_by               INT,
    is_active                BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_audit_materiality_engagement ON {schema}.audit_materiality (engagement_id);

-- ----------------------------------------------------------------------------
-- audit_risk_register — inherent / control / detection risk
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.audit_risk_register (
    id             SERIAL PRIMARY KEY,
    company_id     INT NOT NULL DEFAULT {company_id},
    engagement_id  INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    risk_type      VARCHAR(16) DEFAULT 'inherent',
    area           VARCHAR(120),
    description    TEXT,
    rating         VARCHAR(10) DEFAULT 'medium',
    response       TEXT,
    owner_user_id  INT,
    status         VARCHAR(16) DEFAULT 'open',
    resolved_at    TIMESTAMPTZ,
    created_at     TIMESTAMPTZ DEFAULT NOW(),
    updated_at     TIMESTAMPTZ DEFAULT NOW(),
    created_by     INT,
    updated_by     INT,
    is_active      BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_audit_risk_engagement ON {schema}.audit_risk_register (engagement_id);

-- ----------------------------------------------------------------------------
-- audit_procedures — procedures linked to assertions and risks
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.audit_procedures (
    id                       SERIAL PRIMARY KEY,
    company_id               INT NOT NULL DEFAULT {company_id},
    engagement_id            INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    risk_id                  INT REFERENCES {schema}.audit_risk_register(id) ON DELETE SET NULL,
    assertion                VARCHAR(60),         -- existence, completeness, valuation, rights, presentation
    procedure_type           VARCHAR(60),         -- substantive, test_of_controls, analytical, dual_purpose
    description              TEXT,
    sample_size              INT,
    sample_method            VARCHAR(40),
    status                   VARCHAR(20) DEFAULT 'planned',
    linked_working_paper_id  INT,
    result_summary           TEXT,
    completed_at             TIMESTAMPTZ,
    completed_by             INT,
    created_at               TIMESTAMPTZ DEFAULT NOW(),
    updated_at               TIMESTAMPTZ DEFAULT NOW(),
    created_by               INT,
    updated_by               INT,
    is_active                BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_audit_procedures_engagement ON {schema}.audit_procedures (engagement_id);

-- ----------------------------------------------------------------------------
-- audit_evidence — evidence metadata: file ref, type, sufficiency, hash
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.audit_evidence (
    id              SERIAL PRIMARY KEY,
    company_id      INT NOT NULL DEFAULT {company_id},
    engagement_id   INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    procedure_id    INT REFERENCES {schema}.audit_procedures(id) ON DELETE CASCADE,
    evidence_type   VARCHAR(60),          -- confirmation, document, observation, recalculation, analytical
    file_ref        VARCHAR(160),
    file_name       VARCHAR(240),
    source_hash     VARCHAR(64),
    sufficiency     VARCHAR(14) DEFAULT 'sufficient',
    appropriateness VARCHAR(14) DEFAULT 'relevant',
    obtained_at     TIMESTAMPTZ,
    obtained_by     INT,
    notes           TEXT,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW(),
    created_by      INT,
    updated_by      INT,
    is_active       BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_audit_evidence_engagement ON {schema}.audit_evidence (engagement_id);
CREATE INDEX IF NOT EXISTS idx_audit_evidence_procedure  ON {schema}.audit_evidence (procedure_id);

-- ----------------------------------------------------------------------------
-- audit_findings — exceptions, deficiencies and recommendations
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.audit_findings (
    id             SERIAL PRIMARY KEY,
    company_id     INT NOT NULL DEFAULT {company_id},
    engagement_id  INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    procedure_id   INT REFERENCES {schema}.audit_procedures(id) ON DELETE SET NULL,
    finding_type   VARCHAR(60),           -- exception, control_deficiency, significant_deficiency, misstatement
    severity       VARCHAR(16) DEFAULT 'medium',
    description    TEXT,
    recommendation TEXT,
    status         VARCHAR(16) DEFAULT 'open',
    cleared_at     TIMESTAMPTZ,
    cleared_by     INT,
    created_at     TIMESTAMPTZ DEFAULT NOW(),
    updated_at     TIMESTAMPTZ DEFAULT NOW(),
    created_by     INT,
    updated_by     INT,
    is_active      BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_audit_findings_engagement ON {schema}.audit_findings (engagement_id);

-- ----------------------------------------------------------------------------
-- audit_adjustments — proposed adjusting journal entries
--   Never posts to the client GL directly. On approval, /submit routes the
--   proposed entry into the EXISTING journal approval & posting workflow and
--   records journal_draft_id / posted_journal_id back here.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.audit_adjustments (
    id                SERIAL PRIMARY KEY,
    company_id        INT NOT NULL DEFAULT {company_id},
    engagement_id     INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    account_code      VARCHAR(40),
    account_name      VARCHAR(160),
    debit             NUMERIC(18,2) DEFAULT 0,
    credit            NUMERIC(18,2) DEFAULT 0,
    rationale         TEXT,
    status            VARCHAR(20) DEFAULT 'proposed',
    journal_draft_id  INT,
    posted_journal_id INT,
    submitted_by      INT,
    submitted_at      TIMESTAMPTZ,
    posted_at         TIMESTAMPTZ,
    created_at        TIMESTAMPTZ DEFAULT NOW(),
    updated_at        TIMESTAMPTZ DEFAULT NOW(),
    created_by        INT,
    updated_by        INT,
    is_active         BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_audit_adjustments_engagement ON {schema}.audit_adjustments (engagement_id);

-- ----------------------------------------------------------------------------
-- audit_conclusions — going concern, subsequent events, sufficiency, opinion
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.audit_conclusions (
    id                      SERIAL PRIMARY KEY,
    company_id              INT NOT NULL DEFAULT {company_id},
    engagement_id           INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    going_concern           VARCHAR(24) DEFAULT 'appropriate',
    subsequent_events       VARCHAR(24) DEFAULT 'none',
    misstatement_summary    TEXT,
    uncorrected_misstatements NUMERIC(18,2) DEFAULT 0,
    evidence_sufficiency    VARCHAR(14) DEFAULT 'sufficient',
    opinion_type            VARCHAR(16) DEFAULT 'unmodified',
    opinion_basis           TEXT,
    concluded_by            INT,
    concluded_at            TIMESTAMPTZ,
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    updated_at              TIMESTAMPTZ DEFAULT NOW(),
    created_by              INT,
    updated_by              INT,
    is_active               BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_audit_conclusions_engagement ON {schema}.audit_conclusions (engagement_id);

-- ----------------------------------------------------------------------------
-- audit_reports — formal auditor report (draft -> issued)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.audit_reports (
    id            SERIAL PRIMARY KEY,
    company_id    INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    report_type   VARCHAR(40),          -- statutory_audit, voluntary_audit, review, compilation, aup, internal
    framework     VARCHAR(60),
    opinion_type  VARCHAR(16) DEFAULT 'unmodified',
    content_json  JSONB DEFAULT '{}'::jsonb,
    status        VARCHAR(20) DEFAULT 'draft',
    version_no    INT DEFAULT 1,
    jurisdiction  VARCHAR(8) DEFAULT 'LS',
    issued_at     TIMESTAMPTZ,
    issued_by     INT,
    created_at    TIMESTAMPTZ DEFAULT NOW(),
    updated_at    TIMESTAMPTZ DEFAULT NOW(),
    created_by    INT,
    updated_by    INT,
    is_active     BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_audit_reports_engagement ON {schema}.audit_reports (engagement_id);
CREATE INDEX IF NOT EXISTS idx_audit_reports_status      ON {schema}.audit_reports (status);

-- ----------------------------------------------------------------------------
-- report_signatures — authorised signature manifest per report
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.report_signatures (
    id                   SERIAL PRIMARY KEY,
    company_id           INT NOT NULL DEFAULT {company_id},
    report_id            INT NOT NULL REFERENCES {schema}.audit_reports(id) ON DELETE CASCADE,
    signer_user_id       INT NOT NULL,
    role_on_engagement   VARCHAR(24),
    credential_ref       VARCHAR(160),
    signed_at            TIMESTAMPTZ DEFAULT NOW(),
    signature_hash       VARCHAR(64),
    ip_address           VARCHAR(45),
    created_at           TIMESTAMPTZ DEFAULT NOW(),
    is_active            BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_report_signatures_report ON {schema}.report_signatures (report_id);

-- ----------------------------------------------------------------------------
-- report_versions — immutable, hash-stamped report archive
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.report_versions (
    id                     SERIAL PRIMARY KEY,
    company_id             INT NOT NULL DEFAULT {company_id},
    report_id              INT NOT NULL REFERENCES {schema}.audit_reports(id) ON DELETE CASCADE,
    version_no             INT NOT NULL,
    content_hash           VARCHAR(64) NOT NULL,
    content_json           JSONB DEFAULT '{}'::jsonb,
    reason                 TEXT,
    supersedes_version_id  INT,
    archived_at            TIMESTAMPTZ DEFAULT NOW(),
    archived_by            INT,
    is_active              BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_report_versions_report ON {schema}.report_versions (report_id);

-- ----------------------------------------------------------------------------
-- management_letters — management and representation letters
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.management_letters (
    id             SERIAL PRIMARY KEY,
    company_id     INT NOT NULL DEFAULT {company_id},
    engagement_id  INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    letter_type    VARCHAR(20) DEFAULT 'management',   -- management, representation
    content_json   JSONB DEFAULT '{}'::jsonb,
    status         VARCHAR(20) DEFAULT 'draft',
    recipient      VARCHAR(160),
    issued_at      TIMESTAMPTZ,
    issued_by      INT,
    created_at     TIMESTAMPTZ DEFAULT NOW(),
    updated_at     TIMESTAMPTZ DEFAULT NOW(),
    created_by     INT,
    updated_by     INT,
    is_active      BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_management_letters_engagement ON {schema}.management_letters (engagement_id);

-- ----------------------------------------------------------------------------
-- report_templates — jurisdiction-aware report templates (firm-level)
--   No engagement_id: a template is reusable across engagements.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.report_templates (
    id               SERIAL PRIMARY KEY,
    company_id       INT NOT NULL DEFAULT {company_id},
    jurisdiction     VARCHAR(8),            -- LS, BW, ZA
    engagement_type  VARCHAR(40),           -- statutory_audit, review, compilation, aup, internal
    framework        VARCHAR(60),
    template_ref     VARCHAR(160),
    opinion_rules    JSONB DEFAULT '{}'::jsonb,
    report_structure JSONB DEFAULT '{}'::jsonb,
    is_active        BOOLEAN DEFAULT TRUE,
    created_at       TIMESTAMPTZ DEFAULT NOW(),
    updated_at       TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_report_templates_jurisdiction ON {schema}.report_templates (jurisdiction, engagement_type);

-- ----------------------------------------------------------------------------
-- financial_reports — management report records (3-page + detailed)
--   engagement_id is nullable: a financial report may be produced without an
--   audit engagement. target_company_id references the client company ledger.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS {schema}.financial_reports (
    id                SERIAL PRIMARY KEY,
    company_id        INT NOT NULL DEFAULT {company_id},
    engagement_id     INT REFERENCES {schema}.engagements(id) ON DELETE SET NULL,
    target_company_id INT,
    report_format     VARCHAR(16) DEFAULT 'concise',   -- concise, detailed
    reporting_period  VARCHAR(24),
    period_start      DATE,
    period_end        DATE,
    content_json      JSONB DEFAULT '{}'::jsonb,
    status            VARCHAR(20) DEFAULT 'draft',
    jurisdiction      VARCHAR(8) DEFAULT 'LS',
    version_no        INT DEFAULT 1,
    issued_at         TIMESTAMPTZ,
    issued_by         INT,
    created_at        TIMESTAMPTZ DEFAULT NOW(),
    updated_at        TIMESTAMPTZ DEFAULT NOW(),
    created_by        INT,
    updated_by        INT,
    is_active         BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS idx_financial_reports_company ON {schema}.financial_reports (company_id, status);
CREATE INDEX IF NOT EXISTS idx_financial_reports_target  ON {schema}.financial_reports (target_company_id);

-- ----------------------------------------------------------------------------
-- CHECK constraint guards (idempotent) — added separately so ALTER works on
-- pre-existing columns when a table already exists from an earlier release.
-- ----------------------------------------------------------------------------
DO $$ BEGIN
    ALTER TABLE {schema}.audit_risk_register ADD CONSTRAINT chk_risk_type
        CHECK (risk_type IN ('inherent','control','detection'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    ALTER TABLE {schema}.audit_risk_register ADD CONSTRAINT chk_risk_rating
        CHECK (rating IN ('low','medium','high'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    ALTER TABLE {schema}.audit_evidence ADD CONSTRAINT chk_evidence_sufficiency
        CHECK (sufficiency IN ('sufficient','insufficient','partial'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    ALTER TABLE {schema}.audit_findings ADD CONSTRAINT chk_finding_severity
        CHECK (severity IN ('low','medium','high','deficiency'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    ALTER TABLE {schema}.audit_conclusions ADD CONSTRAINT chk_opinion_type
        CHECK (opinion_type IN ('unmodified','qualified','adverse','disclaimer'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    ALTER TABLE {schema}.financial_reports ADD CONSTRAINT chk_report_format
        CHECK (report_format IN ('concise','detailed'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- Backfill company_id on any rows created before the default was set.
UPDATE {schema}.audit_plans            SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.audit_materiality      SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.audit_risk_register    SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.audit_procedures       SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.audit_evidence         SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.audit_findings         SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.audit_adjustments      SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.audit_conclusions      SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.audit_reports          SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.report_signatures      SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.report_versions        SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.management_letters     SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.report_templates       SET company_id = {company_id} WHERE company_id IS NULL;
UPDATE {schema}.financial_reports      SET company_id = {company_id} WHERE company_id IS NULL;
