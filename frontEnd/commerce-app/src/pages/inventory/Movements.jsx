/** Movements.jsx — Inventory sub-page: Inventory Movement.
 *
 *  The audit trail of the FinSage inventory ledger: every change to
 *  stock is an inventory_tx header with tx_lines. RECEIVING stock
 *  happens here — a receipt appends qty_in layers to inventory_layers,
 *  which is the table that holds the actual stock on hand.
 */

import { useState } from "react";
import { ArrowDownLeft, ArrowUpRight, ArrowLeftRight, ClipboardCheck, PackageOpen } from "lucide-react";
import { commerceApi } from "../../services/commerceApi.js";
import { useInventoryVersion } from "../../services/inventoryStore.js";
import {
  PageHead, Card, Stat, Table, Tag, SearchInput, Select, useAsync, StatsSkeleton,
} from "../../components/ui.jsx";
import { num, fmtDateTime } from "../../utils/format.js";
import { ReceiveStockModal } from "./modals.jsx";

const TYPE_OPTS = [
  { value: "", label: "All movements" },
  { value: "Receipt", label: "Receipts" },
  { value: "Sale", label: "Sales" },
  { value: "Adjustment", label: "Adjustments" },
  { value: "Transfer", label: "Transfers" },
];

function TypeTag({ type }) {
  const map = {
    Receipt: { variant: "ok", icon: <ArrowDownLeft size={11} /> },
    Sale: { variant: "info", icon: <ArrowUpRight size={11} /> },
    Adjustment: { variant: "pending", icon: <ClipboardCheck size={11} /> },
    Transfer: { variant: "neutral", icon: <ArrowLeftRight size={11} /> },
  };
  const m = map[type] || { variant: "info" };
  return (
    <Tag variant={m.variant}>
      <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
        {m.icon} {type}
      </span>
    </Tag>
  );
}

export function Movements() {
  const [q, setQ] = useState("");
  const [type, setType] = useState("");
  const [receiveOpen, setReceiveOpen] = useState(false);

  // Bumped by every inventory write — the ledger updates immediately.
  const version = useInventoryVersion();

  const movements = useAsync(
    () => commerceApi.inventoryMovements({ q, type }),
    [q, type, version]
  );

  const rows = movements.data?.movements || [];
  const inQty = rows.reduce((s, r) => s + Math.max(0, r.qty || 0), 0);
  const outQty = rows.reduce((s, r) => s + Math.max(0, -(r.qty || 0)), 0);

  return (
    <>
      <PageHead
        kicker="Inventory · Movements"
        title="Inventory Movement"
        desc="Receive stock and audit every change — receipts, sales, adjustments and transfers, each an inventory_tx with its tx_lines."
        actions={
          <button className="btn primary" onClick={() => setReceiveOpen(true)}>
            <PackageOpen size={15} /> Receive inventory
          </button>
        }
      />

      <div className="grid cols-4" style={{ marginBottom: 18 }}>
        <Stat index={0} label="Movements in view" value={movements.data?.total ?? rows.length} format={(v) => num(v)} sub="inventory_tx lines" />
        <Stat index={1} label="Units in" value={inQty} tone="green" icon={<ArrowDownLeft size={15} />} sub="receipts & transfers in" format={(v) => num(v)} />
        <Stat index={2} label="Units out" value={outQty} tone="amber" icon={<ArrowUpRight size={15} />} sub="sales & transfers out" format={(v) => num(v)} />
        <Stat index={3} label="Adjustments" value={rows.filter((r) => r.type === "Adjustment").length} tone="cyan" icon={<ClipboardCheck size={15} />} sub="count corrections & write-downs" format={(v) => num(v)} />
      </div>

      <Card
        title="Inventory ledger"
        sub="inventory_tx ⋈ tx_lines — append-only, every channel"
        className="rise"
        style={{ "--i": 1 }}
        action={
          <div style={{ display: "flex", gap: 9, flexWrap: "wrap" }}>
            <SearchInput value={q} onChange={setQ} placeholder="Search reference, SKU, user…" width={230} />
            <Select value={type} onChange={setType} options={TYPE_OPTS} width={170} />
          </div>
        }
      >
        {movements.loading ? (
          <StatsSkeleton />
        ) : (
          <Table
            keyField="id"
            empty="No movements match those filters"
            columns={[
              { key: "id", label: "Tx", width: 100 },
              { key: "type", label: "Type", render: (r) => <TypeTag type={r.type} /> },
              {
                key: "product", label: "Product",
                render: (r) => (
                  <div>
                    <div className="cell-main">{r.product}</div>
                    <div className="cell-sub">{r.sku}</div>
                  </div>
                ),
              },
              {
                key: "qty", label: "Qty", num: true,
                render: (r) => (
                  <b style={{ color: (r.qty || 0) >= 0 ? "#3ddc97" : "#ff9e64" }}>
                    {(r.qty || 0) > 0 ? `+${num(r.qty)}` : num(r.qty)}
                  </b>
                ),
              },
              { key: "location", label: "Location" },
              {
                key: "reference", label: "Reference",
                render: (r) => (
                  <div>
                    <div className="cell-main">{r.reference}</div>
                    <div className="cell-sub">by {r.user}</div>
                  </div>
                ),
              },
              { key: "created_at", label: "When", render: (r) => fmtDateTime(r.created_at) },
            ]}
            rows={rows}
          />
        )}
      </Card>

      <div style={{ marginTop: 16, padding: 13, borderRadius: 10, fontSize: 11.5, background: "#0a1b2b", color: "#a9c0d8", lineHeight: 1.6 }}>
        <b style={{ color: "#cfe3f6" }}>Receiving stock</b> — use{" "}
        <b>Receive inventory</b> above: it posts an{" "}
        <code>inventory_tx</code> receipt (type <code>receipt</code>) with
        its lines in <code>tx_lines</code> and appends{" "}
        <code>qty_in</code> layers to <code>inventory_layers</code>, the
        table that holds the actual stock on hand. Sales, adjustments and
        transfers from POS, Commerce or marketplace syncs append to the
        same ledger — one source of truth for every stock change.
      </div>

      <ReceiveStockModal open={receiveOpen} onClose={() => setReceiveOpen(false)} />
    </>
  );
}
