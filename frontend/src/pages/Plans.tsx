import { useEffect, useState } from "react";
import { api, downloadProtected, fmtDate } from "../api";
import { Card, Chip, Icon, Modal, Page, Status, useAction, useApp, useCap, askText, openRoute } from "../ui";
import { Clarify } from "./Knowledge";

export function PlansPage({ openGenerate = false }: { openGenerate?: boolean }) {
  const { projectId } = useApp();
  const { busy, run } = useAction();
  const [flt, setFlt] = useState({ status: "", search: "", tag: "", mode: "" });
  const [folder, setFolder] = useState<number | null>(null);
  const [gen, setGen] = useState(openGenerate);
  const folders = useCap<any[]>("folders.list", { project_id: projectId }, { deps: [projectId] });
  const plans = useCap<any[]>("plans.list", { project_id: projectId, folder_id: folder, status: flt.status || null, search: flt.search || null, tag: flt.tag || null, mode: flt.mode || null },
    { deps: [projectId, folder] });
  const { panel } = useApp();
  const openGen = () => projectId && panel({ title: "Gerar plano de testes com IA", width: "md", body: <GeneratePlan projectId={projectId} folderId={folder} /> });
  useEffect(() => { if (gen && projectId) { const t = setTimeout(openGen, 0); setGen(false); return () => clearTimeout(t); } }, [gen, projectId]);
  return <Page kicker="Planejar" title="Planos de teste" actions={<>
    <button className="btn" onClick={async () => { const n = await askText({ title: "Nova pasta de planos", label: "Nome da pasta", ok: "Criar pasta" }); if (n) { await run(() => api.cap("folders.create", { name: n, parent_id: folder, project_id: projectId }), "Pasta criada"); folders.reload(); } }}>Nova pasta</button>
    <button className="btn" disabled={!projectId} onClick={() => projectId && panel({ title: "Novo plano", width: "md",
      body: <NewPlan projectId={projectId} folderId={folder} plans={plans.data ?? []} onGenerate={openGen} onDone={() => plans.reload()} /> })}><Icon name="plus" />Novo plano</button>
    <button className="btn p" disabled={!projectId} onClick={openGen}><Icon name="spark" />Gerar plano com IA</button></>}>
    <div className="inline">
      <input type="search" placeholder="Buscar por nome…" value={flt.search} onChange={e => setFlt({ ...flt, search: e.target.value })} style={{ flex: "1 1 240px", width: "auto" }} aria-label="Buscar planos" />
      <select value={flt.status} onChange={e => setFlt({ ...flt, status: e.target.value })} style={{ width: 180 }} aria-label="Status"><option value="">Status: todos</option>
        <option value="approved">Aprovado</option><option value="in_review">Em revisão</option><option value="draft">Rascunho</option><option value="archived">Arquivado</option></select>
      <select value={flt.mode} onChange={e => setFlt({ ...flt, mode: e.target.value })} style={{ width: 160 }} aria-label="Modo"><option value="">Modo: todos</option><option value="script">Script</option><option value="agent">Agente IA</option><option value="hybrid">Híbrido</option></select>
      <input placeholder="Tag" value={flt.tag} onChange={e => setFlt({ ...flt, tag: e.target.value })} style={{ width: 140 }} aria-label="Tag" />
      <button className="btn" onClick={() => plans.reload()}>Filtrar</button>
    </div>
    <div className="row">
      <Card title="Pastas" style={{ flex: "1 1 220px" }}>
        <div className="tree"><div className={folder === null ? "on" : ""} onClick={() => setFolder(null)}>Todos os planos</div>
          {(folders.data ?? []).map(f => <div key={f.id} className={folder === f.id ? "on" : ""} onClick={() => setFolder(f.id)} style={{ paddingLeft: 10 + (f.depth - 1) * 14 }}>
            <span>{f.name}</span><span>{f.plans}</span></div>)}</div>
      </Card>
      <Card style={{ flex: "4 1 560px" }}>
        <div className="scroll"><table><thead><tr><th>Plano</th><th>Versão</th><th>Status</th><th>Casos</th><th>Modo</th><th>Última execução</th><th>Responsável</th><th>Atualizado</th></tr></thead><tbody>
          {(plans.data ?? []).map(p => <tr key={p.id} className="click" onClick={() => openPlan(panel, p.id, p.name)}>
            <td><b>{p.name}</b><div className="sub" style={{ margin: 0 }}>{p.folder?.replace(/\./g, " / ")} {p.tags.map((t: string) => <Chip key={t}>{t}</Chip>)}</div></td>
            <td className="mono">{p.current_version ?? p.latest_version}{p.latest_version !== p.current_version && p.current_version ? ` (+${p.latest_version})` : ""}</td>
            <td><Status s={p.status} /></td><td>{p.cases}</td><td>{p.default_mode}</td>
            <td>{p.last_execution ? <Status s={p.last_status} label={`${p.last_execution} · ${p.last_summary?.passed ?? 0}/${p.last_summary?.total ?? 0}`} /> : "—"}</td>
            <td>{p.owner ?? "—"}</td><td>{fmtDate(p.updated_at)}</td></tr>)}
          {!plans.data?.length && <tr><td colSpan={8} className="empty">Nenhum plano. Use “Gerar plano com IA”.</td></tr>}</tbody></table></div>
      </Card>
    </div>
  </Page>;
}

