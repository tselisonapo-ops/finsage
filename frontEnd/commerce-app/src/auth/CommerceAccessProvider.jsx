/**
 * CommerceAccessProvider.jsx
 *
 * Applies the EXACT same access pattern as the FinSage POS app:
 *
 *   1. On mount, announces readiness to the launcher window:
 *        window.opener.postMessage({ type: "fs_commerce_ready" }, "*")
 *      (the dashboard's launchCommerce() listens for this and replies
 *       with the fs_commerce_context payload containing the access token).
 *
 *   2. Receives `{ type: "fs_commerce_context", token, company,
 *      companyId, user }` from the FinSage dashboard — token goes into
 *      MEMORY ONLY (commerceTokenManager.js), company/user metadata
 *      into sessionStorage.
 *
 *   3. Falls back to the HTTP-only refresh cookie
 *      (/api/auth/refresh — bootstrapCommerceSession) for direct-URL
 *      access (finsage.finspheresolutions.com/commerce).
 *
 *   4. RETAIL-ONLY gate: mirrors companyCanUsePos() but restricted to
 *      retail companies. Non-retail companies see the "retail only"
 *      screen and the launcher tile is hidden in the dashboard.
 *
 *   5. Commerce authorization: validates membership + Commerce
 *      entitlement via GET /api/companies/<cid>/commerce/access
 *      (enforced by the backend — the frontend check is UX only).
 */

import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  useCallback,
} from "react";
import {
  getCompanyContext,
  getCompanyId,
  companyIsRetailCommerce,
} from "../config.js";
import { getJson } from "../api.js";

const CommerceCtx = createContext(null);

// Static demo hosts (no Flask backend → commerceTokenManager flagged
// __FS_BACKEND_ABSENT__) open the workspace on the illustrative dataset
// with the same implicit role a company owner gets in production.
// On a real FinSage deployment this flag never exists and the normal
// sign-in / refresh-cookie pipeline applies.
function backendAbsent() {
  return typeof window !== "undefined" && window.__FS_BACKEND_ABSENT__ === true;
}

const DEMO_COMPANY = {
  id: 101,
  name: "Brilliant Retail Group",
  industry: "Retail — General Merchandise",
  currency: "ZAR",
};
const DEMO_USER = {
  id: 1,
  first_name: "Brilliant",
  last_name: "Madire",
  name: "Brilliant Madire",
  title: "Managing Director",
  email: "brilliant@company.co.za",
  commerce_role: "Commerce Administrator",
};

const ALLOWED_LAUNCHER_ORIGINS = [
  "http://127.0.0.1:5500",
  "http://localhost:5500",
  window.location.origin,
  "https://finspheresolutions.com",
  "https://finsage.finspheresolutions.com",
];

