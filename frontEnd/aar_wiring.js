/* =============================================================================
 * aar_wiring.js — folds the Audit, Assurance & Reporting (AAR) frontend into
 * the existing practitionerdashboard SPA WITHOUT editing practitionerdashboard.js.
 *
 * Load order (all `defer`, so they run in document order before DOMContentLoaded):
 *   practitionerdashboard.js → aar_navigation.js → aar_report_viewer.js
 *                            → aar_screens.js → aar_wiring.js
 *                            → aar_ai_screens.js
 * ============================================================================ */
(function (root) {
  "use strict";

  if (root.__AAR_WIRED__) return;
  root.__AAR_WIRED__ = true;

  function log() { try { console.info.apply(console, ["[AAR wiring]"].concat([].slice.call(arguments))); } catch (_) {} }
  function warn() { try { console.warn.apply(console, ["[AAR wiring]"].concat([].slice.call(arguments))); } catch (_) {} }

  /* -------------------------------------------------------------------------
   * AI Navigation & Config
   * ----------------------------------------------------------------------- */
  const AI_NAV = {
    aiOverview: "aar-ai-overview",
    aiDataSources: "aar-ai-data-sources",
    aiDocumentCentre: "aar-ai-document-centre",
    aiFinancialAnalysis: "aar-ai-financial-analysis",
    aiFindings: "aar-ai-findings",
    aiProcedures: "aar-ai-procedures",
    aiSampling: "aar-ai-sampling",
    aiSnapshots: "aar-ai-snapshots",
    aiHistory: "aar-ai-history"
  };

  const AI_NAV_MENU = [{
    name: "AI Audit Intelligence",
    isParent: true,
    children: [
      { name: "Overview", screen: AI_NAV.aiOverview, desc: "Status & analysis runs" },
      { name: "Data Sources", screen: AI_NAV.aiDataSources, desc: "Integrated & external data" },
      { name: "Document Centre", screen: AI_NAV.aiDocumentCentre, desc: "Uploads & parsing" },
      { name: "Financial Analysis", screen: AI_NAV.aiFinancialAnalysis, desc: "Deterministic ratios" },
      { name: "Findings", screen: AI_NAV.aiFindings, desc: "All AI findings" },
      { name: "Procedures", screen: AI_NAV.aiProcedures, desc: "Suggested procedures" },
      { name: "Auditing Samples", screen: AI_NAV.aiSampling, desc: "MUS & random samples" },
      { name: "Data Snapshots", screen: AI_NAV.aiSnapshots, desc: "Version control" },
      { name: "Analysis History", screen: AI_NAV.aiHistory, desc: "Traceability" }
    ]
  }];

  const AI_SCREEN_POLICY = {
    "aar-ai-overview": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "quality_control_reviewer", "admin", "owner"] },
    "aar-ai-data-sources": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "quality_control_reviewer", "admin", "owner"] },
    "aar-ai-document-centre": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] },
    "aar-ai-financial-analysis": { auth: "private", roles: ["fs_compiler", "audit_manager", "audit_partner", "engagement_partner", "quality_control_reviewer", "admin", "owner"] },
    "aar-ai-revenue-risk": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] },
    "aar-ai-expense-risk": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] },
    "aar-ai-journal-testing": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] },
    "aar-ai-earnings-quality": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] },
    "aar-ai-advanced-risk": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] },
    "aar-ai-findings": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] },
    "aar-ai-procedures": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] },
    "aar-ai-sampling": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] },
    "aar-ai-snapshots": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] },
    "aar-ai-history": { auth: "private", roles: ["audit_staff", "senior_associate", "audit_manager", "audit_partner", "engagement_partner", "admin", "owner"] }
  };

  const AI_TITLES = {
    "aar-ai-overview": "AI Audit Intelligence",
    "aar-ai-data-sources": "Audit Data Sources",
    "aar-ai-document-centre": "Document Centre",
    "aar-ai-financial-analysis": "AI Financial Analysis",
    "aar-ai-revenue-risk": "Revenue Risk",
    "aar-ai-expense-risk": "Expense Risk",
    "aar-ai-journal-testing": "Journal Entry Testing",
    "aar-ai-earnings-quality": "Earnings Quality",
    "aar-ai-advanced-risk": "Advanced Risk Analysis",
    "aar-ai-findings": "AI Findings",
    "aar-ai-procedures": "Suggested Audit Procedures",
    "aar-ai-sampling": "Audit Sampling",
    "aar-ai-snapshots": "Audit Data Snapshots",
    "aar-ai-history": "Analysis History"
  };

  const AI_SUBTITLES = {
    "aar-ai-overview": "Run analyses and monitor engagement risk indicators.",
    "aar-ai-data-sources": "Analytical data reconciliation.",
    "aar-ai-document-centre": "Upload and parse external financial documents.",
    "aar-ai-financial-analysis": "Deterministic ratios and comparative analysis.",
    "aar-ai-findings": "AI findings with basis and suggested procedures.",
    "aar-ai-procedures": "AI-generated procedure suggestions.",
    "aar-ai-sampling": "Deterministic, reproducible MUS/random samples.",
    "aar-ai-snapshots": "Immutable versions of analysed data.",
    "aar-ai-history": "Traceability: each run's tests and outcome."
  };

  /* -------------------------------------------------------------------------
   * 1. Constants Merge
   * ----------------------------------------------------------------------- */
  let counts = { nav: 0, menu: 0, policy: 0, endpoints: 0 };

  try {
    if (typeof PR_NAV !== "undefined") {
      if (typeof AAR_NAV !== "undefined") Object.assign(PR_NAV, AAR_NAV);
      Object.assign(PR_NAV, AI_NAV);
      counts.nav = Object.keys(AAR_NAV || {}).length + Object.keys(AI_NAV).length;
    }

    if (typeof PR_NAV_MENU !== "undefined") {
      const insertIdx = PR_NAV_MENU.findIndex(g => g && (g.name === "Manager Tools" || g.name === "Partner Tools" || g.name === "Settings"));
      const idx = insertIdx < 0 ? PR_NAV_MENU.length : insertIdx;

      if (typeof AAR_NAV_MENU !== "undefined" && !PR_NAV_MENU.some(g => g.name === "Audit, Assurance & Reporting")) {
        AAR_NAV_MENU.forEach((g, i) => PR_NAV_MENU.splice(idx + i, 0, g));
        counts.menu += AAR_NAV_MENU.length;
      }
      if (!PR_NAV_MENU.some(g => g.name === "AI Audit Intelligence")) {
        // Insert AI after AAR
        const aiIdx = PR_NAV_MENU.findIndex(g => g && (g.name === "Manager Tools" || g.name === "Partner Tools" || g.name === "Settings"));
        const targetIdx = aiIdx < 0 ? PR_NAV_MENU.length : aiIdx;
        AI_NAV_MENU.forEach((g, i) => PR_NAV_MENU.splice(targetIdx + i, 0, g));
        counts.menu += AI_NAV_MENU.length;
      }
    }

    if (typeof PR_SCREEN_POLICY !== "undefined") {
      if (typeof AAR_SCREEN_POLICY !== "undefined") Object.assign(PR_SCREEN_POLICY, AAR_SCREEN_POLICY);
      Object.assign(PR_SCREEN_POLICY, AI_SCREEN_POLICY);
      counts.policy = Object.keys(AAR_SCREEN_POLICY || {}).length + Object.keys(AI_SCREEN_POLICY).length;
    }

    if (typeof ENDPOINTS !== "undefined") {
      if (typeof AAR_ENDPOINTS !== "undefined") Object.assign(ENDPOINTS, AAR_ENDPOINTS);
      // AI Endpoints defined later or below
      counts.endpoints = Object.keys(AAR_ENDPOINTS || {}).length;
    }

    log(`Merged: NAV(+${counts.nav}), MENU(+${counts.menu}), POLICY(+${counts.policy})`);
  } catch (e) { warn("Merge failed:", e.message); }

  /* -------------------------------------------------------------------------
   * 2. Titles Merge (into AAR_TITLES for reuse)
   * ----------------------------------------------------------------------- */
  root.AI_NAV = AI_NAV;
  root.AI_TITLES = AI_TITLES;
  root.AI_SUBTITLES = AI_SUBTITLES;

  try {
    if (typeof root.AAR_TITLES !== "undefined") Object.assign(root.AAR_TITLES, AI_TITLES);
    if (typeof root.AAR_SUBTITLES !== "undefined") Object.assign(root.AAR_SUBTITLES, AI_SUBTITLES);
  } catch (_) {}

  /* -------------------------------------------------------------------------
   * 3. Endpoints Builder
   * ----------------------------------------------------------------------- */
  const AI_BASE = (typeof API_BASE !== "undefined") ? API_BASE : "";
  const aiQs = p => {
    const s = new URLSearchParams();
    Object.entries(p || {}).forEach(([k, v]) => v && s.set(k, String(v)));
    const q = s.toString(); return q ? `?${q}` : "";
  };

  const AI_ENDPOINTS = {
    aiOverview: (cid, p) => `${AI_BASE}/api/companies/${cid}/ai-audit/overview${aiQs(p)}`,
    aiRuns: (cid, p) => `${AI_BASE}/api/companies/${cid}/ai-audit/runs${aiQs(p)}`,
    aiRun: (cid, id, p) => `${AI_BASE}/api/companies/${cid}/ai-audit/runs/${id}${aiQs(p)}`,
    aiDataSources: (cid, p) => `${AI_BASE}/api/companies/${cid}/ai-audit/data-sources${aiQs(p)}`,
    aiDocuments: (cid, p) => `${AI_BASE}/api/companies/${cid}/ai-audit/documents${aiQs(p)}`,
    aiDocumentReparse: (cid, id) => `${AI_BASE}/api/companies/${cid}/ai-audit/documents/${id}/reparse`,
    aiExternalSnapshot: (cid) => `${AI_BASE}/api/companies/${cid}/ai-audit/external-snapshot`,
    aiFinancialAnalysis: (cid, p) => `${AI_BASE}/api/companies/${cid}/ai-audit/financial-analysis${aiQs(p)}`,
    aiFindings: (cid, p) => `${AI_BASE}/api/companies/${cid}/ai-audit/findings${aiQs(p)}`,
    aiFindingReview: (cid, id) => `${AI_BASE}/api/companies/${cid}/ai-audit/findings/${id}/review`,
    aiConvertRisk: (cid, id) => `${AI_BASE}/api/companies/${cid}/ai-audit/findings/${id}/convert-risk`,
    aiConvertProcedures: (cid, id) => `${AI_BASE}/api/companies/${cid}/ai-audit/findings/${id}/convert-procedures`,
    aiWorkpaper: (cid, id) => `${AI_BASE}/api/companies/${cid}/ai-audit/findings/${id}/workpaper`,
    aiSnapshots: (cid, p) => `${AI_BASE}/api/companies/${cid}/ai-audit/snapshots${aiQs(p)}`,
    aiSnapshotCompare: (cid, id) => `${AI_BASE}/api/companies/${cid}/ai-audit/snapshots/${id}/compare`,
    aiChangeEvents: (cid, p) => `${AI_BASE}/api/companies/${cid}/ai-audit/change-events${aiQs(p)}`,
    aiChangeImpact: (cid, id) => `${AI_BASE}/api/companies/${cid}/ai-audit/change-events/${id}/impact`,
    aiSamples: (cid, p) => `${AI_BASE}/api/companies/${cid}/ai-audit/samples${aiQs(p)}`,
    aiSampleEvaluate: (cid, id) => `${AI_BASE}/api/companies/${cid}/ai-audit/samples/${id}/evaluate`,
    aiSampleStatus: (cid, id) => `${AI_BASE}/api/companies/${cid}/ai-audit/samples/${id}/status`
  };

  root.AI_ENDPOINTS = AI_ENDPOINTS;
  if (typeof ENDPOINTS !== "undefined") Object.assign(ENDPOINTS, AI_ENDPOINTS);

  log("AAR/AI wiring complete.");
})(typeof window !== "undefined" ? window : this);
