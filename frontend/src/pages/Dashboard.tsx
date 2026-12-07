import { fmtDate, fmtDur } from "../api";
import { Card, Kpi, Page, ProjectSelect, Status, useApp, useCap } from "../ui";

export function Dashboard() {
  const { projectId, has, projects } = useApp();
  const proj = projects.find(p => p.id === projectId);
  const sum = useCap(has("observability") ? "obs.summary" : null, { hours: 24 * 7, project_id: projectId }, { deps: [projectId] });
  const ex = useCap<any[]>("executions.list", { project_id: projectId, limit: 8 }, { poll: 10000, deps: [projectId] });
  const gates = useCap<any[]>(has("quality_gate") ? "gates.list" : null, { project_id: projectId, only_pending: false }, { deps: [projectId] });
  const plans = useCap<any[]>("plans.list", { project_id: projectId }, { deps: [projectId] });
  const s = sum.data;
  const last = ex.data?.[0];
  const srcs = useCap<any[]>(projectId ? "sources.list" : null, { project_id: projectId }, { deps: [projectId] });
  const machines = useCap<any[]>("machines.list");
  return <Page kicker="Projeto ativo" title={proj ? proj.name : "Sem projeto"} actions={<><ProjectSelect /><a className="btn" href="#/fontes">Fontes</a><a className="btn p" href="#/planos">Planos de teste</a></>}>
    <section className="grid g4">
      <Kpi label="Taxa de sucesso (7 dias)" value={s?.success_rate != null ? `${(s.success_rate * 100).toFixed(1)}%` : "—"} detail={`${s?.cases ?? 0} casos executados`} />
      <Kpi label="Execuções (7 dias)" value={s?.executions ?? "—"} detail={`duração média ${fmtDur(s?.avg_duration_s)}`} />
      <Kpi label="Regressões na última" value={last?.summary?.regression ?? 0} tone={last?.summary?.regression ? "var(--rg)" : undefined} detail={last ? `${last.code} · ${last.build_label ?? ""}` : "—"} />
      <Kpi label="Testes instáveis" value={s?.flaky ?? 0} detail="passam e falham sem mudança" />
    </section>
    <FirstSteps hasProject={!!proj} sources={srcs.data?.length ?? 0} plans={plans.data ?? []} machines={machines.data ?? []} executions={ex.data?.length ?? 0} />
    <div className="row">
      <Card title="Execuções recentes" actions={<a href="#/execucoes">Ver todas</a>} style={{ flex: "2 1 560px" }}>
        <div className="scroll"><table><thead><tr><th>ID</th><th>Plano</th><th>Modo</th><th>Gatilho</th><th>Resultado</th><th>Duração</th><th>Quando</th></tr></thead>
          <tbody>{(ex.data ?? []).map(e => <tr key={e.id} className="click" onClick={() => location.hash = `#/execucoes/${e.id}`}>
            <td className="mono"><a href={`#/execucoes/${e.id}`}>{e.code}</a></td><td>{e.plan} {e.version}</td><td>{e.mode}</td><td>{e.trigger}</td>
            <td><Status s={e.status} label={e.summary?.total ? `${e.summary.passed}/${e.summary.total}${e.summary.regression ? ` · ${e.summary.regression} regressão` : ""}` : undefined} /></td>
            <td>{fmtDur(e.duration_s)}</td><td>{fmtDate(e.queued_at)}</td></tr>)}
            {!ex.data?.length && <tr><td colSpan={7} className="empty">Nenhuma execução ainda.</td></tr>}</tbody></table></div>
      </Card>
      <div className="stack" style={{ flex: "1 1 320px" }}>
        <Card title="Entregas aguardando aceite" actions={<a href="#/entrega">Ver</a>}>
          <div className="stack">{(gates.data ?? []).slice(0, 5).map(g => <div key={g.id} className="inline" style={{ justifyContent: "space-between" }}>
            <span>{g.ref_kind === "pull_request" ? `PR #${g.ref_key}` : g.ref_key} · {g.execution_code}</span><Status s={g.verdict} /></div>)}
            {!gates.data?.length && <span className="sub">Nenhuma entrega avaliada.</span>}</div>
        </Card>
        <Card title="Planos">
          <div className="stack">{(plans.data ?? []).slice(0, 6).map(p => <a key={p.id} href={`#/planos/${p.id}`} className="inline" style={{ justifyContent: "space-between", textDecoration: "none", color: "inherit" }}>
            <span>{p.name} <span className="mono">{p.current_version ?? p.latest_version}</span></span><Status s={p.status} /></a>)}
            {!plans.data?.length && <span className="sub">Nenhum plano.</span>}</div>
        </Card>
      </div>
    </div>
  </Page>;
}

// Guia de primeiros passos: aparece até o projeto ter a primeira execução, e aponta o próximo passo.
function FirstSteps({ hasProject, sources, plans, machines, executions }: { hasProject: boolean; sources: number; plans: any[]; machines: any[]; executions: number }) {
  const approved = plans.some(p => ["approved", "active"].includes(p.status) || p.approved_at || p.current_status === "approved");
  const online = machines.some(m => m.status === "online");
  const items: [boolean, string, string, string][] = [
    [hasProject, "Crie o projeto", "Nome, tipo (web, desktop, API) e a URL do ambiente de teste.", "#/fontes"],
    [sources > 0, "Envie o que a IA deve ler", "Plano em texto, histórias, documentos, prints ou o Git do app.", "#/fontes"],
    [plans.length > 0, "Gere o plano de testes", "A IA estrutura suítes e casos e pergunta o que faltar.", "#/planos"],
    [approved, "Revise, aprove e gere o código", "Aprovar congela a versão; o código Python sai em seguida.", "#/planos"],
    [online, "Ligue uma máquina de execução", "Cadastre a máquina e instale o runner nela.", "#/config/maquinas"],
    [executions > 0, "Execute e acompanhe", "Veja ao vivo, depois o parecer da IA e os relatórios.", "#/planos"],
  ];
  if (items.every(i => i[0])) return null;
  const next = items.findIndex(i => !i[0]);
  return <Card title="Primeiros passos" actions={<span className="sub">{items.filter(i => i[0]).length} de {items.length} concluídos</span>}>
    <ol className="steps">{items.map(([done, t, d, href], i) => <li key={t} className={done ? "done" : i === next ? "next" : ""}>
      <span className="n">{done ? "✓" : i + 1}</span><span className="t"><b>{t}</b><span>{d}</span></span>
      {i === next && <a className="btn p sm" href={href}>Fazer agora</a>}</li>)}</ol>
  </Card>;
}
