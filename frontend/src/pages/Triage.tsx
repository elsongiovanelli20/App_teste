import { useState } from "react";
import { api, fmtDate } from "../api";
import { Card, Chip, Icon, Modal, Page, Tabs, useAction, useApp, useCap } from "../ui";
import { openExecution } from "./Runs";
import { CaseEvidence } from "./Run";

// Triagem: falhas agrupadas pela mesma causa, causa provável, defeito vinculado e quarentena de instáveis.
const CAT: Record<string, [string, string]> = {
  product: ["Possível defeito no produto", "bad"], test: ["Manutenção do teste", "warn"], environment: ["Ambiente / infraestrutura", "info"],
  data: ["Massa de dados", "rg"], unknown: ["A analisar", "nt"],
};

const since = (g: any) => g.first_build ? `build ${g.first_build}` : g.first_execution_code;

export function TriagePage() {
  const { projectId } = useApp();
  const [tab, setTab] = useState("grupos");
  const [days, setDays] = useState(14);
  if (!projectId) return <Page title="Triagem de falhas"><div className="msg info">Escolha um projeto.</div></Page>;
  return <Page kicker="Avaliar" title="Triagem de falhas"
    sub="Falhas com a mesma causa viram um grupo só: um defeito, não uma investigação por caso. Testes instáveis vão para a quarentena sem travar a entrega."
    actions={tab === "grupos" ? <select value={days} onChange={e => setDays(Number(e.target.value))} style={{ width: 170 }} aria-label="Período">
      {[7, 14, 30, 90].map(d => <option key={d} value={d}>Últimos {d} dias</option>)}</select> : undefined}>
    <Tabs tabs={[["grupos", "Grupos de falha", "flow"], ["quarentena", "Quarentena", "shield"]]} value={tab} onChange={setTab} />
    {tab === "grupos" ? <FailureClusters projectId={projectId} days={days} /> : <QuarantinePanel projectId={projectId} />}
  </Page>;
}

