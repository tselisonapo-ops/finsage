/** Analytics.jsx — Channel, product and profitability intelligence. */

import { CalendarClock, Download } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import { PageHead, Card, Stat, Table, Tag, BarRow, toast, useAsync, StatsSkeleton } from "../components/ui.jsx";
import { TrendChart, ContributionBars } from "../components/charts.jsx";
import { money, moneyShort, num } from "../utils/format.js";

export function Analytics() {
  const { company } = useCommerce();
  const currency = company?.currency || "ZAR";
  const { loading, data } = useAsync(() => commerceApi.analytics(), []);
  const kpis = data?.kpis || {};

  return (
    <>
      <PageHead
        kicker="Business intelligence"
        title="Analytics & Intelligence"
        desc="Measure channel, product, customer and fulfilment performance."
        actions={
          <>
            <button className="btn" onClick={() => toast("Report schedule created", "info")}>
              <CalendarClock size={15} /> Schedule report
            </button>
            <button className="btn primary" onClick={() => toast("Analytics export prepared", "ok")}>
              <Download size={15} /> Export analytics
            </button>
          </>
        }
      />

      {loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Gross merchandise value" value={kpis.gmv || 0} icon={<span style={{ fontWeight: 800 }}>{(company?.currency || "ZAR") === "ZAR" ? "R" : "$"}</span>} trend={18.7} sub="vs prior period" format={(v) => moneyShort(v, currency)} />
          <Stat index={1} label="Contribution margin" value={kpis.margin || 0} tone="green" trend={2.1} sub="after channel fees" format={(v) => `${v.toFixed(1)}%`} />
          <Stat index={2} label="Average order value" value={kpis.aov || 0} tone="purple" trend={4.8} sub="all channels" format={(v) => moneyShort(v, currency)} />
          <Stat index={3} label="Return rate" value={kpis.return_rate || 0} tone="amber" trend={-0.6} sub="improving" format={(v) => `${v.toFixed(1)}%`} />
        </div>
      )}

      <div className="grid cols-2">
        <Card title="Sales and net proceeds trend" sub="Last 30 days" className="rise" style={{ "--i": 1 }}>
          <TrendChart data={data?.trend || []} height={240} formatter={(v) => moneyShort(v, currency)} />
        </Card>

        <Card title="Profitability by channel" sub="Contribution margin %" className="rise" style={{ "--i": 2 }}>
          <ContributionBars data={data?.profitability || []} height={240} />
          <p style={{ color: "var(--muted-2)", fontSize: 11.5, marginTop: 10 }}>
            Illustrative contribution margin after channel fees and fulfilment costs.
          </p>
        </Card>
      </div>

      <Card title="Top products" sub="Best sellers by revenue" className="rise" style={{ "--i": 3, marginTop: 16 }}>
        <Table
          keyField="sku"
          empty="No sales data yet"
          columns={[
            {
              key: "name", label: "Product",
              render: (p) => (
                <div>
                  <div className="cell-main">{p.name}</div>
                  <div className="cell-sub">{p.sku}</div>
                </div>
              ),
            },
            { key: "units", label: "Units sold", num: true, render: (p) => num(p.units) },
            { key: "revenue", label: "Revenue", num: true, render: (p) => money(p.revenue, currency) },
            { key: "margin", label: "Margin", num: true, render: (p) => <Tag variant="ok">{p.margin}%</Tag> },
          ]}
          rows={data?.top_products || []}
        />
      </Card>

      <div className="grid cols-3" style={{ marginTop: 16 }}>
        {[
          ["Product performance", "Top sellers, slow movers and margin analysis"],
          ["Customer insights", "Repeat purchase rate and channel mix"],
          ["Operational efficiency", "Dispatch time, cancellations and returns"],
        ].map(([t, s], i) => (
          <Card key={t} className="rise" style={{ "--i": 4 + i }}>
            <h3 style={{ margin: "0 0 8px", fontSize: 14 }}>{t}</h3>
            <p style={{ color: "var(--muted)", fontSize: 12.5, lineHeight: 1.65, margin: "0 0 14px" }}>{s}</p>
            <button className="btn" onClick={() => toast(`${t} report opened`, "info")}>
              Explore report
            </button>
          </Card>
        ))}
      </div>
    </>
  );
}
