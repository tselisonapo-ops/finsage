import { useEffect, useState } from "react";
import {
  TriangleAlert,
  CheckCircle2,
  CalendarPlus,
  CalendarClock,
  X,
} from "lucide-react";

import { getCompanyId, opsApi, hrApi } from "../api/api";
import Shell from "../components/Shell";

// Employee-facing leave requester. Lives INSIDE My Self-Service — the
// org-wide leave workflow (approve / reject everybody's requests)
// remains on /hr/leave for the internal HR Office. Everything here is
// scoped to the signed-in employee: the backend ignores any
// employee_id the client could send and always uses the user's own
// employee record.

const STATUS_FILTERS = [
  ["", "All"],
  ["draft", "Draft"],
  ["submitted", "Awaiting approval"],
  ["approved", "Approved"],
  ["rejected", "Rejected"],
  ["cancelled", "Cancelled"],
];

export default function HRSelfServiceLeavePage() {
  const companyId = getCompanyId();

  const [session, setSession] = useState(null);
  const [dashboard, setDashboard] = useState(null);
  const [leaveTypes, setLeaveTypes] = useState([]);
  const [requests, setRequests] = useState([]);
  const [statusFilter, setStatusFilter] = useState("submitted");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const [showForm, setShowForm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({
    leave_type_id: "",
    start_date: "",
    end_date: "",
    reason: "",
  });

  const set = (k, v) => setForm(f => ({ ...f, [k]: v }));

  async function load() {
    setLoading(true);
    setError("");
    try {
      const ctx = await opsApi.session(companyId);
      setSession(ctx);

      // Entitlement balances + employee identity.
      const data = await hrApi.selfService(companyId);
      setDashboard(data);

      // Leave types HR Office configured for me (from my entitlement).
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
          }))
        );
      }

      const lv = await hrApi.listLeaveRequests(companyId, {
        status: statusFilter || undefined,
      });
      setRequests(lv?.leave_requests || []);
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

    setBusy(true);
    try {
      const created = await hrApi.createLeaveRequest(companyId, {
        leave_type_id: Number(form.leave_type_id),
        start_date: form.start_date,
        end_date: form.end_date || form.start_date,
        reason: form.reason,
      });

      // Drafts are invisible to the HR Office queue — submit straight
      // away so it lands in the approval flow.
      if (created?.leave_request?.id) {
        await hrApi.submitLeaveRequest(companyId, created.leave_request.id);
      }

      setMessage("Leave request submitted for approval.");
      setShowForm(false);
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
  const emp = dashboard?.employee || {};

  return (
    <Shell session={session} active="hr-self-service">
      <div className="page-head">
        <div>
          <h1>Request Leave</h1>
          <p className="muted">
            Submit your own leave requests and track their approval.
          </p>
        </div>
        <button
          className="btn btn-primary"
          onClick={() => setShowForm(true)}
        >
          <CalendarPlus size={16} /> New leave request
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

      {dashboard?.ok === false && (
        <div className="hr-card">
          <div className="hr-card-body">
            <p className="muted">
              Your user account is not linked to an employee record, so
              leave cannot be requested yet. Please contact HR.
            </p>
          </div>
        </div>
      )}

      {dashboard?.ok && (
        <>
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

            {entitlements.slice(0, 2).map(en => (
              <div className="kpi-card" key={en.leave_type_id}>
                <div className="kpi-icon">
                  <CalendarPlus size={20} />
                </div>
                <div className="kpi-body">
                  <strong className="kpi-value">
                    {Number(en.closing_balance || 0) -
                      Number(en.pending_days || 0)}
                  </strong>
                  <span className="kpi-label">
                    {en.name} days available
                  </span>
                </div>
              </div>
            ))}
          </div>

          <div className="hr-card">
            <div className="hr-card-head">
              <h3>Leave Entitlement</h3>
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
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </>
      )}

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
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {requests.map(r => (
                  <tr key={r.id}>
                    <td>
                      {r.leave_type_name || r.leave_type_code}
                      <div className="muted">
                        {r.leave_type_is_paid ? "Paid" : "Unpaid"}
                      </div>
                    </td>
                    <td>{r.date_from}</td>
                    <td>{r.date_to || r.date_from}</td>
                    <td>{r.days}</td>
                    <td className="hr-truncate">{r.reason || "—"}</td>
                    <td>
                      <span className={`hr-chip chip-status-${r.status}`}>
                        {r.status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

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
                  </option>
                ))}
              </select>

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
