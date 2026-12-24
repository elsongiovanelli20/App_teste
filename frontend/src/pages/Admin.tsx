import { useEffect, useState } from "react";
import { AiWizard } from "./AiWizard";
import { api, fmtDate, fmtDay } from "../api";
import { IntegrationsPage } from "./Integrations";
import { Card, Chip, ExportButtons, Icon, IconName, InPanel, Kpi, Modal, Page, PasswordInput, Status, Tabs, useAction, useApp, useCap } from "../ui";

function JsonGroup({ title, k, value, onSave, fields }: { title: string; k: string; value: any; onSave: (k: string, v: any) => void; fields: [string, string, string][] }) {
  const [v, setV] = useState<any>(value ?? {});
  useEffect(() => setV(value ?? {}), [value]);
  return <Card title={title}><div className="stack">
    {fields.map(([f, label, type]) => type === "bool"
      ? <label key={f} className="inline" style={{ justifyContent: "space-between", fontSize: 13 }}>{label}<input type="checkbox" checked={!!v[f]} onChange={e => setV({ ...v, [f]: e.target.checked })} /></label>
      : <label key={f} className="f">{label}<input className={type === "mono" ? "mono" : ""} type={type === "num" ? "number" : "text"} value={v[f] ?? ""}
        onChange={e => setV({ ...v, [f]: type === "num" ? Number(e.target.value) : e.target.value })} /></label>)}
    <button className="btn p" style={{ alignSelf: "flex-start" }} onClick={() => onSave(k, v)}>Salvar</button></div></Card>;
}

// Cadastro da máquina de execução + comando de instalação do runner (página e painel)
export function MachineEnroll({ onDone }: { onDone?: () => void }) {
  const { busy, run } = useAction();
  const [newM, setNewM] = useState({ code: "WRK-01", hostname: "", kind: "web", max_slots: 2 });
  const [enroll, setEnroll] = useState<any>(null);
  if (enroll) return <div className="stack">
    <div className="msg ok">Máquina <b>{enroll.code}</b> cadastrada. Copie agora: o token não será exibido de novo.</div>
    <p style={{ margin: 0 }}>Na máquina de execução, abra o PowerShell como administrador e rode:</p>
    <div className="term" style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>{`${enroll.install_cmd} -Server ${location.origin}`}</div>
    <p className="sub" style={{ margin: 0 }}>Ou rode o instalador e marque “Runner”: ele pede o endereço do servidor e este token.</p>
    <div className="inline"><button className="btn" onClick={() => navigator.clipboard?.writeText(`${enroll.install_cmd} -Server ${location.origin}`)}>Copiar comando</button>
      <button className="btn" onClick={() => navigator.clipboard?.writeText(enroll.runner_token)}>Copiar só o token</button>
      <button className="btn ghost" onClick={() => setEnroll(null)}>Cadastrar outra</button></div>
  </div>;
  return <div className="stack">
    <div className="grid g2"><label className="f">Código<input value={newM.code} onChange={e => setNewM({ ...newM, code: e.target.value.toUpperCase() })} /></label>
      <label className="f">Nome do computador<input value={newM.hostname} onChange={e => setNewM({ ...newM, hostname: e.target.value })} placeholder="ex.: QA-NOTE-01" /></label></div>
    <div className="grid g2"><label className="f">Tipo<select value={newM.kind} onChange={e => setNewM({ ...newM, kind: e.target.value })}>
      <option value="web">Web (navegador)</option><option value="desktop">Desktop Windows</option><option value="mixed">Web e desktop</option></select></label>
      <label className="f">Testes em paralelo<input type="number" min={1} max={16} value={newM.max_slots} onChange={e => setNewM({ ...newM, max_slots: Number(e.target.value) })} /></label></div>
    <button className="btn p" style={{ alignSelf: "flex-start" }} disabled={!newM.hostname || busy} onClick={async () => { const r = await run(() => api.cap("machines.enroll", newM)); if (r) { setEnroll(r); onDone?.(); } }}>Cadastrar e gerar token</button>
  </div>;
}

