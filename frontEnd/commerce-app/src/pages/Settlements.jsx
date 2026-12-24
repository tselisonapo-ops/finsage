/** Settlements.jsx — Marketplace payouts, fees and reconciliation. */

import { useState } from "react";
import { Upload, CheckCheck, Wallet, Receipt, AlertTriangle, Landmark } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import { PageHead, Card, Stat, Table, Tag, Modal, toast, useAsync, StatsSkeleton } from "../components/ui.jsx";
import { money, moneyShort, num } from "../utils/format.js";

export function Settlements() {
  const { company } = useCommerce();
  const currency = company?.currency || "ZAR";
  const { loading, data } = useAsync(() => commerceApi.settlements(), []);
  const [reconOpen, setReconOpen] = useState(false);
  const [mappingOpen, setMappingOpen] = useState(false);
  const kpis = data?.kpis || {};

  return (
    <>
      <PageHead
        kicker="Marketplace finance"
        title="Settlements & Reconciliation"
        desc="Understand what marketplaces owe, what they deduct and what reaches the bank."
        actions={
          <>
            <button className="btn" onClick={() => toast("Statement import wizard opened", "info")}>
              <Upload size={15} /> Import statement
            </button>
            <button className="btn primary" onClick={() => setReconOpen(true)}>
              <CheckCheck size={15} /> Run reconciliation
            </button>
          </>
        }
      />

      {loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Marketplace receivable" value={kpis.receivable || 0} icon={<Wallet size={15} />} tone="amber" sub="awaiting payout" format={(v) => moneyShort(v, currency)} />
          <Stat index={1} label="Settled this month" value={kpis.settled_month || 0} tone="green" icon={<Landmark size={15} />} sub="across 3 channels" format={(v) => moneyShort(v, currency)} />
          <Stat index={2} label="Unmatched transactions" value={kpis.unmatched || 0} tone="red" icon={<AlertTriangle size={15} />} sub="require finance review" format={(v) => num(v)} />
          <Stat index={3} label="Fees this month" value={kpis.fees_month || 0} icon={<Receipt size={15} />} sub="4.6% of gross sales" format={(v) => moneyShort(v, currency)} />
        </div>
      )}

      <Card title="Settlement batches" sub="Payouts by channel" className="rise" style={{ "--i": 2 }}>
        <Table
          keyField="id"
          empty="No settlement batches yet"
          columns={[
            { key: "id", label: "Batch", render: (b) => <span className="cell-main">{b.id}</span> },
            { key: "channel", label: "Channel" },
            { key: "period", label: "Period" },
            { key: "gross", label: "Gross sales", num: true, render: (b) => money(b.gross, currency) },
            { key: "fees", label: "Fees & adjustments", num: true, render: (b) => money(b.fees, currency) },
            { key: "net", label: "Net payout", num: true, render: (b) => <b>{money(b.net, currency)}</b> },
            { key: "status", label: "Status", render: (b) => <Tag>{b.status}</Tag> },
          ]}
          rows={data?.batches || []}
        />
      </Card>

      <div className="grid cols-2" style={{ marginTop: 16 }}>
        <Card title="Reconciliation workflow" className="rise" style={{ "--i": 3 }}>
          <p style={{ color: "var(--muted)", fontSize: 13, lineHeight: 1.7, marginTop: 0 }}>
            Import statement → match orders and fees → investigate variances →
            approve settlement → post to FinSage accounting.
          </p>
          <button className="btn primary" onClick={() => setReconOpen(true)}>
            Open reconciliation workspace
          </button>
        </Card>

        <Card title="Accounting integration" className="rise" style={{ "--i": 4 }}>
          <p style={{ color: "var(--muted)", fontSize: 13, lineHeight: 1.7, marginTop: 0 }}>
            Approved batches can create controlled journal entries and clear
            marketplace receivables against bank receipts. No automatic GL
            posting without configured mappings and approval.
          </p>
          <button className="btn" onClick={() => setMappingOpen(true)}>
            Configure account mappings
          </button>
        </Card>
      </div>

      <Modal
        open={reconOpen}
        onClose={() => setReconOpen(false)}
        title="Run reconciliation"
        sub="Match settlement lines against imported transactions"
        footer={
          <>
            <button className="btn" onClick={() => setReconOpen(false)}>Close</button>
            <button
              className="btn primary"
              onClick={() => { setReconOpen(false); toast("Reconciliation preview started", "ok"); }}
            >
              Start reconciliation
            </button>
          </>
        }
      >
        <p style={{ color: "var(--muted)", fontSize: 13.5, lineHeight: 1.7, margin: 0 }}>
          The engine matches each settlement line to its marketplace transaction
          by external reference and amount. Unmatched items land in an exception
          queue — nothing is posted to the general ledger without approval.
        </p>
      </Modal>

      <Modal
        open={mappingOpen}
        onClose={() => setMappingOpen(false)}
        title="Accounting mappings"
        sub="Commerce → FinSage chart of accounts"
        footer={<button className="btn primary" onClick={() => { setMappingOpen(false); toast("Mappings saved", "ok"); }}>Save mappings</button>}
      >
        {[
          ["Marketplace sales", "PL_REV — Revenue"],
          ["Marketplace fees", "PL_OPEX — Marketplace fees"],
          ["Refunds", "PL_REV — Refunds & allowances"],
          ["Marketplace receivable", "BS_CA — Receivables: marketplaces"],
          ["Settlement clearing", "BS_CA — Clearing: settlements"],
        ].map(([k, v]) => (
          <div key={k} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "10px 0", borderBottom: "1px dashed rgba(148,163,184,.25)" }}>
            <span style={{ fontSize: 13, color: "var(--muted)" }}>{k}</span>
            <span style={{ fontSize: 12.5, fontWeight: 650, color: "#86c9ff", fontFamily: "ui-monospace, monospace" }}>{v}</span>
          </div>
        ))}
        <p style={{ color: "var(--muted-2)", fontSize: 11.5, marginTop: 14, lineHeight: 1.6 }}>
          Mappings follow your company's existing chart of accounts. GL posting
          is always approval-controlled and fully audit-logged.
        </p>
      </Modal>
    </>
  );
}
