import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  TriangleAlert,
  CalendarClock,
  Clock,
  LogIn,
  LogOut,
  FileText,
  CalendarPlus,
  Download,
} from "lucide-react";

import { getCompanyId, opsApi, hrApi, getCompanyCurrency, formatMoney } from "../api/api";
import Shell from "../components/Shell";

export default function HRSelfServicePage() {
  const companyId = getCompanyId();
  const nav = useNavigate();

  const [session, setSession] = useState(null);
  const [dashboard, setDashboard] = useState(null);
  const [payslips, setPayslips] = useState([]);
  const [error, setError] = useState("");
  const [clockBusy, setClockBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function load() {
    setError("");
    try {
      const ctx = await opsApi.session(companyId);
      setSession(ctx);

      const data = await hrApi.selfService(companyId);
      setDashboard(data);

      // Payslip archive — appended automatically each month when the
      // salary liability payment (debit salaries payable, credit bank)
      // is posted in FinSage Accounting. Not linked to an employee
      // record (e.g. an owner account) simply yields an empty list.
      try {
        const slips = await hrApi.selfServicePayslips(companyId);
        setPayslips(slips?.payslips || []);
      } catch (_) {
        setPayslips([]);
      }
    } catch (err) {
      setError(err.message || "Could not load self-service.");
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line
  }, []);

  async function selfClock(eventType) {
    setError("");
    setMessage("");
    setClockBusy(true);
    try {
      await hrApi.clock(companyId, {
        event_type: eventType,
        source: "workstation",
      });
      setMessage(
        eventType === "clock_in" ? "Clocked in." : "Clocked out."
      );
      load();
    } catch (err) {
      setError(err.message || "Could not record clock event.");
    } finally {
      setClockBusy(false);
    }
  }

  async function downloadPayslip(slip) {
    setError("");
    setMessage("");
    try {
      await hrApi.downloadSelfServicePayslip(
        companyId,
        slip.id,
        slip.file_name || `Payslip-${slip.run_no || slip.payroll_run_id}.pdf`
      );
      setMessage("Payslip downloaded.");
    } catch (err) {
      setError(err.message || "Could not download payslip.");
    }
  }

  function payslipPeriod(slip) {
    if (!slip.period_start && !slip.period_end) return "—";
    const from = slip.period_start
      ? new Date(slip.period_start).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })
      : "—";
    const to = slip.period_end
      ? new Date(slip.period_end).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })
      : "—";
    return `${from} – ${to}`;
  }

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

  const emp = dashboard?.employee || {};
  const entitlements = dashboard?.leave_entitlement?.entitlements || [];
  const service = dashboard?.leave_entitlement?.service || null;
  const todayClock = dashboard?.today_clock_events || [];
  const recentLeave = dashboard?.recent_leave_requests || [];
  const currency = getCompanyCurrency(session);

  // Owners / admins who are not on the payroll get the company-wide
  // owner overview (employee: null) — the personal cards below don't
  // apply to them, so they see a guidance card instead.
  const linked = Boolean(dashboard?.employee);

  const annualRow =
    entitlements.find(e => e.code === "ANNUAL") ||
    entitlements.find(e => Number(e.accumulated_days || 0) > 0) ||
    null;

  return (
    <Shell session={session} active="hr-self-service">
      <div className="page-head">
        <div>
          <h1>My Self-Service</h1>
          <p className="muted">
            Your personal details, leave, attendance and payslips.
          </p>
        </div>
      </div>

      {error && (
        <div className="alert alert-error">
          <TriangleAlert size={16} />
          <span>{error}</span>
        </div>
      )}

      {message && (
        <div className="alert alert-success">
          <CalendarClock size={16} />
          <span>{message}</span>
        </div>
      )}

      {dashboard?.ok === false && (
        <div className="hr-card">
          <div className="hr-card-body">
            <p className="muted">
              Your user account is not linked to an employee record. Please
              contact HR if you believe this is an error.
            </p>
          </div>
        </div>
      )}

      {dashboard?.ok && (
        <>
          <div className="kpi-grid">
            {linked ? (
              <>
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
                    <Clock size={20} />
                  </div>
                  <div className="kpi-body">
                    <strong className="kpi-value">{emp.employment_status}</strong>
                    <span className="kpi-label">Employment Status</span>
                  </div>
                </div>
              </>
            ) : (
              <div className="kpi-card">
                <div className="kpi-icon">
                  <CalendarClock size={20} />
                </div>
                <div className="kpi-body">
                  <strong className="kpi-value">Owner view</strong>
                  <span className="kpi-label">
                    Company-wide totals — your account isn't linked to an
                    employee record, so personal leave / payslips /
                    attendance are hidden. Ask an admin to set your
                    user's employee_code (or match your login email to
                    your employee record) to unlock them.
                  </span>
                </div>
              </div>
            )}

            <div className="kpi-card">
              <div className="kpi-icon">
                <FileText size={20} />
              </div>
              <div className="kpi-body">
                <strong className="kpi-value">
                  {entitlements.reduce(
                    (s, e) => s + Number(e.pending_days || 0),
                    0
                  )}
                </strong>
                <span className="kpi-label">Pending Leave Days</span>
              </div>
            </div>

            {linked && (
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
                      : "Length of Service"}
                  </span>
                </div>
              </div>
            )}

            {linked && annualRow && (
              <div className="kpi-card">
                <div className="kpi-icon">
                  <CalendarClock size={20} />
                </div>
                <div className="kpi-body">
                  <strong className="kpi-value">
                    {annualRow
                      ? Number(annualRow.accumulated_available_days || 0)
                      : "—"}
                  </strong>
                  <span className="kpi-label">
                    {annualRow
                      ? `${annualRow.name} days accumulated since first day of employment`
                      : "Accumulated Leave Days"}
                  </span>
                </div>
              </div>
            )}
          </div>

          <div className="hr-card">
            <div className="hr-card-head">
              <h3>Quick Actions</h3>
            </div>
            <div className="hr-card-body">
              <div className="btn-row">
                <button
                  className="btn btn-secondary"
                  disabled={clockBusy}
                  onClick={() => selfClock("clock_in")}
                >
                  <LogIn size={16} /> Clock In
                </button>
                <button
                  className="btn btn-secondary"
                  disabled={clockBusy}
                  onClick={() => selfClock("clock_out")}
                >
                  <LogOut size={16} /> Clock Out
                </button>
                <button
                  className="btn btn-primary"
                  onClick={() => nav("/hr/self-service/leave")}
                >
                  <CalendarPlus size={16} /> Request Leave
                </button>
              </div>
            </div>
          </div>

          <div className="hr-card">
            <div className="hr-card-head">
              <h3>My Payslips</h3>
            </div>
            <div className="hr-card-body">
              {payslips.length === 0 ? (
                <p className="muted">
                  No payslips yet. Your payslip is added here each month
                  once salaries are paid.
                </p>
              ) : (
                <table className="hr-table">
                  <thead>
                    <tr>
                      <th>Period</th>
                      <th>Run</th>
                      <th>Net Pay</th>
                      <th>Added</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {payslips.map(slip => (
                      <tr key={slip.id}>
                        <td>{payslipPeriod(slip)}</td>
                        <td>{slip.run_no || `Run ${slip.payroll_run_id}`}</td>
                        <td>
                          {slip.net_pay !== null && slip.net_pay !== undefined
                            ? formatMoney(slip.net_pay, currency)
                            : "—"}
                        </td>
                        <td>
                          {slip.created_at
                            ? new Date(slip.created_at).toLocaleDateString()
                            : "—"}
                        </td>
                        <td>
                          <button
                            className="btn btn-secondary hr-btn-sm"
                            onClick={() => downloadPayslip(slip)}
                            title={
                              slip.file_name ||
                              `Payslip-${slip.run_no || slip.payroll_run_id}.pdf`
                            }
                          >
                            <Download size={14} /> Download
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>

          <div className="hr-card">
            <div className="hr-card-head">
              <h3>Leave Entitlement</h3>
            </div>
            <div className="hr-card-body">
              {entitlements.length === 0 ? (
                <p className="muted">No leave entitlement configured.</p>
              ) : (
                <>
                  <table className="hr-table">
                    <thead>
                      <tr>
                        <th>Type</th>
                        <th>Opening</th>
                        <th>Taken</th>
                        <th>Pending</th>
                        <th>Closing</th>
                        <th>Accumulated</th>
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
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {service && (
                    <p className="muted leave-accumulated-note">
                      Accumulated = every leave day accrued since your
                      first day of employment (
                      {fmtDate(service.start_date)}), less all leave
                      taken over the years — not just this leave year.
                    </p>
                  )}
                </>
              )}
            </div>
          </div>

          <div className="hr-card">
            <div className="hr-card-head">
              <h3>Today's Clock Events</h3>
            </div>
            <div className="hr-card-body">
              {todayClock.length === 0 ? (
                <p className="muted">No clock events recorded today.</p>
              ) : (
                <table className="hr-table">
                  <thead>
                    <tr>
                      <th>Event</th>
                      <th>Time</th>
                      <th>Source</th>
                    </tr>
                  </thead>
                  <tbody>
                    {todayClock.map(e => (
                      <tr key={e.id}>
                        <td>
                          <span className={`hr-chip chip-status-${e.event_type}`}>
                            {e.event_type === "clock_in" ? "Clock In" : "Clock Out"}
                          </span>
                        </td>
                        <td>{new Date(e.event_at).toLocaleString()}</td>
                        <td>{e.source}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>

          <div className="hr-card">
            <div className="hr-card-head">
              <h3>Recent Leave Requests</h3>
            </div>
            <div className="hr-card-body">
              {recentLeave.length === 0 ? (
                <p className="muted">No leave requests.</p>
              ) : (
                <table className="hr-table">
                  <thead>
                    <tr>
                      <th>Type</th>
                      <th>From</th>
                      <th>To</th>
                      <th>Days</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {recentLeave.map(r => (
                      <tr key={r.id}>
                        <td>{r.leave_type_name || r.leave_type_code}</td>
                        <td>{r.date_from}</td>
                        <td>{r.date_to || r.date_from}</td>
                        <td>{r.days}</td>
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
        </>
      )}
    </Shell>
  );
}