// Motor dos agentes de execução: embutido ou PicoClaw (opcional, instalado na máquina de execução)
function AgentEngineCard({ value, onSave }: { value: any; onSave: (k: string, v: any) => void }) {
  const { has } = useApp();
  const [v, setV] = useState<any>(value ?? {});
  useEffect(() => setV(value ?? {}), [value]);
  if (!has("agents")) return null;
  const words = Array.isArray(v.approval_for) ? v.approval_for.join(", ") : v.approval_for ?? "";
  const opt = (k: string, t: string, d: string) => <label key={k} className={`kind ${v.engine === k || (!v.engine && k === "auto") ? "on" : ""}`} style={{ flexDirection: "row", gap: 10 }}>
    <input type="radio" name="engine" checked={(v.engine ?? "auto") === k} onChange={() => setV({ ...v, engine: k })} /><span><b>{t}</b><br /><span>{d}</span></span></label>;
  return <Card title="Agentes de execução" actions={<span className="sub" style={{ margin: 0 }}>Quem dirige os casos em modo agente</span>}>
    <div className="stack">
      <div className="kinds" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))" }}>
        {opt("auto", "Automático (recomendado)", "O app decide por caso: script quando há passos do plano; agente embutido para passos em texto livre; FreeFall quando o caso pede algo visual (arrastar, canvas, assinatura) ou quando a automação não consegue agir na tela. Nunca troca de motor por falha do produto, e o motivo de cada escolha fica no caso.")}
        {opt("builtin", "Embutido", "Interpreta os passos em português e pede à IA do servidor só o que não entender. Usa a rota “Agentes de execução” acima, com mascaramento e orçamento.")}
        {opt("freefall", "FreeFall (opcional)", "Agente de tela: vê a imagem da página e age por mouse e teclado, como uma pessoa. Bom para telas que não se descrevem bem por texto (canvas, componentes sem rótulo). Precisa do FreeFall instalado na máquina de execução.")}
        {opt("picoclaw", "PicoClaw (opcional)", "Agente externo, para casos abertos e com muitos passos. Precisa do picoclaw instalado na máquina de execução e com provedor de IA próprio. Mesmos limites e aprovações.")}
      </div>
      {(v.engine === "freefall" || (v.engine ?? "auto") === "auto") && <div className="stack">
        {(v.engine ?? "auto") === "auto" && <div className="sub" style={{ margin: 0 }}>FreeFall usado pelo modo automático quando instalado na máquina de execução (nunca em ambiente de produção com provedor em nuvem):</div>}
        <div className="msg warn">O FreeFall envia a IMAGEM da tela do navegador do teste ao modelo escolhido (o mascaramento de texto do Provixa não
          se aplica a imagens). Use em ambientes com dados fictícios ou aponte para um modelo local (Ollama). Senhas nunca vão: o modelo vê só {"{{senha}}"}.</div>
        <div className="grid g3">
          <label className="f">Provedor (código em Motor de IA)<input value={v.freefall?.provider ?? "openai"} onChange={e => setV({ ...v, freefall: { ...v.freefall, provider: e.target.value } })} /></label>
          <label className="f">Modelo com visão<input value={v.freefall?.model ?? ""} placeholder="gpt-4.1-mini" onChange={e => setV({ ...v, freefall: { ...v.freefall, model: e.target.value } })} /></label>
          <label className="f">Turnos máximos por caso<input type="number" min={1} max={60} value={v.freefall?.max_turns ?? 15} onChange={e => setV({ ...v, freefall: { ...v.freefall, max_turns: Number(e.target.value) } })} /></label>
        </div>
        <label className="f">Quem executa as ações<select value={v.freefall?.executor ?? "playwright"} onChange={e => setV({ ...v, freefall: { ...v.freefall, executor: e.target.value } })}>
          <option value="playwright">Mouse e teclado do navegador de teste (não usa o seu cursor)</option>
          <option value="os">Mouse e teclado REAIS do Windows (para apps em que o Playwright não serve; a máquina fica ocupada)</option></select></label>
      </div>}
      {v.engine === "picoclaw" && <div className="msg warn">O PicoClaw usa a IA configurada nele (fora do roteamento, do mascaramento e do orçamento do Provixa). Para dados sensíveis, aponte-o para um modelo local.</div>}
      <div className="grid g3">
        <label className="f">Tempo máximo por caso (min)<input type="number" min={1} max={240} value={v.max_minutes ?? 45} onChange={e => setV({ ...v, max_minutes: Number(e.target.value) })} /></label>
        <label className="f">Ações por passo<input type="number" min={1} max={100} value={v.max_actions_per_step ?? 25} onChange={e => setV({ ...v, max_actions_per_step: Number(e.target.value) })} /></label>
        <label className="f">Ações por caso<input type="number" min={1} max={2000} value={v.max_actions_total ?? 200} onChange={e => setV({ ...v, max_actions_total: Number(e.target.value) })} /></label>
      </div>
      <label className="f">Palavras que exigem aprovação humana ao clicar (além de enviar, excluir, pagar, transferir…)
        <input value={words} onChange={e => setV({ ...v, approval_for: e.target.value })} placeholder="finalizar, liquidar, estornar" /></label>
      <button className="btn p" style={{ alignSelf: "flex-start" }} onClick={() => onSave("agents", v)}>Salvar</button>
    </div>
  </Card>;
}

// Configurações: um único menu, com abas (geral, IA, máquinas, cofre, usuários, licença)
const CONFIG_TABS: [string, string, IconName, string?][] = [
  ["geral", "Geral e diretórios", "gear", "settings.manage"], ["ia", "Motor de IA", "cpu", "settings.manage"], ["maquinas", "Máquinas", "server", "machines.manage"],
  ["cofre", "Cofre", "lock", "settings.manage"], ["integracoes", "Integrações", "bell", "settings.manage"],
  ["usuarios", "Usuários e acesso", "users", "users.manage"], ["licenca", "Licença", "key", "license.manage"],
];
export function ConfigPage({ section }: { section: string }) {
  const { can } = useApp();
  const tabs = CONFIG_TABS.filter(t => !t[3] || can(t[3]));
  const cur = tabs.find(t => t[0] === section)?.[0] ?? tabs[0]?.[0] ?? "geral";
  const body = cur === "usuarios" ? <UsersPage /> : cur === "licenca" ? <LicensePage /> : cur === "integracoes" ? <IntegrationsPage /> : <SettingsPage section={cur} />;
  return <Page kicker="Administração" title="Configurações" sub="Parametrização da plataforma. Cada aba salva de forma independente.">
    <Tabs tabs={tabs.map(([k, l, ic]) => [k, l, ic])} value={cur} onChange={k => { location.hash = `#/config/${k}`; }} />
    <InPanel.Provider value={true}>{body}</InPanel.Provider>
  </Page>;
}