export function FailureClusters({ projectId, executionId, days = 14, compact = false }: { projectId?: number; executionId?: number; days?: number; compact?: boolean }) {
  const { panel, can } = useApp();
  const [cat, setCat] = useState("");
  const q = useCap(executionId || projectId ? "triage.clusters" : null, executionId ? { execution_id: executionId } : { project_id: projectId, days },
    { deps: [projectId, executionId, days], poll: executionId ? 8000 : undefined });
  const d = q.data;
  if (!d) return <div className="skel" style={{ height: 120 }} />;
  const groups = d.groups.filter((g: any) => !cat || g.category === cat);
  if (!d.groups.length) return compact ? null : <div className="card empty"><Icon name="check" size={26} /><h2>Nenhuma falha no período</h2></div>;
  const openDefect = (g: any) => panel({ title: g.defect ? `Defeito ${g.defect.key}` : "Abrir defeito", sub: g.title, width: "lg",
    body: <DefectDraft signatureId={g.id} executionId={executionId} onDone={() => q.reload()} /> });
  const openDetails = (g: any) => panel({ title: "Detalhes da falha", sub: (g.sample_message || g.title).split("\n")[0].slice(0, 160), width: "xl",
    body: <GroupDetails g={g} executionId={executionId} onDefect={() => openDefect(g)} /> });
  return <div className="stack">
    <div className="inline">
      <b>{d.failures} falhas em {d.groups.length} causas</b>
      {d.groups.length < d.failures && <span className="sub" style={{ margin: 0 }}>· {d.failures - d.groups.length} investigações a menos</span>}
      <span style={{ flex: 1 }} />
      <button className={`chip ${cat === "" ? "info" : "nt"}`} style={{ border: 0, cursor: "pointer" }} onClick={() => setCat("")}>todas</button>
      {Object.entries(CAT).filter(([k]) => d.summary[k]).map(([k, [l, kind]]) =>
        <button key={k} className={`chip ${cat === k ? kind : "nt"}`} style={{ border: 0, cursor: "pointer" }} onClick={() => setCat(cat === k ? "" : k)}>{l} · {d.summary[k]}</button>)}
    </div>
    {groups.map((g: any) => <article key={g.id} className="card fgroup">
      <div className="fg-h">
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="inline" style={{ gap: 6 }}>
            <Chip kind={CAT[g.category][1]}>{g.category_label}</Chip>
            {executionId
              ? (g.is_new ? <Chip kind="bad">nova nesta execução</Chip> : <Chip kind="nt">recorrente desde {since(g)}</Chip>)
              : (g.executions.length > 1 ? <Chip kind="nt">recorrente em {g.executions.length} execuções desde {since(g)}</Chip> : <Chip kind="bad">apareceu em {since(g)}</Chip>)}
            {g.regressions > 0 && <Chip kind="rg">{g.regressions} regressão</Chip>}
            {g.quarantined > 0 && <Chip kind="warn">{g.quarantined} em quarentena</Chip>}
          </div>
          <h3 className="fg-t" title={`Assinatura: ${g.title}`}>{(g.sample_message || g.title).split("\n")[0].slice(0, 240)}</h3>
          {g.step_name && <div className="sub" style={{ margin: 0 }}>no passo <b>{g.step_name}</b></div>}
        </div>
        <div className="fg-n"><b>{g.affected_cases}</b><span>caso{g.affected_cases > 1 ? "s" : ""}</span><small>{g.occurrences_total} ocorrências</small></div>
      </div>
      <div className="fg-cases">{g.cases.slice(0, compact ? 6 : 12).map((c: any) => <button key={c.case_run_id} className="chip nt" style={{ border: 0, cursor: "pointer" }}
        title={c.title} onClick={() => !executionId && openExecution(panel, c.execution_id, c.execution_code)}>{c.case_code}{!executionId && ` · ${c.execution_code}`}</button>)}
        {g.cases.length > (compact ? 6 : 12) && <span className="sub" style={{ margin: 0 }}>+{g.cases.length - (compact ? 6 : 12)}</span>}</div>
      <div className="fg-a">
        {g.defect ? <a className="btn sm" href={g.defect.url || undefined} target="_blank" rel="noreferrer noopener"><Icon name="check" size={14} />Defeito {g.defect.key}</a>
          : can("defects.write") && <button className="btn sm p" onClick={() => openDefect(g)}><Icon name="plus" size={14} />Abrir defeito</button>}
        <button className="btn sm ghost" onClick={() => openDetails(g)}><Icon name="eye" size={14} />Ver detalhes</button>
        <span className="sub" style={{ margin: "0 0 0 auto" }}>última {fmtDate(g.last_seen_at)}</span>
      </div>
    </article>)}
  </div>;
}

