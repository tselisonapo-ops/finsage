/** Profitability.jsx — channel contribution: gross → fees by category →
 *  refunds → COGS (existing inventory valuation) → contribution profit.
 */

import { useState } from "react";
import { ChartLine, Scale, Landmark, Percent } from "lucide-react";
import { commerceApi } from "../services/commerceApi.js";
import { useCommerce } from "../auth/CommerceAccessProvider.jsx";
import {
  PageHead, Card, Stat, Table, Tag, toast, useAsync, StatsSkeleton, Select,
} from "../components/ui.jsx";
import { ContributionBars } from "../components/charts.jsx";
import { money, moneyShort, num } from "../utils/format.js";

export function Profitability() {
  const { company } = useCommerce();
  const currency = company?.currency || "ZAR";
  const [days, setDays] = useState("30");
  const profit = useAsync(() => commerceApi.profitability({ days: Number(days) }), [days]);

  const totals = profit.data?.totals || {};
  const channels = profit.data?.channels || [];
  const chartData = channels.map((c) => ({
    channel: c.channel,
    share: Math.max(1, Math.round(c.contribution)),
  }));

  async function exportCsv() {
    const header = ["channel", "gross", "commission", "fulfilment", "transaction",
      "advertising", "other_fees", "refunds", "cogs", "contribution", "margin_pct"];
    const lines = [header.join(",")]
      .concat(channels.map((c) => header.map((h) => c[h] ?? "").join(",")));
    const blob = new Blob([lines.join("\n")], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `channel-profitability-${days}d.csv`;
    a.click();
    URL.revokeObjectURL(url);
    toast("Profitability export downloaded", "ok");
  }

  return (
    <>
      <PageHead
        kicker="Financial intelligence"
        title="Channel Profitability"
        desc="What each marketplace really contributes after their fees, refunds and your product costs."
        actions={
          <>
            <Select value={days} onChange={setDays} width={140}
                    options={[
                      { value: "7", label: "Last 7 days" },
                      { value: "30", label: "Last 30 days" },
                      { value: "90", label: "Last 90 days" },
                    ]} />
            <button className="btn" onClick={exportCsv}>
              Export CSV
            </button>
          </>
        }
      />

      {profit.loading ? (
        <StatsSkeleton />
      ) : (
        <div className="grid cols-4" style={{ marginBottom: 18 }}>
          <Stat index={0} label="Gross sales" value={totals.gross || 0}
                icon={<Landmark size={15} />} sub={`${days} days · all channels`}
                format={(v) => moneyShort(v, currency)} />
          <Stat index={1} label="Marketplace fees" value={totals.fees_total || 0}
                icon={<Scale size={15} />} tone="amber"
                sub={`${totals.gross ? ((totals.fees_total / totals.gross) * 100).toFixed(1) : 0}% of gross`}
                format={(v) => moneyShort(v, currency)} />
          <Stat index={2} label="Refunds + COGS" value={(totals.refunds || 0) + (totals.cogs || 0)}
                icon={<ChartLine size={15} />} tone="info"
                sub={`refunds ${moneyShort(totals.refunds || 0, currency)} · stock ${moneyShort(totals.cogs || 0, currency)}`}
                format={(v) => moneyShort(v, currency)} />
          <Stat index={3} label="Contribution profit" value={totals.contribution || 0}
                icon={<Percent size={15} />} tone="green"
                sub={`${totals.margin_pct || 0}% contribution margin`}
                format={(v) => moneyShort(v, currency)} />
        </div>
      )}

      <div className="grid cols-2" style={{ marginBottom: 16 }}>
        <Card title="Contribution by channel" sub={`Contribution profit, ${days} days`}
              className="rise" style={{ "--i": 2 }}>
          {chartData.length === 0 ? (
            <p className="cell-sub">No channel data yet.</p>
          ) : (
            <ContributionBars data={chartData} height={230}
                              formatter={(v) => money(v, currency)} />
          )}
        </Card>

        <Card title="Fee composition" sub="Per channel, by fee category" className="rise" style={{ "--i": 3 }}>
          {channels.length === 0 ? (
            <p className="cell-sub">No data yet.</p>
          ) : channels.map((c) => {
            const total = Math.max(1, c.fees_total);
            return (
              <div key={c.provider} style={{ padding: "10px 0", borderBottom: "1px dashed rgba(148,163,184,.18)" }}>
                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
                  <b style={{ fontSize: 13 }}>{c.channel}</b>
                  <span style={{ fontSize: 12, color: "#86c9ff" }}>{money(c.fees_total, currency)}</span>
                </div>
                <div style={{ display: "flex", height: 8, borderRadius: 5, overflow: "hidden", background: "#0c2036" }}>
                  {[["commission", "#2388ff"], ["fulfilment", "#22d3ee"],
                    ["transaction", "#a78bfa"], ["advertising", "#f6bd60"],
                    ["other_fees", "#54749a"]].map(([k, color]) => {
                    const w = (c[k] / total) * 100;
                    return w > 0 ? (
                      <div key={k} style={{ width: `${w}%`, background: color }}
                           title={`${k}: ${money(c[k], currency)}`} />
                    ) : null;
                  })}
                </div>
              </div>
            );
          })}
        </Card>
      </div>

      <Card title="Channel detail" sub="Waterfall: gross → fees → refunds → stock cost → contribution"
            className="rise" style={{ "--i": 4 }}>
        <Table
          keyField="provider"
          empty="No channel activity yet"
          columns={[
            { key: "channel", label: "Channel", render: (r) => (
              <div>
                <div className="cell-main">{r.channel}</div>
                <div className="cell-sub">{num(r.orders)} orders</div>
              </div>
            ) },
            { key: "gross", label: "Gross", num: true, render: (r) => money(r.gross, currency) },
            { key: "commission", label: "Commission", num: true, render: (r) => (
              <span style={{ color: r.commission ? "#ff9db1" : "inherit" }}>
                {r.commission ? `−${money(r.commission, currency)}` : "—"}
              </span>
            ) },
            { key: "fulfilment", label: "Fulfilment", num: true, render: (r) => (
              r.fulfilment ? `−${money(r.fulfilment, currency)}` : "—"
            ) },
            { key: "transaction", label: "Transaction", num: true, render: (r) => (
              r.transaction ? `−${money(r.transaction, currency)}` : "—"
            ) },
            { key: "advertising", label: "Advertising", num: true, render: (r) => (
              r.advertising ? `−${money(r.advertising, currency)}` : "—"
            ) },
            { key: "refunds", label: "Refunds", num: true, render: (r) => (
              r.refunds ? `−${money(r.refunds, currency)}` : "—"
            ) },
            { key: "cogs", label: "Stock cost", num: true, render: (r) => (
              <span>−{money(r.cogs, currency)}</span>
            ) },
            { key: "contribution", label: "Contribution", num: true, render: (r) => (
              <div>
                <b style={{ color: r.contribution >= 0 ? "#35d49a" : "#ff7185" }}>
                  {money(r.contribution, currency)}
                </b>
                <div className="cell-sub">{r.margin_pct}% margin</div>
              </div>
            ) },
            { key: "health", label: "Health", render: (r) => (
              <Tag variant={r.margin_pct >= 30 ? "ok" : r.margin_pct >= 15 ? "pending" : "bad"}>
                {r.margin_pct >= 30 ? "healthy" : r.margin_pct >= 15 ? "watch" : "review pricing"}
              </Tag>
            ) },
          ]}
          rows={channels}
        />
      </Card>
    </>
  );
}
