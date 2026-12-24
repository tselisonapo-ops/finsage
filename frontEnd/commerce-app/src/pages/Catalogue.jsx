/** Catalogue.jsx — Master products, SKUs and channel listing mappings. */

import { useState } from "react";
import { PlusCircle, Upload, Tag as TagIcon } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import {
  PageHead, Card, Stat, Table, Tag, SearchInput, Drawer, Modal, toast, useAsync, StatsSkeleton, Select, Toggle,
} from "../components/ui.jsx";
import { money, num, initials, fmtDate } from "../utils/format.js";

export function Catalogue() {
  const { company } = useCommerce();
  const currency = company?.currency || "ZAR";

  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [selected, setSelected] = useState(null);
  const [createOpen, setCreateOpen] = useState(false);

  const { loading, data } = useAsync(() => commerceApi.products({ q }), [q]);
  const listings = useAsync(() => commerceApi.productListings(), []);

  // Real catalogue stats — derived from the listing map and the SKU list.
  const allListings = listings.data?.listings || [];
  const activeListings = allListings.filter((l) => l.listing_status === "Active").length;
  const listingChannels = new Set(allListings.map((l) => l.channel)).size;
  const attention = allListings.filter((l) => l.listing_status === "Needs attention").length;
  const listedSkus = new Set(allListings.map((l) => l.master_sku));
  const unlisted = (data?.products || []).filter((p) => !listedSkus.has(p.sku)).length;

  const rows = (data?.products || []).filter((p) =>
    category ? p.category === category : true
  );

  const selectedListings = (listings.data?.listings || []).filter(
    (l) => l.master_sku === selected?.sku
  );

  return (
    <>
      <PageHead
        kicker="Product information management"
        title="Products & Catalogue"
        desc="Your master product catalogue with one central FinSage SKU mapped to every marketplace listing."
        actions={
          <>
            <button className="btn" onClick={() => toast("Product import wizard opened", "info")}>
              <Upload size={15} /> Import products
            </button>
            <button className="btn primary" onClick={() => setCreateOpen(true)}>
              <PlusCircle size={15} /> Add product
            </button>
          </>
        }
      />

      {loading ? (
        <StatsSkeleton count={4} />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Master products" value={data?.total || rows.length} icon={<TagIcon size={15} />} sub="central FinSage SKUs" format={(v) => num(v)} />
          <Stat index={1} label="Published listings" value={activeListings} tone="green" sub={`${listingChannels} channels`} format={(v) => num(v)} />
          <Stat index={2} label="Needs attention" value={attention} tone="amber" sub="unmapped or problem listings" format={(v) => num(v)} />
          <Stat index={3} label="Not yet listed" value={unlisted} tone={unlisted ? "amber" : "green"} sub="SKUs without channel listings" format={(v) => num(v)} />
        </div>
      )}

      <Card className="rise" style={{ "--i": 2 }}>
        <div className="filters">
          <SearchInput value={q} onChange={setQ} placeholder="Search products, SKUs…" width={280} />
          <select className="field" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">All categories</option>
            {Array.from(new Set((data?.products || []).map((p) => p.category))).map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
          <span style={{ marginLeft: "auto", color: "var(--muted-2)", fontSize: 12 }}>
            {num(rows.length)} products
          </span>
        </div>

        <Table
          keyField="id"
          empty="No products found"
          columns={[
            {
              key: "name", label: "Product",
              render: (p) => (
                <div style={{ display: "flex", alignItems: "center", gap: 11 }}>
                  <div className="channel-logo" style={{ width: 38, height: 38, fontSize: 13 }}>
                    {initials(p.name)}
                  </div>
                  <div>
                    <div className="cell-main">{p.name}</div>
                    <div className="cell-sub">{p.sku} · {p.category}</div>
                  </div>
                </div>
              ),
            },
            { key: "listings", label: "Channel listings", num: true, render: (p) => `${p.listings} active` },
            { key: "price", label: "Price", num: true, render: (p) => money(p.price, currency) },
            { key: "cost", label: "Cost", num: true, render: (p) => money(p.cost, currency) },
            { key: "status", label: "Status", render: (p) => <Tag>{p.status}</Tag> },
            {
              key: "actions", label: "",
              render: (p) => (
                <button className="btn sm" onClick={(e) => { e.stopPropagation(); setSelected(p); }}>
                  Edit
                </button>
              ),
            },
          ]}
          rows={rows}
          onRowClick={(p) => setSelected(p)}
        />
      </Card>

      {/* ── Pricing rules (Phase 5) ─────────────────────────── */}
      <PricingRulesCard currency={currency} />

      {/* ── Product / listing drawer ────────────────────────── */}
      <Drawer
        open={Boolean(selected)}
        onClose={() => setSelected(null)}
        title={selected?.name || ""}
        sub={selected ? `${selected.sku} · central FinSage SKU` : ""}
        footer={
          <>
            <button className="btn" onClick={() => setSelected(null)}>Close</button>
            <button className="btn primary" onClick={() => { toast("Product saved", "ok"); setSelected(null); }}>
              Save product
            </button>
          </>
        }
      >
        {selected && (
          <>
            <div className="grid cols-2" style={{ gap: 12 }}>
              <div className="card" style={{ padding: 14 }}>
                <div className="stat-top">Selling price</div>
                <div style={{ fontSize: 20, fontWeight: 800, marginTop: 6 }}>{money(selected.price, currency)}</div>
              </div>
              <div className="card" style={{ padding: 14 }}>
                <div className="stat-top">Unit cost</div>
                <div style={{ fontSize: 20, fontWeight: 800, marginTop: 6 }}>{money(selected.cost, currency)}</div>
              </div>
            </div>

            <h4 style={{ margin: "18px 0 10px", fontSize: 13 }}>Channel listings</h4>
            {selectedListings.length === 0 ? (
              <div className="empty" style={{ padding: 22 }}>
                <b>No listings mapped</b>
                <span style={{ fontSize: 12 }}>
                  Publish this product to a channel from Sales Channels.
                </span>
              </div>
            ) : (
              <Table
                keyField="id"
                columns={[
                  { key: "channel", label: "Channel", render: (l) => <span className="cell-main">{l.channel}</span> },
                  { key: "external_id", label: "External ID", render: (l) => <span style={{ fontFamily: "ui-monospace, monospace", fontSize: 11.5 }}>{l.external_id}</span> },
                  { key: "price", label: "Price", num: true, render: (l) => money(l.price, currency) },
                  { key: "listing_status", label: "Status", render: (l) => <Tag>{l.listing_status}</Tag> },
                ]}
                rows={selectedListings}
              />
            )}

            <div className="card" style={{ padding: 14, marginTop: 16 }}>
              <div className="stat-top" style={{ marginBottom: 8 }}>Inventory linkage</div>
              <div style={{ fontSize: 12.5, color: "var(--muted)", lineHeight: 1.6 }}>
                Stock levels for this SKU are read live from your existing FinSage
                inventory ({selected.sku}). Reservations created by marketplace
                orders are tracked in the Commerce reservation ledger.
              </div>
            </div>
          </>
        )}
      </Drawer>

      {/* ── Create product modal ────────────────────────────── */}
      <CreateProductModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={() => toast("Product created — linked to FinSage inventory", "ok")}
      />
    </>
  );
}

function CreateProductModal({ open, onClose, onCreated }) {
  const [name, setName] = useState("");
  const [sku, setSku] = useState("");
  const [price, setPrice] = useState("");
  const [cost, setCost] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    try {
      await commerceApi.createProduct({
        name, sku,
        sales_price: Number(price || 0),
        purchase_cost: Number(cost || 0),
      });
      onCreated();
      onClose();
    } catch (err) {
      if (err.status === 404) toast("Backend not deployed yet — product not saved", "warn");
      else toast(err.message || "Could not create product", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Add product"
      sub="Creates the master record; channel listings can be published afterwards."
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || !name || !sku} onClick={submit}>
            {busy ? "Creating…" : "Create product"}
          </button>
        </>
      }
    >
      <form onSubmit={submit}>
        <label className="form-label">Product name</label>
        <input className="field" style={{ width: "100%" }} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Wireless Headphones" />
        <label className="form-label">Master SKU</label>
        <input className="field" style={{ width: "100%" }} value={sku} onChange={(e) => setSku(e.target.value)} placeholder="e.g. SKU-WH-001" />
        <div className="grid cols-2" style={{ marginTop: 0 }}>
          <div>
            <label className="form-label">Selling price</label>
            <input className="field" style={{ width: "100%" }} value={price} onChange={(e) => setPrice(e.target.value)} placeholder="0.00" inputMode="decimal" />
          </div>
          <div>
            <label className="form-label">Unit cost</label>
            <input className="field" style={{ width: "100%" }} value={cost} onChange={(e) => setCost(e.target.value)} placeholder="0.00" inputMode="decimal" />
          </div>
        </div>
      </form>
    </Modal>
  );
}

