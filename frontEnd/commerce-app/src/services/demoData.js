/**
 * demoData.js — illustrative fallback dataset.
 *
 * Used ONLY while the FinSage Commerce backend blueprint
 * (/api/companies/<cid>/commerce/...) is not reachable — the UI shows a
 * "Demo environment" pill so nobody mistakes demo figures for real ones.
 * All records are illustrative; nothing is written back to FinSage.
 */

const now = Date.now();
const daysAgo = (d) => new Date(now - d * 86400000).toISOString();

export const demoAccess = {
  role: "commerce_admin",
  permissions: { all: true },
  demo: true,
};

export const demoDashboard = {
  kpis: {
    gross_sales: 842000,
    net_proceeds: 210400,
    orders: 1284,
    aov: 655,
    orders_trend: 12.5,
    sales_trend: 18.7,
    profit_trend: 14.1,
    connected_channels: 3,
    total_channels: 5,
  },
  sales_trend: [
    { date: daysAgo(29), gross: 18400, net: 4300 },
    { date: daysAgo(26), gross: 22800, net: 5600 },
    { date: daysAgo(23), gross: 20300, net: 5100 },
    { date: daysAgo(20), gross: 27500, net: 7100 },
    { date: daysAgo(17), gross: 25100, net: 6400 },
    { date: daysAgo(14), gross: 31400, net: 8300 },
    { date: daysAgo(11), gross: 29800, net: 7700 },
    { date: daysAgo(8), gross: 36200, net: 9600 },
    { date: daysAgo(5), gross: 34100, net: 9100 },
    { date: daysAgo(2), gross: 41800, net: 11400 },
    { date: daysAgo(0), gross: 39500, net: 10600 },
  ],
  channel_contribution: [
    { channel: "Takealot", share: 32, gross: 269440 },
    { channel: "Amazon", share: 28, gross: 235760 },
    { channel: "Shopify", share: 24, gross: 202080 },
    { channel: "Other", share: 16, gross: 134720 },
  ],
  channel_health: [
    { provider: "Takealot", status: "Connected", synced_at: daysAgo(0.003) },
    { provider: "Shopify", status: "Connected", synced_at: daysAgo(0.001) },
    { provider: "Amazon", status: "Connected", synced_at: daysAgo(0.008) },
    { provider: "SHEIN", status: "Action required", synced_at: null },
  ],
  alerts: [
    { id: 1, severity: "warn", title: "SHEIN seller authorization pending", body: "Complete the connection wizard to start importing SHEIN orders.", at: daysAgo(0.2) },
    { id: 2, severity: "danger", title: "18 products below reorder point", body: "USB-C Hub and 17 more items need replenishment before weekend peak.", at: daysAgo(0.5) },
    { id: 3, severity: "warn", title: "14 unmatched settlement transactions", body: "Takealot December payout has variances awaiting finance review.", at: daysAgo(1.1) },
    { id: 4, severity: "info", title: "3 sync jobs retried successfully", body: "Amazon inventory push recovered after rate-limit backoff.", at: daysAgo(1.6) },
  ],
  recent_orders: [
    { id: "ORD-001284", channel: "Takealot", customer: "Customer A", total: 1250, status: "Paid", created_at: daysAgo(0.1) },
    { id: "ORD-001283", channel: "Shopify", customer: "Customer B", total: 850, status: "Processing", created_at: daysAgo(0.3) },
    { id: "ORD-001282", channel: "Amazon", customer: "Customer C", total: 2100, status: "Shipped", created_at: daysAgo(1.2) },
    { id: "ORD-001281", channel: "SHEIN", customer: "Customer D", total: 600, status: "Pending", created_at: daysAgo(1.4) },
  ],
};

