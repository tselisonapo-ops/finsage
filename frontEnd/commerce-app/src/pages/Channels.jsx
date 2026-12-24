/** Channels.jsx — Marketplace connections & the Phase 3 connector engine.
 *
 *  Sales Channels is now the control room for the connector engine:
 *
 *   • Connection health cards — status, last/next sync, consecutive
 *     failures, masked credential previews (raw secrets NEVER leave the
 *     vault), environment (provider sandbox / live).
 *   • Connection wizard — provider registry → seller account →
 *     credentials (validated server-side against the provider API) →
 *     confirm. Credentials are encrypted at rest; only a vault
 *     reference is stored on the channel.
 *   • Sync actions — manual sync (orders + inventory push), credential
 *     test, auto-sync toggle, reconciliation report drawer.
 *
 *  Run history + retry live in Sync monitor; the webhook event feed in
 *  Webhook events (sibling sub-pages).
 */

import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  PlusCircle, RefreshCw, KeyRound, ShieldCheck, Radio, CheckCircle2,
  Lock, Clock, AlertTriangle, GitCompare,
} from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { PageHead, Card, Tag, Table, Toggle, Modal, Drawer, toast, useAsync } from "../components/ui.jsx";
import { channelInitial, timeAgo, num, fmtDateTime } from "../utils/format.js";

