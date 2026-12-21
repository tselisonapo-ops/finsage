import {
  Bell,
  Building2,
  CheckSquare,
  WalletCards,
  ChevronDown,
  CircleDollarSign,
  ClipboardCheck,
  FileCheck2,
  FileText,
  LayoutDashboard,
  ListTodo,
  LogOut,
  PanelLeftClose,
  PanelLeftOpen,
  ReceiptText,
  ScanSearch,
  Settings,
  ShieldCheck,
  ShoppingCart,
  TriangleAlert,
  Users,
  Warehouse,
  ArrowLeftRight,
  MessageSquare,
  Briefcase,
  CalendarClock,
  Clock,
  FileSignature,
} from "lucide-react";

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  clearSession,
  hasPermission,
  hasPageAccess,
} from "../api/api";

export default function Shell({
  session,
  active = "dashboard",
  children,
}) {
  const nav = useNavigate();

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

  // ============================================================
  // ACCESS LEVEL — FinSage Nexus full vs self-service
  //
  // Members WITHOUT a FinSage accounting role (the practitioner-suite
  // users who never touch FinSage Accounting) sign in at the
  // self-service level. Their Nexus is deliberately tiny: their own
  // Requests page and HR > My Self-Service. Everything else in the
  // sidebar is hidden for them, and the routes they could still type
  // by hand are redirected in App.jsx / guarded by the backend.
  // ============================================================

  const selfService =
    session?.self_service === true ||
    session?.ops_access_level === "self_service";

  // ============================================================
  // PAGE ACCESS — hide what this member cannot open
  //
  // The backend resolves a page map (`session.nav`) per sign-in;
  // hasPageAccess falls back to the effective permission set for
  // older sessions. Every sidebar entry below is filtered through
  // it, so a member only sees the pages they can actually reach.
  // ============================================================

  const can = pageKey => hasPageAccess(session, pageKey);

  // ============================================================
  // DUTY SPLIT — HR Office vs Payroll Administrator
  // ============================================================

  const canViewEmployees = can("hr_directory");
  const canViewLeave = can("hr_leave");
  const canViewAttendance = can("hr_attendance");
  const canViewPayroll = can("hr_payroll");

  // ============================================================
  // FINANCE / WAREHOUSE VISIBILITY — sections with no reachable
  // child are hidden entirely.
  // ============================================================

  const financeOverviewVisible = can("finance");
  const financeMyWorkVisible = can("finance_my_work");
  const financeVouchersVisible = can("finance_payment_vouchers");
  const financePayablesVisible = can("finance_payables");
  const financeVisible =
    financeOverviewVisible ||
    financeMyWorkVisible ||
    financeVouchersVisible ||
    financePayablesVisible;

  const inventoryDashboardVisible = can("inventory");
  const warehousesVisible = can("warehouses");
  const movementsVisible = can("stock_movements");
  const stocktakeVisible = can("stocktake");
  const warehouseVisible =
    inventoryDashboardVisible ||
    warehousesVisible ||
    movementsVisible ||
    stocktakeVisible;

  // ============================================================
  // FINANCE STATE
  // ============================================================

  const payablesActive =
    active?.startsWith("payables-") ||
    active === "payment-vouchers";

  const [payablesOpen, setPayablesOpen] = useState(payablesActive);

  const financeActive =
    active === "finance" ||
    active === "finance-overview" ||
    active === "finance-my-work" ||
    active === "payment-vouchers" ||
    payablesActive;

  // Finance stays COLLAPSED by default. It only auto-expands when a
  // Finance page is active (same pattern as HR/Payables) so the active
  // sub-item remains visible; the user can still toggle it freely.
  const [financeOpen, setFinanceOpen] = useState(Boolean(financeActive));

  // ============================================================
  // WAREHOUSE / INVENTORY STATE
  // ============================================================

  const warehouseActive =
    active === "inventory" ||
    active === "inventory-dashboard" ||
    active === "warehouses" ||
    active === "stock-movements" ||
    active === "stocktake";

  // Warehouse stays COLLAPSED by default; auto-expands only when a
  // warehouse/inventory page is active (same pattern as HR/Payables).
  const [warehouseOpen, setWarehouseOpen] = useState(
    Boolean(warehouseActive),
  );

  // ============================================================
  // HR STATE
  // ============================================================

  const hrActive =
    active === "hr" ||
    active === "hr-dashboard" ||
    active === "hr-directory" ||
    active === "hr-leave" ||
    active === "hr-attendance" ||
    active === "hr-self-service" ||
    active === "hr-payroll";

  const [hrOpen, setHrOpen] = useState(Boolean(hrActive));
  // Auto-expand HR section when an HR page is active so the user can see
  // which sub-item they're on.

  // ============================================================
  // MAIN WORKSPACE ITEMS
  // ============================================================

  // [pageKey, icon, label, path] — pageKey is the backend `nav` key.
  const items = [
    ["dashboard", LayoutDashboard, "Overview", "/"],
    ["people", Users, "People", "/people"],
    ["requests", FileText, "Requests", "/requests"],
    ["approvals", CheckSquare, "Approvals", "/approvals"],
    ["procurement", ShoppingCart, "Procurement", "/procurement"],
    ["inquiries", MessageSquare, "Inquiries", "/inquiries"],
    ["budget", WalletCards, "Budget control", "/budget"],
    ["organisation", Building2, "Organisation", "/organisation"],
    ["governance", ShieldCheck, "Governance", "/governance"],
    ["settings", Settings, "Settings", "/settings"],
  ];

  // Permission-driven: only pages this member can open are shown.
  // Self-service members keep Requests + My Self-Service only.
  const visibleItems = selfService
    ? items.filter(([key]) => key === "requests")
    : items.filter(([key]) => can(key));

  const topItems = visibleItems.slice(0, 5);
  const bottomItems = visibleItems.slice(5);

  // ============================================================
  // LOGOUT
  // ============================================================

  function logout() {
    clearSession();
    nav("/signin", { replace: true });
  }

  // ============================================================
  // RENDER
  // ============================================================

  return (
    <div
      className={`app-shell ${
        sidebarCollapsed ? "sidebar-collapsed" : ""
      }`}
    >
      <aside
        className={`sidebar ${
          sidebarCollapsed ? "collapsed" : ""
        }`}
      >

        {/* ======================================================
            BRAND
        ====================================================== */}

        <div className="brand sidebar-brand-row">
          <div className="brand-mark">F</div>

          {!sidebarCollapsed && (
            <div className="sidebar-brand-copy">
              <strong>FinSage Nexus</strong>
              <small>by FinSphere</small>
            </div>
          )}

          <button
            type="button"
            className="sidebar-collapse-btn"
            onClick={() =>
              setSidebarCollapsed(value => !value)
            }
            title={
              sidebarCollapsed
                ? "Expand sidebar"
                : "Collapse sidebar"
            }
            aria-label={
              sidebarCollapsed
                ? "Expand sidebar"
                : "Collapse sidebar"
            }
          >
            {sidebarCollapsed ? (
              <PanelLeftOpen size={17} />
            ) : (
              <PanelLeftClose size={17} />
            )}
          </button>
        </div>

        {/* ======================================================
            NAVIGATION
        ====================================================== */}

        <nav>
          {!sidebarCollapsed && (
            <span className="nav-label">WORKSPACE</span>
          )}

          {/* ----------------------------------------------------
              WORKSPACE
          ---------------------------------------------------- */}

          {topItems.map(
            ([key, Icon, label, path]) => (
              <button
                key={key}
                type="button"
                title={
                  sidebarCollapsed
                    ? label
                    : undefined
                }
                className={`nav-item ${
                  active === key ? "active" : ""
                }`}
                onClick={() => nav(path)}
              >
                <Icon size={18} />
                <span>{label}</span>
              </button>
            )
          )}

          {/* ====================================================
              HR
          ==================================================== */}

          <div
            className={`nav-section ${
              hrOpen ? "open" : ""
            }`}
          >
            <button
              type="button"
              title={
                sidebarCollapsed
                  ? "HR"
                  : undefined
              }
              className={`nav-item nav-parent ${
                hrActive ? "active" : ""
              }`}
              onClick={() => {
                if (sidebarCollapsed) {
                  nav("/hr");
                  return;
                }

                setHrOpen(open => !open);
              }}
            >
              <Briefcase size={18} />

              {!sidebarCollapsed && (
                <>
                  <span>HR</span>

                  <ChevronDown
                    size={15}
                    className={`nav-chevron ${
                      hrOpen ? "open" : ""
                    }`}
                  />
                </>
              )}
            </button>

            <div
              className={`nav-collapse ${
                hrOpen && !sidebarCollapsed
                  ? "open"
                  : ""
              }`}
            >
              <div className="nav-children">

                {can("hr") && (
                  <button
                    type="button"
                    className={`nav-sub-item ${
                      active === "hr-dashboard" || active === "hr"
                        ? "active"
                        : ""
                    }`}
                    onClick={() => nav("/hr")}
                  >
                    <LayoutDashboard size={15} />
                    <span>HR Overview</span>
                  </button>
                )}

                {can("hr_directory") && (
                  <button
                    type="button"
                    className={`nav-sub-item ${
                      active === "hr-directory"
                        ? "active"
                        : ""
                    }`}
                    onClick={() => nav("/hr/directory")}
                  >
                    <Users size={15} />
                    <span>Employees</span>
                  </button>
                )}

                {can("hr_leave") && (
                  <button
                    type="button"
                    className={`nav-sub-item ${
                      active === "hr-leave"
                        ? "active"
                        : ""
                    }`}
                    onClick={() => nav("/hr/leave")}
                  >
                    <FileText size={15} />
                    <span>Leave Requests</span>
                  </button>
                )}

                {can("hr_attendance") && (
                  <button
                    type="button"
                    className={`nav-sub-item ${
                      active === "hr-attendance"
                        ? "active"
                        : ""
                    }`}
                    onClick={() => nav("/hr/attendance")}
                  >
                    <Clock size={15} />
                    <span>Attendance</span>
                  </button>
                )}

                <button
                  type="button"
                  className={`nav-sub-item ${
                    active === "hr-self-service"
                      ? "active"
                      : ""
                  }`}
                  onClick={() => nav("/hr/self-service")}
                >
                  <CalendarClock size={15} />
                  <span>My Self-Service</span>
                </button>

                {can("hr_payroll") && (
                  <button
                    type="button"
                    className={`nav-sub-item ${
                      active === "hr-payroll"
                        ? "active"
                        : ""
                    }`}
                    onClick={() => nav("/hr/payroll")}
                  >
                    <FileSignature size={15} />
                    <span>Payroll Workspace</span>
                  </button>
                )}

              </div>
            </div>
          </div>

          {/* ====================================================
              FINANCE
          ==================================================== */}

          {financeVisible && (
          <div
            className={`nav-section ${
              financeOpen ? "open" : ""
            }`}
          >
            <button
              type="button"
              title={
                sidebarCollapsed
                  ? "Finance"
                  : undefined
              }
              className={`nav-item nav-parent ${
                financeActive ? "active" : ""
              }`}
              onClick={() => {
                if (sidebarCollapsed) {
                  nav("/finance");
                  return;
                }

                setFinanceOpen(open => !open);
              }}
            >
              <WalletCards size={18} />

              {!sidebarCollapsed && (
                <>
                  <span>Finance</span>

                  <ChevronDown
                    size={15}
                    className={`nav-chevron ${
                      financeOpen ? "open" : ""
                    }`}
                  />
                </>
              )}
            </button>

            <div
              className={`nav-collapse ${
                financeOpen && !sidebarCollapsed
                  ? "open"
                  : ""
              }`}
            >
              <div className="nav-children">

                {financeOverviewVisible && (
                <button
                  type="button"
                  className={`nav-sub-item ${
                    active === "finance-overview"
                      ? "active"
                      : ""
                  }`}
                  onClick={() => nav("/finance")}
                >
                  <CircleDollarSign size={15} />
                  <span>Overview</span>
                </button>
                )}

                {financeMyWorkVisible && (
                <button
                  type="button"
                  className={`nav-sub-item ${
                    active === "finance-my-work"
                      ? "active"
                      : ""
                  }`}
                  onClick={() =>
                    nav("/finance/my-work")
                  }
                >
                  <ListTodo size={15} />
                  <span>My Work</span>
                </button>
                )}

                {financeVouchersVisible && (
                <button
                  type="button"
                  className={`nav-sub-item ${
                    active === "payment-vouchers"
                      ? "active"
                      : ""
                  }`}
                  onClick={() =>
                    nav(
                      "/finance/payables/payment-vouchers"
                    )
                  }
                >
                  <ClipboardCheck size={15} />
                  <span>Payment Vouchers</span>
                </button>
                )}

                {/* PAYABLES */}

                {financePayablesVisible && (
                <div
                  className={`nav-sub-group ${
                    payablesOpen ? "open" : ""
                  }`}
                >
                  <button
                    type="button"
                    className={`nav-sub-group-title ${
                      payablesActive ? "active" : ""
                    }`}
                    onClick={() =>
                      setPayablesOpen(open => !open)
                    }
                  >
                    <ReceiptText size={15} />
                    <span>Payables</span>

                    <ChevronDown
                      size={13}
                      className={`nav-group-chevron ${
                        payablesOpen ? "open" : ""
                      }`}
                    />
                  </button>

                  <div
                    className={`nav-sub-collapse ${
                      payablesOpen ? "open" : ""
                    }`}
                  >
                    <div className="nav-sub-group-items">

                      <button
                        type="button"
                        className={`nav-sub-item nested ${
                          active === "payables-invoices"
                            ? "active"
                            : ""
                        }`}
                        onClick={() =>
                          nav(
                            "/finance/payables/invoices"
                          )
                        }
                      >
                        <FileText size={14} />
                        <span>Invoice Inbox</span>
                      </button>

                      <button
                        type="button"
                        className={`nav-sub-item nested ${
                          active === "payables-matching"
                            ? "active"
                            : ""
                        }`}
                        onClick={() =>
                          nav(
                            "/finance/payables/matching"
                          )
                        }
                      >
                        <ScanSearch size={14} />
                        <span>Matching</span>
                      </button>

                      <button
                        type="button"
                        className={`nav-sub-item nested ${
                          active ===
                          "payables-exceptions"
                            ? "active"
                            : ""
                        }`}
                        onClick={() =>
                          nav(
                            "/finance/payables/exceptions"
                          )
                        }
                      >
                        <TriangleAlert size={14} />
                        <span>Exceptions</span>
                      </button>

                      <button
                        type="button"
                        className={`nav-sub-item nested ${
                          active === "payables-ready"
                            ? "active"
                            : ""
                        }`}
                        onClick={() =>
                          nav(
                            "/finance/payables/ready"
                          )
                        }
                      >
                        <FileCheck2 size={14} />
                        <span>
                          Ready for Accounting
                        </span>
                      </button>

                    </div>
                  </div>
                </div>
                )}

              </div>
            </div>
          </div>
          )}

          {/* ====================================================
              WAREHOUSE / INVENTORY
          ==================================================== */}

          {warehouseVisible && (
          <div
            className={`nav-section ${
              warehouseOpen ? "open" : ""
            }`}
          >
            <button
              type="button"
              title={
                sidebarCollapsed
                  ? "Warehouse"
                  : undefined
              }
              className={`nav-item nav-parent ${
                warehouseActive ? "active" : ""
              }`}
              onClick={() => {
                if (sidebarCollapsed) {
                  nav("/inventory");
                  return;
                }

                setWarehouseOpen(open => !open);
              }}
            >
              <Warehouse size={18} />

              {!sidebarCollapsed && (
                <>
                  <span>Warehouse</span>

                  <ChevronDown
                    size={15}
                    className={`nav-chevron ${
                      warehouseOpen ? "open" : ""
                    }`}
                  />
                </>
              )}
            </button>

            <div
              className={`nav-collapse ${
                warehouseOpen && !sidebarCollapsed
                  ? "open"
                  : ""
              }`}
            >
              <div className="nav-children">

                {/* INVENTORY DASHBOARD */}
                {inventoryDashboardVisible && (
                <button
                  type="button"
                  className={`nav-sub-item ${
                    active === "inventory-dashboard" || active === "warehouse"
                      ? "active"
                      : ""
                  }`}
                  onClick={() => nav("/inventory")}
                >
                  <LayoutDashboard size={15} />
                  <span>Inventory Dashboard</span>
                </button>
                )}

                {/* WAREHOUSES (sites, zones, locations) */}
                {warehousesVisible && (
                <button
                  type="button"
                  className={`nav-sub-item ${
                    active === "warehouses" ? "active" : ""
                  }`}
                  onClick={() => nav("/inventory/warehouses")}
                >
                  <Warehouse size={15} />
                  <span>Warehouses</span>
                </button>
                )}

                {/* STOCK MOVEMENTS */}
                {movementsVisible && (
                <button
                  type="button"
                  className={`nav-sub-item ${
                    active === "stock-movements"
                      ? "active"
                      : ""
                  }`}
                  onClick={() => nav("/inventory/movements")}
                >
                  <ArrowLeftRight size={15} />
                  <span>Stock Movements</span>
                </button>
                )}

                {/* STOCKTAKE */}
                {stocktakeVisible && (
                <button
                  type="button"
                  className={`nav-sub-item ${
                    active === "stocktake"
                      ? "active"
                      : ""
                  }`}
                  onClick={() => nav("/inventory/stocktake")}
                >
                  <ClipboardCheck size={15} />
                  <span>Stocktake</span>
                </button>
                )}

              </div>
            </div>
          </div>
          )}

          {/* ----------------------------------------------------
              REMAINING WORKSPACE
          ---------------------------------------------------- */}

          {bottomItems.map(
            ([key, Icon, label, path]) => (
              <button
                key={key}
                type="button"
                title={
                  sidebarCollapsed
                    ? label
                    : undefined
                }
                className={`nav-item ${
                  active === key ? "active" : ""
                }`}
                onClick={() => nav(path)}
              >
                <Icon size={18} />
                <span>{label}</span>
              </button>
            )
          )}
        </nav>

        {/* ======================================================
            SIDEBAR USER
        ====================================================== */}

        <div
          className={`sidebar-user ${
            sidebarCollapsed ? "collapsed" : ""
          }`}
        >
          <div
            className="avatar"
            title={
              sidebarCollapsed
                ? `${session?.first_name || ""} ${
                    session?.last_name || ""
                  }`.trim()
                : undefined
            }
          >
            {(session?.first_name?.[0] || "U").toUpperCase()}
          </div>

          {!sidebarCollapsed && (
            <div className="user-copy">
              <strong>
                {session?.first_name}{" "}
                {session?.last_name}
              </strong>

              <small>
                {session?.position_title ||
                  session?.company_role}
              </small>
            </div>
          )}

          {!sidebarCollapsed && (
            <button
              type="button"
              onClick={logout}
              title="Sign out"
            >
              <LogOut size={17} />
            </button>
          )}
        </div>
      </aside>

      {/* ========================================================
          WORKSPACE
      ======================================================== */}

      <section className="workspace">
        <header className="topbar">
          <div className="company-switch">
            <Building2 size={18} />

            <div>
              <small>Organisation</small>
              <strong>
                {session?.company_name}
              </strong>
            </div>

            <ChevronDown size={16} />
          </div>

          <div className="top-actions">
            <button className="icon-btn">
              <Bell size={19} />
            </button>

            <div className="department-chip">
              {session?.department_name ||
                "No department"}
            </div>
          </div>
        </header>

        <main className="page-content">
          {children}
        </main>
      </section>
    </div>
  );
}
