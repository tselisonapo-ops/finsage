/** Reconciliation.jsx — settlement differences and the exception queue.
 *
 * Every settlement line is matched against imported orders, fee events
 * and refunds. Anything that does not match lands here for a finance
 * decision: accept the difference, write it off, or manually match it
 * to an order. Nothing reaches the GL with open exceptions.
 */

import { useState } from "react";
import { ShieldQuestion, CheckCheck, Archive, Link2 } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import {
  PageHead, Card, Stat, Table, Tag, Modal, toast, useAsync, StatsSkeleton, Select,
} from "../components/ui.jsx";
import { money, moneyShort, num, fmtDateTime } from "../utils/format.js";

const REASON_LABELS = {
  unmatched: "Unmatched",
  amount_variance: "Amount variance",
  missing_order: "Missing order",
  duplicate_refund: "Duplicate refund",
  manual_review: "Manual review",
};

export function Reconciliation() {
  const { company } = useCommerce();
  const currency = company?.currency || "ZAR";
  const [statusFilter, setStatusFilter] = useState("open");
  const [resolveRow, setResolveRow] = useState(null);
  const [busy, setBusy] = useState(false);

  const exceptions = useAsync(
    () => commerceApi.reconciliationExceptions(statusFilter), [statusFilter]);

  const rows = exceptions.data?.exceptions || [];

  async function resolve(action, note) {
    setBusy(true);
    try {
      const r = await commerceApi.resolveException(resolveRow.id, { action, note });
      toast(`Exception ${resolveRow.id}: ${r.status.replace("_", " ")}`, "ok");
      setResolveRow(null);
      exceptions.reload();
    } catch (err) {
      toast(err.message || "Could not resolve exception", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHead
        kicker="Financial intelligence"
        title="Reconciliation"
        desc="Settlement differences are never absorbed silently — they queue here until finance decides."
        actions={
          <Select value={statusFilter} onChange={setStatusFilter} width={170}
                  options={[
                    { value: "open", label: "Open exceptions" },
                    { value: "resolved", label: "Resolved" },
                    { value: "accepted", label: "Accepted" },
                    { value: "written_off", label: "Written off" },
                    { value: "all", label: "All" },
                  ]} />
        }
      />

      {exceptions.loading ? (
        <StatsSkeleton count={3} />
      ) : (
        <div className="grid cols-3" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Open exceptions" value={exceptions.data?.open_count || 0}
                icon={<ShieldQuestion size={15} />} tone={exceptions.data?.open_count ? "red" : "green"}
                sub="waiting on finance" format={(v) => num(v)} />
          <Stat index={1} label="Open value" value={exceptions.data?.open_value || 0}
                icon={<Archive size={15} />} tone="amber"
                sub="reported on statements" format={(v) => moneyShort(v, currency)} />
          <Stat index={2} label="Resolved" value={rows.filter((r) => r.status !== "open").length}
                icon={<CheckCheck size={15} />} sub="in this view"
                format={(v) => num(v)} />
        </div>
      )}

      <Card
        title="Exception queue"
        sub="Unmatched settlement lines and variances — resolve before approval"
        className="rise"
        style={{ "--i": 2 }}
      >
        <Table
          keyField="id"
          empty={statusFilter === "open"
            ? "No open exceptions — reconciliation is clean"
            : "Nothing recorded in this view yet"}
          columns={[
            { key: "id", label: "Exception", render: (r) => (
              <div>
                <div className="cell-main">EXC-{String(r.id).padStart(4, "0")}</div>
                <div className="cell-sub">{fmtDateTime(r.created_at)}</div>
              </div>
            ) },
            { key: "channel", label: "Channel" },
            { key: "period_label", label: "Period" },
            { key: "reason", label: "Reason", render: (r) => (
              <Tag variant={r.status === "open" ? "bad" : "ok"}>
                {REASON_LABELS[r.reason] || r.reason}
              </Tag>
            ) },
            { key: "line_type", label: "Line", render: (r) => (
              <div>
                <div className="cell-main">{r.line_type || "—"}</div>
                <div className="cell-sub">{r.external_ref || "no external ref"}</div>
              </div>
            ) },
            { key: "expected", label: "Expected", num: true,
              render: (r) => (r.expected_amount == null ? <span className="muted">—</span> : money(r.expected_amount, currency)) },
            { key: "reported", label: "Reported", num: true,
              render: (r) => money(r.reported_amount ?? 0, currency) },
            { key: "status", label: "Status", render: (r) => (
              <Tag variant={r.status === "open" ? "pending" : r.status === "accepted" ? "info" : "ok"}>
                {r.status.replace("_", " ")}
              </Tag>
            ) },
            { key: "actions", label: "", render: (r) => (
              r.status === "open" ? (
                <button className="btn" style={{ padding: "5px 10px", fontSize: 12 }}
                        onClick={() => setResolveRow(r)}>
                  Resolve
                </button>
              ) : (
                <span className="cell-sub" title={r.resolution_note}>
                  {r.resolution_note ? r.resolution_note.slice(0, 40) : "—"}
                </span>
              )
            ) },
          ]}
          rows={rows}
        />
      </Card>

      <ResolveModal
        row={resolveRow}
        currency={currency}
        busy={busy}
        onClose={() => setResolveRow(null)}
        onResolve={resolve}
      />
    </>
  );
}

function ResolveModal({ row, currency, busy, onClose, onResolve }) {
  const [note, setNote] = useState("");
  const [orderId, setOrderId] = useState("");
  if (!row) return null;
  const variance =
    row.expected_amount != null && row.reported_amount != null
      ? Math.round((row.reported_amount - row.expected_amount) * 100) / 100
      : null;
  return (
    <Modal
      open onClose={onClose}
      title={`Resolve exception EXC-${String(row.id).padStart(4, "0")}`}
      sub={`${row.channel || ""} ${row.period_label || ""} · ${row.line_type || "line"}`}
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn" disabled={busy} onClick={() => onResolve("write_off", note)}>
            <Archive size={13} /> Write off
          </button>
          <button className="btn primary" disabled={busy} onClick={() => onResolve("accept", note)}>
            <CheckCheck size={13} /> Accept difference
          </button>
        </>
      }
    >
      <div style={{ display: "grid", gap: 12 }}>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
          <div className="card" style={{ padding: "10px 12px" }}>
            <div className="cell-sub">Expected</div>
            <b>{row.expected_amount == null ? "—" : money(row.expected_amount, currency)}</b>
          </div>
          <div className="card" style={{ padding: "10px 12px" }}>
            <div className="cell-sub">Reported by marketplace</div>
            <b>{money(row.reported_amount ?? 0, currency)}</b>
          </div>
          <div className="card" style={{ padding: "10px 12px" }}>
            <div className="cell-sub">Variance</div>
            <b style={{ color: variance && Math.abs(variance) > 0.01 ? "#ff7185" : "#35d49a" }}>
              {variance == null ? "—" : `${variance > 0 ? "+" : ""}${money(variance, currency)}`}
            </b>
          </div>
        </div>
        <label className="form-label">Finance note
          <textarea className="field" rows={2} value={note}
                    placeholder="Why this difference is acceptable…"
                    onChange={(e) => setNote(e.target.value)} />
        </label>
        <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
          <input className="field" style={{ width: 160 }} placeholder="Order id"
                 value={orderId} onChange={(e) => setOrderId(e.target.value)} />
          <button className="btn" disabled={busy || !orderId.trim()}
                  onClick={() => onResolve("manual_match",
                    `${note} [order #${orderId.trim()}]`.trim(),
                    )}
                  title="Manually match this line to an order">
            <Link2 size={13} /> Manual match
          </button>
        </div>
        <p className="cell-sub" style={{ margin: 0 }}>
          Accepting books the difference into the settlement; manual match ties the
          line to a specific order. The settlement can only be approved once no open
          exceptions remain.
        </p>
      </div>
    </Modal>
  );
}