function DefectDraft({ signatureId, executionId, onDone }: { signatureId: number; executionId?: number; onDone: () => void }) {
  const { can, panel } = useApp();
  const { busy, run } = useAction();
  // abre na hora com o rascunho determinístico; a IA (que pode levar minutos se for local) é opcional
  const [ai, setAi] = useState(false);
  const dr = useCap("triage.defect_draft", { signature_id: signatureId, execution_id: executionId ?? null, use_ai: ai }, { deps: [signatureId, ai] });
  const [f, setF] = useState<{ title: string; description: string } | null>(null);
  const [link, setLink] = useState({ key: "", url: "" });
  const d = dr.data;
  if (dr.error && !d) return <div className="msg bad">Não foi possível montar o rascunho: {dr.error.message}</div>;
  if (!d) return <div className="skel" style={{ height: 200 }} />;
  const v = f ?? { title: d.title, description: d.description };
  const done = () => { onDone(); panel(null); };
  return <div className="stack">
    <div className="inline"><Chip kind={CAT[d.category][1]}>Causa provável: {d.category_label}</Chip>
      {d.diagnosis?.probable_cause && <span className="sub" style={{ margin: 0 }}>{d.diagnosis.probable_cause}</span>}
      {!ai ? <button className="btn sm" style={{ marginLeft: "auto" }} onClick={() => { setF(null); setAi(true); }}><Icon name="spark" size={14} />Melhorar com IA</button>
        : <span className="sub" style={{ margin: "0 0 0 auto" }}>{dr.loading ? "IA analisando… (a IA local pode levar alguns minutos)" : "Rascunho com IA"}</span>}</div>
    {d.existing && <div className="msg ok">Este grupo já tem o defeito <b>{d.existing.key}</b>{d.existing.url && <> · <a href={d.existing.url} target="_blank" rel="noreferrer noopener">abrir</a></>}. As próximas ocorrências aparecem com ele.</div>}
    <label className="f">Título<input value={v.title} onChange={e => setF({ ...v, title: e.target.value })} /></label>
    <label className="f">Descrição (passos, esperado x obtido, casos afetados, evidências)<textarea rows={16} className="mono" value={v.description} onChange={e => setF({ ...v, description: e.target.value })} /></label>
    {can("defects.write") && !d.existing && <>
      <div className="inline">
        <button className="btn p" disabled={busy} onClick={async () => { const r = await run(() => api.cap("triage.defect_create", { signature_id: signatureId, ...v }), "Defeito aberto"); if (r) done(); }}>
          <Icon name="upload" />Abrir no rastreador</button>
        <button className="btn" onClick={() => navigator.clipboard?.writeText(`${v.title}\n\n${v.description}`)}>Copiar texto</button>
      </div>
      <details><summary style={{ cursor: "pointer", fontWeight: 600, fontSize: 13 }}>Já existe um defeito? Vincular</summary>
        <div className="grid g2" style={{ marginTop: 10 }}>
          <label className="f">Chave<input value={link.key} onChange={e => setLink({ ...link, key: e.target.value })} placeholder="QA-123" /></label>
          <label className="f">Link (opcional)<input value={link.url} onChange={e => setLink({ ...link, url: e.target.value })} placeholder="https://…" /></label></div>
        <button className="btn" style={{ marginTop: 10 }} disabled={busy || !link.key} onClick={async () => {
          const r = await run(() => api.cap("triage.defect_link", { signature_id: signatureId, key: link.key, url: link.url || null }), "Defeito vinculado"); if (r) done();
        }}>Vincular</button>
      </details></>}
    {can("defects.write") && d.existing && <button className="btn ghost" style={{ alignSelf: "flex-start" }} disabled={busy} onClick={async () => {
      const r = await run(() => api.cap("triage.defect_link", { signature_id: signatureId, key: "" }), "Vínculo removido"); if (r) done();
    }}>Desvincular defeito</button>}
  </div>;
}

function QuarantinePanel({ projectId }: { projectId: number }) {
  const { can } = useApp();
  const { busy, run } = useAction();
  const q = useCap("quarantine.list", { project_id: projectId }, { deps: [projectId] });
  const [add, setAdd] = useState<{ case_code: string; reason: string; days: number } | null>(null);
  const d = q.data;
  if (!d) return <div className="skel" style={{ height: 120 }} />;
  return <div className="row">
    <Card title={`Em quarentena (${d.items.length})`} style={{ flex: "2 1 520px" }}
      actions={can("quarantine.manage") ? <button className="btn sm" onClick={() => setAdd({ case_code: "", reason: "", days: 14 })}><Icon name="plus" size={14} />Adicionar</button> : undefined}>
      <p className="sub" style={{ marginTop: 0 }}>O caso continua rodando e aparece nos relatórios, mas a falha dele não bloqueia o gate até a data de expiração.</p>
      <div className="scroll"><table><thead><tr><th>Caso</th><th>Motivo</th><th>Por</th><th>Expira</th><th>Falhas ocultas</th><th /></tr></thead><tbody>
        {d.items.map((i: any) => <tr key={i.id}><td className="mono" style={{ whiteSpace: "nowrap" }}><b>{i.case_code}</b></td><td>{i.reason}</td><td>{i.created_by_name ?? "—"}</td>
          <td>{fmtDate(i.expires_at)}</td><td>{i.hidden_failures}</td>
          <td>{can("quarantine.manage") && <button className="btn sm" disabled={busy} onClick={async () => { await run(() => api.cap("quarantine.release", { quarantine_id: i.id }), "Caso liberado"); q.reload(); }}>Liberar</button>}</td></tr>)}
        {!d.items.length && <tr><td colSpan={6} className="empty">Nenhum caso em quarentena.</td></tr>}</tbody></table></div>
    </Card>
    <Card title="Instáveis (sugestões)" style={{ flex: "1 1 320px" }}>
      <p className="sub" style={{ marginTop: 0 }}>Alternaram entre passar e falhar (2 vezes ou mais) nas últimas 10 execuções. Quem falhou só na última não aparece aqui: é provável regressão.</p>
      <div className="list">{d.suggestions.map((s: any) => <div key={s.case_code} className="list-i static">
        <span><b className="mono">{s.case_code}</b> {s.title}<br /><span className="sub" style={{ margin: 0 }}>{s.failures} falha{s.failures > 1 ? "s" : ""} em {s.runs} execuções · alternou {s.flips}×</span></span>
        {can("quarantine.manage") && <button className="btn sm" onClick={() => setAdd({ case_code: s.case_code, reason: `Instável: ${s.failures}/${s.runs} falhas recentes`, days: 14 })}>Quarentena</button>}</div>)}
        {!d.suggestions.length && <span className="sub">Nenhum caso instável detectado.</span>}</div>
    </Card>
    {add && <Modal title="Colocar em quarentena" onClose={() => setAdd(null)}>
      <label className="f">Caso<input className="mono" value={add.case_code} onChange={e => setAdd({ ...add, case_code: e.target.value.toUpperCase() })} placeholder="CT-012" /></label>
      <label className="f">Motivo (quem corrige e onde: link do defeito do teste)<textarea rows={3} value={add.reason} onChange={e => setAdd({ ...add, reason: e.target.value })} /></label>
      <label className="f">Dias<input type="number" min={1} max={90} value={add.days} onChange={e => setAdd({ ...add, days: Number(e.target.value) })} /></label>
      <button className="btn p" disabled={busy || !add.case_code || add.reason.length < 5} onClick={async () => {
        const r = await run(() => api.cap("quarantine.add", { project_id: projectId, ...add }), "Caso em quarentena"); if (r) { setAdd(null); q.reload(); }
      }}>Colocar em quarentena</button>
    </Modal>}
  </div>;
}