export const demoOrders = {
  total: 1284,
  orders: [
    { id: "ORD-001284", external_ref: "TL-77351-A", channel: "Takealot", customer: "Customer A", email: "customer.a@example.com", total: 1250, fees: 187.5, net: 1062.5, status: "Paid", fulfilment_status: "Awaiting fulfilment", items_count: 2, created_at: daysAgo(0.1), destination: "Johannesburg, GP" },
    { id: "ORD-001283", external_ref: "SHY-5512-B", channel: "Shopify", customer: "Customer B", email: "customer.b@example.com", total: 850, fees: 34, net: 816, status: "Processing", fulfilment_status: "Picking", items_count: 1, created_at: daysAgo(0.3), destination: "Maseru, LS" },
    { id: "ORD-001282", external_ref: "AMZ-114-9902", channel: "Amazon", customer: "Customer C", email: "customer.c@example.com", total: 2100, fees: 399, net: 1701, status: "Shipped", fulfilment_status: "In transit", items_count: 4, created_at: daysAgo(1.2), destination: "Cape Town, WC" },
    { id: "ORD-001281", external_ref: "SHN-88123", channel: "SHEIN", customer: "Customer D", email: "customer.d@example.com", total: 600, fees: 90, net: 510, status: "Pending", fulfilment_status: "Awaiting payment", items_count: 1, created_at: daysAgo(1.4), destination: "Durban, KZN" },
    { id: "ORD-001280", external_ref: "TL-77290-C", channel: "Takealot", customer: "Customer E", email: "customer.e@example.com", total: 3450, fees: 517.5, net: 2932.5, status: "Paid", fulfilment_status: "Awaiting fulfilment", items_count: 3, created_at: daysAgo(1.9), destination: "Pretoria, GP" },
    { id: "ORD-001279", external_ref: "SHY-5498-K", channel: "Shopify", customer: "Customer F", email: "customer.f@example.com", total: 1090, fees: 43.6, net: 1046.4, status: "Shipped", fulfilment_status: "In transit", items_count: 2, created_at: daysAgo(2.5), destination: "Bloemfontein, FS" },
    { id: "ORD-001278", external_ref: "AMZ-113-8871", channel: "Amazon", customer: "Customer G", email: "customer.g@example.com", total: 780, fees: 148.2, net: 631.8, status: "Cancelled", fulfilment_status: "Cancelled", items_count: 1, created_at: daysAgo(3.1), destination: "Sandton, GP" },
    { id: "ORD-001277", external_ref: "WC-11882-K", channel: "WooCommerce", customer: "Customer H", email: "customer.h@example.com", total: 2140, fees: 64.2, net: 2075.8, status: "Completed", fulfilment_status: "Delivered", items_count: 5, created_at: daysAgo(3.4), destination: "Maseru, LS" },
  ],
  order_detail: {
    items: [
      { name: "Wireless Headphones", sku: "SKU-WH-001", qty: 1, unit_price: 899, line_total: 899 },
      { name: "USB-C Hub", sku: "SKU-UH-031", qty: 1, unit_price: 399, line_total: 399 },
    ],
    events: [
      { at: daysAgo(0.1), title: "Order imported from Takealot", meta: "External ref TL-77351-A" },
      { at: daysAgo(0.1), title: "Payment confirmed", meta: "Takealot payment pipeline" },
      { at: daysAgo(0.08), title: "Stock reserved", meta: "2 units across 2 SKUs" },
      { at: daysAgo(0.05), title: "Added to fulfilment queue", meta: "Priority: normal" },
    ],
    payment: { method: "Takealot payment", status: "Settling — payout expected 7 Dec" },
  },
};

