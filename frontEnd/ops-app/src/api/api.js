/**
 * FinSage Nexus - Operations API Client
 *
 * Organized API layer for FinFlow operations module.
 * All endpoints use the /api/companies/{companyId}/ops base path.
 */

export const API_BASE = (import.meta.env.VITE_API_BASE || "").replace(/\/$/, "");

export const TOKEN_KEY = "finsphere_token";
export const COMPANY_KEY = "finsphere_company_id";
export const ISSUED_AT_KEY = "finsphere_token_issued_at";
export const ACCESS_LEVEL_KEY = "finsphere_ops_access_level";

// ============================================================
// SESSION HELPERS
// ============================================================

export const getToken = () => localStorage.getItem(TOKEN_KEY) || "";
export const getCompanyId = () => Number(localStorage.getItem(COMPANY_KEY) || 0) || null;

// OPS ACCESS LEVEL
// Resolved by the backend during session initialization.
// Used for frontend workspace and navigation filtering.
// Backend authorization remains authoritative.

export function getAccessLevel() {
  return localStorage.getItem(ACCESS_LEVEL_KEY) || "full";
}

export function setAccessLevel(level) {
  const normalized = String(level || "full").toLowerCase();

  localStorage.setItem(
    ACCESS_LEVEL_KEY,
    normalized === "self_service" ? "self_service" : "full"
  );
}

export function setSession(token, companyId) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(ISSUED_AT_KEY, String(Date.now()));
  }
  if (companyId) localStorage.setItem(COMPANY_KEY, String(companyId));
}

export function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(COMPANY_KEY);
  localStorage.removeItem(ISSUED_AT_KEY);
  localStorage.removeItem(ACCESS_LEVEL_KEY);
  localStorage.removeItem(ACCESS_CACHE_KEY);
}

// ============================================================
// PAGE ACCESS (permission-driven navigation)
// ------------------------------------------------------------
// The backend resolves, per sign-in, which FinSage Nexus pages the
// member may open. The session response now carries:
//
//   nav                     { pageKey: true|false }  (authoritative)
//   permissions             [code, ...]              (effective set)
//   ops_permissions_wildcard true  -> every permission granted
//   ops_is_full             "full" vs self-service tier
//
// The cache below lets the sidebar, the route gates and the sign-in
// landing decide WITHOUT an extra round trip (and before the first
// session fetch resolves). The backend guards remain the authority —
// this only controls what is SHOWN.
// ============================================================

export const ACCESS_CACHE_KEY = "finsphere_ops_access_cache";

// Mirror of the backend OPS_PAGE_PERMISSIONS map ("any of" semantics).
// Only used when a session has no `nav` map (older backend).
export const PAGE_PERMISSIONS = {
  dashboard:                ["overview.view"],
  setup:                    ["setup.view"],
  people:                   ["team.view"],
  requests:                 [],
  approvals:                ["approvals.view"],
  procurement:              ["procurement.view"],
  inquiries:                ["procurement.view"],
  budget:                   ["budget.view"],
  organisation:             ["departments.view", "positions.view"],
  governance:               ["governance.view"],
  settings:                 ["setup.view"],
  finance:                  ["finance.view"],
  finance_my_work:          ["finance.work.view"],
  finance_payment_vouchers: ["payment_voucher.view"],
  finance_payables:         ["invoice.view"],
  inventory:                ["inventory.view"],
  warehouses:               ["inventory.view"],
  stock_movements:          ["inventory.view"],
  stocktake:                ["inventory.stocktake"],
  hr:                       ["hr.employees.view"],
  hr_directory:             ["hr.employees.view"],
  hr_leave:                 ["hr.leave.view", "hr.leave.approve"],
  hr_attendance:            ["hr.attendance.view", "hr.attendance.manage"],
  hr_payroll:               ["payroll.runs.view"],
  hr_self_service:          [],
};

export function updateAccessCache(ctx) {
  if (!ctx) return null;

  const cache = {
    nav: ctx.nav || null,
    permissions: ctx.permissions || [],
    wildcard: ctx.ops_permissions_wildcard === true,
    is_full: ctx.ops_is_full !== false,
    access_level: ctx.ops_access_level || "full",
  };

  try {
    localStorage.setItem(ACCESS_CACHE_KEY, JSON.stringify(cache));
  } catch (_) {}

  return cache;
}

