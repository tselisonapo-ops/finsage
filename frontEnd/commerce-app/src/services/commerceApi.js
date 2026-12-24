/**
 * commerceApi.js — FinSage Commerce API client.
 *
 * Every call targets the live Commerce blueprint:
 *   /api/companies/<companyId>/commerce/...
 *
 * This build runs against the REAL backend — there is no demo dataset
 * and no fallback layer. Failures surface through the UI error states.
 * (The illustrative dataset previously used while the blueprint was
 * undeployed has been removed in this build.)
 */

import { getCompanyId } from "../config.js";
import { getJson, postJson, patchJson, apiFetch } from "../api.js";

function base(companyId = getCompanyId()) {
  if (!companyId) throw new Error("No active company selected.");
  return `/api/companies/${companyId}/commerce`;
}

export const commerceApi = {
  // ── Access descriptor ──────────────────────────────────────
  access() {
    return getJson(`${base()}/access`);
  },

  // ── Dashboard ──────────────────────────────────────────────
  dashboard() {
    return getJson(`${base()}/dashboard`);
  },

  // ── Orders ─────────────────────────────────────────────────
  orders({ q = "", status = "", channel = "", limit = 50, offset = 0 } = {}) {
    const qs = new URLSearchParams();
    if (q) qs.set("q", q);
    if (status) qs.set("status", status);
    if (channel) qs.set("channel", channel);
    qs.set("limit", String(limit));
    qs.set("offset", String(offset));
    return getJson(`${base()}/orders?${qs.toString()}`);
  },

  orderDetail(orderId) {
    return getJson(`${base()}/orders/${encodeURIComponent(orderId)}`);
  },

  cancelOrder(orderId) {
    return postJson(`${base()}/orders/${encodeURIComponent(orderId)}/cancel`, {});
  },

  // ── Catalogue (reads the existing FinSage inventory master) ──
  products({ q = "", limit = 100 } = {}) {
    const qs = new URLSearchParams();
    if (q) qs.set("q", q);
    qs.set("limit", String(limit));
    return getJson(`${base()}/products?${qs.toString()}`);
  },

  createProduct(payload) {
    return postJson(`${base()}/products`, payload);
  },

  productListings() {
    return getJson(`${base()}/products/listings`);
  },

  // ── Inventory (reuses the existing FinSage inventory tables) ──
  inventoryOverview() {
    return getJson(`${base()}/inventory/overview`);
  },

  inventoryItems({ q = "", status = "", location = "" } = {}) {
    const qs = new URLSearchParams();
    if (q) qs.set("q", q);
    if (status) qs.set("status", status);
    if (location) qs.set("location", location);
    return getJson(`${base()}/inventory/items?${qs.toString()}`);
  },

  createInventoryItem(payload) {
    return postJson(`${base()}/inventory/items`, payload);
  },

  receiveInventory(payload) {
    return postJson(`${base()}/inventory/receipts`, payload);
  },

  inventoryMovements({ q = "", type = "" } = {}) {
    const qs = new URLSearchParams();
    if (q) qs.set("q", q);
    if (type) qs.set("type", type);
    return getJson(`${base()}/inventory/movements?${qs.toString()}`);
  },

  stocktakes() {
    return getJson(`${base()}/inventory/stocktakes`);
  },

  startStocktake(payload) {
    return postJson(`${base()}/inventory/stocktakes`, payload);
  },

  approveStocktake(sessionId) {
    return postJson(
      `${base()}/inventory/stocktakes/${encodeURIComponent(sessionId)}/approve`,
      {}
    );
  },

  adjustStock(payload) {
    return postJson(`${base()}/inventory/adjustments`, payload);
  },

  reservations() {
    return getJson(`${base()}/inventory/reservations`);
  },

  // ── Channels (legacy list — kept for the channel chips) ────
  channels() {
    return getJson(`${base()}/channels`);
  },

  connectChannel(payload) {
    return postJson(`${base()}/channels`, payload);
  },

  syncChannel(channelId) {
    return postJson(`${base()}/channels/${channelId}/sync`, {});
  },

  // ── Phase 3 — Connector engine ─────────────────────────────
  connectorRegistry() {
    return getJson(`${base()}/connectors/registry`);
  },

  connections() {
    return getJson(`${base()}/connections`);
  },

  createConnection(payload) {
    return postJson(`${base()}/connections`, payload);
  },

  updateConnection(connectionId, payload) {
    return patchJson(`${base()}/connections/${connectionId}`, payload);
  },

  testConnection(connectionId) {
    return postJson(`${base()}/connections/${connectionId}/test`, {});
  },

  syncConnection(connectionId, operations) {
    return postJson(`${base()}/connections/${connectionId}/sync`, {
      operations,
    });
  },

  reconcileConnection(connectionId) {
    return postJson(`${base()}/connections/${connectionId}/reconcile`, {});
  },

  syncRuns({ channel = "", status = "", limit = 50 } = {}) {
    const qs = new URLSearchParams();
    if (channel) qs.set("channel", channel);
    if (status) qs.set("status", status);
    qs.set("limit", String(limit));
    return getJson(`${base()}/sync/runs?${qs.toString()}`);
  },

  retrySyncRun(runId) {
    return postJson(`${base()}/sync/runs/${runId}/retry`, {});
  },

  webhookEvents() {
    return getJson(`${base()}/webhooks/events`);
  },

  reprocessWebhookEvent(eventId) {
    return postJson(`${base()}/webhooks/events/${eventId}/reprocess`, {});
  },

  // ── Fulfilment (Phase 5 — operations engine) ───────────────
  fulfilmentQueue({ status = "", q = "" } = {}) {
    const qs = new URLSearchParams();
    if (status) qs.set("status", status);
    if (q) qs.set("q", q);
    return getJson(`${base()}/fulfilment/queue?${qs.toString()}`);
  },

  fulfilmentCandidates(q = "") {
    const qs = q ? `?q=${encodeURIComponent(q)}` : "";
    return getJson(`${base()}/fulfilment/candidates${qs}`);
  },

  fulfilmentDetail(runId) {
    return getJson(`${base()}/fulfilment/${encodeURIComponent(runId)}`);
  },

  createFulfilment(payload) {
    return postJson(`${base()}/fulfilment`, payload);
  },

  pickFulfilment(runId, lines) {
    return postJson(`${base()}/fulfilment/${encodeURIComponent(runId)}/pick`, { lines });
  },

  packFulfilment(runId, lines) {
    return postJson(`${base()}/fulfilment/${encodeURIComponent(runId)}/pack`, { lines });
  },

  dispatchFulfilment(runId, payload) {
    return postJson(`${base()}/fulfilment/${encodeURIComponent(runId)}/dispatch`, payload);
  },

  completeFulfilment(runId) {
    return postJson(`${base()}/fulfilment/${encodeURIComponent(runId)}/complete`, {});
  },

  cancelFulfilment(runId, reason = "") {
    return postJson(`${base()}/fulfilment/${encodeURIComponent(runId)}/cancel`, { reason });
  },

  // ── Returns & refunds (Phase 5) ────────────────────────────
  returns({ status = "", q = "" } = {}) {
    const qs = new URLSearchParams();
    if (status) qs.set("status", status);
    if (q) qs.set("q", q);
    return getJson(`${base()}/returns?${qs.toString()}`);
  },

  returnDetail(rmaId) {
    return getJson(`${base()}/returns/${encodeURIComponent(rmaId)}`);
  },

  createReturn(payload) {
    return postJson(`${base()}/returns`, payload);
  },

  decideReturn(rmaId, approve, note = "") {
    return postJson(`${base()}/returns/${encodeURIComponent(rmaId)}/decide`,
      { approve, note });
  },

  receiveReturn(rmaId, lines) {
    return postJson(`${base()}/returns/${encodeURIComponent(rmaId)}/receive`, { lines });
  },

  refundReturn(rmaId, payload) {
    return postJson(`${base()}/returns/${encodeURIComponent(rmaId)}/refund`, payload);
  },

  // ── Pricing rules (Phase 5) ────────────────────────────────
  priceRules() {
    return getJson(`${base()}/pricing/rules`);
  },

  createPriceRule(payload) {
    return postJson(`${base()}/pricing/rules`, payload);
  },

  updatePriceRule(ruleId, payload) {
    return patchJson(`${base()}/pricing/rules/${encodeURIComponent(ruleId)}`, payload);
  },

  deletePriceRule(ruleId) {
    return apiFetch(`${base()}/pricing/rules/${encodeURIComponent(ruleId)}`,
      { method: "DELETE" });
  },

  pricingPreview(q = "") {
    const qs = q ? `?q=${encodeURIComponent(q)}` : "";
    return getJson(`${base()}/pricing/preview${qs}`);
  },

  // ── Settlements ────────────────────────────────────────────
  settlements() {
    return getJson(`${base()}/settlements`);
  },

  // ── Phase 6 — Financial integration ────────────────────────
  financeOverview() {
    return getJson(`${base()}/finance/overview`);
  },

  fees({ days = 30 } = {}) {
    return getJson(`${base()}/fees?days=${days}`);
  },

  feeEvents({ q = "", fee_type = "", status = "" } = {}) {
    const qs = new URLSearchParams();
    if (q) qs.set("q", q);
    if (fee_type) qs.set("fee_type", fee_type);
    if (status) qs.set("status", status);
    return getJson(`${base()}/fees/events?${qs.toString()}`);
  },

  recomputeFees() {
    return postJson(`${base()}/fees/recompute`, {});
  },

  importSettlement(payload) {
    return postJson(`${base()}/settlements/import`, payload);
  },

  settlementDetail(settlementId) {
    return getJson(`${base()}/settlements/${encodeURIComponent(settlementId)}/detail`);
  },

  reconcileSettlement(settlementId) {
    return postJson(`${base()}/settlements/${encodeURIComponent(settlementId)}/reconcile`, {});
  },

  approveSettlement(settlementId, memo = "") {
    return postJson(`${base()}/settlements/${encodeURIComponent(settlementId)}/approve`,
      { memo });
  },

  reconciliationExceptions(status = "open") {
    return getJson(`${base()}/reconciliation/exceptions?status=${encodeURIComponent(status)}`);
  },

  resolveException(exceptionId, payload) {
    return postJson(
      `${base()}/reconciliation/exceptions/${encodeURIComponent(exceptionId)}/resolve`,
      payload,
    );
  },

  glMappings() {
    return getJson(`${base()}/gl/mappings`);
  },

  updateGlMapping(payload) {
    return patchJson(`${base()}/gl/mappings`, payload);
  },

  glJournals() {
    return getJson(`${base()}/gl/journals`);
  },

  glJournalDetail(journalId) {
    return getJson(`${base()}/gl/journals/${encodeURIComponent(journalId)}`);
  },

  profitability({ days = 30 } = {}) {
    return getJson(`${base()}/analytics/profitability?days=${days}`);
  },

  // ── Phase 6 — Competitive repricing ────────────────────────
  repricingDashboard() {
    return getJson(`${base()}/pricing/dashboard`);
  },

  repriceRules() {
    return getJson(`${base()}/pricing/reprice-rules`);
  },

  createRepriceRule(payload) {
    return postJson(`${base()}/pricing/reprice-rules`, payload);
  },

  updateRepriceRule(ruleId, payload) {
    return patchJson(`${base()}/pricing/reprice-rules/${encodeURIComponent(ruleId)}`, payload);
  },

  deleteRepriceRule(ruleId) {
    return apiFetch(`${base()}/pricing/reprice-rules/${encodeURIComponent(ruleId)}`,
      { method: "DELETE" });
  },

  competitorWatch(q = "") {
    const qs = q ? `?q=${encodeURIComponent(q)}` : "";
    return getJson(`${base()}/pricing/competitors${qs}`);
  },

  competitorOffers(sku = "") {
    const qs = sku ? `?sku=${encodeURIComponent(sku)}` : "";
    return getJson(`${base()}/pricing/competitor-offers${qs}`);
  },

  runRepricingScan(channelId = null) {
    return postJson(`${base()}/pricing/reprice/run`,
      channelId ? { channel_id: channelId } : {});
  },

  repriceEvents() {
    return getJson(`${base()}/pricing/reprice/events`);
  },

  // ── Analytics ──────────────────────────────────────────────
  analytics() {
    return getJson(`${base()}/analytics/overview`);
  },

  // ── Automation ─────────────────────────────────────────────
  automationRules() {
    return getJson(`${base()}/automation/rules`);
  },

  toggleRule(ruleId, active) {
    return patchJson(`${base()}/automation/rules/${ruleId}`, { active });
  },

  // ── Users & Access ─────────────────────────────────────────
  workspaceUsers() {
    return getJson(`${base()}/users`);
  },

  inviteUser(payload) {
    return postJson(`${base()}/users/invite`, payload);
  },

  // ── Settings ───────────────────────────────────────────────
  settings() {
    return getJson(`${base()}/settings`);
  },

  saveSettings(payload) {
    return patchJson(`${base()}/settings`, payload);
  },
};

// Compatibility alias — some pages import isDemoMode to render banners.
export function isDemoMode() {
  return false;
}
