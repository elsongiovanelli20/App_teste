import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import { Card, Chip, Icon, Modal, Status, useAction, useApp, useCap } from "../ui";

// Configurações → Integrações: rastreador de defeitos, endereço público do Provixa e canais de notificação.
const SYSTEMS: [string, string, string][] = [
  ["none", "Nenhum", "Só copiar o texto ou vincular manualmente"], ["jira", "Jira", "Cloud (usuário + token de API) ou Server/DC (token pessoal)"],
  ["azure_devops", "Azure DevOps", "Work item via token pessoal (PAT)"], ["github", "GitHub", "Issue no repositório (token fine-grained)"],
  ["gitlab", "GitLab", "Issue no projeto (token de acesso)"],
];
const KIND_LABEL: Record<string, string> = { teams: "Microsoft Teams", slack: "Slack", google_chat: "Google Chat", webhook: "Webhook genérico" };

export function IntegrationsPage() {
  const { busy, run } = useAction();
  const st = useCap("settings.get");
  const [df, setDf] = useState<any>(null);
  const [pub, setPub] = useState("");
  const [token, setToken] = useState("");
  useEffect(() => { if (st.data) { setDf(st.data.defects ?? { system: "none" }); setPub(st.data.notifications?.public_url ?? ""); } }, [st.data]);
  if (!df) return <div className="skel" style={{ height: 200 }} />;
  const sys = df.system ?? "none";
  const saveDefects = async () => {
    let tokenRef = df.token_ref;
    if (token) {
      tokenRef = tokenRef || `cofre://defeitos/${sys}`;
      const ok = await run(() => api.cap("secrets.put", { ref: tokenRef, value: token, kind: "defects" }));
      if (!ok) return;
      setToken("");
    }
    await run(() => api.cap("settings.set", { key: "defects", value: { ...df, token_ref: tokenRef ?? "" } }), "Rastreador salvo");
    st.reload();
  };
  return <div className="stack">
    <Card title="Endereço do Provixa para links" actions={<span className="sub" style={{ margin: 0 }}>usado em notificações e defeitos</span>}>
      <div className="inline" style={{ alignItems: "flex-end" }}>
        <label className="f" style={{ flex: "1 1 360px" }}>URL pública (como os usuários acessam)<input className="mono" value={pub} onChange={e => setPub(e.target.value)} placeholder="https://provixa.empresa.local" /></label>
        <button className="btn" disabled={busy} onClick={async () => { await run(() => api.cap("settings.set", { key: "notifications", value: { public_url: pub } }), "Endereço salvo"); st.reload(); }}>Salvar</button>
        {!pub && <button className="btn ghost" onClick={() => setPub(location.origin)}>Usar {location.origin}</button>}
      </div>
    </Card>

    <Card title="Rastreador de defeitos" actions={<span className="sub" style={{ margin: 0 }}>“Abrir defeito” na Triagem cria o item aqui</span>}>
      <div className="stack">
        <div className="kinds">{SYSTEMS.map(([k, t, d]) => <label key={k} className={`kind ${sys === k ? "on" : ""}`} style={{ flexDirection: "row", gap: 10 }}>
          <input type="radio" name="defsys" checked={sys === k} onChange={() => setDf({ ...df, system: k })} /><span><b>{t}</b><br /><span>{d}</span></span></label>)}</div>
        {sys !== "none" && <>
          <div className="grid g2">
            <label className="f">{sys === "github" ? "API (vazio = api.github.com)" : sys === "azure_devops" ? "Organização (https://dev.azure.com/empresa)" : "Endereço"}
              <input className="mono" value={df.base_url ?? ""} onChange={e => setDf({ ...df, base_url: e.target.value })}
                placeholder={sys === "jira" ? "https://empresa.atlassian.net" : sys === "gitlab" ? "https://gitlab.empresa.local" : ""} /></label>
            <label className="f">{sys === "github" ? "Repositório (dono/repo)" : sys === "gitlab" ? "Projeto (grupo/projeto)" : "Projeto"}
              <input className="mono" value={df.project_key ?? ""} onChange={e => setDf({ ...df, project_key: e.target.value })} placeholder={sys === "jira" ? "QA" : ""} /></label>
          </div>
          <div className="grid g3">
            {(sys === "jira" || sys === "azure_devops") && <label className="f">Tipo do item<input value={df.issue_type ?? "Bug"} onChange={e => setDf({ ...df, issue_type: e.target.value })} /></label>}
            {sys === "jira" && <label className="f">Usuário (Jira Cloud; vazio = token pessoal)<input value={df.user ?? ""} onChange={e => setDf({ ...df, user: e.target.value })} placeholder="qa@empresa.com" /></label>}
            {sys === "azure_devops" && <label className="f">Área (opcional)<input value={df.area_path ?? ""} onChange={e => setDf({ ...df, area_path: e.target.value })} /></label>}
            <label className="f">Token {df.token_ref ? <Chip kind="ok">guardado no cofre</Chip> : <Chip kind="warn">não informado</Chip>}
              <input type="password" value={token} onChange={e => setToken(e.target.value)} placeholder={df.token_ref ? "deixe vazio para manter" : "cole o token"} autoComplete="new-password" /></label>
          </div>
        </>}
        <button className="btn p" style={{ alignSelf: "flex-start" }} disabled={busy} onClick={saveDefects}>Salvar rastreador</button>
      </div>
    </Card>

    <Channels />
  </div>;
}

