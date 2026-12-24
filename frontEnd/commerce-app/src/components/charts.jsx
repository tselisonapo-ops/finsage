/** charts.jsx — Recharts wrappers tuned for the dark commerce theme. */

import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  BarChart,
  Bar,
  Cell,
  PieChart,
  Pie,
  Legend,
} from "recharts";

const AXIS = { stroke: "#3d5a7d", fontSize: 10.5, tickLine: false };

function ChartTooltip({ active, payload, label, formatter }) {
  if (!active || !payload?.length) return null;
  return (
    <div
      style={{
        background: "rgba(9, 22, 38, 0.95)",
        border: "1px solid #234463",
        borderRadius: 10,
        padding: "9px 13px",
        boxShadow: "0 12px 30px rgba(0,0,0,.45)",
        fontSize: 12,
      }}
    >
      {label != null && (
        <div style={{ color: "#91a8c1", fontSize: 10.5, marginBottom: 5, letterSpacing: 0.4 }}>
          {label}
        </div>
      )}
      {payload.map((p, i) => (
        <div key={i} style={{ display: "flex", alignItems: "center", gap: 7, color: "#eaf3ff", padding: "2px 0" }}>
          <span style={{ width: 8, height: 8, borderRadius: 2, background: p.color || p.fill }} />
          <span style={{ color: "#91a8c1" }}>{p.name}:</span>
          <span style={{ fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
            {formatter ? formatter(p.value, p.name) : p.value?.toLocaleString()}
          </span>
        </div>
      ))}
    </div>
  );
}

function shortDate(v) {
  const d = new Date(v);
  if (isNaN(d)) return v;
  return d.toLocaleDateString("en-ZA", { day: "2-digit", month: "short" });
}

/** Sales trend — area chart with gradient fill + animated draw-in. */
export function TrendChart({ data, series, height = 250, formatter }) {
  const defs = series || [
    { key: "gross", name: "Gross sales", color: "#2388ff" },
    { key: "net", name: "Net proceeds", color: "#35d49a" },
  ];
  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={data} margin={{ top: 6, right: 8, left: 0, bottom: 0 }}>
        <defs>
          {defs.map((s) => (
            <linearGradient key={s.key} id={`grad-${s.key}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={s.color} stopOpacity={0.32} />
              <stop offset="100%" stopColor={s.color} stopOpacity={0} />
            </linearGradient>
          ))}
        </defs>
        <CartesianGrid strokeDasharray="3 6" stroke="#1c3550" vertical={false} />
        <XAxis
          dataKey="date"
          {...AXIS}
          tickFormatter={shortDate}
          tick={{ fill: "#67819c", fontSize: 10.5 }}
          axisLine={{ stroke: "#1c3550" }}
        />
        <YAxis {...AXIS} tick={{ fill: "#67819c", fontSize: 10.5 }} axisLine={false} width={44} />
        <Tooltip content={<ChartTooltip formatter={formatter} />} cursor={{ stroke: "#2388ff", strokeOpacity: 0.25 }} />
        {defs.map((s) => (
          <Area
            key={s.key}
            type="monotone"
            dataKey={s.key}
            name={s.name}
            stroke={s.color}
            strokeWidth={2.4}
            fill={`url(#grad-${s.key})`}
            animationDuration={1100}
            animationEasing="ease-out"
            dot={false}
            activeDot={{ r: 4, strokeWidth: 0 }}
          />
        ))}
      </AreaChart>
    </ResponsiveContainer>
  );
}

/** Contribution bars (horizontal). */
export function ContributionBars({ data, height = 240, formatter, color = "#2388ff" }) {
  const palette = ["#2388ff", "#22d3ee", "#35d49a", "#a78bfa", "#f6bd60"];
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} layout="vertical" margin={{ top: 4, right: 24, left: 8, bottom: 4 }}>
        <CartesianGrid strokeDasharray="3 6" stroke="#1c3550" horizontal={false} />
        <XAxis type="number" hide />
        <YAxis
          type="category"
          dataKey={data?.[0]?.channel !== undefined ? "channel" : Object.keys(data?.[0] || {})[0]}
          tick={{ fill: "#9db2c9", fontSize: 11.5 }}
          axisLine={false}
          tickLine={false}
          width={92}
        />
        <Tooltip content={<ChartTooltip formatter={formatter} />} cursor={{ fill: "rgba(35,136,255,0.07)" }} />
        <Bar
          dataKey={data?.[0]?.share !== undefined ? "share" : Object.keys(data?.[0] || {})[1]}
          radius={[0, 7, 7, 0]}
          animationDuration={1000}
          barSize={16}
        >
          {data?.map((_, i) => (
            <Cell key={i} fill={palette[i % palette.length]} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

/** Donut chart with center label. */
export function DonutChart({ data, height = 240, centerLabel, centerValue, formatter }) {
  const palette = ["#2388ff", "#22d3ee", "#35d49a", "#a78bfa", "#f6bd60", "#ff7185"];
  return (
    <ResponsiveContainer width="100%" height={height}>
      <PieChart>
        <Pie
          data={data}
          dataKey="value"
          nameKey="name"
          innerRadius="62%"
          outerRadius="88%"
          paddingAngle={3}
          cornerRadius={7}
          animationDuration={1000}
          stroke="none"
        >
          {data?.map((_, i) => (
            <Cell key={i} fill={palette[i % palette.length]} />
          ))}
        </Pie>
        <Tooltip content={<ChartTooltip formatter={formatter} />} />
        <Legend
          verticalAlign="bottom"
          iconType="circle"
          iconSize={8}
          formatter={(v) => <span style={{ color: "#91a8c1", fontSize: 11.5 }}>{v}</span>}
        />
        {centerValue != null && (
          <text
            x="50%"
            y="46%"
            textAnchor="middle"
            dominantBaseline="middle"
            style={{ fill: "#eaf3ff", fontWeight: 800, fontSize: 21 }}
          >
            {centerValue}
          </text>
        )}
        {centerLabel && (
          <text
            x="50%"
            y="58%"
            textAnchor="middle"
            dominantBaseline="middle"
            style={{ fill: "#67819c", fontSize: 10.5 }}
          >
            {centerLabel}
          </text>
        )}
      </PieChart>
    </ResponsiveContainer>
  );
}
