import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { Card, Chip, Modal, Page, ProjectSelect, Status, useAction, useApp, useCap } from "../ui";

const COLORS = [["#DBEAFE", "#257de0"], ["#FFEDD5", "#f47230"], ["#CCFBF1", "#00b894"], ["#F3E8FF", "#7C3AED"]];
const TRIGGERS: Record<string, string> = { cron: "Horário", push: "Push no Git", pull_request: "Pull request", deploy_bpm: "Deploy do processo BPM", release: "Calendário de release", manual: "Manual" };

export function SchedulesPage() {
  const { projectId, has, projects } = useApp();
  const { busy, run } = useAction();
  const [all, setAll] = useState(true);
  const list = useCap<any[]>(has("scheduler") ? "schedules.list" : null, { project_id: all ? null : projectId }, { deps: [all, projectId] });
  const conf = useCap<any[]>(has("scheduler") ? "schedules.conflicts" : null, {});
  const tl = useCap<any[]>(has("scheduler") ? "schedules.timeline" : null, { hours: 72 });
  const plans = useCap<any[]>("plans.list", { project_id: projectId, status: "approved" }, { deps: [projectId] });
  const [sel, setSel] = useState<any>(null);
  const [edit, setEdit] = useState<any>({});
  const [creating, setCreating] = useState(false);
  useEffect(() => { if (!sel && list.data?.[0]) setSel(list.data[0]); }, [list.data, sel]);
  useEffect(() => { setEdit({}); }, [sel?.id]);
  if (!has("scheduler")) return <Page title="Agendamentos"><div className="msg warn">Módulo “Agendamentos” não liberado na licença.</div></Page>;
  const reload = () => { list.reload(); conf.reload(); tl.reload(); };
  const projColor = (key?: string) => COLORS[Math.max(0, projects.findIndex(p => p.key === key)) % COLORS.length];
  const v = { ...sel, ...edit };
  // linha do tempo: próximas 72 h
  const t0 = Date.now(), span = 72 * 3600e3;
  return <Page kicker={`${projects.length} projetos · ${list.data?.length ?? 0} agendamentos`} title="Agendamentos"
    sub="A IA cria a agenda a partir dos planos aprovados, do Git, do motor BPM e da duração das execuções. Você pode alterar qualquer item."
    actions={<><label className="inline"><input type="checkbox" checked={all} onChange={e => setAll(e.target.checked)} />Todos os projetos</label><ProjectSelect />
      <button className="btn" disabled={busy} onClick={async () => { const r = await run(() => api.cap("schedules.suggest", { project_id: all ? null : projectId })); if (r) { reload(); } }}>Pedir à IA para montar a agenda</button>
      <button className="btn p" onClick={() => setCreating(true)}>+ Novo agendamento</button></>}>
    {(conf.data ?? []).map(c => <div key={c.id} className="msg warn inline" style={{ justifyContent: "space-between" }}>
      <span><Chip kind="warn">! Conflito</Chip> {c.resolution?.message}</span>
      <span className="inline"><button className="btn sm" onClick={async () => { await run(() => api.cap("schedules.resolve_conflict", { conflict_id: c.id, action: "accept" }), "Horário ajustado"); reload(); }}>Aceitar sugestão</button>
        <button className="btn sm" onClick={async () => { await run(() => api.cap("schedules.resolve_conflict", { conflict_id: c.id, action: "parallel" }), "Mantido; a fila ordena por prioridade"); reload(); }}>Rodar em paralelo e enfileirar</button></span></div>)}
    <Card title="Ocupação prevista · próximas 72 h">
      <div style={{ position: "relative", height: Math.max(60, (list.data?.filter(s => s.trigger_kind === "cron").length ?? 0) * 32 + 30) }}>
        {[0, 12, 24, 36, 48, 60, 72].map(h => <div key={h} style={{ position: "absolute", left: `${(h / 72) * 100}%`, top: 0, bottom: 0, borderLeft: "1px dashed var(--line)", fontSize: 11, color: "var(--muted)", paddingLeft: 4 }}>
          {new Date(t0 + h * 3600e3).toLocaleString("pt-BR", { weekday: "short", hour: "2-digit" })}</div>)}
        {(list.data ?? []).filter(s => s.trigger_kind === "cron").map((s, row) => (tl.data ?? []).filter(o => o.schedule_id === s.id).map((o, i) => {
          const a = Math.max(0, (new Date(o.start).getTime() - t0) / span), w = Math.max(0.006, (new Date(o.end).getTime() - new Date(o.start).getTime()) / span);
          const [bg, bd] = projColor(o.project_key);
          return <div key={`${s.id}-${i}`} title={`${o.name} · ${new Date(o.start).toLocaleString("pt-BR")}`} style={{ position: "absolute", top: 22 + row * 32, left: `${a * 100}%`, width: `${w * 100}%`, minWidth: 8, height: 24,
            background: bg, border: `1px solid ${bd}`, borderRadius: 6, fontSize: 11, lineHeight: "22px", padding: "0 4px", overflow: "hidden", whiteSpace: "nowrap" }}>{o.name}</div>;
        }))}
      </div>
      <div className="inline" style={{ marginTop: 8, fontSize: 12 }}>{projects.map(p => { const [bg, bd] = projColor(p.key); return <span key={p.id} className="inline"><span style={{ width: 12, height: 12, borderRadius: 3, background: bg, border: `1px solid ${bd}` }} />{p.name}</span>; })}
        <span className="sub" style={{ margin: 0 }}>Eventos (push, PR, deploy BPM) não aparecem aqui: disparam quando acontecem.</span></div>
    </Card>
    <div className="row">
      <Card title="Agendamentos" style={{ flex: "3 1 600px" }}>
        <div className="scroll"><table><thead><tr><th>Nome</th><th>Projeto</th><th>Gatilho</th><th>Quando</th><th>Modo</th><th>Prioridade</th><th>Origem</th><th>Ativo</th></tr></thead><tbody>
          {(list.data ?? []).map(s => <tr key={s.id} className={`click ${sel?.id === s.id ? "sel" : ""}`} onClick={() => setSel(s)}>
            <td><b>{s.name}</b><div className="sub" style={{ margin: 0 }}>próxima: {s.next_run_at ? fmtDate(s.next_run_at) : TRIGGERS[s.trigger_kind]}</div></td>
            <td>{s.project_key ? <Chip kind="info">{s.project_key}</Chip> : "Todos"}</td><td>{TRIGGERS[s.trigger_kind]}</td>
            <td className="mono">{s.cron ?? JSON.stringify(s.event_filter)}</td><td>{s.mode}</td><td>{s.priority}</td>
            <td><Chip kind={s.origin === "ai" ? (s.edited_by ? "warn" : "info") : "nt"}>{s.origin === "ai" ? (s.edited_by ? "IA · editado" : "IA") : s.edited_by_name ?? "usuário"}</Chip></td>
            <td><Status s={s.enabled ? "active" : "disabled"} label={s.enabled ? "sim" : "pausado"} /></td></tr>)}
          {!list.data?.length && <tr><td colSpan={8} className="empty">Nenhum agendamento. Peça à IA para montar a agenda.</td></tr>}</tbody></table></div>
      </Card>
      {sel && <Card title={`Editar · ${sel.name}`} style={{ flex: "2 1 360px" }}>
        <div className="stack">
          {sel.ai_rationale && <div className="msg info"><b>Por que a IA sugeriu assim:</b> {sel.ai_rationale}</div>}
          <label className="f">Nome<input value={v.name ?? ""} onChange={e => setEdit({ ...edit, name: e.target.value })} /></label>
          <div className="grid g2">
            <label className="f">Gatilho<select value={v.trigger_kind} onChange={e => setEdit({ ...edit, trigger_kind: e.target.value })}>{Object.entries(TRIGGERS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
            <label className="f">Cron (min hora dia mês semana)<input className="mono" value={v.cron ?? ""} onChange={e => setEdit({ ...edit, cron: e.target.value })} disabled={v.trigger_kind !== "cron"} /></label>
            <label className="f">Modo<select value={v.mode} onChange={e => setEdit({ ...edit, mode: e.target.value })}><option value="script">Script</option><option value="agent">Agente IA</option><option value="hybrid">Híbrido</option></select></label>
            <label className="f">Prioridade (0–100)<input type="number" value={v.priority} onChange={e => setEdit({ ...edit, priority: Number(e.target.value) })} /></label>
            <label className="f">Paralelismo máximo<input type="number" value={v.max_parallel} onChange={e => setEdit({ ...edit, max_parallel: Number(e.target.value) })} /></label>
            <label className="f">Máquinas<input value={v.machine_pool} onChange={e => setEdit({ ...edit, machine_pool: e.target.value })} /></label>
          </div>
          <div className="sub" style={{ margin: 0 }}>Horários bloqueados: {(v.blackout ?? []).map((b: any) => `${b.days} ${b.from}–${b.to}`).join("; ") || "nenhum"}</div>
          {Object.keys(edit).length > 0 && <div className="msg warn">Alterado por você. A IA vai respeitar estes valores ao reorganizar a agenda.</div>}
          <div className="inline">
            <button className="btn p" disabled={busy || !Object.keys(edit).length} onClick={async () => { const r = await run(() => api.cap("schedules.update", { schedule_id: sel.id, changes: edit }), "Agendamento salvo"); if (r) { setSel(r); reload(); } }}>Salvar</button>
            {sel.origin === "ai" && <button className="btn" onClick={async () => { await run(() => api.cap("schedules.restore_ai", { schedule_id: sel.id }), "Sugestão da IA restaurada"); setSel(null); reload(); }}>Restaurar sugestão da IA</button>}
            <button className="btn" onClick={async () => { const r = await run(() => api.cap("schedules.run_now", { schedule_id: sel.id }), "Disparado"); if (r) location.hash = "#/aovivo"; }}>Executar agora</button>
            <button className="btn" onClick={async () => { await run(() => api.cap("schedules.set_enabled", { schedule_id: sel.id, enabled: !sel.enabled }), sel.enabled ? "Pausado" : "Reativado"); setSel(null); reload(); }}>{sel.enabled ? "Pausar" : "Reativar"}</button>
          </div>
        </div>
      </Card>}
    </div>
    <Card title="Regras de concorrência">
      <div className="grid g3" style={{ fontSize: 13 }}>
        <div><div className="lbl">Ordem de prioridade na fila</div>release → pull request → push → deploy BPM → agenda → manual (ajustável em Configurações)</div>
        <div><div className="lbl">Limites por projeto</div>{projects.map(p => `${p.name}: até ${p.max_machines} máquinas`).join(" · ")}</div>
        <div><div className="lbl">Isolamento</div>Ambiente com trava de gravação aceita uma execução por vez; casos da mesma execução rodam em paralelo; pastas de evidência separadas.</div>
      </div>
    </Card>
    {creating && <NewSchedule plans={plans.data ?? []} projectId={projectId} onClose={() => { setCreating(false); reload(); }} />}
  </Page>;
}

function NewSchedule({ plans, projectId, onClose }: { plans: any[]; projectId: number | null; onClose: () => void }) {
  const { busy, run } = useAction();
  const [f, setF] = useState({ name: "", plan_id: plans[0]?.id ?? null, trigger_kind: "cron", cron: "0 2 * * 1-5", mode: "script", priority: 50, max_parallel: 1 });
  return <Modal title="Novo agendamento" onClose={onClose}>
    <label className="f">Nome<input value={f.name} onChange={e => setF({ ...f, name: e.target.value })} /></label>
    <label className="f">Plano<select value={f.plan_id ?? ""} onChange={e => setF({ ...f, plan_id: Number(e.target.value) })}>{plans.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
    <label className="f">Gatilho<select value={f.trigger_kind} onChange={e => setF({ ...f, trigger_kind: e.target.value })}>{Object.entries(TRIGGERS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
    {f.trigger_kind === "cron" && <label className="f">Cron<input className="mono" value={f.cron} onChange={e => setF({ ...f, cron: e.target.value })} /></label>}
    <div className="grid g3"><label className="f">Modo<select value={f.mode} onChange={e => setF({ ...f, mode: e.target.value })}><option value="script">Script</option><option value="agent">Agente</option><option value="hybrid">Híbrido</option></select></label>
      <label className="f">Prioridade<input type="number" value={f.priority} onChange={e => setF({ ...f, priority: Number(e.target.value) })} /></label>
      <label className="f">Paralelismo<input type="number" value={f.max_parallel} onChange={e => setF({ ...f, max_parallel: Number(e.target.value) })} /></label></div>
    <button className="btn p" disabled={busy || !f.name} onClick={async () => { const r = await run(() => api.cap("schedules.create", { ...f, project_id: projectId, cron: f.trigger_kind === "cron" ? f.cron : null }), "Agendamento criado"); if (r) onClose(); }}>Criar</button>
  </Modal>;
}