export const demoProducts = {
  total: 436,
  products: [
    { id: 1, name: "Wireless Headphones", sku: "SKU-WH-001", category: "Electronics", listings: 4, price: 899, cost: 512, status: "Active", image: null },
    { id: 2, name: "Smart Watch Pro", sku: "SKU-SW-014", category: "Electronics", listings: 3, price: 1499, cost: 880, status: "Active", image: null },
    { id: 3, name: "Travel Backpack", sku: "SKU-TB-008", category: "Accessories", listings: 4, price: 649, cost: 295, status: "Active", image: null },
    { id: 4, name: "USB-C Hub", sku: "SKU-UH-031", category: "Electronics", listings: 3, price: 399, cost: 210, status: "Low stock", image: null },
    { id: 5, name: "Desk Lamp", sku: "SKU-DL-022", category: "Home", listings: 2, price: 520, cost: 260, status: "Active", image: null },
    { id: 6, name: "Bluetooth Speaker", sku: "SKU-BS-045", category: "Electronics", listings: 4, price: 749, cost: 402, status: "Needs attention", image: null },
  ],
  listings: [
    { id: 1, product: "Wireless Headphones", master_sku: "SKU-WH-001", channel: "Takealot", external_id: "TL-SKU-99182", listing_status: "Active", price: 949 },
    { id: 2, product: "Wireless Headphones", master_sku: "SKU-WH-001", channel: "Shopify", external_id: "shopify://products/wh-001", listing_status: "Active", price: 899 },
    { id: 3, product: "Wireless Headphones", master_sku: "SKU-WH-001", channel: "Amazon", external_id: "B0CXWH001Z", listing_status: "Active", price: 979 },
    { id: 4, product: "USB-C Hub", master_sku: "SKU-UH-031", channel: "Takealot", external_id: "TL-SKU-77410", listing_status: "Needs attention", price: 419 },
    { id: 5, product: "USB-C Hub", master_sku: "SKU-UH-031", channel: "Shopify", external_id: "shopify://products/uh-031", listing_status: "Active", price: 399 },
  ],
};

