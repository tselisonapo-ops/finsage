/* =============================================================================
 * aar_navigation.js — Audit, Assurance & Reporting (AAR) navigation additions.
 *
 * Additive module: exposes the constants the existing practitionerdashboard.js
 * SPA already defines (PR_NAV, PR_NAV_MENU, PR_SCREEN_POLICY, ENDPOINTS), but
 * scoped to the AAR feature, so they can be merged into the app's own constants
 * with a one-line Object.assign / push at load time. See AAR_MERGE_HINTS below
 * for the exact merge recipe.
 *
 * Conventions matched (observed in /upload/practitionerdashboard.js):
 *   - API_BASE is a top-level const in practitionerdashboard.js
 *     (window.APP_CONFIG?.API_BASE || localhost fallback). These builders
 *     reference that same global, exactly like the existing ENDPOINTS block.
 *   - PR_NAV maps camelCase keys -> kebab-case screen-id strings.
 *   - PR_NAV_MENU is an array; parents use { name, isParent: true, children }
 *     and leaves use { name, screen, desc, visible }. The existing file does
 *     NOT use `label`/`icon` for leaves — it uses `name`/`screen`/`desc`/
 *     `visible`. We mirror that shape exactly; an optional additive `icon`
 *     field is included per the task brief and is ignored by the existing
 *     renderPractitionerNavMenu renderer (extra props are harmless).
 *   - PR_SCREEN_POLICY is keyed by screen-id string -> { auth: "private",
 *     roles: [...] }, matching the existing object literal style.
 *   - ENDPOINTS are functions returning template-literal strings, using
 *     encodeURIComponent on path params and URLSearchParams for query strings,
 *     exactly like ENDPOINTS.reviewQueue / ENDPOINTS.workingPapers.
 *   - Roles come from aar_common.py role sets:
 *       AUDIT_VIEW_ROLES, AUDIT_MANAGE_ROLES, AUDIT_AUTHORISE_ROLES,
 *       AUDIT_ISSUE_ROLES, FINANCIAL_REPORTING_ROLES, FIRM_ADMIN_ROLES.
 *
 * Load order: include this file AFTER practitionerdashboard.js so API_BASE,
 * ENDPOINTS, PR_NAV, PR_NAV_MENU, PR_SCREEN_POLICY and canAccessPractitionerScreen
 * are all defined. Merging is done in a follow-up boot script (or inline).
 * ============================================================================ */

