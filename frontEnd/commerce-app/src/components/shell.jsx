/** shell.jsx — Application shell: collapsible sidebar, glass topbar,
 *  ⌘K command palette, toast stack. */

import { useEffect, useMemo, useState } from "react";
import { NavLink, useNavigate, useLocation } from "react-router-dom";
import {
  LayoutDashboard, ShoppingBag, Package, Boxes, Store, Truck,
  Wallet, ChartLine, Sparkles, UsersRound, Settings2, Bell,
  Search, PanelLeftClose, PanelLeftOpen, LogOut, RefreshCw, ChevronDown,
  Tags, Receipt, ShieldCheck, Scale,
} from "lucide-react";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import { ToastStack } from "./ui.jsx";
import { initials } from "../utils/format.js";

const NAV_SECTIONS = [
  {
    label: "Commerce",
    items: [
      { to: "/", label: "Command Centre", icon: LayoutDashboard, end: true },
      { to: "/orders", label: "Orders", icon: ShoppingBag },
      { to: "/catalogue", label: "Products & Catalogue", icon: Package },
      {
        to: "/inventory",
        label: "Inventory",
        icon: Boxes,
        // Expandable sub-pages — only the essential inventory screens.
        children: [
          { to: "/inventory", label: "Overview", end: true },
          { to: "/inventory/items", label: "Stock Items" },
          { to: "/inventory/movements", label: "Movements" },
          { to: "/inventory/stocktake", label: "Stocktake" },
        ],
      },
      {
        to: "/channels",
        label: "Sales Channels",
        icon: Store,
        // Phase 3 — connector engine screens.
        children: [
          { to: "/channels", label: "Connections", end: true },
          { to: "/channels/sync-monitor", label: "Sync monitor" },
          { to: "/channels/webhooks", label: "Webhook events" },
        ],
      },
      {
        to: "/fulfilment",
        label: "Fulfilment",
        icon: Truck,
        // Phase 5 — operations engine screens.
        children: [
          { to: "/fulfilment", label: "Operations board", end: true },
          { to: "/fulfilment/returns", label: "Returns & refunds" },
        ],
      },
      { to: "/pricing", label: "Pricing", icon: Tags },
    ],
  },
  {
    label: "Financial intelligence",
    items: [
      { to: "/settlements", label: "Settlements", icon: Wallet },
      { to: "/finance/fees", label: "Transactions & Fees", icon: Receipt },
      { to: "/finance/reconciliation", label: "Reconciliation", icon: ShieldCheck },
      { to: "/finance/profitability", label: "Profitability", icon: Scale },
      { to: "/analytics", label: "Analytics", icon: ChartLine },
    ],
  },
  {
    label: "Administration",
    items: [
      { to: "/automation", label: "Automation", icon: Sparkles },
      { to: "/access", label: "Users & Access", icon: UsersRound },
      { to: "/settings", label: "Settings", icon: Settings2 },
    ],
  },
];

function NavButton({ item, collapsed }) {
  const Icon = item.icon;
  return (
    <NavLink
      to={item.to}
      end={item.end}
      className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}
      title={collapsed ? item.label : undefined}
    >
      <span className="nav-ico">
        <Icon size={17} strokeWidth={1.9} />
      </span>
      <span className="nav-label">{item.label}</span>
      {item.badge ? <span className="nav-badge">{item.badge}</span> : null}
    </NavLink>
  );
}