// Abre o detalhe do plano no painel lateral (sem sair do menu atual)
export function openPlan(panel: (p: any) => void, id: number, name?: string) {
  panel({ title: name ?? "Plano de teste", width: "xl", href: `#/planos/${id}`, body: <PlanDetail id={id} /> });
}

// Geração de plano com IA (usada nos Planos, nas Fontes e na Visão geral)
export function GeneratePlan({ projectId, folderId = null, name = "" }: { projectId: number; folderId?: number | null; name?: string }) {
  const { busy, run } = useAction();
  const { panel } = useApp();
  const sources = useCap<any[]>("sources.list", { project_id: projectId }, { deps: [projectId] });
  const [g, setG] = useState({ name, ids: [] as number[] });
  const [needs, setNeeds] = useState<any>(null);
  const ready = (sources.data ?? []).filter(s => s.status === "ready");
  const all = useCap<any[]>("plans.list", { project_id: projectId }, { deps: [projectId] });
  const same = (all.data ?? []).find(p => p.name.trim().toLowerCase() === g.name.trim().toLowerCase());
  const done = (r: any) => { if (r?.plan_id) openPlan(panel, r.plan_id, g.name); };
  return <div className="stack">
    <p className="sub" style={{ margin: 0 }}>A IA estrutura o plano a partir das fontes processadas (pode vir sem estrutura) e cria uma versão para você revisar e aprovar.</p>
    <label className="f">Nome do plano<input value={g.name} onChange={e => setG({ ...g, name: e.target.value })} placeholder="Ex.: Regressão, Fumaça, Ponta a ponta Sinistro → BPM" autoFocus list="plan-names" /></label>
    <datalist id="plan-names">{(all.data ?? []).map(p => <option key={p.id} value={p.name} />)}</datalist>
    {same ? <div className="msg warn">Já existe o plano <b>{same.name}</b> ({same.current_version ?? same.latest_version}). Gerar com este nome cria uma <b>nova versão</b> dele.
      Para ter outro plano, use outro nome.</div>
      : g.name.trim() && <div className="msg info">Será criado o plano novo <b>{g.name.trim()}</b>. O projeto pode ter quantos planos quiser.</div>}
    <div className="lbl">Fontes usadas (nenhuma marcada = todas)</div>
    <div className="checklist">{ready.map(s => <label key={s.id} className="inline">
      <input type="checkbox" checked={g.ids.includes(s.id)} onChange={e => setG({ ...g, ids: e.target.checked ? [...g.ids, s.id] : g.ids.filter(i => i !== s.id) })} />{s.title} <Chip>{s.kind}</Chip></label>)}
      {sources.data && !ready.length && <div className="msg info">Nenhuma fonte processada ainda. Adicione documentos em <b>Fontes</b>.</div>}</div>
    {needs && <div className="msg warn">{needs.message}</div>}
    {needs && <Clarify projectId={projectId} compact />}
    <div className="inline"><button className="btn p" disabled={busy || !g.name} onClick={async () => {
      const r = await run(() => api.cap("plans.generate", { project_id: projectId, name: g.name, source_ids: g.ids.length ? g.ids : null, folder_id: folderId }));
      if (r?.needs_clarification) { setNeeds(r); return; }
      done(r);
    }}>{busy ? "Estruturando…" : needs ? "Tentar de novo" : "Gerar plano"}</button>
      {needs && <button className="btn" disabled={busy} onClick={async () => {
        done(await run(() => api.cap("plans.generate", { project_id: projectId, name: g.name, source_ids: g.ids.length ? g.ids : null, folder_id: folderId, ignore_gaps: true })));
      }}>Gerar mesmo assim (assumir o que falta)</button>}</div>
  </div>;
}

