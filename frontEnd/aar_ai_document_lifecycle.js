/* =============================================================================
 * aar_ai_document_lifecycle.js — DELETE / UPDATE / ARCHIVE for the AI Audit
 * Intelligence Document Centre (frontend add-on).
 *
 * Loads AFTER aar_ai_screens.js and REPLACES its "aar-ai-document-centre"
 * binder entry with a superset renderer: the original upload / re-parse /
 * external-snapshot UI is preserved markup-for-markup, and the document
 * lifecycle backend (audit_intelligence/document_lifecycle.py) gains buttons:
 *
 *   Update   — modal: replace the file (optional) and/or edit category,
 *              period label, notes; previous bytes are versioned server-side
 *   Archive  — soft archive (hidden from the active centre, reversible)
 *   Restore  — un-archive / un-delete (also offered in the Archived panel)
 *   Delete   — soft delete by default; "Delete permanently" removes the row,
 *              stored files and version history. The server REFUSES a
 *              permanent delete while the document feeds an assembled
 *              snapshot or an evidence link — the refusal message is shown
 *              and a force-override checkbox appears (recorded server-side).
 *   Versions — full version history per document (action, hash, size, parse
 *              status, notes, when)
 *   Archived — panel listing archived / deleted documents of the engagement
 *
 * Additive-only: aar_ai_screens.js is not modified. Helpers NOT exported by
 * that file are re-implemented locally with the same semantics (its own
 * header documents this pattern). The original document-centre renderer is
 * kept on window.AI_BINDER_ORIGINAL_DOCUMENT_CENTRE as a fallback.
 *
 * Mount: <script src="aar_ai_document_lifecycle.js" defer></script>
 *        (after aar_ai_screens.js)
 * ============================================================================ */
