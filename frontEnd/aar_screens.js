/* =============================================================================
 * aar_screens.js — render functions for the AAR screens.
 *
 * Additive module: defines one async render function per AAR screen plus a
 * central AAR_BINDER map (screen-id -> render fn) that gets merged into
 * runPractitionerScreenBinder's switch in practitionerdashboard.js.
 *
 * Conventions matched (observed in /upload/practitionerdashboard.js):
 *   - Each render fn receives `me` (the current user) and renders into the
 *     active screen section via document.getElementById("screen-<id>").
 *   - Fetching uses the app's apiFetch(url, options) helper, which injects
 *     the Authorization: Bearer <token> header from getAuthToken(). We assume
 *     apiFetch, escapeHtml, getAuthToken, canAccessPractitionerScreen and
 *     window.getPractitionerActiveEngagementId are all in global scope from
 *     practitionerdashboard.js (loaded first). If any are missing we degrade
 *     gracefully and surface an inline error panel.
 *   - Markup mirrors the existing "Deliverables Register" style: a `card p-6`
 *     toolbar with `panel-title` / `panel-subtitle` and `flex items-start
 *     justify-between gap-4 flex-wrap` action rows; KPI cards via
 *     `grid grid-cols-1 md:grid-cols-2 xl:grid-cols-N gap-4`; data tables via
 *     `data-table` wrapped in `overflow-x-auto`; buttons via `badge badge-slate`
 *     / `badge badge-brand`. Inputs use
 *     `rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm`.
 *   - Modals are built by aarOpenModal, which mirrors the existing `pr-modal`
 *     markup (backdrop + dialog + head + body + foot) but is self-contained
 *     so it does not depend on pre-baked HTML.
 *
 * Load order: after practitionerdashboard.js and aar_navigation.js.
 * ============================================================================ */

