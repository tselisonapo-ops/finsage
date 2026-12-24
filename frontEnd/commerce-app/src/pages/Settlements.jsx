/** Settlements.jsx — Marketplace payouts: statement import, reconciliation,
 *  exception queue and approval-controlled GL posting (Phase 6).
 *
 *  Approved batches post ONE balanced, idempotent journal through the
 *  company's GL account mappings — DR receivable + DR fee expenses,
 *  CR marketplace revenue. Nothing posts without finance approval.
 */

import { useState } from "react";
import {
  Upload, CheckCheck, Wallet, Receipt, AlertTriangle, Landmark,
  ShieldCheck, FileStack, BadgeCheck,
} from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import {
  PageHead, Card, Stat, Table, Tag, Drawer, Modal, toast, useAsync,
  StatsSkeleton, SearchInput,
} from "../components/ui.jsx";
import { money, moneyShort, num, fmtDateTime } from "../utils/format.js";

export function Settlements() {
  const { company, permissions } = useCommerce();
  const currency = company?.currency || "ZAR";
  const canReconcile = permissions?.all || permissions?.["settlements.reconcile"];
  const canApprove = permissions?.all || permissions?.["settlements.approve"];

  const { loading, data, reload } = useAsync(() => commerceApi.settlements(), []);
  const [q, setQ] = useState("");
  const [detailId, setDetailId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [busy, setBusy] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [mappingOpen, setMappingOpen] = useState(false);
  const kpis = data?.kpis || {};

  const batches = (data?.batches || []).filter((b) => {
    const t = q.trim().toLowerCase();
    return !t || `${b.id} ${b.channel} ${b.period}`.toLowerCase().includes(t);
  });

  async function openBatch(row) {
    const id = parseInt(String(row.id).replace("STL-", ""), 10);
    setDetailId(id);
    setDetail(null);
    try {
      setDetail(await commerceApi.settlementDetail(id));
    } catch (err) {
      toast(err.message || "Could not load settlement", "error");
      setDetailId(null);
    }
  }

  async function act(fn, okMsg) {
    setBusy(true);
    try {
      const r = await fn();
      toast(okMsg(r), "ok");
      await reload();
      if (detailId) setDetail(await commerceApi.settlementDetail(detailId));
    } catch (err) {
      toast(err.message || "Action failed", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHead
        kicker="Marketplace finance"
        title="Settlements & Reconciliation"
        desc="What marketplaces owe, what they deduct, and what gets posted to the ledger."
        actions={
          <>
            {canReconcile && (
              <button className="btn" onClick={() => setImportOpen(true)}>
                <Upload size={14} /> Import statement
              </button>
            )}
            {canApprove && (
              <button className="btn" onClick={() => setMappingOpen(true)}>
                <Landmark size={14} /> GL mappings
              </button>
            )}
          </>
        }
      />

      {loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Marketplace receivable" value={kpis.receivable || 0}
                icon={<Wallet size={15} />} tone="amber" sub="awaiting payout"
                format={(v) => moneyShort(v, currency)} />
          <Stat index={1} label="Settled this month" value={kpis.settled_month || 0}
                tone="green" icon={<Landmark size={15} />} sub="net proceeds"
                format={(v) => moneyShort(v, currency)} />
          <Stat index={2} label="Unmatched transactions" value={kpis.unmatched || 0}
                tone={kpis.unmatched ? "red" : "green"} icon={<AlertTriangle size={15} />}
                sub="exception queue" format={(v) => num(v)} />
          <Stat index={3} label="Fees this month" value={kpis.fees_month || 0}
                icon={<Receipt size={15} />} sub="commission + charges"
                format={(v) => moneyShort(v, currency)} />
        </div>
      )}

      <Card
        title="Settlement batches"
        sub="Statement periods per channel — open a batch to reconcile and approve"
        className="rise"
        style={{ "--i": 2 }}
        action={<SearchInput value={q} onChange={setQ} placeholder="Search batch…" />}
      >
        <Table
          keyField="id"
          empty="No settlement batches yet — import a statement or sync a channel with settlement access"
          onRowClick={openBatch}
          columns={[
            { key: "id", label: "Batch", render: (b) => <span className="cell-main">{b.id}</span> },
            { key: "channel", label: "Channel" },
            { key: "period", label: "Period" },
            { key: "gross", label: "Gross sales", num: true, render: (b) => money(b.gross, currency) },
            { key: "fees", label: "Fees & adjustments", num: true, render: (b) => money(b.fees, currency) },
            { key: "net", label: "Net payout", num: true, render: (b) => <b>{money(b.net, currency)}</b> },
            { key: "status", label: "Status", render: (b) => (
              <Tag variant={b.status === "Posted" ? "ok" : b.status === "Reconciled" ? "info" : "pending"}>
                {b.status}
              </Tag>
            ) },
          ]}
          rows={batches}
        />
      </Card>

      <div className="grid cols-2" style={{ marginTop: 16 }}>
        <Card title="Reconciliation workflow" className="rise" style={{ "--i": 3 }}>
          <p style={{ color: "var(--muted)", fontSize: 13, lineHeight: 1.7, marginTop: 0 }}>
            Statement lines are matched to imported orders, fee events and refunds by
            external reference and amount. Anything that does not match lands in the
            exception queue — a settlement can only be approved once it has no open
            exceptions.
          </p>
          <button className="btn" onClick={() => window.location.assign("/finance/reconciliation")}>
            Open the exception queue
          </button>
        </Card>

        <Card title="Accounting integration" className="rise" style={{ "--i": 4 }}>
          <p style={{ color: "var(--muted)", fontSize: 13, lineHeight: 1.7, marginTop: 0 }}>
            Approval posts one balanced, idempotent journal per batch through your GL
            mappings: DR marketplace receivable + DR fee expenses, CR marketplace
            revenue. Re-approval never duplicates the posting.
          </p>
          {canApprove && (
            <button className="btn" onClick={() => setMappingOpen(true)}>
              Configure account mappings
            </button>
          )}
        </Card>
      </div>

      {/* ── Batch detail drawer ─────────────────────────────── */}
      <Drawer
        open={!!detailId}
        onClose={() => setDetailId(null)}
        title={detail ? `Settlement ${detail.settlement?.period_label}` : "Loading…"}
        sub={detail ? `${detail.settlement?.provider_display || batchChannel(detail)} · STL-${String(detailId).padStart(3, "0")}` : ""}
        footer={detail && (
          <div style={{ display: "flex", gap: 10, justifyContent: "flex-end" }}>
            {canReconcile && detail.settlement?.status !== "posted" && (
              <button className="btn" disabled={busy}
                      onClick={() => act(
                        () => commerceApi.reconcileSettlement(detailId),
                        (r) => `Reconciled — ${r.matched} matched, ${r.exceptions_opened} exceptions`)}>
                <CheckCheck size={14} /> Run reconciliation
              </button>
            )}
            {canApprove && detail.settlement?.status !== "posted" && (
              <button className="btn primary" disabled={busy}
                      onClick={() => act(
                        () => commerceApi.approveSettlement(detailId),
                        (r) => `Approved — GL journal ${r.journal_no} posted`)}>
                <ShieldCheck size={14} /> Approve & post to GL
              </button>
            )}
            {detail.settlement?.status === "posted" && (
              <span className="pill"><BadgeCheck size={13} /> Posted · journal {detail.journal?.journal?.journal_no}</span>
            )}
          </div>
        )}
      >
        {!detail ? (
          <p className="cell-sub">Loading settlement…</p>
        ) : (
          <div style={{ display: "grid", gap: 16 }}>
            <div className="grid cols-3" style={{ gap: 10 }}>
              <div className="card" style={{ padding: "10px 12px" }}>
                <div className="cell-sub">Gross</div>
                <b>{money(detail.settlement?.gross, currency)}</b>
              </div>
              <div className="card" style={{ padding: "10px 12px" }}>
                <div className="cell-sub">Fees</div>
                <b>{money(detail.settlement?.fees, currency)}</b>
              </div>
              <div className="card" style={{ padding: "10px 12px" }}>
                <div className="cell-sub">Net payout</div>
                <b style={{ color: "#35d49a" }}>{money(detail.settlement?.net, currency)}</b>
              </div>
            </div>

            <div>
              <div className="cell-main" style={{ marginBottom: 8 }}>
                Statement lines ({detail.lines?.length ?? 0})
                {detail.settlement?.matched_lines != null && (
                  <span className="cell-sub"> · {detail.settlement.matched_lines} matched ·{" "}
                    {detail.settlement.exception_count} exceptions</span>
                )}
              </div>
              <Table
                keyField="id"
                empty="No statement lines"
                columns={[
                  { key: "line_type", label: "Type", render: (l) => (
                    <div>
                      <div className="cell-main">{l.line_type}</div>
                      {l.fee_category ? <div className="cell-sub">{l.fee_category}</div> : null}
                    </div>
                  ) },
                  { key: "external_ref", label: "Reference" },
                  { key: "amount", label: "Amount", num: true, render: (l) => money(l.amount, currency) },
                  { key: "matched", label: "Matched", render: (l) => (
                    <Tag variant={l.matched ? "ok" : "bad"}>{l.matched ? "matched" : "unmatched"}</Tag>
                  ) },
                ]}
                rows={detail.lines || []}
              />
            </div>

            {(detail.exceptions || []).length > 0 && (
              <div>
                <div className="cell-main" style={{ marginBottom: 8 }}>
                  Exceptions on this batch
                </div>
                <Table
                  keyField="id"
                  columns={[
                    { key: "reason", label: "Reason" },
                    { key: "external_ref", label: "Reference" },
                    { key: "reported_amount", label: "Amount", num: true,
                      render: (e) => money(e.reported_amount ?? 0, currency) },
                    { key: "status", label: "Status" },
                  ]}
                  rows={detail.exceptions || []}
                />
              </div>
            )}

            {detail.journal && (
              <div>
                <div className="cell-main" style={{ marginBottom: 8 }}>
                  Posted GL journal — {detail.journal.journal?.journal_no}
                  <span className="cell-sub"> · {fmtDateTime(detail.journal.journal?.posted_at)}</span>
                </div>
                <Table
                  keyField="line_no"
                  columns={[
                    { key: "account_code", label: "Account", render: (l) => (
                      <div>
                        <div className="cell-main">{l.account_code}</div>
                        <div className="cell-sub">{l.account_name}</div>
                      </div>
                    ) },
                    { key: "debit", label: "Debit", num: true, render: (l) => money(l.debit, currency) },
                    { key: "credit", label: "Credit", num: true, render: (l) => money(l.credit, currency) },
                    { key: "memo", label: "Memo" },
                  ]}
                  rows={detail.journal.lines || []}
                />
              </div>
            )}
          </div>
        )}
      </Drawer>

      <ImportModal
        open={importOpen}
        currency={currency}
        onClose={() => setImportOpen(false)}
        onImport={(payload) => act(
          () => commerceApi.importSettlement(payload),
          (r) => `Imported ${r.period} — ${r.lines_merged} lines merged`)}
        busy={busy}
      />

      <MappingsModal
        open={mappingOpen}
        currency={currency}
        onClose={() => setMappingOpen(false)}
      />
    </>
  );
}

function batchChannel(detail) {
  const p = detail?.settlement?.provider;
  return p ? p.charAt(0).toUpperCase() + p.slice(1) : "";
}

function ImportModal({ open, currency, onClose, onImport, busy }) {
  const [form, setForm] = useState({
    provider: "takealot", period_label: "", gross: "", fees: "", net: "",
  });
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }));
  const derivedNet = Number(form.gross || 0) - Number(form.fees || 0);

  return (
    <Modal
      open={open} onClose={onClose}
      title="Import settlement statement"
      sub="Manual statement capture — connector channels also pull statements automatically"
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy} onClick={() => {
            onImport({
              provider: form.provider,
              period_label: form.period_label,
              gross: Number(form.gross || 0),
              fees: Number(form.fees || 0),
              net: form.net === "" ? derivedNet : Number(form.net),
            });
            onClose();
          }}>
            <FileStack size={13} /> Import batch
          </button>
        </>
      }
    >
      <div style={{ display: "grid", gap: 12 }}>
        <label className="form-label">Channel
          <select className="field" style={{ width: "100%" }} value={form.provider}
                  onChange={(e) => set("provider", e.target.value)}>
            {["takealot", "shopify", "woocommerce", "amazon", "shein", "makro"].map((p) => (
              <option key={p} value={p}>{p[0].toUpperCase() + p.slice(1)}</option>
            ))}
          </select>
        </label>
        <label className="form-label">Period label
          <input className="field" value={form.period_label} placeholder="e.g. Dec 2026 · week 3"
                 onChange={(e) => set("period_label", e.target.value)} />
        </label>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12 }}>
          <label className="form-label">Gross
            <input className="field" type="number" value={form.gross}
                   onChange={(e) => set("gross", e.target.value)} />
          </label>
          <label className="form-label">Fees
            <input className="field" type="number" value={form.fees}
                   onChange={(e) => set("fees", e.target.value)} />
          </label>
          <label className="form-label">Net payout
            <input className="field" type="number" value={form.net === "" && derivedNet ? derivedNet : form.net}
                   placeholder={String(derivedNet)}
                   onChange={(e) => set("net", e.target.value)} />
          </label>
        </div>
        <p className="cell-sub" style={{ margin: 0 }}>
          Re-importing the same period refreshes the totals and merges new lines —
          batches already posted to the GL are locked.
        </p>
      </div>
    </Modal>
  );
}