export function getAccessCache() {
  try {
    const raw = localStorage.getItem(ACCESS_CACHE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (_) {
    return null;
  }
}

function codesInclude(codes, code) {
  return Array.isArray(codes) && codes.includes(code);
}

/**
 * Wildcard-aware permission check. A wildcard session (FinSage
 * accounting role without an explicit configuration) grants every
 * permission code.
 */
export function hasPermission(session, code) {
  const source = session || getAccessCache() || {};

  if (
    source.ops_permissions_wildcard === true ||
    source.wildcard === true
  ) return true;

  if (codesInclude(source.permissions, code)) return true;

  // Legacy shape: ops_roles carrying OWNER/ADMIN.
  if (
    Array.isArray(source.ops_roles) &&
    source.ops_roles.some(r => ["OWNER", "ADMIN"].includes(r?.code || r))
  ) return true;

  return false;
}

/**
 * May the member OPEN this page? Decided from the session's `nav`
 * map when present, otherwise from the effective permission set.
 * Pages every member keeps (requests, my self-service) map to [].
 */
export function hasPageAccess(session, pageKey) {
  const required = PAGE_PERMISSIONS[pageKey];
  if (!required) return true; // unknown page: do not block in the UI

  const source = session || getAccessCache() || {};

  // Authoritative backend map wins when present.
  if (source.nav && typeof source.nav === "object") {
    return source.nav[pageKey] !== false;
  }

  // Self-service members: only requests + self-service (+ account).
  const isSelfService =
    source.self_service === true ||
    source.access_level === "self_service" ||
    source.ops_access_level === "self_service";

  if (isSelfService) {
    return pageKey === "requests" || pageKey === "hr_self_service";
  }

  if (
    source.ops_permissions_wildcard === true ||
    source.wildcard === true
  ) return true;

  if (!required.length) return true;

  return required.some(code => hasPermission(source, code));
}

/**
 * First page this member can actually open — used as the post-sign-in
 * landing and as the redirect target when a guarded route is denied.
 */
export function firstAccessiblePath(session) {
  const candidates = [
    ["dashboard", "/"],
    ["requests", "/requests"],
    ["hr_self_service", "/hr/self-service"],
    ["approvals", "/approvals"],
    ["procurement", "/procurement"],
    ["hr_directory", "/hr/directory"],
    ["inventory", "/inventory"],
    ["finance", "/finance"],
    ["budget", "/budget"],
    ["inquiries", "/inquiries"],
    ["organisation", "/organisation"],
    ["governance", "/governance"],
    ["people", "/people"],
    ["settings", "/settings"],
    ["setup", "/setup"],
  ];

  for (const [page, path] of candidates) {
    if (hasPageAccess(session, page)) return path;
  }

  return "/signin";
}

// ============================================================
// COMPANY CURRENCY + MONEY FORMATTING
// -----------------------------------------------------------
// The company JSON that comes back with the Nexus session
// (`GET /api/companies/{id}/ops/session`) carries the company's
// reporting currency in the `currency` field. All pages must read
// the currency from that company JSON instead of hard-coding a
// currency code (ZAR / USD / ...).
// ============================================================

const FALLBACK_CURRENCY = "ZAR";

/**
 * Resolve the company's currency from the session company JSON.
 * Priority: explicit override -> session.company.currency ->
 * session.currency -> fallback ZAR.
 */
export function getCompanyCurrency(session, override) {
  const candidate =
    (override || "").trim() ||
    (session?.company?.currency || "").trim() ||
    (session?.currency || "").trim();

  return (candidate || FALLBACK_CURRENCY).toUpperCase();
}

/**
 * Format a monetary value using the given currency (read from the
 * company JSON by the caller). Falls back to a plain formatted
 * number prefixed with the currency code when the code is not a
 * valid ISO 4217 currency.
 */
export function formatMoney(value, currency = FALLBACK_CURRENCY) {
  const amount = Number(value || 0);
  const code = (currency || FALLBACK_CURRENCY).toUpperCase();

  try {
    return new Intl.NumberFormat("en-ZA", {
      style: "currency",
      currency: code,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(amount);
  } catch (_) {
    return `${code} ${amount.toLocaleString(undefined, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    })}`;
  }
}

export function getFinSageAppUrl() {
  const configured = (import.meta.env.VITE_FINSAGE_APP_URL || "").trim();
  if (configured) return configured;
  const local = ["localhost", "127.0.0.1"].includes(window.location.hostname);
  return local ? "http://127.0.0.1:5000/dashboard.html" : `${window.location.origin}/app/dashboard.html`;
}

// ============================================================
// LAST PATH HELPERS (for token expiration redirect)
// ============================================================

/**
 * Strip the deployment mount prefix so a URL path becomes router-relative.
 *
 * In production the SPA is mounted at basename "/ops" (see App.jsx:
 * `basename = import.meta.env.PROD ? "/ops" : "/"`), and the legacy FinSage
 * ERP shell lives under "/app". nav()/`<Navigate>` re-add the basename, so
 * anything we pass to them (or store for a later redirect) must NOT contain
 * the prefix — "/ops/warehouse" would otherwise become "/ops/ops/warehouse"
 * and fall through to the catch-all route.
 *
 * "/ops/warehouse?x=1" -> "/warehouse?x=1",  "/ops" -> "/",
 * "/warehouse" -> "/warehouse" (unchanged).
 */
export function toRouterPath(path) {
  const m = (path || "").match(/^\/(ops|app)(?=\/|\?|#|$)/);
  if (!m) return path || "/";
  const rest = path.slice(m[0].length);
  return rest.startsWith("/") ? rest : `/${rest}`;
}

export function storeLastPath() {
  const path = toRouterPath(window.location.pathname + window.location.search);
  // Don't store auth pages as last path
  if (!/\/signin/.test(path) && !/\/setup/.test(path)) {
    try {
      localStorage.setItem("ops:last_path", path);
    } catch (_) {}
  }
}

export function getLastPath() {
  try {
    return localStorage.getItem("ops:last_path") || "/warehouse";
  } catch (_) {
    return "/warehouse";
  }
}

// ============================================================
// ACCESS-TOKEN REFRESH
// ------------------------------------------------------------
// The backend mints a short-lived (~15 min) access JWT at signin and
// also sets an HTTP-only refresh cookie (`fs_refresh_token`). POST
// /api/auth/refresh exchanges that cookie for a fresh access JWT and
// ROTATES the cookie on every call (old refresh token revoked).
//
// Three touchpoints keep a session alive without interrupting the
// user:
//   1. Maintenance timer — refresh once the access token is older
//      than ~9 min; checked every 60s and whenever the tab becomes
//      visible again (background tabs throttle timers, so a machine
//      that slept through the interval catches up on return).
//   2. A 401 from any authenticated call triggers one refresh and
//      one retry of the original request.
//   3. If the refresh itself fails (cookie missing/expired/revoked),
//      the user is bounced to this app's signin page.
//
// Failure of a PROACTIVE (timer) refresh is deliberately silent: a
// session created before this build has no refresh cookie at all,
// yet its access token may still be valid — killing it early would
// sign the user out for nothing. The 401 path handles those.
// ============================================================

const REFRESH_ENDPOINT = "/api/auth/refresh";
const REFRESH_AFTER_MS = 9 * 60 * 1000; // refresh tokens older than ~9 min

let refreshInFlight = null;
let maintenanceStarted = false;

function getTokenIssuedAt() {
  try {
    return Number(localStorage.getItem(ISSUED_AT_KEY) || 0) || 0;
  } catch (_) {
    return 0;
  }
}

async function doRefresh() {
  let res;
  try {
    res = await fetch(`${API_BASE}${REFRESH_ENDPOINT}`, {
      method: "POST",
      credentials: "include", // send the HTTP-only refresh cookie
      headers: { "Content-Type": "application/json" },
    });
  } catch (_) {
    return null; // network error: keep the current token
  }

  if (!res.ok) return null; // 401: cookie missing, expired or revoked

  let data = {};
  try { data = await res.json(); } catch (_) {}
  if (!data.token) return null;

  // Swap in the fresh access token. COMPANY_KEY is intentionally left
  // alone: /api/auth/refresh re-derives the company from the user's
  // PRIMARY membership, while this SPA keeps operating on the company
  // it signed in to — company ids travel in every request URL and the
  // backend authorises on those, so the signed-in context must win.
  localStorage.setItem(TOKEN_KEY, data.token);
  localStorage.setItem(ISSUED_AT_KEY, String(Date.now()));
  return data;
}

/**
 * Exchange the refresh cookie for a fresh access JWT.
 * Single-flight: concurrent callers share one request — important
 * because the backend rotates the cookie, so two parallel refreshes
 * (e.g. several requests 401-ing at once) would invalidate each other.
 */
export function refreshSession() {
  if (!getToken()) return Promise.resolve(null);
  if (!refreshInFlight) {
    refreshInFlight = doRefresh().finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

function redirectToSignin() {
  // Store intended destination before redirecting
  const lastPath = getLastPath();
  try {
    localStorage.setItem("ops:intended_destination", lastPath);
  } catch (_) {}

  // Redirect to THIS app's signin page. In production the SPA is served
  // under "/ops" (https://finsage.finspheresolutions.com/ops/...), so the
  // signin route is "/ops/signin"; in dev (basename "/") it is "/signin".
  const p = window.location.pathname;
  const base = (p === "/ops" || p.indexOf("/ops/") === 0) ? "/ops"
             : (p === "/app" || p.indexOf("/app/") === 0) ? "/app"
             : "";
  window.location.replace(`${base}/signin?next=${encodeURIComponent(lastPath)}`);
}

function maintainSession() {
  if (!getToken()) return;
  const issuedAt = getTokenIssuedAt();
  // Sessions signed in before this build have no issued-at stamp (and no
  // refresh cookie) — leave them to the 401 path instead of churn.
  if (!issuedAt) return;
  if (Date.now() - issuedAt < REFRESH_AFTER_MS) return;
  refreshSession().catch(() => {}); // silent: see block comment above
}

export function startSessionMaintenance() {
  if (maintenanceStarted) return;
  maintenanceStarted = true;

  setInterval(maintainSession, 60 * 1000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") maintainSession();
  });
  // One pass shortly after load, covering a tab reopened after sleep.
  setTimeout(maintainSession, 1500);
}

// Auto-start: this module is imported by the app entry, so maintenance
// runs for every mount. It no-ops while signed out (no token).
startSessionMaintenance();

// ============================================================
// CORE HTTP CLIENT
// ============================================================

async function request(path, { method = "GET", body, auth = true, skipPathStore = false, _retried = false } = {}) {
  // Store last path before making request (for token expiration redirect)
  if (!skipPathStore) {
    storeLastPath();
  }

  const headers = { "Content-Type": "application/json" };
  const token = getToken();

  if (auth && token) headers.Authorization = `Bearer ${token}`;

  let res = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "include", // needed cross-origin so the refresh cookie flows
  });

  let data = {};
  try { data = await res.json(); } catch { }

  // Handle 401 Unauthorized - the access token may simply have expired.
  if (res.status === 401 && auth) {
    // A retry that 401s again means the session is truly unrecoverable.
    if (_retried) {
      redirectToSignin();
      return Promise.reject(new Error("SESSION_EXPIRED"));
    }

    const tokenAtStart = token;
    let refreshed = null;
    try {
      refreshed = await refreshSession();
    } catch (_) {
      refreshed = null;
    }

    // Refresh succeeded here, OR another tab refreshed for us while this
    // request was in flight (token in localStorage changed — the backend
    // rotates the refresh cookie, so a parallel refresh from a second tab
    // can make ours come back 401).
    if (refreshed || (getToken() && getToken() !== tokenAtStart)) {
      return request(path, { method, body, auth, skipPathStore: true, _retried: true });
    }

    // No valid session could be recovered -> bounce to signin.
    redirectToSignin();
    return Promise.reject(new Error("SESSION_EXPIRED"));
  }

  // Public endpoints (signin, invite-info, ...): a 401 is a normal
  // application outcome ("Invalid credentials", unknown invite token, ...).
  // Surface it to the caller instead of redirecting the whole page —
  // the old behaviour reloaded the signin page on a wrong password,
  // swallowing the error message.
  if (!res.ok) {
    const err = new Error(data.error || data.message || `Request failed (${res.status})`);
    err.status = res.status;
    err.data = data;
    throw err;
  }

  return data;
}

// Multipart upload with Bearer auth (no 401-refresh loop — files are
// re-attached by the user if the session expired mid-upload).
async function uploadForm(path, files) {
  const token = getToken();

  const form = new FormData();
  for (const file of files || []) {
    form.append("files", file, file.name);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: form,
    credentials: "include",
  });

  let data = {};
  try { data = await res.json(); } catch { }

  if (!res.ok) {
    const err = new Error(
      data.error || data.message || `Upload failed (${res.status})`
    );
    err.status = res.status;
    err.data = data;
    throw err;
  }

  return data;
}

async function download(url, fileName) {  const token = getToken();

  const res = await fetch(url, {
    method: "GET",
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });

  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      message = data.error || data.message || message;
    } catch { }
    throw new Error(message);
  }

  const blob = await res.blob();
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = fileName || "document";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(href);
}

// ============================================================
// COMPANY API
// ============================================================

export const companyApi = {
  get: (companyId) => request(`/api/companies/${encodeURIComponent(companyId)}`),
  branding: (companyId) => request(`/api/companies/${encodeURIComponent(companyId)}/branding`),
};

// ============================================================
// AUTHENTICATION API
// ============================================================

export const authApi = {
  signin: (email, password) =>
    request("/api/auth/signin", {
      method: "POST",
      auth: false,
      body: { email, password, product: "FinSage Nexus" },
    }),

  // Only needed when the backend answers a Nexus signin with
  // { otp_required: true, challenge_id } — i.e. the user ticked
  // "Require a sign-in verification code (OTP)" in Settings > My
  // account > Security. Same endpoint the accounting signin page uses.
  verifySigninOtp: (challengeId, code, deviceId) =>
    request("/api/auth/signin/verify-otp", {
      method: "POST",
      auth: false,
      body: {
        challenge_id: challengeId,
        code,
        device_id: deviceId || undefined,
      },
    }),

  acceptInvite: (payload) =>
    request("/api/auth/accept-invite", {
      method: "POST",
      auth: false,
      body: payload,
    }),

  // Complete a temporary-password first sign-in: verifies the email
  // code AND sets the user's own password in one call. The response
  // is a finalized session (token + user), same shape as signin.
  forceChangePassword: (payload) =>
    request("/api/auth/signin/force-change-password", {
      method: "POST",
      auth: false,
      body: payload,
    }),

  // Look up an invitation by its email-link token (public endpoint;
  // same data the standalone accept-invite.html page uses).
  inviteInfo: (token) =>
    request(
      `/api/auth/invite-info?token=${encodeURIComponent(token || "")}`,
      { auth: false, skipPathStore: true }
    ),
};

// ============================================================
// OPERATIONS API BASE
// ============================================================

const base = (companyId) => `/api/companies/${encodeURIComponent(companyId)}/ops`;

export const opsApi = {

  // ============================================================
  // SESSION & SETUP
  // ============================================================

  session: (companyId) => request(`${base(companyId)}/session`),

  // Overview (dashboard) aggregates: pending approvals, completed this
  // month, committed spend and the user's "my work" queue.
  overview: (companyId) => request(`${base(companyId)}/overview`),

  setup: (companyId) => request(`${base(companyId)}/setup`),

  // ============================================================
  // MY SECURITY — per-user, DEFAULT OFF
  // Toggles live in Settings > My account > Security. FinSage
  // Accounting keeps its own flags; these are Nexus-only.
  // ============================================================

  securityPreferences: (companyId) =>
    request(`${base(companyId)}/security/preferences`),

  updateSecurityPreferences: (companyId, payload) =>
    request(`${base(companyId)}/security/preferences`, {
      method: "PUT",
      body: payload,
    }),

  // Email a 6-digit Nexus verification code.
  // purpose: "signin" | "session_unlock"
  requestSecurityOtp: (companyId, purpose = "signin") =>
    request(`${base(companyId)}/security/otp/request`, {
      method: "POST",
      body: { purpose },
    }),

  verifySecurityOtp: (companyId, challengeId, code) =>
    request(`${base(companyId)}/security/otp/verify`, {
      method: "POST",
      body: { challenge_id: challengeId, code },
    }),

  // ============================================================
  // SETTINGS
  // ============================================================

  settings: (companyId, payload) =>
    request(`${base(companyId)}/settings`, { method: "PATCH", body: payload }),

  // ============================================================
  // GOVERNANCE
  // ============================================================

  governance: (companyId) => request(`${base(companyId)}/governance`),

  saveGovernance: (companyId, payload) =>
    request(`${base(companyId)}/governance`, { method: "PUT", body: payload }),

  // ============================================================
  // ORGANISATION: DEPARTMENTS
  // ============================================================

  createDepartment: (companyId, payload) =>
    request(`${base(companyId)}/departments`, { method: "POST", body: payload }),

  updateDepartment: (companyId, id, payload) =>
    request(`${base(companyId)}/departments/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: payload,
    }),

  // ============================================================
  // ORGANISATION: POSITIONS
  // ============================================================

  createPosition: (companyId, payload) =>
    request(`${base(companyId)}/positions`, { method: "POST", body: payload }),

  updatePosition: (companyId, positionId, payload) =>
    request(`${base(companyId)}/positions/${encodeURIComponent(positionId)}`, {
      method: "PATCH",
      body: payload,
    }),

  // ============================================================
  // USERS & ACCESS
  // ============================================================

  updateUserAccess: (companyId, userId, payload) =>
    request(`${base(companyId)}/users/${encodeURIComponent(userId)}/access`, {
      method: "PATCH",
      body: payload,
    }),

  // ── Batch employee onboarding (FinSage Accounting → Nexus) ──────
  // Payroll employees who cannot sign in to Nexus yet, with their
  // onboarding state (no_account / linked / member).
  onboardingPreview: (companyId) =>
    request(`${base(companyId)}/employees/onboarding-preview`),

  // Grant Nexus access to a batch of payroll employees. access_mode:
  // "self_service" (minimal HR self-service + attendance) or
  // "position" (department/position/branch/manager + ops roles).
  onboardBatch: (companyId, payload) =>
    request(`${base(companyId)}/employees/onboard-batch`, {
      method: "POST",
      body: payload,
    }),

  inviteUser: (payload) =>
    request("/api/invites", { method: "POST", body: payload }),

  // ============================================================
  // REQUEST TYPES
  // ============================================================

  requestTypes: (companyId) =>
    request(`${base(companyId)}/request-types`),

  // ============================================================
  // REQUESTS
  // ============================================================

  requests: (companyId, { status } = {}) => {
    const qs = new URLSearchParams();
    if (status) qs.set("status", status);
    return request(`${base(companyId)}/requests${qs.toString() ? `?${qs}` : ""}`);
  },

  request: (companyId, requestId) =>
    request(`${base(companyId)}/requests/${encodeURIComponent(requestId)}`),

  createRequest: (companyId, payload) =>
    request(`${base(companyId)}/requests`, { method: "POST", body: payload }),

  updateRequest: (companyId, requestId, payload) =>
    request(`${base(companyId)}/requests/${encodeURIComponent(requestId)}`, {
      method: "PATCH",
      body: payload,
    }),

  submitRequest: (companyId, requestId) =>
    request(`${base(companyId)}/requests/${encodeURIComponent(requestId)}/submit`, {
      method: "POST",
      body: {},
    }),

  // ============================================================
  // REQUEST DOCUMENTS
  // ============================================================

  requestDocument: (companyId, requestId) =>
    request(`${base(companyId)}/requests/${encodeURIComponent(requestId)}/document`),

  snapshotRequestDocument: (companyId, requestId) =>
    request(
      `${base(companyId)}/requests/${encodeURIComponent(requestId)}/document/snapshot`,
      { method: "POST", body: {} }
    ),

  requestDocumentList: (companyId, requestId) =>
    request(`${base(companyId)}/requests/${encodeURIComponent(requestId)}/documents`),

  exportRequestDocument: (companyId, requestId, format) =>
    request(`${base(companyId)}/requests/${encodeURIComponent(requestId)}/documents/export`, {
      method: "POST",
      body: { format },
    }),

  downloadRequestDocument: (companyId, documentId, fileName) =>
    download(
      `${base(companyId)}/documents/${encodeURIComponent(documentId)}/download`,
      fileName
    ),

  requestAudit: (companyId, requestId) =>
    request(`${base(companyId)}/requests/${encodeURIComponent(requestId)}/audit`),

  requestDocuments: (companyId) =>
    request(`${base(companyId)}/requests`),

  // ============================================================
  // APPROVALS
  // ============================================================

  approvals: (companyId, status = "pending") =>
    request(`${base(companyId)}/approvals?status=${encodeURIComponent(status)}`),

  decideApproval: (companyId, taskId, decision, comment = "") =>
    request(`${base(companyId)}/approvals/${encodeURIComponent(taskId)}/decision`, {
      method: "POST",
      body: { decision, comment },
    }),

  // ============================================================
  // BUDGET CONTROL
  // ============================================================

  budgetCheck: (companyId, requestId) =>
    request(
      `${base(companyId)}/requests/${encodeURIComponent(requestId)}/budget-check`,
      { method: "POST", body: {} }
    ),

  latestBudgetCheck: (companyId, requestId) =>
    request(`${base(companyId)}/requests/${encodeURIComponent(requestId)}/budget-check`),

  budgetRules: (companyId) =>
    request(`${base(companyId)}/budget-rules`),

  createBudgetRule: (companyId, payload) =>
    request(`${base(companyId)}/budget-rules`, { method: "POST", body: payload }),

  // ============================================================
  // FINANCE: ACCOUNTS & METADATA
  // ============================================================

  financeAccounts: (companyId) =>
    request(`${base(companyId)}/finance/accounts`),

  financeMetadata: (companyId) =>
    request(`${base(companyId)}/finance/metadata`),

  financeContext: (companyId) =>
    request(`${base(companyId)}/finance/context`),

  financeOverview: (companyId) =>
    request(`${base(companyId)}/finance/overview`),

  financeMyWork: (companyId) =>
    request(`${base(companyId)}/finance/my-work`),

  // ============================================================
  // FINANCE REVIEW
  // ============================================================

  financeReview: (companyId, requestId, taskId) =>
    request(
      `${base(companyId)}/requests/${encodeURIComponent(requestId)}/finance-review?approval_task_id=${encodeURIComponent(taskId)}`
    ),

  saveFinanceReview: (companyId, requestId, payload) =>
    request(`${base(companyId)}/requests/${encodeURIComponent(requestId)}/finance-review`, {
      method: "PATCH",
      body: payload,
    }),

  // ============================================================
  // COST CENTRES
  // ============================================================

  costCentres: (companyId) =>
    request(`${base(companyId)}/cost-centres`),

  createCostCentre: (companyId, payload) =>
    request(`${base(companyId)}/cost-centres`, { method: "POST", body: payload }),

  // ============================================================
  // PROCUREMENT: DASHBOARD & CASES
  // ============================================================

  procurement: (companyId, { status = "" } = {}) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    const qs = params.toString();
    return request(`${base(companyId)}/procurement${qs ? `?${qs}` : ""}`);
  },

  procurementCase: (companyId, caseId) =>
    request(`${base(companyId)}/procurement/${encodeURIComponent(caseId)}`),

  // ============================================================
  // PROCUREMENT: SETTINGS
  // ============================================================

  procurementSettings: (companyId) =>
    request(`${base(companyId)}/procurement/settings`),

  updateProcurementSettings: (companyId, payload) =>
    request(`${base(companyId)}/procurement/settings`, {
      method: "PATCH",
      body: payload,
    }),

  testProcurementEmail: (companyId, recipient_email) =>
    request(`${base(companyId)}/procurement/settings/test-email`, {
      method: "POST",
      body: { recipient_email },
    }),

  // ============================================================
  // PROCUREMENT: POLICIES
  // ============================================================

  procurementPolicies: (companyId) =>
    request(`${base(companyId)}/procurement/policies`),

  createProcurementPolicy: (companyId, payload) =>
    request(`${base(companyId)}/procurement/policies`, {
      method: "POST",
      body: payload,
    }),

  createProcurementPolicyRule: (companyId, policyId, payload) =>
    request(
      `${base(companyId)}/procurement/policies/${encodeURIComponent(policyId)}/rules`,
      { method: "POST", body: payload }
    ),

  // ============================================================
  // PROCUREMENT: VENDORS
  // ============================================================

  procurementVendors: (companyId, filters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== "" && value !== null && value !== undefined)
        params.set(key, value);
    });
    const qs = params.toString();
    return request(`${base(companyId)}/procurement/vendors${qs ? `?${qs}` : ""}`);
  },

  procurementVendor: (companyId, vendorId) =>
    request(`${base(companyId)}/procurement/vendors/${encodeURIComponent(vendorId)}`),

  updateProcurementVendor: (companyId, vendorId, payload) =>
    request(`${base(companyId)}/procurement/vendors/${encodeURIComponent(vendorId)}`, {
      method: "PATCH",
      body: payload,
    }),

  createProcurementVendorContact: (companyId, vendorId, payload) =>
    request(
      `${base(companyId)}/procurement/vendors/${encodeURIComponent(vendorId)}/contacts`,
      { method: "POST", body: payload }
    ),

  updateProcurementVendorContact: (companyId, vendorId, contactId, payload) =>
    request(
      `${base(companyId)}/procurement/vendors/${encodeURIComponent(vendorId)}/contacts/${encodeURIComponent(contactId)}`,
      { method: "PATCH", body: payload }
    ),

  // ============================================================
  // SOURCING EVENTS (RFQ)
  // ============================================================

  createSourcingEvent: (companyId, caseId, payload) =>
    request(`${base(companyId)}/procurement/${encodeURIComponent(caseId)}/sourcing`, {
      method: "POST",
      body: payload,
    }),

  sourcingEvent: (companyId, eventId) =>
    request(`${base(companyId)}/sourcing/${encodeURIComponent(eventId)}`),

  updateSourcingEvent: (companyId, eventId, payload) =>
    request(`${base(companyId)}/sourcing/${encodeURIComponent(eventId)}`, {
      method: "PATCH",
      body: payload,
    }),

  updateSourcingItem: (companyId, eventId, itemId, payload) =>
    request(
      `${base(companyId)}/sourcing/${encodeURIComponent(eventId)}/items/${encodeURIComponent(itemId)}`,
      { method: "PATCH", body: payload }
    ),

  eligibleSourcingVendors: (companyId, eventId) =>
    request(`${base(companyId)}/sourcing/${encodeURIComponent(eventId)}/eligible-vendors`),

  addSourcingVendor: (companyId, eventId, vendorId) =>
    request(
      `${base(companyId)}/sourcing/${encodeURIComponent(eventId)}/vendors/${encodeURIComponent(vendorId)}`,
      { method: "POST", body: {} }
    ),

  removeSourcingVendor: (companyId, eventId, vendorId) =>
    request(
      `${base(companyId)}/sourcing/${encodeURIComponent(eventId)}/vendors/${encodeURIComponent(vendorId)}`,
      { method: "DELETE" }
    ),

  issueSourcingRfq: (companyId, eventId) =>
    request(`${base(companyId)}/sourcing/${encodeURIComponent(eventId)}/issue`, {
      method: "POST",
      body: {},
    }),

  // ============================================================
  // QUOTE EVALUATION
  // ============================================================

  quoteComparison: (companyId, eventId) =>
    request(`/api/companies/${companyId}/sourcing-events/${eventId}/comparison`),

  startEvaluation: (companyId, eventId) =>
    request(`/api/companies/${companyId}/sourcing-events/${eventId}/evaluation/start`, {
      method: "POST",
      body: {},
    }),

  calculateEvaluation: (companyId, eventId) =>
    request(`/api/companies/${companyId}/sourcing-events/${eventId}/evaluation/calculate`, {
      method: "POST",
      body: {},
    }),

  saveEvaluationScore: (companyId, eventId, payload) =>
    request(`/api/companies/${companyId}/sourcing-events/${eventId}/evaluation/scores`, {
      method: "PUT",
      body: payload,
    }),

  declareEvaluationConflict: (companyId, eventId, payload) =>
    request(`/api/companies/${companyId}/sourcing-events/${eventId}/evaluation/declaration`, {
      method: "POST",
      body: payload,
    }),

  recommendVendor: (companyId, eventId, payload) =>
    request(`/api/companies/${companyId}/sourcing-events/${eventId}/recommend`, {
      method: "POST",
      body: payload,
    }),

  // ============================================================
  // AWARDS
  // ============================================================

  createAward: (companyId, eventId, payload = {}) =>
    request(`${base(companyId)}/sourcing-events/${encodeURIComponent(eventId)}/award`, {
      method: "POST",
      body: payload,
    }),

  award: (companyId, awardId) =>
    request(`${base(companyId)}/awards/${encodeURIComponent(awardId)}`),

  submitAward: (companyId, awardId, payload = {}) =>
    request(`${base(companyId)}/awards/${encodeURIComponent(awardId)}/submit`, {
      method: "POST",
      body: payload,
    }),

  awardApprovals: (companyId) =>
    request(`${base(companyId)}/award-approvals`),

  decideAward: (companyId, taskId, decision, comment = "") =>
    request(`${base(companyId)}/award-approvals/${encodeURIComponent(taskId)}/decision`, {
      method: "POST",
      body: { decision, comment },
    }),

  // ============================================================
  // PURCHASE ORDERS
  // ============================================================

  createPurchaseOrder: (companyId, awardId) =>
    request(`${base(companyId)}/awards/${encodeURIComponent(awardId)}/purchase-order`, {
      method: "POST",
      body: {},
    }),

  purchaseOrder: (companyId, poId) =>
    request(`${base(companyId)}/purchase-orders/${encodeURIComponent(poId)}`),

  updatePurchaseOrder: (companyId, poId, payload) =>
    request(`${base(companyId)}/purchase-orders/${encodeURIComponent(poId)}`, {
      method: "PATCH",
      body: payload,
    }),

  issuePurchaseOrder: (companyId, poId) =>
    request(`${base(companyId)}/purchase-orders/${encodeURIComponent(poId)}/issue`, {
      method: "POST",
      body: {},
    }),

  sendPurchaseOrder: (companyId, poId) =>
    request(`${base(companyId)}/purchase-orders/${encodeURIComponent(poId)}/send`, {
      method: "POST",
      body: {},
    }),

  cancelPurchaseOrder: (companyId, poId, reason) =>
    request(`${base(companyId)}/purchase-orders/${encodeURIComponent(poId)}/cancel`, {
      method: "POST",
      body: { reason },
    }),

  // ============================================================
  // RECEIPTS / GOODS RECEIVED
  // ============================================================

  createReceipt: (companyId, poId) =>
    request(`${base(companyId)}/purchase-orders/${encodeURIComponent(poId)}/receipts`, {
      method: "POST",
      body: {},
    }),

  receipt: (companyId, receiptId) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}`),

  updateReceipt: (companyId, receiptId, payload) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}`, {
      method: "PATCH",
      body: payload,
    }),

  saveServiceConfirmation: (companyId, receiptId, payload) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/service-confirmation`, {
      method: "PUT",
      body: payload,
    }),

  saveAssetReceipt: (companyId, receiptId, poLineId, payload) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/asset-lines/${encodeURIComponent(poLineId)}`,
      { method: "PUT", body: payload }
    ),

  saveLeaseReceipt: (companyId, receiptId, payload) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/lease`, {
      method: "PUT",
      body: payload,
    }),

  submitReceipt: (companyId, receiptId) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/submit`, {
      method: "POST",
      body: {},
    }),

  verifyReceipt: (companyId, receiptId, comment = "") =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/verify`, {
      method: "POST",
      body: { comment },
    }),

  rejectReceipt: (companyId, receiptId, reason) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/reject`, {
      method: "POST",
      body: { reason },
    }),

  // ============================================================
  // RECEIPTS: RETURNS PROCESSING (Phase 5 Completion)
  // ============================================================

  createReturn: (companyId, receiptId, payload) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/returns`, {
      method: "POST",
      body: payload,
    }),

  returns: (companyId, receiptId) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/returns`),

  returnDetail: (companyId, receiptId, returnId) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/returns/${encodeURIComponent(returnId)}`
    ),

  submitReturn: (companyId, receiptId, returnId, payload) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/returns/${encodeURIComponent(returnId)}/submit`,
      { method: "POST", body: payload }
    ),

  approveReturn: (companyId, receiptId, returnId, payload = {}) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/returns/${encodeURIComponent(returnId)}/approve`,
      { method: "POST", body: payload }
    ),

  processReturn: (companyId, receiptId, returnId, payload) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/returns/${encodeURIComponent(returnId)}/process`,
      { method: "POST", body: payload }
    ),

  // ============================================================
  // RECEIPTS: PARTIAL RECEIPT SUPPORT (Phase 5 Completion)
  // ============================================================

  receiptLines: (companyId, receiptId) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/lines`),

  updateReceiptLine: (companyId, receiptId, lineId, payload) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/lines/${encodeURIComponent(lineId)}`,
      { method: "PATCH", body: payload }
    ),

  addReceiptLine: (companyId, receiptId, payload) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/lines`, {
      method: "POST",
      body: payload,
    }),

  removeReceiptLine: (companyId, receiptId, lineId, reason) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/lines/${encodeURIComponent(lineId)}`,
      { method: "DELETE", body: { reason } }
    ),

  completePartialReceipt: (companyId, receiptId) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/complete-partial`, {
      method: "POST",
      body: {},
    }),

  // ============================================================
  // PROCUREMENT: CONTRACTS LINKAGE (Phase 5 Completion)
  // ============================================================

  procurementContracts: (companyId, { status = "" } = {}) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    const qs = params.toString();
    return request(`${base(companyId)}/procurement/contracts${qs ? `?${qs}` : ""}`);
  },

  procurementContract: (companyId, contractId) =>
    request(`${base(companyId)}/procurement/contracts/${encodeURIComponent(contractId)}`),

  createProcurementContract: (companyId, payload) =>
    request(`${base(companyId)}/procurement/contracts`, {
      method: "POST",
      body: payload,
    }),

  updateProcurementContract: (companyId, contractId, payload) =>
    request(`${base(companyId)}/procurement/contracts/${encodeURIComponent(contractId)}`, {
      method: "PATCH",
      body: payload,
    }),

  linkContractToAward: (companyId, awardId, contractId) =>
    request(`${base(companyId)}/awards/${encodeURIComponent(awardId)}/contract`, {
      method: "POST",
      body: { contract_id: contractId },
    }),

  unlinkContractFromAward: (companyId, awardId) =>
    request(`${base(companyId)}/awards/${encodeURIComponent(awardId)}/contract`, {
      method: "DELETE",
    }),

  activateContract: (companyId, contractId, payload = {}) =>
    request(`${base(companyId)}/procurement/contracts/${encodeURIComponent(contractId)}/activate`, {
      method: "POST",
      body: payload,
    }),

  renewContract: (companyId, contractId, payload) =>
    request(`${base(companyId)}/procurement/contracts/${encodeURIComponent(contractId)}/renew`, {
      method: "POST",
      body: payload,
    }),

  terminateContract: (companyId, contractId, payload) =>
    request(`${base(companyId)}/procurement/contracts/${encodeURIComponent(contractId)}/terminate`, {
      method: "POST",
      body: payload,
    }),

  contractAmendments: (companyId, contractId) =>
    request(`${base(companyId)}/procurement/contracts/${encodeURIComponent(contractId)}/amendments`),

  createContractAmendment: (companyId, contractId, payload) =>
    request(
      `${base(companyId)}/procurement/contracts/${encodeURIComponent(contractId)}/amendments`,
      { method: "POST", body: payload }
    ),

  // ============================================================
  // PROCUREMENT: ANALYTICS & REPORTING (Phase 5 Completion)
  // ============================================================

  procurementDashboard: (companyId, { period = "current", type = "" } = {}) => {
    const params = new URLSearchParams();
    if (period) params.set("period", period);
    if (type) params.set("type", type);
    const qs = params.toString();
    return request(`${base(companyId)}/procurement/dashboard${qs ? `?${qs}` : ""}`);
  },

  procurementSpendByVendor: (companyId, { from_date, to_date, category } = {}) => {
    const params = new URLSearchParams();
    if (from_date) params.set("from_date", from_date);
    if (to_date) params.set("to_date", to_date);
    if (category) params.set("category", category);
    const qs = params.toString();
    return request(`${base(companyId)}/procurement/analytics/spend-by-vendor${qs ? `?${qs}` : ""}`);
  },

  procurementSpendByCategory: (companyId, { from_date, to_date } = {}) => {
    const params = new URLSearchParams();
    if (from_date) params.set("from_date", from_date);
    if (to_date) params.set("to_date", to_date);
    const qs = params.toString();
    return request(`${base(companyId)}/procurement/analytics/spend-by-category${qs ? `?${qs}` : ""}`);
  },

  vendorPerformance: (companyId, vendorId, { period = "12m" } = {}) =>
    request(
      `${base(companyId)}/procurement/vendors/${encodeURIComponent(vendorId)}/performance?period=${encodeURIComponent(period)}`
    ),

  vendorScorecard: (companyId, vendorId) =>
    request(`${base(companyId)}/procurement/vendors/${encodeURIComponent(vendorId)}/scorecard`),

  updateVendorScorecard: (companyId, vendorId, payload) =>
    request(`${base(companyId)}/procurement/vendors/${encodeURIComponent(vendorId)}/scorecard`, {
      method: "PATCH",
      body: payload,
    }),

  procurementCycleTime: (companyId, { from_date, to_date } = {}) => {
    const params = new URLSearchParams();
    if (from_date) params.set("from_date", from_date);
    if (to_date) params.set("to_date", to_date);
    const qs = params.toString();
    return request(`${base(companyId)}/procurement/analytics/cycle-time${qs ? `?${qs}` : ""}`);
  },

  savingsAnalysis: (companyId, { from_date, to_date } = {}) => {
    const params = new URLSearchParams();
    if (from_date) params.set("from_date", from_date);
    if (to_date) params.set("to_date", to_date);
    const qs = params.toString();
    return request(`${base(companyId)}/procurement/analytics/savings${qs ? `?${qs}` : ""}`);
  },

  complianceReport: (companyId, { from_date, to_date, status } = {}) => {
    const params = new URLSearchParams();
    if (from_date) params.set("from_date", from_date);
    if (to_date) params.set("to_date", to_date);
    if (status) params.set("status", status);
    const qs = params.toString();
    return request(`${base(companyId)}/procurement/reports/compliance${qs ? `?${qs}` : ""}`);
  },

  exportProcurementReport: (companyId, reportType, { format = "pdf", ...filters } = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== "" && value !== null && value !== undefined)
        params.set(key, value);
    });
    params.set("format", format);
    const qs = params.toString();
    return download(
      `${API_BASE}${base(companyId)}/procurement/reports/${reportType}/export?${qs}`,
      `procurement-${reportType}-${Date.now()}.${format}`
    );
  },

  // ============================================================
  // ACCOUNTS PAYABLE: VENDOR INVOICES
  // ============================================================

  apInvoices: (companyId, status = "") =>
    request(
      `${base(companyId)}/accounts-payable/invoices${status ? `?status=${encodeURIComponent(status)}` : ""}`
    ),

  createVendorInvoice: (companyId, poId, payload) =>
    request(`${base(companyId)}/purchase-orders/${encodeURIComponent(poId)}/invoices`, {
      method: "POST",
      body: payload,
    }),

  vendorInvoice: (companyId, invoiceId) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}`),

  submitVendorInvoice: (companyId, invoiceId) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/submit`, {
      method: "POST",
      body: {},
    }),

  matchVendorInvoice: (companyId, invoiceId) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/match`, {
      method: "POST",
      body: {},
    }),

  reviewVendorInvoice: (companyId, invoiceId, payload) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/review`, {
      method: "PATCH",
      body: payload,
    }),

  resolveInvoiceException: (companyId, exceptionId, comment, waive = false) =>
    request(`${base(companyId)}/invoice-exceptions/${encodeURIComponent(exceptionId)}/resolve`, {
      method: "POST",
      body: { comment, waive },
    }),

  acceptVendorInvoice: (companyId, invoiceId) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/accept`, {
      method: "POST",
      body: {},
    }),

  rejectVendorInvoice: (companyId, invoiceId, reason) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/reject`, {
      method: "POST",
      body: { reason },
    }),

  // ============================================================
  // ACCOUNTS PAYABLE: INVOICE CODING & HANDOFF
  // ============================================================

  saveInvoiceCoding: (companyId, invoiceId, lines) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/coding`, {
      method: "PUT",
      body: { lines },
    }),

  accountingHandoffPreview: (companyId, invoiceId) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/accounting-handoff`),

  handoffInvoiceToAccounting: (companyId, invoiceId) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/accounting-handoff`, {
      method: "POST",
    }),

  invoiceAccountingStatus: (companyId, invoiceId) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/accounting-status`),

  paymentEligibility: (companyId, invoiceId) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/payment-eligibility`),

  // ============================================================
  // ACCOUNTS PAYABLE: PAYMENT VOUCHERS
  // ============================================================

  createPaymentVoucher: (companyId, invoiceId, payload) =>
    request(`${base(companyId)}/invoices/${encodeURIComponent(invoiceId)}/payment-vouchers`, {
      method: "POST",
      body: payload,
    }),

  paymentVouchers: (companyId, { status = "", q = "" } = {}) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (q) params.set("q", q);
    const qs = params.toString();
    return request(
      `${base(companyId)}/finance/payables/payment-vouchers${qs ? `?${qs}` : ""}`
    );
  },

  paymentVoucher: (companyId, voucherId) =>
    request(`${base(companyId)}/payment-vouchers/${encodeURIComponent(voucherId)}`),

  approvePaymentVoucher: (companyId, voucherId) =>
    request(`${base(companyId)}/payment-vouchers/${encodeURIComponent(voucherId)}/approve`, {
      method: "POST",
      body: {},
    }),

  releasePaymentVoucher: (companyId, voucherId, payload = {}) =>
    request(`${base(companyId)}/payment-vouchers/${encodeURIComponent(voucherId)}/release`, {
      method: "POST",
      body: payload,
    }),

  cancelPaymentVoucher: (companyId, voucherId, payload = {}) =>
    request(`${base(companyId)}/payment-vouchers/${encodeURIComponent(voucherId)}/cancel`, {
      method: "POST",
      body: payload,
    }),

  // ============================================================
  // FINANCE DASHBOARDS & QUEUES
  // ============================================================

  payablesSummary: (companyId) =>
    request(`${base(companyId)}/finance/payables/summary`),

  payablesQueue: (companyId, queue) =>
    request(`${base(companyId)}/finance/payables/${encodeURIComponent(queue)}`),

  inventoryDashboard: (companyId, warehouseId) => {
    const params = warehouseId ? `?warehouse_id=${warehouseId}` : '';
    return request(`${base(companyId)}/inventory/dashboard${params}`);
  },

  inventorySummary: (companyId) =>
    request(`${base(companyId)}/inventory/dashboard`),

  // ============================================================
  // WAREHOUSE MANAGEMENT
  // ============================================================

  warehouses: (companyId, includeInactive = false) =>
    request(`${base(companyId)}/warehouses${includeInactive ? '?include_inactive=true' : ''}`),

  warehouse: (companyId, warehouseId) =>
    request(`${base(companyId)}/warehouses/${encodeURIComponent(warehouseId)}`),

  createWarehouse: (companyId, payload) =>
    request(`${base(companyId)}/warehouses`, {
      method: 'POST',
      body: payload,
    }),

  updateWarehouse: (companyId, warehouseId, payload) =>
    request(`${base(companyId)}/warehouses/${encodeURIComponent(warehouseId)}`, {
      method: 'PUT',
      body: payload,
    }),

  // ============================================================
  // ZONES
  // ============================================================

  zones: (companyId, warehouseId) =>
    request(`${base(companyId)}/warehouses/${encodeURIComponent(warehouseId)}/zones`),

  createZone: (companyId, warehouseId, payload) =>
    request(`${base(companyId)}/warehouses/${encodeURIComponent(warehouseId)}/zones`, {
      method: 'POST',
      body: payload,
    }),

  updateZone: (companyId, zoneId, payload) =>
    request(`${base(companyId)}/zones/${encodeURIComponent(zoneId)}`, {
      method: 'PUT',
      body: payload,
    }),

  // ============================================================
  // LOCATIONS / BINS
  // ============================================================

  locations: (companyId, filters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== '' && value !== null && value !== undefined)
        params.set(key, value);
    });
    const qs = params.toString();
    return request(`${base(companyId)}/locations${qs ? `?${qs}` : ''}`);
  },

  location: (companyId, locationId) =>
    request(`${base(companyId)}/locations/${encodeURIComponent(locationId)}`),

  locationByBarcode: (companyId, barcode) =>
    request(`${base(companyId)}/locations/by-barcode/${encodeURIComponent(barcode)}`),

  createLocation: (companyId, payload) =>
    request(`${base(companyId)}/locations`, {
      method: 'POST',
      body: payload,
    }),

  updateLocation: (companyId, locationId, payload) =>
    request(`${base(companyId)}/locations/${encodeURIComponent(locationId)}`, {
      method: 'PUT',
      body: payload,
    }),

  bulkCreateLocations: (companyId, payload) =>
    request(`${base(companyId)}/locations/bulk-create`, {
      method: 'POST',
      body: payload,
    }),

  // ============================================================
  // INVENTORY ITEMS MASTER
  // ============================================================

  inventoryItems: (companyId, filters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== '' && value !== null && value !== undefined)
        params.set(key, value);
    });
    const qs = params.toString();
    return request(`${base(companyId)}/inventory/items${qs ? `?${qs}` : ''}`);
  },

  inventoryItem: (companyId, itemId) =>
    request(`${base(companyId)}/inventory/items/${encodeURIComponent(itemId)}`),

  createInventoryItem: (companyId, payload) =>
    request(`${base(companyId)}/inventory/items`, {
      method: 'POST',
      body: payload,
    }),

  updateInventoryItem: (companyId, itemId, payload) =>
    request(`${base(companyId)}/inventory/items/${encodeURIComponent(itemId)}`, {
      method: 'PATCH',
      body: payload,
    }),

  // ============================================================
  // INVENTORY BALANCES & VALUATION
  // ============================================================

  inventoryBalances: (companyId, filters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== '' && value !== null && value !== undefined)
        params.set(key, value);
    });
    const qs = params.toString();
    return request(`${base(companyId)}/inventory/on-hand${qs ? `?${qs}` : ''}`);
  },

  inventoryValueReport: (companyId, { warehouseId, category } = {}) => {
    const params = new URLSearchParams();
    if (warehouseId) params.set('warehouse_id', warehouseId);
    if (category) params.set('category', category);
    const qs = params.toString();
    return request(`${base(companyId)}/inventory/valuation${qs ? `?${qs}` : ''}`);
  },

  // ============================================================
  // INVENTORY TRANSACTIONS (MOVEMENT JOURNAL)
  // ============================================================

  inventoryTransactions: (companyId, filters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== '' && value !== null && value !== undefined)
        params.set(key, value);
    });
    const qs = params.toString();
    return request(`${base(companyId)}/inventory/transactions${qs ? `?${qs}` : ''}`);
  },

  inventoryTransaction: (companyId, txnId) =>
    request(`${base(companyId)}/inventory/transactions/${encodeURIComponent(txnId)}`),

  createAdjustment: (companyId, payload) =>
    request(`${base(companyId)}/inventory/transactions`, {
      method: 'POST',
      body: payload,
    }),

  postTransaction: (companyId, txnId) =>
    request(`${base(companyId)}/inventory/transactions/${encodeURIComponent(txnId)}/post`, {
      method: 'POST',
      body: {},
    }),

  reverseTransaction: (companyId, txnId, reason = '') =>
    request(`${base(companyId)}/inventory/transactions/${encodeURIComponent(txnId)}/reverse`, {
      method: 'POST',
      body: { reason },
    }),

  // ============================================================
  // RECEIPT TO INVENTORY HANDOFF
  // ============================================================

  postReceiptToInventory: (companyId, receiptId, payload = {}) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/handoff-to-inventory`,
      { method: 'POST', body: payload }
    ),

  receiptPostingQueue: (companyId, status) => {
    const params = status ? `?status=${status}` : '';
    return request(`${base(companyId)}/receipts/posting-queue${params}`);
  },

  receiptPostingStatus: (companyId, receiptId) =>
    request(`${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/posting-status`),

  // ============================================================
  // STOCKTAKE / CYCLE COUNTING
  // ============================================================

  stocktakeSessions: (companyId, filters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== '' && value !== null && value !== undefined)
        params.set(key, value);
    });
    const qs = params.toString();
    return request(`${base(companyId)}/stocktakes${qs ? `?${qs}` : ''}`);
  },

  createStocktakeSession: (companyId, payload) =>
    request(`${base(companyId)}/stocktakes`, {
      method: 'POST',
      body: payload,
    }),

  stocktakeSession: (companyId, sessionId) =>
    request(`${base(companyId)}/stocktakes/${encodeURIComponent(sessionId)}`),

  startStocktake: (companyId, sessionId) =>
    request(`${base(companyId)}/stocktakes/${encodeURIComponent(sessionId)}/start`, {
      method: 'POST',
      body: {},
    }),

  saveStockCount: (companyId, sessionId, lineId, countedQty) =>
    request(`${base(companyId)}/stocktakes/${encodeURIComponent(sessionId)}/lines/${encodeURIComponent(lineId)}`, {
      method: 'PUT',
      body: { counted_qty: countedQty },
    }),

  completeStocktake: (companyId, sessionId) =>
    request(`${base(companyId)}/stocktakes/${encodeURIComponent(sessionId)}/complete`, {
      method: 'POST',
      body: {},
    }),

  postStocktakeAdjustments: (companyId, sessionId) =>
    request(`${base(companyId)}/stocktakes/${encodeURIComponent(sessionId)}/post`, {
      method: 'POST',
      body: {},
    }),

  varianceReasons: (companyId) =>
    request(`${base(companyId)}/stocktake/variance-reasons`),

  stocktakeVariances: (companyId, sessionId) =>
    request(
      `${base(companyId)}/stocktakes/${encodeURIComponent(sessionId)}/variances`
    ),
  // ============================================================
  // TRANSFER REQUESTS
  // ============================================================

  transferRequests: (companyId, filters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== '' && value !== null && value !== undefined)
        params.set(key, value);
    });
    const qs = params.toString();
    return request(`${base(companyId)}/transfers${qs ? `?${qs}` : ''}`);
  },

  createTransferRequest: (companyId, payload) =>
    request(`${base(companyId)}/transfers`, {
      method: 'POST',
      body: payload,
    }),

  // ============================================================
  // REORDER ALERTS
  // ============================================================

  inventoryAlerts: (companyId, includeAcknowledged = false) =>
    request(
      `${base(companyId)}/inventory/reorder-alerts${includeAcknowledged ? '?include_acknowledged=true' : ''}`
    ),

  generateAlerts: (companyId, warehouseId) => {
    const params = warehouseId ? `?warehouse_id=${warehouseId}` : '';
    return request(`${base(companyId)}/inventory/alerts/generate${params}`, {
      method: 'POST',
      body: {},
    });
  },

  acknowledgeAlert: (companyId, alertId) =>
    request(`${base(companyId)}/inventory/alerts/${encodeURIComponent(alertId)}/acknowledge`, {
      method: 'POST',
      body: {},
    }),

  // ============================================================
  // SETTINGS & REFERENCE DATA
  // ============================================================

  inventorySettings: (companyId) =>
    request(`${base(companyId)}/inventory/settings`),

  updateInventorySettings: (companyId, payload) =>
    request(`${base(companyId)}/inventory/settings`, {
      method: 'PATCH',
      body: payload,
    }),

  uomList: (companyId) =>
    request(`${base(companyId)}/inventory/uom`),

  inventoryCategories: (companyId) =>
    request(`${base(companyId)}/inventory/categories`),

  // ============================================================
  // PHASE 7: ACCOUNTING HAND-OVER & RBAC
  // ============================================================

  checkAccountingStatus: (companyId) =>
    request(`${base(companyId)}/auth/accounting-status`),

  assetHandoffPayload: (companyId, receiptId, poLineId) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/asset-handoff/${encodeURIComponent(poLineId)}`
    ),

  completeAssetHandoff: (companyId, receiptId, poLineId, payload = {}) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/asset-handoff/${encodeURIComponent(poLineId)}`,
      {
        method: "POST",
        body: payload,
      }
    ),

  leaseHandoffPayload: (companyId, receiptId) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/lease-handoff`
    ),

  completeLeaseHandoff: (companyId, receiptId, payload = {}) =>
    request(
      `${base(companyId)}/receipts/${encodeURIComponent(receiptId)}/lease-handoff`,
      {
        method: "POST",
        body: payload,
      }
    ),

  // ── Stage 2: Inquiry & Quote ─────────────────────────────────

  createInquiry: (companyId, payload) =>
    request(`${base(companyId)}/inquiries`, { method: "POST", body: payload }),

  listInquiries: (companyId, { type, status } = {}) => {
    const params = new URLSearchParams();
    if (type) params.set("type", type);
    if (status) params.set("status", status);
    const qs = params.toString();
    return request(`${base(companyId)}/inquiries${qs ? "?" + qs : ""}`);
  },

  getInquiry: (companyId, inquiryId) =>
    request(`${base(companyId)}/inquiries/${encodeURIComponent(inquiryId)}`),

  requestInquiryQuote: (companyId, inquiryId, payload) =>
    request(
      `${base(companyId)}/inquiries/${encodeURIComponent(inquiryId)}/request-quote`,
      { method: "POST", body: payload }
    ),

  closeInquiry: (companyId, inquiryId, payload) =>
    request(
      `${base(companyId)}/inquiries/${encodeURIComponent(inquiryId)}/close`,
      { method: "POST", body: payload }
    ),

  convertInquiryToProcurement: (companyId, inquiryId, payload = {}) =>
    request(
      `${base(companyId)}/inquiries/${encodeURIComponent(inquiryId)}/convert`,
      { method: "POST", body: payload }
    ),

};

// ============================================================
// HR API  —  /api/companies/{id}/ops/hr/...
//
// NOTE on URL prefix: the HR endpoints live on the dedicated HR
// blueprint (hr_routes.py) mounted on the INTERNAL OPS prefix
// `/api/companies/<int:company_id>/ops/hr`, the same prefix the rest
// of the ops API uses. They are guarded by `require_auth +
// require_ops_access` (internal OPS users), NOT by
// `require_customer_portal_auth` — HR is an internal function, not a
// customer-facing one, so it must not sit under the customer-portal
// namespace.
// ============================================================

