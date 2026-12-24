/* =============================================================================
 * aar_ai_screens.js — render functions for the AI Audit Intelligence screens.
 *
 * Pattern-matched to aar_screens.js: one async render fn per screen, mounted
 * into <section id="screen-aar-ai-*">, registered in window.AAR_BINDER via
 * Object.assign at load time (this file loads AFTER aar_screens.js).
 *
 * Helpers NOT exported by aar_screens.js (aarHero, aarExtractRows, aarCid,
 * aarEngagementId, aarMountEngagementBar) are re-implemented locally with the
 * same semantics so no existing file needs modification.
 * ============================================================================ */

(function (root) {
  "use strict";

  /* ─────────────────────────────────────────────────────────────────────────
   * Shared helpers (local copies mirroring aar_screens.js semantics)
   * ─────────────────────────────────────────────────────────────────────── */
  function aiEsc(v) {
    if (typeof root.aarEsc === "function") return root.aarEsc(v);
    return String(v ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#039;");
  }


  async function aiFetch(url, options = {}) {
    // Always prefer the dashboard's central authenticated API client.
    if (typeof root.apiFetch === "function") {
      return root.apiFetch(url, options);
    }

    // Fallback for environments where dashboard apiFetch is unavailable.
    const token =
      (typeof root.getToken === "function" && root.getToken()) || "";

    if (!token) {
      throw new Error("Your session token is missing. Please sign in again.");
    }

    const headers = new Headers(options.headers || {});
    if (!headers.has("Content-Type") && !(options.body instanceof FormData)) {
      headers.set("Content-Type", "application/json");
    }
    headers.set("Authorization", `Bearer ${token}`);

    const res = await fetch(url, {
      ...options,
      headers
    });

    const text = await res.text();
    let json = null;

    try {
      json = text ? JSON.parse(text) : null;
    } catch (_) {
      json = null;
    }

    if (!res.ok) {
      const msg = (json && (json.error || json.message)) || text || `HTTP ${res.status}`;
      throw new Error(typeof msg === "string" ? msg : `HTTP ${res.status}`);
    }

    return json;
  }

  // Multipart upload — apiFetch forces a JSON Content-Type which breaks
  // multipart boundaries, so uploads go through raw fetch with auth only.
  async function aiUpload(url, formData) {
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

  function aiExtractRows(json) {
    if (!json || typeof json !== "object") return [];
    // Keys actually returned by the ai-audit endpoints (routes_core.py,
    // routes_data.py, routes_findings.py, routes_samples.py):
    //   /runs -> "runs", /snapshots -> "snapshots", /change-events ->
    //   "change_events" (POST compare -> "events"), /documents ->
    //   "documents", /account-mappings -> "mappings", /findings ->
    //   "findings", /evidence-links -> "evidence", /samples -> "samples".
    // Without these the Recent runs / History / Findings / Snapshots /
    // Samples tables all render "No records found".
    const keys = [
      "items", "rows", "data",
      "runs", "snapshots", "events", "change_events",
      "documents", "mappings", "findings", "evidence", "samples",
    ];
    for (const k of keys) {
      if (Array.isArray(json[k])) return json[k];
    }
    // Fallback: first array-valued property on the payload (covers
    // list endpoints added later without touching this helper).
    for (const v of Object.values(json)) {
      if (Array.isArray(v)) return v;
    }
    return [];
  }

  function aiCid(me) {
    return (
      window.__PR_ACTIVE_COMPANY_ID__ ||
      window.__PR_CONTEXT__?.companyId ||
      (me && (me.company_id || me.companyId)) ||
      localStorage.getItem("company_id") || ""
    );
  }

  function aiEngagementId() {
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

  function aiActiveEngagement() {
    if (window.__PR_CONTEXT__?.engagement) return window.__PR_CONTEXT__.engagement;
    try {
      const raw = sessionStorage.getItem("fs_pr_active_engagement");
      if (raw) return JSON.parse(raw)?.engagement || null;
    } catch (_) {}
    return null;
  }

  function aiHero(title, subtitle, actionsHtml) {
    return `
      <div class="card p-6">
        <div class="flex items-start justify-between gap-4 flex-wrap">
          <div>
            <div class="panel-title" style="font-size: clamp(1.25rem, 2vw, 1.6rem);">${aiEsc(title)}</div>
            <div class="panel-subtitle mt-1">${aiEsc(subtitle)}</div>
          </div>
          <div class="flex items-center gap-2 flex-wrap">${actionsHtml || ""}</div>
        </div>
      </div>`;
  }

  function aiTable(headers, rows, opts = {}) {
    if (typeof root.aarBuildTable === "function") return root.aarBuildTable(headers, rows, opts);
    const colSpan = opts.colSpan || headers.length || 1;
    const body = rows.length ? rows.map((cells) =>
      `<tr>${cells.map((c) => `<td>${c == null ? "" : c}</td>`).join("")}</tr>`).join("")
      : `<tr><td colspan="${colSpan}"><div class="py-6 text-center text-sm text-slate-500">${aiEsc(opts.emptyMessage || "No records.")}</div></td></tr>`;
    return `<div class="mt-4 overflow-x-auto"><table class="data-table">
      <thead><tr>${headers.map((h) => `<th>${aiEsc(h)}</th>`).join("")}</tr></thead>
      <tbody>${body}</tbody></table></div>`;
  }

  /* Modal scroll safety: the finding modal (supporting figures, ISA refs,
     procedures, review actions) is taller than the viewport, and the host
     stylesheet gives .pr-modal__dialog no height limit — content past the
     fold is unreachable. This one-time override constrains the dialog and
     turns the body into the scroll container, keeping the header and any
     footer actions pinned while the content scrolls. Applies to the host's
     own aarOpenModal too (same pr-modal class convention). Idempotent by id. */
  function aiEnsureModalScrollStyles() {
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

  /* 2026-12-24 fix — why every modal footer button was dead:
     aiOpenModal delegates to the dashboard's own aarOpenModal (aar_screens.js)
     whenever it exists. That host version renders opts.footHtml (the buttons
     are visible) but does NOT honour opts.onMount — the callback where every
     dynamic modal binds its click handlers (AI Findings review actions, sample
     actions, document lifecycle Update/Archive/Delete). Result: buttons
     rendered, handlers never attached. Fix: latch onMount so it can never run
     twice, then if the host didn't call it, resolve the freshly mounted modal
     ourselves (host return value, else the last .pr-modal appended to <body>)
     and fire onMount on it. Works whether or not the host honours onMount,
     with zero double-binding risk. */
  function aiOpenModal(title, bodyHtml, opts = {}) {
    aiEnsureModalScrollStyles();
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
            console.warn("[AI screens] modal element not found yet — retrying onMount once.");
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
        <div class="pr-modal__head"><div><h3 class="pr-modal__title">${aiEsc(title)}</h3></div>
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

  function aiMoney(v) {
    const n = Number(v);
    if (!isFinite(n)) return "--";
    return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  const AI_RATING_CLASSES = {
    critical: "badge badge-danger", high: "badge badge-danger",
    medium: "badge badge-warn", low: "badge badge-slate",
    informational: "badge badge-slate"
  };
  const AI_STATUS_CLASSES = {
    accepted: "badge badge-ok", rejected: "badge badge-slate",
    needs_evidence: "badge badge-warn", escalated: "badge badge-danger",
    converted: "badge badge-brand", unreviewed: "badge badge-warn"
  };
  function aiBadge(rating) {
    return `<span class="${AI_RATING_CLASSES[String(rating || "").toLowerCase()] || "badge badge-slate"}">${aiEsc(String(rating || "--").replace(/_/g, " "))}</span>`;
  }
  function aiStatusBadge(status) {
    return `<span class="${AI_STATUS_CLASSES[String(status || "").toLowerCase()] || "badge badge-slate"}">${aiEsc(String(status || "--").replace(/_/g, " "))}</span>`;
  }

  const AI_DOC_STATUS_CLASSES = {
    parsed: "badge badge-ok", text_parsed: "badge badge-slate",
    needs_review: "badge badge-warn", failed: "badge badge-danger",
    pending: "badge badge-slate", skipped: "badge badge-slate"
  };
  function aiDocStatusBadge(status) {
    return `<span class="${AI_DOC_STATUS_CLASSES[String(status || "").toLowerCase()] || "badge badge-slate"}">${aiEsc(String(status || "--").replace(/_/g, " "))}</span>`;
  }

  /* ── Run observability (2026-12-23): run badges, live stepper, watcher ────
     The backend executes runs ASYNC by default now: POST /runs returns the
     queued row immediately, the worker claims it atomically, reports
     stage/progress onto the row and keeps a heartbeat fresh (ai_schema.sql
     2026-12-23 ALTERs; reap_stale_runs fails crashed workers). These helpers
     poll GET /runs/<id> and render a live stepper — replacing the old blind
     one-shot POST → reload flow (review finding F-03). */
  const AI_RUN_STATUS_CLASSES = {
    queued: "badge badge-slate", running: "badge badge-warn",
    completed: "badge badge-ok", failed: "badge badge-danger"
  };
  function aiRunStatusBadge(status) {
    return `<span class="${AI_RUN_STATUS_CLASSES[String(status || "").toLowerCase()] || "badge badge-slate"}">${aiEsc(String(status || "--").replace(/_/g, " "))}</span>`;
  }

  const AI_RUN_STAGES = [
    { key: "loading", label: "Loading data" },
    { key: "analytics", label: "Analytics" },
    { key: "risk_scoring", label: "Risk scoring" },
    { key: "ai_explanations", label: "AI explanations" },
    { key: "persisting", label: "Saving" },
  ];
  function aiRunStepperHtml(run) {
    const status = String(run?.status || "").toLowerCase();
    const stage = String(run?.stage || "").toLowerCase();
    const idx = AI_RUN_STAGES.findIndex((s) => s.key === stage);
    const pills = AI_RUN_STAGES.map((s, i) => {
      const cls = status === "failed" ? "badge badge-danger"
        : (status === "completed" || (idx >= 0 && i < idx)) ? "badge badge-ok"
        : i === idx ? "badge badge-brand" : "badge badge-slate";
      return `<span class="${cls}">${aiEsc(s.label)}</span>`;
    }).join("");
    let progress = "";
    if (stage === "ai_explanations" && Number(run?.progress_total) > 0) {
      const pct = Math.min(100, Math.round(((run.progress_done || 0) / run.progress_total) * 100));
      progress = `<div class="mt-2 text-xs text-slate-500">Explaining findings — ${aiEsc(run.progress_done ?? 0)} / ${aiEsc(run.progress_total)} (${pct}%)</div>`;
    }
    const aiNote = status === "completed" && run?.ai_status && run.ai_status !== "ok"
      ? `<div class="mt-2 text-xs ${run.ai_status === "circuit_open" ? "text-amber-600" : "text-slate-500"}">${run.ai_status === "circuit_open"
          ? "AI provider failed mid-run — some explanations use the deterministic fallback text."
          : "AI explanations unavailable for this run — deterministic rule-based text shown."}</div>`
      : "";
    const err = status === "failed" && run?.error
      ? `<div class="mt-2 text-xs text-rose-600">${aiEsc(run.error)}</div>` : "";
    return `<div class="flex items-center gap-2 flex-wrap">${pills}</div>${progress}${aiNote}${err}`;
  }

  function aiMountRunProgress(host, run) {
    const el = typeof host === "string" ? document.querySelector(host) : host;
    if (!el) return null;
    let box = document.getElementById("aiRunProgress");
    if (!box) {
      box = document.createElement("div");
      box.id = "aiRunProgress";
      box.className = "card p-4 mb-4";
      el.prepend(box);
    }
    box.innerHTML =
      `<div class="text-xs text-slate-500 mb-1">Run #${aiEsc(run?.id ?? "")} — ${aiRunStatusBadge(run?.status)}</div>` +
      aiRunStepperHtml(run);
    return box;
  }

  async function aiWatchRun(cid, eid, runId, onTick, opts = {}) {
    // Poll GET /runs/<id> with exponential backoff until the run finishes or
    // the deadline passes. Returns the terminal run row; throws on timeout
    // (the UI keeps the last rendered state + points at Analysis History).
    const deadline = Date.now() + (opts.timeoutMs || 10 * 60 * 1000);
    let delay = opts.initialDelayMs || 1500;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, delay));
      const json = await aiFetch(root.AI_ENDPOINTS.aiRun(cid, runId, { engagement_id: eid }), { method: "GET" });
      const run = json?.run || json;
      if (typeof onTick === "function") { try { onTick(run); } catch (_) {} }
      const st = String(run?.status || "").toLowerCase();
      if (st === "completed" || st === "failed") return run;
      delay = Math.min(Math.round(delay * 1.5), 10000);
    }
    throw new Error("The run is still in progress after 10 minutes — check Analysis History; the worker may have been restarted.");
  }

  // Human-readable parse outcome for the Documents table — replaces the raw
  // JSON.stringify(…) dump, and surfaces the FIRST warning in full (the old
  // 90-char slice cut off the actionable part, e.g. which parser is missing).
  function aiDocParseSummary(d) {
    const ps = d.parsed_summary || {};
    const t = ps.totals || {};
    const parts = [];
    if (String(ps.layout || "") === "trial_balance" && (t.rows || 0) > 0) {
      parts.push(`Trial balance — ${t.rows} account(s), Dr ${aiMoney(t.debit)} / Cr ${aiMoney(t.credit)}`);
    } else if (String(ps.layout || "") === "general_ledger" && (t.journals || 0) > 0) {
      parts.push(`General ledger — ${t.journals} journal(s), Dr ${aiMoney(t.debit)} / Cr ${aiMoney(t.credit)}`);
    } else if (ps.text_chars || (d.parsed_text || "").length) {
      parts.push("Text evidence only — no trial-balance / general-ledger layout detected");
    }
    const warns = Array.isArray(ps.warnings) ? ps.warnings : [];
    let html = parts.length ? `<div>${aiEsc(parts[0])}</div>` : "";
    if (warns.length) {
      html += `<div class="text-rose-600 mt-1">${aiEsc(warns[0])}</div>`;
      if (warns.length > 1) html += `<div class="text-slate-400 mt-1">+ ${warns.length - 1} more warning(s)</div>`;
    }
    return html || "--";
  }

  // What a document can contribute to an external snapshot:
  //   tb / gl → parsed dataset feeding the analytical engine
  //   text    → evidence text (FS-vs-TB consistency signals, non-financial indicators)
  function aiDocEligibility(d) {
    const ps = d.parsed_summary || {};
    const t = ps.totals || {};
    const layout = String(ps.layout || "");
    if (layout === "trial_balance" && (t.rows || 0) > 0) return "tb";
    if (layout === "general_ledger" && (t.journals || 0) > 0) return "gl";
    if (ps.text_chars || (d.parsed_text || "").length) return "text";
    return null;
  }

  // Snapshot document picker: checkbox per document, dataset documents
  // pre-selected, unparseable ones disabled with the reason spelled out.
  function aiSnapDocList(docs) {
    if (!docs.length) {
      return `<div class="text-sm text-slate-400">No documents uploaded yet — uploaded documents will be listed here.</div>`;
    }
    const kinds = { tb: "Trial balance", gl: "General ledger", text: "Text evidence" };
    const rows = docs.map((d) => {
      const kind = aiDocEligibility(d);
      const on = kind === "tb" || kind === "gl";
      const label = kind ? kinds[kind] : "Not parsed";
      return `<label class="flex items-center gap-2 text-sm ${kind ? "text-slate-700" : "text-slate-400"}">
        <input type="checkbox" class="aiSnapDoc" value="${aiEsc(d.id)}" ${on ? "checked" : ""} ${kind ? "" : "disabled"}>
        <span>#${aiEsc(String(d.id))} ${aiEsc(d.file_name || "")}</span>
        <span class="badge badge-slate">${aiEsc(label)}</span>
      </label>`;
    }).join("");
    const anyDataset = docs.some((d) => ["tb", "gl"].includes(aiDocEligibility(d)));
    return rows + (anyDataset ? "" :
      `<div class="text-xs text-amber-700 mt-2">None of these documents contain parsed trial-balance / general-ledger data yet — the analytical engine needs a TB or GL (CSV/XLSX upload, or Re-parse after installing the server parsers).</div>`);
  }

  // Human-readable snapshot record counts — replaces the raw JSON.stringify
  // dump in the Records column ({"documents":1,"journals":0,...}).
  function aiSnapRecords(s) {
    const rc = s.record_counts || {};
    if (String(s.mode || "") === "external") {
      const tb = Number(rc.trial_balance_accounts || 0), j = Number(rc.journals || 0),
        d = Number(rc.documents || 0);
      if (!tb && !j) return `${d} doc(s) — text evidence only`;
      return `TB ${tb} · GL journals ${j} · ${d} doc(s)`;
    }
    return `journals ${Number(rc.journals || 0)} · ledger rows ${Number(rc.ledger_rows || 0)}`;
  }

  // Readable change-event card — the snapshot-comparison modal used to dump
  // the raw JSON array, including the misleading "no changes since the
  // previous snapshot" baseline message.
  function aiChangeEventCard(ev) {
    const m = ev.metrics || {};
    const badge = m.baseline
      ? `<span class="badge badge-slate mt-2">baseline — first version recorded</span>`
      : m.no_change ? `<span class="badge badge-slate mt-2">informational — nothing to reassess</span>`
        : `<span class="badge badge-warn mt-2">review required</span>`;
    return `<div class="mt-3 rounded-xl border border-slate-200 p-3">
      <div class="text-sm font-medium">${aiEsc(String(ev.change_type || "").replace(/_/g, " "))}</div>
      <div class="text-sm text-slate-600 mt-1">${aiEsc(ev.summary || "")}</div>
      ${badge}
    </div>`;
  }

  function aiKpi(label, value, sub) {
    return `
      <div class="card p-4">
        <div class="text-xs font-semibold uppercase tracking-[0.08em] text-slate-500">${aiEsc(label)}</div>
        <div class="metric-number mt-1">${value == null || value === "" ? "--" : value}</div>
        ${sub ? `<div class="text-xs text-slate-500 mt-1">${sub}</div>` : ""}
      </div>`;
  }

  function aiErrorPanel(message) {
    return `<div class="card p-6"><div class="panel-title">Could not load data</div>
      <div class="panel-subtitle mt-1">${aiEsc(message || "Unknown error")}</div></div>`;
  }

  async function aiMountEngagementBar(host, cid, onChange) {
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
    let currentEid = aiEngagementId();
    let rows = [];
    try {
      const json = await aiFetch(root.AAR_ENDPOINTS.auditEngagements(cid, {}), { method: "GET" });
      rows = aiExtractRows(json);
    } catch (_) { rows = []; }
    if (currentEid && !rows.some((r) => String(r.id) === String(currentEid))) {
      const active = aiActiveEngagement();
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
        return `<option value="${aiEsc(r.id)}"${selected}>${aiEsc(label)}</option>`;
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

  function aiRequireEngagement() {
    return `<div class="py-6 text-center text-sm text-slate-500">Select an audit engagement above to view AI Audit Intelligence.</div>`;
  }

  function aiActionMsg(el, text, ok) {
    if (!el) return;
    el.textContent = text || "";
    el.className = `text-xs mt-2 ${ok ? "text-emerald-600" : "text-rose-600"}`;
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Screen 1: Intelligence Overview
   * ─────────────────────────────────────────────────────────────────────── */
  async function renderAiOverviewScreen(me) {
    const host = document.getElementById("screen-aar-ai-overview");
    if (!host) return;
    const cid = aiCid(me);
    host.innerHTML = aiHero("AI Audit Intelligence",
      "Run analyses, review risk distribution and monitor the engagement's audit intelligence status.",
      `<button id="aiRunAnalysis" class="badge badge-brand">Run Analysis</button>
       <button id="aiNewSnapshot" class="badge badge-slate">New Snapshot</button>`) +
      `<div id="aiOverviewBody" class="space-y-6"><div class="card p-6">Loading...</div></div>`;

    let eid = await aiMountEngagementBar(host, cid, () => renderAiOverviewScreen(me));
    const body = document.getElementById("aiOverviewBody");

    async function load() {
      if (!eid) { body.innerHTML = aiRequireEngagement(); return; }
      body.innerHTML = `<div class="card p-6">Loading intelligence overview...</div>`;
      try {
        const json = await aiFetch(root.AI_ENDPOINTS.aiOverview(cid, { engagement_id: eid }), { method: "GET" });
        const o = (json && json.overview) || {};
        const byRating = o.findings_by_rating || {};
        const lastRun = o.last_run || null;
        const snap = o.latest_snapshot || null;
        const summary = (lastRun && lastRun.summary) || {};
        body.innerHTML = `
          <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
            ${aiKpi("Tests performed", o.total_tests ?? 0)}
            ${aiKpi("Critical findings", byRating.critical ?? 0)}
            ${aiKpi("High-risk findings", byRating.high ?? 0)}
            ${aiKpi("Medium / Low", (byRating.medium ?? 0) + " / " + (byRating.low ?? 0))}
            ${aiKpi("Unresolved findings", o.unreviewed_findings ?? 0, `${o.reviewed_findings ?? 0} reviewed`)}
            ${aiKpi("Analysis runs", o.total_runs ?? 0, lastRun ? `last: ${aiEsc(String(lastRun.status || ""))}` : "")}
            ${aiKpi("Data mode", o.mode === "integrated" ? "Integrated client" : "External documents",
                    snap ? `snapshot #${snap.snapshot_no}` : "no snapshot yet")}
            ${aiKpi("Unassessed changes", o.unassessed_changes ?? 0, "accounting changes during audit")}
          </div>
          <div class="card p-6">
            <div class="panel-title">Latest run</div>
            <div class="panel-subtitle mt-1">${lastRun ? aiEsc(lastRun.summary?.narrative || "Run in progress or no narrative available.") : "No analysis has been run yet — use Run Analysis."}</div>
            <div id="aiRunProgressHost" class="mt-3"></div>
            <div class="mt-3 flex gap-2 flex-wrap">
              <button id="aiGoFindings" class="badge badge-brand">Open AI Findings</button>
              <button id="aiGoHistory" class="badge badge-slate">Analysis History</button>
              <button id="aiGoSnapshots" class="badge badge-slate">Data Snapshots</button>
            </div>
          </div>
          <div class="card p-6">
            <div class="panel-title">Recent runs</div>
            <div id="aiRecentRuns">Loading...</div>
          </div>`;

        const runsJson = await aiFetch(root.AI_ENDPOINTS.aiRuns(cid, { engagement_id: eid }), { method: "GET" });
        const runs = aiExtractRows(runsJson).slice(0, 8);
        document.getElementById("aiRecentRuns").innerHTML = aiTable(
          ["Run", "Status", "Mode", "Tests", "Engine", "Started", "Finished"],
          runs.map((r) => [aiEsc("#" + r.id), aiRunStatusBadge(r.status), aiEsc(r.mode || ""),
            aiEsc(r.test_count ?? 0), aiEsc(r.engine_version || ""), aiEsc(fmtTime(r.started_at)),
            aiEsc(fmtTime(r.finished_at))]));

        document.getElementById("aiGoFindings")?.addEventListener("click", () =>
          window.location.hash = "screen=aar-ai-findings");
        document.getElementById("aiGoHistory")?.addEventListener("click", () =>
          window.location.hash = "screen=aar-ai-history");
        document.getElementById("aiGoSnapshots")?.addEventListener("click", () =>
          window.location.hash = "screen=aar-ai-snapshots");
      } catch (err) {
        body.innerHTML = aiErrorPanel(err?.message);
      }
    }

    document.getElementById("aiRunAnalysis")?.addEventListener("click", async () => {
      if (!eid) return;
      const btn = document.getElementById("aiRunAnalysis");
      btn.disabled = true; btn.textContent = "Starting...";
      try {
        const res = await aiFetch(root.AI_ENDPOINTS.aiRuns(cid, { engagement_id: eid }), {
          method: "POST", body: JSON.stringify({ engagement_id: Number(eid) })
        });
        const run = res?.run || null;
        // Runs are async by default now — watch the run row and render the
        // live stepper. A duplicate trigger returns the already-active run,
        // which this watcher attaches to seamlessly.
        if (run && (run.status === "queued" || run.status === "running")) {
          aiMountRunProgress(document.getElementById("aiRunProgressHost"), run);
          const finished = await aiWatchRun(cid, eid, run.id,
            (r) => aiMountRunProgress(document.getElementById("aiRunProgressHost"), r));
          if (finished.status === "failed") {
            aiOpenModal("Run failed", `<div class="text-sm text-rose-600">${aiEsc(finished.error || "The analysis run failed — see Analysis History.")}</div>`);
          }
        }
        await load();
      } catch (err) {
        aiOpenModal("Run failed", `<div class="text-sm text-rose-600">${aiEsc(err?.message)}</div>`);
      } finally {
        btn.disabled = false; btn.textContent = "Run Analysis";
      }
    });
    document.getElementById("aiNewSnapshot")?.addEventListener("click", async () => {
      if (!eid) return;
      try {
        const eng = aiActiveEngagement() || {};
        await aiFetch(root.AI_ENDPOINTS.aiSnapshots(cid, { engagement_id: eid }), {
          method: "POST",
          body: JSON.stringify({ engagement_id: Number(eid), period_end: eng.fiscal_year_end || null })
        });
        await load();
      } catch (err) {
        aiOpenModal("Snapshot failed", `<div class="text-sm text-rose-600">${aiEsc(err?.message)}</div>`);
      }
    });

    await load();
  }

  function fmtTime(v) {
    // Datetimes arrive either ISO ("2026-12-15T09:14:00") or as Flask's
    // http_date RFC-1123 strings ("Tue, 15 Dec 2026 09:14:00 GMT"). The old
    // String.replace("T", " ") corrupted the weekday ("Tue" → " ue") which
    // rendered as "ue, 15 Dec 2026" — parse and re-format instead of slicing.
    if (!v) return "--";
    const s = String(v).trim();
    if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s; // date-only, show as-is
    const d = new Date(s);
    if (!isNaN(d.getTime())) {
      const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
      const two = (n) => String(n).padStart(2, "0");
      const date = `${two(d.getDate())} ${months[d.getMonth()]} ${d.getFullYear()}`;
      return /\d{1,2}:\d{2}/.test(s) ? `${date} ${two(d.getHours())}:${two(d.getMinutes())}` : date;
    }
    // Unparseable: strip only an ISO "T" between digits — never touch the "T"
    // inside a weekday name.
    return s.replace(/(\d)T(\d)/g, "$1 $2").slice(0, 16);
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Screen 2: Data Sources
   * ─────────────────────────────────────────────────────────────────────── */
  async function renderAiDataSourcesScreen(me) {
    const host = document.getElementById("screen-aar-ai-data-sources");
    if (!host) return;
    const cid = aiCid(me);
    host.innerHTML = aiHero("Audit Data Sources",
      "Where the analytical data comes from and whether it reconciles before analysis.") +
      `<div id="aiDataSourcesBody" class="card p-6">Loading...</div>`;
    let eid = await aiMountEngagementBar(host, cid, () => renderAiDataSourcesScreen(me));
    const body = document.getElementById("aiDataSourcesBody");
    async function load() {
      if (!eid) { body.innerHTML = aiRequireEngagement(); return; }
      body.innerHTML = "Loading...";
      try {
        const json = await aiFetch(root.AI_ENDPOINTS.aiDataSources(cid, { engagement_id: eid }), { method: "GET" });
        const ds = (json && json.data_sources) || {};
        const v = ds.validation || {};
        const checks = (v.checks || []).map((c) => [
          aiEsc(c.check || ""), c.ok ? `<span class="badge badge-ok">OK</span>` : `<span class="badge badge-danger">Flag</span>`,
          aiEsc(c.detail || "")]);
        body.innerHTML = `
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
            ${aiKpi("Data mode", ds.mode === "integrated" ? "Integrated client" : "External documents",
              ds.target_company_name ? aiEsc(ds.target_company_name)
                : ds.target_company_id ? `client company #${ds.target_company_id}` : "document-based")}
            ${aiKpi("Reconciliation", v.all_ok ? "Passed" : "Discrepancies",
              `${v.discrepancy_count ?? 0} flagged check(s)`)}
            ${aiKpi("Latest snapshot", ds.latest_snapshot ? `#${ds.latest_snapshot.snapshot_no}` : "None",
              ds.latest_snapshot ? aiEsc(fmtTime(ds.latest_snapshot.created_at)) : "create one to start")}
          </div>
          <div class="panel-title mt-4">Validation and reconciliation checks</div>
          ${aiTable(["Check", "Result", "Detail"], checks, { emptyMessage: "No checks available." })}
          ${ds.mode === "external" ? `
            <div class="panel-title mt-4">Parsed documents available</div>
            ${aiTable(["Document", "Category", "Parse status", "Period"],
              (ds.documents || []).map((d) => [aiEsc(d.file_name || ""), aiEsc(String(d.category || "").replace(/_/g, " ")),
                aiEsc(d.parse_status || ""), aiEsc(d.period_label || "")]))}
            <div class="text-xs text-slate-500 mt-2">Upload trial balances and ledgers in the Document Centre, then assemble an external snapshot.</div>`
          : `<div class="text-xs text-slate-500 mt-3">Integrated mode reads the client's records directly through controlled read-only services (journals: ${aiEsc(String((ds.journal_bounds || {}).n ?? 0))}, ledger rows: ${aiEsc(String((ds.ledger_bounds || {}).n ?? 0))}).</div>`}
        `;
      } catch (err) {
        body.innerHTML = aiErrorPanel(err?.message);
      }
    }
    await load();
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Screen 3: Document Centre
   * ─────────────────────────────────────────────────────────────────────── */
  async function renderAiDocumentsScreen(me) {
    const host = document.getElementById("screen-aar-ai-document-centre");
    if (!host) return;
    const cid = aiCid(me);
    host.innerHTML = aiHero("Document Centre",
      "Upload and parse external financial documents (Mode B). Files are stored engagement-scoped and hashed.") +
      `<div id="aiDocumentsBody" class="card p-6">Loading...</div>`;
    let eid = await aiMountEngagementBar(host, cid, () => renderAiDocumentsScreen(me));
    const body = document.getElementById("aiDocumentsBody");

    async function load() {
      if (!eid) { body.innerHTML = aiRequireEngagement(); return; }
      body.innerHTML = "Loading...";
      try {
        const json = await aiFetch(root.AI_ENDPOINTS.aiDocuments(cid, { engagement_id: eid }), { method: "GET" });
        const docs = aiExtractRows(json);
        const categories = json.categories || [];
        const parsers = json.parsers || {};
        const missingParsers = Object.keys(parsers).filter((k) => !parsers[k]);
        body.innerHTML = `
          <div class="panel-title">Upload document</div>
          <div class="mt-2 grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
            <div><label class="text-xs text-slate-500">File (CSV, XLSX, PDF, DOCX, images)</label>
              <input id="aiDocFile" type="file" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
            <div><label class="text-xs text-slate-500">Category</label>
              <select id="aiDocCategory" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                ${categories.map((c) => `<option value="${aiEsc(c)}">${aiEsc(String(c).replace(/_/g, " "))}</option>`).join("")}
              </select></div>
            <div><label class="text-xs text-slate-500">Period label</label>
              <input id="aiDocPeriod" placeholder="e.g. FY2025" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
            <div><button id="aiDocUpload" class="badge badge-brand w-full">Upload & Parse</button>
              <div id="aiDocUploadMsg" class="text-xs mt-1"></div></div>
          </div>
          <div class="text-xs text-slate-500 mt-2">Trial balances and general ledgers parse best as CSV/XLSX — those datasets feed the analytical engine. PDF, DOCX and images are always stored and hashed as evidence; their text is extracted only when the server parsers are available.</div>
          ${missingParsers.length ? `
          <div class="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3 mt-3">
            <b>Server parsers not installed:</b> ${aiEsc(missingParsers.join(", "))}.
            Files still upload and are hashed, but their content is not extracted, so affected
            documents stay in "needs review". Install the packages on the server
            (pip install pdfplumber openpyxl python-docx pytesseract) and use Re-parse on the documents.
          </div>` : ""}
          <div class="panel-title mt-6">Documents</div>
          <div id="aiDocsTable"></div>
          <div class="panel-title mt-6">External snapshot</div>
          <div class="panel-subtitle mt-1">Assemble a snapshot from the parsed documents so the analytical engine can run on external data. Trial-balance / general-ledger documents feed the analysis; text-evidence documents contribute consistency signals only.</div>
          <div id="aiSnapDocsWrap" class="mt-2 space-y-1">${aiSnapDocList(docs)}</div>
          <div class="mt-3 flex gap-2 items-center flex-wrap">
            <input id="aiSnapPeriod" type="date" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
            <button id="aiSnapBuild" class="badge badge-brand">Assemble External Snapshot</button>
            <div id="aiSnapMsg" class="text-xs"></div>
          </div>`;

        document.getElementById("aiDocsTable").innerHTML = aiTable(
          ["ID", "File", "Category", "Status", "Parsed", "Period", "Actions"],
          docs.map((d) => [
            aiEsc("#" + d.id), aiEsc(d.file_name || ""),
            aiEsc(String(d.category || "").replace(/_/g, " ")),
            aiDocStatusBadge(d.parse_status),
            aiDocParseSummary(d),
            aiEsc(d.period_label || ""),
            `<button class="badge badge-slate" data-reparse="${aiEsc(d.id)}">Re-parse</button>`
          ]), { emptyMessage: "No documents uploaded yet for this engagement." });

        body.querySelectorAll("[data-reparse]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            try {
              await aiFetch(root.AI_ENDPOINTS.aiDocumentReparse(cid, btn.getAttribute("data-reparse")), {
                method: "POST", body: JSON.stringify({ engagement_id: Number(eid) })
              });
              await load();
            } catch (err) { alert(err.message); btn.disabled = false; }
          });
        });

        document.getElementById("aiDocUpload")?.addEventListener("click", async () => {
          const fileInput = document.getElementById("aiDocFile");
          const msg = document.getElementById("aiDocUploadMsg");
          if (!fileInput || !fileInput.files || !fileInput.files[0]) {
            aiActionMsg(msg, "Choose a file first.", false); return;
          }
          const fd = new FormData();
          fd.append("file", fileInput.files[0]);
          fd.append("engagement_id", String(eid));
          fd.append("category", document.getElementById("aiDocCategory").value);
          fd.append("period_label", document.getElementById("aiDocPeriod").value);
          const btn = document.getElementById("aiDocUpload");
          btn.disabled = true;
          try {
            await aiUpload(root.AI_ENDPOINTS.aiDocuments(cid, { engagement_id: eid }), fd);
            aiActionMsg(msg, "Uploaded and parsed.", true);
            await load();
          } catch (err) {
            aiActionMsg(msg, err.message, false);
          } finally { btn.disabled = false; }
        });

        document.getElementById("aiSnapBuild")?.addEventListener("click", async () => {
          const msg = document.getElementById("aiSnapMsg");
          const ids = Array.from(body.querySelectorAll(".aiSnapDoc:checked"))
            .map((el) => parseInt(el.value, 10)).filter((n) => !isNaN(n));
          if (!ids.length) {
            aiActionMsg(msg, "Select at least one document with parsed data "
              + "(trial balance / general ledger / text evidence).", false);
            return;
          }
          try {
            await aiFetch(root.AI_ENDPOINTS.aiExternalSnapshot(cid), {
              method: "POST",
              body: JSON.stringify({ engagement_id: Number(eid), document_ids: ids,
                period_end: document.getElementById("aiSnapPeriod").value || null })
            });
            aiActionMsg(msg, "External snapshot created — run the analysis from the Overview.", true);
          } catch (err) { aiActionMsg(msg, err.message, false); }
        });
      } catch (err) {
        body.innerHTML = aiErrorPanel(err?.message);
      }
    }
    await load();
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Screen 4: Financial Analysis
   * ─────────────────────────────────────────────────────────────────────── */
  async function renderAiFinancialAnalysisScreen(me) {
    const host = document.getElementById("screen-aar-ai-financial-analysis");
    if (!host) return;
    const cid = aiCid(me);
    const eng = aiActiveEngagement() || {};

    function formatDateForInput(dateVal) {
      if (!dateVal) return "";
      const iso = String(dateVal);
      if (/^\d{4}-\d{2}-\d{2}/.test(iso)) return iso.slice(0, 10);
      const parsed = new Date(iso);
      return !isNaN(parsed.getTime()) ? parsed.toISOString().slice(0, 10) : "";
    }

    function faNumber(value, decimals = 2) {
      const n = Number(value);
      if (!Number.isFinite(n)) return "--";
      return n.toLocaleString("en-US", {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals
      });
    }

    function faRatioValue(key, value) {
      if (value == null || value === "") return "--";
      const n = Number(value);
      if (!Number.isFinite(n)) return aiEsc(String(value));
      const percentKeys = new Set([
        "net_profit_margin", "gross_profit_margin", "operating_profit_margin",
        "opex_ratio", "depreciation_to_ppe", "inventory_to_current_assets",
        "return_on_assets", "return_on_equity"
      ]);
      const dayKeys = new Set(["days_sales_outstanding", "inventory_days", "payables_days"]);
      if (percentKeys.has(key)) return `${faNumber(n * 100)}%`;
      if (dayKeys.has(key)) return `${faNumber(n)} days`;
      if (key === "working_capital") return faNumber(n);
      return `${faNumber(n, 4)}x`;
    }

    const ratioLabels = {
      asset_turnover: "Asset turnover",
      cash_ratio: "Cash ratio",
      current_ratio: "Current ratio",
      days_sales_outstanding: "Days sales outstanding",
      debt_to_equity: "Debt to equity",
      depreciation_to_ppe: "Depreciation to net PPE",
      gearing: "Gearing",
      gross_profit_margin: "Gross profit margin",
      interest_coverage: "Interest coverage",
      inventory_days: "Inventory days",
      inventory_to_current_assets: "Inventory to current assets",
      inventory_turnover: "Inventory turnover",
      net_profit_margin: "Net profit margin",
      operating_profit_margin: "Operating profit margin",
      opex_ratio: "Operating expenses ratio",
      payables_days: "Payables days",
      quick_ratio: "Quick ratio",
      receivables_to_revenue: "Receivables to revenue",
      receivables_turnover: "Receivables turnover",
      return_on_assets: "Return on assets",
      return_on_equity: "Return on equity",
      working_capital: "Working capital"
    };

    host.innerHTML = aiHero("AI Financial Analysis",
      "Deterministic ratios and comparative analysis — every figure traces to the accounting records.",
      `<input id="aiFaPeriod" type="date" value="${aiEsc(formatDateForInput(eng.fiscal_year_end))}"
        class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
       <input id="aiFaPrior" placeholder="Prior period ends (comma-separated dates)" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm md:w-72">
       <button id="aiFaLoad" class="badge badge-brand">Analyse</button>`) +
      `<div id="aiFaBody" class="card p-6">Select a period and press Analyse.</div>`;

    await aiMountEngagementBar(host, cid, () => renderAiFinancialAnalysisScreen(me));
    const body = document.getElementById("aiFaBody");

    async function load() {
      const eid = aiEngagementId();
      const period = document.getElementById("aiFaPeriod")?.value;
      if (!eid || !period) {
        body.innerHTML = `<div class="py-4 text-sm text-slate-500">Select an engagement and period.</div>`;
        return;
      }
      body.innerHTML = "Analysing...";
      const loadButton = document.getElementById("aiFaLoad");
      if (loadButton) loadButton.disabled = true;

      try {
        const priorRaw = (document.getElementById("aiFaPrior")?.value || "").trim();
        const prior = priorRaw ? priorRaw.split(",").map((s) => s.trim()).filter(Boolean).join(",") : "";
        const json = await aiFetch(root.AI_ENDPOINTS.aiFinancialAnalysis(cid, {
          engagement_id: eid, period_end: period, prior_period_ends: prior
        }), { method: "GET" });

        const ratios = json.ratios || {};
        const derived = ratios.derived || {};
        const validation = json.validation || {};
        const checks = Array.isArray(validation.checks) ? validation.checks : [];
        const ratioEntries = Object.entries(ratios).filter(([key, item]) =>
          key !== "derived" && item && typeof item === "object" && Object.prototype.hasOwnProperty.call(item, "value"));

        const overviewCards = [
          ["Revenue", derived.revenue],
          ["Net profit", derived.net_profit],
          ["Net margin", faRatioValue("net_profit_margin", ratios.net_profit_margin?.value)],
          ["Gross margin", faRatioValue("gross_profit_margin", ratios.gross_profit_margin?.value)],
          ["Current ratio", faRatioValue("current_ratio", ratios.current_ratio?.value)],
          ["Quick ratio", faRatioValue("quick_ratio", ratios.quick_ratio?.value)],
          ["DSO", faRatioValue("days_sales_outstanding", ratios.days_sales_outstanding?.value)],
          ["Inventory days", faRatioValue("inventory_days", ratios.inventory_days?.value)],
          ["Debt / equity", faRatioValue("debt_to_equity", ratios.debt_to_equity?.value)],
          ["Interest cover", faRatioValue("interest_coverage", ratios.interest_coverage?.value)],
          ["Working capital", derived.working_capital ?? ratios.working_capital?.value],
          ["Return on equity", faRatioValue("return_on_equity", ratios.return_on_equity?.value)]
        ];

        const ratioRows = ratioEntries.map(([key, item]) => [
          aiEsc(ratioLabels[key] || key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())),
          aiEsc(faRatioValue(key, item.value)),
          aiEsc(item.formula || "--")
        ]);

        const verticalRows = (Array.isArray(json.vertical) ? json.vertical : []).map((row) => [
          aiEsc(String(row.classification || "").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())),
          aiMoney(row.amount),
          row.pct_of_revenue == null ? "--" : `${faNumber(row.pct_of_revenue)}%`
        ]);

        const horizontal = json.horizontal || {};
        const horizontalRows = Array.isArray(horizontal.rows) ? horizontal.rows : [];
        const movementRows = horizontalRows.map((row) => [
          aiEsc(row.account_code || ""),
          aiEsc(row.account_name || ""),
          aiMoney(row.current),
          aiMoney(row.prior),
          aiMoney(row.movement),
          row.movement_pct == null ? "--" : `${faNumber(row.movement_pct)}%`,
          aiEsc(String(row.classification || "").replace(/_/g, " ")),
          row.notable ? `<span class="badge badge-warn">Notable</span>` : ""
        ]);

        const failedChecks = checks.filter((check) => !check.ok);
        const checkRows = checks.map((check) => [
          aiEsc(String(check.check || "").replace(/_/g, " ")),
          check.ok ? `<span class="badge badge-ok">Passed</span>` : `<span class="badge badge-danger">Flagged</span>`,
          aiEsc(check.detail || ""),
          check.difference == null ? "--" : aiMoney(check.difference)
        ]);

        const mismatchRows = checks.flatMap((check) =>
          (Array.isArray(check.mismatches) ? check.mismatches : []).map((mismatch) => {
            const accountCode = mismatch.account || "";
            const accountName = mismatch.account_name || accountCode || "Unnamed account";
            return [
              `<div><div class="font-medium">${aiEsc(accountName)}</div><div class="text-xs text-slate-500">${aiEsc(accountCode)}</div></div>`,
              aiMoney(mismatch.ledger_derived),
              aiMoney(mismatch.tb),
              aiMoney(mismatch.difference),
              aiEsc(check.period || "")
            ];
          })
        );
        const negativeBalanceChecks = checks.filter((check) =>
          check.check === "trial_balance_negative_balances" && Array.isArray(check.accounts));
        const negativeAccounts = negativeBalanceChecks.flatMap((check) => {
          if (Array.isArray(check.account_details) && check.account_details.length) {
            return check.account_details;
          }
          // Backward compatibility with responses generated before account_details.
          return check.accounts.map((account) => ({ account, account_name: account }));
        });
        const uniqueNegativeAccounts = [...new Map(
          negativeAccounts.map((item) => [item.account, item])
        ).values()];

        const derivedRows = Object.entries(derived).map(([key, value]) => [
          aiEsc(key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())),
          aiMoney(value)
        ]);

        body.innerHTML = `
          <div class="flex items-center justify-between gap-3 flex-wrap mb-3">
            <div>
              <div class="panel-title">Financial overview</div>
              <div class="panel-subtitle mt-1">Reporting period ended ${aiEsc(json.period_end || period)}</div>
            </div>
            <span class="badge ${validation.all_ok ? "badge-ok" : "badge-warn"}">${validation.all_ok ? "Validation passed" : `${validation.discrepancy_count ?? failedChecks.length} validation issue(s)`}</span>
          </div>
          <div class="grid grid-cols-1 md:grid-cols-3 xl:grid-cols-4 gap-4">
            ${overviewCards.map(([label, value]) => {
              const formatted = typeof value === "string" ? value : (value == null ? "--" : aiMoney(value));
              return aiKpi(label, formatted);
            }).join("")}
          </div>

          <div class="panel-title mt-7">Financial ratio analysis</div>
          <div class="panel-subtitle mt-1">All ratios returned by the analytical engine, with their calculation formulas.</div>
          ${aiTable(["Ratio", "Result", "Formula"], ratioRows, { emptyMessage: "No ratio results were returned." })}

          <div class="panel-title mt-7">Vertical analysis — common-size view</div>
          <div class="panel-subtitle mt-1">Amounts and percentages of revenue, using the classifications returned by the analysis engine.</div>
          ${aiTable(["Classification", "Amount", "% of revenue"], verticalRows, { emptyMessage: "No vertical analysis rows were returned." })}

          <div class="panel-title mt-7">Horizontal analysis — account movements</div>
          <div class="panel-subtitle mt-1">Current-period balances compared with the supplied prior period(s).</div>
          ${aiTable(["Account", "Name", "Current", "Prior", "Movement", "%", "Class", "Indicator"], movementRows,
            { emptyMessage: prior ? "No comparative account movements were returned for these periods." : "No prior-period comparison available — enter one or more prior period-end dates above and analyse again." })}
          <div class="text-xs text-slate-500 mt-2">Total movement: ${aiMoney(horizontal.movement_total ?? 0)}</div>

          <div class="panel-title mt-7">Data validation and reconciliation</div>
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4 mt-3">
            ${aiKpi("Checks performed", checks.length)}
            ${aiKpi("Passed", checks.filter((check) => check.ok).length)}
            ${aiKpi("Flagged", failedChecks.length)}
          </div>
          ${aiTable(["Validation check", "Result", "Details", "Difference"], checkRows,
            { emptyMessage: "No validation checks were returned." })}

          ${mismatchRows.length ? `
            <div class="panel-title mt-6">Trial balance reconciliation differences</div>
            ${aiTable(["Account name / code", "Ledger-derived", "Trial balance", "Difference", "Period"], mismatchRows)}
          ` : ""}

          ${uniqueNegativeAccounts.length ? `
            <div class="panel-title mt-6">Accounts with negative closing balances</div>
            <div class="flex flex-wrap gap-2 mt-2">${uniqueNegativeAccounts.map((item) =>
              `<span class="badge badge-warn" title="${aiEsc(item.account || "")}">${aiEsc(item.account_name || item.account || "Unnamed account")}</span>`
            ).join("")}</div>
            <div class="text-xs text-slate-500 mt-2">Account codes are available on hover for reference.</div>
          ` : ""}

          <details class="mt-6">
            <summary class="cursor-pointer text-sm font-semibold text-slate-700">View all derived financial balances</summary>
            <div class="mt-2">${aiTable(["Derived balance", "Amount"], derivedRows, { emptyMessage: "No derived balances were returned." })}</div>
          </details>
        `;
      } catch (err) {
        body.innerHTML = aiErrorPanel(err?.message);
      } finally {
        if (loadButton) loadButton.disabled = false;
      }
    }

    document.getElementById("aiFaLoad")?.addEventListener("click", load);
    await load();
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Screens 5-9: category-specific findings + Screen 10: all findings
   * ─────────────────────────────────────────────────────────────────────── */
  const AI_CATEGORY_SCREENS = {
    "aar-ai-revenue-risk": {
      title: "Revenue Risk", subtitle: "Revenue recognition, cut-off and receivables indicators — risk indicators, not conclusions.",
      categories: ["revenue_recognition", "cut_off", "receivables"]
    },
    "aar-ai-expense-risk": {
      title: "Expense Risk", subtitle: "Expense understatement, depreciation, provisions, payroll and inventory indicators.",
      categories: ["expense_understatement", "fixed_assets", "inventory", "payroll", "payables"]
    },
    "aar-ai-journal-testing": {
      title: "Journal Entry Testing", subtitle: "Manual journals, year-end entries, reversals, duplicates and statistical outliers.",
      categories: ["journal_entry", "statistics", "transactions", "user_behaviour", "documentation"]
    },
    "aar-ai-earnings-quality": {
      title: "Earnings Quality", subtitle: "Cash conversion, accrual intensity, Beneish screening and multi-year trends.",
      categories: ["earnings_quality", "trend_analysis"]
    },
    "aar-ai-advanced-risk": {
      title: "Advanced Risk Analysis", subtitle: "Going concern, related parties, estimates, bank and cash, concentration.",
      categories: ["going_concern", "related_parties", "bank_cash", "business_risk", "estimates"]
    }
  };

  function renderAiCategoryScreen(screenId) {
    const cfg = AI_CATEGORY_SCREENS[screenId];
    return async function (me) {
      const host = document.getElementById(`screen-${screenId}`);
      if (!host) return;
      const cid = aiCid(me);
      host.innerHTML = aiHero(cfg.title, cfg.subtitle,
        `<button class="badge badge-brand" id="aiCatRun">Run Analysis</button>`) +
        `<div id="aiCatBody" class="card p-6">Loading...</div>`;
      const eid = await aiMountEngagementBar(host, cid, () => renderAiCategoryScreen(screenId)(me));
      const body = document.getElementById("aiCatBody");
      async function load() {
        if (!eid) { body.innerHTML = aiRequireEngagement(); return; }
        body.innerHTML = "Loading findings...";
        try {
          const json = await aiFetch(root.AI_ENDPOINTS.aiFindings(cid, { engagement_id: eid, limit: 300 }), { method: "GET" });
          const all = aiExtractRows(json);
          const rows = all.filter((f) => cfg.categories.includes(String(f.risk_category || "")));
          body.innerHTML = rows.length ? `
            <div class="grid grid-cols-1 md:grid-cols-4 gap-4">
              ${aiKpi("Findings", rows.length)}
              ${aiKpi("Critical / High", rows.filter((f) => ["critical", "high"].includes(f.risk_rating)).length)}
              ${aiKpi("Unreviewed", rows.filter((f) => (f.review_status || "unreviewed") === "unreviewed").length)}
              ${aiKpi("Converted to risks", rows.filter((f) => f.audit_risk_id).length)}
            </div>
            ${aiTable(["Rating", "Finding", "Category", "Impact", "Review", "Actions"],
              rows.map((f) => [
                aiBadge(f.risk_rating),
                `<a href="#" data-open-finding="${aiEsc(f.id)}" class="font-medium text-teal-700 hover:underline">${aiEsc(f.title || "")}</a>
                 <div class="text-xs text-slate-500">${aiEsc(f.test_id || "")} · ${aiEsc(f.finding_ref || "")}</div>`,
                aiEsc(String(f.risk_category || "").replace(/_/g, " ")),
                f.financial_impact != null ? aiMoney(f.financial_impact) : "--",
                aiStatusBadge(f.review_status),
                `<button class="badge badge-slate" data-open-finding="${aiEsc(f.id)}">Investigate</button>`
              ]))}`
            : `<div class="py-6 text-center text-sm text-slate-500">
                 No ${aiEsc(cfg.title.toLowerCase())} findings yet. Run the analysis to generate indicators.</div>`;
          body.querySelectorAll("[data-open-finding]").forEach((a) => {
            a.addEventListener("click", (e) => {
              e.preventDefault();
              const f = all.find((x) => String(x.id) === String(a.getAttribute("data-open-finding")));
              if (f) openFindingModal(cid, eid, f, load);
            });
          });
          document.getElementById("aiCatRun")?.addEventListener("click", () => runAnalysisFlow(cid, eid, load));
        } catch (err) {
          body.innerHTML = aiErrorPanel(err?.message);
        }
      }
      await load();
    };
  }

  async function runAnalysisFlow(cid, eid, after) {
    const btn = document.getElementById("aiCatRun") || document.getElementById("aiRunAnalysis");
    if (btn) { btn.disabled = true; btn.textContent = "Starting..."; }
    try {
      const res = await aiFetch(root.AI_ENDPOINTS.aiRuns(cid, { engagement_id: eid }), {
        method: "POST", body: JSON.stringify({ engagement_id: Number(eid) })
      });
      const run = res?.run || null;
      if (run && (run.status === "queued" || run.status === "running")) {
        // Async run: mount a live stepper at the top of the active AI screen
        // and poll until it finishes (review F-03 — no more blind reload).
        const host = document.querySelector('[id^="screen-aar-ai-"]');
        aiMountRunProgress(host, run);
        const finished = await aiWatchRun(cid, eid, run.id,
          (r) => aiMountRunProgress(host, r));
        if (finished.status === "failed") {
          aiOpenModal("Run failed", `<div class="text-sm text-rose-600">${aiEsc(finished.error || "The analysis run failed — see Analysis History.")}</div>`);
        }
      }
      if (after) await after();
    } catch (err) {
      aiOpenModal("Run failed", `<div class="text-sm text-rose-600">${aiEsc(err?.message)}</div>`);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Run Analysis"; }
    }
  }

  /* ── Screen 10: AI Findings (all) ────────────────────────────────────────── */
  async function renderAiFindingsScreen(me) {
    const host = document.getElementById("screen-aar-ai-findings");
    if (!host) return;
    const cid = aiCid(me);
    host.innerHTML = aiHero("AI Findings",
      "Every AI finding with its basis, suggested procedures and your review actions.",
      `<select id="aiFindRating" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
         <option value="">All ratings</option>
         <option value="critical">Critical</option><option value="high">High</option>
         <option value="medium">Medium</option><option value="low">Low</option>
       </select>
       <select id="aiFindStatus" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
         <option value="">All review statuses</option>
         <option value="unreviewed">Unreviewed</option><option value="accepted">Accepted</option>
         <option value="rejected">Rejected</option><option value="needs_evidence">Needs evidence</option>
         <option value="escalated">Escalated</option><option value="converted">Converted</option>
       </select>
       <button id="aiFindRefresh" class="badge badge-slate">Refresh</button>`) +
      /* 2026-12-24 Stage 2: planning-readiness panel above the findings table */
      `<div id="aiPlanningPanel" class="card p-6" style="margin-bottom:1rem;">Loading planning readiness...</div>` +
      `<div id="aiFindingsBody" class="card p-6">Loading...</div>`;
    const eid = await aiMountEngagementBar(host, cid, () => renderAiFindingsScreen(me));
    const body = document.getElementById("aiFindingsBody");

    /* ── Stage 2 planning bridge (2026-12-24): coverage chip + pack actions ──
       Backend: routes_findings.py —
         GET  /ai-audit/planning/coverage    (readiness snapshot)
         POST /ai-audit/planning/generate-pack (bulk draft planning artifacts)
         POST /ai-audit/planning/advance-stage (gate: plan+materiality approved,
                every accepted finding in the risk register) */
    function aiPlanningUrls() {
      const base = `${aiFindingApiBase()}/api/companies/${encodeURIComponent(String(cid))}/ai-audit/planning`;
      /* Stage 3 fieldwork board (2026-12-25) */
      const fw = `${aiFindingApiBase()}/api/companies/${encodeURIComponent(String(cid))}/ai-audit/fieldwork`;
      return { coverage: `${base}/coverage?engagement_id=${encodeURIComponent(String(eid))}`,
               pack: `${base}/generate-pack`,
               advance: `${base}/advance-stage`,
               fieldwork: `${fw}/overview?engagement_id=${encodeURIComponent(String(eid))}`,
               fwAdvance: `${fw}/advance-stage`,
               board: "#screen=aar-ai-procedures" };
    }
    async function loadPlanning() {
      const panel = document.getElementById("aiPlanningPanel");
      if (!panel) return;
      if (!eid) { panel.innerHTML = ""; return; }
      const urls = aiPlanningUrls();
      try {
        const data = await aiFetch(urls.coverage, { method: "GET" });
        const c = data?.coverage || {};
        const p = data?.planning || {};
        const unc = Array.isArray(c.uncovered) ? c.uncovered.length : 0;
        const mat = p.materiality || {};
        panel.innerHTML = `
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-semibold text-slate-700">Planning readiness (Stage 2)</span>
            <span class="badge ${c.ready ? "badge-brand" : "badge-slate"}">${c.ready ? "findings cleared" : "in progress"}</span>
            <span class="text-xs text-slate-500">stage: ${aiEsc(String(p.workflow_stage || "—"))}</span>
            <span class="text-xs text-slate-500">plan: ${aiEsc(String(p.plan?.status || "none"))}${p.plan_approved ? " (approved)" : ""}</span>
            <span class="text-xs text-slate-500">materiality: ${aiEsc(String(mat.status || "none"))}${p.materiality_approved ? " (approved)" : ""}${mat.materiality_amount != null ? ` (${aiMoney(mat.materiality_amount)})` : ""}</span>
          </div>
          <div class="text-sm text-slate-600" style="margin-top:0.5rem">
            ${c.in_scope ?? 0} accepted findings → risks <b>${c.risk_covered ?? 0}</b> ·
            procedures <b>${c.procedures_covered ?? 0}</b> ·
            workpapers <b>${c.workpaper_covered ?? 0}</b>
            ${unc ? ` · <span class="text-amber-700">${unc} without a risk entry</span>` : ""}
          </div>
          <div id="aiPlanningMsg" class="text-sm text-slate-600" style="margin-top:0.5rem"></div>
          <div class="flex flex-wrap gap-2" style="margin-top:0.75rem">
            <button id="aiGenPack" class="badge badge-brand">Generate planning pack</button>
            <button id="aiAdvanceStage" class="badge badge-slate">Advance to fieldwork</button>
            <button id="aiPlanRefresh" class="badge badge-slate">Refresh</button>
          </div>
          <div id="aiFieldworkStrip"></div>`;
        const msg = document.getElementById("aiPlanningMsg");
        document.getElementById("aiPlanRefresh")?.addEventListener("click", () => loadPlanning());
        document.getElementById("aiGenPack")?.addEventListener("click", async () => {
          if (!window.confirm("Generate the planning pack? This bulk-creates risk register entries and planned procedures from ACCEPTED findings, plus draft materiality (ISA 320) and a draft audit plan (ISA 300). Everything stays draft until you approve it.")) return;
          if (msg) msg.textContent = "Generating planning pack…";
          try {
            const res = await aiFetch(urls.pack, { method: "POST", body: JSON.stringify({ engagement_id: Number(eid) }) });
            const bits = [];
            if (res?.risks_created != null) bits.push(`${res.risks_created} risk(s) created${res.risks_deduped ? `, ${res.risks_deduped} deduplicated` : ""}`);
            if (res?.procedures_created != null) bits.push(`${res.procedures_created} planned procedure(s)`);
            if (res?.materiality_action) bits.push(`materiality: ${String(res.materiality_action).replace(/_/g, " ")}`);
            if (res?.plan_action) bits.push(`plan: ${String(res.plan_action).replace(/_/g, " ")}`);
            if (res?.stage_action) bits.push(`stage: ${String(res.stage_action).replace(/_/g, " ")}`);
            if (msg) msg.textContent = bits.length ? `Planning pack done — ${bits.join(" · ")}. Approve the plan and materiality, then advance to fieldwork.` : "Planning pack done.";
            await loadPlanning();
            await load();
          } catch (err) {
            if (msg) msg.textContent = err.message;
          }
        });
        document.getElementById("aiAdvanceStage")?.addEventListener("click", async () => {
          if (msg) msg.textContent = "Checking the planning gate…";
          try {
            const res = await aiFetch(urls.advance, { method: "POST", body: JSON.stringify({ engagement_id: Number(eid) }) });
            if (res?.ready) {
              if (msg) msg.textContent = "Gate cleared — engagement advanced to fieldwork.";
            } else {
              const missing = Array.isArray(res?.missing) ? res.missing : ["Unknown gate state."];
              if (msg) msg.innerHTML = `<span class="text-amber-700">Not ready yet:</span><ul style="margin:0.25rem 0 0 1.25rem">${missing.map((m) => `<li>${aiEsc(String(m))}</li>`).join("")}</ul>`;
            }
            await loadPlanning();
          } catch (err) {
            if (msg) msg.textContent = err.message;
          }
        });
        /* ── Stage 3 fieldwork strip (2026-12-25): appears once the
           engagement reaches workflow_stage "fieldwork" or later ── */
        const STAGE_LADDER = ["proposed", "accepted", "planning", "fieldwork",
                              "evidence_review", "completion", "partner_approval", "issued"];
        const stageNow = String(p.workflow_stage || "").toLowerCase();
        if (STAGE_LADDER.indexOf(stageNow) >= STAGE_LADDER.indexOf("fieldwork")) {
          try {
            const fwj = await aiFetch(urls.fieldwork, { method: "GET" });
            const f = fwj?.fieldwork || {};
            const pc = f.procedures?.counts || {};
            const fwTotal = f.procedures?.total || 0;
            const fwDone = (pc.completed || 0) + (pc.waived || 0);
            const devTotal = f.deviations?.total || 0;
            const strip = document.getElementById("aiFieldworkStrip");
            if (strip) {
              strip.innerHTML = `
                <div class="rounded-xl border border-slate-200 bg-slate-50 p-3" style="margin-top:0.75rem">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="font-semibold text-slate-700">Fieldwork (Stage 3)</span>
                    <span class="badge ${fwTotal > 0 && !(pc.planned || 0) && !(pc.in_progress || 0) ? "badge-brand" : "badge-slate"}">${fwDone}/${fwTotal} procedures executed${(pc.waived || 0) ? ` · ${pc.waived} waived` : ""}</span>
                    ${devTotal ? `<span class="text-xs text-amber-700">${devTotal} deviation(s) logged</span>` : ""}
                  </div>
                  <div class="flex flex-wrap gap-2" style="margin-top:0.5rem">
                    <button id="aiOpenBoard" class="badge badge-brand">Open fieldwork board</button>
                    <button id="aiFwAdvance" class="badge badge-slate">Advance to evidence review</button>
                  </div>
                  <div id="aiFwMsg" class="text-xs text-slate-600" style="margin-top:0.4rem"></div>
                </div>`;
              document.getElementById("aiOpenBoard")?.addEventListener("click", () => {
                window.location.hash = "screen=aar-ai-procedures";
              });
              document.getElementById("aiFwAdvance")?.addEventListener("click", async () => {
                const m2 = document.getElementById("aiFwMsg");
                if (m2) m2.textContent = "Checking the fieldwork gate…";
                try {
                  const res = await aiFetch(urls.fwAdvance, { method: "POST", body: JSON.stringify({ engagement_id: Number(eid) }) });
                  if (res?.ready) {
                    if (m2) m2.textContent = res?.already_advanced ? "Already at evidence review." : "Gate cleared — engagement advanced to evidence review.";
                  } else {
                    const missing = Array.isArray(res?.missing) ? res.missing : ["Unknown gate state."];
                    if (m2) m2.innerHTML = `<span class="text-amber-700">Not ready yet:</span><ul style="margin:0.25rem 0 0 1.25rem">${missing.map((x) => `<li>${aiEsc(String(x))}</li>`).join("")}</ul>`;
                  }
                  await loadPlanning();
                } catch (err) {
                  if (m2) m2.textContent = err.message;
                }
              });
            }
          } catch (_) { /* the strip is optional — planning panel still works */ }
        }
      } catch (err) {
        panel.innerHTML = `<div class="text-sm text-slate-500">Planning readiness unavailable — ${aiEsc(err?.message || String(err))}</div>`;
      }
    }

    async function load() {
      if (!eid) { body.innerHTML = aiRequireEngagement(); return; }
      body.innerHTML = "Loading...";
      try {
        const rating = document.getElementById("aiFindRating")?.value || "";
        const status = document.getElementById("aiFindStatus")?.value || "";
        const json = await aiFetch(root.AI_ENDPOINTS.aiFindings(cid, {
          engagement_id: eid, risk_rating: rating, review_status: status, limit: 300
        }), { method: "GET" });
        const rows = aiExtractRows(json);
        body.innerHTML = rows.length ? aiTable(
          ["Rating", "Finding", "Category", "Impact", "Status", "Actions"],
          rows.map((f) => [
            aiBadge(f.risk_rating),
            `<a href="#" data-open="${aiEsc(f.id)}" class="font-medium text-teal-700 hover:underline">${aiEsc(f.title || "")}</a>
             <div class="text-xs text-slate-500">${aiEsc(f.test_id || "")} · ${aiEsc(f.finding_ref || "")}</div>`,
            aiEsc(String(f.risk_category || "").replace(/_/g, " ")),
            f.financial_impact != null ? aiMoney(f.financial_impact) : "--",
            aiStatusBadge(f.review_status),
            `<button class="badge badge-slate" data-open="${aiEsc(f.id)}">Investigate</button>`
          ]), { emptyMessage: "No findings match the filters." })
          : `<div class="py-6 text-center text-sm text-slate-500">No findings yet — run an analysis from the Overview screen.</div>`;
        body.querySelectorAll("[data-open]").forEach((a) => {
          a.addEventListener("click", (e) => {
            e.preventDefault();
            const f = rows.find((x) => String(x.id) === String(a.getAttribute("data-open")));
            if (f) openFindingModal(cid, eid, f, load);
          });
        });
      } catch (err) {
        body.innerHTML = aiErrorPanel(err?.message);
      }
    }
    ["aiFindRating", "aiFindStatus"].forEach((id) =>
      document.getElementById(id)?.addEventListener("change", load));
    document.getElementById("aiFindRefresh")?.addEventListener("click", load);
    await loadPlanning();
    await load();
  }

  /* ── Finding investigation modal (plan §11.3 / §11.4) ───────────────────── */
  /* 2026-12-24 fix — resilient endpoints + live status chip:
     1. The review/convert endpoint builders live in aar_navigation.js /
        aar_wiring.js. If one of them is missing, the button used to throw a
        TypeError instead of posting — now it falls back to the standard
        /ai-audit/findings/{id}/review · /convert-risk · /convert-procedures ·
        /workpaper paths (same contract as routes_findings.py).
     2. The modal carries data-finding-id / data-review-status and the status
        chip refreshes from the server's response after every action.
     3. All nine footer buttons lock while a submission is in flight, so a
        double click can never post the same review twice. */
  function aiFindingApiBase() {
    // Mirrors practitionerdashboard.js API_BASE resolution for the fallback
    // paths (window.APP_CONFIG.API_BASE, else localhost dev port 5000).
    if (typeof window.APP_CONFIG?.API_BASE === "string") return window.APP_CONFIG.API_BASE;
    const h = String(window.location?.hostname || "");
    return (h === "127.0.0.1" || h === "localhost") ? "http://127.0.0.1:5000" : "";
  }
  function aiFindingApiUrl(cid, fid, suffix) {
    const base = `${aiFindingApiBase()}/api/companies/${encodeURIComponent(String(cid))}/ai-audit/findings/${encodeURIComponent(String(fid))}`;
    return suffix ? `${base}/${suffix}` : base;
  }
  function aiFindingReviewEndpoint(cid, fid) {
    try { if (root.AI_ENDPOINTS?.aiFindingReview) return root.AI_ENDPOINTS.aiFindingReview(cid, fid); } catch (_) {}
    return aiFindingApiUrl(cid, fid, "review");
  }
  function aiFindingConvertEndpoint(cid, fid, act) {
    const map = { "convert-risk": ["aiConvertRisk", "convert-risk"],
                  "convert-procedures": ["aiConvertProcedures", "convert-procedures"],
                  "workpaper": ["aiWorkpaper", "workpaper"] };
    const [builder, suffix] = map[act] || [null, null];
    try { if (builder && root.AI_ENDPOINTS?.[builder]) return root.AI_ENDPOINTS[builder](cid, fid); } catch (_) {}
    return aiFindingApiUrl(cid, fid, suffix);
  }
  function openFindingModal(cid, eid, f, onChanged) {
    const assertions = (f.assertions || []).map((a) => `<span class="badge badge-slate">${aiEsc(String(a).replace(/_/g, " "))}</span>`).join(" ");
    const isa = (f.isa_refs || []).map((r) =>
      `<div class="text-xs text-slate-600"><b>${aiEsc(r.standard || "")}</b> ${aiEsc(r.reference || "")} — ${aiEsc(r.note || "")}</div>`).join("");
    const procs = (f.suggested_procedures || []).map((p, i) => `<li>${aiEsc(p)}</li>`).join("");
    const alts = (f.alternative_explanations || []).map((a) => `<li>${aiEsc(a)}</li>`).join("");
    const figures = Object.entries(f.supporting_figures || {}).map(([k, v]) =>
      `<div class="flex justify-between gap-4 border-b border-slate-100 py-1"><span class="text-slate-500">${aiEsc(k)}</span><span class="font-medium">${aiEsc(typeof v === "number" ? aiMoney(v) : String(v))}</span></div>`).join("");
    const refs = (f.source_refs || []).map((r) =>
      `<div class="text-xs">${aiEsc(r.source_table || "")} #${aiEsc(r.source_id || "")} ${aiEsc(r.document_ref || "")}</div>`).join("");
    const accounts = (f.accounts_affected || []).map((a) => `<span class="badge badge-slate">${aiEsc(a)}</span>`).join(" ");

    const bodyHtml = `
      <div class="space-y-3 text-sm" data-finding-id="${aiEsc(String(f.id ?? ""))}" data-review-status="${aiEsc(String(f.review_status || "unreviewed"))}">
        <div class="flex items-center gap-2 flex-wrap">${aiBadge(f.risk_rating)} <span id="aiFindingStatus" data-review-status="${aiEsc(String(f.review_status || "unreviewed"))}">${aiStatusBadge(f.review_status)}</span>
          <span class="badge badge-slate">${aiEsc(String(f.risk_category || "").replace(/_/g, " "))}</span>
          <span class="text-xs text-slate-400">ref ${aiEsc(f.finding_ref || "")}</span></div>
        <div>${aiEsc(f.description || "")}</div>
        ${f.explanation ? `<div class="rounded-xl bg-slate-50 border border-slate-200 p-3"><div class="text-xs font-semibold uppercase text-slate-500 mb-1">AI explanation (interpretation — not established fact)</div>${aiEsc(f.explanation)}</div>` : ""}
        ${figures ? `<div><div class="text-xs font-semibold uppercase text-slate-500 mb-1">Supporting figures</div>${figures}</div>` : ""}
        ${accounts ? `<div><div class="text-xs font-semibold uppercase text-slate-500 mb-1">Accounts affected</div>${accounts}</div>` : ""}
        ${refs ? `<div><div class="text-xs font-semibold uppercase text-slate-500 mb-1">Source references</div>${refs}</div>` : ""}
        ${assertions ? `<div><div class="text-xs font-semibold uppercase text-slate-500 mb-1">Assertions</div>${assertions}</div>` : ""}
        ${isa ? `<div><div class="text-xs font-semibold uppercase text-slate-500 mb-1">ISA references</div>${isa}</div>` : ""}
        ${procs ? `<div><div class="text-xs font-semibold uppercase text-slate-500 mb-1">Suggested audit procedures</div><ol class="list-decimal ml-5 space-y-1">${procs}</ol></div>` : ""}
        ${alts ? `<div><div class="text-xs font-semibold uppercase text-slate-500 mb-1">Alternative legitimate explanations</div><ul class="list-disc ml-5 space-y-1">${alts}</ul></div>` : ""}
        ${f.missing_evidence ? `<div class="text-amber-700 text-xs">Missing evidence: ${aiEsc(f.missing_evidence)}</div>` : ""}
        ${f.financial_impact != null ? `<div class="text-xs">Computed financial impact: <b>${aiMoney(f.financial_impact)}</b></div>` : ""}
        ${f.ai_confidence != null ? `<div class="text-xs text-slate-500">AI confidence (not audit risk): ${aiEsc(f.ai_confidence)}</div>` : ""}
        ${f.audit_risk_id ? `<div class="text-xs text-emerald-700">Converted to audit risk register entry #${aiEsc(f.audit_risk_id)}.</div>` : ""}
        ${f.workpaper_id ? `<div class="text-xs text-emerald-700">Draft workpaper #${aiEsc(f.workpaper_id)} generated.</div>` : ""}
        ${(f.procedure_ids || []).length ? `<div class="text-xs text-emerald-700">Procedures generated: #${(f.procedure_ids || []).join(", #")}</div>` : ""}
        ${f.assigned_to ? `<div class="text-xs text-slate-600">Assigned to user #${aiEsc(f.assigned_to)}.</div>` : ""}
        ${f.conclusion ? `<div class="rounded-xl bg-emerald-50 border border-emerald-200 p-3"><div class="text-xs font-semibold uppercase text-emerald-600 mb-1">Auditor conclusion</div>${aiEsc(f.conclusion)}</div>` : ""}
        <div id="aiFindingMsg" class="text-xs"></div>
      </div>`;

    const footHtml = `
      <div class="flex gap-2 flex-wrap">
        <button class="badge badge-brand" data-act="accept">Accept</button>
        <button class="badge badge-slate" data-act="reject">Reject</button>
        <button class="badge badge-warn" data-act="needs_evidence">Needs evidence</button>
        <button class="badge badge-slate" data-act="escalate">Escalate</button>
        <button class="badge badge-slate" data-act="assign">Assign</button>
        <button class="badge badge-brand" data-act="conclude">Conclude</button>
        <button class="badge badge-slate" data-act="convert-risk">→ Risk register</button>
        <button class="badge badge-slate" data-act="convert-procedures">→ Procedures</button>
        <button class="badge badge-slate" data-act="workpaper">→ Workpaper</button>
      </div>`;

    aiOpenModal(`Finding: ${f.title || ""}`, bodyHtml, {
      footHtml, size: "wide",
      onMount(bodyEl) {
        /* 2026-12-24 fix: the action buttons are rendered by opts.footHtml into
           .pr-modal__foot — a SIBLING of .pr-modal__body, never a child — so
           querying bodyEl alone can never find them (this is the core reason
           the footer buttons were dead even where onMount did run). Bind
           against the whole modal instead, keep body-scoped lookups for the
           message element and body content. */
        const scope = bodyEl.closest(".pr-modal") || bodyEl.parentElement || bodyEl;
        const bodyRoot = scope.querySelector("[data-finding-id]") || bodyEl;
        const msg = bodyEl.querySelector("#aiFindingMsg");
        const allBtns = Array.from(scope.querySelectorAll("[data-act]"));
        const applyReviewStatus = (status) => {
          if (!status) return;
          bodyRoot.dataset.reviewStatus = String(status);
          const chip = bodyRoot.querySelector("#aiFindingStatus");
          if (chip) chip.innerHTML = aiStatusBadge(status);
        };
        const postReview = (payload) => aiFetch(aiFindingReviewEndpoint(cid, f.id), {
          method: "POST",
          body: JSON.stringify({ engagement_id: Number(eid), ...payload })
        });
        allBtns.forEach((btn) => {
          btn.addEventListener("click", async () => {
            const act = btn.getAttribute("data-act");
            allBtns.forEach((b) => { b.disabled = true; });
            try {
              if (act === "convert-risk" || act === "convert-procedures" || act === "workpaper") {
                const data = await aiFetch(aiFindingConvertEndpoint(cid, f.id, act), {
                  method: "POST", body: JSON.stringify({ engagement_id: Number(eid) })
                });
                /* 2026-12-24 fix: the backend now answers repeats with HTTP 200
                   + already_* flags instead of 409, so retries and double-clicks
                   land here as a success with an informational message. */
                const already = !!(data?.already_converted || data?.already_generated || data?.already_created);
                let extra = "";
                if (data?.audit_risk_id) extra = already
                  ? ` Risk register entry #${aiEsc(String(data.audit_risk_id))} already exists.`
                  : ` Audit risk register entry #${aiEsc(String(data.audit_risk_id))} created.`;
                else if (Array.isArray(data?.procedure_ids) && data.procedure_ids.length) extra = already
                  ? ` Procedures already generated: #${data.procedure_ids.join(", #")}.`
                  : ` Procedures generated: #${data.procedure_ids.join(", #")}.`;
                else if (data?.workpaper_id) extra = already
                  ? ` Draft workpaper #${aiEsc(String(data.workpaper_id))} already exists.`
                  : ` Draft workpaper #${aiEsc(String(data.workpaper_id))} created.`;
                applyReviewStatus("converted");
                aiActionMsg(msg, already ? `Nothing new to do \u2014 this finding was already converted.${extra}` : `Conversion complete.${extra}`, true);
                if (typeof onChanged === "function") setTimeout(onChanged, 400);
                return;
              }
              let notes = null;
              if (act === "reject") {
                notes = window.prompt("Rejection reason (required):");
                if (!notes || !notes.trim()) return;
                notes = notes.trim();
              } else if (act === "needs_evidence") {
                notes = window.prompt("Which evidence is required?");
              } else if (act === "escalate") {
                notes = window.prompt("Escalation note:");
              } else if (act === "assign") {
                const uid = window.prompt("Assign to user ID (numeric, from the engagement team):");
                if (!uid || !/^\d+$/.test(uid.trim())) return;
                const data = await postReview({ action: "assign", assigned_to: Number(uid.trim()), notes });
                applyReviewStatus(data?.finding?.review_status);
                aiActionMsg(msg, "Finding assigned.", true);
                if (typeof onChanged === "function") setTimeout(onChanged, 400);
                return;
              } else if (act === "conclude") {
                const conclusion = window.prompt("Investigation conclusion (required):");
                if (!conclusion || !conclusion.trim()) return;
                const data = await postReview({ action: "conclude", conclusion: conclusion.trim(), notes });
                applyReviewStatus(data?.finding?.review_status || "accepted");
                aiActionMsg(msg, "Conclusion recorded; finding accepted as reviewed.", true);
                if (typeof onChanged === "function") setTimeout(onChanged, 400);
                return;
              } else {
                notes = window.prompt("Review note (optional):");
              }
              const data = await postReview({ action: act, notes });
              applyReviewStatus(data?.finding?.review_status);
              aiActionMsg(msg, "Review recorded.", true);
              if (typeof onChanged === "function") setTimeout(onChanged, 400);
            } catch (err) {
              aiActionMsg(msg, err.message, false);
            } finally {
              allBtns.forEach((b) => { b.disabled = false; });
            }
          });
        });
      }
    });
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Screen 11: Suggested Audit Procedures
   * ─────────────────────────────────────────────────────────────────────── */
  /* ─────────────────────────────────────────────────────────────────────────
   * Screen 11: Fieldwork execution board (Stage 3, 2026-12-25)
   *   GET  /ai-audit/fieldwork/overview                       progress snapshot
   *   POST /ai-audit/fieldwork/procedures/<id>/status         start/complete/waive
   *   POST /ai-audit/fieldwork/procedures/<id>/workpaper      draft workpaper
   *   POST /ai-audit/fieldwork/procedures/<id>/attach-sample  AI sampling design
   *   POST /ai-audit/fieldwork/advance-stage                  gate → evidence_review
   * Statuses mirror the AAR Procedures module (planned / in_progress /
   * completed / waived) so both screens always agree.
   * ───────────────────────────────────────────────────────────────────────── */
  async function renderAiProceduresScreen(me) {
    const host = document.getElementById("screen-aar-ai-procedures");
    if (!host) return;
    const cid = aiCid(me);
    host.innerHTML = aiHero("Fieldwork execution board",
      "Stage 3 — execute the planned procedures (ISA 330): attach AI sample sets, record results, link draft workpapers, then clear the evidence_review gate. Statuses mirror the AAR Procedures module (planned → in_progress → completed / waived).") +
      `<div id="aiFwBoard" class="card p-6">Loading fieldwork board...</div>` +
      `<div id="aiProcGen" class="card p-6" style="margin-top:1rem">Loading AI procedure suggestions...</div>`;
    const eid = await aiMountEngagementBar(host, cid, () => renderAiProceduresScreen(me));
    const board = document.getElementById("aiFwBoard");
    const genBody = document.getElementById("aiProcGen");
    const apiBase = aiFindingApiBase();
    const fwUrls = () => {
      const base = `${apiBase}/api/companies/${encodeURIComponent(String(cid))}/ai-audit/fieldwork`;
      return { overview: `${base}/overview?engagement_id=${encodeURIComponent(String(eid))}`,
               advance: `${base}/advance-stage` };
    };
    const procUrl = (pid, suffix) =>
      `${apiBase}/api/companies/${encodeURIComponent(String(cid))}/ai-audit/fieldwork/procedures/${encodeURIComponent(String(pid))}${suffix ? `/${suffix}` : ""}`;
    const trunc = (t, n) => { const s = String(t || ""); return s.length > n ? s.slice(0, n) + "…" : s; };
    function fwStatusBadge(st) {
      const s = String(st || "").toLowerCase();
      const cls = { completed: "badge-brand", in_progress: "badge-warn" }[s] || "badge-slate";
      return `<span class="${cls}">${aiEsc(s || "unknown")}</span>`;
    }
    let samples = [];

    async function renderGenSection() {
      /* AI suggestions — accepted findings that do not have procedures yet */
      if (!eid) { genBody.innerHTML = ""; return; }
      try {
        const json = await aiFetch(root.AI_ENDPOINTS.aiFindings(cid, { engagement_id: eid, limit: 300 }), { method: "GET" });
        const rows = aiExtractRows(json);
        const withProcs = rows.filter((f) => (f.procedure_ids || []).length);
        const pending = rows.filter((f) => !(f.procedure_ids || []).length &&
          ["accepted", "needs_evidence"].includes(String(f.review_status || "")));
        genBody.innerHTML = `
          <div class="panel-title">AI procedure suggestions (findings → planned procedures)</div>
          ${aiTable(["Finding", "Rating", "Procedure IDs", "Linked risk"],
            withProcs.map((f) => [
              `${aiEsc(f.title || "")}<div class="text-xs text-slate-400 mt-1">${aiEsc(f.test_id || "?")} · ref …${aiEsc(String(f.finding_ref || "").slice(-12))}</div>`,
              aiBadge(f.risk_rating),
              `#${(f.procedure_ids || []).join(", #")}`,
              f.audit_risk_id ? `#${aiEsc(f.audit_risk_id)}` : "--"
            ]), { emptyMessage: "No AI-generated procedures yet." })}
          <div class="panel-title mt-4">Ready to generate</div>
          ${aiTable(["Finding", "Rating", "Status", "Action"],
            pending.map((f) => [
              `${aiEsc(f.title || "")}<div class="text-xs text-slate-400 mt-1">${aiEsc(f.test_id || "?")} · ref …${aiEsc(String(f.finding_ref || "").slice(-12))}</div>`,
              aiBadge(f.risk_rating), aiStatusBadge(f.review_status),
              `<button class="badge badge-brand" data-gen="${aiEsc(f.id)}">Generate procedures</button>`
            ]), { emptyMessage: "No accepted findings awaiting procedure generation — accept findings on the Findings screen first (they stay out of procedure generation until reviewed)." })}`;
        genBody.querySelectorAll("[data-gen]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            try {
              await aiFetch(root.AI_ENDPOINTS.aiConvertProcedures(cid, btn.getAttribute("data-gen")), {
                method: "POST", body: JSON.stringify({ engagement_id: Number(eid) })
              });
              await renderBoard();
            } catch (err) { alert(err.message); btn.disabled = false; }
          });
        });
      } catch (err) {
        genBody.innerHTML = aiErrorPanel(err?.message);
      }
    }

    async function renderBoard() {
      if (!eid) { board.innerHTML = aiRequireEngagement(); genBody.innerHTML = ""; return; }
      board.innerHTML = "Loading...";
      try {
        const fwj = await aiFetch(fwUrls().overview, { method: "GET" });
        const f = fwj?.fieldwork || {};
        const items = Array.isArray(f.procedures?.items) ? f.procedures.items : [];
        const counts = f.procedures?.counts || {};
        const total = f.procedures?.total || 0;
        const done = (counts.completed || 0) + (counts.waived || 0);
        const dev = Array.isArray(f.deviations?.items) ? f.deviations.items : [];
        samples = Array.isArray(f.samples?.items) ? f.samples.items : [];
        const gate = f.gate || {};
        const stageNow = String(f.workflow_stage || "").toLowerCase();

        const kpis = `
          <div class="grid grid-cols-2 md:grid-cols-4 gap-4">
            ${aiKpi("Planned procedures", total)}
            ${aiKpi("Executed", done, `${counts.completed || 0} completed · ${counts.waived || 0} waived`)}
            ${aiKpi("In progress", counts.in_progress || 0)}
            ${aiKpi("Deviations logged", dev.length, "formal audit findings from testing")}
          </div>`;

        const sampleOpts = () => samples.map((s) =>
          `<option value="${aiEsc(s.id)}">#${aiEsc(s.id)} · ${aiEsc(s.selection_method || "?")} (n=${aiEsc(s.sample_size ?? "?")})</option>`).join("");

        const rowsHtml = items.map((it) => {
          const src = it.source_finding;
          const st = String(it.status || "").toLowerCase();
          const sampleCell = `${it.sample_size ? `${aiEsc(it.sample_size)}${it.sample_method ? ` · ${aiEsc(it.sample_method)}` : ""}` : "--"}
            ${samples.length ? `<div class="mt-1 flex gap-1"><select data-sample-for="${aiEsc(it.id)}" class="text-xs border border-slate-200 rounded px-1 py-0.5">${sampleOpts()}</select>
            <button class="badge badge-slate" data-attach="${aiEsc(it.id)}">Attach</button></div>` : ""}`;
          const actions = [];
          if (st === "planned") actions.push(`<button class="badge badge-brand" data-act="start" data-pid="${aiEsc(it.id)}">Start</button>`);
          if (!["completed", "waived"].includes(st)) actions.push(`<button class="badge badge-brand" data-act="complete" data-pid="${aiEsc(it.id)}">Complete</button>`);
          if (!["completed", "waived"].includes(st)) actions.push(`<button class="badge badge-slate" data-act="waive" data-pid="${aiEsc(it.id)}">Waive</button>`);
          actions.push(it.linked_working_paper_id
            ? `<span class="badge badge-slate">WP #${aiEsc(it.linked_working_paper_id)}</span>`
            : `<button class="badge badge-slate" data-act="workpaper" data-pid="${aiEsc(it.id)}">Workpaper</button>`);
          return [
            `${aiEsc(trunc(it.description, 90))}
              ${src ? `<div class="text-xs text-slate-400 mt-1">from ${aiEsc(src.test_id || "finding")} ref ${aiEsc(src.finding_ref || "?")}</div>` : ""}`,
            `${aiEsc(String(it.assertion || "").replace(/_/g, " "))}<div class="text-xs text-slate-400">${aiEsc(String(it.procedure_type || "").replace(/_/g, " "))}</div>`,
            fwStatusBadge(it.status),
            sampleCell,
            it.result_summary_present ? `<span class="text-emerald-700">recorded</span>` : `<span class="text-slate-400">--</span>`,
            `${it.evidence_count || 0} ev${(it.deviation_count || 0) ? ` · <span class="text-amber-700">${it.deviation_count} dev</span>` : ""}`,
            actions.join(" ")
          ];
        });

        const gateHtml = `
          <div class="rounded-xl border ${gate.ready ? "border-emerald-200 bg-emerald-50" : "border-slate-200 bg-slate-50"} p-3" style="margin-top:0.75rem">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-semibold text-slate-700">Evidence review gate (fieldwork → evidence_review)</span>
              <span class="badge ${gate.ready ? "badge-brand" : "badge-slate"}">${gate.ready ? "ready" : "in progress"}</span>
              <span class="text-xs text-slate-500">stage: ${aiEsc(stageNow || "—")}</span>
            </div>
            ${Array.isArray(gate.missing) && gate.missing.length ? `<ul style="margin:0.4rem 0 0 1.25rem" class="text-sm text-amber-700">${gate.missing.map((m) => `<li>${aiEsc(String(m))}</li>`).join("")}</ul>` : `<div class="text-sm text-emerald-700" style="margin-top:0.3rem">All procedures executed and documented.</div>`}
            <div class="flex flex-wrap gap-2" style="margin-top:0.5rem">
              <button id="aiFwAdvanceBtn" class="badge badge-brand">Advance to evidence review</button>
              <button id="aiFwRefresh" class="badge badge-slate">Refresh</button>
            </div>
            <div id="aiFwBoardMsg" class="text-xs text-slate-600" style="margin-top:0.4rem"></div>
          </div>`;

        board.innerHTML = `
          ${kpis}
          ${samples.length ? `<div class="text-xs text-slate-500 mt-2">AI sample sets: ${samples.map((s) => `#${aiEsc(s.id)} ${aiEsc(s.selection_method || "?")} (n=${aiEsc(s.sample_size ?? "?")})`).join(", ")} — attach them to procedures below, or manage them on the <a href="#screen=aar-ai-sampling" class="text-teal-700 hover:underline">Sampling screen</a>.</div>` : `<div class="text-xs text-slate-500 mt-2">No AI sample sets yet — build one on the <a href="#screen=aar-ai-sampling" class="text-teal-700 hover:underline">Sampling screen</a>, then attach it to a procedure.</div>`}
          <div class="panel-title mt-4">Planned procedures</div>
          ${aiTable(["Procedure", "Assertion / type", "Status", "Sample", "Result", "Evidence", "Actions"],
            rowsHtml, { emptyMessage: "No procedures yet — generate the planning pack (Findings screen) or convert procedures from accepted findings below." })}
          ${gateHtml}
          <div class="panel-title mt-4">Deviations &amp; findings from testing</div>
          ${aiTable(["Procedure", "Type", "Severity", "Description", "Status"],
            dev.map((d) => [
              d.procedure_id ? `#${aiEsc(d.procedure_id)}` : "--",
              aiEsc(String(d.finding_type || "").replace(/_/g, " ")),
              aiBadge(d.severity),
              aiEsc(trunc(d.description, 140)),
              aiEsc(String(d.status || "").replace(/_/g, " "))
            ]), { emptyMessage: "No deviations logged so far — raise formal audit findings in the AAR Findings module as testing surfaces errors." })}`;

        document.getElementById("aiFwRefresh")?.addEventListener("click", () => renderBoard());
        document.getElementById("aiFwAdvanceBtn")?.addEventListener("click", async () => {
          const m = document.getElementById("aiFwBoardMsg");
          if (m) m.textContent = "Checking the fieldwork gate…";
          try {
            const res = await aiFetch(fwUrls().advance, { method: "POST", body: JSON.stringify({ engagement_id: Number(eid) }) });
            if (res?.ready) {
              if (m) m.textContent = res?.already_advanced ? "Already at evidence review." : "Gate cleared — engagement advanced to evidence review.";
              await renderBoard();
            } else {
              const missing = Array.isArray(res?.missing) ? res.missing : ["Unknown gate state."];
              if (m) m.innerHTML = `<span class="text-amber-700">Not ready yet:</span><ul style="margin:0.25rem 0 0 1.25rem">${missing.map((x) => `<li>${aiEsc(String(x))}</li>`).join("")}</ul>`;
            }
          } catch (err) { if (m) m.textContent = err.message; }
        });

        board.querySelectorAll("[data-act]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const pid = btn.getAttribute("data-pid");
            const act = btn.getAttribute("data-act");
            const m = document.getElementById("aiFwBoardMsg");
            try {
              if (act === "start") {
                await aiFetch(procUrl(pid, "status"), { method: "POST", body: JSON.stringify({ engagement_id: Number(eid), status: "in_progress" }) });
              } else if (act === "complete") {
                const summary = window.prompt(`Result summary for procedure #${pid} (required — what was done, what was found):`);
                if (summary === null) return;
                if (!summary.trim()) { alert("A result summary is required to complete a procedure."); return; }
                await aiFetch(procUrl(pid, "status"), { method: "POST", body: JSON.stringify({ engagement_id: Number(eid), status: "completed", result_summary: summary }) });
              } else if (act === "waive") {
                const reason = window.prompt(`Waiver reason for procedure #${pid} (required):`);
                if (reason === null) return;
                if (!reason.trim()) { alert("A waiver reason is required."); return; }
                await aiFetch(procUrl(pid, "status"), { method: "POST", body: JSON.stringify({ engagement_id: Number(eid), status: "waived", notes: reason }) });
              } else if (act === "workpaper") {
                const res = await aiFetch(procUrl(pid, "workpaper"), { method: "POST", body: JSON.stringify({ engagement_id: Number(eid) }) });
                if (m && res?.already_created) m.textContent = `Procedure #${pid} already has workpaper #${res.workpaper_id}.`;
                else if (m) m.textContent = `Draft workpaper #${res?.workpaper_id} created and linked to procedure #${pid}.`;
              }
              await renderBoard();
            } catch (err) { alert(err.message); }
          });
        });
        board.querySelectorAll("[data-attach]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const pid = btn.getAttribute("data-attach");
            const sel = board.querySelector(`[data-sample-for="${CSS.escape(String(pid))}"]`);
            const sid = sel ? sel.value : "";
            if (!sid) { alert("Pick a sample set first."); return; }
            try {
              await aiFetch(procUrl(pid, "attach-sample"), { method: "POST", body: JSON.stringify({ engagement_id: Number(eid), sample_id: Number(sid) }) });
              await renderBoard();
            } catch (err) { alert(err.message); }
          });
        });
      } catch (err) {
        board.innerHTML = aiErrorPanel(err?.message);
      }
    }

    await renderBoard();
    await renderGenSection();
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Screen 12: Data Snapshots + change monitoring
   * ─────────────────────────────────────────────────────────────────────── */
  async function renderAiSnapshotsScreen(me) {
    const host = document.getElementById("screen-aar-ai-snapshots");
    if (!host) return;
    const cid = aiCid(me);
    const eng = aiActiveEngagement() || {};
    // Helper to safely format fiscal_year_end as YYYY-MM-DD for date inputs
    function formatDateForInput(dateVal) {
      if (!dateVal) return "";
      // Handle ISO date strings (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS)
      const iso = String(dateVal);
      if (/^\d{4}-\d{2}-\d{2}/.test(iso)) return iso.slice(0, 10);
      // Handle other date formats - parse and convert to ISO
      const parsed = new Date(iso);
      if (!isNaN(parsed.getTime())) {
        return parsed.toISOString().slice(0, 10);
      }
      return "";
    }
    host.innerHTML = aiHero("Audit Data Snapshots",
      "Immutable versions of the analysed data population. Never overwritten — compare versions to detect accounting changes during the audit.",
      `<input id="aiSnapPeriodEnd" type="date" value="${aiEsc(formatDateForInput(eng.fiscal_year_end))}"
        class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
       <input id="aiSnapPriorEnds" placeholder="Prior period ends (dates, comma-separated)" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm md:w-64">
       <button id="aiSnapCreate" class="badge badge-brand">Create Snapshot</button>`) +
      `<div id="aiSnapshotsBody" class="card p-6">Loading...</div>`;
    const eid = await aiMountEngagementBar(host, cid, () => renderAiSnapshotsScreen(me));
    const body = document.getElementById("aiSnapshotsBody");

    async function load() {
      if (!eid) { body.innerHTML = aiRequireEngagement(); return; }
      body.innerHTML = "Loading...";
      try {
        const snapJson = await aiFetch(root.AI_ENDPOINTS.aiSnapshots(cid, { engagement_id: eid }), { method: "GET" });
        const snaps = aiExtractRows(snapJson);
        const evJson = await aiFetch(root.AI_ENDPOINTS.aiChangeEvents(cid, { engagement_id: eid }), { method: "GET" });
        const events = aiExtractRows(evJson);
        const minSnapNo = snaps.length
          ? Math.min(...snaps.map((s) => Number(s.snapshot_no) || 0)) : 0;
        body.innerHTML = `
          ${aiTable(["#", "Mode", "Period end", "Status", "Records", "Hash", "Created", "Actions"],
            snaps.map((s) => [
              aiEsc("#" + s.snapshot_no), aiEsc(s.mode || ""), aiEsc(String(s.period_end || "").slice(0, 10)),
              aiEsc(s.status || ""), aiSnapRecords(s),
              aiEsc(String(s.content_hash || "").slice(0, 12) + "…"), aiEsc(fmtTime(s.created_at)),
              Number(s.snapshot_no) > minSnapNo
                ? `<button class="badge badge-slate" data-compare="${aiEsc(s.id)}">Compare vs previous</button>`
                : `<span class="text-xs text-slate-400">baseline — nothing earlier to compare</span>`
            ]), { emptyMessage: "No snapshots yet — create the first one above." })}
          <div class="panel-title mt-6">Change events</div>
          ${aiTable(["Type", "Summary", "Assessed", "Actions"],
            events.map((ev) => {
              const informational = !!(ev.metrics || {}).no_change;
              const assessedCell = ev.impact_assessed
                ? `<span class="badge badge-ok">Assessed</span>`
                : informational ? `<span class="badge badge-slate">Informational</span>`
                  : `<span class="badge badge-warn">Pending</span>`;
              const actionCell = (!ev.impact_assessed && !informational)
                ? `<button class="badge badge-brand" data-impact="${aiEsc(ev.id)}">Assess impact</button>` : "--";
              return [
                aiEsc(String(ev.change_type || "").replace(/_/g, " ")),
                aiEsc(ev.summary || ""),
                assessedCell, actionCell
              ];
            }), { emptyMessage: "No accounting changes detected between snapshots." })}
        `;
        body.querySelectorAll("[data-compare]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            try {
              const res = await aiFetch(root.AI_ENDPOINTS.aiSnapshotCompare(cid, btn.getAttribute("data-compare")), {
                method: "POST", body: JSON.stringify({ engagement_id: Number(eid) })
              });
              const evs = res.events || [];
              aiOpenModal("Snapshot comparison",
                `<div class="text-sm">${aiEsc(String(res.change_events_created || 0))} change event(s) recorded.</div>
                 ${evs.map((ev) => aiChangeEventCard(ev)).join("")}
                 <details class="mt-3">
                   <summary class="text-xs text-slate-500 cursor-pointer">Raw event data</summary>
                   <pre class="mt-2 text-xs whitespace-pre-wrap text-slate-600">${aiEsc(JSON.stringify(evs, null, 2).slice(0, 4000))}</pre>
                 </details>`);
              await load();
            } catch (err) { alert(err.message); btn.disabled = false; }
          });
        });
        body.querySelectorAll("[data-impact]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            try {
              const res = await aiFetch(root.AI_ENDPOINTS.aiChangeImpact(cid, btn.getAttribute("data-impact")), {
                method: "POST", body: JSON.stringify({ engagement_id: Number(eid) })
              });
              const affected = (res.impact && res.impact.affected_findings) || [];
              aiOpenModal("Change impact assessment",
                `<div class="text-sm">${aiEsc(res.impact?.notes || "")}</div>
                 ${affected.length ? aiTable(["Finding", "Rating", "Status"],
                   affected.map((x) => [aiEsc(x.title || ""), aiBadge(x.risk_rating), aiStatusBadge(x.review_status)]))
                   : `<div class="text-sm text-slate-500 mt-2">No existing findings cover the changed accounts.</div>`}`);
              await load();
            } catch (err) { alert(err.message); btn.disabled = false; }
          });
        });
      } catch (err) {
        body.innerHTML = aiErrorPanel(err?.message);
      }
    }

    document.getElementById("aiSnapCreate")?.addEventListener("click", async () => {
      const period = document.getElementById("aiSnapPeriodEnd")?.value;
      const priorRaw = (document.getElementById("aiSnapPriorEnds")?.value || "").trim();
      const btn = document.getElementById("aiSnapCreate");
      btn.disabled = true;
      try {
        await aiFetch(root.AI_ENDPOINTS.aiSnapshots(cid, { engagement_id: eid }), {
          method: "POST",
          body: JSON.stringify({
            engagement_id: Number(eid),
            period_end: period || null,
            prior_period_ends: priorRaw ? priorRaw.split(",").map((s) => s.trim()).filter(Boolean) : []
          })
        });
        await load();
      } catch (err) { alert(err.message); }
      finally { btn.disabled = false; }
    });
    await load();
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Screen 13: Analysis History
   * ─────────────────────────────────────────────────────────────────────── */
  async function renderAiHistoryScreen(me) {
    const host = document.getElementById("screen-aar-ai-history");
    if (!host) return;
    const cid = aiCid(me);
    host.innerHTML = aiHero("Analysis History",
      "Complete traceability: each run's tests, engine version, AI provider and outcome.") +
      `<div id="aiHistoryBody" class="card p-6">Loading...</div>`;
    const eid = await aiMountEngagementBar(host, cid, () => renderAiHistoryScreen(me));
    const body = document.getElementById("aiHistoryBody");
    async function load() {
      if (!eid) { body.innerHTML = aiRequireEngagement(); return; }
      body.innerHTML = "Loading...";
      try {
        const json = await aiFetch(root.AI_ENDPOINTS.aiRuns(cid, { engagement_id: eid }), { method: "GET" });
        const runs = aiExtractRows(json);
        body.innerHTML = aiTable(
          ["Run", "Status", "Stage", "Mode", "Snapshot", "Tests", "Engine", "Provider", "Started", "Finished", "Actions"],
          runs.map((r) => [
            aiEsc("#" + r.id), aiRunStatusBadge(r.status), aiEsc(r.stage || "--"), aiEsc(r.mode || ""),
            r.snapshot_id ? aiEsc("#" + r.snapshot_id) : "--", aiEsc(r.test_count ?? 0),
            aiEsc(r.engine_version || ""), aiEsc((r.summary || {}).provider || "rule_based_v1"),
            aiEsc(fmtTime(r.started_at)), aiEsc(fmtTime(r.finished_at)),
            `<button class="badge badge-slate" data-view="${aiEsc(r.id)}">View tests</button>`
          ]), { emptyMessage: "No analysis runs yet." });
        body.querySelectorAll("[data-view]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            try {
              const detail = await aiFetch(root.AI_ENDPOINTS.aiRun(cid, btn.getAttribute("data-view"), { engagement_id: eid }), { method: "GET" });
              const results = detail.test_results || [];
              aiOpenModal(`Run #${btn.getAttribute("data-view")} — test results`, `
                <div class="text-sm">${aiEsc((detail.run?.summary || {}).narrative || "")}</div>
                ${aiTable(["Test", "Name", "Module", "Status", "Severity", "Message"],
                  results.map((t) => [
                    aiEsc(t.test_id || ""), aiEsc(t.test_name || ""), aiEsc(t.module || ""),
                    t.status === "flag" ? `<span class="badge badge-warn">flag</span>`
                      : t.status === "error" ? `<span class="badge badge-danger">error</span>`
                      : t.status === "pass" ? `<span class="badge badge-ok">pass</span>`
                      : aiEsc(t.status || ""), aiBadge(t.severity), aiEsc(t.message || "")
                  ]), { emptyMessage: "No test results recorded." })}`,
                { size: "wide" });
            } catch (err) { alert(err.message); }
            finally { btn.disabled = false; }
          });
        });
      } catch (err) {
        body.innerHTML = aiErrorPanel(err?.message);
      }
    }
    await load();
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Screen 14: Audit Sampling (Phase 13 — MUS / random, ISA 530)
   * ─────────────────────────────────────────────────────────────────────── */
  async function renderAiSamplingScreen(me) {
    const host = document.getElementById("screen-aar-ai-sampling");
    if (!host) return;
    const cid = aiCid(me);
    host.innerHTML = aiHero("Audit Sampling",
      "Deterministic, reproducible samples over audit populations (ISA 530). Selection works and seed are stored for re-performance.",
      `<button id="aiSampleNew" class="badge badge-brand">New Sample</button>`) +
      `<div id="aiSamplingBody" class="card p-6">Loading...</div>`;
    const eid = await aiMountEngagementBar(host, cid, () => renderAiSamplingScreen(me));
    const body = document.getElementById("aiSamplingBody");

    async function load() {
      if (!eid) { body.innerHTML = aiRequireEngagement(); return; }
      body.innerHTML = "Loading samples...";
      try {
        const json = await aiFetch(root.AI_ENDPOINTS.aiSamples(cid, { engagement_id: eid }), { method: "GET" });
        const rows = aiExtractRows(json);
        body.innerHTML = `
          <div class="panel-title">Create a sample</div>
          <div class="mt-2 grid grid-cols-1 md:grid-cols-3 xl:grid-cols-4 gap-3 items-end">
            <div><label class="text-xs text-slate-500">Population</label>
              <select id="aiPopType" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                <option value="journals">Journal entries</option>
                <option value="invoices">Sales invoices</option>
                <option value="vendor_payments">Supplier payments</option>
                <option value="ledger">General ledger lines</option>
                <option value="payroll_lines">Payroll run lines</option>
              </select></div>
            <div><label class="text-xs text-slate-500">Method</label>
              <select id="aiSampleMethod" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm">
                <option value="mus">Monetary Unit Sampling</option>
                <option value="random">Random (seeded)</option>
              </select></div>
            <div><label class="text-xs text-slate-500">Tolerable misstatement (MUS)</label>
              <input id="aiSampleTM" type="number" placeholder="e.g. 250000" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
            <div><label class="text-xs text-slate-500">Expected misstatement</label>
              <input id="aiSampleEM" type="number" placeholder="0" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
            <div><label class="text-xs text-slate-500">Confidence factor</label>
              <input id="aiSampleCF" type="number" step="0.01" value="3.0" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
            <div><label class="text-xs text-slate-500">Sample size (random)</label>
              <input id="aiSampleN" type="number" placeholder="25" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
            <div><label class="text-xs text-slate-500">Seed (audit trail)</label>
              <input id="aiSampleSeed" type="number" value="1" class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"></div>
            <div><button id="aiSampleCreate" class="badge badge-brand w-full">Select Sample</button>
              <div id="aiSampleMsg" class="text-xs mt-1"></div></div>
          </div>
          <div class="panel-title mt-6">Samples</div>
          <div id="aiSamplesTable"></div>`;

        document.getElementById("aiSamplesTable").innerHTML = aiTable(
          ["#", "Population", "Method", "Pop. size", "Pop. value", "Sample", "Seed", "Interval", "Status", "Actions"],
          rows.map((s) => [
            aiEsc("#" + s.id),
            aiEsc(String(s.population_type || "").replace(/_/g, " ")),
            aiEsc(String(s.selection_method || "").toUpperCase()),
            aiEsc(s.population_size ?? 0),
            s.population_value != null ? aiMoney(s.population_value) : "--",
            aiEsc(s.sample_size ?? 0),
            aiEsc(s.seed ?? 1),
            s.sampling_interval != null ? aiMoney(s.sampling_interval) : "--",
            aiStatusBadge(s.status),
            `<button class="badge badge-brand" data-open-sample="${aiEsc(s.id)}">Open</button>`
          ]), { emptyMessage: "No samples yet — select a population above." });

        body.querySelectorAll("[data-open-sample]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const s = rows.find((x) => String(x.id) === String(btn.getAttribute("data-open-sample")));
            if (s) openSampleModal(cid, eid, s, load);
          });
        });

        document.getElementById("aiSampleCreate")?.addEventListener("click", async () => {
          const msg = document.getElementById("aiSampleMsg");
          const method = document.getElementById("aiSampleMethod").value;
          const payload = {
            engagement_id: Number(eid),
            population_type: document.getElementById("aiPopType").value,
            selection_method: method,
            seed: Number(document.getElementById("aiSampleSeed").value || 1)
          };
          if (method === "mus") {
            payload.tolerable_misstatement = Number(document.getElementById("aiSampleTM").value || 0) || null;
            payload.expected_misstatement = Number(document.getElementById("aiSampleEM").value || 0) || null;
            payload.confidence_factor = Number(document.getElementById("aiSampleCF").value || 3.0);
          } else {
            payload.sample_size = Number(document.getElementById("aiSampleN").value || 0) || null;
          }
          const btn = document.getElementById("aiSampleCreate");
          btn.disabled = true;
          try {
            const res = await aiFetch(root.AI_ENDPOINTS.aiSamples(cid, { engagement_id: eid }), {
              method: "POST", body: JSON.stringify(payload)
            });
            aiActionMsg(msg, "Sample selected — seed and working stored for re-performance.", true);
            await load();
          } catch (err) { aiActionMsg(msg, err.message, false); }
          finally { btn.disabled = false; }
        });
      } catch (err) {
        body.innerHTML = aiErrorPanel(err?.message);
      }
    }

    document.getElementById("aiSampleNew")?.addEventListener("click", () => {
      const el = document.getElementById("aiPopType");
      if (el) el.focus();
      window.scrollTo({ top: 0, behavior: "smooth" });
    });

    await load();
  }

  function openSampleModal(cid, eid, s, onChanged) {
    const items = Array.isArray(s.items) ? s.items : [];
    const isMus = String(s.selection_method) === "mus";
    const evalJson = s.evaluation || null;
    const bodyHtml = `
      <div class="space-y-3 text-sm">
        <div class="flex items-center gap-2 flex-wrap">
          ${aiStatusBadge(s.status)}
          <span class="badge badge-slate">${aiEsc(String(s.population_type || "").replace(/_/g, " "))}</span>
          <span class="text-xs text-slate-500">population ${aiEsc(s.population_size ?? 0)} records ·
            value ${aiMoney(s.population_value)} · seed ${aiEsc(s.seed ?? 1)}</span>
        </div>
        ${isMus && s.sampling_interval != null ? `<div class="text-xs text-slate-500">Sampling interval ${aiMoney(s.sampling_interval)} ·
          tolerable misstatement ${aiMoney(s.tolerable_misstatement)} · confidence factor ${aiEsc(s.confidence_factor ?? 3.0)}</div>` : ""}
        ${evalJson ? `
          <div class="rounded-xl bg-slate-50 border border-slate-200 p-3">
            <div class="text-xs font-semibold uppercase text-slate-500 mb-1">MUS evaluation</div>
            <div class="text-sm">Errors: <b>${aiEsc(evalJson.errors_found ?? 0)}</b> ·
              projected misstatement: <b>${aiMoney(evalJson.projected_misstatement)}</b> ·
              upper bound: <b>${aiMoney(evalJson.upper_misstatement_bound)}</b></div>
            <div class="mt-1 text-sm ${String(evalJson.conclusion || "").startsWith("projected") ? "text-emerald-700" : "text-rose-700"}">${aiEsc(evalJson.conclusion || "")}</div>
          </div>` : ""}
        ${aiTable(["Ref", "Date", "Amount", isMus ? "Coverage" : "-", "Source", "Audited amount (input)", ""],
          items.map((it, idx) => [
            aiEsc(it.ref || ""), aiEsc(String(it.date || "").slice(0, 10)),
            aiMoney(it.amount), it.coverage != null ? aiMoney(it.coverage) : "--",
            aiEsc(`${it.source_table || ""} #${it.source_id ?? ""}`),
            `<input data-audit-ref="${aiEsc(it.ref || idx)}" type="number" step="0.01"
              placeholder="${aiEsc(it.amount)}" class="rounded-lg border border-slate-300 px-2 py-1 text-sm w-32">`,
            ""
          ]), { emptyMessage: "No items in this sample.", colSpan: 7 })}
        <div id="aiSampleModalMsg" class="text-xs"></div>
      </div>`;
    const footHtml = `
      <div class="flex gap-2 flex-wrap">
        ${isMus ? `<button class="badge badge-brand" data-sample-act="evaluate">Evaluate results</button>` : ""}
        <button class="badge badge-slate" data-sample-act="accept">Accept population</button>
        <button class="badge badge-warn" data-sample-act="extended">Extend testing</button>
      </div>`;
    aiOpenModal(`Sample #${s.id} — ${s.population_type}`, bodyHtml, {
      footHtml, size: "wide",
      onMount(bodyEl) {
        /* 2026-12-24 fix: same foot-outside-body scope issue as the findings
           modal — bind the sample action buttons against the whole modal. */
        const scope = bodyEl.closest(".pr-modal") || bodyEl.parentElement || bodyEl;
        scope.querySelectorAll("[data-sample-act]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const act = btn.getAttribute("data-sample-act");
            btn.disabled = true;
            const msg = bodyEl.querySelector("#aiSampleModalMsg");
            try {
              if (act === "evaluate") {
                const audited = [];
                bodyEl.querySelectorAll("[data-audit-ref]").forEach((inp) => {
                  if (inp.value !== "" && inp.value != null) {
                    audited.push({ ref: inp.getAttribute("data-audit-ref"),
                                   audited_amount: Number(inp.value) });
                  }
                });
                if (!audited.length) { aiActionMsg(msg, "Enter audited amounts for the tested items first.", false); btn.disabled = false; return; }
                const res = await aiFetch(root.AI_ENDPOINTS.aiSampleEvaluate(cid, s.id), {
                  method: "POST",
                  body: JSON.stringify({ engagement_id: Number(eid), audited })
                });
                aiActionMsg(msg, res.evaluation?.conclusion || "Evaluation complete.", true);
              } else {
                await aiFetch(root.AI_ENDPOINTS.aiSampleStatus(cid, s.id), {
                  method: "POST",
                  body: JSON.stringify({ engagement_id: Number(eid), status: act })
                });
                aiActionMsg(msg, "Status recorded.", true);
              }
              if (typeof onChanged === "function") setTimeout(onChanged, 400);
            } catch (err) {
              aiActionMsg(msg, err.message, false);
            } finally { btn.disabled = false; }
          });
        });
      }
    });
  }

  /* ─────────────────────────────────────────────────────────────────────────
   * Register into window.AAR_BINDER (additive — dashboard picks these up)
   * ─────────────────────────────────────────────────────────────────────── */
  const AI_BINDER = {
    "aar-ai-overview": renderAiOverviewScreen,
    "aar-ai-data-sources": renderAiDataSourcesScreen,
    "aar-ai-document-centre": renderAiDocumentsScreen,
    "aar-ai-financial-analysis": renderAiFinancialAnalysisScreen,
    "aar-ai-revenue-risk": renderAiCategoryScreen("aar-ai-revenue-risk"),
    "aar-ai-expense-risk": renderAiCategoryScreen("aar-ai-expense-risk"),
    "aar-ai-journal-testing": renderAiCategoryScreen("aar-ai-journal-testing"),
    "aar-ai-earnings-quality": renderAiCategoryScreen("aar-ai-earnings-quality"),
    "aar-ai-advanced-risk": renderAiCategoryScreen("aar-ai-advanced-risk"),
    "aar-ai-findings": renderAiFindingsScreen,
    "aar-ai-procedures": renderAiProceduresScreen,
    "aar-ai-sampling": renderAiSamplingScreen,
    "aar-ai-snapshots": renderAiSnapshotsScreen,
    "aar-ai-history": renderAiHistoryScreen
  };
  root.AI_BINDER = AI_BINDER;
  if (root.AAR_BINDER) Object.assign(root.AAR_BINDER, AI_BINDER);
  else root.AAR_BINDER = AI_BINDER;

  console.info("[AI Audit Intelligence]", Object.keys(AI_BINDER).length, "screens registered");
})(typeof window !== "undefined" ? window : this);
