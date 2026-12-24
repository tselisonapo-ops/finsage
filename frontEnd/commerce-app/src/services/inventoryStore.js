/**
 * inventoryStore.js — writable demo store mirroring the EXACT FinSage
 * company-schema inventory tables (see db_service.py DDL):
 *
 *   inventory_items   — WHAT THE SHOP SELLS. Master definitions only:
 *                       sku, name, barcode, category, unit, vat_code,
 *                       sales_price, reorder_level, track_stock,
 *                       is_taxable, is_active. NEVER stock levels.
 *
 *   inventory_tx      — stock transaction HEADERS (receipt / sale /
 *                       adjustment / transfer), source-tagged.
 *
 *   tx_lines          — transaction LINES (one row per item per tx,
 *                       signed qty, unit_cost, location, memo).
 *
 *   inventory_layers  — THE ACTUAL STOCK ON HAND. FIFO-style rows with
 *                       qty_in / qty_out; on-hand = Σ(qty_in − qty_out).
 *
 * The demo store mutates these tables exactly the way
 * BackEnd/Services/commerce/commerce_inventory_service.py writes
 * Postgres, so swapping the demo fallback for the live blueprint
 * requires NO UI changes. Demo-only data, in-memory.
 */

import { useEffect, useState } from "react";
import { demoInventory } from "./demoData.js";

// ── Id sequences ─────────────────────────────────────────────────
const now = Date.now();
const daysAgo = (d) => new Date(now - d * 86400000).toISOString();

let seq = {
  item: 1000,
  tx: 20982,          // seed ledger ends at TX-20981
  line: 50000,
  layer: 90000,
};

// ── EAN-13 style barcode helpers ─────────────────────────────────
function eanCheckDigit(digits12) {
  let sum = 0;
  for (let i = 0; i < 12; i++) sum += Number(digits12[i]) * (i % 2 === 0 ? 1 : 3);
  return String((10 - (sum % 10)) % 10);
}

/** Deterministic GS1-SA-range (600…) barcode from a seed string. */
function seededBarcode(seed) {
  let h = 2166136261;
  for (const ch of String(seed)) {
    h ^= ch.charCodeAt(0);
    h = Math.imul(h, 16777619) >>> 0;
  }
  let body = "600";
  for (let i = 0; i < 9; i++) {
    h = Math.imul(h ^ (h >>> 15), 2246822519) >>> 0;
    body += String(h % 10);
  }
  return body + eanCheckDigit(body);
}

/** System barcode for items saved with the auto-generate option. */
export function generateSystemBarcode() {
  let body = "2" + String(Math.floor(Math.random() * 1e11)).padStart(11, "0");
  return body + eanCheckDigit(body);
}

// ── Seed the tables from the illustrative dataset ────────────────
// inventory_items — catalog only (no stock numbers live here)
const seedCatalog = [
  ["SKU-WH-001", "Wireless Headphones",    "Audio",       "each",  979, 385, 200],
  ["SKU-SW-014", "Smart Watch Pro",        "Wearables",   "each", 1499, 610, 120],
  ["SKU-TB-008", "Travel Backpack",        "Bags",        "each",  449, 165,  90],
  ["SKU-UH-031", "USB-C Hub",              "Accessories", "each",  419, 128, 100],
  ["SKU-BS-045", "Bluetooth Speaker",      "Audio",       "each",  599, 210,  60],
  ["SKU-PB-010", "Power Bank 20 000mAh",   "Accessories", "each",  389, 148,  80],
  ["SKU-KB-077", "Mechanical Keyboard",    "Computing",   "each",  899, 420,  50],
  ["SKU-ME-203", "Wireless Mouse",         "Computing",   "each",  249,  95,  40],
  ["SKU-CH-118", "Fast Charger 65W",       "Accessories", "each",  229,  88,  60],
  ["SKU-DS-052", "Phone Desk Stand",       "Accessories", "each",  159,  54,  40],
  ["SKU-EA-019", "In-Ear Earbuds",         "Audio",       "each",  199,  76,  70],
  ["SKU-SC-061", "Screen Protector 3-pack","Accessories", "each",   79,  18, 100],
];

const inventory_items = seedCatalog.map(([sku, name, category, unit, price, cost, reorder], i) => ({
  item_id: ++seq.item,
  sku, name,
  barcode: seededBarcode(sku),
  barcode_generated: false,
  category,
  unit,
  vat_code: "STANDARD",
  sales_price: price,
  purchase_cost: cost,
  reorder_level: reorder,
  track_stock: true,
  is_taxable: true,
  is_active: true,
  meta: {},
  created_at: daysAgo(120 - i * 3),
}));

