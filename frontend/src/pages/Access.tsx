import { useState } from "react";
import { api, ApiError, session } from "../api";
import { License, Logo } from "../ui";

type T = (m: string, err?: boolean) => void;

function LicenseInput({ onInstall, busy }: { onInstall: (token: string) => void; busy: boolean }) {
  const [token, setToken] = useState("");
  const onFile = async (f?: File) => { if (f) setToken(await f.text()); };
  return <div className="stack">
    <label className="f">Chave de liberação<textarea rows={3} className="mono" value={token} onChange={e => setToken(e.target.value)} placeholder="TP1.xxxxx.yyyyy" /></label>
    <label className="inline" style={{ padding: 12, border: "1px dashed #94A3B8", borderRadius: 10, cursor: "pointer" }}>
      <b>Importar arquivo .lic</b><span className="sub" style={{ margin: 0 }}>gerado pelo emissor de licenças</span>
      <input type="file" accept=".lic,.txt" className="sr" onChange={e => onFile(e.target.files?.[0])} /></label>
    <button className="btn p" disabled={busy || !token.trim()} onClick={() => onInstall(token)}>Validar e ativar</button>
  </div>;
}

function CodeBox({ code, toast }: { code: string; toast: T }) {
  return <div className="inline"><div className="mono" style={{ flex: 1, padding: "10px 12px", borderRadius: 8, background: "#F1F5F9", fontSize: 15 }}>{code}</div>
    <button className="btn" onClick={() => { navigator.clipboard?.writeText(code); toast("Código copiado"); }}>Copiar</button></div>;
}

export function Activation({ code, onDone, toast }: { code: string; onDone: () => void; toast: T }) {
  const [busy, setBusy] = useState(false);
  const install = async (token: string) => {
    setBusy(true);
    try { const r = await api.post("/api/setup/license", { token }); toast(`Licença ativa até ${new Date(r.valid_until).toLocaleDateString("pt-BR")}`); onDone(); }
    catch (e) { toast((e as ApiError).message, true); } finally { setBusy(false); }
  };
  return <div className="lockwrap"><div className="lockcard" style={{ maxWidth: 760 }}>
    <div className="inline"><Logo size={34} /><b style={{ fontSize: 19 }}>Orqion Qortex</b></div>
    <div><h1>Ative esta instalação on-premise</h1><p className="sub">A chave de liberação é emitida para este servidor e é validada localmente, sem internet. Sem licença válida nenhuma função fica disponível.</p></div>
    <div><div className="lbl">Passo 1 · código desta instalação</div><p className="sub">Envie este código ao fornecedor para receber a chave.</p><CodeBox code={code} toast={toast} /></div>
    <div><div className="lbl" style={{ marginBottom: 8 }}>Passo 2 · insira a chave</div><LicenseInput onInstall={install} busy={busy} /></div>
  </div></div>;
}

export function FirstAdmin({ onDone, toast }: { onDone: () => void; toast: T }) {
  const [f, setF] = useState({ name: "", email: "", password: "", confirm: "" });
  const [busy, setBusy] = useState(false);
  const go = async () => {
    if (f.password !== f.confirm) return toast("As senhas não conferem", true);
    setBusy(true);
    try { await api.post("/api/setup/admin", { name: f.name, email: f.email, password: f.password }); toast("Administrador criado. Entre com o e-mail e a senha."); onDone(); }
    catch (e) { toast((e as ApiError).message, true); } finally { setBusy(false); }
  };
  return <div className="lockwrap"><div className="lockcard">
    <div className="inline"><Logo size={34} /><b style={{ fontSize: 19 }}>Orqion Qortex</b></div>
    <h1>Crie o primeiro administrador</h1>
    <p className="sub">Senha com pelo menos 12 caracteres, letras e números. Depois você poderá ligar o MFA e cadastrar o time.</p>
    {(["name", "email", "password", "confirm"] as const).map(k => <label key={k} className="f">{{ name: "Nome", email: "E-mail", password: "Senha", confirm: "Confirmar senha" }[k]}
      <input type={k.startsWith("pass") || k === "confirm" ? "password" : k === "email" ? "email" : "text"} value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })} /></label>)}
    <button className="btn p" disabled={busy} onClick={go}>Criar administrador</button>
  </div></div>;
}