export function PlanDetail({ id }: { id: number }) {
  const { can, panel } = useApp();
  const { busy, run } = useAction();
  const [vid, setVid] = useState<number | null>(null);
  const p = useCap("plans.get", { plan_id: id, version_id: vid }, { deps: [id, vid] });
  const vId = p.data?.version?.id;
  const lint = useCap(vId ? "plans.lint" : null, { version_id: vId }, { deps: [vId] });
  const [selCase, setSelCase] = useState<string | null>(null);
  const [cmp, setCmp] = useState<any>(null);
  const [ask, setAsk] = useState<any>(null);
  const [exec, setExec] = useState(false);
  const d = p.data;
  if (!d) return <div className="empty">Carregando…</div>;
  const v = d.version;
  const cases = v.suites.flatMap((s: any) => s.cases);
  const c = cases.find((x: any) => x.code === selCase) ?? cases[0];
  const approved = v.status === "approved";
  return <Page kicker={`Plano · ${v.label}`} title={d.name} sub={`${v.stats.suites} suítes · ${v.stats.cases} casos · gerado por ${v.generated_by === "ai" ? "IA" : v.generated_by === "ai_adjustment" ? "ajuste da IA" : "usuário"}${d.coverage ? ` · cobertura de requisitos ${d.coverage.covered}/${d.coverage.total}` : ""}`}
    actions={<>
      <select value={vid ?? v.id} onChange={e => setVid(Number(e.target.value))} style={{ width: 200 }} aria-label="Versão">{d.versions.map((x: any) => <option key={x.id} value={x.id}>{x.label} · {x.status}</option>)}</select>
      {d.versions.length > 1 && <button className="btn" onClick={async () => setCmp(await api.cap("plans.compare", { version_a: d.versions[1].id, version_b: d.versions[0].id }))}>Comparar versões</button>}
      {!approved && can("plans.approve") && <button className="btn p" disabled={busy} onClick={async () => { const r = await run(() => api.cap("plans.approve", { plan_id: id, version_id: v.id })); if (r) { setAsk(r); p.reload(); } }}>Aprovar {v.label}</button>}
      {approved && <button className="btn" onClick={() => panel({ title: `Código gerado · ${d.name}`, width: "xl", href: `#/codigo/${v.id}`, body: <CodePage versionId={v.id} /> })}><Icon name="cpu" />Código gerado</button>}
      <button className="btn" onClick={() => panel({ title: `Massa de dados · ${d.name} ${v.label}`, width: "xl", body: <TestDataView versionId={v.id} /> })}>Massa de dados</button>
      {(approved || d.current_version_id) && <button className="btn p" onClick={() => setExec(true)}>Executar</button>}
    </>}>
    <div className="inline"><Status s={v.status} />{d.coverage?.uncovered?.length > 0 && <Chip kind="warn">sem caso: {d.coverage.uncovered.join(", ")}</Chip>}</div>
    {lint.data?.warnings?.length > 0 && <details className="msg warn"><summary><b>{lint.data.warnings.length} aviso(s) de qualidade do plano</b> — confira antes de aprovar</summary>
      <ul style={{ margin: "6px 0 0" }}>{lint.data.warnings.map((w: any, i: number) => <li key={i}><span className="mono">{w.case}</span> · {w.message || w.kind}</li>)}</ul></details>}
    {ask && <div className="card pad ai stack"><Chip kind="info">Assistente IA</Chip><div style={{ fontSize: 15 }}>{ask.next.question}</div>
      <div className="inline"><button className="btn p" disabled={busy} onClick={async () => { const r = await run(() => api.cap("code.generate", { version_id: v.id }), "Código gerado"); if (r) openRoute(`#/codigo/${v.id}`, "Código gerado"); }}>Sim, gerar código</button>
        <button className="btn" onClick={() => setAsk(null)}>Depois</button></div></div>}
    <div className="row">
      <Card title="Suítes e casos" style={{ flex: "1 1 280px" }}>
        <div className="tree">{v.suites.map((s: any) => <div key={s.id} style={{ display: "block", cursor: "default" }}><b>{s.code} · {s.name}</b>
          {s.cases.map((x: any) => <div key={x.id} className={c?.code === x.code ? "on" : ""} onClick={() => setSelCase(x.code)} style={{ paddingLeft: 16 }}>
            <span style={{ minWidth: 0 }}>{x.code} {x.title.slice(0, 46)}</span><Chip kind={x.exec_mode === "script" ? "nt" : "info"}>{x.exec_mode}</Chip></div>)}</div>)}</div>
      </Card>
      {c && <Card style={{ flex: "3 1 520px" }} title={<span><span className="mono sub">{c.code}</span> {c.title}</span>}>
        <div className="stack">
          <div className="inline"><Chip kind={c.priority === "high" ? "bad" : "nt"}>prioridade {c.priority}</Chip>{c.kinds.map((k: string) => <Chip key={k}>{k}</Chip>)}<Chip kind="info">modo {c.exec_mode}</Chip></div>
          <div className="grid g2"><div><div className="lbl">Rastreabilidade</div>{c.requirement_codes.join(", ") || "—"}</div><div><div className="lbl">Resultado esperado</div>{c.expected || "—"}</div></div>
          <div className="scroll"><table><thead><tr><th>#</th><th>Passo</th><th>Interpretação</th></tr></thead><tbody>
            {c.steps.map((s: any) => <tr key={s.ord}><td>{s.ord}</td><td>{s.action}</td><td>{s.parsed ? <Chip kind="ok">script: {s.parsed.kind}</Chip> : <Chip kind="info">agente (linguagem natural)</Chip>}</td></tr>)}
            {!c.steps.length && <tr><td colSpan={3} className="sub">Sem passos: o agente executa a partir da descrição e do resultado esperado.</td></tr>}</tbody></table></div>
          {c.agent_instructions && <div className="msg info"><b>Instruções do agente:</b> {c.agent_instructions}</div>}
          {c.test_data?.massa && <div className="msg info"><b>Massa gerada pelo Provixa.IA</b> — {c.test_data.massa.origem}
            <ul style={{ margin: "6px 0 0" }}>{Object.entries(c.test_data.massa.campos || {}).map(([k, val]: any) => <li key={k}><b>{k}:</b> <span className="mono">{String(val)}</span></li>)}</ul></div>}
          {c.test_data?.navegador === "private" && <Chip kind="info">roda em janela anônima/InPrivate</Chip>}
        </div>
      </Card>}
      <Card title="Histórico de versões" style={{ flex: "1 1 260px" }}>
        <div className="stack">{d.versions.map((x: any) => <div key={x.id} className="inline" style={{ alignItems: "flex-start" }}><Status s={x.status} label={x.label} />
          <div style={{ flex: 1, fontSize: 13 }}><b>{x.status === "approved" ? x.approved_by ? `Aprovado por ${x.approved_by}` : "Aprovado (automação do sistema)" : x.generated_by === "ai" ? "Gerado pela IA" : x.generated_by === "ai_adjustment" ? "Ajuste da IA (contestação)" : x.created_by ? `Edição · ${x.created_by}` : "Edição"}</b>
            <div className="sub" style={{ margin: 0 }}>{fmtDate(x.created_at)} {x.change_summary?.adjusted_case ? `· ${x.change_summary.adjusted_case}` : ""}</div></div>
          {x.id !== v.id && <button className="btn sm" onClick={() => setVid(x.id)}>Ver</button>}</div>)}
          <button className="btn sm" onClick={async () => { await run(() => api.cap("plans.restore_version", { plan_id: id, version_id: v.id }), "Nova versão criada a partir desta"); p.reload(); }}>Restaurar esta versão</button></div>
      </Card>
    </div>
    {cmp && <Modal title={`Comparação ${cmp.a} → ${cmp.b}`} onClose={() => setCmp(null)}>
      <div><b>Adicionados:</b> {cmp.added.join(", ") || "nenhum"}</div><div><b>Removidos:</b> {cmp.removed.join(", ") || "nenhum"}</div>
      <div><b>Alterados:</b> {cmp.changed.map((x: any) => `${x.code} (${x.fields.join(", ")})`).join("; ") || "nenhum"}</div></Modal>}
    {exec && <RunModal planId={id} cases={cases} onClose={() => setExec(false)} />}
  </Page>;
}

