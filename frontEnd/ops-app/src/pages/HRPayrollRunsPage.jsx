import { useEffect, useState } from "react";
import {
  TriangleAlert,
  CheckCircle2,
  Plus,
  FileSignature,
  Calculator,
  Send,
  CheckSquare,
  FileCheck2,
  RefreshCw,
  LayoutDashboard,
  Users,
  Clock,
  FileText,
  Landmark,
  BarChart3,
  History,
  Printer,
  ShieldCheck,
  ClipboardList,
} from "lucide-react";

import { getCompanyId, opsApi, hrApi, hasPermission } from "../api/api";
import Shell from "../components/Shell";

// Payroll lifecycle on the run rows (draft → calculated → approved →
// posted; a calculated run with submitted_at is awaiting approval).
const STATUS_FLOW = ["draft", "calculated", "submitted", "approved", "posted"];

// Workspace cycle strip: Preparation → Review → Approval → Payment →
// Reconciliation (mirrors db_service.payroll_cycle_stage).
const CYCLE_STAGES = ["Preparation", "Review", "Approval", "Payment", "Reconciliation"];

const TABS = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "processing", label: "Payroll Processing", icon: Calculator },
  { id: "employees", label: "Employee Payroll", icon: Users },
  { id: "attendance", label: "Time & Attendance", icon: Clock },
  { id: "payslips", label: "Payslips", icon: FileText },
  { id: "statutory", label: "Statutory & Deductions", icon: Landmark },
  { id: "reports", label: "Reports", icon: BarChart3 },
  { id: "history", label: "History", icon: History },
];

// "My payroll activities" card — one row per duty, clicking opens the
// workspace module that covers it.
const ACTIVITIES = [
  {
    id: "process-payroll",
    tab: "processing",
    icon: Calculator,
    title: "Process payroll",
    text: "Prepare and calculate monthly salaries.",
  },
  {
    id: "employee-records",
    tab: "employees",
    icon: Users,
    title: "Employee payroll records",
    text: "Maintain salary and deduction information.",
  },
  {
    id: "attendance",
    tab: "attendance",
    icon: Clock,
    title: "Attendance and overtime",
    text: "Review working hours, leave and overtime.",
  },
  {
    id: "payslips",
    tab: "payslips",
    icon: FileText,
    title: "Payslips and payroll reports",
    text: "Generate and distribute payroll documents.",
  },
  {
    id: "statutory",
    tab: "statutory",
    icon: Landmark,
    title: "Statutory deductions",
    text: "Manage PAYE, pension and other statutory obligations.",
  },
  {
    id: "reconciliation",
    tab: "reports",
    icon: ClipboardList,
    title: "Payroll reconciliation",
    text: "Verify payroll totals and accounting postings.",
  },
];

