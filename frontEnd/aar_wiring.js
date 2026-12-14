/* =============================================================================
 * aar_wiring.js — folds the Audit, Assurance & Reporting (AAR) frontend into
 * the existing practitionerdashboard SPA WITHOUT editing practitionerdashboard.js.
 *
 * practitionerdashboard.js (loaded with `defer`, just before this file) defines
 * these top-level, mutable bindings in the shared global lexical scope:
 *   const API_BASE, const ENDPOINTS, const PR_NAV, const PR_NAV_MENU,
 *   const PR_SCREEN_POLICY, function canAccessPractitionerScreen,
 *   function bindText, async function runPractitionerScreenBinder,
 *   function renderPractitionerScreenTitle
 * Because they are `const` objects/arrays (mutable, not reassignable) and
 * `function` declarations (reassignable bindings), this file can:
 *   • Object.assign() the AAR screen ids / role policy / endpoints into them,
 *   • push() the AAR parent group into PR_NAV_MENU,
 *   • wrap runPractitionerScreenBinder so AAR screens render via AAR_BINDER,
 *   • wrap renderPractitionerScreenTitle so AAR screens show the right title.
 *
 * Load order (all `defer`, so they run in document order before DOMContentLoaded):
 *   practitionerdashboard.js → aar_navigation.js → aar_report_viewer.js
 *                            → aar_screens.js → aar_wiring.js
 *                            → aar_ai_screens.js
 * The wraps are therefore in place before initPractitioner() runs on
 * DOMContentLoaded, so the first nav render and first screen bind see AAR and AI.
 *
 * Idempotent: safe to include more than once (guarded by window.__AAR_WIRED__).
 * Defensive: every step is guarded so a missing AAR piece never breaks boot.
 * ============================================================================ */
