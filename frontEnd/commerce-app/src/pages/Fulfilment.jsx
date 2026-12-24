/** Fulfilment.jsx — Phase 5 operations engine: pick, pack, dispatch.
 *
 * Real fulfilment runs (commerce_fulfilments) replace the Phase 2 derived
 * queue: per-line picking and packing, carrier + tracking capture at
 * dispatch, stock posted through the inventory ledger, and order events
 * on every transition.
 */

import { useMemo, useState } from "react";
import { PackageOpen, Box, Truck, AlertOctagon, Plus, RefreshCw } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import {
  PageHead, Card, Stat, Table, Tag, Drawer, Modal, toast, useAsync, StatsSkeleton, SearchInput, Select,
} from "../components/ui.jsx";
import { num, money, fmtDateTime, statusVariant } from "../utils/format.js";

const STAGES = [
  { key: "Picking", icon: <PackageOpen size={16} />, title: "Picking", sub: "Pull stock for the run" },
  { key: "Ready to pack", icon: <Box size={16} />, title: "Packing", sub: "Verify parcels and labels" },
  { key: "Ready to dispatch", icon: <Truck size={16} />, title: "Dispatch", sub: "Carrier, tracking, stock out" },
];

const CARRIERS = [
  "The Courier Guy", "CourierIt", "Pargo", "Takealot Fulfilment",
  "Dawn Wing", "Fastway", "Store pickup",
];

