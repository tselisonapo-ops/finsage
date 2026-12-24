/** ui.jsx — Commerce UI primitives (dark design system). */

import { useEffect, useRef, useState, useCallback } from "react";
import { createPortal } from "react-dom";
import { X, Search, Inbox, CheckCircle2, AlertTriangle, XCircle, Info } from "lucide-react";
import { statusVariant } from "../utils/format.js";

// ── Tag ─────────────────────────────────────────────────────────
export function Tag({ children, variant }) {
  const v = variant || statusVariant(typeof children === "string" ? children : "");
  return <span className={`tag ${v}`}>{children}</span>;
}

// ── Stat card (KPI) ─────────────────────────────────────────────
export function CountUp({ value, format = (v) => v.toLocaleString(), duration = 900 }) {
  const [display, setDisplay] = useState(0);
  const prev = useRef(0);
  const raf = useRef(null);

  useEffect(() => {
    const from = prev.current || 0;
    const to = Number(value || 0);
    const start = performance.now();
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

    if (reduced || from === to) {
      setDisplay(to);
      prev.current = to;
      return;
    }

    const tick = (t) => {
      const p = Math.min(1, (t - start) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      setDisplay(from + (to - from) * eased);
      if (p < 1) raf.current = requestAnimationFrame(tick);
      else prev.current = to;
    };
    raf.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf.current);
  }, [value, duration]);

  return <>{format(display)}</>;
}

export function Stat({ label, value, icon, tone = "", sub, trend, format, index = 0 }) {
  const trendClass = trend == null ? "flat" : trend >= 0 ? "up" : "down";
  return (
    <div className="card hover rise" style={{ "--i": index }}>
      <div className="stat-top">
        <span>{label}</span>
        {icon ? <span className={`stat-icon ${tone}`}>{icon}</span> : null}
      </div>
      <div className="stat-value">
        {format ? <CountUp value={value} format={format} /> : <CountUp value={value} />}
      </div>
      <div className="stat-top" style={{ justifyContent: "space-between" }}>
        <span className="muted" style={{ color: "var(--muted-2)", fontSize: 11 }}>{sub}</span>
        {trend != null && (
          <span className={`trend ${trendClass}`}>
            {trend >= 0 ? "↑" : "↓"} {Math.abs(trend).toFixed(1)}%
          </span>
        )}
      </div>
    </div>
  );
}

// ── Card ────────────────────────────────────────────────────────
export function Card({ title, sub, action, children, className = "", hover = true, style }) {
  return (
    <div className={`card ${hover ? "hover" : ""} ${className}`} style={style}>
      {(title || action) && (
        <div className="cardhead">
          <div>
            <h3>{title}</h3>
            {sub && <div className="sub">{sub}</div>}
          </div>
          {action}
        </div>
      )}
      {children}
    </div>
  );
}

// ── Inputs ──────────────────────────────────────────────────────
export function SearchInput({ value, onChange, placeholder = "Search…", width = 240 }) {
  return (
    <div style={{ position: "relative", width }}>
      <Search
        size={15}
        style={{
          position: "absolute", left: 11, top: "50%", transform: "translateY(-50%)",
          color: "#6f89a4", pointerEvents: "none",
        }}
      />
      <input
        className="field"
        style={{ paddingLeft: 32, width: "100%" }}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    </div>
  );
}

