/** Inventory.jsx — Inventory sub-page: Stock Overview.
 *
 *  Reads stock from the EXISTING FinSage inventory tables
 *  (inventory_items + inventory_layers via the Commerce backend) and
 *  overlays Commerce reservations and channel allocations on top.
 *  Stock Items / Movements / Stocktake live on sibling sub-pages.
 */

import { useState } from "react";
import { ArrowLeftRight, PackageSearch, ClipboardCheck, Layers3, AlertTriangle, PackageOpen } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useInventoryVersion } from "../services/inventoryStore.js";
import {
  PageHead, Card, Stat, Table, Tag, BarRow, toast, useAsync, StatsSkeleton,
} from "../components/ui.jsx";
import { num, statusVariant } from "../utils/format.js";
import { AdjustStockModal, TransferStockModal, ReceiveStockModal } from "./inventory/modals.jsx";

export function Inventory() {
  const [adjustOpen, setAdjustOpen] = useState(false);
  const [transferOpen, setTransferOpen] = useState(false);
  const [receiveOpen, setReceiveOpen] = useState(false);

  // Bumped by every inventory write — the overview stays live.
  const version = useInventoryVersion();

  const overview = useAsync(() => commerceApi.inventoryOverview(), [version]);
  const reservations = useAsync(() => commerceApi.reservations(), []);

  const kpis = overview.data?.kpis || {};

  return (
    <>
      <PageHead
        kicker="Inventory · Overview"
        title="Inventory"
        desc="A consolidated stock position across warehouses and sales channels — served from your existing FinSage inventory ledger."
        actions={
          <>
            <button className="btn" onClick={() => setAdjustOpen(true)}>
              <ClipboardCheck size={15} /> Stock adjustment
            </button>
            <button className="btn" onClick={() => setTransferOpen(true)}>
              <ArrowLeftRight size={15} /> Transfer stock
            </button>
            <button className="btn primary" onClick={() => setReceiveOpen(true)}>
              <PackageOpen size={15} /> Receive inventory
            </button>
          </>
        }
      />

      {overview.loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Total on hand" value={kpis.on_hand || 0} icon={<Layers3 size={15} />} sub="across all locations" format={(v) => num(v)} />
          <Stat index={1} label="Available to sell" value={kpis.available || 0} tone="green" icon={<PackageSearch size={15} />} sub="after reservations" format={(v) => num(v)} />
          <Stat index={2} label="Reserved" value={kpis.reserved || 0} tone="amber" icon={<ClipboardCheck size={15} />} sub="open marketplace orders" format={(v) => num(v)} />
          <Stat index={3} label="Reorder alerts" value={kpis.reorder_alerts || 0} tone="red" icon={<AlertTriangle size={15} />} sub="below minimum level" format={(v) => num(v)} />
        </div>
      )}

      <div className="grid cols-2">
        <Card title="Stock by channel / location" sub="Physical stock distribution" className="rise" style={{ "--i": 1 }}>
          {(overview.data?.by_location || []).map((l) => (
            <BarRow key={l.location} label={l.location} value={l.pct} display={`${num(l.units)} u`} />
          ))}
          <div style={{ marginTop: 18, padding: 13, borderRadius: 10, fontSize: 11.5, background: "#0a1b2b", color: "#a9c0d8", lineHeight: 1.6 }}>
            Available Stock = Physical Stock − Reserved Stock − Safety Stock.
            Marketplace-held stock (Takealot fulfilment, Amazon FBA) is tracked
            separately so nothing is ever counted twice.
          </div>
        </Card>

        <Card title="Inventory controls" sub="Allocation & synchronisation" className="rise" style={{ "--i": 2 }}>
          <div style={{ display: "grid", gap: 13 }}>
            {[
              { icon: <Layers3 size={15} />, title: "Channel stock allocation", sub: "Set safety stock and channel buffers", btn: "Configure" },
              { icon: <PackageSearch size={15} />, title: "Reorder rules", sub: "Automate replenishment suggestions", btn: "Manage" },
              { icon: <ArrowLeftRight size={15} />, title: "Stock synchronisation", sub: "Control update frequency and priority", btn: "Settings" },
            ].map((row) => (
              <div className="channel-row" key={row.title}>
                <span className="stat-icon">{row.icon}</span>
                <div className="channel-info">
                  <b>{row.title}</b>
                  <small>{row.sub}</small>
                </div>
                <button className="btn sm" onClick={() => toast(`${row.title} panel opened`, "info")}>
                  {row.btn}
                </button>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <Card title="Inventory watchlist" sub="Live from inventory_layers — updates as movements post" className="rise" style={{ "--i": 3, marginTop: 16 }}>
        <Table
          keyField="sku"
          empty="All stock healthy"
          columns={[
            {
              key: "name", label: "Product",
              render: (r) => (
                <div>
                  <div className="cell-main">{r.name}</div>
                  <div className="cell-sub">{r.sku}</div>
                </div>
              ),
            },
            { key: "on_hand", label: "On hand", num: true, render: (r) => num(r.on_hand) },
            { key: "reserved", label: "Reserved", num: true, render: (r) => num(r.reserved) },
            { key: "available", label: "Available", num: true, render: (r) => num(r.available) },
            { key: "reorder_point", label: "Reorder point", num: true, render: (r) => num(r.reorder_point) },
            { key: "status", label: "Status", render: (r) => <Tag variant={statusVariant(r.status)}>{r.status}</Tag> },
          ]}
          rows={overview.data?.watchlist || []}
        />
      </Card>

      <Card title="Active reservations" sub="Created automatically from marketplace orders" className="rise" style={{ "--i": 4, marginTop: 16 }}>
        <Table
          keyField="id"
          empty="No active reservations"
          columns={[
            { key: "id", label: "Reservation" },
            {
              key: "product", label: "Product",
              render: (r) => (
                <div>
                  <div className="cell-main">{r.product}</div>
                  <div className="cell-sub">{r.sku}</div>
                </div>
              ),
            },
            { key: "qty", label: "Qty", num: true, render: (r) => num(r.qty) },
            { key: "source", label: "Source" },
            { key: "status", label: "Status", render: (r) => <Tag>{r.status}</Tag> },
          ]}
          rows={reservations.data?.reservations || []}
        />
      </Card>

      <AdjustStockModal open={adjustOpen} onClose={() => setAdjustOpen(false)} />
      <TransferStockModal open={transferOpen} onClose={() => setTransferOpen(false)} />
      <ReceiveStockModal open={receiveOpen} onClose={() => setReceiveOpen(false)} />
    </>
  );
}
