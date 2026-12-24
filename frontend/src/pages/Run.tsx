// Execução (rodada de testes): casos ao vivo, evidência de cada caso passo a passo, o teste foi efetivo?, sugestões
// de correção, todos os arquivos (visualizador interno + zip da rodada), conformidade de segurança e massa para
// validação humana.
import { useMemo, useState } from "react";
import { api, downloadProtected, fmtBytes, fmtDate, fmtDur, openProtected } from "../api";
import { Meter } from "../charts";
import { Card, Chip, ErrorBox, Icon, Kpi, Loading, Modal, Page, Status, Tabs, useAction, useApp, useCap } from "../ui";
import { Shot, useViewer, ViewFile, viewOf } from "../viewer";

const SEV: Record<string, [string, string]> = { critical: ["bad", "crítica"], high: ["bad", "alta"], medium: ["warn", "média"], low: ["nt", "baixa"], info: ["nt", "info"] };
export const Sev = ({ s }: { s: string }) => <Chip kind={(SEV[s] ?? ["nt"])[0]}>{(SEV[s] ?? ["", s])[1]}</Chip>;
const MODE = (m?: string) => m === "human" ? "usuário real (digitação)" : m === "os" ? "mouse e teclado reais (Windows)" : "preenchimento direto";

function QualityChips({ q }: { q: any }) {
  if (!q) return null;
  const out: [string, string, string][] = [];
  if (q.console_errors) out.push(["bad", `${q.console_errors} JS`, "Erros de JavaScript no console"]);
  if (q.api?.errors_5xx) out.push(["bad", `${q.api.errors_5xx} 5xx`, "Respostas 5xx da API"]);
  const sh = (q.security?.high ?? 0) + (q.security?.critical ?? 0);
  if (sh) out.push(["bad", `${sh} seg.`, "Achados de segurança altos/críticos"]);
  if (q.ux?.layout) out.push(["warn", `${q.ux.layout} layout`, "Ocorrências de layout quebrado"]);
  const a = (q.a11y?.critical ?? 0) + (q.a11y?.serious ?? 0);
  if (a) out.push(["warn", `${a} a11y`, "Violações de acessibilidade graves"]);
  return <span className="inline" style={{ gap: 4 }}>{out.map(([k, t, h]) => <span key={t} className={`chip ${k}`} title={h}>{t}</span>)}</span>;
}

export function ExecutionView({ id }: { id: number }) {
  const { panel } = useApp();
  const e = useCap<any>("executions.get", { execution_id: id }, { poll: 4000 });
  const [tab, setTab] = useState("casos");
  const x = e.data;
  if (e.error) return <ErrorBox e={e.error} />;
  if (!x) return <Loading />;
  const running = ["queued", "running"].includes(x.status);
  const s = x.summary ?? {};
  const done = x.cases.filter((c: any) => !["queued", "running"].includes(c.status)).length;
  const isUat = (x.plan ?? "").startsWith("Massa para validação");
  return <Page kicker={`${x.project_key} · ${x.plan ?? "—"} ${x.version ?? ""}`} title={`Execução ${x.code}`}
    sub={<span className="inline" style={{ gap: 8 }}><Status s={x.status} />{x.build_label && <Chip>build {x.build_label}</Chip>}<Chip kind="info">{MODE(x.input_mode)}</Chip>
      <span>{fmtDate(x.started_at ?? x.queued_at)}</span>{running && <span>{done}/{x.cases.length} casos concluídos</span>}</span>}
    actions={<>
      <button className="btn" onClick={() => openProtected(`/api/reports/consolidated/${x.id}.html`)}><Icon name="file" size={15} />Relatório consolidado</button>
      <ZipButton id={x.id} code={x.code} />
      {!isUat && !running && <button className="btn p" onClick={() => panel({ title: "Massa para validação humana", width: "lg", body: <UatPanel id={x.id} /> })}><Icon name="wand" size={15} />Gerar massa para validação</button>}
      {running && <AbortButton id={x.id} />}
    </>}>
    {running && <div className="progress" role="progressbar" aria-valuenow={done} aria-valuemax={x.cases.length} aria-label="Progresso da execução"><i style={{ width: `${(done / Math.max(1, x.cases.length)) * 100}%` }} /></div>}
    <div className="kpis">
      <Kpi label="Casos" value={s.total ?? x.cases.length} />
      <Kpi label="Passaram" value={s.passed ?? 0} tone="var(--ok)" />
      <Kpi label="Falharam" value={(s.failed ?? 0)} tone={(s.failed ?? 0) ? "var(--bad)" : undefined} />
      <Kpi label="Regressões" value={s.regression ?? 0} tone={(s.regression ?? 0) ? "var(--bad)" : undefined} />
      <Kpi label="Efetividade do teste" value={s.effectiveness ? `${s.effectiveness.score}/100` : running ? "…" : "—"} detail={s.effectiveness ? `${s.effectiveness.verdict} · ${s.effectiveness.release}` : undefined} />
    </div>
    <Tabs value={tab} onChange={setTab} tabs={[["casos", running ? "Casos (ao vivo)" : "Casos", "list"], ["efetivo", "O teste foi efetivo?", "target"],
      ["achados", "Achados e correções", "alert"], ["arquivos", "Arquivos", "layers"], ["conformidade", "Segurança e conformidade", "shield"],
      ...(x.pair_id || x.input_mode === "human" ? [["modos", "Direto × usuário real", "swap"] as [string, string, any]] : []),
      ...(isUat ? [["roteiro", "Roteiro de validação", "users"] as [string, string, any]] : [])]} />
    {tab === "casos" && <CasesTable x={x} />}
    {tab === "efetivo" && <Effectiveness id={x.id} running={running} />}
    {tab === "achados" && <Findings id={x.id} running={running} />}
    {tab === "arquivos" && <RoundFiles id={x.id} code={x.code} />}
    {tab === "conformidade" && <ComplianceView projectId={x.project_id} executionId={x.id} />}
    {tab === "modos" && <ModesCompare id={x.id} />}
    {tab === "roteiro" && <UatManifest id={x.id} />}
  </Page>;
}

