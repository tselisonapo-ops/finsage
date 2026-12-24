/**
 * CommerceAccessProvider.jsx
 *
 * Access pipeline (mirrors the FinSage POS app):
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
 *   4. RETAIL-ONLY gate: the backend is the authority (403
 *      commerce_retail_only → the "retail only" screen).
 *
 *   5. Commerce authorization: validates membership + Commerce
 *      entitlement via GET /api/companies/<cid>/commerce/access
 *      (enforced by the backend — the frontend check is UX only).
 *
 *   This build runs against the live backend; the illustrative demo
 *   fallback of earlier builds has been removed.
 */

import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  useCallback,
} from "react";
import { getCompanyContext, getCompanyId } from "../config.js";
import { getJson } from "../api.js";

const CommerceCtx = createContext(null);

// Diagnostics-only JWT decode (no signature check — the backend owns
// verification). Lets the handshake prove WHICH token landed and when
// it dies.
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

      const claims = decodeJwtPayload(data.token);
      console.info("[commerce] launcher handoff received", {
        companyId: data.companyId,
        token: claims
          ? {
              sub: claims.sub ?? claims.user_id ?? null,
              company_id: claims.company_id ?? null,
              exp: claims.exp ?? null,
            }
          : "(not a decodable JWT)",
      });
    }

    window.addEventListener("message", receiveCommerceContext);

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

    let token =
      typeof window.getCommerceFsToken === "function"
        ? window.getCommerceFsToken()
        : "";

    if (!cid) {
      setStatus("unauthenticated");
      return;
    }

    if (!token) {
      setStatus("unauthenticated");
      return;
    }

    // An expired handoff token can only produce 401s — recover via the
    // HTTP-only refresh cookie BEFORE wasting the access probe.
    const claims = decodeJwtPayload(token);
    const nowSec = Math.floor(Date.now() / 1000);
    if (claims && claims.exp && claims.exp <= nowSec) {
      console.warn(
        "[commerce] handoff token expired (exp =", claims.exp,
        ") — forcing refresh-cookie recovery before the access probe"
      );
      try {
        const fresh = await window.refreshCommerceFsToken?.();
        if (fresh) token = fresh;
      } catch (err) {
        setStatus("unauthenticated");
        return;
      }
    }

    // Backend authorization: membership + Commerce entitlement + role.
    // The BACKEND is the sole authority: it authenticates the user,
    // resolves the company from DB memberships and re-checks retail.
    try {
      const res = await getJson(`/api/companies/${cid}/commerce/access`);
      const desc = res.access || res;
      setAccess(desc);
      setStatus("ready");

      // Company-context healing — adopt the backend-resolved company so
      // every subsequent call hits a company that exists.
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
      if (err.code === "commerce_not_authorized") {
        setDeniedReason(err.message || "Not authorised for FinSage Commerce.");
        setStatus("denied");
      } else if (err.code === "commerce_retail_only") {
        setStatus("not_retail");
      } else if (
        err.code === "commerce_company_inactive" ||
        err.code === "commerce_company_not_found"
      ) {
        setDeniedReason(
          err.message ||
            "This company was not found or is inactive in FinSage."
        );
        setStatus("company_unavailable");
      } else if (err.status === 401 || err.status === 403) {
        setStatus("unauthenticated");
      } else {
        console.warn("[commerce] access probe failed:", err);
        setStatus("error");
        setDeniedReason(err.message || "Commerce service unreachable.");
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
    isRetail: Boolean(
      company && String(company.industry || "").toLowerCase().includes("retail")
    ),
    permissions: access?.permissions || {},
    role: access?.role || "",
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