function RunModal({ planId, cases, onClose }: { planId: number; cases: any[]; onClose: () => void }) {
  const { busy, run } = useAction();
  const [mode, setMode] = useState("hybrid");
  const [sel, setSel] = useState<string[]>([]);
  const [build, setBuild] = useState("");
  const [input, setInput] = useState("fast");
  const [browser, setBrowser] = useState("");
  const [other, setOther] = useState(false);
  const [tu, setTu] = useState(""); const [tp, setTp] = useState("");
  const tempOk = !other || (tu.trim() && tp);
  return <Modal title="Executar plano" onClose={onClose}>
    <div role="radiogroup" className="stack">{[["script", "Só script Python", "Determinístico e rápido, sem trocar de motor. Passos em linguagem natural ficam pendentes."],
      ["agent", "Agente de IA", "Decide os passos na hora. Para processos dinâmicos e vários apps."],
      ["hybrid", "Automático (recomendado)", "O app decide por caso: script onde há passos do plano; agente para texto livre; agente de tela (FreeFall) para ações visuais ou quando a automação não consegue agir. O motivo fica no caso."]].map(([k, t, d]) =>
        <label key={k} className="card" style={{ padding: 12, display: "flex", gap: 10, cursor: "pointer", borderColor: mode === k ? "var(--accent)" : undefined }}>
          <input type="radio" name="mode" checked={mode === k} onChange={() => setMode(k)} /><span><b>{t}</b><br /><span className="sub">{d}</span></span></label>)}</div>
    <label className="f">Como preencher os formulários<select value={input} onChange={e => setInput(e.target.value)}>
      <option value="fast">Direto (mais rápido)</option><option value="human">Como usuário real (mouse e teclado)</option>
      <option value="os">Mouse e teclado REAIS do Windows (quando o Playwright não serve: a máquina fica ocupada; não mexa no mouse)</option>
      <option value="both">Os dois, pareados, e comparar (pega máscara, evento de teclado, validação no blur)</option></select></label>
    <label className="f">Navegador<select value={browser} onChange={e => setBrowser(e.target.value)}>
      <option value="">Automático — isolado, ou janela anônima/InPrivate quando o app exige (decidido ao gerar o plano)</option>
      <option value="isolated">Navegador de teste isolado</option>
      <option value="private">Janela anônima/InPrivate do Chrome/Edge (sem cookies, cache ou sessão anteriores)</option>
      <option value="profile">Meu navegador — Chrome/Edge instalado, com meu perfil de testes</option>
      <option value="attach">Meu navegador já aberto (atalho “Provixa.IA · Meu navegador de testes”)</option></select></label>
    {(browser === "profile" || browser === "attach") && <div className="msg info" style={{ margin: 0 }}>
      Para sistemas que bloqueiam navegador automatizado. Usa o Chrome ou Edge instalado na máquina de teste, sem as marcas de automação, num
      perfil de testes separado do seu pessoal: entre uma vez nos seus sistemas por ele (SSO, 2FA) e os logins continuam valendo.
      Os casos rodam um por vez na janela visível{browser === "attach" ? "; se o navegador não estiver aberto, o Provixa.IA abre" : ""}.
      {browser === "attach" ? " Neste modo não há vídeo (prints, trace e logs continuam)." : ""}</div>}
    <label className="f">Build / versão do app (opcional)<input value={build} onChange={e => setBuild(e.target.value)} placeholder="4.2.18" /></label>
    <label className="check"><input type="checkbox" checked={other} onChange={e => setOther(e.target.checked)} />Usar outro usuário só nesta execução</label>
    {other && <div className="card" style={{ padding: 12, display: "grid", gap: 8 }}>
      <div className="sub" style={{ margin: 0 }}>Para validar algo com um perfil diferente do habitual. Usuário e senha ficam só na memória do servidor durante esta
        execução: não vão para o cofre, banco, logs, prints ou relatórios, e somem quando ela termina. Se o servidor reiniciar no meio, inicie de novo.</div>
      <div className="grid g2"><label className="f">Usuário<input value={tu} onChange={e => setTu(e.target.value)} autoComplete="off" /></label>
        <label className="f">Senha<input type="password" value={tp} onChange={e => setTp(e.target.value)} autoComplete="new-password" /></label></div></div>}
    <div className="lbl">Casos (nenhum marcado = todos)</div>
    <div className="stack" style={{ maxHeight: 180, overflow: "auto" }}>{cases.map(c => <label key={c.code} className="inline"><input type="checkbox" checked={sel.includes(c.code)}
      onChange={e => setSel(e.target.checked ? [...sel, c.code] : sel.filter(x => x !== c.code))} />{c.code} · {c.title}</label>)}</div>
    <button className="btn p" disabled={busy || !tempOk} onClick={async () => {
      const r: any = await run(() => api.cap("executions.start", { plan_id: planId, mode, case_codes: sel.length ? sel : null, build_label: build || null,
        input_mode: input, ...(browser ? { browser_mode: browser } : {}), ...(other ? { temp_user: tu.trim(), temp_password: tp } : {}) }));
      setTp("");
      if (r) { onClose(); openRoute(`#/execucoes/${r.execution_id}`, "Execução"); }
    }}>Executar agora</button>
  </Modal>;
}

