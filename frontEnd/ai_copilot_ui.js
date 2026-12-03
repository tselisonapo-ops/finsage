/*
 * frontEnd/ai_copilot_ui.js — FinSage AI Financial Copilot (Gemini 4 Hydrogen)
 *
 * Additive UI module: mounts a floating launcher button and slide-over CFO Copilot
 * drawer without touching dashboard.js.
 *
 * Features:
 *   - Stateful multi-turn Q&A over live FinSage ledger data (P&L, TB, Cashflow, AR/AP, Journals)
 *   - Real-time SSE token streaming + live tool-call progress indicators
 *   - One-click structured Executive Financial Brief
 *   - Multimodal receipt/invoice/statement image & PDF attachment analysis
 */
(function () {
  "use strict";

  if (window.__FS_AI_COPILOT_LOADED__) return;
  window.__FS_AI_COPILOT_LOADED__ = true;

  var IS_LOCAL =
    window.location.hostname === "127.0.0.1" ||
    window.location.hostname === "localhost";
  var API_BASE = IS_LOCAL ? "http://127.0.0.1:5000" : window.location.origin;

  var MAX_FILE_BYTES = 10 * 1024 * 1024;
  var ALLOWED_MIMES = new Set([
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "application/pdf",
  ]);

  var state = {
    open: false,
    busy: false,
    interactionId: null,
    statusCheckedForCompany: null,
    configured: true,
    model: "AI Copilot",
    provider: null,
    attachment: null, // { name, mime_type, data_base64, size }
    messages: [], // { role: 'user'|'assistant', text, tools?, attachmentName?, brief? }
  };

  function ready(fn) {
    if (document.readyState !== "loading") fn();
    else document.addEventListener("DOMContentLoaded", fn);
  }

  function getCid() {
    return (
      (typeof window.getActiveCompanyId === "function" && window.getActiveCompanyId()) ||
      window.CURRENT_COMPANY_ID ||
      localStorage.getItem("CURRENT_COMPANY_ID") ||
      localStorage.getItem("company_id") ||
      ""
    );
  }

  function getCompanyName() {
    return (
      localStorage.getItem("active_company_name") ||
      localStorage.getItem("companyName") ||
      (getCid() ? "Company #" + getCid() : "Active Company")
    );
  }

  function getActiveScreenName() {
    try {
      var active = document.querySelector("section.screen.active:not(.hidden)");
      if (!active) {
        var screens = document.querySelectorAll("section.screen:not(.hidden)");
        if (screens.length) active = screens[0];
      }
      if (!active || !active.id) return "dashboard";
      return active.id.replace(/^screen-/, "");
    } catch (_) {
      return "dashboard";
    }
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return {
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      }[c];
    });
  }

  function formatInline(escapedText) {
    return escapedText
      .replace(/`([^`]+)`/g, '<code class="fsc-code">$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
  }

  function repairUtf8Mojibake(value) {
    return String(value == null ? "" : value).replace(
      /[\u0080-\u00FF]{2,}/g,
      function (sequence) {
        try {
          var bytes = new Uint8Array(
            Array.from(sequence, function (char) {
              return char.charCodeAt(0);
            })
          );

          return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
        } catch (e) {
          return sequence;
        }
      }
    );
  } 
  
  function renderMarkdown(raw) {
    var safe = esc(repairUtf8Mojibake(raw)).replace(/\r\n?/g, "\n");
    var lines = safe.split("\n");
    var html = [];
    var inList = false;

    function closeList() {
      if (inList) {
        html.push("</ul>");
        inList = false;
      }
    }

    function isTableRow(line) {
      return /^\s*\|.*\|\s*$/.test(line);
    }

    function tableCells(line) {
      return line.trim().replace(/^\|/, "").replace(/\|$/, "")
        .split("|").map(function (cell) {
          return cell.trim();
        });
    }

    function isTableSeparator(line) {
      return isTableRow(line) &&
        tableCells(line).every(function (cell) {
          return /^:?-{3,}:?$/.test(cell);
        });
    }

    for (var i = 0; i < lines.length; i++) {
      var ln = lines[i];
      var trimmed = ln.trim();

      if (!trimmed) {
        closeList();
        html.push('<div class="fsc-gap"></div>');
        continue;
      }

      // Markdown tables
      if (isTableRow(trimmed) && i + 1 < lines.length &&
          isTableSeparator(lines[i + 1].trim())) {
        closeList();

        var headers = tableCells(trimmed);
        i += 2;

        html.push('<div class="fsc-table-wrap"><table class="fsc-table"><thead><tr>');

        headers.forEach(function (cell) {
          html.push("<th>" + formatInline(cell) + "</th>");
        });

        html.push("</tr></thead><tbody>");

        while (i < lines.length && isTableRow(lines[i].trim())) {
          var cells = tableCells(lines[i]);
          html.push("<tr>");

          headers.forEach(function (_, index) {
            html.push("<td>" + formatInline(cells[index] || "") + "</td>");
          });

          html.push("</tr>");
          i++;
        }

        html.push("</tbody></table></div>");
        i--;
        continue;
      }

      if (/^###\s+/.test(trimmed)) {
        closeList();
        html.push('<h5 class="fsc-h">' +
          formatInline(trimmed.replace(/^###\s+/, "")) + "</h5>");
        continue;
      }

      if (/^##\s+/.test(trimmed) || /^#\s+/.test(trimmed)) {
        closeList();
        html.push('<h4 class="fsc-h">' +
          formatInline(trimmed.replace(/^#+\s+/, "")) + "</h4>");
        continue;
      }

      if (/^[-*•]\s+/.test(trimmed) || /^\d+\.\s+/.test(trimmed)) {
        if (!inList) {
          html.push('<ul class="fsc-ul">');
          inList = true;
        }

        var itemTxt = trimmed.replace(/^([-*•]|\d+\.)\s+/, "");
        html.push("<li>" + formatInline(itemTxt) + "</li>");
        continue;
      }

      closeList();
      html.push("<p>" + formatInline(trimmed) + "</p>");
    }

    closeList();
    return html.join("");
  }

  function injectStyles() {
    if (document.getElementById("fscStyles")) return;
    var css = `
      #fscLauncher {
        position: fixed; right: 22px; bottom: 22px; z-index: 99980;
        display: inline-flex; align-items: center; gap: 9px;
        padding: 11px 18px; border-radius: 999px; border: 1px solid rgba(0,200,200,.45);
        background: linear-gradient(135deg, #00284F 0%, #05446E 100%);
        color: #fff; font-weight: 700; font-size: 13.5px; cursor: pointer;
        box-shadow: 0 12px 28px -8px rgba(0,40,79,.55);
        transition: transform .15s ease, box-shadow .15s ease;
      }
      #fscLauncher:hover { transform: translateY(-2px); box-shadow: 0 16px 34px -8px rgba(0,40,79,.65); }
      #fscLauncher .fsc-dot {
        width: 9px; height: 9px; border-radius: 999px; background: #00C8C8;
        box-shadow: 0 0 0 3px rgba(0,200,200,.25);
      }

      #fscDrawerBackdrop {
        position: fixed; inset: 0; z-index: 99985;
        background: rgba(15, 23, 42, .38); backdrop-filter: blur(2px);
        display: none; justify-content: flex-end;
      }
      #fscDrawerBackdrop.is-open { display: flex; }

      #fscDrawer {
        width: min(500px, 100vw); height: 100vh; background: #f8fafc;
        display: flex; flex-direction: column;
        box-shadow: -12px 0 40px rgba(0, 40, 79, .24);
        border-left: 1px solid #dbe4ef; font-family: inherit;
      }

      .fsc-head {
        background: linear-gradient(135deg, #00284F 0%, #063b6b 100%);
        color: #fff; padding: 14px 16px;
        display: flex; align-items: center; justify-content: space-between; gap: 10px;
      }
      .fsc-title-wrap { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
      .fsc-title { font-size: 15px; font-weight: 800; display: flex; align-items: center; gap: 8px; }
      .fsc-badge {
        font-size: 10px; font-weight: 700; padding: 2px 7px; border-radius: 999px;
        background: rgba(0,200,200,.2); color: #7ef9f9; border: 1px solid rgba(0,200,200,.4);
      }
      .fsc-sub {
        font-size: 11px; color: #cbd5e1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
      }
      .fsc-head-actions { display: flex; align-items: center; gap: 6px; }
      .fsc-icon-btn {
        border: 1px solid rgba(255,255,255,.22); background: rgba(255,255,255,.08);
        color: #fff; border-radius: 8px; padding: 5px 9px; font-size: 11.5px; font-weight: 600;
        cursor: pointer;
      }
      .fsc-icon-btn:hover { background: rgba(255,255,255,.18); }

      .fsc-toolbar {
        padding: 9px 14px; background: #fff; border-bottom: 1px solid #e2e8f0;
        display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
      }
      .fsc-brief-group { display: flex; align-items: center; gap: 6px; }
      .fsc-select {
        border: 1px solid #cbd5e1; border-radius: 8px; padding: 5px 8px;
        font-size: 11.5px; color: #0f172a; background: #fff;
      }
      .fsc-brief-btn {
        border: 0; border-radius: 8px; padding: 6px 11px;
        background: #00a8a8; color: #fff; font-size: 11.5px; font-weight: 700; cursor: pointer;
      }
      .fsc-brief-btn:disabled { opacity: .55; cursor: not-allowed; }
      .fsc-screen-pill {
        font-size: 10.5px; font-weight: 600; color: #475569;
        background: #f1f5f9; border: 1px solid #e2e8f0; border-radius: 999px; padding: 3px 9px;
      }

      .fsc-setup-warn {
        margin: 10px 14px 0; padding: 10px 12px; border-radius: 10px;
        background: #fffbeb; border: 1px solid #fde68a; color: #92400e; font-size: 12px; line-height: 1.45;
      }

      .fsc-messages {
        flex: 1; overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 12px;
      }

      .fsc-welcome {
        background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 14px;
        color: #334155; font-size: 12.5px; line-height: 1.5;
      }
      .fsc-welcome h4 { margin: 0 0 6px; font-size: 13.5px; font-weight: 800; color: #00284F; }
      .fsc-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
      .fsc-chip {
        border: 1px solid #cbd5e1; background: #f8fafc; color: #0f172a;
        border-radius: 999px; padding: 5px 10px; font-size: 11.5px; font-weight: 600;
        cursor: pointer; transition: all .12s;
      }
      .fsc-chip:hover { border-color: #00a8a8; background: #ecfeff; color: #00284F; }

      .fsc-msg { display: flex; flex-direction: column; gap: 4px; max-width: 92%; }
      .fsc-msg--user { align-self: flex-end; align-items: flex-end; }
      .fsc-msg--assistant { align-self: flex-start; align-items: flex-start; width: 100%; max-width: 100%; }

      .fsc-bubble {
        padding: 10px 13px; border-radius: 14px; font-size: 12.8px; line-height: 1.5;
        word-break: break-word;
      }
      .fsc-msg--user .fsc-bubble {
        background: #00284F; color: #fff; border-bottom-right-radius: 4px;
      }
      .fsc-msg--assistant .fsc-bubble {
        background: #fff; color: #0f172a; border: 1px solid #e2e8f0;
        border-bottom-left-radius: 4px; width: 100%;
      }
      .fsc-bubble p { margin: 0 0 4px; }
      .fsc-bubble p:last-child { margin-bottom: 0; }
      .fsc-h { margin: 6px 0 4px; font-size: 13px; font-weight: 800; color: #00284F; }
      .fsc-ul { margin: 4px 0 6px 18px; padding: 0; list-style: disc; }
      .fsc-ul li { margin-bottom: 2px; }
      .fsc-gap { height: 5px; }
      .fsc-code {
        background: #f1f5f9; color: #0f172a; padding: 1px 5px; border-radius: 4px;
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px;
      }

      .fsc-table-wrap {
        width: 100%;
        overflow-x: auto;
        margin: 8px 0;
        border: 1px solid #e2e8f0;
        border-radius: 8px;
      }

      .fsc-table {
        width: 100%;
        border-collapse: collapse;
        font-size: 11.5px;
        text-align: left;
        background: #fff;
      }

      .fsc-table th {
        background: #f1f5f9;
        color: #00284F;
        font-weight: 700;
        white-space: nowrap;
      }

      .fsc-table th,
      .fsc-table td {
        padding: 7px 9px;
        border-bottom: 1px solid #e2e8f0;
      }

      .fsc-table tbody tr:last-child td {
        border-bottom: 0;
      }

      .fsc-table td {
        color: #334155;
      }

      .fsc-tools { display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 4px; }
      .fsc-tool-pill {
        display: inline-flex; align-items: center; gap: 5px;
        font-size: 10.5px; font-weight: 600; padding: 2px 8px; border-radius: 999px;
        background: #ecfeff; color: #0e7490; border: 1px solid #a5f3fc;
      }
      .fsc-tool-pill.is-running { background: #fef9c3; color: #854d0e; border-color: #fde047; }

      .fsc-brief-card { display: flex; flex-direction: column; gap: 10px; }
      .fsc-brief-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
      .fsc-health {
        font-size: 10.5px; font-weight: 800; text-transform: uppercase;
        padding: 3px 8px; border-radius: 999px; white-space: nowrap;
      }
      .fsc-health--strong { background: #dcfce7; color: #166534; }
      .fsc-health--watch { background: #fef9c3; color: #854d0e; }
      .fsc-health--attention_needed { background: #fee2e2; color: #991b1b; }

      .fsc-kpi-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; }
      .fsc-kpi {
        background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 8px 10px;
      }
      .fsc-kpi-lbl { font-size: 10.5px; color: #64748b; font-weight: 600; }
      .fsc-kpi-val { font-size: 13.5px; font-weight: 800; color: #00284F; margin-top: 2px; }
      .fsc-kpi-note { font-size: 10.5px; color: #475569; margin-top: 2px; }

      .fsc-attach-tag {
        font-size: 10.5px; background: rgba(255,255,255,.16); padding: 2px 7px; border-radius: 6px;
        margin-bottom: 4px; display: inline-block;
      }

      .fsc-compose {
        background: #fff; border-top: 1px solid #e2e8f0; padding: 10px 12px;
        display: flex; flex-direction: column; gap: 7px;
      }
      .fsc-attach-preview {
        display: none; align-items: center; justify-content: space-between; gap: 8px;
        padding: 5px 9px; background: #f1f5f9; border-radius: 8px; font-size: 11.5px; color: #334155;
      }
      .fsc-attach-preview.is-visible { display: flex; }
      .fsc-input-row { display: flex; align-items: flex-end; gap: 7px; }
      .fsc-textarea {
        flex: 1; resize: none; border: 1px solid #cbd5e1; border-radius: 10px;
        padding: 8px 10px; font-size: 12.8px; line-height: 1.4; min-height: 40px; max-height: 120px;
        font-family: inherit; color: #0f172a; background: #f8fafc;
      }
      .fsc-textarea:focus { outline: none; border-color: #00a8a8; background: #fff; }
      .fsc-attach-btn {
        border: 1px solid #cbd5e1; background: #f8fafc; color: #334155;
        border-radius: 10px; height: 40px; width: 40px; cursor: pointer; font-size: 16px;
      }
      .fsc-attach-btn:hover { background: #e2e8f0; }
      .fsc-send-btn {
        border: 0; background: #00284F; color: #fff; border-radius: 10px;
        height: 40px; padding: 0 14px; font-size: 12.5px; font-weight: 700; cursor: pointer;
      }
      .fsc-send-btn:disabled { opacity: .55; cursor: not-allowed; }
    `;
    var style = document.createElement("style");
    style.id = "fscStyles";
    style.textContent = css;
    document.head.appendChild(style);
  }

  function mountUI() {
    if (document.getElementById("fscLauncher")) return;
    injectStyles();

    var launcher = document.createElement("button");
    launcher.id = "fscLauncher";
    launcher.type = "button";
    launcher.title = "Open FinSage AI Financial Copilot (Ctrl+Shift+K)";
    launcher.innerHTML = '<span class="fsc-dot"></span><span>AI Copilot</span>';
    document.body.appendChild(launcher);

    var backdrop = document.createElement("div");
    backdrop.id = "fscDrawerBackdrop";
    backdrop.innerHTML = [
      '<aside id="fscDrawer" role="dialog" aria-label="FinSage AI Financial Copilot">',
      '  <div class="fsc-head">',
      '    <div class="fsc-title-wrap">',
      '      <div class="fsc-title">FinSage AI Copilot <span class="fsc-badge" id="fscModelBadge">AI Copilot</span></div>',
      '      <div class="fsc-sub" id="fscCompanyLabel">Live Ledger Intelligence</div>',
      "    </div>",
      '    <div class="fsc-head-actions">',
      '      <button type="button" class="fsc-icon-btn" id="fscResetBtn" title="Start a fresh conversation">New Chat</button>',
      '      <button type="button" class="fsc-icon-btn" id="fscCloseBtn" aria-label="Close">&times;</button>',
      "    </div>",
      "  </div>",
      '  <div class="fsc-toolbar">',
      '    <div class="fsc-brief-group">',
      '      <select class="fsc-select" id="fscBriefPreset" aria-label="Executive brief period">',
      '        <option value="ytd">YTD</option>',
      '        <option value="this_month">This Month</option>',
      '        <option value="this_quarter">This Quarter</option>',
      '        <option value="this_year">This FY</option>',
      '        <option value="prev_year">Prior FY</option>',
      "      </select>",
      '      <button type="button" class="fsc-brief-btn" id="fscBriefBtn">Executive Brief</button>',
      "    </div>",
      '    <span class="fsc-screen-pill" id="fscScreenPill">Screen: dashboard</span>',
      "  </div>",
      '  <div class="fsc-setup-warn" id="fscSetupWarn" style="display:none;">',
      '    <strong>AI provider not configured.</strong>',
      '    Configure at least one of NVIDIA_API_KEY, GEMINI_API_KEY, or GROQ_API_KEY in the backend environment.',
      '  </div>',
      '  <div class="fsc-messages" id="fscMessages"></div>',
      '  <div class="fsc-compose">',
      '    <div class="fsc-attach-preview" id="fscAttachPreview">',
      '      <span id="fscAttachName"></span>',
      '      <button type="button" id="fscAttachClear" style="border:0;background:none;cursor:pointer;font-weight:700;color:#991b1b;">Remove</button>',
      "    </div>",
      '    <div class="fsc-input-row">',
      '      <input type="file" id="fscFileInput" accept="image/png,image/jpeg,image/webp,application/pdf" style="display:none;" />',
      '      <button type="button" class="fsc-attach-btn" id="fscAttachBtn" title="Attach receipt, invoice, or PDF statement">&#128206;</button>',
      '      <textarea class="fsc-textarea" id="fscInput" rows="1" placeholder="Ask about P&L, cash flow, overdue invoices, or attach a PDF/image..."></textarea>',
      '      <button type="button" class="fsc-send-btn" id="fscSendBtn">Send</button>',
      "    </div>",
      "  </div>",
      "</aside>",
    ].join("");
    document.body.appendChild(backdrop);

    launcher.addEventListener("click", openDrawer);
    document.getElementById("fscCloseBtn").addEventListener("click", closeDrawer);
    backdrop.addEventListener("click", function (e) {
      if (e.target === backdrop) closeDrawer();
    });
    document.getElementById("fscResetBtn").addEventListener("click", resetChat);
    document.getElementById("fscBriefBtn").addEventListener("click", requestExecutiveBrief);
    document.getElementById("fscSendBtn").addEventListener("click", sendCurrentInput);
    document.getElementById("fscAttachBtn").addEventListener("click", function () {
      document.getElementById("fscFileInput").click();
    });
    document.getElementById("fscAttachClear").addEventListener("click", clearAttachment);
    document.getElementById("fscFileInput").addEventListener("change", handleFileSelect);

    var inputEl = document.getElementById("fscInput");
    inputEl.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendCurrentInput();
      }
    });
    inputEl.addEventListener("input", function () {
      this.style.height = "auto";
      this.style.height = Math.min(this.scrollHeight, 120) + "px";
    });

    document.addEventListener("keydown", function (e) {
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (state.open) closeDrawer();
        else openDrawer();
      } else if (e.key === "Escape" && state.open) {
        closeDrawer();
      }
    });

    renderMessages();
  }

  function openDrawer() {
    state.open = true;
    document.getElementById("fscDrawerBackdrop").classList.add("is-open");
    document.getElementById("fscCompanyLabel").textContent = getCompanyName() + " · Live Ledger";
    document.getElementById("fscScreenPill").textContent = "Screen: " + getActiveScreenName();
    checkStatus();
    setTimeout(function () {
      var el = document.getElementById("fscInput");
      if (el) el.focus();
    }, 50);
  }

  function closeDrawer() {
    state.open = false;
    document.getElementById("fscDrawerBackdrop").classList.remove("is-open");
  }

  function resetChat() {
    if (state.busy) return;
    state.interactionId = null;
    state.messages = [];
    clearAttachment();
    renderMessages();
  }

  async function checkStatus() {
    var cid = getCid();
    if (!cid || state.statusCheckedForCompany === cid) return;
    try {
      var res = await window.apiFetch("/api/companies/" + encodeURIComponent(cid) + "/ai-copilot/status");
      state.statusCheckedForCompany = cid;
      state.configured = !!(res && res.configured);
      if (res && res.model) {
        state.model = res.model;
        document.getElementById("fscModelBadge").textContent = res.model;
      }
      document.getElementById("fscSetupWarn").style.display = state.configured ? "none" : "block";
    } catch (_) {
      // Leave default UI ready; any send error will surface clearly
    }
  }

  function handleFileSelect(e) {
    var file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!file) return;

    var mime = (file.type || "").toLowerCase();
    if (!ALLOWED_MIMES.has(mime)) {
      alert("Unsupported file type. Please attach PNG, JPG, WEBP, or PDF.");
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      alert("File exceeds 10 MB limit.");
      return;
    }

    var reader = new FileReader();
    reader.onload = function () {
      var result = String(reader.result || "");
      var comma = result.indexOf(",");
      var b64 = comma >= 0 ? result.slice(comma + 1) : result;
      state.attachment = {
        name: file.name,
        mime_type: mime,
        data_base64: b64,
        size: file.size,
      };
      document.getElementById("fscAttachName").textContent = file.name + " (" + Math.round(file.size / 1024) + " KB)";
      document.getElementById("fscAttachPreview").classList.add("is-visible");
    };
    reader.readAsDataURL(file);
  }

  function clearAttachment() {
    state.attachment = null;
    var prev = document.getElementById("fscAttachPreview");
    if (prev) prev.classList.remove("is-visible");
  }

  function renderBriefCard(payload) {
    var brief = payload.brief || {};
    var status = String(brief.health_status || "watch");
    var labelMap = {
      strong: "Strong",
      watch: "Watch",
      attention_needed: "Needs Attention",
    };
    var periodLabel = (payload.period && payload.period.label) ? " (" + esc(payload.period.label) + ")" : "";
    var metricsHtml = (brief.key_metrics || [])
      .map(function (m) {
        return (
          '<div class="fsc-kpi">' +
          '<div class="fsc-kpi-lbl">' + esc(m.label) + "</div>" +
          '<div class="fsc-kpi-val">' + esc(m.value) + "</div>" +
          '<div class="fsc-kpi-note">' + esc(m.note) + "</div>" +
          "</div>"
        );
      })
      .join("");

    var risksHtml = (brief.risks_and_anomalies || [])
      .map(function (r) { return "<li>" + esc(r) + "</li>"; })
      .join("");
    var actionsHtml = (brief.recommended_actions || [])
      .map(function (a) { return "<li>" + esc(a) + "</li>"; })
      .join("");

    return (
      '<div class="fsc-brief-card">' +
      '  <div class="fsc-brief-top">' +
      '    <div><strong style="color:#00284F;">Executive Brief' + periodLabel + "</strong></div>" +
      '    <span class="fsc-health fsc-health--' + esc(status) + '">' + esc(labelMap[status] || status) + "</span>" +
      "  </div>" +
      "  <p>" + esc(brief.headline || "") + "</p>" +
      (metricsHtml ? '<div class="fsc-kpi-grid">' + metricsHtml + "</div>" : "") +
      (risksHtml ? '<h5 class="fsc-h">Risks &amp; Anomalies</h5><ul class="fsc-ul">' + risksHtml + "</ul>" : "") +
      (actionsHtml ? '<h5 class="fsc-h">Recommended Next Steps</h5><ul class="fsc-ul">' + actionsHtml + "</ul>" : "") +
      "</div>"
    );
  }

  function renderMessages() {
    var box = document.getElementById("fscMessages");
    if (!box) return;

    if (!state.messages.length) {
      box.innerHTML = [
        '<div class="fsc-welcome">',
        "  <h4>Ask anything about your books</h4>",
        "  <p>FinSage AI Copilot queries your live Profit &amp; Loss, Trial Balance, Cash Flow, AR/AP aging, and posted journals in real time — or analyzes uploaded invoices and statements.</p>",
        '  <div class="fsc-chips">',
        '    <button type="button" class="fsc-chip" data-prompt="Summarize our Profit & Loss for this year and highlight top expense drivers.">P&amp;L Summary (YTD)</button>',
        '    <button type="button" class="fsc-chip" data-prompt="Show overdue Accounts Receivable and Accounts Payable balances.">Overdue AR &amp; AP</button>',
        '    <button type="button" class="fsc-chip" data-prompt="What is our current cash & bank position and operating cash flow this year?">Cash Flow &amp; Liquidity</button>',
        '    <button type="button" class="fsc-chip" data-prompt="Review our 15 most recent posted journals for anything unusual.">Audit Recent Journals</button>',
        "  </div>",
        "</div>",
      ].join("");

      box.querySelectorAll(".fsc-chip").forEach(function (btn) {
        btn.addEventListener("click", function () {
          var p = btn.getAttribute("data-prompt");
          if (p) submitPrompt(p);
        });
      });
      return;
    }

    box.innerHTML = state.messages
      .map(function (m) {
        if (m.role === "user") {
          var tag = m.attachmentName ? '<div class="fsc-attach-tag">&#128206; ' + esc(m.attachmentName) + "</div><br>" : "";
          return (
            '<div class="fsc-msg fsc-msg--user">' +
            '  <div class="fsc-bubble">' + tag + esc(m.text) + "</div>" +
            "</div>"
          );
        }

        var toolsHtml = "";
        if (m.tools && m.tools.length) {
          toolsHtml =
            '<div class="fsc-tools">' +
            m.tools
              .map(function (t) {
                var cls = t.done ? "fsc-tool-pill" : "fsc-tool-pill is-running";
                var prefix = t.done ? "&#10003; " : "&#9203; ";
                return '<span class="' + cls + '">' + prefix + esc(t.label || t.name) + "</span>";
              })
              .join("") +
            "</div>";
        }

        var bodyHtml = m.briefPayload
          ? renderBriefCard(m.briefPayload)
          : m.text
          ? renderMarkdown(m.text)
          : '<span style="color:#64748b;">Thinking...</span>';

        return (
          '<div class="fsc-msg fsc-msg--assistant">' +
          toolsHtml +
          '  <div class="fsc-bubble">' + bodyHtml + "</div>" +
          "</div>"
        );
      })
      .join("");

    box.scrollTop = box.scrollHeight;
  }

  function setBusy(flag) {
    state.busy = flag;
    var sendBtn = document.getElementById("fscSendBtn");
    var briefBtn = document.getElementById("fscBriefBtn");
    if (sendBtn) sendBtn.disabled = flag;
    if (briefBtn) briefBtn.disabled = flag;
  }

  async function authorizedStreamFetch(path, payload) {
    var url = API_BASE + path;
    function buildHeaders(tok) {
      var h = { "Content-Type": "application/json" };
      if (tok) h["Authorization"] = "Bearer " + tok;
      try {
        var ctx = JSON.parse(localStorage.getItem("fs_posting_context") || "null");
        if (ctx) {
          if (ctx.engagementId) h["X-FS-Engagement-Id"] = String(ctx.engagementId);
          if (ctx.sourceCompanyId) h["X-FS-Source-Company-Id"] = String(ctx.sourceCompanyId);
          if (ctx.targetCompanyId) h["X-FS-Target-Company-Id"] = String(ctx.targetCompanyId);
        }
      } catch (_) {}
      return h;
    }

    var token = typeof window.getToken === "function" ? window.getToken() : "";
    var res = await fetch(url, {
      method: "POST",
      credentials: "include",
      headers: buildHeaders(token),
      body: JSON.stringify(payload),
    });

    if (res.status === 401 && typeof window.refreshToken === "function") {
      var fresh = await window.refreshToken();
      res = await fetch(url, {
        method: "POST",
        credentials: "include",
        headers: buildHeaders(fresh),
        body: JSON.stringify(payload),
      });
    }
    return res;
  }

  async function sendCurrentInput() {
    var inputEl = document.getElementById("fscInput");
    if (!inputEl) return;
    var text = inputEl.value.trim();
    if (!text) return;
    inputEl.value = "";
    inputEl.style.height = "auto";
    await submitPrompt(text);
  }


  async function submitPrompt(text) {
    if (state.busy) return;

    var cid = getCid();
    if (!cid) {
      alert("Please select a company first.");
      return;
    }

    var attach = state.attachment;
    clearAttachment();

    state.messages.push({
      role: "user",
      text: text,
      attachmentName: attach ? attach.name : null,
    });

    var assistantMsg = { role: "assistant", text: "", tools: [] };
    state.messages.push(assistantMsg);

    setBusy(true);
    renderMessages();

    // Send recent text-only conversation history.
    // The current user message is already sent separately as "message".
    var conversationHistory = state.messages
      .slice(0, -2)
      .filter(function (item) {
        return (
          item &&
          (item.role === "user" || item.role === "assistant") &&
          typeof item.text === "string" &&
          item.text.trim()
        );
      })
      .slice(-12)
      .map(function (item) {
        return {
          role: item.role,
          text: item.text.slice(0, 12000),
        };
      });

    var payload = {
      message: text,
      previous_interaction_id: state.interactionId,
      screen_context: getActiveScreenName(),
      conversation_history: conversationHistory,
      attachment: attach
        ? {
            mime_type: attach.mime_type,
            data_base64: attach.data_base64,
          }
        : null,
    };

    try {
      var res = await authorizedStreamFetch(
        "/api/companies/" + encodeURIComponent(cid) + "/ai-copilot/chat/stream",
        payload
      );

      if (!res.ok) {
        var errJson = await res.json().catch(function () {
          return {};
        });
        throw new Error(errJson.error || "HTTP " + res.status);
      }

      var reader = res.body.getReader();
      var decoder = new TextDecoder("utf-8");
      var buffer = "";

      while (true) {
        var chunk = await reader.read();
        if (chunk.done) break;

        buffer += decoder.decode(chunk.value, { stream: true });

        var parts = buffer.split("\n\n");
        buffer = parts.pop() || "";

        for (var i = 0; i < parts.length; i++) {
          var block = parts[i].trim();
          if (!block.startsWith("data:")) continue;

          var jsonStr = block.slice(5).trim();
          if (!jsonStr) continue;

          var ev;
          try {
            ev = JSON.parse(jsonStr);
          } catch (_) {
            continue;
          }

          if (ev.type === "meta") {
            if (ev.interaction_id) {
              state.interactionId = ev.interaction_id;
            }
          if (ev.provider) {
            state.provider = ev.provider;
          }

          if (ev.model) {
            state.model = ev.model;
            var badge = document.getElementById("fscModelBadge");
            if (badge) {
              badge.textContent = ev.model;
              badge.title = "AI provider: " + (state.provider || "configured");
            }
          }
          } else if (ev.type === "tool_call") {
            assistantMsg.tools.push({
              name: ev.name,
              label: ev.label,
              done: false,
            });
            renderMessages();
          } else if (ev.type === "tool_result") {
            for (var j = assistantMsg.tools.length - 1; j >= 0; j--) {
              if (
                assistantMsg.tools[j].name === ev.name &&
                !assistantMsg.tools[j].done
              ) {
                assistantMsg.tools[j].done = true;
                break;
              }
            }
            renderMessages();
          } else if (ev.type === "delta" && ev.text) {
            assistantMsg.text += ev.text;
            renderMessages();
          } else if (ev.type === "done") {
            if (ev.interaction_id) {
              state.interactionId = ev.interaction_id;
            }
            if (ev.provider) {
              state.provider = ev.provider;
            }
            if (ev.model) {
              state.model = ev.model;
            }
          } else if (ev.type === "error") {
            throw new Error(ev.error || "AI Copilot streaming error");
          }
        }
      }
      // Flush any remaining UTF-8 bytes and process the final SSE event.
      buffer += decoder.decode();

      if (buffer.trim().startsWith("data:")) {
        var finalBlock = buffer.trim();
        var finalJson = finalBlock.slice(5).trim();

        if (finalJson) {
          try {
            var finalEvent = JSON.parse(finalJson);

            if (finalEvent.type === "delta" && finalEvent.text) {
              assistantMsg.text += finalEvent.text;
            } else if (finalEvent.type === "error") {
              throw new Error(finalEvent.error || "AI Copilot streaming error");
            }
          } catch (e) {
            if (e instanceof SyntaxError) {
              console.warn("[AI Copilot] Ignored incomplete final SSE event.");
            } else {
              throw e;
            }
          }
        }
      }
      if (!assistantMsg.text) {
        assistantMsg.text = "_No response returned._";
      }

      renderMessages();
    } catch (err) {
      var errorMessage =
        err && err.message ? err.message : "Request failed";

      assistantMsg.text = "**Error:** " + errorMessage;

      if (/API_KEY|provider.*not configured|not currently available/i.test(errorMessage)) {
        var setupWarn = document.getElementById("fscSetupWarn");
        if (setupWarn) {
          setupWarn.style.display = "block";
        }
      }

      renderMessages();
    } finally {
      setBusy(false);
    }
  }


  async function requestExecutiveBrief() {
    if (state.busy) return;
    var cid = getCid();
    if (!cid) {
      alert("Please select a company first.");
      return;
    }

    var preset = document.getElementById("fscBriefPreset").value || "ytd";
    state.messages.push({ role: "user", text: "Generate Executive Brief (" + preset + ")" });
    var assistantMsg = {
      role: "assistant",
      text: "",
      tools: [{ name: "brief", label: "Generating CFO Executive Brief", done: false }],
    };
    state.messages.push(assistantMsg);
    setBusy(true);
    renderMessages();

    try {
      var res = await window.apiFetch(
        "/api/companies/" + encodeURIComponent(cid) + "/ai-copilot/brief",
        {
          method: "POST",
          body: JSON.stringify({ preset: preset }),
        }
      );
      assistantMsg.tools[0].done = true;
      assistantMsg.briefPayload = res;
      renderMessages();
    } catch (err) {
      assistantMsg.tools[0].done = true;
      assistantMsg.text = "**Error:** " + (err && err.message ? err.message : "Brief generation failed");
      if (err && /(API_KEY|provider.*not configured|not currently available)/i.test(err.message || "")) {
        document.getElementById("fscSetupWarn").style.display = "block";
      }
      renderMessages();
    } finally {
      setBusy(false);
    }
  }

  ready(mountUI);
})();