export function SettingsPage({ section = "geral" }: { section?: string }) {
  const { can, panel } = useApp();
  const { busy, run } = useAction();
  const st = useCap("settings.get");
  const ai = useCap("ai.providers_list");
  const sec = useCap<any[]>(can("settings.manage") ? "secrets.list" : null);
  const ms = useCap<any[]>("machines.list");
  const [test, setTest] = useState<any>(null);
  const [secret, setSecret] = useState({ ref: "cofre://", value: "" });
  const save = async (key: string, value: any) => { await run(() => api.cap("settings.set", { key, value }), "Configuração salva"); st.reload(); };
  const s = st.data ?? {};
  const titles: Record<string, [string, string]> = {
    geral: ["Geral e diretórios", "Onde o app grava fontes, código, logs, evidências e relatórios, e como as execuções se comportam."],
    ia: ["Motor de IA", "Qual IA faz cada tarefa (local, nuvem ou as duas) e o que pode sair da sua rede."],
    maquinas: ["Máquinas de execução", "Computadores que rodam os testes (runners): cadastro, token e instalação."],
    cofre: ["Cofre de segredos", "Senhas, tokens e chaves usados pelos testes e integrações. Os valores nunca voltam pela API."],
  };
  const [title, sub] = titles[section] ?? titles.geral;
  return <Page kicker="Configurações" title={title} sub={sub}>
    {section === "geral" && <div className="row">
      <div className="stack" style={{ flex: "3 1 520px" }}>
        <Card title="Diretório raiz">
          <p className="sub" style={{ marginTop: 0 }}>O app cria e mantém a estrutura de pastas para fontes, mapeamento, planos, código, logs, prints de evidência e relatórios.</p>
          <JsonGroup title="Caminhos" k="paths" value={s.paths} onSave={save} fields={[["root", "Caminho raiz (local ou compartilhamento de rede)", "mono"], ["execution_dir_pattern", "Padrão da pasta de execução", "mono"]]} />
          <div className="inline" style={{ marginTop: 10 }}><button className="btn" disabled={busy} onClick={async () => setTest(await run(() => api.cap("settings.test_root")))}>Testar gravação</button>
            {test && <span className={`chip ${test.ok ? "ok" : "bad"}`}>{test.ok ? `Gravação ok · ${test.free_gb} GB livres · conta ${test.account}` : test.error}</span>}</div>
          <pre className="term" style={{ marginTop: 12 }}>{`${s.paths?.root ?? "C:\\TestPilot"}\\
└─ {projeto}\\
   ├─ fontes\\            documentos, vídeos, prints enviados
   ├─ repositorio-git\\   clone somente leitura + análises
   ├─ mapeamento\\        objetos, âncoras OCR, capturas
   ├─ planos\\ · codigo\\{plano}\\v{n}\\   scripts Python gerados
   └─ execucoes\\{data}_{execucao}\\
      ├─ logs\\  ├─ evidencias\\{caso}\\  └─ relatorios\\`}</pre>
        </Card>
      </div>
      <div className="stack" style={{ flex: "2 1 340px" }}>
        <JsonGroup title="Evidências" k="evidence" value={s.evidence} onSave={save} fields={[["screenshot_every_step", "Print a cada passo", "bool"], ["video", "Gravar vídeo", "bool"], ["visual_diff", "Diff visual com o build anterior", "bool"],
          ["mask_sensitive", "Mascarar dados sensíveis nos prints", "bool"], ["retention_days", "Manter evidências por (dias)", "num"]]} />
        <JsonGroup title="Execução" k="execution" value={s.execution} onSave={save} fields={[["parallel", "Execuções em paralelo", "num"], ["step_timeout_s", "Tempo limite por passo (s)", "num"], ["retries", "Tentativas antes de falhar", "num"]]} />
      </div>
    </div>}
    {section === "ia" && <div className="stack">
        <Card title="Motor de IA" actions={<span className="sub">Local, nuvem ou os dois · uma IA por tarefa</span>}>
          <div className="grid g3">{(ai.data?.providers ?? []).map((p: any) => <div key={p.code} className="card pad stack" style={{ borderColor: p.enabled ? "var(--accent)" : undefined }}>
            <b>{p.display}</b><span className="sub" style={{ margin: 0 }}>{p.is_cloud ? "nuvem" : "local"} · {p.secret_ref ?? "sem chave"}</span>
            <span className="mono" style={{ fontSize: 11, wordBreak: "break-all" }}>{p.base_url ?? "—"}</span>
            <span className="inline"><Status s={p.enabled ? "active" : "disabled"} label={p.enabled ? "Ligado" : "Desligado"} />
              {p.code !== "heuristico" && <button className="btn sm" onClick={() => panel({ title: `Configurar ${p.display}`, width: "lg", body: <AiWizard existing={p} onDone={() => { ai.reload(); panel(null); }} /> })}>Configurar</button>}</span></div>)}
            <button className="pcard add" onClick={() => panel({ title: "Adicionar provedor de IA", width: "lg", body: <AiWizard onDone={() => { ai.reload(); panel(null); }} /> })}><Icon name="plus" size={22} /><b>Adicionar provedor</b><span>OpenAI, Claude, Gemini, Azure, Ollama…</span></button></div>
          <table style={{ marginTop: 12 }}><thead><tr><th>Tarefa</th><th>Provedor e modelo</th><th>Se falhar, usar</th></tr></thead><tbody>
            {(ai.data?.routes ?? []).map((r: any) => <tr key={r.task}><td>{(({ ingest: "Leitura de documentos e vídeos", mapping_vision: "Mapeamento visual e OCR", code_analysis: "Análise do código-fonte", plan: "Estruturação do plano", codegen: "Geração do código Python", agent: "Agentes de execução", diagnosis: "Diagnóstico de falhas", verdict: "Parecer de aceitação", docs: "PDD e SDD", review: "Revisão de código", report: "Relatórios", assistant: "Assistente" } as any)[r.task] ?? r.task)}</td>
              <td><div className="inline" style={{ gap: 6, flexWrap: "nowrap" }}><select value={r.provider} aria-label="Provedor" onChange={async e => { const pv = (ai.data?.providers ?? []).find((x: any) => x.code === e.target.value); await run(() => api.cap("ai.route_set", { task: r.task, provider: e.target.value, model: pv?.models?.[0] ?? null, fallback: r.fallback, fallback_model: r.fallback_model }), "Rota salva"); ai.reload(); }}>
                {(ai.data?.providers ?? []).filter((p: any) => p.enabled || p.code === r.provider).map((p: any) => <option key={p.code} value={p.code}>{p.display}</option>)}</select>
                {((ai.data?.providers ?? []).find((x: any) => x.code === r.provider)?.models ?? []).length > 0 && <select className="mono" aria-label="Modelo" value={r.model ?? ""} onChange={async e => { await run(() => api.cap("ai.route_set", { task: r.task, provider: r.provider, model: e.target.value || null, fallback: r.fallback, fallback_model: r.fallback_model }), "Modelo salvo"); ai.reload(); }}>
                  {((ai.data?.providers ?? []).find((x: any) => x.code === r.provider)?.models ?? []).map((m: string) => <option key={m} value={m}>{m}</option>)}</select>}</div></td>
              <td><select value={r.fallback ?? ""} onChange={async e => { await run(() => api.cap("ai.route_set", { task: r.task, provider: r.provider, model: r.model, fallback: e.target.value || null }), "Reserva salva"); ai.reload(); }}>
                <option value="">nenhum (usa o heurístico)</option>{(ai.data?.providers ?? []).map((p: any) => <option key={p.code} value={p.code}>{p.display}</option>)}</select></td></tr>)}</tbody></table>
          <div style={{ marginTop: 12 }}><JsonGroup title="Política de dados" k="ai_policy" value={s.ai_policy} onSave={save} fields={[["allow_cloud", "Permitir envio a provedores de nuvem", "bool"], ["mask_pii", "Mascarar CPF, CNPJ, valores e e-mails antes de enviar", "bool"],
            ["confidential_local_only", "Fontes confidenciais: só modelo local", "bool"], ["monthly_budget_cents", "Limite de gasto mensal (centavos)", "num"], ["log_calls", "Registrar cada chamada", "bool"]]} /></div>
        </Card>
    </div>}
    {section === "ia" && <div className="row">
      <div style={{ flex: "1 1 420px" }}><JsonGroup title="Controles anti-alucinação e anti-loop" k="ai_guard" value={s.ai_guard} onSave={save} fields={[["max_calls_per_minute", "Chamadas por minuto (limite)", "num"],
        ["max_tokens_per_day", "Tokens por dia (limite)", "num"], ["max_same_prompt", "Mesma pergunta repetida: bloquear a partir de", "num"], ["same_prompt_window_min", "Janela da repetição (min)", "num"],
        ["breaker_failures", "Falhas seguidas para pausar o provedor", "num"], ["breaker_pause_min", "Pausa do provedor (min)", "num"]]} /></div>
      <div style={{ flex: "1 1 420px" }}><JsonGroup title="Economia de tokens" k="ai_guard" value={s.ai_guard} onSave={save} fields={[["compress_prose", "Comprimir textos longos com LLMLingua-2 (opcional, exige o pacote instalado)", "bool"],
        ["compress_min_chars", "Comprimir só textos acima de (caracteres)", "num"], ["compress_rate", "Taxa de compressão (0,3–0,9)", "num"]]} />
        <div className="sub" style={{ padding: "8px 4px" }}>Sempre ativos, sem perda: codificação compacta dos fatos, cache exato de respostas e execução sem IA quando o script passa limpo. Os resultados aparecem em Análises → IA.</div></div>
    </div>}
    {section === "ia" && <AgentEngineCard value={s.agents} onSave={save} />}
    {section === "cofre" && (can("settings.manage") ? <div style={{ maxWidth: 640 }}>
        {can("settings.manage") && <Card title="Cofre de segredos">
          <p className="sub" style={{ marginTop: 0 }}>AES-256-GCM com chave protegida pelo Windows (DPAPI). Os valores nunca voltam pela API.</p>
          <div className="stack"><input className="mono" value={secret.ref} onChange={e => setSecret({ ...secret, ref: e.target.value })} aria-label="Referência" />
            <input type="password" value={secret.value} onChange={e => setSecret({ ...secret, value: e.target.value })} placeholder="valor" aria-label="Valor" />
            <button className="btn" disabled={!secret.value || secret.ref.length < 10} onClick={async () => { await run(() => api.cap("secrets.put", secret), "Segredo gravado"); setSecret({ ref: "cofre://", value: "" }); sec.reload(); }}>Gravar no cofre</button>
            {(sec.data ?? []).map(x => <div key={x.id} className="inline" style={{ justifyContent: "space-between" }}><span className="mono">{x.ref}</span><span className="sub">{fmtDate(x.rotated_at ?? x.created_at)}</span></div>)}</div>
        </Card>}
    </div> : <div className="msg info">Seu perfil não pode gerenciar o cofre.</div>)}
    {section === "maquinas" && (can("machines.manage") ? <div className="row">
      <Card title="Máquinas cadastradas" style={{ flex: "2 1 480px" }}>
        <table><thead><tr><th>Código</th><th>Computador</th><th>Tipo</th><th>Vagas</th><th>Situação</th><th>Último sinal</th></tr></thead><tbody>
          {(ms.data ?? []).map(m => <tr key={m.id}><td className="mono">{m.code}</td><td>{m.hostname}</td><td>{m.kind}</td><td>{m.max_slots}</td><td><Status s={m.status} /></td><td>{fmtDate(m.last_heartbeat_at)}</td></tr>)}
          {!ms.data?.length && <tr><td colSpan={6} className="empty">Nenhuma máquina. Cadastre ao lado e instale o runner nela.</td></tr>}</tbody></table>
      </Card>
      <Card title="Cadastrar máquina" style={{ flex: "1 1 320px" }}><MachineEnroll onDone={() => ms.reload()} /></Card>
    </div> : <div className="msg info">Seu perfil não pode gerenciar máquinas.</div>)}
  </Page>;
}

