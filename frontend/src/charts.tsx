// Gráficos em SVG puro, seguindo o método de dataviz: forma escolhida pelo trabalho do dado, um eixo só, marcas finas,
// cor por identidade em ordem fixa (paleta validada), status só com ícone+rótulo, dica ao passar o mouse e tabela alternativa.
import { ReactNode, useId, useMemo, useState } from "react";

// Paleta categórica de referência (validada para pares adjacentes, claro/escuro): azul, laranja, verde-água, amarelo.
export const SERIES = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"];

type Pt = { x: string; y: number | null };
export type Series = { name: string; points: Pt[] };

function niceMax(v: number) {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v))); const n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
}
const fmtX = (x: string) => { const d = new Date(x); return isNaN(+d) ? x : d.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" }); };

export function ChartFrame({ title, sub, table, children, legend }: { title: string; sub?: ReactNode; table: { head: string[]; rows: (string | number | null)[][] }; children: ReactNode; legend?: ReactNode }) {
  const [asTable, setAsTable] = useState(false);
  return <figure className="viz">
    <figcaption className="viz-h"><div><b>{title}</b>{sub && <span className="sub">{sub}</span>}</div>
      <button className="btn sm ghost" onClick={() => setAsTable(t => !t)} aria-pressed={asTable}>{asTable ? "Ver gráfico" : "Ver tabela"}</button></figcaption>
    {legend && !asTable && <div className="viz-legend">{legend}</div>}
    {asTable ? <div className="tablewrap"><table><thead><tr>{table.head.map(h => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{table.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={j ? "num" : ""}>{c ?? "—"}</td>)}</tr>)}</tbody></table></div> : children}
  </figure>;
}

// Linha no tempo: até 4 séries, um eixo, rótulo direto no fim da linha, cruz + dica ao passar o mouse.
export function LineChart({ title, sub, series, unit = "", height = 200, empty = "Sem dados no período." }: {
  title: string; sub?: ReactNode; series: Series[]; unit?: string; height?: number; empty?: string;
}) {
  const id = useId();
  const [hover, setHover] = useState<number | null>(null);
  const xs = useMemo(() => [...new Set(series.flatMap(s => s.points.map(p => p.x)))].sort(), [series]);
  const max = niceMax(Math.max(0, ...series.flatMap(s => s.points.map(p => p.y ?? 0))));
  const W = 640, H = height, L = 40, R = series.length > 1 ? 96 : 16, T = 10, B = 24;
  const x = (i: number) => L + (xs.length <= 1 ? (W - L - R) / 2 : i * (W - L - R) / (xs.length - 1));
  const y = (v: number) => T + (H - T - B) * (1 - v / max);
  const table = { head: ["Dia", ...series.map(s => s.name)], rows: xs.map(d => [fmtX(d), ...series.map(s => s.points.find(p => p.x === d)?.y ?? null)]) };
  const legend = series.length > 1 ? series.map((s, i) => <span key={s.name}><i style={{ background: SERIES[i] }} />{s.name}</span>) : null;
  if (!xs.length) return <ChartFrame title={title} sub={sub} table={table}><div className="empty sm">{empty}</div></ChartFrame>;
  const ticks = [0, max / 2, max];
  return <ChartFrame title={title} sub={sub} table={table} legend={legend}>
    <div className="viz-plot" onMouseLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-labelledby={`${id}-t`} preserveAspectRatio="none" style={{ height }}>
        <title id={`${id}-t`}>{title}</title>
        {ticks.map(t => <g key={t}><line x1={L} x2={W - R} y1={y(t)} y2={y(t)} className="grid" /><text x={L - 6} y={y(t) + 4} className="tick" textAnchor="end">{Math.round(t)}</text></g>)}
        {xs.map((d, i) => (xs.length <= 8 || i % Math.ceil(xs.length / 6) === 0 || i === xs.length - 1) &&
          <text key={d} x={x(i)} y={H - 6} className="tick" textAnchor="middle">{fmtX(d)}</text>)}
        {series.map((s, si) => {
          const pts = xs.map((d, i) => { const v = s.points.find(p => p.x === d)?.y; return v == null ? null : [x(i), y(v)] as [number, number]; });
          const path = pts.reduce((acc, p, i) => p ? acc + `${acc && pts[i - 1] ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}` : acc, "");
          const last = [...pts].reverse().find(Boolean);
          return <g key={s.name}><path d={path} fill="none" stroke={SERIES[si]} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            {xs.length === 1 && last && <circle cx={last[0]} cy={last[1]} r={4} fill={SERIES[si]} />}
            {series.length > 1 && last && <text x={last[0] + 6} y={last[1] + 4} className="dlabel">{s.name}</text>}</g>;
        })}
        {hover != null && <g><line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} className="cross" />
          {series.map((s, si) => { const v = s.points.find(p => p.x === xs[hover])?.y; return v == null ? null :
            <circle key={s.name} cx={x(hover)} cy={y(v)} r={4} fill={SERIES[si]} stroke="var(--card)" strokeWidth={2} />; })}</g>}
        {xs.map((d, i) => <rect key={d} x={x(i) - (W - L - R) / Math.max(1, xs.length - 1) / 2} y={T} width={(W - L - R) / Math.max(1, xs.length - 1)} height={H - T - B}
          fill="transparent" onMouseEnter={() => setHover(i)} />)}
      </svg>
      {hover != null && <div className="viz-tip" style={{ left: `${(x(hover) / W) * 100}%` }}>
        <b>{fmtX(xs[hover])}</b>{series.map((s, si) => <span key={s.name}><i style={{ background: SERIES[si] }} />{s.name}: <b>{s.points.find(p => p.x === xs[hover])?.y ?? "—"}{unit}</b></span>)}
      </div>}
    </div>
  </ChartFrame>;
}

// Barras horizontais ordenadas (uma série → uma cor), com valor no fim e dica por barra.
export function BarList({ title, sub, items, unit = "", max: maxIn }: { title: string; sub?: ReactNode; items: { label: string; value: number; hint?: string }[]; unit?: string; max?: number }) {
  const max = maxIn ?? Math.max(1, ...items.map(i => i.value));
  const table = { head: ["Item", "Valor"], rows: items.map(i => [i.label, i.value]) };
  return <ChartFrame title={title} sub={sub} table={table}>
    {items.length ? <ul className="bars">{items.map(i => <li key={i.label} title={i.hint ?? `${i.label}: ${i.value}${unit}`}>
      <span className="bl">{i.label}</span><span className="bt"><i style={{ width: `${(i.value / max) * 100}%` }} /></span><b className="bv">{i.value}{unit}</b></li>)}</ul>
      : <div className="empty sm">Sem dados.</div>}
  </ChartFrame>;
}

// Nota 0–100 com faixa de status (ícone + rótulo; cor nunca sozinha).
export function Meter({ value, label, good = 80, warn = 55 }: { value: number | null | undefined; label?: string; good?: number; warn?: number }) {
  if (value == null) return <span className="sub">—</span>;
  const st = value >= good ? ["ok", "✓", "bom"] : value >= warn ? ["warn", "!", "atenção"] : ["bad", "✕", "crítico"];
  return <span className="meter" aria-label={`${label ?? "Nota"} ${value} de 100, ${st[2]}`}>
    <span className="mt"><i className={st[0]} style={{ width: `${Math.max(2, value)}%` }} /></span><b>{value}</b><span className={`chip ${st[0]}`}>{st[1]} {st[2]}</span></span>;
}