const hrBase = (companyId) =>
  `/api/companies/${encodeURIComponent(companyId)}/ops/hr`;

export const hrApi = {
  // ── Employee directory ───────────────────────────────────────────
  listEmployees: (companyId, { q, department_id, status, limit } = {}) => {
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (department_id) params.set("department_id", department_id);
    if (status) params.set("status", status);
    if (limit) params.set("limit", limit);
    const qs = params.toString();
    return request(`${hrBase(companyId)}/employees${qs ? "?" + qs : ""}`);
  },

  getEmployee: (companyId, employeeId) =>
    request(`${hrBase(companyId)}/employees/${encodeURIComponent(employeeId)}`),

  // ── Self-service ─────────────────────────────────────────────────
  selfService: (companyId) =>
    request(`${hrBase(companyId)}/self-service`),

  // ── Self-service: leave requester (employee side) ────────────────
  // The org-wide leave flow stays with the internal HR Office on
  // /hr/leave; these endpoints power the "Request leave" page inside
  // My Self-Service. The backend always scopes them to the signed-in
  // employee — employee_id is never honoured from the client.
  selfServiceLeaveTypes: (companyId) =>
    request(`${hrBase(companyId)}/self-service/leave-types`),

  // ── Self-service: payslip archive ────────────────────────────────
  // Payslips are attached automatically each month when the salary
  // liability payment (debit salaries payable, credit bank) is posted
  // in FinSage Accounting. Employees list and download their own.
  selfServicePayslips: (companyId) =>
    request(`${hrBase(companyId)}/self-service/payslips`),

  downloadSelfServicePayslip: (companyId, fileId, fileName) =>
    download(
      `${API_BASE}${hrBase(companyId)}/self-service/payslips/${encodeURIComponent(fileId)}/download`,
      fileName
    ),

  // ── Leave supporting documents (sick notes, death certificates) ──
  // Multipart upload of proof documents for a leave request. The
  // backend scopes everything to the signed-in employee's own
  // requests; the HR Office may also upload on an employee's behalf.
  uploadLeaveDocuments: (companyId, leaveId, files) =>
    uploadForm(
      `${hrBase(companyId)}/leave-requests/${encodeURIComponent(leaveId)}/documents`,
      files
    ),

  downloadLeaveDocument: (companyId, leaveId, docId, fileName) =>
    download(
      `${API_BASE}${hrBase(companyId)}/leave-requests/${encodeURIComponent(leaveId)}/documents/${encodeURIComponent(docId)}/download`,
      fileName
    ),

  deleteLeaveDocument: (companyId, leaveId, docId) =>
    request(
      `${hrBase(companyId)}/leave-requests/${encodeURIComponent(leaveId)}/documents/${encodeURIComponent(docId)}`,
      { method: "DELETE" }
    ),

  // ── Leave requests ───────────────────────────────────────────────
  listLeaveRequests: (companyId, { employee_id, status } = {}) => {
    const params = new URLSearchParams();
    if (employee_id) params.set("employee_id", employee_id);
    if (status) params.set("status", status);
    const qs = params.toString();
    return request(`${hrBase(companyId)}/leave-requests${qs ? "?" + qs : ""}`);
  },

  createLeaveRequest: (companyId, payload) =>
    request(`${hrBase(companyId)}/leave-requests`, { method: "POST", body: payload }),

  submitLeaveRequest: (companyId, leaveId, payload = {}) =>
    request(`${hrBase(companyId)}/leave-requests/${encodeURIComponent(leaveId)}/submit`, {
      method: "POST",
      body: payload,
    }),

  decideLeaveRequest: (companyId, leaveId, payload) =>
    request(`${hrBase(companyId)}/leave-requests/${encodeURIComponent(leaveId)}/decision`, {
      method: "POST",
      body: payload,
    }),

  // ── Attendance ───────────────────────────────────────────────────
  clock: (companyId, payload) =>
    request(`${hrBase(companyId)}/attendance/clock`, { method: "POST", body: payload }),

  listClockEvents: (companyId, { employee_id, from, to, limit } = {}) => {
    const params = new URLSearchParams();
    if (employee_id) params.set("employee_id", employee_id);
    if (from) params.set("from", from);
    if (to) params.set("to", to);
    if (limit) params.set("limit", limit);
    const qs = params.toString();
    return request(`${hrBase(companyId)}/attendance/clock-events${qs ? "?" + qs : ""}`);
  },

  createAttendanceCorrection: (companyId, payload) =>
    request(`${hrBase(companyId)}/attendance/corrections`, { method: "POST", body: payload }),

  decideAttendanceCorrection: (companyId, correctionId, payload) =>
    request(
      `${hrBase(companyId)}/attendance/corrections/${encodeURIComponent(correctionId)}/decision`,
      { method: "POST", body: payload }
    ),

  // ── Payroll runs (with attendance consolidation) ─────────────────
  listPayrollRuns: (companyId, { status } = {}) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    const qs = params.toString();
    return request(`${hrBase(companyId)}/payroll-runs${qs ? "?" + qs : ""}`);
  },

  createPayrollRun: (companyId, payload) =>
    request(`${hrBase(companyId)}/payroll-runs`, { method: "POST", body: payload }),

  getPayrollRun: (companyId, runId) =>
    request(`${hrBase(companyId)}/payroll-runs/${encodeURIComponent(runId)}`),

  consolidatePayrollRun: (companyId, runId) =>
    request(`${hrBase(companyId)}/payroll-runs/${encodeURIComponent(runId)}/consolidate`, {
      method: "POST",
      body: {},
    }),

  calculatePayrollRun: (companyId, runId) =>
    request(`${hrBase(companyId)}/payroll-runs/${encodeURIComponent(runId)}/calculate`, {
      method: "POST",
      body: {},
    }),

  submitPayrollRun: (companyId, runId) =>
    request(`${hrBase(companyId)}/payroll-runs/${encodeURIComponent(runId)}/submit`, {
      method: "POST",
      body: {},
    }),

  approvePayrollRun: (companyId, runId) =>
    request(`${hrBase(companyId)}/payroll-runs/${encodeURIComponent(runId)}/approve`, {
      method: "POST",
      body: {},
    }),

  postPayrollRun: (companyId, runId) =>
    request(`${hrBase(companyId)}/payroll-runs/${encodeURIComponent(runId)}/post`, {
      method: "POST",
      body: {},
    }),

  // ── Payroll Administrator Workspace (round 4) ───────────────────
  // Overview tiles, cycle strip, pending approvals, exception
  // headline for the /hr/payroll workspace page.
  getPayrollWorkspace: (companyId) =>
    request(`${hrBase(companyId)}/payroll/workspace`),

  // Payroll Exception Centre — live pre-approval checks for a run.
  getPayrollRunExceptions: (companyId, runId) =>
    request(`${hrBase(companyId)}/payroll-runs/${encodeURIComponent(runId)}/exceptions`),

  // Payslip generation data (identity, bank, earnings/deductions).
  getPayrollRunPayslips: (companyId, runId) =>
    request(`${hrBase(companyId)}/payroll-runs/${encodeURIComponent(runId)}/payslips`),

  // Statutory + deduction summary and bank payment schedule.
  getPayrollRunStatutory: (companyId, runId) =>
    request(`${hrBase(companyId)}/payroll-runs/${encodeURIComponent(runId)}/statutory`),

  // ── HR Office duty: employee records ─────────────────────────────
  // Backed by db_service.payroll_employee_create / _update / _archive /
  // _restore, so records are written exactly as the payroll_employees
  // table requires (required first_name / last_name / start_date,
  // generated employee_no, unique id_number).
  setupOptions: (companyId) =>
    request(`${hrBase(companyId)}/setup-options`),

  createEmployee: (companyId, payload) =>
    request(`${hrBase(companyId)}/employees`, { method: "POST", body: payload }),

  updateEmployee: (companyId, employeeId, payload) =>
    request(`${hrBase(companyId)}/employees/${encodeURIComponent(employeeId)}`, {
      method: "PATCH",
      body: payload,
    }),

  archiveEmployee: (companyId, employeeId) =>
    request(`${hrBase(companyId)}/employees/${encodeURIComponent(employeeId)}/archive`, {
      method: "POST",
      body: {},
    }),

  restoreEmployee: (companyId, employeeId) =>
    request(`${hrBase(companyId)}/employees/${encodeURIComponent(employeeId)}/restore`, {
      method: "POST",
      body: {},
    }),

  // ── Payroll Administrator duty: employee pay setup ───────────────
  savePaySetup: (companyId, employeeId, payload) =>
    request(`${hrBase(companyId)}/employees/${encodeURIComponent(employeeId)}/pay-setup`, {
      method: "POST",
      body: payload,
    }),

  saveTaxProfile: (companyId, employeeId, payload) =>
    request(`${hrBase(companyId)}/employees/${encodeURIComponent(employeeId)}/tax-profile`, {
      method: "POST",
      body: payload,
    }),

  saveBankAccount: (companyId, employeeId, payload) =>
    request(`${hrBase(companyId)}/employees/${encodeURIComponent(employeeId)}/bank-account`, {
      method: "POST",
      body: payload,
    }),
};