export function Login({ onLogged, toast, licenseStatus }: { onLogged: () => void; toast: T; licenseStatus: string }) {
  const [email, setEmail] = useState(""); const [pw, setPw] = useState(""); const [code, setCode] = useState("");
  const [step, setStep] = useState<1 | 2>(1); const [busy, setBusy] = useState(false);
  const login = async () => {
    setBusy(true);
    try {
      const r = await api.post("/api/auth/login", { email, password: pw });
      session.set(r.access_token, r.refresh_token);
      if (r.mfa_required) setStep(2); else onLogged();
    } catch (e) { toast((e as ApiError).message, true); } finally { setBusy(false); }
  };
  const mfa = async () => {
    setBusy(true);
    try { const r = await api.post("/api/auth/mfa", { code }); session.set(r.access_token); onLogged(); }
    catch (e) { toast((e as ApiError).message, true); } finally { setBusy(false); }
  };
  return <div className="app">
    <section style={{ flex: "1 1 420px", background: "var(--side)", color: "#E2E8F0", padding: 56, display: "flex", flexDirection: "column", gap: 28 }}>
      <div className="inline"><Logo size={34} /><b style={{ fontSize: 19, color: "#fff" }}>Orqion Qortex</b></div>
      <div style={{ marginTop: 60 }}><h1 style={{ fontSize: 36, color: "#fff", lineHeight: 1.15 }}>Testes de sistemas guiados por IA, dentro da sua rede.</h1>
        <p style={{ color: "#CBD5E1", maxWidth: 460, marginTop: 14 }}>Documentos, código-fonte e imagens das telas viram planos de teste, scripts Python e agentes que executam a cada build.</p></div>
      <div style={{ marginTop: "auto", color: "#94A3B8", fontSize: 13 }}>Licença: {licenseStatus === "active" ? "ativa" : "verifique com o administrador"}</div>
    </section>
    <section style={{ flex: "999 1 520px", display: "flex", alignItems: "center", justifyContent: "center", padding: 24 }}>
      <form className="card pad stack" style={{ width: "100%", maxWidth: 420, padding: 32 }} onSubmit={e => { e.preventDefault(); step === 1 ? login() : mfa(); }}>
        <div><div className="lbl">Etapa {step} de 2</div><h1 style={{ fontSize: 24, marginTop: 6 }}>{step === 1 ? "Entrar" : "Verificação em duas etapas"}</h1></div>
        {step === 1 ? <>
          <label className="f">E-mail<input type="email" autoComplete="username" value={email} onChange={e => setEmail(e.target.value)} /></label>
          <label className="f">Senha<input type="password" autoComplete="current-password" value={pw} onChange={e => setPw(e.target.value)} /></label>
          <button className="btn p" disabled={busy}>Continuar</button>
          <p className="sub" style={{ margin: 0 }}>5 tentativas erradas bloqueiam a conta por 15 minutos. Todo acesso é registrado na auditoria.</p>
        </> : <>
          <p className="sub" style={{ margin: 0 }}>Digite o código de 6 dígitos do seu app autenticador.</p>
          <label className="f">Código<input inputMode="numeric" autoComplete="one-time-code" maxLength={6} className="mono" style={{ fontSize: 22, letterSpacing: ".3em", textAlign: "center" }}
            value={code} onChange={e => setCode(e.target.value.replace(/\D/g, ""))} autoFocus /></label>
          <button className="btn p" disabled={busy || code.length !== 6}>Verificar e entrar</button>
        </>}
      </form>
    </section>
  </div>;
}

export function Locked({ license, isAdmin, toast, onRenewed, onLogout }: { license: License | null; isAdmin: boolean; toast: T; onRenewed: () => void; onLogout: () => void }) {
  const [busy, setBusy] = useState(false);
  const install = async (token: string) => {
    setBusy(true);
    try { await api.cap("license.install", { token }); toast("Licença renovada"); onRenewed(); }
    catch (e) { toast((e as ApiError).message, true); } finally { setBusy(false); }
  };
  const until = license?.valid_until ? new Date(license.valid_until).toLocaleString("pt-BR") : null;
  return <div className="lockwrap"><div className="lockcard" role="alertdialog" aria-labelledby="lt">
    <div style={{ width: 56, height: 56, borderRadius: 14, background: "var(--bad-bg)", display: "flex", alignItems: "center", justifyContent: "center" }}>
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#B91C1C" strokeWidth="2" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></svg></div>
    <div><h1 id="lt">{license?.status === "expired" ? "Licença expirada — o Orqion Qortex está bloqueado" : "Licença inválida — o Orqion Qortex está bloqueado"}</h1>
      <p className="sub" style={{ fontSize: 15 }}>{license?.reason}{until ? ` · venceu em ${until}` : ""}. Todas as funções estão suspensas até que uma nova chave seja inserida.</p></div>
    <div className="grid g2">
      <div className="msg bad"><b>Suspenso agora</b><br />Execuções agendadas e gatilhos de CI · agentes · geração de código · edição de planos · MCP</div>
      <div className="msg ok"><b>Preservado</b><br />Planos e versões · objetos mapeados · código gerado · logs, evidências e relatórios no diretório raiz</div>
    </div>
    <div><div className="lbl" style={{ marginBottom: 6 }}>Código da instalação</div><div className="mono" style={{ padding: "10px 12px", borderRadius: 8, background: "#F1F5F9" }}>{license?.installation_code}</div></div>
    {isAdmin ? <LicenseInput onInstall={install} busy={busy} /> : <p className="msg nt">Apenas administradores podem renovar. Fale com o responsável pela licença.</p>}
    <button className="btn" onClick={onLogout}>Sair</button>
  </div></div>;
}