export const demoInventory = {
  kpis: {
    on_hand: 2655,
    available: 2312,
    reserved: 343,
    reorder_alerts: 18,
  },
  by_location: [
    { location: "Main warehouse", pct: 100, units: 1420 },
    { location: "Takealot fulfilment", pct: 72, units: 610 },
    { location: "Amazon FBA", pct: 48, units: 405 },
    { location: "Retail store", pct: 61, units: 220 },
  ],
  watchlist: [
    { name: "USB-C Hub", sku: "SKU-UH-031", on_hand: 85, reserved: 23, available: 62, reorder_point: 100, status: "Low stock" },
    { name: "Wireless Headphones", sku: "SKU-WH-001", on_hand: 1200, reserved: 150, available: 1050, reorder_point: 200, status: "Healthy" },
    { name: "Smart Watch Pro", sku: "SKU-SW-014", on_hand: 640, reserved: 52, available: 588, reorder_point: 120, status: "Healthy" },
    { name: "Travel Backpack", sku: "SKU-TB-008", on_hand: 420, reserved: 30, available: 390, reorder_point: 90, status: "Healthy" },
    { name: "Bluetooth Speaker", sku: "SKU-BS-045", on_hand: 0, reserved: 0, available: 0, reorder_point: 60, status: "Out of stock" },
  ],
  reservations: [
    { id: "RES-1042", product: "Wireless Headphones", sku: "SKU-WH-001", qty: 150, source: "Marketplace orders", status: "Active", created_at: daysAgo(0.4) },
    { id: "RES-1041", product: "USB-C Hub", sku: "SKU-UH-031", qty: 23, source: "Marketplace orders", status: "Active", created_at: daysAgo(0.6) },
    { id: "RES-1039", product: "Smart Watch Pro", sku: "SKU-SW-014", qty: 52, source: "Marketplace orders", status: "Active", created_at: daysAgo(1.1) },
  ],

  // ── Stock Items sub-page ────────────────────────────────────
  items: [
    { sku: "SKU-WH-001", name: "Wireless Headphones", category: "Audio", location: "Main warehouse", on_hand: 1200, reserved: 150, available: 1050, reorder_point: 200, unit_cost: 385, unit_price: 979, status: "Healthy" },
    { sku: "SKU-SW-014", name: "Smart Watch Pro", category: "Wearables", location: "Takealot fulfilment", on_hand: 640, reserved: 52, available: 588, reorder_point: 120, unit_cost: 610, unit_price: 1499, status: "Healthy" },
    { sku: "SKU-TB-008", name: "Travel Backpack", category: "Bags", location: "Retail store", on_hand: 420, reserved: 30, available: 390, reorder_point: 90, unit_cost: 165, unit_price: 449, status: "Healthy" },
    { sku: "SKU-UH-031", name: "USB-C Hub", category: "Accessories", location: "Main warehouse", on_hand: 85, reserved: 23, available: 62, reorder_point: 100, unit_cost: 128, unit_price: 419, status: "Low stock" },
    { sku: "SKU-BS-045", name: "Bluetooth Speaker", category: "Audio", location: "Takealot fulfilment", on_hand: 0, reserved: 0, available: 0, reorder_point: 60, unit_cost: 210, unit_price: 599, status: "Out of stock" },
    { sku: "SKU-PB-010", name: "Power Bank 20 000mAh", category: "Accessories", location: "Amazon FBA", on_hand: 310, reserved: 44, available: 266, reorder_point: 80, unit_cost: 148, unit_price: 389, status: "Healthy" },
    { sku: "SKU-KB-077", name: "Mechanical Keyboard", category: "Computing", location: "Main warehouse", on_hand: 156, reserved: 12, available: 144, reorder_point: 50, unit_cost: 420, unit_price: 899, status: "Healthy" },
    { sku: "SKU-ME-203", name: "Wireless Mouse", category: "Computing", location: "Retail store", on_hand: 96, reserved: 18, available: 78, reorder_point: 40, unit_cost: 95, unit_price: 249, status: "Healthy" },
    { sku: "SKU-CH-118", name: "Fast Charger 65W", category: "Accessories", location: "Amazon FBA", on_hand: 34, reserved: 9, available: 25, reorder_point: 60, unit_cost: 88, unit_price: 229, status: "Low stock" },
    { sku: "SKU-DS-052", name: "Phone Desk Stand", category: "Accessories", location: "Main warehouse", on_hand: 210, reserved: 15, available: 195, reorder_point: 40, unit_cost: 54, unit_price: 159, status: "Healthy" },
    { sku: "SKU-EA-019", name: "In-Ear Earbuds", category: "Audio", location: "Takealot fulfilment", on_hand: 58, reserved: 11, available: 47, reorder_point: 70, unit_cost: 76, unit_price: 199, status: "Low stock" },
    { sku: "SKU-SC-061", name: "Screen Protector 3-pack", category: "Accessories", location: "Retail store", on_hand: 480, reserved: 22, available: 458, reorder_point: 100, unit_cost: 18, unit_price: 79, status: "Healthy" },
  ],

  // ── Movements sub-page ──────────────────────────────────────
  movements: [
    { id: "TX-20981", sku: "SKU-UH-031", product: "USB-C Hub", type: "Adjustment", qty: -5, location: "Main warehouse", reference: "Stock count Dec", user: "T. Seliane", created_at: daysAgo(0.2) },
    { id: "TX-20980", sku: "SKU-WH-001", product: "Wireless Headphones", type: "Sale", qty: -42, location: "Takealot fulfilment", reference: "ORD-001285", user: "System", created_at: daysAgo(0.5) },
    { id: "TX-20979", sku: "SKU-BS-045", product: "Bluetooth Speaker", type: "Transfer", qty: -60, location: "Main warehouse → Amazon FBA", reference: "TRF-0318", user: "N. Dlamini", created_at: daysAgo(0.9) },
    { id: "TX-20978", sku: "SKU-SW-014", product: "Smart Watch Pro", type: "Receipt", qty: 250, location: "Main warehouse", reference: "GRN-5541 · Suppliers Inc", user: "N. Dlamini", created_at: daysAgo(1.4) },
    { id: "TX-20977", sku: "SKU-ME-203", product: "Wireless Mouse", type: "Sale", qty: -14, location: "Retail store", reference: "POS sale #8821", user: "Cashier 2", created_at: daysAgo(1.7) },
    { id: "TX-20976", sku: "SKU-CH-118", product: "Fast Charger 65W", type: "Sale", qty: -36, location: "Amazon FBA", reference: "ORD-001279", user: "System", created_at: daysAgo(2.1) },
    { id: "TX-20975", sku: "SKU-EA-019", product: "In-Ear Earbuds", type: "Adjustment", qty: -9, location: "Takealot fulfilment", reference: "Damaged in transit", user: "T. Seliane", created_at: daysAgo(2.6) },
    { id: "TX-20974", sku: "SKU-PB-010", product: "Power Bank 20 000mAh", type: "Receipt", qty: 300, location: "Amazon FBA", reference: "GRN-5538 · VoltSA", user: "N. Dlamini", created_at: daysAgo(3.2) },
    { id: "TX-20973", sku: "SKU-TB-008", product: "Travel Backpack", type: "Transfer", qty: 40, location: "Main warehouse → Retail store", reference: "TRF-0311", user: "N. Dlamini", created_at: daysAgo(3.9) },
    { id: "TX-20972", sku: "SKU-SC-061", product: "Screen Protector 3-pack", type: "Sale", qty: -85, location: "Retail store", reference: "POS sale #8814", user: "Cashier 1", created_at: daysAgo(4.4) },
    { id: "TX-20971", sku: "SKU-KB-077", product: "Mechanical Keyboard", type: "Receipt", qty: 100, location: "Main warehouse", reference: "GRN-5530 · Keyflow", user: "N. Dlamini", created_at: daysAgo(5.1) },
    { id: "TX-20970", sku: "SKU-UH-031", product: "USB-C Hub", type: "Sale", qty: -28, location: "Main warehouse", reference: "ORD-001262", user: "System", created_at: daysAgo(5.8) },
  ],

  // ── Stocktake sub-page ──────────────────────────────────────
  stocktakes: [
    { id: "ST-0127", location: "Retail store", scope: "Full count", counted: 148, lines: 148, variance: -6, status: "Counting", started_at: daysAgo(0.1), user: "T. Seliane" },
    { id: "ST-0126", location: "Main warehouse", scope: "Cycle count — Bay A", counted: 64, lines: 64, variance: 0, status: "Completed", started_at: daysAgo(2.3), user: "N. Dlamini" },
    { id: "ST-0125", location: "Takealot fulfilment", scope: "Reconciliation", counted: 41, lines: 43, variance: -2, status: "Review", started_at: daysAgo(4.6), user: "T. Seliane" },
    { id: "ST-0124", location: "Amazon FBA", scope: "Cycle count — Bin 12", counted: 30, lines: 30, variance: 0, status: "Completed", started_at: daysAgo(7.2), user: "N. Dlamini" },
  ],
};

