/** Items.jsx — Inventory sub-page: Stock Items.
 *
 *  Two things live here, deliberately kept apart:
 *
 *   1. inventory_items — WHAT THE SHOP SELLS. Master definitions
 *      (sku, name, barcode, unit, vat_code, sell price, reorder level,
 *      flags). The "Add item" button writes here. It never holds stock.
 *
 *   2. inventory_layers — the ACTUAL stock on hand, joined into the
 *      table below so every row shows its live position (Σ qty_in −
 *      qty_out, minus Commerce reservations = available).
 *
 *  New items start at zero on hand — stock arrives on the Movements
 *  page as inventory_tx receipts.
 */

import { useMemo, useState } from "react";
import {
  ArrowLeftRight, ClipboardCheck, Layers3, PackageSearch, AlertTriangle,
  PackagePlus,
} from "lucide-react";
import { commerceApi } from "../../services/commerceApi.js";
import { useInventoryVersion } from "../../services/inventoryStore.js";
import {
  PageHead, Card, Stat, Table, Tag, SearchInput, Select, useAsync, StatsSkeleton,
} from "../../components/ui.jsx";
import { num, money, statusVariant } from "../../utils/format.js";
import { AdjustStockModal, TransferStockModal, NewItemModal } from "./modals.jsx";

const STATUS_OPTS = [
  { value: "", label: "All statuses" },
  { value: "Healthy", label: "Healthy" },
  { value: "Low stock", label: "Low stock" },
  { value: "Out of stock", label: "Out of stock" },
  { value: "Untracked", label: "Untracked" },
];

const LOCATION_OPTS = [
  { value: "", label: "All locations" },
  { value: "Main warehouse", label: "Main warehouse" },
  { value: "Retail store", label: "Retail store" },
  { value: "Takealot fulfilment", label: "Takealot fulfilment" },
  { value: "Amazon FBA", label: "Amazon FBA" },
];

