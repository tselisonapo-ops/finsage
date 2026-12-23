/* =============================================================================
 * aar_drafting.js — Report Drafting & Opinion engine screens (additive).
 *
 * Folds the drafting workflow into the practitionerdashboard SPA WITHOUT
 * editing any existing file, following the same conventions as
 * aar_wiring.js / aar_ai_screens.js:
 *   - merges navigation + screen policy + endpoints via Object.assign
 *   - registers screens into window.AAR_BINDER (the dashboard calls them)
 *   - creates its own <section> hosts if the markup does not have them
 *
 * Load order: include this file AFTER aar_ai_screens.js:
 *   practitionerdashboard.js → aar_navigation.js → aar_report_viewer.js
 *     → aar_screens.js → aar_wiring.js → aar_ai_screens.js → aar_drafting.js
 *
 * Backend: BackEnd/Services/practitioner/report_drafting/drafting_routes.py
 * ============================================================================ */
(function (root) {
  "use strict";

  if (root.__AAR_DRAFTING_WIRED__) return;
  root.__AAR_DRAFTING_WIRED__ = true;

  function log() { try { console.info.apply(console, ["[AAR drafting]"].concat([].slice.call(arguments))); } catch (_) {} }

  /* ── shared helpers (local copies mirroring aar_ai_screens semantics) ── */
  function drEsc(v) {
    if (typeof root.aarEsc === "function") return root.aarEsc(v);
    return String(v ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#039;");
  }

  async function drFetch(url, options = {}) {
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
      const msg = (json && (json.error || json.message)) || `HTTP ${res.status}`;
      throw new Error(msg);
    }
    return json;
  }

  function drCid(me) {
    return (
      window.__PR_ACTIVE_COMPANY_ID__ ||
      window.__PR_CONTEXT__?.companyId ||
      (me && (me.company_id || me.companyId)) ||
      localStorage.getItem("company_id") || ""
    );
  }

  const DR_BASE = (typeof API_BASE !== "undefined") ? API_BASE : "";
  const qs = (p) => {
    const s = new URLSearchParams();
    Object.entries(p || {}).forEach(([k, v]) => (v !== undefined && v !== null && v !== "") && s.set(k, String(v)));
    const t = s.toString();
    return t ? `?${t}` : "";
  };

  /* ── navigation / policy / endpoints ─────────────────────────────────── */
  const DR_NAV = { drafting: "aar-drafting" };

  const DR_NAV_MENU = [{
    name: "Report Drafting",
    isParent: true,
    children: [
      { name: "Drafting & Opinion", screen: DR_NAV.drafting,
        desc: "Stage documents drafted from engagement data; ISA 705 opinion recommendation" },
    ]
  }];

  const DR_ROLES = ["fs_compiler", "audit_staff", "senior_associate", "audit_manager",
                    "audit_partner", "engagement_partner", "quality_control_reviewer", "admin", "owner"];
  const DR_SCREEN_POLICY = {
    "aar-drafting": { auth: "private", roles: DR_ROLES },
  };

  const DR_ENDPOINTS = {
    draftingCatalog: (cid, p) => `${DR_BASE}/api/companies/${cid}/drafting/catalog${qs(p)}`,
    draftingRecommendation: (cid, p) => `${DR_BASE}/api/companies/${cid}/drafting/opinion-recommendation${qs(p)}`,
    draftingGenerate: (cid) => `${DR_BASE}/api/companies/${cid}/drafting/generate`,
    draftingDrafts: (cid, p) => `${DR_BASE}/api/companies/${cid}/drafting/drafts${qs(p)}`,
    draftingDraft: (cid, id) => `${DR_BASE}/api/companies/${cid}/drafting/drafts/${id}`,
    draftingDraftStatus: (cid, id) => `${DR_BASE}/api/companies/${cid}/drafting/drafts/${id}/status`,
    draftingPromote: (cid, id) => `${DR_BASE}/api/companies/${cid}/drafting/drafts/${id}/promote`,
  };

  try {
    if (typeof PR_NAV !== "undefined") Object.assign(PR_NAV, DR_NAV);
    if (typeof PR_NAV_MENU !== "undefined" && !PR_NAV_MENU.some(g => g && g.name === "Report Drafting")) {
      const insertIdx = PR_NAV_MENU.findIndex(g => g && (g.name === "Manager Tools" || g.name === "Partner Tools" || g.name === "Settings"));
      const idx = insertIdx < 0 ? PR_NAV_MENU.length : insertIdx;
      DR_NAV_MENU.forEach((g, i) => PR_NAV_MENU.splice(idx + i, 0, g));
    }
    if (typeof PR_SCREEN_POLICY !== "undefined") Object.assign(PR_SCREEN_POLICY, DR_SCREEN_POLICY);
    if (typeof ENDPOINTS !== "undefined") Object.assign(ENDPOINTS, DR_ENDPOINTS);
    log("nav/policy/endpoints merged");
  } catch (e) { try { console.warn("[AAR drafting] merge failed:", e.message); } catch (_) {} }

  /* ── section host (created on demand; additive to any markup) ────────── */
  function ensureSection(screenId) {
    let el = document.getElementById("screen-" + screenId);
    if (!el) {
      el = document.createElement("section");
      el.id = "screen-" + screenId;
      el.className = "screen-section hidden";
      const main = document.querySelector("main") || document.body;
      main.appendChild(el);
    }
    return el;
  }

  const STATUS_BADGE = {
    draft: "bg-amber-100 text-amber-800",
    reviewed: "bg-sky-100 text-sky-800",
    approved: "bg-emerald-100 text-emerald-800",
    promoted: "bg-indigo-100 text-indigo-800",
    superseded: "bg-slate-100 text-slate-500",
  };

  /* ── the drafting screen ─────────────────────────────────────────────── */
  async function renderDraftingScreen(me) {
    const host = ensureSection(DR_NAV.drafting);
    const cid = drCid(me);
    if (!cid) { host.innerHTML = '<div class="card p-6">Select a firm to begin.</div>'; return; }

    host.innerHTML = `
      <div class="card p-6">
        <div class="panel-title">Report Drafting &amp; Opinion</div>
        <div class="panel-subtitle mt-1">Stage documents drafted with standard ISA wording from the engagement's own data. The opinion engine recommends unmodified / qualified / adverse / disclaimer from findings, misstatements and materiality.</div>
        <div class="mt-3 flex items-end gap-2 flex-wrap">
          <div>
            <label class="text-xs text-slate-500 block">Engagement</label>
            <select id="drEngagement" class="input mt-1"></select>
          </div>
          <button id="drReload" class="badge badge-brand">Reload</button>
        </div>
        <div id="drMsg" class="text-xs mt-2 text-rose-600"></div>
      </div>
      <div id="drBody" class="space-y-6 mt-4"></div>`;

    const sel = document.getElementById("drEngagement");
    const msg = document.getElementById("drMsg");
    const body = document.getElementById("drBody");

    async function loadEngagements() {
      try {
        const json = await drFetch(`${DR_BASE}/api/companies/${cid}/engagements?limit=50`);
        const rows = (json && (json.items || json.rows || json.data)) || [];
        sel.innerHTML = '<option value="">Choose engagement...</option>' + rows.map(e => {
          const id = e.id ?? e.engagement_id;
          const name = e.engagement_name || e.name || e.engagement_code || id;
          return `<option value="${drEsc(id)}">${drEsc(name)}${e.engagement_code ? " (" + drEsc(e.engagement_code) + ")" : ""}</option>`;
        }).join("");
      } catch (e) {
        msg.textContent = "Could not load engagements: " + e.message;
      }
    }

    async function api(host2, fn, options) {
      try {
        return await drFetch(fn(cid), options);
      } catch (e) {
        if (host2) host2.innerHTML = `<div class="card p-4 text-sm text-rose-600">${drEsc(e.message)}</div>`;
        throw e;
      }
    }

    async function loadRecommendation(eid) {
      const rec = await api(null, (c) => DR_ENDPOINTS.draftingRecommendation(c, { engagement_id: eid }));
      const r = rec.recommendation || {};
      const rationale = (r.rationale || []).map(x =>
        `<li class="text-sm text-slate-600 mt-1"><b>${drEsc(x.rule)}</b> — ${drEsc(x.detail)}</li>`).join("");
      const options = (rec.options || []).map(o =>
        `<option value="${drEsc(o.key)}">${drEsc(o.label)}</option>`).join("");
      return `
        <div class="card p-6">
          <div class="panel-title">Opinion recommendation (ISA 705)</div>
          <div class="mt-2 flex items-center gap-3 flex-wrap">
            <span class="px-3 py-1 rounded-full text-sm font-semibold ${r.is_modified ? "bg-rose-100 text-rose-800" : "bg-emerald-100 text-emerald-800"}">${drEsc(r.opinion_label || r.opinion_type || "—")}</span>
            <span class="text-xs text-slate-500">${drEsc(r.isa_reference || "")}</span>
          </div>
          <ul class="mt-3 space-y-1">${rationale || '<li class="text-sm text-slate-500">No signals recorded yet.</li>'}</ul>
          <div class="mt-4 flex items-end gap-2 flex-wrap">
            <div>
              <label class="text-xs text-slate-500 block">Choose opinion</label>
              <select id="drOpinion" class="input mt-1">${options}</select>
            </div>
            <div class="flex-1 min-w-[220px]">
              <label class="text-xs text-slate-500 block">Basis note (required if overriding the recommendation)</label>
              <input id="drOpinionBasis" class="input mt-1" placeholder="e.g. scope limitation agreed with partner">
            </div>
            <button id="drGenReport" class="badge badge-brand">Generate audit report</button>
          </div>
        </div>`;
    }

    async function loadCatalog(eid) {
      const cat = await api(null, (c) => DR_ENDPOINTS.draftingCatalog(c, { engagement_id: eid }));
      const stages = (cat.stages || []).map(st => `
        <div class="card p-6">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <div class="panel-title">${drEsc(st.label)}</div>
            <span class="text-xs text-slate-500">${drEsc(st.isa || "")}</span>
          </div>
          <div class="mt-3 space-y-3">
            ${(st.documents || []).map(d => `
              <div class="border rounded-lg p-3 flex items-center justify-between gap-3 flex-wrap">
                <div>
                  <div class="text-sm font-medium">${drEsc(d.label)}</div>
                  ${d.latest_draft ? `<div class="text-xs text-slate-500 mt-1">
                      Latest: ${drEsc(d.latest_draft.title || d.doc_type)}
                      · <span class="px-2 py-0.5 rounded-full ${STATUS_BADGE[d.latest_draft.status] || "bg-slate-100"}">${drEsc(d.latest_draft.status)}</span>
                    </div>` : `<div class="text-xs text-slate-400 mt-1">Not generated yet</div>`}
                </div>
                <div class="flex items-center gap-2">
                  ${d.per_object ? `<input id="drObj_${drEsc(d.doc_type)}" class="input w-24" placeholder="ID" title="${drEsc(d.per_object)} id">` : ""}
                  <button class="badge badge-slate drGen" data-doc="${drEsc(d.doc_type)}">Generate</button>
                </div>
              </div>`).join("")}
          </div>
        </div>`).join("");
      return `<div>${stages}</div>`;
    }

    async function loadDrafts(eid) {
      const list = await api(null, (c) => DR_ENDPOINTS.draftingDrafts(c, { engagement_id: eid }));
      const items = (list.items || []).map(d => `
        <tr class="border-b">
          <td class="py-2 pr-3 text-sm">${drEsc(d.title || d.doc_type)}</td>
          <td class="py-2 pr-3 text-xs text-slate-500">${drEsc(d.doc_type)}</td>
          <td class="py-2 pr-3"><span class="px-2 py-0.5 rounded-full text-xs ${STATUS_BADGE[d.status] || "bg-slate-100"}">${drEsc(d.status)}</span></td>
          <td class="py-2 pr-3 text-xs text-slate-500">${drEsc(String(d.updated_at || "").slice(0, 16).replace("T", " "))}</td>
          <td class="py-2 text-right whitespace-nowrap">
            <button class="badge badge-slate drView" data-id="${d.id}">View</button>
            ${d.status === "draft" ? `<button class="badge badge-slate drStatus" data-id="${d.id}" data-status="reviewed">Mark reviewed</button>` : ""}
            ${d.status === "reviewed" ? `<button class="badge badge-slate drStatus" data-id="${d.id}" data-status="approved">Approve</button>` : ""}
            ${d.status === "approved" ? `<button class="badge badge-brand drPromote" data-id="${d.id}">Promote</button>` : ""}
          </td>
        </tr>`).join("");
      return `
        <div class="card p-6">
          <div class="panel-title">Drafts</div>
          <div class="mt-2 overflow-x-auto">
            <table class="w-full text-left"><thead><tr class="text-xs text-slate-500 border-b">
              <th class="py-2 pr-3">Document</th><th class="py-2 pr-3">Type</th><th class="py-2 pr-3">Status</th>
              <th class="py-2 pr-3">Updated</th><th class="py-2 text-right">Actions</th></tr></thead>
              <tbody>${items || '<tr><td colspan="5" class="py-3 text-sm text-slate-400">No drafts yet — generate one above.</td></tr>'}</tbody>
            </table>
          </div>
          <pre id="drViewer" class="hidden mt-4 max-h-96 overflow-auto whitespace-pre-wrap text-xs bg-slate-50 border rounded-lg p-4"></pre>
        </div>`;
    }

    async function refresh(eid) {
      body.innerHTML = '<div class="card p-6">Loading...</div>';
      const rec = await loadRecommendation(eid);
      const cat = await loadCatalog(eid);
      const drafts = await loadDrafts(eid);
      body.innerHTML = rec + cat + drafts;

      body.querySelectorAll(".drGen").forEach(btn => btn.addEventListener("click", async () => {
        const docType = btn.dataset.doc;
        const payload = { engagement_id: Number(eid), doc_type: docType, include_plain_text: true };
        const objInput = document.getElementById(`drObj_${docType}`);
        if (objInput && objInput.value) payload.object_id = Number(objInput.value);
        if (docType === "audit_report") {
          payload.opinion_type = document.getElementById("drOpinion")?.value || "";
          payload.opinion_basis = document.getElementById("drOpinionBasis")?.value || "";
        }
        btn.disabled = true;
        try {
          await drFetch(DR_ENDPOINTS.draftingGenerate(cid), { method: "POST", body: JSON.stringify(payload) });
          msg.className = "text-xs mt-2 text-emerald-600";
          msg.textContent = "Generated " + docType + ".";
        } catch (e) {
          msg.className = "text-xs mt-2 text-rose-600";
          msg.textContent = e.message;
        } finally { btn.disabled = false; refresh(eid); }
      }));

      body.querySelectorAll(".drView").forEach(btn => btn.addEventListener("click", async () => {
        const viewer = document.getElementById("drViewer");
        viewer.classList.remove("hidden");
        viewer.textContent = "Loading...";
        try {
          const json = await drFetch(DR_ENDPOINTS.draftingDraft(cid, btn.dataset.id));
          viewer.textContent = json.plain_text || "(empty document)";
        } catch (e) { viewer.textContent = "Error: " + e.message; }
      }));

      body.querySelectorAll(".drStatus").forEach(btn => btn.addEventListener("click", async () => {
        try {
          await drFetch(DR_ENDPOINTS.draftingDraftStatus(cid, btn.dataset.id),
            { method: "POST", body: JSON.stringify({ status: btn.dataset.status }) });
          refresh(eid);
        } catch (e) { msg.textContent = e.message; }
      }));

      body.querySelectorAll(".drPromote").forEach(btn => btn.addEventListener("click", async () => {
        try {
          const res = await drFetch(DR_ENDPOINTS.draftingPromote(cid, btn.dataset.id), { method: "POST" });
          msg.className = "text-xs mt-2 text-emerald-600";
          msg.textContent = `Promoted to ${res.target} #${res.target_id} — continue with authorise → issue in Audit Reports.`;
          refresh(eid);
        } catch (e) { msg.textContent = e.message; }
      }));
    }

    const genReportBtn = document.getElementById("drGenReport");
    sel.addEventListener("change", () => {
      if (sel.value) refresh(sel.value).catch(e => { msg.textContent = e.message; });
      else body.innerHTML = "";
    });
    document.getElementById("drReload").addEventListener("click", () => {
      if (sel.value) refresh(sel.value).catch(e => { msg.textContent = e.message; });
    });
    // FIX 2026-12-23 (review F-13): this button re-rendered the catalog — the
    // "Generate audit report" action never generated anything. Wire it to the
    // real generation endpoint with the selected opinion fields, exactly like
    // the audit_report branch of the .drGen catalog handler above.
    genReportBtn.addEventListener("click", async () => {
      if (!sel.value) { msg.textContent = "Select an engagement first."; return; }
      genReportBtn.disabled = true;
      try {
        await drFetch(DR_ENDPOINTS.draftingGenerate(cid), {
          method: "POST",
          body: JSON.stringify({
            engagement_id: Number(sel.value),
            doc_type: "audit_report",
            include_plain_text: true,
            opinion_type: document.getElementById("drOpinion")?.value || "",
            opinion_basis: document.getElementById("drOpinionBasis")?.value || ""
          })
        });
        msg.className = "text-xs mt-2 text-emerald-600";
        msg.textContent = "Audit report generated.";
      } catch (e) {
        msg.className = "text-xs mt-2 text-rose-600";
        msg.textContent = e.message;
      } finally {
        genReportBtn.disabled = false;
        refresh(sel.value).catch(() => {});
      }
    });

    await loadEngagements();
    const pre = window.__PR_ACTIVE_ENGAGEMENT_ID__;
    if (pre) { sel.value = String(pre); refresh(pre).catch(e => { msg.textContent = e.message; }); }
  }

  /* ── register binder ─────────────────────────────────────────────────── */
  root.DR_NAV = DR_NAV;
  root.DR_ENDPOINTS = DR_ENDPOINTS;
  const DR_BINDER = { "aar-drafting": renderDraftingScreen };
  root.DR_BINDER = DR_BINDER;
  if (root.AAR_BINDER) Object.assign(root.AAR_BINDER, DR_BINDER);
  else root.AAR_BINDER = DR_BINDER;

  log("registered 1 screen (aar-drafting)");
})(typeof window !== "undefined" ? window : this);
