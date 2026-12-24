/** Returns.jsx — Phase 5 returns & refunds (RMA lifecycle).
 *
 * requested → approved/rejected → receiving → received → refunded.
 * Resellable receipts restock through the inventory ledger; refunds are
 * capped by the order total minus refunds already recorded.
 */

import { useMemo, useState } from "react";
import { Undo2, CheckCheck, Wallet, PackageCheck, Plus } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import {
  PageHead, Card, Stat, Table, Tag, Drawer, Modal, toast, useAsync, StatsSkeleton, SearchInput, Select,
} from "../components/ui.jsx";
import { num, money, fmtDateTime, statusVariant } from "../utils/format.js";

const REASONS = [
  "Damaged in transit", "Wrong item received", "Not as described",
  "Size incorrect — customer exchange", "Customer changed mind", "No longer wanted",
];

export function Returns() {
  const { loading, data, reload } = useAsync(() => commerceApi.returns(), []);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("All");
  const [selected, setSelected] = useState(null);
  const [detail, setDetail] = useState(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const kpis = data?.kpis || {};
  const rows = useMemo(() => (data?.returns || []).filter((r) => {
    const statusOk = statusFilter === "All" ? true : r.status === statusFilter;
    const q = search.trim().toLowerCase();
    const searchOk = !q || [r.rma_number, r.order_number, r.customer_name]
      .some((v) => String(v || "").toLowerCase().includes(q));
    return statusOk && searchOk;
  }), [data, search, statusFilter]);

  async function openRma(row) {
    setSelected(row.id);
    setDetail(null);
    try {
      setDetail(await commerceApi.returnDetail(row.id));
    } catch (err) {
      toast(err.message || "Could not load RMA", "error");
      setSelected(null);
    }
  }

  async function reloadAll() {
    await reload();
    if (selected) {
      try {
        setDetail(await commerceApi.returnDetail(selected));
      } catch { /* closed */ }
    }
  }

  return (
    <>
      <PageHead
        kicker="Order operations"
        title="Returns & refunds"
        desc="RMA cases from customer requests to restock and refund — all posted to the ledger."
        actions={
          <button className="btn primary" onClick={() => setCreateOpen(true)}>
            <Plus size={13} /> New return
          </button>
        }
      />

      {loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Open RMAs" value={kpis.open || 0} icon={<Undo2 size={15} />} sub="approved or receiving" format={(v) => num(v)} />
          <Stat index={1} label="Awaiting decision" value={kpis.awaiting_approval || 0} tone="amber" icon={<CheckCheck size={15} />} sub="requests to approve or reject" format={(v) => num(v)} />
          <Stat index={2} label="Refunded this month" value={kpis.refunded_month || 0} tone="green" icon={<Wallet size={15} />} sub="across all channels" format={(v) => money(v)} />
          <Stat index={3} label="Completed" value={kpis.completed || 0} icon={<PackageCheck size={15} />} sub="received or refunded" format={(v) => num(v)} />
        </div>
      )}

      <Card
        title="RMA cases"
        sub="Return merchandise authorisations"
        className="rise"
        style={{ "--i": 3, marginTop: 4 }}
        action={
          <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
            <SearchInput value={search} onChange={setSearch} placeholder="RMA, order, customer…" width={220} />
            <Select
              value={statusFilter}
              onChange={setStatusFilter}
              options={["All", "requested", "approved", "receiving", "received", "refunded", "rejected"].map((s) => ({ value: s, label: s === "All" ? "All statuses" : s }))}
              width={150}
            />
          </div>
        }
      >
        <Table
          keyField="id"
          empty="No returns yet — create one from a paid order"
          columns={[
            { key: "rma_number", label: "RMA", render: (r) => <span className="cell-main">{r.rma_number}</span> },
            { key: "order_number", label: "Order" },
            { key: "channel", label: "Channel" },
            { key: "customer_name", label: "Customer", render: (r) => r.customer_name || "—" },
            { key: "units", label: "Units", num: true },
            { key: "reason", label: "Reason", render: (r) => r.reason || "—" },
            { key: "requested_total", label: "Value", render: (r) => money(r.requested_total, r.currency || "ZAR") },
            { key: "refunded_total", label: "Refunded", render: (r) => r.refunded_total ? money(r.refunded_total, r.currency || "ZAR") : "—" },
            { key: "status", label: "Status", render: (r) => <Tag variant={statusVariant(r.status === "received" ? "completed" : r.status)}>{r.status_label}</Tag> },
            { key: "requested_at", label: "Requested", render: (r) => fmtDateTime(r.requested_at) },
            { key: "actions", label: "", render: (r) => <button className="btn sm" onClick={() => openRma(r)}>Open</button> },
          ]}
          rows={rows}
        />
      </Card>

      <RmaDrawer
        rmaId={selected}
        detail={detail}
        onClose={() => { setSelected(null); setDetail(null); }}
        onChanged={reloadAll}
        setBusy={setBusy}
        busy={busy}
      />
      <CreateReturnModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={(rma) => {
          setCreateOpen(false);
          toast(`${rma.rma_number} created — awaiting decision`, "ok");
          reload();
        }}
      />
    </>
  );
}

