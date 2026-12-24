import { useState } from "react";
import { api, fmtDate, planLabel } from "../api";
import { Card, Chip, Kpi, Page, Status, useAction, useApp, useCap, askText } from "../ui";

export function VerdictsPage({ executionId }: { executionId: number | null }) {
  const { projectId, can } = useApp();
  const { busy, run } = useAction();
  const ex = useCap<any[]>("executions.list", { project_id: projectId, limit: 30 }, { deps: [projectId] });
  // sem escolha: a última execução concluída (uma interrompida não tem parecer)
  const eid = executionId ?? (ex.data ?? []).find(e => !["queued", "running", "aborted"].includes(e.status))?.id ?? ex.data?.[0]?.id ?? null;
  const v = useCap(eid ? "verdicts.list" : null, { execution_id: eid }, { poll: 4000, deps: [eid] });
  const [sel, setSel] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const items: any[] = v.data?.items ?? [];
  const cur = items.find(i => i.case_code === sel) ?? items[0];
  const contest = async (decision: string) => {
    const r = await run(() => api.cap("verdicts.contest", { case_run_id: cur.case_run_id, decision, reason }), "Registrado. A IA reanalisou e, se necessário, ajustou e reexecutou.");
    if (r) { setReason(""); v.reload(); }
  };
  return <Page kicker="Aceitação" title="Parecer da IA e contestação" sub="A IA julga cada resultado e anota o motivo. Se você discordar, ela reanalisa, ajusta o script ou o agente e reexecuta."
    actions={<select value={eid ?? ""} onChange={e => location.hash = `#/parecer/${e.target.value}`} style={{ width: 280 }} aria-label="Execução">
      {(ex.data ?? []).map(e => <option key={e.id} value={e.id}>{e.code} · {planLabel(e.plan, e.version)} · {e.status}</option>)}</select>}>
    <section className="grid g5">
      <Kpi label="Aceitável" value={v.data?.counts.acceptable ?? 0} tone="var(--ok)" />
      <Kpi label="Não aceitável" value={v.data?.counts.not_acceptable ?? 0} tone="var(--bad)" />
      <Kpi label="IA em dúvida" value={v.data?.counts.uncertain ?? 0} tone="var(--warn)" />
      <Kpi label="Contestados" value={v.data?.counts.contested ?? 0} />
      <Kpi label="Acerto da IA (30 dias)" value={v.data?.ai_accuracy_30d != null ? `${Math.round(v.data.ai_accuracy_30d * 100)}%` : "—"} />
    </section>
    <div className="row">
      <Card title="Pareceres" style={{ flex: "1 1 300px" }}>
        <div className="tree">{items.map(i => <div key={i.case_code} className={cur?.case_code === i.case_code ? "on" : ""} onClick={() => setSel(i.case_code)}>
          <span>{i.case_code}</span><span className="inline"><Status s={i.ai_decision} label={`IA: ${i.ai_decision === "acceptable" ? "aceitável" : i.ai_decision === "uncertain" ? "dúvida" : "não aceitável"}`} />
            {i.contested && <Chip kind="bad">contestado</Chip>}</span></div>)}
          {!items.length && <span className="sub">Sem pareceres para esta execução.</span>}</div>
      </Card>
      {cur && <Card title={`${cur.case_code} · histórico do parecer`} style={{ flex: "2 1 460px" }}>
        <div className="stack">
          {cur.history.map((h: any) => <div key={h.id} style={{ display: "grid", gridTemplateColumns: "34px 1fr", gap: 12 }}>
            <div style={{ width: 30, height: 30, borderRadius: 15, background: h.author === "ai" ? "var(--accent)" : "#334155", color: "#fff", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 11, fontWeight: 700 }}>{h.author === "ai" ? "IA" : (h.user_name ?? "U").slice(0, 2).toUpperCase()}</div>
            <div><div className="inline"><b>{h.author === "ai" ? (h.supersedes_id ? "Reanálise da IA" : "Parecer da IA") : `${h.user_name} marcou`}</b><Status s={h.decision} />
              {h.confidence != null && <Chip>confiança {h.confidence.toFixed(2)}</Chip>}<span className="sub" style={{ margin: 0 }}>{fmtDate(h.created_at)}</span></div>
              <p style={{ margin: "6px 0 0" }}>{h.rationale}</p></div></div>)}
          {cur.adjustments.map((a: any) => <div key={a.id} className="msg info"><b>Ajuste aplicado ({a.target}):</b> {a.description}{a.diff && <pre className="mono" style={{ margin: "6px 0 0" }}>{a.diff}</pre>}
            {a.rerun_code && <div>Reexecutado em <a href={`#/execucoes/${a.rerun_execution_id}`}>{a.rerun_code}</a>: <Status s={a.rerun_status} /></div>}</div>)}
          {can("verdicts.write") && <div className="stack" style={{ borderTop: "1px solid var(--line)", paddingTop: 12 }}>
            <label className="f">Discordar ou complementar (explique o critério; use aspas para textos que devem aparecer)
              <textarea rows={2} value={reason} onChange={e => setReason(e.target.value)} placeholder='O histórico precisa mostrar "Centro de custo" (RN-31)' /></label>
            <div className="inline"><button className="btn danger" disabled={busy || !reason} onClick={() => contest("not_acceptable")}>Não aceitável</button>
              <button className="btn" disabled={busy || !reason} onClick={() => contest("acceptable")}>Aceitável</button></div></div>}
        </div>
      </Card>}
      <Card title="Regras de aceitação aprendidas" style={{ flex: "1 1 280px" }}>
        <p className="sub" style={{ marginTop: 0 }}>Usadas nos próximos pareceres deste projeto.</p>
        <div className="stack">{(v.data?.rules ?? []).map((r: any) => <div key={r.id} className="msg nt"><b>{r.text}</b><div className="sub" style={{ margin: 0 }}>{r.origin} · {fmtDate(r.created_at)}</div>
          <button className="btn sm" style={{ marginTop: 6 }} onClick={async () => { await run(() => api.cap("rules.update", { rule_id: r.id, active: false }), "Regra desativada"); v.reload(); }}>Desativar</button></div>)}</div>
      </Card>
    </div>
  </Page>;
}