export function StockItems() {
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [location, setLocation] = useState("");
  const [adjustOpen, setAdjustOpen] = useState(false);
  const [transferOpen, setTransferOpen] = useState(false);
  const [newOpen, setNewOpen] = useState(false);

  // Bumped by every inventory write — keeps the joined view live.
  const version = useInventoryVersion();

  const items = useAsync(
    () => commerceApi.inventoryItems({ q, status, location }),
    [q, status, location, version]
  );

  const rows = items.data?.items || [];
  const totals = useMemo(() => {
    const tracked = rows.filter((r) => r.track_stock !== false);
    // one row per (item, location) — count each SKU once for alerts
    const seen = new Set();
    const alerts = tracked.filter((r) => !seen.has(r.sku) && r.status !== "Healthy" && seen.add(r.sku)).length;
    return {
      onHand: tracked.reduce((s, r) => s + (r.on_hand || 0), 0),
      value: tracked.reduce((s, r) => s + (r.on_hand || 0) * (r.purchase_cost || 0), 0),
      alerts,
    };
  }, [rows]);

  return (
    <>
      <PageHead
        kicker="Inventory · Stock Items"
        title="Stock Items"
        desc="What this shop sells — every SKU defined in inventory_items, joined with its live on-hand position from inventory_layers."
        actions={
          <>
            <button className="btn" onClick={() => setAdjustOpen(true)}>
              <ClipboardCheck size={15} /> Stock adjustment
            </button>
            <button className="btn" onClick={() => setTransferOpen(true)}>
              <ArrowLeftRight size={15} /> Transfer stock
            </button>
            <button className="btn primary" onClick={() => setNewOpen(true)}>
              <PackagePlus size={15} /> Add item
            </button>
          </>
        }
      />

      <div className="grid cols-4" style={{ marginBottom: 18 }}>
        <Stat index={0} label="SKUs in view" value={items.data?.total ?? rows.length} icon={<Layers3 size={15} />} sub="filtered stock list" format={(v) => num(v)} />
        <Stat index={1} label="Units on hand" value={totals.onHand} tone="green" icon={<PackageSearch size={15} />} sub="from inventory_layers" format={(v) => num(v)} />
        <Stat index={2} label="Stock value (cost)" value={totals.value} tone="cyan" icon={<Layers3 size={15} />} sub="on-hand × unit cost" format={(v) => money(v)} />
        <Stat index={3} label="Attention items" value={totals.alerts} tone={totals.alerts ? "amber" : "green"} icon={<AlertTriangle size={15} />} sub="low or out of stock" format={(v) => num(v)} />
      </div>

      <Card
        title="Stock list"
        sub="inventory_items ⋈ inventory_layers — catalog + live position"
        className="rise"
        style={{ "--i": 1 }}
        action={
          <div style={{ display: "flex", gap: 9, flexWrap: "wrap" }}>
            <SearchInput value={q} onChange={setQ} placeholder="Search SKU, product, barcode…" width={230} />
            <Select value={location} onChange={setLocation} options={LOCATION_OPTS} width={180} />
            <Select value={status} onChange={setStatus} options={STATUS_OPTS} width={150} />
          </div>
        }
      >
        {items.loading ? (
          <StatsSkeleton />
        ) : (
          <Table
            keyField="row"
            empty="No stock items match those filters"
            columns={[
              {
                key: "name", label: "Product", width: 250,
                render: (r) => (
                  <div>
                    <div className="cell-main">{r.name}</div>
                    <div className="cell-sub">{r.sku} · {r.category}</div>
                    {r.barcode && <div className="cell-sub" style={{ color: "#5f7d99" }}>⌗ {r.barcode}</div>}
                  </div>
                ),
              },
              {
                key: "sell_price", label: "Sell price", num: true,
                render: (r) => (
                  <div>
                    <div>{money(r.sales_price)}</div>
                    <div className="cell-sub">VAT {r.vat_code?.toLowerCase() || "standard"}</div>
                  </div>
                ),
              },
              { key: "location", label: "Location" },
              {
                key: "on_hand", label: "On hand", num: true,
                render: (r) => (r.track_stock === false ? <span style={{ color: "#6f89a4" }}>—</span> : num(r.on_hand)),
              },
              {
                key: "reserved", label: "Reserved", num: true,
                render: (r) => (r.track_stock === false ? <span style={{ color: "#6f89a4" }}>—</span> : num(r.reserved)),
              },
              {
                key: "available", label: "Available", num: true,
                render: (r) => (r.track_stock === false ? <span style={{ color: "#6f89a4" }}>—</span> : <b>{num(r.available)}</b>),
              },
              { key: "reorder_point", label: "Reorder", num: true, render: (r) => num(r.reorder_point) },
              { key: "unit_cost", label: "Unit cost", num: true, render: (r) => money(r.purchase_cost) },
              { key: "status", label: "Status", render: (r) => <Tag variant={statusVariant(r.status)}>{r.status}</Tag> },
            ]}
            rows={rows.map((r) => ({ ...r, row: `${r.sku}::${r.location}` }))}
          />
        )}
      </Card>

      <div style={{ marginTop: 16, padding: 13, borderRadius: 10, fontSize: 11.5, background: "#0a1b2b", color: "#a9c0d8", lineHeight: 1.6 }}>
        <b style={{ color: "#cfe3f6" }}>inventory_items</b> defines what the
        shop sells — it never holds stock levels or layers. On-hand stock
        lives in <b style={{ color: "#cfe3f6" }}>inventory_layers</b> and
        changes only through <b style={{ color: "#cfe3f6" }}>inventory_tx</b> +{" "}
        <b style={{ color: "#cfe3f6" }}>tx_lines</b> (receipts, sales,
        adjustments, transfers). Define items here, then receive goods on the{" "}
        <b>Movements</b> page. Available = on hand − reserved.
      </div>

      <AdjustStockModal open={adjustOpen} onClose={() => setAdjustOpen(false)} />
      <TransferStockModal open={transferOpen} onClose={() => setTransferOpen(false)} />
      <NewItemModal open={newOpen} onClose={() => setNewOpen(false)} />
    </>
  );
}
