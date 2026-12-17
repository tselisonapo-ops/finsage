import { useEffect, useMemo, useState } from "react";
import { Search, TriangleAlert, Users, ChevronRight } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { getCompanyId, opsApi, hrApi } from "../api/api";
import Shell from "../components/Shell";

export default function HRDirectoryPage() {
  const companyId = getCompanyId();
  const navigate = useNavigate();

  const [session, setSession] = useState(null);
  const [employees, setEmployees] = useState([]);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState(null);

  async function load() {
    setLoading(true);
    setError("");
    try {
      const ctx = await opsApi.session(companyId);
      setSession(ctx);

      const data = await hrApi.listEmployees(companyId, {
        q: search || undefined,
        status: statusFilter || undefined,
        limit: 200,
      });
      setEmployees(data?.employees || []);
    } catch (err) {
      setError(err.message || "Could not load employees.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line
  }, [search, statusFilter]);

  async function selectEmployee(empId) {
    setError("");
    try {
      const data = await hrApi.getEmployee(companyId, empId);
      setSelected(data);
    } catch (err) {
      setError(err.message || "Could not load employee.");
    }
  }

  const counts = useMemo(() => {
    const active = employees.filter(e => e.employment_status === "active").length;
    const onLeave = employees.filter(e => e.employment_status === "on_leave").length;
    const inactive = employees.filter(e => e.employment_status === "inactive").length;
    return { active, onLeave, inactive, total: employees.length };
  }, [employees]);

  return (
    <Shell session={session} active="hr-directory">
      <div className="page-head">
        <div>
          <h1>Employees</h1>
          <p className="muted">
            {counts.total} total · {counts.active} active · {counts.onLeave} on leave
          </p>
        </div>
      </div>

      {error && (
        <div className="alert alert-error">
          <TriangleAlert size={16} />
          <span>{error}</span>
        </div>
      )}

      <div className="hr-filter-row">
        <div className="search-input">
          <Search size={16} />
          <input
            type="text"
            placeholder="Search by name, employee no, ID number, email…"
            value={search}
            onChange={e => setSearch(e.target.value)}
          />
        </div>
        <select
          value={statusFilter}
          onChange={e => setStatusFilter(e.target.value)}
        >
          <option value="">All statuses</option>
          <option value="active">Active</option>
          <option value="on_leave">On leave</option>
          <option value="inactive">Inactive</option>
        </select>
      </div>

      <div className="hr-card">
        <div className="hr-card-body">
          {loading ? (
            <p className="muted">Loading employees…</p>
          ) : employees.length === 0 ? (
            <div className="empty-state">
              <Users size={32} />
              <p>No employees match your filters.</p>
            </div>
          ) : (
            <table className="hr-table">
              <thead>
                <tr>
                  <th>Employee</th>
                  <th>Employee No</th>
                  <th>Department</th>
                  <th>Position</th>
                  <th>Status</th>
                  <th>Start Date</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {employees.map(e => (
                  <tr key={e.id}>
                    <td>
                      <strong>{e.first_name} {e.last_name}</strong>
                      <div className="muted">{e.email}</div>
                    </td>
                    <td>{e.employee_no}</td>
                    <td>{e.department_name || "—"}</td>
                    <td>{e.position_title || "—"}</td>
                    <td>
                      <span className={`hr-chip chip-status-${(e.employment_status || "").toLowerCase()}`}>
                        {e.employment_status}
                      </span>
                    </td>
                    <td>{e.start_date || "—"}</td>
                    <td>
                      <button
                        className="btn btn-ghost hr-btn-sm"
                        onClick={() => selectEmployee(e.id)}
                      >
                        View <ChevronRight size={14} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {selected && (
        <div className="drawer-backdrop" onClick={() => setSelected(null)}>
          <div className="hr-drawer" onClick={e => e.stopPropagation()}>
            <div className="hr-drawer-head">
              <h3>
                {selected.employee?.first_name} {selected.employee?.last_name}
              </h3>
              <button
                className="btn btn-ghost hr-btn-sm"
                onClick={() => setSelected(null)}
              >
                Close
              </button>
            </div>
            <div className="hr-drawer-body">
              <dl className="detail-list">
                <dt>Employee No</dt>
                <dd>{selected.employee?.employee_no}</dd>

                <dt>Email</dt>
                <dd>{selected.employee?.email}</dd>

                <dt>Phone</dt>
                <dd>{selected.employee?.phone || "—"}</dd>

                <dt>Department</dt>
                <dd>{selected.employee?.department_name || "—"}</dd>

                <dt>Position</dt>
                <dd>{selected.employee?.position_title || "—"}</dd>

                <dt>Employment Type</dt>
                <dd>{selected.employee?.employment_type || "—"}</dd>

                <dt>Status</dt>
                <dd>{selected.employee?.employment_status}</dd>

                <dt>Start Date</dt>
                <dd>{selected.employee?.start_date || "—"}</dd>

                <dt>Manager</dt>
                <dd>
                  {selected.employee?.manager_first_name
                    ? `${selected.employee.manager_first_name} ${selected.employee.manager_last_name}`
                    : "—"}
                </dd>
              </dl>

              <h4>Leave Entitlement</h4>
              {(selected.leave_entitlement?.entitlements || []).length === 0 ? (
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
                    {selected.leave_entitlement.entitlements.map(en => (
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

              <button
                className="btn btn-secondary"
                onClick={() => {
                  setSelected(null);
                  navigate("/hr/leave");
                }}
              >
                View leave requests →
              </button>
            </div>
          </div>
        </div>
      )}
    </Shell>
  );
}