/** Pacote completo (roda sozinho) + autoteste: o app executa o zip como o usuário faria e diz se o script fez o que o plano propõe. */
function PackageCard({ d, reload }: { d: any; reload: () => void }) {
  const { busy, run } = useAction();
  const [rows, setRows] = useState("1-2");
  const pk = d.checks?.package;
  const st = d.checks?.selftest;
  const running = st && ["queued", "running"].includes(st.status);
  useEffect(() => { if (!running) return; const t = setInterval(reload, 4000); return () => clearInterval(t); }, [running]);
  if (!pk) return null;
  const dd = Object.entries(pk.data_driven || {});
  return <Card title="Pacote de automação (roda sem o Provixa.IA)">
    <div className="inline" style={{ gap: 8, flexWrap: "wrap" }}>
      <Chip kind={pk.kit_embedded ? "ok" : "warn"}>{pk.kit_embedded ? "Kit embutido em lib/" : "Kit não embutido"}</Chip>
      {dd.map(([code, n]) => <Chip key={code} kind="info">{code}: planilha com {String(n)} casos simulados</Chip>)}
      <Chip kind="info">Anexos {pk.attachments}{pk.fake_attachments ? ` · ${pk.fake_attachments} fictício(s) FAKE` : ""}</Chip>
      <Chip>Fontes copiadas {pk.sources_copied}</Chip>
    </div>
    <p className="sub">Baixe o .zip, rode <span className="mono">python executar.py --verificar</span> e depois <span className="mono">python executar.py</span>: o README explica pastas, massa (dados/massa.xlsx, com a origem de cada valor) e configuração. Credenciais nunca vão no pacote.</p>
    <div className="inline" style={{ gap: 8, alignItems: "flex-end" }}>
      <label className="f" style={{ margin: 0 }}>Linhas da massa<input value={rows} onChange={e => setRows(e.target.value)} style={{ width: 90 }} /></label>
      <button className="btn p" disabled={busy || running} onClick={async () => { await run(() => api.cap("code.selftest", { artifact_id: d.id, rows }), "Autoteste na fila"); reload(); }}>
        <Icon name="play" size={14} />{running ? "Autoteste rodando…" : "Executar autoteste"}</button>
      <span className="sub" style={{ margin: 0 }}>Roda o zip exportado numa pasta nova contra o ambiente do projeto.</span>
    </div>
    {st && !running && <div className="stack" style={{ marginTop: 10 }}>
      <div className={`msg ${st.status === "ok" ? "ok" : st.status === "error" || st.status === "package_error" ? "bad" : "warn"}`}>
        {st.status === "ok" ? "O script executou o que o plano propõe: nenhum erro do script/pacote." :
         st.status === "package_error" ? "O pacote não passou na conferência (planilha, anexos ou coleta dos testes)." :
         st.status === "error" ? `Autoteste não terminou: ${st.error}` : "Há erro do SCRIPT: o gerador precisa de ajuste."}
        {st.finished_at && <span className="sub"> · linhas {st.rows} · {fmtDate(st.finished_at)}</span>}</div>
      {st.steps_executed != null && <div className="inline" style={{ gap: 8 }}>
        <Chip kind="ok">{st.steps_passed}/{st.steps_executed} passos passaram</Chip>
        <Chip kind={st.script_errors?.length ? "bad" : "ok"}>Erros do script: {st.script_errors?.length ?? 0}</Chip>
        <Chip kind={st.locator_failures?.length ? "warn" : "ok"}>Elemento não achado: {st.locator_failures?.length ?? 0}</Chip>
        <Chip kind={st.app_failures?.length ? "bad" : "ok"}>Falhas do app: {st.app_failures?.length ?? 0}</Chip></div>}
      {(st.results ?? []).length > 0 && <table className="tbl"><thead><tr><th>Caso</th><th>Resultado</th><th>Motivo</th></tr></thead>
        <tbody>{st.results.map((r: any, i: number) => <tr key={i}><td className="mono">{r.case}</td><td><Status s={r.status} /></td><td className="sub">{r.message}</td></tr>)}</tbody></table>}
      {[...(st.script_errors ?? []), ...(st.locator_failures ?? [])].slice(0, 8).map((x: any, i: number) => <div key={i} className="msg warn"><b>{x.passo}</b> — {x.mensagem}</div>)}
    </div>}
  </Card>;
}

