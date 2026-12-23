// Assistente de configuração de um provedor de IA: escolher o tipo, informar endereço e chave, testar a conexão de
// verdade (lista modelos e faz uma chamada curta) e só então gravar — a chave vai direto para o cofre e nunca volta.
import { useState } from "react";
import { api } from "../api";
import { Chip, Icon, useAction } from "../ui";

const PRESETS = [
  { id: "openai", label: "OpenAI", vendor: "openai_compatible", base: "https://api.openai.com/v1", cloud: true, key: true, hint: "Chave em platform.openai.com → API keys" },
  { id: "anthropic", label: "Anthropic (Claude)", vendor: "anthropic", base: "https://api.anthropic.com", cloud: true, key: true, hint: "Chave em console.anthropic.com" },
  { id: "gemini", label: "Google Gemini", vendor: "gemini", base: "https://generativelanguage.googleapis.com", cloud: true, key: true, hint: "Chave em aistudio.google.com" },
  { id: "azure", label: "Azure OpenAI", vendor: "azure_openai", base: "https://SEU-RECURSO.openai.azure.com", cloud: true, key: true, hint: "Use o nome da implantação como modelo" },
  { id: "ollama", label: "Ollama (local)", vendor: "openai_compatible", base: "http://127.0.0.1:11434/v1", cloud: false, key: false, hint: "Os dados não saem da máquina" },
  { id: "lmstudio", label: "LM Studio (local)", vendor: "openai_compatible", base: "http://127.0.0.1:1234/v1", cloud: false, key: false, hint: "Ative o servidor local no LM Studio" },
  { id: "custom", label: "Outro compatível com OpenAI", vendor: "openai_compatible", base: "", cloud: true, key: true, hint: "vLLM, LiteLLM, gateway corporativo…" },
];
const TASKS: [string, string][] = [["ingest", "Leitura de documentos"], ["mapping_vision", "Mapeamento visual"], ["code_analysis", "Análise de código"], ["plan", "Plano de testes"],
  ["codegen", "Código Python"], ["agent", "Agentes"], ["diagnosis", "Diagnóstico de falhas"], ["verdict", "Parecer de aceitação"], ["docs", "PDD e SDD"], ["review", "Revisão de código"],
  ["report", "Relatórios"], ["assistant", "Assistente"]];

