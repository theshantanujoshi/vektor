import { memo } from "react";
import type { ChartSpecDTO } from "../../types/intelligence";

const inks = ["var(--accent, #204bc6)", "#0f172a", "#475569"];
const format = (value: number) => new Intl.NumberFormat(undefined, { maximumFractionDigits: 2, notation: Math.abs(value) >= 10000 ? "compact" : "standard" }).format(value);

export const AssistantCharts = memo(function AssistantCharts({ charts }: { charts: ChartSpecDTO[] }) {
  return <div className="grid min-w-0 gap-3">{charts.map((chart, index) => <AssistantChart key={`${chart.chart_id}-${index}`} chart={chart} />)}</div>;
});

export function AssistantChart({ chart }: { chart: ChartSpecDTO }) {
  // Bound SVG work and ignore non-finite coordinates received from external tools.
  const series = chart.series.slice(0, 12).map((item) => ({ ...item, points: item.points.slice(0, 2000).filter((p) => Number.isFinite(p.y) && (typeof p.x === "string" || Number.isFinite(p.x))) }));
  const points = series.flatMap((item) => item.points);
  if (!points.length) return <figure className="vk-card min-w-0 p-3"><figcaption className="vk-card-title">{chart.title}</figcaption><p className="text-sm text-[var(--text-secondary)]">No chart data available.</p></figure>;
  const categorical = points.some((p) => typeof p.x === "string");
  const categories = [...new Set(points.map((p) => String(p.x)))];
  const categoryIndex = new Map(categories.map((value, index) => [value, index]));
  const xv = (v: number | string) => categorical ? categoryIndex.get(String(v)) ?? 0 : Number(v);
  const xs = points.map((p) => xv(p.x));
  const ys = points.flatMap((p) => [p.y, ...(chart.kind === "band" ? [p.low, p.high].filter((n): n is number => typeof n === "number" && Number.isFinite(n)) : [])]);
  let xmin = Math.min(...xs), xmax = Math.max(...xs);
  let ymin = Math.min(...ys), ymax = Math.max(...ys);
  if (chart.kind === "bar") { ymin = Math.min(0, ymin); ymax = Math.max(0, ymax); }
  if (xmin === xmax) { xmin -= 0.5; xmax += 0.5; }
  if (chart.kind === "bar") { const padding = (xmax - xmin) / Math.max(2, categories.length); xmin -= padding; xmax += padding; }
  if (ymin === ymax) { ymin -= 1; ymax += 1; }
  const x = (v: number | string) => 62 + (xv(v) - xmin) / (xmax - xmin) * 470;
  const y = (v: number) => 204 - (v - ymin) / (ymax - ymin) * 166;
  const ticks = categorical ? [...new Set([0, Math.floor((categories.length - 1) / 2), categories.length - 1])].map((i) => categories[i]) : [xmin, (xmin + xmax) / 2, xmax];
  return <figure className="vk-card min-w-0 overflow-hidden p-3">
    <figcaption className="vk-card-title break-words">{chart.title}</figcaption>
    <p className="text-xs text-[var(--text-secondary)]">{chart.y_label} by {chart.x_label}</p>
    <svg role="img" aria-label={`${chart.title}: ${chart.y_label} by ${chart.x_label}`} viewBox="0 0 560 264" width="100%" className="block max-h-[264px]" style={{ color: "#475569" }}>
      <title>{chart.title}</title>
      {[ymin, (ymin + ymax) / 2, ymax].map((v) => <g key={v}><line x1="62" x2="532" y1={y(v)} y2={y(v)} stroke="var(--border-subtle, #e4e7ec)" /><text x="55" y={y(v) + 4} textAnchor="end" fill="currentColor" fontSize="11">{format(v)}</text></g>)}
      <path d="M62 38V204H532" fill="none" stroke="#475569" />
      {ticks.map((v) => <text key={v} x={x(v)} y="222" textAnchor="middle" fill="currentColor" fontSize="11">{typeof v === "number" ? format(v) : v.length > 16 ? `${v.slice(0, 15)}…` : v}</text>)}
      <text x="296" y="250" textAnchor="middle" fill="currentColor" fontSize="12">{chart.x_label.slice(0, 70)}</text>
      {series.map((item, si) => {
        // Use the known timing-sheet palette; backend CSS colors never enter SVG attributes.
        const ink = inks[si % inks.length];
        const sorted = [...item.points].sort((a, b) => xv(a.x) - xv(b.x));
        const line = sorted.map((p) => `${x(p.x)},${y(p.y)}`).join(" ");
        const band = sorted.filter((p) => typeof p.low === "number" && Number.isFinite(p.low) && typeof p.high === "number" && Number.isFinite(p.high));
        return <g key={si}>
          {chart.kind === "band" && band.length > 1 && <polygon points={[...band.map((p) => `${x(p.x)},${y(p.high!)}`), ...[...band].reverse().map((p) => `${x(p.x)},${y(p.low!)}`)].join(" ")} fill={ink} opacity="0.14" />}
          {(chart.kind === "line" || chart.kind === "band") && <polyline points={line} fill="none" stroke={ink} strokeWidth="2" strokeDasharray={si % 2 ? "5 3" : undefined} />}
          {sorted.map((p, pi) => { const barWidth = Math.min(24, 300 / Math.max(1, sorted.length * series.length)); return chart.kind === "bar" ? <rect key={pi} x={x(p.x) + (si - series.length / 2) * barWidth} y={Math.min(y(0), y(p.y))} width={barWidth} height={Math.abs(y(p.y) - y(0))} fill={ink}><title>{item.name}: {p.label ?? p.x}, {format(p.y)}</title></rect> : <circle key={pi} cx={x(p.x)} cy={y(p.y)} r={chart.kind === "scatter" ? 3 : 2} fill={ink}><title>{item.name}: {p.label ?? p.x}, {format(p.y)}{p.low != null && p.high != null ? ` (${p.low}–${p.high})` : ""}</title></circle>; })}
        </g>;
      })}
    </svg>
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs" aria-label="Chart series">{series.map((s, i) => <li key={i} style={{ color: inks[i % inks.length] }}>{i + 1}. {s.name}</li>)}</ul>
    <details className="mt-2 text-xs"><summary>View chart data</summary><div className="vk-scroll-x max-h-48 overflow-auto" tabIndex={0} role="region" aria-label={`${chart.title} data table`}><table className="vk-table w-full text-left"><caption>{chart.title}</caption><thead><tr><th>Series</th><th>{chart.x_label}</th><th>{chart.y_label}</th><th>Low</th><th>High</th></tr></thead><tbody>{series.flatMap((s, si) => s.points.map((p, pi) => <tr key={`${si}-${pi}`}><td>{s.name}</td><td>{p.x}</td><td>{format(p.y)}</td><td>{p.low ?? "—"}</td><td>{p.high ?? "—"}</td></tr>))}</tbody></table></div></details>
  </figure>;
}