/** Phase 5 — pricing rules overlay + effective-price preview.
 *
 * Rules overlay the base item price per channel / product / store-wide;
 * the preview shows the price each listing actually sells at.
 */
function PricingRulesCard({ currency }) {
  const [rulesOpen, setRulesOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [busy, setBusy] = useState(false);
  const rules = useAsync(() => commerceApi.priceRules(), []);
  const preview = useAsync(() => commerceApi.pricingPreview(), []);

  async function toggleRule(rule) {
    setBusy(true);
    try {
      await commerceApi.updatePriceRule(rule.id, { is_active: !rule.is_active });
      toast(`Rule ${rule.label} ${rule.is_active ? "paused" : "activated"}`, "ok");
      rules.reload();
      preview.reload();
    } catch (err) {
      toast(err.message || "Could not update rule", "error");
    } finally {
      setBusy(false);
    }
  }

  async function confirmDelete() {
    setBusy(true);
    try {
      await commerceApi.deletePriceRule(deleteTarget.id);
      toast(`Rule ${deleteTarget.label} deleted`, "ok");
      setDeleteTarget(null);
      rules.reload();
      preview.reload();
    } catch (err) {
      toast(err.message || "Could not delete rule", "error");
    } finally {
      setBusy(false);
    }
  }

  const previewRows = (preview.data?.rows || []).filter((r) => r.price_source !== "base");

  return (
    <>
      <Card
        title="Pricing rules"
        sub="Channel, product and store-wide price overlays"
        className="rise"
        style={{ "--i": 5, marginTop: 16 }}
        action={
          <button className="btn primary" onClick={() => setRulesOpen(true)}>
            <PlusCircle size={13} /> New rule
          </button>
        }
      >
        <Table
          keyField="id"
          empty="No pricing rules — the base catalogue price applies everywhere"
          columns={[
            { key: "label", label: "Rule", render: (r) => <span className="cell-main">{r.label}</span> },
            { key: "name", label: "Name" },
            { key: "scope", label: "Scope", render: (r) => (
              <span>
                <Tag variant={r.scope === "global" ? "info" : r.scope === "channel" ? "pending" : "neutral"}>{r.scope}</Tag>
                {r.channel ? <span style={{ marginLeft: 6, fontSize: 12, color: "var(--muted-2)" }}>{r.channel}</span> : null}
                {r.sku ? <span style={{ marginLeft: 6, fontSize: 12, color: "var(--muted-2)" }}>{r.sku}</span> : null}
              </span>
            ) },
            { key: "rule_type", label: "Type", render: (r) => String(r.rule_type).replace("_", " ") },
            { key: "price", label: "Price", num: true, render: (r) => money(r.price, currency) },
            { key: "compare_at", label: "Was", num: true, render: (r) => r.compare_at ? money(r.compare_at, currency) : "—" },
            { key: "window", label: "Window", render: (r) => (r.starts_at || r.ends_at)
              ? `${r.starts_at ? fmtDate(r.starts_at) : "…"} → ${r.ends_at ? fmtDate(r.ends_at) : "…"}`
              : "Always" },
            { key: "is_active", label: "Active", render: (r) => (
              <Toggle checked={Boolean(r.is_active)} onChange={() => toggleRule(r)} label="Toggle rule" />
            ) },
            { key: "actions", label: "", render: (r) => (
              <button className="btn sm danger" onClick={() => setDeleteTarget(r)}>Delete</button>
            ) },
          ]}
          rows={rules.data?.rules || []}
        />
      </Card>

      {previewRows.length > 0 && (
        <Card
          title="Effective price preview"
          sub="Where a rule wins, the listing sells below the base price"
          className="rise"
          style={{ "--i": 6, marginTop: 16 }}
        >
          <Table
            keyField="sku"
            empty="No rule-driven prices"
            columns={[
              { key: "sku", label: "SKU", render: (r) => <span className="cell-main">{r.sku}</span> },
              { key: "product", label: "Product" },
              { key: "channel", label: "Listing", render: (r) => r.channel || "—" },
              { key: "base_price", label: "Base", num: true, render: (r) => money(r.base_price, currency) },
              { key: "effective_price", label: "Effective", num: true, render: (r) => (
                <b style={{ color: "var(--accent, #4cc2ff)" }}>{money(r.effective_price, currency)}</b>
              ) },
              { key: "price_source", label: "Driven by", render: (r) => <Tag variant="pending">{r.price_source}</Tag> },
            ]}
            rows={previewRows}
          />
        </Card>
      )}

      <CreateRuleModal
        open={rulesOpen}
        currency={currency}
        onClose={() => setRulesOpen(false)}
        onCreated={() => { setRulesOpen(false); rules.reload(); preview.reload(); }}
      />

      <Modal
        open={Boolean(deleteTarget)}
        onClose={() => setDeleteTarget(null)}
        title="Delete pricing rule"
        sub={deleteTarget ? `${deleteTarget.label} — ${deleteTarget.name}` : ""}
        footer={
          <>
            <button className="btn" onClick={() => setDeleteTarget(null)}>Keep rule</button>
            <button className="btn danger" disabled={busy} onClick={confirmDelete}>Delete rule</button>
          </>
        }
      >
        <p style={{ fontSize: 13, lineHeight: 1.6 }}>
          Listings currently priced by this rule fall back to the base catalogue
          price immediately.
        </p>
      </Modal>
    </>
  );
}

function CreateRuleModal({ open, currency, onClose, onCreated }) {
  const channels = useAsync(() => commerceApi.channels(), []);
  const [name, setName] = useState("");
  const [scope, setScope] = useState("product");
  const [ruleType, setRuleType] = useState("sale");
  const [channelId, setChannelId] = useState("");
  const [sku, setSku] = useState("");
  const [price, setPrice] = useState("");
  const [compareAt, setCompareAt] = useState("");
  const [busy, setBusy] = useState(false);

  const channelOptions = (channels.data?.channels || []).map((c) => ({
    value: String(c.id),
    label: `${c.provider || c.name || c.seller_name || "channel"}`,
  }));

  async function submit() {
    setBusy(true);
    try {
      await commerceApi.createPriceRule({
        name,
        scope,
        rule_type: ruleType,
        price: Number(price || 0),
        compare_at: compareAt ? Number(compareAt) : null,
        channel_id: scope === "channel" ? Number(channelId) : null,
        sku: scope === "product" ? sku : "",
      });
      toast("Pricing rule created", "ok");
      setName(""); setPrice(""); setCompareAt(""); setSku("");
      onCreated();
    } catch (err) {
      toast(err.message || "Could not create rule", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="New pricing rule"
      sub="The lowest active rule wins; everything else keeps the base price"
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || !name || !price} onClick={submit}>
            Create rule
          </button>
        </>
      }
    >
      <label className="form-label">Rule name</label>
      <input className="field" style={{ width: "100%" }} value={name}
        onChange={(e) => setName(e.target.value)} placeholder="e.g. Winter sale" />

      <div className="grid cols-2" style={{ marginTop: 4 }}>
        <div>
          <label className="form-label">Scope</label>
          <Select value={scope} onChange={setScope}
            options={["global", "channel", "product"].map((s) => ({ value: s, label: s }))} width="100%" />
        </div>
        <div>
          <label className="form-label">Type</label>
          <Select value={ruleType} onChange={setRuleType}
            options={["sale", "channel_price", "markdown"].map((t) => ({ value: t, label: t.replace("_", " ") }))} width="100%" />
        </div>
      </div>

      {scope === "channel" && (
        <>
          <label className="form-label">Channel</label>
          {channelOptions.length ? (
            <select className="field" style={{ width: "100%" }} value={channelId}
              onChange={(e) => setChannelId(e.target.value)}>
              <option value="">Select a channel…</option>
              {channelOptions.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
            </select>
          ) : (
            <p style={{ fontSize: 12, color: "var(--muted-2)" }}>No channels connected yet.</p>
          )}
        </>
      )}
      {scope === "product" && (
        <>
          <label className="form-label">Master SKU</label>
          <input className="field" style={{ width: "100%" }} value={sku}
            onChange={(e) => setSku(e.target.value)} placeholder="e.g. SKU-BS-045" />
        </>
      )}

      <div className="grid cols-2">
        <div>
          <label className="form-label">Rule price ({currency})</label>
          <input className="field" style={{ width: "100%" }} value={price} inputMode="decimal"
            onChange={(e) => setPrice(e.target.value)} placeholder="0.00" />
        </div>
        <div>
          <label className="form-label">Compare-at price (optional)</label>
          <input className="field" style={{ width: "100%" }} value={compareAt} inputMode="decimal"
            onChange={(e) => setCompareAt(e.target.value)} placeholder="0.00" />
        </div>
      </div>
    </Modal>
  );
}