const fmtMoney = v => {
  const n = Number(v || 0);
  return `R ${n.toLocaleString("en-ZA", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
};

const monthLabel = dateStr => {
  if (!dateStr) return "";
  const d = new Date(dateStr);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-ZA", { month: "long", year: "numeric" });
};

export default function HRPayrollRunsPage() {
  const companyId = getCompanyId();

  const [session, setSession] = useState(null);
  const [workspace, setWorkspace] = useState(null);
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busyRunId, setBusyRunId] = useState(null);
  const [consolidation, setConsolidation] = useState(null);
  const [tab, setTab] = useState("dashboard");
  const [workspaceDenied, setWorkspaceDenied] = useState(false);

  // Duty split (segregation of duties). The Payroll Administrator
  // prepares, calculates, edits and documents payroll; approving the
  // run and authorising the payment posting belong to the Finance
  // Manager (payroll.approve / payroll.post are seeded only for
  // FINANCE_MANAGER and CFO).
  const canViewPayroll = hasPermission(session, "payroll.runs.view");
  const canManagePayroll = hasPermission(session, "payroll.runs.manage");
  const canCalculate = hasPermission(session, "payroll.calculate");
  const canSubmit = hasPermission(session, "payroll.submit");
  const canApprove = hasPermission(session, "payroll.approve");
  const canPost = hasPermission(session, "payroll.post");
  const canPayslips = hasPermission(session, "payroll.payslips");
  const canExceptions = hasPermission(session, "payroll.exceptions");
  const canReports = hasPermission(session, "payroll.reports");

  // Create-run drawer
  const [showCreate, setShowCreate] = useState(false);
  const today = new Date().toISOString().slice(0, 10);
  const firstOfMonth = new Date(
    new Date().getFullYear(),
    new Date().getMonth(),
    1
  )
    .toISOString()
    .slice(0, 10);
  const [form, setForm] = useState({
    period_start: firstOfMonth,
    period_end: today,
    notes: "",
  });

  // Selected run for the run-scoped modules (payslips / statutory /
  // reports / exception centre). Defaults to the workspace's current
  // run once loaded.
  const [selectedRunId, setSelectedRunId] = useState("");
  const [exceptionReport, setExceptionReport] = useState(null);
  const [exceptionsLoading, setExceptionsLoading] = useState(false);
  const [payslipsReport, setPayslipsReport] = useState(null);
  const [statutoryReport, setStatutoryReport] = useState(null);
  const [employees, setEmployees] = useState(null);
  const [clockEvents, setClockEvents] = useState(null);

  const currentRun = workspace?.current_run || null;
  const cycle = workspace?.cycle || { stage_index: 0, label: "In preparation" };
  const effectiveRunId =
    selectedRunId || (currentRun?.id ? String(currentRun.id) : "");

  async function loadWorkspace() {
    try {
      const data = await hrApi.getPayrollWorkspace(companyId);
      setWorkspace(data?.workspace || null);
      setWorkspaceDenied(false);
    } catch (err) {
      if (String(err?.status || "") === "403" || /permission/i.test(err?.message || "")) {
        setWorkspaceDenied(true);
      }
      setWorkspace(null);
    }
  }

  async function load() {
    setLoading(true);
    setError("");
    try {
      const ctx = await opsApi.session(companyId);
      setSession(ctx);
      const data = await hrApi.listPayrollRuns(companyId, {});
      setRuns(data?.payroll_runs || []);
    } catch (err) {
      setError(err.message || "Could not load payroll runs.");
    } finally {
      setLoading(false);
    }
    await loadWorkspace();
  }

  useEffect(() => {
    load();
  }, []);

  // Load the exception centre for the selected run.
  useEffect(() => {
    if (!canExceptions || !effectiveRunId) return;
    let alive = true;
    setExceptionsLoading(true);
    hrApi
      .getPayrollRunExceptions(companyId, effectiveRunId)
      .then(data => {
        if (alive) setExceptionReport(data?.exceptions_report || null);
      })
      .catch(() => {
        if (alive) setExceptionReport(null);
      })
      .finally(() => {
        if (alive) setExceptionsLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [effectiveRunId, canExceptions, runs]);

  // Payslips for the selected run.
  useEffect(() => {
    if (tab !== "payslips" || !canPayslips || !effectiveRunId) return;
    let alive = true;
    setPayslipsReport(null);
    hrApi
      .getPayrollRunPayslips(companyId, effectiveRunId)
      .then(data => {
        if (alive) setPayslipsReport(data?.payslips_report || null);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tab, effectiveRunId, canPayslips, runs]);

  // Statutory + deduction schedule for the selected run.
  useEffect(() => {
    if (tab !== "statutory" || !canReports || !effectiveRunId) return;
    let alive = true;
    setStatutoryReport(null);
    hrApi
      .getPayrollRunStatutory(companyId, effectiveRunId)
      .then(data => {
        if (alive) setStatutoryReport(data?.statutory_report || null);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tab, effectiveRunId, canReports, runs]);

  // Employee payroll records (read-only view; pay setup editing is
  // the payroll admin's duty via pay-setup, employee lifecycle stays
  // with the HR Office).
  useEffect(() => {
    if (tab !== "employees" || employees) return;
    hrApi
      .listEmployees(companyId, { limit: 500 })
      .then(data => setEmployees(data?.employees || data || []))
      .catch(() => setEmployees([]));
  }, [tab, employees]);

  // Time & attendance feed.
  useEffect(() => {
    if (tab !== "attendance" || clockEvents) return;
    hrApi
      .listClockEvents(companyId, { limit: 100 })
      .then(data => setClockEvents(data?.clock_events || []))
      .catch(() => setClockEvents([]));
  }, [tab, clockEvents]);

  async function createRun() {
    setError("");
    setMessage("");
    if (!form.period_start || !form.period_end) {
      setError("Period start and end are required.");
      return;
    }
    try {
      const result = await hrApi.createPayrollRun(companyId, {
        period_start: form.period_start,
        period_end: form.period_end,
        notes: form.notes,
      });
      setMessage(
        `Payroll run prepared. Attendance consolidated: ${
          result?.consolidation?.rows_inserted || 0
        } rows.`
      );
      setConsolidation(result?.consolidation || null);
      setShowCreate(false);
      setTab("processing");
      load();
    } catch (err) {
      setError(err.message || "Could not create payroll run.");
    }
  }

  async function runAction(runId, action) {
    setError("");
    setMessage("");
    setBusyRunId(runId);
    try {
      switch (action) {
        case "consolidate": {
          const res = await hrApi.consolidatePayrollRun(companyId, runId);
          setMessage(
            `Re-consolidated: ${res?.rows_inserted || 0} new rows, ${
              res?.rows_skipped_existing || 0
            } already existed.` +
              (res?.incomplete_clock_events
                ? ` ${res.incomplete_clock_events} days flagged as incomplete.`
                : "")
          );
          break;
        }
        case "calculate":
          await hrApi.calculatePayrollRun(companyId, runId);
          setMessage("Payroll calculated.");
          break;
        case "submit":
          await hrApi.submitPayrollRun(companyId, runId);
          setMessage("Payroll submitted for approval to the Finance Manager.");
          break;
        case "approve":
          await hrApi.approvePayrollRun(companyId, runId);
          setMessage("Payroll approved.");
          break;
        case "post":
          await hrApi.postPayrollRun(companyId, runId);
          setMessage("Payroll posted to GL.");
          break;
        default:
          return;
      }
      load();
    } catch (err) {
      setError(err.message || `Could not ${action} payroll run.`);
    } finally {
      setBusyRunId(null);
    }
  }

  function nextAction(status) {
    const idx = STATUS_FLOW.indexOf((status || "").toLowerCase());
    if (idx < 0 || idx >= STATUS_FLOW.length - 1) return null;
    const next = STATUS_FLOW[idx + 1];
    return next === "calculated" ? "calculate" : next;
  }

  function runButtons(r) {
    const status = (r.status || "").toLowerCase();
    const submitted = Boolean(r.submitted_at);
    const next = nextAction(status);
    const isBusy = busyRunId === r.id;
    const isPosted = status === "posted";

    return (
      <div className="btn-row">
        {canManagePayroll && (
          <button
            className="btn btn-ghost hr-btn-sm"
            disabled={isBusy || isPosted}
            onClick={() => runAction(r.id, "consolidate")}
            title="Re-run attendance consolidation"
          >
            <RefreshCw size={14} /> Consolidate
          </button>
        )}

        {next === "calculate" && canCalculate && (
          <button
            className="btn btn-secondary hr-btn-sm"
            disabled={isBusy}
            onClick={() => runAction(r.id, "calculate")}
          >
            <Calculator size={14} /> Calculate
          </button>
        )}
        {next === "submit" &&
          canSubmit &&
          (submitted ? (
            <span className="muted">Submitted — pending approval</span>
          ) : (
            <button
              className="btn btn-secondary hr-btn-sm"
              disabled={isBusy}
              onClick={() => runAction(r.id, "submit")}
            >
              <Send size={14} /> Submit
            </button>
          ))}
        {next === "approve" &&
          (canApprove ? (
            <button
              className="btn btn-warning hr-btn-sm"
              disabled={isBusy}
              onClick={() => runAction(r.id, "approve")}
            >
              <CheckSquare size={14} /> Approve
            </button>
          ) : (
            <span className="hr-chip chip-warning">
              Awaiting Finance Manager approval
            </span>
          ))}
        {next === "post" &&
          (canPost ? (
            <button
              className="btn btn-success hr-btn-sm"
              disabled={isBusy}
              onClick={() => runAction(r.id, "post")}
            >
              <FileCheck2 size={14} /> Post to GL
            </button>
          ) : (
            <span className="hr-chip chip-warning">
              Payment authorisation: Finance Manager
            </span>
          ))}
        {isPosted && (
          <span className="muted">
            <CheckCircle2 size={14} /> Posted
          </span>
        )}
      </div>
    );
  }

  function printPayslips() {
    if (!payslipsReport?.payslips?.length) return;
    const run = payslipsReport.run || {};
    const rows = payslipsReport.payslips
      .map(
        p => `
        <tr>
          <td>${p.employee_no || ""}</td>
          <td>${[p.first_name, p.last_name].filter(Boolean).join(" ")}</td>
          <td>${p.bank_name || "—"}<br/><small>${p.account_number || ""}</small></td>
          <td class="num">${fmtMoney(p.gross_pay)}</td>
          <td class="num">${fmtMoney(p.total_deductions)}</td>
          <td class="num"><strong>${fmtMoney(p.net_pay)}</strong></td>
        </tr>`
      )
      .join("");
    const win = window.open("", "_blank", "width=900,height=650");
    if (!win) return;
    win.document.write(`
      <html><head><title>Payslips ${run.run_no || ""}</title>
      <style>
        body { font-family: Arial, sans-serif; padding: 24px; }
        h1 { font-size: 18px; margin: 0 0 4px; }
        .muted { color: #666; font-size: 12px; margin-bottom: 16px; }
        table { width: 100%; border-collapse: collapse; font-size: 12px; }
        th, td { border: 1px solid #ddd; padding: 6px 8px; text-align: left; }
        th { background: #f4f4f4; }
        td.num { text-align: right; }
        small { color: #888; }
      </style></head><body>
      <h1>FinSage Nexus — Payslip Register</h1>
      <div class="muted">Run ${run.run_no || ""} · ${
        run.period_label || ""
      } · Payment date ${run.payment_date || "—"} · ${payslipsReport.payslips.length} employees</div>
      <table>
        <thead><tr>
          <th>Employee No</th><th>Employee</th><th>Bank Details</th>
          <th>Gross Pay</th><th>Total Deductions</th><th>Net Pay</th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>
      </body></html>`);
    win.document.close();
    win.focus();
    win.print();
  }

  const exceptionItems = exceptionReport?.exceptions || [];
  const excSummary = exceptionReport?.summary || {
    errors: 0,
    warnings: 0,
    info: 0,
    total: 0,
  };

  return (
    <Shell session={session} active="hr-payroll">
      {/* ── Workspace header ─────────────────────────────────── */}
      <div className="page-head">
        <div>
          <h1>Payroll Workspace</h1>
          <p className="muted">
            FinSage Nexus · Human Resources — managing the complete
            employee payroll cycle, from preparation to approval,
            payment and statutory reporting.
          </p>
        </div>
        {canManagePayroll && (
          <button
            className="btn btn-primary"
            onClick={() => setShowCreate(true)}
          >
            <Plus size={16} /> New Payroll Run
          </button>
        )}
      </div>

      {/* Admin identity card */}
      <div className="hr-card">
        <div className="hr-card-body hr-detail-grid">
          <div>
            <dt>Signed in as</dt>
            <dd>
              {[session?.first_name, session?.last_name]
                .filter(Boolean)
                .join(" ") || "Payroll user"}
            </dd>
          </div>
          <div>
            <dt>Duty</dt>
            <dd>
              {canApprove || canPost
                ? "Finance Manager — payroll approval & payment authorisation"
                : canViewPayroll
                ? "Payroll Administrator"
                : "No payroll duty assigned"}
            </dd>
          </div>
          <div>
            <dt>Scope</dt>
            <dd>Payroll & Employee Compensation</dd>
          </div>
          <div>
            <dt>Payment authorisation</dt>
            <dd>
              {canPost
                ? "Granted"
                : "Finance Manager (segregation of duties)"}
            </dd>
          </div>
        </div>
      </div>

      {session && !canViewPayroll && (
        <div className="alert alert-error">
          <TriangleAlert size={16} />
          <span>
            The Payroll Workspace is handled by the Payroll
            Administrator. Ask an administrator to assign you the
            Payroll Administrator role to work with payroll.
          </span>
        </div>
      )}

      {workspaceDenied && canViewPayroll && (
        <div className="alert alert-warning">
          <TriangleAlert size={16} />
          <span>
            Workspace overview could not load because the payroll duty
            codes have not been provisioned for your role yet. Run the
            round-4 SQL (or redeploy so ensure_company_ops v23 runs),
            then sign in again.
          </span>
        </div>
      )}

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

      {/* ── Overview tiles ───────────────────────────────────── */}
      <div className="hr-stats-grid">
        <div className="hr-stat-tile">
          <p className="muted">Total employees</p>
          <h2>{workspace ? workspace.employees_active : "—"}</h2>
          <p className="muted">active payroll employees</p>
        </div>
        <div className="hr-stat-tile">
          <p className="muted">Payroll status</p>
          <h2>
            {currentRun ? (
              <span
                className={`hr-chip chip-status-${(
                  currentRun.status || ""
                ).toLowerCase()}`}
              >
                {currentRun.status === "calculated" && currentRun.submitted_at
                  ? "Pending"
                  : currentRun.status}
              </span>
            ) : (
              "No run"
            )}
          </h2>
          <p className="muted">
            {currentRun?.run_no
              ? `current run ${currentRun.run_no}`
              : "no payroll run yet"}
          </p>
        </div>
        <div className="hr-stat-tile">
          <p className="muted">Payroll period</p>
          <h2>
            {currentRun?.period_label ||
              monthLabel(new Date().toISOString().slice(0, 10))}
          </h2>
          <p className="muted">
            {currentRun?.payment_date
              ? `payment date ${currentRun.payment_date}`
              : "—"}
          </p>
        </div>
        <div className="hr-stat-tile">
          <p className="muted">Pending approvals</p>
          <h2>{workspace ? workspace.pending_approvals : "—"}</h2>
          <p className="muted">runs awaiting Finance Manager</p>
        </div>
        <div className="hr-stat-tile">
          <p className="muted">Exceptions</p>
          <h2>
            {excSummary.total > 0 ? (
              <span className="hr-chip chip-warning">
                {excSummary.errors > 0
                  ? `${excSummary.errors} errors`
                  : `${excSummary.warnings} warnings`}
              </span>
            ) : (
              "0"
            )}
          </h2>
          <p className="muted">
            {currentRun ? "in Exception Centre" : "—"}
          </p>
        </div>
      </div>

      {/* ── Activities + cycle strip ─────────────────────────── */}
      <div className="hr-split-2">
        <div className="hr-card">
          <div className="hr-card-head">
            <h3>My payroll activities</h3>
          </div>
          <div className="hr-card-body">
            {ACTIVITIES.map(a => (
              <button
                key={a.id}
                className="hr-activity-row"
                onClick={() => setTab(a.tab)}
                type="button"
              >
                <a.icon size={18} />
                <span>
                  <strong>{a.title}</strong>
                  <small>{a.text}</small>
                </span>
              </button>
            ))}
          </div>
        </div>

        <div className="hr-card">
          <div className="hr-card-head">
            <h3>Payroll cycle</h3>
            <span className="hr-chip chip-warning">{cycle.label}</span>
          </div>
          <div className="hr-card-body">
            <div className="hr-cycle-strip">
              {CYCLE_STAGES.map((stage, i) => (
                <div
                  key={stage}
                  className={`hr-cycle-stage ${
                    i < cycle.stage_index
                      ? "done"
                      : i === cycle.stage_index
                      ? "current"
                      : ""
                  }`}
                >
                  <span className="hr-cycle-dot">
                    {i < cycle.stage_index ? <CheckCircle2 size={14} /> : i + 1}
                  </span>
                  <span>{stage}</span>
                </div>
              ))}
            </div>
            <p className="muted">
              {currentRun
                ? `${currentRun.run_no} · ${
                    currentRun.period_label || ""
                  } · status: ${currentRun.status}`
                : "No payroll run yet — prepare a run to start the cycle."}
            </p>
            <p className="muted">
              Approved payroll posts its journals straight into the
              FinSage accounting system — no manual capture needed.
            </p>
          </div>
        </div>
      </div>

      {/* ── Module tabs ──────────────────────────────────────── */}
      <div className="hr-tab-bar">
        {TABS.map(t => (
          <button
            key={t.id}
            className={`hr-tab ${tab === t.id ? "active" : ""}`}
            onClick={() => setTab(t.id)}
            type="button"
          >
            <t.icon size={15} /> {t.label}
          </button>
        ))}
      </div>

      {/* Dashboard */}
      {tab === "dashboard" && (
        <>
          <div className="hr-card">
            <div className="hr-card-head">
              <h3>
                <TriangleAlert size={16} /> Payroll Exception Centre
              </h3>
              {currentRun && (
                <select
                  className="hr-select-sm"
                  value={effectiveRunId}
                  onChange={e => setSelectedRunId(e.target.value)}
                >
                  {runs.map(r => (
                    <option key={r.id} value={r.id}>
                      {r.run_no || `Run #${r.id}`} (
                      {r.period_start} → {r.period_end})
                    </option>
                  ))}
                </select>
              )}
            </div>
            <div className="hr-card-body">
              {!canExceptions ? (
                <p className="muted">
                  Exception review needs the payroll.exceptions duty.
                </p>
              ) : !currentRun ? (
                <p className="muted">
                  No payroll run yet. The centre automatically flags
                  duplicates, missing bank details, unusual salary
                  increases, negative net pay, expired contracts,
                  changed deductions and variances vs the previous
                  month before a run is submitted for approval.
                </p>
              ) : exceptionsLoading ? (
                <p className="muted">Checking run for exceptions…</p>
              ) : (
                <>
                  <div className="hr-stats-grid">
                    <div className="hr-stat-tile">
                      <p className="muted">Errors</p>
                      <h2
                        className={
                          excSummary.errors > 0 ? "hr-text-danger" : ""
                        }
                      >
                        {excSummary.errors}
                      </h2>
                    </div>
                    <div className="hr-stat-tile">
                      <p className="muted">Warnings</p>
                      <h2>{excSummary.warnings}</h2>
                    </div>
                    <div className="hr-stat-tile">
                      <p className="muted">Informational</p>
                      <h2>{excSummary.info}</h2>
                    </div>
                  </div>
                  {exceptionItems.length === 0 ? (
                    <p className="muted">
                      <CheckCircle2 size={14} /> No exceptions — this
                      run is clean and can be submitted for approval.
                    </p>
                  ) : (
                    <table className="hr-table">
                      <thead>
                        <tr>
                          <th>Severity</th>
                          <th>Check</th>
                          <th>Employee</th>
                          <th>Detail</th>
                        </tr>
                      </thead>
                      <tbody>
                        {exceptionItems.map((x, i) => (
                          <tr key={`${x.code}-${i}`}>
                            <td>
                              <span
                                className={`hr-chip chip-${
                                  x.severity === "error"
                                    ? "danger"
                                    : x.severity === "warning"
                                    ? "warning"
                                    : "muted"
                                }`}
                              >
                                {x.severity}
                              </span>
                            </td>
                            <td>{x.code}</td>
                            <td>
                              {x.employee_no
                                ? `${x.employee_no} — ${x.employee_name || ""}`
                                : "—"}
                            </td>
                            <td className="hr-truncate">{x.message}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </>
              )}
            </div>
          </div>

          <div className="hr-card">
            <div className="hr-card-head">
              <h3>
                <ShieldCheck size={16} /> Segregation of duties
              </h3>
            </div>
            <div className="hr-card-body">
              <p className="muted">
                The person preparing salaries is not the person
                authorising payment. FinSage enforces this with the
                payroll.approve and payroll.post duties, granted only
                to the Finance Manager (and CFO).
              </p>
              <table className="hr-table">
                <thead>
                  <tr>
                    <th>Activity</th>
                    <th>Payroll Admin</th>
                    <th>Finance Manager</th>
                  </tr>
                </thead>
                <tbody>
                  {[
                    ["Maintain employee payroll records", true, "view"],
                    ["Prepare payroll", true, "view"],
                    ["Calculate payroll", true, "view"],
                    ["Edit unapproved payroll", true, true],
                    ["Approve payroll", false, true],
                    ["Authorise payment (post to GL)", false, true],
                    ["Generate payslips", true, true],
                    ["Review payroll reports", true, true],
                  ].map(([label, pa, fm], i) => (
                    <tr key={i}>
                      <td>{label}</td>
                      <td>
                        {pa === true ? (
                          <CheckCircle2 size={14} className="hr-icon-ok" />
                        ) : (
                          <TriangleAlert size={14} className="hr-icon-no" />
                        )}
                      </td>
                      <td>
                        {fm === true ? (
                          <CheckCircle2 size={14} className="hr-icon-ok" />
                        ) : fm === "view" ? (
                          "view"
                        ) : (
                          <TriangleAlert size={14} className="hr-icon-no" />
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}

      {/* Payroll Processing (the original runs table) */}
      {tab === "processing" && (
        <>
          <div className="hr-card">
            <div className="hr-card-head">
              <h3>Payroll runs</h3>
            </div>
            <div className="hr-card-body">
              {loading ? (
                <p className="muted">Loading…</p>
              ) : runs.length === 0 ? (
                <div className="empty-state">
                  <FileSignature size={32} />
                  <p>
                    No payroll runs yet. Click "New Payroll Run" to
                    start.
                  </p>
                </div>
              ) : (
                <table className="hr-table">
                  <thead>
                    <tr>
                      <th>Period</th>
                      <th>Status</th>
                      <th>Notes</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {runs.map(r => {
                      const status = (r.status || "").toLowerCase();
                      const isBusy = busyRunId === r.id;
                      const isPosted = status === "posted";
                      return (
                        <tr key={r.id}>
                          <td>
                            {r.period_start} → {r.period_end}
                          </td>
                          <td>
                            <span
                              className={`hr-chip chip-status-${status}`}
                            >
                              {r.status === "calculated" && r.submitted_at
                                ? "pending approval"
                                : r.status}
                            </span>
                          </td>
                          <td className="hr-truncate">{r.notes || "—"}</td>
                          <td>
                            {canManagePayroll ||
                            canCalculate ||
                            canSubmit ||
                            canApprove ||
                            canPost ? (
                              runButtons(r)
                            ) : (
                              <span className="muted">
                                Payroll Administrator only
                              </span>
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

          {consolidation && (
            <div className="hr-card">
              <div className="hr-card-head">
                <h3>Last Consolidation Summary</h3>
              </div>
              <div className="hr-card-body">
                <dl className="hr-detail-grid">
                  <div>
                    <dt>Employees</dt>
                    <dd>{consolidation.employees}</dd>
                  </div>
                  <div>
                    <dt>Days Processed</dt>
                    <dd>{consolidation.days_processed}</dd>
                  </div>
                  <div>
                    <dt>Rows Inserted</dt>
                    <dd>{consolidation.rows_inserted}</dd>
                  </div>
                  <div>
                    <dt>Rows Skipped (existing)</dt>
                    <dd>{consolidation.rows_skipped_existing}</dd>
                  </div>
                  <div>
                    <dt>Incomplete Clock Events</dt>
                    <dd>
                      {consolidation.incomplete_clock_events > 0 ? (
                        <span className="hr-chip chip-warning">
                          {consolidation.incomplete_clock_events}
                        </span>
                      ) : (
                        "0"
                      )}
                    </dd>
                  </div>
                </dl>
                {consolidation.incomplete_clock_events > 0 && (
                  <p className="muted">
                    Incomplete clock events are flagged for supervisor
                    review. Resolve them via the Attendance page, then
                    re-consolidate before calculating.
                  </p>
                )}
              </div>
            </div>
          )}
        </>
      )}

      {/* Employee Payroll */}
      {tab === "employees" && (
        <div className="hr-card">
          <div className="hr-card-head">
            <h3>Employee payroll records</h3>
            <p className="muted">
              Salary structures, allowances and deductions are
              maintained per employee; the employee lifecycle itself
              stays with the HR Office directory.
            </p>
          </div>
          <div className="hr-card-body">
            {employees === null ? (
              <p className="muted">Loading employees…</p>
            ) : employees.length === 0 ? (
              <p className="muted">
                No employees yet — records are created in the HR
                Directory.
              </p>
            ) : (
              <table className="hr-table">
                <thead>
                  <tr>
                    <th>Employee No</th>
                    <th>Name</th>
                    <th>Employee ID</th>
                    <th>Start date</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {employees.map(e => (
                    <tr key={e.id}>
                      <td>{e.employee_no}</td>
                      <td>
                        {[e.first_name, e.last_name]
                          .filter(Boolean)
                          .join(" ")}
                      </td>
                      <td className="hr-truncate">{e.id_number || "—"}</td>
                      <td>{e.start_date || "—"}</td>
                      <td>
                        <span
                          className={`hr-chip chip-status-${(
                            e.employment_status || ""
                          ).toLowerCase()}`}
                        >
                          {e.employment_status}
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

      {/* Time & Attendance */}
      {tab === "attendance" && (
        <div className="hr-card">
          <div className="hr-card-head">
            <h3>Time &amp; attendance feed</h3>
            <p className="muted">
              Clock events feed the run consolidation. Corrections are
              decided by HR / supervisors, then re-consolidate the run
              before calculating.
            </p>
          </div>
          <div className="hr-card-body">
            {clockEvents === null ? (
              <p className="muted">Loading clock events…</p>
            ) : clockEvents.length === 0 ? (
              <p className="muted">No clock events recorded yet.</p>
            ) : (
              <table className="hr-table">
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Employee ID</th>
                    <th>Type</th>
                    <th>Source</th>
                  </tr>
                </thead>
                <tbody>
                  {clockEvents.slice(0, 50).map((c, i) => (
                    <tr key={c.id || i}>
                      <td>{c.clocked_at || c.event_time || c.created_at}</td>
                      <td>{c.employee_id}</td>
                      <td>{c.event_type || c.direction || "—"}</td>
                      <td>{c.source || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      )}

      {/* Payslips */}
      {tab === "payslips" && (
        <div className="hr-card">
          <div className="hr-card-head">
            <h3>Payslips</h3>
            {runs.length > 0 && (
              <select
                className="hr-select-sm"
                value={effectiveRunId}
                onChange={e => setSelectedRunId(e.target.value)}
              >
                {runs.map(r => (
                  <option key={r.id} value={r.id}>
                    {r.run_no || `Run #${r.id}`} ({r.period_start} →{" "}
                    {r.period_end})
                  </option>
                ))}
              </select>
            )}
            {canPayslips && payslipsReport?.payslips?.length > 0 && (
              <button
                className="btn btn-secondary hr-btn-sm"
                onClick={printPayslips}
              >
                <Printer size={14} /> Print register
              </button>
            )}
          </div>
          <div className="hr-card-body">
            {!canPayslips ? (
              <p className="muted">
                Payslip generation needs the payroll.payslips duty.
              </p>
            ) : !effectiveRunId ? (
              <p className="muted">No payroll run selected.</p>
            ) : !payslipsReport ? (
              <p className="muted">Generating payslips…</p>
            ) : payslipsReport.payslips.length === 0 ? (
              <p className="muted">
                This run has no employees — check the run's period and
                consolidation.
              </p>
            ) : (
              <table className="hr-table">
                <thead>
                  <tr>
                    <th>Employee</th>
                    <th>Bank</th>
                    <th>Worked days</th>
                    <th>Gross</th>
                    <th>Deductions</th>
                    <th>PAYE</th>
                    <th>Net pay</th>
                  </tr>
                </thead>
                <tbody>
                  {payslipsReport.payslips.map(p => (
                    <tr key={p.run_employee_id}>
                      <td>
                        <strong>{p.employee_no}</strong>{" "}
                        {[p.first_name, p.last_name]
                          .filter(Boolean)
                          .join(" ")}
                      </td>
                      <td className="hr-truncate">
                        {p.bank_name ? (
                          <>
                            {p.bank_name}
                            <br />
                            <small>••• {String(p.account_number || "").slice(-4)}</small>
                          </>
                        ) : (
                          <span className="hr-chip chip-danger">
                            no bank details
                          </span>
                        )}
                      </td>
                      <td>{p.worked_days ?? "—"}</td>
                      <td>{fmtMoney(p.gross_pay)}</td>
                      <td>{fmtMoney(p.total_deductions)}</td>
                      <td>{fmtMoney(p.paye)}</td>
                      <td>
                        <strong>{fmtMoney(p.net_pay)}</strong>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      )}

      {/* Statutory & Deductions */}
      {tab === "statutory" && (
        <div className="hr-card">
          <div className="hr-card-head">
            <h3>Statutory deductions &amp; payment schedule</h3>
            {runs.length > 0 && (
              <select
                className="hr-select-sm"
                value={effectiveRunId}
                onChange={e => setSelectedRunId(e.target.value)}
              >
                {runs.map(r => (
                  <option key={r.id} value={r.id}>
                    {r.run_no || `Run #${r.id}`} ({r.period_start} →{" "}
                    {r.period_end})
                  </option>
                ))}
              </select>
            )}
          </div>
          <div className="hr-card-body">
            {!canReports ? (
              <p className="muted">
                Statutory reporting needs the payroll.reports duty.
              </p>
            ) : !effectiveRunId ? (
              <p className="muted">No payroll run selected.</p>
            ) : !statutoryReport ? (
              <p className="muted">Loading statutory summary…</p>
            ) : (
              <>
                <div className="hr-stats-grid">
                  <div className="hr-stat-tile">
                    <p className="muted">PAYE / tax</p>
                    <h2>{fmtMoney(statutoryReport.paye_total)}</h2>
                  </div>
                  <div className="hr-stat-tile">
                    <p className="muted">Gross payroll</p>
                    <h2>{fmtMoney(statutoryReport.run?.gross_pay)}</h2>
                  </div>
                  <div className="hr-stat-tile">
                    <p className="muted">Employer contributions</p>
                    <h2>
                      {fmtMoney(
                        statutoryReport.run?.total_employer_contributions
                      )}
                    </h2>
                  </div>
                  <div className="hr-stat-tile">
                    <p className="muted">Net payable</p>
                    <h2>{fmtMoney(statutoryReport.run?.net_pay)}</h2>
                  </div>
                </div>

                <h4>Statutory &amp; deduction lines</h4>
                {statutoryReport.statutory_lines.length === 0 ? (
                  <p className="muted">No deduction lines in this run.</p>
                ) : (
                  <table className="hr-table">
                    <thead>
                      <tr>
                        <th>Type</th>
                        <th>Code</th>
                        <th>Description</th>
                        <th>Total</th>
                        <th>Lines</th>
                      </tr>
                    </thead>
                    <tbody>
                      {statutoryReport.statutory_lines.map((l, i) => (
                        <tr key={`${l.code}-${l.line_type}-${i}`}>
                          <td>{l.line_type}</td>
                          <td>{l.code || "—"}</td>
                          <td className="hr-truncate">{l.description}</td>
                          <td>{fmtMoney(l.amount)}</td>
                          <td>{l.line_count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}

                <h4>Bank payment schedule</h4>
                {statutoryReport.bank_schedule.length === 0 ? (
                  <p className="muted">No payment rows.</p>
                ) : (
                  <table className="hr-table">
                    <thead>
                      <tr>
                        <th>Employee</th>
                        <th>Bank</th>
                        <th>Account</th>
                        <th>Branch code</th>
                        <th>Net pay</th>
                      </tr>
                    </thead>
                    <tbody>
                      {statutoryReport.bank_schedule.map((b, i) => (
                        <tr key={`${b.employee_no}-${i}`}>
                          <td>
                            <strong>{b.employee_no}</strong>{" "}
                            {b.employee_name}
                          </td>
                          <td>
                            {b.bank_name || (
                              <span className="hr-chip chip-danger">
                                missing
                              </span>
                            )}
                          </td>
                          <td>{b.account_number || "—"}</td>
                          <td>{b.branch_code || "—"}</td>
                          <td>
                            <strong>{fmtMoney(b.net_pay)}</strong>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </>
            )}
          </div>
        </div>
      )}

      {/* Reports */}
      {tab === "reports" && (
        <div className="hr-card">
          <div className="hr-card-head">
            <h3>Payroll reconciliation &amp; variance</h3>
            {runs.length > 0 && (
              <select
                className="hr-select-sm"
                value={effectiveRunId}
                onChange={e => setSelectedRunId(e.target.value)}
              >
                {runs.map(r => (
                  <option key={r.id} value={r.id}>
                    {r.run_no || `Run #${r.id}`} ({r.period_start} →{" "}
                    {r.period_end})
                  </option>
                ))}
              </select>
            )}
          </div>
          <div className="hr-card-body">
            {!canReports ? (
              <p className="muted">
                Payroll reporting needs the payroll.reports duty.
              </p>
            ) : !currentRun && runs.length === 0 ? (
              <p className="muted">No payroll runs yet.</p>
            ) : (
              <>
                <div className="hr-stats-grid">
                  <div className="hr-stat-tile">
                    <p className="muted">Gross payroll</p>
                    <h2>{fmtMoney(currentRun?.gross_pay)}</h2>
                  </div>
                  <div className="hr-stat-tile">
                    <p className="muted">Total deductions</p>
                    <h2>{fmtMoney(currentRun?.total_deductions)}</h2>
                  </div>
                  <div className="hr-stat-tile">
                    <p className="muted">Net pay</p>
                    <h2>{fmtMoney(currentRun?.net_pay)}</h2>
                  </div>
                  <div className="hr-stat-tile">
                    <p className="muted">Employees in run</p>
                    <h2>{currentRun?.employee_count ?? "—"}</h2>
                  </div>
                </div>

                <p className="muted">
                  Net-pay variances versus the previous month are
                  flagged automatically in the Exception Centre.
                  Approved payroll posts GL journals automatically
                  {currentRun?.posted_at
                    ? ` — this run was posted ${new Date(
                        currentRun.posted_at
                      ).toLocaleString()}`
                    : " once the Finance Manager authorises payment"}
                  .
                </p>

                {exceptionItems.filter(x => x.code === "net_variance")
                  .length > 0 && (
                  <>
                    <h4>Variance vs previous run</h4>
                    <table className="hr-table">
                      <thead>
                        <tr>
                          <th>Employee</th>
                          <th>Change</th>
                        </tr>
                      </thead>
                      <tbody>
                        {exceptionItems
                          .filter(x => x.code === "net_variance")
                          .map((x, i) => (
                            <tr key={i}>
                              <td>
                                {x.employee_no} — {x.employee_name}
                              </td>
                              <td className="hr-truncate">{x.message}</td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </>
                )}
              </>
            )}
          </div>
        </div>
      )}

      {/* History */}
      {tab === "history" && (
        <div className="hr-card">
          <div className="hr-card-head">
            <h3>Payroll history</h3>
            <p className="muted">
              Every run, correction version and reversal stays here for
              audit and reporting.
            </p>
          </div>
          <div className="hr-card-body">
            {loading ? (
              <p className="muted">Loading…</p>
            ) : runs.length === 0 ? (
              <p className="muted">No payroll history yet.</p>
            ) : (
              <table className="hr-table">
                <thead>
                  <tr>
                    <th>Run</th>
                    <th>Period</th>
                    <th>Payment date</th>
                    <th>Status</th>
                    <th>Gross</th>
                    <th>Deductions</th>
                    <th>Net</th>
                    <th>Approved</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map(r => (
                    <tr key={r.id}>
                      <td>
                        {r.run_no || `#${r.id}`}
                        {r.is_current_version === false && (
                          <span className="hr-chip chip-muted">
                            superseded
                          </span>
                        )}
                      </td>
                      <td>
                        {r.period_start} → {r.period_end}
                      </td>
                      <td>{r.payment_date || "—"}</td>
                      <td>
                        <span
                          className={`hr-chip chip-status-${(
                            r.status || ""
                          ).toLowerCase()}`}
                        >
                          {r.status}
                        </span>
                      </td>
                      <td>{fmtMoney(r.gross_pay)}</td>
                      <td>{fmtMoney(r.total_deductions)}</td>
                      <td>
                        <strong>{fmtMoney(r.net_pay)}</strong>
                      </td>
                      <td>{r.approved_at ? "yes" : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      )}

      {showCreate && (
        <div className="drawer-backdrop" onClick={() => setShowCreate(false)}>
          <div className="hr-drawer" onClick={e => e.stopPropagation()}>
            <div className="hr-drawer-head">
              <h3>New Payroll Run</h3>
              <button
                className="btn btn-ghost hr-btn-sm"
                onClick={() => setShowCreate(false)}
              >
                Close
              </button>
            </div>
            <div className="hr-drawer-body">
              <p className="muted">
                Preparing a payroll run will consolidate all clock
                events for active employees within the period into
                approved timesheet rows. You can re-consolidate later
                to pick up corrections before calculating.
              </p>

              <div className="hr-form-row">
                <div>
                  <label className="form-label">Period Start</label>
                  <input
                    type="date"
                    value={form.period_start}
                    onChange={e =>
                      setForm({ ...form, period_start: e.target.value })
                    }
                  />
                </div>
                <div>
                  <label className="form-label">Period End</label>
                  <input
                    type="date"
                    value={form.period_end}
                    onChange={e =>
                      setForm({ ...form, period_end: e.target.value })
                    }
                  />
                </div>
              </div>

              <label className="form-label">Notes</label>
              <textarea
                rows={2}
                value={form.notes}
                onChange={e => setForm({ ...form, notes: e.target.value })}
              />

              <button className="btn btn-primary" onClick={createRun}>
                Prepare &amp; Consolidate
              </button>
            </div>
          </div>
        </div>
      )}
    </Shell>
  );
}
