import { useEffect, useState } from "react";
import {
  TriangleAlert,
  CalendarClock,
  Clock,
  LogIn,
  LogOut,
  FileText,
} from "lucide-react";

import { getCompanyId, opsApi, hrApi } from "../api/api";
import Shell from "../components/Shell";

export default function HRSelfServicePage() {
  const companyId = getCompanyId();

  const [session, setSession] = useState(null);
  const [dashboard, setDashboard] = useState(null);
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
    } catch (err) {
      setError(err.message || "Could not load self-service.");
    }
  }

  useEffect(() => {
    load();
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

  const emp = dashboard?.employee || {};
  const entitlements = dashboard?.leave_entitlement?.entitlements || [];
  const todayClock = dashboard?.today_clock_events || [];
  const recentLeave = dashboard?.recent_leave_requests || [];

  return (
    <Shell session={session} active="hr-self-service">
      <div className="page-head">
        <div>
          <h1>My Self-Service</h1>
          <p className="muted">
            Your personal details, leave balance and attendance.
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
              </div>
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
