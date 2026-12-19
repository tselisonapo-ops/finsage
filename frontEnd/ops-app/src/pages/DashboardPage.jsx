
import {useEffect,useState} from "react";
import {useNavigate} from "react-router-dom";
import {
  ArrowUpRight,CheckCircle2,Clock3,
  ShieldCheck,Users,WalletCards,FileText
} from "lucide-react";
import {getCompanyId,opsApi} from "../api/api";
import Shell from "../components/Shell";


const MONTH_NAME=new Date().toLocaleString(undefined,{month:"long"});

const STATUS_LABELS={
  draft:"Draft",
  submitted:"Submitted",
  pending_approval:"Pending approval",
  approved:"Approved",
  rejected:"Rejected",
  cancelled:"Cancelled",
  completed:"Completed",
};

function money(amount,currency){
  const value=Number(amount||0);
  if(currency){
    try{
      return new Intl.NumberFormat(undefined,{
        style:"currency",
        currency,
        maximumFractionDigits:2
      }).format(value);
    }catch{
      return `${currency} ${value.toLocaleString()}`;
    }
  }
  return value.toLocaleString(undefined,{maximumFractionDigits:2});
}


export default function DashboardPage(){
  const companyId=getCompanyId();
  const nav=useNavigate();
  const [session,setSession]=useState(null);
  const [overview,setOverview]=useState(null);
  const [overviewError,setOverviewError]=useState(false);

  useEffect(()=>{
    opsApi.session(companyId).then(setSession);
    opsApi.overview(companyId)
      .then(data=>setOverview(data||{}))
      .catch(()=>setOverviewError(true));
  },[]);

  if(!session) return <div className="loading-screen">Opening FinSage Nexus…</div>;

  const myWork=overview?.my_work||[];
  const pending=overview?.pending_approvals;
  const completed=overview?.completed_this_month;
  const spend=overview?.committed_spend||{};

  const kpiSmall=(loaded,hasError,value)=>hasError
    ? "Could not load right now"
    :loaded
      ? value
      : "Loading…";

  return (
    <Shell session={session} active="dashboard">
      <div className="page-header dashboard-heading">
        <div>
          <span className="eyebrow dark">OVERVIEW</span>
          <h1>Good to see you, {session.first_name}.</h1>
          <p>Here's what needs your attention today.</p>
        </div>

        <button
          type="button"
          className="primary-btn"
          onClick={()=>nav("/requests")}
        >
          Create request <ArrowUpRight size={17}/>
        </button>
      </div>

      <div className="metric-grid">
        <article className="metric-card">
          <div className="metric-icon"><Clock3/></div>
          <span>Pending approvals</span>
          <strong>{overviewError?"—":(pending??"—")}</strong>
          <small>{kpiSmall(
            pending!==undefined,
            overviewError,
            pending>0
              ? "Awaiting your decision"
              : "Nothing waiting on you"
          )}</small>
        </article>

        <article className="metric-card">
          <div className="metric-icon"><CheckCircle2/></div>
          <span>Completed this month</span>
          <strong>{overviewError?"—":(completed??"—")}</strong>
          <small>{kpiSmall(
            completed!==undefined,
            overviewError,
            completed>0
              ? `Approved or completed in ${MONTH_NAME}`
              : `Nothing completed yet in ${MONTH_NAME}`
          )}</small>
        </article>

        <article className="metric-card">
          <div className="metric-icon"><WalletCards/></div>
          <span>Committed spend</span>
          <strong>{overviewError
            ?"—"
            :(overview
              ?money(spend.amount,spend.currency)
              :"—")}
          </strong>
          <small>{kpiSmall(
            Boolean(overview),
            overviewError,
            Number(spend.amount||0)>0
              ? `Approved in ${MONTH_NAME}`
              : `No approved spend yet in ${MONTH_NAME}`
          )}</small>
        </article>

        <article className="metric-card">
          <div className="metric-icon"><Users/></div>
          <span>Organisation</span>
          <strong>{session.department_name||"Company"}</strong>
          <small>{session.position_title||session.company_role}</small>
        </article>
      </div>

      <div className="dashboard-grid">
        <section className="surface-card big">
          <div className="section-heading">
            <div>
              <h2>My work</h2>
              <p>Approval tasks assigned to you and your own in-flight requests.</p>
            </div>
            <Clock3/>
          </div>

          {overviewError ? (
            <div className="beautiful-empty">
              <div className="empty-orb"><Clock3/></div>
              <h3>Couldn't load your work</h3>
              <p>Something went wrong fetching your tasks. Try refreshing.</p>
            </div>
          ) : !overview ? (
            <div className="beautiful-empty">
              <div className="empty-orb"><Clock3/></div>
              <h3>Loading your work…</h3>
              <p>Fetching your requests and approvals.</p>
            </div>
          ) : myWork.length===0 ? (
            <div className="beautiful-empty">
              <div className="empty-orb"><CheckCircle2/></div>
              <h3>You're all caught up</h3>
              <p>No approval tasks are waiting on you and none of your requests need attention.</p>
            </div>
          ) : (
            <div className="task-list">
              {myWork.map(item=>(
                <button
                  key={`${item.kind}-${item.task_id??item.request_id}`}
                  type="button"
                  className="task-row"
                  onClick={()=>nav(
                    item.kind==="approval"
                      ? "/approvals"
                      : `/requests/${item.request_id}`
                  )}
                >
                  <span className={`task-orb ${
                    item.kind==="approval"
                      ?"is-approval"
                      :"is-request"
                  }`}>
                    {item.kind==="approval"
                      ?<Clock3 size={16}/>
                      :<FileText size={16}/>}
                  </span>

                  <span className="task-main">
                    <strong>
                      {item.request_no} · {item.title}
                    </strong>
                    <small>
                      {item.kind==="approval"
                        ?`Approval needed${
                          item.step_name?` — ${item.step_name}`:""
                        }${item.requester_name?` · from ${item.requester_name}`:""}`
                        :(STATUS_LABELS[item.status]||item.status)}
                      {item.type_name?` · ${item.type_name}`:""}
                    </small>
                  </span>

                  {Number(item.amount||0)>0&&(
                    <span className="task-amount">
                      {money(item.amount,item.currency)}
                    </span>
                  )}

                  <span className={`task-pill ${
                    item.kind==="approval"
                      ?"pill-approval"
                      :"pill-request"
                  }`}>
                    {item.kind==="approval"
                      ?"Decide"
                      :(STATUS_LABELS[item.status]||item.status)}
                  </span>
                </button>
              ))}
            </div>
          )}
        </section>

        <section className="surface-card">
          <div className="section-heading">
            <div>
              <h2>Access</h2>
              <p>Your current FinSage Nexus authority.</p>
            </div>
            <ShieldCheck/>
          </div>

          <div className="access-stack">
            {(session.ops_roles||[]).map(r=>(
              <div className="access-row" key={r.code}>
                <div>
                  <strong>{r.name}</strong>
                  <small>{r.scope_type}</small>
                </div>
                <span>Level {r.authority_rank}</span>
              </div>
            ))}
          </div>
        </section>
      </div>
    </Shell>
  );
}