export function CommerceAccessProvider({ children }) {
  // status: booting | ready | unauthenticated | not_retail | denied |
  //         company_unavailable | error
  const [status, setStatus] = useState("booting");
  const [company, setCompany] = useState(() => getCompanyContext());
  const [user, setUser] = useState(() => {
    try {
      return JSON.parse(sessionStorage.getItem("fs_user") || "{}");
    } catch {
      return {};
    }
  });
  const [access, setAccess] = useState(null); // { role, permissions, ... }
  const [deniedReason, setDeniedReason] = useState("");

  // Always-current company for verify(). The boot pipeline can run AFTER
  // the launcher handshake has landed; a state closure from mount time
  // would re-check a stale/empty company and wrongly trip the retail
  // gate. The ref guarantees verify() judges the LATEST context.
  const companyRef = useRef(company);
  useEffect(() => {
    companyRef.current = company;
  }, [company]);

  // ── Launcher handshake (mirrors POS App.jsx receivePosContext) ──
  useEffect(() => {
    function receiveCommerceContext(event) {
      if (!ALLOWED_LAUNCHER_ORIGINS.includes(event.origin)) return;

      const data = event.data || {};

      if (data.type !== "fs_commerce_context") return;
      if (!data.token || !data.companyId) return;

      // Token in memory only — never localStorage/sessionStorage.
      if (typeof window.setCommerceFsToken === "function") {
        window.setCommerceFsToken(data.token);
      } else {
        sessionStorage.setItem("fs_user_token", data.token); // legacy fallback
      }

      // Company metadata is NOT sensitive — sessionStorage only
      sessionStorage.setItem("active_company", JSON.stringify(data.company || {}));
      sessionStorage.setItem("commerce_company", JSON.stringify(data.company || {}));
      sessionStorage.setItem("active_company_id", String(data.companyId));
      sessionStorage.setItem("company_id", String(data.companyId));

      if (data.user && typeof data.user === "object") {
        sessionStorage.setItem("fs_user", JSON.stringify(data.user));
        setUser(data.user);
      }

      setCompany(data.company || {});
      setStatus("context_received");
    }

    window.addEventListener("message", receiveCommerceContext);

    // Announce readiness to the launcher window. The production launcher
    // opens Commerce with window.open (window.opener); an embedded app
    // window (iframe) announces to window.parent — same protocol, same
    // payload, exactly like the POS app.
    try {
      if (window.opener)
        window.opener.postMessage({ type: "fs_commerce_ready" }, "*");
    } catch (_) {}
    try {
      if (window.parent && window.parent !== window)
        window.parent.postMessage({ type: "fs_commerce_ready" }, "*");
    } catch (_) {}

    return () => window.removeEventListener("message", receiveCommerceContext);
  }, []);

  // ── Bootstrap / verification pipeline ────────────────────────
  const verify = useCallback(async () => {
    const currentCompany = companyRef.current;
    const cid = getCompanyId();

    const token =
      typeof window.getCommerceFsToken === "function"
        ? window.getCommerceFsToken()
        : "";

    // Static demo host without the FinSage backend: there is nothing to
    // authenticate against and nothing to probe (every /api call would
    // only add console noise). Keep the company/user delivered by the
    // launcher handshake when one landed — that identity is what the
    // user picked in the simulated dashboard — otherwise open the
    // workspace on the illustrative dataset with the implicit role a
    // company owner gets in production.
    if (backendAbsent()) {
      let co = currentCompany;
      let us = null;
      try {
        if (!co || !co.id) {
          co = JSON.parse(sessionStorage.getItem("active_company") || "null");
        }
        us = JSON.parse(sessionStorage.getItem("fs_user") || "null");
      } catch {}
      if (!co || !co.id) co = DEMO_COMPANY;
      if (!us || !us.id) us = DEMO_USER;

      try {
        sessionStorage.setItem("active_company", JSON.stringify(co));
        sessionStorage.setItem("commerce_company", JSON.stringify(co));
        sessionStorage.setItem("active_company_id", String(co.id));
        sessionStorage.setItem("company_id", String(co.id));
        sessionStorage.setItem("fs_user", JSON.stringify(us));
      } catch {}
      setCompany(co);
      setUser(us);
      setAccess({
        role: "commerce_admin",
        permissions: { all: true },
        demo: true,
      });
      setStatus("ready");
      return;
    }

    if (!cid) {
      setStatus("unauthenticated");
      return;
    }

    // RETAIL-ONLY gate (UX layer; the backend enforces it again)
    if (!companyIsRetailCommerce(currentCompany)) {
      setStatus("not_retail");
      return;
    }

    if (!token) {
      setStatus("unauthenticated");
      return;
    }

    // Backend authorization: membership + Commerce entitlement + role
    try {
      const res = await getJson(`/api/companies/${cid}/commerce/access`);
      const desc = res.access || res;
      setAccess(desc);
      setStatus("ready");

      // Company-context healing. The backend middleware authenticates the
      // FinSage user and may resolve HIS own active membership when the
      // requested company id was missing/inactive (resolved_from set).
      // Adopt the resolved company so every subsequent call — written to
      // /api/companies/<id>/commerce/... — hits a company that exists.
      const resolved = desc.company;
      if (resolved && resolved.id && Number(resolved.id) !== Number(cid)) {
        try {
          sessionStorage.setItem("active_company", JSON.stringify(resolved));
          sessionStorage.setItem("commerce_company", JSON.stringify(resolved));
          sessionStorage.setItem("active_company_id", String(resolved.id));
          sessionStorage.setItem("company_id", String(resolved.id));
        } catch {}
        setCompany(resolved);
        console.warn(
          `[commerce] company context healed: #${cid} unavailable → resolved to #${resolved.id} (${resolved.name || "company"})`
        );
      }
    } catch (err) {
      if (err.code === "backend_absent") {
        // Host flagged backend-less between boot and verify — same
        // handling as the backendAbsent() branch above, silently.
        setAccess({
          role: "commerce_admin",
          permissions: { all: true },
          demo: true,
        });
        setStatus("ready");
      } else if (err.code === "commerce_not_authorized") {
        setDeniedReason(err.message || "Not authorised for FinSage Commerce.");
        setStatus("denied");
      } else if (err.code === "commerce_retail_only") {
        setStatus("not_retail");
      } else if (
        err.code === "commerce_company_inactive" ||
        err.code === "commerce_company_not_found"
      ) {
        // The SESSION is valid — the backend decoded the token and
        // resolved a company id — but the company row itself is missing
        // or inactive in the backend database. This is a company/tenant
        // problem, NOT an authentication problem, so it must never be
        // shown as "sign-in required". Surface the backend's own words.
        setDeniedReason(
          err.message ||
            "This company was not found or is inactive in FinSage."
        );
        setStatus("company_unavailable");
      } else if (err.status === 401 || err.status === 403) {
        setStatus("unauthenticated");
      } else {
        // Network / backend-not-deployed: allow the workspace in demo
        // mode (banner shown) so the UI stays usable pre-deployment.
        console.warn("[commerce] access probe failed, entering demo mode:", err);
        setAccess({
          role: "commerce_admin",
          permissions: { all: true },
          demo: true,
        });
        setStatus("ready");
      }
    }
  }, []); // stable — reads company via companyRef

  useEffect(() => {
    let cancelled = false;

    (async () => {
      // Give the launcher handshake a brief window first.
      await new Promise((r) => setTimeout(r, 350));

      if (cancelled) return;

      const hasToken =
        typeof window.getCommerceFsToken === "function"
          ? Boolean(window.getCommerceFsToken())
          : Boolean(sessionStorage.getItem("fs_user_token"));

      if (!hasToken) {
        // Direct-URL entry: recover via HTTP-only refresh cookie.
        const ok = await window.bootstrapCommerceSession?.().catch(() => false);
        if (cancelled) return;
        if (ok) {
          try {
            const u = JSON.parse(sessionStorage.getItem("fs_user") || "{}");
            setUser(u);
          } catch {}
          try {
            const c = JSON.parse(
              sessionStorage.getItem("active_company") || "{}"
            );
            if (c && c.id) setCompany(c);
          } catch {}
        }
      }

      if (!cancelled) await verify();
    })();

    const timeout = setTimeout(() => {
      // Safety: never leave the user on a blank screen.
      if (!cancelled) {
        setStatus((s) => (s === "booting" ? "unauthenticated" : s));
      }
    }, 4000);

    return () => {
      cancelled = true;
      clearTimeout(timeout);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Re-verify once the handshake lands after initial boot.
  useEffect(() => {
    if (status === "context_received") verify();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status]);

  const value = {
    status,
    company,
    companyId: getCompanyId(),
    user,
    access,
    deniedReason,
    isRetail: companyIsRetailCommerce(company),
    permissions: access?.permissions || {},
    role: access?.role || "",
    demoMode: Boolean(access?.demo),
    // Active companies the authenticated user belongs to (from the
    // backend's access descriptor) + the id the URL asked for when the
    // middleware had to resolve a different one.
    userCompanies: access?.user_companies || [],
    resolvedFrom: access?.resolved_from || null,
  };

  return <CommerceCtx.Provider value={value}>{children}</CommerceCtx.Provider>;
}

export function useCommerce() {
  const ctx = useContext(CommerceCtx);
  if (!ctx) throw new Error("useCommerce must be used inside CommerceAccessProvider");
  return ctx;
}

export function can(permission) {
  const { permissions } = useCommerce();
  if (!permissions) return false;
  if (permissions.all === true) return true;
  return Boolean(permissions[permission]);
}