(function (root) {
  "use strict";

  if (!root.AI_BINDER || !root.AAR_BINDER) {
    console.warn("[AI Document Lifecycle] aar_ai_screens.js not loaded first — skip.");
    return;
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Local helper copies (mirror aar_ai_screens.js semantics)
   * ─────────────────────────────────────────────────────────────────────── */
  function lcEsc(v) {
    if (typeof root.aarEsc === "function") return root.aarEsc(v);
    return String(v ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#039;");
  }

  async function lcFetch(url, options = {}) {
    if (typeof root.apiFetch === "function") return root.apiFetch(url, options);
    const token = (typeof root.getToken === "function" && root.getToken()) || "";
    if (!token) throw new Error("Your session token is missing. Please sign in again.");
    const headers = new Headers(options.headers || {});
    if (!headers.has("Content-Type") && !(options.body instanceof FormData)) {
      headers.set("Content-Type", "application/json");
    }
    headers.set("Authorization", `Bearer ${token}`);
    const res = await fetch(url, { ...options, headers });
    const text = await res.text();
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch (_) { json = null; }
    if (!res.ok) {
      const msg = (json && (json.error || json.message)) || text || `HTTP ${res.status}`;
      throw new Error(typeof msg === "string" ? msg : `HTTP ${res.status}`);
    }
    return json;
  }

  // Multipart (update replaces the file) — same reason as aiUpload in
  // aar_ai_screens.js: apiFetch forces JSON Content-Type which breaks the
  // boundary, so this goes through raw fetch with auth only.
  async function lcUpload(url, formData) {
    const token = (typeof getAuthToken === "function" && getAuthToken()) || "";
    const res = await fetch(url, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: formData
    });
    const text = await res.text();
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch (_) { json = null; }
    if (!res.ok || (json && json.ok === false)) {
      const msg = (json && json.error) || text || `HTTP ${res.status}`;
      throw new Error(typeof msg === "string" ? msg : `HTTP ${res.status}`);
    }
    return json;
  }

  function lcMoney(v) {
    const n = Number(v);
    if (!isFinite(n)) return "--";
    return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function lcBytes(v) {
    const n = Number(v);
    if (!isFinite(n) || n < 0) return "--";
    if (n < 1024) return `${n} B`;
    if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / 1048576).toFixed(2)} MB`;
  }

  function lcCid(me) {
    return (
      window.__PR_ACTIVE_COMPANY_ID__ ||
      window.__PR_CONTEXT__?.companyId ||
      (me && (me.company_id || me.companyId)) ||
      localStorage.getItem("company_id") || ""
    );
  }

  function lcEngagementId() {
    let eid =
      (typeof window.getPractitionerActiveEngagementId === "function" &&
        window.getPractitionerActiveEngagementId()) ||
      window.__PR_CONTEXT__?.engagementId ||
      window.__PR_ACTIVE_ENGAGEMENT_ID__ || null;
    if (!eid && typeof window.restorePractitionerActiveEngagement === "function") {
      const restored = window.restorePractitionerActiveEngagement();
      eid = restored?.engagementId || null;
    }
    return eid || "";
  }

  function lcActiveEngagement() {
    if (window.__PR_CONTEXT__?.engagement) return window.__PR_CONTEXT__.engagement;
    try {
      const raw = sessionStorage.getItem("fs_pr_active_engagement");
      if (raw) return JSON.parse(raw)?.engagement || null;
    } catch (_) {}
    return null;
  }

  function lcHero(title, subtitle, actionsHtml) {
    return `
      <div class="card p-6">
        <div class="flex items-start justify-between gap-4 flex-wrap">
          <div>
            <div class="panel-title" style="font-size: clamp(1.25rem, 2vw, 1.6rem);">${lcEsc(title)}</div>
            <div class="panel-subtitle mt-1">${lcEsc(subtitle)}</div>
          </div>
          <div class="flex items-center gap-2 flex-wrap">${actionsHtml || ""}</div>
        </div>
      </div>`;
  }

  function lcTable(headers, rows, opts = {}) {
    if (typeof root.aarBuildTable === "function") return root.aarBuildTable(headers, rows, opts);
    const colSpan = opts.colSpan || headers.length || 1;
    const body = rows.length ? rows.map((cells) =>
      `<tr>${cells.map((c) => `<td>${c == null ? "" : c}</td>`).join("")}</tr>`).join("")
      : `<tr><td colspan="${colSpan}"><div class="py-6 text-center text-sm text-slate-500">${lcEsc(opts.emptyMessage || "No records.")}</div></td></tr>`;
    return `<div class="mt-4 overflow-x-auto"><table class="data-table">
      <thead><tr>${headers.map((h) => `<th>${lcEsc(h)}</th>`).join("")}</tr></thead>
      <tbody>${body}</tbody></table></div>`;
  }

  function lcExtractRows(json) {
    if (!json || typeof json !== "object") return [];
    const keys = ["items", "rows", "data", "documents", "versions"];
    for (const k of keys) {
      if (Array.isArray(json[k])) return json[k];
    }
    for (const v of Object.values(json)) {
      if (Array.isArray(v)) return v;
    }
    return [];
  }

  const LC_DOC_STATUS_CLASSES = {
    parsed: "badge badge-ok", text_parsed: "badge badge-slate",
    needs_review: "badge badge-warn", failed: "badge badge-danger",
    pending: "badge badge-slate", skipped: "badge badge-slate"
  };
  function lcDocStatusBadge(status) {
    return `<span class="${LC_DOC_STATUS_CLASSES[String(status || "").toLowerCase()] || "badge badge-slate"}">${lcEsc(String(status || "--").replace(/_/g, " "))}</span>`;
  }

  function lcMoneySummary(d) {
    const ps = d.parsed_summary || {};
    const t = ps.totals || {};
    const parts = [];
    const kind = lcDocKind(d);
    if (kind === "tb" || kind === "tb_gl") {
      const rows = t.trial_balance_rows || t.rows || 0;
      parts.push(`Trial balance — ${rows} account(s)`
        + ((t.debit || t.credit) ? `, Dr ${lcMoney(t.debit)} / Cr ${lcMoney(t.credit)}` : ""));
    }
    if (kind === "gl" || kind === "tb_gl") {
      parts.push(`General ledger — ${t.journals || 0} journal(s)`
        + ((t.debit || t.credit) ? `, Dr ${lcMoney(t.debit)} / Cr ${lcMoney(t.credit)}` : ""));
    }
    if (kind === "statements") {
      const found = Array.isArray(t.statements_found) ? t.statements_found
        : Object.keys((d.data_json || {}).draft_statements || {});
      parts.push(`Draft financial statements — ${found.length ? found.map((s) => String(s).replace(/_/g, " ")).join(", ") : "recognised"}`);
    }
    if (kind === "schedule" || (kind === "tb_gl" && (t.schedules_found || []).length)
        || ((t.schedules_found || []).length && kind !== "statements")) {
      const found = Array.isArray(t.schedules_found) ? t.schedules_found
        : Object.keys((d.data_json || {}).schedules || {});
      if (found.length) parts.push(`Supporting schedules — ${found.map((s) => String(s).replace(/_/g, " ")).join(", ")}`);
    }
    if (!parts.length && (ps.text_chars || (d.parsed_text || "").length)) {
      parts.push("Text evidence only — no structured financial dataset detected");
    }
    if (!parts.length && String(ps.layout || "") === "workbook") {
      const sheets = ps.sheets || (d.data_json || {}).sheets || [];
      parts.push(`Workbook read — ${sheets.length} sheet(s) parsed, no dataset recognised`);
    }
    const warns = Array.isArray(ps.warnings) ? ps.warnings : [];
    let html = parts.length ? `<div>${lcEsc(parts.join(" · "))}</div>` : "";
    if (warns.length) {
      html += `<div class="text-rose-600 mt-1">${lcEsc(warns[0])}</div>`;
      if (warns.length > 1) html += `<div class="text-slate-400 mt-1">+ ${warns.length - 1} more warning(s)</div>`;
    }
    return html || "--";
  }

  // Dataset-aware classification of what the parser ACTUALLY extracted from a
  // document (review §1). The legacy version recognised only the two single-table
  // layouts (parsed_summary.layout === "trial_balance" / "general_ledger"), so a
  // multi-sheet workbook — whose layout is "workbook" — fell through to
  // "Text evidence" even when its trial balance, journals, draft statements and
  // supporting schedules had been parsed successfully. The classification reads
  // data_json first and parsed_summary second (the compact list endpoint omits
  // data_json), so a workbook is never mislabelled as a trial balance just
  // because it is a workbook.
  function lcDocKind(d) {
    const ps = d.parsed_summary || {};
    const totals = ps.totals || {};
    let data = d.data_json;
    if (typeof data === "string") {
      try { data = JSON.parse(data); } catch (_) { data = {}; }
    }
    data = data || {};
    const sheets = Array.isArray(ps.sheets) ? ps.sheets
      : (Array.isArray(data.sheets) ? data.sheets : []);

    const hasRows = (value) => Array.isArray(value) && value.length > 0;
    const sheetRows = (role) => sheets.some((s) =>
      s && s.role === role && Number(s.rows_parsed || 0) > 0);

    const hasTb =
      Number(totals.trial_balance_rows || 0) > 0 ||
      Number(totals.rows || 0) > 0 ||                       // legacy CSV TB totals
      hasRows(data.trial_balance) ||
      sheetRows("trial_balance");

    const hasGl =
      Number(totals.journals || 0) > 0 ||
      hasRows(data.journals) ||
      sheetRows("general_ledger");

    const statements = data.draft_statements || {};
    const hasStatements = Object.keys(statements).length > 0 ||
      (Array.isArray(totals.statements_found) && totals.statements_found.length > 0) ||
      sheetRows("draft_income_statement") ||
      sheetRows("draft_financial_position") ||
      sheetRows("draft_cash_flows");

    const schedules = data.schedules || {};
    const hasSchedules = Object.keys(schedules).length > 0 ||
      (Array.isArray(totals.schedules_found) && totals.schedules_found.length > 0) ||
      sheetRows("supporting_schedule");

    if (hasTb && hasGl) return "tb_gl";
    if (hasTb) return "tb";
    if (hasGl) return "gl";
    if (hasStatements) return "statements";
    if (hasSchedules) return "schedule";
    if (ps.text_chars || (d.parsed_text || "").length) return "text";
    return null;
  }

  // Back-compat wrapper — existing call sites keep working.
  function lcDocEligibility(d) {
    return lcDocKind(d);
  }

  // Document Centre labels distinguish the document's ACTUAL content
  // (review §1) — a fixed-asset register workbook is not presented as a TB.
  const LC_DOC_KIND_LABELS = {
    tb: "Trial balance",
    gl: "General ledger",
    tb_gl: "Trial balance + general ledger",
    statements: "Draft financial statements",
    schedule: "Supporting schedules",
    text: "Text evidence",
    null: "Not parsed",
  };

  function lcDocKindLabel(kind) {
    return Object.prototype.hasOwnProperty.call(LC_DOC_KIND_LABELS, String(kind))
      ? LC_DOC_KIND_LABELS[String(kind)] : "Not parsed";
  }

  // Snapshot eligibility is a separate concept from classification (review §1):
  // classification says WHAT was extracted; eligibility says whether a given
  // analysis can use it. Statements and schedules are eligible for their own
  // analytical procedures; the engine still decides per test.
  const LC_SNAPSHOT_ELIGIBLE = new Set(["tb", "gl", "tb_gl", "statements", "schedule"]);

  function lcSnapDocList(docs) {
    if (!docs.length) {
      return `<div class="text-sm text-slate-400">No documents uploaded yet — uploaded documents will be listed here.</div>`;
    }
    const rows = docs.map((d) => {
      const kind = lcDocKind(d);
      const on = LC_SNAPSHOT_ELIGIBLE.has(kind);
      const label = lcDocKindLabel(kind);
      return `<label class="flex items-center gap-2 text-sm ${kind ? "text-slate-700" : "text-slate-400"}">
        <input type="checkbox" class="aiSnapDoc" value="${lcEsc(d.id)}" ${on ? "checked" : ""} ${kind ? "" : "disabled"}>
        <span>#${lcEsc(String(d.id))} ${lcEsc(d.file_name || "")}</span>
        <span class="badge badge-slate">${lcEsc(label)}</span>
      </label>`;
    }).join("");
    const anyDataset = docs.some((d) => LC_SNAPSHOT_ELIGIBLE.has(lcDocKind(d)));
    return rows + (anyDataset ? "" :
      `<div class="text-xs text-amber-700 mt-2">None of these documents contain a parsed dataset yet — the analytical engine needs a trial balance, general ledger, draft statements or supporting schedules (CSV/XLSX upload, or Re-parse after installing the server parsers).</div>`);
  }

  function lcKpi(label, value, sub) {
    return `
      <div class="card p-4">
        <div class="text-xs font-semibold uppercase tracking-[0.08em] text-slate-500">${lcEsc(label)}</div>
        <div class="metric-number mt-1">${value == null || value === "" ? "--" : value}</div>
        ${sub ? `<div class="text-xs text-slate-500 mt-1">${sub}</div>` : ""}
      </div>`;
  }

  function lcErrorPanel(message) {
    return `<div class="card p-6"><div class="panel-title">Could not load data</div>
      <div class="panel-subtitle mt-1">${lcEsc(message || "Unknown error")}</div></div>`;
  }

  async function lcMountEngagementBar(host, cid, onChange) {
    const bar = document.createElement("div");
    bar.className = "card p-4 flex items-center justify-between gap-4 flex-wrap";
    bar.innerHTML = `
      <div class="flex items-center gap-3 flex-wrap">
        <span class="text-xs font-semibold uppercase tracking-[0.08em] text-slate-500">Audit Engagement</span>
        <select id="aiActiveEngSelect" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm min-w-[260px]">
          <option value="">Loading engagements...</option>
        </select>
      </div>
      <div class="text-xs text-slate-500" id="aiActiveEngHint">AI Audit Intelligence operates per audit engagement.</div>`;
    host.insertBefore(bar, host.children[1] || null);
    const sel = bar.querySelector("#aiActiveEngSelect");
    let currentEid = lcEngagementId();
    let rows = [];
    try {
      const json = await lcFetch(root.AAR_ENDPOINTS.auditEngagements(cid, {}), { method: "GET" });
      rows = lcExtractRows(json);
    } catch (_) { rows = []; }
    if (currentEid && !rows.some((r) => String(r.id) === String(currentEid))) {
      const active = lcActiveEngagement();
      rows = [active && String(active.id) === String(currentEid) ? active
        : { id: Number(currentEid), engagement_name: `Engagement #${currentEid}` }, ...rows];
    }
    if (!rows.length) {
      sel.innerHTML = `<option value="">No engagements found</option>`;
      return "";
    }
    sel.innerHTML = `<option value="">Select an audit engagement...</option>` +
      rows.map((r) => {
        const label = `${r.engagement_name || r.title || r.name || "Engagement #" + r.id}`;
        const selected = String(r.id) === String(currentEid) ? " selected" : "";
        return `<option value="${lcEsc(r.id)}"${selected}>${lcEsc(label)}</option>`;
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

  function lcRequireEngagement() {
    return `<div class="py-6 text-center text-sm text-slate-500">Select an audit engagement above to view AI Audit Intelligence.</div>`;
  }

  function lcActionMsg(el, text, ok) {
    if (!el) return;
    el.textContent = text || "";
    el.className = `text-xs mt-2 ${ok ? "text-emerald-600" : "text-rose-600"}`;
  }

  // Modal scroll safety — same one-time override as aar_ai_screens.js.
  function lcEnsureModalScrollStyles() {
    if (document.getElementById("pr-modal-scroll-style")) return;
    const st = document.createElement("style");
    st.id = "pr-modal-scroll-style";
    st.textContent = [
      ".pr-modal__dialog{max-height:min(90vh,960px);display:flex;flex-direction:column;overflow:hidden;}",
      ".pr-modal__head,.pr-modal__foot{flex:0 0 auto;}",
      ".pr-modal__body{flex:1 1 auto;min-height:0;overflow-y:auto;overscroll-behavior:contain;-webkit-overflow-scrolling:touch;}",
      "@media (max-width:640px){.pr-modal__dialog{max-height:calc(100vh - 16px);max-height:calc(100dvh - 16px);}}",
      ".pr-modal__body::-webkit-scrollbar{width:8px;}",
      ".pr-modal__body::-webkit-scrollbar-thumb{background:#cbd5e1;border-radius:8px;}",
    ].join("");
    document.head.appendChild(st);
  }

  /* 2026-12-24 fix — same onMount guarantee as aar_ai_screens.js aiOpenModal:
     the dashboard's own aarOpenModal (aar_screens.js) renders opts.footHtml
     but does NOT call opts.onMount, so the Update / Archive / Delete modal
     buttons rendered without handlers. Latch onMount (never runs twice), and
     if the host didn't call it, resolve the freshly mounted modal ourselves
     and fire onMount on it. */
  function lcOpenModal(title, bodyHtml, opts = {}) {
    lcEnsureModalScrollStyles();
    if (typeof root.aarOpenModal === "function") {
      const userOnMount = typeof opts.onMount === "function" ? opts.onMount : null;
      let mounted = false;
      if (userOnMount) {
        opts.onMount = (bodyEl, closeFn) => { mounted = true; userOnMount(bodyEl, closeFn); };
      }
      const ret = root.aarOpenModal(title, bodyHtml, opts);
      if (userOnMount && !mounted) {
        const fireOnMount = () => {
          if (mounted) return;
          let wrap = (ret && typeof ret.querySelector === "function") ? ret : null;
          if (!wrap || !wrap.querySelector(".pr-modal__body")) {
            const mods = document.querySelectorAll(".pr-modal");
            wrap = mods.length ? mods[mods.length - 1] : null;
          }
          if (!wrap) {
            console.warn("[AI Document Lifecycle] modal element not found yet — retrying onMount once.");
            setTimeout(fireOnMount, 60);
            return;
          }
          mounted = true;
          const bodyEl = wrap.querySelector(".pr-modal__body") || wrap;
          const closeFn = () => {
            const closeBtn = wrap.querySelector("[data-close]");
            if (closeBtn) closeBtn.click();
            else wrap.remove();
          };
          userOnMount(bodyEl, closeFn);
        };
        fireOnMount();
      }
      return ret;
    }
    const wrap = document.createElement("div");
    wrap.className = "pr-modal";
    wrap.innerHTML = `
      <div class="pr-modal__backdrop" data-close="1"></div>
      <div class="pr-modal__dialog ${opts.size === "wide" ? "pr-modal__dialog--wide" : ""}">
        <div class="pr-modal__head"><div><h3 class="pr-modal__title">${lcEsc(title)}</h3></div>
        <button type="button" class="badge badge-slate" data-close="1">Close</button></div>
        <div class="pr-modal__body">${bodyHtml || ""}</div>
        ${opts.footHtml ? `<div class="pr-modal__foot">${opts.footHtml}</div>` : ""}
      </div>`;
    document.body.appendChild(wrap);
    wrap.style.display = "flex";
    const close = () => { wrap.remove(); document.removeEventListener("keydown", onKey); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    wrap.querySelectorAll("[data-close]").forEach((el) => el.addEventListener("click", close));
    document.addEventListener("keydown", onKey);
    if (typeof opts.onMount === "function") opts.onMount(wrap.querySelector(".pr-modal__body"), close);
    return wrap;
  }

  function fmtTime(v) {
    if (!v) return "--";
    try { return new Date(v).toLocaleString(); } catch (_) { return String(v); }
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Lifecycle endpoints (mirrors audit_intelligence/document_lifecycle.py;
   * query-string forms of the stock aiDocuments path builders)
   * ─────────────────────────────────────────────────────────────────────── */
  function lcEndpoints(cid) {
    const base = `/api/companies/${encodeURIComponent(cid)}/ai-audit/documents`;
    return {
      update: (docId, eid) => `${base}/${docId}/update?engagement_id=${encodeURIComponent(eid)}`,
      archive: (docId) => `${base}/${docId}/archive`,
      restore: (docId) => `${base}/${docId}/restore`,
      del: (docId, eid, permanent, force) =>
        `${base}/${docId}?engagement_id=${encodeURIComponent(eid)}` +
        (permanent ? "&permanent=true" : "") + (permanent && force ? "&force=true" : ""),
      versions: (docId, eid) => `${base}/${docId}/versions?engagement_id=${encodeURIComponent(eid)}`,
      archived: (eid) => `${base}/archived?engagement_id=${encodeURIComponent(eid)}`,
    };
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Lifecycle modals
   * ─────────────────────────────────────────────────────────────────────── */
  function openUpdateModal(doc, cid, eid, categories, onDone) {
    lcOpenModal(`Update document #${doc.id} — ${doc.file_name || ""}`, `
      <div class="text-sm text-slate-600">Replace the file and/or edit the metadata.
        The previous file is <b>never overwritten</b> — it is kept on the server and
        recorded in the version history, and the replacement is re-parsed automatically.</div>
      <div class="mt-3 grid grid-cols-1 gap-3">
        <div><label class="text-xs text-slate-500">Replacement file (CSV, XLSX, PDF, DOCX, images) — optional</label>
          <input id="aiDocUpdFile" type="file" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
        <div><label class="text-xs text-slate-500">Category</label>
          <select id="aiDocUpdCategory" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
            <option value="">— keep current (${lcEsc(String(doc.category || "").replace(/_/g, " "))}) —</option>
            ${(categories || []).map((c) => `<option value="${lcEsc(c)}">${lcEsc(String(c).replace(/_/g, " "))}</option>`).join("")}
          </select></div>
        <div><label class="text-xs text-slate-500">Period label</label>
          <input id="aiDocUpdPeriod" value="${lcEsc(doc.period_label || "")}" placeholder="e.g. FY2025"
            class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
        <div><label class="text-xs text-slate-500">Notes</label>
          <textarea id="aiDocUpdNotes" rows="2" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
            placeholder="e.g. final version agreed with the client">${lcEsc(doc.notes || "")}</textarea></div>
      </div>
      <div id="aiDocUpdMsg" class="text-xs mt-2"></div>
    `, {
      footHtml: `<button id="aiDocUpdSave" class="badge badge-brand">Save update</button>`,
      onMount: (body, close) => {
        body.closest(".pr-modal").querySelector("#aiDocUpdSave").addEventListener("click", async () => {
          const msg = body.querySelector("#aiDocUpdMsg");
          const fileInput = body.querySelector("#aiDocUpdFile");
          const category = body.querySelector("#aiDocUpdCategory").value;
          const period = body.querySelector("#aiDocUpdPeriod").value;
          const notes = body.querySelector("#aiDocUpdNotes").value;
          if (!fileInput.files[0] && !category && !period && !notes) {
            lcActionMsg(msg, "Nothing to update: choose a file and/or fill at least one field.", false);
            return;
          }
          const btn = body.closest(".pr-modal").querySelector("#aiDocUpdSave");
          btn.disabled = true;
          try {
            const fd = new FormData();
            fd.append("engagement_id", String(eid));
            if (fileInput.files[0]) fd.append("file", fileInput.files[0]);
            if (category) fd.append("category", category);
            fd.append("period_label", period);
            fd.append("notes", notes);
            const res = await lcUpload(lcEndpoints(cid).update(doc.id, eid), fd);
            const d = (res && res.document) || {};
            lcActionMsg(msg, d.parse_status === "failed"
              ? "Updated, but parsing failed — see Re-parse / the warnings column."
              : "Document updated — previous version retained in the history.", true);
            setTimeout(() => { close(); onDone && onDone(); }, 600);
          } catch (err) {
            lcActionMsg(msg, err.message, false);
            btn.disabled = false;
          }
        });
      }
    });
  }

  function openArchiveModal(doc, cid, eid, onDone) {
    lcOpenModal(`Archive document #${doc.id}?`, `
      <div class="text-sm text-slate-600">
        <b>${lcEsc(doc.file_name || "")}</b> will be hidden from the active document centre and
        excluded from new external snapshots. The stored file, its hash and the version history are
        fully retained, and it can be restored at any time from the Archived list below.
      </div>
      <div id="aiDocArchMsg" class="text-xs mt-2"></div>
    `, {
      footHtml: `<button id="aiDocArchYes" class="badge badge-warn">Archive document</button>`,
      onMount: (body, close) => {
        body.closest(".pr-modal").querySelector("#aiDocArchYes").addEventListener("click", async () => {
          const msg = body.querySelector("#aiDocArchMsg");
          const btn = body.closest(".pr-modal").querySelector("#aiDocArchYes");
          btn.disabled = true;
          try {
            await lcFetch(lcEndpoints(cid).archive(doc.id), {
              method: "POST", body: JSON.stringify({ engagement_id: Number(eid) })
            });
            lcActionMsg(msg, "Archived — restore it any time from the Archived list.", true);
            setTimeout(() => { close(); onDone && onDone(); }, 600);
          } catch (err) {
            lcActionMsg(msg, err.message, false);
            btn.disabled = false;
          }
        });
      }
    });
  }

  function openDeleteModal(doc, cid, eid, onDone) {
    const eps = lcEndpoints(cid);
    lcOpenModal(`Delete document #${doc.id} — ${doc.file_name || ""}`, `
      <div class="text-sm text-slate-600">
        <b>Soft delete</b> removes the document from the centre but keeps the stored file, hash and
        version history — it can be restored from the Archived list. It is the safe default.
      </div>
      <label class="flex items-start gap-2 text-sm text-slate-700 mt-3">
        <input type="checkbox" id="aiDocDelPermanent">
        <span><b>Delete permanently instead</b> — removes the database row, the stored file(s)
        and the version history. This cannot be undone. The server refuses while the document is
        referenced by an assembled snapshot or an evidence link.</span>
      </label>
      <label class="flex items-start gap-2 text-sm text-rose-700 mt-2 hidden" id="aiDocDelForceRow">
        <input type="checkbox" id="aiDocDelForce">
        <span><b>Force anyway</b> — break the snapshot / evidence reference and delete.
        This override is recorded in the audit trail.</span>
      </label>
      <div id="aiDocDelMsg" class="text-xs mt-2"></div>
    `, {
      footHtml: `
        <button id="aiDocDelSoft" class="badge badge-slate">Soft delete</button>
        <button id="aiDocDelGo" class="badge badge-danger hidden">Delete permanently</button>`,
      onMount: (body, close) => {
        const modal = body.closest(".pr-modal");
        const permBox = body.querySelector("#aiDocDelPermanent");
        const forceRow = body.querySelector("#aiDocDelForceRow");
        const forceBox = body.querySelector("#aiDocDelForce");
        const softBtn = modal.querySelector("#aiDocDelSoft");
        const permBtn = modal.querySelector("#aiDocDelGo");
        const msg = body.querySelector("#aiDocDelMsg");
        permBox.addEventListener("change", () => {
          permBtn.classList.toggle("hidden", !permBox.checked);
          softBtn.classList.toggle("hidden", permBox.checked);
        });
        async function doDelete(permanent, force) {
          btnGuard(true);
          try {
            const res = await lcFetch(eps.del(doc.id, eid, permanent, force), { method: "DELETE" });
            lcActionMsg(msg, permanent
              ? "Document permanently deleted (recorded in the audit trail)."
              : "Document deleted — restore it any time from the Archived list.", true);
            setTimeout(() => { close(); onDone && onDone(); }, 700);
          } catch (err) {
            // 409 guard: snapshot / evidence references — surface the server's
            // explanation and offer the force override instead of failing silently.
            lcActionMsg(msg, err.message, false);
            if (permanent) forceRow.classList.remove("hidden");
            btnGuard(false);
          }
          function btnGuard(dis) { softBtn.disabled = dis; permBtn.disabled = dis; }
        }
        softBtn.addEventListener("click", () => doDelete(false, false));
        permBtn.addEventListener("click", () => doDelete(true, forceBox.checked));
      }
    });
  }

  async function openVersionsModal(doc, cid, eid) {
    let rows = [];
    let errText = "";
    try {
      const res = await lcFetch(lcEndpoints(cid).versions(doc.id, eid), { method: "GET" });
      rows = lcExtractRows(res);
    } catch (err) { errText = err.message; }
    lcOpenModal(`Version history — document #${doc.id} ${doc.file_name ? "· " + doc.file_name : ""}`, `
      ${errText ? `<div class="text-sm text-rose-600">${lcEsc(errText)}</div>` : ""}
      ${lcTable(["#", "Action", "File", "Size", "SHA-256", "Parse status", "Notes", "When"],
        rows.map((v) => [
          lcEsc("v" + (v.version_no ?? "?")),
          lcEsc(String(v.action || "").replace(/_/g, " ")),
          lcEsc(v.file_name || "—"),
          lcEsc(lcBytes(v.size_bytes)),
          v.sha256 ? `<span class="text-xs text-slate-500" title="${lcEsc(v.sha256)}">${lcEsc(String(v.sha256).slice(0, 12))}…</span>` : "—",
          lcDocStatusBadge(v.parse_status),
          lcEsc(v.notes || "—"),
          lcEsc(fmtTime(v.created_at)),
        ]), { emptyMessage: "No version history recorded yet — updates, archives and deletes will appear here." })}
      <div class="text-xs text-slate-500 mt-3">Version 1 always reflects the original upload state; "update" rows record what the file looked like BEFORE it was replaced, so evidence integrity survives every edit.</div>
    `, { size: "wide" });
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Screen: Document Centre (superset of the original renderer)
   * ─────────────────────────────────────────────────────────────────────── */
  async function renderAiDocumentsLifecycleScreen(me) {
    const host = document.getElementById("screen-aar-ai-document-centre");
    if (!host) return;
    const cid = lcCid(me);
    host.innerHTML = lcHero("Document Centre",
      "Upload, update, archive and delete external financial documents (Mode B). Files are stored engagement-scoped, hashed and versioned.") +
      `<div id="aiDocumentsBody" class="card p-6">Loading...</div>`;
    let eid = await lcMountEngagementBar(host, cid, () => renderAiDocumentsLifecycleScreen(me));
    const body = document.getElementById("aiDocumentsBody");

    async function load() {
      if (!eid) { body.innerHTML = lcRequireEngagement(); return; }
      body.innerHTML = "Loading...";
      try {
        const json = await lcFetch(root.AI_ENDPOINTS.aiDocuments(cid, { engagement_id: eid }), { method: "GET" });
        const docs = lcExtractRows(json);
        const categories = json.categories || [];
        const parsers = json.parsers || {};
        const missingParsers = Object.keys(parsers).filter((k) => !parsers[k]);
        let archivedDocs = [];
        let archivedErr = "";
        try {
          const arch = await lcFetch(lcEndpoints(cid).archived(eid), { method: "GET" });
          archivedDocs = lcExtractRows(arch);
        } catch (err) { archivedErr = err.message; }
        body.innerHTML = `
          <div class="panel-title">Upload document</div>
          <div class="mt-2 grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
            <div><label class="text-xs text-slate-500">File (CSV, XLSX, PDF, DOCX, images)</label>
              <input id="aiDocFile" type="file" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
            <div><label class="text-xs text-slate-500">Category</label>
              <select id="aiDocCategory" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${categories.map((c) => `<option value="${lcEsc(c)}">${lcEsc(String(c).replace(/_/g, " "))}</option>`).join("")}
              </select></div>
            <div><label class="text-xs text-slate-500">Period label</label>
              <input id="aiDocPeriod" placeholder="e.g. FY2025" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
            <div><button id="aiDocUpload" class="badge badge-brand w-full">Upload & Parse</button>
              <div id="aiDocUploadMsg" class="text-xs mt-1"></div></div>
          </div>
          <div class="text-xs text-slate-500 mt-2">Trial balances and general ledgers parse best as CSV/XLSX — those datasets feed the analytical engine. PDF, DOCX and images are always stored and hashed as evidence; their text is extracted only when the server parsers are available.</div>
          ${missingParsers.length ? `
          <div class="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3 mt-3">
            <b>Server parsers not installed:</b> ${lcEsc(missingParsers.join(", "))}.
            Files still upload and are hashed, but their content is not extracted, so affected
            documents stay in "needs review". Install the packages on the server
            (pip install pdfplumber openpyxl python-docx pytesseract) and use Re-parse on the documents.
          </div>` : ""}
          <div class="panel-title mt-6">Documents</div>
          <div id="aiDocsTable"></div>
          <div class="panel-title mt-6">Archived & deleted documents</div>
          <div class="panel-subtitle mt-1">Archived documents are hidden from the active centre and excluded from new snapshots but keep their evidence; deleted documents (soft) can be restored too. Permanent deletion removes files and history and is refused while a snapshot or evidence link still references the document.</div>
          <div id="aiArchDocsTable"></div>
          ${archivedErr ? `<div class="text-xs text-slate-400 mt-1">Archived list unavailable: ${lcEsc(archivedErr)}</div>` : ""}
          <div class="panel-title mt-6">External snapshot</div>
          <div class="panel-subtitle mt-1">Assemble a snapshot from the parsed documents so the analytical engine can run on external data. Trial-balance / general-ledger documents feed the analysis; text-evidence documents contribute consistency signals only.</div>
          <div id="aiSnapDocsWrap" class="mt-2 space-y-1">${lcSnapDocList(docs)}</div>
          <div class="mt-3 flex gap-2 items-center flex-wrap">
            <input id="aiSnapPeriod" type="date" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
            <button id="aiSnapBuild" class="badge badge-brand">Assemble External Snapshot</button>
            <div id="aiSnapMsg" class="text-xs"></div>
          </div>`;

        // lifecycle action buttons per document row
        const actionsHtml = (d) => `
          <div class="flex gap-1 flex-wrap">
            <button class="badge badge-slate" data-reparse="${lcEsc(d.id)}">Re-parse</button>
            <button class="badge badge-slate" data-rescue-reparse="${lcEsc(d.id)}"
              title="Re-parse and, only if the AI-rescue layer is enabled on the server, attempt the LLM rescue (explicitly invoked — never automatic)">Re-parse + AI rescue</button>
            <button class="badge badge-brand" data-update="${lcEsc(d.id)}">Update</button>
            <button class="badge badge-warn" data-archive="${lcEsc(d.id)}">Archive</button>
            <button class="badge badge-slate" data-versions="${lcEsc(d.id)}">Versions</button>
            <button class="badge badge-danger" data-delete="${lcEsc(d.id)}">Delete</button>
          </div>`;

        document.getElementById("aiDocsTable").innerHTML = lcTable(
          ["ID", "File", "Category", "Status", "Parsed", "Period", "Actions"],
          docs.map((d) => [
            lcEsc("#" + d.id), lcEsc(d.file_name || ""),
            lcEsc(String(d.category || "").replace(/_/g, " ")),
            lcDocStatusBadge(d.parse_status),
            lcMoneySummary(d),
            lcEsc(d.period_label || ""),
            actionsHtml(d),
          ]), { emptyMessage: "No documents uploaded yet for this engagement." });

        const byId = (id) => docs.find((d) => String(d.id) === String(id));
        const refresh = () => load();

        // original action: re-parse (deterministic only — the AI rescue is
        // never implicit)
        body.querySelectorAll("[data-reparse]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            try {
              await lcFetch(root.AI_ENDPOINTS.aiDocumentReparse(cid, btn.getAttribute("data-reparse")), {
                method: "POST", body: JSON.stringify({ engagement_id: Number(eid), rescue: false })
              });
              await load();
            } catch (err) { alert(err.message); btn.disabled = false; }
          });
        });
        // explicit AI-rescue re-parse: the endpoint rejects the request with a
        // clear message when the layer is disabled on the server
        body.querySelectorAll("[data-rescue-reparse]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            if (!confirm("Re-parse this document and, if the AI-rescue layer is enabled, send its extracted text to the configured LLM endpoint for rescue? The deterministic result is kept unless the rescued figures pass the arithmetic invariants.")) return;
            btn.disabled = true;
            try {
              await lcFetch(root.AI_ENDPOINTS.aiDocumentReparse(cid, btn.getAttribute("data-rescue-reparse")), {
                method: "POST", body: JSON.stringify({ engagement_id: Number(eid), rescue: true })
              });
              await load();
            } catch (err) { alert(err.message); btn.disabled = false; }
          });
        });
        // lifecycle actions
        body.querySelectorAll("[data-update]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const d = byId(btn.getAttribute("data-update"));
            if (d) openUpdateModal(d, cid, eid, categories, refresh);
          });
        });
        body.querySelectorAll("[data-archive]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const d = byId(btn.getAttribute("data-archive"));
            if (d) openArchiveModal(d, cid, eid, refresh);
          });
        });
        body.querySelectorAll("[data-versions]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const d = byId(btn.getAttribute("data-versions"));
            if (d) openVersionsModal(d, cid, eid);
          });
        });
        body.querySelectorAll("[data-delete]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const d = byId(btn.getAttribute("data-delete"));
            if (d) openDeleteModal(d, cid, eid, refresh);
          });
        });

        // archived / deleted panel
        document.getElementById("aiArchDocsTable").innerHTML = lcTable(
          ["ID", "File", "Category", "State", "Parse status", "Archived at", "Actions"],
          (archivedDocs || []).map((d) => {
            const isArchived = !!d.archived;
            const isDeleted = d.is_active === false && !isArchived;
            return [
              lcEsc("#" + d.id), lcEsc(d.file_name || ""),
              lcEsc(String(d.category || "").replace(/_/g, " ")),
              isArchived
                ? `<span class="badge badge-warn">archived</span>`
                : isDeleted
                  ? `<span class="badge badge-danger">deleted</span>`
                  : `<span class="badge badge-slate">inactive</span>`,
              lcDocStatusBadge(d.parse_status),
              lcEsc(fmtTime(d.archived_at)),
              `<div class="flex gap-1 flex-wrap">
                <button class="badge badge-ok" data-restore="${lcEsc(d.id)}">Restore</button>
                <button class="badge badge-danger" data-purge="${lcEsc(d.id)}">Delete permanently</button>
              </div>`,
            ];
          }), { emptyMessage: "Nothing archived or deleted — the active list above is the full history." });

        body.querySelectorAll("[data-restore]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            try {
              await lcFetch(lcEndpoints(cid).restore(btn.getAttribute("data-restore")), {
                method: "POST", body: JSON.stringify({ engagement_id: Number(eid) })
              });
              await load();
            } catch (err) { alert(err.message); btn.disabled = false; }
          });
        });
        body.querySelectorAll("[data-purge]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const d = (archivedDocs || []).find((x) => String(x.id) === String(btn.getAttribute("data-purge")));
            if (d) openDeleteModal(d, cid, eid, refresh);
          });
        });

        // original action: upload
        document.getElementById("aiDocUpload")?.addEventListener("click", async () => {
          const fileInput = document.getElementById("aiDocFile");
          const msg = document.getElementById("aiDocUploadMsg");
          if (!fileInput || !fileInput.files || !fileInput.files[0]) {
            lcActionMsg(msg, "Choose a file first.", false); return;
          }
          const fd = new FormData();
          fd.append("file", fileInput.files[0]);
          fd.append("engagement_id", String(eid));
          fd.append("category", document.getElementById("aiDocCategory").value);
          fd.append("period_label", document.getElementById("aiDocPeriod").value);
          const btn = document.getElementById("aiDocUpload");
          btn.disabled = true;
          try {
            await lcUpload(root.AI_ENDPOINTS.aiDocuments(cid, { engagement_id: eid }), fd);
            lcActionMsg(msg, "Uploaded and parsed.", true);
            await load();
          } catch (err) {
            lcActionMsg(msg, err.message, false);
          } finally { btn.disabled = false; }
        });

        // original action: external snapshot
        document.getElementById("aiSnapBuild")?.addEventListener("click", async () => {
          const msg = document.getElementById("aiSnapMsg");
          const ids = Array.from(body.querySelectorAll(".aiSnapDoc:checked"))
            .map((el) => parseInt(el.value, 10)).filter((n) => !isNaN(n));
          if (!ids.length) {
            lcActionMsg(msg, "Select at least one document with parsed data "
              + "(trial balance / general ledger / text evidence).", false);
            return;
          }
          try {
            await lcFetch(root.AI_ENDPOINTS.aiExternalSnapshot(cid), {
              method: "POST",
              body: JSON.stringify({ engagement_id: Number(eid), document_ids: ids,
                period_end: document.getElementById("aiSnapPeriod").value || null })
            });
            lcActionMsg(msg, "External snapshot created — run the analysis from the Overview.", true);
          } catch (err) { lcActionMsg(msg, err.message, false); }
        });
      } catch (err) {
        body.innerHTML = lcErrorPanel(err?.message);
      }
    }
    await load();
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Override the document-centre binder entry (additive: originals kept)
   * ─────────────────────────────────────────────────────────────────────── */
  try {
    root.AAR_AI_DOCUMENTS_ORIGINAL = root.AAR_BINDER["aar-ai-document-centre"] || null;
  } catch (_) { /* noop */ }
  root.AAR_BINDER["aar-ai-document-centre"] = renderAiDocumentsLifecycleScreen;
  root.AI_BINDER["aar-ai-document-centre"] = renderAiDocumentsLifecycleScreen;

  console.info("[AI Document Lifecycle] document centre enhanced: "
    + "update / archive / restore / delete / versions / archived list");
})(typeof window !== "undefined" ? window : this);
