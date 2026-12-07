import { useState } from "react";
import { api } from "../api";
import { Card, ExportButtons, Page, useAction, useApp, useCap } from "../ui";

const EXTRA: Record<string, string> = {
  executions: "Status (passed, failed, partial…)", cases: "Status do caso", verdicts: "Decisão (acceptable, not_acceptable…)", gates: "Veredito",
  logs: "Componente (runner, ia, ocr, captcha…)", machine_metrics: "Máquina (WRK-01…)", ai_calls: "Provedor", alerts: "Status (open, resolved)",
  schedules: "Gatilho (cron, push…)", audit: "Ação (prefixo, ex.: plans.)", flaky: "—",
};

export function ReportsPage() {
  const { projects } = useApp();
  const { busy, run } = useAction();
  const list = useCap<any[]>("reports.list");
  const [f, setF] = useState({ kind: "executions", date_from: "", date_to: "", last_days: 30, project_id: "", plan_id: "", filter_value: "" });
  const plans = useCap<any[]>("plans.list", { project_id: f.project_id ? Number(f.project_id) : null }, { deps: [f.project_id] });
  const [prev, setPrev] = useState<any>(null);
  const filters = { date_from: f.date_from || null, date_to: f.date_to || null, last_days: f.date_from ? null : f.last_days,
    project_id: f.project_id || null, plan_id: f.plan_id || null, filter_value: f.filter_value || null };
  return <Page kicker="Resultados" title="Relatórios e exportação" sub="Filtre por período, projeto, plano e status. Exporte em Excel (XLSX), CSV, HTML (imprimível em PDF) ou JSON.">
    <Card title="Filtros">
      <div className="grid g4">
        <label className="f">Relatório<select value={f.kind} onChange={e => { setF({ ...f, kind: e.target.value, filter_value: "" }); setPrev(null); }}>
          {(list.data ?? []).filter(r => r.allowed).map(r => <option key={r.kind} value={r.kind}>{r.title}</option>)}</select></label>
        <label className="f">Projeto<select value={f.project_id} onChange={e => setF({ ...f, project_id: e.target.value, plan_id: "" })}><option value="">Todos</option>
          {projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label className="f">Plano<select value={f.plan_id} onChange={e => setF({ ...f, plan_id: e.target.value })}><option value="">Todos</option>
          {(plans.data ?? []).map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label className="f">{EXTRA[f.kind] ?? "Filtro"}<input value={f.filter_value} onChange={e => setF({ ...f, filter_value: e.target.value })} disabled={f.kind === "flaky"} /></label>
        <label className="f">De<input type="date" value={f.date_from} onChange={e => setF({ ...f, date_from: e.target.value })} /></label>
        <label className="f">Até<input type="date" value={f.date_to} onChange={e => setF({ ...f, date_to: e.target.value })} /></label>
        <label className="f">ou últimos<select value={f.last_days} onChange={e => setF({ ...f, last_days: Number(e.target.value), date_from: "", date_to: "" })}>
          {[1, 7, 30, 90, 180, 365].map(d => <option key={d} value={d}>{d === 1 ? "1 dia" : `${d} dias`}</option>)}</select></label>
        <div className="inline" style={{ alignSelf: "end" }}>
          <button className="btn p" disabled={busy} onClick={async () => setPrev(await run(() => api.cap("reports.query", { kind: f.kind, ...filters,
            project_id: filters.project_id ? Number(filters.project_id) : null, plan_id: filters.plan_id ? Number(filters.plan_id) : null, limit: 300 })))}>Visualizar</button></div>
      </div>
      <div className="inline" style={{ marginTop: 12 }}><ExportButtons kind={f.kind} filters={filters} /></div>
    </Card>
    {prev && <Card title={`${prev.title} · ${prev.count} registros (prévia até 300)`}>
      <div className="scroll"><table><thead><tr>{prev.columns.map((c: string) => <th key={c}>{c}</th>)}</tr></thead><tbody>
        {prev.rows.map((r: any, i: number) => <tr key={i}>{prev.columns.map((c: string) => <td key={c} style={{ maxWidth: 320, overflow: "hidden", textOverflow: "ellipsis" }}>
          {r[c] === null ? "" : typeof r[c] === "boolean" ? (r[c] ? "sim" : "não") : /^\d{4}-\d\d-\d\dT/.test(String(r[c])) ? new Date(r[c]).toLocaleString("pt-BR") : String(r[c])}</td>)}</tr>)}
        {!prev.rows.length && <tr><td className="empty">Nada no período.</td></tr>}</tbody></table></div>
    </Card>}
  </Page>;
}