export function UsersPage() {
  const { can, me } = useApp();
  const { busy, run } = useAction();
  const users = useCap<any[]>(can("users.manage") ? "users.list" : null);
  const roles = useCap<any[]>(can("users.manage") ? "roles.list" : null);
  const audit = useCap<any[]>(can("audit.read") ? "audit.list" : null, { limit: 60 });
  const pol = useCap(can("users.manage") ? "security.policies_get" : null);
  const [nu, setNu] = useState<any>(null);
  const [chain, setChain] = useState<any>(null);
  const perms = Array.from(new Set((roles.data ?? []).flatMap(r => r.permissions))).sort();
  return <Page kicker="Administração" title="Usuários, perfis e auditoria" actions={<>{can("users.manage") && <button className="btn p" onClick={() => setNu({ email: "", display_name: "", roles: ["analyst"], password: "" })}>+ Novo usuário</button>}</>}>
    <div className="row">
      {can("users.manage") && <Card title="Usuários" style={{ flex: "3 1 520px" }}>
        <div className="scroll"><table><thead><tr><th>Nome</th><th>Perfis</th><th>Login</th><th>MFA</th><th>Último acesso</th><th></th></tr></thead><tbody>
          {(users.data ?? []).map(u => <tr key={u.id}><td><b>{u.display_name}</b><div className="sub" style={{ margin: 0 }}>{u.email}</div></td>
            <td>{u.roles.map((r: string) => <Chip key={r} kind="info">{r}</Chip>)}</td><td>{u.auth_provider}</td><td><Status s={u.mfa_enabled ? "active" : "pending"} label={u.mfa_enabled ? "ativo" : "pendente"} /></td>
            <td>{fmtDate(u.last_login_at)}</td><td className="inline">
              <select aria-label="Perfil" value={u.roles[0] ?? ""} onChange={async e => { await run(() => api.cap("users.set_roles", { user_id: u.id, roles: [e.target.value] }), "Perfil alterado"); users.reload(); }} style={{ width: 120 }}>
                {(roles.data ?? []).map(r => <option key={r.code} value={r.code}>{r.name}</option>)}</select>
              <button className="btn sm" onClick={async () => { await run(() => api.cap("users.set_status", { user_id: u.id, status: u.status === "active" ? "disabled" : "active" })); users.reload(); }}>{u.status === "active" ? "Desativar" : "Ativar"}</button>
              {u.mfa_enabled && u.email !== me.email && <button className="btn sm" title="Aparelho perdido: o usuário configura o MFA de novo no próximo login"
                onClick={async () => { if (confirm(`Redefinir o MFA de ${u.display_name}? As sessões dele serão encerradas.`)) { await run(() => api.cap("users.reset_mfa", { user_id: u.id }), "MFA redefinido"); users.reload(); } }}>Redefinir MFA</button>}</td></tr>)}</tbody></table></div>
      </Card>}
      <div className="stack" style={{ flex: "2 1 340px" }}>
        <Card title="Minha conta">
          <div className="stack"><div>{me.display_name} · {me.email}</div>
            <div className="inline">{me.mfa_enabled ? <Chip kind="ok">MFA ativo</Chip> : <Chip kind="warn">MFA desligado</Chip>}
              <a className="btn sm" href="#/conta">Senha, MFA, sessões e tokens</a></div></div>
        </Card>
        {pol.data && <Card title="Políticas de segurança"><div className="stack" style={{ fontSize: 13 }}>
          {[["mfa_required", "MFA obrigatório"], ["session_idle_minutes", "Sessão expira sem uso (min)"], ["lockout_attempts", "Bloqueio após tentativas"], ["lockout_minutes", "Tempo de bloqueio (min)"], ["password_min_length", "Tamanho mínimo da senha"]].map(([k, l]) =>
            <div key={k} className="inline" style={{ justifyContent: "space-between" }}><span>{l}</span>{typeof pol.data[k] === "boolean"
              ? <input type="checkbox" checked={pol.data[k]} onChange={async e => { await run(() => api.cap("security.policies_set", { policies: { [k]: e.target.checked } }), "Política salva"); pol.reload(); }} />
              : <input type="number" style={{ width: 80 }} defaultValue={pol.data[k]} onBlur={async e => { await run(() => api.cap("security.policies_set", { policies: { [k]: Number(e.target.value) } }), "Política salva"); pol.reload(); }} />}</div>)}
          <label className="f">Redes permitidas (CIDR, uma por linha; vazio = qualquer rede)
            <textarea rows={3} className="mono" placeholder={"10.0.0.0/8\n192.168.10.0/24"} defaultValue={(pol.data.allowed_cidrs ?? []).join("\n")}
              onBlur={async e => { const v = e.target.value.split(/[\s,;]+/).filter(Boolean); await run(() => api.cap("security.policies_set", { policies: { allowed_cidrs: v } }), "Política salva"); pol.reload(); }} /></label>
          <span className="sub" style={{ margin: 0 }}>O próprio servidor (localhost) sempre tem acesso, para não trancar o administrador do lado de fora.</span></div></Card>}
      </div>
    </div>
    {can("users.manage") && roles.data && <Card title="Permissões por perfil"><div className="scroll"><table><thead><tr><th>Permissão</th>{roles.data.map(r => <th key={r.code}>{r.name}</th>)}</tr></thead><tbody>
      {perms.map(p => <tr key={p}><td className="mono">{p}</td>{roles.data!.map(r => <td key={r.code} style={{ textAlign: "center", color: r.permissions.includes(p) ? "var(--ok)" : "var(--muted2)", fontWeight: 700 }}>{r.permissions.includes(p) ? "✓" : "—"}</td>)}</tr>)}</tbody></table></div></Card>}
    {can("audit.read") && <Card title="Trilha de auditoria" actions={<span className="inline"><ExportButtons kind="audit" compact />{chain && <Chip kind={chain.ok ? "ok" : "bad"}>{chain.ok ? `íntegra · ${chain.checked} registros` : `quebrada: ${chain.reason}`}</Chip>}
      <button className="btn sm" disabled={busy} onClick={async () => setChain(await run(() => api.cap("audit.verify_chain")))}>Verificar integridade</button></span>}>
      <div className="scroll"><table><thead><tr><th>Quando</th><th>Quem</th><th>Ação</th><th>Detalhe</th><th>IP</th></tr></thead><tbody>
        {(audit.data ?? []).map(a => <tr key={a.id}><td className="mono">{fmtDate(a.ts)}</td><td>{a.actor_kind} {a.actor_id}</td><td className="mono">{a.action}</td>
          <td className="mono" style={{ fontSize: 11, maxWidth: 420, overflow: "hidden", textOverflow: "ellipsis" }}>{JSON.stringify(a.details)}</td><td className="mono">{a.ip ?? "—"}</td></tr>)}</tbody></table></div></Card>}
    {nu && <Modal title="Novo usuário" onClose={() => setNu(null)}>
      <label className="f">Nome<input value={nu.display_name} onChange={e => setNu({ ...nu, display_name: e.target.value })} /></label>
      <label className="f">E-mail<input type="email" value={nu.email} onChange={e => setNu({ ...nu, email: e.target.value })} /></label>
      <label className="f">Perfil<select value={nu.roles[0]} onChange={e => setNu({ ...nu, roles: [e.target.value] })}>{(roles.data ?? []).map(r => <option key={r.code} value={r.code}>{r.name}</option>)}</select></label>
      <PasswordInput label="Senha inicial" value={nu.password} onChange={v => setNu({ ...nu, password: v })} autoComplete="new-password" meter />
      <button className="btn p" disabled={busy} onClick={async () => { const r = await run(() => api.cap("users.create", nu), "Usuário criado"); if (r) { setNu(null); users.reload(); } }}>Criar</button></Modal>}
  </Page>;
}