// Duty-split helper: the ops session context exposes the signed-in
// user's permission codes (`ops_permissions` via their roles). HR
// Office duties are gated by hr.*, Payroll Administrator duties by
// payroll.*.
//
// The wildcard-aware implementation lives near the top of this file
// (see hasPermission above) — it understands
// `ops_permissions_wildcard` sessions (FinSage accounting roles) and
// falls back to the persisted access cache when no session object is
// passed.

// ============================================================
// CUSTOMER PORTAL ADMIN API  —  used by internal OPS users to
// manage customer-portal invitations and users.
// ============================================================

const cpBase = (companyId) =>
  `/api/companies/${encodeURIComponent(companyId)}/customer-portal`;

export const customerPortalAdminApi = {
  createInvite: (companyId, payload) =>
    request(`${cpBase(companyId)}/invite`, { method: "POST", body: payload }),

  getInvite: (companyId, token) =>
    request(`${cpBase(companyId)}/invite/${encodeURIComponent(token)}`),

  acceptInvite: (companyId, token, payload) =>
    request(`${cpBase(companyId)}/invite/${encodeURIComponent(token)}/accept`, {
      method: "POST",
      body: payload,
    }),

  listUsers: (companyId, { customer_id } = {}) => {
    const params = new URLSearchParams();
    if (customer_id) params.set("customer_id", customer_id);
    const qs = params.toString();
    return request(`${cpBase(companyId)}/users${qs ? "?" + qs : ""}`);
  },

  suspendUser: (companyId, portalUserId) =>
    request(`${cpBase(companyId)}/users/${encodeURIComponent(portalUserId)}/suspend`, {
      method: "POST",
      body: {},
    }),

  reactivateUser: (companyId, portalUserId) =>
    request(`${cpBase(companyId)}/users/${encodeURIComponent(portalUserId)}/reactivate`, {
      method: "POST",
      body: {},
    }),

  updatePermissions: (companyId, portalUserId, permissions) =>
    request(`${cpBase(companyId)}/users/${encodeURIComponent(portalUserId)}/permissions`, {
      method: "PATCH",
      body: { permissions },
    }),
};

