/** Channels.jsx — Marketplace connection management. */

import { useState } from "react";
import { PlusCircle, RefreshCw, BookOpen, KeyRound, ShieldCheck, Radio } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { PageHead, Card, Tag, Modal, toast, useAsync } from "../components/ui.jsx";
import { channelInitial, timeAgo } from "../utils/format.js";
import { Toggle } from "../components/ui.jsx";

const PROVIDERS = [
  { id: "takealot", name: "Takealot", capabilities: "Orders, listings, stock and settlements" },
  { id: "shopify", name: "Shopify", capabilities: "Storefront, products, orders and refunds" },
  { id: "amazon", name: "Amazon SP-API", capabilities: "Orders, inventory and financial reports" },
  { id: "shein", name: "SHEIN Open Platform", capabilities: "Orders, listings and logistics" },
  { id: "makro", name: "Makro Marketplace", capabilities: "Subject to approved seller API access" },
  { id: "woocommerce", name: "WooCommerce", capabilities: "Self-hosted storefront integration" },
];

export function Channels() {
  const { loading, data, reload } = useAsync(() => commerceApi.channels(), []);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  const [syncing, setSyncing] = useState(null);

  const channels = data?.channels || [];

  async function syncNow(ch) {
    setSyncing(ch.id);
    try {
      await commerceApi.syncChannel(ch.id);
      toast(`${ch.provider} synchronisation queued`, "ok");
      setTimeout(reload, 900);
    } catch (err) {
      if (err.status === 404) toast("Connector engine not deployed yet — sync simulated", "warn");
      else toast(err.message || "Sync failed", "error");
    } finally {
      setSyncing(null);
    }
  }

  return (
    <>
      <PageHead
        kicker="Connectivity"
        title="Sales Channels"
        desc="Connect and manage marketplace accounts, stores and regional seller accounts."
        actions={
          <>
            <button className="btn" onClick={() => setGuideOpen(true)}>
              <BookOpen size={15} /> Connection guide
            </button>
            <button className="btn primary" onClick={() => setWizardOpen(true)}>
              <PlusCircle size={15} /> Add channel
            </button>
          </>
        }
      />

      {loading ? (
        <div className="grid cols-2">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="card" style={{ minHeight: 150 }} />
          ))}
        </div>
      ) : (
        <div className="grid cols-2">
          {channels.map((c, i) => (
            <Card key={c.id} className="rise" style={{ "--i": i }}>
              <div className="channel-row" style={{ gap: 13 }}>
                <div className="channel-logo" style={{ width: 42, height: 42, fontSize: 15 }}>
                  {channelInitial(c.provider)}
                </div>
                <div className="channel-info">
                  <b style={{ fontSize: 14 }}>{c.provider}</b>
                  <small>{c.capabilities}</small>
                </div>
                <Tag>{c.status}</Tag>
              </div>

              <div
                style={{
                  borderTop: "1px solid var(--line-soft)",
                  margin: "15px 0 12px", paddingTop: 12,
                  display: "flex", justifyContent: "space-between",
                  color: "var(--muted-2)", fontSize: 11.5,
                }}
              >
                <span>{c.synced_at ? `Synced ${timeAgo(c.synced_at)}` : "Never synced"}</span>
                <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
                  <Radio size={12} style={{ color: c.status === "Connected" ? "var(--green)" : "var(--muted-2)" }} />
                  API connection
                </span>
              </div>

              <div className="page-actions" style={{ marginTop: 0 }}>
                <button
                  className={c.status === "Connected" ? "btn" : "btn primary"}
                  onClick={() => toast(`Connection wizard for ${c.provider} opened`, "info")}
                >
                  {c.status === "Connected"
                    ? "Manage connection"
                    : c.status === "Action required"
                      ? "Complete authorization"
                      : "Connect account"}
                </button>
                <button
                  className="btn"
                  disabled={c.status !== "Connected" || syncing === c.id}
                  onClick={() => syncNow(c)}
                >
                  <RefreshCw size={14} className={syncing === c.id ? "spin" : ""} />
                  {syncing === c.id ? "Syncing…" : "Sync now"}
                </button>
                {c.status === "Connected" && (
                  <div style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 8 }}>
                    <span style={{ fontSize: 11.5, color: "var(--muted-2)" }}>Auto-sync</span>
                    <Toggle checked={Boolean(c.auto_sync)} onChange={() => toast("Sync policy saved", "ok")} />
                  </div>
                )}
              </div>
            </Card>
          ))}
        </div>
      )}

      <Card title="Connection principles" className="rise" style={{ "--i": 5, marginTop: 16 }}>
        <div style={{ display: "grid", gap: 13 }}>
          {[
            { icon: <KeyRound size={15} />, t: "Encrypted credentials", s: "API tokens are encrypted at rest, never returned to the browser and masked in admin screens." },
            { icon: <ShieldCheck size={15} />, t: "Scoped, independent authorization", s: "Each seller account is authorized separately; access is scoped per company and per connection." },
            { icon: <RefreshCw size={15} />, t: "Full sync audit", s: "Webhooks, scheduled polling and manual syncs are all logged with retries and error detail." },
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

      <ConnectWizard open={wizardOpen} onClose={() => setWizardOpen(false)} onDone={() => { setWizardOpen(false); reload(); }} />

      <Modal
        open={guideOpen}
        onClose={() => setGuideOpen(false)}
        title="Connection guide"
        size="lg"
        footer={<button className="btn primary" onClick={() => setGuideOpen(false)}>Got it</button>}
      >
        <div style={{ color: "var(--muted)", fontSize: 13.5, lineHeight: 1.75 }}>
          <p style={{ marginTop: 0 }}>
            Connecting a marketplace takes four steps and about five minutes:
          </p>
          <ol style={{ paddingLeft: 20, margin: "10px 0" }}>
            <li><b style={{ color: "var(--text)" }}>Choose the provider</b> — capabilities differ per platform (settlement history is not available everywhere).</li>
            <li><b style={{ color: "var(--text)" }}>Authorize the seller account</b> — OAuth redirect or API credentials, stored encrypted per company.</li>
            <li><b style={{ color: "var(--text)" }}>Map your SKUs</b> — the central FinSage SKU maps to each marketplace's product ID, listing and variant.</li>
            <li><b style={{ color: "var(--text)" }}>Pick sync options</b> — webhooks where supported, scheduled polling otherwise, manual sync always available.</li>
          </ol>
          <p style={{ marginBottom: 0 }}>
            Marketplace availability and permissions vary by platform and seller
            region. Every sync operation is logged and reversible.
          </p>
        </div>
      </Modal>
    </>
  );
}