function AbortButton({ id }: { id: number }) {
  const { busy, run } = useAction();
  return <button className="btn danger" disabled={busy} onClick={() => run(() => api.cap("executions.abort", { execution_id: id }), "Interrupção solicitada")}>Interromper</button>;
}

export function ZipButton({ id, code }: { id: number; code: string }) {
  const { toast } = useApp();
  const [open, setOpen] = useState(false); const [busy, setBusy] = useState(false);
  const [videos, setVideos] = useState(true); const [traces, setTraces] = useState(true);
  const go = async () => {
    setBusy(true);
    try { await downloadProtected(`/api/executions/${id}/package.zip?videos=${videos ? 1 : 0}&traces=${traces ? 1 : 0}`, `${code}.zip`); setOpen(false); }
    catch (e: any) { toast(e.message, true); } finally { setBusy(false); }
  };
  return <>
    <button className="btn" onClick={() => setOpen(true)}><Icon name="download" size={15} />Baixar rodada (.zip)</button>
    {open && <Modal title="Baixar a rodada inteira" onClose={() => setOpen(false)}>
      <p className="sub">Relatório consolidado, relatório técnico, JUnit, código Python executado e uma pasta por caso com o documento de evidência,
        prints, vídeo, trace, console, rede, API, segurança, UX e acessibilidade. O manifest.json traz o SHA-256 de cada arquivo.</p>
      <label className="check"><input type="checkbox" checked={videos} onChange={e => setVideos(e.target.checked)} />Incluir vídeos (maior parte do tamanho)</label>
      <label className="check"><input type="checkbox" checked={traces} onChange={e => setTraces(e.target.checked)} />Incluir traces do Playwright</label>
      <div className="inline" style={{ justifyContent: "flex-end" }}><button className="btn p" disabled={busy} onClick={go}>{busy ? <><span className="spin" />Montando o pacote…</> : "Baixar .zip"}</button></div>
    </Modal>}
  </>;
}

function CasesTable({ x }: { x: any }) {
  const { panel } = useApp();
  const [filter, setFilter] = useState("todos");
  const list = x.cases.filter((c: any) => filter === "todos" || (filter === "problemas" ? ["failed", "error", "blocked"].includes(c.status) || c.regression : c.status === filter));
  const open = (c: any) => panel({ title: `${c.case_code} · ${c.title ?? ""}`, width: "xl", body: <CaseEvidence id={c.id} /> });
  return <Card title="Casos" actions={<div className="seg" role="group" aria-label="Filtrar casos">{[["todos", "Todos"], ["problemas", "Com problema"], ["passed", "Passaram"], ["running", "Executando"]].map(([k, l]) =>
    <button key={k} className={filter === k ? "on" : ""} aria-pressed={filter === k} onClick={() => setFilter(k)}>{l}</button>)}</div>}>
    <div className="tablewrap"><table className="click"><thead><tr><th>Caso</th><th>Resultado</th><th>Passo</th><th>Duração</th><th>Qualidade</th><th>Parecer</th><th /></tr></thead>
      <tbody>{list.map((c: any) => <tr key={c.id} onClick={() => open(c)} tabIndex={0} onKeyDown={ev => ev.key === "Enter" && open(c)}>
        <td><b className="mono">{c.case_code}</b><div className="sub">{c.title}</div></td>
        <td>{c.regression ? <Chip kind="bad">regressão</Chip> : <Status s={c.status} />}{c.attempt > 1 && <span className="sub"> · tentativa {c.attempt}</span>}
          {(c.status === "failed" || c.status === "blocked" || c.status === "error") && c.error?.message && <div className="sub clip2">{c.error.message}</div>}</td>
        <td className="num">{c.current_step ?? 0}/{c.total_steps ?? "—"}</td>
        <td className="num">{fmtDur(c.duration_ms ? c.duration_ms / 1000 : null)}</td>
        <td><QualityChips q={c.quality} /></td>
        <td>{c.verdict ? <Status s={c.verdict.decision} /> : <span className="sub">—</span>}</td>
        <td><Icon name="chevron" size={14} /></td></tr>)}
        {!list.length && <tr><td colSpan={7} className="empty">Nenhum caso neste filtro.</td></tr>}</tbody></table></div>
  </Card>;
}

