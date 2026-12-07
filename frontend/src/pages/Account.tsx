import { useState } from "react";
import { api, fmtDate, session } from "../api";
import { Card, Chip, Modal, Page, PasswordInput, useAction, useApp, useCap } from "../ui";

// Minha conta: senha, verificação em duas etapas, sessões abertas e tokens de API (MCP/CI)
export function AccountPage() {
  const { me } = useApp();
  return <Page kicker="Minha conta" title="Perfil e segurança" sub={`${me.display_name} · ${me.email}`}>
    <div className="row">
      <div className="stack" style={{ flex: "1 1 380px" }}>
        <PasswordCard />
        <MfaCard />
      </div>
      <div className="stack" style={{ flex: "2 1 520px" }}>
        <SessionsCard />
        <TokensCard />
      </div>
    </div>
  </Page>;
}

function PasswordCard() {
  const { toast } = useApp();
  const { busy, run } = useAction();
  const [f, setF] = useState({ current: "", next: "", confirm: "" });
  const ok = f.current && f.next.length >= 12 && f.next === f.confirm;
  return <Card title="Senha">
    <form className="stack" onSubmit={async e => {
      e.preventDefault();
      const r = await run(() => api.cap("auth.change_password", { current_password: f.current, new_password: f.next }));
      if (r) { setF({ current: "", next: "", confirm: "" }); toast("Senha alterada. As outras sessões foram encerradas."); }
    }}>
      <input type="text" autoComplete="username" hidden readOnly />
      <PasswordInput label="Senha atual" value={f.current} onChange={v => setF({ ...f, current: v })} />
      <PasswordInput label="Nova senha" value={f.next} onChange={v => setF({ ...f, next: v })} autoComplete="new-password" meter />
      <PasswordInput label="Confirmar nova senha" value={f.confirm} onChange={v => setF({ ...f, confirm: v })} autoComplete="new-password" />
      {f.confirm && f.next !== f.confirm && <div className="msg bad">As senhas não conferem.</div>}
      <button className="btn p" disabled={busy || !ok}>Trocar senha</button>
    </form>
  </Card>;
}

function MfaCard() {
  const { me, toast } = useApp();
  const { busy, run } = useAction();
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [current, setCurrent] = useState(""); const [code, setCode] = useState("");
  const [askCurrent, setAskCurrent] = useState(false);
  const [enabled, setEnabled] = useState(me.mfa_enabled);
  const start = async () => {
    const r = await run(() => api.cap("auth.mfa_setup", enabled ? { current_code: current } : {}));
    if (r) { setSetup(r); setAskCurrent(false); setCurrent(""); }
  };
  const confirm = async () => {
    const r = await run(() => api.cap("auth.mfa_enable", { code }));
    if (r) { if (r.access_token) session.set(r.access_token); setEnabled(true); setSetup(null); setCode(""); toast("Verificação em duas etapas ativa. Outras sessões precisarão entrar de novo."); }
  };
  const digits = (v: string) => v.replace(/[^0-9]/g, "").slice(0, 6);
  return <Card title="Verificação em duas etapas" actions={enabled ? <Chip kind="ok">ativa</Chip> : <Chip kind="warn">desligada</Chip>}>
    <div className="stack">
      {!setup && !enabled && <><p className="sub" style={{ margin: 0 }}>Proteja a conta com um código do app autenticador além da senha.</p>
        <button className="btn p" disabled={busy} onClick={start}>Ativar</button></>}
      {!setup && enabled && !askCurrent && <><p className="sub" style={{ margin: 0 }}>Trocou de celular? Gere uma chave nova. O MFA atual continua valendo até você confirmar o novo aparelho.</p>
        <button className="btn" onClick={() => setAskCurrent(true)}>Trocar de aparelho</button></>}
      {askCurrent && <>
        <label className="f">Código atual (aparelho antigo)<input className="otp" inputMode="numeric" value={current} onChange={e => setCurrent(digits(e.target.value))} autoFocus /></label>
        <div className="inline"><button className="btn p" disabled={busy || current.length !== 6} onClick={start}>Continuar</button><button className="btn ghost" onClick={() => setAskCurrent(false)}>Cancelar</button></div>
        <p className="sub" style={{ margin: 0 }}>Perdeu o aparelho antigo? Peça a um administrador para redefinir o seu MFA.</p></>}
      {setup && <>
        <div className="sub" style={{ margin: 0 }}>No app autenticador, adicione uma conta com a chave:</div>
        <div className="secret">{setup.secret.match(/.{1,4}/g)?.join(" ")}</div>
        <div className="inline"><button className="btn sm" onClick={() => { navigator.clipboard?.writeText(setup.secret); toast("Chave copiada"); }}>Copiar</button>
          <a className="btn sm" href={setup.otpauth_uri}>Abrir no app</a></div>
        <label className="f">Código do app<input className="otp" inputMode="numeric" autoComplete="one-time-code" value={code} onChange={e => setCode(digits(e.target.value))} /></label>
        <div className="inline"><button className="btn p" disabled={busy || code.length !== 6} onClick={confirm}>Confirmar</button><button className="btn ghost" onClick={() => setSetup(null)}>Cancelar</button></div></>}
    </div>
  </Card>;
}

function browserName(ua?: string) {
  if (!ua) return "Navegador";
  const b = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : "Navegador";
  const os = /Windows/.test(ua) ? "Windows" : /Mac OS/.test(ua) ? "macOS" : /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Linux/.test(ua) ? "Linux" : "";
  return os ? `${b} · ${os}` : b;
}