(function (root) {
  "use strict";

  /* -------------------------------------------------------------------------
   * Shared helpers
   * ----------------------------------------------------------------------- */

  // Defensive accessor for the app's authed fetch. Falls back to a thin
  // wrapper around window.fetch + getAuthToken so the screens still work if
  // apiFetch is not yet defined.
  async function aarFetch(url, options = {}) {
    if (typeof apiFetch === "function") return apiFetch(url, options);
    const token = (typeof getAuthToken === "function" && getAuthToken()) || "";
    const res = await fetch(url, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(options.headers || {})
      }
    });
    const text = await res.text();
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch (_) { json = null; }
    if (!res.ok) {
      const msg = (json && (json.error || (json.error && json.error.message))) || text || `HTTP ${res.status}`;
      throw new Error(typeof msg === "string" ? msg : `HTTP ${res.status}`);
    }
    return json;
  }

  // Defensive escape — mirrors the app's escapeHtml().
  function aarEsc(value) {
    if (typeof escapeHtml === "function") return escapeHtml(value);
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  // Resolve the active engagement id the same way the existing screens do,
  // restoring from sessionStorage when navigating directly to an AAR screen.
  function aarEngagementId() {
    let eid =
      (typeof window.getPractitionerActiveEngagementId === "function" && window.getPractitionerActiveEngagementId()) ||
      window.__PR_CONTEXT__?.engagementId ||
      window.__PR_ACTIVE_ENGAGEMENT_ID__ ||
      null;
    if (!eid && typeof window.restorePractitionerActiveEngagement === "function") {
      const restored = window.restorePractitionerActiveEngagement();
      eid = restored?.engagementId || null;
    }
    return eid || "";
  }

  function aarActiveEngagement() {
    if (window.__PR_CONTEXT__?.engagement) return window.__PR_CONTEXT__.engagement;
    try {
      const raw = sessionStorage.getItem("fs_pr_active_engagement");
      if (raw) return JSON.parse(raw)?.engagement || null;
    } catch (_) {}
    return null;
  }

  function aarCid(me) {
    return (
      window.__PR_ACTIVE_COMPANY_ID__ ||
      window.__PR_CONTEXT__?.companyId ||
      (me && (me.company_id || me.companyId)) ||
      localStorage.getItem("company_id") ||
      ""
    );
  }

  // Title-case a snake_case status / type for display.
  function aarPretty(value) {
    return String(value || "--")
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, (c) => c.toUpperCase());
  }

  // Extract list rows across backend envelopes ({ items }, { rows }, { data }).
  function aarExtractRows(json) {
    if (Array.isArray(json?.items)) return json.items;
    if (Array.isArray(json?.rows)) return json.rows;
    if (Array.isArray(json?.data)) return json.data;
    return [];
  }

  // Build the standard screen hero (title + subtitle + actions slot).
  function aarHero(title, subtitle, actionsHtml) {
    return `
      <div class="card p-6">
        <div class="flex items-start justify-between gap-4 flex-wrap">
          <div>
            <div class="panel-title" style="font-size: clamp(1.25rem, 2vw, 1.6rem);">${aarEsc(title)}</div>
            <div class="panel-subtitle mt-1">${aarEsc(subtitle)}</div>
          </div>
          <div class="flex items-center gap-2 flex-wrap">${actionsHtml || ""}</div>
        </div>
      </div>`;
  }

  // Standard "coming online" placeholder panel for the lighter screens.
  function aarPlaceholder(title, endpointName, blurb) {
    return `
      <div class="card p-6">
        <div class="panel-title">${aarEsc(title)}</div>
        <div class="panel-subtitle mt-1">${aarEsc(blurb || "This screen is coming online.")}</div>
        <div class="mt-4 rounded-xl border border-dashed border-slate-300 bg-slate-50 p-6 text-sm text-slate-600">
          <div class="flex items-center gap-2">
            <span class="inline-block h-2 w-2 rounded-full bg-amber-400"></span>
            <span class="font-medium text-slate-700">Data layer wired, UI in progress</span>
          </div>
          <div class="mt-2">
            Records will load from
            <code class="rounded bg-white px-1.5 py-0.5 text-xs border border-slate-200">AAR_ENDPOINTS.${aarEsc(endpointName)}</code>
            and render into this panel once the table builder is connected.
          </div>
        </div>
      </div>`;
  }

  /* -------------------------------------------------------------------------
   * aarBuildTable(headers, rows, opts)
   *   headers: string[]
   *   rows:    array of arrays; each cell may be raw HTML (already escaped by
   *            the caller) or a plain string.
   *   opts:    { emptyMessage, colSpan }
   * Mirrors the existing data-table markup (overflow-auto wrapper +
   * <table class="data-table">).
   * ----------------------------------------------------------------------- */
  function aarBuildTable(headers, rows, opts = {}) {
    const heads = Array.isArray(headers) ? headers : [];
    const body = Array.isArray(rows) ? rows : [];
    const emptyMessage = opts.emptyMessage || "No records found for the current engagement and filters.";
    const colSpan = opts.colSpan || heads.length || 1;

    const headHtml = heads.length
      ? `<thead><tr>${heads.map((h) => `<th>${aarEsc(h)}</th>`).join("")}</tr></thead>`
      : "";

    const bodyHtml = body.length
      ? `<tbody>${body
          .map((cells) => {
            const tds = (Array.isArray(cells) ? cells : [cells])
              .map((cell) => `<td>${cell == null ? "" : cell}</td>`)
              .join("");
            return `<tr>${tds}</tr>`;
          })
          .join("")}</tbody>`
      : `<tbody><tr><td colspan="${colSpan}">
            <div class="py-8 text-center text-sm text-slate-500">${aarEsc(emptyMessage)}</div>
          </td></tr></tbody>`;

    return `
      <div class="mt-4 overflow-x-auto">
        <table class="data-table">${headHtml}${bodyHtml}</table>
      </div>`;
  }

  /* -------------------------------------------------------------------------
   * aarOpenModal(title, bodyHtml, opts)
   *   opts: { footHtml, size, onMount(dialogEl), onClose }
   * Mounts a self-contained modal (mirrors `pr-modal` classes) and returns the
   * dialog element. Closes on backdrop click, the Close button, or Escape.
   * ----------------------------------------------------------------------- */
  function aarOpenModal(title, bodyHtml, opts = {}) {
    const host = document.body;
    const wrap = document.createElement("div");
    wrap.className = "pr-modal";
    wrap.setAttribute("role", "dialog");
    wrap.setAttribute("aria-modal", "true");
    wrap.setAttribute("aria-label", String(title || "Dialog"));

    const sizeClass = opts.size === "wide" ? "pr-modal__dialog--wide" : "";
    wrap.innerHTML = `
      <div class="pr-modal__backdrop" data-aar-modal-close="1"></div>
      <div class="pr-modal__dialog ${sizeClass}">
        <div class="pr-modal__head">
          <div>
            <h3 class="pr-modal__title">${aarEsc(title || "")}</h3>
          </div>
          <button type="button" class="badge badge-slate" data-aar-modal-close="1">Close</button>
        </div>
        <div class="pr-modal__body">${bodyHtml || ""}</div>
        ${opts.footHtml ? `<div class="pr-modal__foot">${opts.footHtml}</div>` : ""}
      </div>`;

    host.appendChild(wrap);
    // Remove the hidden class if the app's CSS hides .pr-modal by default.
    wrap.classList.remove("hidden");
    wrap.style.display = "flex";

    function close() {
      wrap.remove();
      document.removeEventListener("keydown", onKey);
      if (typeof opts.onClose === "function") opts.onClose();
    }
    function onKey(e) {
      if (e.key === "Escape") close();
    }
    wrap.querySelectorAll("[data-aar-modal-close]").forEach((el) =>
      el.addEventListener("click", close)
    );
    document.addEventListener("keydown", onKey);

    if (typeof opts.onMount === "function") {
      try { opts.onMount(wrap.querySelector(".pr-modal__body"), close); } catch (_) {}
    }
    return wrap;
  }

  /* =========================================================================
   * FULLY IMPLEMENTED SCREENS
   * Each: fetch via AAR_ENDPOINTS -> hero + action bar + KPI grid + data table
   * -> create/edit modal wired through aarOpenModal.
   * ====================================================================== */

  /* ---- Financial Reports -------------------------------------------------- */
  async function renderAarFinancialReportsScreen(me) {
    const host = document.getElementById("screen-aar-financial-reports");
    if (!host) { console.warn("screen-aar-financial-reports not found"); return; }

    const cid = aarCid(me);
    host.innerHTML = aarHero(
      "Financial Reports",
      "Compiled financial statements and disclosure drafts for the engagement.",
      `<button class="badge badge-slate" id="aarFinReportsRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarFinReportsAdd" type="button">Compile Report</button>`
    ) + `<div id="aarFinReportsBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading financial reports...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarFinReportsBody");
      try {
        const url = AAR_ENDPOINTS.financialReports(cid, { engagement_id: eid });
        const json = await aarFetch(url, { method: "GET" });
        const rows = aarExtractRows(json);
        const summary = json?.summary || { total: rows.length };

        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Total Reports</div><div class="mt-2 metric-number">${Number(summary.total || rows.length)}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Drafts</div><div class="mt-2 metric-number">${rows.filter((r) => /draft/i.test(r.status || "")).length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">In Review</div><div class="mt-2 metric-number">${rows.filter((r) => /review/i.test(r.status || "")).length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Finalised</div><div class="mt-2 metric-number">${rows.filter((r) => /final|issued|approved/i.test(r.status || "")).length}</div></div>
          </div>`;

        const table = aarBuildTable(
          ["Report", "Framework", "Period", "Status", "Updated", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc(r.report_name || r.title || "Untitled")}</div><div class="text-xs text-slate-500">${aarEsc(r.report_code || r.code || "")}</div>`,
            aarEsc(aarPretty(r.framework || "ifrs")),
            aarEsc(r.period || r.reporting_period || "--"),
            `<span class="wp-badge">${aarEsc(aarPretty(r.status || "draft"))}</span>`,
            aarEsc(r.updated_at || r.updated || "--"),
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-report-view="${aarEsc(r.id)}">View</button>
             <button class="px-3 py-1 text-xs bg-indigo-50 border rounded" data-aar-report-edit="${aarEsc(r.id)}">Edit</button>`
          ]),
          { emptyMessage: "No financial reports compiled yet for this engagement." }
        );

        body.innerHTML = `<div class="panel-title">Compiled Reports</div><div class="panel-subtitle mt-1">FS drafts, frameworks, and finalisation status.</div>${kpis}${table}`;
        bindRowActions();
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load financial reports.")}</div>`;
      }
    }

    function bindRowActions() {
      host.querySelectorAll("[data-aar-report-view]").forEach((btn) =>
        btn.addEventListener("click", () => renderAarReportViewer(btn.getAttribute("data-aar-report-view")))
      );
      host.querySelectorAll("[data-aar-report-edit]").forEach((btn) =>
        btn.addEventListener("click", () => openReportForm(btn.getAttribute("data-aar-report-edit")))
      );
    }

    function openReportForm(id) {
      aarOpenModal(id ? "Edit Financial Report" : "Compile Financial Report", `
        <form id="aarFinReportForm" class="space-y-4">
          <div>
            <label class="block text-sm font-medium text-slate-700 mb-1">Report name</label>
            <input name="report_name" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" placeholder="Statement of Financial Position 2025" />
          </div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label class="block text-sm font-medium text-slate-700 mb-1">Framework</label>
              <select name="framework" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                <option value="ifrs">IFRS</option><option value="ifrsm">IFRS for SMEs</option>
                <option value="ukgaap">UK GAAP</option><option value="usgaap">US GAAP</option>
              </select>
            </div>
            <div>
              <label class="block text-sm font-medium text-slate-700 mb-1">Reporting period</label>
              <input name="period" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" placeholder="FY2025" />
            </div>
          </div>
          <div id="aarFinReportMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarFinReportSave" type="button">Save</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarFinReportSave").addEventListener("click", async () => {
              const form = body.querySelector("#aarFinReportForm");
              const fd = new FormData(form);
              const payload = Object.fromEntries(fd.entries());
              payload.engagement_id = eid;
              try {
                const url = id
                  ? AAR_ENDPOINTS.financialReport(cid, id)
                  : AAR_ENDPOINTS.financialReports(cid, { engagement_id: eid });
                await aarFetch(url, {
                  method: id ? "PATCH" : "POST",
                  body: JSON.stringify(payload)
                });
                close(); load();
              } catch (err) {
                body.querySelector("#aarFinReportMsg").textContent = err?.message || "Save failed.";
                body.querySelector("#aarFinReportMsg").className = "text-sm text-red-600";
              }
            });
          }
        }
      );
    }

    host.querySelector("#aarFinReportsRefresh")?.addEventListener("click", load);
    host.querySelector("#aarFinReportsAdd")?.addEventListener("click", () => openReportForm(null));
    await load();
  }

  /* ---- Audit Engagements -------------------------------------------------- */
  async function renderAarAuditEngagementsScreen(me) {
    const host = document.getElementById("screen-aar-audit-engagements");
    if (!host) { console.warn("screen-aar-audit-engagements not found"); return; }

    const cid = aarCid(me);
    host.innerHTML = aarHero(
      "Audit Engagements",
      "Audit engagement register, stage tracking, and engagement team assignment.",
      `<input id="aarEngSearch" type="text" placeholder="Search engagements..." class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" />
       <button class="badge badge-slate" id="aarEngRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarEngAdd" type="button">New Engagement</button>`
    ) + `<div id="aarEngBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading audit engagements...</div></div>`;

    let filters = { q: "", status: "", stage: "" };

    async function load() {
      const body = document.getElementById("aarEngBody");
      try {
        const url = AAR_ENDPOINTS.auditEngagements(cid, filters);
        const json = await aarFetch(url, { method: "GET" });
        const rows = aarExtractRows(json);

        const stageCounts = rows.reduce((acc, r) => {
          const s = r.stage || r.workflow_stage || "unknown";
          acc[s] = (acc[s] || 0) + 1; return acc;
        }, {});
        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Total</div><div class="mt-2 metric-number">${rows.length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Planning</div><div class="mt-2 metric-number">${stageCounts.planning || 0}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Fieldwork</div><div class="mt-2 metric-number">${stageCounts.fieldwork || 0}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Issued</div><div class="mt-2 metric-number">${stageCounts.issued || 0}</div></div>
          </div>`;

        const table = aarBuildTable(
          ["Engagement", "Client", "Stage", "Partner", "Period", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc(r.engagement_name || r.name || "Unnamed")}</div><div class="text-xs text-slate-500">${aarEsc(r.engagement_code || r.code || "")}</div>`,
            aarEsc(r.client_name || r.customer_name || "--"),
            `<span class="wp-badge">${aarEsc(aarPretty(r.stage || r.workflow_stage || "planning"))}</span>`,
            aarEsc(r.partner_name || r.audit_partner_name || "--"),
            aarEsc(r.period || r.reporting_period || "--"),
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-eng-open="${aarEsc(r.id)}">Open</button>
             <button class="px-3 py-1 text-xs bg-indigo-50 border rounded" data-aar-eng-stage="${aarEsc(r.id)}">Stage</button>`
          ]),
          { emptyMessage: "No audit engagements found." }
        );

        body.innerHTML = `<div class="panel-title">Engagement Register</div><div class="panel-subtitle mt-1">Stage lifecycle: planning → fieldwork → evidence_review → completion → partner_approval → issued.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-eng-open]").forEach((b) =>
          b.addEventListener("click", () => openEngagement(b.getAttribute("data-aar-eng-open")))
        );
        body.querySelectorAll("[data-aar-eng-stage]").forEach((b) =>
          b.addEventListener("click", () => openStageModal(b.getAttribute("data-aar-eng-stage")))
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load audit engagements.")}</div>`;
      }
    }

    function openEngagement(id) {
      aarOpenModal("Audit Engagement", `<div id="aarEngDetail" class="text-sm text-slate-600">Loading...</div>`, {
        size: "wide",
        onMount: async (body) => {
          try {
            const json = await aarFetch(AAR_ENDPOINTS.auditEngagement(cid, id), { method: "GET" });
            const r = json?.engagement || json?.data || json || {};
            body.innerHTML = `
              <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div><div class="text-xs text-slate-500">Engagement</div><div class="font-medium">${aarEsc(r.engagement_name || r.name)}</div></div>
                <div><div class="text-xs text-slate-500">Stage</div><div class="font-medium">${aarEsc(aarPretty(r.stage || r.workflow_stage))}</div></div>
                <div><div class="text-xs text-slate-500">Partner</div><div class="font-medium">${aarEsc(r.partner_name || "--")}</div></div>
                <div><div class="text-xs text-slate-500">Period</div><div class="font-medium">${aarEsc(r.period || "--")}</div></div>
              </div>`;
          } catch (err) {
            body.innerHTML = `<div class="text-sm text-red-600">${aarEsc(err?.message || "Failed to load engagement.")}</div>`;
          }
        }
      });
    }

    function openStageModal(id) {
      const stages = ["planning", "fieldwork", "evidence_review", "completion", "partner_approval", "issued"];
      aarOpenModal("Update Workflow Stage", `
        <form id="aarStageForm" class="space-y-4">
          <label class="block text-sm font-medium text-slate-700">Stage</label>
          <select name="stage" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
            ${stages.map((s) => `<option value="${s}">${aarEsc(aarPretty(s))}</option>`).join("")}
          </select>
          <div id="aarStageMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarStageSave" type="button">Update</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarStageSave").addEventListener("click", async () => {
              const stage = body.querySelector("[name=stage]").value;
              try {
                await aarFetch(AAR_ENDPOINTS.auditEngagementStage(cid, id), {
                  method: "POST", body: JSON.stringify({ stage })
                });
                close(); load();
              } catch (err) {
                body.querySelector("#aarStageMsg").textContent = err?.message || "Update failed.";
                body.querySelector("#aarStageMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    function openEngagementForm() {
      aarOpenModal("New Audit Engagement", `
        <form id="aarEngForm" class="space-y-4">
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Engagement name</label>
            <input name="engagement_name" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" required /></div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Client</label>
              <input name="client_name" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Reporting period</label>
              <input name="period" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" placeholder="FY2025" /></div>
          </div>
          <div id="aarEngFormMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarEngFormSave" type="button">Create</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarEngFormSave").addEventListener("click", async () => {
              const fd = new FormData(body.querySelector("#aarEngForm"));
              try {
                await aarFetch(AAR_ENDPOINTS.auditEngagements(cid, {}), {
                  method: "POST", body: JSON.stringify(Object.fromEntries(fd.entries()))
                });
                close(); load();
              } catch (err) {
                body.querySelector("#aarEngFormMsg").textContent = err?.message || "Create failed.";
                body.querySelector("#aarEngFormMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    host.querySelector("#aarEngRefresh")?.addEventListener("click", load);
    host.querySelector("#aarEngAdd")?.addEventListener("click", openEngagementForm);
    host.querySelector("#aarEngSearch")?.addEventListener("input", (e) => {
      filters.q = e.target.value || "";
      clearTimeout(window.__aarEngSearchTO__);
      window.__aarEngSearchTO__ = setTimeout(load, 250);
    });
    await load();
  }

  /* ---- Findings & Adjustments -------------------------------------------- */
  async function renderAarFindingsScreen(me) {
    const host = document.getElementById("screen-aar-findings");
    if (!host) { console.warn("screen-aar-findings not found"); return; }

    const cid = aarCid(me);
    host.innerHTML = aarHero(
      "Findings & Adjustments",
      "Audit findings, proposed adjustments, and uncorrected misstatements.",
      `<button class="badge badge-slate" id="aarFindingsRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarFindingsAdd" type="button">Log Finding</button>`
    ) + `<div id="aarFindingsBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading findings...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarFindingsBody");
      if (!eid) { body.innerHTML = aarRequireEngagementMessage(); return; }
      try {
        const url = AAR_ENDPOINTS.auditFindings(cid, { engagement_id: eid });
        const json = await aarFetch(url, { method: "GET" });
        const rows = aarExtractRows(json);
        const sevClass = (s) => /critical|high/i.test(s) ? "is-danger" : /medium/i.test(s) ? "is-warning" : "is-good";

        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Total</div><div class="mt-2 metric-number">${rows.length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">High / Critical</div><div class="mt-2 metric-number">${rows.filter((r) => /critical|high/i.test(r.severity || "")).length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Open</div><div class="mt-2 metric-number">${rows.filter((r) => /open|pending/i.test(r.status || "")).length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Cleared</div><div class="mt-2 metric-number">${rows.filter((r) => /cleared|resolved|closed/i.test(r.status || "")).length}</div></div>
          </div>`;

        const table = aarBuildTable(
          ["Finding", "Type", "Severity", "Status", "Procedure", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc(r.description || r.title || "Untitled").slice(0, 80)}${(r.description || "").length > 80 ? "..." : ""}</div>`,
            aarEsc(aarPretty(r.finding_type || "control")),
            `<span class="wp-badge ${sevClass(r.severity)}">${aarEsc(aarPretty(r.severity || "low"))}</span>`,
            `<span class="wp-badge">${aarEsc(aarPretty(r.status || "open"))}</span>`,
            aarEsc(r.procedure_id || "--"),
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-finding-edit="${aarEsc(r.id)}">Edit</button>
             <button class="px-3 py-1 text-xs bg-amber-50 border rounded" data-aar-finding-status="${aarEsc(r.id)}">Status</button>`
          ]),
          { emptyMessage: "No findings recorded for this engagement." }
        );

        body.innerHTML = `<div class="panel-title">Findings Register</div><div class="panel-subtitle mt-1">Linked to audit procedures; adjustments proposed against each finding.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-finding-edit]").forEach((b) =>
          b.addEventListener("click", () => openFindingForm(b.getAttribute("data-aar-finding-edit")))
        );
        body.querySelectorAll("[data-aar-finding-status]").forEach((b) =>
          b.addEventListener("click", () => openStatusForm(b.getAttribute("data-aar-finding-status")))
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load findings.")}</div>`;
      }
    }

    function openFindingForm(id) {
      aarOpenModal(id ? "Edit Finding" : "Log Finding", `
        <form id="aarFindingForm" class="space-y-4">
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Type</label>
              <select name="finding_type" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                <option value="control">Control</option><option value="substantive">Substantive</option>
                <option value="misstatement">Misstatement</option><option value="exception">Exception</option>
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Severity</label>
              <select name="severity" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                <option value="low">Low</option><option value="medium">Medium</option>
                <option value="high">High</option><option value="critical">Critical</option>
              </select></div>
          </div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Description</label>
            <textarea name="description" rows="4" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" required></textarea></div>
          <div id="aarFindingMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarFindingSave" type="button">Save</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarFindingSave").addEventListener("click", async () => {
              const fd = new FormData(body.querySelector("#aarFindingForm"));
              const payload = Object.fromEntries(fd.entries());
              payload.engagement_id = eid;
              try {
                const url = id ? AAR_ENDPOINTS.auditFinding(cid, id) : AAR_ENDPOINTS.auditFindings(cid, { engagement_id: eid });
                await aarFetch(url, { method: id ? "PATCH" : "POST", body: JSON.stringify(payload) });
                close(); load();
              } catch (err) {
                body.querySelector("#aarFindingMsg").textContent = err?.message || "Save failed.";
                body.querySelector("#aarFindingMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    function openStatusForm(id) {
      aarOpenModal("Update Finding Status", `
        <form class="space-y-4">
          <label class="block text-sm font-medium text-slate-700">Status</label>
          <select name="status" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
            <option value="open">Open</option><option value="in_review">In review</option>
            <option value="cleared">Cleared</option><option value="resolved">Resolved</option>
          </select>
          <div id="aarFindingStatusMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarFindingStatusSave" type="button">Update</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarFindingStatusSave").addEventListener("click", async () => {
              const status = body.querySelector("[name=status]").value;
              try {
                await aarFetch(AAR_ENDPOINTS.auditFindingStatus(cid, id), { method: "POST", body: JSON.stringify({ status }) });
                close(); load();
              } catch (err) {
                body.querySelector("#aarFindingStatusMsg").textContent = err?.message || "Update failed.";
                body.querySelector("#aarFindingStatusMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    host.querySelector("#aarFindingsRefresh")?.addEventListener("click", load);
    host.querySelector("#aarFindingsAdd")?.addEventListener("click", () => openFindingForm(null));
    await load();
  }

  /* ---- Audit Reports ------------------------------------------------------ */
  async function renderAarAuditReportsScreen(me) {
    const host = document.getElementById("screen-aar-audit-reports");
    if (!host) { console.warn("screen-aar-audit-reports not found"); return; }

    const cid = aarCid(me);
    host.innerHTML = aarHero(
      "Audit Reports",
      "Audit report drafts, authorisation, issue, and version history.",
      `<button class="badge badge-slate" id="aarReportsRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarReportsAdd" type="button">New Report</button>`
    ) + `<div id="aarReportsBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading audit reports...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarReportsBody");
      try {
        const url = AAR_ENDPOINTS.auditReports(cid, { engagement_id: eid });
        const json = await aarFetch(url, { method: "GET" });
        const rows = aarExtractRows(json);

        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Total</div><div class="mt-2 metric-number">${rows.length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Drafts</div><div class="mt-2 metric-number">${rows.filter((r) => /draft/i.test(r.status || "")).length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Authorised</div><div class="mt-2 metric-number">${rows.filter((r) => /authorised|approved/i.test(r.status || "")).length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Issued</div><div class="mt-2 metric-number">${rows.filter((r) => /issued/i.test(r.status || "")).length}</div></div>
          </div>`;

        const table = aarBuildTable(
          ["Report", "Type", "Opinion", "Status", "Version", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc(r.report_title || r.title || "Untitled")}</div>`,
            aarEsc(aarPretty(r.report_type || "audit")),
            aarEsc(aarPretty(r.opinion_type || "unqualified")),
            `<span class="wp-badge">${aarEsc(aarPretty(r.status || "draft"))}</span>`,
            aarEsc(r.version || "v1"),
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-report-view="${aarEsc(r.id)}">View</button>
             <button class="px-3 py-1 text-xs bg-emerald-50 border rounded" data-aar-report-authorise="${aarEsc(r.id)}">Authorise</button>
             <button class="px-3 py-1 text-xs bg-violet-50 border rounded" data-aar-report-issue="${aarEsc(r.id)}">Issue</button>`
          ]),
          { emptyMessage: "No audit reports drafted for this engagement." }
        );

        body.innerHTML = `<div class="panel-title">Audit Report Register</div><div class="panel-subtitle mt-1">Authorise (partner) then issue (partner/engagement) to archive.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-report-view]").forEach((b) =>
          b.addEventListener("click", () => renderAarReportViewer(b.getAttribute("data-aar-report-view")))
        );
        body.querySelectorAll("[data-aar-report-authorise]").forEach((b) =>
          b.addEventListener("click", () => reportAction(b.getAttribute("data-aar-report-authorise"), "authorise"))
        );
        body.querySelectorAll("[data-aar-report-issue]").forEach((b) =>
          b.addEventListener("click", () => reportAction(b.getAttribute("data-aar-report-issue"), "issue"))
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load audit reports.")}</div>`;
      }
    }

    async function reportAction(id, action) {
      try {
        const url = action === "authorise"
          ? AAR_ENDPOINTS.auditReportAuthorise(cid, id)
          : AAR_ENDPOINTS.auditReportIssue(cid, id);
        await aarFetch(url, { method: "POST", body: JSON.stringify({ engagement_id: eid }) });
        await load();
      } catch (err) {
        alert(err?.message || `${action} failed`);
      }
    }

    function openReportForm() {
      aarOpenModal("New Audit Report", `
        <form id="aarReportForm" class="space-y-4">
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Report title</label>
            <input name="report_title" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" required /></div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Type</label>
              <select name="report_type" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                <option value="audit">Audit</option><option value="review">Review</option>
                <option value="agreed_upon">Agreed-upon procedures</option>
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Opinion</label>
              <select name="opinion_type" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                <option value="unmodified">Unmodified</option><option value="qualified">Qualified</option>
                <option value="adverse">Adverse</option><option value="disclaimer">Disclaimer</option>
              </select></div>
          </div>
          <div id="aarReportMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarReportSave" type="button">Create</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarReportSave").addEventListener("click", async () => {
              const fd = new FormData(body.querySelector("#aarReportForm"));
              const payload = Object.fromEntries(fd.entries());
              payload.engagement_id = eid;
              try {
                await aarFetch(AAR_ENDPOINTS.auditReports(cid, { engagement_id: eid }), { method: "POST", body: JSON.stringify(payload) });
                close(); load();
              } catch (err) {
                body.querySelector("#aarReportMsg").textContent = err?.message || "Create failed.";
                body.querySelector("#aarReportMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    host.querySelector("#aarReportsRefresh")?.addEventListener("click", load);
    host.querySelector("#aarReportsAdd")?.addEventListener("click", openReportForm);
    await load();
  }

  /* ---- Report Archive ----------------------------------------------------- */
  async function renderAarArchiveScreen(me) {
    const host = document.getElementById("screen-aar-archive");
    if (!host) { console.warn("screen-aar-archive not found"); return; }

    const cid = aarCid(me);
    host.innerHTML = aarHero(
      "Report Archive",
      "Issued, archived, and superseded audit reports and supporting packs.",
      `<input id="aarArchiveSearch" type="text" placeholder="Search archive..." class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" />
       <button class="badge badge-slate" id="aarArchiveRefresh" type="button">Refresh</button>`
    ) + `<div id="aarArchiveBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading archive...</div></div>`;

    let filters = { q: "", report_type: "" };

    async function load() {
      const body = document.getElementById("aarArchiveBody");
      try {
        const url = AAR_ENDPOINTS.auditArchive(cid, filters);
        const json = await aarFetch(url, { method: "GET" });
        const rows = aarExtractRows(json);

        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Archived Reports</div><div class="mt-2 metric-number">${rows.length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Superseded</div><div class="mt-2 metric-number">${rows.filter((r) => /supersed/i.test(r.status || r.archive_status || "")).length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Current</div><div class="mt-2 metric-number">${rows.filter((r) => /current|issued/i.test(r.status || r.archive_status || "")).length}</div></div>
          </div>`;

        const table = aarBuildTable(
          ["Report", "Type", "Engagement", "Issued", "Status", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc(r.report_title || r.title || "Untitled")}</div><div class="text-xs text-slate-500">${aarEsc(r.archive_ref || r.reference || "")}</div>`,
            aarEsc(aarPretty(r.report_type || "audit")),
            aarEsc(r.engagement_name || r.engagement_code || "--"),
            aarEsc(r.issued_at || r.issued_date || "--"),
            `<span class="wp-badge">${aarEsc(aarPretty(r.archive_status || r.status || "archived"))}</span>`,
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-archive-view="${aarEsc(r.id)}">View</button>
             <button class="px-3 py-1 text-xs bg-slate-50 border rounded" data-aar-archive-versions="${aarEsc(r.id)}">Versions</button>`
          ]),
          { emptyMessage: "Archive is empty." }
        );

        body.innerHTML = `<div class="panel-title">Archive Register</div><div class="panel-subtitle mt-1">Read-only history of issued and superseded reports.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-archive-view]").forEach((b) =>
          b.addEventListener("click", () => renderAarReportViewer(b.getAttribute("data-aar-archive-view")))
        );
        body.querySelectorAll("[data-aar-archive-versions]").forEach((b) =>
          b.addEventListener("click", () => openVersions(b.getAttribute("data-aar-archive-versions")))
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load archive.")}</div>`;
      }
    }

    function openVersions(id) {
      aarOpenModal("Version History", `<div id="aarVersionsBody" class="text-sm text-slate-600">Loading...</div>`, {
        size: "wide",
        onMount: async (body) => {
          try {
            const verUrl = typeof AAR_ENDPOINTS.auditArchiveVersions === "function"
              ? AAR_ENDPOINTS.auditArchiveVersions(cid, id)
              : AAR_ENDPOINTS.auditReportVersions(cid, id);
            const json = await aarFetch(verUrl, { method: "GET" });
            const rows = Array.isArray(json?.versions) ? json.versions : aarExtractRows(json);
            body.innerHTML = aarBuildTable(
              ["Version", "Hash", "Reason", "Archived"],
              rows.map((r) => [
                aarEsc(r.version_no ? `v${r.version_no}` : (r.version || "v1")),
                `<code class="text-xs">${aarEsc((r.content_hash || "--").slice(0, 12))}</code>`,
                aarEsc(r.reason || r.status || "--"),
                aarEsc(r.archived_at || r.issued_at || "--")
              ]),
              { emptyMessage: "No prior versions." }
            );
          } catch (err) {
            body.innerHTML = `<div class="text-sm text-red-600">${aarEsc(err?.message || "Failed to load versions.")}</div>`;
          }
        }
      });
    }

    host.querySelector("#aarArchiveRefresh")?.addEventListener("click", load);
    host.querySelector("#aarArchiveSearch")?.addEventListener("input", (e) => {
      filters.q = e.target.value || "";
      clearTimeout(window.__aarArchiveSearchTO__);
      window.__aarArchiveSearchTO__ = setTimeout(load, 250);
    });
    await load();
  }

  /* =========================================================================
   * SHARED ENGAGEMENT BAR HELPER FOR ENGAGEMENT-SCOPED AAR SCREENS
   * ====================================================================== */
  async function aarMountEngagementBar(host, cid, onChange) {
    const bar = document.createElement("div");
    bar.className = "card p-4 flex items-center justify-between gap-4 flex-wrap";
    bar.innerHTML = `
      <div class="flex items-center gap-3 flex-wrap">
        <span class="text-xs font-semibold uppercase tracking-[0.08em] text-slate-500">Audit Engagement</span>
        <select id="aarActiveEngSelect" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm min-w-[260px]">
          <option value="">Loading engagements...</option>
        </select>
      </div>
      <div class="text-xs text-slate-500" id="aarActiveEngHint">Select an engagement to load and record items.</div>`;
    host.insertBefore(bar, host.children[1] || null);

    const sel = bar.querySelector("#aarActiveEngSelect");
    let currentEid = aarEngagementId();
    const activeEng = aarActiveEngagement();

    let rows = [];
    try {
      const json = await aarFetch(AAR_ENDPOINTS.auditEngagements(cid, {}), { method: "GET" });
      rows = aarExtractRows(json);
    } catch (_) {
      rows = [];
    }

    // Fallback to the main practitioner engagements endpoint so engagements selected
    // in Engagements Overview are always listed even if audit-engagements is empty/filtered.
    if (!rows.length && cid) {
      try {
        const baseUrl = (typeof ENDPOINTS !== "undefined" && typeof ENDPOINTS.engagements === "function")
          ? ENDPOINTS.engagements(cid)
          : `${(typeof API_BASE !== "undefined" ? API_BASE : "")}/api/companies/${encodeURIComponent(cid)}/engagements`;
        const json2 = await aarFetch(baseUrl, { method: "GET" });
        rows = aarExtractRows(json2);
      } catch (_) {}
    }

    // Preserve any already-selected engagement (e.g. from Engagements Overview) even if
    // the list call didn't return it.
    if (currentEid && !rows.some((r) => String(r.id) === String(currentEid))) {
      rows = [
        activeEng && String(activeEng.id) === String(currentEid)
          ? activeEng
          : { id: Number(currentEid), engagement_name: `Engagement #${currentEid}` },
        ...rows
      ];
    }

    if (!currentEid && rows.length === 1) {
      currentEid = rows[0].id;
      if (typeof window.setPractitionerActiveEngagement === "function") {
        window.setPractitionerActiveEngagement(rows[0]);
      }
    }

    if (!rows.length) {
      sel.innerHTML = `<option value="">No engagements found</option>`;
      return currentEid || "";
    }

    sel.innerHTML = `<option value="">Select an audit engagement...</option>` +
      rows.map((r) => {
        const label = `${r.engagement_name || r.title || r.name || "Engagement #" + r.id}${r.period || r.reporting_period ? " (" + (r.period || r.reporting_period) + ")" : ""}`;
        const selected = String(r.id) === String(currentEid) ? " selected" : "";
        return `<option value="${aarEsc(r.id)}"${selected}>${aarEsc(label)}</option>`;
      }).join("");

    sel.addEventListener("change", () => {
      const picked = rows.find((r) => String(r.id) === String(sel.value));
      if (picked && typeof window.setPractitionerActiveEngagement === "function") {
        window.setPractitionerActiveEngagement(picked);
      }
      onChange(sel.value);
    });

    return sel.value || currentEid || "";
  }

  function aarRequireEngagementMessage() {
    return `<div class="py-6 text-center text-sm text-slate-500">Select an audit engagement above to view and manage records.</div>`;
  }

  /* =========================================================================
   * WIRED AAR SCREENS (ALL 10 REMAINING WORKFLOW SCREENS)
   * ====================================================================== */

  /* ---- Financial Analysis ------------------------------------------------ */
  async function renderAarFinancialAnalysisScreen(me) {
    const host = document.getElementById("screen-aar-financial-analysis");
    if (!host) return;
    const cid = aarCid(me);
    const defaultTargetCid = window.__PR_ACTIVE_TARGET_COMPANY_ID__ || cid;
    const defaultPeriodEnd = new Date().toISOString().slice(0, 10);

    host.innerHTML = aarHero(
      "Financial Analysis",
      "Ratio, trend, and analytical-procedure review over the compiled FS.",
      `<input id="aarFaTargetCid" type="number" value="${aarEsc(defaultTargetCid)}" placeholder="Client company ID" class="w-36 rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" />
       <input id="aarFaPeriodEnd" type="date" value="${aarEsc(defaultPeriodEnd)}" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" />
       <button class="badge badge-slate" id="aarFinAnalysisRefresh" type="button">Run Analysis</button>`
    ) + `<div id="aarFinAnalysisBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading financial analysis...</div></div>`;

    async function load() {
      const body = document.getElementById("aarFinAnalysisBody");
      const targetCid = host.querySelector("#aarFaTargetCid")?.value || defaultTargetCid;
      const periodEnd = host.querySelector("#aarFaPeriodEnd")?.value || defaultPeriodEnd;
      try {
        const [faRes, ratioRes] = await Promise.all([
          aarFetch(AAR_ENDPOINTS.financialAnalysis(cid, { target_company_id: targetCid, period_end: periodEnd }), { method: "GET" }),
          typeof AAR_ENDPOINTS.ratioAnalysis === "function"
            ? aarFetch(AAR_ENDPOINTS.ratioAnalysis(cid, { target_company_id: targetCid, period_end: periodEnd }), { method: "GET" }).catch(() => ({}))
            : Promise.resolve({})
        ]);
        const movements = Array.isArray(faRes?.movements) ? faRes.movements : [];
        const ratios = ratioRes?.ratios && typeof ratioRes.ratios === "object"
          ? Object.entries(ratioRes.ratios)
          : [];
        const ratioCards = ratios.length
          ? `<div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4 mb-6">${ratios.slice(0, 8).map(([k, v]) =>
              `<div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">${aarEsc(aarPretty(k))}</div><div class="mt-2 metric-number">${aarEsc(v == null ? "--" : (typeof v === "number" ? v.toFixed(2) : v))}</div></div>`
            ).join("")}</div>`
          : "";
        const movTable = aarBuildTable(
          ["Account", "Current", "Prior", "Variance", "% Change"],
          movements.map((m) => [
            `<div class="font-semibold">${aarEsc(m.account_name || m.account || m.code || "--")}</div>`,
            aarEsc(m.current ?? m.balance ?? "--"),
            aarEsc(m.prior ?? "--"),
            aarEsc(m.variance ?? m.change ?? "--"),
            aarEsc(m.pct_change ?? "--")
          ]),
          { emptyMessage: "No movement variances returned for this period and client company." }
        );
        body.innerHTML = `<div class="panel-title">Analytical Review</div><div class="panel-subtitle mt-1">Key ratios and period-over-period movements for company #${aarEsc(targetCid)} as at ${aarEsc(periodEnd)}.</div>${ratioCards}${movTable}`;
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load financial analysis.")}</div>`;
      }
    }

    host.querySelector("#aarFinAnalysisRefresh")?.addEventListener("click", load);
    await load();
  }

  /* ---- Audit Planning ---------------------------------------------------- */
  async function renderAarPlanningScreen(me) {
    const host = document.getElementById("screen-aar-planning");
    if (!host) return;
    const cid = aarCid(me);

    host.innerHTML = aarHero(
      "Audit Planning",
      "Strategy, scope, approach, timeline, and reporting framework for the audit.",
      `<button class="badge badge-slate" id="aarPlanningRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarPlanningAdd" type="button">New Plan</button>`
    ) + `<div id="aarPlanningBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading audit plans...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarPlanningBody");
      if (!eid) { body.innerHTML = aarRequireEngagementMessage(); return; }
      try {
        const json = await aarFetch(AAR_ENDPOINTS.auditPlans(cid, { engagement_id: eid }), { method: "GET" });
        const rows = aarExtractRows(json);
        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-4 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Total Plans</div><div class="mt-2 metric-number">${rows.length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Draft</div><div class="mt-2 metric-number">${rows.filter((r) => (r.plan_status || r.status) === "draft").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Reviewed</div><div class="mt-2 metric-number">${rows.filter((r) => (r.plan_status || r.status) === "reviewed").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Approved</div><div class="mt-2 metric-number">${rows.filter((r) => (r.plan_status || r.status) === "approved").length}</div></div>
          </div>`;
        const table = aarBuildTable(
          ["Framework", "Strategy", "Scope", "Approach", "Status", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc(r.reporting_framework || "IFRS")}</div><div class="text-xs text-slate-500">v${aarEsc(r.version_no || 1)}</div>`,
            aarEsc((r.strategy || "--").slice(0, 80)),
            aarEsc((r.scope || "--").slice(0, 80)),
            aarEsc((r.approach || "--").slice(0, 60)),
            `<span class="wp-badge">${aarEsc(aarPretty(r.plan_status || r.status || "draft"))}</span>`,
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-plan-edit="${aarEsc(r.id)}">Edit</button>
             <button class="px-3 py-1 text-xs bg-emerald-50 border rounded" data-aar-plan-status="${aarEsc(r.id)}">Status</button>`
          ]),
          { emptyMessage: "No audit plan created yet for this engagement." }
        );
        body.innerHTML = `<div class="panel-title">Audit Plan Register</div><div class="panel-subtitle mt-1">Strategy, scope, approach, and sign-off status.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-plan-edit]").forEach((b) =>
          b.addEventListener("click", () => openPlanForm(rows.find((x) => String(x.id) === b.getAttribute("data-aar-plan-edit"))))
        );
        body.querySelectorAll("[data-aar-plan-status]").forEach((b) =>
          b.addEventListener("click", () => openPlanStatus(b.getAttribute("data-aar-plan-status")))
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load audit plans.")}</div>`;
      }
    }

    function openPlanForm(existing) {
      if (!eid) { alert("Please select an audit engagement first."); return; }
      const r = existing || {};
      aarOpenModal(r.id ? "Edit Audit Plan" : "New Audit Plan", `
        <form id="aarPlanForm" class="space-y-4">
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Reporting Framework</label>
              <input name="reporting_framework" value="${aarEsc(r.reporting_framework || "IFRS")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Materiality Reference</label>
              <input name="materiality_reference" value="${aarEsc(r.materiality_reference || "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" placeholder="e.g. 1% of Revenue" /></div>
          </div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Strategy</label>
            <textarea name="strategy" rows="3" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">${aarEsc(r.strategy || "")}</textarea></div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Scope</label>
            <textarea name="scope" rows="2" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">${aarEsc(r.scope || "")}</textarea></div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Approach</label>
            <textarea name="approach" rows="2" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">${aarEsc(r.approach || "")}</textarea></div>
          <div id="aarPlanMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarPlanSave" type="button">Save</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarPlanSave").addEventListener("click", async () => {
              const payload = Object.fromEntries(new FormData(body.querySelector("#aarPlanForm")).entries());
              payload.engagement_id = Number(eid);
              try {
                const url = r.id ? AAR_ENDPOINTS.auditPlan(cid, r.id) : AAR_ENDPOINTS.auditPlans(cid, {});
                await aarFetch(url, { method: r.id ? "PATCH" : "POST", body: JSON.stringify(payload) });
                close(); load();
              } catch (err) {
                body.querySelector("#aarPlanMsg").textContent = err?.message || "Save failed.";
                body.querySelector("#aarPlanMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    function openPlanStatus(id) {
      aarOpenModal("Update Plan Status", `
        <form class="space-y-4">
          <label class="block text-sm font-medium text-slate-700">Status</label>
          <select name="status" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
            <option value="draft">Draft</option><option value="reviewed">Reviewed</option><option value="approved">Approved</option>
          </select>
          <div id="aarPlanStatusMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarPlanStatusSave" type="button">Update</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarPlanStatusSave").addEventListener("click", async () => {
              try {
                await aarFetch(AAR_ENDPOINTS.auditPlanStatus(cid, id), {
                  method: "POST", body: JSON.stringify({ status: body.querySelector("[name=status]").value })
                });
                close(); load();
              } catch (err) {
                body.querySelector("#aarPlanStatusMsg").textContent = err?.message || "Update failed.";
                body.querySelector("#aarPlanStatusMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    host.querySelector("#aarPlanningRefresh")?.addEventListener("click", load);
    host.querySelector("#aarPlanningAdd")?.addEventListener("click", () => openPlanForm(null));
    await load();
  }

  /* ---- Materiality ------------------------------------------------------- */
  async function renderAarMaterialityScreen(me) {
    const host = document.getElementById("screen-aar-materiality");
    if (!host) return;
    const cid = aarCid(me);

    host.innerHTML = aarHero(
      "Materiality",
      "Benchmark, overall and performance materiality determination.",
      `<button class="badge badge-slate" id="aarMatRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarMatAdd" type="button">Set Materiality</button>`
    ) + `<div id="aarMatBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading materiality...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarMatBody");
      if (!eid) { body.innerHTML = aarRequireEngagementMessage(); return; }
      try {
        const json = await aarFetch(AAR_ENDPOINTS.auditMateriality(cid, { engagement_id: eid }), { method: "GET" });
        const rows = aarExtractRows(json);
        const latest = rows[0] || {};
        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Overall Materiality</div><div class="mt-2 metric-number">${aarEsc(latest.materiality_amount ?? "--")}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Performance Materiality</div><div class="mt-2 metric-number">${aarEsc(latest.performance_materiality ?? "--")}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Specific Materiality</div><div class="mt-2 metric-number">${aarEsc(latest.specific_materiality ?? "--")}</div></div>
          </div>`;
        const table = aarBuildTable(
          ["Benchmark", "Benchmark Amt", "%", "Overall", "Performance", "Status", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc(aarPretty(r.benchmark || "--"))}</div>`,
            aarEsc(r.benchmark_amount ?? "--"),
            aarEsc(r.percentage != null ? `${r.percentage}%` : "--"),
            aarEsc(r.materiality_amount ?? "--"),
            aarEsc(r.performance_materiality ?? "--"),
            `<span class="wp-badge">${aarEsc(aarPretty(r.status || "draft"))}</span>`,
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-mat-edit="${aarEsc(r.id)}">Edit</button>
             <button class="px-3 py-1 text-xs bg-emerald-50 border rounded" data-aar-mat-status="${aarEsc(r.id)}">Status</button>`
          ]),
          { emptyMessage: "No materiality determination recorded for this engagement." }
        );
        body.innerHTML = `<div class="panel-title">Materiality Calculations</div><div class="panel-subtitle mt-1">Benchmark, overall, performance, and specific thresholds.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-mat-edit]").forEach((b) =>
          b.addEventListener("click", () => openMatForm(rows.find((x) => String(x.id) === b.getAttribute("data-aar-mat-edit"))))
        );
        body.querySelectorAll("[data-aar-mat-status]").forEach((b) =>
          b.addEventListener("click", () => openMatStatus(b.getAttribute("data-aar-mat-status")))
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load materiality.")}</div>`;
      }
    }

    function openMatForm(existing) {
      if (!eid) { alert("Please select an audit engagement first."); return; }
      const r = existing || {};
      aarOpenModal(r.id ? "Edit Materiality" : "Set Materiality", `
        <form id="aarMatForm" class="space-y-4">
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Benchmark</label>
              <select name="benchmark" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["revenue", "total_assets", "profit_before_tax", "equity"].map((b) =>
                  `<option value="${b}"${r.benchmark === b ? " selected" : ""}>${aarEsc(aarPretty(b))}</option>`).join("")}
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Benchmark Amount</label>
              <input name="benchmark_amount" type="number" step="0.01" value="${aarEsc(r.benchmark_amount ?? "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Percentage (%)</label>
              <input name="percentage" type="number" step="0.01" value="${aarEsc(r.percentage ?? "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Overall Materiality</label>
              <input name="materiality_amount" type="number" step="0.01" value="${aarEsc(r.materiality_amount ?? "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" required /></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Performance Materiality</label>
              <input name="performance_materiality" type="number" step="0.01" value="${aarEsc(r.performance_materiality ?? "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Specific Materiality</label>
              <input name="specific_materiality" type="number" step="0.01" value="${aarEsc(r.specific_materiality ?? "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
          </div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Basis Notes</label>
            <textarea name="basis_notes" rows="2" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">${aarEsc(r.basis_notes || "")}</textarea></div>
          <div id="aarMatMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarMatSave" type="button">Save</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarMatSave").addEventListener("click", async () => {
              const fd = Object.fromEntries(new FormData(body.querySelector("#aarMatForm")).entries());
              const payload = { engagement_id: Number(eid), benchmark: fd.benchmark, basis_notes: fd.basis_notes };
              ["benchmark_amount", "percentage", "materiality_amount", "performance_materiality", "specific_materiality"].forEach((k) => {
                if (fd[k] !== "") payload[k] = Number(fd[k]);
              });
              try {
                const url = r.id ? AAR_ENDPOINTS.auditMaterialityItem(cid, r.id) : AAR_ENDPOINTS.auditMateriality(cid, {});
                await aarFetch(url, { method: r.id ? "PATCH" : "POST", body: JSON.stringify(payload) });
                close(); load();
              } catch (err) {
                body.querySelector("#aarMatMsg").textContent = err?.message || "Save failed.";
                body.querySelector("#aarMatMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    function openMatStatus(id) {
      aarOpenModal("Update Materiality Status", `
        <form class="space-y-4">
          <select name="status" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
            <option value="draft">Draft</option><option value="reviewed">Reviewed</option><option value="approved">Approved</option>
          </select>
          <div id="aarMatStatusMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarMatStatusSave" type="button">Update</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarMatStatusSave").addEventListener("click", async () => {
              try {
                await aarFetch(AAR_ENDPOINTS.auditMaterialityStatus(cid, id), {
                  method: "POST", body: JSON.stringify({ status: body.querySelector("[name=status]").value })
                });
                close(); load();
              } catch (err) {
                body.querySelector("#aarMatStatusMsg").textContent = err?.message || "Update failed.";
                body.querySelector("#aarMatStatusMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    host.querySelector("#aarMatRefresh")?.addEventListener("click", load);
    host.querySelector("#aarMatAdd")?.addEventListener("click", () => openMatForm(null));
    await load();
  }

  /* ---- Risk & Materiality ------------------------------------------------ */
  async function renderAarRiskRegisterScreen(me) {
    const host = document.getElementById("screen-aar-risk-register");
    if (!host) return;
    const cid = aarCid(me);

    host.innerHTML = aarHero(
      "Risk & Materiality",
      "Risk register: risk type, area, rating, response, and resolution status.",
      `<button class="badge badge-slate" id="aarRiskRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarRiskAdd" type="button">Log Risk</button>`
    ) + `<div id="aarRiskBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading risk register...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarRiskBody");
      if (!eid) { body.innerHTML = aarRequireEngagementMessage(); return; }
      try {
        const json = await aarFetch(AAR_ENDPOINTS.auditRiskRegister(cid, { engagement_id: eid }), { method: "GET" });
        const rows = aarExtractRows(json);
        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-4 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Total Risks</div><div class="mt-2 metric-number">${rows.length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">High Rating</div><div class="mt-2 metric-number">${rows.filter((r) => r.rating === "high").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Open</div><div class="mt-2 metric-number">${rows.filter((r) => r.status === "open").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Resolved / Closed</div><div class="mt-2 metric-number">${rows.filter((r) => /resolved|closed/.test(r.status || "")).length}</div></div>
          </div>`;
        const table = aarBuildTable(
          ["Type", "Area", "Description", "Rating", "Response", "Status", "Actions"],
          rows.map((r) => [
            aarEsc(aarPretty(r.risk_type || "inherent")),
            `<div class="font-semibold">${aarEsc(r.area || "--")}</div>`,
            aarEsc((r.description || "--").slice(0, 70)),
            `<span class="wp-badge ${r.rating === "high" ? "is-danger" : r.rating === "medium" ? "is-warning" : "is-good"}">${aarEsc(aarPretty(r.rating || "medium"))}</span>`,
            aarEsc((r.response || "--").slice(0, 60)),
            `<span class="wp-badge">${aarEsc(aarPretty(r.status || "open"))}</span>`,
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-risk-edit="${aarEsc(r.id)}">Edit</button>
             <button class="px-3 py-1 text-xs bg-amber-50 border rounded" data-aar-risk-status="${aarEsc(r.id)}">Status</button>`
          ]),
          { emptyMessage: "No risks logged for this engagement." }
        );
        body.innerHTML = `<div class="panel-title">Audit Risk Register</div><div class="panel-subtitle mt-1">Inherent, control, and detection risks and planned responses.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-risk-edit]").forEach((b) =>
          b.addEventListener("click", () => openRiskForm(rows.find((x) => String(x.id) === b.getAttribute("data-aar-risk-edit"))))
        );
        body.querySelectorAll("[data-aar-risk-status]").forEach((b) =>
          b.addEventListener("click", () => openRiskStatus(b.getAttribute("data-aar-risk-status")))
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load risk register.")}</div>`;
      }
    }

    function openRiskForm(existing) {
      if (!eid) { alert("Please select an audit engagement first."); return; }
      const r = existing || {};
      aarOpenModal(r.id ? "Edit Risk" : "Log Risk", `
        <form id="aarRiskForm" class="space-y-4">
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Risk Type</label>
              <select name="risk_type" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["inherent", "control", "detection"].map((t) => `<option value="${t}"${r.risk_type === t ? " selected" : ""}>${aarEsc(aarPretty(t))}</option>`).join("")}
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Rating</label>
              <select name="rating" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["low", "medium", "high"].map((t) => `<option value="${t}"${(r.rating || "medium") === t ? " selected" : ""}>${aarEsc(aarPretty(t))}</option>`).join("")}
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Area</label>
              <input name="area" value="${aarEsc(r.area || "")}" placeholder="e.g. Revenue" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
          </div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Description</label>
            <textarea name="description" rows="2" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" required>${aarEsc(r.description || "")}</textarea></div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Audit Response</label>
            <textarea name="response" rows="2" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">${aarEsc(r.response || "")}</textarea></div>
          <div id="aarRiskMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarRiskSave" type="button">Save</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarRiskSave").addEventListener("click", async () => {
              const payload = Object.fromEntries(new FormData(body.querySelector("#aarRiskForm")).entries());
              payload.engagement_id = Number(eid);
              try {
                const url = r.id ? AAR_ENDPOINTS.auditRisk(cid, r.id) : AAR_ENDPOINTS.auditRiskRegister(cid, {});
                await aarFetch(url, { method: r.id ? "PATCH" : "POST", body: JSON.stringify(payload) });
                close(); load();
              } catch (err) {
                body.querySelector("#aarRiskMsg").textContent = err?.message || "Save failed.";
                body.querySelector("#aarRiskMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    function openRiskStatus(id) {
      aarOpenModal("Update Risk Status", `
        <form class="space-y-4">
          <select name="status" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
            <option value="open">Open</option><option value="in_progress">In Progress</option>
            <option value="resolved">Resolved</option><option value="closed">Closed</option>
          </select>
          <div id="aarRiskStatusMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarRiskStatusSave" type="button">Update</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarRiskStatusSave").addEventListener("click", async () => {
              try {
                await aarFetch(AAR_ENDPOINTS.auditRiskStatus(cid, id), {
                  method: "POST", body: JSON.stringify({ status: body.querySelector("[name=status]").value })
                });
                close(); load();
              } catch (err) {
                body.querySelector("#aarRiskStatusMsg").textContent = err?.message || "Update failed.";
                body.querySelector("#aarRiskStatusMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    host.querySelector("#aarRiskRefresh")?.addEventListener("click", load);
    host.querySelector("#aarRiskAdd")?.addEventListener("click", () => openRiskForm(null));
    await load();
  }

  /* ---- AAR Working Papers ------------------------------------------------ */
  async function renderAarWorkingPapersScreen(me) {
    const host = document.getElementById("screen-aar-working-papers");
    if (!host) return;
    const cid = aarCid(me);

    host.innerHTML = aarHero(
      "Working Papers",
      "Schedules, reconciliations, and memos linked to audit procedures.",
      `<button class="badge badge-slate" id="aarWpRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarWpOpenExisting" type="button">Open Full Workspace</button>`
    ) + `<div id="aarWpBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading linked working papers...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarWpBody");
      if (!eid) { body.innerHTML = aarRequireEngagementMessage(); return; }
      try {
        const json = await aarFetch(AAR_ENDPOINTS.auditProcedures(cid, { engagement_id: eid }), { method: "GET" });
        const rows = aarExtractRows(json);
        const linked = rows.filter((r) => r.linked_working_paper_id);
        const table = aarBuildTable(
          ["Procedure", "Assertion", "Working Paper ID", "Result Summary", "Status"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc((r.description || "Procedure #" + r.id).slice(0, 70))}</div>`,
            aarEsc(aarPretty(r.assertion || "--")),
            r.linked_working_paper_id ? `<span class="wp-badge">WP #${aarEsc(r.linked_working_paper_id)}</span>` : "--",
            aarEsc((r.result_summary || "--").slice(0, 60)),
            `<span class="wp-badge">${aarEsc(aarPretty(r.status || "planned"))}</span>`
          ]),
          { emptyMessage: "No audit procedures or linked working papers found for this engagement." }
        );
        body.innerHTML = `<div class="panel-title">Linked Working Papers (${linked.length} / ${rows.length} procedures)</div><div class="panel-subtitle mt-1">Procedures and their linked working paper references.</div>${table}`;
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load working paper links.")}</div>`;
      }
    }

    host.querySelector("#aarWpRefresh")?.addEventListener("click", load);
    host.querySelector("#aarWpOpenExisting")?.addEventListener("click", () => {
      window.location.hash = "screen=working-papers";
    });
    await load();
  }

  /* ---- Audit Evidence ---------------------------------------------------- */
  async function renderAarEvidenceScreen(me) {
    const host = document.getElementById("screen-aar-evidence");
    if (!host) return;
    const cid = aarCid(me);

    host.innerHTML = aarHero(
      "Audit Evidence",
      "Evidence inventory collected against each audit procedure.",
      `<button class="badge badge-slate" id="aarEvidenceRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarEvidenceAdd" type="button">Log Evidence</button>`
    ) + `<div id="aarEvidenceBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading audit evidence...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarEvidenceBody");
      if (!eid) { body.innerHTML = aarRequireEngagementMessage(); return; }
      try {
        const json = await aarFetch(AAR_ENDPOINTS.auditEvidence(cid, { engagement_id: eid }), { method: "GET" });
        const rows = aarExtractRows(json);
        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Total Items</div><div class="mt-2 metric-number">${rows.length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Sufficient</div><div class="mt-2 metric-number">${rows.filter((r) => r.sufficiency === "sufficient").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Partial / Insufficient</div><div class="mt-2 metric-number">${rows.filter((r) => /partial|insufficient/.test(r.sufficiency || "")).length}</div></div>
          </div>`;
        const table = aarBuildTable(
          ["File / Reference", "Type", "Procedure", "Sufficiency", "Appropriateness", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc(r.file_name || "Evidence #" + r.id)}</div><div class="text-xs text-slate-500">${aarEsc(r.file_ref || "")}</div>`,
            aarEsc(aarPretty(r.evidence_type || "document")),
            aarEsc(r.procedure_id ? `#${r.procedure_id}` : "--"),
            `<span class="wp-badge">${aarEsc(aarPretty(r.sufficiency || "sufficient"))}</span>`,
            aarEsc(aarPretty(r.appropriateness || "relevant")),
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-ev-edit="${aarEsc(r.id)}">Edit</button>
             <button class="px-3 py-1 text-xs bg-rose-50 border rounded" data-aar-ev-del="${aarEsc(r.id)}">Remove</button>`
          ]),
          { emptyMessage: "No audit evidence recorded for this engagement." }
        );
        body.innerHTML = `<div class="panel-title">Evidence Register</div><div class="panel-subtitle mt-1">Evidence items linked to procedures with sufficiency evaluation.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-ev-edit]").forEach((b) =>
          b.addEventListener("click", () => openEvidenceForm(rows.find((x) => String(x.id) === b.getAttribute("data-aar-ev-edit"))))
        );
        body.querySelectorAll("[data-aar-ev-del]").forEach((b) =>
          b.addEventListener("click", async () => {
            try {
              await aarFetch(AAR_ENDPOINTS.auditEvidenceItem(cid, b.getAttribute("data-aar-ev-del")), { method: "DELETE" });
              load();
            } catch (err) { alert(err?.message || "Delete failed."); }
          })
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load audit evidence.")}</div>`;
      }
    }

    function openEvidenceForm(existing) {
      if (!eid) { alert("Please select an audit engagement first."); return; }
      const r = existing || {};
      aarOpenModal(r.id ? "Edit Evidence" : "Log Audit Evidence", `
        <form id="aarEvForm" class="space-y-4">
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div><label class="block text-sm font-medium text-slate-700 mb-1">File Name</label>
              <input name="file_name" value="${aarEsc(r.file_name || "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" required /></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">File Reference / URI</label>
              <input name="file_ref" value="${aarEsc(r.file_ref || "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Evidence Type</label>
              <select name="evidence_type" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["document", "confirmation", "observation", "recalculation", "analytical"].map((t) => `<option value="${t}"${r.evidence_type === t ? " selected" : ""}>${aarEsc(aarPretty(t))}</option>`).join("")}
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Procedure ID (optional)</label>
              <input name="procedure_id" type="number" value="${aarEsc(r.procedure_id ?? "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Sufficiency</label>
              <select name="sufficiency" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["sufficient", "partial", "insufficient"].map((t) => `<option value="${t}"${r.sufficiency === t ? " selected" : ""}>${aarEsc(aarPretty(t))}</option>`).join("")}
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Appropriateness</label>
              <input name="appropriateness" value="${aarEsc(r.appropriateness || "relevant")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
          </div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Notes</label>
            <textarea name="notes" rows="2" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">${aarEsc(r.notes || "")}</textarea></div>
          <div id="aarEvMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarEvSave" type="button">Save</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarEvSave").addEventListener("click", async () => {
              const fd = Object.fromEntries(new FormData(body.querySelector("#aarEvForm")).entries());
              const payload = {
                engagement_id: Number(eid),
                file_name: fd.file_name,
                file_ref: fd.file_ref,
                evidence_type: fd.evidence_type,
                sufficiency: fd.sufficiency,
                appropriateness: fd.appropriateness,
                notes: fd.notes
              };
              if (fd.procedure_id) payload.procedure_id = Number(fd.procedure_id);
              try {
                const url = r.id ? AAR_ENDPOINTS.auditEvidenceItem(cid, r.id) : AAR_ENDPOINTS.auditEvidence(cid, {});
                await aarFetch(url, { method: r.id ? "PATCH" : "POST", body: JSON.stringify(payload) });
                close(); load();
              } catch (err) {
                body.querySelector("#aarEvMsg").textContent = err?.message || "Save failed.";
                body.querySelector("#aarEvMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    host.querySelector("#aarEvidenceRefresh")?.addEventListener("click", load);
    host.querySelector("#aarEvidenceAdd")?.addEventListener("click", () => openEvidenceForm(null));
    await load();
  }

  /* ---- Procedures & Testing ---------------------------------------------- */
  async function renderAarProceduresScreen(me) {
    const host = document.getElementById("screen-aar-procedures");
    if (!host) return;
    const cid = aarCid(me);

    host.innerHTML = aarHero(
      "Procedures & Testing",
      "Audit procedures, assertions, sampling, and completion status.",
      `<button class="badge badge-slate" id="aarProcRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarProcAdd" type="button">New Procedure</button>`
    ) + `<div id="aarProcBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading procedures...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarProcBody");
      if (!eid) { body.innerHTML = aarRequireEngagementMessage(); return; }
      try {
        const json = await aarFetch(AAR_ENDPOINTS.auditProcedures(cid, { engagement_id: eid }), { method: "GET" });
        const rows = aarExtractRows(json);
        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-4 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Total</div><div class="mt-2 metric-number">${rows.length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Planned</div><div class="mt-2 metric-number">${rows.filter((r) => r.status === "planned").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">In Progress</div><div class="mt-2 metric-number">${rows.filter((r) => r.status === "in_progress").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Completed</div><div class="mt-2 metric-number">${rows.filter((r) => r.status === "completed").length}</div></div>
          </div>`;
        const table = aarBuildTable(
          ["Description", "Type", "Assertion", "Sample", "Status", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc((r.description || "Procedure #" + r.id).slice(0, 75))}</div>`,
            aarEsc(aarPretty(r.procedure_type || "substantive")),
            aarEsc(aarPretty(r.assertion || "--")),
            aarEsc(r.sample_size != null ? `${r.sample_size} (${r.sample_method || "--"})` : (r.sample_method || "--")),
            `<span class="wp-badge">${aarEsc(aarPretty(r.status || "planned"))}</span>`,
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-proc-edit="${aarEsc(r.id)}">Edit</button>
             <button class="px-3 py-1 text-xs bg-amber-50 border rounded" data-aar-proc-status="${aarEsc(r.id)}">Status</button>`
          ]),
          { emptyMessage: "No audit procedures defined for this engagement." }
        );
        body.innerHTML = `<div class="panel-title">Procedures Register</div><div class="panel-subtitle mt-1">Assertions, sampling plans, results, and completion status.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-proc-edit]").forEach((b) =>
          b.addEventListener("click", () => openProcForm(rows.find((x) => String(x.id) === b.getAttribute("data-aar-proc-edit"))))
        );
        body.querySelectorAll("[data-aar-proc-status]").forEach((b) =>
          b.addEventListener("click", () => openProcStatus(b.getAttribute("data-aar-proc-status")))
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load procedures.")}</div>`;
      }
    }

    function openProcForm(existing) {
      if (!eid) { alert("Please select an audit engagement first."); return; }
      const r = existing || {};
      aarOpenModal(r.id ? "Edit Procedure" : "New Audit Procedure", `
        <form id="aarProcForm" class="space-y-4">
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Procedure Type</label>
              <select name="procedure_type" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["substantive", "test_of_controls", "analytical", "dual_purpose"].map((t) => `<option value="${t}"${r.procedure_type === t ? " selected" : ""}>${aarEsc(aarPretty(t))}</option>`).join("")}
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Assertion</label>
              <select name="assertion" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["existence", "completeness", "valuation", "rights", "presentation"].map((t) => `<option value="${t}"${r.assertion === t ? " selected" : ""}>${aarEsc(aarPretty(t))}</option>`).join("")}
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Sample Size</label>
              <input name="sample_size" type="number" value="${aarEsc(r.sample_size ?? "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Sample Method</label>
              <input name="sample_method" value="${aarEsc(r.sample_method || "")}" placeholder="e.g. random, monetary_unit" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
          </div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Description</label>
            <textarea name="description" rows="3" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" required>${aarEsc(r.description || "")}</textarea></div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Result Summary</label>
            <textarea name="result_summary" rows="2" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">${aarEsc(r.result_summary || "")}</textarea></div>
          <div id="aarProcMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarProcSave" type="button">Save</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarProcSave").addEventListener("click", async () => {
              const fd = Object.fromEntries(new FormData(body.querySelector("#aarProcForm")).entries());
              const payload = {
                engagement_id: Number(eid),
                procedure_type: fd.procedure_type,
                assertion: fd.assertion,
                sample_method: fd.sample_method,
                description: fd.description,
                result_summary: fd.result_summary
              };
              if (fd.sample_size !== "") payload.sample_size = Number(fd.sample_size);
              try {
                const url = r.id ? AAR_ENDPOINTS.auditProcedure(cid, r.id) : AAR_ENDPOINTS.auditProcedures(cid, {});
                await aarFetch(url, { method: r.id ? "PATCH" : "POST", body: JSON.stringify(payload) });
                close(); load();
              } catch (err) {
                body.querySelector("#aarProcMsg").textContent = err?.message || "Save failed.";
                body.querySelector("#aarProcMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    function openProcStatus(id) {
      aarOpenModal("Update Procedure Status", `
        <form class="space-y-4">
          <select name="status" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
            <option value="planned">Planned</option><option value="in_progress">In Progress</option>
            <option value="completed">Completed</option><option value="waived">Waived</option>
          </select>
          <div id="aarProcStatusMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarProcStatusSave" type="button">Update</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarProcStatusSave").addEventListener("click", async () => {
              try {
                await aarFetch(AAR_ENDPOINTS.auditProcedureStatus(cid, id), {
                  method: "POST", body: JSON.stringify({ status: body.querySelector("[name=status]").value })
                });
                close(); load();
              } catch (err) {
                body.querySelector("#aarProcStatusMsg").textContent = err?.message || "Update failed.";
                body.querySelector("#aarProcStatusMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    host.querySelector("#aarProcRefresh")?.addEventListener("click", load);
    host.querySelector("#aarProcAdd")?.addEventListener("click", () => openProcForm(null));
    await load();
  }

  /* ---- Conclusions & Opinion --------------------------------------------- */
  async function renderAarConclusionsScreen(me) {
    const host = document.getElementById("screen-aar-conclusions");
    if (!host) return;
    const cid = aarCid(me);

    host.innerHTML = aarHero(
      "Conclusions & Opinion",
      "Going concern, subsequent events, evidence sufficiency, and opinion type.",
      `<button class="badge badge-slate" id="aarConclRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarConclAdd" type="button">Record Conclusion</button>`
    ) + `<div id="aarConclBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading audit conclusions...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });
    let currentConclusion = null;

    async function load() {
      const body = document.getElementById("aarConclBody");
      if (!eid) { body.innerHTML = aarRequireEngagementMessage(); return; }
      try {
        const json = await aarFetch(AAR_ENDPOINTS.auditConclusions(cid, { engagement_id: eid }), { method: "GET" });
        const rows = aarExtractRows(json);
        currentConclusion = rows[0] || null;
        const c = currentConclusion || {};
        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-4 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Opinion Type</div><div class="mt-2 font-semibold text-lg">${aarEsc(aarPretty(c.opinion_type || "--"))}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Going Concern</div><div class="mt-2 font-semibold text-lg">${aarEsc(aarPretty(c.going_concern || "--"))}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Subsequent Events</div><div class="mt-2 font-semibold text-lg">${aarEsc(aarPretty(c.subsequent_events || "--"))}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Evidence Sufficiency</div><div class="mt-2 font-semibold text-lg">${aarEsc(aarPretty(c.evidence_sufficiency || "--"))}</div></div>
          </div>`;
        const table = aarBuildTable(
          ["Opinion", "Going Concern", "Subsequent Events", "Uncorrected Misstatements", "Basis"],
          rows.map((r) => [
            `<span class="wp-badge">${aarEsc(aarPretty(r.opinion_type || "unmodified"))}</span>`,
            aarEsc(aarPretty(r.going_concern || "appropriate")),
            aarEsc(aarPretty(r.subsequent_events || "none")),
            aarEsc(r.uncorrected_misstatements ?? 0),
            aarEsc((r.opinion_basis || r.misstatement_summary || "--").slice(0, 80))
          ]),
          { emptyMessage: "No audit conclusion recorded yet (partner authorisation required to record)." }
        );
        body.innerHTML = `<div class="panel-title">Audit Conclusion</div><div class="panel-subtitle mt-1">Partner-authorised completion assessment and opinion basis.</div>${kpis}${table}`;
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load audit conclusions.")}</div>`;
      }
    }

    function openConclForm() {
      if (!eid) { alert("Please select an audit engagement first."); return; }
      const r = currentConclusion || {};
      aarOpenModal(r.id ? "Update Audit Conclusion" : "Record Audit Conclusion", `
        <form id="aarConclForm" class="space-y-4">
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Opinion Type</label>
              <select name="opinion_type" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["unmodified", "qualified", "adverse", "disclaimer"].map((t) => `<option value="${t}"${r.opinion_type === t ? " selected" : ""}>${aarEsc(aarPretty(t))}</option>`).join("")}
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Going Concern</label>
              <select name="going_concern" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["appropriate", "material_uncertainty", "inappropriate"].map((t) => `<option value="${t}"${r.going_concern === t ? " selected" : ""}>${aarEsc(aarPretty(t))}</option>`).join("")}
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Subsequent Events</label>
              <select name="subsequent_events" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["none", "adjusting", "non_adjusting"].map((t) => `<option value="${t}"${r.subsequent_events === t ? " selected" : ""}>${aarEsc(aarPretty(t))}</option>`).join("")}
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Evidence Sufficiency</label>
              <select name="evidence_sufficiency" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${["sufficient", "partial", "insufficient"].map((t) => `<option value="${t}"${r.evidence_sufficiency === t ? " selected" : ""}>${aarEsc(aarPretty(t))}</option>`).join("")}
              </select></div>
          </div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Uncorrected Misstatements Amount</label>
            <input name="uncorrected_misstatements" type="number" step="0.01" value="${aarEsc(r.uncorrected_misstatements ?? 0)}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" /></div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Opinion Basis / Misstatement Summary</label>
            <textarea name="opinion_basis" rows="3" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">${aarEsc(r.opinion_basis || "")}</textarea></div>
          <div id="aarConclMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarConclSave" type="button">Save</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarConclSave").addEventListener("click", async () => {
              const fd = Object.fromEntries(new FormData(body.querySelector("#aarConclForm")).entries());
              const payload = { ...fd, engagement_id: Number(eid), uncorrected_misstatements: Number(fd.uncorrected_misstatements || 0) };
              try {
                await aarFetch(AAR_ENDPOINTS.auditConclusions(cid, {}), { method: "POST", body: JSON.stringify(payload) });
                close(); load();
              } catch (err) {
                body.querySelector("#aarConclMsg").textContent = err?.message || "Save failed.";
                body.querySelector("#aarConclMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    host.querySelector("#aarConclRefresh")?.addEventListener("click", load);
    host.querySelector("#aarConclAdd")?.addEventListener("click", openConclForm);
    await load();
  }

  /* ---- Management Letters ------------------------------------------------ */
  async function renderAarManagementLettersScreen(me) {
    const host = document.getElementById("screen-aar-management-letters");
    if (!host) return;
    const cid = aarCid(me);

    host.innerHTML = aarHero(
      "Management Letters",
      "Management and representation letters, recipients, and status.",
      `<button class="badge badge-slate" id="aarMlRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarMlAdd" type="button">New Letter</button>`
    ) + `<div id="aarMlBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading management letters...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarMlBody");
      if (!eid) { body.innerHTML = aarRequireEngagementMessage(); return; }
      try {
        const json = await aarFetch(AAR_ENDPOINTS.managementLetters(cid, { engagement_id: eid }), { method: "GET" });
        const rows = aarExtractRows(json);
        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-4 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Total</div><div class="mt-2 metric-number">${rows.length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Draft</div><div class="mt-2 metric-number">${rows.filter((r) => r.status === "draft").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Reviewed</div><div class="mt-2 metric-number">${rows.filter((r) => r.status === "reviewed").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Issued</div><div class="mt-2 metric-number">${rows.filter((r) => r.status === "issued").length}</div></div>
          </div>`;
        const table = aarBuildTable(
          ["Type", "Recipient", "Summary", "Status", "Updated", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc(aarPretty(r.letter_type || "management"))}</div>`,
            aarEsc(r.recipient || "--"),
            aarEsc(((r.content_json && r.content_json.summary) || "--").slice(0, 70)),
            `<span class="wp-badge">${aarEsc(aarPretty(r.status || "draft"))}</span>`,
            aarEsc(r.updated_at || "--"),
            `<button class="px-3 py-1 text-xs bg-blue-50 border rounded" data-aar-ml-edit="${aarEsc(r.id)}">Edit</button>
             <button class="px-3 py-1 text-xs bg-amber-50 border rounded" data-aar-ml-status="${aarEsc(r.id)}">Status</button>`
          ]),
          { emptyMessage: "No management or representation letters recorded for this engagement." }
        );
        body.innerHTML = `<div class="panel-title">Letters Register</div><div class="panel-subtitle mt-1">Draft, review, and issue management & representation letters.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-ml-edit]").forEach((b) =>
          b.addEventListener("click", () => openLetterForm(rows.find((x) => String(x.id) === b.getAttribute("data-aar-ml-edit"))))
        );
        body.querySelectorAll("[data-aar-ml-status]").forEach((b) =>
          b.addEventListener("click", () => openLetterStatus(b.getAttribute("data-aar-ml-status")))
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load management letters.")}</div>`;
      }
    }

    function openLetterForm(existing) {
      if (!eid) { alert("Please select an audit engagement first."); return; }
      const r = existing || {};
      const summary = (r.content_json && r.content_json.summary) || "";
      aarOpenModal(r.id ? "Edit Letter" : "New Letter", `
        <form id="aarMlForm" class="space-y-4">
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Letter Type</label>
              <select name="letter_type" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                <option value="management"${r.letter_type === "management" ? " selected" : ""}>Management Letter</option>
                <option value="representation"${r.letter_type === "representation" ? " selected" : ""}>Representation Letter</option>
              </select></div>
            <div><label class="block text-sm font-medium text-slate-700 mb-1">Recipient</label>
              <input name="recipient" value="${aarEsc(r.recipient || "")}" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" required /></div>
          </div>
          <div><label class="block text-sm font-medium text-slate-700 mb-1">Key Points / Summary</label>
            <textarea name="summary" rows="4" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">${aarEsc(summary)}</textarea></div>
          <div id="aarMlMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarMlSave" type="button">Save</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarMlSave").addEventListener("click", async () => {
              const fd = Object.fromEntries(new FormData(body.querySelector("#aarMlForm")).entries());
              const payload = {
                engagement_id: Number(eid),
                letter_type: fd.letter_type,
                recipient: fd.recipient,
                content_json: { ...(r.content_json || {}), summary: fd.summary }
              };
              try {
                const url = r.id ? AAR_ENDPOINTS.managementLetter(cid, r.id) : AAR_ENDPOINTS.managementLetters(cid, {});
                await aarFetch(url, { method: r.id ? "PATCH" : "POST", body: JSON.stringify(payload) });
                close(); load();
              } catch (err) {
                body.querySelector("#aarMlMsg").textContent = err?.message || "Save failed.";
                body.querySelector("#aarMlMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    function openLetterStatus(id) {
      aarOpenModal("Update Letter Status", `
        <form class="space-y-4">
          <select name="status" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
            <option value="draft">Draft</option><option value="reviewed">Reviewed</option><option value="issued">Issued</option>
          </select>
          <div id="aarMlStatusMsg" class="text-sm text-slate-500"></div>
        </form>`,
        {
          footHtml: `<button class="badge badge-brand" id="aarMlStatusSave" type="button">Update</button>`,
          onMount: (body, close) => {
            body.querySelector("#aarMlStatusSave").addEventListener("click", async () => {
              try {
                await aarFetch(AAR_ENDPOINTS.managementLetterStatus(cid, id), {
                  method: "POST", body: JSON.stringify({ status: body.querySelector("[name=status]").value })
                });
                close(); load();
              } catch (err) {
                body.querySelector("#aarMlStatusMsg").textContent = err?.message || "Update failed.";
                body.querySelector("#aarMlStatusMsg").className = "text-sm text-red-600";
              }
            });
          }
        });
    }

    host.querySelector("#aarMlRefresh")?.addEventListener("click", load);
    host.querySelector("#aarMlAdd")?.addEventListener("click", () => openLetterForm(null));
    await load();
  }

  /* ---- Review & Approval ------------------------------------------------- */
  async function renderAarReviewApprovalScreen(me) {
    const host = document.getElementById("screen-aar-review-approval");
    if (!host) return;
    const cid = aarCid(me);

    host.innerHTML = aarHero(
      "Review & Approval",
      "Independent review and partner / EQCR approval queue.",
      `<button class="badge badge-slate" id="aarReviewRefresh" type="button">Refresh</button>`
    ) + `<div id="aarReviewBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading review queue...</div></div>`;

    let eid = await aarMountEngagementBar(host, cid, (nextEid) => { eid = nextEid; load(); });

    async function load() {
      const body = document.getElementById("aarReviewBody");
      if (!eid) { body.innerHTML = aarRequireEngagementMessage(); return; }
      try {
        const json = await aarFetch(AAR_ENDPOINTS.auditReviewQueue(cid, { engagement_id: eid }), { method: "GET" });
        const rows = aarExtractRows(json);
        const kpis = `
          <div class="grid grid-cols-1 md:grid-cols-4 gap-4 mb-4">
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Queue Total</div><div class="mt-2 metric-number">${rows.length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Procedures</div><div class="mt-2 metric-number">${rows.filter((r) => r.entity_type === "audit_procedure").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Findings</div><div class="mt-2 metric-number">${rows.filter((r) => r.entity_type === "audit_finding").length}</div></div>
            <div class="card p-4"><div class="text-xs uppercase tracking-[0.08em] text-slate-500">Reports</div><div class="mt-2 metric-number">${rows.filter((r) => r.entity_type === "audit_report").length}</div></div>
          </div>`;
        const table = aarBuildTable(
          ["Entity", "ID", "Label", "Status", "Actions"],
          rows.map((r) => [
            `<div class="font-semibold">${aarEsc(aarPretty(r.entity_type))}</div>`,
            aarEsc(`#${r.id}`),
            aarEsc(aarPretty(r.label || "--")),
            `<span class="wp-badge">${aarEsc(aarPretty(r.status || "--"))}</span>`,
            `<button class="px-2.5 py-1 text-xs bg-blue-50 border rounded" data-aar-rev-act="review" data-aar-rev-ent="${aarEsc(r.entity_type)}" data-aar-rev-id="${aarEsc(r.id)}">Review</button>
             <button class="px-2.5 py-1 text-xs bg-emerald-50 border rounded" data-aar-rev-act="approve" data-aar-rev-ent="${aarEsc(r.entity_type)}" data-aar-rev-id="${aarEsc(r.id)}">Approve</button>
             <button class="px-2.5 py-1 text-xs bg-amber-50 border rounded" data-aar-rev-act="return" data-aar-rev-ent="${aarEsc(r.entity_type)}" data-aar-rev-id="${aarEsc(r.id)}">Return</button>`
          ]),
          { emptyMessage: "No items awaiting review in this engagement." }
        );
        body.innerHTML = `<div class="panel-title">AAR Review Queue</div><div class="panel-subtitle mt-1">Procedures, findings, audit reports, and adjustments awaiting review or approval.</div>${kpis}${table}`;
        body.querySelectorAll("[data-aar-rev-act]").forEach((b) =>
          b.addEventListener("click", async () => {
            const action = b.getAttribute("data-aar-rev-act");
            const entity = b.getAttribute("data-aar-rev-ent");
            const sid = b.getAttribute("data-aar-rev-id");
            try {
              const url = typeof AAR_ENDPOINTS.auditReviewAction === "function"
                ? AAR_ENDPOINTS.auditReviewAction(cid, entity, sid)
                : AAR_ENDPOINTS.auditReviewDecision(cid, sid);
              await aarFetch(url, { method: "POST", body: JSON.stringify({ action }) });
              await load();
            } catch (err) {
              alert(err?.message || `Action '${action}' failed.`);
            }
          })
        );
      } catch (err) {
        body.innerHTML = `<div class="py-6 text-center text-sm text-red-600">${aarEsc(err?.message || "Failed to load review queue.")}</div>`;
      }
    }

    host.querySelector("#aarReviewRefresh")?.addEventListener("click", load);
    await load();
  }

  /* =========================================================================
   * REPORT VIEWER ENTRYPOINT
   * renderAarReportViewer(reportId) — opens the shared report viewer overlay
   * (aar_report_viewer.js) and points it at the AAR report preview stream.
   * This is the first report viewer in the app; see openReportViewer() in
   * aar_report_viewer.js for the full overlay implementation.
   * ====================================================================== */
  function renderAarReportViewer(reportId) {
    if (!reportId) return;
    const me = window.__PR_ME__ || {};
    const cid = aarCid(me);
    const previewUrl = AAR_ENDPOINTS.auditReportPreview(cid, reportId);
    const downloadUrl = AAR_ENDPOINTS.auditReportDownload(cid, reportId);

    if (typeof root.openReportViewer !== "function") {
      // Defensive fallback if aar_report_viewer.js is not yet loaded.
      aarOpenModal("Audit Report", `
        <div class="text-sm text-slate-600 mb-3">Report viewer component not loaded. Use the download link below.</div>
        <a href="${aarEsc(downloadUrl)}" class="badge badge-brand" target="_blank" rel="noopener">Download PDF</a>`,
        { size: "wide" });
      return;
    }

    root.openReportViewer({
      title: "Audit Report",
      previewUrl,
      downloadUrl,
      cid,
      reportId,
      type: "audit-report"
    });
  }

  /* =========================================================================
   * AAR_BINDER — screen-id -> render fn. Merge into runPractitionerScreenBinder
   * (see AAR_MERGE_HINTS in aar_navigation.js) or loop it before the default
   * fallback in the switch.
   * ====================================================================== */
  const AAR_BINDER = {
    "aar-financial-reports": renderAarFinancialReportsScreen,
    "aar-financial-analysis": renderAarFinancialAnalysisScreen,
    "aar-audit-engagements": renderAarAuditEngagementsScreen,
    "aar-planning": renderAarPlanningScreen,
    "aar-materiality": renderAarMaterialityScreen,
    "aar-risk-register": renderAarRiskRegisterScreen,
    "aar-working-papers": renderAarWorkingPapersScreen,
    "aar-evidence": renderAarEvidenceScreen,
    "aar-procedures": renderAarProceduresScreen,
    "aar-findings": renderAarFindingsScreen,
    "aar-conclusions": renderAarConclusionsScreen,
    "aar-audit-reports": renderAarAuditReportsScreen,
    "aar-management-letters": renderAarManagementLettersScreen,
    "aar-review-approval": renderAarReviewApprovalScreen,
    "aar-archive": renderAarArchiveScreen
  };

  /* -------------------------------------------------------------------------
   * Expose on window.
   * ----------------------------------------------------------------------- */
  root.AAR_BINDER = AAR_BINDER;
  root.renderAarFinancialReportsScreen = renderAarFinancialReportsScreen;
  root.renderAarFinancialAnalysisScreen = renderAarFinancialAnalysisScreen;
  root.renderAarAuditEngagementsScreen = renderAarAuditEngagementsScreen;
  root.renderAarPlanningScreen = renderAarPlanningScreen;
  root.renderAarMaterialityScreen = renderAarMaterialityScreen;
  root.renderAarRiskRegisterScreen = renderAarRiskRegisterScreen;
  root.renderAarWorkingPapersScreen = renderAarWorkingPapersScreen;
  root.renderAarEvidenceScreen = renderAarEvidenceScreen;
  root.renderAarProceduresScreen = renderAarProceduresScreen;
  root.renderAarFindingsScreen = renderAarFindingsScreen;
  root.renderAarConclusionsScreen = renderAarConclusionsScreen;
  root.renderAarAuditReportsScreen = renderAarAuditReportsScreen;
  root.renderAarManagementLettersScreen = renderAarManagementLettersScreen;
  root.renderAarReviewApprovalScreen = renderAarReviewApprovalScreen;
  root.renderAarArchiveScreen = renderAarArchiveScreen;
  root.renderAarReportViewer = renderAarReportViewer;
  root.aarBuildTable = aarBuildTable;
  root.aarOpenModal = aarOpenModal;
  root.aarFetch = aarFetch;
  root.aarEsc = aarEsc;
})(typeof window !== "undefined" ? window : this);