// ---------- evidência de um caso ----------
export function CaseEvidence({ id }: { id: number }) {
  const ev = useCap<any>("evidence.case", { case_run_id: id }, { poll: 5000 });
  const view = useViewer();
  const [sel, setSel] = useState<number | null>(null);
  const [tab, setTab] = useState("passo");
  const d = ev.data;
  if (ev.error) return <ErrorBox e={ev.error} />;
  if (!d) return <Loading />;
  const steps = d.steps ?? [];
  const cur = steps.find((s: any) => s.ord === sel) ?? steps.find((s: any) => s.status === "failed") ?? steps[steps.length - 1];
  const det = cur?.details ?? {};
  const vp = det.viewport?.w ? { w: det.viewport.w, h: det.viewport.h } : undefined;
  const boxes = [...(det.box ? [{ ...det.box, w: det.box.width ?? det.box.w, h: det.box.height ?? det.box.h, label: "alvo do passo", tone: "target" }] : []),
    ...((det.layout ?? []).flatMap((f: any) => (f.boxes ?? []).map((b: any) => ({ ...b, label: `${f.title}: ${b.label ?? ""}`, tone: f.severity === "high" || f.severity === "critical" ? "bad" : "warn" }))))];
  const files: ViewFile[] = (d.evidences ?? []).map((e: any) => ({ path: e.path, name: e.name, kind: e.kind, bytes: e.size_bytes, view: viewOf(e.name), caption: e.label }));
  const c = d.case;
  const ux = (d.evidences ?? []).find((e: any) => e.kind === "ux");
  return <div className="stack" style={{ gap: 14 }}>
    <div className="inline" style={{ gap: 8, flexWrap: "wrap" }}>
      <Status s={c.status} />{c.input_mode && <Chip kind="info">{MODE(c.input_mode)}</Chip>}<span className="sub">tentativa {c.attempt} · {fmtDur(c.duration_ms ? c.duration_ms / 1000 : null)} · {c.machine ?? ""}</span>
      <span style={{ flex: 1 }} />
      {d.video_url && <button className="btn sm" onClick={() => view(files.filter(f => f.kind === "video"), 0, "Gravação do teste")}><Icon name="film" size={14} />Vídeo</button>}
      {d.trace_url && <a className="btn sm" href={`/trace-viewer/?trace=${encodeURIComponent(location.origin + d.trace_url)}`} target="_blank" rel="noopener"><Icon name="external" size={14} />Trace Viewer</a>}
      <button className="btn sm" onClick={() => openProtected(`/api/evidence/case/${id}/document.html`)}><Icon name="file" size={14} />Documento</button>
      <button className="btn sm" onClick={() => downloadProtected(`/api/evidence/case/${id}/package.zip`)}><Icon name="download" size={14} />Pacote .zip</button>
    </div>
    {c.error?.message && (c.status === "blocked" ? <div className="msg warn">{c.error.message}</div>
      : <div className="msg bad"><b>Falha:</b> {c.error.message}</div>)}
    {d.verdict && <div className={`msg ${d.verdict.decision === "acceptable" ? "ok" : d.verdict.decision === "not_acceptable" ? "bad" : "warn"}`}>
      <b>Parecer {d.verdict.author === "ai" ? "da IA" : "humano"}:</b> <Status s={d.verdict.decision} /> {d.verdict.confidence != null && <span className="sub">confiança {Math.round(d.verdict.confidence * 100)}%</span>}
      <div>{d.verdict.rationale}</div></div>}
    <div className="evgrid">
      <ol className="steps" aria-label="Passos">{steps.map((s: any) => <li key={s.ord + "-" + s.created_at}>
        <button className={`${s.status} ${cur?.ord === s.ord ? "on" : ""}`} onClick={() => { setSel(s.ord); setTab("passo"); }} aria-current={cur?.ord === s.ord}>
          <span className={`dot ${s.status}`} aria-hidden /><span className="st-t"><b>{s.ord}. {s.name}</b>
            <span className="sub">{fmtDur(s.duration_ms ? s.duration_ms / 1000 : null)}{s.details?.layout?.length ? ` · ${s.details.layout.length} quebra(s) de layout` : ""}{s.details?.console?.length ? ` · ${s.details.console.length} console` : ""}</span></span></button></li>)}
        {!steps.length && <li className="empty sm">{c.status === "blocked" ? "Não executado: o caso ficou bloqueado antes do primeiro passo." : "Sem passos registrados ainda."}</li>}</ol>
      <div className="stack" style={{ gap: 10, minWidth: 0 }}>
        <Tabs value={tab} onChange={setTab} tabs={[["passo", "Tela do passo", "image"], ["console", `Console${det.console?.length ? ` (${det.console.length})` : ""}`, "terminal"],
          ["rede", `Rede${det.network?.length ? ` (${det.network.length})` : ""}`, "network"], ["seg", `Segurança${d.security?.length ? ` (${d.security.length})` : ""}`, "shield"],
          ["api", "API", "layers"], ["ux", "UX e layout", "target"], ["a11y", "Acessibilidade", "access"], ["perf", "Desempenho", "gauge"], ["arq", `Arquivos (${files.length})`, "file"]]} />
        {tab === "passo" && cur && <div className="stack" style={{ gap: 8 }}>
          <div className="inline" style={{ gap: 8 }}><Status s={cur.status} /><b>{cur.ord}. {cur.name}</b></div>
          {cur.expected && <div className="sub"><b>Esperado:</b> {cur.expected}</div>}
          {cur.message && <div className="msg bad">{cur.message}</div>}
          {det.notes?.length > 0 && <ul className="notes">{det.notes.map((n: string, i: number) => <li key={i}>{n}</li>)}</ul>}
          {cur.shot_url ? <><Shot src={cur.shot_url} boxes={boxes} viewport={vp} alt={`Tela do passo ${cur.ord}`} />
            <div className="sub">{boxes.length ? `${boxes.length} marcação(ões) na tela.` : "Sem marcações."} {det.url && <span className="mono">{det.url}</span>}</div></>
            : <div className="empty sm">Sem captura de tela neste passo.</div>}
          {det.layout?.length > 0 && <div className="stack" style={{ gap: 6 }}>{det.layout.map((f: any) => <div key={f.code} className="finding"><Sev s={f.severity} /><b>{f.title}</b>
            <span className="sub">{f.detail}</span>{f.examples?.length > 0 && <div className="sub mono">{f.examples.slice(0, 4).join(" · ")}</div>}</div>)}</div>}
          {cur.details?.visual?.diff_url && <div><b>Mudança visual contra a referência</b><div className="row"><img src={cur.details.visual.baseline_url} alt="Referência" className="thumb" /><img src={cur.details.visual.diff_url} alt="Diferença" className="thumb" /></div></div>}
        </div>}
        {tab === "console" && <LogList items={det.console} empty="Nada no console neste passo." render={(m: any) => <><Chip kind={m.type === "error" ? "bad" : m.type === "warning" ? "warn" : "nt"}>{m.type}</Chip> <span className="mono">{m.text}</span>{m.source && <div className="sub mono">{m.source}:{m.line}</div>}</>} />}
        {tab === "rede" && <LogList items={det.network} empty="Sem requisições neste passo." render={(n: any) => <><Chip kind={(n.status ?? 0) >= 500 || n.failure ? "bad" : (n.status ?? 0) >= 400 ? "warn" : "nt"}>{n.status ?? n.failure ?? "…"}</Chip> <b>{n.method}</b> <span className="mono">{n.url}</span>{n.ms != null && <span className="sub"> · {n.ms} ms</span>}</>} />}
        {tab === "seg" && <SecurityList items={d.security} />}
        {tab === "api" && <ApiTable items={d.api} />}
        {tab === "ux" && <UxView path={ux?.path} />}
        {tab === "a11y" && <A11yView d={d.a11y} />}
        {tab === "perf" && <PerfView d={d.perf} />}
        {tab === "arq" && <FileGrid files={files} />}
      </div>
    </div>
  </div>;
}

