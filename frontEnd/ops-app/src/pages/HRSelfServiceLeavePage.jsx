import { useEffect, useRef, useState } from "react";
import {
  TriangleAlert,
  CheckCircle2,
  CalendarPlus,
  CalendarClock,
  X,
  Paperclip,
  FileText,
} from "lucide-react";

import { getCompanyId, opsApi, hrApi } from "../api/api";
import Shell from "../components/Shell";

// Employee-facing leave requester. Lives INSIDE My Self-Service — the
// org-wide leave workflow (approve / reject everybody's requests)
// remains on /hr/leave for the internal HR Office. Everything here is
// scoped to the signed-in employee: the backend ignores any
// employee_id the client could send and always uses the user's own
// employee record.
//
// Supporting documents: Sick Leave needs a sick note, Family
// Responsibility / Compassionate leave needs proof of the event
// (e.g. a death certificate). Proof-required types are flagged by HR
// in the leave-type setup (requires_document). Files can be attached
// when applying AND later from "My Leave Requests" (a sick note often
// only arrives after the employee is back at work).

const STATUS_FILTERS = [
  ["", "All"],
  ["draft", "Draft"],
  ["submitted", "Awaiting approval"],
  ["approved", "Approved"],
  ["rejected", "Rejected"],
  ["cancelled", "Cancelled"],
];

const EDITABLE_STATUSES = ["draft", "submitted"];

function fmtDate(value) {
  if (!value) return "—";
  const d = new Date(value);
  return Number.isNaN(d.getTime())
    ? value
    : d.toLocaleDateString(undefined, {
        day: "numeric",
        month: "short",
        year: "numeric",
      });
}

function fmtSize(bytes) {
  const n = Number(bytes || 0);
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}

