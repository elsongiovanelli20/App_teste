// Projetos: cards com a saúde de cada app testado e, ao abrir, o espaço de trabalho do projeto com todas as
// configurações em abas (escopo, fontes, telas, código, ambientes, planos, execuções, conformidade, massa, ajustes).
import { useEffect, useState } from "react";
import { api, fmtDate, fmtDur, planLabel } from "../api";
import { LineChart } from "../charts";
import { Card, Chip, Icon, InPanel, Kpi, Loading, Page, Status, Tabs, appTypeLabel, projColor, useAction, useApp, useCap, openRoute } from "../ui";
import { Clarify, EditProject, EnvCard, GitContent, MappingPage, NewProject, Sources } from "./Knowledge";
import { GeneratePlan, PlansPage } from "./Plans";
import { ComplianceView } from "./Run";

export function ProjectsPage() {
  const { projects, can, projectId, setProjectId } = useApp();
  const [newProj, setNewProj] = useState(false);
  const [q, setQ] = useState("");
  const list = projects.filter(p => `${p.name} ${p.key} ${p.description ?? ""}`.toLowerCase().includes(q.toLowerCase()));
  return <Page kicker="Projetos" title="Apps em teste" sub="Cada card é um app. Abra para configurar o escopo, as fontes, os ambientes e acompanhar os resultados."
    actions={<>{projects.length > 4 && <input type="search" placeholder="Buscar projeto…" value={q} onChange={e => setQ(e.target.value)} aria-label="Buscar projeto" style={{ width: 220 }} />}
      {can("projects.write") && <a className="btn" href="#/assistente/novo"><Icon name="spark" />Testar um app novo (guiado)</a>}
      {can("projects.write") && <button className="btn p" onClick={() => setNewProj(true)}><Icon name="plus" />Novo projeto</button>}</>}>
    {newProj && <NewProject onClose={() => setNewProj(false)} />}
    <section className="pgrid" aria-label="Projetos">
      {list.map(p => <article key={p.id} className={`pcard ${p.id === projectId ? "on" : ""}`}>
        <a className="pcard-main" href={`#/projetos/${p.id}`} onClick={() => setProjectId(p.id)} style={{ textDecoration: "none" }}>
          <span className="projdot lg" style={{ background: projColor(p.key) }}>{p.key.slice(0, 2)}</span>
          <span style={{ minWidth: 0, flex: 1 }}><b className="pcard-name">{p.name}</b>
            <span className="inline" style={{ gap: 6, marginTop: 4 }}><span className="chip nt">{p.key}</span><span className="chip info">{appTypeLabel(p.app_type)}</span>
              <span className="chip nt">{p.scope_mode === "focused" ? `${p.areas} área(s)` : "app inteiro"}</span></span>
            {p.base_url && <span className="sub mono" style={{ display: "block", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{p.base_url}</span>}</span>
        </a>
        <div className="pcard-kpis">
          <span>Aprovação 30d<b>{p.pass_rate_30d != null ? `${p.pass_rate_30d}%` : "—"}</b></span>
          <span>Execuções 30d<b>{p.executions_30d ?? 0}</b></span>
          <span>Planos · fontes<b>{p.plans ?? 0} · {p.sources ?? 0}</b></span>
        </div>
        <div className="pcard-stats" style={{ paddingTop: 10 }}>
          {p.last_execution ? <span className="inline" style={{ gap: 6 }}>Última <b className="mono">{p.last_execution.code}</b><Status s={p.last_execution.status} /></span> : <span>Sem execuções ainda</span>}
          <span>{p.last_execution_at ? fmtDate(p.last_execution_at) : ""}</span></div>
      </article>)}
      {can("projects.write") && <button className="pcard add" onClick={() => setNewProj(true)}><Icon name="plus" size={22} /><b>Novo projeto</b><span>Web, desktop, API ou misto</span></button>}
    </section>
    {!projects.length && <div className="card empty"><Icon name="folder" size={28} /><h2>Nenhum projeto ainda</h2>
      <p className="sub">Use “Testar um app novo (guiado)”: o assistente pergunta o necessário e monta o projeto, o escopo e o plano.</p></div>}
  </Page>;
}

const WS_TABS: [string, string, any][] = [["resumo", "Resumo", "home"], ["escopo", "Escopo", "target"], ["fontes", "Fontes, PDD e SDD", "folder"], ["telas", "Telas", "map"],
  ["codigo", "Código", "git"], ["ambientes", "Ambientes e acesso", "lock"], ["planos", "Planos", "plan"], ["execucoes", "Execuções", "play"],
  ["conformidade", "Conformidade", "shield"], ["massa", "Massa para validação", "users"], ["ajustes", "Ajustes", "gear"]];

export function ProjectWorkspace({ id, tab }: { id: number; tab: string }) {
  const { projects, projectId, setProjectId, has } = useApp();
  const p = projects.find(x => x.id === id);
  useEffect(() => { if (p && projectId !== id) setProjectId(id); }, [id, p, projectId, setProjectId]);
  if (!projects.length) return <Loading />;
  if (!p) return <div className="card empty"><h2>Projeto não encontrado</h2><p className="sub"><a href="#/projetos">Voltar aos projetos</a></p></div>;
  if (projectId !== id) return <Loading />;
  const cur = WS_TABS.some(t => t[0] === tab) ? tab : "resumo";
  const tabs = WS_TABS.filter(t => t[0] !== "codigo" || has("code_analysis"));
  return <>
    <header className="head"><div className="ws-head">
      <span className="projdot" style={{ background: projColor(p.key) }}>{p.key.slice(0, 2)}</span>
      <div style={{ minWidth: 0 }}><div className="lbl"><a href="#/projetos">Projetos</a> / {p.key}</div><h1 style={{ marginTop: 2 }}>{p.name}</h1>
        <div className="sub">{appTypeLabel(p.app_type)} · {p.base_url ?? "sem URL"} · {p.scope_mode === "focused" ? `escopo focado em ${p.areas} área(s)` : "escopo: app inteiro"}</div></div></div>
      <div className="inline head-actions"><a className="btn" href={`#/assistente`}><Icon name="spark" />Perguntar ao assistente</a></div></header>
    <div className="ws-tabs"><Tabs value={cur} onChange={t => { location.hash = `#/projetos/${id}/${t}`; }} tabs={tabs} /></div>
    <div className="stack" style={{ marginTop: 16 }}>
      <InPanel.Provider value={true}>
        {cur === "resumo" && <Summary p={p} />}
        {cur === "escopo" && <ScopeEditor projectId={id} />}
        {cur === "fontes" && <Sources />}
        {cur === "telas" && <MappingPage />}
        {cur === "codigo" && <GitContent />}
        {cur === "ambientes" && <Environments projectId={id} />}
        {cur === "planos" && <PlansPage />}
        {cur === "execucoes" && <ProjectExecutions projectId={id} />}
        {cur === "conformidade" && <ComplianceView projectId={id} />}
        {cur === "massa" && <UatSettings projectId={id} />}
        {cur === "ajustes" && <EditProject projectId={id} />}
      </InPanel.Provider>
    </div>
  </>;
}

function Summary({ p }: { p: any }) {
  const { panel } = useApp();
  const ov = useCap<any>("analytics.overview", { project_id: p.id, days: 30 });
  const ex = useCap<any[]>("executions.list", { project_id: p.id, limit: 6 }, { poll: 10000 });
  const t = ov.data?.totals;
  const series = (ov.data?.series ?? []).map((s: any) => ({ x: s.d, y: s.pass_rate != null ? Math.round(s.pass_rate * 100) : null }));
  const delta = t?.pass_rate != null && t?.pass_rate_prev != null ? Math.round((t.pass_rate - t.pass_rate_prev) * 100) : null;
  return <>
    <div className="kpis">
      <Kpi label="Aprovação (30 dias)" value={t?.pass_rate != null ? `${Math.round(t.pass_rate * 100)}%` : "—"} detail={delta != null ? `${delta >= 0 ? "▲" : "▼"} ${Math.abs(delta)} p.p. vs. 30 dias anteriores` : `${t?.cases ?? 0} casos executados`} />
      <Kpi label="Execuções" value={t?.executions ?? 0} detail={`${t?.distinct_cases ?? 0} casos diferentes`} />
      <Kpi label="Regressões" value={t?.regressions ?? 0} tone={t?.regressions ? "var(--bad)" : undefined} detail="passava e passou a falhar" />
      <Kpi label="Autocorrigidos" value={t?.autocorrected ?? 0} detail="seletor mudou; achado por outra estratégia" />
      <Kpi label="Tempo por caso (p50)" value={fmtDur(t?.p50_ms ? t.p50_ms / 1000 : null)} detail={`p90 ${fmtDur(t?.p90_ms ? t.p90_ms / 1000 : null)}`} />
    </div>
    <div className="dash">
      <Card><LineChart title="Taxa de aprovação por dia" sub="% dos casos executados que passaram" series={[{ name: "Aprovação", points: series }]} unit="%" /></Card>
      <Card title="Últimas execuções" actions={<a href={`#/projetos/${p.id}/execucoes`}>Ver todas</a>}>
        <div className="list">{(ex.data ?? []).map(e => <a key={e.id} className="list-i" href={`#/execucoes/${e.id}`}>
          <span><b className="mono">{e.code}</b> <span className="sub">{planLabel(e.plan, e.version)} · {fmtDate(e.queued_at)}</span></span>
          <Status s={e.status} label={e.summary?.total ? `${e.summary.passed}/${e.summary.total}` : undefined} /></a>)}
          {!ex.data?.length && <div className="empty sm">Nenhuma execução. Gere e aprove um plano para executar.</div>}</div>
      </Card>
    </div>
    {(ov.data?.areas ?? []).length > 0 && <Card title="Cobertura por área do escopo"><div className="tablewrap"><table><thead><tr><th>Área</th><th>Prioridade</th><th className="num">Casos no plano</th><th className="num">Execuções (30d)</th><th className="num">Aprovação</th></tr></thead>
      <tbody>{ov.data.areas.map((a: any) => <tr key={a.name}><td><b>{a.name}</b>{!a.included && <Chip>fora do escopo</Chip>}</td><td>{["", "alta", "média", "baixa"][a.priority]}</td>
        <td className="num">{a.cases}</td><td className="num">{a.runs}</td><td className="num">{a.runs ? `${Math.round(a.passed / a.runs * 100)}%` : "—"}</td></tr>)}</tbody></table></div></Card>}
    <div className="row">
      <div style={{ flex: "1 1 380px" }}><Clarify projectId={p.id} /></div>
      <Card title="Próximo passo" style={{ flex: "1 1 380px" }}>
        <div className="stack">
          <button className="btn p" onClick={() => panel({ title: "Gerar plano de testes com IA", width: "md", body: <GeneratePlan projectId={p.id} /> })}><Icon name="spark" />Gerar plano de testes</button>
          <a className="btn" href={`#/projetos/${p.id}/escopo`}><Icon name="target" />Definir o escopo</a>
          <a className="btn" href={`#/projetos/${p.id}/fontes`}><Icon name="upload" />Enviar documentos ou gerar PDD/SDD</a>
        </div></Card>
    </div>
  </>;
}

// ---------- escopo ----------
function ScopeEditor({ projectId }: { projectId: number }) {
  const { reloadProjects } = useApp();
  const { busy, run } = useAction();
  const sc = useCap<any>("scope.get", { project_id: projectId });
  const [sugg, setSugg] = useState<any>(null);
  const [edit, setEdit] = useState<any>(null);
  if (!sc.data) return <Loading />;
  const d = sc.data;
  const setMode = async (mode: string) => { if (await run(() => api.cap("scope.set_mode", { project_id: projectId, mode, notes: d.notes ?? null }), mode === "full" ? "Escopo: app inteiro" : "Escopo focado nas áreas")) { sc.reload(); reloadProjects(); } };
  const saveArea = async (a: any) => {
    const r = await run(() => api.cap("scope.save_area", { project_id: projectId, area_id: a.id ?? null, name: a.name, goal: a.goal ?? "", entry: a.entry || null, persona: a.persona || null,
      keywords: typeof a.keywords === "string" ? a.keywords.split(",").map((x: string) => x.trim()).filter(Boolean) : a.keywords,
      flows: typeof a.flowsText === "string" ? parseFlows(a.flowsText) : a.flows, included: a.included ?? true, priority: Number(a.priority ?? 2) }), "Área salva");
    if (r) { setEdit(null); sc.reload(); reloadProjects(); }
  };
  return <div className="stack">
    <Card title="O que testar" actions={<div className="seg" role="group" aria-label="Modo do escopo">
      {[["full", "O app inteiro"], ["focused", "Só as áreas marcadas"]].map(([k, l]) => <button key={k} className={d.mode === k ? "on" : ""} aria-pressed={d.mode === k} disabled={busy} onClick={() => setMode(k)}>{l}</button>)}</div>}>
      <p className="sub" style={{ marginTop: 0 }}>No modo focado, o plano, o mapeamento e a regressão olham só para as áreas incluídas — mais rápido e mais barato.
        Cada área tem um objetivo (o que provar) e fluxos em linguagem natural (“abrir…, preencher…, clicar…, verificar…”).</p>
      <div className="inline"><button className="btn" onClick={() => setEdit({ name: "", goal: "", priority: 2, included: true, flowsText: "" })}><Icon name="plus" />Nova área</button>
        <button className="btn" disabled={busy} onClick={async () => setSugg(await run(() => api.cap("scope.suggest", { project_id: projectId })))}><Icon name="spark" />Sugerir áreas pelas telas e documentos</button></div>
    </Card>
    {edit && <AreaForm a={edit} onCancel={() => setEdit(null)} onSave={saveArea} busy={busy} />}
    {sugg && <Card title={`Sugestões (${sugg.areas.length})`} actions={<span className="sub">fonte: {sugg.provider}</span>}>
      <div className="stack">{sugg.areas.map((a: any) => <div key={a.name} className="area"><div className="inline" style={{ justifyContent: "space-between" }}><b>{a.name}</b>
        {a.exists ? <Chip kind="ok">já no escopo</Chip> : <button className="btn sm p" disabled={busy} onClick={() => saveArea({ ...a, priority: a.priority ?? 2 })}>Adicionar</button>}</div>
        <span className="sub">{a.goal}</span>{a.flows?.length > 0 && <span className="sub">{a.flows.length} fluxo(s): {a.flows.map((f: any) => f.name).join(", ")}</span>}</div>)}</div></Card>}
    <div className="stack">{(d.areas ?? []).map((a: any) => <div key={a.id} className={`area ${a.included ? "" : "off"}`}>
      <div className="inline" style={{ justifyContent: "space-between" }}>
        <span className="inline" style={{ gap: 8 }}><b>{a.name}</b><Chip kind={a.priority === 1 ? "bad" : a.priority === 2 ? "warn" : "nt"}>prioridade {["", "alta", "média", "baixa"][a.priority]}</Chip>
          {!a.included && <Chip>fora do escopo</Chip>}<Chip kind="info">{d.coverage?.[a.name] ?? 0} caso(s) no plano</Chip></span>
        <span className="inline" style={{ gap: 4 }}>
          <button className="btn sm ghost" onClick={() => setEdit({ ...a, keywords: (a.keywords ?? []).join(", "), flowsText: flowsToText(a.flows) })}><Icon name="edit" size={14} />Editar</button>
          <button className="btn sm ghost" disabled={busy} onClick={() => saveArea({ ...a, included: !a.included })}>{a.included ? "Tirar do escopo" : "Incluir"}</button>
          <button className="btn sm ghost danger" disabled={busy} onClick={async () => { if (confirm(`Excluir a área “${a.name}”?`) && await run(() => api.cap("scope.delete_area", { area_id: a.id }), "Área excluída")) { sc.reload(); reloadProjects(); } }}>Excluir</button></span></div>
      <span>{a.goal}</span>
      {a.flows?.map((f: any) => <details key={f.name}><summary style={{ cursor: "pointer", fontSize: 13 }}><b>{f.name}</b> · {f.steps.length} passo(s){f.expected ? ` · espera: ${f.expected}` : ""}</summary>
        <ol className="olist" style={{ marginTop: 6, fontSize: 13 }}>{f.steps.map((s: string, i: number) => <li key={i}>{s}</li>)}</ol></details>)}
    </div>)}
      {!d.areas?.length && <div className="empty sm">Nenhuma área. O teste cobre o app inteiro.</div>}</div>
  </div>;
}

const flowsToText = (flows: any[]) => (flows ?? []).map(f => `# ${f.name}${f.expected ? ` => ${f.expected}` : ""}\n${f.steps.join("\n")}`).join("\n\n");
function parseFlows(t: string) {
  const out: any[] = []; let cur: any = null;
  for (const raw of t.split("\n")) {
    const l = raw.trim(); if (!l) continue;
    if (l.startsWith("#")) { const [n, e] = l.slice(1).split("=>"); cur = { name: n.trim() || "fluxo", steps: [], expected: e?.trim() || null }; out.push(cur); }
    else { if (!cur) { cur = { name: "principal", steps: [] }; out.push(cur); } cur.steps.push(l); }
  }
  return out;
}

function AreaForm({ a, onCancel, onSave, busy }: { a: any; onCancel: () => void; onSave: (a: any) => void; busy: boolean }) {
  const [f, setF] = useState<any>(a);
  return <Card title={a.id ? `Editar área · ${a.name}` : "Nova área"}>
    <div className="stack">
      <div className="grid g2"><label className="f">Nome<input value={f.name} onChange={e => setF({ ...f, name: e.target.value })} placeholder="Sinistro" /></label>
        <label className="f">Prioridade<select value={f.priority} onChange={e => setF({ ...f, priority: Number(e.target.value) })}><option value={1}>Alta</option><option value={2}>Média</option><option value={3}>Baixa</option></select></label></div>
      <label className="f">Objetivo (o que esta área precisa provar)<textarea rows={2} value={f.goal} onChange={e => setF({ ...f, goal: e.target.value })} placeholder="Abrir um sinistro de colisão e acompanhar o status até a análise" /></label>
      <div className="grid g2"><label className="f">Tela de entrada (opcional)<input className="mono" value={f.entry ?? ""} onChange={e => setF({ ...f, entry: e.target.value })} placeholder="/sinistros/novo" /></label>
        <label className="f">Perfil de usuário (opcional)<input value={f.persona ?? ""} onChange={e => setF({ ...f, persona: e.target.value })} placeholder="Segurado, Analista…" /></label></div>
      <label className="f">Palavras-chave (vírgula)<input value={f.keywords ?? ""} onChange={e => setF({ ...f, keywords: e.target.value })} placeholder="sinistro, protocolo, placa" /></label>
      <label className="f">Fluxos — “# nome =&gt; resultado esperado” e um passo por linha
        <textarea className="mono" rows={7} value={f.flowsText ?? ""} onChange={e => setF({ ...f, flowsText: e.target.value })}
          placeholder={"# Abrir sinistro => Sinistro registrado\nAbrir o portal\nClicar em Novo sinistro\nPreencher placa com ABC1D23\nClicar em Enviar\nVerificar texto \"Sinistro registrado\""} /></label>
      <div className="inline" style={{ justifyContent: "flex-end" }}><button className="btn" onClick={onCancel}>Cancelar</button>
        <button className="btn p" disabled={busy || !f.name.trim()} onClick={() => onSave(f)}>Salvar área</button></div>
    </div></Card>;
}

// ---------- ambientes e acesso ----------
function Environments({ projectId }: { projectId: number }) {
  const { busy, run } = useAction();
  const p = useCap<any>("projects.get", { project_id: projectId });
  const { toast } = useApp();
  const [cred, setCred] = useState<any>(null);
  const [db, setDb] = useState<any>(null);
  const envs = p.data?.environments ?? [];
  return <div className="row">
    <div className="stack" style={{ flex: "1 1 420px" }}><EnvCard projectId={projectId} />
      {p.data && <BrowserCard projectId={projectId} browser={p.data.profile?.browser} reload={p.reload} />}</div>
    <div className="stack" style={{ flex: "1 1 420px" }}>
      {envs.map((e: any) => <Card key={e.id} title={`Acesso · ${e.name}`} actions={<Chip kind={String(e.kind).startsWith("prod") ? "bad" : "info"}>{e.kind}</Chip>}>
        <div className="stack">
          <div className="inline" style={{ justifyContent: "space-between" }}><span>Usuário e senha do app</span>
            <span className="inline" style={{ gap: 6 }}><Status s={e.has_credential ? "ok" : "pending"} label={e.has_credential ? "no cofre" : "não informado"} />
              <button className="btn sm" onClick={() => setCred({ env: e.id, user: "", pw: "" })}>{e.has_credential ? "Trocar" : "Informar"}</button></span></div>
          {cred?.env === e.id && <div className="card" style={{ padding: 12, display: "grid", gap: 8 }}>
            <div className="grid g2"><label className="f">Usuário<input value={cred.user} autoComplete="off" onChange={ev => setCred({ ...cred, user: ev.target.value })} /></label>
              <label className="f">Senha<input type="password" value={cred.pw} autoComplete="new-password" onChange={ev => setCred({ ...cred, pw: ev.target.value })} /></label></div>
            <div className="sub" style={{ margin: 0 }}>Vai direto para o cofre (AES-256-GCM). Nos passos use {"{{usuario}}"} e {"{{senha}}"}; o valor nunca aparece em plano, código, log ou evidência.
              Para testar uma vez com outro usuário, use “Usar outro usuário só nesta execução” ao executar.</div>
            <div className="inline" style={{ justifyContent: "flex-end" }}><button className="btn" onClick={() => setCred(null)}>Cancelar</button>
              <button className="btn p" disabled={busy || !cred.user.trim() || !cred.pw} onClick={async () => { if (await run(() => api.cap("environments.set_credential", { environment_id: e.id, user: cred.user, password: cred.pw }), "Credencial guardada no cofre")) { setCred(null); p.reload(); } }}>Guardar no cofre</button></div></div>}
          <div className="inline" style={{ justifyContent: "space-between" }}><span>Testes de segurança ativos<div className="sub" style={{ margin: 0 }}>XSS com marcador inofensivo, acesso sem login, upload proibido</div></span>
            <label className="check"><input type="checkbox" checked={!!e.security_active} disabled={busy || String(e.kind).startsWith("prod")}
              onChange={async ev => { if (await run(() => api.cap("environments.set_security", { environment_id: e.id, active: ev.target.checked }), ev.target.checked ? "Segurança ativa ligada" : "Segurança ativa desligada")) p.reload(); }} />{e.security_active ? "ligado" : "desligado"}</label></div>
          <div className="inline" style={{ justifyContent: "space-between" }}><span>Banco de dados para regressão<div className="sub" style={{ margin: 0 }}>Conexão somente leitura, guardada no cofre</div></span>
            <span className="inline" style={{ gap: 6 }}><Status s={e.has_database ? "ok" : "pending"} label={e.has_database ? "configurado" : "não configurado"} />
              <button className="btn sm" onClick={() => setDb({ env: e.id, dsn: "", spec: e.api_spec_url ?? "" })}>{e.has_database ? "Trocar" : "Configurar"}</button></span></div>
          {db?.env === e.id && <div className="card" style={{ padding: 12, display: "grid", gap: 8 }}>
            <label className="f">Conexão (postgresql://usuario:senha@host:5432/banco)<input type="password" className="mono" value={db.dsn} autoComplete="off" onChange={ev => setDb({ ...db, dsn: ev.target.value })} /></label>
            <label className="f">Especificação OpenAPI (opcional)<input className="mono" value={db.spec} onChange={ev => setDb({ ...db, spec: ev.target.value })} placeholder="https://hml.empresa.com/api/openapi.json" /></label>
            <div className="sub" style={{ margin: 0 }}>Use um usuário só de leitura. O Provixa.IA lê o esquema (tabelas, colunas, obrigatoriedade) para detectar regressão entre versões; nunca altera dados.</div>
            <div className="inline" style={{ justifyContent: "flex-end" }}><button className="btn" onClick={() => setDb(null)}>Cancelar</button>
              <button className="btn p" disabled={busy || (!db.dsn && db.spec === (e.api_spec_url ?? ""))} onClick={async () => {
                const r: any = await run(() => api.cap("environments.set_database", { environment_id: e.id, dsn: db.dsn || null, api_spec_url: db.spec }), "Banco configurado");
                if (r) { setDb(null); p.reload(); if (r.test && !r.test.ok) toast(`Conexão gravada, mas o teste falhou: ${r.test.error}`, true); }
              }}>Guardar e testar</button></div></div>}
        </div></Card>)}
    </div>
  </div>;
}

function ProjectExecutions({ projectId }: { projectId: number }) {
  const ex = useCap<any[]>("executions.list", { project_id: projectId, limit: 100 }, { poll: 8000 });
  if (!ex.data) return <Loading />;
  return <Card><div className="tablewrap"><table className="click"><thead><tr><th>Execução</th><th>Plano</th><th>Preenchimento</th><th>Resultado</th><th>Efetividade</th><th>Duração</th><th>Início</th></tr></thead><tbody>
    {ex.data.map(e => <tr key={e.id} onClick={() => openRoute(`#/execucoes/${e.id}`, `Execução ${e.code}`)} tabIndex={0} onKeyDown={ev => ev.key === "Enter" && openRoute(`#/execucoes/${e.id}`, `Execução ${e.code}`)}>
      <td><b className="mono">{e.code}</b>{e.build_label && <div className="sub">build {e.build_label}</div>}</td><td>{planLabel(e.plan, e.version)}</td>
      <td>{e.input_mode === "human" ? "usuário real" : e.input_mode === "os" ? "Windows real" : "direto"}</td>
      <td><Status s={e.status} label={e.summary?.total ? `${e.summary.passed}/${e.summary.total}${e.summary.regression ? ` · ${e.summary.regression} regr.` : ""}` : undefined} /></td>
      <td>{e.summary?.effectiveness ? <Chip kind={e.summary.effectiveness.verdict === "efetivo" ? "ok" : e.summary.effectiveness.verdict === "não efetivo" ? "bad" : "warn"}>{e.summary.effectiveness.score} · {e.summary.effectiveness.verdict}</Chip> : "—"}</td>
      <td className="num">{fmtDur(e.duration_s)}</td><td>{fmtDate(e.started_at ?? e.queued_at)}</td></tr>)}
    {!ex.data.length && <tr><td colSpan={7} className="empty">Nenhuma execução.</td></tr>}</tbody></table></div></Card>;
}

function UatSettings({ projectId }: { projectId: number }) {
  const { busy, run } = useAction();
  const l = useCap<any[]>("uat.list", { project_id: projectId });
  const p = useCap<any>("projects.get", { project_id: projectId });
  const [f, setF] = useState<any>(null);
  if (!l.data || !p.data) return <Loading />;
  const cfg = f ?? p.data.profile?.uat ?? { auto: false, records: 3, input_mode: "human" };
  return <div className="row">
    <Card title="Massa para validação humana" style={{ flex: "1 1 380px" }}>
      <div className="stack">
        <p className="sub" style={{ marginTop: 0 }}>Ao fim de cada rodada em que o caminho feliz passou e nenhuma tela está quebrada, o Provixa.IA gera uma automação Python que cria registros
          realistas no app de teste e um roteiro para uma pessoa validar. Nunca em produção; a senha vem do cofre.</p>
        <label className="check"><input type="checkbox" checked={!!cfg.auto} onChange={e => setF({ ...cfg, auto: e.target.checked })} />Gerar automaticamente ao fim de cada rodada aprovada</label>
        <div className="grid g2"><label className="f">Registros por caso<input type="number" min={1} max={50} value={cfg.records} onChange={e => setF({ ...cfg, records: Number(e.target.value) })} /></label>
          <label className="f">Preenchimento<select value={cfg.input_mode} onChange={e => setF({ ...cfg, input_mode: e.target.value })}><option value="human">Usuário real</option><option value="fast">Direto</option></select></label></div>
        <button className="btn p" style={{ alignSelf: "flex-start" }} disabled={busy || !f} onClick={async () => { if (await run(() => api.cap("uat.configure", { project_id: projectId, ...cfg }), "Configuração salva")) { setF(null); p.reload(); } }}>Salvar</button>
      </div></Card>
    <Card title="Massas geradas" style={{ flex: "2 1 480px" }}>
      <div className="list">{l.data.map((m: any) => <a key={m.id} className="list-i" href={`#/execucoes/${m.id}`}>
        <span><b className="mono">{m.code}</b> <span className="sub">{fmtDate(m.queued_at)}{m.summary?.total ? ` · ${m.summary.passed}/${m.summary.total} registro(s) criados` : ""}</span></span><Status s={m.status} /></a>)}
        {!l.data.length && <div className="empty sm">Nenhuma massa gerada ainda.</div>}</div></Card>
  </div>;
}


function BrowserCard({ projectId, browser, reload }: { projectId: number; browser: any; reload: () => void }) {
  const { busy, run } = useAction();
  const mode = browser?.source === "manual" ? (browser.private ? "sim" : "nao") : "auto";
  const set = async (v: string) => {
    await run(() => api.cap("projects.set_browser", { project_id: projectId, private: v === "auto" ? null : v === "sim" }), "Navegador do projeto atualizado");
    reload();
  };
  return <Card title="Navegador dos casos web">
    <div className="stack">
      <div className="inline" style={{ justifyContent: "space-between" }}><span>Abrir em janela anônima/InPrivate</span>
        <Status s={browser?.private ? "ok" : "pending"} label={browser?.private ? "sim" : "não"} /></div>
      <div className="sub" style={{ margin: 0 }}>{browser?.private
        ? <>Decidido {browser.source === "manual" ? "manualmente" : "pelas fontes"}{browser.why && browser.source !== "manual" ? <>: “{browser.why}”</> : null}.</>
        : browser?.source === "manual" ? "Definido manualmente: nunca em janela anônima."
        : "Nas fontes não há indicação de que o app só abra em janela anônima. A decisão é revista a cada geração do plano."}</div>
      <label className="f">Decisão<select value={mode} disabled={busy} onChange={e => set(e.target.value)}>
        <option value="auto">Automático — o Provixa.IA decide pelas fontes ao gerar o plano</option>
        <option value="sim">Sempre em janela anônima/InPrivate</option>
        <option value="nao">Nunca (navegador de teste isolado)</option></select></label>
      <div className="sub" style={{ margin: 0 }}>Um caso também pode pedir isso sozinho com a linha <span className="mono">- navegador: anônimo</span> no plano.
        Na hora de executar dá para escolher outro navegador só para aquela execução.</div>
      <Controls projectId={projectId} browser={browser} reload={reload} />
    </div>
  </Card>;
}


/** Repetibilidade: relógio e Math.random controlados, fuso e tela. Vazio = navegador real. */
function Controls({ projectId, browser, reload }: { projectId: number; browser: any; reload: () => void }) {
  const { busy, run } = useAction();
  const [v, setV] = useState({ clock: browser?.clock || "", random_seed: browser?.random_seed ?? "", timezone: browser?.timezone || "", viewport: browser?.viewport || "" });
  const save = async () => {
    await run(() => api.cap("projects.set_controls", { project_id: projectId, clock: v.clock || null,
      random_seed: v.random_seed === "" ? null : Number(v.random_seed), timezone: v.timezone || null, viewport: v.viewport || null }), "Controles salvos — valem na próxima execução");
    reload();
  };
  return <details style={{ marginTop: 6 }}><summary className="sub" style={{ cursor: "pointer" }}>Repetibilidade (relógio, aleatoriedade, fuso, tela){(browser?.clock || browser?.random_seed != null) ? " · ativa" : ""}</summary>
    <div className="stack" style={{ marginTop: 8 }}>
      <p className="sub" style={{ margin: 0 }}>Para apps que mostram a data de hoje, calculam prazos ou sorteiam valores: fixar o relógio e a semente faz a mesma execução dar o mesmo resultado.</p>
      <div className="grid g2">
        <label className="f">Relógio do navegador<input placeholder="2026-01-15T10:00:00-03:00" value={v.clock} onChange={e => setV({ ...v, clock: e.target.value })} /></label>
        <label className="f">Semente do Math.random<input type="number" placeholder="vazio = aleatório real" value={v.random_seed} onChange={e => setV({ ...v, random_seed: e.target.value })} /></label>
        <label className="f">Fuso<input placeholder="America/Sao_Paulo" value={v.timezone} onChange={e => setV({ ...v, timezone: e.target.value })} /></label>
        <label className="f">Tela<input placeholder="1366x768 · 390x844 (celular)" value={v.viewport} onChange={e => setV({ ...v, viewport: e.target.value })} /></label>
      </div>
      <div><button className="btn sm p" disabled={busy} onClick={save}>Salvar controles</button></div>
    </div></details>;
}
