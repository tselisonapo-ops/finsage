/** Formatting helpers — currency, dates, numbers, statuses. */

export function money(value, currency = "ZAR") {
  const n = Number(value || 0);
  try {
    return new Intl.NumberFormat("en-ZA", {
      style: "currency",
      currency,
      maximumFractionDigits: 2,
    }).format(n);
  } catch {
    return `${currency} ${n.toLocaleString("en-ZA", { minimumFractionDigits: 2 })}`;
  }
}

export function moneyShort(value, currency = "ZAR") {
  const n = Number(value || 0);
  const abs = Math.abs(n);
  const symbol = currency === "ZAR" ? "R " : `${currency} `;
  if (abs >= 1_000_000) return `${symbol}${(n / 1_000_000).toFixed(abs >= 10_000_000 ? 0 : 1)}m`;
  if (abs >= 1_000) return `${symbol}${(n / 1_000).toFixed(abs >= 10_000 ? 0 : 1)}k`;
  return `${symbol}${n.toFixed(0)}`;
}

export function num(value, digits = 0) {
  return Number(value || 0).toLocaleString("en-ZA", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function pct(value, digits = 1) {
  const n = Number(value || 0);
  return `${n > 0 ? "+" : ""}${n.toFixed(digits)}%`;
}

export function fmtDate(value) {
  if (!value) return "—";
  const d = new Date(value);
  if (isNaN(d)) return String(value);
  return d.toLocaleDateString("en-ZA", { day: "2-digit", month: "short", year: "numeric" });
}

export function fmtDateTime(value) {
  if (!value) return "—";
  const d = new Date(value);
  if (isNaN(d)) return String(value);
  return d.toLocaleString("en-ZA", {
    day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
  });
}

export function timeAgo(value) {
  if (!value) return "—";
  const d = new Date(value);
  const diff = Math.floor((Date.now() - d.getTime()) / 1000);
  if (diff < 60) return "just now";
  if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} hr ago`;
  if (diff < 604800) return `${Math.floor(diff / 86400)} d ago`;
  return fmtDate(value);
}

export function initials(name = "") {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0].toUpperCase())
    .join("");
}

/** Map a raw status string to a tag variant used by <Tag/>. */
export function statusVariant(status = "") {
  const s = String(status).toLowerCase();
  if (["paid", "connected", "reconciled", "completed", "active", "approved", "delivered", "posted", "synced", "resolved"].includes(s)) return "ok";
  if (["shipped", "dispatched", "in transit", "processing", "published", "running"].includes(s)) return "info";
  if (["pending", "processing", "action required", "awaiting approval", "low stock", "draft", "queued", "unmatched"].includes(s)) return "pending";
  if (["cancelled", "canceled", "failed", "error", "rejected", "out of stock", "disconnected", "expired"].includes(s)) return "bad";
  if (["paused", "archived", "inactive", "untracked", "not stocked"].includes(s)) return "neutral";
  return "info";
}

export function channelInitial(provider = "") {
  const p = String(provider).toLowerCase();
  if (p.includes("takealot")) return "T";
  if (p.includes("amazon")) return "a";
  if (p.includes("shopify")) return "S";
  if (p.includes("shein")) return "SH";
  if (p.includes("makro")) return "M";
  if (p.includes("woocommerce") || p.includes("woo")) return "W";
  if (p.includes("ebay")) return "e";
  if (p.includes("pos")) return "POS";
  return (provider[0] || "?").toUpperCase();
}