// inventory_layers — the actual on-hand stock (per location)
const inventory_layers = [];
const reservedBySku = {};
demoInventory.items.forEach((it) => {
  const item = inventory_items.find((i) => i.sku === it.sku);
  if (!item) return;
  reservedBySku[it.sku] = it.reserved || 0;
  // Split the on-hand position into two FIFO layers for realism.
  const first = Math.round((it.on_hand || 0) * 0.65);
  const rest = (it.on_hand || 0) - first;
  if (first > 0) {
    inventory_layers.push({
      layer_id: ++seq.layer, item_id: item.item_id, sku: it.sku,
      location: it.location, tx_date: daysAgo(45), qty_in: first, qty_out: 0,
      unit_cost: it.unit_cost, ref: "GRN-5490", source: "pos", tx_id: null,
    });
  }
  if (rest > 0) {
    inventory_layers.push({
      layer_id: ++seq.layer, item_id: item.item_id, sku: it.sku,
      location: it.location, tx_date: daysAgo(12), qty_in: rest, qty_out: 0,
      unit_cost: it.unit_cost, ref: "GRN-5541", source: "pos", tx_id: null,
    });
  }
});

// inventory_tx + tx_lines — the seeded audit trail
const inventory_tx = [];
const tx_lines = [];
demoInventory.movements.forEach((m) => {
  const txId = ++seq.tx;
  inventory_tx.push({
    tx_id: txId,
    tx_date: m.created_at,
    tx_type: m.type.toLowerCase(),          // receipt | sale | adjustment | transfer
    status: "posted",
    ref: m.reference,
    notes: "",
    source: m.user === "System" ? "marketplace" : (m.user === "Cashier 1" || m.user === "Cashier 2" ? "pos" : "commerce"),
    created_by: m.user,
    created_at: m.created_at,
  });
  tx_lines.push({
    line_id: ++seq.line, tx_id: txId, line_no: 1,
    item_id: inventory_items.find((i) => i.sku === m.sku)?.item_id,
    sku: m.sku,
    qty: m.qty,                              // signed, exactly as posted
    unit_cost: inventory_items.find((i) => i.sku === m.sku)?.purchase_cost || 0,
    location: m.location,
    memo: "",
  });
});

