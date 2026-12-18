import { useEffect, useState } from "react";
import {
  TriangleAlert,
  Plus,
  CheckCircle2,
  XCircle,
  ChevronRight,
} from "lucide-react";

import { getCompanyId, opsApi, hrApi, hasPermission } from "../api/api";
import Shell from "../components/Shell";

const LEAVE_TYPES_FALLBACK = [
  { id: 1, code: "ANNUAL", name: "Annual Leave", is_paid: true },
  { id: 2, code: "SICK", name: "Sick Leave", is_paid: true },
  { id: 3, code: "FAMILY", name: "Family Responsibility", is_paid: true },
  { id: 4, code: "UNPAID", name: "Unpaid Leave", is_paid: false },
];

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
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {requests.map(r => (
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
                ))}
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
                  </option>
                ))}
              </select>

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
    </Shell>
  );
}