export function CodePage({ versionId }: { versionId: number }) {
  const { busy, run } = useAction();
  const { toast } = useApp();
  const a = useCap("code.get", { version_id: versionId }, { deps: [versionId] });
  const [file, setFile] = useState<{ path: string; content: string; binary?: boolean; bytes?: number } | null>(null);
  const [loadingFile, setLoadingFile] = useState(false);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Record<string, boolean>>({ "": true, tests: true, pages: true });
  const d = a.data;
  const openFile = async (path: string) => {
    setLoadingFile(true);
    try { setFile(await api.cap("code.read_file", { artifact_id: d.id, path })); } catch (e: any) { toast(e.message, true); } finally { setLoadingFile(false); }
  };
  // abre direto o primeiro teste: a tela nunca começa com o visualizador vazio
  useEffect(() => { if (d && !file) { const first = d.files.find((f: any) => f.path.startsWith("tests/")) ?? d.files[0]; if (first) openFile(first.path); } }, [d?.id]);
  const groups: Record<string, any[]> = {};
  for (const f of (d?.files ?? []).filter((f: any) => !q || f.path.toLowerCase().includes(q.toLowerCase()) || (f.case_code ?? "").toLowerCase().includes(q.toLowerCase()))) {
    const dir = f.path.includes("/") ? f.path.split("/")[0] : "";
    (groups[dir] ??= []).push(f);
  }
  const lines = (file?.content ?? "").split("\n");
  return <Page kicker="Código de execução" title="Código Python gerado" sub={d ? `pytest + testpilot_kit · ${d.framework} · OCR ${d.vision_mode}` : undefined}
    actions={<div className="inline">
      {d && <button className="btn" onClick={() => downloadProtected(`/api/code/${d.id}.zip`, `codigo-v${versionId}.zip`).catch(e => toast(e.message, true))}><Icon name="download" />Baixar .zip</button>}
      <button className="btn p" disabled={busy} onClick={async () => { await run(() => api.cap("code.generate", { version_id: versionId }), "Código regenerado"); setFile(null); a.reload(); }}>Regenerar</button></div>}>
    {a.error && <div className="msg warn">{a.error.message} <button className="btn sm" onClick={async () => { await run(() => api.cap("code.generate", { version_id: versionId }), "Código gerado"); a.reload(); }}>Gerar agora</button></div>}
    {!d && !a.error && <div className="skel" style={{ height: 300 }} />}
    {d && <div className="stack">
      <div className="inline" style={{ gap: 8 }}>
        <Chip kind={d.checks.syntax_errors?.length ? "bad" : "ok"}>Sintaxe Python: {d.checks.syntax_ok} ok{d.checks.syntax_errors?.length ? ` · ${d.checks.syntax_errors.length} erro(s)` : ""}</Chip>
        <Chip kind="ok">Passos determinísticos {d.checks.steps_script}/{d.checks.steps_total}</Chip>
        <Chip kind="info">Passos para o agente {d.checks.steps_agent}</Chip>
        <Chip kind="ok">Rastreio caso → arquivo {d.checks.traceability}</Chip>
        <span className="sub" style={{ margin: 0 }}>{d.files.length} arquivos · <span className="mono">{d.storage_path}</span></span>
      </div>
      {d.checks.syntax_errors?.map((e: string) => <div key={e} className="msg bad">{e}</div>)}
      <PackageCard d={d} reload={a.reload} />
      <div className="codegrid">
        <section className="card codetree" aria-label="Arquivos">
          <input placeholder="Filtrar arquivo ou caso…" value={q} onChange={e => setQ(e.target.value)} aria-label="Filtrar arquivos" />
          <div className="tree">{Object.entries(groups).sort(([x], [y]) => x === "" ? -1 : y === "" ? 1 : x.localeCompare(y)).map(([dir, fs]) => <div key={dir} className="tree-group">
            {dir && <button className="tree-dir" aria-expanded={!!(open[dir] || q)} onClick={() => setOpen({ ...open, [dir]: !open[dir] })}>
              <Icon name={open[dir] || q ? "chevron-down" : "chevron"} size={12} />{dir}/ <span className="sub" style={{ margin: 0 }}>{fs.length}</span></button>}
            {(open[dir] || q || dir === "") && fs.map((f: any) => <div key={f.path} role="button" tabIndex={0} className={file?.path === f.path ? "on" : ""}
              onClick={() => openFile(f.path)} onKeyDown={e => e.key === "Enter" && openFile(f.path)} style={{ paddingLeft: dir ? 22 : 8 }}>
              <span className="mono">{dir ? f.path.slice(dir.length + 1) : f.path}</span>{f.case_code && <Chip>{f.case_code}</Chip>}</div>)}
          </div>)}</div>
        </section>
        <section className="card codeview">
          <div className="codebar"><span className="mono">{file?.path ?? "Selecione um arquivo"}</span>
            {file && !file.binary && <button className="btn sm ghost" onClick={() => { navigator.clipboard?.writeText(file.content); toast("Copiado"); }}>Copiar</button>}</div>
          {loadingFile ? <div className="empty" style={{ color: "#94A3B8" }}><span className="spin" role="status" aria-label="Carregando" /></div>
            : file?.binary ? <div className="empty" style={{ color: "#CBD5E1" }}>Arquivo binário ({file.bytes} bytes) — imagem-âncora ou anexo usado pelos testes. Baixe o .zip para ver.</div>
            : <pre className="mono codepre">{file ? lines.map((l, n) => <div key={n}><span className="ln">{n + 1}</span>{l || " "}</div>) : null}</pre>}
        </section>
      </div>
    </div>}
  </Page>;
}