// ── Change notification (pages auto-refresh after a write) ───────
let version = 0;
const listeners = new Set();
export function subscribeInventory(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
export function useInventoryVersion() {
  const [v, setV] = useState(version);
  useEffect(() => subscribeInventory(setV), []);
  return v;
}
function bump() {
  version++;
  listeners.forEach((fn) => fn(version));
}

// ── Helpers ──────────────────────────────────────────────────────
function currentUser() {
  try {
    const u = JSON.parse(sessionStorage.getItem("fs_user") || "null");
    return u?.name || "Demo user";
  } catch {
    return "Demo user";
  }
}

function onHandBySkuLocation() {
  const map = {};                       // lower(sku) -> location -> qty
  for (const l of inventory_layers) {
    const key = String(l.sku).toLowerCase();
    map[key] = map[key] || {};
    map[key][l.location] = (map[key][l.location] || 0) + (l.qty_in - l.qty_out);
  }
  return map;
}

function deriveStatus(onHand, reorder, trackStock) {
  if (!trackStock) return "Untracked";
  if (onHand <= 0) return "Out of stock";
  if (reorder > 0 && onHand <= reorder) return "Low stock";
  return "Healthy";
}

function findItem(sku) {
  const s = String(sku || "").trim().toLowerCase();
  return inventory_items.find((i) => i.sku.toLowerCase() === s) || null;
}

function insertTx({ tx_type, ref, notes, source, user, created_at }) {
  const tx = {
    tx_id: ++seq.tx, tx_date: created_at || new Date().toISOString(),
    tx_type, status: "posted", ref, notes,
    source: source || "commerce", created_by: user || currentUser(),
    created_at: created_at || new Date().toISOString(),
  };
  inventory_tx.push(tx);
  return tx;
}

function insertLine(txId, { sku, qty, unit_cost, location, memo }) {
  const item = findItem(sku);
  const line = {
    line_id: ++seq.line, tx_id: txId, line_no: tx_lines.filter((l) => l.tx_id === txId).length + 1,
    item_id: item?.item_id, sku, qty,
    unit_cost: unit_cost ?? item?.purchase_cost ?? 0,
    location: location || "Main warehouse", memo: memo || "",
  };
  tx_lines.push(line);
  return line;
}

function insertLayer(sku, { location, qty_in, qty_out, unit_cost, ref, tx_id, tx_date }) {
  const item = findItem(sku);
  const layer = {
    layer_id: ++seq.layer, item_id: item?.item_id, sku,
    location: location || "Main warehouse",
    tx_date: tx_date || new Date().toISOString(),
    qty_in: qty_in || 0, qty_out: qty_out || 0,
    unit_cost: unit_cost ?? item?.purchase_cost ?? 0,
    ref: ref || "", source: "commerce", tx_id: tx_id || null,
  };
  inventory_layers.push(layer);
  return layer;
}

function onHandAfter(sku) {
  const byLoc = onHandBySkuLocation()[String(sku).toLowerCase()] || {};
  return Object.values(byLoc).reduce((s, q) => s + q, 0);
}

/** The location where the item currently holds the most stock — the
 *  sensible default for adjustments when none is given. */
function primaryLocation(sku) {
  const byLoc = onHandBySkuLocation()[String(sku).toLowerCase()] || {};
  const entries = Object.entries(byLoc).filter(([, q]) => q > 0);
  if (!entries.length) return "Main warehouse";
  entries.sort((a, b) => b[1] - a[1]);
  return entries[0][0];
}

// ── Table writes ─────────────────────────────────────────────────

/** INSERT INTO inventory_items — defines what the shop sells. */
export function createItem(payload = {}) {
  const sku = String(payload.sku || "").trim();
  const name = String(payload.name || "").trim();
  if (!sku) throw Object.assign(new Error("SKU is required"), { status: 400 });
  if (!name) throw Object.assign(new Error("Item name is required"), { status: 400 });
  if (findItem(sku)) throw Object.assign(new Error(`SKU "${sku}" already exists in inventory_items`), { status: 409 });

  const autoBarcode = Boolean(payload.auto_barcode) && !String(payload.barcode || "").trim();
  const item = {
    item_id: ++seq.item,
    sku, name,
    barcode: String(payload.barcode || "").trim() || (autoBarcode ? generateSystemBarcode() : ""),
    barcode_generated: autoBarcode,
    category: String(payload.category || "").trim() || "General",
    unit: String(payload.unit || "each"),
    vat_code: ["STANDARD", "ZERO", "EXEMPT"].includes(payload.vat_code) ? payload.vat_code : "STANDARD",
    sales_price: Number(payload.sales_price || 0),
    purchase_cost: Number(payload.purchase_cost || 0),
    reorder_level: Number(payload.reorder_level || 0),
    track_stock: payload.track_stock !== false,
    is_taxable: payload.is_taxable !== false,
    is_active: payload.is_active !== false,
    meta: autoBarcode ? { barcode_generated: true } : {},
    created_at: new Date().toISOString(),
  };
  inventory_items.push(item);
  bump();

  return {
    demo: true,
    ok: true,
    item_id: item.item_id,
    sku: item.sku,
    barcode: item.barcode,
    barcode_generated: autoBarcode,
    message: `${item.sku} saved to inventory_items`,
  };
}

/** Receipt: inventory_tx (type=receipt) + tx_lines + inventory_layers qty_in. */
export function receiveStock(payload = {}) {
  const item = findItem(payload.sku);
  if (!item) throw Object.assign(new Error(`SKU "${payload.sku}" is not in inventory_items — define it under Stock Items first`), { status: 404 });
  if (item.track_stock === false) throw Object.assign(new Error(`${item.sku} is saved with "Track stock" off — stock cannot be received against it`), { status: 400 });

  const qty = Number(payload.qty);
  if (!Number.isFinite(qty) || qty <= 0) throw Object.assign(new Error("Quantity must be a positive number"), { status: 400 });

  const location = payload.location || "Main warehouse";
  const unitCost = payload.unit_cost === "" || payload.unit_cost == null
    ? item.purchase_cost : Number(payload.unit_cost) || 0;
  const reference = String(payload.reference || "").trim() || `GRN-${seq.tx}`;

  const tx = insertTx({ tx_type: "receipt", ref: reference, notes: payload.note || "", source: "commerce" });
  insertLine(tx.tx_id, { sku: item.sku, qty, unit_cost: unitCost, location, memo: payload.note || "" });
  insertLayer(item.sku, { location, qty_in: qty, unit_cost: unitCost, ref: reference, tx_id: tx.tx_id });
  bump();

  return {
    demo: true, ok: true,
    tx_id: tx.tx_id, ref: tx.ref,
    sku: item.sku, qty, location,
    on_hand_after: onHandAfter(item.sku),
    message: `Receipt ${tx.tx_id} posted — ${qty} × ${item.sku} added to inventory_layers`,
  };
}

/** Adjustment: inventory_tx (type=adjustment) + signed layer delta. */
export function adjustStock(payload = {}) {
  const item = findItem(payload.sku);
  if (!item) throw Object.assign(new Error(`SKU "${payload.sku}" is not in inventory_items`), { status: 404 });
  const qty = Number(payload.qty);
  if (!Number.isFinite(qty) || qty === 0) throw Object.assign(new Error("Quantity must be a non-zero number"), { status: 400 });

  const location = payload.location || primaryLocation(item.sku);
  const tx = insertTx({ tx_type: "adjustment", ref: payload.reason || "Stock adjustment", notes: payload.reason || "" });
  insertLine(tx.tx_id, { sku: item.sku, qty, location, memo: payload.reason || "" });
  insertLayer(item.sku, {
    location,
    qty_in: qty > 0 ? qty : 0,
    qty_out: qty < 0 ? -qty : 0,
    ref: `COM-${tx.tx_id}`, tx_id: tx.tx_id,
  });
  bump();

  return {
    demo: true, ok: true,
    tx_id: tx.tx_id, sku: item.sku, qty,
    on_hand_after: onHandAfter(item.sku),
    message: `Adjustment ${tx.tx_id} posted to inventory_tx`,
  };
}

/** Transfer: inventory_tx (type=transfer) + out/in layers (net zero). */
export function transferStock(payload = {}) {
  const item = findItem(payload.sku);
  if (!item) throw Object.assign(new Error(`SKU "${payload.sku}" is not in inventory_items`), { status: 404 });
  const qty = Number(payload.qty);
  if (!Number.isFinite(qty) || qty <= 0) throw Object.assign(new Error("Quantity must be a positive number"), { status: 400 });

  const from = payload.from_location || "Main warehouse";
  const to = payload.to_location || "Retail store";
  const tx = insertTx({ tx_type: "transfer", ref: `TRF-${seq.tx}`, notes: `${from} → ${to} (${qty})` });
  insertLine(tx.tx_id, { sku: item.sku, qty: -qty, location: `${from} → ${to}`, memo: "Transfer out" });
  insertLayer(item.sku, { location: from, qty_out: qty, ref: `TRF-OUT-${tx.tx_id}`, tx_id: tx.tx_id });
  insertLayer(item.sku, { location: to, qty_in: qty, ref: `TRF-IN-${tx.tx_id}`, tx_id: tx.tx_id });
  bump();

  return {
    demo: true, ok: true,
    tx_id: tx.tx_id, sku: item.sku, from, to, qty,
    message: `Transfer ${tx.tx_id} created — ${qty} × ${item.sku}: ${from} → ${to}`,
  };
}

// ── Table reads (mirror the backend SQL shape) ───────────────────

/** inventory_items ⋈ inventory_layers — catalog + live position. */
export function listItems({ q = "", status = "", location = "" } = {}) {
  const onHandMap = onHandBySkuLocation();
  let rows = [];
  for (const item of inventory_items) {
    const byLoc = onHandMap[item.sku.toLowerCase()] || {};
    const locs = Object.keys(byLoc);
    const reserved = reservedBySku[item.sku] || 0;
    const base = {
      item_id: item.item_id,
      sku: item.sku, name: item.name,
      barcode: item.barcode,
      barcode_generated: item.barcode_generated,
      category: item.category, unit: item.unit,
      vat_code: item.vat_code,
      sales_price: item.sales_price,
      purchase_cost: item.purchase_cost,
      reorder_point: item.reorder_level,
      track_stock: item.track_stock,
      is_taxable: item.is_taxable,
      is_active: item.is_active,
      reserved,
    };
    if (!item.track_stock || locs.length === 0) {
      const onHand = item.track_stock
        ? Object.values(byLoc).reduce((s, v) => s + v, 0)
        : null;
      rows.push({
        ...base,
        location: "—",
        on_hand: onHand ?? 0,
        available: item.track_stock ? Math.max(0, (onHand || 0) - reserved) : null,
        status: deriveStatus(onHand || 0, item.reorder_level, item.track_stock),
      });
    } else {
      for (const loc of locs) {
        const onHand = byLoc[loc];
        rows.push({
          ...base,
          location: loc,
          on_hand: onHand,
          available: Math.max(0, onHand - reserved),
          status: deriveStatus(onHand, item.reorder_level, item.track_stock),
        });
      }
    }
  }

  if (q) {
    const t = q.toLowerCase();
    rows = rows.filter((r) =>
      [r.name, r.sku, r.category, r.barcode].join(" ").toLowerCase().includes(t));
  }
  if (status) rows = rows.filter((r) => r.status.toLowerCase() === status.toLowerCase());
  if (location) rows = rows.filter((r) => r.location === location);

  const rank = { "Out of stock": 0, "Low stock": 1, Healthy: 2, Untracked: 3 };
  rows.sort((a, b) =>
    (rank[a.status] - rank[b.status]) || a.name.localeCompare(b.name) ||
    (a.location || "").localeCompare(b.location || ""));

  return { demo: true, total: rows.length, items: rows };
}

/** inventory_tx ⋈ tx_lines — flattened movement ledger (newest first). */
export function listTx({ q = "", type = "" } = {}) {
  let rows = tx_lines.map((line) => {
    const tx = inventory_tx.find((t) => t.tx_id === line.tx_id) || {};
    const item = inventory_items.find((i) => i.sku === line.sku) || {};
    return {
      id: `TX-${tx.tx_id}`, seq: tx.tx_id,
      type: (tx.tx_type || "").charAt(0).toUpperCase() + (tx.tx_type || "").slice(1),
      sku: line.sku, product: item.name || line.sku,
      qty: line.qty, location: line.location,
      reference: tx.ref || "", user: tx.created_by || "",
      created_at: tx.created_at,
    };
  });

  if (q) {
    const t = q.toLowerCase();
    rows = rows.filter((m) =>
      [m.id, m.product, m.sku, m.reference, m.user].join(" ").toLowerCase().includes(t));
  }
  if (type) rows = rows.filter((m) => m.type.toLowerCase() === type.toLowerCase());

  rows.sort((a, b) => b.seq - a.seq);
  return { demo: true, total: rows.length, movements: rows };
}

/** Overview KPIs / by-location / watchlist — all derived from layers. */
export function overview() {
  const onHandMap = onHandBySkuLocation();
  const joined = [];
  for (const item of inventory_items) {
    if (!item.track_stock || !item.is_active) continue;
    const byLoc = onHandMap[item.sku.toLowerCase()] || {};
    const onHand = Object.values(byLoc).reduce((s, v) => s + v, 0);
    const reserved = reservedBySku[item.sku] || 0;
    joined.push({
      sku: item.sku, name: item.name,
      on_hand: onHand, reserved,
      available: Math.max(0, onHand - reserved),
      reorder_point: item.reorder_level,
      status: deriveStatus(onHand, item.reorder_level, item.track_stock),
      locations: byLoc,
    });
  }

  const kpis = {
    on_hand: joined.reduce((s, i) => s + i.on_hand, 0),
    available: joined.reduce((s, i) => s + i.available, 0),
    reserved: joined.reduce((s, i) => s + i.reserved, 0),
    reorder_alerts: joined.filter((i) => i.status !== "Healthy").length,
  };

  const locTotals = {};
  for (const i of joined) {
    for (const [loc, qty] of Object.entries(i.locations)) {
      locTotals[loc] = (locTotals[loc] || 0) + qty;
    }
  }
  const totalUnits = Object.values(locTotals).reduce((s, v) => s + v, 0) || 1;
  const by_location = Object.entries(locTotals)
    .sort((a, b) => b[1] - a[1])
    .map(([location, units]) => ({
      location, units,
      pct: Math.round((units / totalUnits) * 100),
    }));

  const rank = { "Out of stock": 0, "Low stock": 1, Healthy: 2 };
  const watchlist = [...joined]
    .sort((a, b) => (rank[a.status] - rank[b.status]) || a.name.localeCompare(b.name))
    .slice(0, 8)
    .map(({ locations, ...rest }) => rest);

  return { demo: true, kpis, by_location, watchlist };
}

/** Tracked + active items — the picker for the Receive modal. */
export function receivableItems() {
  return inventory_items
    .filter((i) => i.track_stock && i.is_active)
    .map((i) => ({ sku: i.sku, name: i.name, purchase_cost: i.purchase_cost, unit: i.unit }));
}
