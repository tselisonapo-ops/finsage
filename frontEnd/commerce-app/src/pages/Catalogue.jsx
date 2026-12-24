/** Catalogue.jsx — Master products, SKUs and channel listing mappings. */

import { useState } from "react";
import { PlusCircle, Upload, Tag as TagIcon } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import {
  PageHead, Card, Stat, Table, Tag, SearchInput, Drawer, Modal, toast, useAsync, StatsSkeleton,
} from "../components/ui.jsx";
import { money, num, initials } from "../utils/format.js";

export function Catalogue() {
  const { company } = useCommerce();
  const currency = company?.currency || "ZAR";

  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [selected, setSelected] = useState(null);
  const [createOpen, setCreateOpen] = useState(false);

  const { loading, data } = useAsync(() => commerceApi.products({ q }), [q]);
  const listings = useAsync(() => commerceApi.productListings(), []);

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
          <Stat index={0} label="Master products" value={data?.total || rows.length} icon={<TagIcon size={15} />} sub="across all categories" format={(v) => num(v)} />
          <Stat index={1} label="Active listings" value={1108} tone="green" sub="across 3 channels" format={(v) => num(v)} />
          <Stat index={2} label="Needs attention" value={12} tone="amber" sub="listing or content issues" format={(v) => num(v)} />
          <Stat index={3} label="Price conflicts" value={4} tone="red" sub="review channel pricing" format={(v) => num(v)} />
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
