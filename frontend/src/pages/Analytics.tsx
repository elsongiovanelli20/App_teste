// Análises: qualidade dos testes, qualidade do app por camada e uso/controle da IA (custos, bloqueios dos
// guardrails, respostas não verificadas, economia de tokens). Um eixo por gráfico; cada gráfico tem tabela.
import { useState } from "react";
import { fmtDur } from "../api";
import { BarList, LineChart, Meter } from "../charts";
import { Card, Chip, InPanel, Kpi, Loading, Page, Status, Tabs, useApp, useCap } from "../ui";
import { ObservabilityPage } from "./Admin";

const pct = (v?: number | null) => v == null ? "—" : `${Math.round(v * 100)}%`;
const num = (v?: number | null) => v == null ? "—" : Number(v).toLocaleString("pt-BR");

export function AnalyticsPage({ section }: { section?: string }) {
  const { projectId, projects, has } = useApp();
  const [all, setAll] = useState(false);
  const [days, setDays] = useState(30);
  const tab = section || "qualidade";
  const pid = all ? null : projectId;
  const proj = projects.find(p => p.id === projectId);
  return <Page kicker="Análises" title="Painéis e análises" sub="Resultado dos testes, qualidade do app por camada e uso da IA com seus controles."
    actions={<>
      <div className="seg" role="group" aria-label="Projeto"><button className={!all ? "on" : ""} aria-pressed={!all} disabled={!projectId} onClick={() => setAll(false)}>{proj ? proj.name : "Projeto"}</button>
        <button className={all ? "on" : ""} aria-pressed={all} onClick={() => setAll(true)}>Todos</button></div>
      <div className="seg" role="group" aria-label="Período">{[7, 30, 90].map(d => <button key={d} className={days === d ? "on" : ""} aria-pressed={days === d} onClick={() => setDays(d)}>{d} dias</button>)}</div></>}>
    <Tabs value={tab} onChange={t => { location.hash = `#/analises/${t}`; }} tabs={[["qualidade", "Resultado dos testes", "chart"], ["camadas", "Qualidade do app", "layers"],
      ["ia", "IA: uso, controles e economia", "cpu"], ...(has("observability") ? [["operacao", "Operação", "pulse"] as [string, string, string]] : [])]} />
    <div className="stack" style={{ marginTop: 16 }}>
      {tab === "qualidade" && <Quality pid={pid} days={days} />}
      {tab === "camadas" && <Layers pid={pid} days={days} />}
      {tab === "ia" && <AiPanel pid={pid} days={days} />}
      {tab === "operacao" && <InPanel.Provider value={true}><ObservabilityPage /></InPanel.Provider>}
    </div>
  </Page>;
}