function LogList({ items, render, empty }: { items?: any[]; render: (x: any) => any; empty: string }) {
  if (!items?.length) return <div className="empty sm">{empty}</div>;
  return <ul className="loglist">{items.map((x, i) => <li key={i}>{render(x)}</li>)}</ul>;
}

function SecurityList({ items }: { items?: any[] }) {
  if (!items?.length) return <div className="empty sm">Nenhum achado de segurança neste caso.</div>;
  return <div className="stack" style={{ gap: 6 }}>{items.map((f, i) => <div key={i} className="finding"><Sev s={f.severity} /><b>{f.title}</b>
    {f.detail && <span className="sub">{f.detail}</span>}{f.where && <div className="sub mono">{f.where}</div>}</div>)}</div>;
}

function ApiTable({ items }: { items?: any[] }) {
  if (!items?.length) return <div className="empty sm">Nenhuma chamada de API observada neste caso.</div>;
  return <div className="tablewrap"><table><thead><tr><th>Endpoint</th><th>Status</th><th>Chamadas</th><th>Tempo médio</th><th>Maior</th></tr></thead>
    <tbody>{items.map((a, i) => <tr key={i}><td className="mono"><b>{a.method}</b> {a.route}</td>
      <td>{Object.entries(a.status ?? {}).map(([k, v]) => <Chip key={k} kind={k.startsWith("5") || k === "falha" ? "bad" : k.startsWith("4") ? "warn" : "ok"}>{k}×{String(v)}</Chip>)}</td>
      <td className="num">{a.count ?? "—"}</td><td className="num">{a.ms_avg ?? "—"} ms</td><td className="num">{a.ms_max ?? "—"} ms</td></tr>)}</tbody></table></div>;
}