// Detalhes do grupo: mensagem completa, onde e quando aparece, e as evidências de cada caso afetado (prints, vídeo, logs)
function GroupDetails({ g, executionId, onDefect }: { g: any; executionId?: number; onDefect: () => void }) {
  const { panel, can } = useApp();
  const [sel, setSel] = useState<number>(g.cases[0]?.case_run_id);
  const cur = g.cases.find((c: any) => c.case_run_id === sel);
  return <div className="stack">
    <div className="inline" style={{ gap: 6 }}>
      <Chip kind={CAT[g.category][1]}>{g.category_label}</Chip>
      <Chip kind="nt">{g.affected_cases} caso(s) · {g.occurrences_total} ocorrência(s)</Chip>
      {g.regressions > 0 && <Chip kind="rg">{g.regressions} regressão</Chip>}
      <span className="sub" style={{ margin: 0 }}>desde {since(g)} · última {fmtDate(g.last_seen_at)}</span>
      <span style={{ flex: 1 }} />
      {g.defect ? <a className="btn sm" href={g.defect.url || undefined} target="_blank" rel="noreferrer noopener">Defeito {g.defect.key}</a>
        : can("defects.write") && <button className="btn sm p" onClick={onDefect}><Icon name="plus" size={14} />Abrir defeito</button>}
    </div>
    <Card title="Mensagem da falha"><pre className="mono" style={{ whiteSpace: "pre-wrap", margin: 0, fontSize: 12.5 }}>{g.sample_message || g.title}</pre>
      {g.step_name && <div className="sub">no passo <b>{g.step_name}</b></div>}</Card>
    <Card title="Casos afetados" actions={cur && !executionId ? <button className="btn sm ghost" onClick={() => openExecution(panel, cur.execution_id, cur.execution_code)}>Abrir a execução {cur.execution_code}</button> : undefined}>
      <div className="fg-cases">{g.cases.map((c: any) => <button key={c.case_run_id} className={`chip ${c.case_run_id === sel ? "info" : "nt"}`}
        style={{ border: 0, cursor: "pointer" }} aria-pressed={c.case_run_id === sel} title={c.title} onClick={() => setSel(c.case_run_id)}>
        {c.case_code}{!executionId && ` · ${c.execution_code}`}</button>)}</div>
      {cur && <div className="sub" style={{ marginTop: 8 }}><b>{cur.case_code}</b> {cur.title}</div>}
    </Card>
    {sel && <CaseEvidence key={sel} id={sel} />}
  </div>;
}