/** Nav group with expandable / collapsible children (Inventory). */
function NavGroup({ item, collapsed }) {
  const Icon = item.icon;
  const navigate = useNavigate();
  const location = useLocation();

  // The group is "active" when any of its children match the URL.
  const childActive = location.pathname === item.to ||
    (item.children || []).some((c) =>
      c.end ? location.pathname === c.to : location.pathname.startsWith(c.to)
    );

  // Auto-expand while the user is inside the group; collapse when they leave.
  const [open, setOpen] = useState(childActive);
  useEffect(() => {
    if (childActive) setOpen(true);
    else setOpen(false);
  }, [childActive]);

  function onHeaderClick(e) {
    e.preventDefault();
    if (collapsed) {
      navigate(item.to);
      return;
    }
    // Chevron = expand/collapse only; label/icon = expand + open the page.
    if (e.target.closest(".nav-chevron")) {
      setOpen((v) => !v);
      return;
    }
    setOpen(true);
    navigate(item.to);
  }

  return (
    <div className={`nav-group ${open ? "open" : ""} ${childActive ? "active" : ""}`}>
      <a
        href={item.to}
        onClick={onHeaderClick}
        className={`nav-item ${childActive ? "active" : ""}`}
        title={collapsed ? item.label : undefined}
      >
        <span className="nav-ico">
          <Icon size={17} strokeWidth={1.9} />
        </span>
        <span className="nav-label">{item.label}</span>
        {item.badge ? <span className="nav-badge">{item.badge}</span> : null}
        <span className="nav-chevron">
          <ChevronDown size={14} />
        </span>
      </a>
      {!collapsed && (
        <div className="nav-children">
          {(item.children || []).map((c) => (
            <NavLink
              key={c.to}
              to={c.to}
              end={c.end}
              className={({ isActive }) => `nav-child ${isActive ? "active" : ""}`}
            >
              <span className="child-dot" />
              {c.label}
            </NavLink>
          ))}
        </div>
      )}
    </div>
  );
}

// ── Command palette (Ctrl/Cmd + K) ─────────────────────────────
function CommandPalette({ open, onClose }) {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);

  const all = useMemo(
    () =>
      NAV_SECTIONS.flatMap((s) =>
        s.items.flatMap((i) => {
          const row = { ...i, section: s.label };
          return i.children ? [row, ...i.children.map((c) => ({ ...c, icon: i.icon, section: s.label }))]
            : [row];
        })
      ),
    []
  );

  const results = useMemo(() => {
    const t = q.trim().toLowerCase();
    if (!t) return all;
    return all.filter((i) => `${i.label} ${i.section}`.toLowerCase().includes(t));
  }, [q, all]);

  useEffect(() => setSel(0), [q]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setSel((s) => Math.min(s + 1, results.length - 1));
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setSel((s) => Math.max(s - 1, 0));
      }
      if (e.key === "Enter" && results[sel]) {
        navigate(results[sel].to);
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, results, sel, navigate, onClose]);

  if (!open) return null;
  return (
    <div className="cmdk-overlay" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="cmdk">
        <input
          autoFocus
          className="cmdk-input"
          placeholder="Search workspaces — orders, inventory, settlements…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <div className="cmdk-list">
          {results.length === 0 && (
            <div style={{ padding: 18, color: "var(--muted-2)", textAlign: "center", fontSize: 13 }}>
              Nothing matches “{q}”
            </div>
          )}
          {results.map((r, i) => {
            const Icon = r.icon;
            return (
              <div
                key={r.to}
                className={`cmdk-item ${i === sel ? "sel" : ""}`}
                onMouseEnter={() => setSel(i)}
                onClick={() => {
                  navigate(r.to);
                  onClose();
                }}
              >
                <span className="nav-ico">
                  <Icon size={16} />
                </span>
                {r.label}
                <span style={{ marginLeft: "auto", fontSize: 10.5, color: "var(--muted-2)" }}>
                  {r.section}
                </span>
              </div>
            );
          })}
        </div>
        <div className="cmdk-hint">
          ↑↓ navigate · Enter open · Esc close
        </div>
      </div>
    </div>
  );
}

