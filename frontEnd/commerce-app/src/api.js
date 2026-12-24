/**
 * api.js — Commerce HTTP client.
 * Mirrors the POS app api.js: Bearer token from in-memory token
 * manager, credentials included so the HTTP-only refresh cookie
 * travels along, automatic 401 → refresh → retry ONCE.
 */

import { getAuthToken, getApiBase } from "./config.js";

function buildHeaders(options = {}) {
  const token = getAuthToken();

  const headers = {
    "Content-Type": "application/json",
    ...(options.headers || {}),
  };

  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  return headers;
}

// ── Refresh fsToken using HTTP-only cookie ───────────────────
async function refreshFsToken() {
  if (
    typeof window !== "undefined" &&
    typeof window.refreshCommerceFsToken === "function"
  ) {
    return window.refreshCommerceFsToken();
  }
  throw new Error("No refresh mechanism available");
}

export async function apiFetch(path, options = {}) {
  const url = path.startsWith("http") ? path : getApiBase() + path;

  const headers = buildHeaders(options);

  let res = await fetch(url, {
    ...options,
    headers,
    credentials: "include",
  });

  // ── 401 → refresh fsToken + retry ONCE ────────────────────
  if (res.status === 401 && !options.__retried) {
    try {
      const newToken = await refreshFsToken();
      const retryHeaders = {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      };
      if (newToken) {
        retryHeaders.Authorization = `Bearer ${newToken}`;
      }
      res = await fetch(url, {
        ...options,
        headers: retryHeaders,
        credentials: "include",
        __retried: true,
      });
    } catch {
      throw new Error("Session expired. Please reload the page.");
    }
  }

  const data = await res.json().catch(() => ({}));

  // A JSON API never answers with HTML. If we get an HTML page back
  // (proxy misroute / backend not deployed / SPA fallback), treat it as
  // "backend unreachable" — err.status = 0 lets callers fall back to the
  // demo dataset instead of rendering empty screens from a {} payload.
  const contentType = res.headers.get("content-type") || "";
  if (res.ok && !contentType.includes("application/json") && res.status !== 204) {
    const err = new Error("Backend endpoint not available (non-JSON response).");
    err.status = 0;
    err.code = "non_json_response";
    throw err;
  }

  if (!res.ok || data.ok === false) {
    const err = new Error(
      data.error || data.detail || `Request failed: ${res.status}`
    );
    err.status = res.status;
    err.code = data.code || "";
    throw err;
  }

  return data;
}

export function getJson(path, options = {}) {
  return apiFetch(path, options);
}

export function postJson(path, body = {}, options = {}) {
  return apiFetch(path, {
    ...options,
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function patchJson(path, body = {}, options = {}) {
  return apiFetch(path, {
    ...options,
    method: "PATCH",
    body: JSON.stringify(body),
  });
}