function UxView({ path }: { path?: string }) {
  const [data, setData] = useState<any>(null); const [err, setErr] = useState<string | null>(null);
  useMemo(() => { if (path) fetch(`/api/files?path=${encodeURIComponent(path)}`, { headers: { Authorization: `Bearer ${sessionStorage.getItem("tp_access")}` } })
    .then(r => r.ok ? r.json() : Promise.reject(new Error("indisponível"))).then(setData).catch(e => setErr(e.message)); }, [path]);
  if (!path) return <div className="empty sm">A auditoria de UX/layout não rodou neste caso.</div>;
  if (err) return <div className="msg bad">{err}</div>;
  if (!data) return <Loading />;
  return <div className="stack" style={{ gap: 12 }}>{Object.entries<any>(data).map(([screen, u]) => <div key={screen} className="card" style={{ padding: 12 }}>
    <div className="inline" style={{ justifyContent: "space-between" }}><b>{screen.split(" · ").pop()}</b><Meter value={u.score} label="Nota de UX" /></div>
    <div className="sub mono">{screen.split(" · ")[0]} · {u.viewport}</div>
    <div className="stack" style={{ gap: 6, marginTop: 8 }}>{(u.findings ?? []).map((f: any) => <div key={f.code} className="finding"><Sev s={f.severity} /><b>{f.title}</b>
      <span className="sub">{f.detail}</span>{f.examples?.length > 0 && <div className="sub mono">{f.examples.slice(0, 4).join(" · ")}</div>}</div>)}
      {!u.findings?.length && <span className="sub">Nenhum problema encontrado nesta tela.</span>}</div></div>)}</div>;
}

function A11yView({ d }: { d: any }) {
  const pages = Object.entries<any[]>(d?.pages ?? {});
  if (!pages.length) return <div className="empty sm">Sem violações de acessibilidade registradas (WCAG 2.2 AA, axe-core).</div>;
  return <div className="stack" style={{ gap: 10 }}>{pages.map(([p, vs]) => <div key={p}><b className="mono">{p}</b>
    <div className="stack" style={{ gap: 4, marginTop: 6 }}>{vs.map((v: any) => <div key={v.id} className="finding"><Sev s={v.impact === "critical" ? "critical" : v.impact === "serious" ? "high" : v.impact === "moderate" ? "medium" : "low"} />
      <b>{v.help ?? v.id}</b><span className="sub">{v.nodes} elemento(s) · regra {v.id}</span></div>)}</div></div>)}</div>;
}

function PerfView({ d }: { d: any }) {
  const pages = Object.entries<any>(d?.pages ?? d ?? {}).filter(([, v]) => v && typeof v === "object");
  if (!pages.length) return <div className="empty sm">Sem métricas de desempenho neste caso.</div>;
  return <div className="tablewrap"><table><thead><tr><th>Página</th><th>TTFB</th><th>DOM pronto</th><th>Carga</th><th>LCP</th><th>CLS</th><th>Transferido</th></tr></thead>
    <tbody>{pages.map(([p, v]) => <tr key={p}><td className="mono">{p}</td><td className="num">{v.ttfb_ms ?? "—"}</td><td className="num">{v.dom_ready_ms ?? "—"}</td>
      <td className="num">{v.load_ms ?? "—"}</td><td className="num">{v.lcp_ms ?? "—"}</td><td className="num">{v.cls ?? "—"}</td><td className="num">{v.transfer_kb != null ? `${v.transfer_kb} KB` : "—"}</td></tr>)}</tbody></table></div>;
}

export function FileGrid({ files }: { files: ViewFile[] }) {
  const view = useViewer();
  if (!files.length) return <div className="empty sm">Nenhum arquivo.</div>;
  const ICON: Record<string, any> = { image: "image", video: "film", pdf: "file", word: "file", excel: "list", table: "list", html: "external", text: "terminal", zip: "layers" };
  return <ul className="fgrid">{files.map((f, i) => <li key={f.path + i}><button onClick={() => view(files, i, "Arquivos")} title={`Abrir ${f.name}`}>
    <Icon name={ICON[f.view ?? "binary"] ?? "file"} size={18} /><span><b>{f.caption ?? f.name}</b><span className="sub">{f.name}{f.bytes ? ` · ${fmtBytes(f.bytes)}` : ""}</span></span></button></li>)}</ul>;
}

export function RoundFiles({ id, code }: { id: number; code: string }) {
  const q = useCap<any>("evidence.execution_files", { execution_id: id });
  const [kind, setKind] = useState("todos");
  if (q.error) return <ErrorBox e={q.error} />;
  if (!q.data) return <Loading />;
  const LABEL: Record<string, string> = { screenshot: "Prints", video: "Vídeos", trace: "Traces", log: "Logs", har: "Rede (HAR)", a11y: "Acessibilidade", perf: "Desempenho",
    diff: "Diferença visual", json: "Dados", api: "API", security: "Segurança", ux: "UX", report: "Relatórios" };
  const files: ViewFile[] = q.data.files.filter((f: any) => kind === "todos" || f.kind === kind)
    .map((f: any) => ({ path: f.path, name: f.name, bytes: f.bytes, view: f.view, caption: `${f.case} · ${LABEL[f.kind] ?? f.kind}` }));
  const reports: ViewFile[] = q.data.reports.map((f: any) => ({ path: f.path, name: f.name, bytes: f.bytes, view: f.view, caption: `Relatório · ${f.name}` }));
  return <div className="stack">
    <Card title="Relatórios da rodada" actions={<ZipButton id={id} code={code} />}>
      {reports.length ? <FileGrid files={reports} /> : <div className="empty sm">Os relatórios aparecem quando a rodada termina.</div>}</Card>
    <Card title={`Evidências (${q.data.files.length} arquivos · ${fmtBytes(q.data.total_bytes)})`} actions={<div className="seg" role="group" aria-label="Tipo de arquivo">
      {[["todos", "Todos"], ...Object.keys(q.data.by_kind).map(k => [k, `${LABEL[k] ?? k} (${q.data.by_kind[k]})`])].map(([k, l]) =>
        <button key={k} className={kind === k ? "on" : ""} aria-pressed={kind === k} onClick={() => setKind(k)}>{l}</button>)}</div>}>
      <FileGrid files={files} /></Card>
  </div>;
}

