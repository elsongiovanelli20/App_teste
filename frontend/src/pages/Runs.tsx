import { useState } from "react";
import { api, fileUrl, fmtDate, fmtDur, openProtected, planLabel } from "../api";
import { FailureClusters } from "./Triage";
import { ExecutionView } from "./Run";
import { Card, Chip, ExportButtons, Kpi, Modal, Page, Status, useAction, useApp, useCap, askText, openRoute } from "../ui";

// Detalhe da execução no painel lateral
export function openExecution(panel: (p: any) => void, id: number, code?: string) {
  panel({ title: code ? `Execução ${code}` : "Execução", width: "xl", href: `#/execucoes/${id}`, body: <ExecutionView id={id} /> });
}

export function ExecutionsPage() {
  const { projectId, panel } = useApp();
  const [st, setSt] = useState("");
  const [all, setAll] = useState(false);
  const pid = all ? null : projectId;
  const ex = useCap<any[]>("executions.list", { project_id: pid, status: st || null, limit: 100 }, { poll: 8000, deps: [pid, st] });
  return <Page kicker="Executar" title="Execuções" actions={<><label className="inline"><input type="checkbox" checked={all} onChange={e => setAll(e.target.checked)} />Todos os projetos</label>
    <select value={st} onChange={e => setSt(e.target.value)} style={{ width: 180 }} aria-label="Status"><option value="">Todos os status</option>
      {["running", "passed", "failed", "partial", "waiting_human", "aborted"].map(s => <option key={s} value={s}>{s}</option>)}</select>
    <ExportButtons kind="executions" filters={{ project_id: projectId, filter_value: st || null, last_days: 90 }} /></>}>
    <Card><div className="scroll"><table><thead><tr><th>Execução</th><th>Projeto</th><th>Plano</th><th>Tipos</th><th>Modo</th><th>Gatilho</th><th>Build</th><th>Resultado</th><th>Duração</th><th>Início</th></tr></thead><tbody>
      {(ex.data ?? []).map(e => <tr key={e.id} className="click" onClick={() => openExecution(panel, e.id, e.code)}>
        <td className="mono"><b>{e.code}</b></td><td><Chip kind="info">{e.project_key}</Chip></td><td>{planLabel(e.plan, e.version)}</td>
        <td>{e.test_types.join(", ")}</td><td>{e.mode}</td><td>{e.trigger}{e.trigger_ref?.commit ? ` ${String(e.trigger_ref.commit).slice(0, 7)}` : ""}</td><td>{e.build_label ?? "—"}</td>
        <td><Status s={e.status} label={e.summary?.total ? `${e.summary.passed}/${e.summary.total}${e.summary.regression ? ` · ${e.summary.regression} regr.` : ""}` : undefined} /></td>
        <td>{fmtDur(e.duration_s)}</td><td>{fmtDate(e.started_at ?? e.queued_at)}</td></tr>)}
      {!ex.data?.length && <tr><td colSpan={10} className="empty">Nenhuma execução.</td></tr>}</tbody></table></div></Card>
  </Page>;
}

