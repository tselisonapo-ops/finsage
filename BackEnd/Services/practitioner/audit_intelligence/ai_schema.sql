-- FinSage AI Audit Intelligence — canonical per-firm DDL.
--
-- Creates the audit_ai_* tables inside a FIRM's per-company Postgres schema
-- (company_<firm_id>), using the same conventions as financial_reporting/aar_schema.sql:
--   * {schema} / {company_id} placeholders substituted via str.replace
--   * CREATE TABLE IF NOT EXISTS + ADD COLUMN IF NOT EXISTS (idempotent, additive)
--   * money as NUMERIC(18,2), flexible content as JSONB
--   * engagement_id FK -> {schema}.engagements(id) ON DELETE CASCADE
--
-- These tables are ADDITIVE to the existing suite: no existing table is
-- modified, no destructive migration.

-- ── 1. Data snapshots ────────────────────────────────────────────────────────
-- Immutable record of the accounting data population analysed. Integrated mode
-- stores version bounds + hashes (no dataset duplication); external mode stores
-- the parsed datasets in data_json.
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_data_snapshots (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    snapshot_no INT NOT NULL DEFAULT 1,
    mode VARCHAR(16) NOT NULL DEFAULT 'integrated',          -- integrated | external
    target_company_id INT NULL,                              -- client workspace (Mode A)
    period_start DATE NULL,
    period_end DATE NULL,
    prior_period_ends JSONB DEFAULT '[]'::jsonb,
    status VARCHAR(20) NOT NULL DEFAULT 'ready',             -- building | ready | superseded
    record_counts JSONB DEFAULT '{{}}'::jsonb,
    content_hash VARCHAR(64) NULL,
    source_meta JSONB DEFAULT '{{}}'::jsonb,
    data_json JSONB NULL,                                    -- Mode B parsed datasets
    notes TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    updated_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
CREATE UNIQUE INDEX IF NOT EXISTS {schema}_ai_snap_eng_no_uniq
    ON {schema}.audit_ai_data_snapshots (engagement_id, snapshot_no);

-- ── 2. Analysis runs ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_analysis_runs (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    snapshot_id INT NULL REFERENCES {schema}.audit_ai_data_snapshots(id) ON DELETE SET NULL,
    mode VARCHAR(16) NOT NULL DEFAULT 'integrated',
    status VARCHAR(20) NOT NULL DEFAULT 'queued',            -- queued | running | completed | failed
    engine_version VARCHAR(16) NOT NULL DEFAULT '1.0.0',
    module_set JSONB DEFAULT '[]'::jsonb,
    params JSONB DEFAULT '{{}}'::jsonb,
    test_count INT NOT NULL DEFAULT 0,
    summary JSONB DEFAULT '{{}}'::jsonb,
    error TEXT NULL,
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    updated_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS {schema}_ai_runs_eng_idx
    ON {schema}.audit_ai_analysis_runs (engagement_id, created_at DESC);

-- ── 3. Individual test results ───────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_test_results (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    run_id INT NOT NULL REFERENCES {schema}.audit_ai_analysis_runs(id) ON DELETE CASCADE,
    test_id VARCHAR(16) NOT NULL,                            -- e.g. REV-01, JE-03
    test_name TEXT NOT NULL,
    module VARCHAR(40) NOT NULL,                             -- revenue|expense|je|earnings|...
    status VARCHAR(12) NOT NULL DEFAULT 'flag',              -- pass | flag | error | skipped
    severity VARCHAR(16) NOT NULL DEFAULT 'informational',   -- critical|high|medium|low|informational
    metrics JSONB DEFAULT '{{}}'::jsonb,
    sample_size INT NULL,
    message TEXT NULL,
    details JSONB DEFAULT '{{}}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS {schema}_ai_tests_run_idx
    ON {schema}.audit_ai_test_results (run_id);

-- ── 4. Findings (potential risks) ────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_findings (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    run_id INT NULL REFERENCES {schema}.audit_ai_analysis_runs(id) ON DELETE SET NULL,
    test_id VARCHAR(16) NULL,
    finding_ref VARCHAR(64) NULL,                            -- stable traceable reference
    title TEXT NOT NULL,
    risk_category VARCHAR(40) NOT NULL DEFAULT 'general',
    risk_rating VARCHAR(16) NOT NULL DEFAULT 'medium',       -- critical|high|medium|low|informational
    description TEXT NULL,
    accounts_affected JSONB DEFAULT '[]'::jsonb,
    period_label VARCHAR(40) NULL,
    financial_impact NUMERIC(18,2) NULL,
    supporting_figures JSONB DEFAULT '{{}}'::jsonb,
    source_refs JSONB DEFAULT '[]'::jsonb,
    assertions JSONB DEFAULT '[]'::jsonb,
    isa_refs JSONB DEFAULT '[]'::jsonb,
    explanation TEXT NULL,
    alternative_explanations JSONB DEFAULT '[]'::jsonb,
    suggested_procedures JSONB DEFAULT '[]'::jsonb,
    missing_evidence TEXT NULL,
    ai_confidence NUMERIC(5,2) NULL,                         -- AI confidence proxy
    ai_provider VARCHAR(40) NULL,                              -- nvidia | gemini | groq | rule_based
    ai_model VARCHAR(80) NULL,                                 -- specific model name/identifier
    review_status VARCHAR(20) NOT NULL DEFAULT 'unreviewed', -- unreviewed|accepted|rejected|needs_evidence|escalated|converted
    reviewer_user_id INT NULL,
    reviewed_at TIMESTAMPTZ NULL,
    review_notes TEXT NULL,
    conclusion TEXT NULL,
    assigned_to INT NULL,
    audit_risk_id INT NULL,                                  -- -> audit_risk_register.id
    procedure_ids JSONB DEFAULT '[]'::jsonb,                 -- -> audit_procedures.id
    workpaper_id INT NULL,                                   -- -> engagement_working_papers.id
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    updated_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS {schema}_ai_findings_eng_idx
    ON {schema}.audit_ai_findings (engagement_id, risk_rating);
CREATE INDEX IF NOT EXISTS {schema}_ai_findings_run_idx
    ON {schema}.audit_ai_findings (run_id);

-- ── 5. Evidence links ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_evidence_links (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    finding_id INT NOT NULL REFERENCES {schema}.audit_ai_findings(id) ON DELETE CASCADE,
    evidence_type VARCHAR(40) NULL,
    source_kind VARCHAR(20) NOT NULL DEFAULT 'transaction',  -- transaction | document | workpaper | external
    document_id INT NULL,                                    -- -> audit_ai_documents.id
    source_ref JSONB DEFAULT '{{}}'::jsonb,
    notes TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);

-- ── 6. Change events (accounting changes detected during the audit) ──────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_change_events (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    from_snapshot_id INT NULL,
    to_snapshot_id INT NULL REFERENCES {schema}.audit_ai_data_snapshots(id) ON DELETE CASCADE,
    change_type VARCHAR(30) NOT NULL,                        -- new_journal|balance_change|reversal|deleted|mapping_change
    account_codes JSONB DEFAULT '[]'::jsonb,
    summary TEXT NULL,
    metrics JSONB DEFAULT '{{}}'::jsonb,
    impact_assessed BOOLEAN NOT NULL DEFAULT FALSE,
    impact_notes TEXT NULL,
    affected_findings JSONB DEFAULT '[]'::jsonb,
    acknowledged_by INT NULL,
    acknowledged_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_active BOOLEAN DEFAULT TRUE
);

-- ── 7. Engagement-specific account mappings (auditor classification) ─────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_account_mappings (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    account_code VARCHAR(40) NOT NULL,
    account_name TEXT NULL,
    classification VARCHAR(40) NOT NULL DEFAULT 'other',
    is_manual BOOLEAN NOT NULL DEFAULT FALSE,
    confidence NUMERIC(5,2) NULL,
    mapped_by INT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS {schema}_ai_map_eng_code_uniq
    ON {schema}.audit_ai_account_mappings (engagement_id, account_code);

-- ── 8. Review history (auditor disposition of AI findings — append-only) ─────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_review_history (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    finding_id INT NOT NULL REFERENCES {schema}.audit_ai_findings(id) ON DELETE CASCADE,
    action VARCHAR(30) NOT NULL,
    actor INT NULL,
    notes TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ── 9. External document centre (Mode B) ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_documents (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    category VARCHAR(50) NOT NULL DEFAULT 'other_relevant_documents',
    file_name TEXT NOT NULL,
    file_path TEXT NULL,
    mime_type VARCHAR(120) NULL,
    size_bytes BIGINT NULL,
    sha256 VARCHAR(64) NULL,
    period_label VARCHAR(40) NULL,
    parse_status VARCHAR(20) NOT NULL DEFAULT 'pending',     -- pending|parsed|failed|needs_review
    parsed_summary JSONB DEFAULT '{{}}'::jsonb,
    data_json JSONB NULL,
    notes TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    updated_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS {schema}_ai_docs_eng_idx
    ON {schema}.audit_ai_documents (engagement_id, category);

-- ── 10. Audit sampling (plan §8.5 — Phase 13) ────────────────────────────────
-- Deterministic, reproducible samples (MUS interval / seeded random) over the
-- engagement's accounting populations, with MUS evaluation results.
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_samples (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    snapshot_id INT NULL REFERENCES {schema}.audit_ai_data_snapshots(id) ON DELETE SET NULL,
    population_type VARCHAR(20) NOT NULL,        -- journals|invoices|vendor_payments|ledger|payroll_lines
    selection_method VARCHAR(12) NOT NULL,       -- mus|random
    population_size INT NOT NULL DEFAULT 0,
    population_value NUMERIC(18,2) NULL,
    tolerable_misstatement NUMERIC(18,2) NULL,
    expected_misstatement NUMERIC(18,2) NULL,
    confidence_factor NUMERIC(5,2) NULL,
    sample_size INT NOT NULL DEFAULT 0,
    sampling_interval NUMERIC(18,2) NULL,
    seed BIGINT NOT NULL DEFAULT 1,
    selection_meta JSONB DEFAULT '{{}}'::jsonb,
    items JSONB DEFAULT '[]'::jsonb,
    evaluation JSONB NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'selected',  -- selected|evaluated|accepted|extended
    notes TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    updated_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS {schema}_ai_samples_eng_idx
    ON {schema}.audit_ai_samples (engagement_id, created_at DESC);

-- ── Additive evolution for tenants provisioned before this release ──────────
ALTER TABLE {schema}.audit_ai_data_snapshots ADD COLUMN IF NOT EXISTS data_json JSONB NULL;
ALTER TABLE {schema}.audit_ai_findings   ADD COLUMN IF NOT EXISTS conclusion TEXT NULL;
ALTER TABLE {schema}.audit_ai_findings   ADD COLUMN IF NOT EXISTS assigned_to INT NULL;
ALTER TABLE {schema}.audit_ai_findings   ADD COLUMN IF NOT EXISTS audit_risk_id INT NULL;
-- Phase 5 completion (2026-12-13): full-format parsing stores extracted text.
ALTER TABLE {schema}.audit_ai_documents  ADD COLUMN IF NOT EXISTS parsed_text TEXT NULL;
ALTER TABLE {schema}.audit_ai_documents  ADD COLUMN IF NOT EXISTS parsed_format VARCHAR(20) NULL;
-- AI Copilot integration: record provider/model used for each finding explanation
ALTER TABLE {schema}.audit_ai_findings ADD COLUMN IF NOT EXISTS ai_provider VARCHAR(40) NULL;
ALTER TABLE {schema}.audit_ai_findings ADD COLUMN IF NOT EXISTS ai_model VARCHAR(80) NULL;
ALTER TABLE {schema}.audit_ai_analysis_runs ADD COLUMN IF NOT EXISTS ai_provider VARCHAR(40) NULL;
ALTER TABLE {schema}.audit_ai_analysis_runs ADD COLUMN IF NOT EXISTS ai_model VARCHAR(80) NULL;

CREATE TABLE IF NOT EXISTS {schema}.audit_ai_data_snapshots (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    snapshot_no INT NOT NULL DEFAULT 1,
    mode VARCHAR(16) NOT NULL DEFAULT 'integrated',          -- integrated | external
    target_company_id INT NULL,                              -- client workspace (Mode A)
    period_start DATE NULL,
    period_end DATE NULL,
    prior_period_ends JSONB DEFAULT '[]'::jsonb,
    status VARCHAR(20) NOT NULL DEFAULT 'ready',             -- building | ready | superseded
    record_counts JSONB DEFAULT '{{}}'::jsonb,
    content_hash VARCHAR(64) NULL,
    source_meta JSONB DEFAULT '{{}}'::jsonb,
    data_json JSONB NULL,                                    -- Mode B parsed datasets
    notes TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    updated_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
CREATE UNIQUE INDEX IF NOT EXISTS {schema}_ai_snap_eng_no_uniq
    ON {schema}.audit_ai_data_snapshots (engagement_id, snapshot_no);

-- ── 2. Analysis runs ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_analysis_runs (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    snapshot_id INT NULL REFERENCES {schema}.audit_ai_data_snapshots(id) ON DELETE SET NULL,
    mode VARCHAR(16) NOT NULL DEFAULT 'integrated',
    status VARCHAR(20) NOT NULL DEFAULT 'queued',            -- queued | running | completed | failed
    stage VARCHAR(30) NULL,                                  -- loading | analytics | risk_scoring | ai_explanations | persisting
    progress_total INT NULL,                                 -- findings to explain (AI stage progress)
    progress_done INT NULL,                                  -- findings explained so far
    heartbeat_at TIMESTAMPTZ NULL,                           -- worker liveness; reaper fails stale runs
    worker_id VARCHAR(80) NULL,                              -- pid:thread of the claiming worker
    ai_status VARCHAR(30) NULL,                              -- ok | ai_unavailable | circuit_open
    engine_version VARCHAR(16) NOT NULL DEFAULT '1.0.0',
    module_set JSONB DEFAULT '[]'::jsonb,
    params JSONB DEFAULT '{{}}'::jsonb,
    test_count INT NOT NULL DEFAULT 0,
    summary JSONB DEFAULT '{{}}'::jsonb,
    error TEXT NULL,
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    updated_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS {schema}_ai_runs_eng_idx
    ON {schema}.audit_ai_analysis_runs (engagement_id, created_at DESC);
-- Claim path of the run worker (status='queued' ORDER BY created_at) and the
-- active-run concurrency cap (running per engagement).
CREATE INDEX IF NOT EXISTS {schema}_ai_runs_queue_idx
    ON {schema}.audit_ai_analysis_runs (status, created_at);

-- ── 3. Individual test results ───────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_test_results (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    run_id INT NOT NULL REFERENCES {schema}.audit_ai_analysis_runs(id) ON DELETE CASCADE,
    test_id VARCHAR(16) NOT NULL,                            -- e.g. REV-01, JE-03
    test_name TEXT NOT NULL,
    module VARCHAR(40) NOT NULL,                             -- revenue|expense|je|earnings|...
    status VARCHAR(12) NOT NULL DEFAULT 'flag',              -- pass | flag | error | skipped
    severity VARCHAR(16) NOT NULL DEFAULT 'informational',   -- critical|high|medium|low|informational
    metrics JSONB DEFAULT '{{}}'::jsonb,
    sample_size INT NULL,
    message TEXT NULL,
    details JSONB DEFAULT '{{}}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS {schema}_ai_tests_run_idx
    ON {schema}.audit_ai_test_results (run_id);

-- ── 4. Findings (potential risks) ────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_findings (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    run_id INT NULL REFERENCES {schema}.audit_ai_analysis_runs(id) ON DELETE SET NULL,
    test_id VARCHAR(16) NULL,
    finding_ref VARCHAR(64) NULL,                            -- stable traceable reference
    title TEXT NOT NULL,
    risk_category VARCHAR(40) NOT NULL DEFAULT 'general',
    risk_rating VARCHAR(16) NOT NULL DEFAULT 'medium',       -- critical|high|medium|low|informational
    description TEXT NULL,
    accounts_affected JSONB DEFAULT '[]'::jsonb,
    period_label VARCHAR(40) NULL,
    financial_impact NUMERIC(18,2) NULL,
    supporting_figures JSONB DEFAULT '{{}}'::jsonb,
    source_refs JSONB DEFAULT '[]'::jsonb,
    assertions JSONB DEFAULT '[]'::jsonb,
    isa_refs JSONB DEFAULT '[]'::jsonb,
    explanation TEXT NULL,
    alternative_explanations JSONB DEFAULT '[]'::jsonb,
    suggested_procedures JSONB DEFAULT '[]'::jsonb,
    missing_evidence TEXT NULL,
    ai_confidence NUMERIC(5,2) NULL,                         -- AI confidence proxy
    ai_confidence_source VARCHAR(16) NULL,                   -- model (LLM self-assessed) | indicator (rating proxy)
    suggested_next_step TEXT NULL,                           -- structured AI output: recommended next audit step
    ai_provider VARCHAR(40) NULL,                              -- nvidia | gemini | groq | rule_based
    ai_model VARCHAR(80) NULL,                                 -- specific model name/identifier
    review_status VARCHAR(20) NOT NULL DEFAULT 'unreviewed', -- unreviewed|accepted|rejected|needs_evidence|escalated|converted
    reviewer_user_id INT NULL,
    reviewed_at TIMESTAMPTZ NULL,
    review_notes TEXT NULL,
    conclusion TEXT NULL,
    assigned_to INT NULL,
    audit_risk_id INT NULL,                                  -- -> audit_risk_register.id
    procedure_ids JSONB DEFAULT '[]'::jsonb,                 -- -> audit_procedures.id
    workpaper_id INT NULL,                                   -- -> engagement_working_papers.id
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    updated_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS {schema}_ai_findings_eng_idx
    ON {schema}.audit_ai_findings (engagement_id, risk_rating);
CREATE INDEX IF NOT EXISTS {schema}_ai_findings_run_idx
    ON {schema}.audit_ai_findings (run_id);

-- ── 5. Evidence links ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_evidence_links (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    finding_id INT NOT NULL REFERENCES {schema}.audit_ai_findings(id) ON DELETE CASCADE,
    evidence_type VARCHAR(40) NULL,
    source_kind VARCHAR(20) NOT NULL DEFAULT 'transaction',  -- transaction | document | workpaper | external
    document_id INT NULL,                                    -- -> audit_ai_documents.id
    source_ref JSONB DEFAULT '{{}}'::jsonb,
    notes TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);

-- ── 6. Change events (accounting changes detected during the audit) ──────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_change_events (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    from_snapshot_id INT NULL,
    to_snapshot_id INT NULL REFERENCES {schema}.audit_ai_data_snapshots(id) ON DELETE CASCADE,
    change_type VARCHAR(30) NOT NULL,                        -- new_journal|balance_change|reversal|deleted|mapping_change
    account_codes JSONB DEFAULT '[]'::jsonb,
    summary TEXT NULL,
    metrics JSONB DEFAULT '{{}}'::jsonb,
    impact_assessed BOOLEAN NOT NULL DEFAULT FALSE,
    impact_notes TEXT NULL,
    affected_findings JSONB DEFAULT '[]'::jsonb,
    acknowledged_by INT NULL,
    acknowledged_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_active BOOLEAN DEFAULT TRUE
);

-- ── 7. Engagement-specific account mappings (auditor classification) ─────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_account_mappings (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    account_code VARCHAR(40) NOT NULL,
    account_name TEXT NULL,
    classification VARCHAR(40) NOT NULL DEFAULT 'other',
    is_manual BOOLEAN NOT NULL DEFAULT FALSE,
    confidence NUMERIC(5,2) NULL,
    mapped_by INT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS {schema}_ai_map_eng_code_uniq
    ON {schema}.audit_ai_account_mappings (engagement_id, account_code);

-- ── 8. Review history (auditor disposition of AI findings — append-only) ─────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_review_history (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    finding_id INT NOT NULL REFERENCES {schema}.audit_ai_findings(id) ON DELETE CASCADE,
    action VARCHAR(30) NOT NULL,
    actor INT NULL,
    notes TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ── 9. External document centre (Mode B) ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_documents (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    category VARCHAR(50) NOT NULL DEFAULT 'other_relevant_documents',
    file_name TEXT NOT NULL,
    file_path TEXT NULL,
    mime_type VARCHAR(120) NULL,
    size_bytes BIGINT NULL,
    sha256 VARCHAR(64) NULL,
    period_label VARCHAR(40) NULL,
    parse_status VARCHAR(20) NOT NULL DEFAULT 'pending',     -- pending|parsed|failed|needs_review
    parsed_summary JSONB DEFAULT '{{}}'::jsonb,
    data_json JSONB NULL,
    notes TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    updated_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS {schema}_ai_docs_eng_idx
    ON {schema}.audit_ai_documents (engagement_id, category);

-- ── 10. Audit sampling (plan §8.5 — Phase 13) ────────────────────────────────
-- Deterministic, reproducible samples (MUS interval / seeded random) over the
-- engagement's accounting populations, with MUS evaluation results.
CREATE TABLE IF NOT EXISTS {schema}.audit_ai_samples (
    id SERIAL PRIMARY KEY,
    company_id INT NOT NULL DEFAULT {company_id},
    engagement_id INT NOT NULL REFERENCES {schema}.engagements(id) ON DELETE CASCADE,
    snapshot_id INT NULL REFERENCES {schema}.audit_ai_data_snapshots(id) ON DELETE SET NULL,
    population_type VARCHAR(20) NOT NULL,        -- journals|invoices|vendor_payments|ledger|payroll_lines
    selection_method VARCHAR(12) NOT NULL,       -- mus|random
    population_size INT NOT NULL DEFAULT 0,
    population_value NUMERIC(18,2) NULL,
    tolerable_misstatement NUMERIC(18,2) NULL,
    expected_misstatement NUMERIC(18,2) NULL,
    confidence_factor NUMERIC(5,2) NULL,
    sample_size INT NOT NULL DEFAULT 0,
    sampling_interval NUMERIC(18,2) NULL,
    seed BIGINT NOT NULL DEFAULT 1,
    selection_meta JSONB DEFAULT '{{}}'::jsonb,
    items JSONB DEFAULT '[]'::jsonb,
    evaluation JSONB NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'selected',  -- selected|evaluated|accepted|extended
    notes TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by INT NULL,
    updated_by INT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS {schema}_ai_samples_eng_idx
    ON {schema}.audit_ai_samples (engagement_id, created_at DESC);

-- ── Additive evolution for tenants provisioned before this release ──────────
ALTER TABLE {schema}.audit_ai_data_snapshots ADD COLUMN IF NOT EXISTS data_json JSONB NULL;
ALTER TABLE {schema}.audit_ai_findings   ADD COLUMN IF NOT EXISTS conclusion TEXT NULL;
ALTER TABLE {schema}.audit_ai_findings   ADD COLUMN IF NOT EXISTS assigned_to INT NULL;
ALTER TABLE {schema}.audit_ai_findings   ADD COLUMN IF NOT EXISTS audit_risk_id INT NULL;
-- Phase 5 completion (2026-12-13): full-format parsing stores extracted text.
ALTER TABLE {schema}.audit_ai_documents  ADD COLUMN IF NOT EXISTS parsed_text TEXT NULL;
ALTER TABLE {schema}.audit_ai_documents  ADD COLUMN IF NOT EXISTS parsed_format VARCHAR(20) NULL;
-- AI Copilot integration: record provider/model used for each finding explanation
ALTER TABLE {schema}.audit_ai_findings ADD COLUMN IF NOT EXISTS ai_provider VARCHAR(40) NULL;
ALTER TABLE {schema}.audit_ai_findings ADD COLUMN IF NOT EXISTS ai_model VARCHAR(80) NULL;
ALTER TABLE {schema}.audit_ai_analysis_runs ADD COLUMN IF NOT EXISTS ai_provider VARCHAR(40) NULL;
ALTER TABLE {schema}.audit_ai_analysis_runs ADD COLUMN IF NOT EXISTS ai_model VARCHAR(80) NULL;
-- ── Run observability (2026-12-23): durable queue + heartbeat + stage progress.
-- The worker claims queued rows atomically, reports stage/progress, and keeps
-- heartbeat_at fresh while a run executes; reap_stale_runs() fails any run
-- whose heartbeat went stale (crashed worker) so nothing sticks at 'running'.
ALTER TABLE {schema}.audit_ai_analysis_runs ADD COLUMN IF NOT EXISTS stage VARCHAR(30) NULL;
ALTER TABLE {schema}.audit_ai_analysis_runs ADD COLUMN IF NOT EXISTS progress_total INT NULL;
ALTER TABLE {schema}.audit_ai_analysis_runs ADD COLUMN IF NOT EXISTS progress_done INT NULL;
ALTER TABLE {schema}.audit_ai_analysis_runs ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ NULL;
ALTER TABLE {schema}.audit_ai_analysis_runs ADD COLUMN IF NOT EXISTS worker_id VARCHAR(80) NULL;
ALTER TABLE {schema}.audit_ai_analysis_runs ADD COLUMN IF NOT EXISTS ai_status VARCHAR(30) NULL;
CREATE INDEX IF NOT EXISTS {schema}_ai_runs_queue_idx
    ON {schema}.audit_ai_analysis_runs (status, created_at);
-- Structured AI explanations: where ai_confidence came from (model vs the
-- deterministic rating proxy) and the model's recommended next step.
ALTER TABLE {schema}.audit_ai_findings ADD COLUMN IF NOT EXISTS ai_confidence_source VARCHAR(16) NULL;
ALTER TABLE {schema}.audit_ai_findings ADD COLUMN IF NOT EXISTS suggested_next_step TEXT NULL;
