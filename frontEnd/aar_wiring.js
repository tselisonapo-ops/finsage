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
 * The wraps are therefore in place before initPractitioner() runs on
 * DOMContentLoaded, so the first nav render and first screen bind see AAR.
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
  } catch (e) { warn("PR_NAV merge failed:", e && e.message); }

  try {
    if (typeof PR_NAV_MENU !== "undefined" && typeof AAR_NAV_MENU !== "undefined") {
      // dedupe: only push the AAR parent group once
      var already = PR_NAV_MENU.some(function (g) {
        return g && g.isParent && g.name === "Audit, Assurance & Reporting";
      });
      if (!already) {
        AAR_NAV_MENU.forEach(function (group) { PR_NAV_MENU.push(group); });
        merged.push("PR_NAV_MENU(+1 group)");
      }
    } else { warn("PR_NAV_MENU/AAR_NAV_MENU not present — nav group not appended"); }
  } catch (e) { warn("PR_NAV_MENU merge failed:", e && e.message); }

  try {
    if (typeof PR_SCREEN_POLICY !== "undefined" && typeof AAR_SCREEN_POLICY !== "undefined") {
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

  log("AAR frontend wired into practitionerdashboard");
})(typeof window !== "undefined" ? window : this);
