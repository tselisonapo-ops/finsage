import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileText,
  ListTodo,
  Package,
  Wallet,
  Coins,
} from "lucide-react";
import { useNavigate } from "react-router-dom";

import {
  getCompanyId,
  getCompanyCurrency,
  formatMoney,
  opsApi,
} from "../api/api";
import FinanceShell from "../components/FinanceShell";

export default function FinanceOverviewPage() {
  const companyId = getCompanyId();
  const navigate = useNavigate();

  const [session, setSession] = useState(null);
  const [finance, setFinance] = useState(null);
  const [stats, setStats] = useState(null);
  const [inventory, setInventory] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  // ── COMPANY CURRENCY ──────────────────────────────────────────
  // Read the reporting currency from the company JSON that ships
  // with the Nexus session (companies.currency). The finance
  // overview payload also carries `currency` as a fallback.
  const currency = getCompanyCurrency(session, stats?.currency);

  async function load() {
    try {
      const [ctx, fin, overview] = await Promise.all([
        opsApi.session(companyId),
        opsApi.financeContext(companyId),
        opsApi.financeOverview(companyId),
      ]);
      setSession(ctx);
      setFinance(fin);
      setStats(overview);

      // Inventory valuation is optional — never block the overview
      // on it (e.g. when the warehouse module is not set up yet).
      try {
        const inv = await opsApi.inventoryDashboard(companyId);
        setInventory(inv || null);
      } catch (_) {
        setInventory(null);
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (loading)
    return <div className="loading-screen">Loading Finance overview…</div>;

  if (error)
    return <div className="alert error">{error}</div>;

  const money = value =>
    value === undefined || value === null
      ? "—"
      : formatMoney(value, currency);

  const inventoryValue =
    inventory?.valuation?.total_value_avg ??
    inventory?.summary?.inventory_value ??
    null;

  return (
    <FinanceShell session={session} finance={finance} active="finance-overview">
      <div className="page-header animate-fade-in">
        <div>
          <span className="eyebrow dark">FINANCE OVERVIEW</span>
          <h1>FinSage Finance Hub</h1>
          <p>Unified view of your organization's financial health and workflow</p>
        </div>

        <div className="currency-banner" title="Reporting currency from your company profile">
          <Coins size={16} />
          <span>
            Reporting currency
            <strong>{currency}</strong>
          </span>
        </div>
      </div>

      <div className="finance-stat-grid animate-scale-in">
        <article className="metric-card">
          <div className="metric-icon"><ListTodo /></div>
          <span>My work</span>
          <strong>{stats?.my_work ?? 0}</strong>
          <small>Pending tasks</small>
        </article>
        <article className="metric-card">
          <div className="metric-icon"><FileText /></div>
          <span>Invoice inbox</span>
          <strong>{stats?.invoice_inbox ?? 0}</strong>
          <small>New invoices</small>
        </article>
        <article className="metric-card">
          <div className="metric-icon"><AlertTriangle /></div>
          <span>Exceptions</span>
          <strong className={stats?.exceptions > 0 ? 'warning-count' : ''}>
            {stats?.exceptions ?? 0}
          </strong>
          <small>Requires attention</small>
        </article>
        <article className="metric-card">
          <div className="metric-icon"><CheckCircle2 /></div>
          <span>Ready for accounting</span>
          <strong>{stats?.ready_for_accounting ?? 0}</strong>
          <small>Approved for posting</small>
        </article>
      </div>

      <div className="dashboard-grid animate-slide-in">
        <section className="surface-card big">
          <div className="section-heading">
            <div>
              <h2>Financial Highlights</h2>
              <p>Key metrics for {session?.company_name || 'your organization'}</p>
            </div>
            <span className="currency-chip">
              Amounts in {currency}
            </span>
          </div>

          <div className="highlights-grid">
            <article className="highlight-card">
              <div className="highlight-icon"><Wallet size={20} /></div>
              <div className="highlight-content">
                <h3>Outstanding Invoice Value</h3>
                <p className="highlight-value">{money(stats?.outstanding_amount)}</p>
                <small>
                  {stats?.invoice_inbox ?? 0} invoice
                  {(stats?.invoice_inbox ?? 0) === 1 ? "" : "s"} in review
                </small>
              </div>
            </article>

            <article className="highlight-card">
              <div className="highlight-icon"><CheckCircle2 size={20} /></div>
              <div className="highlight-content">
                <h3>Ready for Payment</h3>
                <p className="highlight-value">{money(stats?.ready_for_payment_amount)}</p>
                <small>
                  {stats?.ready_for_accounting ?? 0} invoice
                  {(stats?.ready_for_accounting ?? 0) === 1 ? "" : "s"} approved
                </small>
              </div>
            </article>

            <article className="highlight-card">
              <div className="highlight-icon"><Package size={20} /></div>
              <div className="highlight-content">
                <h3>Inventory Value</h3>
                <p className="highlight-value">{money(inventoryValue)}</p>
                <small>
                  {inventoryValue === null
                    ? "Warehouse module not connected"
                    : "On-hand stock at valuation"}
                </small>
              </div>
            </article>

            <article className="highlight-card">
              <div className="highlight-icon"><AlertTriangle size={20} /></div>
              <div className="highlight-content">
                <h3>Open Exceptions</h3>
                <p
                  className="highlight-value"
                  style={{ color: stats?.exceptions > 0 ? '#ef4444' : '#10b981' }}
                >
                  {stats?.exceptions ?? 0}
                </p>
                <small>Blocking issues to resolve</small>
              </div>
            </article>
          </div>
        </section>

        <section className="surface-card">
          <div className="section-heading">
            <div>
              <h2>Quick Actions</h2>
              <p>Start common finance tasks</p>
            </div>
          </div>

          <div className="quick-actions">
            <button className="icon-btn primary-btn" onClick={() => navigate('/finance/payables/invoices')}>
              <FileText size={18} />
              <span>Review Invoices</span>
            </button>
            <button className="icon-btn primary-btn" onClick={() => navigate('/inventory')}>
              <Package size={18} />
              <span>Inventory Dashboard</span>
            </button>
            <button className="icon-btn primary-btn" onClick={() => navigate('/finance/payables/payment-vouchers')}>
              <CheckCircle2 size={18} />
              <span>Payment Vouchers</span>
            </button>
          </div>
        </section>
      </div>
    </FinanceShell>
  );
}