function Quality({ pid, days }: { pid: number | null; days: number }) {
  const q = useCap<any>("analytics.overview", { project_id: pid, days }, { deps: [pid, days] });
  if (!q.data) return <Loading />;
  const d = q.data; const t = d.totals ?? {};
  const s = d.series ?? [];
  const delta = t.pass_rate != null && t.pass_rate_prev != null ? Math.round((t.pass_rate - t.pass_rate_prev) * 100) : null;
  return <>
    <div className="kpis">
      <Kpi label="Aprovação" value={pct(t.pass_rate)} detail={delta != null ? `${delta >= 0 ? "▲" : "▼"} ${Math.abs(delta)} p.p. vs. período anterior` : `${num(t.cases)} casos`} />
      <Kpi label="Execuções" value={num(t.executions)} detail={`${num(t.distinct_cases)} casos diferentes`} />
      <Kpi label="Falhas" value={num(t.failed)} tone={t.failed ? "var(--bad)" : undefined} />
      <Kpi label="Regressões" value={num(t.regressions)} tone={t.regressions ? "var(--bad)" : undefined} detail="passava e passou a falhar" />
      <Kpi label="Tempo por caso" value={fmtDur(t.p50_ms ? t.p50_ms / 1000 : null)} detail={`p90 ${fmtDur(t.p90_ms ? t.p90_ms / 1000 : null)}`} />
    </div>
    <div className="dash">
      <Card><LineChart title="Aprovação por dia" sub="% dos casos que passaram" unit="%" series={[{ name: "Aprovação", points: s.map((x: any) => ({ x: x.d, y: x.pass_rate != null ? Math.round(x.pass_rate * 100) : null })) }]} /></Card>
      <Card><LineChart title="Casos executados por dia" sub="passaram × falharam" series={[{ name: "Passaram", points: s.map((x: any) => ({ x: x.d, y: x.passed })) }, { name: "Falharam", points: s.map((x: any) => ({ x: x.d, y: x.failed })) }]} /></Card>
      <Card><BarList title="Causas das falhas" sub="agrupadas por assinatura do erro" items={(d.causes?.by_category ?? []).map((c: any) => ({ label: c.label, value: c.n }))} /></Card>
      <Card title="Casos que mais falham ou oscilam">
        <div className="tablewrap"><table><thead><tr><th>Caso</th><th className="num">Falhas / execuções</th><th>Últimos resultados</th><th /></tr></thead><tbody>
          {(d.worst_cases ?? []).map((w: any) => <tr key={w.project_key + w.case_code}><td><b className="mono">{w.case_code}</b><div className="sub clip2">{w.title}</div></td>
            <td className="num">{w.failures}/{w.runs}</td>
            <td><span className="inline" style={{ gap: 2 }}>{(w.recent ?? []).slice().reverse().map((r: string, i: number) => <span key={i} className={`dot ${r}`} title={r} style={{ marginTop: 0 }} />)}</span></td>
            <td>{w.flaky ? <Chip kind="warn">! instável</Chip> : <Chip kind="bad">✕ falha recorrente</Chip>}</td></tr>)}
          {!d.worst_cases?.length && <tr><td colSpan={4} className="empty sm">Nenhum caso com falha no período.</td></tr>}</tbody></table></div></Card>
    </div>
    {(d.causes?.top ?? []).length > 0 && <Card title="Principais causas"><div className="tablewrap"><table><thead><tr><th>Causa</th><th>Categoria</th><th>Passo</th><th className="num">Ocorrências</th><th>Defeito</th></tr></thead><tbody>
      {d.causes.top.map((c: any) => <tr key={c.id}><td className="clip2">{c.title}</td><td>{c.category_label}</td><td className="sub">{c.step ?? "—"}</td><td className="num">{c.occurrences}</td><td className="mono">{c.defect_key ?? "—"}</td></tr>)}</tbody></table></div></Card>}
  </>;
}

function Layers({ pid, days }: { pid: number | null; days: number }) {
  const q = useCap<any>("analytics.layers", { project_id: pid, days }, { deps: [pid, days] });
  if (!q.data) return <Loading />;
  const d = q.data.daily ?? [];
  const sum = (k: string) => d.reduce((a: number, x: any) => a + (Number(x[k]) || 0), 0);
  const ux = d.filter((x: any) => x.ux_score != null);
  const uxAvg = ux.length ? Math.round(ux.reduce((a: number, x: any) => a + Number(x.ux_score), 0) / ux.length) : null;
  const P = (k: string) => d.map((x: any) => ({ x: x.d, y: x[k] != null ? Number(x[k]) : null }));
  return <>
    <div className="kpis">
      <Kpi label="Segurança (altos/críticos)" value={num(sum("security_high"))} tone={sum("security_high") ? "var(--bad)" : undefined} detail={`${num(sum("security"))} achados no total`} />
      <Kpi label="Erros de API (5xx)" value={num(sum("api_5xx"))} tone={sum("api_5xx") ? "var(--bad)" : undefined} detail={`${num(sum("api_slow"))} respostas lentas`} />
      <Kpi label="Erros de JavaScript" value={num(sum("js_errors"))} />
      <Kpi label="Acessibilidade" value={num(sum("a11y"))} detail="violações WCAG 2.2 AA" />
      <Kpi label="Nota de UX e layout" value={<Meter value={uxAvg} label="UX" />} />
    </div>
    <div className="dash">
      <Card><LineChart title="Achados de segurança por dia" series={[{ name: "Todos", points: P("security") }, { name: "Altos/críticos", points: P("security_high") }]} /></Card>
      <Card><LineChart title="Erros do backend por dia" sub="respostas 5xx e erros de JavaScript" series={[{ name: "API 5xx", points: P("api_5xx") }, { name: "JavaScript", points: P("js_errors") }]} /></Card>
      <Card><LineChart title="Nota de UX e layout" sub="média diária, 0–100" series={[{ name: "UX", points: P("ux_score") }]} /></Card>
      <Card><LineChart title="LCP (maior elemento visível)" sub="ms, pior página do dia" unit=" ms" series={[{ name: "LCP", points: P("lcp_ms") }]} /></Card>
    </div>
    <div className="dash">
      <Card title="Regressão entre versões"><div className="tablewrap"><table><thead><tr><th>Versão</th><th className="num">Regressões</th><th className="num">Críticas</th><th>Veredito</th></tr></thead><tbody>
        {(q.data.changes ?? []).slice().reverse().map((c: any, i: number) => <tr key={i}><td>{c.label}</td><td className="num">{c.regressions ?? 0}</td><td className="num">{c.critical ?? 0}</td><td><Status s={c.verdict} label={c.verdict} /></td></tr>)}
        {!q.data.changes?.length && <tr><td colSpan={4} className="empty sm">Sem comparação de versões no período.</td></tr>}</tbody></table></div></Card>
      <Card title="Modos de preenchimento e economia">
        <table className="kv"><tbody>
          <tr><td>Execuções com digitação de usuário real</td><td className="num">{num(q.data.modes?.human_runs)}</td></tr>
          <tr><td>Execuções com preenchimento direto</td><td className="num">{num(q.data.modes?.fast_runs)}</td></tr>
          <tr><td>Casos validados sem IA (script passou limpo)</td><td className="num">{num(q.data.economy?.no_ai)}</td></tr>
          <tr><td>Casos com análise só dos sinais suspeitos</td><td className="num">{num(q.data.economy?.signals_ai)}</td></tr>
          <tr><td>Casos com análise profunda (falha)</td><td className="num">{num(q.data.economy?.deep_ai)}</td></tr>
          <tr><td>Passaram, mas com sinal suspeito</td><td className="num">{num(q.data.economy?.suspect)}</td></tr></tbody></table></Card>
    </div>
  </>;
}

