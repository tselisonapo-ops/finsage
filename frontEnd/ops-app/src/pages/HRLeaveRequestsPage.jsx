import { useEffect, useRef, useState } from "react";
import {
  TriangleAlert,
  Plus,
  CheckCircle2,
  XCircle,
  ChevronRight,
  Paperclip,
  FileText,
  X,
} from "lucide-react";

import { getCompanyId, opsApi, hrApi, hasPermission } from "../api/api";
import Shell from "../components/Shell";

const LEAVE_TYPES_FALLBACK = [
  { id: 1, code: "ANNUAL", name: "Annual Leave", is_paid: true },
  { id: 2, code: "SICK", name: "Sick Leave", is_paid: true },
  { id: 3, code: "FAMILY", name: "Family Responsibility", is_paid: true },
  { id: 4, code: "UNPAID", name: "Unpaid Leave", is_paid: false },
];

// Leave requests can carry proof documents (sick note, death
// certificate, …) uploaded by the employee from My Self-Service. The
// HR Office reviews them here and can also upload on an employee's
// behalf (e.g. a scanned paper sick note handed in at the office).
const DOC_EDITABLE_STATUSES = ["draft", "submitted"];

export default function HRLeaveRequestsPage() {
  const companyId = getCompanyId();

  const [session, setSession] = useState(null);
  const [employees, setEmployees] = useState([]);
  const [leaveTypes, setLeaveTypes] = useState(LEAVE_TYPES_FALLBACK);
  const [requests, setRequests] = useState([]);
  const [statusFilter, setStatusFilter] = useState("submitted");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState({
    employee_id: "",
    leave_type_id: "",
    start_date: "",
    end_date: "",
    reason: "",
  });

  // Deciding leave is an HR Office duty.
  const canDecideLeave = hasPermission(session, "hr.leave.decide");

  const attachInputRef = useRef(null);
  const [attachTarget, setAttachTarget] = useState(null);
  const [docBusyId, setDocBusyId] = useState(null);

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
    setError("");
    setMessage("");
    setDocBusyId(String(attachTarget.id));
    try {
      await hrApi.uploadLeaveDocuments(
        companyId,
        attachTarget.id,
        files
      );
      setMessage("Document attached to the leave request.");
      load();
    } catch (err) {
      setError(err.message || "Could not upload the document.");
    } finally {
      setDocBusyId(null);
      setAttachTarget(null);
    }
  }

  async function load() {
    setLoading(true);
    setError("");
    try {
      const ctx = await opsApi.session(companyId);
      setSession(ctx);

      const [emp, lv] = await Promise.all([
        hrApi.listEmployees(companyId, { limit: 500 }),
        hrApi.listLeaveRequests(companyId, {
          status: statusFilter || undefined,
        }),
      ]);

      setEmployees(emp?.employees || []);
      setRequests(lv?.leave_requests || []);

      // Pull leave types from the first employee's entitlement if available,
      // otherwise fall back to the hardcoded list above. The backend exposes
      // leave types via the employee detail endpoint.
      if (emp?.employees?.length > 0) {
        try {
          const detail = await hrApi.getEmployee(
            companyId,
            emp.employees[0].id
          );
          if (detail?.leave_entitlement?.entitlements) {
            const types = detail.leave_entitlement.entitlements.map(e => ({
              id: e.leave_type_id,
              code: e.code,
              name: e.name,
              is_paid: e.is_paid,
              requires_document: e.requires_document,
            }));
            if (types.length > 0) setLeaveTypes(types);
          }
        } catch (_) {
          // keep fallback
        }
      }
    } catch (err) {
      setError(err.message || "Could not load leave requests.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line
  }, [statusFilter]);

  async function submitCreate() {
    setError("");
    setMessage("");
    if (!form.employee_id || !form.leave_type_id || !form.start_date) {
      setError("Employee, leave type and start date are required.");
      return;
    }
    try {
      const created = await hrApi.createLeaveRequest(companyId, {
        employee_id: Number(form.employee_id),
        leave_type_id: Number(form.leave_type_id),
        start_date: form.start_date,
        end_date: form.end_date || form.start_date,
        reason: form.reason,
      });
      // Auto-submit the freshly created draft
      if (created?.leave_request?.id) {
        await hrApi.submitLeaveRequest(companyId, created.leave_request.id);
      }
      setMessage("Leave request created and submitted for approval.");
      setShowCreate(false);
      setForm({
        employee_id: "",
        leave_type_id: "",
        start_date: "",
        end_date: "",
        reason: "",
      });
      load();
    } catch (err) {
      setError(err.message || "Could not create leave request.");
    }
  }

  async function decide(leaveId, decision) {
    setError("");
    setMessage("");
    try {
      await hrApi.decideLeaveRequest(companyId, leaveId, { decision });
      setMessage(
        decision === "approved"
          ? "Leave request approved."
          : "Leave request rejected."
      );
      load();
    } catch (err) {
      setError(err.message || "Could not update leave request.");
    }
  }

  return (
    <Shell session={session} active="hr-leave">
      <div className="page-head">
        <div>
          <h1>Leave Requests</h1>
          <p className="muted">Submit, review and approve employee leave.</p>
        </div>
        <button
          className="btn btn-primary"
          onClick={() => setShowCreate(true)}
        >
          <Plus size={16} /> New Request
        </button>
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

      <div className="hr-filter-row">
        <select
          value={statusFilter}
          onChange={e => setStatusFilter(e.target.value)}
        >
          <option value="">All</option>
          <option value="draft">Draft</option>
          <option value="submitted">Awaiting approval</option>
          <option value="approved">Approved</option>
          <option value="rejected">Rejected</option>
        </select>
      </div>

      <div className="hr-card">
        <div className="hr-card-body">
          {loading ? (
            <p className="muted">Loading…</p>
          ) : requests.length === 0 ? (
            <p className="muted">No leave requests in this status.</p>
          ) : (
            <table className="hr-table">
              <thead>
                <tr>
                  <th>Employee</th>
                  <th>Type</th>
                  <th>From</th>
                  <th>To</th>
                  <th>Days</th>
                  <th>Reason</th>
                  <th>Documents</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {requests.map(r => {
                  const docs = rowDocs(r);
                  const editable =
                    DOC_EDITABLE_STATUSES.includes(r.status);
                  const typeRequiresDoc = leaveTypes.find(
                    lt =>
                      lt.id === r.leave_type_id ||
                      lt.code === r.leave_type_code
                  )?.requires_document;
                  return (
                    <tr key={r.id}>
                      <td>
                        {r.first_name} {r.last_name}
                        <div className="muted">{r.employee_no}</div>
                      </td>
                      <td>
                        {r.leave_type_name}
                        <div className="muted">
                          {r.leave_type_is_paid ? "Paid" : "Unpaid"}
                        </div>
                      </td>
                      <td>{r.date_from}</td>
                      <td>{r.date_to || r.date_from}</td>
                      <td>{r.days}</td>
                      <td className="hr-truncate">{r.reason}</td>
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

                          {docs.length === 0 &&
                            (typeRequiresDoc ? (
                              <span className="hr-chip chip-doc-required">
                                Proof required
                              </span>
                            ) : (
                              <span className="muted">None</span>
                            ))}

                          {editable && (
                            <button
                              type="button"
                              className="btn btn-secondary hr-btn-sm"
                              disabled={docBusyId === String(r.id)}
                              onClick={() => pickAttach(r)}
                              title="Upload on the employee's behalf"
                            >
                              <Paperclip size={13} />
                              {docs.length === 0 ? "Attach" : "Add more"}
                            </button>
                          )}
                        </div>
                      </td>
                      <td>
                        <span className={`hr-chip chip-status-${r.status}`}>
                          {r.status}
                        </span>
                      </td>
                      <td>
                        {r.status === "submitted" && canDecideLeave && (
                          <div className="btn-row">
                            <button
                              className="btn btn-success hr-btn-sm"
                              onClick={() => decide(r.id, "approved")}
                            >
                              <CheckCircle2 size={14} /> Approve
                            </button>
                            <button
                              className="btn btn-danger hr-btn-sm"
                              onClick={() => decide(r.id, "rejected")}
                            >
                              <XCircle size={14} /> Reject
                            </button>
                          </div>
                        )}
                        {r.status === "submitted" && !canDecideLeave && (
                          <span className="muted">HR Office decides</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {showCreate && (
        <div className="drawer-backdrop" onClick={() => setShowCreate(false)}>
          <div className="hr-drawer" onClick={e => e.stopPropagation()}>
            <div className="hr-drawer-head">
              <h3>New Leave Request</h3>
              <button
                className="btn btn-ghost hr-btn-sm"
                onClick={() => setShowCreate(false)}
              >
                Close
              </button>
            </div>
            <div className="hr-drawer-body">
              <label className="form-label">Employee</label>
              <select
                value={form.employee_id}
                onChange={e =>
                  setForm({ ...form, employee_id: e.target.value })
                }
              >
                <option value="">Select employee…</option>
                {employees.map(e => (
                  <option key={e.id} value={e.id}>
                    {e.first_name} {e.last_name} — {e.employee_no}
                  </option>
                ))}
              </select>

              <label className="form-label">Leave Type</label>
              <select
                value={form.leave_type_id}
                onChange={e =>
                  setForm({ ...form, leave_type_id: e.target.value })
                }
              >
                <option value="">Select type…</option>
                {leaveTypes.map(lt => (
                  <option key={lt.id} value={lt.id}>
                    {lt.name} ({lt.is_paid ? "Paid" : "Unpaid"})
                    {lt.requires_document ? " — proof required" : ""}
                  </option>
                ))}
              </select>
              <p className="muted hr-form-hint">
                Types flagged “proof required” (sick note, death
                certificate, …) can have documents attached after the
                request is created — select the request under the right
                status and use Attach.
              </p>

              <div className="hr-form-row">
                <div>
                  <label className="form-label">Start Date</label>
                  <input
                    type="date"
                    value={form.start_date}
                    onChange={e =>
                      setForm({ ...form, start_date: e.target.value })
                    }
                  />
                </div>
                <div>
                  <label className="form-label">End Date</label>
                  <input
                    type="date"
                    value={form.end_date}
                    onChange={e =>
                      setForm({ ...form, end_date: e.target.value })
                    }
                  />
                </div>
              </div>

              <label className="form-label">Reason</label>
              <textarea
                rows={3}
                value={form.reason}
                onChange={e => setForm({ ...form, reason: e.target.value })}
              />

              <button
                className="btn btn-primary"
                onClick={submitCreate}
              >
                Submit for approval <ChevronRight size={14} />
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Hidden input used by per-row "Attach" (upload on behalf) */}
      <input
        type="file"
        multiple
        accept=".pdf,.png,.jpg,.jpeg,.webp,.doc,.docx,.tif,.tiff"
        ref={attachInputRef}
        style={{ display: "none" }}
        onChange={onAttachChosen}
      />
    </Shell>
  );
}
