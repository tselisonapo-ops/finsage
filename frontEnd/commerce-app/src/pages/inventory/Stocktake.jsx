/** Stocktake.jsx — Inventory sub-page: Stocktake.
 *
 *  Count sessions against the FinSage inventory ledger: start a count,
 *  tally counted lines, review variances before they post as
 *  stock-count-correction adjustments.
 */

import { useState } from "react";
import { ClipboardCheck, ScanLine, AlertTriangle, CheckCircle2, Eye } from "lucide-react";
import { commerceApi } from "../../services/commerceApi.js";
import {
  PageHead, Card, Stat, Table, Tag, Modal, toast, useAsync, StatsSkeleton,
} from "../../components/ui.jsx";
import { num, fmtDate, statusVariant } from "../../utils/format.js";

const LOCATION_OPTS = [
  "Main warehouse",
  "Retail store",
  "Takealot fulfilment",
  "Amazon FBA",
];

const SCOPE_OPTS = [
  "Full count",
  "Cycle count",
  "Reconciliation",
];

function stocktakeVariant(status = "") {
  const s = String(status).toLowerCase();
  if (s === "completed") return "ok";
  if (s === "counting") return "info";
  if (s === "review") return "pending";
  return "neutral";
}

export function Stocktake() {
  const [newOpen, setNewOpen] = useState(false);
  const [review, setReview] = useState(null);

  const stocktakes = useAsync(() => commerceApi.stocktakes(), []);
  const rows = stocktakes.data?.stocktakes || [];

  const counting = rows.filter((r) => r.status === "Counting").length;
  const reviewing = rows.filter((r) => r.status === "Review").length;
  const varianceUnits = rows.reduce((s, r) => s + (r.variance || 0), 0);

  return (
    <>
      <PageHead
        kicker="Inventory · Stocktake"
        title="Stocktake"
        desc="Plan count sessions, tally counted lines against the ledger, and review variances before they post as stock-count-correction adjustments."
        actions={
          <button className="btn primary" onClick={() => setNewOpen(true)}>
            <ScanLine size={15} /> Start a count
          </button>
        }
      />

      <div className="grid cols-4" style={{ marginBottom: 18 }}>
        <Stat index={0} label="Count sessions" value={rows.length} format={(v) => num(v)} sub="all locations" />
        <Stat index={1} label="In progress" value={counting} tone="cyan" icon={<ScanLine size={15} />} sub="currently counting" format={(v) => num(v)} />
        <Stat index={2} label="Awaiting review" value={reviewing} tone={reviewing ? "amber" : "green"} icon={<AlertTriangle size={15} />} sub="variances to approve" format={(v) => num(v)} />
        <Stat index={3} label="Net variance" value={varianceUnits} tone={varianceUnits < 0 ? "red" : "green"} icon={<ClipboardCheck size={15} />} sub="units vs ledger" format={(v) => num(v)} />
      </div>

      <Card
        title="Count sessions"
        sub="Counts reconcile against inventory_items, then post corrections"
        className="rise"
        style={{ "--i": 1 }}
      >
        {stocktakes.loading ? (
          <StatsSkeleton />
        ) : (
          <Table
            keyField="id"
            empty="No count sessions yet"
            columns={[
              { key: "id", label: "Session", width: 110 },
              { key: "location", label: "Location" },
              { key: "scope", label: "Scope" },
              { key: "counted", label: "Lines counted", num: true, render: (r) => `${num(r.counted)} / ${num(r.lines)}` },
              {
                key: "variance", label: "Variance", num: true,
                render: (r) => {
                  const v = r.variance || 0;
                  return (
                    <b style={{ color: v === 0 ? "#3ddc97" : v < 0 ? "#ff6b81" : "#f6bd60" }}>
                      {v > 0 ? `+${num(v)}` : num(v)} u
                    </b>
                  );
                },
              },
              { key: "status", label: "Status", render: (r) => <Tag variant={stocktakeVariant(r.status)}>{r.status}</Tag> },
              { key: "started_at", label: "Started", render: (r) => fmtDate(r.started_at) },
              {
                key: "actions", label: "", width: 90,
                render: (r) => (
                  <button
                    className="btn sm"
                    onClick={() =>
                      r.status === "Completed"
                        ? toast(`${r.id} posted — variance already reconciled`, "info")
                        : setReview(r)
                    }
                  >
                    <Eye size={13} /> {r.status === "Completed" ? "View" : "Review"}
                  </button>
                ),
              },
            ]}
            rows={rows}
          />
        )}
      </Card>

      <div style={{ marginTop: 16, padding: 13, borderRadius: 10, fontSize: 11.5, background: "#0a1b2b", color: "#a9c0d8", lineHeight: 1.6 }}>
        Variances only post to the ledger once a supervisor approves them in
        review — until then the ledger keeps its original values, so trading
        is never interrupted mid-count.
      </div>

      <NewCountModal
        open={newOpen}
        onClose={() => setNewOpen(false)}
        onCreated={() => stocktakes.reload()}
      />
      <ReviewModal
        session={review}
        onClose={() => setReview(null)}
        onApproved={() => stocktakes.reload()}
      />
    </>
  );
}

