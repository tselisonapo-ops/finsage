/** WebhookEvents.jsx — Inbound webhook feed (Phase 3).
 *
 *  Providers POST signed events to /api/commerce/webhooks/<provider>/
 *  <channel_id>; the intake verifies the HMAC-SHA256 signature against
 *  the channel's webhook secret, stores the event idempotently and maps
 *  it to a targeted sync. This page shows the event trail and lets an
 *  operator reprocess a failed event.
 */

import { useState } from "react";
import { RefreshCw, Webhook, ShieldOff, ShieldCheck, RotateCcw } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { PageHead, Card, Table, Tag, toast, useAsync, StatsSkeleton } from "../components/ui.jsx";
import { num, fmtDateTime, timeAgo } from "../utils/format.js";

export function WebhookEvents() {
  const [reprocessing, setReprocessing] = useState(null);
  const events = useAsync(() => commerceApi.webhookEvents(), []);

  const rows = events.data?.events || [];
  const processed = rows.filter((r) => r.processing_status === "processed").length;
  const failed = rows.filter((r) => r.processing_status === "failed").length;
  const invalid = rows.filter((r) => !r.signature_valid).length;

  async function reprocess(ev) {
    setReprocessing(ev.id);
    try {
      const res = await commerceApi.reprocessWebhookEvent(ev.id);
      toast(res.ok ? `Event #${ev.id} reprocessed` : `Event #${ev.id} failed: ${res.error || "see detail"}`, res.ok ? "ok" : "error");
      events.reload();
    } catch (err) {
      toast(err.message || "Reprocess failed", "error");
    } finally {
      setReprocessing(null);
    }
  }

  return (
    <>
      <PageHead
        kicker="Connector engine · Webhooks"
        title="Webhook events"
        desc="Provider events received by the intake endpoint — signature verification, idempotent storage and targeted processing."
      />

      {events.loading ? (
        <StatsSkeleton count={4} />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Events received" value={rows.length} icon={<Webhook size={15} />} sub="all connections" />
          <Stat index={1} label="Processed" value={processed} tone="green" icon={<ShieldCheck size={15} />} sub="mapped to a targeted sync" />
          <Stat index={2} label="Failed" value={failed} tone="red" icon={<RotateCcw size={15} />} sub="retry available" />
          <Stat index={3} label="Bad signatures" value={invalid} tone="amber" icon={<ShieldOff size={15} />} sub="rejected at intake" />
        </div>
      )}

      <Card
        title="Event feed"
        sub="commerce_webhook_events — newest first"
        className="rise"
        style={{ "--i": 1 }}
        action={
          <button className="btn sm" onClick={() => events.reload()} title="Refresh">
            <RefreshCw size={13} />
          </button>
        }
      >
        {events.loading ? (
          <StatsSkeleton />
        ) : (
          <Table
            keyField="id"
            empty="No webhook events yet"
            columns={[
              { key: "id", label: "Event", width: 80, render: (r) => <span className="cell-main">#{r.id}</span> },
              { key: "provider", label: "Provider" },
              { key: "event_type", label: "Type", render: (r) => <span style={{ fontFamily: "ui-monospace, monospace", fontSize: 11.5 }}>{r.event_type}</span> },
              { key: "event_id", label: "External id", render: (r) => <span style={{ fontFamily: "ui-monospace, monospace", fontSize: 11.5, color: "var(--muted-2)" }}>{r.event_id || "—"}</span> },
              { key: "signature", label: "Signature", render: (r) =>
                r.signature_valid
                  ? <Tag variant="ok"><ShieldCheck size={11} style={{ verticalAlign: "-2px" }} /> valid</Tag>
                  : <Tag variant="bad"><ShieldOff size={11} style={{ verticalAlign: "-2px" }} /> invalid</Tag>
              },
              { key: "processing_status", label: "Processing", render: (r) => <Tag>{r.processing_status}</Tag> },
              { key: "attempts", label: "Attempts", num: true },
              { key: "received_at", label: "Received", render: (r) => timeAgo(r.received_at) },
              { key: "error_detail", label: "", render: (r) =>
                r.error_detail
                  ? <span title={r.error_detail} style={{ color: "#ff9cac", fontSize: 11 }}>{r.error_detail.slice(0, 40)}…</span>
                  : null },
              {
                key: "actions", label: "", width: 110,
                render: (r) =>
                  r.signature_valid && ["failed", "received", "skipped"].includes(r.processing_status) ? (
                    <button className="btn sm" disabled={reprocessing === r.id} onClick={() => reprocess(r)}>
                      <RotateCcw size={12} /> {reprocessing === r.id ? "…" : "Process"}
                    </button>
                  ) : null,
              },
            ]}
            rows={rows}
          />
        )}
      </Card>

      <div style={{ marginTop: 16, padding: 13, borderRadius: 10, fontSize: 11.5, background: "#0a1b2b", color: "#a9c0d8", lineHeight: 1.6 }}>
        <b style={{ color: "#cfe3f6" }}>Intake endpoint</b> — providers POST to{" "}
        <code style={{ color: "#9fd5ff" }}>/api/commerce/webhooks/&lt;provider&gt;/&lt;channel_id&gt;</code>{" "}
        with an HMAC-SHA256 signature (X-FS-Signature / X-Shopify-Hmac-Sha256)
        keyed by the channel's webhook secret. Duplicate <code>event_id</code>s
        are skipped, invalid signatures return 401 and never reach processing,
        and each verified event maps to a targeted connector sync
        (order.created → orders, offer.updated → inventory push).
      </div>
    </>
  );
}

function Stat({ label, value, icon, tone = "", sub, index = 0 }) {
  return (
    <div className="card hover rise" style={{ "--i": index }}>
      <div className="stat-top">
        <span>{label}</span>
        {icon ? <span className={`stat-icon ${tone}`}>{icon}</span> : null}
      </div>
      <div className="stat-value">{num(value)}</div>
      <div className="stat-top">
        <span className="muted" style={{ color: "var(--muted-2)", fontSize: 11 }}>{sub}</span>
      </div>
    </div>
  );
}
