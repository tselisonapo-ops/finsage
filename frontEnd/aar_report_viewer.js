/* =============================================================================
 * aar_report_viewer.js — reusable full-screen report viewer component.
 *
 * Exposes a single global function:
 *   openReportViewer({ title, previewUrl, downloadUrl, cid, reportId, type })
 *
 * Mounts a full-screen overlay with:
 *   - an <iframe src="previewUrl"> that streams the PDF (the backend
 *     /audit-reports/<id>/preview route returns application/pdf),
 *   - a Download button (anchor to downloadUrl),
 *   - a Print button (iframe.contentWindow.print()),
 *   - a Close button, Escape-to-close, and backdrop-click-to-close.
 *
 * Vanilla JS + the Tailwind utility classes the existing app already loads
 * (rounded-xl, border, bg-white, etc.). No build step, no external deps.
 * Referenced by aar_screens.js renderAarReportViewer(reportId).
 *
 * Responsive sizing: the overlay is fixed full-viewport; the dialog uses
 * width: min(100vw, 100%) and height: 100vh / 100dvh so it reads on phone,
 * tablet, and desktop. Title font uses clamp() per the app's HTML rules.
 * ============================================================================ */

(function (root) {
  "use strict";

  function aarRvEsc(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  // The PDF stream needs the same Authorization header as every other API
  // call. fetch() can carry the header but <iframe src> cannot. We resolve
  // this by fetching the PDF as a blob with auth, then pointing the iframe at
  // a blob: URL. Falls back to the raw previewUrl if the blob fetch fails
  // (e.g. the route is public or cookie-authed), so the viewer still works.
  async function resolvePreviewSrc(previewUrl) {
    try {
      const token = (typeof getAuthToken === "function" && getAuthToken()) || "";
      const res = await fetch(previewUrl, {
        method: "GET",
        headers: token ? { Authorization: `Bearer ${token}` } : {}
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      if (blob.size === 0) throw new Error("Empty response");
      // Keep a handle so we can revoke on close and avoid leaking the blob.
      const url = URL.createObjectURL(blob);
      return url;
    } catch (_) {
      return previewUrl;
    }
  }

  /**
   * openReportViewer(opts)
   * @param {string} opts.title        - modal title (default "Report")
   * @param {string} opts.previewUrl   - URL that streams the PDF
   * @param {string} [opts.downloadUrl]- direct download URL (defaults to previewUrl)
   * @param {*}     [opts.cid]        - company id (carried for callbacks)
   * @param {*}     [opts.reportId]   - report id (carried for callbacks)
   * @param {string} [opts.type]      - report type label (e.g. "audit-report")
   * @returns {HTMLElement} the overlay root element
   */
  function openReportViewer(opts) {
    const o = opts || {};
    const title = o.title || "Report";
    const previewUrl = o.previewUrl || "";
    const downloadUrl = o.downloadUrl || previewUrl;

    // Remove any prior viewer instance (only one at a time).
    const prior = document.getElementById("aarReportViewer");
    if (prior) prior.remove();

    const overlay = document.createElement("div");
    overlay.id = "aarReportViewer";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", title);

    // Full-screen overlay; flex column with a header bar and a flex-1 iframe
    // region. Uses 100dvh where supported (mobile browser chrome safe).
    overlay.style.cssText = [
      "position:fixed",
      "inset:0",
      "z-index:9000",
      "display:flex",
      "flex-direction:column",
      "background:rgba(15,23,42,0.78)",
      "width:100vw",
      "height:100vh",
      "height:100dvh"
    ].join(";");

    overlay.innerHTML = `
      <div style="flex:0 0 auto;background:#fff;border-bottom:1px solid #e2e8f0;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:0.75rem;flex-wrap:wrap;padding:0.75rem 1rem;max-width:100%;">
          <div style="min-width:0;flex:1 1 auto;">
            <div style="font-size:clamp(1rem,2.5vw,1.35rem);font-weight:600;color:#0f172a;line-height:1.25;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${aarRvEsc(title)}</div>
            <div style="font-size:0.75rem;color:#64748b;margin-top:2px;">
              ${o.type ? aarRvEsc(o.type) + " &middot; " : ""}Report #${aarRvEsc(o.reportId || "--")}
            </div>
          </div>
          <div style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;flex:0 0 auto;">
            <button type="button" id="aarRvPrint" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm hover:bg-slate-50">Print</button>
            <a id="aarRvDownload" href="${aarRvEsc(downloadUrl)}" target="_blank" rel="noopener"
               class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm hover:bg-slate-50" style="text-decoration:none;color:#0f172a;">Download</a>
            <button type="button" id="aarRvClose" class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm hover:bg-slate-50">Close</button>
          </div>
        </div>
      </div>
      <div id="aarRvStage" style="flex:1 1 auto;position:relative;background:#475569;min-height:0;display:flex;align-items:center;justify-content:center;">
        <div style="color:#e2e8f0;font-size:0.875rem;">Loading report preview...</div>
      </div>`;

    document.body.appendChild(overlay);
    document.body.style.overflow = "hidden";

    const stage = overlay.querySelector("#aarRvStage");
    const printBtn = overlay.querySelector("#aarRvPrint");
    const closeBtn = overlay.querySelector("#aarRvClose");
    let blobUrl = null;
    let iframeEl = null;

    function close() {
      if (iframeEl && iframeEl.contentWindow) {
        try { iframeEl.contentWindow.close(); } catch (_) {}
      }
      if (blobUrl) { try { URL.revokeObjectURL(blobUrl); } catch (_) {} blobUrl = null; }
      overlay.remove();
      document.body.style.overflow = "";
      document.removeEventListener("keydown", onKey);
    }

    function onKey(e) {
      if (e.key === "Escape") {
        e.preventDefault();
        close();
      }
    }

    function doPrint() {
      if (iframeEl && iframeEl.contentWindow) {
        try { iframeEl.contentWindow.focus(); iframeEl.contentWindow.print(); return; } catch (_) {}
      }
      // Fallback: open the preview URL in a new tab and let the browser print.
      if (previewUrl) window.open(previewUrl, "_blank", "noopener");
    }

    closeBtn.addEventListener("click", close);
    printBtn.addEventListener("click", doPrint);
    overlay.addEventListener("click", (e) => {
      // Only close on direct clicks on the overlay backdrop, not the dialog.
      if (e.target === overlay) close();
    });
    document.addEventListener("keydown", onKey);

    // Mount the iframe after resolving the (authed) preview source.
    (async () => {
      if (!previewUrl) {
        stage.innerHTML = `<div style="color:#fecaca;font-size:0.875rem;">No preview URL provided.</div>`;
        return;
      }
      const src = await resolvePreviewSrc(previewUrl);
      blobUrl = (src !== previewUrl) ? src : null;

      // iframe fills the stage; max-width:100%, height:auto via flex so it
      // stays responsive. #toolbar=0 hides the browser's PDF chrome.
      stage.innerHTML = `
        <iframe
          id="aarRvFrame"
          src="${aarRvEsc(src)}#toolbar=0&view=FitH"
          title="${aarRvEsc(title)}"
          style="width:100%;height:100%;border:0;background:#fff;min-height:0;display:block;"
          allow="fullscreen"
        ></iframe>`;
      iframeEl = stage.querySelector("#aarRvFrame");

      // Detect load failure (some browsers fire no error for blob PDFs).
      const failTimer = setTimeout(() => {
        if (iframeEl && !iframeEl.contentDocument) {
          // Likely fine — blob PDFs do not expose contentDocument. Leave as is.
        }
      }, 4000);
      iframeEl.addEventListener("load", () => clearTimeout(failTimer));
      iframeEl.addEventListener("error", () => {
        stage.innerHTML = `
          <div style="text-align:center;color:#e2e8f0;font-size:0.875rem;">
            <div style="margin-bottom:0.5rem;">Preview could not be displayed.</div>
            <a href="${aarRvEsc(downloadUrl)}" target="_blank" rel="noopener"
               style="color:#bfdbfe;text-decoration:underline;">Download the PDF</a>
          </div>`;
      });
    })();

    return overlay;
  }

  root.openReportViewer = openReportViewer;
})(typeof window !== "undefined" ? window : this);
