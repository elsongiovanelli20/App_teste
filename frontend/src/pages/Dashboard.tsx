import { useState } from "react";
import { fmtDate, fmtDur, planLabel } from "../api";
import { Card, Icon, Kpi, Page, ProjectCard, Status, appTypeLabel, useApp, useCap, openRoute } from "../ui";
import { AddSources, EditProject, GitContent, NewProject } from "./Knowledge";
import { GeneratePlan, openPlan } from "./Plans";
import { openExecution } from "./Runs";
import { MachineEnroll } from "./Admin";

// Visão geral: os projetos em cards (escolher o projeto ativo) e, abaixo, o painel do projeto ativo.
// Configuração, edição e detalhes abrem no painel lateral, sem trocar de menu.
export function Dashboard() {
  const { projectId, setProjectId, has, can, projects, panel } = useApp();
  const [newProj, setNewProj] = useState(false);
  const proj = projects.find(p => p.id === projectId);
  const sum = useCap(has("observability") && projectId ? "obs.summary" : null, { hours: 24 * 7, project_id: projectId }, { deps: [projectId] });
  const ex = useCap<any[]>(projectId ? "executions.list" : null, { project_id: projectId, limit: 8 }, { poll: 10000, deps: [projectId] });
  const gates = useCap<any[]>(has("quality_gate") && projectId ? "gates.list" : null, { project_id: projectId, only_pending: false }, { deps: [projectId] });
  const plans = useCap<any[]>(projectId ? "plans.list" : null, { project_id: projectId }, { deps: [projectId] });
  const srcs = useCap<any[]>(projectId ? "sources.list" : null, { project_id: projectId }, { deps: [projectId] });
  const machines = useCap<any[]>("machines.list");
  const s = sum.data;
  const last = ex.data?.[0];

  const P = {
    edit: (p: any) => panel({ title: `Editar projeto · ${p.name}`, sub: `${p.key} · ${appTypeLabel(p.app_type)}`, width: "lg", body: <EditProject projectId={p.id} /> }),
    git: (p: any) => { setProjectId(p.id); panel({ title: `Repositório Git · ${p.name}`, sub: "Conexão somente leitura e análise do código-fonte", width: "xl", href: "#/git", body: <GitContent /> }); },
    sources: (p: any) => { setProjectId(p.id); panel({ title: `Adicionar fontes · ${p.name}`, width: "lg", href: "#/fontes", body: <AddSources projectId={p.id} onAdded={() => srcs.reload()} /> }); },
    gen: () => projectId && panel({ title: "Gerar plano de testes com IA", width: "md", body: <GeneratePlan projectId={projectId} /> }),
  };

  return <Page kicker="Início" title="Visão geral" sub="Escolha o projeto para trabalhar. Tudo abaixo, e nos outros menus, passa a valer para ele."
    actions={can("projects.write") ? <><a className="btn" href="#/assistente/novo"><Icon name="spark" />Testar um app novo (guiado)</a><button className="btn p" onClick={() => setNewProj(true)}><Icon name="plus" />Novo projeto</button></> : undefined}>
    {newProj && <NewProject onClose={() => setNewProj(false)} />}

    <section className="pgrid" aria-label="Projetos">
      {projects.map(p => <ProjectCard key={p.id} p={p} active={p.id === projectId} onOpen={() => setProjectId(p.id)}
        actions={<>
          <button className="btn sm ghost" onClick={() => P.sources(p)} title="Adicionar fontes"><Icon name="upload" size={14} />Fontes</button>
          {has("code_analysis") && <button className="btn sm ghost" onClick={() => P.git(p)} title="Configurar Git"><Icon name="git" size={14} />Git</button>}
          {can("projects.write") && <button className="btn sm ghost" onClick={() => P.edit(p)} title="Editar projeto e ambiente"><Icon name="edit" size={14} />Editar</button>}
        </>} />)}
      {can("projects.write") && <button className="pcard add" onClick={() => setNewProj(true)}><Icon name="plus" size={22} /><b>Novo projeto</b><span>Web, desktop, API ou misto</span></button>}
    </section>

    {proj && <>
      <div className="sechead"><h2><span className="lbl">Projeto ativo</span>{proj.name}</h2>
        <div className="inline">
          <button className="btn" onClick={() => P.sources(proj)}><Icon name="upload" />Fontes</button>
          <a className="btn" href={`#/projetos/${proj.id}`}><Icon name="folder" />Abrir o projeto</a>
          <button className="btn p" onClick={P.gen}><Icon name="spark" />Gerar plano</button></div></div>
      <section className="grid g4">
        <Kpi label="Taxa de sucesso (7 dias)" value={s?.success_rate != null ? `${(s.success_rate * 100).toFixed(1)}%` : "—"} detail={`${s?.cases ?? 0} casos executados`} />
        <Kpi label="Execuções (7 dias)" value={s?.executions ?? "—"} detail={`duração média ${fmtDur(s?.avg_duration_s)}`} />
        <Kpi label="Regressões na última" value={last?.summary?.regression ?? 0} tone={last?.summary?.regression ? "var(--rg)" : undefined} detail={last ? `${last.code} · ${last.build_label ?? ""}` : "—"} />
        <Kpi label="Testes instáveis" value={s?.flaky ?? 0} detail="passam e falham sem mudança" />
      </section>
      <FirstSteps sources={srcs.data?.length ?? 0} plans={plans.data ?? []} machines={machines.data ?? []} executions={ex.data?.length ?? 0}
        actions={{ sources: () => P.sources(proj), gen: P.gen, plans: () => openRoute("#/planos", "Planos de teste"),
          machine: () => panel({ title: "Cadastrar máquina de execução", width: "md", href: "#/config/maquinas", body: <MachineEnroll onDone={() => machines.reload()} /> }) }} />
      <div className="row">
        <Card title="Execuções recentes" actions={<a href="#/execucoes">Ver todas</a>} style={{ flex: "2 1 560px" }}>
          <div className="scroll"><table><thead><tr><th>ID</th><th>Plano</th><th>Modo</th><th>Gatilho</th><th>Resultado</th><th>Duração</th><th>Quando</th></tr></thead>
            <tbody>{(ex.data ?? []).map(e => <tr key={e.id} className="click" onClick={() => openExecution(panel, e.id, e.code)}>
              <td className="mono"><b>{e.code}</b></td><td>{planLabel(e.plan, e.version)}</td><td>{e.mode}</td><td>{e.trigger}</td>
              <td><Status s={e.status} label={e.summary?.total ? `${e.summary.passed}/${e.summary.total}${e.summary.regression ? ` · ${e.summary.regression} regressão` : ""}` : undefined} /></td>
              <td>{fmtDur(e.duration_s)}</td><td>{fmtDate(e.queued_at)}</td></tr>)}
              {!ex.data?.length && <tr><td colSpan={7} className="empty">Nenhuma execução ainda.</td></tr>}</tbody></table></div>
        </Card>
        <div className="stack" style={{ flex: "1 1 320px" }}>
          <Card title="Planos" actions={<a href="#/planos">Ver todos</a>}>
            <div className="list">{(plans.data ?? []).slice(0, 6).map(p => <button key={p.id} className="list-i" onClick={() => openPlan(panel, p.id, p.name)}>
              <span>{p.name} <span className="mono sub">{p.current_version ?? p.latest_version}</span></span><Status s={p.status} /></button>)}
              {!plans.data?.length && <span className="sub">Nenhum plano. <button className="linkbtn" onClick={P.gen}>Gerar com IA</button></span>}</div>
          </Card>
          {has("quality_gate") && <Card title="Entregas aguardando aceite" actions={<a href="#/entrega">Ver</a>}>
            <div className="list">{(gates.data ?? []).slice(0, 5).map(g => <div key={g.id} className="list-i static">
              <span>{g.ref_kind === "pull_request" ? `PR #${g.ref_key}` : g.ref_key} · {g.execution_code}</span><Status s={g.verdict} /></div>)}
              {!gates.data?.length && <span className="sub">Nenhuma entrega avaliada.</span>}</div>
          </Card>}
        </div>
      </div>
    </>}
    {!projects.length && <div className="card empty"><Icon name="folder" size={28} /><h2>Nenhum projeto ainda</h2>
      <p className="sub">Crie o primeiro projeto: nome, tipo (web, desktop, API) e a URL do ambiente de teste.</p></div>}
  </Page>;
}

