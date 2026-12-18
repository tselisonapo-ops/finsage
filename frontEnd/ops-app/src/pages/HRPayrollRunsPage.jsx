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
} from "lucide-react";

import { getCompanyId, opsApi, hrApi, hasPermission } from "../api/api";
import Shell from "../components/Shell";

const STATUS_FLOW = ["draft", "calculated", "submitted", "approved", "posted"];

export default function HRPayrollRunsPage() {
  const companyId = getCompanyId();

  const [session, setSession] = useState(null);
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busyRunId, setBusyRunId] = useState(null);
  const [consolidation, setConsolidation] = useState(null);

  // Duty split: the single payroll-run feature belongs to the Payroll
  // Administrator. Viewing needs payroll.runs.view; acting on runs
  // (create / consolidate / calculate / submit / approve / post)
  // needs payroll.runs.manage.
  const canViewPayroll = hasPermission(session, "payroll.runs.view");
  const canManagePayroll = hasPermission(session, "payroll.runs.manage");

  // Create-run drawer
  const [showCreate, setShowCreate] = useState(false);
  const today = new Date().toISOString().slice(0, 10);
  const firstOfMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1)
    .toISOString()
    .slice(0, 10);
  const [form, setForm] = useState({
    period_start: firstOfMonth,
    period_end: today,
    notes: "",
  });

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
  }

  useEffect(() => {
    load();
  }, []);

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
        `Payroll run prepared. Attendance consolidated: ${result?.consolidation?.rows_inserted || 0} rows.`
      );
      setConsolidation(result?.consolidation || null);
      setShowCreate(false);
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
      let res;
      switch (action) {
        case "consolidate":
          res = await hrApi.consolidatePayrollRun(companyId, runId);
          setMessage(
            `Re-consolidated: ${res?.rows_inserted || 0} new rows, ${res?.rows_skipped_existing || 0} already existed.` +
              (res?.incomplete_clock_events
                ? ` ${res.incomplete_clock_events} days flagged as incomplete.`
                : "")
          );
          break;
        case "calculate":
          await hrApi.calculatePayrollRun(companyId, runId);
          setMessage("Payroll calculated.");
          break;
        case "submit":
          await hrApi.submitPayrollRun(companyId, runId);
          setMessage("Payroll submitted for approval.");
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

  return (
    <Shell session={session} active="hr-payroll">
      <div className="page-head">
        <div>
          <h1>Payroll Runs</h1>
          <p className="muted">
            Prepare a run, consolidate attendance, then calculate → submit →
            approve → post to GL. Payroll Administrator duty.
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

      {session && !canViewPayroll && (
        <div className="alert alert-error">
          <TriangleAlert size={16} />
          <span>
            Payroll runs are handled by the Payroll Administrator. Ask an
            administrator to assign you the Payroll Administrator role to
            work with payroll.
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

      <div className="hr-card">
        <div className="hr-card-body">
          {loading ? (
            <p className="muted">Loading…</p>
          ) : runs.length === 0 ? (
            <div className="empty-state">
              <FileSignature size={32} />
              <p>No payroll runs yet. Click "New Payroll Run" to start.</p>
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
                  const next = nextAction(status);
                  const isBusy = busyRunId === r.id;
                  const isPosted = status === "posted";
                  return (
                    <tr key={r.id}>
                      <td>
                        {r.period_start} → {r.period_end}
                      </td>
                      <td>
                        <span className={`hr-chip chip-status-${status}`}>
                          {r.status}
                        </span>
                      </td>
                      <td className="hr-truncate">{r.notes || "—"}</td>
                      <td>
                        {canManagePayroll ? (
                          <div className="btn-row">
                            <button
                              className="btn btn-ghost hr-btn-sm"
                              disabled={isBusy || isPosted}
                              onClick={() => runAction(r.id, "consolidate")}
                              title="Re-run attendance consolidation"
                            >
                              <RefreshCw size={14} /> Consolidate
                            </button>

                            {next === "calculate" && (
                              <button
                                className="btn btn-secondary hr-btn-sm"
                                disabled={isBusy}
                                onClick={() => runAction(r.id, "calculate")}
                              >
                                <Calculator size={14} /> Calculate
                              </button>
                            )}
                            {next === "submit" && (
                              <button
                                className="btn btn-secondary hr-btn-sm"
                                disabled={isBusy}
                                onClick={() => runAction(r.id, "submit")}
                              >
                                <Send size={14} /> Submit
                              </button>
                            )}
                            {next === "approve" && (
                              <button
                                className="btn btn-warning hr-btn-sm"
                                disabled={isBusy}
                                onClick={() => runAction(r.id, "approve")}
                              >
                                <CheckSquare size={14} /> Approve
                              </button>
                            )}
                            {next === "post" && (
                              <button
                                className="btn btn-success hr-btn-sm"
                                disabled={isBusy}
                                onClick={() => runAction(r.id, "post")}
                              >
                                <FileCheck2 size={14} /> Post to GL
                              </button>
                            )}
                            {isPosted && (
                              <span className="muted">
                                <CheckCircle2 size={14} /> Posted
                              </span>
                            )}
                          </div>
                        ) : (
                          <span className="muted">Payroll Administrator only</span>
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
                Incomplete clock events are flagged for supervisor review.
                Resolve them via the Attendance page, then re-consolidate
                before calculating.
              </p>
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
                Preparing a payroll run will consolidate all clock events
                for active employees within the period into approved
                timesheet rows. You can re-consolidate later to pick up
                corrections before calculating.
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
                Prepare & Consolidate
              </button>
            </div>
          </div>
        </div>
      )}
    </Shell>
  );
}
