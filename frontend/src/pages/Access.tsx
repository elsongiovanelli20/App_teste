import { useEffect, useState } from "react";
import { api, ApiError, session } from "../api";
import { Icon, License, Logo, Me, PasswordInput } from "../ui";

type T = (m: string, err?: boolean) => void;

function LicenseInput({ onInstall, busy }: { onInstall: (token: string) => void; busy: boolean }) {
  const [token, setToken] = useState("");
  const onFile = async (f?: File) => { if (f) setToken(await f.text()); };
  return <div className="stack">
    <label className="f">Chave de liberação<textarea rows={3} className="mono" value={token} onChange={e => setToken(e.target.value)} placeholder="TP1.xxxxx.yyyyy" /></label>
    <label className="inline" style={{ padding: 12, border: "1px dashed var(--line2)", borderRadius: 10, cursor: "pointer" }}>
      <b>Importar arquivo .lic</b><span className="sub" style={{ margin: 0 }}>gerado pelo emissor de licenças</span>
      <input type="file" accept=".lic,.txt" className="sr" onChange={e => onFile(e.target.files?.[0])} /></label>
    <button className="btn p" disabled={busy || !token.trim()} onClick={() => onInstall(token)}>Validar e ativar</button>
  </div>;
}

function CodeBox({ code, toast }: { code: string; toast: T }) {
  return <div className="inline"><div className="mono codebox">{code}</div>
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
    <div className="inline"><Logo size={34} /><b style={{ fontSize: 19 }}>Orqion Provixa</b></div>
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
    <div className="inline"><Logo size={34} /><b style={{ fontSize: 19 }}>Orqion Provixa</b></div>
    <h1>Crie o primeiro administrador</h1>
    <p className="sub">Senha com pelo menos 12 caracteres, letras e números, sem o seu nome ou e-mail. Depois ligue o MFA e cadastre o time.
      Por segurança, esta etapa só funciona no próprio servidor (localhost).</p>
    <label className="f">Nome<input autoComplete="name" value={f.name} onChange={e => setF({ ...f, name: e.target.value })} /></label>
    <label className="f">E-mail<input type="email" autoComplete="username" value={f.email} onChange={e => setF({ ...f, email: e.target.value })} /></label>
    <PasswordInput value={f.password} onChange={v => setF({ ...f, password: v })} autoComplete="new-password" meter />
    <PasswordInput label="Confirmar senha" value={f.confirm} onChange={v => setF({ ...f, confirm: v })} autoComplete="new-password" />
    {f.confirm && f.password !== f.confirm && <div className="msg bad">As senhas não conferem.</div>}
    <button className="btn p" disabled={busy || !f.email || !f.password || f.password !== f.confirm} onClick={go}>Criar administrador</button>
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
    catch (e) {
      const err = e as ApiError; toast(err.message, true); setCode("");
      if (err.error === "mfa_locked" || err.error === "invalid_session") { session.set(null, null); setStep(1); setPw(""); }
    } finally { setBusy(false); }
  };
  return <div className="app">
    <section className="hero">
      <div className="inline"><Logo size={36} /><b style={{ fontSize: 19, color: "#fff" }}>Orqion Provixa</b></div>
      <div style={{ marginTop: 40 }}><h1>Testes de sistemas guiados por IA, dentro da sua rede.</h1>
        <p style={{ color: "#C9D3E3", maxWidth: 480, marginTop: 14, fontSize: 15 }}>Documentos, código-fonte e imagens das telas viram planos de teste, scripts Python e agentes que executam a cada build.</p></div>
      <ul>{["A IA pergunta o que falta antes de gerar o plano", "Scripts determinísticos ou agentes, com aprovação de ações sensíveis",
        "Parecer de aceitação, gate de entrega e regressões detectadas", "Tudo on-premise: dados, chaves e evidências ficam no seu servidor"]
        .map(t => <li key={t}><Icon name="check" size={18} />{t}</li>)}</ul>
      <div style={{ marginTop: "auto", color: "#7D8BA5", fontSize: 13 }}>Licença: {licenseStatus === "active" ? "ativa" : "verifique com o administrador"}</div>
    </section>
    <section style={{ flex: "999 1 520px", display: "flex", alignItems: "center", justifyContent: "center", padding: 24 }}>
      <form className="card pad stack" style={{ width: "100%", maxWidth: 420, padding: 32 }} onSubmit={e => { e.preventDefault(); step === 1 ? login() : mfa(); }}>
        <div><div className="lbl">Etapa {step} de 2</div><h1 style={{ fontSize: 24, marginTop: 6 }}>{step === 1 ? "Entrar" : "Verificação em duas etapas"}</h1></div>
        {step === 1 ? <>
          <label className="f">E-mail<input type="email" autoComplete="username" value={email} onChange={e => setEmail(e.target.value)} /></label>
          <PasswordInput value={pw} onChange={setPw} />
          <button className="btn p" disabled={busy || !email || !pw}>{busy ? <span className="spin" /> : "Continuar"}</button>
          <p className="sub" style={{ margin: 0 }}>5 tentativas erradas bloqueiam a conta por 15 minutos. Todo acesso é registrado na auditoria.</p>
        </> : <>
          <p className="sub" style={{ margin: 0 }}>Digite o código de 6 dígitos do seu app autenticador.</p>
          <label className="f">Código<input inputMode="numeric" autoComplete="one-time-code" maxLength={6} className="otp"
            value={code} onChange={e => setCode(e.target.value.replace(/[^0-9]/g, ""))} autoFocus /></label>
          <button className="btn p" disabled={busy || code.length !== 6}>Verificar e entrar</button>
          <button type="button" className="btn ghost" onClick={() => { session.set(null, null); setStep(1); setCode(""); }}>Voltar</button>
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
    <div><h1 id="lt">{license?.status === "expired" ? "Licença expirada — o Orqion Provixa está bloqueado" : "Licença inválida — o Orqion Provixa está bloqueado"}</h1>
      <p className="sub" style={{ fontSize: 15 }}>{license?.reason}{until ? ` · venceu em ${until}` : ""}. Todas as funções estão suspensas até que uma nova chave seja inserida.</p></div>
    <div className="grid g2">
      <div className="msg bad"><b>Suspenso agora</b><br />Execuções agendadas e gatilhos de CI · agentes · geração de código · edição de planos · MCP</div>
      <div className="msg ok"><b>Preservado</b><br />Planos e versões · objetos mapeados · código gerado · logs, evidências e relatórios no diretório raiz</div>
    </div>
    <div><div className="lbl" style={{ marginBottom: 6 }}>Código da instalação</div><div className="mono codebox">{license?.installation_code}</div></div>
    {isAdmin ? <LicenseInput onInstall={install} busy={busy} /> : <p className="msg nt">Apenas administradores podem renovar. Fale com o responsável pela licença.</p>}
    <button className="btn" onClick={onLogout}>Sair</button>
  </div></div>;
}