export const demoChannels = [
  { id: 1, provider: "Takealot", status: "Connected", capabilities: "Orders, listings, stock and settlements", synced_at: daysAgo(0.003), auto_sync: true },
  { id: 2, provider: "Amazon", status: "Connected", capabilities: "Orders, inventory and financial reports", synced_at: daysAgo(0.008), auto_sync: true },
  { id: 3, provider: "Shopify", status: "Connected", capabilities: "Storefront, products, orders and refunds", synced_at: daysAgo(0.001), auto_sync: true },
  { id: 4, provider: "SHEIN", status: "Action required", capabilities: "Seller authorization pending", synced_at: null, auto_sync: false },
  { id: 5, provider: "Makro", status: "Not connected", capabilities: "Seller API access to be confirmed", synced_at: null, auto_sync: false },
];

export const demoFulfilment = {
  kpis: { ready_to_pick: 42, packing: 16, dispatched: 118, exceptions: 3 },
  queue: [
    { order: "ORD-001283", channel: "Shopify", items: 2, destination: "Maseru", priority: "Normal", stage: "Picking" },
    { order: "ORD-001285", channel: "Takealot", items: 4, destination: "Johannesburg", priority: "High", stage: "Picking" },
    { order: "ORD-001286", channel: "Amazon", items: 1, destination: "Cape Town", priority: "Normal", stage: "Packing" },
    { order: "ORD-001287", channel: "Shopify", items: 3, destination: "Centurion", priority: "Express", stage: "Packing" },
    { order: "ORD-001288", channel: "WooCommerce", items: 2, destination: "Maseru, LS", priority: "Normal", stage: "Packing" },
  ],
};