function Channels() {
  const { busy, run } = useAction();
  const { projects } = useApp();
  const ch = useCap("notifications.channels_list");
  const dl = useCap<any[]>("notifications.deliveries", { limit: 30 }, { poll: 15000 });
  const [ed, setEd] = useState<any>(null);
  const d = ch.data;
  if (!d) return <div className="skel" style={{ height: 120 }} />;
  const events = d.events as Record<string, string>;
  return <>
    <Card title="Notificações" actions={<button className="btn sm p" onClick={() => setEd({ name: "", kind: "teams", url: "", events: ["execution_failed", "gate_rejected", "approval_pending"], project_id: null, enabled: true })}>
      <Icon name="plus" size={14} />Novo canal</button>}>
      <p className="sub" style={{ marginTop: 0 }}>Avise o time no Teams, Slack, Google Chat ou em qualquer sistema (webhook assinado) quando uma execução falhar,
        um gate for reprovado, um agente pedir aprovação ou um alerta abrir. A URL do webhook fica no cofre.</p>
      <div className="scroll"><table><thead><tr><th>Canal</th><th>Destino</th><th>Eventos</th><th>Projeto</th><th>Última entrega</th><th /></tr></thead><tbody>
        {d.channels.map((c: any) => <tr key={c.id}>
          <td><b>{c.name}</b> {!c.enabled && <Chip kind="nt">pausado</Chip>}</td>
          <td>{KIND_LABEL[c.kind]}<div className="sub mono" style={{ margin: 0 }}>{c.url_host}{c.signed ? " · assinado" : ""}</div></td>
          <td style={{ maxWidth: 280 }}>{c.events.map((e: string) => <Chip key={e} kind="info">{events[e]?.split(" (")[0] ?? e}</Chip>)}</td>
          <td>{c.project_name ?? "todos"}</td>
          <td>{c.last_delivery ? <><Status s={c.last_delivery.status === "sent" ? "passed" : c.last_delivery.status === "failed" ? "failed" : "queued"}
            label={c.last_delivery.status === "sent" ? "enviada" : c.last_delivery.status === "failed" ? (c.last_delivery.error ?? "falhou") : "pendente"} />
            <div className="sub" style={{ margin: 0 }}>{fmtDate(c.last_delivery.at)}</div></> : "—"}</td>
          <td><div className="inline" style={{ flexWrap: "nowrap" }}>
            <button className="btn sm" disabled={busy} onClick={async () => { const r = await run(() => api.cap("notifications.test", { channel_id: c.id }));
              if (r) { ch.reload(); dl.reload(); } }}>Testar</button>
            <button className="btn sm ghost" onClick={() => setEd({ ...c, channel_id: c.id, url: "" })}>Editar</button>
            <button className="btn sm ghost danger" disabled={busy} onClick={async () => { if (!confirm(`Remover o canal “${c.name}”?`)) return;
              await run(() => api.cap("notifications.channel_delete", { channel_id: c.id }), "Canal removido"); ch.reload(); }}>Remover</button></div></td>
        </tr>)}
        {!d.channels.length && <tr><td colSpan={6} className="empty">Nenhum canal. Crie um para receber os avisos.</td></tr>}</tbody></table></div>
    </Card>
    {(dl.data?.length ?? 0) > 0 && <Card title="Entregas recentes">
      <div className="scroll"><table><thead><tr><th>Quando</th><th>Canal</th><th>Evento</th><th>Mensagem</th><th>Resultado</th></tr></thead><tbody>
        {dl.data!.map(x => <tr key={x.id}><td>{fmtDate(x.created_at)}</td><td>{x.channel}</td><td>{events[x.event]?.split(" (")[0] ?? x.event}</td><td>{x.title}</td>
          <td><Status s={x.status === "sent" ? "passed" : x.status === "failed" ? "failed" : "queued"} label={x.status === "sent" ? `enviada${x.http_status ? ` · ${x.http_status}` : ""}` : x.status === "failed" ? `${x.error ?? "falhou"} · ${x.attempts} tent.` : "pendente"} /></td></tr>)}
      </tbody></table></div></Card>}
    {ed && <Modal title={ed.channel_id ? `Editar canal · ${ed.name}` : "Novo canal de notificação"} onClose={() => setEd(null)}>
      <div className="grid g2">
        <label className="f">Nome<input value={ed.name} onChange={e => setEd({ ...ed, name: e.target.value })} placeholder="QA - Teams" /></label>
        <label className="f">Destino<select value={ed.kind} onChange={e => setEd({ ...ed, kind: e.target.value })}>
          {Object.entries(KIND_LABEL).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      </div>
      <label className="f">URL do webhook {ed.channel_id && <span className="sub">(vazio = manter a atual)</span>}
        <input className="mono" type="password" value={ed.url} onChange={e => setEd({ ...ed, url: e.target.value })} autoComplete="off"
          placeholder={ed.kind === "teams" ? "https://…logic.azure.com/workflows/… (Workflows do Teams)" : ed.kind === "slack" ? "https://hooks.slack.com/services/…" : "https://…"} /></label>
      {ed.kind === "webhook" && <label className="f">Segredo de assinatura (HMAC-SHA256, opcional, mín. 16)
        <input type="password" value={ed.signing_secret ?? ""} onChange={e => setEd({ ...ed, signing_secret: e.target.value })} autoComplete="new-password" />
        <span className="sub" style={{ margin: 0 }}>Cabeçalho <span className="mono">X-Provixa-Signature: sha256=HMAC(segredo, timestamp + "." + corpo)</span>, com <span className="mono">X-Provixa-Timestamp</span>.</span></label>}
      <div className="lbl">Eventos</div>
      <div className="stack" style={{ gap: 6 }}>{Object.entries(events).map(([k, l]) => <label key={k} className="inline"><input type="checkbox" checked={ed.events.includes(k)}
        onChange={e => setEd({ ...ed, events: e.target.checked ? [...ed.events, k] : ed.events.filter((x: string) => x !== k) })} />{l}</label>)}</div>
      <div className="grid g2">
        <label className="f">Projeto<select value={ed.project_id ?? ""} onChange={e => setEd({ ...ed, project_id: e.target.value ? Number(e.target.value) : null })}>
          <option value="">Todos os projetos</option>{projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label className="inline" style={{ alignSelf: "flex-end", paddingBottom: 8 }}><input type="checkbox" checked={ed.enabled} onChange={e => setEd({ ...ed, enabled: e.target.checked })} />Ativo</label>
      </div>
      <button className="btn p" disabled={busy || !ed.name || !ed.events.length || (!ed.channel_id && !ed.url)} onClick={async () => {
        const r = await run(() => api.cap("notifications.channel_save", { channel_id: ed.channel_id ?? null, name: ed.name, kind: ed.kind, url: ed.url || null,
          events: ed.events, project_id: ed.project_id, enabled: ed.enabled, signing_secret: ed.signing_secret || null }), "Canal salvo");
        if (r) { setEd(null); ch.reload(); }
      }}>Salvar canal</button>
    </Modal>}
  </>;
}
