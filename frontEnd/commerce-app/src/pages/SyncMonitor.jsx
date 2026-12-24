/** SyncMonitor.jsx — Sync monitoring & reconciliation (Phase 3).
 *
 *  Run history for the connector engine: every scheduled poll, webhook
 *  trigger, manual sync and retry is a commerce_sync_logs row with its
 *  counts and error detail. Failed runs can be retried immediately
 *  (backoff retries run automatically in the engine).
 */

import { useState } from "react";
import { RefreshCw, RotateCcw, Activity, CheckCircle2, XCircle, Timer } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { PageHead, Card, Table, Tag, SearchInput, Select, toast, useAsync, StatsSkeleton } from "../components/ui.jsx";
import { num, fmtDateTime, timeAgo } from "../utils/format.js";

const STATUS_OPTS = [
  { value: "", label: "All statuses" },
  { value: "success", label: "Success" },
  { value: "partial", label: "Partial" },
  { value: "failed", label: "Failed" },
  { value: "running", label: "Running" },
  { value: "queued", label: "Queued" },
];

export function SyncMonitor() {
  const [channel, setChannel] = useState("");
  const [status, setStatus] = useState("");
  const [retrying, setRetrying] = useState(null);

  const connections = useAsync(() => commerceApi.connections(), []);
  const runs = useAsync(
    () => commerceApi.syncRuns({ channel, status, limit: 100 }),
    [channel, status]
  );

  const channelOpts = [
    { value: "", label: "All connections" },
    ...(connections.data?.connections || []).map((c) => ({
      value: c.provider_key, label: c.provider,
    })),
  ];

  async function retry(run) {
    setRetrying(run.id);
    try {
      const res = await commerceApi.retrySyncRun(run.id);
      const result = res.result || {};
      toast(
        result.ok ? `Run #${run.id} completed — ${result.status}` : `Run #${run.id} failed again`,
        result.ok ? "ok" : "error"
      );
      runs.reload();
    } catch (err) {
      toast(err.message || "Retry failed", "error");
    } finally {
      setRetrying(null);
    }
  }

  const kpis = runs.data?.kpis || {};

  return (
    <>
      <PageHead
        kicker="Connector engine · Monitoring"
        title="Sync monitor"
        desc="Every synchronisation run — scheduled polls, webhook triggers, manual syncs and retries — with full counts and error detail."
      />

      {runs.loading ? (
        <StatsSkeleton count={4} />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Successful runs" value={kpis.ok_7d || 0} tone="green" icon={<CheckCircle2 size={15} />} sub="last 7 days" format={(v) => num(v)} />
          <Stat index={1} label="Failed runs" value={kpis.failed_7d || 0} tone="red" icon={<XCircle size={15} />} sub="retried with backoff" format={(v) => num(v)} />
          <Stat index={2} label="Retried jobs" value={kpis.retried_7d || 0} tone="amber" icon={<RotateCcw size={15} />} sub="recovered or still failing" format={(v) => num(v)} />
          <Stat index={3} label="In flight" value={kpis.in_flight || 0} tone="cyan" icon={<Timer size={15} />} sub="running or queued right now" format={(v) => num(v)} />
        </div>
      )}

      <Card
        title="Run history"
        sub="commerce_sync_logs — one row per run, all triggers"
        className="rise"
        style={{ "--i": 1 }}
        action={
          <div style={{ display: "flex", gap: 9, flexWrap: "wrap" }}>
            <Select value={channel} onChange={setChannel} options={channelOpts} width={180} />
            <Select value={status} onChange={setStatus} options={STATUS_OPTS} width={140} />
            <button className="btn sm" onClick={() => runs.reload()} title="Refresh">
              <RefreshCw size={13} />
            </button>
          </div>
        }
      >
        {runs.loading ? (
          <StatsSkeleton />
        ) : (
          <Table
            keyField="id"
            empty="No sync runs match those filters"
            columns={[
              { key: "id", label: "Run", width: 70, render: (r) => <span className="cell-main">#{r.id}</span> },
              { key: "provider", label: "Connection" },
              { key: "operation", label: "Operations", render: (r) => <span style={{ fontFamily: "ui-monospace, monospace", fontSize: 11.5 }}>{r.operation}</span> },
              { key: "trigger", label: "Trigger", render: (r) => (
                <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                  <Activity size={12} /> {r.trigger}
                </span>
              ) },
              { key: "status", label: "Status", render: (r) => <Tag>{r.status}</Tag> },
              { key: "fetched", label: "Fetched", num: true, render: (r) => num(r.records_fetched) },
              { key: "created", label: "New", num: true, render: (r) => num(r.records_created) },
              { key: "updated", label: "Updated", num: true, render: (r) => num(r.records_updated) },
              { key: "failed", label: "Failed", num: true, render: (r) => (r.records_failed ? <b style={{ color: "#ff9cac" }}>{num(r.records_failed)}</b> : num(r.records_failed)) },
              { key: "retry_count", label: "Retries", num: true, render: (r) => (r.retry_count ? <b style={{ color: "#f6bd60" }}>{num(r.retry_count)}</b> : "—") },
              { key: "started_at", label: "Started", render: (r) => fmtDateTime(r.started_at) },
              { key: "finished_at", label: "Finished", render: (r) => (r.finished_at ? timeAgo(r.finished_at) : "—") },
              {
                key: "actions", label: "", width: 90,
                render: (r) =>
                  ["failed", "partial"].includes(r.status) && r.provider ? (
                    <button className="btn sm" disabled={retrying === r.id} onClick={() => retry(r)}>
                      <RotateCcw size={12} /> {retrying === r.id ? "…" : "Retry"}
                    </button>
                  ) : r.error_detail ? (
                    <span title={r.error_detail} style={{ color: "#ff9cac", fontSize: 11 }}>error ↗</span>
                  ) : null,
              },
            ]}
            rows={runs.data?.runs || []}
          />
        )}
      </Card>

      <div style={{ marginTop: 16, padding: 13, borderRadius: 10, fontSize: 11.5, background: "#0a1b2b", color: "#a9c0d8", lineHeight: 1.6 }}>
        <b style={{ color: "#cfe3f6" }}>Retry policy</b> — failed runs retry with
        exponential backoff (1 → 2 → 4 → … 30 minutes). Three consecutive
        failures escalate the connection to <b>action required</b>; the error
        detail above is the provider's own response. Reconciliation reports are
        also persisted here (operation <code>reconciliation</code>).
      </div>
    </>
  );
}

function Stat({ label, value, icon, tone = "", sub, format, index = 0 }) {
  return (
    <div className="card hover rise" style={{ "--i": index }}>
      <div className="stat-top">
        <span>{label}</span>
        {icon ? <span className={`stat-icon ${tone}`}>{icon}</span> : null}
      </div>
      <div className="stat-value">{format ? format(value) : num(value)}</div>
      <div className="stat-top">
        <span className="muted" style={{ color: "var(--muted-2)", fontSize: 11 }}>{sub}</span>
      </div>
    </div>
  );
}