export function Select({ value, onChange, options, width = 170 }) {
  return (
    <select className="field" style={{ width }} value={value} onChange={(e) => onChange(e.target.value)}>
      {options.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </select>
  );
}

// ── Table ───────────────────────────────────────────────────────
export function Table({ columns, rows, keyField = "id", onRowClick, empty = "No records found" }) {
  if (!rows?.length) {
    return (
      <div className="empty">
        <Inbox size={34} />
        <b>{empty}</b>
        <span style={{ fontSize: 12 }}>Try adjusting filters or search.</span>
      </div>
    );
  }
  return (
    <div className="tablewrap">
      <table>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key} className={c.num ? "num" : ""} style={{ width: c.width }}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr
              key={r[keyField] ?? i}
              onClick={onRowClick ? () => onRowClick(r) : undefined}
              style={{ cursor: onRowClick ? "pointer" : "default" }}
            >
              {columns.map((c) => (
                <td key={c.key} className={c.num ? "num" : ""}>
                  {c.render ? c.render(r, i) : r[c.key] ?? "—"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ── Drawer ──────────────────────────────────────────────────────
export function Drawer({ open, onClose, title, sub, children, footer }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e) => e.key === "Escape" && onClose?.();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <>
      <div className="drawer-overlay" onClick={onClose} />
      <aside className="drawer-panel">
        <div className="drawer-head">
          <div>
            <h3 style={{ margin: 0, fontSize: 16 }}>{title}</h3>
            {sub && <div style={{ color: "var(--muted-2)", fontSize: 12, marginTop: 3 }}>{sub}</div>}
          </div>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>
        <div className="drawer-body">{children}</div>
        {footer && <div className="drawer-foot">{footer}</div>}
      </aside>
    </>
  );
}

// ── Modal ───────────────────────────────────────────────────────
// Rendered through a portal to document.body: position:fixed anchors to
// the VIEWPORT, never to a transformed/scrolled ancestor — so the card
// can never be pushed above the top edge (which used to hide the first
// provider rows in the connection wizard). The overlay itself scrolls
// and the card is top-anchored with a safe margin, so tall content
// always starts below the header and scrolls inside the card.
export function Modal({ open, onClose, title, sub, children, footer, size = "" }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e) => e.key === "Escape" && onClose?.();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return createPortal(
    <div className="modal-overlay" onClick={(e) => e.target === e.currentTarget && onClose?.()}>
      <div className={`modal-card ${size}`}>
        <div className="modal-head">
          <div>
            <h3 style={{ margin: 0, fontSize: 16 }}>{title}</h3>
            {sub && <div style={{ color: "var(--muted-2)", fontSize: 12, marginTop: 3 }}>{sub}</div>}
          </div>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>,
    document.body
  );
}

// ── Toasts ──────────────────────────────────────────────────────
let toastId = 0;
const toastListeners = new Set();
let toastStack = [];

export function toast(message, kind = "ok") {
  const id = ++toastId;
  toastStack = [...toastStack, { id, message, kind }];
  toastListeners.forEach((fn) => fn(toastStack));
  setTimeout(() => {
    toastStack = toastStack.filter((t) => t.id !== id);
    toastListeners.forEach((fn) => fn(toastStack));
  }, 3400);
}

export function ToastStack() {
  const [items, setItems] = useState(toastStack);
  useEffect(() => {
    const fn = (next) => setItems([...next]);
    toastListeners.add(fn);
    return () => toastListeners.delete(fn);
  }, []);
  if (!items.length) return null;
  const icons = { ok: <CheckCircle2 size={16} />, warn: <AlertTriangle size={16} />, error: <XCircle size={16} />, info: <Info size={16} /> };
  return (
    <div className="toast-stack">
      {items.map((t) => (
        <div key={t.id} className={`toast ${t.kind}`}>
          {icons[t.kind] || icons.ok}
          {t.message}
        </div>
      ))}
    </div>
  );
}

// ── Skeletons ───────────────────────────────────────────────────
export function Skeleton({ h = 16, w = "100%", style }) {
  return <div className="skel" style={{ height: h, width: w, ...style }} />;
}

export function StatsSkeleton({ count = 4 }) {
  return (
    <div className="grid cols-4" style={{ marginBottom: 18 }}>
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="card" style={{ minHeight: 118 }}>
          <Skeleton h={12} w="40%" />
          <Skeleton h={26} w="60%" style={{ marginTop: 16 }} />
          <Skeleton h={10} w="35%" style={{ marginTop: 12 }} />
        </div>
      ))}
    </div>
  );
}

export function TableSkeleton({ rows = 5 }) {
  return (
    <div className="card">
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} h={38} style={{ marginBottom: 8 }} />
      ))}
    </div>
  );
}

// ── Progress bar row ────────────────────────────────────────────
export function BarRow({ label, value, display, tone = "" }) {
  return (
    <div className="barline">
      <label>{label}</label>
      <div className="bar">
        <i className={tone} style={{ width: `${Math.min(100, Math.max(2, value))}%` }} />
      </div>
      <b>{display ?? `${value}%`}</b>
    </div>
  );
}

// ── Toggle ──────────────────────────────────────────────────────
export function Toggle({ checked, onChange, label }) {
  return (
    <label className="switch" title={label}>
      <input type="checkbox" checked={checked} onChange={(e) => onChange?.(e.target.checked)} />
      <span className="track" />
      <span className="thumb" />
    </label>
  );
}

// ── Page header ─────────────────────────────────────────────────
export function PageHead({ kicker, title, desc, actions }) {
  return (
    <div className="pagehead">
      <div>
        <div className="eyebrow">{kicker}</div>
        <h1>{title}</h1>
        {desc && <p>{desc}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}

// ── Hook: async data with loading + error ───────────────────────
export function useAsync(fn, deps = []) {
  const [state, setState] = useState({ loading: true, data: null, error: null });
  const reload = useCallback(() => {
    setState((s) => ({ ...s, loading: true, error: null }));
    fn()
      .then((data) => setState({ loading: false, data, error: null }))
      .catch((error) => setState({ loading: false, data: null, error }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(() => {
    reload();
  }, [reload]);
  return { ...state, reload };
}