export function ExecutionDetail({ id }: { id: number }) {
  const { has, can } = useApp();
  const { busy, run } = useAction();
  const e = useCap("executions.get", { execution_id: id }, { poll: 4000, deps: [id] });
  const [cr, setCr] = useState<any>(null);
  const [gate, setGate] = useState<any>(null);
  const d = e.data;
  if (!d) return <div className="empty">Carregando…</div>;
  const s = d.summary ?? {};
  const done = ["passed", "failed", "partial", "aborted"].includes(d.status);
  return <Page kicker={["Execução " + d.code, [d.plan, d.version].filter(Boolean).join(" "), d.mode].filter(Boolean).join(" · ")} title={d.build_label ? `Build ${d.build_label}${d.baseline_code ? ` comparado a ${d.baseline_code}` : ""}` : d.code}
    sub={`Gatilho: ${d.trigger} · ${fmtDate(d.started_at ?? d.queued_at)} · ${d.root_path}`}
    actions={<>
      {done && <button className="btn" onClick={() => openProtected(`/api/executions/${d.code}/report.html`)}>Relatório HTML</button>}
      {done && <button className="btn" onClick={() => openProtected(fileUrl(`${d.root_path}/relatorios/junit.xml`))}>JUnit XML</button>}
      <a className="btn" href={`#/parecer/${d.id}`}>Parecer da IA</a>
      {done && has("quality_gate") && <button className="btn" disabled={busy} onClick={async () => {
        const story = await askText({ title: "Avaliar entrega", label: "Código da história (opcional)", placeholder: "FIN-1312", optional: true, help: "Deixe vazio para avaliar a execução inteira.", ok: "Avaliar" }); if (story === null) return;
        setGate(await run(() => api.cap("gates.evaluate", { project_id: d.project_id, ref_kind: "story", ref_key: story || d.code, execution_id: d.id, story_key: story || null })));
      }}>Avaliar entrega</button>}
      {!done && can("executions.run") && <button className="btn danger" onClick={() => run(() => api.cap("executions.abort", { execution_id: d.id }), "Execução interrompida")}>Interromper</button>}
      {done && (s.failed || s.regression) ? <button className="btn p" disabled={busy} onClick={async () => { const r = await run(() => api.cap("executions.rerun", { execution_id: d.id })); if (r) openRoute(`#/execucoes/${r.execution_id}`, "Execução"); }}>Reexecutar falhas</button> : null}
    </>}>
    <section className="grid g6">
      <Kpi label="Status" value={<Status s={d.status} />} />
      <Kpi label="Passou" value={s.passed ?? 0} tone="var(--ok)" />
      <Kpi label="Regressão" value={s.regression ?? 0} tone="var(--rg)" />
      <Kpi label="Falhou (novo)" value={s.failed ?? 0} tone="var(--bad)" />
      <Kpi label="Bloqueado/pulado" value={(s.blocked ?? 0) + (s.skipped ?? 0)} />
      <Kpi label="Autocorrigido" value={s.autocorrected ?? 0} detail="seletor quebrou; achado por outra estratégia" />
    </section>
    {gate && <div className={`msg ${gate.verdict === "acceptable" ? "ok" : gate.verdict === "pending" ? "warn" : "bad"}`}>
      <b>Entrega: {gate.verdict === "acceptable" ? "aceitável" : gate.verdict === "pending" ? "pendente de revisão" : "não aceitável"}</b> · {gate.criteria.map((c: any) => `${c.label}: ${c.detail}`).join(" · ")}</div>}
    {done && (s.failed || s.regression) ? <Card title="Causas das falhas" actions={<a href="#/triagem">Triagem</a>}>
      <FailureClusters executionId={d.id} compact /></Card> : null}
    <Card title="Casos">
      <div className="scroll"><table><thead><tr><th>Caso</th><th>Baseline</th><th>Agora</th><th>Diagnóstico</th><th>Parecer IA</th><th>Máquina</th><th>Evid.</th><th>Duração</th></tr></thead><tbody>
        {d.cases.map((c: any) => <tr key={c.id} className="click" onClick={async () => setCr(await api.cap("executions.case_detail", { case_run_id: c.id }))}>
          <td><b>{c.case_code}</b> {c.title}</td><td>{c.baseline_status ? <Status s={c.baseline_status} /> : "—"}</td>
          <td>{c.regression ? <Chip kind="rg">regressão</Chip> : <Status s={c.status} label={c.status === "running" ? `passo ${c.current_step}/${c.total_steps}` : undefined} />}{c.quarantined && <Chip kind="warn">quarentena</Chip>}{c.autocorrected && <Chip kind="warn">autocorrigido</Chip>}</td>
          <td style={{ maxWidth: 380 }}>{c.error?.message ?? "—"}</td><td>{c.verdict ? <Status s={c.verdict.decision} /> : "—"}</td>
          <td className="mono">{c.machine ?? "—"}</td><td>{c.evidences}</td><td>{c.duration_ms ? fmtDur(c.duration_ms / 1000) : "—"}</td></tr>)}</tbody></table></div>
    </Card>
    {cr && <Modal title={`${cr.case_code} · tentativa ${cr.attempt}`} onClose={() => setCr(null)}>
      <div className="inline"><Status s={cr.status} />{cr.error?.message && <span className="sub">{cr.error.message}</span>}</div>
      <table><thead><tr><th>#</th><th>Passo</th><th>Status</th><th>Localização</th><th>Tempo</th></tr></thead><tbody>
        {cr.steps.map((s: any, i: number) => <tr key={i}><td>{s.ord}</td><td>{s.name}{s.message && <div className="sub" style={{ color: "var(--bad)", margin: 0 }}>{s.message}</div>}</td>
          <td><Status s={s.status} /></td><td className="mono">{s.locator_used ?? "—"}</td><td>{s.duration_ms} ms</td></tr>)}</tbody></table>
      <div className="lbl">Evidências</div>
      <div className="inline">{cr.evidences.map((ev: any) => <button key={ev.id} className="btn sm" onClick={() => openProtected(fileUrl(ev.path))}>{ev.kind}: {ev.path.split(/[\\/]/).pop()}</button>)}</div>
    </Modal>}
  </Page>;
}

