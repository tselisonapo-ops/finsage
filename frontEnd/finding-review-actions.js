/*!
 * finding-review-actions.js — FinSage AI Audit Intelligence
 * Wires the AI Findings modal footer buttons to the existing backend:
 *
 *   POST /api/companies/{cid}/ai-audit/findings/{fid}/review
 *        body: { engagement_id, action, notes?, missing_evidence?, assigned_to?, conclusion? }
 *        actions: accept | reject | needs_evidence | escalate | assign | conclude | note
 *   POST /api/companies/{cid}/ai-audit/findings/{fid}/convert-risk        -> { audit_risk_id }
 *   POST /api/companies/{cid}/ai-audit/findings/{fid}/convert-procedures  -> { procedure_ids }
 *   POST /api/companies/{cid}/ai-audit/findings/{fid}/workpaper           -> { workpaper_id }
 *
 * Zero dependencies. Works with dynamically rendered modals via event
 * delegation — you do NOT have to touch your modal render code.
 *
 * Quick start (drop into practitionersidebar/practitionerdashboard.html):
 *   <script src="/finding-review-actions.js"></script>
 *   <script>
 *     AIReview.configure({ companyId: 8, engagementId: 23 });  // or functions
 *   </script>
 *
 * How the finding id is resolved (first match wins):
 *   1. data-review-action / data-finding-id attributes (see INTEGRATION.md)
 *   2. closest() / querySelector('[data-finding-id]') around the clicked button
 *   3. AIReview.setFinding(row) — call this when you open the modal
 *   4. window.__aiFinding / window.currentFinding
 *   5. hidden input[name="finding_id"] inside the modal
 *   6. title match: the modal heading "Finding: <title>" is matched against
 *      GET /ai-audit/findings (engagement_id-aware) — zero-integration path
 *
 * Events fired on the document (so your list code can refresh):
 *   "ai-finding:reviewed"   detail: { finding, action, result }
 *   "ai-finding:converted"  detail: { finding, kind, result }
 *   "ai-finding:history"    detail: { finding, history, evidence, root }
 */