export function Channels() {
  const navigate = useNavigate();
  const { loading, data, reload } = useAsync(() => commerceApi.connections(), []);
  const runs = useAsync(() => commerceApi.syncRuns({ limit: 6 }), []);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [syncing, setSyncing] = useState(null);
  const [testing, setTesting] = useState(null);
  const [reconTarget, setReconTarget] = useState(null);

  const connections = data?.connections || [];

  async function syncNow(conn) {
    setSyncing(conn.id);
    try {
      // Run the connection's own selected modules (spec §4 step 12);
      // fall back to the engine default for older connections.
      const ops = conn.sync_modules?.length ? conn.sync_modules : ["orders", "inventory"];
      const res = await commerceApi.syncConnection(conn.id, ops);
      toast(`${conn.provider} synchronisation queued (job #${res.sync_job_id})`, "ok");
      setTimeout(reload, 1500);
    } catch (err) {
      toast(err.message || "Sync failed", "error");
    } finally {
      setSyncing(null);
    }
  }

  async function testNow(conn) {
    setTesting(conn.id);
    try {
      const res = await commerceApi.testConnection(conn.id);
      const v = res.validation || {};
      if (v.ok) toast(`${conn.provider}: ${v.detail || "credentials valid"}`, "ok");
      else toast(`${conn.provider}: ${v.detail || "credential check failed"}`, "error");
      reload();
    } catch (err) {
      toast(err.message || "Test failed", "error");
    } finally {
      setTesting(null);
    }
  }

  async function toggleAutoSync(conn, on) {
    try {
      await commerceApi.updateConnection(conn.id, { auto_sync: on });
      toast(`Auto-sync ${on ? "enabled" : "paused"} for ${conn.provider}`, on ? "ok" : "warn");
      reload();
    } catch (err) {
      toast(err.message || "Could not update sync policy", "error");
    }
  }

  return (
    <>
      <PageHead
        kicker="Connector engine · Phase 3"
        title="Sales Channels"
        desc="Connect marketplace seller accounts, manage credentials and monitor the synchronisation engine."
        actions={
          <>
            <button className="btn" onClick={() => navigate("/channels/sync-monitor")}>
              <Clock size={15} /> Sync monitor
            </button>
            <button className="btn primary" onClick={() => setWizardOpen(true)}>
              <PlusCircle size={15} /> Connect a channel
            </button>
          </>
        }
      />

      {loading ? (
        <div className="grid cols-2">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="card" style={{ minHeight: 170 }} />
          ))}
        </div>
      ) : (
        <div className="grid cols-2">
          {connections.map((c, i) => (
            <Card key={c.id} className="rise" style={{ "--i": i }}>
              <div className="channel-row" style={{ gap: 13 }}>
                <div className="channel-logo" style={{ width: 42, height: 42, fontSize: 15 }}>
                  {channelInitial(c.provider)}
                </div>
                <div className="channel-info">
                  <b style={{ fontSize: 14 }}>{c.provider}</b>
                  <small>{c.seller_name || `${c.provider} seller account`}</small>
                </div>
                <Tag>{c.status_label || c.status}</Tag>
              </div>

              <div style={{ display: "flex", flexWrap: "wrap", gap: 7, marginTop: 12 }}>
                <span className="pill" style={{ fontSize: 10.5 }}>
                  <Radio size={11} style={{
                    color: c.status === "connected" ? "var(--green)" : "var(--muted-2)",
                    verticalAlign: "-2px",
                  }} /> {c.environment === "provider_sandbox" ? "Provider sandbox" : "Live API"}
                </span>
                <span className="pill" style={{ fontSize: 10.5 }}>
                  <Lock size={11} style={{ verticalAlign: "-2px" }} /> {c.auth_type?.replace("_", " ")}
                </span>
                {c.webhooks ? (
                  <span className="pill" style={{ fontSize: 10.5 }}>webhooks on</span>
                ) : null}
                {(c.consecutive_failures || 0) > 0 && (
                  <span className="pill" style={{ fontSize: 10.5, color: "#ff9cac" }}>
                    {c.consecutive_failures} failed runs
                  </span>
                )}
              </div>

              <div
                style={{
                  borderTop: "1px solid var(--line-soft)",
                  margin: "13px 0 11px", paddingTop: 11,
                  display: "flex", justifyContent: "space-between",
                  color: "var(--muted-2)", fontSize: 11.5,
                }}
              >
                <span>{c.last_synced_at ? `Synced ${timeAgo(c.last_synced_at)}` : "Never synced"}</span>
                <span>
                  {c.status === "connected" && c.next_sync_at
                    ? `Next poll ${timeAgo(c.next_sync_at).replace(" ago", "")}`.replace("Next poll just now", "Polling…")
                    : c.next_retry_at
                      ? "Retry scheduled (backoff)"
                      : "No schedule"}
                </span>
              </div>

              {c.last_error && (
                <div style={{
                  fontSize: 11, color: "#ff9cac", background: "#2b1220",
                  border: "1px solid #6e2c46", borderRadius: 9,
                  padding: "8px 11px", marginBottom: 11,
                  overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
                }} title={c.last_error}>
                  <AlertTriangle size={11} style={{ verticalAlign: "-1px" }} /> {c.last_error}
                </div>
              )}

              <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 11 }}>
                {Object.entries(c.credential_preview || {}).map(([k, v]) => (
                  <span
                    key={k}
                    className="pill"
                    style={{ fontSize: 10.5, fontFamily: "ui-monospace, monospace" }}
                    title={`${k} — stored encrypted in the credential vault`}
                  >
                    <KeyRound size={10} style={{ verticalAlign: "-1.5px" }} /> {k}: {v?.masked || "—"}
                  </span>
                ))}
              </div>

              <div className="page-actions" style={{ marginTop: 0 }}>
                <button
                  className="btn"
                  disabled={c.status !== "connected" || syncing === c.id}
                  onClick={() => syncNow(c)}
                >
                  <RefreshCw size={14} className={syncing === c.id ? "spin" : ""} />
                  {syncing === c.id ? "Syncing…" : "Sync now"}
                </button>
                <button
                  className="btn"
                  disabled={testing === c.id}
                  onClick={() => testNow(c)}
                  title="Validate the stored credentials against the provider API"
                >
                  <ShieldCheck size={14} />
                  {testing === c.id ? "Testing…" : "Test"}
                </button>
                <button
                  className="btn"
                  onClick={() => setReconTarget(c)}
                  title="Reconcile imported orders against the provider's order list"
                >
                  <GitCompare size={14} /> Reconcile
                </button>
                {c.status === "connected" && (
                  <div style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 8 }}>
                    <span style={{ fontSize: 11.5, color: "var(--muted-2)" }}>Auto-sync</span>
                    <Toggle checked={Boolean(c.auto_sync)} onChange={(v) => toggleAutoSync(c, v)} />
                  </div>
                )}
              </div>
            </Card>
          ))}
        </div>
      )}

      <Card title="Engine principles" className="rise" style={{ "--i": 5, marginTop: 16 }}>
        <div style={{ display: "grid", gap: 13 }}>
          {[
            { icon: <KeyRound size={15} />, t: "Encrypted credential vault", s: "API tokens and OAuth secrets are encrypted at rest (Fernet) and referenced by vault ID — raw keys never touch the database or the browser." },
            { icon: <ShieldCheck size={15} />, t: "Validated connections", s: "The wizard validates credentials against the provider API before a connection goes live; failures land in action_required with the provider's own error." },
            { icon: <RefreshCw size={15} />, t: "One engine, every trigger", s: "Scheduled polling, signed webhooks, manual syncs and retries all run through the same sync runner with per-run audit logs and exponential backoff." },
          ].map((r) => (
            <div className="channel-row" key={r.t}>
              <span className="stat-icon">{r.icon}</span>
              <div className="channel-info">
                <b>{r.t}</b>
                <small style={{ whiteSpace: "normal" }}>{r.s}</small>
              </div>
            </div>
          ))}
        </div>
      </Card>

      {runs.data?.runs?.length > 0 && (
        <Card
          title="Latest engine runs"
          sub="Newest synchronisations across all connections"
          className="rise"
          style={{ "--i": 6, marginTop: 16 }}
          action={<button className="btn sm ghost" onClick={() => navigate("/channels/sync-monitor")}>Full history</button>}
        >
          <Table
            keyField="id"
            columns={[
              { key: "provider", label: "Connection" },
              { key: "operation", label: "Operations" },
              { key: "trigger", label: "Trigger" },
              { key: "status", label: "Status", render: (r) => <Tag>{r.status}</Tag> },
              { key: "records_created", label: "New", num: true, render: (r) => num(r.records_created) },
              { key: "records_updated", label: "Updated", num: true, render: (r) => num(r.records_updated) },
              { key: "started_at", label: "Started", render: (r) => fmtDateTime(r.started_at) },
            ]}
            rows={runs.data.runs}
          />
        </Card>
      )}

      <ConnectWizard open={wizardOpen} onClose={() => setWizardOpen(false)} onDone={() => { setWizardOpen(false); reload(); }} />

      <ReconcileDrawer target={reconTarget} onClose={() => setReconTarget(null)} />
    </>
  );
}