export function LivePage() {
  const { projectId } = useApp();
  const [all, setAll] = useState(true);
  const live = useCap("executions.live", { project_id: all ? null : projectId }, { poll: 2000, deps: [all, projectId] });
  const d = live.data;
  return <Page kicker="Tempo real · atualiza a cada 2 s" title="Monitor ao vivo" actions={<label className="inline"><input type="checkbox" checked={all} onChange={e => setAll(e.target.checked)} />Todos os projetos</label>}>
    <section className="grid g4">
      <Kpi label="Executando" value={d?.counts?.running ?? 0} tone="var(--accent)" />
      <Kpi label="Na fila" value={d?.counts?.queued ?? 0} />
      <Kpi label="Aguardando humano" value={d?.counts?.waiting_human ?? 0} tone="var(--warn)" />
      <Kpi label="Concluídos (30 min)" value={d?.recent?.length ?? 0} />
    </section>
    <Card title="Testes em andamento">
      <div className="scroll"><table><thead><tr><th>Caso</th><th>Projeto · tipo</th><th>Execução</th><th>Passo atual</th><th>Progresso</th><th>Status</th><th>Tempo</th><th>Máquina</th></tr></thead><tbody>
        {(d?.live ?? []).map((c: any) => <tr key={c.id}><td><b>{c.case_code}</b></td><td><Chip kind="info">{c.project_key}</Chip> {c.test_types.join(", ")}</td>
          <td className="mono">{c.execution_code} · {c.mode}</td><td>{c.current_step_text ?? (c.status === "queued" ? "Aguardando máquina" : "—")}</td>
          <td style={{ minWidth: 110 }}><div className="trk"><i style={{ width: `${c.total_steps ? (100 * c.current_step) / c.total_steps : 0}%` }} /></div><span className="sub">{c.current_step} de {c.total_steps}</span></td>
          <td><Status s={c.status} /></td><td className="mono">{fmtDur(c.elapsed_s)}</td><td className="mono">{c.machine_code ?? "—"}</td></tr>)}
        {!d?.live?.length && <tr><td colSpan={8} className="empty">Nada rodando agora.</td></tr>}</tbody></table></div>
    </Card>
    <section><div className="inline" style={{ justifyContent: "space-between", marginBottom: 10 }}><h2>Máquinas de execução</h2><ExportButtons kind="machine_metrics" filters={{ last_days: 1 }} /></div>
      <div className="grid g4">{(d?.machines ?? []).map((m: any) => {
        const hot = (m.cpu ?? 0) >= 85;
        const bar = (v: number | null) => <div className="trk"><i style={{ width: `${v ?? 0}%`, background: (v ?? 0) >= 85 ? "var(--warn)" : "#257de0" }} /></div>;
        return <div key={m.id} className="card pad stack" style={hot ? { borderColor: "var(--warn-line)", background: "var(--warn-bg)" } : undefined}>
          <div className="inline" style={{ justifyContent: "space-between" }}><div><b className="mono">{m.code}</b><div className="sub" style={{ margin: 0 }}>{m.os ?? m.hostname}</div></div>
            <Status s={hot ? "open" : m.status} label={hot ? "! Sobrecarga" : undefined} /></div>
          <div className="sub" style={{ margin: 0 }}>{m.cpu_cores ?? "?"} vCPU · {m.ram_gb ?? "?"} GB · {m.gpu ?? "sem GPU"} · {m.max_slots} vagas</div>
          {[["CPU", m.cpu], ["RAM", m.ram], ["GPU", m.gpu_pct], ["Disco", m.disk]].map(([k, v]) => <div key={k as string} style={{ display: "grid", gridTemplateColumns: "44px 1fr 44px", gap: 8, alignItems: "center", fontSize: 12 }}>
            <span>{k}</span>{bar(v as number)}<span className="mono" style={{ textAlign: "right" }}>{v == null ? "—" : `${Math.round(v as number)}%`}</span></div>)}
          <div className="sub" style={{ margin: 0 }}>Rede {m.net_kbps ?? "—"} kb/s · Temp {m.temp_c ? `${Math.round(m.temp_c)} °C` : "—"} · {m.active_slots ?? 0} ativos</div>
          <div className="sub" style={{ margin: 0 }}>{m.capabilities.join(", ")}</div>
        </div>;
      })}{!d?.machines?.length && <div className="msg info">Nenhuma máquina cadastrada. Cadastre em Configurações → Máquinas.</div>}</div>
    </section>
  </Page>;
}

