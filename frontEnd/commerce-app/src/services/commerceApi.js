/**
 * commerceApi.js — FinSage Commerce API client.
 *
 * Every call targets the Commerce blueprint:
 *   /api/companies/<companyId>/commerce/...
 *
 * If the backend is not deployed yet (network error / 404), calls fall
 * back to the illustrative demo dataset and the app switches into demo
 * mode (banner in the topbar). Once the blueprint is registered in
 * api_server.py, real data flows through unchanged.
 */

import { getCompanyId } from "../config.js";
import { getJson, postJson, patchJson } from "../api.js";
import * as demo from "./demoData.js";
import * as inventoryStore from "./inventoryStore.js";

let DEMO_MODE = false;

export function isDemoMode() {
  return DEMO_MODE;
}

export function setDemoMode(v) {
  DEMO_MODE = Boolean(v);
}

function base(companyId = getCompanyId()) {
  if (!companyId) throw new Error("No active company selected.");
  return `/api/companies/${companyId}/commerce`;
}

/** Try live endpoint; fall back to demo payload on failure. */
async function call(liveFn, demoValue) {
  try {
    const res = await liveFn();
    if (DEMO_MODE) setDemoMode(false);
    return res;
  } catch (err) {
    const recoverable =
      err.status === 404 ||
      err.status === 501 ||
      err.status === 502 ||
      err.status === 0 ||
      err.status === undefined ||
      // The demo static host answers /api/* with a JSON
      // {"ok":false,"code":"backend_absent"} envelope so the browser
      // console stays clean — treat it exactly like a missing backend.
      err.code === "backend_absent" ||
      err.code === "non_json_response";
    if (recoverable) {
      if (!DEMO_MODE) {
        console.info("[commerceApi] no backend on this host — demo mode active");
        setDemoMode(true);
      }
      return typeof demoValue === "function" ? demoValue() : demoValue;
    }
    throw err;
  }
}