// ---------- o teste foi efetivo? ----------
function Effectiveness({ id, running }: { id: number; running: boolean }) {
  const q = useCap<any>(running ? null : "reports.consolidated", { execution_id: id });
  if (running) return <div className="empty">A avaliação da efetividade sai quando a rodada termina.</div>;
  if (q.error) return <ErrorBox e={q.error} />;
  if (!q.data) return <Loading what="Avaliando a rodada" />;
  const e = q.data.effectiveness;
  const tone = (v: string) => v === "efetivo" || v === "liberar" ? "ok" : v === "não efetivo" || v === "não liberar" || v === "sem base para decidir" ? "bad" : "warn";
  return <div className="stack">
    <div className="row">
      <Card title="Veredito do teste" className="grow"><div className="bigstat"><b>{e.score}<small>/100</small></b><Chip kind={tone(e.verdict)}>{tone(e.verdict) === "ok" ? "✓" : tone(e.verdict) === "bad" ? "✕" : "!"} {e.verdict}</Chip></div>
        {e.critical_gaps.length > 0 && <div className="msg warn"><b>Impede “efetivo”:</b> {e.critical_gaps.join("; ")}.</div>}</Card>
      <Card title="Decisão de liberação" className="grow"><div className="bigstat"><Chip kind={tone(e.release.decision)}>{e.release.decision}</Chip></div><p className="sub">{e.release.why}</p>
        <p className="sub">Só há recomendação de liberar quando o próprio teste foi efetivo: um teste fraco que passa não prova nada.</p></Card>
    </div>
    <Card title="Dimensões avaliadas"><div className="tablewrap"><table><thead><tr><th>Dimensão</th><th>Peso</th><th>Nota</th><th>Situação e lacunas</th></tr></thead>
      <tbody>{e.dimensions.map((d: any) => <tr key={d.id}><td><b>{d.label}</b></td><td className="num">{d.weight}%</td><td><Meter value={d.score} label={d.label} /></td>
        <td>{d.value}{d.gaps?.length > 0 && <div className="sub mono clip2" title={d.gaps.join(", ")}>{d.gaps.slice(0, 8).join(" · ")}</div>}</td></tr>)}</tbody></table></div></Card>
    {e.actions.length > 0 && <Card title="Para tornar o teste mais efetivo"><ol className="olist">{e.actions.map((a: string) => <li key={a}>{a}</li>)}</ol></Card>}
  </div>;
}

function Findings({ id, running }: { id: number; running: boolean }) {
  const q = useCap<any>(running ? null : "reports.consolidated", { execution_id: id });
  const [area, setArea] = useState("todas");
  if (running) return <div className="empty">As sugestões de correção saem quando a rodada termina.</div>;
  if (q.error) return <ErrorBox e={q.error} />;
  if (!q.data) return <Loading />;
  const fx = q.data.fixes ?? [];
  const areas = [...new Set(fx.map((f: any) => f.area))] as string[];
  const list = fx.filter((f: any) => area === "todas" || f.area === area);
  return <div className="stack">
    <Card title="Recomendações"><ol className="olist">{q.data.recommendations.map((r: string) => <li key={r}>{r}</li>)}</ol></Card>
    <Card title={`Sugestões de correção (${fx.length})`} actions={<div className="seg" role="group" aria-label="Área">{["todas", ...areas].map(a =>
      <button key={a} className={area === a ? "on" : ""} aria-pressed={area === a} onClick={() => setArea(a)}>{a === "todas" ? "Todas" : a}</button>)}</div>}>
      {list.length ? <div className="tablewrap"><table><thead><tr><th>Prioridade</th><th>Área</th><th>Problema</th><th>Correção sugerida</th><th>Evidência</th></tr></thead>
        <tbody>{list.map((f: any, i: number) => <tr key={i}><td><Sev s={f.severity} /></td><td>{f.area}</td><td>{f.what}</td><td>{f.fix}</td><td className="mono sub">{String(f.evidence ?? "")}</td></tr>)}</tbody></table></div>
        : <div className="empty sm">Nenhuma correção sugerida.</div>}</Card>
  </div>;
}

