import {useEffect,useState} from "react";
import {AlertTriangle,CheckCircle2,FileText,ListTodo,ArrowUpRight,Package,DollarSign,Bot} from "lucide-react";
import {getCompanyId,opsApi} from "../api/api";
import FinanceShell from "../components/FinanceShell";

export default function FinanceOverviewPage(){
  const companyId=getCompanyId();
  const [session,setSession]=useState(null);
  const [finance,setFinance]=useState(null);
  const [stats,setStats]=useState(null);
  const [error,setError]=useState("");
  const [loading, setLoading] = useState(true);

  async function load(){
    try {
      const [ctx,fin,overview] = await Promise.all([
        opsApi.session(companyId),
        opsApi.financeContext(companyId),
        opsApi.financeOverview(companyId)
      ]);
      setSession(ctx);
      setFinance(fin);
      setStats(overview);
    } catch(e){
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(()=>{load()},[]);

  if(loading)
    return <div className="loading-screen">Loading Finance overview…</div>;

  if(error)
    return <div className="alert error">{error}</div>;

  return (
    <FinanceShell session={session} finance={finance} active="finance-overview">
      <div className="page-header animate-fade-in">
        <div>
          <span className="eyebrow dark">FINANCE OVERVIEW</span>
          <h1>FinSage Finance Hub</h1>
          <p>Unified view of your organization's financial health and workflow</p>
        </div>
      </div>

      <div className="finance-stat-grid animate-scale-in">
        <article className="metric-card">
          <div className="metric-icon"><ListTodo/></div>
          <span>My work</span>
          <strong>{stats?.my_work ?? 0}</strong>
          <small>Pending tasks</small>
        </article>
        <article className="metric-card">
          <div className="metric-icon"><FileText/></div>
          <span>Invoice inbox</span>
          <strong>{stats?.invoice_inbox ?? 0}</strong>
          <small>New invoices</small>
        </article>
        <article className="metric-card">
          <div className="metric-icon"><AlertTriangle/></div>
          <span>Exceptions</span>
          <strong className={stats?.exceptions > 0 ? 'warning-count' : ''}>
            {stats?.exceptions ?? 0}
          </strong>
          <small>Requires attention</small>
        </article>
        <article className="metric-card">
          <div className="metric-icon"><CheckCircle2/></div>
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
          </div>

          <div className="highlights-grid">
            <article className="highlight-card">
              <div className="highlight-icon"><DollarSign size={20}/></div>
              <div className="highlight-content">
                <h3>Total Outstanding Invoices</h3>
                <p className="highlight-value">{stats?.total_outstanding ?? '—'}</p>
              </div>
            </article>

            <article className="highlight-card">
              <div className="highlight-icon"><ArrowUpRight size={20}/></div>
              <div className="highlight-content">
                <h3>Pending Approvals</h3>
                <p className="highlight-value" style={{color: stats?.pending_approvals > 0 ? '#f59e0b' : '#10b981'}}>
                  {stats?.pending_approvals ?? '—'}
                </p>
              </div>
            </article>

            <article className="highlight-card">
              <div className="highlight-icon"><Package size={20}/></div>
              <div className="highlight-content">
                <h3>Inventory Value</h3>
                <p className="highlight-value">{stats?.inventory_value ?? '—'}</p>
              </div>
            </article>

            <article className="highlight-card">
              <div className="highlight-icon"><Bot size={20}/></div>
              <div className="highlight-content">
                <h3>AI Insights</h3>
                <p className="highlight-value">{stats?.ai_insights ?? '—'}</p>
                <small>New analytical findings available</small>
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
            <button className="icon-btn primary-btn" onClick={() => window.location.href='/finance/payables/invoices'}>
              <FileText size={18}/>
              <span>Review Invoices</span>
            </button>
            <button className="icon-btn primary-btn" onClick={() => window.location.href='/inventory'}>
              <Package size={18}/>
              <span>Inventory Dashboard</span>
            </button>
            <button className="icon-btn primary-btn" onClick={() => window.location.href='/finance/payables/payment-vouchers'}>
              <CheckCircle2 size={18}/>
              <span>Payment Vouchers</span>
            </button>
          </div>
        </section>
      </div>
    </FinanceShell>
  );
}