// Política de segurança exige MFA e o usuário ainda não configurou: nada além desta tela fica disponível (o servidor também bloqueia).
export function MfaEnroll({ me, toast, onDone, onLogout }: { me: Me; toast: T; onDone: () => void; onLogout: () => void }) {
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState(""); const [busy, setBusy] = useState(false);
  useEffect(() => { api.cap("auth.mfa_setup").then(setSetup).catch((e: ApiError) => toast(e.message, true)); }, [toast]);
  const confirm = async () => {
    setBusy(true);
    try { const r = await api.cap("auth.mfa_enable", { code }); if (r.access_token) session.set(r.access_token); toast("Verificação em duas etapas ativada"); onDone(); }
    catch (e) { toast((e as ApiError).message, true); setCode(""); } finally { setBusy(false); }
  };
  const grouped = setup?.secret.match(/.{1,4}/g)?.join(" ");
  return <div className="lockwrap"><div className="lockcard">
    <div className="inline"><Logo size={34} /><b style={{ fontSize: 19 }}>Orqion Provixa</b></div>
    <div><div className="lbl">Etapa obrigatória</div><h1 style={{ marginTop: 6 }}>Configure a verificação em duas etapas</h1>
      <p className="sub">A política de segurança desta instalação exige um app autenticador (Microsoft Authenticator, Google Authenticator, FreeOTP, 1Password…) para {me.email}.</p></div>
    <ol className="steps">
      <li><span className="n">1</span><span className="t"><b>Adicione a conta no app</b><span>Escolha “inserir chave” e digite a chave abaixo (tipo: baseada em tempo).</span></span></li>
      <li><span className="n">2</span><span className="t"><b>Digite o código de 6 dígitos</b><span>O app mostra um código novo a cada 30 segundos.</span></span></li>
    </ol>
    {setup ? <>
      <div className="secret" aria-label="Chave secreta">{grouped}</div>
      <div className="inline" style={{ justifyContent: "center" }}>
        <button className="btn sm" onClick={() => { navigator.clipboard?.writeText(setup.secret); toast("Chave copiada"); }}>Copiar chave</button>
        <a className="btn sm" href={setup.otpauth_uri}>Abrir no app autenticador</a></div>
      <label className="f">Código do app<input inputMode="numeric" autoComplete="one-time-code" maxLength={6} className="otp" value={code}
        onChange={e => setCode(e.target.value.replace(/[^0-9]/g, ""))} onKeyDown={e => e.key === "Enter" && code.length === 6 && confirm()} autoFocus /></label>
      <button className="btn p" disabled={busy || code.length !== 6} onClick={confirm}>Ativar e continuar</button>
    </> : <span className="skel" style={{ height: 48 }} />}
    <button className="btn ghost" onClick={onLogout}>Sair</button>
  </div></div>;
}