function ModesCompare({ id }: { id: number }) {
  const q = useCap<any>("executions.compare_modes", { execution_id: id });
  if (q.error) return <ErrorBox e={q.error} />;
  if (!q.data) return <Loading />;
  const d = q.data;
  return <Card title="Preenchimento direto × digitação de usuário real">
    <p className="sub">O mesmo plano rodado nos dois modos. Diferença de resultado costuma ser máscara, evento de teclado, validação no blur ou elemento coberto.</p>
    {!d.paired ? <div className="empty sm">{d.message ?? "Esta rodada não tem par no outro modo. Rode com “os dois modos” para comparar."}</div> : <>
      <div className="row"><Kpi label="Casos com resultado diferente" value={d.divergent} tone={d.divergent ? "var(--bad)" : undefined} />
        <Kpi label="Só falha digitando" value={d.only_human_fails} detail="O preenchimento direto esconde o defeito" /><Kpi label="Só falha no direto" value={d.only_fast_fails} /></div>
      <div className="tablewrap"><table><thead><tr><th>Caso</th><th>Direto</th><th>Usuário real</th><th>Onde divergiu</th></tr></thead>
        <tbody>{d.cases.filter((x: any) => x.divergence !== "igual").map((x: any) => <tr key={x.case_code}><td><b className="mono">{x.case_code}</b><div className="sub">{x.title}</div></td>
          <td><Status s={x.fast} /></td><td><Status s={x.human} /></td>
          <td className="sub">{x.human_message ?? x.fast_message ?? "—"}{(x.human_step ?? x.fast_step) && <div>passo: {x.human_step ?? x.fast_step}</div>}</td></tr>)}
          {!d.divergent && <tr><td colSpan={4} className="empty sm">Os dois modos tiveram o mesmo resultado em todos os casos.</td></tr>}</tbody></table></div></>}
  </Card>;
}

// ---------- conformidade ----------
export function ComplianceView({ projectId, executionId }: { projectId: number; executionId?: number }) {
  const q = useCap<any>("compliance.report", { project_id: projectId, execution_id: executionId ?? null });
  const [fw, setFw] = useState("iso27001");
  if (q.error) return <ErrorBox e={q.error} />;
  if (!q.data) return <Loading what="Avaliando conformidade" />;
  const r = q.data; const F = r.frameworks[fw];
  const ST: Record<string, [string, string]> = { pass: ["ok", "✓ evidenciado"], fail: ["bad", "✕ não conforme"], partial: ["warn", "! parcial"], not_tested: ["nt", "○ não testado"], manual: ["info", "◇ verificação manual"], na: ["nt", "— não se aplica"] };
  return <div className="stack">
    <div className="msg info">{r.disclaimer}</div>
    <div className="row">{Object.entries<any>(r.frameworks).map(([k, f]) => <button key={k} className={`fwcard ${fw === k ? "on" : ""}`} onClick={() => setFw(k)} aria-pressed={fw === k}>
      <b>{f.name}</b><span className="inline" style={{ gap: 6 }}><Chip kind="ok">{f.pass} ✓</Chip>{f.fail > 0 && <Chip kind="bad">{f.fail} ✕</Chip>}<Chip kind="nt">{f.not_tested} ○</Chip>{f.manual > 0 && <Chip kind="info">{f.manual} ◇</Chip>}</span>
      <span className="sub">cobertura automática {f.coverage}%</span></button>)}</div>
    <Card title={F.name}><div className="tablewrap"><table><thead><tr><th>Controle</th><th>Situação</th><th>Como o Provixa.IA verifica</th></tr></thead>
      <tbody>{F.controls.map((c: any) => <tr key={c.id}><td><b className="mono">{c.id}</b><div className="sub">{c.name}</div></td><td><Chip kind={ST[c.status]?.[0] ?? "nt"}>{ST[c.status]?.[1] ?? c.status}</Chip></td>
        <td>{c.checks?.length ? c.checks.map((x: any) => <div key={x.id} className="sub">{ST[x.status]?.[1].split(" ")[0]} {x.title}</div>) : <span className="sub">{c.hint ?? "Evidência organizacional (política, processo, entrevista)."}</span>}</td></tr>)}</tbody></table></div></Card>
    <Card title="Verificações e evidências"><div className="stack" style={{ gap: 6 }}>{r.checks.map((c: any) => <div key={c.id} className="finding">
      <Chip kind={ST[c.status]?.[0] ?? "nt"}>{ST[c.status]?.[1] ?? c.status}</Chip><b>{c.title}</b><span className="sub">{c.how}</span>
      {c.evidence?.length > 0 && <div className="sub mono">{c.evidence.slice(0, 3).map((e: any) => `${e.case ?? ""} ${e.where ?? ""}`).join(" · ")}</div>}</div>)}</div></Card>
    {r.next_steps?.length > 0 && <Card title="Para aumentar a cobertura"><ol className="olist">{r.next_steps.map((s: string) => <li key={s}>{s}</li>)}</ol></Card>}
  </div>;
}