export function LicensePage() {
  const { can, refreshLicense } = useApp();
  const { busy, run } = useAction();
  const st = useCap("license.status");
  const hist = useCap<any[]>(can("license.manage") ? "license.history" : null);
  const [token, setToken] = useState("");
  const l = st.data;
  if (!l) return <div className="empty">Carregando…</div>;
  const total = l.valid_from && l.valid_until ? (new Date(l.valid_until).getTime() - new Date(l.valid_from).getTime()) / 864e5 : 365;
  return <Page kicker="Administração" title="Licença" actions={<Status s={l.status} label={`${l.status === "active" ? "Ativa" : l.status} · ${l.days_left} dias restantes`} />}>
    <div className="row">
      <Card style={{ flex: "2 1 520px" }} title={l.edition ?? "Licença"}>
        <div className="stack">
          <div className="inline" style={{ justifyContent: "space-between" }}><span>{l.customer}</span><span><span className="lbl">Válida até </span><b>{fmtDay(l.valid_until)}</b></span></div>
          <div className="trk" style={{ height: 10 }}><i style={{ height: 10, width: `${Math.min(100, (100 * l.days_left) / Math.max(total, 1))}%` }} /></div>
          <div className="grid g4">{Object.entries(l.limits ?? {}).map(([k, v]) => <Kpi key={k} label={({ max_users: "Usuários", max_agents: "Agentes simultâneos", max_projects: "Projetos", max_machines: "Máquinas" } as any)[k] ?? k} value={String(v)} />)}</div>
          <div><div className="lbl" style={{ marginBottom: 6 }}>Módulos</div><div className="inline">{Object.entries(l.all_modules ?? {}).map(([k, d]) => <Chip key={k} kind={l.modules.includes(k) ? "info" : "nt"}>{String(d)}{l.modules.includes(k) ? "" : " (não contratado)"}</Chip>)}</div></div>
          <div className="grid g2"><div><div className="lbl">Chave atual</div><span className="mono">…{l.key_suffix}</span></div><div><div className="lbl">Código da instalação</div><span className="mono">{l.installation_code}</span></div></div>
        </div>
      </Card>
      {can("license.manage") && <Card title="Renovar ou ampliar" style={{ flex: "1 1 320px" }}>
        <div className="stack"><textarea rows={4} className="mono" value={token} onChange={e => setToken(e.target.value)} placeholder="TP1.…" aria-label="Nova chave" />
          <label className="btn">Importar .lic<input type="file" accept=".lic,.txt" className="sr" onChange={async e => { const f = e.target.files?.[0]; if (f) setToken(await f.text()); }} /></label>
          <button className="btn p" disabled={busy || !token} onClick={async () => { const r = await run(() => api.cap("license.install", { token }), "Licença aplicada"); if (r) { setToken(""); st.reload(); hist.reload(); refreshLicense(); } }}>Aplicar chave</button>
          <p className="sub">Avisos: 60 dias (e-mail aos administradores) · 30 dias (faixa para todos) · 7 dias (aviso diário) · vencida: bloqueio total.</p></div>
      </Card>}
    </div>
    {hist.data && <Card title="Histórico de chaves"><table><thead><tr><th>Instalada em</th><th>Nº</th><th>Cliente</th><th>Validade</th><th>Módulos</th><th>Chave</th></tr></thead><tbody>
      {hist.data.map(h => <tr key={h.license_id}><td>{fmtDate(h.installed_at)}</td><td>{h.seq}</td><td>{h.customer}</td><td>{fmtDay(h.valid_from)} a {fmtDay(h.valid_until)}</td><td>{h.modules.length}</td><td className="mono">…{h.key_suffix}</td></tr>)}</tbody></table></Card>}
  </Page>;
}

