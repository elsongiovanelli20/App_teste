// Assistente: conversa sobre tudo o que o Provixa.IA fez (execuções, falhas, status, economia, como ele funciona) e o
// fluxo guiado "Testar um app novo", que faz as perguntas certas e monta projeto, escopo, briefing, PDD/SDD e plano.
// A senha do app nunca passa pelo chat: é pedida num formulário que grava direto no cofre.
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { Card, Chip, Icon, Page, Tabs, useAction, useApp } from "../ui";

type Msg = { who: "me" | "ai"; text: string; provider?: string; grounded?: boolean; suggestions?: string[] };

export function AssistantPage({ mode }: { mode?: string }) {
  const [tab, setTab] = useState(mode === "novo" ? "novo" : "chat");
  useEffect(() => { setTab(mode === "novo" ? "novo" : "chat"); }, [mode]);
  return <Page kicker="Assistente" title={tab === "novo" ? "Testar um app novo" : "Pergunte ao Provixa.IA"}
    sub={tab === "novo" ? "Respondo algumas perguntas com você e monto o projeto, o escopo, o briefing, o PDD/SDD e o plano de testes. A aprovação do plano continua sua."
      : "Sobre execuções, falhas, status, o que mudou entre versões, economia de IA ou como o próprio Provixa.IA funciona. As respostas citam só o que existe nos dados."}>
    <Tabs value={tab} onChange={t => { location.hash = t === "novo" ? "#/assistente/novo" : "#/assistente"; }} tabs={[["chat", "Conversa", "spark"], ["novo", "Testar um app novo", "plus"]]} />
    <div style={{ marginTop: 16 }}>{tab === "chat" ? <Chat /> : <Onboarding />}</div>
  </Page>;
}

function Chat() {
  const { projectId, projects } = useApp();
  const [scope, setScope] = useState<"projeto" | "geral">(projectId ? "projeto" : "geral");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const log = useRef<HTMLDivElement>(null);
  const proj = projects.find(p => p.id === projectId);
  useEffect(() => { log.current?.scrollTo({ top: log.current.scrollHeight, behavior: "smooth" }); }, [msgs, busy]);
  const ask = async (text: string) => {
    const t = text.trim(); if (!t || busy) return;
    const history = msgs.slice(-6).map(m => ({ role: m.who === "me" ? "user" : "assistant", content: m.text.slice(0, 1500) }));
    setMsgs(m => [...m, { who: "me", text: t }]); setQ(""); setBusy(true);
    try {
      const r: any = await api.cap("assistant.ask", { question: t, project_id: scope === "projeto" ? projectId : null, history });
      setMsgs(m => [...m, { who: "ai", text: r.answer, provider: r.provider, grounded: r.grounded, suggestions: r.suggestions }]);
    } catch (e: any) { setMsgs(m => [...m, { who: "ai", text: `Não consegui responder agora: ${e.message ?? e}` }]); }
    finally { setBusy(false); }
  };
  const start = scope === "projeto" ? ["Qual o status das execuções?", "O que o Provixa.IA fez neste projeto?", "Quais casos estão instáveis?", "Resuma os defeitos do produto"]
    : ["Qual o status das execuções?", "Como funciona a economia de IA?", "Como testar um app novo?", "Como o Provixa.IA evita alucinação?"];
  const last = [...msgs].reverse().find(m => m.who === "ai" && m.suggestions?.length);
  return <div className="stack">
    <div className="inline" style={{ justifyContent: "space-between" }}>
      <div className="seg" role="group" aria-label="Contexto da conversa">
        <button className={scope === "projeto" ? "on" : ""} aria-pressed={scope === "projeto"} disabled={!projectId} onClick={() => setScope("projeto")}>Projeto {proj ? proj.name : ""}</button>
        <button className={scope === "geral" ? "on" : ""} aria-pressed={scope === "geral"} onClick={() => setScope("geral")}>Todos os projetos e o app</button></div>
      {msgs.length > 0 && <button className="btn sm ghost" onClick={() => setMsgs([])}>Nova conversa</button>}</div>
    <div className="chat">
      <div className="chat-log" ref={log} aria-live="polite">
        {!msgs.length && <div className="stack" style={{ margin: "auto", maxWidth: 560, textAlign: "center", alignItems: "center" }}>
          <Icon name="spark" size={28} /><b>Como posso ajudar?</b>
          <span className="sub">Respostas a partir dos dados reais do Provixa.IA. Quando não houver dado, eu digo que não sei — não invento caso, endpoint ou número.</span>
          <div className="sugg" style={{ justifyContent: "center" }}>{start.map(s => <button key={s} onClick={() => ask(s)}>{s}</button>)}</div></div>}
        {msgs.map((m, i) => <div key={i} className={`bubble ${m.who}`}>{m.text}
          {m.who === "ai" && m.provider && <div className="meta"><Chip kind={m.provider === "heuristic" || m.provider === "status" ? "nt" : "info"}>{m.provider === "heuristic" ? "resposta direta dos dados (sem IA)" : m.provider === "status" ? "status ao vivo" : `IA: ${m.provider}`}</Chip>
            {m.grounded === false && <Chip kind="warn">contém citação não verificada nos dados</Chip>}</div>}</div>)}
        {busy && <div className="bubble ai"><span className="spin" /> pensando…</div>}
      </div>
      <form className="chat-in" onSubmit={e => { e.preventDefault(); ask(q); }}>
        <div className="stack" style={{ flex: 1, gap: 8 }}>
          {last && !busy && <div className="sugg">{last.suggestions!.map(s => <button type="button" key={s} onClick={() => ask(s)}>{s}</button>)}</div>}
          <textarea value={q} onChange={e => setQ(e.target.value)} placeholder="Pergunte algo… (Enter envia, Shift+Enter quebra a linha)" aria-label="Pergunta"
            onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(q); } }} /></div>
        <button className="btn p" disabled={busy || !q.trim()} aria-label="Enviar"><Icon name="send" />Enviar</button>
      </form>
    </div>
  </div>;
}