// ============================================================
// IDLE SESSION LOCK (FinSage Nexus, default OFF)
//
// Mirrors the FinSage Accounting engine (fs_session_locked) with
// Nexus-only keys. Only active when the user ticked "Lock my
// session when I'm idle" in Settings > My account > Security —
// the caller (SecurityGuard in App.jsx) decides that after loading
// opsApi.securityPreferences(). When the idle window elapses the
// session is flagged locked and onLock fires; unlocking requires a
// session_unlock verification code (purpose: "session_unlock").
// ============================================================

const OPS_IDLE_LOCK_KEY = "ops_session_locked";
const OPS_IDLE_ACTIVITY_EVENTS = [
  "pointerdown",
  "keydown",
  "wheel",
  "touchstart",
  "visibilitychange",
];

let _idleTimer = null;
let _idleDeadline = 0;
let _idleOnLock = null;
let _idleMinutes = 10;
let _idleBound = false;

export function isSessionLocked() {
  return sessionStorage.getItem(OPS_IDLE_LOCK_KEY) === "1";
}

export function markSessionUnlocked() {
  sessionStorage.removeItem(OPS_IDLE_LOCK_KEY);
  _armIdleTimer();
}

function _fireIdleLock() {
  sessionStorage.setItem(OPS_IDLE_LOCK_KEY, "1");
  if (typeof _idleOnLock === "function") _idleOnLock();
}