// ── Reconciliation drawer ────────────────────────────────────────
function ReconcileDrawer({ target, onClose }) {
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState(null);

  async function run() {
    if (!target) return;
    setBusy(true);
    setReport(null);
    try {
      const res = await commerceApi.reconcileConnection(target.id);
      setReport(res);
    } catch (err) {
      toast(err.message || "Reconciliation failed", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Drawer
      open={Boolean(target)}
      onClose={onClose}
      title={`Reconcile — ${target?.provider || ""}`}
      sub="Match locally imported orders against the provider's order list (last 30 days)"
      footer={
        <>
          <button className="btn" onClick={onClose}>Close</button>
          <button className="btn primary" disabled={busy || target?.status !== "connected"} onClick={run}>
            <GitCompare size={14} /> {busy ? "Comparing…" : "Run reconciliation"}
          </button>
        </>
      }
    >
      {!target || target.status !== "connected" ? (
        <div className="empty" style={{ padding: 20 }}>
          <b>Connection not active</b>
          <span style={{ fontSize: 12 }}>Reconciliation needs a connected channel with valid credentials.</span>
        </div>
      ) : !report ? (
        <div style={{ color: "var(--muted)", fontSize: 13, lineHeight: 1.7 }}>
          <p style={{ marginTop: 0 }}>
            The engine pulls the provider's last 30 days of orders with the
            stored credentials and compares them, per external reference and
            amount, with the orders already imported into Commerce. The report
            is persisted in the sync log.
          </p>
          <p>
            Missing orders (provider has them, Commerce does not) are picked up
            by the next poll; amount variances go to finance review.
          </p>
        </div>
      ) : !report.ok ? (
        <div style={{
          background: "#2b1220", border: "1px solid #6e2c46", color: "#ff9cac",
          borderRadius: 10, padding: 13, fontSize: 12.5,
        }}>
          <AlertTriangle size={13} style={{ verticalAlign: "-2px" }} /> {report.error}
        </div>
      ) : (
        <>
          <div className="grid cols-3" style={{ gap: 10, marginBottom: 14 }}>
            <div className="card" style={{ padding: 13 }}>
              <div className="stat-top">Matched</div>
              <div style={{ fontSize: 22, fontWeight: 800, color: "#3ddc97" }}>{num(report.matched)}</div>
            </div>
            <div className="card" style={{ padding: 13 }}>
              <div className="stat-top">Missing locally</div>
              <div style={{ fontSize: 22, fontWeight: 800 }}>{num(report.missing_local?.length || 0)}</div>
            </div>
            <div className="card" style={{ padding: 13 }}>
              <div className="stat-top">Amount variances</div>
              <div style={{ fontSize: 22, fontWeight: 800, color: (report.amount_variances?.length || 0) ? "#f6bd60" : "#3ddc97" }}>
                {num(report.amount_variances?.length || 0)}
              </div>
            </div>
          </div>
          <div style={{ fontSize: 12, color: "var(--muted-2)", marginBottom: 12 }}>
            Provider orders: {num(report.provider_orders)} · Local orders: {num(report.local_orders)} · Generated {fmtDateTime(report.generated_at)}
          </div>
          {(report.missing_local?.length || 0) > 0 && (
            <div style={{ marginBottom: 12 }}>
              <b style={{ fontSize: 12.5 }}>On the provider but not imported</b>
              <div style={{ fontFamily: "ui-monospace, monospace", fontSize: 11.5, color: "#f6bd60", marginTop: 6, lineHeight: 1.8 }}>
                {report.missing_local.join(" · ")}
              </div>
            </div>
          )}
          {(report.amount_variances?.length || 0) > 0 && (
            <div>
              <b style={{ fontSize: 12.5 }}>Amount variances</b>
              <Table
                keyField="ref"
                columns={[
                  { key: "ref", label: "Reference" },
                  { key: "local", label: "Local", num: true },
                  { key: "provider", label: "Provider", num: true },
                ]}
                rows={report.amount_variances}
              />
            </div>
          )}
          {!report.missing_local?.length && !report.amount_variances?.length && (
            <div style={{
              background: "#0d2b21", border: "1px solid #1e5c48", color: "#6ce2b4",
              borderRadius: 10, padding: 13, fontSize: 12.5,
              display: "flex", gap: 9, alignItems: "center",
            }}>
              <CheckCircle2 size={15} /> Every provider order is imported and the amounts agree.
            </div>
          )}
        </>
      )}
    </Drawer>
  );
}

// ── Connection wizard ────────────────────────────────────────────
// Sync modules the wizard can offer, mapped to the connector engine's
// operations. A module is only shown when the provider's registry entry
// declares the capability — nothing is offered that the connector
// cannot honestly deliver (Takealot connector spec §4 step 12).
const SYNC_MODULES = [
  { key: "orders", label: "Orders & sales import", cap: "orders" },
  { key: "products", label: "Listings / offers sync", cap: "listings" },
  { key: "inventory", label: "Inventory sync (read-only by default)", cap: "inventory_read" },
  { key: "reprice", label: "Competitive repricing", cap: "price_push" },
  { key: "settlements", label: "Settlement statement imports", cap: "settlements" },
];
// Providers whose registry says inventory_push (Shopify/WooCommerce)
// default to stock push; read-only-first providers (Takealot) don't.
const LEGACY_PUSH_CAPS = ["inventory_push"];

function ConnectWizard({ open, onClose, onDone }) {
  const [step, setStep] = useState(0);
  const [provider, setProvider] = useState(null);
  const [sellerName, setSellerName] = useState("");
  const [credValues, setCredValues] = useState({});
  const [modules, setModules] = useState(["orders", "inventory"]);
  const [stockPush, setStockPush] = useState(false);
  const [busy, setBusy] = useState(false);
  const registry = useAsync(() => commerceApi.connectorRegistry(), [open]);

  const available = useMemo(
    () => (registry.data?.providers || []).filter((p) => p.phase === 4),
    [registry.data]
  );
  const upcoming = useMemo(
    () => (registry.data?.providers || []).filter((p) => p.phase !== 4),
    [registry.data]
  );

  function pickProvider(p) {
    setProvider(p);
    const caps = p.capabilities || [];
    const offered = SYNC_MODULES.filter((m) => caps.includes(m.cap)).map((m) => m.key);
    setModules(offered.includes("orders") ? offered : [...offered, "orders"]);
    const pushesStock = LEGACY_PUSH_CAPS.some((c) => caps.includes(c));
    setStockPush(pushesStock);
  }

  function reset() {
    setStep(0); setProvider(null); setSellerName(""); setCredValues({});
    setModules(["orders", "inventory"]); setStockPush(false); setBusy(false);
  }

  async function finish() {
    setBusy(true);
    try {
      const res = await commerceApi.createConnection({
        provider: provider.id,
        seller_name: sellerName,
        credentials: credValues,
        sync_modules: modules,
        stock_push_enabled: stockPush,
      });
      const v = res.validation || {};
      if (res.status === "connected" && v.ok) {
        toast(`${provider.name} connected — credentials validated`, "ok");
      } else {
        toast(`Connection stored, validation failed — complete authorization later`, "warn");
      }
      onDone();
      reset();
    } catch (err) {
      toast(err.message || "Connection failed", "error");
    } finally {
      setBusy(false);
    }
  }

  const credFields = provider?.credential_fields || [];
  const credComplete = credFields.every(
    (f) => String(credValues[f.key] || "").trim().length > 0
  );
  const offeredModules = SYNC_MODULES.filter(
    (m) => (provider?.capabilities || []).includes(m.cap)
  );
  const invCap = (provider?.capabilities || []).includes("inventory_push");

  function toggleModule(key) {
    setModules((m) => (m.includes(key) ? m.filter((x) => x !== key) : [...m, key]));
  }

  return (
    <Modal
      open={open}
      onClose={() => { onClose(); reset(); }}
      title="Connect a sales channel"
      size="lg"
      sub={["Choose provider", "Seller account", "Credentials", "Confirm"][step]}
      footer={
        <>
          {step > 0 && <button className="btn" onClick={() => setStep(step - 1)}>Back</button>}
          <button className="btn" onClick={() => { onClose(); reset(); }}>Cancel</button>
          {step < 3 ? (
            <button
              className="btn primary"
              disabled={(step === 0 && !provider) || (step === 1 && !sellerName.trim()) || (step === 2 && !credComplete)}
              onClick={() => setStep(step + 1)}
            >
              Continue
            </button>
          ) : (
            <button className="btn primary" disabled={busy} onClick={finish}>
              {busy ? "Validating…" : "Create connection"}
            </button>
          )}
        </>
      }
    >
      {step === 0 && (
        <div style={{ display: "grid", gap: 9 }}>
          {(registry.loading ? [] : [...available, ...upcoming]).map((p) => (
            <div
              key={p.id}
              onClick={() => p.phase === 4 && pickProvider(p)}
              className="channel-row"
              style={{
                padding: "12px 14px", borderRadius: 12,
                cursor: p.phase === 4 ? "pointer" : "not-allowed", opacity: p.phase === 4 ? 1 : 0.55,
                border: `1px solid ${provider?.id === p.id ? "var(--blue)" : "var(--line-soft)"}`,
                background: provider?.id === p.id ? "rgba(35,136,255,0.08)" : "#0a1b2b",
              }}
            >
              <div className="channel-logo">{channelInitial(p.name)}</div>
              <div className="channel-info">
                <b>{p.name}</b>
                <small>{p.description}</small>
              </div>
              {p.phase !== 4 && <span className="pill" style={{ fontSize: 10 }}>Phase {p.phase}</span>}
            </div>
          ))}
          {registry.loading && (
            <div style={{ color: "var(--muted-2)", fontSize: 12, padding: 10 }}>Loading connector registry…</div>
          )}
        </div>
      )}
      {step === 1 && (
        <>
          <label className="form-label">Seller / store name</label>
          <input className="field" style={{ width: "100%" }} value={sellerName}
                 onChange={(e) => setSellerName(e.target.value)}
                 placeholder={`e.g. ${provider?.name} main account`} />
          <p style={{ color: "var(--muted-2)", fontSize: 12, lineHeight: 1.6 }}>
            Multiple seller accounts per provider are supported — each one is
            authorized, stored and synchronized independently.
          </p>
        </>
      )}
      {step === 2 && provider && (
        <>
          {(provider.setup_help || []).length > 0 && (
            <div style={{
              background: "rgba(35,136,255,0.06)", border: "1px solid rgba(35,136,255,0.35)",
              borderRadius: 12, padding: "11px 14px", marginBottom: 14, fontSize: 12.5,
              color: "var(--muted)", lineHeight: 1.65,
            }}>
              <b style={{ color: "var(--text)", fontSize: 12.5 }}>Where to get your {provider.name} credentials</b>
              <ol style={{ margin: "7px 0 4px", paddingLeft: 20 }}>
                {provider.setup_help.map((h) => <li key={h}>{h}</li>)}
              </ol>
              FinSage only ever asks for the API key — never your portal
              username or password.
              {(provider.doc_urls || []).length > 0 && (
                <div style={{ marginTop: 7, display: "flex", flexWrap: "wrap", gap: 8 }}>
                  {provider.doc_urls.map((u) => (
                    <a key={u} href={u} target="_blank" rel="noreferrer"
                       style={{ color: "var(--blue)", fontSize: 11.5, wordBreak: "break-all" }}>
                      {u.replace(/^https:\/\//, "").replace(/\/$/, "")}
                    </a>
                  ))}
                </div>
              )}
            </div>
          )}
          {credFields.map((f) => (
            <div key={f.key}>
              <label className="form-label">{f.label}{f.secret ? " (stored encrypted)" : ""}</label>
              <input
                className="field" style={{ width: "100%" }}
                type={f.secret ? "password" : "text"}
                value={credValues[f.key] || ""}
                onChange={(e) => setCredValues((v) => ({ ...v, [f.key]: e.target.value }))}
                placeholder={f.placeholder}
              />
            </div>
          ))}
          <p style={{ color: "var(--muted-2)", fontSize: 12, lineHeight: 1.6 }}>
            Credentials are validated against the provider API before the
            connection goes live, then encrypted into the vault. Only a masked
            preview (last four characters) is ever displayed again.
          </p>
        </>
      )}
      {step === 3 && provider && (
        <div style={{ color: "var(--muted)", fontSize: 13.5, lineHeight: 1.7 }}>
          <p style={{ marginTop: 0 }}>
            <b style={{ color: "var(--text)" }}>{provider.name}</b> will be
            connected for seller account <b style={{ color: "var(--text)" }}>{sellerName}</b>.
          </p>
          <p style={{ margin: "10px 0 4px" }}><b style={{ color: "var(--text)" }}>Synchronization modules</b></p>
          <div style={{ display: "grid", gap: 7, margin: "4px 0 12px" }}>
            {offeredModules.map((m) => (
              <label key={m.key} style={{ display: "flex", alignItems: "center", gap: 9, fontSize: 12.5, cursor: "pointer" }}>
                <input type="checkbox" checked={modules.includes(m.key)}
                       onChange={() => toggleModule(m.key)} />
                {m.label}
              </label>
            ))}
          </div>
          <label style={{ display: "flex", alignItems: "center", gap: 9, fontSize: 12.5, cursor: "pointer", marginBottom: 12 }}>
            <input type="checkbox" checked={stockPush} onChange={(e) => setStockPush(e.target.checked)} />
            Push our available-to-sell stock to {provider.name}
            {!invCap && " (controlled opt-in — off by default)"}
          </label>
          <ul style={{ paddingLeft: 20, margin: "8px 0" }}>
            <li>Initial order import: last 30 days, then every {provider.intervals?.orders || 15} minutes</li>
            <li>{invCap
              ? `Inventory push: available-to-sell every ${provider.intervals?.inventory_push || 5} minutes (stock push ${stockPush ? "on" : "off"})`
              : "Inventory: read-only import of the marketplace's stock counts — nothing is pushed until you enable stock push"}</li>
            <li>Listings sync: every {provider.intervals?.products || 60} minutes</li>
            <li>{provider.webhooks ? `Webhooks enabled (${(provider.webhook_events || []).join(", ")})` : "Webhooks: not offered by this platform — controlled polling only"}</li>
            <li>Settlement imports: {provider.supports_settlements ? "supported" : "not exposed by this platform"}</li>
          </ul>
          <p style={{ marginBottom: 0 }}>
            On confirmation the engine validates the credentials against the
            provider immediately; a failed validation still stores the
            connection (action required) with the provider's error.
          </p>
        </div>
      )}
    </Modal>
  );
}