// ---------- massa para validação humana ----------
function UatPanel({ id }: { id: number }) {
  const { panel } = useApp();
  const g = useCap<any>("uat.check", { execution_id: id });
  const { busy, run } = useAction();
  const [records, setRecords] = useState(3); const [mode, setMode] = useState("human");
  if (g.error) return <ErrorBox e={g.error} />;
  if (!g.data) return <Loading what="Verificando o caminho feliz" />;
  const d = g.data;
  return <div className="stack">
    <p className="sub">Se o caminho feliz passou e as telas não estão quebradas, o Provixa.IA gera uma automação Python que cria registros
      novos e realistas no app de {d.environment ?? "teste"} e entrega a quem valida um roteiro com o link, os dados e o protocolo de cada registro.</p>
    {d.ok ? <div className="msg ok"><b>✓ Liberado.</b> Casos que viram massa: {d.templates.join(", ")}.</div>
      : <div className="msg bad"><b>✕ Não liberado.</b><ul>{d.blockers.map((b: string) => <li key={b}>{b}</li>)}</ul></div>}
    {d.warnings.length > 0 && <div className="msg warn"><b>Atenção:</b><ul>{d.warnings.map((w: string) => <li key={w}>{w}</li>)}</ul></div>}
    {d.ok && <>
      <div className="row"><label className="fld">Registros por caso<input type="number" min={1} max={50} value={records} onChange={e => setRecords(Number(e.target.value))} /></label>
        <label className="fld">Modo de preenchimento<select value={mode} onChange={e => setMode(e.target.value)}><option value="human">Usuário real (digitação)</option><option value="fast">Direto</option></select></label></div>
      <p className="sub">Dados: CPF/CNPJ/RENAVAM com dígito válido, placa Mercosul, e-mails @example.com e textos com a marca [MASSA PROVIXA].
        A senha vem do cofre na hora; o script não guarda credenciais. Nunca roda em produção.</p>
      <div className="inline" style={{ justifyContent: "flex-end" }}><button className="btn p" disabled={busy} onClick={async () => {
        const r: any = await run(() => api.cap("uat.prepare", { execution_id: id, records, input_mode: mode, run: true }), "Massa sendo gerada");
        if (r) panel({ title: "Massa para validação humana", width: "md", body: <div className="stack"><div className="msg ok">{r.message}</div>
          <p className="sub">{r.cases} registro(s) · semente {r.seed}. A execução aparece em Execuções com o plano “Massa para validação humana”; ao terminar, a aba “Roteiro de validação” mostra o que conferir.</p>
          <a className="btn" href="#/execucoes">Ir para Execuções</a></div> });
      }}><Icon name="wand" size={15} />Gerar e executar</button></div>
    </>}
  </div>;
}

function UatManifest({ id }: { id: number }) {
  const q = useCap<any>("uat.manifest", { execution_id: id }, { poll: 8000 });
  const { busy, run } = useAction();
  if (q.error) return <ErrorBox e={q.error} />;
  if (!q.data) return <Loading />;
  const m = q.data;
  const judge = async (r: any, decision: string) => {
    const reason = decision === "acceptable" ? "Validado pela pessoa no app" : (window.document.getElementById(`why-${r.case_run_id}`) as HTMLInputElement)?.value || "Reprovado na validação humana";
    await run(() => api.cap("verdicts.contest", { case_run_id: r.case_run_id, decision, reason, rerun: false }), "Validação registrada"); q.reload();
  };
  return <div className="stack">
    <div className="row"><Kpi label="Registros criados" value={m.created} /><Kpi label="Não criados" value={m.failed} tone={m.failed ? "var(--bad)" : undefined} />
      <Kpi label="Validados pela pessoa" value={`${m.validated}/${m.records.length}`} /><Kpi label="Aprovados" value={m.approved} tone="var(--ok)" /></div>
    <div className="inline"><a className="btn p" href={m.app_url ?? "#"} target="_blank" rel="noopener"><Icon name="external" size={15} />Abrir o app ({m.environment})</a>
      <button className="btn" onClick={() => openProtected(`/api/uat/${id}/roteiro.html`)}><Icon name="file" size={15} />Roteiro para imprimir</button></div>
    {m.records.map((r: any) => <Card key={r.case_run_id} title={<span className="inline" style={{ gap: 8 }}>{r.title}<Status s={r.status} />{r.human && <Status s={r.human.decision} label={`pessoa: ${r.human.decision === "acceptable" ? "aprovado" : "reprovado"}`} />}</span>}>
      <div className="sub">{r.code} · derivado de {r.origin}</div>
      {Object.keys(r.captured).length > 0 && <div className="inline" style={{ gap: 6, margin: "6px 0" }}>{Object.entries(r.captured).map(([k, v]) => <Chip key={k} kind="info">{k}: <b>{String(v)}</b></Chip>)}</div>}
      <table className="kv"><tbody>{Object.entries(r.data).map(([k, v]) => <tr key={k}><td>{k}</td><td className="mono">{String(v)}</td></tr>)}</tbody></table>
      {r.check && <p><b>Conferir:</b> {r.check}</p>}
      {r.error && <div className="msg bad">{r.error}</div>}
      {r.status === "passed" && <div className="inline" style={{ gap: 6 }}>
        <button className="btn sm ok" disabled={busy} onClick={() => judge(r, "acceptable")}>✓ Conferi no app, está correto</button>
        <input id={`why-${r.case_run_id}`} placeholder="O que está errado?" aria-label="O que está errado" style={{ flex: 1, minWidth: 180 }} />
        <button className="btn sm danger" disabled={busy} onClick={() => judge(r, "not_acceptable")}>✕ Reprovar</button></div>}
    </Card>)}
  </div>;
}