export function ObservabilityPage() {
  const { has, panel } = useApp();
  const [hours, setHours] = useState(24);
  const h = useCap(has("observability") ? "obs.health" : null, {}, { poll: 15000 });
  const s = useCap(has("observability") ? "obs.summary" : null, { hours }, { poll: 15000, deps: [hours] });
  const al = useCap<any[]>(has("observability") ? "obs.alerts" : null, {}, { poll: 15000 });
  const fl = useCap<any[]>(has("observability") ? "obs.flaky" : null, {});
  const [lvl, setLvl] = useState(20);
  const [q, setQ] = useState("");
  const lg = useCap<any[]>(has("observability") ? "obs.logs" : null, { min_level: lvl, contains: q || null, limit: 150 }, { poll: 10000, deps: [lvl, q] });
  if (!has("observability")) return <Page title="Observabilidade"><div className="msg warn">Módulo “Observabilidade” não liberado na licença.</div></Page>;
  const hd = h.data, sd = s.data;
  const days = Math.max(1, Math.ceil(hours / 24));
  const ef = { last_days: days };
  const max = Math.max(1, ...(sd?.hourly ?? []).map((x: any) => x.passed + x.failed));
  // cartão em atenção é clicável: abre o motivo, as ocorrências e o que fazer
  const tile = (ok: boolean, title: string, detail: string, explain?: { kind: string; key: string } | string) => {
    const open = () => panel({ title, width: "lg", body: typeof explain === "string" ? <div className="stack"><p>{explain}</p><p className="sub">{detail}</p></div>
      : <ExplainPanel kind={explain!.kind} k={explain!.key} hours={hours} /> });
    const body = <><Status s={ok ? "ok" : "open"} label={ok ? "✓ Operando" : "! Atenção"} /><b>{title}</b><span className="sub" style={{ margin: 0 }}>{detail}</span>
      {!ok && explain && <span className="sub" style={{ margin: 0, color: "var(--warn-ink, #92400E)", fontWeight: 600 }}>Ver motivo →</span>}</>;
    return !ok && explain
      ? <button className="card pad stack tile-btn" style={{ borderColor: "var(--warn-line)", background: "var(--warn-bg)", textAlign: "left", cursor: "pointer" }} onClick={open}>{body}</button>
      : <div className="card pad stack" style={ok ? undefined : { borderColor: "var(--warn-line)", background: "var(--warn-bg)" }}>{body}</div>;
  };
  return <Page kicker="Administração" title="Observabilidade" sub="Saúde da plataforma, execuções, uso de IA, alertas e logs."
    actions={<div className="inline">{[1, 24, 168, 720].map(x => <button key={x} className={`btn sm ${hours === x ? "p" : ""}`} onClick={() => setHours(x)}>{x === 1 ? "1 h" : x === 24 ? "24 h" : x === 168 ? "7 dias" : "30 dias"}</button>)}
      <a className="btn sm" href="#/relatorios">Relatórios com filtros</a></div>}>
    {hd && <section className="grid g5">
      {tile(hd.database.ok, "Banco de dados", `PostgreSQL · ${hd.database.size}`, "O banco não respondeu à verificação. Confira se o serviço PostgreSQL está ativo e o espaço em disco.")}
      {tile((hd.queue.dead_24h ?? 0) === 0, "Fila de trabalhos", `${hd.queue.ready} aguardando · ${hd.queue.leased} em execução · ${hd.queue.dead_24h ?? 0} falhas definitivas`,
        "Trabalhos que esgotaram as tentativas nas últimas 24 h. Abra Execuções e veja os casos com erro de ferramenta; os logs do runner ficam em Operação → Logs.")}
      {tile(hd.machines.online === hd.machines.total, "Máquinas", `${hd.machines.online} de ${hd.machines.total} online`,
        "Alguma máquina de execução está sem sinal. Abra Agentes e aprovações e confira se o runner está aberto nela.")}
      {tile((hd.root_dir.free_gb ?? 999) > 20, "Diretório raiz", `${hd.root_dir.path} · ${hd.root_dir.free_gb ?? "?"} GB livres`,
        "Menos de 20 GB livres no diretório das evidências. Vídeos e traces ocupam espaço: ajuste a retenção em Configurações.")}
      {tile(hd.license.status === "active" && hd.license.days_left > 30, "Licença", `${hd.license.days_left} dias · ${hd.license.limits?.max_users ?? "?"} usuários`,
        "A licença vence em menos de 30 dias ou não está ativa. Renove em Configurações → Licença.")}
      {(hd.ai ?? []).map((a: any) => tile(a.errors === 0, `IA · ${a.provider}`, `${a.calls} chamadas · p95 ${Math.round(a.p95_ms ?? 0)} ms · ${a.errors} erros`, { kind: "ai", key: a.provider }))}
    </section>}
    <div className="inline" style={{ justifyContent: "space-between" }}><h2>Indicadores do período</h2>
      <span className="inline"><span className="sub" style={{ margin: 0 }}>Execuções</span><ExportButtons kind="executions" filters={ef} compact />
        <span className="sub" style={{ margin: 0 }}>Telemetria</span><ExportButtons kind="machine_metrics" filters={ef} compact />
        <span className="sub" style={{ margin: 0 }}>Uso de IA</span><ExportButtons kind="ai_calls" filters={ef} compact /></span></div>
    {sd && <section className="grid g5">
      <Kpi label="Execuções" value={sd.executions} /><Kpi label="Casos" value={sd.cases} />
      <Kpi label="Taxa de sucesso" value={sd.success_rate != null ? `${(sd.success_rate * 100).toFixed(1)}%` : "—"} />
      <Kpi label="Duração média" value={sd.avg_duration_s ? `${Math.round(sd.avg_duration_s / 60)} min` : "—"} />
      <Kpi label="Custo de IA" value={`R$ ${((sd.ai_cost?.today_cents ?? 0) / 100).toFixed(2)}`} detail={`mês: R$ ${((sd.ai_cost?.month_cents ?? 0) / 100).toFixed(2)}`} />
    </section>}
    <div className="row">
      <Card title="Casos executados por hora" style={{ flex: "2 1 520px" }} actions={<ExportButtons kind="cases" filters={ef} compact />}>
        <div className="hbars" role="img" aria-label="Casos por hora: passou e falhou">{(sd?.hourly ?? []).map((x: any) => <div key={x.h} title={`${new Date(x.h).toLocaleString("pt-BR")} · ${x.passed} passou · ${x.failed} falhou`}>
          <i style={{ display: "block", height: `${(x.failed / max) * 100}%`, background: "#f47230", borderRadius: "4px 4px 0 0", marginBottom: 2 }} />
          <i style={{ display: "block", height: `${(x.passed / max) * 100}%`, background: "#257de0" }} /></div>)}</div>
        <div className="inline" style={{ fontSize: 12, marginTop: 8 }}><span className="inline"><i style={{ width: 10, height: 10, background: "#257de0", borderRadius: 2 }} />Passou</span><span className="inline"><i style={{ width: 10, height: 10, background: "#f47230", borderRadius: 2 }} />Falhou</span></div>
      </Card>
      <Card title={`Alertas (${al.data?.length ?? 0})`} style={{ flex: "1 1 320px" }} actions={<ExportButtons kind="alerts" filters={ef} compact />}>
        <div className="stack">{(al.data ?? []).map(a => <button key={a.id} className="msg warn tile-btn" style={{ textAlign: "left", cursor: "pointer", width: "100%" }}
          onClick={() => panel({ title: "Alerta", width: "lg", body: <ExplainPanel kind="alert" k={String(a.id)} hours={hours} /> })}>
          <b>{a.title}</b><div className="sub" style={{ margin: 0 }}>{a.severity} · aberto {fmtDate(a.opened_at)} · {a.channels.join(", ")} · <u>ver motivo</u></div></button>)}
          {!al.data?.length && <span className="sub">Nenhum alerta aberto.</span>}</div>
      </Card>
    </div>
    <div className="row">
      <Card title="Testes instáveis (flaky)" style={{ flex: "1 1 360px" }} actions={<ExportButtons kind="flaky" filters={ef} compact />}>
        <table><thead><tr><th>Projeto</th><th>Caso</th><th>Instabilidade</th></tr></thead><tbody>{(fl.data ?? []).map((f: any) => <tr key={f.project_key + f.case_code}><td>{f.project_key}</td><td>{f.case_code}</td><td>{f.failures} de {f.runs}</td></tr>)}
          {!fl.data?.length && <tr><td colSpan={3} className="sub">Nenhum caso instável.</td></tr>}</tbody></table>
      </Card>
      <Card title="Logs" style={{ flex: "2 1 520px" }} actions={<span className="inline"><ExportButtons kind="logs" filters={ef} compact /><input value={q} onChange={e => setQ(e.target.value)} placeholder="filtrar texto" style={{ width: 200 }} aria-label="Filtrar logs" />
        <select value={lvl} onChange={e => setLvl(Number(e.target.value))} style={{ width: 120 }} aria-label="Nível"><option value={10}>DEBUG+</option><option value={20}>INFO+</option><option value={30}>AVISO+</option><option value={40}>ERRO</option></select></span>}>
        <div className="term" style={{ maxHeight: 360, overflowY: "auto" }}>{(lg.data ?? []).map(l => `${new Date(l.ts).toLocaleTimeString("pt-BR")}  ${({ 10: "DEBUG", 20: "INFO ", 30: "AVISO", 40: "ERRO " } as any)[l.level] ?? l.level}  ${l.component.padEnd(9)} ${l.execution_code ?? ""} ${l.message}`).join("\n") || "Sem registros."}</div>
      </Card>
    </div>
  </Page>;
}