function NewCountModal({ open, onClose, onCreated }) {
  const [location, setLocation] = useState(LOCATION_OPTS[0]);
  const [scope, setScope] = useState(SCOPE_OPTS[0]);
  const [busy, setBusy] = useState(false);

  async function start(e) {
    e.preventDefault();
    setBusy(true);
    try {
      const res = await commerceApi.startStocktake({ location, scope });
      toast(`Count session created (${res.id}) — start counting`, "ok");
      onCreated?.();
      onClose();
    } catch (err) {
      toast(err.message || "Could not create the count session", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Start a count"
      sub="Creates a stocktake session against your existing FinSage stock locations."
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy} onClick={start}>
            {busy ? "Creating…" : "Create session"}
          </button>
        </>
      }
    >
      <form onSubmit={start}>
        <label className="form-label">Location</label>
        <select className="field" style={{ width: "100%" }} value={location} onChange={(e) => setLocation(e.target.value)}>
          {LOCATION_OPTS.map((l) => <option key={l}>{l}</option>)}
        </select>
        <label className="form-label">Scope</label>
        <select className="field" style={{ width: "100%" }} value={scope} onChange={(e) => setScope(e.target.value)}>
          {SCOPE_OPTS.map((s) => <option key={s}>{s}</option>)}
        </select>
        <p style={{ color: "var(--muted-2)", fontSize: 11.5, marginTop: 14, lineHeight: 1.6 }}>
          A full count pauses channel allocation for the chosen location until
          the count is approved; cycle counts and reconciliations run while
          trading continues.
        </p>
      </form>
    </Modal>
  );
}

function ReviewModal({ session, onClose, onApproved }) {
  const [busy, setBusy] = useState(false);
  if (!session) return null;

  async function approve() {
    setBusy(true);
    try {
      const res = await commerceApi.approveStocktake(session.id);
      toast(`${session.id} variance approved — correction posted to the ledger (${res.variance >= 0 ? "+" : ""}${res.variance} u)`, "ok");
      onApproved?.();
      onClose();
    } catch (err) {
      toast(err.message || "Could not approve the variance", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={Boolean(session)}
      onClose={onClose}
      title={`Review ${session.id}`}
      sub={`${session.scope} · ${session.location}`}
      footer={
        <>
          <button className="btn" onClick={onClose}>Close</button>
          <button className="btn primary" disabled={busy} onClick={approve}>
            <CheckCircle2 size={14} /> {busy ? "Posting…" : "Approve variance"}
          </button>
        </>
      }
    >
      <div style={{ display: "grid", gap: 10, fontSize: 13 }}>
        <Row label="Lines counted" value={`${num(session.counted)} of ${num(session.lines)}`} />
        <Row label="Net variance" value={`${session.variance > 0 ? "+" : ""}${num(session.variance)} units`} tone={session.variance === 0 ? "ok" : "warn"} />
        <Row label="Started" value={fmtDate(session.started_at)} />
        <Row label="Counter" value={session.user} />
        <p style={{ color: "var(--muted-2)", fontSize: 11.5, lineHeight: 1.6 }}>
          Approving posts a stock-count-correction <code>inventory_tx</code> for
          each varied line, so the ledger and physical stock agree again.
        </p>
      </div>
    </Modal>
  );
}

function Row({ label, value, tone = "" }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 12, borderBottom: "1px solid var(--line)", paddingBottom: 8 }}>
      <span style={{ color: "var(--muted-2)" }}>{label}</span>
      <b style={{ color: tone === "warn" ? "#ff9e64" : tone === "ok" ? "#3ddc97" : "#e8f1fb" }}>{value}</b>
    </div>
  );
}
