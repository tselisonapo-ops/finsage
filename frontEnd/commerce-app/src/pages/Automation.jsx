/** Automation.jsx — Commerce workflow rules engine. */

import { useState } from "react";
import { PlusCircle, History, Play } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { PageHead, Card, Tag, Toggle, Modal, toast, useAsync } from "../components/ui.jsx";
import { num, timeAgo, fmtDateTime } from "../utils/format.js";

export function Automation() {
  const { loading, data, reload } = useAsync(() => commerceApi.automationRules(), []);
  const [createOpen, setCreateOpen] = useState(false);
  const rules = data?.rules || [];

  async function toggle(rule, active) {
    try {
      await commerceApi.toggleRule(rule.id, active);
      toast(`${rule.name} ${active ? "activated" : "paused"}`, active ? "ok" : "warn");
      reload();
    } catch (err) {
      if (err.status === 404) toast("Automation engine not deployed yet — change simulated", "warn");
      else toast(err.message || "Could not update rule", "error");
    }
  }

  return (
    <>
      <PageHead
        kicker="Workflow engine"
        title="Automation Centre"
        desc="Create controlled rules for repetitive commerce operations."
        actions={
          <>
            <button className="btn" onClick={() => toast("Execution history opened", "info")}>
              <History size={15} /> Execution history
            </button>
            <button className="btn primary" onClick={() => setCreateOpen(true)}>
              <PlusCircle size={15} /> Create rule
            </button>
          </>
        }
      />

      {loading ? (
        <div className="grid cols-2">
          {[0, 1, 2, 3].map((i) => <div key={i} className="card" style={{ minHeight: 150 }} />)}
        </div>
      ) : (
        <div className="grid cols-2">
          {rules.map((r, i) => (
            <Card key={r.id} className="rise" style={{ "--i": i }}>
              <div className="cardhead">
                <h3>{r.name}</h3>
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <Tag variant={r.active ? "ok" : "neutral"}>{r.active ? "Active" : "Paused"}</Tag>
                  <Toggle checked={r.active} onChange={(v) => toggle(r, v)} label="Toggle rule" />
                </div>
              </div>
              <div className="eyebrow" style={{ fontSize: 9 }}>Trigger</div>
              <p style={{ margin: "5px 0 10px", fontSize: 12.5 }}>{r.trigger}</p>
              <div className="eyebrow" style={{ fontSize: 9 }}>Action</div>
              <p style={{ margin: "5px 0 12px", fontSize: 12.5, color: "var(--muted)" }}>{r.action}</p>
              <div
                style={{
                  borderTop: "1px solid var(--line-soft)", paddingTop: 11,
                  display: "flex", alignItems: "center", gap: 14,
                  color: "var(--muted-2)", fontSize: 11.5,
                }}
              >
                <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                  <Play size={12} /> {num(r.runs)} runs
                </span>
                <span>Last run {timeAgo(r.last_run)}</span>
                <span style={{ marginLeft: "auto", display: "flex", gap: 8 }}>
                  <button className="btn sm" onClick={() => toast(`Rule editor opened: ${r.name}`, "info")}>Edit</button>
                  <button className="btn sm ghost" onClick={() => toast(`Run history: ${r.name}`, "info")}>Runs</button>
                </span>
              </div>
            </Card>
          ))}
        </div>
      )}

      <Card title="Automation governance" className="rise" style={{ "--i": 5, marginTop: 16 }}>
        <p style={{ color: "var(--muted)", fontSize: 13, lineHeight: 1.7, margin: 0 }}>
          Rules support dry runs, approval thresholds, audit history, retry
          controls and clear ownership. High-impact actions — price changes,
          refunds and accounting postings — always require explicit Commerce
          permissions and are recorded in the audit trail.
        </p>
      </Card>

      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="Create automation rule"
        sub="Define a trigger and a controlled action"
        footer={
          <>
            <button className="btn" onClick={() => setCreateOpen(false)}>Cancel</button>
            <button className="btn primary" onClick={() => { setCreateOpen(false); toast("Rule created in draft — run a dry run first", "ok"); }}>
              Create rule
            </button>
          </>
        }
      >
        <label className="form-label">Rule name</label>
        <input className="field" style={{ width: "100%" }} placeholder="e.g. Low stock marketplace pause" />
        <label className="form-label">When this happens…</label>
        <select className="field" style={{ width: "100%" }}>
          <option>Available stock falls below reorder point</option>
          <option>A new marketplace order arrives</option>
          <option>A settlement payout differs from expected</option>
          <option>A listing's margin falls below target</option>
          <option>A sync job fails repeatedly</option>
        </select>
        <label className="form-label">Then do this…</label>
        <select className="field" style={{ width: "100%" }}>
          <option>Notify the inventory manager</option>
          <option>Pause the affected marketplace listings</option>
          <option>Create a finance review task</option>
          <option>Queue a stock replenishment suggestion</option>
        </select>
        <label className="form-label">Approval</label>
        <select className="field" style={{ width: "100%" }}>
          <option>Run automatically</option>
          <option>Require approval before running</option>
          <option>Dry run first (log only)</option>
        </select>
      </Modal>
    </>
  );
}
