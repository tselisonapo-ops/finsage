import { useEffect, useMemo, useState } from "react";
import {
  Briefcase,
  Users,
  CalendarClock,
  FileText,
  TriangleAlert,
  Clock,
  UserPlus,
  Wallet,
  CalendarDays,
  Loader2,
} from "lucide-react";
import { useNavigate } from "react-router-dom";

import {
  getCompanyId,
  getCompanyCurrency,
  formatMoney,
  opsApi,
  hrApi,
  hasPermission,
} from "../api/api";
import Shell from "../components/Shell";

const DAY_MS = 24 * 60 * 60 * 1000;

function todayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
    d.getDate()
  ).padStart(2, "0")}`;
}

function iso(date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(
    date.getDate()
  ).padStart(2, "0")}`;
}

function parseDate(value) {
  if (!value) return null;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
}

function fmtDay(value) {
  const d = parseDate(value);
  if (!d) return value || "—";
  return d.toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" });
}

function fmtTime(value) {
  const d = parseDate(value);
  if (!d) return "—";
  return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

export default function HRDashboardPage() {
  const companyId = getCompanyId();
  const navigate = useNavigate();

  const [session, setSession] = useState(null);
  const [employees, setEmployees] = useState([]);
  const [leave, setLeave] = useState([]);
  const [payrollRuns, setPayrollRuns] = useState([]);
  const [clockEvents, setClockEvents] = useState([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const currency = getCompanyCurrency(session);

  async function load() {
    setError("");
    setLoading(true);
    try {
      const ctx = await opsApi.session(companyId);
      setSession(ctx);

      // Employees first: the rest of the dashboard is workforce-centric.
      const emp = await hrApi.listEmployees(companyId, { limit: 200 });
      setEmployees(emp?.employees || []);

      const today = todayIso();

      const [lv, runs, events] = await Promise.all([
        hrApi.listLeaveRequests(companyId, {}).catch(() => ({ leave_requests: [] })),
        hrApi.listPayrollRuns(companyId, {}).catch(() => ({ payroll_runs: [] })),
        hrApi
          .listClockEvents(companyId, { from: today, to: today, limit: 200 })
          .catch(() => ({ clock_events: [] })),
      ]);

      setLeave(lv?.leave_requests || []);
      setPayrollRuns(runs?.payroll_runs || []);
      setClockEvents(events?.clock_events || []);
    } catch (err) {
      setError(err.message || "Could not load HR overview.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ------------------------------------------------------------
  // Derived HR figures
  // ------------------------------------------------------------

  const stats = useMemo(() => {
    const live = employees.filter(e => !e.is_archived);
    const active = live.filter(e => e.employment_status === "active");
    const today = todayIso();
    const now = Date.now();

    const newHires = live.filter(e => {
      const start = parseDate(e.start_date);
      return start && now - start.getTime() <= 30 * DAY_MS;
    });

    const onLeaveToday = leave.filter(
      r =>
        r.status === "approved" &&
        r.date_from <= today &&
        (r.date_to || r.date_from) >= today
    );

    const pendingLeave = leave.filter(r => r.status === "submitted");

    const weekEnd = new Date();
    weekEnd.setDate(weekEnd.getDate() + (6 - ((weekEnd.getDay() + 6) % 7)));
    const weekEndIso = iso(weekEnd);
    const weekStartIso = iso(
      new Date(weekEnd.getTime() - 6 * DAY_MS)
    );
    const offThisWeek = leave.filter(
      r =>
        r.status === "approved" &&
        r.date_from <= weekEndIso &&
        (r.date_to || r.date_from) >= weekStartIso
    );

    const clockedInToday = new Set(
      clockEvents.filter(e => e.event_type === "clock_in").map(e => e.employee_id)
    );

    const openRuns = payrollRuns.filter(r =>
      ["draft", "calculated", "approved"].includes((r.status || "").toLowerCase())
    );

    const statusSplit = live.reduce((acc, e) => {
      const key = (e.employment_status || "unknown").toLowerCase();
      acc[key] = (acc[key] || 0) + 1;
      return acc;
    }, {});

    const byDepartment = live.reduce((acc, e) => {
      const key = e.department_name || "Unassigned";
      acc[key] = (acc[key] || 0) + 1;
      return acc;
    }, {});
    const departments = Object.entries(byDepartment)
      .map(([name, count]) => ({ name, count }))
      .sort((a, b) => b.count - a.count);

    const lastRun = payrollRuns[0] || null;

    return {
      headcount: active.length,
      totalOnRecord: live.length,
      onLeaveToday: onLeaveToday.length,
      pendingLeave: pendingLeave.length,
      offThisWeek: offThisWeek.length,
      newHires: newHires.length,
      clockedIn: clockedInToday.size,
      openRuns: openRuns.length,
      statusSplit,
      departments,
      lastRun,
      onLeaveTodayRows: onLeaveToday,
    };
  }, [employees, leave, payrollRuns, clockEvents]);

  // ------------------------------------------------------------
  // Duty split — HR Office vs Payroll Administrator
  // ------------------------------------------------------------

  const canViewEmployees = hasPermission(session, "hr.employees.view");
  const canViewLeave = hasPermission(session, "hr.leave.view");
  const canViewPayroll = hasPermission(session, "payroll.runs.view");
  const canViewAttendance =
    hasPermission(session, "hr.attendance.view") ||
    hasPermission(session, "hr.attendance.manage");

  const kpis = [];

  if (canViewEmployees) {
    kpis.push(
      {
        label: "Active Employees",
        value: stats.headcount,
        sub: `${stats.totalOnRecord} on record`,
        icon: Users,
        onClick: () => navigate("/hr/directory"),
      },
      {
        label: "New Hires (30 days)",
        value: stats.newHires,
        icon: UserPlus,
        onClick: () => navigate("/hr/directory"),
      }
    );
  }

  if (canViewLeave) {
    kpis.push(
      {
        label: "On Leave Today",
        value: stats.onLeaveToday,
        icon: CalendarDays,
        onClick: () => navigate("/hr/leave"),
        warning: stats.onLeaveToday > 0,
      },
      {
        label: "Pending Leave Approvals",
        value: stats.pendingLeave,
        icon: FileText,
        onClick: () => navigate("/hr/leave"),
        warning: stats.pendingLeave > 0,
      }
    );
  }

  if (canViewPayroll) {
    kpis.push({
      label: "Open Payroll Runs",
      value: stats.openRuns,
      sub: stats.lastRun
        ? `Latest: ${stats.lastRun.run_no || `${stats.lastRun.period_start} → ${stats.lastRun.period_end}`}`
        : "No runs yet",
      icon: Wallet,
      onClick: () => navigate("/hr/payroll"),
      warning: stats.openRuns > 0,
    });
  }

  if (canViewAttendance) {
    kpis.push({
      label: "Clocked In Today",
      value: stats.clockedIn,
      sub: `${stats.headcount || 0} active employees`,
      icon: Clock,
      onClick: () => navigate("/hr/attendance"),
    });
  }

  const statusChips = Object.entries(stats.statusSplit).map(([key, count]) => ({
    key,
    count,
  }));

  const latestRuns = payrollRuns.slice(0, 5);
  const pendingRows = leave
    .filter(r => r.status === "submitted")
    .slice(0, 5);
  const attendanceFeed = clockEvents.slice(0, 8);
  const maxDeptCount = stats.departments[0]?.count || 1;

  return (
    <Shell session={session} active="hr-dashboard">
      <div className="page-head">
        <div>
          <h1>HR Overview</h1>
          <p className="muted">
            Workforce status, leave activity, attendance and payroll for{" "}
            {session?.company_name || "your organisation"}.
          </p>
        </div>

        <div className="page-head-actions">
          {canViewEmployees && (
            <button className="btn btn-ghost" onClick={() => navigate("/hr/directory")}>
              <Users size={16} />
              <span>Employee directory</span>
            </button>
          )}
          {canViewPayroll && (
            <button className="btn btn-primary" onClick={() => navigate("/hr/payroll")}>
              <Wallet size={16} />
              <span>Payroll runs</span>
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="alert alert-error">
          <TriangleAlert size={16} />
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <div className="hr-dash-loading">
          <Loader2 size={20} className="spin" />
          <span>Loading HR overview…</span>
        </div>
      ) : (
        <>
          {/* ── KPI ROW ─────────────────────────────────────────── */}
          {kpis.length === 0 ? (
            <div className="alert alert-error">
              <TriangleAlert size={16} />
              <span>
                Your account has no HR or payroll duties assigned. Ask an
                administrator to grant you HR Office or Payroll Administrator
                access.
              </span>
            </div>
          ) : (
            <div className="kpi-grid">
              {kpis.map((c, i) => (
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
                    {c.sub && <small className="kpi-sub">{c.sub}</small>}
                  </div>
                </button>
              ))}
            </div>
          )}

          {/* ── PAYROLL + LEAVE ─────────────────────────────────── */}
          <div className="hr-dash-columns">
            {canViewPayroll && (
              <div className="hr-card">
                <div className="hr-card-head">
                  <h3>
                    <Briefcase size={16} />
                    Payroll
                  </h3>
                  <button className="btn btn-ghost" onClick={() => navigate("/hr/payroll")}>
                    View all
                  </button>
                </div>
                <div className="hr-card-body hr-dash-money">
                  <div className="hr-dash-meta">
                    <span>
                      {stats.openRuns > 0
                        ? `${stats.openRuns} run${stats.openRuns === 1 ? "" : "s"} in progress`
                        : "No runs in progress"}
                    </span>
                    <span className="currency-chip">Amounts in {currency}</span>
                  </div>

                  {latestRuns.length === 0 ? (
                    <p className="muted">
                      No payroll runs yet. Start the first run from the Payroll
                      Runs page.
                    </p>
                  ) : (
                    <table className="hr-table">
                      <thead>
                        <tr>
                          <th>Run</th>
                          <th>Period</th>
                          <th>Pay date</th>
                          <th>Status</th>
                          <th className="num">Gross</th>
                          <th className="num">Net</th>
                        </tr>
                      </thead>
                      <tbody>
                        {latestRuns.map(r => (
                          <tr
                            key={r.id}
                            className="row-clickable"
                            onClick={() => navigate("/hr/payroll")}
                          >
                            <td>{r.run_no || `Run #${r.id}`}</td>
                            <td>
                              {fmtDay(r.period_start)} – {fmtDay(r.period_end)}
                              <div className="muted">{r.frequency || ""}</div>
                            </td>
                            <td>{fmtDay(r.payment_date)}</td>
                            <td>
                              <span
                                className={`hr-chip chip-status-${(r.status || "").toLowerCase()}`}
                              >
                                {r.status}
                              </span>
                            </td>
                            <td className="num">{formatMoney(r.gross_pay, currency)}</td>
                            <td className="num">{formatMoney(r.net_pay, currency)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>
            )}

            {canViewLeave && (
              <div className="hr-card">
                <div className="hr-card-head">
                  <h3>
                    <FileText size={16} />
                    Leave
                  </h3>
                  <button className="btn btn-ghost" onClick={() => navigate("/hr/leave")}>
                    View all
                  </button>
                </div>
                <div className="hr-card-body">
                  <div className="hr-dash-meta">
                    <span>
                      {stats.pendingLeave > 0
                        ? `${stats.pendingLeave} request${stats.pendingLeave === 1 ? "" : "s"} awaiting approval`
                        : "Nothing awaiting approval"}
                    </span>
                    <span>
                      {stats.offThisWeek > 0
                        ? `${stats.offThisWeek} approved this week`
                        : "Nobody approved off this week"}
                    </span>
                  </div>

                  {pendingRows.length === 0 ? (
                    <p className="muted">No leave requests awaiting approval.</p>
                  ) : (
                    <table className="hr-table">
                      <thead>
                        <tr>
                          <th>Employee</th>
                          <th>Type</th>
                          <th>Dates</th>
                          <th>Days</th>
                          <th>Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {pendingRows.map(r => (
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
                            <td>
                              {fmtDay(r.date_from)} – {fmtDay(r.date_to || r.date_from)}
                            </td>
                            <td>{r.days}</td>
                            <td>
                              <span className="hr-chip chip-status-submitted">
                                submitted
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
          </div>

          {/* ── WORKFORCE + ATTENDANCE ──────────────────────────── */}
          <div className="hr-dash-columns">
            {canViewEmployees && (
              <div className="hr-card">
                <div className="hr-card-head">
                  <h3>
                    <Users size={16} />
                    Workforce
                  </h3>
                  <button className="btn btn-ghost" onClick={() => navigate("/hr/directory")}>
                    Directory
                  </button>
                </div>
                <div className="hr-card-body">
                  <div className="hr-dash-chips">
                    {statusChips.length === 0 ? (
                      <p className="muted">No employees on record yet.</p>
                    ) : (
                      statusChips.map(s => (
                        <span
                          key={s.key}
                          className={`hr-chip chip-status-${s.key}`}
                        >
                          {s.key.replace("_", " ")} · {s.count}
                        </span>
                      ))
                    )}
                  </div>

                  <div className="hr-dash-subhead">
                    Headcount by department
                  </div>
                  {stats.departments.length === 0 ? (
                    <p className="muted">No department data yet.</p>
                  ) : (
                    <div className="hr-dash-bars">
                      {stats.departments.slice(0, 8).map(d => (
                        <div key={d.name} className="hr-dash-bar-row">
                          <span className="hr-dash-bar-label" title={d.name}>
                            {d.name}
                          </span>
                          <span className="hr-dash-bar-track">
                            <span
                              className="hr-dash-bar-fill"
                              style={{
                                width: `${Math.max(
                                  6,
                                  Math.round((d.count / maxDeptCount) * 100)
                                )}%`,
                              }}
                            />
                          </span>
                          <span className="hr-dash-bar-value">{d.count}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}

            {canViewAttendance && (
              <div className="hr-card">
                <div className="hr-card-head">
                  <h3>
                    <CalendarClock size={16} />
                    Attendance today
                  </h3>
                  <button className="btn btn-ghost" onClick={() => navigate("/hr/attendance")}>
                    Open
                  </button>
                </div>
                <div className="hr-card-body">
                  <div className="hr-dash-meta">
                    <span>
                      {stats.clockedIn > 0
                        ? `${stats.clockedIn} employee${stats.clockedIn === 1 ? "" : "s"} clocked in`
                        : "No clock-ins recorded today"}
                    </span>
                  </div>

                  {attendanceFeed.length === 0 ? (
                    <p className="muted">
                      No clock events for today yet.
                    </p>
                  ) : (
                    <div className="hr-dash-attendance">
                      {attendanceFeed.map(ev => (
                        <div key={ev.id} className="hr-dash-attendance-row">
                          <span className="hr-dash-attendance-name">
                            {ev.first_name} {ev.last_name}
                            <small>{ev.employee_no}</small>
                          </span>
                          <span
                            className={`hr-chip chip-status-${(ev.event_type || "").toLowerCase()}`}
                          >
                            {(ev.event_type || "").replace("_", " ")}
                          </span>
                          <span className="hr-dash-attendance-time">
                            {fmtTime(ev.event_at)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* ── ON LEAVE TODAY ──────────────────────────────────── */}
          {canViewLeave && stats.onLeaveTodayRows.length > 0 && (
            <div className="hr-card">
              <div className="hr-card-head">
                <h3>
                  <CalendarDays size={16} />
                  Off today
                </h3>
              </div>
              <div className="hr-card-body">
                <div className="hr-dash-attendance">
                  {stats.onLeaveTodayRows.map(r => (
                    <div key={r.id} className="hr-dash-attendance-row">
                      <span className="hr-dash-attendance-name">
                        {r.first_name} {r.last_name}
                        <small>{r.employee_no}</small>
                      </span>
                      <span>{r.leave_type_name}</span>
                      <span className="muted">
                        until {fmtDay(r.date_to || r.date_from)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </Shell>
  );
}
