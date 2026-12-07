"use client";

import { Bar, BarChart, CartesianGrid, ReferenceArea, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { MetricsSeries } from "@/types/contracts";
import { clock, count } from "./format";
import { Section } from "./ui";

/** Contiguous runs of anomalous windows, as [first, last] x labels. */
function anomalousSpans(data: { time: string; anomalous: boolean }[]) {
  const spans: [string, string][] = [];
  data.forEach((point, index) => {
    if (!point.anomalous) return;
    if (index > 0 && data[index - 1].anomalous) spans[spans.length - 1][1] = point.time;
    else spans.push([point.time, point.time]);
  });
  return spans;
}

const AXIS = { tickLine: false, axisLine: false, tick: { fill: "var(--ct-ink-3)", fontSize: 12 } };

function Chart({
  data,
  series,
  height,
}: {
  data: Record<string, string | number | boolean>[];
  series: { key: string; name: string; color: string }[];
  height: number;
}) {
  return (
    <ResponsiveContainer width="100%" height={height} initialDimension={{ width: 600, height }}>
      <BarChart data={data} margin={{ top: 4, right: 28, bottom: 0, left: 0 }} barCategoryGap={1} syncId="activity">
        <CartesianGrid vertical={false} stroke="var(--ct-line)" />
        <XAxis dataKey="time" {...AXIS} minTickGap={48} />
        <YAxis {...AXIS} width={36} allowDecimals={false} />
        <Tooltip
          cursor={{ fill: "var(--ct-fill)" }}
          contentStyle={{ border: "1px solid var(--ct-line)", borderRadius: 6, fontSize: 13 }}
        />
        {anomalousSpans(data as { time: string; anomalous: boolean }[]).map(([from, to]) => (
          <ReferenceArea key={from} x1={from} x2={to} fill="var(--ct-red)" fillOpacity={0.09} />
        ))}
        {series.map((s) => (
          <Bar key={s.key} dataKey={s.key} name={s.name} stackId="a" fill={s.color} isAnimationActive={false} />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}

export function Activity({ metrics }: { metrics: MetricsSeries }) {
  const data = metrics.points.map((p) => ({
    time: clock(p.timestamp),
    warn: p.warn,
    error: p.error + p.fatal,
    total: p.total,
    anomalous: p.anomalous,
  }));
  // The backend ranks components by problems; without any, bars show volume.
  const components = metrics.top_components.slice(0, 8);
  const measure = components.some((c) => c.problems > 0) ? "problems" : "count";
  const largest = Math.max(1, ...components.map((c) => c[measure]));

  return (
    <Section
      title="Activity"
      note={`Counted every ${metrics.window_seconds} seconds. Shaded windows were flagged as anomalous.`}
    >
      <div className="ct-split ct-split-wide">
        <div>
          <div className="ct-chart-head">
            <h3>Warnings and errors</h3>
            <ul className="ct-legend">
              <li><span style={{ background: "var(--ct-amber)" }} />Warnings</li>
              <li><span style={{ background: "var(--ct-red)" }} />Errors and fatal</li>
            </ul>
          </div>
          <Chart
            data={data}
            height={200}
            series={[
              { key: "warn", name: "Warnings", color: "var(--ct-amber)" },
              { key: "error", name: "Errors and fatal", color: "var(--ct-red)" },
            ]}
          />
          <div className="ct-chart-head">
            <h3>All log events</h3>
          </div>
          <Chart data={data} height={110} series={[{ key: "total", name: "Events", color: "var(--ct-blue)" }]} />
          <details className="ct-data">
            <summary>Show as a table</summary>
            <div className="ct-scroll">
              <table>
                <thead>
                  <tr><th>Window</th><th>Events</th><th>Warnings</th><th>Errors</th><th>Anomalous</th></tr>
                </thead>
                <tbody>
                  {data.map((d) => (
                    <tr key={d.time}>
                      <td>{d.time}</td><td>{d.total}</td><td>{d.warn}</td><td>{d.error}</td>
                      <td>{d.anomalous ? "Yes" : "No"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </div>

        <div>
          <div className="ct-chart-head">
            <h3>{measure === "problems" ? "Most affected components" : "Busiest components"}</h3>
          </div>
          <ul className="ct-bars">
            {components.map((component) => (
              <li key={component.name}>
                <span className="ct-bars-name" title={component.name}>
                  {component.name.split(".").pop()}
                </span>
                <span className="ct-muted">
                  {component.problems > 0 &&
                    `${count(component.problems)} ${component.problems === 1 ? "problem" : "problems"} · `}
                  {count(component.count)} events
                </span>
                <span className="ct-bar-track">
                  <span style={{ width: `${(component[measure] / largest) * 100}%` }} />
                </span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Section>
  );
}