export function AiWizard({ existing, onDone }: { existing?: any; onDone: () => void }) {
  const { busy, run } = useAction();
  const startPreset = existing ? (PRESETS.find(p => p.vendor === existing.vendor && (existing.base_url ?? "").startsWith(p.base.slice(0, 18))) ?? PRESETS[PRESETS.length - 1]) : null;
  const [step, setStep] = useState(existing ? 1 : 0);
  const [preset, setPreset] = useState<any>(startPreset);
  const [f, setF] = useState({ code: existing?.code ?? "", display: existing?.display ?? "", base: existing?.base_url ?? startPreset?.base ?? "", key: "", model: existing?.models?.[0] ?? "" });
  const [test, setTest] = useState<any>(null);
  const [models, setModels] = useState<string[]>(existing?.models ?? []);
  const [tasks, setTasks] = useState<string[]>([]);
  const hasStored = !!existing?.secret_ref;

  const pick = (p: any) => { setPreset(p); setF({ ...f, base: p.base, code: f.code || p.id, display: f.display || p.label }); setTest(null); setStep(1); };
  const doTest = async () => {
    const r: any = await run(() => api.cap("ai.provider_test", { vendor: preset.vendor, base_url: f.base, model: f.model || null, api_key: f.key || null, code: existing?.code ?? null }));
    if (r) { setTest(r); if (r.ok) { setModels(m => m.length ? m : [r.model]); setStep(2); } }
  };
  const save = async () => {
    const r = await run(() => api.cap("ai.provider_configure", { code: f.code, vendor: preset.vendor, base_url: f.base, models, display: f.display || preset.label,
      api_key: f.key || null, enabled: true, is_cloud: preset.cloud, tasks: tasks.length ? tasks : null }), "Provedor de IA configurado");
    if (r) { setF({ ...f, key: "" }); onDone(); }
  };
  const names = ["Tipo", "Conexão", "Modelos e tarefas"];
  return <div className="wizard">
    <div className="stepper">{names.map((n, i) => <span key={n} className={i === step ? "on" : i < step ? "done" : ""}>{i < step ? "✓" : i + 1} {n}</span>)}</div>

    {step === 0 && <><div className="q">Qual provedor de IA você quer usar?</div>
      <div className="opts">{PRESETS.map(p => <button key={p.id} onClick={() => pick(p)}>{p.label}<div className="sub" style={{ fontWeight: 400 }}>{p.hint}</div>
        <div style={{ marginTop: 6 }}><Chip kind={p.cloud ? "warn" : "ok"}>{p.cloud ? "nuvem" : "local"}</Chip></div></button>)}</div></>}

    {step === 1 && preset && <>
      <div className="q">Conexão com {preset.label}</div>
      <div className="grid g2"><label className="f">Identificador<input className="mono" value={f.code} disabled={!!existing} onChange={e => setF({ ...f, code: e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, "") })} /></label>
        <label className="f">Nome exibido<input value={f.display} onChange={e => setF({ ...f, display: e.target.value })} /></label></div>
      <label className="f">Endereço (URL base)<input className="mono" value={f.base} onChange={e => setF({ ...f, base: e.target.value })} /></label>
      {preset.key && <label className="f">Chave de API{hasStored && <span className="sub" style={{ fontWeight: 400 }}> — já existe uma guardada no cofre ({existing.secret_ref}); deixe vazio para mantê-la</span>}
        <input type="password" className="mono" value={f.key} onChange={e => setF({ ...f, key: e.target.value })} autoComplete="new-password" placeholder={hasStored ? "•••••• (mantida)" : "cole a chave aqui"} /></label>}
      <label className="f">Modelo para o teste (opcional — sem ele uso o primeiro disponível)<input className="mono" value={f.model} onChange={e => setF({ ...f, model: e.target.value })} placeholder={preset.id === "openai" ? "gpt-4.1-mini" : preset.id === "ollama" ? "llama3.1:8b" : ""} /></label>
      {preset.cloud && <div className="msg warn">Provedor de nuvem: só recebe dados se a política permitir envio à nuvem. CPF, CNPJ, e-mails e valores são mascarados antes do envio, e fontes confidenciais ficam no modelo local.</div>}
      {test && <ul className="stepres">{test.steps.map((s: any) => <li key={s.step} className={s.ok ? "ok" : "bad"}><span><b>{s.step}:</b> {s.detail}</span></li>)}</ul>}
      <div className="inline" style={{ justifyContent: "space-between" }}>
        {!existing ? <button className="btn ghost" onClick={() => setStep(0)}>Voltar</button> : <span />}
        <button className="btn p" disabled={busy || !f.base || !f.code || (preset.key && !f.key && !hasStored)} onClick={doTest}>{busy ? <><span className="spin" />Testando…</> : <><Icon name="pulse" size={15} />Testar conexão</>}</button></div>
    </>}

    {step === 2 && <>
      <div className="msg ok"><b>Conexão confirmada.</b> {test?.reply && <>Resposta: “{test.reply}”</>} {test?.latency_ms != null && <>· {test.latency_ms} ms</>}</div>
      <div className="q">Quais modelos ficam disponíveis?</div>
      <div className="sugg">{[...new Set([...(test?.models ?? []).slice(0, 30), ...models])].map((m: string) => <button key={m} className={models.includes(m) ? "on" : ""}
        style={models.includes(m) ? { borderColor: "var(--accent)", color: "var(--accent)", fontWeight: 600 } : undefined} aria-pressed={models.includes(m)}
        onClick={() => setModels(ms => ms.includes(m) ? ms.filter(x => x !== m) : [...ms, m])}>{models.includes(m) ? "✓ " : ""}{m}</button>)}</div>
      <div className="q" style={{ fontSize: 15 }}>Usar este provedor em quais tarefas? <span className="sub" style={{ fontWeight: 400 }}>(nenhuma marcada = só cadastrar)</span></div>
      <div className="sugg">{TASKS.map(([k, l]) => <button key={k} aria-pressed={tasks.includes(k)} style={tasks.includes(k) ? { borderColor: "var(--accent)", color: "var(--accent)", fontWeight: 600 } : undefined}
        onClick={() => setTasks(t => t.includes(k) ? t.filter(x => x !== k) : [...t, k])}>{tasks.includes(k) ? "✓ " : ""}{l}</button>)}</div>
      <div className="sub" style={{ margin: 0 }}>Se o provedor falhar, o Provixa.IA volta para o modo heurístico (sem IA) e registra a falha no painel de IA.</div>
      <div className="inline" style={{ justifyContent: "space-between" }}><button className="btn ghost" onClick={() => setStep(1)}>Voltar</button>
        <button className="btn p" disabled={busy || !models.length} onClick={save}>Salvar provedor</button></div>
    </>}
  </div>;
}
