/** modals.jsx — Inventory write dialogs.
 *
 *  Every dialog writes into the EXISTING FinSage inventory tables —
 *  never a Commerce copy:
 *
 *    NewItemModal        → INSERT into inventory_items (what the shop
 *                          sells: sku, name, barcode, unit, vat_code,
 *                          sales_price, reorder_level, flags).
 *                          Defines the item ONLY — no stock is created.
 *
 *    ReceiveStockModal   → inventory_tx (tx_type='receipt') + tx_lines
 *                          + inventory_layers qty_in. This is how stock
 *                          actually arrives ("Inventory Movement").
 *
 *    AdjustStockModal    → inventory_tx (type='adjustment') ± layers.
 *    TransferStockModal  → inventory_tx (type='transfer'), net zero.
 *
 *  On hosts without the Commerce backend the writes land in the demo
 *  store (inventoryStore.js), which mutates the same table shapes —
 *  the UI behaviour is identical either way.
 */

import { useEffect, useState } from "react";
import { commerceApi } from "../../services/commerceApi.js";
import * as inventoryStore from "../../services/inventoryStore.js";
import { Modal, toast } from "../../components/ui.jsx";

// ── Shared bits ──────────────────────────────────────────────────
const LOCATIONS = ["Main warehouse", "Retail store", "Takealot fulfilment", "Amazon FBA"];

const CATEGORY_OPTS = [
  "General", "Groceries", "Bakery", "Dairy", "Beverages", "Household",
  "Personal Care", "Electronics", "Accessories", "Apparel", "Other",
];
const UNIT_OPTS = ["each", "pack", "box", "kg", "g", "litre", "ml", "metre"];
const VAT_OPTS = ["STANDARD", "ZERO", "EXEMPT"];

function CheckRow({ checked, onChange, label, hint }) {
  return (
    <label
      style={{
        display: "flex", alignItems: "flex-start", gap: 9, cursor: "pointer",
        padding: "9px 11px", borderRadius: 9, border: "1px solid #1d3450",
        background: "#0a1626", fontSize: 12.5, lineHeight: 1.35,
      }}
    >
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        style={{ accentColor: "#2388ff", width: 15, height: 15, marginTop: 1, cursor: "pointer" }}
      />
      <span>
        {label}
        {hint && (
          <small style={{ display: "block", color: "var(--muted-2)", fontSize: 11 }}>
            {hint}
          </small>
        )}
      </span>
    </label>
  );
}

/** Toast helper — honest about demo-store writes vs live backend. */
function report(res, fallbackMsg) {
  const msg = res?.message || fallbackMsg;
  toast(res?.demo ? `${msg} (demo ledger — backend not deployed yet)` : msg, "ok");
}

function fail(err, fallbackMsg) {
  if (err.status === 409) toast(err.message || "Already exists", "error");
  else if (err.status === 400 || err.status === 404) toast(err.message || fallbackMsg, "warn");
  else toast(err.message || fallbackMsg, "error");
}

/** Item picker rows for receive/adjust/transfer dialogs. */
function useReceivableItems() {
  const [rows, setRows] = useState([]);
  useEffect(() => {
    let alive = true;
    commerceApi
      .inventoryItems({})
      .then((res) => {
        if (!alive) return;
        const seen = new Set();
        const list = (res?.items || [])
          .filter((r) => r.track_stock !== false && r.is_active !== false && !seen.has(r.sku) && seen.add(r.sku))
          .map((r) => ({ sku: r.sku, name: r.name, purchase_cost: r.purchase_cost }));
        setRows(list);
      })
      .catch(() => alive && setRows(inventoryStore.receivableItems()));
    return () => { alive = false; };
  }, []);
  return rows;
}

