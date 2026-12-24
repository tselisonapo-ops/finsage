/**
 * commerceTokenManager.js — FinSage Commerce security module
 *
 * Mirrors posTokenManager.js from the FinSage POS app exactly:
 *
 * Manages the FinSage user access token IN MEMORY ONLY (never in
 * localStorage / sessionStorage):
 *
 *   fsToken — the FinSage user access token (received via postMessage
 *             from the parent FinSage dashboard launcher, or recovered
 *             via /api/auth/refresh using the HTTP-only refresh cookie).
 *
 * Non-sensitive metadata (company_id, company profile, user profile)
 * is kept in sessionStorage so it survives page reloads within the same
 * tab but is cleared when the tab closes.
 *
 * Auto-refresh: every 10 minutes (and on tab focus), calls
 * /api/auth/refresh to obtain a new fsToken using the HTTP-only cookie.
 */

(function () {
  "use strict";

  if (window.__FS_COMMERCE_TOKEN_MANAGER_LOADED__) return;
  window.__FS_COMMERCE_TOKEN_MANAGER_LOADED__ = true;

  // ── In-memory token storage ────────────────────────────────
  var _fsToken = "";

  // Set to true when the refresh endpoint proves there is no FinSage
  // backend on this host (404/405 — e.g. a static demo deploy). The
  // manager then goes quiet: one probe, no retries, no error spam.
  var _backendAbsent = false;

  // ── Public accessors ────────────────────────────────────────
  window.getCommerceFsToken = function () {
    return _fsToken;
  };

  window.setCommerceFsToken = function (t) {
    _fsToken = typeof t === "string" ? t : "";
  };

  window.clearCommerceFsToken = function () {
    _fsToken = "";
  };

  // Combined accessor (legacy fallback kept identical to POS)
  window.getCommerceAuthToken = function () {
    return (
      _fsToken ||
      sessionStorage.getItem("fs_user_token") || // legacy fallback
      ""
    );
  };

  // ── Auto-refresh fsToken every 10 minutes ───────────────────
  var REFRESH_INTERVAL_MS = 10 * 60 * 1000;
  var _refreshTimerId = null;
  var _refreshingPromise = null;

  function _getBaseUrl() {
    // Same-origin deployment: the API server serves /commerce/ and /api
    // together. (A separate localhost origin resolves to ::1 first and
    // the refresh fetch would fail before reaching the server.)
    return window.location.origin;
  }

  function _refreshFsToken() {
    if (_backendAbsent) return Promise.reject(new Error("backend_absent"));
    if (_refreshingPromise) return _refreshingPromise;

    _refreshingPromise = (async function () {
      try {
        var res = await fetch(_getBaseUrl() + "/api/auth/refresh", {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });

        if (!res.ok) {
          // 404/405 → this host does not serve the FinSage API (static
          // demo deploy). Remember it so we never probe again, and let
          // the access provider open the standalone demo workspace.
          if (res.status === 404 || res.status === 405) {
            _backendAbsent = true;
            window.__FS_BACKEND_ABSENT__ = true;
            console.info(
              "[commerceTokenManager] no FinSage backend on this host — " +
                "standalone demo mode (token handoff via launcher only)"
            );
          }
          throw new Error("refresh_failed_" + res.status);
        }

        var data = await res.json();

        if (!data || !data.token) {
          // The demo static host answers /api/* with 200
          // {"ok":false,"code":"backend_absent","demo":true} instead of
          // an error status, so the browser console stays free of
          // "Failed to load resource" noise. Same outcome as 404/405:
          // flag the host as backend-less and go quiet.
          if (data && (data.demo === true || data.code === "backend_absent")) {
            _backendAbsent = true;
            window.__FS_BACKEND_ABSENT__ = true;
            console.info(
              "[commerceTokenManager] no FinSage backend on this host — " +
                "standalone demo mode (token handoff via launcher only)"
            );
          }
          throw new Error(
            data && data.code === "backend_absent"
              ? "backend_absent"
              : "refresh_no_token"
          );
        }

        _fsToken = data.token;

        // Cache user metadata in sessionStorage (not sensitive)
        if (data.user) {
          try {
            sessionStorage.setItem("fs_user", JSON.stringify(data.user));
            if (data.user.email)
              sessionStorage.setItem("userEmail", data.user.email);
            if (data.user.company_id != null)
              sessionStorage.setItem(
                "company_id",
                String(data.user.company_id)
              );
          } catch (_) {}
        }

        return data.token;
      } finally {
        _refreshingPromise = null;
      }
    })();

    return _refreshingPromise;
  }

  window.refreshCommerceFsToken = _refreshFsToken;

  // ── Bootstrap: recover fsToken on page load ─────────────────
  async function bootstrapCommerceSession() {
    if (_fsToken) {
      _startAutoRefresh();
      return true;
    }

    // Check sessionStorage for legacy token (migration fallback)
    var sessionToken = sessionStorage.getItem("fs_user_token");
    if (sessionToken) {
      _fsToken = sessionToken;
      sessionStorage.removeItem("fs_user_token");
      _startAutoRefresh();
      return true;
    }

    // Try to recover via the HTTP-only refresh cookie. On a host without
    // the FinSage backend (static demo deploy) this fails once and the
    // manager goes quiet — the launcher postMessage handoff is the only
    // sign-in path there, which is by design.
    try {
      await _refreshFsToken();
      _startAutoRefresh();
      return true;
    } catch (err) {
      if (!_backendAbsent) {
        console.warn("[commerceTokenManager] bootstrap failed:", err);
      }
      return false;
    }
  }
  window.bootstrapCommerceSession = bootstrapCommerceSession;

  function _startAutoRefresh() {
    if (_refreshTimerId) return;

    _refreshTimerId = setInterval(async function () {
      if (_backendAbsent) return;
      try {
        await _refreshFsToken();
        console.log("[commerceTokenManager] fsToken refreshed (10-min tick)");
      } catch (err) {
        console.warn("[commerceTokenManager] auto-refresh failed:", err);
      }
    }, REFRESH_INTERVAL_MS);

    // Also refresh when tab regains focus
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState !== "visible" || _backendAbsent) return;
      _refreshFsToken().catch(function () {});
    });
  }

  console.log(
    "[commerceTokenManager] loaded — token in memory, auto-refresh every 10 min"
  );
})();