function _armIdleTimer() {
  if (_idleTimer) {
    clearTimeout(_idleTimer);
    _idleTimer = null;
  }
  if (!_idleBound) return;
  _idleDeadline = Date.now() + _idleMinutes * 60 * 1000;
  _idleTimer = setTimeout(_fireIdleLock, _idleMinutes * 60 * 1000);
}

function _onActivity() {
  // Cheap deadline check instead of re-arming on every event.
  if (!_idleBound) return;
  if (isSessionLocked()) return;
  if (Date.now() >= _idleDeadline) {
    _fireIdleLock();
    return;
  }
  // Re-arm at most once a minute to keep timers cheap.
  const remaining = _idleDeadline - Date.now();
  if (_idleTimer) {
    clearTimeout(_idleTimer);
  }
  _idleTimer = setTimeout(_fireIdleLock, remaining);
}

export function startIdleLockWatch({ minutes = 10, onLock } = {}) {
  _idleMinutes = Math.max(1, Math.min(240, parseInt(minutes, 10) || 10));
  _idleOnLock = onLock;
  if (!_idleBound) {
    OPS_IDLE_ACTIVITY_EVENTS.forEach((evt) =>
      window.addEventListener(evt, _onActivity, { passive: true })
    );
    _idleBound = true;
  }
  _armIdleTimer();
}

export function stopIdleLockWatch() {
  _idleBound = false;
  if (_idleTimer) {
    clearTimeout(_idleTimer);
    _idleTimer = null;
  }
  OPS_IDLE_ACTIVITY_EVENTS.forEach((evt) =>
    window.removeEventListener(evt, _onActivity)
  );
}