export function GatesPage() {
  const { projectId, has, can } = useApp();
  const { run } = useAction();
  const g = useCap<any[]>(has("quality_gate") ? "gates.list" : null, { project_id: projectId }, { poll: 8000, deps: [projectId] });
  const [sel, setSel] = useState<any>(null);
  const ex = useCap<any[]>("executions.list", { project_id: projectId, limit: 30 }, { deps: [projectId] });
  const done = (ex.data ?? []).filter(e => !["queued", "running", "aborted"].includes(e.status));
  const [form, setForm] = useState<{ execution_id: string; ref_kind: string; ref_key: string }>({ execution_id: "", ref_kind: "release", ref_key: "" });
  const evalNow = async () => {
    const e = done.find(x => String(x.id) === (form.execution_id || String(done[0]?.id)));
    if (!e) return;
    const r = await run(() => api.cap("gates.evaluate", { project_id: e.project_id ?? projectId, ref_kind: form.ref_kind,
      ref_key: form.ref_key || e.build_label || e.code, execution_id: e.id }), "Entrega avaliada");
    if (r) { await g.reload(); setSel(null); }
  };
  if (!has("quality_gate")) return <Page title="Validação de entrega"><div className="msg warn">Módulo “Validação de entrega” não liberado na licença.</div></Page>;
  const cur = sel ?? g.data?.[0];
  const crit = (cur?.criteria ?? []).filter((c: any) => c.code !== "ac_detail" && c.code !== "override");
  const acs = (cur?.criteria ?? []).find((c: any) => c.code === "ac_detail")?.items ?? [];
  return <Page kicker="Gate de qualidade" title="Validação de entrega" sub="PR, história, release ou versão de processo: o app responde se a entrega funciona e está aceitável — e por quê.">
    <Card title="Avaliar uma entrega">
      <div className="grid g4" style={{ alignItems: "end" }}>
        <label className="f">Execução que valida a entrega<select value={form.execution_id || String(done[0]?.id ?? "")} onChange={e => setForm({ ...form, execution_id: e.target.value })}>
          {done.map(e => <option key={e.id} value={e.id}>{e.code} · {planLabel(e.plan, e.version)} · {e.status}{e.build_label ? ` · ${e.build_label}` : ""}</option>)}</select></label>
        <label className="f">Tipo de entrega<select value={form.ref_kind} onChange={e => setForm({ ...form, ref_kind: e.target.value })}>
          <option value="release">Release / versão do app</option><option value="story">História (critérios de aceite)</option>
          <option value="pull_request">Pull request</option><option value="bpm_version">Versão do processo BPM</option></select></label>
        <label className="f">Referência (versão, nº da história ou do PR)<input value={form.ref_key} onChange={e => setForm({ ...form, ref_key: e.target.value })}
          placeholder={done.find(x => String(x.id) === form.execution_id)?.build_label || done[0]?.build_label || "ex.: 4.2.18"} /></label>
        <button className="btn p" disabled={!done.length} onClick={evalNow}>Avaliar entrega</button>
      </div>
      {!done.length && <div className="sub">Rode uma execução do plano primeiro; a entrega é julgada pelo resultado dela.</div>}
    </Card>
    <div className="row">
      <Card title="Entregas avaliadas" style={{ flex: "1 1 320px" }}>
        <div className="tree">{(g.data ?? []).map(x => <div key={x.id} className={cur?.id === x.id ? "on" : ""} onClick={() => setSel(x)}>
          <span>{x.ref_kind === "pull_request" ? `PR #${x.ref_key}` : x.ref_kind === "story" ? `História ${x.ref_key}` : `${x.ref_kind} ${x.ref_key}`}<br /><span className="sub mono">{x.execution_code} · {fmtDate(x.created_at)}</span></span>
          <Status s={x.verdict} /></div>)}
          {!g.data?.length && <span className="sub">Nenhuma entrega avaliada ainda. Use “Avaliar uma entrega” acima; webhooks de PR também avaliam automaticamente.</span>}</div>
      </Card>
      {cur && <div className="stack" style={{ flex: "3 1 560px" }}>
        <div className={`msg ${cur.verdict === "acceptable" || cur.verdict === "acceptable_with_caveat" ? "ok" : cur.verdict === "pending" ? "warn" : "bad"}`} style={{ fontSize: 15 }}>
          <b>{cur.verdict === "acceptable" ? "Aceitável" : cur.verdict === "acceptable_with_caveat" ? "Aceito com ressalva" : cur.verdict === "pending" ? "Pendente de revisão" : "Ainda não aceitável"}</b>
          {" · "}{crit.filter((c: any) => c.status === "blocking").length} critério(s) bloqueante(s)</div>
        <div className="grid g5">{crit.map((c: any) => <div key={c.code} className="card pad"><Status s={c.status} /><div style={{ fontWeight: 600, marginTop: 6 }}>{c.label}</div><div className="sub">{c.detail || "—"}</div></div>)}</div>
        <Card title="Critérios e requisitos">
          <table><thead><tr><th>Critério</th><th>Testes</th><th>Resultado</th></tr></thead><tbody>
            {acs.map((a: any) => <tr key={a.code}><td><b>{a.code}</b> {a.text}</td><td className="mono">{a.cases.join(", ") || "—"}</td><td><Status s={a.status} /></td></tr>)}
            {!acs.length && <tr><td colSpan={3} className="sub">Sem critérios nem requisitos vinculados aos casos desta execução.</td></tr>}</tbody></table>
        </Card>
        {can("gates.override") && cur.verdict !== "acceptable" && <button className="btn" style={{ alignSelf: "flex-start" }} onClick={async () => {
          const reason = await askText({ title: "Aprovar com ressalva", label: "Motivo (fica registrado na auditoria)", multiline: true, ok: "Aprovar com ressalva" }); if (reason) { await run(() => api.cap("gates.override", { gate_id: cur.id, reason }), "Aprovado com ressalva"); g.reload(); setSel(null); }
        }}>Aprovar com ressalva</button>}
      </div>}
    </div>
  </Page>;
}