export function AgentsPage() {
  const { has, can } = useApp();
  const { run } = useAction();
  const pend = useCap<any[]>(can("agents.approve") ? "agents.approvals_pending" : null, {}, { poll: 2000 });
  const ses = useCap<any[]>(has("agents") ? "agents.sessions" : null, {}, { poll: 4000 });
  const [det, setDet] = useState<any>(null);
  return <Page kicker="Execução dinâmica" title="Agentes de IA e intervenções" sub="O agente decide os passos na hora, com limites de tempo e de ações, e pede aprovação humana para ações sensíveis (enviar, excluir, pagar).">
    <Card title={`Aprovações pendentes (${pend.data?.length ?? 0})`} className={pend.data?.length ? "ai" : ""}>
      {(pend.data ?? []).map(a => <div key={a.id} className="inline" style={{ justifyContent: "space-between", padding: "8px 0", borderBottom: "1px solid var(--nt-bg)" }}>
        <div>{a.kind === "human_challenge" && <Chip kind="warn">Pessoa no circuito · desafio anti-robô</Chip>} <b>{a.reason}</b>
          <div className="sub" style={{ margin: 0 }}>{a.session_code ?? a.case_code} · {a.machine} · {fmtDate(a.requested_at)}{a.kind === "human_challenge" ? (a.action?.headless ? " · ATENÇÃO: runner em modo sem tela (headless); rode com TP_HEADLESS=0 para resolver na tela" : " · resolva na tela da máquina e clique em Resolvido") : ` · ${JSON.stringify(a.action)}`}</div></div>
        <div className="inline"><button className="btn p sm" onClick={async () => { await run(() => api.cap("agents.approve", { approval_id: a.id, decision: "allow" }), "Liberado"); pend.reload(); }}>{a.kind === "human_challenge" ? "Resolvido" : "Permitir"}</button>
          <button className="btn sm" onClick={async () => { await run(() => api.cap("agents.approve", { approval_id: a.id, decision: "skip" })); pend.reload(); }}>Pular passo</button>
          <button className="btn sm danger" onClick={async () => { await run(() => api.cap("agents.approve", { approval_id: a.id, decision: "deny" })); pend.reload(); }}>Negar</button></div></div>)}
      {!pend.data?.length && <span className="sub">Nenhuma ação aguardando.</span>}
    </Card>
    {!has("agents") ? <div className="msg warn">Módulo “Agentes de IA” não liberado na licença (as intervenções humanas de scripts continuam acima).</div> : <Card title="Sessões">
      <div className="scroll"><table><thead><tr><th>Sessão</th><th>Execução</th><th>Motor</th><th>Status</th><th>Máquina</th><th>Tokens</th><th>Início</th></tr></thead><tbody>
        {(ses.data ?? []).map(s => <tr key={s.id} className="click" onClick={async () => setDet(await api.cap("agents.session_detail", { session_id: s.id }))}>
          <td className="mono">{s.code}</td><td className="mono">{s.execution_code}</td><td>{s.engine}{s.provider ? ` · ${s.provider}` : ""}</td><td><Status s={s.status} /></td>
          <td className="mono">{s.machine}</td><td>{s.tokens_in + s.tokens_out}</td><td>{fmtDate(s.started_at)}</td></tr>)}</tbody></table></div>
    </Card>}
    {det && <Modal title={`Raciocínio e ações · ${det.code}`} onClose={() => setDet(null)}>
      <div className="term">{det.actions.map((a: any) => `${a.ord}. ${a.kind}  ${JSON.stringify(a.payload)}`).join("\n")}</div></Modal>}
  </Page>;
}