// ---------- fluxo guiado ----------
function Onboarding() {
  const { reloadProjects, setProjectId } = useApp();
  const { busy, run } = useAction();
  const [answers, setAnswers] = useState<Record<string, any>>({});
  const [state, setState] = useState<any>(null);
  const [val, setVal] = useState<any>("");
  const [result, setResult] = useState<any>(null);
  const load = async (a: Record<string, any>, qid?: string, ans?: any) => {
    const r: any = await run(() => api.cap("onboarding.next", { answers: a, question_id: qid ?? null, answer: ans ?? null }));
    if (r) { setState(r); setAnswers(r.answers); setVal(r.question?.default ?? ""); }
  };
  useEffect(() => { load({}); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);
  if (result) return <OnboardingDone r={result} />;
  if (!state) return <div className="empty"><span className="spin" /></div>;
  const q = state.question;
  const back = () => {
    const keys = Object.keys(answers); if (!keys.length) return;
    const a = { ...answers }; const last = keys[keys.length - 1]; const prev = a[last]; delete a[last];
    load(a).then(() => setVal(prev ?? ""));
  };
  const LABEL: Record<string, string> = {};
  return <div className="row">
    <Card style={{ flex: "2 1 560px" }}>
      {q ? <div className="wizard">
        <div className="inline" style={{ justifyContent: "space-between" }}><span className="lbl">Pergunta {q.progress.answered + 1} de {q.progress.total}</span>
          {Object.keys(answers).length > 0 && <button className="btn sm ghost" disabled={busy} onClick={back}>← Voltar</button>}</div>
        <div className="progress"><i style={{ width: `${(q.progress.answered / q.progress.total) * 100}%` }} /></div>
        <div className="q">{q.q}</div>
        {q.note && <div className="msg info">{q.note}</div>}
        {q.type === "choice" && <div className="opts">{q.options.map(([k, l]: [string, string]) => <button key={k} className={val === k ? "on" : ""} disabled={busy}
          onClick={() => load(answers, q.id, k)}>{l}</button>)}</div>}
        {["text", "url"].includes(q.type) && <form onSubmit={e => { e.preventDefault(); load(answers, q.id, val); }} className="inline">
          <input autoFocus className={q.type === "url" || q.id === "key" ? "mono" : ""} style={{ flex: 1, minWidth: 260 }} value={val} placeholder={q.placeholder ?? ""} onChange={e => setVal(e.target.value)} aria-label={q.q} />
          <button className="btn p" disabled={busy || (!q.optional && !String(val).trim())}>Continuar</button>
          {q.optional && <button type="button" className="btn ghost" disabled={busy} onClick={() => load(answers, q.id, "")}>Pular</button>}</form>}
        {q.type === "textarea" && <div className="stack">
          <textarea autoFocus rows={6} value={val} placeholder={q.placeholder ?? ""} onChange={e => setVal(e.target.value)} aria-label={q.q} />
          <div className="inline" style={{ justifyContent: "flex-end" }}>{q.optional && <button className="btn ghost" disabled={busy} onClick={() => load(answers, q.id, "")}>Pular</button>}
            <button className="btn p" disabled={busy || (!q.optional && !String(val).trim())} onClick={() => load(answers, q.id, val)}>Continuar</button></div></div>}
        {q.type === "upload" && <div className="stack">
          <div className="sub" style={{ margin: 0 }}>Os documentos são enviados na aba “Fontes, PDD e SDD” do projeto, logo depois de criado — aceito PDF, Word, Excel, imagens, vídeos e BPMN.</div>
          <div className="opts"><button disabled={busy} onClick={() => load(answers, q.id, "depois")}>Tenho documentos — envio depois de criar<div className="sub" style={{ fontWeight: 400 }}>vou te levar direto para lá</div></button>
            <button disabled={busy} onClick={() => load(answers, q.id, "")}>Não tenho<div className="sub" style={{ fontWeight: 400 }}>o PDD/SDD é gerado a partir das telas</div></button></div></div>}
      </div> : <div className="wizard">
        <div className="q">Confere o resumo antes de eu criar tudo?</div>
        <ul className="olist">{(state.summary ?? []).map((l: string) => <li key={l}>{l}</li>)}</ul>
        <div className="msg info">Vou criar o projeto e o ambiente, salvar o escopo e um briefing com o caminho feliz e as regras, iniciar o mapeamento das telas,
          gerar o PDD e o SDD (com fluxogramas e arquitetura) e o plano de testes para você revisar. Nada é executado sem sua aprovação.</div>
        <div className="inline" style={{ justifyContent: "space-between" }}><button className="btn ghost" disabled={busy} onClick={back}>← Corrigir</button>
          <button className="btn p" disabled={busy} onClick={async () => {
            const r: any = await run(() => api.cap("onboarding.finish", { answers, start: true }), "Projeto criado");
            if (r) { reloadProjects(); setProjectId(r.project_id); setResult({ ...r, answers }); }
          }}>{busy ? <><span className="spin" />Criando…</> : "Criar projeto e preparar o teste"}</button></div>
      </div>}
    </Card>
    <Card title="Até agora" style={{ flex: "1 1 300px" }}>
      <div className="wizard"><div className="hist">{Object.entries(answers).filter(([, v]) => v !== "" && v != null).map(([k, v]) =>
        <div key={k}><b>{LABEL[k] ?? k.replace(/_/g, " ")}:</b> {String(v).split("\n")[0]}{String(v).includes("\n") ? ` (+${String(v).split("\n").length - 1} linha(s))` : ""}</div>)}
        {!Object.keys(answers).length && <span>As respostas aparecem aqui.</span>}</div></div>
      <div className="sub">Usuário e senha do app não são perguntados aqui: no fim abro um campo seguro que grava direto no cofre.</div>
    </Card>
  </div>;
}

function OnboardingDone({ r }: { r: any }) {
  const { busy, run } = useAction();
  const [cred, setCred] = useState({ user: "", pw: "" });
  const [saved, setSaved] = useState(false);
  const credPending = r.pending.find((p: any) => p.action === "credential");
  return <div className="row">
    <Card title="Pronto: o teste está sendo preparado" style={{ flex: "2 1 520px" }}>
      <ul className="donelist">{r.done.map((d: any) => <li key={d.step} className={d.warn ? "warn" : ""}><span><b>{d.step}</b>{d.detail && <span className="sub"> · {d.detail}</span>}
        {d.link && <> · <a href={d.link}>abrir</a></>}</span></li>)}</ul>
      <div className="msg info" style={{ marginTop: 12 }}><b>Próximo passo:</b> {r.next}</div>
      <div className="inline" style={{ marginTop: 12 }}><a className="btn p" href={`#/projetos/${r.project_id}`}><Icon name="folder" />Abrir o projeto</a>
        <a className="btn" href={`#/projetos/${r.project_id}/planos`}>Ver o plano</a>
        {r.answers?.docs === "depois" && <a className="btn" href={`#/projetos/${r.project_id}/fontes`}><Icon name="upload" />Enviar documentos</a>}</div>
    </Card>
    <div className="stack" style={{ flex: "1 1 340px" }}>
      {credPending && <Card title="Acesso ao app (seguro)">
        {saved ? <div className="msg ok">✓ Credencial guardada no cofre. Nos passos, use {"{{usuario}}"} e {"{{senha}}"}.</div> : <div className="stack">
          <div className="sub" style={{ margin: 0 }}>Vai direto para o cofre (AES-256-GCM). Não aparece em plano, código, log, print ou relatório.</div>
          <label className="f">Usuário<input value={cred.user} autoComplete="off" onChange={e => setCred({ ...cred, user: e.target.value })} /></label>
          <label className="f">Senha<input type="password" value={cred.pw} autoComplete="new-password" onChange={e => setCred({ ...cred, pw: e.target.value })} /></label>
          <button className="btn p" disabled={busy || !cred.user.trim() || !cred.pw} onClick={async () => {
            if (await run(() => api.cap("environments.set_credential", { environment_id: credPending.environment_id, user: cred.user, password: cred.pw }), "Credencial guardada no cofre")) { setCred({ user: "", pw: "" }); setSaved(true); }
          }}>Guardar no cofre</button></div>}
      </Card>}
      {r.pending.filter((p: any) => p.action !== "credential").map((p: any) => <div key={p.action} className="msg warn">{p.text}
        {p.action === "database" && <> <a href={`#/projetos/${r.project_id}/ambientes`}>Configurar agora</a></>}
        {p.action === "docs" && <> <a href={`#/projetos/${r.project_id}/fontes`}>Abrir fontes</a></>}</div>)}
    </div>
  </div>;
}
