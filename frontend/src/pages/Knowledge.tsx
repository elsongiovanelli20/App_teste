import { useState } from "react";
import { api, downloadProtected, fileUrl, fmtDate, openProtected } from "../api";
import { Markdown } from "../markdown";
import { Card, Chip, FileOrText, Icon, Modal, Page, Status, useAction, useApp, useCap } from "../ui";
import { GeneratePlan } from "./Plans";

const KINDS: [string, string, string][] = [
  ["user_story", "Histórias e critérios de aceite", "Jira, Azure DevOps · cada critério vira caso"], ["bpmn", "Processos BPM", "BPMN 2.0 exportado do motor"],
  ["document", "Documentos", "PDD, SDD, especificações · PDF, DOCX, MD"], ["diagram", "Diagramas", "BPMN, UML, draw.io"],
  ["video", "Vídeos", "gravações de tela e demonstrações"], ["transcript", "Transcrições e conversas", "reuniões, Teams, e-mails"],
  ["screenshot", "Imagens das telas", "prints PNG/JPG · OCR"], ["test_plan_text", "Plano de testes (texto)", "cenários soltos do time"],
];

export function NewProject({ onClose }: { onClose: () => void }) {
  const { reloadProjects, setProjectId } = useApp();
  const { busy, run } = useAction();
  const [f, setF] = useState({ key: "", name: "", app_type: "web", base_url: "", environment: "HML" });
  return <Modal title="Novo projeto" onClose={onClose}>
    <label className="f">Nome do app<input value={f.name} onChange={e => setF({ ...f, name: e.target.value })} /></label>
    <label className="f">Chave (letras maiúsculas, números, -)<input value={f.key} onChange={e => setF({ ...f, key: e.target.value.toUpperCase() })} placeholder="ERP-FIN" /></label>
    <label className="f">Tipo<select value={f.app_type} onChange={e => setF({ ...f, app_type: e.target.value })}>
      <option value="web">Web (navegador)</option><option value="desktop">Desktop Windows</option><option value="api">API</option><option value="mobile">Mobile</option><option value="mixed">Misto</option></select></label>
    <label className="f">URL do ambiente de teste<input value={f.base_url} onChange={e => setF({ ...f, base_url: e.target.value })} placeholder="https://erp-hml.empresa.local" /></label>
    <button className="btn p" disabled={busy || !f.key || !f.name} onClick={async () => {
      const r = await run(() => api.cap("projects.create", f), "Projeto criado com a estrutura de pastas no diretório raiz");
      if (r) { reloadProjects(); setProjectId(r.id); onClose(); }
    }}>Criar projeto</button>
  </Modal>;
}