// ── New inventory item (writes inventory_items ONLY) ─────────────
export function NewItemModal({ open, onClose }) {
  const blank = {
    sku: "", name: "", barcode: "", auto_barcode: true,
    category: "General", unit: "each", vat_code: "STANDARD",
    sales_price: "", reorder_level: "",
    track_stock: true, is_taxable: true, is_active: true,
  };
  const [f, setF] = useState(blank);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (open) { setF(blank); setErr(""); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const set = (k) => (e) => setF((v) => ({ ...v, [k]: e?.target ? e.target.value : e }));
  const canSave = f.sku.trim() && f.name.trim() && !busy;

  async function submit(e) {
    e?.preventDefault();
    if (!canSave) return;
    setBusy(true);
    setErr("");
    try {
      const res = await commerceApi.createInventoryItem({
        sku: f.sku.trim(),
        name: f.name.trim(),
        barcode: f.barcode.trim(),
        auto_barcode: f.auto_barcode,
        category: f.category,
        unit: f.unit,
        vat_code: f.vat_code,
        sales_price: f.sales_price === "" ? 0 : Number(f.sales_price),
        reorder_level: f.reorder_level === "" ? 0 : Number(f.reorder_level),
        track_stock: f.track_stock,
        is_taxable: f.is_taxable,
        is_active: f.is_active,
      });
      report(
        res,
        `${f.sku.trim()} saved to inventory_items`
      );
      if (f.track_stock) {
        toast("Next step: receive stock for it on Inventory → Movements", "info");
      }
      onClose();
    } catch (error) {
      setErr(error.message || "Could not save the item");
      fail(error, "Could not save the item");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title="New inventory item"
      sub="Writes to inventory_items — the master list of what this shop sells. Stock levels come later, when you receive goods on Movements."
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={!canSave} onClick={submit}>
            {busy ? "Saving…" : "Save Item"}
          </button>
        </>
      }
    >
      <form onSubmit={submit}>
        <div className="grid cols-2" style={{ gap: 12 }}>
          <div>
            <label className="form-label">SKU *</label>
            <input className="field" style={{ width: "100%" }} value={f.sku}
              onChange={set("sku")} placeholder="e.g. SKU-SD-001" autoFocus />
          </div>
          <div>
            <label className="form-label">Name *</label>
            <input className="field" style={{ width: "100%" }} value={f.name}
              onChange={set("name")} placeholder="e.g. Soft Detergent 750ml" />
          </div>
        </div>

        <label className="form-label">Barcode</label>
        <input className="field" style={{ width: "100%" }} value={f.barcode}
          onChange={set("barcode")} placeholder="Scan or type the item's barcode (optional)" />
        <div style={{ marginTop: 8 }}>
          <CheckRow
            checked={f.auto_barcode}
            onChange={(v) => setF((s) => ({ ...s, auto_barcode: v }))}
            label="Auto-generate a system barcode when left empty"
            hint="Generates an in-store EAN-13 (range 2xx) at save time."
          />
        </div>

        <div className="grid cols-2" style={{ gap: 12 }}>
          <div>
            <label className="form-label">Category</label>
            <select className="field" style={{ width: "100%" }} value={f.category} onChange={set("category")}>
              {CATEGORY_OPTS.map((c) => <option key={c}>{c}</option>)}
            </select>
          </div>
          <div>
            <label className="form-label">Unit</label>
            <select className="field" style={{ width: "100%" }} value={f.unit} onChange={set("unit")}>
              {UNIT_OPTS.map((u) => <option key={u}>{u}</option>)}
            </select>
          </div>
        </div>

        <div className="grid cols-2" style={{ gap: 12 }}>
          <div>
            <label className="form-label">VAT code</label>
            <select className="field" style={{ width: "100%" }} value={f.vat_code} onChange={set("vat_code")}>
              {VAT_OPTS.map((v) => <option key={v}>{v}</option>)}
            </select>
          </div>
          <div>
            <label className="form-label">Sell price</label>
            <input className="field" style={{ width: "100%" }} type="number" min="0" step="0.01"
              value={f.sales_price} onChange={set("sales_price")} placeholder="0.00" inputMode="decimal" />
          </div>
        </div>

        <label className="form-label">Reorder level</label>
        <input className="field" style={{ width: "100%" }} type="number" min="0" step="1"
          value={f.reorder_level} onChange={set("reorder_level")} placeholder="0" inputMode="numeric" />
        <small style={{ color: "var(--muted-2)", fontSize: 11 }}>
          Stock on hand at or below this level raises a Low stock alert.
        </small>

        <div className="grid cols-3" style={{ gap: 10, marginTop: 14 }}>
          <CheckRow
            checked={f.track_stock}
            onChange={(v) => setF((s) => ({ ...s, track_stock: v }))}
            label="Track stock for this item"
            hint="Off = sell freely, never counted."
          />
          <CheckRow
            checked={f.is_taxable}
            onChange={(v) => setF((s) => ({ ...s, is_taxable: v }))}
            label="Taxable (VATable)"
            hint="Applies the VAT rate of the VAT code."
          />
          <CheckRow
            checked={f.is_active}
            onChange={(v) => setF((s) => ({ ...s, is_active: v }))}
            label="Active"
            hint="Inactive items are hidden from selling screens."
          />
        </div>

        {err && (
          <div style={{ marginTop: 12, fontSize: 12.5, color: "#ff7a7a", background: "#2a1116", border: "1px solid #5c2228", borderRadius: 8, padding: "8px 11px" }}>
            {err}
          </div>
        )}

        <p style={{ color: "var(--muted-2)", fontSize: 11.5, marginTop: 14, lineHeight: 1.6 }}>
          inventory_items defines what the shop sells — it never holds stock
          levels or layers. On-hand stock lives in <code>inventory_layers</code>
          , and every change is an <code>inventory_tx</code> with
          <code> tx_lines</code>. Save here, then receive goods on the
          Movements page.
        </p>
      </form>
    </Modal>
  );
}

// ── Receive inventory (inventory_tx + tx_lines + inventory_layers) ─
export function ReceiveStockModal({ open, onClose }) {
  const items = useReceivableItems();
  const [sku, setSku] = useState("");
  const [qty, setQty] = useState("");
  const [location, setLocation] = useState(LOCATIONS[0]);
  const [unitCost, setUnitCost] = useState("");
  const [reference, setReference] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) {
      setSku(items[0]?.sku || "");
      setQty("");
      setLocation(LOCATIONS[0]);
      setUnitCost("");
      setReference("");
      setNote("");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Follow the selected item's last purchase cost as the default
  // valuation for the new layer.
  useEffect(() => {
    const it = items.find((i) => i.sku === sku);
    setUnitCost(it ? String(it.purchase_cost) : "");
  }, [sku, items]);

  const canSave = sku && Number(qty) > 0 && !busy;

  async function submit(e) {
    e?.preventDefault();
    if (!canSave) return;
    setBusy(true);
    try {
      const res = await commerceApi.receiveInventory({
        sku,
        qty: Number(qty),
        location,
        unit_cost: unitCost === "" ? undefined : Number(unitCost),
        reference: reference.trim(),
        note: note.trim(),
      });
      report(
        res,
        `Receipt posted — ${qty} × ${sku} added to inventory_layers at ${location}`
      );
      onClose();
    } catch (err) {
      fail(err, "Could not post the receipt");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Receive inventory"
      sub="Posts an inventory_tx receipt with tx_lines and adds the units to inventory_layers — the stock is on hand immediately."
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={!canSave} onClick={submit}>
            {busy ? "Posting…" : "Receive stock"}
          </button>
        </>
      }
    >
      <form onSubmit={submit}>
        <label className="form-label">Item *</label>
        <select className="field" style={{ width: "100%" }} value={sku} onChange={(e) => setSku(e.target.value)}>
          {items.length === 0 && <option value="">No tracked items yet — define one under Stock Items</option>}
          {items.map((i) => (
            <option key={i.sku} value={i.sku}>{i.sku} — {i.name}</option>
          ))}
        </select>

        <div className="grid cols-2" style={{ gap: 12 }}>
          <div>
            <label className="form-label">Quantity *</label>
            <input className="field" style={{ width: "100%" }} type="number" min="1" step="1"
              value={qty} onChange={(e) => setQty(e.target.value)} placeholder="e.g. 50" inputMode="numeric" autoFocus />
          </div>
          <div>
            <label className="form-label">Receive into</label>
            <select className="field" style={{ width: "100%" }} value={location} onChange={(e) => setLocation(e.target.value)}>
              {LOCATIONS.map((l) => <option key={l}>{l}</option>)}
            </select>
          </div>
        </div>

        <label className="form-label">Unit cost (layer valuation)</label>
        <input className="field" style={{ width: "100%" }} type="number" min="0" step="0.01"
          value={unitCost} onChange={(e) => setUnitCost(e.target.value)} placeholder="0.00" inputMode="decimal" />

        <label className="form-label">Reference</label>
        <input className="field" style={{ width: "100%" }} value={reference}
          onChange={(e) => setReference(e.target.value)} placeholder="GRN number / supplier, e.g. GRN-5560 · Suppliers Inc" />

        <label className="form-label">Note</label>
        <input className="field" style={{ width: "100%" }} value={note}
          onChange={(e) => setNote(e.target.value)} placeholder="Optional note stored on the transaction" />

        <p style={{ color: "var(--muted-2)", fontSize: 11.5, marginTop: 14, lineHeight: 1.6 }}>
          Receiving appends a FIFO layer to <code>inventory_layers</code>
          (&nbsp;qty_in&nbsp;) behind transaction <code>TX-…</code> with its
          lines in <code>tx_lines</code> — the same ledger POS sales and
          marketplace orders draw from, so counts never diverge.
        </p>
      </form>
    </Modal>
  );
}

// ── Stock adjustment (inventory_tx type=adjustment) ──────────────
export function AdjustStockModal({ open, onClose }) {
  const items = useReceivableItems();
  const [sku, setSku] = useState("");
  const [qty, setQty] = useState("");
  const [reason, setReason] = useState("Stock count correction");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) { setSku(items[0]?.sku || ""); setQty(""); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, items.length]);

  const canSave = sku && Number(qty) !== 0 && !busy;

  async function submit(e) {
    e?.preventDefault();
    if (!canSave) return;
    setBusy(true);
    try {
      const res = await commerceApi.adjustStock({
        sku,
        qty: Number(qty),
        reason,
        tx_type: "adjustment",
        source: "commerce",
      });
      report(res, `Adjustment for ${sku} posted to the inventory ledger`);
      onClose();
    } catch (err) {
      fail(err, "Adjustment failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Stock adjustment"
      sub="Writes an adjustment transaction into your existing inventory tables."
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={!canSave} onClick={submit}>
            {busy ? "Posting…" : "Post adjustment"}
          </button>
        </>
      }
    >
      <form onSubmit={submit}>
        <label className="form-label">Item</label>
        <select className="field" style={{ width: "100%" }} value={sku} onChange={(e) => setSku(e.target.value)}>
          {items.length === 0 && <option value="">No tracked items yet</option>}
          {items.map((i) => (
            <option key={i.sku} value={i.sku}>{i.sku} — {i.name}</option>
          ))}
        </select>
        <label className="form-label">Quantity (negative to write down)</label>
        <input className="field" style={{ width: "100%" }} value={qty} onChange={(e) => setQty(e.target.value)} placeholder="e.g. -5" inputMode="numeric" />
        <label className="form-label">Reason</label>
        <select className="field" style={{ width: "100%" }} value={reason} onChange={(e) => setReason(e.target.value)}>
          <option>Stock count correction</option>
          <option>Damaged goods</option>
          <option>Shrinkage</option>
          <option>Supplier return</option>
          <option>Opening balance</option>
        </select>
        <p style={{ color: "var(--muted-2)", fontSize: 11.5, marginTop: 14, lineHeight: 1.6 }}>
          Adjustments are recorded as <code>inventory_tx</code> rows with
          source <code>commerce</code>, keeping the full audit trail inside
          your existing FinSage stock ledger. GL posting follows the company's
          configured inventory account mappings.
        </p>
      </form>
    </Modal>
  );
}