function MappingsModal({ open, currency, onClose }) {
  const mappings = useAsync(() => commerceApi.glMappings(), []);
  const [edits, setEdits] = useState({});
  const rows = (mappings.data?.mappings || []).map((m) => ({
    ...m, ...(edits[m.mapping_key] || {}),
  }));

  async function save() {
    try {
      for (const [key, patch] of Object.entries(edits)) {
        if (!patch) continue;
        await commerceApi.updateGlMapping({
          mapping_key: key,
          account_code: patch.account_code ?? "",
          account_name: patch.account_name ?? "",
        });
      }
      toast("GL mappings saved", "ok");
      mappings.reload();
      onClose();
    } catch (err) {
      toast(err.message || "Could not save mappings", "error");
    }
  }

  return (
    <Modal
      open={open} onClose={onClose}
      title="Accounting mappings"
      sub="Commerce → your chart of accounts (GL posting follows these)"
      size="lg"
      footer={
        <>
          <button className="btn" onClick={onClose}>Close</button>
          <button className="btn primary" onClick={save}>Save mappings</button>
        </>
      }
    >
      <Table
        keyField="mapping_key"
        empty="No mappings"
        columns={[
          { key: "mapping_key", label: "Commerce ledger", render: (m) => (
            <span className="cell-main">{m.mapping_key.replace(/_/g, " ")}</span>
          ) },
          { key: "account_code", label: "Account code", render: (m) => (
            <input className="field" style={{ width: 120 }} value={m.account_code}
                   onChange={(e) => setEdits((x) => ({
                     ...x, [m.mapping_key]: { ...(x[m.mapping_key] || {}),
                       account_code: e.target.value, account_name: m.account_name }}))} />
          ) },
          { key: "account_name", label: "Account name", render: (m) => (
            <input className="field" style={{ width: 260 }} value={m.account_name}
                   onChange={(e) => setEdits((x) => ({
                     ...x, [m.mapping_key]: { ...(x[m.mapping_key] || {}),
                       account_code: m.account_code, account_name: e.target.value }}))} />
          ) },
        ]}
        rows={rows}
      />
      <p className="cell-sub" style={{ marginTop: 12 }}>
        Posting rule: DR marketplace receivable (net) + DR fee expenses by category,
        CR marketplace revenue (gross). Journals are idempotent — one settlement, one posting.
      </p>
    </Modal>
  );
}