// Envio de fontes (arrastar arquivos, colar texto por tipo); usado na página e no painel
export function AddSources({ projectId, onAdded }: { projectId: number; onAdded?: () => void }) {
  const { panel, has } = useApp();
  const { busy, run } = useAction();
  const [txt, setTxt] = useState<{ title: string; content: string; kind: string } | null>(null);
  const [kfile, setKfile] = useState<File | null>(null);
  const [drag, setDrag] = useState(false);
  const upload = async (files: FileList | null, kind?: string) => {
    if (!files) return;
    for (const file of Array.from(files)) {
      const fd = new FormData(); fd.append("project_id", String(projectId)); fd.append("file", file); if (kind) fd.append("kind", kind);
      await run(() => api.upload("/api/sources/upload", fd), `${file.name} enviado`);
    }
    onAdded?.();
  };
  return <div className="stack">
    <label className={`dropzone ${drag ? "over" : ""}`} onDragOver={e => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
      onDrop={e => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files); }}>
      <Icon name="upload" size={26} />
      <b style={{ fontSize: 15 }}>{busy ? "Enviando…" : "Arraste arquivos ou clique para selecionar"}</b>
      <span className="sub" style={{ margin: 0 }}>A IA identifica o tipo e extrai requisitos, regras, critérios de aceite e telas.</span>
      <input type="file" multiple className="sr" onChange={e => upload(e.target.files)} /></label>
    <div className="kinds">
      {KINDS.map(([k, t, d]) => <button key={k} className="kind" onClick={() => setTxt({ title: t, content: "", kind: k })}><b>{t}</b><span>{d}</span></button>)}
    </div>
    <div className="inline">
      {has("code_analysis") && <button className="btn" onClick={() => panel({ title: "Repositório Git", sub: "Conexão somente leitura e análise do código-fonte", width: "xl", href: "#/git", body: <GitContent /> })}>
        <Icon name="git" />Conectar repositório Git</button>}
      {has("bpm") && <button className="btn" onClick={() => panel({ title: "Importar processo BPMN", width: "xl", href: "#/bpm", body: <BpmContent /> })}><Icon name="flow" />Importar BPMN</button>}
    </div>
    {txt && <Modal title={`Adicionar: ${KINDS.find(k => k[0] === txt.kind)?.[1] ?? txt.title}`} onClose={() => { setTxt(null); setKfile(null); }}>
      <p className="sub" style={{ margin: 0 }}>{KINDS.find(k => k[0] === txt.kind)?.[2]}. Para planos e histórias, use códigos como AC-1, RN-22, REQ-030 e passos como “preencher "Campo" com "valor"”.</p>
      <label className="f">Título da fonte<input value={txt.title} onChange={e => setTxt({ ...txt, title: e.target.value })} /></label>
      <FileOrText file={kfile} onFile={setKfile} text={txt.content} onText={t => setTxt({ ...txt, content: t })}
        accept={txt.kind === "bpmn" ? ".bpmn,.xml" : txt.kind === "video" ? "video/*" : txt.kind === "screenshot" ? "image/*" : undefined}
        allowText={!["video", "screenshot"].includes(txt.kind)} hint="PDF, DOCX, XLSX, MD, TXT, imagens, vídeos, BPMN…" mono={txt.kind === "bpmn"} />
      <div className="inline"><button className="btn p" disabled={busy || (!kfile && !txt.content.trim())} onClick={async () => {
        if (kfile) { const dt = new DataTransfer(); dt.items.add(kfile); await upload(dt.files, txt.kind); }
        else { await run(() => api.cap("sources.add_text", { project_id: projectId, title: txt.title, content: txt.content, kind: txt.kind }), "Fonte enviada"); onAdded?.(); }
        setTxt(null); setKfile(null);
      }}><Icon name="upload" />{busy ? "Enviando…" : "Adicionar fonte"}</button>
        <button className="btn ghost" onClick={() => { setTxt(null); setKfile(null); }}>Cancelar</button></div>
    </Modal>}
  </div>;
}

export function Sources() {
  const { projectId, projects, panel } = useApp();
  const [newProj, setNewProj] = useState(false);
  const src = useCap<any[]>(projectId ? "sources.list" : null, { project_id: projectId }, { poll: 3000, deps: [projectId] });
  const ks = useCap(projectId ? "knowledge.summary" : null, { project_id: projectId }, { poll: 6000, deps: [projectId] });
  return <Page kicker="Preparar" title="Fontes de conhecimento" sub="Tudo o que a IA lê para entender o app: documentos, histórias, prints, vídeos, código e processos."
    actions={<><button className="btn" onClick={() => setNewProj(true)}><Icon name="plus" />Novo projeto</button>
    <button className="btn p" disabled={!projectId} onClick={() => panel({ title: "Gerar plano de testes com IA", width: "md", body: <GeneratePlan projectId={projectId!} /> })}><Icon name="spark" />Gerar plano de testes</button></>}>
    {newProj && <NewProject onClose={() => setNewProj(false)} />}
    {!projects.length ? <div className="msg info">Crie o primeiro projeto para começar.</div> : <>
      <div className="row">
        <div className="stack" style={{ flex: "2 1 560px" }}>
          <Card title="Adicionar fontes"><AddSources projectId={projectId!} onAdded={() => src.reload()} /></Card>
          <Card title={`Fontes do projeto (${src.data?.length ?? 0})`}>
            <div className="scroll"><table><thead><tr><th>Tipo</th><th>Título</th><th>Extraído</th><th>IA</th><th>Status</th><th>Enviado</th></tr></thead><tbody>
              {(src.data ?? []).map(s => <tr key={s.id}><td><Chip kind="info">{s.kind}</Chip></td><td>{s.title}{s.error && <div className="sub" style={{ color: "var(--bad)" }}>{s.error}</div>}</td>
                <td className="sub">{s.summary?.requirements != null ? `${s.summary.requirements} req · ${s.summary.rules} regras · ${s.summary.acceptance_criteria} critérios` : "—"}</td>
                <td>{s.ai_provider ?? "—"}</td><td><Status s={s.status} label={s.status === "processing" ? `${s.progress}%` : undefined} /></td><td>{fmtDate(s.created_at)}</td></tr>)}
              {!src.data?.length && <tr><td colSpan={6} className="empty">Nenhuma fonte ainda.</td></tr>}</tbody></table></div>
          </Card>
        </div>
        <aside className="stack" style={{ flex: "1 1 320px" }}>
          <DocsCard projectId={projectId!} />
          <Card title="O que a IA entendeu" className="ai">
            <div className="inline">{Object.entries(ks.data?.counts ?? {}).map(([k, v]) => <Chip key={k} kind="info">{String(v)} {k === "requirement" ? "requisitos" : k === "business_rule" ? "regras" : "critérios"}</Chip>)}</div>
            <div className="stack" style={{ marginTop: 10, maxHeight: 260, overflow: "auto" }}>
              {(ks.data?.requirements ?? []).map((r: any) => <div key={r.id} style={{ fontSize: 13 }}><b className="mono">{r.code}</b> {r.text}</div>)}</div>
          </Card>
          <Clarify projectId={projectId!} />
          <EnvCard projectId={projectId!} />
        </aside>
      </div>
    </>}
  </Page>;
}

