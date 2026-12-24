/** Overview.jsx — Commerce Command Centre. */

import { useNavigate } from "react-router-dom";
import { Store, PlusCircle, ArrowRight, ShoppingBag, Wallet, TrendingUp, AlertTriangle, Info } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import { PageHead, Card, Stat, Table, Tag, BarRow, StatsSkeleton, useAsync } from "../components/ui.jsx";
import { TrendChart } from "../components/charts.jsx";
import { money, moneyShort, num, channelInitial, timeAgo, fmtDate } from "../utils/format.js";

function greeting() {
  const h = new Date().getHours();
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

export function Overview() {
  const { user, company } = useCommerce();
  const navigate = useNavigate();

  const name = user?.first_name || user?.email?.split("@")[0] || "there";

  const { loading, data } = useAsync(() => commerceApi.dashboard(), []);
  const kpis = data?.kpis || {};
  const currency = company?.currency || "ZAR";

  return (
    <>
      <PageHead
        kicker="Commerce intelligence"
        title={`${greeting()}, ${name}.`}
        desc={`Here is what is happening across your connected sales channels${company?.name ? ` at ${company.name}` : ""}.`}
        actions={
          <>
            <button className="btn" onClick={() => navigate("/analytics")}>
              <TrendingUp size={15} /> Export report
            </button>
            <button className="btn primary" onClick={() => navigate("/orders")}>
              <PlusCircle size={15} /> Create order
            </button>
          </>
        }
      />

      <div className="hero rise" style={{ "--i": 0 }}>
        <div className="eyebrow">Your commerce command centre</div>
        <h2>Every channel. One clear picture.</h2>
        <p>
          Monitor orders, inventory, fulfilment and marketplace financial
          performance from one connected workspace — powered by your existing
          FinSage inventory and accounting infrastructure.
        </p>
        <div className="page-actions">
          <button className="btn primary" onClick={() => navigate("/channels")}>
            <Store size={15} /> Connect a channel
          </button>
          <button className="btn" onClick={() => navigate("/orders")}>
            View all orders <ArrowRight size={14} />
          </button>
        </div>
      </div>

      {loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Total orders" value={kpis.orders || 0} icon={<ShoppingBag size={15} />} trend={kpis.orders_trend} sub="vs prior period" format={(v) => num(v)} />
          <Stat
            index={1}
            label="Gross sales"
            value={kpis.gross_sales || 0}
            icon={<Wallet size={15} />}
            tone="green"
            trend={kpis.sales_trend}
            sub="vs prior period"
            format={(v) => moneyShort(v, currency)}
          />
          <Stat
            index={2}
            label="Net channel profit"
            value={kpis.net_proceeds || 0}
            icon={<TrendingUp size={15} />}
            tone="purple"
            trend={kpis.profit_trend}
            sub="after fees & fulfilment"
            format={(v) => moneyShort(v, currency)}
          />
          <Stat
            index={3}
            label="Connected channels"
            value={kpis.connected_channels || 0}
            icon={<Store size={15} />}
            tone="amber"
            sub={`of ${kpis.total_channels || 0} available`}
            format={(v) => num(v)}
          />
        </div>
      )}

      <div className="grid cols-2">
        <Card
          title="Sales performance"
          sub="Last 30 days"
          className="rise"
          style={{ "--i": 1 }}
          action={
            <div style={{ display: "flex", gap: 14, fontSize: 11, color: "var(--muted)" }}>
              <span><i style={{ background: "#2388ff", display: "inline-block", width: 7, height: 7, borderRadius: 99, marginRight: 6 }} />Gross sales</span>
              <span><i style={{ background: "#35d49a", display: "inline-block", width: 7, height: 7, borderRadius: 99, marginRight: 6 }} />Net proceeds</span>
            </div>
          }
        >
          <TrendChart
            data={data?.sales_trend || []}
            height={252}
            formatter={(v) => moneyShort(v, currency)}
          />
        </Card>

        <Card title="Channel contribution" sub="Gross sales share" className="rise" style={{ "--i": 2 }}>
          {(data?.channel_contribution || []).map((c) => (
            <BarRow key={c.channel} label={c.channel} value={c.share} display={`${c.share}%`} />
          ))}
          <div
            style={{
              marginTop: 20, padding: 13, borderRadius: 10, fontSize: 11.5,
              background: "#0a1b2b", color: "#a9c0d8", lineHeight: 1.6,
            }}
          >
            Channel profitability includes marketplace fees, fulfilment costs,
            refunds and product costs from your existing FinSage inventory valuation.
          </div>
        </Card>
      </div>

      <div className="grid cols-2" style={{ marginTop: 16 }}>
        <Card
          title="Recent orders"
          sub="Live from connected channels"
          className="rise"
          style={{ "--i": 3 }}
          action={
            <button className="btn ghost sm" onClick={() => navigate("/orders")}>
              View all <ArrowRight size={13} />
            </button>
          }
        >
          <Table
            keyField="id"
            empty="No orders yet"
            columns={[
              {
                key: "id",
                label: "Order",
                render: (o) => (
                  <div>
                    <div className="cell-main">{o.id}</div>
                    <div className="cell-sub">{o.channel}</div>
                  </div>
                ),
              },
              { key: "total", label: "Amount", num: true, render: (o) => money(o.total, currency) },
              { key: "status", label: "Status", render: (o) => <Tag>{o.status}</Tag> },
              { key: "created_at", label: "Date", render: (o) => fmtDate(o.created_at) },
            ]}
            rows={data?.recent_orders || []}
            onRowClick={() => navigate("/orders")}
          />
        </Card>

        <div style={{ display: "grid", gap: 16 }}>
          <Card title="Channel health" sub="Connection status" className="rise" style={{ "--i": 4 }}>
            <div style={{ display: "grid", gap: 13 }}>
              {(data?.channel_health || []).map((c) => (
                <div className="channel-row" key={c.provider}>
                  <div className="channel-logo">{channelInitial(c.provider)}</div>
                  <div className="channel-info">
                    <b>{c.provider}</b>
                    <small>{c.synced_at ? `Synced ${timeAgo(c.synced_at)}` : "Not connected"}</small>
                  </div>
                  <Tag>{c.status}</Tag>
                </div>
              ))}
            </div>
          </Card>

          <Card title="Alerts & exceptions" sub="What needs your attention" className="rise" style={{ "--i": 5 }}>
            <div style={{ display: "grid", gap: 10 }}>
              {(data?.alerts || []).slice(0, 3).map((a) => (
                <div
                  key={a.id}
                  style={{
                    display: "flex", gap: 11, padding: "11px 12px",
                    borderRadius: 11, background: "#0a1b2b",
                    border: "1px solid var(--line-soft)",
                    borderLeft: `3px solid ${
                      a.severity === "danger" ? "var(--red)" :
                      a.severity === "warn" ? "var(--amber)" : "var(--blue)"
                    }`,
                  }}
                >
                  <span style={{ color: a.severity === "danger" ? "var(--red)" : a.severity === "warn" ? "var(--amber)" : "#75c7ff", marginTop: 2 }}>
                    {a.severity === "info" ? <Info size={15} /> : <AlertTriangle size={15} />}
                  </span>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontSize: 12.5, fontWeight: 650 }}>{a.title}</div>
                    <div style={{ color: "var(--muted-2)", fontSize: 11, marginTop: 2 }}>{a.body}</div>
                  </div>
                </div>
              ))}
            </div>
          </Card>
        </div>
      </div>
    </>
  );
}