/** Massa de dados da versão: por campo, valores válidos, limites e inválidos (partição de equivalência e valor-limite). */
export function TestDataView({ versionId }: { versionId: number }) {
  const r = useCap<any>("testdata.dataset", { version_id: versionId }, { deps: [versionId] });
  const d = r.data;
  if (r.error) return <div className="msg warn">{r.error.message}</div>;
  if (!d) return <div className="empty">Carregando…</div>;
  const show = (v: string) => v === "" ? <i className="sub">(vazio)</i> : <span className="mono">{v.length > 40 ? `${v.slice(0, 40)}… (${v.length} caracteres)` : v}</span>;
  return <div className="stack">
    <div className="sub" style={{ margin: 0 }}>Quando o plano não traz valores (<span className="mono">preencher "Campo"</span>, <span className="mono">com ""</span> ou{" "}
      <span className="mono">{"{{massa}}"}</span>), o Provixa.IA gera a massa pelo que cada caso testa: valores válidos e coerentes entre si nos casos positivos
      e um valor inválido do campo citado nos negativos. Documentos têm dígito verificador correto e não pertencem a ninguém de propósito; textos levam a marca [MASSA PROVIXA].
      Valores escritos por você e credenciais do cofre nunca são trocados.</div>
    {d.generated.length > 0 && <Card title={`Gerada nos casos (${d.generated.length})`}>
      <div className="tablewrap"><table><thead><tr><th>Caso</th><th>Campos preenchidos</th></tr></thead><tbody>
        {d.generated.map((g: any) => <tr key={g.case}><td><b>{g.case}</b><div className="sub" style={{ margin: 0 }}>{g.title}</div></td>
          <td>{Object.entries(g.campos || {}).map(([k, val]: any) => <div key={k}><b>{k}:</b> <span className="mono">{String(val)}</span></div>)}</td></tr>)}</tbody></table></div></Card>}
    <Card title={`Campos (${d.fields.length})`}>
      {!d.fields.length && <div className="empty">Nenhum campo preenchido pelos casos desta versão.</div>}
      {d.fields.length > 0 && <div className="tablewrap"><table><thead><tr><th>Campo</th><th>Válidos</th><th>Limites</th><th>Inválidos (motivo)</th></tr></thead><tbody>
        {d.fields.map((f: any) => <tr key={f.field}><td><b>{f.field}</b><div className="inline" style={{ marginTop: 4 }}><Chip>{f.type}</Chip>{f.required && <Chip kind="warn">obrigatório</Chip>}</div>
          {f.rule && <div className="sub" style={{ margin: 0 }}>{f.rule}</div>}</td>
          <td>{f.valid.map((x: string, i: number) => <div key={i}>{show(x)}</div>)}</td>
          <td>{f.boundary.length ? f.boundary.map((x: any, i: number) => <div key={i}>{show(x.value)} <span className="sub">· {x.why}</span></div>) : <span className="sub">—</span>}</td>
          <td>{f.invalid.map((x: any, i: number) => <div key={i}>{show(x.value)} <span className="sub">· {x.why}</span></div>)}</td></tr>)}</tbody></table></div>}
    </Card>
  </div>;
}


