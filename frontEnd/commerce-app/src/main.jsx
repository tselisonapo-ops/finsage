/** main.jsx — FinSage Commerce entrypoint.
 *
 *  commerceTokenManager.js is loaded FIRST (same pattern as the POS
 *  app): it provides window.getCommerceFsToken / setCommerceFsToken /
 *  bootstrapCommerceSession / refreshCommerceFsToken.
 */

import React from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import "./styles/theme.css";
import "./commerceTokenManager.js";
import { CommerceAccessProvider } from "./auth/CommerceAccessProvider.jsx";
import App from "./App.jsx";

// The app is served under the Vite base path (/commerce/). If dist/index.html
// ever gets served from a different path (e.g. a bare static host at "/"),
// redirect there instead of rendering a blank router mismatch.
(function ensureBasePath() {
  const base = import.meta.env.BASE_URL || "/commerce/";
  const path = window.location.pathname;
  if (path !== base && !path.startsWith(base) && !path.startsWith(base.slice(0, -1))) {
    window.location.replace(base);
  }
})();

// Try to recover the FinSage session from the HTTP-only refresh cookie
// before the first paint (mirrors POS main.jsx).
if (typeof window.bootstrapCommerceSession === "function") {
  window.bootstrapCommerceSession().catch(() => {});
}

const root = createRoot(document.getElementById("app"));
root.render(
  <React.StrictMode>
    <BrowserRouter basename="/commerce">
      <CommerceAccessProvider>
        <App />
      </CommerceAccessProvider>
    </BrowserRouter>
  </React.StrictMode>
);

// Hide the pre-paint boot splash once React takes over.
requestAnimationFrame(() => {
  requestAnimationFrame(() => {
    window.__fsHideBoot?.();
  });
});
