/** Pricing.jsx — Competitive repricing + channel price rules.
 *
 * The repricing engine watches competitor offers on the SAME platform
 * for the SAME product: when a competitor drops their price, the rules
 * below decide how far we follow — never below the cost floor
 * (purchase_cost × (1 + min margin %)) and never moving more than the
 * max-change guard per scan. Auto-apply rules push the new price to the
 * marketplace through the connector; others only propose.
 */

import { useMemo, useState } from "react";
import {
  Radar, Plus, RefreshCw, ShieldAlert, Tags, History, Scale, TrendingDown,
} from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import {
  PageHead, Card, Stat, Table, Tag, Modal, Drawer, toast, useAsync,
  StatsSkeleton, SearchInput, Select, Toggle,
} from "../components/ui.jsx";
import { money, moneyShort, num, fmtDateTime } from "../utils/format.js";

const EVENT_TONES = {
  applied: "ok", applied_floor: "info", proposed: "pending",
  blocked_floor: "bad", blocked_max_change: "bad", failed: "bad",
  no_change: "neutral",
};

const ACTION_LABELS = {
  applied: "Applied",
  applied_floor: "Applied (cost floor)",
  proposed: "Proposed",
  blocked_floor: "Blocked — cost floor",
  blocked_max_change: "Blocked — max change",
  failed: "Channel push failed",
  no_change: "No change",
};