// ── Shell ───────────────────────────────────────────────────────
export function Shell({ children }) {
  const [collapsed, setCollapsed] = useState(false);
  const [cmdk, setCmdk] = useState(false);
  const { company, user, role, isRetail, resolvedFrom } = useCommerce();
  const navigate = useNavigate();
  const location = useLocation();

  useEffect(() => {
    const onKey = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdk((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const crumb = useMemo(() => {
    for (const s of NAV_SECTIONS) {
      for (const i of s.items) {
        if (i.to === location.pathname) return i.label;
        for (const c of i.children || []) {
          if (c.to === location.pathname) return `${i.label} · ${c.label}`;
        }
      }
    }
    if (location.pathname.startsWith("/inventory")) return "Inventory";
    if (location.pathname.startsWith("/channels")) return "Sales Channels";
    if (location.pathname.startsWith("/finance")) return "Financial intelligence";
    return "Command Centre";
  }, [location.pathname]);

  const userName = user?.first_name
    ? `${user.first_name} ${user.last_name || ""}`.trim()
    : user?.email?.split("@")[0] || "Commerce user";
  const roleLabel = role ? role.replace(/_/g, " ") : "Commerce workspace";

  function signOut() {
    if (typeof window.clearCommerceFsToken === "function") window.clearCommerceFsToken();
    sessionStorage.clear();
    window.location.replace(
      (import.meta.env.VITE_FINSAGE_SIGNIN_URL || "/signin.html") +
        "?reason=signed_out"
    );
  }

  return (
    <div className={`capp ${collapsed ? "nav-collapsed" : ""}`}>
      <div className="orbs" aria-hidden>
        <div className="orb orb-1" />
        <div className="orb orb-2" />
        <div className="orb orb-3" />
      </div>

      <aside className="sidebar">
        <div className="brand">
          <div className="brand-logo">F</div>
          <div className="brand-text">
            <div className="brand-name">FinSage Commerce</div>
            <div className="brand-sub">Commerce workspace</div>
          </div>
        </div>

        <div className="workspace-chip" title={company?.name || "Workspace"}>
          <small>Active workspace</small>
          <b>{company?.name || "Your company"} ▾</b>
        </div>

        <div className="nav-scroll">
          {NAV_SECTIONS.map((section) => (
            <div key={section.label}>
              <div className="nav-section-label">{section.label}</div>
              {section.items.map((item) =>
                item.children ? (
                  <NavGroup key={item.to} item={item} collapsed={collapsed} />
                ) : (
                  <NavButton key={item.to} item={item} collapsed={collapsed} />
                )
              )}
            </div>
          ))}
        </div>

        <div className="side-footer">
          <div className="profile-row">
            <div className="avatar">{initials(userName)}</div>
            <div className="profile-text" style={{ minWidth: 0 }}>
              <div className="profile-name">{userName}</div>
              <div className="profile-role">{roleLabel}</div>
            </div>
            <button
              className="icon-btn"
              style={{ marginLeft: "auto", padding: 7 }}
              onClick={signOut}
              title="Sign out"
            >
              <LogOut size={14} />
            </button>
          </div>
        </div>
      </aside>

      <div className="main-col">
        <header className="topbar">
          <div className="topbar-left">
            <button
              className="icon-btn nav-collapse-btn"
              onClick={() => setCollapsed((v) => !v)}
              title={collapsed ? "Expand navigation" : "Collapse navigation"}
            >
              {collapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
            </button>
            <div className="crumbs">
              FinSage / <b>{crumb}</b>
            </div>
          </div>

          <div className="topbar-actions">
            {resolvedFrom ? (
              <span
                className="pill"
                title={`Your session pointed at company #${resolvedFrom}, which is not available — FinSage resolved your account to this company instead.`}
              >
                Resolved: {company?.name || "your company"}
              </span>
            ) : null}
            <span className="pill">
              <span className="pulse-dot" />
              {isRetail ? "Retail workspace" : "Workspace"}
            </span>
            <button className="icon-btn" onClick={() => setCmdk(true)} title="Search (Ctrl+K)">
              <Search size={15} />
            </button>
            <button className="icon-btn" title="Refresh workspace data" onClick={() => window.dispatchEvent(new Event("fs-commerce-refresh"))}>
              <RefreshCw size={15} />
            </button>
            <button className="icon-btn" title="Notifications">
              <Bell size={15} />
              <span className="dot-alert" />
            </button>
          </div>
        </header>

        <main className="content" key={location.pathname}>
          <div className="page-max page-enter">{children}</div>
        </main>
      </div>

      <CommandPalette open={cmdk} onClose={() => setCmdk(false)} />
      <ToastStack />
    </div>
  );
}