(function () {
  "use strict";

  var REVIEW_URL = function (cid, fid) {
    return "/api/companies/" + cid + "/ai-audit/findings/" + fid + "/review";
  };
  var DETAIL_URL = function (cid, fid) {
    return "/api/companies/" + cid + "/ai-audit/findings/" + fid;
  };
  var CONVERTS = {
    convert_risk: "/convert-risk",
    convert_procedures: "/convert-procedures",
    workpaper: "/workpaper"
  };

  /* button label -> action key (normalized: lowercase, arrows/dashes stripped) */
  var LABEL_ACTIONS = [
    ["accept", "accept"],
    ["accept finding", "accept"],
    ["reject", "reject"],
    ["dismiss", "reject"],
    ["needs evidence", "needs_evidence"],
    ["need evidence", "needs_evidence"],
    ["needs_evidence", "needs_evidence"],
    ["request evidence", "needs_evidence"],
    ["escalate", "escalate"],
    ["assign", "assign"],
    ["conclude", "conclude"],
    ["risk register", "convert_risk"],
    ["to risk register", "convert_risk"],
    ["convert to risk", "convert_risk"],
    ["procedures", "convert_procedures"],
    ["generate procedures", "convert_procedures"],
    ["workpaper", "workpaper"],
    ["generate workpaper", "workpaper"]
  ];

  var CONFIRMS = {
    accept: "Mark this finding as ACCEPTED?\nThis is recorded in the append-only review history.",
    convert_risk: "Convert this finding into a formal Audit Risk Register entry?",
    convert_procedures: "Generate suggested audit procedures from this finding?",
    workpaper: "Generate a draft working paper for this finding?"
  };

  var cfg = {
    companyId: null,          // number | () => number
    engagementId: null,       // number | () => number  (fallback; row value wins)
    resolveFinding: null,     // (clickedEl) => finding object | id | null
    headers: null,            // () => extra headers (auth bearer / csrf)
    baseUrl: "",              // API base; "" = same origin
    onReviewed: null,         // (finding, action) => void
    onConverted: null,        // (finding, kind, result) => void
    confirmActions: true,     // false to skip window.confirm prompts
    debug: false
  };

  var lastSetFinding = null;   // set via AIReview.setFinding()
  var inFlight = new Set();    // submissions currently in progress

  /* ── small utils ──────────────────────────────────────────────────────── */
  function norm(text) {
    return String(text == null ? "" : text)
      .replace(/[\u2192\u21d2\u25b6>]+/g, " ")   // arrows / "→"
      .replace(/[_\-\u2013\u2014]+/g, " ")
      .replace(/\s+/g, " ")
      .trim().toLowerCase();
  }
  function val(v) { try { return (typeof v === "function") ? v() : v; } catch (e) { return null; } }
  function num(v) {
    var n = parseInt(v, 10);
    return isNaN(n) ? null : n;
  }
  function log() {
    if (cfg.debug || (typeof localStorage !== "undefined" &&
        localStorage.getItem("aiReviewDebug") === "1")) {
      console.log.apply(console, ["[AIReview]"].concat([].slice.call(arguments)));
    }
  }

  /* ── UI: toast + prompt dialog (inline styles, no CSS deps) ───────────── */
  function toast(message, kind, sticky) {
    var wrap = document.getElementById("ai-review-toasts");
    if (!wrap) {
      wrap = document.createElement("div");
      wrap.id = "ai-review-toasts";
      wrap.setAttribute("style",
        "position:fixed;top:16px;right:16px;z-index:99999;display:flex;" +
        "flex-direction:column;gap:8px;max-width:420px;font-family:inherit;");
      document.body.appendChild(wrap);
    }
    var el = document.createElement("div");
    var bg = kind === "error" ? "#b3261e" : (kind === "info" ? "#1d4ed8" : "#1b7f4d");
    el.setAttribute("style",
      "background:" + bg + ";color:#fff;padding:10px 14px;border-radius:8px;" +
      "font-size:13px;line-height:1.45;box-shadow:0 4px 14px rgba(0,0,0,.25);" +
      "word-break:break-word;white-space:pre-wrap;");
    el.textContent = message;
    wrap.appendChild(el);
    var ttl = sticky ? 9000 : (kind === "error" ? 8000 : 3800);
    setTimeout(function () { el.remove(); }, ttl);
  }

  function askDialog(opts) {
    /* opts: {title, message, placeholder, required, initial, multiline, okLabel}
       -> Promise<string|null> */
    return new Promise(function (resolve) {
      var overlay = document.createElement("div");
      overlay.className = "ai-review-dialog";
      overlay.setAttribute("style",
        "position:fixed;inset:0;z-index:100000;background:rgba(15,23,42,.45);" +
        "display:flex;align-items:center;justify-content:center;");
      var box = document.createElement("div");
      box.setAttribute("style",
        "background:#fff;border-radius:12px;padding:18px;width:min(460px,92vw);" +
        "box-shadow:0 12px 40px rgba(0,0,0,.3);font-family:inherit;");
      var h = document.createElement("div");
      h.textContent = opts.title || "AI Finding review";
      h.setAttribute("style", "font-size:15px;font-weight:700;margin-bottom:6px;color:#0f172a;");
      var m = document.createElement("div");
      m.textContent = opts.message || "";
      m.setAttribute("style", "font-size:13px;color:#475569;margin-bottom:10px;white-space:pre-wrap;");
      var input = opts.multiline ? document.createElement("textarea") : document.createElement("input");
      input.setAttribute("style",
        "width:100%;box-sizing:border-box;padding:8px 10px;border:1px solid #cbd5e1;" +
        "border-radius:8px;font-size:13px;font-family:inherit;" +
        (opts.multiline ? "min-height:88px;resize:vertical;" : ""));
      if (opts.placeholder) input.placeholder = opts.placeholder;
      if (opts.initial) input.value = opts.initial;
      var err = document.createElement("div");
      err.setAttribute("style", "color:#b3261e;font-size:12px;min-height:16px;margin-top:6px;");
      var row = document.createElement("div");
      row.setAttribute("style", "display:flex;justify-content:flex-end;gap:8px;margin-top:10px;");
      var cancel = document.createElement("button");
      cancel.textContent = "Cancel";
      cancel.setAttribute("style", "padding:7px 14px;border-radius:8px;border:1px solid #cbd5e1;" +
        "background:#fff;cursor:pointer;font-size:13px;");
      var ok = document.createElement("button");
      ok.textContent = opts.okLabel || "Submit";
      ok.setAttribute("style", "padding:7px 14px;border-radius:8px;border:none;cursor:pointer;" +
        "background:#1d4ed8;color:#fff;font-size:13px;");
      row.appendChild(cancel); row.appendChild(ok);
      box.appendChild(h); box.appendChild(m); box.appendChild(input); box.appendChild(err);
      box.appendChild(row);
      overlay.appendChild(box);
      document.body.appendChild(overlay);
      setTimeout(function () { input.focus(); }, 30);

      function close(result) { overlay.remove(); resolve(result); }
      cancel.addEventListener("click", function () { close(null); });
      overlay.addEventListener("click", function (e) { if (e.target === overlay) close(null); });
      function submit() {
        var v = input.value.trim();
        if (opts.required && !v) {
          err.textContent = (opts.requiredMessage || "This field is required.");
          input.focus();
          return;
        }
        close(v);
      }
      ok.addEventListener("click", submit);
      input.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && (!opts.multiline || e.ctrlKey)) { e.preventDefault(); submit(); }
        if (e.key === "Escape") close(null);
      });
    });
  }

  /* ── finding context resolution ───────────────────────────────────────── */
  function modalRoot(el) {
    return el.closest('[data-finding-modal],[role="dialog"],.modal,.modal-content,' +
                      '.modal-dialog,.dialog,[data-finding-id]') || null;
  }
  function idFromDom(root) {
    if (!root) return null;
    if (root.dataset) {
      var v = root.dataset.findingId || root.dataset.finding || root.dataset.id;
      if (num(v)) return num(v);
    }
    var el = root.querySelector && root.querySelector("[data-finding-id],[data-finding]");
    if (el) {
      var v2 = el.dataset.findingId || el.dataset.finding;
      if (num(v2)) return num(v2);
    }
    var hidden = root.querySelector && root.querySelector('input[name="finding_id"]');
    if (hidden && num(hidden.value)) return num(hidden.value);
    return null;
  }
  function titleFromDom(root) {
    var scope = root || document;
    var h = scope.querySelector("[data-finding-title]");
    if (h && h.dataset && h.dataset.findingTitle) return h.dataset.findingTitle;
    var cand = scope.querySelector(".modal-title,h1,h2,h3,.finding-title");
    var text = cand ? cand.textContent : "";
    text = text.replace(/^\s*finding\s*:\s*/i, "").trim();
    return text || null;
  }
  function globalsFinding() {
    var g = typeof window !== "undefined" ? window : {};
    return g.__aiFinding || g.currentFinding || g.__currentFinding || null;
  }
  function findCtx(el) {
    /* returns {id, finding, root, title} — never throws */
    var root = modalRoot(el);
    var viaCfg = null;
    try { viaCfg = cfg.resolveFinding ? cfg.resolveFinding(el) : null; }
    catch (e) { log("resolveFinding hook error", e); }
    var direct = (viaCfg && typeof viaCfg === "object" && num(viaCfg.id)) ? viaCfg
               : globalsFinding() || lastSetFinding || null;
    if (direct && num(direct.id)) return { id: num(direct.id), finding: direct, root: root };
    var id = (typeof viaCfg === "number" && viaCfg) || idFromDom(root);
    if (id) return { id: id, finding: null, root: root };
    return { id: null, finding: null, root: root, title: titleFromDom(root) };
  }

  /* ── API ──────────────────────────────────────────────────────────────── */
  function apiHeaders() {
    var h = { "Content-Type": "application/json" };
    var extra = val(cfg.headers);
    if (extra && typeof extra === "object") {
      for (var k in extra) { if (extra[k]) h[k] = extra[k]; }
    }
    return h;
  }
  function parseJson(res) {
    try { return res.json(); } catch (e) { return Promise.resolve({}); }
  }
  function apiPost(path, body) {
    return fetch(cfg.baseUrl + path, {
      method: "POST",
      headers: apiHeaders(),
      credentials: "same-origin",
      body: JSON.stringify(body || {})
    }).then(function (res) {
      return Promise.resolve(parseJson(res)).then(function (data) {
        if (!res.ok) {
          var msg = (data && (data.error || data.message)) ||
                    ("HTTP " + res.status + " " + res.statusText);
          var err = new Error(msg);
          err.status = res.status;
          err.body = data;
          throw err;
        }
        return data;
      });
    });
  }
  function apiGet(path) {
    return fetch(cfg.baseUrl + path, {
      method: "GET",
      headers: apiHeaders(),
      credentials: "same-origin"
    }).then(function (res) {
      return Promise.resolve(parseJson(res)).then(function (data) {
        if (!res.ok) {
          throw new Error((data && (data.error || data.message)) ||
                          ("HTTP " + res.status + " " + res.statusText));
        }
        return data;
      });
    });
  }
  function listFindings(engagementId) {
    var cid = num(val(cfg.companyId));
    if (!cid) return Promise.reject(new Error(
      "AIReview: companyId is not configured. Call AIReview.configure({companyId: <id>})."));
    var q = "?engagement_id=" + (engagementId || "") + "&limit=500";
    return apiGet("/api/companies/" + cid + "/ai-audit/findings" + q)
      .then(function (d) { return (d && d.findings) || []; });
  }

  function engIdFor(finding) {
    return num(finding && finding.engagement_id) || num(val(cfg.engagementId)) || null;
  }

  /* resolve the finding id, using the API list as fallback when only the
     modal title is available (zero-integration path) */
  function resolveId(ctx) {
    if (ctx.id) return Promise.resolve(ctx);
    var eid = engIdFor(lastSetFinding || globalsFinding()) || num(val(cfg.engagementId));
    return listFindings(eid).then(function (rows) {
      var t = norm(ctx.title);
      if (!t) throw new Error(
        "AIReview: could not determine which finding this modal shows. Add " +
        "data-finding-id=\"<id>\" to the modal container or call AIReview.setFinding(row) when opening it.");
      var hit = null;
      for (var i = 0; i < rows.length; i++) {
        var rt = norm(rows[i].title);
        if (rt === t || rt.indexOf(t) === 0 || t.indexOf(rt) === 0) { hit = rows[i]; break; }
      }
      if (!hit) throw new Error(
        "AIReview: no finding on this engagement matches the modal title \"" + ctx.title +
        "\". Add data-finding-id=\"<id>\" to the modal or call AIReview.setFinding(row).");
      ctx.id = num(hit.id);
      ctx.finding = hit;
      return ctx;
    });
  }

  /* ── action implementations ───────────────────────────────────────────── */
  function postReview(ctx, action, payload) {
    var cid = num(val(cfg.companyId));
    var fid = ctx.id;
    var eid = engIdFor(ctx.finding);
    if (!cid) return Promise.reject(new Error(
      "AIReview: companyId is not configured. Call AIReview.configure({companyId: <id>})."));
    if (!eid) return Promise.reject(new Error(
      "AIReview: engagement_id unknown — pass it in configure() or keep the finding row (row.engagement_id)."));
    if (inFlight.has(fid)) {
      return Promise.reject(new Error("A review action is already being submitted for this finding."));
    }
    inFlight.add(fid);
    var body = Object.assign({ engagement_id: eid, action: action }, payload || {});
    return apiPost(REVIEW_URL(cid, fid), body).then(function (data) {
      inFlight.delete(fid);
      var updated = (data && data.finding) ||
                    Object.assign({}, ctx.finding || {}, body, { review_status: action === "reject" ? "rejected" : action === "accept" ? "accepted" : action });
      applyStatusChange(ctx.root, updated, action);
      document.dispatchEvent(new CustomEvent("ai-finding:reviewed", {
        detail: { finding: updated, action: action, result: data }
      }));
      if (typeof cfg.onReviewed === "function") { try { cfg.onReviewed(updated, action); } catch (e) {} }
      return updated;
    }).catch(function (e) {
      inFlight.delete(fid);
      throw e;
    });
  }
  function postConvert(ctx, kind) {
    var cid = num(val(cfg.companyId));
    var fid = ctx.id;
    var eid = engIdFor(ctx.finding);
    if (!cid) return Promise.reject(new Error(
      "AIReview: companyId is not configured. Call AIReview.configure({companyId: <id>})."));
    if (!eid) return Promise.reject(new Error("AIReview: engagement_id unknown."));
    var guard = fid + ":" + kind;
    if (inFlight.has(guard)) return Promise.reject(new Error("This conversion is already being submitted."));
    inFlight.add(guard);
    return apiPost("/api/companies/" + cid + "/ai-audit/findings/" + fid + CONVERTS[kind],
                   { engagement_id: eid })
      .then(function (data) {
        inFlight.delete(guard);
        var updated = Object.assign({}, ctx.finding || {}, { id: fid });
        document.dispatchEvent(new CustomEvent("ai-finding:converted", {
          detail: { finding: updated, kind: kind, result: data }
        }));
        if (typeof cfg.onConverted === "function") { try { cfg.onConverted(updated, kind, data); } catch (e) {} }
        return data;
      }).catch(function (e) {
        inFlight.delete(guard);
        throw e;
      });
  }

  var EXECUTORS = {
    accept: function (ctx) {
      return maybeConfirm("accept").then(function (go) {
        if (!go) return null;
        return postReview(ctx, "accept").then(function (f) {
          toast("Finding #" + ctx.id + " accepted — recorded in review history.", "ok");
          return f;
        });
      });
    },
    reject: function (ctx) {
      return askDialog({
        title: "Reject finding #" + ctx.id,
        message: "A rejection reason is REQUIRED by the backend\n(POST .../review body: {action:'reject', notes:'...'}).",
        placeholder: "Why is this finding rejected / not a risk? (required)",
        required: true,
        requiredMessage: "The backend refuses a rejection without a reason — please enter one.",
        multiline: true,
        okLabel: "Reject finding"
      }).then(function (notes) {
        if (notes == null) return null;
        return postReview(ctx, "reject", { notes: notes }).then(function (f) {
          toast("Finding #" + ctx.id + " rejected — reason saved to review notes.", "ok");
          return f;
        });
      });
    },
    needs_evidence: function (ctx) {
      return askDialog({
        title: "Request evidence for finding #" + ctx.id,
        message: "State what is missing (optional — left blank, the finding's existing missing_evidence is kept).",
        placeholder: "e.g. client certificates for P3; board approval for variation orders",
        multiline: true,
        okLabel: "Mark needs evidence"
      }).then(function (missing) {
        if (missing == null) return null;
        return postReview(ctx, "needs_evidence",
          missing ? { missing_evidence: missing, notes: missing } : {})
          .then(function (f) {
            toast("Finding #" + ctx.id + " marked as NEEDS EVIDENCE.", "ok");
            return f;
          });
      });
    },
    escalate: function (ctx) {
      return askDialog({
        title: "Escalate finding #" + ctx.id,
        message: "Optional note for the escalation (partner / manager review).",
        placeholder: "e.g. exceeds clearly trivial threshold — partner attention required",
        multiline: true,
        okLabel: "Escalate"
      }).then(function (notes) {
        if (notes == null) return null;
        return postReview(ctx, "escalate", notes ? { notes: notes } : {}).then(function (f) {
          toast("Finding #" + ctx.id + " ESCALATED.", "ok");
          return f;
        });
      });
    },
    assign: function (ctx) {
      return askDialog({
        title: "Assign finding #" + ctx.id,
        message: "User id of the team member who will investigate (required by the backend).",
        placeholder: "user id, e.g. 12",
        required: true,
        requiredMessage: "assigned_to (a numeric user id) is required.",
        okLabel: "Assign"
      }).then(function (v) {
        if (v == null) return null;
        var uid = num(v);
        if (!uid) { toast("assigned_to must be a numeric user id.", "error"); return null; }
        return postReview(ctx, "assign", { assigned_to: uid }).then(function (f) {
          toast("Finding #" + ctx.id + " assigned to user " + uid + ".", "ok");
          return f;
        });
      });
    },
    conclude: function (ctx) {
      return askDialog({
        title: "Conclude finding #" + ctx.id,
        message: "Documented audit conclusion (required). The finding is marked accepted.",
        placeholder: "e.g. Difference fully explained by approved variation order VO-7; no further action.",
        required: true,
        requiredMessage: "A conclusion is required.",
        multiline: true,
        okLabel: "Record conclusion"
      }).then(function (conclusion) {
        if (conclusion == null) return null;
        return postReview(ctx, "conclude", { conclusion: conclusion }).then(function (f) {
          toast("Conclusion recorded for finding #" + ctx.id + ".", "ok");
          return f;
        });
      });
    },
    convert_risk: function (ctx) {
      return maybeConfirm("convert_risk").then(function (go) {
        if (!go) return null;
        return postConvert(ctx, "convert_risk").then(function (data) {
          toast("Finding #" + ctx.id + " added to the Audit Risk Register" +
            (data && data.audit_risk_id ? " (risk id " + data.audit_risk_id + ")" : "") + ".", "ok");
          return data;
        });
      });
    },
    convert_procedures: function (ctx) {
      return maybeConfirm("convert_procedures").then(function (go) {
        if (!go) return null;
        return postConvert(ctx, "convert_procedures").then(function (data) {
          var n = data && data.procedure_ids ? data.procedure_ids.length : 0;
          toast(n + " audit procedure(s) generated for finding #" + ctx.id + ".", "ok");
          return data;
        });
      });
    },
    workpaper: function (ctx) {
      return maybeConfirm("workpaper").then(function (go) {
        if (!go) return null;
        return postConvert(ctx, "workpaper").then(function (data) {
          toast("Draft workpaper created" +
            (data && data.workpaper_id ? " (workpaper id " + data.workpaper_id + ")" : "") +
            " for finding #" + ctx.id + ".", "ok");
          return data;
        });
      });
    },
    note: function (ctx) {
      return askDialog({
        title: "Add note to finding #" + ctx.id,
        message: "Appends to the review history without changing the status.",
        multiline: true,
        okLabel: "Save note"
      }).then(function (notes) {
        if (notes == null) return null;
        return postReview(ctx, "note", { notes: notes }).then(function (f) {
          toast("Note added to finding #" + ctx.id + ".", "ok");
          return f;
        });
      });
    }
  };

  function maybeConfirm(key) {
    if (!cfg.confirmActions || typeof window.confirm !== "function") return Promise.resolve(true);
    return Promise.resolve(window.confirm(CONFIRMS[key] || "Proceed?"));
  }

  /* ── DOM feedback ─────────────────────────────────────────────────────── */
  var STATUS_LABELS = {
    unreviewed: "unreviewed", accepted: "accepted", rejected: "rejected",
    needs_evidence: "needs evidence", escalated: "escalated", converted: "converted"
  };
  /* Container-safe chip update: elements carrying data-review-status are not
     always leaf chips — modal roots and table rows use the same attribute as a
     STATE marker. Writing textContent to a container would wipe its subtree,
     so only leaf elements get their text replaced; containers keep their
     children and are only re-labelled via the attribute. */
  function setChip(el, status) {
    el.setAttribute("data-review-status", status);
    if (!el.children.length) el.textContent = STATUS_LABELS[status] || status;
  }
  function applyStatusChange(root, finding, action) {
    var status = (finding && finding.review_status) || STATUS_LABELS[action] || action;
    var i, chips;
    /* 1. inside the open modal — every status chip belongs to this finding */
    if (root) {
      chips = root.querySelectorAll("[data-review-status]");
      for (i = 0; i < chips.length; i++) setChip(chips[i], status);
      if (root.dataset) root.dataset.reviewStatus = status;
    }
    /* 2. list rows bound to THIS finding only (never a document-wide sweep,
          which would re-label unrelated rows' chips) */
    var rows = document.querySelectorAll(
      '[data-finding-id="' + ((finding && finding.id) || "") + '"]');
    for (i = 0; i < rows.length; i++) {
      if (rows[i] === root) continue;
      chips = rows[i].querySelectorAll("[data-review-status]");
      for (var k = 0; k < chips.length; k++) setChip(chips[k], status);
      if (rows[i].dataset) rows[i].dataset.reviewStatus = status;
    }
  }
  function setBusy(el, root, busy) {
    var scope = root || document;
    var btns = scope.querySelectorAll("button,[role=button]");
    for (var i = 0; i < btns.length; i++) {
      var b = btns[i];
      if (b.closest("#ai-review-toasts") || b.closest(".ai-review-dialog")) continue;
      if (!b.dataset.aiReviewLabel) b.dataset.aiReviewLabel = b.textContent;
      b.disabled = busy;
      b.style.opacity = busy ? ".6" : "";
      /* Only swap the label on LEAF buttons — buttons containing icon spans
         would lose their icons if we replaced textContent. */
      if (b.children.length === 0) {
        if (busy && b === el) b.textContent = "Working\u2026";
        else b.textContent = b.dataset.aiReviewLabel;
      }
    }
  }

  /* ── click routing (event delegation) ─────────────────────────────────── */
  function actionFromButton(btn) {
    var declared = btn.getAttribute("data-review-action");
    if (!declared) {
      var owner = btn.closest("[data-review-action]");
      if (owner) declared = owner.getAttribute("data-review-action");
    }
    if (declared) {
      var a = norm(declared).replace(/\s+/g, "_");
      if (EXECUTORS[a]) return a;
    }
    var label = norm(btn.textContent || "");
    if (!label) return null;
    for (var i = 0; i < LABEL_ACTIONS.length; i++) {
      if (label === LABEL_ACTIONS[i][0]) return LABEL_ACTIONS[i][1];
    }
    return null;
  }
  function onClick(ev) {
    var el = ev.target && ev.target.closest
      ? ev.target.closest("button,[role=button],a,.btn") : null;
    if (!el || el.disabled) return;
    var action = actionFromButton(el);
    if (!action) return;
    var ctx = findCtx(el);
    /* Refuse to act when the finding context cannot be determined — avoids
       hijacking unrelated "Accept"-style buttons elsewhere in the app. */
    if (!ctx || (!ctx.id && !ctx.title && !lastSetFinding && !globalsFinding())) {
      log("ignored click (no finding context)", action, el);
      return;
    }
    log("click", action, ctx);
    ev.preventDefault();
    ev.stopPropagation();
    var root = ctx.root;
    resolveId(ctx).then(function (c2) {
      setBusy(el, root, true);
      return EXECUTORS[action](c2).catch(function (err) {
        console.error("[AIReview]", action, "failed:", err);
        toast("AI finding review failed (" + action + "):\n" + (err && err.message || err), "error");
      }).then(function (res) { setBusy(el, root, false); return res; });
    }).catch(function (err) {
      console.error("[AIReview]", err);
      toast("AI finding review: " + (err && err.message || err), "error");
    });
  }

  /* ── public API ───────────────────────────────────────────────────────── */
  var AIReview = {
    configure: function (opts) {
      if (!opts) return;
      for (var k in opts) { if (opts.hasOwnProperty(k)) cfg[k] = opts[k]; }
      log("configured");
    },
    setFinding: function (finding) { lastSetFinding = finding || null; },
    clearFinding: function () { lastSetFinding = null; },
    execute: function (action, finding, root) {
      if (!EXECUTORS[action]) throw new Error("Unknown AIReview action: " + action);
      var ctx = {
        id: num(finding && finding.id),
        finding: finding || lastSetFinding,
        root: root || null,
        title: finding && finding.title
      };
      return resolveId(ctx).then(function (c2) { return EXECUTORS[action](c2); });
    },
    refreshHistory: function (findingId, root) {
      var cid = num(val(cfg.companyId));
      if (!cid || !findingId) return Promise.resolve(null);
      return apiGet(DETAIL_URL(cid, findingId)).then(function (d) {
        document.dispatchEvent(new CustomEvent("ai-finding:history", {
          detail: { finding: d && d.finding, history: (d && d.review_history) || [],
                    evidence: (d && d.evidence) || [], root: root || null }
        }));
        return d;
      });
    },
    actions: Object.keys(EXECUTORS),
    _config: function () { return cfg; }
  };

  document.addEventListener("click", onClick, true); /* capture phase: beats dead handlers */

  window.AIReview = AIReview;
})();