// Guia de primeiros passos: aparece até o projeto ter a primeira execução, e aponta o próximo passo.
function FirstSteps({ sources, plans, machines, executions, actions }: {
  sources: number; plans: any[]; machines: any[]; executions: number;
  actions: { sources: () => void; gen: () => void; plans: () => void; machine: () => void };
}) {
  const approved = plans.some(p => ["approved", "active"].includes(p.status) || p.approved_at || p.current_status === "approved");
  const online = machines.some(m => m.status === "online");
  const items: [boolean, string, string, () => void][] = [
    [sources > 0, "Envie o que a IA deve ler", "Plano em texto, histórias, documentos, prints ou o Git do app.", actions.sources],
    [plans.length > 0, "Gere o plano de testes", "A IA estrutura suítes e casos e pergunta o que faltar.", actions.gen],
    [approved, "Revise, aprove e gere o código", "Aprovar congela a versão; o código Python sai em seguida.", actions.plans],
    [online, "Ligue uma máquina de execução", "Cadastre a máquina e instale o runner nela.", actions.machine],
    [executions > 0, "Execute e acompanhe", "Veja ao vivo, depois o parecer da IA e os relatórios.", actions.plans],
  ];
  if (items.every(i => i[0])) return null;
  const next = items.findIndex(i => !i[0]);
  const done = items.filter(i => i[0]).length;
  return <Card title="Primeiros passos" actions={<span className="sub" style={{ margin: 0 }}>{done} de {items.length} concluídos</span>}>
    <div className="progress" style={{ marginBottom: 12 }}><i style={{ width: `${done / items.length * 100}%` }} /></div>
    <ol className="steps">{items.map(([ok, t, d, go], i) => <li key={t} className={ok ? "done" : i === next ? "next" : ""}>
      <span className="n">{ok ? "✓" : i + 1}</span><span className="t"><b>{t}</b><span>{d}</span></span>
      {i === next && <button className="btn p sm" onClick={go}>Fazer agora</button>}</li>)}</ol>
  </Card>;
}
