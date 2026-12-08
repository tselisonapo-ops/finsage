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

  // Resolve the active engagement id the same way the existing screens do.
  function aarEngagementId() {
    return (typeof window.getPractitionerActiveEngagementId === "function" && window.getPractitionerActiveEngagementId()) || "";
  }

  function aarCid(me) {
    return (me && (me.company_id || me.companyId)) || "";
  }

  // Title-case a snake_case status / type for display.
  function aarPretty(value) {
    return String(value || "--")
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, (c) => c.toUpperCase());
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
    const eid = aarEngagementId();
    host.innerHTML = aarHero(
      "Financial Reports",
      "Compiled financial statements and disclosure drafts for the engagement.",
      `<button class="badge badge-slate" id="aarFinReportsRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarFinReportsAdd" type="button">Compile Report</button>`
    ) + `<div id="aarFinReportsBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading financial reports...</div></div>`;

    async function load() {
      const body = document.getElementById("aarFinReportsBody");
      try {
        const url = AAR_ENDPOINTS.financialReports(cid, { engagement_id: eid });
        const json = await aarFetch(url, { method: "GET" });
        const rows = Array.isArray(json?.rows) ? json.rows : (Array.isArray(json?.data) ? json.data : []);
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
                  ? AAR_ENDPOINTS.financialReports(cid, { engagement_id: eid }) // list base; PATCH supported by backend on /<id>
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
        const rows = Array.isArray(json?.rows) ? json.rows : (Array.isArray(json?.data) ? json.data : []);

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
            const r = json?.data || json || {};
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
    const eid = aarEngagementId();
    host.innerHTML = aarHero(
      "Findings & Adjustments",
      "Audit findings, proposed adjustments, and uncorrected misstatements.",
      `<button class="badge badge-slate" id="aarFindingsRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarFindingsAdd" type="button">Log Finding</button>`
    ) + `<div id="aarFindingsBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading findings...</div></div>`;

    async function load() {
      const body = document.getElementById("aarFindingsBody");
      try {
        const url = AAR_ENDPOINTS.auditFindings(cid, { engagement_id: eid });
        const json = await aarFetch(url, { method: "GET" });
        const rows = Array.isArray(json?.rows) ? json.rows : (Array.isArray(json?.data) ? json.data : []);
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
    const eid = aarEngagementId();
    host.innerHTML = aarHero(
      "Audit Reports",
      "Audit report drafts, authorisation, issue, and version history.",
      `<button class="badge badge-slate" id="aarReportsRefresh" type="button">Refresh</button>
       <button class="badge badge-brand" id="aarReportsAdd" type="button">New Report</button>`
    ) + `<div id="aarReportsBody" class="card p-6"><div class="py-6 text-center text-sm text-slate-500">Loading audit reports...</div></div>`;

    async function load() {
      const body = document.getElementById("aarReportsBody");
      try {
        const url = AAR_ENDPOINTS.auditReports(cid, { engagement_id: eid });
        const json = await aarFetch(url, { method: "GET" });
        const rows = Array.isArray(json?.rows) ? json.rows : (Array.isArray(json?.data) ? json.data : []);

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
                <option value="unqualified">Unqualified</option><option value="qualified">Qualified</option>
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
        const rows = Array.isArray(json?.rows) ? json.rows : (Array.isArray(json?.data) ? json.data : []);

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
            const json = await aarFetch(AAR_ENDPOINTS.auditReportVersions(cid, id), { method: "GET" });
            const rows = Array.isArray(json?.rows) ? json.rows : (Array.isArray(json?.data) ? json.data : []);
            body.innerHTML = aarBuildTable(
              ["Version", "Status", "Issued", "Author"],
              rows.map((r) => [aarEsc(r.version || "v1"), aarEsc(aarPretty(r.status || "issued")), aarEsc(r.issued_at || "--"), aarEsc(r.author_name || "--")]),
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
   * LIGHTER "COMING ONLINE" SCREENS
   * Each renders a real header + a titled placeholder card naming the
   * endpoint it will call. They have a binder entry so navigation never 404s.
   * ====================================================================== */

  async function renderAarFinancialAnalysisScreen(me) {
    const host = document.getElementById("screen-aar-financial-analysis");
    if (!host) return;
    host.innerHTML =
      aarHero("Financial Analysis", "Ratio, trend, and analytical-procedure review over the compiled FS.",
        `<button class="badge badge-slate" id="aarFinAnalysisRefresh" type="button">Refresh</button>`) +
      aarPlaceholder("Analytical Review", "financialAnalysis(cid, { engagement_id })",
        "Ratios, trends, and analytical procedures will load from the financial-analysis endpoint into this panel.");
    host.querySelector("#aarFinAnalysisRefresh")?.addEventListener("click", () => renderAarFinancialAnalysisScreen(me));
  }

  async function renderAarPlanningScreen(me) {
    const host = document.getElementById("screen-aar-planning");
    if (!host) return;
    host.innerHTML =
      aarHero("Audit Planning", "Strategy, scope, approach, timeline, and reporting framework for the audit.",
        `<button class="badge badge-brand" id="aarPlanningAdd" type="button">New Plan</button>`) +
      aarPlaceholder("Audit Plan", "auditPlans(cid, { engagement_id })",
        "Strategy, scope, approach, timeline, and reporting framework records will load here.");
    host.querySelector("#aarPlanningAdd")?.addEventListener("click", () =>
      aarOpenModal("New Audit Plan", `<form class="space-y-4"><input name="strategy" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" placeholder="Strategy summary" /><div class="text-xs text-slate-500">Planning form wiring is queued; the endpoint is ready.</div></form>`,
        { footHtml: `<button class="badge badge-brand" type="button">Save</button>` }));
  }

  async function renderAarMaterialityScreen(me) {
    const host = document.getElementById("screen-aar-materiality");
    if (!host) return;
    host.innerHTML =
      aarHero("Materiality", "Benchmark, overall and performance materiality determination.",
        `<button class="badge badge-brand" id="aarMatAdd" type="button">Set Materiality</button>`) +
      aarPlaceholder("Materiality Determination", "auditMateriality(cid, { engagement_id })",
        "Benchmark, overall, performance, and specific materiality records will load here.");
    host.querySelector("#aarMatAdd")?.addEventListener("click", () =>
      aarOpenModal("Set Materiality", `<form class="space-y-4"><input name="benchmark" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" placeholder="Benchmark (e.g. revenue)" /><div class="text-xs text-slate-500">Materiality form wiring is queued; the endpoint is ready.</div></form>`,
        { footHtml: `<button class="badge badge-brand" type="button">Save</button>` }));
  }

  async function renderAarRiskRegisterScreen(me) {
    const host = document.getElementById("screen-aar-risk-register");
    if (!host) return;
    host.innerHTML =
      aarHero("Risk & Materiality", "Risk register: risk type, area, rating, response, and resolution status.",
        `<button class="badge badge-brand" id="aarRiskAdd" type="button">Log Risk</button>`) +
      aarPlaceholder("Risk Register", "auditRiskRegister(cid, { engagement_id })",
        "Risk type, area, rating, response, and resolution records will load here.");
    host.querySelector("#aarRiskAdd")?.addEventListener("click", () =>
      aarOpenModal("Log Risk", `<form class="space-y-4"><input name="risk_type" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" placeholder="Risk type" /><div class="text-xs text-slate-500">Risk form wiring is queued; the endpoint is ready.</div></form>`,
        { footHtml: `<button class="badge badge-brand" type="button">Save</button>` }));
  }

  async function renderAarWorkingPapersScreen(me) {
    const host = document.getElementById("screen-aar-working-papers");
    if (!host) return;
    host.innerHTML =
      aarHero("Working Papers", "Schedules, reconciliations, and memos linked to audit procedures.",
        `<button class="badge badge-slate" id="aarWpOpenExisting" type="button">Open Full Workspace</button>`) +
      aarPlaceholder("AAR Working Papers", "auditProcedures(cid, { engagement_id }) (linked working_paper_id)",
        "AAR-scoped working papers link to audit procedures; the full working-papers workspace remains on the existing Working Papers screen.");
    host.querySelector("#aarWpOpenExisting")?.addEventListener("click", () => {
      if (typeof switchPractitionerScreen === "function" && typeof PR_NAV !== "undefined") {
        switchPractitionerScreen(PR_NAV.workingPapers, me);
      }
    });
  }

  async function renderAarEvidenceScreen(me) {
    const host = document.getElementById("screen-aar-evidence");
    if (!host) return;
    host.innerHTML =
      aarHero("Audit Evidence", "Evidence inventory collected against each audit procedure.",
        `<button class="badge badge-brand" id="aarEvidenceAdd" type="button">Upload Evidence</button>`) +
      aarPlaceholder("Evidence Register", "auditEvidence(cid, { engagement_id, procedure_id })",
        "Evidence type, file reference, and procedure linkage records will load here.");
    host.querySelector("#aarEvidenceAdd")?.addEventListener("click", () =>
      aarOpenModal("Upload Evidence", `<form class="space-y-4"><input name="file_name" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" placeholder="File name" /><div class="text-xs text-slate-500">Evidence upload wiring is queued; the endpoint is ready.</div></form>`,
        { footHtml: `<button class="badge badge-brand" type="button">Save</button>` }));
  }

  async function renderAarProceduresScreen(me) {
    const host = document.getElementById("screen-aar-procedures");
    if (!host) return;
    host.innerHTML =
      aarHero("Procedures & Testing", "Audit procedures, assertions, sampling, and completion status.",
        `<button class="badge badge-brand" id="aarProcAdd" type="button">New Procedure</button>`) +
      aarPlaceholder("Procedures Register", "auditProcedures(cid, { engagement_id, assertion, procedure_type, status })",
        "Procedure type, assertion, sample size/method, and status records will load here.");
    host.querySelector("#aarProcAdd")?.addEventListener("click", () =>
      aarOpenModal("New Procedure", `<form class="space-y-4"><input name="description" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" placeholder="Procedure description" /><div class="text-xs text-slate-500">Procedure form wiring is queued; the endpoint is ready.</div></form>`,
        { footHtml: `<button class="badge badge-brand" type="button">Save</button>` }));
  }

  async function renderAarConclusionsScreen(me) {
    const host = document.getElementById("screen-aar-conclusions");
    if (!host) return;
    host.innerHTML =
      aarHero("Conclusions & Opinion", "Going concern, subsequent events, evidence sufficiency, and opinion type.",
        `<button class="badge badge-brand" id="aarConclAdd" type="button">Record Conclusion</button>`) +
      aarPlaceholder("Audit Conclusion", "auditConclusions(cid, { engagement_id })",
        "Going concern, subsequent events, uncorrected misstatements, and opinion type records will load here.");
    host.querySelector("#aarConclAdd")?.addEventListener("click", () =>
      aarOpenModal("Record Conclusion", `<form class="space-y-4"><select name="opinion_type" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"><option value="unqualified">Unqualified</option><option value="qualified">Qualified</option><option value="adverse">Adverse</option><option value="disclaimer">Disclaimer</option></select><div class="text-xs text-slate-500">Conclusion form wiring is queued; the endpoint is ready.</div></form>`,
        { footHtml: `<button class="badge badge-brand" type="button">Save</button>` }));
  }

  async function renderAarManagementLettersScreen(me) {
    const host = document.getElementById("screen-aar-management-letters");
    if (!host) return;
    host.innerHTML =
      aarHero("Management Letters", "Management and representation letters, recipients, and status.",
        `<button class="badge badge-brand" id="aarMlAdd" type="button">New Letter</button>`) +
      aarPlaceholder("Management Letters", "managementLetters(cid, { engagement_id, letter_type, status })",
        "Letter type, recipient, content, and status records will load here.");
    host.querySelector("#aarMlAdd")?.addEventListener("click", () =>
      aarOpenModal("New Letter", `<form class="space-y-4"><input name="recipient" class="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm" placeholder="Recipient" /><div class="text-xs text-slate-500">Letter form wiring is queued; the endpoint is ready.</div></form>`,
        { footHtml: `<button class="badge badge-brand" type="button">Save</button>` }));
  }

  async function renderAarReviewApprovalScreen(me) {
    const host = document.getElementById("screen-aar-review-approval");
    if (!host) return;
    host.innerHTML =
      aarHero("Review & Approval", "Independent review and partner / EQCR approval queue.",
        `<button class="badge badge-slate" id="aarReviewRefresh" type="button">Refresh</button>`) +
      aarPlaceholder("AAR Review Queue", "auditReviewQueue(cid, { engagement_id, queue_type, status })",
        "Independent review and partner / EQCR approval items will load here; decisions route to auditReviewDecision.");
    host.querySelector("#aarReviewRefresh")?.addEventListener("click", () => renderAarReviewApprovalScreen(me));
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
