import { useEffect, useState } from "react";
import { Briefcase, Users, CalendarClock, FileText, TriangleAlert } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { getCompanyId, opsApi, hrApi, hasPermission } from "../api/api";
import Shell from "../components/Shell";

export default function HRDashboardPage() {
  const companyId = getCompanyId();
  const navigate = useNavigate();

  const [session, setSession] = useState(null);
  const [employees, setEmployees] = useState([]);
  const [leave, setLeave] = useState([]);
  const [payrollRuns, setPayrollRuns] = useState([]);
  const [error, setError] = useState("");

  async function load() {
    setError("");
    try {
      const ctx = await opsApi.session(companyId);
      setSession(ctx);

      const [emp, lv, runs] = await Promise.all([
        hrApi.listEmployees(companyId, { limit: 200 }),
        hrApi.listLeaveRequests(companyId, { status: "submitted" }),
        hrApi.listPayrollRuns(companyId, {}),
      ]);

      setEmployees(emp?.employees || []);
      setLeave(lv?.leave_requests || []);
      setPayrollRuns(runs?.payroll_runs || []);
    } catch (err) {
      setError(err.message || "Could not load HR overview.");
    }
  }

  useEffect(() => {
    load();
  }, []);

  const pendingLeave = leave.length;
  const activeEmployees = employees.filter(
    e => e.employment_status === "active"
  ).length;
  const onLeave = employees.filter(
    e => e.employment_status === "on_leave"
  ).length;
  const draftRuns = payrollRuns.filter(
    r => (r.status || "").toLowerCase() === "draft"
  ).length;

  // Duty split: HR Office sees the HR duties (employees, leave),
  // Payroll Administrator sees the payroll duties (runs).
  const canViewLeave = hasPermission(session, "hr.leave.view");
  const canViewEmployees = hasPermission(session, "hr.employees.view");
  const canViewPayroll = hasPermission(session, "payroll.runs.view");

  const cards = [];

  if (canViewEmployees) {
    cards.push(
      {
        label: "Active Employees",
        value: activeEmployees,
        icon: Users,
        onClick: () => navigate("/hr/directory"),
      },
      {
        label: "On Leave",
        value: onLeave,
        icon: CalendarClock,
        onClick: () => navigate("/hr/directory"),
      }
    );
  }

  if (canViewLeave) {
    cards.push({
      label: "Pending Leave Approvals",
      value: pendingLeave,
      icon: FileText,
      onClick: () => navigate("/hr/leave"),
      warning: pendingLeave > 0,
    });
  }

  if (canViewPayroll) {
    cards.push({
      label: "Draft Payroll Runs",
      value: draftRuns,
      icon: Briefcase,
      onClick: () => navigate("/hr/payroll"),
      warning: draftRuns > 0,
    });
  }

  return (
    <Shell session={session} active="hr-dashboard">
      <div className="page-head">
        <div>
          <h1>HR Overview</h1>
          <p className="muted">
            Workforce, leave and payroll at a glance.
          </p>
        </div>
      </div>

      {error && (
        <div className="alert alert-error">
          <TriangleAlert size={16} />
          <span>{error}</span>
        </div>
      )}

      <div className="kpi-grid">
        {cards.map((c, i) => (
          <button
            key={i}
            type="button"
            className={`kpi-card ${c.warning ? "kpi-warning" : ""}`}
            onClick={c.onClick}
          >
            <div className="kpi-icon">
              <c.icon size={20} />
            </div>
            <div className="kpi-body">
              <strong className="kpi-value">{c.value}</strong>
              <span className="kpi-label">{c.label}</span>
            </div>
          </button>
        ))}
      </div>

      {canViewLeave && (
        <div className="hr-card">
          <div className="hr-card-head">
            <h3>Pending Leave Approvals</h3>
            <button
              className="btn btn-ghost"
              onClick={() => navigate("/hr/leave")}
            >
              View all
            </button>
          </div>
          <div className="hr-card-body">
            {leave.length === 0 ? (
              <p className="muted">No leave requests awaiting approval.</p>
            ) : (
              <table className="hr-table">
                <thead>
                  <tr>
                    <th>Employee</th>
                    <th>Leave Type</th>
                    <th>From</th>
                    <th>To</th>
                    <th>Days</th>
                    <th>Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {leave.slice(0, 10).map(r => (
                    <tr
                      key={r.id}
                      className="row-clickable"
                      onClick={() => navigate("/hr/leave")}
                    >
                      <td>
                        {r.first_name} {r.last_name}
                        <div className="muted">{r.employee_no}</div>
                      </td>
                      <td>{r.leave_type_name}</td>
                      <td>{r.date_from}</td>
                      <td>{r.date_to || r.date_from}</td>
                      <td>{r.days}</td>
                      <td className="hr-truncate">{r.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      )}

      {canViewPayroll && (
        <div className="hr-card">
          <div className="hr-card-head">
            <h3>Recent Payroll Runs</h3>
            <button
              className="btn btn-ghost"
              onClick={() => navigate("/hr/payroll")}
            >
              View all
            </button>
          </div>
          <div className="hr-card-body">
            {payrollRuns.length === 0 ? (
              <p className="muted">No payroll runs yet.</p>
            ) : (
              <table className="hr-table">
                <thead>
                  <tr>
                    <th>Period</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {payrollRuns.slice(0, 5).map(r => (
                    <tr
                      key={r.id}
                      className="row-clickable"
                      onClick={() => navigate("/hr/payroll")}
                    >
                      <td>
                        {r.period_start} → {r.period_end}
                      </td>
                      <td>
                        <span className={`hr-chip chip-status-${(r.status || "").toLowerCase()}`}>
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
      )}
    </Shell>
  );
}