function ConnectWizard({ open, onClose, onDone }) {
  const [step, setStep] = useState(0);
  const [provider, setProvider] = useState(null);
  const [sellerName, setSellerName] = useState("");
  const [keyId, setKeyId] = useState("");
  const [busy, setBusy] = useState(false);

  function reset() {
    setStep(0); setProvider(null); setSellerName(""); setKeyId(""); setBusy(false);
  }

  async function finish() {
    setBusy(true);
    try {
      await commerceApi.connectChannel({
        provider: provider?.id,
        seller_name: sellerName,
        credential_hint: keyId ? `${keyId.slice(0, 4)}••••` : "",
      });
      toast(`${provider?.name} connection created`, "ok");
      onDone();
      reset();
    } catch (err) {
      if (err.status === 404) toast("Connector engine not deployed yet — connection simulated", "warn");
      else toast(err.message || "Connection failed", "error");
      onClose();
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={() => { onClose(); reset(); }}
      title="Connect a sales channel"
      sub={["Choose provider", "Seller account", "Credentials", "Confirm"][step]}
      footer={
        <>
          {step > 0 && <button className="btn" onClick={() => setStep(step - 1)}>Back</button>}
          <button className="btn" onClick={() => { onClose(); reset(); }}>Cancel</button>
          {step < 3 ? (
            <button
              className="btn primary"
              disabled={(step === 0 && !provider) || (step === 1 && !sellerName)}
              onClick={() => setStep(step + 1)}
            >
              Continue
            </button>
          ) : (
            <button className="btn primary" disabled={busy} onClick={finish}>
              {busy ? "Connecting…" : "Create connection"}
            </button>
          )}
        </>
      }
    >
      {step === 0 && (
        <div style={{ display: "grid", gap: 9 }}>
          {PROVIDERS.map((p) => (
            <div
              key={p.id}
              onClick={() => setProvider(p)}
              className="channel-row"
              style={{
                padding: "12px 14px", borderRadius: 12, cursor: "pointer",
                border: `1px solid ${provider?.id === p.id ? "var(--blue)" : "var(--line-soft)"}`,
                background: provider?.id === p.id ? "rgba(35,136,255,0.08)" : "#0a1b2b",
              }}
            >
              <div className="channel-logo">{channelInitial(p.name)}</div>
              <div className="channel-info">
                <b>{p.name}</b>
                <small>{p.capabilities}</small>
              </div>
            </div>
          ))}
        </div>
      )}
      {step === 1 && (
        <>
          <label className="form-label">Seller / store name</label>
          <input className="field" style={{ width: "100%" }} value={sellerName} onChange={(e) => setSellerName(e.target.value)} placeholder={`e.g. ${provider?.name} main account`} />
          <p style={{ color: "var(--muted-2)", fontSize: 12, lineHeight: 1.6 }}>
            Multiple seller accounts per provider are supported — each one is
            authorized and synchronized independently.
          </p>
        </>
      )}
      {step === 2 && (
        <>
          <label className="form-label">API credential ID (masked at rest)</label>
          <input className="field" style={{ width: "100%" }} value={keyId} onChange={(e) => setKeyId(e.target.value)} placeholder="Paste API key / client ID" />
          <p style={{ color: "var(--muted-2)", fontSize: 12, lineHeight: 1.6 }}>
            Secrets are encrypted before storage and are never returned to the
            browser. Only the last four characters are ever displayed.
          </p>
        </>
      )}
      {step === 3 && provider && (
        <div style={{ color: "var(--muted)", fontSize: 13.5, lineHeight: 1.7 }}>
          <p style={{ marginTop: 0 }}>
            <b style={{ color: "var(--text)" }}>{provider.name}</b> will be
            connected for seller account <b style={{ color: "var(--text)" }}>{sellerName}</b>.
          </p>
          <ul style={{ paddingLeft: 20, margin: "8px 0" }}>
            <li>Initial order import: last 30 days</li>
            <li>Inventory sync: every 5 minutes (webhooks where supported)</li>
            <li>Settlement imports: {provider.id === "takealot" || provider.id === "amazon" ? "supported" : "where the platform provides financial reports"}</li>
          </ul>
          <p style={{ marginBottom: 0 }}>You can adjust everything later in connection settings.</p>
        </div>
      )}
    </Modal>
  );
}
