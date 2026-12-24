/** Fulfilment.jsx — Picking, packing, dispatch & tracking. */

import { useState } from "react";
import { PackageOpen, Box, Truck, AlertOctagon, ArrowRight } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { PageHead, Card, Stat, Table, Tag, toast, useAsync, StatsSkeleton } from "../components/ui.jsx";
import { num, statusVariant } from "../utils/format.js";

const STAGES = [
  { key: "Picking", icon: <PackageOpen size={16} />, title: "Picking queue", sub: "Review items and locations" },
  { key: "Packing", icon: <Box size={16} />, title: "Packing station", sub: "Verify parcels and labels" },
  { key: "Dispatch", icon: <Truck size={16} />, title: "Dispatch & tracking", sub: "Carrier and tracking updates" },
];

export function Fulfilment() {
  const { loading, data, reload } = useAsync(() => commerceApi.fulfilmentQueue(), []);
  const [activeStage, setActiveStage] = useState("All stages");
  const kpis = data?.kpis || {};

  const rows = (data?.queue || []).filter((r) =>
    activeStage === "All stages" ? true : r.stage === activeStage
  );

  async function advance(row) {
    try {
      await commerceApi.advanceFulfilment(row.order, { stage: row.stage });
      toast(`${row.order} advanced from ${row.stage}`, "ok");
      reload();
    } catch (err) {
      if (err.status === 404) toast("Fulfilment engine not deployed yet — action simulated", "warn");
      else toast(err.message || "Could not advance order", "error");
    }
  }

  return (
    <>
      <PageHead
        kicker="Order operations"
        title="Fulfilment"
        desc="Coordinate picking, packing, dispatch and delivery across channels."
        actions={
          <>
            <button className="btn" onClick={() => toast("Pick list sent to printer", "info")}>
              Print pick list
            </button>
            <button className="btn primary" onClick={() => toast("Shipment workflow opened", "info")}>
              Create shipment
            </button>
          </>
        }
      />

      {loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Ready to pick" value={kpis.ready_to_pick || 0} icon={<PackageOpen size={15} />} sub="orders awaiting picking" format={(v) => num(v)} />
          <Stat index={1} label="Packing" value={kpis.packing || 0} tone="amber" icon={<Box size={15} />} sub="being prepared" format={(v) => num(v)} />
          <Stat index={2} label="Dispatched" value={kpis.dispatched || 0} tone="green" icon={<Truck size={15} />} sub="in carrier network" format={(v) => num(v)} />
          <Stat index={3} label="Delivery exceptions" value={kpis.exceptions || 0} tone="red" icon={<AlertOctagon size={15} />} sub="action required" format={(v) => num(v)} />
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
                Open workspace <ArrowRight size={13} />
              </button>
            </Card>
          );
        })}
      </div>

      <Card
        title="Fulfilment queue"
        sub="Orders flowing through your warehouse"
        className="rise"
        style={{ "--i": 4, marginTop: 16 }}
        action={
          <div className="tabs">
            {["All stages", "Picking", "Packing", "Awaiting collection"].map((s) => (
              <button key={s} className={activeStage === s ? "on" : ""} onClick={() => setActiveStage(s)}>
                {s}
              </button>
            ))}
          </div>
        }
      >
        <Table
          keyField="order"
          empty="Nothing in the queue — well done"
          columns={[
            { key: "order", label: "Order", render: (r) => <span className="cell-main">{r.order}</span> },
            { key: "channel", label: "Channel" },
            { key: "items", label: "Items", num: true, render: (r) => num(r.items) },
            { key: "destination", label: "Destination" },
            { key: "priority", label: "Priority", render: (r) => <Tag variant={r.priority === "High" || r.priority === "Express" ? "pending" : "neutral"}>{r.priority}</Tag> },
            { key: "stage", label: "Stage", render: (r) => <Tag variant={statusVariant(r.stage === "Dispatch" ? "Dispatched" : r.stage)}>{r.stage}</Tag> },
            {
              key: "actions", label: "",
              render: (r) => (
                <button className="btn sm" onClick={() => advance(r)}>
                  {r.stage === "Picking" ? "Pick" : r.stage === "Packing" ? "Pack" : "Dispatch"}
                </button>
              ),
            },
          ]}
          rows={rows}
        />
      </Card>
    </>
  );
}