export const commerceApi = {
  // ── Access descriptor ──────────────────────────────────────
  access() {
    return getJson(`${base()}/access`);
  },

  // ── Dashboard ──────────────────────────────────────────────
  dashboard() {
    return call(
      () => getJson(`${base()}/dashboard`),
      () => demo.demoDashboard
    );
  },

  // ── Orders ─────────────────────────────────────────────────
  orders({ q = "", status = "", channel = "", limit = 50, offset = 0 } = {}) {
    const qs = new URLSearchParams();
    if (q) qs.set("q", q);
    if (status) qs.set("status", status);
    if (channel) qs.set("channel", channel);
    qs.set("limit", String(limit));
    qs.set("offset", String(offset));
    return call(
      () => getJson(`${base()}/orders?${qs.toString()}`),
      () => {
        let rows = demo.demoOrders.orders;
        if (q) {
          const t = q.toLowerCase();
          rows = rows.filter((o) =>
            [o.id, o.customer, o.external_ref].join(" ").toLowerCase().includes(t)
          );
        }
        if (status) rows = rows.filter((o) => o.status.toLowerCase() === status.toLowerCase());
        if (channel) rows = rows.filter((o) => o.channel.toLowerCase() === channel.toLowerCase());
        return { total: rows.length, orders: rows };
      }
    );
  },

  orderDetail(orderId) {
    return call(
      () => getJson(`${base()}/orders/${encodeURIComponent(orderId)}`),
      () => ({
        order: demo.demoOrders.orders.find((o) => o.id === orderId) ||
          demo.demoOrders.orders[0],
        ...demo.demoOrders.order_detail,
      })
    );
  },

  cancelOrder(orderId) {
    return postJson(`${base()}/orders/${encodeURIComponent(orderId)}/cancel`, {});
  },

  // ── Catalogue ──────────────────────────────────────────────
  products({ q = "", limit = 100 } = {}) {
    const qs = new URLSearchParams();
    if (q) qs.set("q", q);
    qs.set("limit", String(limit));
    return call(
      () => getJson(`${base()}/products?${qs.toString()}`),
      () => {
        let rows = demo.demoProducts.products;
        if (q) {
          const t = q.toLowerCase();
          rows = rows.filter((p) =>
            [p.name, p.sku, p.category].join(" ").toLowerCase().includes(t)
          );
        }
        return { total: rows.length, products: rows };
      }
    );
  },

  createProduct(payload) {
    return postJson(`${base()}/products`, payload);
  },

  productListings() {
    return call(
      () => getJson(`${base()}/products/listings`),
      () => ({ listings: demo.demoProducts.listings })
    );
  },

  // ── Inventory (reuses existing FinSage inventory tables) ──
  //  inventory_items  → what the shop sells (catalog definitions)
  //  inventory_tx + tx_lines → stock transactions (receipts, sales…)
  //  inventory_layers → the actual stock on hand (Σ qty_in − qty_out)
  inventoryOverview() {
    return call(
      () => getJson(`${base()}/inventory/overview`),
      () => inventoryStore.overview()
    );
  },

  inventoryItems({ q = "", status = "", location = "" } = {}) {
    return call(
      () => {
        const qs = new URLSearchParams();
        if (q) qs.set("q", q);
        if (status) qs.set("status", status);
        if (location) qs.set("location", location);
        return getJson(`${base()}/inventory/items?${qs.toString()}`);
      },
      () => inventoryStore.listItems({ q, status, location })
    );
  },

  /** POST /inventory/items — defines a new item in inventory_items. */
  createInventoryItem(payload) {
    return call(
      () => postJson(`${base()}/inventory/items`, payload),
      () => inventoryStore.createItem(payload)
    );
  },

  /** POST /inventory/receipts — receive stock: inventory_tx + tx_lines
   *  + inventory_layers qty_in (the "Inventory Movement" write). */
  receiveInventory(payload) {
    return call(
      () => postJson(`${base()}/inventory/receipts`, payload),
      () => inventoryStore.receiveStock(payload)
    );
  },

  inventoryMovements({ q = "", type = "" } = {}) {
    return call(
      () => {
        const qs = new URLSearchParams();
        if (q) qs.set("q", q);
        if (type) qs.set("type", type);
        return getJson(`${base()}/inventory/movements?${qs.toString()}`);
      },
      () => inventoryStore.listTx({ q, type })
    );
  },

  stocktakes() {
    return call(
      () => getJson(`${base()}/inventory/stocktakes`),
      () => ({ stocktakes: demo.demoInventory.stocktakes })
    );
  },

  adjustStock(payload) {
    return call(
      () => postJson(`${base()}/inventory/adjustments`, payload),
      () =>
        payload.tx_type === "transfer"
          ? inventoryStore.transferStock(payload)
          : inventoryStore.adjustStock(payload)
    );
  },

  reservations() {
    return call(
      () => getJson(`${base()}/inventory/reservations`),
      () => ({ reservations: demo.demoInventory.reservations })
    );
  },

  // ── Channels ───────────────────────────────────────────────
  channels() {
    return call(
      () => getJson(`${base()}/channels`),
      () => ({ channels: demo.demoChannels })
    );
  },

  connectChannel(payload) {
    return postJson(`${base()}/channels`, payload);
  },

  syncChannel(channelId) {
    return postJson(`${base()}/channels/${channelId}/sync`, {});
  },

  // ── Fulfilment ─────────────────────────────────────────────
  fulfilmentQueue() {
    return call(
      () => getJson(`${base()}/fulfilment/queue`),
      () => demo.demoFulfilment
    );
  },

  advanceFulfilment(orderId, payload = {}) {
    return postJson(
      `${base()}/fulfilment/${encodeURIComponent(orderId)}/advance`,
      payload
    );
  },

  // ── Settlements ────────────────────────────────────────────
  settlements() {
    return call(
      () => getJson(`${base()}/settlements`),
      () => demo.demoSettlements
    );
  },

  // ── Analytics ──────────────────────────────────────────────
  analytics() {
    return call(
      () => getJson(`${base()}/analytics/overview`),
      () => demo.demoAnalytics
    );
  },

  // ── Automation ─────────────────────────────────────────────
  automationRules() {
    return call(
      () => getJson(`${base()}/automation/rules`),
      () => ({ rules: demo.demoAutomation.rules })
    );
  },

  toggleRule(ruleId, active) {
    return patchJson(`${base()}/automation/rules/${ruleId}`, { active });
  },

  // ── Users & Access ─────────────────────────────────────────
  workspaceUsers() {
    return call(
      () => getJson(`${base()}/users`),
      () => demo.demoAccess_users
    );
  },

  inviteUser(payload) {
    return postJson(`${base()}/users/invite`, payload);
  },

  // ── Settings ───────────────────────────────────────────────
  settings() {
    return call(
      () => getJson(`${base()}/settings`),
      () => demo.demoSettings
    );
  },

  saveSettings(payload) {
    return patchJson(`${base()}/settings`, payload);
  },
};