function SessionsCard() {
  const { busy, run } = useAction();
  const ss = useCap<any[]>("auth.sessions_list");
  const others = (ss.data ?? []).filter(s => !s.current).length;
  return <Card title="Sessões abertas" actions={others > 0 && <button className="btn sm danger" disabled={busy}
    onClick={async () => { await run(() => api.cap("auth.sessions_revoke", { all_others: true }), "Outras sessões encerradas"); ss.reload(); }}>Encerrar as outras ({others})</button>}>
    <div className="scroll"><table><thead><tr><th>Dispositivo</th><th>IP</th><th>Início</th><th>Último uso</th><th></th></tr></thead><tbody>
      {(ss.data ?? []).map(s => <tr key={s.id}><td><b>{browserName(s.user_agent)}</b> {s.current && <Chip kind="info">esta sessão</Chip>}</td>
        <td className="mono">{s.ip ?? "—"}</td><td>{fmtDate(s.created_at)}</td><td>{fmtDate(s.last_seen_at)}</td>
        <td>{!s.current && <button className="btn sm" disabled={busy} onClick={async () => { await run(() => api.cap("auth.sessions_revoke", { session_id: s.id }), "Sessão encerrada"); ss.reload(); }}>Encerrar</button>}</td></tr>)}
      {!ss.data?.length && <tr><td colSpan={5} className="empty">Nenhuma sessão.</td></tr>}</tbody></table></div>
  </Card>;
}

function TokensCard() {
  const { me } = useApp();
  const { busy, run } = useAction();
  const toks = useCap<any[]>("api_tokens.list");
  const [form, setForm] = useState<{ name: string; days: number; scoped: boolean; scopes: string[] } | null>(null);
  const [created, setCreated] = useState<string | null>(null);
  const perms = me.permissions.filter(p => !p.startsWith("auth."));
  const active = (toks.data ?? []).filter(t => !t.revoked_at);
  return <Card title="Tokens de API (MCP e CI/CD)" actions={<button className="btn sm p" onClick={() => setForm({ name: "", days: 90, scoped: false, scopes: [] })}>+ Token</button>}>
    <div className="stack">
      <div className="scroll"><table><thead><tr><th>Nome</th><th>Prefixo</th><th>Escopo</th><th>Último uso</th><th>Expira</th><th></th></tr></thead><tbody>
        {active.map(t => <tr key={t.id}><td><b>{t.name}</b></td><td className="mono">{t.prefix}…</td>
          <td>{t.scopes?.length ? <span title={t.scopes.join(", ")}>{t.scopes.length} permissões</span> : "todas as minhas"}</td>
          <td>{fmtDate(t.last_used_at)}</td><td>{fmtDate(t.expires_at)}</td>
          <td><button className="btn sm danger" disabled={busy} onClick={async () => { if (confirm(`Revogar o token “${t.name}”? Integrações que o usam vão parar.`)) { await run(() => api.cap("api_tokens.revoke", { token_id: t.id }), "Token revogado"); toks.reload(); } }}>Revogar</button></td></tr>)}
        {!active.length && <tr><td colSpan={6} className="empty">Nenhum token ativo.</td></tr>}</tbody></table></div>
      <div className="sub">Endpoint MCP: <span className="mono">{location.origin}/mcp/</span> com o cabeçalho <span className="mono">Authorization: Bearer tpk_…</span></div>
    </div>
    {form && <Modal title="Novo token de API" onClose={() => setForm(null)}>
      <label className="f">Nome<input value={form.name} placeholder="ex.: Claude Desktop, Jenkins" onChange={e => setForm({ ...form, name: e.target.value })} autoFocus /></label>
      <label className="f">Validade<select value={form.days} onChange={e => setForm({ ...form, days: Number(e.target.value) })}>
        {[7, 30, 90, 180, 365].map(d => <option key={d} value={d}>{d} dias</option>)}</select></label>
      <label className="inline"><input type="checkbox" checked={form.scoped} onChange={e => setForm({ ...form, scoped: e.target.checked })} />Limitar a permissões específicas (recomendado para CI)</label>
      {form.scoped && <div className="card pad" style={{ maxHeight: 220, overflow: "auto", display: "grid", gridTemplateColumns: "repeat(2, minmax(0,1fr))", gap: 6 }}>
        {perms.map(p => <label key={p} className="inline mono" style={{ fontSize: 12 }}><input type="checkbox" checked={form.scopes.includes(p)}
          onChange={e => setForm({ ...form, scopes: e.target.checked ? [...form.scopes, p] : form.scopes.filter(x => x !== p) })} />{p}</label>)}</div>}
      <button className="btn p" disabled={busy || !form.name.trim() || (form.scoped && !form.scopes.length)} onClick={async () => {
        const r = await run(() => api.cap("api_tokens.create", { name: form.name.trim(), expires_days: form.days, scopes: form.scoped ? form.scopes : null }));
        if (r) { setCreated(r.token); setForm(null); toks.reload(); }
      }}>Criar token</button>
    </Modal>}
    {created && <Modal title="Token criado" onClose={() => setCreated(null)}>
      <p className="msg warn" style={{ margin: 0 }}>Copie agora: por segurança, ele não será exibido de novo.</p>
      <div className="term">{created}</div>
      <button className="btn p" onClick={() => { navigator.clipboard?.writeText(created); }}>Copiar</button>
    </Modal>}
  </Card>;
}