export const demoSettlements = {
  kpis: { receivable: 184750, settled_month: 426800, unmatched: 14, fees_month: 38420 },
  batches: [
    { id: "STL-2026-012", channel: "Takealot", period: "Dec 2026", gross: 198500, fees: 23750, net: 174750, status: "Reconciled" },
    { id: "STL-2026-011", channel: "Amazon", period: "Dec 2026", gross: 179200, fees: 21400, net: 157800, status: "Reconciled" },
    { id: "STL-2026-010", channel: "Shopify", period: "Dec 2026", gross: 94600, fees: 3800, net: 90800, status: "Reconciled" },
    { id: "STL-2026-009", channel: "SHEIN", period: "Dec 2026", gross: 53800, fees: 7100, net: 46700, status: "Pending" },
  ],
};

export const demoAnalytics = {
  kpis: { gmv: 842000, margin: 24.9, aov: 655, return_rate: 4.2 },
  trend: demoDashboard.sales_trend,
  profitability: [
    { channel: "Shopify", margin: 30 },
    { channel: "Takealot", margin: 28 },
    { channel: "Amazon", margin: 22 },
    { channel: "SHEIN", margin: 20 },
  ],
  top_products: [
    { name: "Wireless Headphones", sku: "SKU-WH-001", units: 312, revenue: 280288, margin: 34 },
    { name: "Smart Watch Pro", sku: "SKU-SW-014", units: 187, revenue: 280313, margin: 29 },
    { name: "Travel Backpack", sku: "SKU-TB-008", units: 164, revenue: 106436, margin: 41 },
    { name: "USB-C Hub", sku: "SKU-UH-031", units: 148, revenue: 59052, margin: 22 },
    { name: "Desk Lamp", sku: "SKU-DL-022", units: 96, revenue: 49920, margin: 31 },
  ],
};

export const demoAutomation = {
  rules: [
    { id: 1, name: "Stock threshold alert", trigger: "When available stock falls below reorder point", action: "Notify inventory manager", active: true, runs: 38, last_run: daysAgo(0.2) },
    { id: 2, name: "Order import workflow", trigger: "When a new marketplace order arrives", action: "Validate, map and reserve stock", active: true, runs: 1284, last_run: daysAgo(0.01) },
    { id: 3, name: "Settlement variance alert", trigger: "When payout differs from expected net", action: "Create finance review task", active: true, runs: 14, last_run: daysAgo(1.2) },
    { id: 4, name: "Low-margin listing warning", trigger: "When channel contribution margin falls below target", action: "Notify commerce manager", active: false, runs: 5, last_run: daysAgo(4.5) },
  ],
};

export const demoAccess_users = {
  counts: { admins: 2, operations: 8, finance: 3 },
  members: [
    { name: "Brilliant Madire", email: "brilliant@company.co.za", role: "Commerce Administrator", scope: "Full access", last_active: daysAgo(0.01), status: "Active" },
    { name: "Operations Team", email: "ops@company.co.za", role: "Commerce Operator", scope: "Orders, inventory, fulfilment", last_active: daysAgo(0.02), status: "Active" },
    { name: "Finance Team", email: "finance@company.co.za", role: "Finance Analyst", scope: "Settlements, analytics", last_active: daysAgo(1), status: "Active" },
    { name: "Store Manager", email: "store@company.co.za", role: "Channel Manager", scope: "Listings, pricing, orders", last_active: daysAgo(2), status: "Pending" },
  ],
};

export const demoSettings = {
  workspace_name: "Brilliant Retail Group",
  currency: "ZAR",
  timezone: "Africa/Maseru",
  sync_policy: [
    { key: "Order polling interval", value: "5 minutes" },
    { key: "Inventory sync interval", value: "5 minutes" },
    { key: "Product sync interval", value: "30 minutes" },
    { key: "Failed sync retry", value: "Exponential backoff" },
  ],
};
