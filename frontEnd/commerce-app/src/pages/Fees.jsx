/** Fees.jsx — Transactions & fees: the expected marketplace fee
 *  breakdown per order (commission, fulfilment, transaction, advertising)
 *  computed by the Phase 6 fee engine and matched during reconciliation.
 */

import { useMemo, useState } from "react";
import { Receipt, RefreshCw, Percent, Landmark, FileText } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import {
  PageHead, Card, Stat, Table, Tag, toast, useAsync, StatsSkeleton,
  SearchInput, Select, BarRow,
} from "../components/ui.jsx";
import { money, moneyShort, num } from "../utils/format.js";

const TYPE_TONES = {
  commission: "info", fulfilment: "ok", transaction: "pending",
  advertising: "bad", other: "neutral",
};

export function Fees() {
  const { company } = useCommerce();
  const currency = company?.currency || "ZAR";
  const [q, setQ] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [busy, setBusy] = useState(false);

  const fees = useAsync(() => commerceApi.fees({ days: 30 }), []);
  const events = useAsync(
    () => commerceApi.feeEvents({ q, fee_type: typeFilter }), [q, typeFilter]);

  const kpis = fees.data?.kpis || {};
  const byType = fees.data?.by_type || [];
  const byChannel = fees.data?.by_channel || [];
  const maxType = Math.max(1, ...byType.map((t) => t.total));

  async function recompute() {
    setBusy(true);
    try {
      const r = await commerceApi.recomputeFees();
      toast(`Fee engine recomputed — ${r.orders} orders, ${r.fee_events} fee events`, "ok");
      fees.reload(); events.reload();
    } catch (err) {
      toast(err.message || "Recompute failed", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHead
        kicker="Financial intelligence"
        title="Transactions & Fees"
        desc="What every marketplace charges you — commission, fulfilment, payment fees and advertising, per order."
        actions={
          <button className="btn" onClick={recompute} disabled={busy}>
            <RefreshCw size={14} className={busy ? "spin" : ""} /> Recompute expected fees
          </button>
        }
      />

      {fees.loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Fees (30 days)" value={kpis.total_fees || 0}
                icon={<Receipt size={15} />} tone="amber"
                sub={`${num(kpis.events)} fee events`} format={(v) => moneyShort(v, currency)} />
          <Stat index={1} label="Effective fee rate" value={kpis.effective_rate || 0}
                icon={<Percent size={15} />} sub="of gross sales"
                format={(v) => `${v.toFixed(2)}%`} />
          <Stat index={2} label="Gross sales (30 days)" value={kpis.gross || 0}
                icon={<Landmark size={15} />} tone="green" sub="all channels"
                format={(v) => moneyShort(v, currency)} />
          <Stat index={3} label="Reconciled fees" value={kpis.reconciled || 0}
                icon={<FileText size={15} />} tone="info"
                sub={`${moneyShort(kpis.expected || 0, currency)} still expected`}
                format={(v) => moneyShort(v, currency)} />
        </div>
      )}

      <div className="grid cols-2" style={{ marginBottom: 16 }}>
        <Card title="Fees by type" sub="Last 30 days" className="rise" style={{ "--i": 2 }}>
          {byType.length === 0 ? (
            <p className="cell-sub">No fee events yet — import orders or recompute.</p>
          ) : byType.map((t) => (
            <BarRow key={t.fee_type} label={t.label}
                    value={(t.total / maxType) * 100}
                    display={money(t.total, currency)} />
          ))}
        </Card>

        <Card title="Fees by channel" sub="Where the money goes" className="rise" style={{ "--i": 3 }}>
          {byChannel.length === 0 ? (
            <p className="cell-sub">No channel fees yet.</p>
          ) : byChannel.map((c) => (
            <div key={c.provider} style={{ padding: "10px 0", borderBottom: "1px dashed rgba(148,163,184,.18)" }}>
              <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
                <b style={{ fontSize: 13 }}>{c.channel}</b>
                <b style={{ fontSize: 13, color: "#86c9ff" }}>{money(c.total, currency)}</b>
              </div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                {Object.entries(c.breakdown || {}).map(([k, v]) => (
                  <span key={k} className="pill" style={{ fontSize: 11 }}>
                    {k}: {money(v, currency)}
                  </span>
                ))}
              </div>
            </div>
          ))}
        </Card>
      </div>

      <Card
        title="Fee event ledger"
        sub="Expected fees per order — matched against settlement lines during reconciliation"
        className="rise"
        style={{ "--i": 4 }}
        action={
          <div style={{ display: "flex", gap: 10 }}>
            <Select value={typeFilter} onChange={setTypeFilter} width={160}
                    options={[
                      { value: "", label: "All fee types" },
                      ...["commission", "fulfilment", "transaction", "advertising", "other"]
                        .map((t) => ({ value: t, label: t[0].toUpperCase() + t.slice(1) })),
                    ]} />
            <SearchInput value={q} onChange={setQ} placeholder="Search order or ref…" />
          </div>
        }
      >
        <Table
          keyField="id"
          empty="No fee events match"
          columns={[
            { key: "order_number", label: "Order", render: (r) => (
              <div>
                <div className="cell-main">{r.order_number}</div>
                <div className="cell-sub">{r.external_order_ref || "—"}</div>
              </div>
            ) },
            { key: "channel", label: "Channel" },
            { key: "fee_type", label: "Fee type", render: (r) => (
              <Tag variant={TYPE_TONES[r.fee_type] || "info"}>{r.fee_type}</Tag>
            ) },
            { key: "basis_amount", label: "Basis", num: true,
              render: (r) => money(r.basis_amount, currency) },
            { key: "rate", label: "Rate", num: true,
              render: (r) => (r.rate ? `${(r.rate * 100).toFixed(2)}%` : "—") },
            { key: "amount", label: "Fee", num: true, render: (r) => (
              <b>{money(r.amount, currency)}</b>
            ) },
            { key: "status", label: "Status", render: (r) => (
              <Tag variant={r.status === "reconciled" ? "ok"
                  : r.status === "invoiced" ? "info" : "pending"}>
                {r.status}
              </Tag>
            ) },
          ]}
          rows={events.data?.events || []}
        />
      </Card>
    </>
  );
}