(function (root) {
  "use strict";

  if (root.__AAR_WIRED__) return; // already wired — do not double-wrap
  root.__AAR_WIRED__ = true;

  function log() { try { console.info.apply(console, ["[AAR wiring]"].concat([].slice.call(arguments))); } catch (_) {} }
  function warn() { try { console.warn.apply(console, ["[AAR wiring]"].concat([].slice.call(arguments))); } catch (_) {} }

  /* -------------------------------------------------------------------------
   * AI_NAV and AI_NAV_MENU — navigation for AI Audit Intelligence screens.
   * These are separate from AAR nav since AI screens are a distinct module.
   * ----------------------------------------------------------------------- */
  const AI_NAV = {
    aiOverview: "aar-ai-overview",
    aiDataSources: "aar-ai-data-sources",
    aiDocuments: "aar-ai-document-centre",
    aiFinancialAnalysis: "aar-ai-financial-analysis",
    aiFindings: "aar-ai-findings",
    aiProcedures: "aar-ai-procedures",
    aiSampling: "aar-ai-sampling",
    aiSnapshots: "aar-ai-snapshots",
    aiHistory: "aar-ai-history"
  };

  const AI_NAV_MENU = [
    {
      name: "AI Audit Intelligence",
      isParent: true,
      children: [
        {
          name: "Overview",
          screen: "aar-ai-overview",
          desc: "Run analyses, review risk distribution and monitor the engagement's audit intelligence status.",
          visible: (me) => canAccessPractitionerScreen(me, "aar-ai-overview")
        },
        {
          name: "Data Sources",
          screen: "aar-ai-data-sources",
          desc: "Where the analytical data comes from and whether it reconciles before analysis.",
          visible: (me) => canAccessPractitionerScreen(me, "aar-ai-data-sources")
        },
        {
          name: "Document Centre",
          screen: "aar-ai-document-centre",
          desc: "Upload and parse external financial documents (Mode B).",
          visible: (me) => canAccessPractitionerScreen(me, "aar-ai-document-centre")
        },
        {
          name: "Financial Analysis",
          screen: "aar-ai-financial-analysis",
          desc: "Deterministic ratios and comparative analysis — every figure traces to records.",
          visible: (me) => canAccessPractitionerScreen(me, "aar-ai-financial-analysis")
        },
        {
          name: "Findings",
          screen: "aar-ai-findings",
          desc: "Every AI finding with its basis, suggested procedures and your review actions.",
          visible: (me) => canAccessPractitionerScreen(me, "aar-ai-findings")
        },
        {
          name: "Procedures",
          screen: "aar-ai-procedures",
          desc: "AI-generated procedure suggestions from findings — review, modify and assign.",
          visible: (me) => canAccessPractitionerScreen(me, "aar-ai-procedures")
        },
        {
          name: "Auditing Samples",
          screen: "aar-ai-sampling",
          desc: "Deterministic, reproducible samples over audit populations (ISA 530).",
          visible: (me) => canAccessPractitionerScreen(me, "aar-ai-sampling")
        },
        {
          name: "Data Snapshots",
          screen: "aar-ai-snapshots",
          desc: "Immutable versions of the analysed data population.",
          visible: (me) => canAccessPractitionerScreen(me, "aar-ai-snapshots")
        },
        {
          name: "Analysis History",
          screen: "aar-ai-history",
          desc: "Complete traceability: each run's tests, engine version, AI provider and outcome.",
          visible: (me) => canAccessPractitionerScreen(me, "aar-ai-history")
        }
      ]
    }
  ];

  /* -------------------------------------------------------------------------
   * Additional AI screen policy.
   * ----------------------------------------------------------------------- */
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

  /* -------------------------------------------------------------------------
   * AAR_TITLES / AAR_SUBTITLES — header copy for each AAR screen. Mirrors the
   * shape of the local `titles` / `subtitles` maps in renderPractitionerScreenTitle.
   * ----------------------------------------------------------------------- */
  var AAR_TITLES = {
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

  var AAR_SUBTITLES = {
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
   * 1. Merge the AAR constants into the SPA's own constants.
   *    PR_NAV / PR_SCREEN_POLICY / ENDPOINTS are const objects → Object.assign
   *    mutates them in place. PR_NAV_MENU is a const array → push mutates it.
   *    canAccessPractitionerScreen reads PR_SCREEN_POLICY live at call time,
   *    so the merged roles gate the AAR nav items with no extra wiring.
   * ----------------------------------------------------------------------- */
  var merged = [];
  try {
    if (typeof PR_NAV !== "undefined" && typeof AAR_NAV !== "undefined") {
      Object.assign(PR_NAV, AAR_NAV);
      merged.push("PR_NAV(+" + Object.keys(AAR_NAV).length + ")");
    } else { warn("PR_NAV/AAR_NAV not present — screen ids not merged"); }

    // Also merge AI_NAV
    if (typeof PR_NAV !== "undefined" && typeof AI_NAV !== "undefined") {
      Object.assign(PR_NAV, AI_NAV);
      merged.push("PR_NAV(+" + Object.keys(AI_NAV).length + " AI screens)");
    }
  } catch (e) { warn("PR_NAV merge failed:", e && e.message); }

  try {
    if (typeof PR_NAV_MENU !== "undefined" && typeof AAR_NAV_MENU !== "undefined") {
      // Insert BEFORE Manager Tools (or Partner Tools or Settings as fallback)
      var insertIdx = PR_NAV_MENU.findIndex(function (g) {
        return g && (g.name === "Manager Tools" || g.name === "Partner Tools" || g.name === "Settings");
      });
      // If we found a valid index, insert before it; otherwise append to end
      if (insertIdx <= 0) insertIdx = PR_NAV_MENU.length;

      // Check for duplicates and insert the group
      if (!PR_NAV_MENU.some(function (g) { return g && g.isParent && g.name === "Audit, Assurance & Reporting"; })) {
        AAR_NAV_MENU.forEach(function (group, idx) {
          PR_NAV_MENU.splice(insertIdx + idx, 0, group);
        });
        merged.push("PR_NAV_MENU(AAR:+" + AAR_NAV_MENU.length + " at position " + insertIdx + ")");
      }
    } else { warn("PR_NAV_MENU/AAR_NAV_MENU not present — nav group not appended"); }
  } catch (e) { warn("PR_NAV_MENU merge failed:", e && e.message); }

  // Also insert AI Navigation BEFORE Manager Tools
  try {
    if (typeof PR_NAV_MENU !== "undefined" && Array.isArray(AI_NAV_MENU)) {
      if (!PR_NAV_MENU.some(function (g) { return g && g.isParent && g.name === "AI Audit Intelligence"; })) {
        PR_NAV_MENU.splice(insertIdx, 0, AI_NAV_MENU[0]);
        merged.push("PR_NAV_MENU(AI:+1 group at position " + insertIdx + ")");
      }
    }
  } catch (e) { warn("AI_NAV_MENU insert failed:", e && e.message); }

  try {
    if (typeof PR_SCREEN_POLICY !== "undefined" && typeof AI_SCREEN_POLICY !== "undefined") {
      Object.assign(PR_SCREEN_POLICY, AAR_SCREEN_POLICY);
      merged.push("PR_SCREEN_POLICY(+" + Object.keys(AAR_SCREEN_POLICY).length + ")");
    } else { warn("PR_SCREEN_POLICY/AAR_SCREEN_POLICY not present — role policy not merged"); }
  } catch (e) { warn("PR_SCREEN_POLICY merge failed:", e && e.message); }

  try {
    if (typeof ENDPOINTS !== "undefined" && typeof AAR_ENDPOINTS !== "undefined") {
      Object.assign(ENDPOINTS, AAR_ENDPOINTS);
      try { root.ENDPOINTS = ENDPOINTS; } catch (_) {}
      merged.push("ENDPOINTS(+" + Object.keys(AAR_ENDPOINTS).length + ")");
    } else { warn("ENDPOINTS/AAR_ENDPOINTS not present — endpoint builders not merged"); }
  } catch (e) { warn("ENDPOINTS merge failed:", e && e.message); }

  if (merged.length) log("merged:", merged.join(", "));

  /* -------------------------------------------------------------------------
   * 2. Wrap runPractitionerScreenBinder so AAR screens render via AAR_BINDER.
   *    The original switch's default falls through to renderClientsScreen, so
   *    without this wrap every AAR screen would render the Clients screen.
   *    runPractitionerScreenBinder is an `async function` declaration (a
   *    reassignable global binding), so we save + reassign it.
   * ----------------------------------------------------------------------- */
  try {
    if (typeof runPractitionerScreenBinder === "function") {
      var origBinder = runPractitionerScreenBinder;
      runPractitionerScreenBinder = async function (screen, me) {
        if (typeof AAR_BINDER !== "undefined" && AAR_BINDER && AAR_BINDER[screen]) {
          try {
            await AAR_BINDER[screen](me);
          } catch (e) {
            console.error("[AAR wiring] render failed for", screen, e && e.message);
            // surface an inline error in the section so the user sees something
            try {
              var host = document.getElementById("screen-" + screen);
              if (host) host.innerHTML =
                '<div class="card p-6"><div class="panel-title">AAR screen error</div>' +
                '<div class="panel-subtitle mt-1">Could not render ' + String(screen) + '.</div>' +
                '<pre class="mt-4 text-xs text-rose-600 whitespace-pre-wrap">' +
                String(e && e.stack || e && e.message || e) + '</pre></div>';
            } catch (_) {}
          }
          return;
        }
        return origBinder(screen, me);
      };
      log("wrapped runPractitionerScreenBinder (AAR_BINDER first)");
    } else { warn("runPractitionerScreenBinder not found — AAR screens will not render"); }
  } catch (e) { warn("binder wrap failed:", e && e.message); }

  /* -------------------------------------------------------------------------
   * 3. Wrap renderPractitionerScreenTitle so AAR screens show the right header.
   *    The original builds a LOCAL titles map (AAR ids are absent → fallback
   *    "Practitioner Dashboard"). We call the original first (it also handles
   *    workspace_label etc.), then override the title/subtitle for AAR screens
   *    via the same bindText() helper the original uses ([data-bind="..."]).
   * ----------------------------------------------------------------------- */
  try {
    if (typeof renderPractitionerScreenTitle === "function") {
      var origTitle = renderPractitionerScreenTitle;
      renderPractitionerScreenTitle = function (screen, me) {
        // call original first so workspace_label + fallback title/subtitle are set
        var out = origTitle(screen, me);
        if (AAR_TITLES[screen] || AAR_SUBTITLES[screen]) {
          try {
            if (typeof bindText === "function") {
              if (AAR_TITLES[screen]) bindText("header.dashboard_title", AAR_TITLES[screen]);
              if (AAR_SUBTITLES[screen]) bindText("header.dashboard_subtitle", AAR_SUBTITLES[screen]);
            }
          } catch (_) {}
        }
        return out;
      };
      log("wrapped renderPractitionerScreenTitle (AAR titles)");
    } else { warn("renderPractitionerScreenTitle not found — AAR titles will use fallback"); }
  } catch (e) { warn("title wrap failed:", e && e.message); }

  /* -------------------------------------------------------------------------
   * 4. Expose the title maps (handy for debugging / future screens).
   * ----------------------------------------------------------------------- */
  root.AAR_TITLES = AAR_TITLES;
  root.AAR_SUBTITLES = AAR_SUBTITLES;

  /* -------------------------------------------------------------------------
   * 5. Define AI_ENDPOINTS for AI Audit Intelligence screens.
   * Mirrors the AAR-style endpoint builders using /ai-audit routes.
   * ----------------------------------------------------------------------- */
  const AI_BASE = (typeof API_BASE !== "undefined") ? API_BASE : "";

  function aiQs(params) {
    const sp = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v === undefined || v === null || v === "") return;
      sp.set(k, String(v));
    });
    const qs = sp.toString();
    return qs ? `?${qs}` : "";
  }

  const AI_ENDPOINTS = {
    // Overview and runs
    aiOverview: (cid, { engagement_id = "" } = {}) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/overview${aiQs({ engagement_id })}`,

    aiRuns: (cid, { engagement_id = "", limit = 100, offset = 0 } = {}) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/runs${aiQs({ engagement_id, limit, offset })}`,

    aiRun: (cid, runId, { engagement_id = "" } = {}) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/runs/${encodeURIComponent(runId)}${aiQs({ engagement_id })}`,

    // Data sources and documents
    aiDataSources: (cid, { engagement_id = "" } = {}) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/data-sources${aiQs({ engagement_id })}`,

    aiDocuments: (cid, { engagement_id = "", category = "" } = {}) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/documents${aiQs({ engagement_id, category })}`,

    aiDocumentReparse: (cid, docId) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/documents/${encodeURIComponent(docId)}/reparse`,

    // External snapshot
    aiExternalSnapshot: (cid) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/external-snapshot`,

    // Financial analysis
    aiFinancialAnalysis: (cid, { engagement_id = "", period_end = "", prior_period_ends = "" } = {}) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/financial-analysis${aiQs({ engagement_id, period_end, prior_period_ends })}`,

    // Findings and investigation
    aiFindings: (cid, { engagement_id = "", risk_rating = "", risk_category = "", review_status = "", limit = 300, offset = 0 } = {}) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/findings${aiQs({ engagement_id, risk_rating, risk_category, review_status, limit, offset })}`,

    aiFindingReview: (cid, findingId) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/findings/${encodeURIComponent(findingId)}/review`,

    // AAR conversion (risk, procedures, workpaper)
    aiConvertRisk: (cid, findingId) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/findings/${encodeURIComponent(findingId)}/convert-risk`,

    aiConvertProcedures: (cid, findingId) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/findings/${encodeURIComponent(findingId)}/convert-procedures`,

    aiWorkpaper: (cid, findingId) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/findings/${encodeURIComponent(findingId)}/workpaper`,

    // Snapshots and change monitoring
    aiSnapshots: (cid, { engagement_id = "" } = {}) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/snapshots${aiQs({ engagement_id })}`,

    aiSnapshotCompare: (cid, snapId) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/snapshots/${encodeURIComponent(snapId)}/compare`,

    aiChangeEvents: (cid, { engagement_id = "", unassessed = "" } = {}) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/change-events${aiQs({ engagement_id, unassessed })}`,

    aiChangeImpact: (cid, eventId) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/change-events/${encodeURIComponent(eventId)}/impact`,

    // Audit sampling
    aiSamples: (cid, { engagement_id = "" } = {}) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/samples${aiQs({ engagement_id })}`,

    aiSampleEvaluate: (cid, sampleId) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/samples/${encodeURIComponent(sampleId)}/evaluate`,

    aiSampleStatus: (cid, sampleId) =>
      `${AI_BASE}/api/companies/${encodeURIComponent(cid)}/ai-audit/samples/${encodeURIComponent(sampleId)}/status`,
  };

  // Expose AI_ENDPOINTS
  root.AI_ENDPOINTS = AI_ENDPOINTS;

  // Also merge into ENDPOINTS for consistency with AAR pattern
  try {
    if (typeof root.ENDPOINTS !== "undefined" && root.ENDPOINTS) {
      Object.assign(root.ENDPOINTS, AI_ENDPOINTS);
    }
  } catch (_) {}

  /* -------------------------------------------------------------------------
   * 6. Define AI titles and subtitles for the header.
   * ----------------------------------------------------------------------- */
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
    "aar-ai-overview": "Run analyses, review risk distribution and monitor the engagement's audit intelligence status.",
    "aar-ai-data-sources": "Where the analytical data comes from and whether it reconciles before analysis.",
    "aar-ai-document-centre": "Upload and parse external financial documents (Mode B). Files are stored engagement-scoped and hashed.",
    "aar-ai-financial-analysis": "Deterministic ratios and comparative analysis — every figure traces to the accounting records.",
    "aar-ai-revenue-risk": "Revenue recognition, cut-off and receivables indicators — risk indicators, not conclusions.",
    "aar-ai-expense-risk": "Expense understatement, depreciation, provisions, payroll and inventory indicators.",
    "aar-ai-journal-testing": "Manual journals, year-end entries, reversals, duplicates and statistical outliers.",
    "aar-ai-earnings-quality": "Cash conversion, accrual intensity, Beneish screening and multi-year trends.",
    "aar-ai-advanced-risk": "Going concern, related parties, estimates, bank and cash, concentration.",
    "aar-ai-findings": "Every AI finding with its basis, suggested procedures and your review actions.",
    "aar-ai-procedures": "AI-generated procedure suggestions from findings — review, modify and assign in the Procedures module.",
    "aar-ai-sampling": "Deterministic, reproducible samples over audit populations (ISA 530). Selection works and seed are stored for re-performance.",
    "aar-ai-snapshots": "Immutable versions of the analysed data population. Never overwritten — compare versions to detect accounting changes during the audit.",
    "aar-ai-history": "Complete traceability: each run's tests, engine version, AI provider and outcome."
  };

  root.AI_TITLES = AI_TITLES;
  root.AI_SUBTITLES = AI_SUBTITLES;

  // Also merge AI titles/subtitles into AAR_TITLES/AAR_SUBTITLES so the existing
  // renderPractitionerScreenTitle check picks them up (it checks window.AAR_TITLES)
  try {
    if (typeof root.AAR_TITLES !== "undefined" && root.AAR_TITLES) {
      Object.assign(root.AAR_TITLES, AI_TITLES);
    }
    if (typeof root.AAR_SUBTITLES !== "undefined" && root.AAR_SUBTITLES) {
      Object.assign(root.AAR_SUBTITLES, AI_SUBTITLES);
    }
  } catch (_) {}

  log("AAR frontend wired; AI screens & endpoints ready, titles merged into AAR_TITLES");
})(typeof window !== "undefined" ? window : this);