export default function HRSelfServiceLeavePage() {
  const companyId = getCompanyId();
  const attachInputRef = useRef(null);

  const [session, setSession] = useState(null);
  const [dashboard, setDashboard] = useState(null);
  const [leaveTypes, setLeaveTypes] = useState([]);
  const [requests, setRequests] = useState([]);
  const [statusFilter, setStatusFilter] = useState("submitted");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  // Set when the self-service dashboard itself fails to load — e.g. a
  // non-owner user who is not linked to an employee record gets a 403
  // with an actionable message from the backend.
  const [loadError, setLoadError] = useState("");

  const [showForm, setShowForm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({
    leave_type_id: "",
    start_date: "",
    end_date: "",
    reason: "",
  });
  const [pendingFiles, setPendingFiles] = useState([]);

  // Per-row document actions on "My Leave Requests".
  const [docBusyId, setDocBusyId] = useState(null);
  const [attachTarget, setAttachTarget] = useState(null);

  const set = (k, v) => setForm(f => ({ ...f, [k]: v }));

  async function load() {
    setLoading(true);
    setError("");
    try {
      const ctx = await opsApi.session(companyId);
      setSession(ctx);

      // Entitlement balances + employee identity + length of service.
      // A signed-in owner / admin who is not on the payroll gets the
      // company-wide owner overview instead (employee: null); a
      // non-owner with no employee record gets a 403 here.
      let data = null;
      try {
        data = await hrApi.selfService(companyId);
        setDashboard(data);
        setLoadError("");
      } catch (dashErr) {
        setDashboard(null);
        setLoadError(
          dashErr.message || "Could not load your details."
        );
      }

      // Leave types HR Office configured for me (from my entitlement),
      // including which ones require proof documents. Only meaningful
      // when the viewer is linked to an employee record.
      if (data?.employee) {
        try {
          const types = await hrApi.selfServiceLeaveTypes(companyId);
          setLeaveTypes(types?.leave_types || []);
        } catch (_) {
          setLeaveTypes(
            (data?.leave_entitlement?.entitlements || []).map(e => ({
              id: e.leave_type_id,
              code: e.code,
              name: e.name,
              is_paid: e.is_paid,
              requires_document: e.requires_document,
            }))
          );
        }

        const lv = await hrApi.listLeaveRequests(companyId, {
          status: statusFilter || undefined,
        });
        setRequests(lv?.leave_requests || []);
      } else {
        setLeaveTypes([]);
        setRequests([]);
      }
    } catch (err) {
      setError(err.message || "Could not load your leave requests.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line
  }, [statusFilter]);

  // ── Documents ────────────────────────────────────────────────
  function rowDocs(row) {
    const docs = row.supporting_documents;
    if (Array.isArray(docs)) return docs;
    if (typeof docs === "string") {
      try {
        return JSON.parse(docs) || [];
      } catch {
        return [];
      }
    }
    return [];
  }

  async function downloadDoc(row, doc) {
    setError("");
    setMessage("");
    try {
      await hrApi.downloadLeaveDocument(
        companyId,
        row.id,
        doc.id,
        doc.file_name || "leave-document"
      );
    } catch (err) {
      setError(err.message || "Could not download the document.");
    }
  }

  async function removeDoc(row, doc) {
    setError("");
    setMessage("");
    setDocBusyId(`${row.id}:${doc.id}`);
    try {
      await hrApi.deleteLeaveDocument(companyId, row.id, doc.id);
      setMessage("Document removed.");
      load();
    } catch (err) {
      setError(err.message || "Could not remove the document.");
    } finally {
      setDocBusyId(null);
    }
  }

  function pickAttach(row) {
    setAttachTarget(row);
    if (attachInputRef.current) {
      attachInputRef.current.value = "";
      attachInputRef.current.click();
    }
  }

  async function onAttachChosen(e) {
    const files = Array.from(e.target.files || []);
    if (!attachTarget || files.length === 0) return;
    await uploadTo(attachTarget.id, files, "Documents attached.");
    setAttachTarget(null);
  }

  async function uploadTo(leaveId, files, okMessage) {
    setError("");
    setMessage("");
    setDocBusyId(leaveId);
    try {
      await hrApi.uploadLeaveDocuments(companyId, leaveId, files);
      setMessage(okMessage);
      load();
    } catch (err) {
      setError(err.message || "Could not upload the documents.");
    } finally {
      setDocBusyId(null);
    }
  }

  // ── Submit ───────────────────────────────────────────────────
  async function submit(e) {
    e.preventDefault();
    setError("");
    setMessage("");

    if (!form.leave_type_id) {
      setError("Choose a leave type.");
      return;
    }
    if (!form.start_date) {
      setError("Start date is required.");
      return;
    }

    const selectedType = leaveTypes.find(
      lt => String(lt.id) === String(form.leave_type_id)
    );
    if (
      selectedType?.requires_document &&
      pendingFiles.length === 0 &&
      !window.confirm(
        `${selectedType.name} normally requires a supporting document ` +
          `(e.g. ${selectedType.code === "SICK" ? "a sick note" : "a death certificate or other proof"}). ` +
          `Submit without one now? You can still attach it under ` +
          `My Leave Requests before HR reviews the request.`
      )
    ) {
      return;
    }

    setBusy(true);
    try {
      const created = await hrApi.createLeaveRequest(companyId, {
        leave_type_id: Number(form.leave_type_id),
        start_date: form.start_date,
        end_date: form.end_date || form.start_date,
        reason: form.reason,
      });

      const leaveId = created?.leave_request?.id;

      // Attach the chosen proof documents to the draft first, then
      // submit so the HR Office sees them in the approval queue.
      if (leaveId && pendingFiles.length > 0) {
        try {
          await hrApi.uploadLeaveDocuments(
            companyId,
            leaveId,
            pendingFiles
          );
        } catch (uploadErr) {
          // The request stays a draft — the employee can retry the
          // upload from My Leave Requests without re-typing anything.
          setError(
            `${uploadErr.message || "Could not upload the documents."} ` +
              `Your request was saved as a draft — open it under ` +
              `My Leave Requests to attach the documents and submit.`
          );
          setShowForm(false);
          setPendingFiles([]);
          setForm({
            leave_type_id: "",
            start_date: "",
            end_date: "",
            reason: "",
          });
          setStatusFilter("draft");
          load();
          return;
        }
      }

      if (leaveId) {
        await hrApi.submitLeaveRequest(companyId, leaveId);
      }

      setMessage("Leave request submitted for approval.");
      setShowForm(false);
      setPendingFiles([]);
      setForm({
        leave_type_id: "",
        start_date: "",
        end_date: "",
        reason: "",
      });
      load();
    } catch (err) {
      setError(err.message || "Could not submit your leave request.");
    } finally {
      setBusy(false);
    }
  }

  const entitlements = dashboard?.leave_entitlement?.entitlements || [];
  const service = dashboard?.leave_entitlement?.service || null;
  const emp = dashboard?.employee || {};

  const annualRow =
    entitlements.find(e => e.code === "ANNUAL") ||
    entitlements.find(e => Number(e.accumulated_days || 0) > 0) ||
    null;

  const selectedType = leaveTypes.find(
    lt => String(lt.id) === String(form.leave_type_id)
  );

  // Linked = the signed-in user maps to a payroll employee record.
  // Owners / admins who are not on the payroll get the company-wide
  // owner overview (employee: null) — there is no personal leave to
  // request for them here, so the page explains the two ways forward
  // instead of failing endpoints.
  const linked = Boolean(dashboard?.employee);
  const showLinkageHelp =
    (dashboard && !linked) ||
    (!dashboard && /not linked/i.test(loadError || ""));

  return (
    <Shell session={session} active="hr-self-service">
      <div className="page-head">
        <div>
          <h1>Request Leave</h1>
          <p className="muted">
            Submit your own leave requests, attach proof documents and
            track their approval.
          </p>
        </div>
        {linked && (
          <button
            className="btn btn-primary"
            onClick={() => setShowForm(true)}
          >
            <CalendarPlus size={16} /> New leave request
          </button>
        )}
      </div>

      {error && (
        <div className="alert alert-error">
          <TriangleAlert size={16} />
          <span>{error}</span>
        </div>
      )}

      {message && (
        <div className="alert alert-success">
          <CheckCircle2 size={16} />
          <span>{message}</span>
        </div>
      )}

      {showLinkageHelp && (
        <div className="hr-card">
          <div className="hr-card-body">
            <p>
              <strong>
                Your account is not linked to an employee record.
              </strong>{" "}
              {dashboard
                ? "You are seeing company-wide totals below (owner / administrator view) — there is no personal leave to request here."
                : "Personal leave, balances and documents are only available once your account is linked."}
            </p>
            <p className="muted leave-accumulated-note">
              Two ways forward:
              <br />
              1. To apply for leave for an employee, use{" "}
              <strong>HR → Leave Requests → New Request</strong> — the
              HR Office can file on anyone's behalf and attach proof
              documents there.
              <br />
              2. To get your own self-service leave, ask an
              administrator to set your user's{" "}
              <strong>employee_code</strong> to your payroll employee
              number — or make your login email match the email on your
              employee record.
            </p>
            {!dashboard && loadError && (
              <p className="muted">{loadError}</p>
            )}
          </div>
        </div>
      )}

      {dashboard?.ok && (
        <>
          {linked && (
            <div className="kpi-grid">
              <div className="kpi-card">
                <div className="kpi-icon">
                  <CalendarClock size={20} />
                </div>
                <div className="kpi-body">
                  <strong className="kpi-value">
                    {emp.first_name} {emp.last_name}
                  </strong>
                  <span className="kpi-label">{emp.employee_no}</span>
                </div>
              </div>

            <div className="kpi-card">
              <div className="kpi-icon">
                <CalendarClock size={20} />
              </div>
              <div className="kpi-body">
                <strong className="kpi-value">
                  {service
                    ? `${service.years}y ${service.months}m`
                    : "—"}
                </strong>
                <span className="kpi-label">
                  {service
                    ? `In service since ${fmtDate(service.start_date)}`
                    : "Length of service"}
                </span>
              </div>
            </div>

            {annualRow && (
              <div className="kpi-card">
                <div className="kpi-icon">
                  <CalendarPlus size={20} />
                </div>
                <div className="kpi-body">
                  <strong className="kpi-value">
                    {Number(
                      annualRow.accumulated_available_days || 0
                    )}
                  </strong>
                  <span className="kpi-label">
                    {annualRow.name} days accumulated since{" "}
                    {service
                      ? fmtDate(service.start_date)
                      : "first day of employment"}
                  </span>
                </div>
              </div>
            )}
            </div>
          )}

          <div className="hr-card">
            <div className="hr-card-head">
              <h3>
                {linked
                  ? "Leave Entitlement"
                  : "Company-wide leave totals (owner view)"}
              </h3>
            </div>
            <div className="hr-card-body">
              {entitlements.length === 0 ? (
                <p className="muted">No leave entitlement configured.</p>
              ) : (
                <table className="hr-table">
                  <thead>
                    <tr>
                      <th>Type</th>
                      <th>Opening</th>
                      <th>Taken</th>
                      <th>Pending</th>
                      <th>Closing</th>
                      <th>Accumulated</th>
                      <th>Proof</th>
                    </tr>
                  </thead>
                  <tbody>
                    {entitlements.map(en => (
                      <tr key={en.leave_type_id}>
                        <td>{en.name}</td>
                        <td>{en.opening_balance}</td>
                        <td>{en.taken_days}</td>
                        <td>{en.pending_days}</td>
                        <td><strong>{en.closing_balance}</strong></td>
                        <td>
                          {Number(en.accumulated_days || 0)} accrued ·{" "}
                          <strong>
                            {Number(
                              en.accumulated_available_days || 0
                            )}
                          </strong>{" "}
                          available
                        </td>
                        <td>
                          {en.requires_document ? (
                            <span className="hr-chip chip-doc-required">
                              Required
                            </span>
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {service && (
                <p className="muted leave-accumulated-note">
                  Accumulated = every leave day accrued since your first
                  day of employment ({fmtDate(service.start_date)}), less
                  all leave taken over the years — not just this leave
                  year.
                </p>
              )}
            </div>
          </div>
        </>
      )}

      {linked && (
        <div className="hr-card">
          <div className="hr-card-head">
            <h3>My Leave Requests</h3>
          </div>
        <div className="hr-card-body">
          <div className="hr-filter-row">
            <select
              value={statusFilter}
              onChange={e => setStatusFilter(e.target.value)}
            >
              {STATUS_FILTERS.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </div>

          {loading ? (
            <p className="muted">Loading…</p>
          ) : requests.length === 0 ? (
            <p className="muted">No leave requests in this status.</p>
          ) : (
            <table className="hr-table">
              <thead>
                <tr>
                  <th>Type</th>
                  <th>From</th>
                  <th>To</th>
                  <th>Days</th>
                  <th>Reason</th>
                  <th>Documents</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {requests.map(r => {
                  const docs = rowDocs(r);
                  const editable = EDITABLE_STATUSES.includes(r.status);
                  return (
                    <tr key={r.id}>
                      <td>
                        {r.leave_type_name || r.leave_type_code}
                        <div className="muted">
                          {r.leave_type_is_paid ? "Paid" : "Unpaid"}
                        </div>
                      </td>
                      <td>{fmtDate(r.date_from)}</td>
                      <td>{fmtDate(r.date_to || r.date_from)}</td>
                      <td>{r.days}</td>
                      <td className="hr-truncate">{r.reason || "—"}</td>
                      <td>
                        <div className="leave-docs">
                          {docs.map(doc => (
                            <span
                              className="leave-doc-chip"
                              key={doc.id}
                            >
                              <FileText size={13} />
                              <button
                                type="button"
                                onClick={() => downloadDoc(r, doc)}
                                title={`Download ${doc.file_name}`}
                              >
                                {doc.file_name}
                              </button>
                              {editable && (
                                <button
                                  type="button"
                                  className="leave-doc-remove"
                                  disabled={
                                    docBusyId === `${r.id}:${doc.id}`
                                  }
                                  onClick={() => removeDoc(r, doc)}
                                  title="Remove document"
                                >
                                  <X size={12} />
                                </button>
                              )}
                            </span>
                          ))}

                          {editable && (
                            <button
                              type="button"
                              className="btn btn-secondary hr-btn-sm"
                              disabled={docBusyId === String(r.id)}
                              onClick={() => pickAttach(r)}
                            >
                              <Paperclip size={13} />
                              {docs.length === 0
                                ? "Attach document"
                                : "Add more"}
                            </button>
                          )}

                          {!editable && docs.length === 0 && (
                            <span className="muted">None</span>
                          )}
                        </div>
                      </td>
                      <td>
                        <span className={`hr-chip chip-status-${r.status}`}>
                          {r.status}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}

          <p className="muted leave-accumulated-note">
            Proof documents (sick note, death certificate, …) can be
            attached when applying and added or downloaded later while
            the request is still a draft or awaiting approval.
          </p>
        </div>
      </div>
      )}

      {/* Hidden input used by per-row "Attach document" */}
      <input
        type="file"
        multiple
        accept=".pdf,.png,.jpg,.jpeg,.webp,.doc,.docx,.tif,.tiff"
        ref={attachInputRef}
        style={{ display: "none" }}
        onChange={onAttachChosen}
      />

      {showForm && (
        <div
          className="drawer-backdrop"
          onMouseDown={() => setShowForm(false)}
        >
          <aside
            className="request-drawer"
            onMouseDown={e => e.stopPropagation()}
          >
            <header className="drawer-header">
              <div>
                <span className="eyebrow dark">MY SELF-SERVICE</span>
                <h2>Request leave</h2>
              </div>

              <button
                type="button"
                className="icon-btn"
                onClick={() => setShowForm(false)}
              >
                <X size={18} />
              </button>
            </header>

            <form className="drawer-form" onSubmit={submit}>
              <label>Leave type</label>

              <select
                value={form.leave_type_id}
                onChange={e => set("leave_type_id", e.target.value)}
                required
              >
                <option value="">Select leave type</option>
                {leaveTypes.map(lt => (
                  <option key={lt.id} value={lt.id}>
                    {lt.name}
                    {lt.is_paid === false ? " (unpaid)" : ""}
                    {lt.requires_document ? " — proof required" : ""}
                  </option>
                ))}
              </select>

              {selectedType?.requires_document && (
                <div className="alert alert-info leave-proof-hint">
                  <Paperclip size={15} />
                  <span>
                    <strong>{selectedType.name}</strong> requires a
                    supporting document —{" "}
                    {selectedType.code === "SICK"
                      ? "attach a sick note (medical certificate)."
                      : selectedType.code === "BEREAVEMENT"
                      ? "attach a death certificate."
                      : "attach proof of the event (e.g. death or birth certificate)."}
                  </span>
                </div>
              )}

              <div className="two-col">
                <div>
                  <label>Start date</label>
                  <input
                    type="date"
                    value={form.start_date}
                    onChange={e => set("start_date", e.target.value)}
                    required
                  />
                </div>
                <div>
                  <label>End date</label>
                  <input
                    type="date"
                    value={form.end_date}
                    onChange={e => set("end_date", e.target.value)}
                  />
                </div>
              </div>

              <label>Reason</label>

              <textarea
                rows="5"
                value={form.reason}
                onChange={e => set("reason", e.target.value)}
                placeholder="Briefly tell HR why you need this leave…"
              />

              <label>
                Supporting documents{" "}
                {selectedType?.requires_document ? (
                  <span className="leave-doc-required-star">*</span>
                ) : (
                  <span className="muted">(optional)</span>
                )}
              </label>

              <input
                type="file"
                multiple
                accept=".pdf,.png,.jpg,.jpeg,.webp,.doc,.docx,.tif,.tiff"
                onChange={e =>
                  setPendingFiles(Array.from(e.target.files || []))
                }
              />

              <p className="inquiry-hint">
                PDF or photo (max 10 MB each) — sick note, death
                certificate, clinic card…
              </p>

              {pendingFiles.length > 0 && (
                <div className="leave-docs leave-docs-form">
                  {pendingFiles.map((f, i) => (
                    <span className="leave-doc-chip" key={`${f.name}-${i}`}>
                      <FileText size={13} />
                      <span>{f.name}</span>
                      <small>{fmtSize(f.size)}</small>
                      <button
                        type="button"
                        className="leave-doc-remove"
                        onClick={() =>
                          setPendingFiles(list =>
                            list.filter((_, idx) => idx !== i)
                          )
                        }
                        title="Remove"
                      >
                        <X size={12} />
                      </button>
                    </span>
                  ))}
                </div>
              )}

              <div className="drawer-actions">
                <button
                  type="button"
                  className="ghost-btn"
                  onClick={() => setShowForm(false)}
                >
                  Cancel
                </button>

                <button type="submit" className="primary-btn" disabled={busy}>
                  {busy ? "Submitting…" : "Submit for approval"}
                </button>
              </div>
            </form>
          </aside>
        </div>
      )}
    </Shell>
  );
}