export function Pricing() {
  const { company } = useCommerce();
  const currency = company?.currency || "ZAR";
  const [tab, setTab] = useState("watch");      // watch | rules | log
  const [q, setQ] = useState("");
  const [scanBusy, setScanBusy] = useState(false);
  const [ruleOpen, setRuleOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const dash = useAsync(() => commerceApi.repricingDashboard(), []);
  const watch = useAsync(() => commerceApi.competitorWatch(q), [q]);
  const rules = useAsync(() => commerceApi.repriceRules(), []);
  const events = useAsync(() => commerceApi.repriceEvents(), []);
  const channels = useAsync(() => commerceApi.connections(), []);

  const kpis = dash.data?.kpis || {};
  const ruleRows = rules.data?.rules || [];
  const connected = (channels.data?.connections || [])
    .filter((c) => c.status === "connected");

  async function runScan() {
    setScanBusy(true);
    try {
      const r = await commerceApi.runRepricingScan();
      if (r.ok) {
        const bits = [
          r.applied ? `${r.applied} price${r.applied > 1 ? "s" : ""} applied` : null,
          r.proposed ? `${r.proposed} proposed` : null,
          r.failed ? `${r.failed} failed` : null,
          r.no_change ? `${r.no_change} already at target` : null,
        ].filter(Boolean);
        toast(`Scan complete — ${bits.join(", ") || "nothing to change"}`,
              r.failed ? "warn" : "ok");
        dash.reload(); watch.reload(); events.reload();
      } else {
        toast(r.error || "Scan failed", "error");
      }
    } catch (err) {
      toast(err.message || "Scan failed", "error");
    } finally {
      setScanBusy(false);
    }
  }

  return (
    <>
      <PageHead
        kicker="Channel management"
        title="Pricing"
        desc="Competitive repricing — follow the market on every platform, protected by your cost floors."
        actions={
          <>
            <button className="btn" onClick={runScan} disabled={scanBusy}>
              <RefreshCw size={14} className={scanBusy ? "spin" : ""} />
              {scanBusy ? "Scanning…" : "Run repricing scan"}
            </button>
            <button className="btn primary" onClick={() => setRuleOpen(true)}>
              <Plus size={14} /> New repricing rule
            </button>
          </>
        }
      />

      {dash.loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Active rules" value={kpis.active_rules || 0}
                icon={<Scale size={15} />} sub="watching the market" format={(v) => num(v)} />
          <Stat index={1} label="Competitor offers tracked" value={kpis.tracked_competitors || 0}
                icon={<Radar size={15} />} tone="info"
                sub={`${kpis.competitors_cheaper || 0} currently cheaper than us`}
                format={(v) => num(v)} />
          <Stat index={2} label="Prices auto-applied" value={kpis.applied || 0}
                icon={<TrendingDown size={15} />} tone="green"
                sub={`${kpis.proposed || 0} awaiting approval`}
                format={(v) => num(v)} />
          <Stat index={3} label="Blocked by cost floor" value={kpis.blocked_floor || 0}
                icon={<ShieldAlert size={15} />} tone="amber"
                sub="costs always win" format={(v) => num(v)} />
        </div>
      )}

      <div className="tabs" style={{ marginBottom: 14 }}>
        {[
          ["watch", "Competitor watch"],
          ["rules", `Repricing rules (${ruleRows.length})`],
          ["log", "Decision log"],
        ].map(([k, label]) => (
          <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>
            {label}
          </button>
        ))}
      </div>

      {tab === "watch" && (
        <Card
          title="Competitor watch"
          sub="Our listing price vs the lowest competing offer on the same platform"
          className="rise"
          style={{ "--i": 2 }}
          action={<SearchInput value={q} onChange={setQ} placeholder="Search SKU or product…" />}
        >
          <Table
            keyField="key"
            empty="No listings tracked yet — connect a channel and sync to start the competitor feed"
            columns={[
              { key: "product", label: "Product", render: (r) => (
                <div>
                  <div className="cell-main">{r.product || r.sku}</div>
                  <div className="cell-sub">{r.sku} · cost {money(r.cost, currency)}</div>
                </div>
              ) },
              { key: "channel", label: "Platform" },
              { key: "our_price", label: "Our price", num: true,
                render: (r) => <b>{money(r.our_price, currency)}</b> },
              { key: "best", label: "Best competitor", num: true, render: (r) => (
                r.best_competitor ? (
                  <div>
                    <div>{money(r.best_competitor, currency)}</div>
                    <div className="cell-sub">{r.best_competitor_name}</div>
                  </div>
                ) : <span className="muted">—</span>
              ) },
              { key: "delta", label: "Gap", num: true, render: (r) => (
                r.delta == null ? <span className="muted">—</span> : (
                  <span style={{ color: r.delta < 0 ? "#35d49a" : r.delta > 0.01 ? "#ff7185" : "inherit" }}>
                    {r.delta > 0 ? "+" : ""}{money(r.delta, currency)}
                  </span>
                )
              ) },
              { key: "position", label: "Position", render: (r) => (
                <Tag variant={r.position === "we_are_cheaper" ? "ok"
                    : r.position === "match" ? "info"
                    : r.position === "we_are_dearer" ? "bad" : "neutral"}>
                  {r.position.replace(/_/g, " ")}
                </Tag>
              ) },
              { key: "margin_at_match", label: "Margin if matched", num: true, render: (r) => (
                r.margin_at_match == null ? <span className="muted">—</span> : (
                  <span style={{ color: r.margin_at_match <= 0 ? "#ff7185" : r.margin_at_match < 10 ? "#f6bd60" : "#35d49a" }}>
                    {r.margin_at_match.toFixed(1)}%
                  </span>
                )
              ) },
              { key: "tracked", label: "Tracked", num: true,
                render: (r) => num(r.tracked_competitors) },
            ]}
            rows={(watch.data?.rows || []).map((r) => ({ ...r, key: `${r.listing_id}` }))}
          />
        </Card>
      )}

      {tab === "rules" && (
        <Card title="Repricing rules" sub="How far the engine may follow a competitor — and the floors it may never cross"
              className="rise" style={{ "--i": 2 }}>
          <Table
            keyField="id"
            empty="No repricing rules yet"
            columns={[
              { key: "name", label: "Rule", render: (r) => (
                <div>
                  <div className="cell-main">{r.name}</div>
                  <div className="cell-sub">{r.label}</div>
                </div>
              ) },
              { key: "scope", label: "Scope", render: (r) => (
                <div>
                  <Tag variant={r.scope === "global" ? "info" : r.scope === "channel" ? "pending" : "ok"}>
                    {r.scope}
                  </Tag>
                  <div className="cell-sub" style={{ marginTop: 4 }}>
                    {r.channel || r.sku || "all channels"}
                  </div>
                </div>
              ) },
              { key: "strategy", label: "Strategy", render: (r) => (
                <div className="cell-main">
                  {r.strategy === "match" ? "Match competitor"
                    : r.strategy === "undercut_pct" ? `Undercut ${r.undercut_value}%`
                    : `Undercut ${money(r.undercut_value, currency)}`}
                </div>
              ) },
              { key: "floor", label: "Cost floor", num: true, render: (r) => (
                <div>
                  <div>{r.min_margin_pct}% over cost</div>
                  {r.min_price ? <div className="cell-sub">min {money(r.min_price, currency)}</div> : null}
                </div>
              ) },
              { key: "max_change_pct", label: "Max / scan", num: true,
                render: (r) => `±${r.max_change_pct}%` },
              { key: "auto", label: "Mode", render: (r) => (
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <Toggle checked={!!r.auto_apply} label="Auto-apply"
                          onChange={(v) => commerceApi.updateRepriceRule(r.id, { auto_apply: v })
                            .then(() => { rules.reload(); toast(v ? "Rule set to auto-apply" : "Rule set to propose-only", "ok"); })
                            .catch((e) => toast(e.message, "error"))} />
                  <span className="cell-sub">{r.auto_apply ? "auto-apply" : "propose"}</span>
                </div>
              ) },
              { key: "active", label: "Active", render: (r) => (
                <Toggle checked={!!r.is_active} label="Active"
                        onChange={(v) => commerceApi.updateRepriceRule(r.id, { is_active: v })
                          .then(() => { rules.reload(); toast(v ? "Rule activated" : "Rule paused", "ok"); })
                          .catch((e) => toast(e.message, "error"))} />
              ) },
              { key: "actions", label: "", render: (r) => (
                <button className="icon-btn" title="Delete rule"
                        onClick={() => commerceApi.deleteRepriceRule(r.id)
                          .then(() => { rules.reload(); dash.reload(); toast(`${r.label} deleted`, "ok"); })
                          .catch((e) => toast(e.message, "error"))}>
                  <i className="tag bad" style={{ fontStyle: "normal" }}>✕</i>
                </button>
              ) },
            ]}
            rows={ruleRows}
          />
        </Card>
      )}

      {tab === "log" && (
        <Card title="Repricing decision log" sub="Every evaluation: what the market did, what we did, and why"
              className="rise" style={{ "--i": 2 }}>
          <Table
            keyField="id"
            empty="No repricing decisions yet — run a scan"
            columns={[
              { key: "created_at", label: "When", render: (r) => (
                <div>
                  <div className="cell-main">{fmtDateTime(r.created_at)}</div>
                  <div className="cell-sub">{r.channel}</div>
                </div>
              ) },
              { key: "product_name", label: "Product", render: (r) => (
                <div>
                  <div className="cell-main">{r.product_name || r.sku}</div>
                  <div className="cell-sub">{r.rule_name || "manual"}</div>
                </div>
              ) },
              { key: "competitor", label: "Trigger", render: (r) => (
                <div>
                  <div className="cell-main">{r.competitor_name}</div>
                  <div className="cell-sub">their price {money(r.competitor_price, currency)}</div>
                </div>
              ) },
              { key: "old_price", label: "Was", num: true,
                render: (r) => money(r.old_price, currency) },
              { key: "applied_price", label: "Now", num: true, render: (r) => (
                r.applied_price ? <b>{money(r.applied_price, currency)}</b>
                  : r.proposed_price ? <span>{money(r.proposed_price, currency)} <span className="cell-sub">(proposed)</span></span>
                  : <span className="muted">—</span>
              ) },
              { key: "action", label: "Action", render: (r) => (
                <Tag variant={EVENT_TONES[r.action] || "info"}>{ACTION_LABELS[r.action] || r.action}</Tag>
              ) },
              { key: "reason", label: "Reason", render: (r) => (
                <span className="cell-sub" style={{ maxWidth: 320, display: "inline-block" }}>{r.reason}</span>
              ) },
            ]}
            rows={events.data?.events || []}
          />
        </Card>
      )}

      <NewRuleModal
        open={ruleOpen}
        onClose={() => setRuleOpen(false)}
        channels={connected}
        currency={currency}
        busy={busy}
        setBusy={setBusy}
        onDone={() => { rules.reload(); dash.reload(); setRuleOpen(false); }}
      />
    </>
  );
}