(function (root) {
  "use strict";

  /* -------------------------------------------------------------------------
   * AAR_NAV — screen-id map. Mirrors PR_NAV's { camelCaseKey: "kebab-id" }.
   *
   * NOTE: the task brief listed 14 keys but the architecture menu has 15
   * screens (it adds "Financial Analysis" and splits risk into its own
   * "Risk & Materiality" screen). We expose all 15 here so AAR_NAV and
   * AAR_NAV_MENU stay 1:1. `aarRiskRegister` is the "Risk & Materiality"
   * screen; `aarFinancialAnalysis` is the analysis screen.
   * ----------------------------------------------------------------------- */
  const AAR_NAV = {
    aarFinancialReports: "aar-financial-reports",
    aarFinancialAnalysis: "aar-financial-analysis",
    aarAuditEngagements: "aar-audit-engagements",
    aarPlanning: "aar-planning",
    aarMateriality: "aar-materiality",
    aarRiskRegister: "aar-risk-register",
    aarWorkingPapers: "aar-working-papers",
    aarEvidence: "aar-evidence",
    aarProcedures: "aar-procedures",
    aarFindings: "aar-findings",
    aarConclusions: "aar-conclusions",
    aarAuditReports: "aar-audit-reports",
    aarManagementLetters: "aar-management-letters",
    aarReviewApproval: "aar-review-approval",
    aarArchive: "aar-archive"
  };

  /* -------------------------------------------------------------------------
   * AAR_NAV_MENU — sidebar parent group. Mirrors PR_NAV_MENU shape exactly:
   *   parent: { name, isParent: true, children: [...] }
   *   leaf:   { name, screen, desc, visible, icon? }
   * `visible` reuses the app's canAccessPractitionerScreen helper, which reads
   * PR_SCREEN_POLICY[screen].roles against me.role — so once AAR_SCREEN_POLICY
   * is merged, these gate correctly with no extra wiring.
   * ----------------------------------------------------------------------- */
  const AAR_NAV_MENU = [
    {
      name: "Audit, Assurance & Reporting",
      isParent: true,
      children: [
        {
          name: "Financial Reports",
          screen: AAR_NAV.aarFinancialReports,
          desc: "Compiled financial statements and disclosure drafts for the engagement.",
          icon: "report",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarFinancialReports)
        },
        {
          name: "Financial Analysis",
          screen: AAR_NAV.aarFinancialAnalysis,
          desc: "Ratio, trend, and analytical-procedure review over the compiled FS.",
          icon: "chart",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarFinancialAnalysis)
        },
        {
          name: "Audit Engagements",
          screen: AAR_NAV.aarAuditEngagements,
          desc: "Audit engagement register, stage tracking, and engagement team assignment.",
          icon: "briefcase",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarAuditEngagements)
        },
        {
          name: "Audit Planning",
          screen: AAR_NAV.aarPlanning,
          desc: "Strategy, scope, approach, timeline, and reporting framework for the audit.",
          icon: "map",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarPlanning)
        },
        {
          name: "Materiality",
          screen: AAR_NAV.aarMateriality,
          desc: "Benchmark, overall and performance materiality determination.",
          icon: "scale",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarMateriality)
        },
        {
          name: "Risk & Materiality",
          screen: AAR_NAV.aarRiskRegister,
          desc: "Risk register: risk type, area, rating, response, and resolution status.",
          icon: "alert",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarRiskRegister)
        },
        {
          name: "Working Papers",
          screen: AAR_NAV.aarWorkingPapers,
          desc: "Schedules, reconciliations, and memos linked to audit procedures.",
          icon: "folder",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarWorkingPapers)
        },
        {
          name: "Audit Evidence",
          screen: AAR_NAV.aarEvidence,
          desc: "Evidence inventory collected against each audit procedure.",
          icon: "archive",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarEvidence)
        },
        {
          name: "Procedures & Testing",
          screen: AAR_NAV.aarProcedures,
          desc: "Audit procedures, assertions, sampling, and completion status.",
          icon: "check",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarProcedures)
        },
        {
          name: "Findings & Adjustments",
          screen: AAR_NAV.aarFindings,
          desc: "Audit findings, proposed adjustments, and uncorrected misstatements.",
          icon: "flag",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarFindings)
        },
        {
          name: "Conclusions & Opinion",
          screen: AAR_NAV.aarConclusions,
          desc: "Going concern, subsequent events, evidence sufficiency, and opinion type.",
          icon: "gavel",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarConclusions)
        },
        {
          name: "Audit Reports",
          screen: AAR_NAV.aarAuditReports,
          desc: "Audit report drafts, authorisation, issue, and version history.",
          icon: "file",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarAuditReports)
        },
        {
          name: "Management Letters",
          screen: AAR_NAV.aarManagementLetters,
          desc: "Management and representation letters, recipients, and status.",
          icon: "mail",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarManagementLetters)
        },
        {
          name: "Review & Approval",
          screen: AAR_NAV.aarReviewApproval,
          desc: "Independent review and partner / EQCR approval queue.",
          icon: "shield",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarReviewApproval)
        },
        {
          name: "Report Archive",
          screen: AAR_NAV.aarArchive,
          desc: "Issued, archived, and superseded audit reports and supporting packs.",
          icon: "box",
          visible: (me) => canAccessPractitionerScreen(me, AAR_NAV.aarArchive)
        }
      ]
    }
  ];

  /* -------------------------------------------------------------------------
   * AAR_SCREEN_POLICY — roles per screen. Mirrors PR_SCREEN_POLICY shape:
   *   { "<screen-id>": { auth: "private", roles: [...] } }
   *
   * Role sets are derived from aar_common.py:
   *   AUDIT_VIEW_ROLES        = audit_staff, senior_associate, audit_manager,
   *                             audit_partner, engagement_partner,
   *                             quality_control_reviewer, reviewer, admin, owner
   *   AUDIT_MANAGE_ROLES      = audit_manager, audit_partner, engagement_partner,
   *                             admin, owner
   *   AUDIT_AUTHORISE_ROLES   = audit_partner, engagement_partner, owner
   *   AUDIT_ISSUE_ROLES       = audit_partner, engagement_partner, owner
   *   FINANCIAL_REPORTING_ROLES = fs_compiler, audit_manager, audit_partner,
   *                             engagement_partner, admin, owner
   * ----------------------------------------------------------------------- */
  const AAR_SCREEN_POLICY = {
    "aar-financial-reports": {
      auth: "private",
      roles: ["fs_compiler", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"]
    },
    "aar-financial-analysis": {
      auth: "private",
      roles: ["fs_compiler", "audit_manager", "audit_partner", "engagement_partner", "quality_control_reviewer", "admin", "owner"]
    },
    "aar-audit-engagements": {
      auth: "private",
      roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "quality_control_reviewer", "admin", "owner"]
    },
    "aar-planning": {
      auth: "private",
      roles: ["senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"]
    },
    "aar-materiality": {
      auth: "private",
      roles: ["senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"]
    },
    "aar-risk-register": {
      auth: "private",
      roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "quality_control_reviewer", "admin", "owner"]
    },
    "aar-working-papers": {
      auth: "private",
      roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"]
    },
    "aar-evidence": {
      auth: "private",
      roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"]
    },
    "aar-procedures": {
      auth: "private",
      roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"]
    },
    "aar-findings": {
      auth: "private",
      roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"]
    },
    "aar-conclusions": {
      auth: "private",
      roles: ["audit_manager", "audit_partner", "engagement_partner", "quality_control_reviewer", "admin", "owner"]
    },
    "aar-audit-reports": {
      auth: "private",
      roles: ["audit_partner", "engagement_partner", "admin", "owner"]
    },
    "aar-management-letters": {
      auth: "private",
      roles: ["audit_manager", "audit_partner", "engagement_partner", "admin", "owner"]
    },
    "aar-review-approval": {
      auth: "private",
      roles: ["audit_manager", "audit_partner", "engagement_partner", "quality_control_reviewer", "admin", "owner"]
    },
    "aar-archive": {
      auth: "private",
      roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "quality_control_reviewer", "reviewer", "admin", "owner"]
    }
  };

  /* -------------------------------------------------------------------------
   * AAR_ENDPOINTS — endpoint path builders. Mirrors the existing ENDPOINTS
   * style: functions returning template-literal strings, encodeURIComponent on
   * path params, URLSearchParams for optional query params, API_BASE prefix.
   *
   * Backend routes (observed in audit_assurance/*.py) follow:
   *   /api/companies/<cid>/<resource>[/<id>][/status]
   * and read engagement_id from the query string, matching the existing
   * reviewQueue convention.
   * ----------------------------------------------------------------------- */
  const AAR_BASE = (typeof API_BASE !== "undefined") ? API_BASE : "";

  function aarQs(params) {
    const sp = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v === undefined || v === null || v === "") return;
      sp.set(k, String(v));
    });
    const qs = sp.toString();
    return qs ? `?${qs}` : "";
  }

  const AAR_ENDPOINTS = {
    // Financial reporting — compiled FS and analysis (read at company scope).
    financialReports: (cid, { engagement_id = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/financial-reports${aarQs({ engagement_id, limit, offset })}`,

    financialReport: (cid, reportId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/financial-reports/${encodeURIComponent(reportId)}`,

    financialAnalysis: (cid, { target_company_id = "", period_end = "", prior_period_end = "", engagement_id = "" } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/financial-analysis${aarQs({ target_company_id, period_end, prior_period_end, engagement_id })}`,

    ratioAnalysis: (cid, { target_company_id = "", period_end = "" } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/ratio-analysis${aarQs({ target_company_id, period_end })}`,

    // Audit engagements + stage workflow.
    auditEngagements: (cid, { status = "", stage = "", q = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-engagements${aarQs({ status, stage, q, limit, offset })}`,

    auditEngagement: (cid, engagementId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-engagements/${encodeURIComponent(engagementId)}`,

    auditEngagementStage: (cid, engagementId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-engagements/${encodeURIComponent(engagementId)}/stage`,

    // Planning — audit_plans.
    auditPlans: (cid, { engagement_id = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-plans${aarQs({ engagement_id, limit, offset })}`,

    auditPlan: (cid, planId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-plans/${encodeURIComponent(planId)}`,

    auditPlanStatus: (cid, planId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-plans/${encodeURIComponent(planId)}/status`,

    // Materiality — audit_materiality.
    auditMateriality: (cid, { engagement_id = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-materiality${aarQs({ engagement_id, limit, offset })}`,

    auditMaterialityItem: (cid, materialityId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-materiality/${encodeURIComponent(materialityId)}`,

    auditMaterialityStatus: (cid, materialityId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-materiality/${encodeURIComponent(materialityId)}/status`,

    // Risk register — audit_risk_register.
    auditRiskRegister: (cid, { engagement_id = "", risk_type = "", rating = "", status = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-risk-register${aarQs({ engagement_id, risk_type, rating, status, limit, offset })}`,

    auditRisk: (cid, riskId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-risk-register/${encodeURIComponent(riskId)}`,

    auditRiskStatus: (cid, riskId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-risk-register/${encodeURIComponent(riskId)}/status`,

    // Procedures & testing — audit_procedures.
    auditProcedures: (cid, { engagement_id = "", assertion = "", procedure_type = "", status = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-procedures${aarQs({ engagement_id, assertion, procedure_type, status, limit, offset })}`,

    auditProcedure: (cid, procedureId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-procedures/${encodeURIComponent(procedureId)}`,

    auditProcedureStatus: (cid, procedureId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-procedures/${encodeURIComponent(procedureId)}/status`,

    // Evidence — audit_evidence.
    auditEvidence: (cid, { engagement_id = "", procedure_id = "", evidence_type = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-evidence${aarQs({ engagement_id, procedure_id, evidence_type, limit, offset })}`,

    auditEvidenceItem: (cid, evidenceId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-evidence/${encodeURIComponent(evidenceId)}`,

    // Findings — audit_findings.
    auditFindings: (cid, { engagement_id = "", finding_type = "", severity = "", status = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-findings${aarQs({ engagement_id, finding_type, severity, status, limit, offset })}`,

    auditFinding: (cid, findingId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-findings/${encodeURIComponent(findingId)}`,

    auditFindingStatus: (cid, findingId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-findings/${encodeURIComponent(findingId)}/status`,

    // Adjustments — audit_adjustments (proposed adjustments linked to findings).
    auditAdjustments: (cid, { engagement_id = "", finding_id = "", status = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-adjustments${aarQs({ engagement_id, finding_id, status, limit, offset })}`,

    auditAdjustment: (cid, adjustmentId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-adjustments/${encodeURIComponent(adjustmentId)}`,

    // Conclusions — audit_conclusions.
    auditConclusions: (cid, { engagement_id = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-conclusions${aarQs({ engagement_id, limit, offset })}`,

    auditConclusion: (cid, conclusionId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-conclusions/${encodeURIComponent(conclusionId)}`,

    // Audit reports — audit_reports + authorise / issue / versions lifecycle.
    auditReports: (cid, { engagement_id = "", report_type = "", status = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-reports${aarQs({ engagement_id, report_type, status, limit, offset })}`,

    auditReport: (cid, reportId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-reports/${encodeURIComponent(reportId)}`,

    // PDF preview / download stream for a report (used by the report viewer).
    auditReportPreview: (cid, reportId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-reports/${encodeURIComponent(reportId)}/preview`,

    auditReportDownload: (cid, reportId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-reports/${encodeURIComponent(reportId)}/download`,

    // Partner authorisation gate (AUDIT_AUTHORISE_ROLES).
    auditReportAuthorise: (cid, reportId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-reports/${encodeURIComponent(reportId)}/authorise`,

    // Issue gate (AUDIT_ISSUE_ROLES) — finalises and archives the report.
    auditReportIssue: (cid, reportId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-reports/${encodeURIComponent(reportId)}/issue`,

    // Version history for an issued / superseded report.
    auditReportVersions: (cid, reportId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-reports/${encodeURIComponent(reportId)}/versions`,

    // Management letters.
    managementLetters: (cid, { engagement_id = "", letter_type = "", status = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/management-letters${aarQs({ engagement_id, letter_type, status, limit, offset })}`,

    managementLetter: (cid, letterId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/management-letters/${encodeURIComponent(letterId)}`,

    managementLetterStatus: (cid, letterId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/management-letters/${encodeURIComponent(letterId)}/status`,

    // Review & approval queue (independent review + partner / EQCR sign-off).
    auditReviewQueue: (cid, { engagement_id = "", status = "" } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-review/queue${aarQs({ engagement_id, status })}`,

    auditReviewAction: (cid, entity, sid) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-review/${encodeURIComponent(entity)}/${encodeURIComponent(sid)}/action`,

    auditReviewItem: (cid, itemId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-review-queue/${encodeURIComponent(itemId)}`,

    auditReviewDecision: (cid, itemId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-review-queue/${encodeURIComponent(itemId)}/decision`,

    // Report archive — issued & superseded packs.
    auditArchive: (cid, { engagement_id = "", report_type = "", from = "", to = "", limit = 100, offset = 0 } = {}) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-archive${aarQs({ engagement_id, report_type, from, to, limit, offset })}`,

    auditArchiveVersions: (cid, reportId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-archive/${encodeURIComponent(reportId)}/versions`,

    auditArchiveItem: (cid, archiveId) =>
      `${AAR_BASE}/api/companies/${encodeURIComponent(cid)}/audit-archive/${encodeURIComponent(archiveId)}`
  };

  /* -------------------------------------------------------------------------
   * AAR_MERGE_HINTS — exact recipe to fold these into practitionerdashboard.js.
   * Paste this block (or run it from a boot script) after the existing const
   * declarations have executed.
   * ----------------------------------------------------------------------- */
  const AAR_MERGE_HINTS = `
/* ---- AAR MERGE RECIPE (do not execute inside this file) ----

// 1. Merge screen ids into PR_NAV:
Object.assign(PR_NAV, AAR_NAV);

// 2. Append the AAR parent group to the sidebar:
AAR_NAV_MENU.forEach((group) => PR_NAV_MENU.push(group));

// 3. Merge role policy into PR_SCREEN_POLICY:
Object.assign(PR_SCREEN_POLICY, AAR_SCREEN_POLICY);

// 4. Merge endpoint builders into ENDPOINTS (expose on window too, like the
//    existing file does at the end of its ENDPOINTS block):
Object.assign(ENDPOINTS, AAR_ENDPOINTS);
window.ENDPOINTS = ENDPOINTS;

// 5. Merge each AAR render function into runPractitionerScreenBinder's switch.
//    Add these cases alongside the existing ones (mirrors the existing
//    'case PR_NAV.workingPapers: await renderWorkingPapersScreen?.(me);' style):
//
//    case AAR_NAV.aarFinancialReports:  await renderAarFinancialReportsScreen?.(me); break;
//    case AAR_NAV.aarFinancialAnalysis: await renderAarFinancialAnalysisScreen?.(me); break;
//    case AAR_NAV.aarAuditEngagements:  await renderAarAuditEngagementsScreen?.(me); break;
//    case AAR_NAV.aarPlanning:          await renderAarPlanningScreen?.(me); break;
//    case AAR_NAV.aarMateriality:       await renderAarMaterialityScreen?.(me); break;
//    case AAR_NAV.aarRiskRegister:      await renderAarRiskRegisterScreen?.(me); break;
//    case AAR_NAV.aarWorkingPapers:     await renderAarWorkingPapersScreen?.(me); break;
//    case AAR_NAV.aarEvidence:          await renderAarEvidenceScreen?.(me); break;
//    case AAR_NAV.aarProcedures:        await renderAarProceduresScreen?.(me); break;
//    case AAR_NAV.aarFindings:          await renderAarFindingsScreen?.(me); break;
//    case AAR_NAV.aarConclusions:       await renderAarConclusionsScreen?.(me); break;
//    case AAR_NAV.aarAuditReports:      await renderAarAuditReportsScreen?.(me); break;
//    case AAR_NAV.aarManagementLetters: await renderAarManagementLettersScreen?.(me); break;
//    case AAR_NAV.aarReviewApproval:    await renderAarReviewApprovalScreen?.(me); break;
//    case AAR_NAV.aarArchive:           await renderAarArchiveScreen?.(me); break;
//
//    Alternatively, loop AAR_BINDER (defined in aar_screens.js) inside the
//    switch's default / before the default fallback:
//      if (AAR_BINDER[screen]) { await AAR_BINDER[screen]?.(me); return; }

// 6. Add the AAR screen titles to renderPractitionerScreenTitle's titles map
//    (and the subtitles map, if you want AAR subtitles in the header):
//    "aar-financial-reports": "Financial Reports",
//    "aar-financial-analysis": "Financial Analysis",
//    "aar-audit-engagements": "Audit Engagements",
//    "aar-planning": "Audit Planning",
//    "aar-materiality": "Materiality",
//    "aar-risk-register": "Risk & Materiality",
//    "aar-working-papers": "Working Papers",
//    "aar-evidence": "Audit Evidence",
//    "aar-procedures": "Procedures & Testing",
//    "aar-findings": "Findings & Adjustments",
//    "aar-conclusions": "Conclusions & Opinion",
//    "aar-audit-reports": "Audit Reports",
//    "aar-management-letters": "Management Letters",
//    "aar-review-approval": "Review & Approval",
//    "aar-archive": "Report Archive"
---- END AAR MERGE RECIPE ---- */`;

  /* -------------------------------------------------------------------------
   * AAR_TITLES / AAR_SUBTITLES — header copy per AAR screen. Read by the AAR
   * short-circuit at the top of renderPractitionerScreenTitle in
   * practitionerdashboard.js (set via bindText("header.dashboard_title", ...)).
   * ----------------------------------------------------------------------- */
  const AAR_TITLES = {
    "aar-financial-reports": "Financial Reports",
    "aar-financial-analysis": "Financial Analysis",
    "aar-audit-engagements": "Audit Engagements",
    "aar-planning": "Audit Planning",
    "aar-materiality": "Materiality",
    "aar-risk-register": "Risk & Materiality",
    "aar-working-papers": "Working Papers",
    "aar-evidence": "Audit Evidence",
    "aar-procedures": "Procedures & Testing",
    "aar-findings": "Findings & Adjustments",
    "aar-conclusions": "Conclusions & Opinion",
    "aar-audit-reports": "Audit Reports",
    "aar-management-letters": "Management Letters",
    "aar-review-approval": "Review & Approval",
    "aar-archive": "Report Archive"
  };

  const AAR_SUBTITLES = {
    "aar-financial-reports": "Compiled financial statements and disclosure drafts for the engagement.",
    "aar-financial-analysis": "Ratio, trend, and analytical-procedure review over the compiled FS.",
    "aar-audit-engagements": "Audit engagement register, stage tracking, and engagement team assignment.",
    "aar-planning": "Strategy, scope, approach, timeline, and reporting framework for the audit.",
    "aar-materiality": "Benchmark, overall and performance materiality determination.",
    "aar-risk-register": "Risk register: risk type, area, rating, response, and resolution status.",
    "aar-working-papers": "Schedules, reconciliations, and memos linked to audit procedures.",
    "aar-evidence": "Evidence inventory collected against each audit procedure.",
    "aar-procedures": "Audit procedures, assertions, sampling, and completion status.",
    "aar-findings": "Audit findings, proposed adjustments, and uncorrected misstatements.",
    "aar-conclusions": "Going concern, subsequent events, evidence sufficiency, and opinion type.",
    "aar-audit-reports": "Audit report drafts, authorisation, issue, and version history.",
    "aar-management-letters": "Management and representation letters, recipients, and status.",
    "aar-review-approval": "Independent review and partner / EQCR approval queue.",
    "aar-archive": "Issued, archived, and superseded audit reports and supporting packs."
  };

  /* -------------------------------------------------------------------------
   * Expose on window so practitionerdashboard.js and aar_screens.js can read
   * them. Mirrors how the existing file ends with window.ENDPOINTS = ENDPOINTS.
   * ----------------------------------------------------------------------- */
  root.AAR_NAV = AAR_NAV;
  root.AAR_NAV_MENU = AAR_NAV_MENU;
  root.AAR_SCREEN_POLICY = AAR_SCREEN_POLICY;
  root.AAR_ENDPOINTS = AAR_ENDPOINTS;
  root.AAR_TITLES = AAR_TITLES;
  root.AAR_SUBTITLES = AAR_SUBTITLES;
  root.AAR_MERGE_HINTS = AAR_MERGE_HINTS;
})(typeof window !== "undefined" ? window : this);
