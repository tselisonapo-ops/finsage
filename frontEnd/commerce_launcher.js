/**
 * commerce_launcher.js — FinSage Commerce launcher for the main FinSage app.
 *
 * DROP-IN INTEGRATION (no dashboard.js edits required):
 *   1. Copy this file next to dashboard.js in the main FinSage frontend.
 *   2. Load it AFTER dashboard.js in dashboard.html:
 *        <script src="commerce_launcher.js?v=1"></script>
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
  // 3) Launch flow — exact clone of launchPos() from dashboard.js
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

    const company = window.CURRENT_COMPANY || {};

    const companyId =
      company.id ||
      window.CURRENT_COMPANY_ID ||
      localStorage.getItem("CURRENT_COMPANY_ID") ||
      localStorage.getItem("company_id") ||
      "";

    // Same persistence pattern as launchPos()
    localStorage.setItem("active_company", JSON.stringify(company));
    localStorage.setItem("active_company_id", String(companyId));
    localStorage.setItem("commerce_company", JSON.stringify(company));
    localStorage.setItem("commerce_company_id", String(companyId));

    const isLocal =
      location.hostname === "127.0.0.1" ||
      location.hostname === "localhost";

    // Dev: vite dev server (port 5175) · Prod: Nginx mount /commerce/
    const commerceUrl = isLocal
      ? "http://127.0.0.1:5175/commerce/"
      : "/commerce/";

    console.log("[LAUNCH COMMERCE]", {
      url: commerceUrl,
      companyId,
    });

    const token =
      window.getToken?.() ||
      sessionStorage.getItem("fs_user_token") ||
      localStorage.getItem("fs_user_token") ||
      localStorage.getItem("authToken") ||
      "";

    if (!token) {
      alert("Your FinSage session could not be found. Please sign in again.");
      return;
    }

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

    console.log("[commerce_launcher] ready — retail-only gate active");
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
