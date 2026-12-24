/** Orders.jsx — Unified orders across every connected sales channel. */

import { useMemo, useState } from "react";
import { Download, PlusCircle, Package2, Truck, RotateCcw } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import {
  PageHead, Card, Table, Tag, SearchInput, Select, Drawer, Modal,
  toast, useAsync, StatsSkeleton, TableSkeleton,
} from "../components/ui.jsx";
import { money, fmtDate, fmtDateTime, num } from "../utils/format.js";

export function Orders() {
  const { company } = useCommerce();
  const currency = company?.currency || "ZAR";

  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [channel, setChannel] = useState("");
  const [selected, setSelected] = useState(null);
  const [cancelTarget, setCancelTarget] = useState(null);
  const [busy, setBusy] = useState(false);

  const { loading, data, reload } = useAsync(
    () => commerceApi.orders({ q, status, channel }),
    [q, status, channel]
  );

  const detail = useAsync(
    () => (selected ? commerceApi.orderDetail(selected.id) : Promise.resolve(null)),
    [selected]
  );

  const rows = data?.orders || [];

  const quick = useMemo(
    () => [
      { label: "Awaiting fulfilment", value: rows.filter((o) => ["Awaiting fulfilment", "Picking"].includes(o.fulfilment_status)).length, hint: "Review picking queue", icon: <Package2 size={16} /> },
      { label: "In transit", value: rows.filter((o) => o.fulfilment_status === "In transit").length, hint: "Track shipments", icon: <Truck size={16} /> },
      { label: "Cancelled / returned", value: rows.filter((o) => ["Cancelled", "Return requested"].includes(o.status)).length, hint: "Review cases", icon: <RotateCcw size={16} /> },
    ],
    [rows]
  );

  async function confirmCancel() {
    if (!cancelTarget) return;
    setBusy(true);
    try {
      await commerceApi.cancelOrder(cancelTarget.id);
      toast(`Order ${cancelTarget.id} cancelled`);
      setCancelTarget(null);
      reload();
    } catch (err) {
      toast(err.message || "Could not cancel order", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHead
        kicker="Sales operations"
        title="Orders"
        desc="A unified view of orders from every connected sales channel."
        actions={
          <>
            <button className="btn" onClick={() => toast("CSV export prepared", "info")}>
              <Download size={15} /> Export CSV
            </button>
            <button className="btn primary" onClick={() => toast("Manual order creation opened", "info")}>
              <PlusCircle size={15} /> Create manual order
            </button>
          </>
        }
      />

      <div className="grid cols-3" style={{ marginBottom: 16 }}>
        {quick.map((k, i) => (
          <div key={k.label} className="card hover rise" style={{ "--i": i }}>
            <div style={{ display: "flex", alignItems: "center", gap: 11, color: "var(--muted)", fontSize: 12 }}>
              <span className="stat-icon" style={{ width: 30, height: 30 }}>{k.icon}</span>
              {k.label}
            </div>
            <div className="stat-value" style={{ fontSize: 24 }}>{num(k.value)}</div>
            <span className="trend up" style={{ cursor: "pointer" }}>{k.hint} →</span>
          </div>
        ))}
      </div>

      <Card className="rise" style={{ "--i": 2 }}>
        <div className="filters">
          <SearchInput value={q} onChange={setQ} placeholder="Search order, customer or reference…" width={280} />
          <Select
            value={channel}
            onChange={setChannel}
            options={[
              { value: "", label: "All channels" },
              { value: "Takealot", label: "Takealot" },
              { value: "Amazon", label: "Amazon" },
              { value: "Shopify", label: "Shopify" },
              { value: "SHEIN", label: "SHEIN" },
              { value: "WooCommerce", label: "WooCommerce" },
            ]}
          />
          <Select
            value={status}
            onChange={setStatus}
            options={[
              { value: "", label: "All statuses" },
              { value: "Paid", label: "Paid" },
              { value: "Processing", label: "Processing" },
              { value: "Shipped", label: "Shipped" },
              { value: "Pending", label: "Pending" },
              { value: "Completed", label: "Completed" },
              { value: "Cancelled", label: "Cancelled" },
            ]}
          />
          <span style={{ marginLeft: "auto", color: "var(--muted-2)", fontSize: 12 }}>
            {num(data?.total || rows.length)} orders
          </span>
        </div>

        {loading ? (
          <TableSkeleton rows={6} />
        ) : (
          <Table
            keyField="id"
            empty="No orders match your filters"
            columns={[
              {
                key: "id", label: "Order",
                render: (o) => (
                  <div>
                    <div className="cell-main">{o.id}</div>
                    <div className="cell-sub">{o.external_ref || "—"}</div>
                  </div>
                ),
              },
              { key: "channel", label: "Channel" },
              { key: "customer", label: "Customer" },
              { key: "destination", label: "Destination" },
              { key: "total", label: "Total", num: true, render: (o) => money(o.total, currency) },
              { key: "status", label: "Status", render: (o) => <Tag>{o.status}</Tag> },
              { key: "created_at", label: "Date", render: (o) => fmtDate(o.created_at) },
              {
                key: "actions", label: "", width: 70,
                render: (o) => (
                  <button
                    className="btn sm"
                    onClick={(e) => {
                      e.stopPropagation();
                      setSelected(o);
                    }}
                  >
                    View
                  </button>
                ),
              },
            ]}
            rows={rows}
            onRowClick={(o) => setSelected(o)}
          />
        )}
      </Card>

      {/* ── Order detail drawer ─────────────────────────────── */}
      <Drawer
        open={Boolean(selected)}
        onClose={() => setSelected(null)}
        title={selected?.id || ""}
        sub={selected ? `${selected.channel} · ${fmtDateTime(selected.created_at)}` : ""}
        footer={
          <>
            <button className="btn" onClick={() => setSelected(null)}>Close</button>
            {selected && !["Cancelled", "Completed"].includes(selected.status) && (
              <button className="btn danger" onClick={() => setCancelTarget(selected)}>
                Cancel order
              </button>
            )}
            {selected && !["Cancelled", "Completed", "Shipped"].includes(selected.status) && (
              <button
                className="btn primary"
                onClick={() => toast(`${selected.id} added to fulfilment queue`, "ok")}
              >
                Send to fulfilment
              </button>
            )}
          </>
        }
      >
        {detail.loading || !detail.data ? (
          <TableSkeleton rows={4} />
        ) : (
          <>
            <div className="grid cols-2" style={{ gap: 12, marginBottom: 18 }}>
              <div className="card" style={{ padding: 14 }}>
                <div className="stat-top">Order total</div>
                <div style={{ fontSize: 21, fontWeight: 800, marginTop: 6 }}>
                  {money(selected?.total, currency)}
                </div>
                <div className="cell-sub" style={{ marginTop: 6 }}>
                  Fees {money(selected?.fees, currency)} · Net {money(selected?.net, currency)}
                </div>
              </div>
              <div className="card" style={{ padding: 14 }}>
                <div className="stat-top">Fulfilment</div>
                <div style={{ marginTop: 8 }}><Tag>{selected?.fulfilment_status}</Tag></div>
                <div className="cell-sub" style={{ marginTop: 8 }}>{selected?.destination}</div>
              </div>
            </div>

            <h4 style={{ margin: "0 0 10px", fontSize: 13 }}>Items</h4>
            <Table
              keyField="sku"
              columns={[
                { key: "name", label: "Product", render: (it) => (
                  <div>
                    <div className="cell-main">{it.name}</div>
                    <div className="cell-sub">{it.sku}</div>
                  </div>
                ) },
                { key: "qty", label: "Qty", num: true },
                { key: "unit_price", label: "Unit", num: true, render: (it) => money(it.unit_price, currency) },
                { key: "line_total", label: "Total", num: true, render: (it) => money(it.line_total, currency) },
              ]}
              rows={detail.data.items || []}
            />

            <h4 style={{ margin: "20px 0 12px", fontSize: 13 }}>Event history</h4>
            <div className="timeline">
              {(detail.data.events || []).map((e, i) => (
                <div className="tl-item" key={i}>
                  <div className="tl-title">{e.title}</div>
                  <div className="tl-meta">{e.meta} · {fmtDateTime(e.at)}</div>
                </div>
              ))}
            </div>

            <div className="card" style={{ padding: 13, marginTop: 18 }}>
              <div className="stat-top">Payment</div>
              <div style={{ fontSize: 13, fontWeight: 650, marginTop: 6 }}>
                {detail.data.payment?.method}
              </div>
              <div className="cell-sub" style={{ marginTop: 4 }}>{detail.data.payment?.status}</div>
            </div>
          </>
        )}
      </Drawer>

      {/* ── Cancel confirmation ─────────────────────────────── */}
      <Modal
        open={Boolean(cancelTarget)}
        onClose={() => setCancelTarget(null)}
        title="Cancel this order?"
        sub={cancelTarget?.id}
        footer={
          <>
            <button className="btn" onClick={() => setCancelTarget(null)}>Keep order</button>
            <button className="btn danger" disabled={busy} onClick={confirmCancel}>
              {busy ? "Cancelling…" : "Cancel order"}
            </button>
          </>
        }
      >
        <p style={{ color: "var(--muted)", fontSize: 13.5, lineHeight: 1.6, margin: 0 }}>
          Cancelling will release any reserved stock back to available inventory
          and notify the marketplace through the connector. This action is
          recorded in the Commerce audit log and cannot be undone.
        </p>
      </Modal>
    </>
  );
}