export function Fulfilment() {
  const { loading, data, reload } = useAsync(() => commerceApi.fulfilmentQueue(), []);
  const [activeStage, setActiveStage] = useState("All stages");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState(null);       // run id
  const [detail, setDetail] = useState(null);           // fetched detail
  const [createOpen, setCreateOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const kpis = data?.kpis || {};
  const rows = useMemo(() => (data?.queue || []).filter((r) => {
    const stageOk = activeStage === "All stages" ? true : r.stage === activeStage;
    const q = search.trim().toLowerCase();
    const searchOk = !q || [r.label, r.order_number, r.customer_name, r.tracking_number]
      .some((v) => String(v || "").toLowerCase().includes(q));
    return stageOk && searchOk;
  }), [data, activeStage, search]);

  async function openRun(row) {
    setSelected(row.id);
    setDetail(null);
    try {
      const d = await commerceApi.fulfilmentDetail(row.id);
      setDetail(d);
    } catch (err) {
      toast(err.message || "Could not load run", "error");
      setSelected(null);
    }
  }

  async function reloadAll() {
    await reload();
    if (selected) {
      try {
        setDetail(await commerceApi.fulfilmentDetail(selected));
      } catch { /* drawer closed elsewhere */ }
    }
  }

  return (
    <>
      <PageHead
        kicker="Order operations"
        title="Fulfilment"
        desc="Pick, pack and dispatch marketplace orders — every run posts to the inventory ledger."
        actions={
          <>
            <button className="btn" onClick={reloadAll}>
              <RefreshCw size={13} /> Refresh
            </button>
            <button className="btn primary" onClick={() => setCreateOpen(true)}>
              <Plus size={13} /> New fulfilment run
            </button>
          </>
        }
      />

      {loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Ready to pick" value={kpis.ready_to_pick || 0} icon={<PackageOpen size={15} />} sub="runs in the pick queue" format={(v) => num(v)} />
          <Stat index={1} label="Packing" value={kpis.ready_to_pack || 0} tone="amber" icon={<Box size={15} />} sub="picked, awaiting parcels" format={(v) => num(v)} />
          <Stat index={2} label="Ready to dispatch" value={kpis.ready_to_dispatch || 0} tone="amber" icon={<Truck size={15} />} sub="packed, need carrier" format={(v) => num(v)} />
          <Stat index={3} label="In transit" value={kpis.in_transit || 0} tone="green" icon={<Truck size={15} />} sub="with the carrier network" format={(v) => num(v)} />
        </div>
      )}

      <div className="grid cols-3">
        {STAGES.map((s, i) => {
          const count = (data?.queue || []).filter((q) => q.stage === s.key).length;
          return (
            <Card key={s.key} className="rise" style={{ "--i": i }}>
              <div className="eyebrow">Stage {i + 1}</div>
              <div className="channel-row" style={{ marginTop: 10 }}>
                <span className="stat-icon">{s.icon}</span>
                <div className="channel-info">
                  <b>{s.title}</b>
                  <small>{s.sub}</small>
                </div>
              </div>
              <div className="stat-value" style={{ fontSize: 24 }}>{num(count)}</div>
              <button className="btn" style={{ marginTop: 6 }} onClick={() => setActiveStage(s.key)}>
                Open stage <Truck size={13} />
              </button>
            </Card>
          );
        })}
      </div>

      <Card
        title="Fulfilment runs"
        sub="Every warehouse run — picks, packs and dispatches"
        className="rise"
        style={{ "--i": 4, marginTop: 16 }}
        action={
          <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
            <SearchInput value={search} onChange={setSearch} placeholder="Run, order, tracking…" width={220} />
            <div className="tabs">
              {["All stages", "Picking", "Ready to pack", "Packing", "Ready to dispatch", "In transit", "Cancelled"].map((s) => (
                <button key={s} className={activeStage === s ? "on" : ""} onClick={() => setActiveStage(s)}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        }
      >
        <Table
          keyField="id"
          empty="No fulfilment runs yet — create one from a paid order"
          columns={[
            { key: "label", label: "Run", render: (r) => <span className="cell-main">{r.label}</span> },
            { key: "order_number", label: "Order" },
            { key: "channel", label: "Channel" },
            { key: "customer_name", label: "Customer", render: (r) => r.customer_name || "—" },
            { key: "destination", label: "Destination", render: (r) => r.destination || "—" },
            { key: "units", label: "Units", num: true, render: (r) => `${num(r.units_picked)}/${num(r.units)} picked` },
            { key: "priority", label: "Priority", render: (r) => <Tag variant={r.priority === "Normal" ? "neutral" : "pending"}>{r.priority}</Tag> },
            { key: "stage", label: "Stage", render: (r) => <Tag variant={statusVariant(r.stage === "In transit" ? "dispatched" : r.stage)}>{r.stage}</Tag> },
            { key: "tracking", label: "Tracking", render: (r) => r.tracking_number || "—" },
            {
              key: "actions", label: "",
              render: (r) => <button className="btn sm" onClick={() => openRun(r)}>Open</button>,
            },
          ]}
          rows={rows}
        />
      </Card>

      <RunDrawer
        runId={selected}
        detail={detail}
        onClose={() => { setSelected(null); setDetail(null); }}
        onChanged={reloadAll}
        setBusy={setBusy}
        busy={busy}
      />
      <CreateRunModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={(run) => { setCreateOpen(false); toast(`Run ${run.label} created for ${run.order_number}`, "ok"); reload(); }}
      />
    </>
  );
}

/** Detail drawer — pick / pack / dispatch / complete / cancel per run. */
function RunDrawer({ runId, detail, onClose, onChanged, setBusy, busy }) {
  const [pickQty, setPickQty] = useState({});
  const [packQty, setPackQty] = useState({});
  const [carrier, setCarrier] = useState(CARRIERS[0]);
  const [tracking, setTracking] = useState("");
  const [cancelOpen, setCancelOpen] = useState(false);
  const [cancelReason, setCancelReason] = useState("");

  const run = detail?.fulfilment;
  const lines = detail?.lines || [];
  const stage = run?.stage || "";
  const canPick = stage === "Picking";
  const canPack = stage === "Ready to pack" || stage === "Packing";
  const canDispatch = stage === "Ready to dispatch";

  async function act(fn, okMsg) {
    setBusy(true);
    try {
      const res = await fn();
      toast(typeof okMsg === "function" ? okMsg(res) : okMsg, "ok");
      await onChanged();
      if (!res?.keepOpen) onClose();
    } catch (err) {
      toast(err.message || "Action failed", "error");
    } finally {
      setBusy(false);
    }
  }

  const pickLines = () => lines.map((l) => ({ line_id: l.id, qty: Number(pickQty[l.id] ?? l.qty_ordered) }));
  const packLines = () => lines.map((l) => ({ line_id: l.id, qty: Number(packQty[l.id] ?? l.qty_picked) }));

  return (
    <Drawer
      open={Boolean(runId)}
      onClose={onClose}
      title={run ? `${run.label} — ${run.order_number}` : "Loading run…"}
      sub={run ? `${run.stage} · ${run.channel || "manual order"} · ${run.warehouse || "Main warehouse"}` : ""}
      footer={
        run && (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {canPick && (
              <button className="btn primary" disabled={busy}
                onClick={() => act(() => commerceApi.pickFulfilment(run.id, pickLines()),
                  (r) => r.fully_picked ? "All lines picked" : "Partial pick saved")}>
                Save picks
              </button>
            )}
            {canPack && (
              <button className="btn primary" disabled={busy}
                onClick={() => act(() => commerceApi.packFulfilment(run.id, packLines()),
                  (r) => r.fully_packed ? "Run packed — ready to dispatch" : "Partial pack saved")}>
                Save packs
              </button>
            )}
            {canDispatch && (
              <button className="btn primary" disabled={busy || !tracking.trim()}
                title={tracking.trim() ? "" : "A tracking number is required"}
                onClick={() => act(() => commerceApi.dispatchFulfilment(run.id, { carrier, tracking_number: tracking }),
                  (r) => `Dispatched via ${r.carrier} — ${r.stock_postings?.length || 0} stock posting(s)`)}>
                Dispatch run
              </button>
            )}
            {stage === "In transit" && (
              <button className="btn primary" disabled={busy}
                onClick={() => act(() => commerceApi.completeFulfilment(run.id), "Run completed")}>
                Mark delivered
              </button>
            )}
            {run && !["Completed", "Cancelled"].includes(stage) && (
              <button className="btn danger" disabled={busy} onClick={() => setCancelOpen(true)}>
                Cancel run
              </button>
            )}
          </div>
        )
      }
    >
      {!run ? (
        <p style={{ color: "var(--muted-2)" }}>Loading…</p>
      ) : (
        <>
          <div className="grid cols-2" style={{ gap: 10, marginBottom: 14 }}>
            <Kv k="Priority" v={run.priority} />
            <Kv k="Units" v={`${run.units_picked ?? 0}/${run.units ?? 0}`} />
            <Kv k="Order total" v={money(run.order_total, run.order_currency || "ZAR")} />
            <Kv k="Created" v={fmtDateTime(run.created_at)} />
            {run.carrier && <Kv k="Carrier" v={run.carrier} />}
            {run.tracking_number && <Kv k="Tracking" v={run.tracking_number} />}
            {run.destination && <Kv k="Destination" v={run.destination} />}
            {run.notes && <Kv k="Notes" v={run.notes} />}
          </div>

          <div className="eyebrow" style={{ marginBottom: 8 }}>Lines</div>
          <Table
            keyField="id"
            empty="No lines"
            columns={[
              { key: "sku", label: "SKU", render: (r) => <span className="cell-main">{r.sku}</span> },
              { key: "title", label: "Product" },
              { key: "qty_ordered", label: "Ordered", num: true },
              { key: "qty_picked", label: "Picked", num: true },
              { key: "qty_packed", label: "Packed", num: true },
              canPick ? {
                key: "pick_input", label: "Pick qty",
                render: (r) => (
                  <input className="field" type="number" min="0" max={r.qty_ordered}
                    value={pickQty[r.id] ?? r.qty_ordered}
                    onChange={(e) => setPickQty({ ...pickQty, [r.id]: e.target.value })}
                    style={{ width: 76 }} />
                ),
              } : canPack ? {
                key: "pack_input", label: "Pack qty",
                render: (r) => (
                  <input className="field" type="number" min="0" max={r.qty_picked}
                    value={packQty[r.id] ?? r.qty_picked}
                    onChange={(e) => setPackQty({ ...packQty, [r.id]: e.target.value })}
                    style={{ width: 76 }} />
                ),
              } : { key: "qty_shipped", label: "Shipped", num: true },
            ]}
            rows={lines}
          />

          {canDispatch && (
            <>
              <div className="eyebrow" style={{ margin: "16px 0 8px" }}>Dispatch</div>
              <div className="grid cols-2" style={{ gap: 10 }}>
                <label style={{ display: "grid", gap: 4 }}>
                  <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Carrier</span>
                  <Select value={carrier} onChange={setCarrier}
                  options={CARRIERS.map((c) => ({ value: c, label: c }))} width="100%" />
                </label>
                <label style={{ display: "grid", gap: 4 }}>
                  <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Tracking number</span>
                  <input className="field" value={tracking} placeholder="e.g. TCG-48211"
                    onChange={(e) => setTracking(e.target.value)} />
                </label>
              </div>
              <p style={{ fontSize: 12, color: "var(--muted-2)", marginTop: 8 }}>
                Dispatch posts the packed quantities out of the inventory ledger
                (source <code>commerce</code>) and consumes the order&apos;s reservations.
              </p>
            </>
          )}

          {(detail?.events || []).length > 0 && (
            <>
              <div className="eyebrow" style={{ margin: "16px 0 8px" }}>Run timeline</div>
              <div style={{ display: "grid", gap: 6 }}>
                {detail.events.map((e, i) => (
                  <div key={i} style={{ fontSize: 12.5, display: "flex", gap: 10 }}>
                    <span style={{ color: "var(--muted-2)", minWidth: 118 }}>{fmtDateTime(e.at)}</span>
                    <span>{e.title}{e.meta ? ` — ${e.meta}` : ""}</span>
                  </div>
                ))}
              </div>
            </>
          )}
        </>
      )}

      <Modal
        open={cancelOpen}
        onClose={() => setCancelOpen(false)}
        title="Cancel fulfilment run"
        sub={run?.label}
        footer={
          <>
            <button className="btn" onClick={() => setCancelOpen(false)}>Keep run</button>
            <button className="btn danger" disabled={busy}
              onClick={() => act(async () => {
                const res = await commerceApi.cancelFulfilment(run.id, cancelReason);
                setCancelOpen(false);
                return { ...res, keepOpen: false };
              }, "Run cancelled — reservations released")}>
              Cancel run
            </button>
          </>
        }
      >
        <label style={{ display: "grid", gap: 6 }}>
          <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Reason (recorded on the order)</span>
          <input className="field" value={cancelReason} placeholder="e.g. customer cancelled, no stock"
            onChange={(e) => setCancelReason(e.target.value)} />
        </label>
      </Modal>
    </Drawer>
  );
}

/** Create-run modal — choose a paid order and start the run. */
function CreateRunModal({ open, onClose, onCreated }) {
  const [candidates, setCandidates] = useState(null);
  const [orderNumber, setOrderNumber] = useState("");
  const [priority, setPriority] = useState("Normal");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);

  async function load(q = "") {
    try {
      const res = await commerceApi.fulfilmentCandidates(q);
      setCandidates(res.orders || []);
    } catch (err) {
      toast(err.message || "Could not load candidates", "error");
    }
  }

  function onOpenChange(next) {
    if (next) load();
    onClose?.(next);
  }

  async function submit() {
    if (!orderNumber) return;
    setBusy(true);
    try {
      const run = await commerceApi.createFulfilment({ order_number: orderNumber, priority, notes });
      onCreated(run);
    } catch (err) {
      toast(err.message || "Could not create run", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={() => onOpenChange(false)}
      title="New fulfilment run"
      sub="Paid orders with no active run"
      footer={
        <>
          <button className="btn" onClick={() => onOpenChange(false)}>Close</button>
          <button className="btn primary" disabled={busy || !orderNumber} onClick={submit}>
            Create run
          </button>
        </>
      }
    >
      {candidates === null ? (
        <p style={{ color: "var(--muted-2)" }}>Loading orders…</p>
      ) : candidates.length === 0 ? (
        <p style={{ color: "var(--muted-2)" }}>
          No orders are waiting — every paid order already has an active run.
        </p>
      ) : (
        <>
          <label style={{ display: "grid", gap: 6, marginBottom: 12 }}>
            <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Order</span>
            <select className="field" value={orderNumber} onChange={(e) => setOrderNumber(e.target.value)}>
              <option value="">Select an order…</option>
              {candidates.map((o) => (
                <option key={o.order_number} value={o.order_number}>
                  {o.order_number} · {o.customer_name || "guest"} · {money(o.total, o.currency || "ZAR")} ({o.channel})
                </option>
              ))}
            </select>
          </label>
          <label style={{ display: "grid", gap: 6, marginBottom: 12 }}>
            <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Priority</span>
            <Select value={priority} onChange={setPriority}
                    options={["Normal", "High", "Express"].map((p) => ({ value: p, label: p }))} width="100%" />
          </label>
          <label style={{ display: "grid", gap: 6 }}>
            <span style={{ fontSize: 12, color: "var(--muted-2)" }}>Notes for the warehouse</span>
            <input className="field" value={notes} onChange={(e) => setNotes(e.target.value)}
              placeholder="e.g. fragile — bubble wrap" />
          </label>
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