const TASK: Record<string, string> = { ingest: "Leitura de documentos", mapping_vision: "Mapeamento visual", code_analysis: "Análise de código", plan: "Plano de testes", codegen: "Código Python",
  agent: "Agentes", diagnosis: "Diagnóstico", verdict: "Parecer", docs: "PDD e SDD", review: "Revisão de código", report: "Relatórios", assistant: "Assistente" };
const BLOCK: Record<string, string> = { rate: "limite por minuto", daily_tokens: "limite diário de tokens", loop: "mesma pergunta em loop", breaker: "provedor pausado (falhas seguidas)", budget: "orçamento mensal" };

function AiPanel({ pid, days }: { pid: number | null; days: number }) {
  const q = useCap<any>("analytics.ai", { project_id: pid, days }, { deps: [pid, days] });
  if (!q.data) return <Loading />;
  const d = q.data; const t = d.totals ?? {}; const e = d.economy ?? {};
  const totalCases = (e.no_ai ?? 0) + (e.signals ?? 0) + (e.deep ?? 0);
  return <>
    <div className="kpis">
      <Kpi label="Chamadas de IA" value={num(t.calls)} detail={`sucesso ${pct(t.success_rate)}`} />
      <Kpi label="Tokens" value={num((t.tin ?? 0) + (t.tout ?? 0))} detail={`entrada ${num(t.tin)} · saída ${num(t.tout)}`} />
      <Kpi label="Custo estimado" value={`US$ ${((t.cost ?? 0) / 100).toFixed(2)}`} detail={`latência p50 ${num(t.p50 ? Math.round(t.p50) : null)} ms`} />
      <Kpi label="Respostas verificadas" value={pct(t.grounding_rate)} detail={`${num(t.ungrounded)} com citação não encontrada nos dados`} tone={t.ungrounded ? "var(--warn)" : undefined} />
      <Kpi label="Bloqueios dos controles" value={num(t.blocked)} detail={`${num(d.agent_loops_stopped)} loop(s) de agente interrompido(s)`} />
    </div>
    <Card title="Economia de tokens sem perder qualidade" actions={<span className="sub">cache exato · formato compacto · script sem IA quando passa limpo</span>}>
      <div className="econ">
        <Kpi label="Tokens economizados" value={num(e.saved_tokens)} detail="formato compacto + respostas do cache" />
        <Kpi label="Respostas do cache" value={num(e.cache_hits)} detail="pergunta idêntica, resposta reaproveitada" />
        <Kpi label="Casos sem IA" value={num(e.no_ai)} detail={totalCases ? `${Math.round((e.no_ai ?? 0) / totalCases * 100)}% dos casos analisados` : "script passou limpo"} />
        <Kpi label="Análise só dos sinais" value={num(e.signals)} detail="passou, mas algo mudou (alvo, leitura, URL)" />
        <Kpi label="Análise profunda" value={num(e.deep)} detail="o caso falhou" />
      </div></Card>
    <div className="dash">
      <Card><LineChart title="Chamadas por dia" series={[{ name: "Chamadas", points: (d.daily ?? []).map((x: any) => ({ x: x.d, y: x.calls })) }, { name: "Erros", points: (d.daily ?? []).map((x: any) => ({ x: x.d, y: x.errors })) },
        { name: "Bloqueios", points: (d.daily ?? []).map((x: any) => ({ x: x.d, y: x.blocked })) }]} /></Card>
      <Card><LineChart title="Tokens por dia" series={[{ name: "Tokens", points: (d.daily ?? []).map((x: any) => ({ x: x.d, y: x.tokens })) }]} /></Card>
      <Card><BarList title="Chamadas por tarefa" items={(d.by_task ?? []).map((x: any) => ({ label: TASK[x.task] ?? x.task, value: x.calls, hint: `${x.calls} chamadas · ${x.ok} ok · ${x.tokens} tokens · ${x.avg_ms} ms em média · ${x.ungrounded} não verificadas` }))} /></Card>
      <Card title="Provedores e modelos"><div className="tablewrap"><table><thead><tr><th>Provedor</th><th>Modelo</th><th className="num">Chamadas</th><th className="num">Sucesso</th><th className="num">Custo</th><th className="num">Latência</th></tr></thead><tbody>
        {(d.by_provider ?? []).map((p: any, i: number) => <tr key={i}><td>{p.provider === "cache" ? "cache (sem chamada)" : p.provider}</td><td className="mono">{p.model ?? "—"}</td><td className="num">{p.calls}</td>
          <td className="num">{p.calls ? `${Math.round(p.ok / p.calls * 100)}%` : "—"}</td><td className="num">US$ {(p.cost / 100).toFixed(2)}</td><td className="num">{p.avg_ms ?? "—"} ms</td></tr>)}
        {!d.by_provider?.length && <tr><td colSpan={6} className="empty sm">Nenhuma chamada de IA no período.</td></tr>}</tbody></table></div></Card>
    </div>
    <div className="dash">
      <Card title="Controles acionados (anti-loop e limites)"><div className="tablewrap"><table><thead><tr><th>Motivo</th><th>Tarefa</th><th className="num">Vezes</th></tr></thead><tbody>
        {(d.blocks ?? []).map((b: any, i: number) => <tr key={i}><td>{BLOCK[b.reason] ?? b.reason}</td><td>{TASK[b.task] ?? b.task}</td><td className="num">{b.n}</td></tr>)}
        {!d.blocks?.length && <tr><td colSpan={3} className="empty sm">Nenhum bloqueio no período.</td></tr>}</tbody></table></div></Card>
      <Card title="Pareceres da IA × humanos"><table className="kv"><tbody>
        <tr><td>Pareceres emitidos</td><td className="num">{num(d.verdicts?.total)}</td></tr>
        <tr><td>Pela IA</td><td className="num">{num(d.verdicts?.ai)}</td></tr>
        <tr><td>Revisados por pessoas</td><td className="num">{num(d.verdicts?.human)}</td></tr>
        <tr><td>Marcados “em dúvida” (IA e regras discordaram)</td><td className="num">{num(d.verdicts?.uncertain)}</td></tr>
        <tr><td>Dados mascarados antes do envio</td><td className="num">{num(t.masked)} chamada(s)</td></tr></tbody></table></Card>
    </div>
    {(d.errors ?? []).length > 0 && <Card title="Erros dos provedores"><div className="tablewrap"><table><thead><tr><th>Provedor</th><th>Erro</th><th className="num">Vezes</th></tr></thead><tbody>
      {d.errors.map((x: any, i: number) => <tr key={i}><td>{x.provider}</td><td className="mono sub">{x.error}</td><td className="num">{x.n}</td></tr>)}</tbody></table></div></Card>}
  </>;
}
