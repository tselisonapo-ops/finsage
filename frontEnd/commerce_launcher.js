/**
 * commerce_launcher.js (v2) — FinSage Commerce launcher for the main app.
 *
 * DROP-IN INTEGRATION (no dashboard.js edits required):
 *   1. Copy this file next to dashboard.js in the main FinSage frontend.
 *   2. Load it AFTER dashboard.js in dashboard.html:
 *        <script src="commerce_launcher.js?v=2"></script>
 *
 * v2 — TOKEN HANDOFF DIAGNOSTICS + VALIDITY GATE
 * ----------------------------------------------
 * The [REDIRECT TRACE] instrumentation only logs fs_user_token in
 * localStorage/sessionStorage. It does NOT log fs_active_company_token
 * (sessionStorage), the in-memory token held by token_manager.js, or the
 * legacy authToken key — yet window.getToken() checks ALL of those first.
 * Result: a trace showing fs_user_token_local:false / session:false does
 * NOT mean the launch carries no token — window.open() only fires AFTER
 * the launcher's `if (!token) return` gate, so a token WAS found. v2 makes
 * the carried token VISIBLE and VERIFIED at launch:
 *
 *   [LAUNCH COMMERCE] { url, companyId, tokenSources: {...}, token:
 *     { source, sub, company_id, exp, expires_in_s, expired } }
 *
 * Selection policy: only a DECODABLE, NON-EXPIRED JWT opens the window.
 * Among valid candidates the one whose company_id claim matches the launch
 * company wins (then the latest exp). If the winner's company claim differs
 * from the launcher's cached companyId, the CLAIM wins and the launch is
 * re-aligned (the backend resolves the company from the DB anyway).
 * If every candidate is expired/absent the window is NOT opened — the user
 * is told to sign in again instead of landing in a workspace that can only
 * fail with 401s.
 *
 * It replicates the POS launch mechanics from dashboard.js EXACTLY:
 *
 *   ── Hiding ────────────────────────────────────────────────────
 *   The POS launcher is hidden through nav-item rules in dashboard.js:
 *     { name: "Launch POS", screen: "pos-launch",
 *       companyCapability: "is_retail", permissionAny: [...] }
 *   → shouldShowNavItem() drops the item when companyIsRetail() is false.
 *   Commerce applies the SAME capability gate, but RESTRICTED TO RETAIL
 *   companies only (retail POS-mode / retail industry / e-commerce).
 *
 *   ── Token transfer ────────────────────────────────────────────
 *   launchPos() opens the POS window, waits for the child's ready
 *   message, then posts the context payload:
 *       { type: "fs_pos_context", token, company, companyId, user }
 *   Commerce uses the identical handshake:
 *       child  → { type: "fs_commerce_ready" }
 *       parent → { type: "fs_commerce_context", token, company, companyId, user }
 *
 *   ── In-app access ─────────────────────────────────────────────
 *   Inside the Commerce app the token is kept IN MEMORY ONLY (mirrors
 *   posTokenManager.js → commerceTokenManager.js), auto-refreshed every
 *   10 minutes through the HTTP-only refresh cookie, with a fallback
 *   bootstrap for direct-URL entry (finsage.../commerce).
 *
 * For a permanent inline integration inside dashboard.js itself, see
 * DASHBOARD_PATCH.md — both paths implement the identical behaviour.
 */

