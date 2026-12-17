import { useEffect, useState } from "react";
import {
  TriangleAlert,
  Clock,
  LogIn,
  LogOut,
  Plus,
  CheckCircle2,
  XCircle,
} from "lucide-react";

import { getCompanyId, opsApi, hrApi } from "../api/api";
import Shell from "../components/Shell";

export default function HRAttendancePage() {
  const companyId = getCompanyId();

  const [session, setSession] = useState(null);
  const [clockEvents, setClockEvents] = useState([]);
  const [employees, setEmployees] = useState([]);
  const [filterEmployee, setFilterEmployee] = useState("");
  const [filterFrom, setFilterFrom] = useState("");
  const [filterTo, setFilterTo] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  // Clock action for the signed-in user (self clock-in / out)
  const [clockBusy, setClockBusy] = useState(false);

  // Correction drawer
  const [showCorrection, setShowCorrection] = useState(false);
  const [correction, setCorrection] = useState({
    employee_id: "",
    correction_date: "",
    requested_clock_in: "",
    requested_clock_out: "",
    reason: "",
  });

  async function load() {
    setLoading(true);
    setError("");
    try {
      const ctx = await opsApi.session(companyId);
      setSession(ctx);

      const [emp, events] = await Promise.all([
        hrApi.listEmployees(companyId, { limit: 500 }),
        hrApi.listClockEvents(companyId, {
          employee_id: filterEmployee || undefined,
          from: filterFrom || undefined,
          to: filterTo || undefined,
          limit: 200,
        }),
      ]);

      setEmployees(emp?.employees || []);
      setClockEvents(events?.clock_events || []);
    } catch (err) {
      setError(err.message || "Could not load attendance.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line
  }, [filterEmployee, filterFrom, filterTo]);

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

  async function submitCorrection() {
    setError("");
    setMessage("");
    if (!correction.employee_id || !correction.correction_date) {
      setError("Employee and date are required.");
      return;
    }
    try {
      await hrApi.createAttendanceCorrection(companyId, {
        employee_id: Number(correction.employee_id),
        correction_date: correction.correction_date,
        requested_clock_in: correction.requested_clock_in || undefined,
        requested_clock_out: correction.requested_clock_out || undefined,
        reason: correction.reason,
      });
      setMessage("Correction request submitted for approval.");
      setShowCorrection(false);
      setCorrection({
        employee_id: "",
        correction_date: "",
        requested_clock_in: "",
        requested_clock_out: "",
        reason: "",
      });
    } catch (err) {
      setError(err.message || "Could not submit correction.");
    }
  }

  return (
    <Shell session={session} active="hr-attendance">
      <div className="page-head">
        <div>
          <h1>Attendance</h1>
          <p className="muted">Clock events, timesheets and corrections.</p>
        </div>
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
            onClick={() => setShowCorrection(true)}
          >
            <Plus size={16} /> Request Correction
          </button>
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
          <CheckCircle2 size={16} />
          <span>{message}</span>
        </div>
      )}

      <div className="hr-filter-row">
        <select
          value={filterEmployee}
          onChange={e => setFilterEmployee(e.target.value)}
        >
          <option value="">All employees</option>
          {employees.map(e => (
            <option key={e.id} value={e.id}>
              {e.first_name} {e.last_name} — {e.employee_no}
            </option>
          ))}
        </select>
        <input
          type="date"
          value={filterFrom}
          onChange={e => setFilterFrom(e.target.value)}
        />
        <input
          type="date"
          value={filterTo}
          onChange={e => setFilterTo(e.target.value)}
        />
      </div>

      <div className="hr-card">
        <div className="hr-card-body">
          {loading ? (
            <p className="muted">Loading…</p>
          ) : clockEvents.length === 0 ? (
            <div className="empty-state">
              <Clock size={32} />
              <p>No clock events for the selected filters.</p>
            </div>
          ) : (
            <table className="hr-table">
              <thead>
                <tr>
                  <th>Employee</th>
                  <th>Event</th>
                  <th>Time</th>
                  <th>Source</th>
                  <th>Device</th>
                </tr>
              </thead>
              <tbody>
                {clockEvents.map(e => (
                  <tr key={e.id}>
                    <td>
                      {e.first_name} {e.last_name}
                      <div className="muted">{e.employee_no}</div>
                    </td>
                    <td>
                      <span className={`hr-chip chip-status-${e.event_type}`}>
                        {e.event_type === "clock_in" ? "Clock In" : "Clock Out"}
                      </span>
                    </td>
                    <td>{new Date(e.event_at).toLocaleString()}</td>
                    <td>{e.source}</td>
                    <td>{e.device_id || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {showCorrection && (
        <div className="drawer-backdrop" onClick={() => setShowCorrection(false)}>
          <div className="hr-drawer" onClick={e => e.stopPropagation()}>
            <div className="hr-drawer-head">
              <h3>Request Attendance Correction</h3>
              <button
                className="btn btn-ghost hr-btn-sm"
                onClick={() => setShowCorrection(false)}
              >
                Close
              </button>
            </div>
            <div className="hr-drawer-body">
              <label className="form-label">Employee</label>
              <select
                value={correction.employee_id}
                onChange={e =>
                  setCorrection({ ...correction, employee_id: e.target.value })
                }
              >
                <option value="">Select employee…</option>
                {employees.map(e => (
                  <option key={e.id} value={e.id}>
                    {e.first_name} {e.last_name} — {e.employee_no}
                  </option>
                ))}
              </select>

              <label className="form-label">Date to Correct</label>
              <input
                type="date"
                value={correction.correction_date}
                onChange={e =>
                  setCorrection({ ...correction, correction_date: e.target.value })
                }
              />

              <div className="hr-form-row">
                <div>
                  <label className="form-label">Corrected Clock In</label>
                  <input
                    type="datetime-local"
                    value={correction.requested_clock_in}
                    onChange={e =>
                      setCorrection({
                        ...correction,
                        requested_clock_in: e.target.value,
                      })
                    }
                  />
                </div>
                <div>
                  <label className="form-label">Corrected Clock Out</label>
                  <input
                    type="datetime-local"
                    value={correction.requested_clock_out}
                    onChange={e =>
                      setCorrection({
                        ...correction,
                        requested_clock_out: e.target.value,
                      })
                    }
                  />
                </div>
              </div>

              <label className="form-label">Reason</label>
              <textarea
                rows={3}
                value={correction.reason}
                onChange={e =>
                  setCorrection({ ...correction, reason: e.target.value })
                }
              />

              <button
                className="btn btn-primary"
                onClick={submitCorrection}
              >
                Submit for approval
              </button>
            </div>
          </div>
        </div>
      )}
    </Shell>
  );
}