// ── Stock transfer (inventory_tx type=transfer) ──────────────────
export function TransferStockModal({ open, onClose }) {
  const items = useReceivableItems();
  const [from, setFrom] = useState(LOCATIONS[0]);
  const [to, setTo] = useState(LOCATIONS[1]);
  const [sku, setSku] = useState("");
  const [qty, setQty] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) { setSku(items[0]?.sku || ""); setQty(""); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, items.length]);

  const canSave = sku && Number(qty) > 0 && from !== to && !busy;

  async function submit(e) {
    e?.preventDefault();
    if (!canSave) return;
    setBusy(true);
    try {
      const res = await commerceApi.adjustStock({
        sku, qty: Number(qty),
        tx_type: "transfer",
        source: "commerce",
        from_location: from, to_location: to,
      });
      report(res, `Transfer created: ${qty} × ${sku} → ${to}`);
      onClose();
    } catch (err) {
      fail(err, "Transfer failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Transfer stock"
      sub="Move stock between your existing FinSage stock locations."
      footer={
        <>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={!canSave} onClick={submit}>
            {busy ? "Creating…" : "Create transfer"}
          </button>
        </>
      }
    >
      <form onSubmit={submit}>
        <label className="form-label">Item</label>
        <select className="field" style={{ width: "100%" }} value={sku} onChange={(e) => setSku(e.target.value)}>
          {items.length === 0 && <option value="">No tracked items yet</option>}
          {items.map((i) => (
            <option key={i.sku} value={i.sku}>{i.sku} — {i.name}</option>
          ))}
        </select>
        <label className="form-label">Quantity</label>
        <input className="field" style={{ width: "100%" }} value={qty} onChange={(e) => setQty(e.target.value)} placeholder="e.g. 20" inputMode="numeric" />
        <div className="grid cols-2">
          <div>
            <label className="form-label">From location</label>
            <select className="field" style={{ width: "100%" }} value={from} onChange={(e) => setFrom(e.target.value)}>
              {LOCATIONS.map((l) => <option key={l}>{l}</option>)}
            </select>
          </div>
          <div>
            <label className="form-label">To location</label>
            <select className="field" style={{ width: "100%" }} value={to} onChange={(e) => setTo(e.target.value)}>
              {LOCATIONS.map((l) => <option key={l}>{l}</option>)}
            </select>
          </div>
        </div>
        {from === to && (
          <p style={{ color: "#ffb264", fontSize: 11.5, marginTop: 10 }}>
            From and To location must differ for a transfer.
          </p>
        )}
      </form>
    </Modal>
  );
}
