-- ============================================================================
-- FinSage AAR — seed report_templates for Lesotho (LS), Botswana (BW),
-- South Africa (ZA). Idempotent: each row is inserted only if no row exists
-- for (company_id, jurisdiction, engagement_type).
--
-- Run after ensure_aar_schema() has created report_templates in a firm schema.
-- Substitute {schema} and {company_id} the same way aar_schema.sql does
-- (the migration runner does this; for a manual run, replace them by hand).
-- ============================================================================

-- Helper: insert a template row only if (jurisdiction, engagement_type) is absent.
-- Written as INSERT ... SELECT ... WHERE NOT EXISTS so it is idempotent without
-- needing a unique constraint name (keeps it portable across existing installs).

-- ---- Lesotho (LS) ----------------------------------------------------------
INSERT INTO {schema}.report_templates
  (company_id, jurisdiction, engagement_type, framework, template_ref, opinion_rules, report_structure, is_active)
SELECT {company_id}, 'LS', 'statutory_audit', 'IFRS', 'LS statutory audit ISA 700',
       '{"opinion_types":["unmodified","qualified","adverse","disclaimer"],"emphasis_of_matter":true,"kams":false}'::jsonb,
       '{"sections":["title","addressee","opinion","basis_for_opinion","key_audit_matters","responsibilities","other_reporting","signature"]}'::jsonb,
       TRUE
WHERE NOT EXISTS (SELECT 1 FROM {schema}.report_templates WHERE company_id={company_id} AND jurisdiction='LS' AND engagement_type='statutory_audit');

INSERT INTO {schema}.report_templates
  (company_id, jurisdiction, engagement_type, framework, template_ref, opinion_rules, report_structure, is_active)
SELECT {company_id}, 'LS', 'review', 'IFRS', 'LS review ISRE 2400',
       '{"conclusion_types":["unmodified","modified"]}'::jsonb,
       '{"sections":["title","addressee","conclusion","basis_for_conclusion","responsibilities","signature"]}'::jsonb,
       TRUE
WHERE NOT EXISTS (SELECT 1 FROM {schema}.report_templates WHERE company_id={company_id} AND jurisdiction='LS' AND engagement_type='review');

INSERT INTO {schema}.report_templates
  (company_id, jurisdiction, engagement_type, framework, template_ref, opinion_rules, report_structure, is_active)
SELECT {company_id}, 'LS', 'compilation', 'IFRS for SMEs', 'LS compilation ISRS 4410',
       '{"no_opinion":true}'::jsonb,
       '{"sections":["title","addressee","compilation_statement","responsibilities","signature"]}'::jsonb,
       TRUE
WHERE NOT EXISTS (SELECT 1 FROM {schema}.report_templates WHERE company_id={company_id} AND jurisdiction='LS' AND engagement_type='compilation');

-- ---- Botswana (BW) ---------------------------------------------------------
INSERT INTO {schema}.report_templates
  (company_id, jurisdiction, engagement_type, framework, template_ref, opinion_rules, report_structure, is_active)
SELECT {company_id}, 'BW', 'statutory_audit', 'IFRS', 'BW statutory audit ISA 700',
       '{"opinion_types":["unmodified","qualified","adverse","disclaimer"],"emphasis_of_matter":true,"kams":false}'::jsonb,
       '{"sections":["title","addressee","opinion","basis_for_opinion","key_audit_matters","responsibilities","other_reporting","signature"]}'::jsonb,
       TRUE
WHERE NOT EXISTS (SELECT 1 FROM {schema}.report_templates WHERE company_id={company_id} AND jurisdiction='BW' AND engagement_type='statutory_audit');

INSERT INTO {schema}.report_templates
  (company_id, jurisdiction, engagement_type, framework, template_ref, opinion_rules, report_structure, is_active)
SELECT {company_id}, 'BW', 'review', 'IFRS', 'BW review ISRE 2400',
       '{"conclusion_types":["unmodified","modified"]}'::jsonb,
       '{"sections":["title","addressee","conclusion","basis_for_conclusion","responsibilities","signature"]}'::jsonb,
       TRUE
WHERE NOT EXISTS (SELECT 1 FROM {schema}.report_templates WHERE company_id={company_id} AND jurisdiction='BW' AND engagement_type='review');

INSERT INTO {schema}.report_templates
  (company_id, jurisdiction, engagement_type, framework, template_ref, opinion_rules, report_structure, is_active)
SELECT {company_id}, 'BW', 'compilation', 'IFRS for SMEs', 'BW compilation ISRS 4410',
       '{"no_opinion":true}'::jsonb,
       '{"sections":["title","addressee","compilation_statement","responsibilities","signature"]}'::jsonb,
       TRUE
WHERE NOT EXISTS (SELECT 1 FROM {schema}.report_templates WHERE company_id={company_id} AND jurisdiction='BW' AND engagement_type='compilation');

-- ---- South Africa (ZA) -----------------------------------------------------
INSERT INTO {schema}.report_templates
  (company_id, jurisdiction, engagement_type, framework, template_ref, opinion_rules, report_structure, is_active)
SELECT {company_id}, 'ZA', 'statutory_audit', 'IFRS', 'ZA statutory audit ISA 700 (IRBA)',
       '{"opinion_types":["unmodified","qualified","adverse","disclaimer"],"emphasis_of_matter":true,"kams":true,"kams_standard":"ISA 701"}'::jsonb,
       '{"sections":["title","addressee","opinion","basis_for_opinion","key_audit_matters","going_concern","responsibilities","other_reporting","signature"]}'::jsonb,
       TRUE
WHERE NOT EXISTS (SELECT 1 FROM {schema}.report_templates WHERE company_id={company_id} AND jurisdiction='ZA' AND engagement_type='statutory_audit');

INSERT INTO {schema}.report_templates
  (company_id, jurisdiction, engagement_type, framework, template_ref, opinion_rules, report_structure, is_active)
SELECT {company_id}, 'ZA', 'review', 'IFRS', 'ZA review ISRE 2400',
       '{"conclusion_types":["unmodified","modified"]}'::jsonb,
       '{"sections":["title","addressee","conclusion","basis_for_conclusion","responsibilities","signature"]}'::jsonb,
       TRUE
WHERE NOT EXISTS (SELECT 1 FROM {schema}.report_templates WHERE company_id={company_id} AND jurisdiction='ZA' AND engagement_type='review');

INSERT INTO {schema}.report_templates
  (company_id, jurisdiction, engagement_type, framework, template_ref, opinion_rules, report_structure, is_active)
SELECT {company_id}, 'ZA', 'compilation', 'IFRS for SMEs', 'ZA compilation ISRS 4410',
       '{"no_opinion":true}'::jsonb,
       '{"sections":["title","addressee","compilation_statement","responsibilities","signature"]}'::jsonb,
       TRUE
WHERE NOT EXISTS (SELECT 1 FROM {schema}.report_templates WHERE company_id={company_id} AND jurisdiction='ZA' AND engagement_type='compilation');