(function () {
  "use strict";

  if (window.__FS_COMMERCE_LAUNCHER__) return;
  window.__FS_COMMERCE_LAUNCHER__ = true;

  // ─────────────────────────────────────────────────────────────
  // 1) Retail-only capability gate (mirrors companyCanUsePos)
  // ─────────────────────────────────────────────────────────────
  function companyCanUseCommerce(company = window.CURRENT_COMPANY) {
    const mode =
      String(
        company?.industry_profile?.pos_mode ||
        company?.pos_mode ||
        ""
      ).toLowerCase();

    const industry = String(company?.industry || "").toLowerCase();
    const subIndustry = String(
      company?.sub_industry || company?.subIndustry || ""
    ).toLowerCase();

    // RETAIL ONLY — unlike POS (which also allows restaurant, club,
    // service and hospitality), Commerce is exclusive to retail:
    return (
      mode === "retail" ||
      industry.includes("retail") ||
      industry.includes("e-commerce") ||
      subIndustry.includes("retail") ||
      subIndustry.includes("e-commerce")
    );
  }

  // ─────────────────────────────────────────────────────────────
  // 2) User-level access gate (mirrors canAccessPos)
  // ─────────────────────────────────────────────────────────────
  function canAccessCommerce() {
    const user = safeParse(localStorage.getItem("fs_user") || "{}");
    const role = String(
      localStorage.getItem("userRole") || user.role || ""
    ).toLowerCase();

    const ownerLike =
      role === "cfo" ||
      role.includes("owner") ||
      role.includes("admin") ||
      role.includes("manager");

    // Explicit Commerce permissions if/when build_permissions() starts
    // emitting them; falls back to owner-like roles.
    const explicitCommerce =
      user?.permissions?.commerce === true ||
      user?.permissions?.commerce_access === true ||
      user?.dashboards?.commerce === true;

    return ownerLike || explicitCommerce;
  }

  // ─────────────────────────────────────────────────────────────
  // 3) Token diagnostics — make the carried token VISIBLE
  //
  // window.getToken() resolution order (dashboard.js hard bootstrap):
  //   1. sessionStorage["fs_active_company_token"]  ← company-switch token
  //   2. sessionStorage["fs_user_token"]
  //   3. localStorage["fs_user_token"]
  // With token_manager.js loaded, getToken() is the IN-MEMORY token +
  // refresh cookie instead — none of which the REDIRECT TRACE logs.
  // ─────────────────────────────────────────────────────────────

  function decodeJwtPayload(token) {
    try {
      const part = String(token || "").split(".")[1];
      if (!part) return null;
      const b64 = part.replace(/-/g, "+").replace(/_/g, "/");
      const json = decodeURIComponent(
        atob(b64)
          .split("")
          .map((c) => "%" + ("00" + c.charCodeAt(0).toString(16)).slice(-2))
          .join("")
      );
      return JSON.parse(json);
    } catch {
      return null;
    }
  }

  function collectTokenCandidates() {
    const sources = [
      { name: "window.getToken()", read: () => (typeof window.getToken === "function" ? window.getToken() || "" : "") },
      { name: "sessionStorage.fs_active_company_token", read: () => sessionStorage.getItem("fs_active_company_token") || "" },
      { name: "sessionStorage.fs_user_token", read: () => sessionStorage.getItem("fs_user_token") || "" },
      { name: "localStorage.fs_user_token", read: () => localStorage.getItem("fs_user_token") || "" },
      { name: "localStorage.authToken", read: () => localStorage.getItem("authToken") || "" },
    ];

    const byToken = new Map(); // dedupe — the same JWT reachable via several keys
    for (const src of sources) {
      let value = "";
      try { value = String(src.read() || "").trim(); } catch { value = ""; }
      if (!value) continue;
      const entry = byToken.get(value);
      if (entry) entry.sources.push(src.name);
      else byToken.set(value, { token: value, sources: [src.name] });
    }
    return Array.from(byToken.values());
  }

  function inspectCandidates(candidates) {
    const nowSec = Math.floor(Date.now() / 1000);
    return candidates.map((c) => {
      const payload = decodeJwtPayload(c.token);
      const exp = Number(payload?.exp || 0);
      return {
        ...c,
        payload,
        parsed: Boolean(payload),
        sub: payload ? (payload.sub ?? payload.user_id ?? null) : null,
        company_id: payload && payload.company_id != null ? Number(payload.company_id) : null,
        exp,
        expired: payload ? (!exp || exp <= nowSec) : true,
        expires_in_s: exp ? exp - nowSec : null,
      };
    });
  }

  function chooseToken(inspected, launchCid) {
    const valid = inspected.filter((c) => c.parsed && !c.expired);
    if (valid.length) {
      // company-match first, then the freshest exp
      valid.sort((a, b) => {
        const am = a.company_id != null && Number(launchCid) === a.company_id ? 0 : 1;
        const bm = b.company_id != null && Number(launchCid) === b.company_id ? 0 : 1;
        if (am !== bm) return am - bm;
        return (b.exp || 0) - (a.exp || 0);
      });
      return valid[0];
    }
    // Nothing valid — surface the least-stale candidate for the log
    inspected.sort((a, b) => (b.exp || 0) - (a.exp || 0));
    return inspected[0] || null;
  }

  // ─────────────────────────────────────────────────────────────
  // 4) Launch flow — clone of launchPos() with the v2 token gate
  // ─────────────────────────────────────────────────────────────
  function launchCommerce() {
    if (!canAccessCommerce()) {
      alert("You do not have permission to access FinSage Commerce.");
      return;
    }

    if (!companyCanUseCommerce()) {
      alert("FinSage Commerce is only available for retail companies.");
      return;
    }

    let company = window.CURRENT_COMPANY || {};

    let companyId =
      company.id ||
      window.CURRENT_COMPANY_ID ||
      localStorage.getItem("CURRENT_COMPANY_ID") ||
      localStorage.getItem("company_id") ||
      "";

    const isLocal =
      location.hostname === "127.0.0.1" ||
      location.hostname === "localhost";

    // Dev: vite dev server (port 5175) · Prod: Nginx mount /commerce/
    const commerceUrl = isLocal
      ? "http://127.0.0.1:5175/commerce/"
      : "/commerce/";

    // ── v2 token gate: inspect EVERY source before opening the window ──
    const inspected = inspectCandidates(collectTokenCandidates());
    const chosen = chooseToken(inspected, companyId);

    console.log("[LAUNCH COMMERCE]", {
      url: commerceUrl,
      companyId,
      tokenSources: Object.fromEntries(
        sourcesStateSummary()
      ),
      candidates: inspected.map((c) => ({
        sources: c.sources,
        sub: c.sub,
        company_id: c.company_id,
        exp: c.exp || null,
        expires_in_s: c.expires_in_s,
        expired: c.expired,
      })),
      token: chosen
        ? {
            source: chosen.sources[0],
            sub: chosen.sub,
            company_id: chosen.company_id,
            exp: chosen.exp || null,
            expires_in_s: chosen.expires_in_s,
            expired: chosen.expired,
          }
        : null,
    });

    function sourcesStateSummary() {
      return [
        ["window.getToken()", typeof window.getToken === "function" ? Boolean(window.getToken()) : false],
        ["sessionStorage.fs_active_company_token", Boolean(sessionStorage.getItem("fs_active_company_token"))],
        ["sessionStorage.fs_user_token", Boolean(sessionStorage.getItem("fs_user_token"))],
        ["localStorage.fs_user_token", Boolean(localStorage.getItem("fs_user_token"))],
        ["localStorage.authToken", Boolean(localStorage.getItem("authToken"))],
      ];
    }

    if (!chosen || (!chosen.parsed && inspected.length === 0)) {
      alert("Your FinSage session could not be found. Please sign in again.");
      return;
    }

    if (chosen.expired) {
      // Never open a workspace whose only token is already dead — that is
      // exactly how users end up staring at opaque 401/403 screens.
      console.warn(
        "[LAUNCH COMMERCE] every token candidate is expired/undecodable — " +
        "blocking launch (chosen exp:", chosen.exp || "none", ")"
      );
      alert("Your FinSage session has expired. Please sign in to FinSage again, then relaunch Commerce.");
      return;
    }

    const token = chosen.token;

    // The token claim is what the backend authenticates — when it points
    // at a different company than the launcher's cached id, launch with
    // the CLAIM and let the backend resolve the membership from the DB.
    if (chosen.company_id != null && Number(companyId) !== chosen.company_id) {
      console.warn(
        "[LAUNCH COMMERCE] companyId mismatch — cached", companyId,
        "≠ token claim", chosen.company_id, "→ launching with the token claim"
      );
      companyId = chosen.company_id;
      const claimedCompany =
        (window.CURRENT_COMPANY && Number(window.CURRENT_COMPANY.id) === chosen.company_id)
          ? window.CURRENT_COMPANY
          : { id: chosen.company_id };
      localStorage.setItem("active_company", JSON.stringify(claimedCompany));
      localStorage.setItem("commerce_company", JSON.stringify(claimedCompany));
      company = claimedCompany;
    }

    // Same persistence pattern as launchPos()
    localStorage.setItem("active_company_id", String(companyId));
    localStorage.setItem("commerce_company_id", String(companyId));

    const commerceWindow = window.open(commerceUrl, "_blank");

    if (!commerceWindow) {
      alert("The Commerce window was blocked by your browser.");
      return;
    }

    const commerceOrigin = isLocal
      ? "http://127.0.0.1:5175"
      : window.location.origin;

    const payload = {
      type: "fs_commerce_context",
      token,
      company,
      companyId: Number(companyId),
      user: safeParse(localStorage.getItem("fs_user") || "{}"),
    };

    function sendCommerceContext() {
      commerceWindow.postMessage(payload, commerceOrigin);
    }

    function handleCommerceReady(event) {
      if (event.origin !== commerceOrigin) return;
      if (event.source !== commerceWindow) return;
      if (event.data?.type !== "fs_commerce_ready") return;

      sendCommerceContext();
      window.removeEventListener("message", handleCommerceReady);
    }

    window.addEventListener("message", handleCommerceReady);

    // Backup delivery in case the ready message arrives unusually late
    // (identical to launchPos behaviour).
    setTimeout(sendCommerceContext, 700);
  }

  function safeParse(json) {
    try {
      return JSON.parse(json);
    } catch {
      return {};
    }
  }

  // Public surface
  window.FS_COMMERCE = {
    launchCommerce,
    canAccessCommerce,
    companyCanUseCommerce,
  };

  // Console triage helper:
  //   FS_COMMERCE.inspectTokens()  → the exact candidate list the launcher sees
  window.FS_COMMERCE.inspectTokens = function () {
    return inspectCandidates(collectTokenCandidates()).map((c) => ({
      sources: c.sources,
      sub: c.sub,
      company_id: c.company_id,
      exp: c.exp || null,
      expires_in_s: c.expires_in_s,
      expired: c.expired,
    }));
  };

  // ─────────────────────────────────────────────────────────────
  // 4) Launcher tile injection (nav item, POS-style)
  // ─────────────────────────────────────────────────────────────
  const TILE_ID = "fs-commerce-launch-nav";

  function buildTile() {
    const li = document.createElement("li");
    li.id = TILE_ID;

    const a = document.createElement("a");
    a.className = "nav-item-link";           // same classes as POS items
    a.href = "#commerce-launch";
    a.setAttribute("data-screen", "commerce-launch");
    a.innerHTML =
      '<span style="margin-right:8px">🛍️</span>' +
      '<span>Launch Commerce</span>';

    a.addEventListener("click", (e) => {
      e.preventDefault();
      launchCommerce();
    });

    li.appendChild(a);
    return li;
  }

  function injectTile() {
    const host =
      document.getElementById("mainNav") ||
      document.querySelector("#mainNav, .sidebar nav, nav");

    if (!host || !host.isConnected) return false;
    if (document.getElementById(TILE_ID)) return true;

    const tile = buildTile();

    // Prefer sitting next to "Launch POS" (Operations section)
    const posItem = Array.from(
      host.querySelectorAll('a[data-screen="pos-launch"], a.nav-item-link')
    ).find((el) => /launch pos|point of sale|pos/i.test(el.textContent || ""));

    if (posItem && posItem.parentElement) {
      posItem.parentElement.insertAdjacentElement("afterend", tile);
    } else {
      host.appendChild(tile);
    }

    return true;
  }

  function applyVisibility() {
    const tile = document.getElementById(TILE_ID);
    const company = window.CURRENT_COMPANY || safeParse(
      localStorage.getItem("active_company") || "{}"
    );

    const eligible =
      canAccessCommerce() && companyCanUseCommerce(company);

    // Non-retail companies / unauthorised users never see the tile —
    // the exact same hide mechanic the POS launcher relies on.
    if (tile) tile.style.display = eligible ? "" : "none";

    if (eligible && !tile) injectTile();
    return eligible;
  }

  function watch() {
    // Re-inject if their nav re-renders (company switch redraws #mainNav)
    const host = document.getElementById("mainNav");
    if (host && !document.getElementById(TILE_ID)) injectTile();
    applyVisibility();
  }

  function boot() {
    if (!injectTile()) {
      setTimeout(boot, 400);
      return;
    }
    applyVisibility();

    // Keep visibility in sync with company switches + nav redraws
    setInterval(watch, 2000);

    const badge = document.getElementById("companyBadge");
    if (badge && window.MutationObserver) {
      new MutationObserver(watch).observe(badge, { childList: true, subtree: true, characterData: true });
    }

    console.log("[commerce_launcher] v2 ready — retail-only gate + token diagnostics active");
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