function RmaDrawer({ rmaId, detail, onClose, onChanged, setBusy, busy }) {
  const [receiveQty, setReceiveQty] = useState({});
  const [conditions, setConditions] = useState({});
  const [refundOpen, setRefundOpen] = useState(false);
  const [refundAmount, setRefundAmount] = useState("");
  const [refundMethod, setRefundMethod] = useState("original_payment");
  const [refundRef, setRefundRef] = useState("");

  const rma = detail?.return;
  const lines = detail?.lines || [];
  const status = rma?.status || "";
  const canDecide = status === "requested";
  const canReceive = status === "approved" || status === "receiving";
  const remaining = rma
    ? Math.max(0, (rma.requested_total || 0) - (rma.refunded_total || 0))
    : 0;

  async function act(fn, okMsg) {
    setBusy(true);
    try {
      const res = await fn();
      toast(typeof okMsg === "function" ? okMsg(res) : okMsg, "ok");
      await onChanged();
      if (res?.close) onClose();
    } catch (err) {
      toast(err.message || "Action failed", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Drawer
      open={Boolean(rmaId)}
      onClose={onClose}
      title={rma ? `${rma.rma_number} — ${rma.order_number}` : "Loading RMA…"}
      sub={rma ? `${rma.status_label} · ${rma.channel || ""} · resolution: ${rma.resolution}` : ""}
      footer={
        rma && (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {canDecide && (
              <>
                <button className="btn primary" disabled={busy}
                  onClick={() => act(() => commerceApi.decideReturn(rma.id, true, "Approved"),
                    "RMA approved — warehouse can receive stock")}>
                  Approve
                </button>
                <button className="btn danger" disabled={busy}
                  onClick={() => act(() => commerceApi.decideReturn(rma.id, false, "Rejected"),
                    "RMA rejected")}>
                  Reject
                </button>
              </>
            )}
            {canReceive && (
              <button className="btn primary" disabled={busy}
                onClick={() => act(
                  () => commerceApi.receiveReturn(rma.id, lines.map((l) => ({
                    line_id: l.id,
                    qty_received: Number(receiveQty[l.id] ?? 0),
                    condition: conditions[l.id] || l.item_condition,
                  }))),
                  (r) => r.restocked?.length
                    ? `Received — ${r.restocked.length} line(s) restocked`
                    : `Receipt saved (${r.status_label || r.status})`)}>
                Save receipts
              </button>
            )}
            {canReceive && remaining > 0 && (
              <button className="btn" disabled={busy}
                onClick={() => { setRefundAmount(String(remaining.toFixed(2))); setRefundOpen(true); }}>
                Record refund
              </button>
            )}
          </div>
        )
      }
    >
      {!rma ? (
        <p style={{ color: "var(--muted-2)" }}>Loading…</p>
      ) : (
        <>
          <div className="grid cols-2" style={{ gap: 10, marginBottom: 14 }}>
            <Kv k="Customer" v={rma.customer_name || "—"} />
            <Kv k="Reason" v={rma.reason || "—"} />
            <Kv k="Requested value" v={money(rma.requested_total, rma.currency || "ZAR")} />
            <Kv k="Refunded so far" v={money(rma.refunded_total, rma.currency || "ZAR")} />
            <Kv k="Restock" v={rma.restock ? "Yes — resellable items return to stock" : "No"} />
            <Kv k="Requested" v={fmtDateTime(rma.requested_at)} />
            {rma.customer_note && <Kv k="Customer note" v={rma.customer_note} />}
            {rma.internal_note && <Kv k="Internal note" v={rma.internal_note} />}
          </div>

          <div className="eyebrow" style={{ marginBottom: 8 }}>Lines</div>
          <Table
            keyField="id"
            empty="No lines"
            columns={[
              { key: "sku", label: "SKU", render: (r) => <span className="cell-main">{r.sku}</span> },
              { key: "title", label: "Product" },
              { key: "unit_price", label: "Price", render: (r) => money(r.unit_price) },
              { key: "qty_returned", label: "Authorised", num: true },
              { key: "qty_received", label: "Received", num: true },
              canReceive ? {
                key: "receive_input", label: "Receive now",
                render: (r) => {
                  const outstanding = (r.qty_returned || 0) - (r.qty_received || 0);
                  return (
                    <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                      <input className="field" type="number" min="0" max={outstanding}
                        value={receiveQty[r.id] ?? outstanding}
                        onChange={(e) => setReceiveQty({ ...receiveQty, [r.id]: e.target.value })}
                        style={{ width: 64 }} />
                      <select className="field" style={{ width: 108 }}
                        value={conditions[r.id] || r.item_condition}
                        onChange={(e) => setConditions({ ...conditions, [r.id]: e.target.value })}>
                        {["resellable", "damaged", "quarantine"].map((c) => (
                          <option key={c} value={c}>{c}</option>
                        ))}
                      </select>
                    </div>
                  );
                },
              } : {
                key: "item_condition", label: "Condition",
                render: (r) => <Tag variant={r.item_condition === "resellable" ? "ok" : r.item_condition === "damaged" ? "bad" : "neutral"}>{r.item_condition}</Tag>,
              },
            ]}
            rows={lines}
          />

          {canReceive && (
            <p style={{ fontSize: 12, color: "var(--muted-2)", marginTop: 8 }}>
              Resellable receipts post straight back into the inventory ledger
              (source <code>commerce</code>). Damaged units are recorded but not restocked.
            </p>
          )}

          {(detail?.refunds || []).length > 0 && (
            <>
              <div className="eyebrow" style={{ margin: "16px 0 8px" }}>Refunds</div>
              <Table
                keyField="id"
                empty=""
                columns={[
                  { key: "amount", label: "Amount", render: (r) => money(r.amount, r.currency || "ZAR") },
                  { key: "method", label: "Method", render: (r) => String(r.method).replace("_", " ") },
                  { key: "provider_ref", label: "Reference", render: (r) => r.provider_ref || "—" },
                  { key: "created_at", label: "Recorded", render: (r) => fmtDateTime(r.created_at) },
                ]}
                rows={detail.refunds}
              />
            </>
          )}

          <Modal
            open={refundOpen}
            onClose={() => setRefundOpen(false)}
            title="Record refund"
            sub={`${rma.rma_number} · ${money(remaining, rma.currency || "ZAR")} outstanding`}
            footer={
              <>
                <button className="btn" onClick={() => setRefundOpen(false)}>Cancel</button>
                <button className="btn primary" disabled={busy || !Number(refundAmount)}
                  onClick={() => act(async () => {
                    const res = await commerceApi.refundReturn(rma.id, {
                      amount: Number(refundAmount),
                      method: refundMethod,
                      provider_ref: refundRef,
                    });
                    setRefundOpen(false);
                    return { ...res, close: false };
                  }, (r) => `Refund ${money(r.amount)} recorded — ${money(r.refunded_total)} total`)}>
                  Record refund
                </button>
              </>
            }
          >
            <div className="grid cols-2" style={{ gap: 10 }}>
              <label style={{ display: "grid", gap: 4 }}>
                <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Amount (ZAR)</span>
                <input className="field" type="number" min="0" step="0.01" value={refundAmount}
                  onChange={(e) => setRefundAmount(e.target.value)} />
              </label>
              <label style={{ display: "grid", gap: 4 }}>
                <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Method</span>
                <Select value={refundMethod} onChange={setRefundMethod}
                  options={["original_payment", "store_credit", "manual"].map((m) => ({ value: m, label: m.replace("_", " ") }))} width="100%" />
              </label>
              <label style={{ display: "grid", gap: 4, gridColumn: "1 / -1" }}>
                <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Provider reference</span>
                <input className="field" value={refundRef} placeholder="gateway / marketplace refund id"
                  onChange={(e) => setRefundRef(e.target.value)} />
              </label>
            </div>
          </Modal>
        </>
      )}
    </Drawer>
  );
}

function CreateReturnModal({ open, onClose, onCreated }) {
  const [step, setStep] = useState(1);
  const [orders, setOrders] = useState(null);
  const [orderNumber, setOrderNumber] = useState("");
  const [order, setOrder] = useState(null);
  const [lineSel, setLineSel] = useState({});     // order_item_id -> {qty, condition}
  const [reason, setReason] = useState(REASONS[0]);
  const [resolution, setResolution] = useState("refund");
  const [restock, setRestock] = useState(true);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  async function loadOrders(q = "") {
    try {
      const res = await commerceApi.orders({ q, limit: 30 });
      setOrders((res.orders || []).filter((o) => !["pending", "cancelled"].includes(String(o.status || "").toLowerCase())));
    } catch (err) {
      toast(err.message || "Could not load orders", "error");
    }
  }

  async function pickOrder(num) {
    setOrderNumber(num);
    try {
      const res = await commerceApi.orderDetail(num);
      setOrder(res);
      setLineSel({});
      setStep(2);
    } catch (err) {
      toast(err.message || "Could not load order", "error");
    }
  }

  async function submit() {
    const lines = Object.entries(lineSel)
      .filter(([, v]) => Number(v.qty) > 0)
      .map(([id, v]) => ({ order_item_id: Number(id), qty: Number(v.qty), condition: v.condition || "resellable" }));
    if (!lines.length) { toast("Select at least one line to return", "warn"); return; }
    setBusy(true);
    try {
      const rma = await commerceApi.createReturn({
        order_number: orderNumber, lines, reason, resolution, restock,
        customer_note: note,
      });
      onCreated(rma);
    } catch (err) {
      toast(err.message || "Could not create return", "error");
    } finally {
      setBusy(false);
    }
  }

  function reset() {
    setStep(1); setOrder(null); setOrderNumber(""); setLineSel({}); setNote("");
  }

  return (
    <Modal
      open={open}
      onClose={() => { onClose(); reset(); }}
      title="New return (RMA)"
      sub={step === 1 ? "Pick the original order" : `${orderNumber} — choose lines, reason and resolution`}
      footer={
        step === 1 ? (
          <button className="btn" onClick={() => { onClose(); reset(); }}>Close</button>
        ) : (
          <>
            <button className="btn" onClick={() => setStep(1)}>Back</button>
            <button className="btn primary" disabled={busy} onClick={submit}>Create RMA</button>
          </>
        )
      }
    >
      {step === 1 ? (
        orders === null ? (
          <p style={{ color: "var(--muted-2)" }}>Loading orders…</p>
        ) : orders.length === 0 ? (
          <p style={{ color: "var(--muted-2)" }}>No eligible orders found.</p>
        ) : (
          <div style={{ display: "grid", gap: 8 }}>
            {orders.map((o) => (
              <button key={o.order_number} className="btn" style={{ justifyContent: "space-between", display: "flex" }}
                onClick={() => pickOrder(o.order_number)}>
                <span>{o.order_number} · {o.customer_name || "guest"}</span>
                <span style={{ color: "var(--muted-2)" }}>{money(o.total, o.currency || "ZAR")}</span>
              </button>
            ))}
          </div>
        )
      ) : (
        <>
          <Table
            keyField="id"
            empty="No lines"
            columns={[
              { key: "sku", label: "SKU", render: (r) => <span className="cell-main">{r.sku}</span> },
              { key: "name", label: "Product" },
              { key: "unit_price", label: "Price", render: (r) => money(r.unit_price) },
              { key: "qty", label: "Ordered", num: true },
              {
                key: "ret_qty", label: "Return qty",
                render: (r) => (
                  <input className="field" type="number" min="0" max={r.qty}
                    value={lineSel[r.id]?.qty ?? 0}
                    onChange={(e) => setLineSel({
                      ...lineSel,
                      [r.id]: { qty: e.target.value, condition: lineSel[r.id]?.condition || "resellable" },
                    })}
                    style={{ width: 70 }} />
                ),
              },
              {
                key: "condition", label: "Expected condition",
                render: (r) => (
                  <select className="field" style={{ width: 110 }}
                    value={lineSel[r.id]?.condition || "resellable"}
                    onChange={(e) => setLineSel({
                      ...lineSel,
                      [r.id]: { qty: lineSel[r.id]?.qty ?? 0, condition: e.target.value },
                    })}>
                    {["resellable", "damaged", "quarantine"].map((c) => <option key={c} value={c}>{c}</option>)}
                  </select>
                ),
              },
            ]}
            rows={order?.items || []}
          />
          <div className="grid cols-2" style={{ gap: 10, marginTop: 14 }}>
            <label style={{ display: "grid", gap: 4 }}>
              <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Reason</span>
              <Select value={reason} onChange={setReason} options={REASONS.map((r) => ({ value: r, label: r }))} width="100%" />
            </label>
            <label style={{ display: "grid", gap: 4 }}>
              <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Resolution</span>
              <Select value={resolution} onChange={setResolution}
                options={["refund", "replace", "store_credit"].map((r) => ({ value: r, label: r.replace("_", " ") }))} width="100%" />
            </label>
            <label style={{ display: "grid", gap: 4, gridColumn: "1 / -1" }}>
              <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Customer note</span>
              <input className="field" value={note} onChange={(e) => setNote(e.target.value)}
                placeholder="what the customer said" />
            </label>
            <label style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 12.5 }}>
              <input type="checkbox" checked={restock} onChange={(e) => setRestock(e.target.checked)} />
              Restock resellable items on receipt
            </label>
          </div>
        </>
      )}
    </Modal>
  );
}

function Kv({ k, v }) {
  return (
    <div style={{ fontSize: 12.5 }}>
      <div style={{ color: "var(--muted-2)", fontSize: 11, marginBottom: 2 }}>{k}</div>
      <div>{v}</div>
    </div>
  );
}