function NewRuleModal({ open, onClose, channels, currency, busy, setBusy, onDone }) {
  const [form, setForm] = useState({
    name: "", scope: "channel", channel_id: "", sku: "",
    strategy: "match", undercut_value: "",
    min_margin_pct: 15, min_price: "", max_change_pct: 20,
    follow_rises: false, auto_apply: true,
  });
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }));

  async function save() {
    setBusy(true);
    try {
      await commerceApi.createRepriceRule({
        ...form,
        channel_id: form.channel_id ? Number(form.channel_id) : null,
        undercut_value: form.undercut_value === "" ? 0 : Number(form.undercut_value),
        min_margin_pct: Number(form.min_margin_pct),
        min_price: form.min_price === "" ? null : Number(form.min_price),
        max_change_pct: Number(form.max_change_pct),
      });
      toast("Repricing rule created", "ok");
      onDone();
      setForm((f) => ({ ...f, name: "", sku: "" }));
    } catch (err) {
      toast(err.message || "Could not create rule", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open} onClose={onClose}
      title="New repricing rule"
      sub="Match the market — with a hard cost floor"
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" onClick={save} disabled={busy}>
            {busy ? "Saving…" : "Create rule"}
          </button>
        </>
      }
    >
      <div style={{ display: "grid", gap: 12 }}>
        <label className="form-label">Rule name
          <input className="field" value={form.name} placeholder="e.g. Takealot — match the buy-box"
                 onChange={(e) => set("name", e.target.value)} />
        </label>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
          <label className="form-label">Scope
            <Select value={form.scope} onChange={(v) => set("scope", v)} width="100%"
                    options={[
                      { value: "channel", label: "One channel" },
                      { value: "product", label: "One product (SKU)" },
                      { value: "global", label: "All channels" },
                    ]} />
          </label>
          {form.scope === "channel" && (
            <label className="form-label">Channel
              <Select value={form.channel_id} onChange={(v) => set("channel_id", v)} width="100%"
                      options={[{ value: "", label: "Choose a channel…" },
                        ...channels.map((c) => ({ value: String(c.id), label: c.seller_name || c.provider }))]} />
            </label>
          )}
          {form.scope === "product" && (
            <label className="form-label">SKU
              <input className="field" value={form.sku} placeholder="e.g. SKU-BL-210"
                     onChange={(e) => set("sku", e.target.value)} />
            </label>
          )}
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
          <label className="form-label">Strategy
            <Select value={form.strategy} onChange={(v) => set("strategy", v)} width="100%"
                    options={[
                      { value: "match", label: "Match the competitor price" },
                      { value: "undercut_pct", label: "Undercut by %" },
                      { value: "undercut_amount", label: "Undercut by amount" },
                    ]} />
          </label>
          {form.strategy !== "match" && (
            <label className="form-label">{form.strategy === "undercut_pct" ? "Undercut %" : `Undercut (${currency})`}
              <input className="field" type="number" value={form.undercut_value}
                     onChange={(e) => set("undercut_value", e.target.value)} />
            </label>
          )}
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12 }}>
          <label className="form-label">Min margin over cost %
            <input className="field" type="number" value={form.min_margin_pct}
                   onChange={(e) => set("min_margin_pct", e.target.value)} />
          </label>
          <label className="form-label">Absolute floor
            <input className="field" type="number" value={form.min_price} placeholder="optional"
                   onChange={(e) => set("min_price", e.target.value)} />
          </label>
          <label className="form-label">Max change per scan %
            <input className="field" type="number" value={form.max_change_pct}
                   onChange={(e) => set("max_change_pct", e.target.value)} />
          </label>
        </div>
        <div style={{ display: "flex", gap: 22, alignItems: "center", flexWrap: "wrap" }}>
          <label style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 12.5, color: "var(--muted)" }}>
            <Toggle checked={form.auto_apply} onChange={(v) => set("auto_apply", v)} label="Auto-apply" />
            Auto-apply (off = propose only)
          </label>
          <label style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 12.5, color: "var(--muted)" }}>
            <Toggle checked={form.follow_rises} onChange={(v) => set("follow_rises", v)} label="Follow rises" />
            Also follow competitor price increases
          </label>
        </div>
        <p className="cell-sub" style={{ margin: 0, lineHeight: 1.6 }}>
          The engine never reprices below cost × (1 + min margin) — when a competitor
          drops past the floor, the price clamps to the floor and the decision log
          records it. Each scan may move a price at most ±max change %.
        </p>
      </div>
    </Modal>
  );
}