function ExplainPanel({ kind, k, hours }: { kind: string; k: string; hours: number }) {
  const r = useCap<any>("obs.explain", { kind, key: k, hours: Math.max(24, hours) }, { deps: [kind, k] });
  const d = r.data;
  if (r.error) return <div className="msg bad">{r.error.message}</div>;
  if (!d) return <div className="skel" style={{ height: 160 }} />;
  return <div className="stack">
    <div className="msg warn"><b>{d.title}</b><div>{d.what}</div></div>
    {d.todo && <div className="msg"><b>O que fazer:</b> {d.todo} {d.link && <a href={d.link}>Abrir</a>}</div>}
    {d.groups && <Card title="Causas (agrupadas)">
      {!d.groups.length && <span className="sub">Nenhum erro no período.</span>}
      <div className="stack">{d.groups.map((g: any) => <div key={g.cause} className="card pad stack" style={{ gap: 4 }}>
        <div className="inline"><b>{g.cause || "erro"}</b><Chip kind="bad">{g.count}×</Chip><span className="sub" style={{ margin: 0 }}>tarefas: {g.tasks.join(", ")}</span></div>
        <span className="mono" style={{ fontSize: 12 }}>{g.sample}</span>
        <span><b>O que fazer:</b> {g.advice}</span></div>)}</div></Card>}
    {d.recent?.length > 0 && <Card title="Ocorrências recentes"><table><thead><tr><th>Quando</th><th>Tarefa</th><th>Modelo</th><th>Erro</th></tr></thead>
      <tbody>{d.recent.map((e: any, i: number) => <tr key={i}><td>{fmtDate(e.created_at)}</td><td>{e.task}</td><td className="mono">{e.model ?? "—"}</td><td className="mono" style={{ fontSize: 12 }}>{e.error}</td></tr>)}</tbody></table></Card>}
    {d.alert && <Card title="Dados do alerta"><pre className="mono" style={{ margin: 0, whiteSpace: "pre-wrap", fontSize: 12 }}>{JSON.stringify(d.alert.details, null, 2)}</pre></Card>}
  </div>;
}