/** Novo plano: gerar das fontes, cadastrar em branco (editar caso a caso) ou duplicar um existente. */
function NewPlan({ projectId, folderId, plans, onGenerate, onDone }: { projectId: number; folderId: number | null; plans: any[]; onGenerate: () => void; onDone: () => void }) {
  const { busy, run } = useAction();
  const { panel } = useApp();
  const [mode, setMode] = useState<"gen" | "blank" | "dup">("blank");
  const [name, setName] = useState("");
  const [src, setSrc] = useState<number | "">(plans[0]?.id ?? "");
  const [execMode, setExecMode] = useState("hybrid");
  const exists = plans.some(p => p.name.trim().toLowerCase() === name.trim().toLowerCase());
  const go = async () => {
    const r = mode === "blank" ? await run(() => api.cap("plans.create", { project_id: projectId, name: name.trim(), folder_id: folderId, default_mode: execMode }), "Plano criado")
      : await run(() => api.cap("plans.duplicate", { plan_id: Number(src), new_name: name.trim() }), "Plano duplicado");
    if (r?.plan_id) { onDone(); openPlan(panel, r.plan_id, name.trim()); }
  };
  return <div className="stack">
    <div className="choice-grid" role="radiogroup" aria-label="Como criar">
      {([["gen", "Gerar pelas fontes (IA)", "Estrutura suítes e casos a partir dos documentos, BPMN, protótipos e código enviados."],
         ["blank", "Cadastrar em branco", "Cria o plano vazio para você montar os casos (passos em linguagem natural)."],
         ["dup", "Duplicar um plano", "Copia um plano existente para virar outro (ex.: fumaça a partir da regressão)."]] as const).map(([k, t, d]) =>
        <button key={k} role="radio" aria-checked={mode === k} className={`card pad choice ${mode === k ? "on" : ""}`} onClick={() => setMode(k)}><b>{t}</b><span className="sub" style={{ margin: 0 }}>{d}</span></button>)}
    </div>
    {mode === "gen" ? <button className="btn p" onClick={() => { panel(null); setTimeout(onGenerate, 0); }}><Icon name="spark" />Continuar para gerar com IA</button> : <>
      {mode === "dup" && <label className="f">Plano de origem<select value={src} onChange={e => setSrc(Number(e.target.value))}>{plans.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>}
      <label className="f">Nome do novo plano<input value={name} onChange={e => setName(e.target.value)} placeholder="Ex.: Fumaça diária" autoFocus /></label>
      {exists && <div className="msg warn">Já existe um plano com esse nome neste projeto.</div>}
      {mode === "blank" && <label className="f">Modo padrão de execução<select value={execMode} onChange={e => setExecMode(e.target.value)}>
        <option value="hybrid">Híbrido (script + agente onde precisar)</option><option value="script">Script Python</option><option value="agent">Agente de IA</option></select></label>}
      <button className="btn p" disabled={busy || !name.trim() || exists || (mode === "dup" && !src)} onClick={go}>{mode === "blank" ? "Criar plano" : "Duplicar"}</button></>}
  </div>;
}