export function GitPage() {
  const { has } = useApp();
  if (!has("code_analysis")) return <Page title="Análise do código-fonte"><div className="msg warn">Módulo “Análise de código-fonte” não liberado na licença.</div></Page>;
  return <Page kicker="Preparar" title="Código-fonte (Git)" sub="A IA lê o repositório (somente leitura) para descobrir telas, componentes, regras e o impacto de cada commit.">
    <GitContent />
  </Page>;
}

export function GitContent() {
  const { projectId } = useApp();
  const { busy, run } = useAction();
  const an = useCap(projectId ? "git.analysis" : null, { project_id: projectId }, { poll: 8000, deps: [projectId] });
  const [f, setF] = useState({ url: "", branch: "", auth_ref: "" });
  const [test, setTest] = useState<any>(null);
  const [testing, setTesting] = useState(false);
  const d = an.data;
  const doTest = async () => {
    setTesting(true); setTest(null);
    try { const r = await api.cap("git.test", { url: f.url, auth_ref: f.auth_ref || null }); setTest(r); if (r.ok && !f.branch) setF(x => ({ ...x, branch: "" })); }
    catch (e: any) { setTest({ ok: false, error: e.message }); } finally { setTesting(false); }
  };
  if (!projectId) return <div className="msg info">Escolha um projeto.</div>;
  return <div className="stack">
    <div className="row">
      <Card title="Conexão com o repositório" style={{ flex: "1 1 340px" }}>
        <div className="stack">
          <label className="f">URL do Git (GitLab, GitHub, Azure DevOps, Bitbucket ou caminho local)<input className="mono" value={f.url} onChange={e => setF({ ...f, url: e.target.value })} placeholder={d?.repo?.url ?? "https://git.empresa.local/app.git"} /></label>
          <label className="f">Token (referência no cofre, só para repositório privado)<input className="mono" value={f.auth_ref} onChange={e => setF({ ...f, auth_ref: e.target.value })} placeholder="cofre://git/token" /></label>
          <button className="btn" disabled={testing || !f.url} onClick={doTest}>{testing ? "Testando…" : "Testar conexão"}</button>
          {test && (test.ok ? <div className="msg ok">Conectou. Branch padrão: <b>{test.default_branch ?? "—"}</b> · {test.branches.length} branch(es).</div>
            : <div className="msg bad" style={{ whiteSpace: "pre-wrap" }}>{test.error}</div>)}
          <label className="f">Branch (vazio = padrão do repositório)
            {test?.ok && test.branches.length ? <select value={f.branch} onChange={e => setF({ ...f, branch: e.target.value })}>
              <option value="">Padrão ({test.default_branch})</option>{test.branches.map((b: string) => <option key={b} value={b}>{b}</option>)}</select>
              : <input value={f.branch} onChange={e => setF({ ...f, branch: e.target.value })} placeholder="main, develop… (vazio = padrão)" />}</label>
          <button className="btn p" disabled={busy || !f.url} onClick={async () => { await run(() => api.cap("git.connect", { project_id: projectId, url: f.url, branch: f.branch, auth_ref: f.auth_ref || null }), "Repositório conectado; clonagem e análise na fila"); an.reload(); }}>{d?.repo ? "Salvar e reanalisar" : "Conectar e analisar"}</button>
          {d?.repo?.stack?.error && <div className="msg bad" style={{ whiteSpace: "pre-wrap" }}><b>A última clonagem falhou:</b> {d.repo.stack.error}</div>}
          {d?.repo && <div className="sub">{d.repo.url} · branch {d.repo.stack?.branch ?? (d.repo.branch || "padrão")} · último sync {d.repo.last_synced_at ? fmtDate(d.repo.last_synced_at) : "ainda não"} · commit <span className="mono">{d.repo.last_commit?.slice(0, 7) ?? "—"}</span></div>}
          <div className="sub">Além do código, a documentação do repositório (README, docs/*.md, .feature, BPMN, OpenAPI) entra como fonte para a IA.</div>
          <div className="sub">Webhook para disparar testes a cada push/PR: <span className="mono">POST /api/hooks/git/&lt;CHAVE-DO-PROJETO&gt;</span></div>
        </div>
      </Card>
      <Card title="O que a IA encontrou" style={{ flex: "2 1 520px" }}>
        {!d?.repo ? <span className="sub">Nenhum repositório conectado.</span> : <>
          <div className="inline">{(d.repo.stack?.languages ?? []).map((l: string) => <Chip key={l}>{l}</Chip>)}<Chip kind="info">{d.repo.stack?.files ?? 0} arquivos</Chip><Chip kind="info">{d.repo.stack?.test_ids ?? 0} data-testid</Chip></div>
          <div className="grid g4" style={{ margin: "12px 0" }}>{["route", "component", "endpoint", "validation"].map(k => <div key={k} className="card kpi"><div className="lbl">{{ route: "Rotas", component: "Componentes", endpoint: "Endpoints", validation: "Validações" }[k]}</div><div className="v">{d.counts?.[k] ?? 0}</div></div>)}</div>
          <div className="scroll"><table><thead><tr><th>Rota</th><th>Arquivo</th></tr></thead><tbody>{(d.routes ?? []).slice(0, 15).map((r: any, i: number) => <tr key={i}><td className="mono">{r.name}</td><td className="mono">{r.file_path}:{r.line}</td></tr>)}</tbody></table></div>
        </>}
      </Card>
    </div>
    {d?.commits?.length > 0 && <Card title="Commits recentes"><div className="scroll"><table><thead><tr><th>Commit</th><th>Autor</th><th>Mensagem</th><th>Arquivos</th></tr></thead><tbody>
      {d.commits.map((c: any) => <tr key={c.sha}><td className="mono">{c.sha.slice(0, 7)}</td><td>{c.author}</td><td>{c.message}</td><td className="mono">{c.files.slice(0, 3).join(", ")}{c.files.length > 3 ? ` +${c.files.length - 3}` : ""}</td></tr>)}</tbody></table></div></Card>}
  </div>;
}

export function MappingPage() {
  const { projectId, has } = useApp();
  const { busy, run } = useAction();
  const screens = useCap<any[]>(projectId ? "mapping.screens" : null, { project_id: projectId }, { poll: 5000, deps: [projectId] });
  const [sel, setSel] = useState<number | null>(null);
  const objs = useCap<any[]>(sel ? "mapping.objects" : null, { screen_id: sel }, { deps: [sel] });
  const runs = useCap<any[]>(projectId ? "mapping.runs" : null, { project_id: projectId }, { poll: 5000, deps: [projectId] });
  const modes = ["live", ...(has("visual_ocr") ? ["image"] : []), ...(has("code_analysis") ? ["code"] : [])];
  return <Page kicker="Projeto" title="Mapeamento do aplicativo" sub="Fontes cruzadas em um único repositório de objetos: navegação no app web, exploração do app desktop (UI Automation), imagens das telas (OCR) e código-fonte. Para cada elemento: id, CSS, XPath, texto, recorte de imagem, ordem de Tab e posição."
    actions={<><button className="btn p" disabled={busy || !projectId} onClick={async () => { await run(() => api.cap("mapping.start", { project_id: projectId, modes }), "Mapeamento iniciado"); screens.reload(); runs.reload(); }}>Mapear agora</button></>}>
    {runs.data?.[0] && <div className="msg info">Último mapeamento: <Status s={runs.data[0].status} /> · modos {runs.data[0].modes.join(", ")} · {JSON.stringify(runs.data[0].stats)}</div>}
    <div className="row">
      <Card title={`Telas descobertas (${screens.data?.length ?? 0})`} style={{ flex: "1 1 300px" }}>
        <div className="tree">{(screens.data ?? []).map(s => <div key={s.id} className={sel === s.id ? "on" : ""} onClick={() => setSel(s.id)} role="button" tabIndex={0}
          onKeyDown={e => e.key === "Enter" && setSel(s.id)}><span>{s.name}<br /><span className="mono sub">{s.route}</span></span>
          <span className="inline">{s.origins.map((o: string) => <Chip key={o} kind="info">{o}</Chip>)} {s.objects}</span></div>)}
          {!screens.data?.length && <span className="sub">Nenhuma tela mapeada ainda.</span>}</div>
      </Card>
      <Card title="Objetos e estratégias de localização" style={{ flex: "2 1 520px" }}>
        {!sel ? <span className="sub">Selecione uma tela.</span> : <div className="scroll"><table><thead><tr><th>Nome lógico</th><th>Tipo</th><th>Rótulo</th><th>Estabilidade</th><th>Tab / posição</th><th>Localização (ordem de uso)</th></tr></thead><tbody>
          {(objs.data ?? []).map(o => <tr key={o.id}><td className="mono">{o.logical_name}</td><td>{o.kind}</td><td>{o.label}</td>
            <td><Chip kind={o.stability === "high" ? "ok" : o.stability === "medium" ? "warn" : "rg"}>{o.stability === "high" ? "alta" : o.stability === "medium" ? "média" : "baixa"}</Chip></td>
            <td className="mono" style={{ fontSize: 12 }}>{o.tab_index ? `Tab ${o.tab_index}` : "—"}{o.bbox ? ` · (${o.bbox.x}, ${o.bbox.y}) ${o.bbox.w}×${o.bbox.h}` : ""}
              {o.anchor_path && <div><button className="btn sm" onClick={() => openProtected(fileUrl(o.anchor_path))}>ver recorte</button></div>}</td>
            <td className="mono" style={{ fontSize: 12, whiteSpace: "pre-wrap" }}>{o.locators.map((l: any) => `${l.priority}. ${l.strategy} ${JSON.stringify(l.value)}`).join("\n")}</td></tr>)}</tbody></table></div>}
      </Card>
    </div>
  </Page>;
}

export function BpmPage() {
  const { has } = useApp();
  if (!has("bpm")) return <Page title="Testes de processo"><div className="msg warn">Módulo “Testes de processo BPM” não liberado na licença.</div></Page>;
  return <Page kicker="Preparar" title="Processos (BPM)" sub="Importe o BPMN 2.0 (Camunda, Bizagi, Pega, Bonita, jBPM, Flowable…) para calcular os caminhos e planejar a cobertura.">
    <BpmContent />
  </Page>;
}

export function BpmContent() {
  const { projectId } = useApp();
  const { busy, run } = useAction();
  const [xml, setXml] = useState("");
  const [bfile, setBfile] = useState<File | null>(null);
  const setBpmFile = async (f: File | null) => { setBfile(f); setXml(f ? await f.text() : ""); };
  // prévia antes de importar: o arquivo é BPMN válido? quantas tarefas, gateways e raias?
  const pv = (() => {
    if (!xml.trim()) return null;
    try {
      const d = new DOMParser().parseFromString(xml, "application/xml");
      if (d.getElementsByTagName("parsererror").length) return { error: "O conteúdo não é um XML válido." };
      const n = (t: string) => d.getElementsByTagNameNS("*", t).length;
      const procs = Array.from(d.getElementsByTagNameNS("*", "process")).map(p => p.getAttribute("name") || p.getAttribute("id"));
      if (!procs.length) return { error: "Não encontrei <process> no arquivo: é um BPMN 2.0?" };
      return { procs, tasks: n("task") + n("userTask") + n("serviceTask") + n("scriptTask") + n("manualTask") + n("businessRuleTask") + n("sendTask") + n("receiveTask") + n("callActivity"),
        gateways: n("exclusiveGateway") + n("parallelGateway") + n("inclusiveGateway") + n("eventBasedGateway"), lanes: n("lane"), events: n("startEvent") + n("endEvent") + n("intermediateCatchEvent") + n("boundaryEvent") };
    } catch { return { error: "Não foi possível ler o arquivo." }; }
  })();
  const [paths, setPaths] = useState<any>(null);
  return <div className="stack">
    <div className="row">
      <Card title="Importar BPMN" style={{ flex: "1 1 360px" }}>
        <div className="stack">
          <FileOrText file={bfile} onFile={setBpmFile} text={bfile ? "" : xml} onText={setXml} accept=".bpmn,.xml" mono rows={8}
            hint="BPMN 2.0 (.bpmn ou .xml) exportado do Camunda, Bizagi, Pega, Bonita, jBPM, Flowable…" textLabel="XML do processo" textPlaceholder='<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL">…' />
          {pv && ("error" in pv ? <div className="msg bad">{pv.error}</div>
            : <div className="msg ok"><b>{pv.procs.join(", ")}</b> · {pv.tasks} tarefas · {pv.gateways} gateways · {pv.events} eventos{pv.lanes ? ` · ${pv.lanes} raias` : ""}</div>)}
          <button className="btn p" disabled={busy || !xml || !!(pv && "error" in pv)} onClick={async () => {
            const r = await run(() => api.cap("bpm.import_bpmn", { project_id: projectId, bpmn_xml: xml }), "Processo importado");
            if (r) setPaths({ ...(await api.cap("bpm.paths", { process_id: r.process_id })), meta: r });
          }}>Importar e calcular caminhos</button>
        </div>
      </Card>
      <Card title={paths ? `Caminhos · ${paths.meta.process_key} v${paths.meta.version}` : "Caminhos do processo"} style={{ flex: "2 1 520px" }}>
        {!paths ? <span className="sub">Importe um processo para ver os caminhos.</span> : <div className="scroll"><table><thead><tr><th>Caminho</th><th>Elementos</th></tr></thead><tbody>
          {paths.paths.map((p: any) => <tr key={p.code}><td><b>{p.code}</b></td><td>{p.names.join(" → ")}</td></tr>)}</tbody></table>
          <p className="sub">Cada caminho vira um caso no plano (cobertura de gateways). Timers são testados com tempo simulado; tarefas humanas, por agentes com usuários de teste de cada papel.</p></div>}
      </Card>
    </div>
  </div>;
}


const STRAT: Record<string, string> = { code: "Ler o código-fonte", live_web: "Navegar no app web", live_desktop: "Explorar o app desktop (UIA)", image: "Imagens das telas (OCR)" };

export function Clarify({ projectId, compact = false }: { projectId: number; compact?: boolean }) {
  const { busy, run } = useAction();
  const [res, setRes] = useState<any>(null);
  const gaps = useCap<any[]>(projectId ? "gaps.list" : null, { project_id: projectId }, { poll: 6000, deps: [projectId, res] });
  const [ans, setAns] = useState<Record<number, string>>({});
  const assess = async () => setRes(await run(() => api.cap("knowledge.assess", { project_id: projectId })));
  const open = gaps.data ?? [];
  const strat = res?.strategy;
  return <Card title="A IA precisa de mais informação?" className="ai" actions={<button className="btn sm p" disabled={busy} onClick={assess}>{busy ? "Analisando…" : "Analisar o que falta"}</button>}>
    <div className="stack">
      {res && <div className={`msg ${res.ready ? "ok" : "warn"}`}>{res.ready ? "Tudo claro para montar o plano." : `${res.blocking} pergunta(s) bloqueante(s) antes de montar o plano.`}
        {" "}{res.stats.sources} fontes · {res.stats.requirements} requisitos · {res.stats.draft_cases} casos identificados</div>}
      {strat && <div style={{ fontSize: 13 }}><div className="lbl" style={{ marginBottom: 4 }}>Estratégia de automação</div>
        <div className="inline">{strat.modes.map((m: string) => <Chip key={m} kind={m === strat.primary ? "info" : "nt"}>{STRAT[m] ?? m}{m === strat.primary ? " (principal)" : ""}</Chip>)}
          {!strat.modes.length && <Chip kind="warn">informe URL, executável, Git ou prints</Chip>}</div>
        {!compact && <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>{strat.why.map((w: string) => <li key={w}>{w}</li>)}</ul>}
        {!compact && <div className="sub">Ordem de localização: {strat.locator_order.join(" → ")}</div>}</div>}
      {open.map(g => <div key={g.id} className="stack" style={{ gap: 6, paddingTop: 8, borderTop: "1px solid var(--line)" }}>
        <div className="inline">{g.blocking ? <Chip kind="bad">bloqueante</Chip> : <Chip>opcional</Chip>}<Chip kind="info">{g.kind}</Chip></div>
        <span style={{ fontSize: 13 }}>{g.question}</span>
        <div className="inline"><input value={ans[g.id] ?? ""} onChange={e => setAns({ ...ans, [g.id]: e.target.value })} style={{ flex: 1, width: "auto" }} aria-label="Resposta"
          type={g.kind === "credentials" ? "password" : "text"} />
          <button className="btn sm p" disabled={!ans[g.id]} onClick={async () => { const r = await run(() => api.cap("gaps.respond", { gap_id: g.id, answer: ans[g.id] }), "Resposta aplicada"); if (r) setRes(r); }}>Responder</button>
          <button className="btn sm" onClick={async () => { const r = await run(() => api.cap("gaps.respond", { gap_id: g.id, dismiss: true }), "Dispensada"); if (r) setRes(r); }}>Não se aplica</button></div></div>)}
      {!open.length && <span className="sub">Nenhuma pergunta aberta{res ? "" : " — clique em “Analisar o que falta”"}.</span>}
    </div>
  </Card>;
}

export function EnvCard({ projectId }: { projectId: number }) {
  const { busy, run } = useAction();
  const p = useCap(projectId ? "projects.get" : null, { project_id: projectId }, { deps: [projectId] });
  const env = p.data?.environments?.[0] ?? (p.data ? { name: "HML", kind: "hml", write_lock: true, has_credential: false, isNew: true } : undefined);
  const [f, setF] = useState<any>(null);
  const v = f ?? { base_url: env?.base_url ?? "", executable: env?.executable ?? "", bypass_header: env?.bypass?.header ?? "", bypass_secret_ref: env?.bypass?.secret_ref ?? "" };
  if (!env) return null;
  return <Card title={`Ambiente de teste · ${env.name}`} actions={env.isNew ? <Chip kind="warn">ainda não configurado</Chip> : undefined}>
    <div className="stack">
      <label className="f">URL (app web)<input className="mono" value={v.base_url} onChange={e => setF({ ...v, base_url: e.target.value })} /></label>
      <label className="f">Executável (app desktop)<input className="mono" value={v.executable} onChange={e => setF({ ...v, executable: e.target.value })} placeholder={"C:\\Program Files\\App\\app.exe"} /></label>
      <div className="sub" style={{ margin: 0 }}>Credencial de teste: {env.has_credential ? "guardada no cofre" : "não informada"}</div>
      <details><summary style={{ cursor: "pointer", fontSize: 13, fontWeight: 600 }}>CAPTCHA no ambiente de teste</summary>
        <p className="sub">Prefira as chaves de teste do provedor (reCAPTCHA, hCaptcha, Turnstile) em HML — o runner reconhece e segue. Ou configure um header que o backend do seu app aceite só neste ambiente. Sem isso, o teste pausa e pede que uma pessoa resolva o desafio na tela.</p>
        <label className="f">Header de liberação<input className="mono" value={v.bypass_header} onChange={e => setF({ ...v, bypass_header: e.target.value })} placeholder="X-Test-Bypass" /></label>
        <label className="f">Valor (referência no cofre)<input className="mono" value={v.bypass_secret_ref} onChange={e => setF({ ...v, bypass_secret_ref: e.target.value })} placeholder="cofre://hml/bypass" /></label></details>
      <button className="btn" disabled={busy || !f} onClick={async () => { await run(() => api.cap("environments.upsert", { project_id: projectId, name: env.name, kind: env.kind,
        base_url: v.base_url || null, executable: v.executable || null, write_lock: env.write_lock, bypass_header: v.bypass_header || null, bypass_secret_ref: v.bypass_secret_ref || null }), "Ambiente salvo"); setF(null); p.reload(); }}>Salvar ambiente</button>
    </div>
  </Card>;
}

// Edição do projeto: dados, limites de concorrência, ambiente e arquivamento
export function EditProject({ projectId }: { projectId: number }) {
  const { reloadProjects, panel } = useApp();
  const { busy, run } = useAction();
  const p = useCap(projectId ? "projects.get" : null, { project_id: projectId }, { deps: [projectId] });
  const [f, setF] = useState<any>(null);
  if (!p.data) return <div className="skel" style={{ height: 120 }} />;
  const v = f ?? { name: p.data.name, description: p.data.description ?? "", max_machines: p.data.max_machines, max_agents: p.data.max_agents };
  return <div className="stack">
    <Card title="Dados do projeto">
      <div className="stack">
        <div className="grid g2"><label className="f">Nome<input value={v.name} onChange={e => setF({ ...v, name: e.target.value })} /></label>
          <label className="f">Chave<input value={p.data.key} disabled className="mono" /></label></div>
        <label className="f">Descrição<textarea rows={3} value={v.description} onChange={e => setF({ ...v, description: e.target.value })} /></label>
        <div className="grid g2"><label className="f">Máquinas em paralelo<input type="number" min={1} max={50} value={v.max_machines} onChange={e => setF({ ...v, max_machines: Number(e.target.value) })} /></label>
          <label className="f">Agentes em paralelo<input type="number" min={0} max={20} value={v.max_agents} onChange={e => setF({ ...v, max_agents: Number(e.target.value) })} /></label></div>
        <div className="inline"><button className="btn p" disabled={busy || !f} onClick={async () => {
          const r = await run(() => api.cap("projects.update", { project_id: projectId, ...v }), "Projeto salvo"); if (r) { setF(null); p.reload(); reloadProjects(); }
        }}>Salvar</button>
          <button className="btn danger" disabled={busy} onClick={async () => {
            if (!confirm(`Arquivar o projeto “${p.data.name}”? Planos, execuções e evidências são mantidos.`)) return;
            const r = await run(() => api.cap("projects.update", { project_id: projectId, archived: true }), "Projeto arquivado"); if (r) { reloadProjects(); panel(null); }
          }}>Arquivar</button></div>
      </div>
    </Card>
    <EnvCard projectId={projectId} />
  </div>;
}


/** PDD (negócio) e SDD (técnico): gerados pelas fontes quando o projeto não os tem; prévia com diagramas e download. */
export function DocsCard({ projectId }: { projectId: number }) {
  const { panel, toast, can } = useApp();
  const { busy, run } = useAction();
  const docs = useCap<any[]>("docs.list", { project_id: projectId }, { poll: 6000, deps: [projectId] });
  const latest = (k: string) => (docs.data ?? []).find(d => d.kind === k);
  const open = (d: any) => panel({ title: d.title, width: "xl", body: <DocPreview id={d.id} /> });
  const gen = async (kinds: string[]) => { await run(() => api.cap("docs.generate", { project_id: projectId, kinds }), "Gerando em segundo plano — aparece aqui quando terminar"); docs.reload(); };
  return <Card title="PDD e SDD" actions={can("sources.write") ? <button className="btn sm" disabled={busy} onClick={() => gen(["pdd", "sdd"])}><Icon name="spark" size={14} />Gerar / atualizar</button> : undefined}>
    <p className="sub" style={{ marginTop: 0 }}>Se as fontes não trazem PDD (processo/negócio) e SDD (solução/técnico), o Provixa.IA gera os dois a partir de documentos, requisitos, telas, código e BPMN. Eles viram o parâmetro de regressão.</p>
    <div className="stack">{(["pdd", "sdd"] as const).map(k => { const d = latest(k); return <div key={k} className="card pad stack" style={{ gap: 6 }}>
      <div className="inline"><b>{k === "pdd" ? "PDD · processo e regras" : "SDD · solução técnica"}</b>{d && <Chip kind={d.generated ? "info" : "ok"}>{d.generated ? `gerado · ${d.ai_provider === "heuristic" ? "sem IA" : d.ai_provider}` : "enviado"}</Chip>}</div>
      {d ? <><span className="sub" style={{ margin: 0 }}>{d.title} · {fmtDate(d.created_at)}</span>
        <div className="inline"><button className="btn sm p" onClick={() => open(d)}><Icon name="eye" size={14} />Visualizar</button>
          {d.generated && <><button className="btn sm" onClick={() => downloadProtected(`/api/docs/${d.id}.docx`).catch(e => toast(e.message, true))}><Icon name="download" size={14} />Word</button>
            <button className="btn sm" onClick={() => downloadProtected(`/api/docs/${d.id}.md`).catch(e => toast(e.message, true))}><Icon name="download" size={14} />Markdown</button></>}</div></>
        : <span className="sub" style={{ margin: 0 }}>Ainda não existe. {can("sources.write") && <button className="btn sm" disabled={busy} onClick={() => gen([k])}>Gerar agora</button>}</span>}
    </div>; })}</div>
    {(docs.data ?? []).length > 2 && <details style={{ marginTop: 8 }}><summary className="sub" style={{ cursor: "pointer" }}>Versões anteriores ({(docs.data ?? []).length - 2})</summary>
      <div className="stack" style={{ marginTop: 6 }}>{(docs.data ?? []).filter(d => d !== latest(d.kind)).map(d => <button key={d.id} className="btn sm ghost" style={{ justifyContent: "flex-start" }} onClick={() => open(d)}>{d.title}</button>)}</div></details>}
  </Card>;
}

function DocPreview({ id }: { id: number }) {
  const { toast } = useApp();
  const r = useCap<any>("docs.read", { source_id: id }, { deps: [id] });
  if (r.error) return <div className="msg bad">{r.error.message}</div>;
  if (!r.data) return <div className="skel" style={{ height: 300 }} />;
  if (!r.data.markdown) return <div className="msg info">Documento enviado pelo time (não gerado): abra pela lista de fontes.</div>;
  return <div className="stack">
    <div className="inline"><button className="btn sm" onClick={() => downloadProtected(`/api/docs/${id}.docx`).catch(e => toast(e.message, true))}><Icon name="download" size={14} />Baixar Word (.docx)</button>
      <button className="btn sm" onClick={() => downloadProtected(`/api/docs/${id}.md`).catch(e => toast(e.message, true))}><Icon name="download" size={14} />Baixar Markdown</button>
      <button className="btn sm ghost" onClick={() => window.print()}>Imprimir / PDF</button></div>
    <article className="card pad doc-preview"><Markdown text={r.data.markdown} /></article>
  </div>;
}
