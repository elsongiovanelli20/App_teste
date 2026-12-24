import { createRoot } from "react-dom/client";
import { createContext, ReactNode, useCallback, useContext, useEffect, useId, useRef, useState } from "react";
import { api, ApiError } from "./api";

// ---------- contexto global ----------
export type Me = { email: string; display_name: string; permissions: string[]; mfa_enabled: boolean; mfa_enroll_required?: boolean; projects?: number[] | null };
export type License = { status: string; reason: string; days_left: number; modules: string[]; customer?: string; valid_until?: string; installation_code: string };
type Ctx = {
  me: Me; license: License; projectId: number | null; setProjectId: (id: number | null) => void;
  projects: any[]; reloadProjects: () => void; toast: (m: string, err?: boolean) => void; can: (p: string) => boolean; has: (m: string) => boolean;
  refreshLicense: () => void;
  panel: (p: PanelSpec | null) => void;
};
export const AppCtx = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(AppCtx);

// ---------- painel lateral (abre configuração, edição e detalhe sem trocar de menu) ----------
export type PanelSpec = { title: string; sub?: ReactNode; body: ReactNode; width?: "md" | "lg" | "xl"; href?: string; route?: string };

// ---------- "espiar" outro menu sem sair da tela: o destino abre num painel com Voltar / Tela cheia / Fechar ----------
let routeRenderer: ((href: string) => ReactNode) | null = null;
let panelSetter: ((p: PanelSpec | null) => void) | null = null;
export function registerRouter(render: (href: string) => ReactNode, setPanel: (p: PanelSpec | null) => void) { routeRenderer = render; panelSetter = setPanel; }
const section = (h: string) => h.replace(/^#\/?/, "").split("/")[0] ?? "";
const SECTION_LABEL: Record<string, string> = {
  "": "Visão geral", projetos: "Apps em teste", planos: "Plano de teste", codigo: "Código gerado", execucoes: "Execução", evidencias: "Evidências",
  parecer: "Parecer da IA", analises: "Análises e painéis", triagem: "Triagem de falhas", entrega: "Validação de entrega", relatorios: "Relatórios",
  config: "Configurações", assistente: "Assistente", agentes: "Agentes e aprovações", aovivo: "Monitor ao vivo", agenda: "Agendamentos", fontes: "Fontes",
};
/** Vai para uma rota do app. Se ela é de OUTRO menu, abre num painel por cima (a tela atual fica onde está). */
export function openRoute(href: string, title?: string, force = false) {
  if (!routeRenderer || !panelSetter || (!force && section(href) === section(location.hash))) { location.hash = href; return; }
  panelSetter({ title: title || SECTION_LABEL[section(href)] || "Detalhe", body: routeRenderer(href), href, route: href, width: "xl" });
}
/** Intercepta links internos (#/...) de outro menu dentro do conteúdo ou de um painel. Ctrl/Shift/meio = comportamento normal. */
export function peekClick(e: React.MouseEvent, inPanel = false) {
  if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  const a = (e.target as HTMLElement).closest?.("a[href^='#/']") as HTMLAnchorElement | null;
  if (!a || a.target || a.dataset.nav) return;
  const href = a.getAttribute("href")!;
  if (!inPanel && section(href) === section(location.hash)) return;   // mesmo menu: navega normalmente
  e.preventDefault();
  const t = (a.textContent || "").trim();
  openRoute(href, t && t.length <= 60 ? t : undefined, true);
}
export const InPanel = createContext(false);
export function Drawer({ spec, onClose, onBack }: { spec: PanelSpec; onClose: () => void; onBack?: () => void }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    document.body.style.overflow = "hidden";
    return () => { window.removeEventListener("keydown", h); document.body.style.overflow = ""; };
  }, [onClose]);
  return <div className="drawer-bg" onMouseDown={e => e.target === e.currentTarget && onClose()}>
    <aside className={`drawer ${spec.width ?? "lg"}`} role="dialog" aria-modal="true" aria-label={spec.title}>
      <header className="drawer-h">
        {onBack && <button className="iconbtn light" onClick={onBack} aria-label="Voltar ao painel anterior" title="Voltar"><Icon name="back" size={16} /></button>}
        <div style={{ minWidth: 0, flex: 1 }}><h2>{spec.title}</h2>{spec.sub && <div className="sub" style={{ margin: "2px 0 0" }}>{spec.sub}</div>}</div>
        <div className="inline" style={{ flexWrap: "nowrap" }}>
          {spec.href && <a className="btn sm ghost" data-nav="1" href={spec.href} onClick={onClose} title="Abrir na página do menu">Abrir em tela cheia</a>}
          <button className="iconbtn light" onClick={onClose} aria-label="Fechar painel">×</button></div>
      </header>
      <div className="drawer-b" onClickCapture={e => peekClick(e, true)}><InPanel.Provider value={true}>{spec.body}</InPanel.Provider></div>
    </aside>
  </div>;
}

// ---------- abas ----------
export function Tabs({ tabs, value, onChange }: { tabs: [string, string, IconName?][]; value: string; onChange: (v: string) => void }) {
  return <div className="tabs" role="tablist">{tabs.map(([k, l, ic]) => <button key={k} role="tab" aria-selected={value === k}
    className={value === k ? "on" : ""} onClick={() => onChange(k)}>{ic && <Icon name={ic} size={15} />}{l}</button>)}</div>;
}

// ---------- dados ----------
export function useCap<T = any>(name: string | null, args: Record<string, unknown> = {}, opts: { poll?: number; deps?: unknown[] } = {}) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(false);
  const key = JSON.stringify(args);
  const alive = useRef(true);
  const load = useCallback(async (quiet = false) => {
    if (!name) return;
    if (!quiet) setLoading(true);
    try { const d = await api.cap<T>(name, JSON.parse(key)); if (alive.current) { setData(d); setError(null); } }
    catch (e) { if (alive.current) setError(e as ApiError); }
    finally { if (alive.current) setLoading(false); }
  }, [name, key]);
  useEffect(() => {
    alive.current = true; load();
    const t = opts.poll ? setInterval(() => load(true), opts.poll) : null;
    return () => { alive.current = false; if (t) clearInterval(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load, opts.poll, ...(opts.deps ?? [])]);
  return { data, error, loading, reload: () => load(true), setData };
}

export function useAction() {
  const { toast } = useApp();
  const [busy, setBusy] = useState(false);
  const run = async <T,>(fn: () => Promise<T>, ok?: string): Promise<T | undefined> => {
    setBusy(true);
    try { const r = await fn(); if (ok) toast(ok); return r; }
    catch (e) { toast((e as ApiError).message ?? String(e), true); return undefined; }
    finally { setBusy(false); }
  };
  return { busy, run };
}

// ---------- componentes ----------
const STATUS: Record<string, [string, string]> = {
  passed: ["ok", "Passou"], failed: ["bad", "Falhou"], error: ["bad", "Erro"], partial: ["rg", "Parcial"], running: ["info", "Executando"],
  queued: ["nt", "Na fila"], retrying: ["warn", "Tentando de novo"], waiting_human: ["warn", "Aguardando humano"], aborted: ["nt", "Interrompido"],
  skipped: ["nt", "Pulado"], blocked: ["nt", "Bloqueado"], approved: ["ok", "Aprovado"], in_review: ["rg", "Em revisão"], draft: ["info", "Rascunho"],
  superseded: ["nt", "Substituída"], obsolete: ["nt", "Obsoleto"], archived: ["nt", "Arquivado"], ready: ["ok", "Pronto"], processing: ["rg", "Processando"],
  pending: ["nt", "Pendente"], acceptable: ["ok", "Aceitável"], not_acceptable: ["bad", "Não aceitável"], uncertain: ["warn", "Em dúvida"],
  acceptable_with_caveat: ["warn", "Aceito com ressalva"], online: ["ok", "Online"], offline: ["bad", "Offline"], draining: ["warn", "Drenando"],
  disabled: ["nt", "Desativado"], active: ["ok", "Ativa"], expired: ["bad", "Expirada"], missing: ["bad", "Sem licença"], tampered: ["bad", "Adulterada"],
  open: ["warn", "Aberto"], resolved: ["ok", "Resolvido"], generating: ["rg", "Gerando"], finished: ["ok", "Concluída"], invited: ["nt", "Convidado"],
  ok: ["ok", "OK"], blocking: ["bad", "Bloqueante"], review: ["warn", "Revisar"], met: ["ok", "Atendido"], not_met: ["bad", "Não atendido"], not_tested: ["nt", "Não testado"],
};
export function Status({ s, label }: { s?: string | null; label?: string }) {
  const [cls, txt] = STATUS[s ?? ""] ?? ["nt", s ?? "—"];
  return <span className={`chip ${cls}`}>{label ?? txt}</span>;
}
export function Chip({ kind = "nt", children }: { kind?: string; children: ReactNode }) { return <span className={`chip ${kind}`}>{children}</span>; }

export function Kpi({ label, value, detail, tone }: { label: string; value: ReactNode; detail?: ReactNode; tone?: string }) {
  return <div className="card kpi"><div className="lbl">{label}</div><div className="v" style={tone ? { color: tone } : undefined}>{value}</div>{detail && <div className="d">{detail}</div>}</div>;
}

// ---------- navegação: histórico interno do app (Voltar) + seção-mãe de cada rota ----------
const navStack: string[] = [];
let lastHash = typeof location !== "undefined" ? location.hash : "";
if (typeof window !== "undefined") window.addEventListener("hashchange", () => {
  if ((window as any).__tpBack) { (window as any).__tpBack = false; lastHash = location.hash; return; }
  if (lastHash && lastHash !== location.hash) navStack.push(lastHash);
  if (navStack.length > 50) navStack.shift();
  lastHash = location.hash;
});
const PARENT: Record<string, [string, string]> = {
  projetos: ["#/projetos", "Apps em teste"], planos: ["#/planos", "Planos de teste"], codigo: ["#/planos", "Planos de teste"],
  execucoes: ["#/execucoes", "Execuções"], evidencias: ["#/evidencias", "Evidências"], parecer: ["#/parecer", "Parecer da IA"],
  analises: ["#/analises", "Análises e painéis"], config: ["#/config", "Configurações"], assistente: ["#/assistente", "Assistente"],
  triagem: ["#/triagem", "Triagem de falhas"], entrega: ["#/entrega", "Validação de entrega"], relatorios: ["#/relatorios", "Relatórios"],
};
export function goBack() {
  const prev = navStack.pop();
  const segs = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  (window as any).__tpBack = true;
  location.hash = prev ?? (PARENT[segs[0]]?.[0] ?? "#/");
}
function BackBar() {
  const segs = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (segs.length < 2 && !["codigo"].includes(segs[0] ?? "")) return null;   // telas de primeiro nível já estão no menu
  const parent = PARENT[segs[0]];
  return <nav className="backbar" aria-label="Navegação">
    <button className="btn sm ghost" onClick={goBack} title="Voltar (Alt+←)"><Icon name="back" size={14} />Voltar</button>
    {parent && <><span className="sub" style={{ margin: 0 }}>/</span><a href={parent[0]}>{parent[1]}</a></>}
  </nav>;
}

export function Page({ kicker, title, sub, actions, children }: { kicker?: string; title: string; sub?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  const inPanel = useContext(InPanel);
  if (inPanel) return <div className="stack" style={{ gap: 16 }}>
    {(actions || sub) && <div className="panel-bar">{sub && <div className="sub" style={{ margin: 0, flex: "1 1 260px" }}>{sub}</div>}
      {actions && <div className="inline">{actions}</div>}</div>}
    {children}</div>;
  return <>
    <BackBar />
    <header className="head"><div style={{ minWidth: 0 }}>{kicker && <div className="lbl">{kicker}</div>}<h1 style={{ marginTop: 4 }}>{title}</h1>{sub && <div className="sub">{sub}</div>}</div>
      {actions && <div className="inline head-actions">{actions}</div>}</header>
    {children}
  </>;
}

export function Card({ title, actions, children, className = "", style }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; style?: React.CSSProperties }) {
  return <section className={`card ${className}`} style={style}>
    {(title || actions) && <div className="card-h"><h2>{title}</h2>{actions && <div className="inline">{actions}</div>}</div>}
    <div className="card-b">{children}</div>
  </section>;
}

export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  useEffect(() => { const h = (e: KeyboardEvent) => e.key === "Escape" && onClose(); window.addEventListener("keydown", h); return () => window.removeEventListener("keydown", h); }, [onClose]);
  return <div className="modal-bg" onClick={onClose}><div className="modal" role="dialog" aria-modal="true" aria-label={title} onClick={e => e.stopPropagation()}>
    <div className="inline" style={{ justifyContent: "space-between" }}><h2>{title}</h2><button className="btn sm" onClick={onClose} aria-label="Fechar">Fechar</button></div>
    {children}</div></div>;
}

export function Loading({ what = "Carregando", rows = 3 }: { what?: string; rows?: number }) {
  return <div className="stack" style={{ padding: 16 }} role="status" aria-label={`${what}…`}>
    {Array.from({ length: rows }, (_, i) => <span key={i} className="skel" style={{ width: `${92 - i * 17}%` }} />)}</div>;
}
export function ErrorBox({ e }: { e: ApiError | null }) { return e ? <div className="msg bad">{e.message}</div> : null; }

// Projeto ativo: um botão com o projeto atual; a troca é feita em cards (painel), não num combobox
export function ProjectSelect({ allowAll = false }: { allowAll?: boolean }) {
  const { projects, projectId, panel } = useApp();
  const p = projects.find(x => x.id === projectId);
  return <button className="projchip" onClick={() => panel({ title: "Trocar de projeto", width: "md", body: <ProjectPicker allowAll={allowAll} /> })}
    aria-label={`Projeto ativo: ${p?.name ?? "todos"}. Trocar`}>
    <span className="projdot" style={{ background: p ? projColor(p.key) : "var(--muted2)" }}>{p ? p.key.slice(0, 2) : "∗"}</span>
    <span className="pc-t"><small>Projeto</small><b>{p ? p.name : allowAll ? "Todos os projetos" : "Escolha um projeto"}</b></span>
    <Icon name="swap" size={14} /></button>;
}

export function projColor(key: string) {
  const hues = [243, 199, 160, 28, 330, 270, 12, 186];
  let h = 0; for (const ch of key) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return `hsl(${hues[h % hues.length]} 70% 52%)`;
}

const APP_TYPE: Record<string, string> = { web: "Web", desktop: "Desktop", api: "API", mobile: "Mobile", mixed: "Misto", sap_gui: "SAP GUI" };
export const appTypeLabel = (t?: string) => APP_TYPE[t ?? ""] ?? t ?? "—";

export function ProjectCard({ p, active, onOpen, actions }: { p: any; active?: boolean; onOpen: () => void; actions?: ReactNode }) {
  return <article className={`pcard ${active ? "on" : ""}`}>
    <button className="pcard-main" onClick={onOpen} aria-pressed={active}>
      <span className="projdot lg" style={{ background: projColor(p.key) }}>{p.key.slice(0, 2)}</span>
      <span style={{ minWidth: 0, flex: 1 }}><b className="pcard-name">{p.name}</b>
        <span className="inline" style={{ gap: 6, marginTop: 4 }}><span className="chip nt">{p.key}</span><span className="chip info">{appTypeLabel(p.app_type)}</span>
          {active && <span className="chip ok">ativo</span>}</span></span>
    </button>
    <div className="pcard-stats"><span><b>{p.plans ?? 0}</b> planos</span><span>última execução <b>{p.last_execution_at ? new Date(p.last_execution_at).toLocaleDateString("pt-BR") : "—"}</b></span></div>
    {actions && <div className="pcard-actions">{actions}</div>}
  </article>;
}

function ProjectPicker({ allowAll }: { allowAll: boolean }) {
  const { projects, projectId, setProjectId, panel } = useApp();
  const [q, setQ] = useState("");
  const list = projects.filter(p => `${p.name} ${p.key}`.toLowerCase().includes(q.toLowerCase()));
  const pick = (id: number | null) => { setProjectId(id); panel(null); };
  return <div className="stack">
    {projects.length > 5 && <input type="search" placeholder="Buscar projeto…" value={q} onChange={e => setQ(e.target.value)} autoFocus aria-label="Buscar projeto" />}
    {allowAll && <button className={`pcard-row ${projectId === null ? "on" : ""}`} onClick={() => pick(null)}>
      <span className="projdot" style={{ background: "var(--muted2)" }}>∗</span><b>Todos os projetos</b></button>}
    <div className="pgrid sm">{list.map(p => <ProjectCard key={p.id} p={p} active={p.id === projectId} onOpen={() => pick(p.id)} />)}</div>
    {!list.length && <div className="empty">Nenhum projeto encontrado.</div>}
    <a className="btn" href="#/" onClick={() => panel(null)}>Gerenciar projetos</a>
  </div>;
}

export function Logo({ size = 30 }: { size?: number }) {
  // "P" de Provixa com o sinal de verificação dentro: a prova de que o sistema faz o que deve.
  // id do degradê único por instância: com ids repetidos, a cópia escondida (barra do celular) apagaria o fundo das outras
  const gid = "pg" + useId().replace(/[^a-zA-Z0-9]/g, "");
  return <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
    <defs><linearGradient id={gid} x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#6366F1" /><stop offset="1" stopColor="#06B6D4" /></linearGradient></defs>
    <rect x="1" y="1" width="30" height="30" rx="9" fill={`url(#${gid})`} />
    <path d="M10.5 24.5V7.5h6.2a6 6 0 0 1 0 12h-6.2" stroke="#fff" strokeWidth="2.8" fill="none" strokeLinecap="round" strokeLinejoin="round" />
    <path d="M14.1 13.6l1.9 1.9 3.3-3.6" stroke="#fff" strokeWidth="2.3" fill="none" strokeLinecap="round" strokeLinejoin="round" />
  </svg>;
}

// ---------- ícones (traço 1.8, 24×24; desenhados para o app, sem dependências) ----------
const P: Record<string, string> = {
  home: "M3 10.5 12 3l9 7.5M5 9v11h5v-6h4v6h5V9",
  folder: "M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2h8.5A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z",
  git: "M6 3v12M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 9a9 9 0 0 1-9 9",
  map: "M9 4 3 6.5v13L9 17l6 2.5 6-2.5v-13L15 6.5 9 4zM9 4v13M15 6.5v13",
  flow: "M4 5h6v4H4zM14 15h6v4h-6zM7 9v3a2 2 0 0 0 2 2h8v1",
  plan: "M9 4h6v3H9zM7 5.5H5.5A1.5 1.5 0 0 0 4 7v12.5A1.5 1.5 0 0 0 5.5 21h13a1.5 1.5 0 0 0 1.5-1.5V7a1.5 1.5 0 0 0-1.5-1.5H17M8 12l2 2 4-4M8 17h8",
  calendar: "M4 6.5A1.5 1.5 0 0 1 5.5 5h13A1.5 1.5 0 0 1 20 6.5v12a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18.5zM4 10h16M8 3v4M16 3v4",
  play: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM10 8.5v7l6-3.5z",
  pulse: "M3 12h4l3-7 4 14 3-7h4",
  bot: "M12 4v3M5 9.5A2.5 2.5 0 0 1 7.5 7h9A2.5 2.5 0 0 1 19 9.5v7a2.5 2.5 0 0 1-2.5 2.5h-9A2.5 2.5 0 0 1 5 16.5zM9.5 13h.01M14.5 13h.01M2 12v3M22 12v3",
  chart: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  spark: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z",
  shield: "M12 3 4.5 6v5.5c0 4.5 3.2 8.2 7.5 9.5 4.3-1.3 7.5-5 7.5-9.5V6zM9 12l2 2 4-4",
  download: "M12 4v11M7.5 10.5 12 15l4.5-4.5M5 20h14",
  gear: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 13.5l1.6 1.2-2 3.4-1.9-.7a7.4 7.4 0 0 1-2.1 1.2L14.7 21h-4l-.3-2.4a7.4 7.4 0 0 1-2.1-1.2l-1.9.7-2-3.4 1.6-1.2a7.6 7.6 0 0 1 0-2.4L4.4 9.9l2-3.4 1.9.7a7.4 7.4 0 0 1 2.1-1.2L10.7 3h4l.3 2.4a7.4 7.4 0 0 1 2.1 1.2l1.9-.7 2 3.4-1.6 1.2a7.6 7.6 0 0 1 0 2.4z",
  cpu: "M7 7h10v10H7zM10 10h4v4h-4zM9 3v4M15 3v4M9 17v4M15 17v4M3 9h4M3 15h4M17 9h4M17 15h4",
  server: "M4 5h16v6H4zM4 13h16v6H4zM8 8h.01M8 16h.01",
  lock: "M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3",
  users: "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21v-1a6 6 0 0 1 12 0v1M16 3.5a4 4 0 0 1 0 7M18 14a6 6 0 0 1 4 6v1",
  key: "M15 9a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM13.8 11.8 21 19v2h-3v-2h-2v-2h-2l-2.2-2.2",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
  sun: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4",
  moon: "M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z",
  auto: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 3v18",
  menu: "M4 6h16M4 12h16M4 18h16",
  logout: "M15 4h3.5A1.5 1.5 0 0 1 20 5.5v13a1.5 1.5 0 0 1-1.5 1.5H15M10 16l-4-4 4-4M6 12h10",
  check: "M5 12.5 10 17 19 7",
  swap: "M7 4 3 8l4 4M3 8h14M17 20l4-4-4-4M21 16H7",
  plus: "M12 5v14M5 12h14",
  edit: "M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4",
  eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  upload: "M12 16V5M7.5 9.5 12 5l4.5 4.5M5 20h14",
  globe: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18",
  chevron: "M9 6l6 6-6 6",
  "chevron-down": "M6 9l6 6 6-6",
  bell: "M6 16V11a6 6 0 0 1 12 0v5l2 2H4zM10 20a2 2 0 0 0 4 0",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21v-1a8 8 0 0 1 16 0v1",
  image: "M4 5.5A1.5 1.5 0 0 1 5.5 4h13A1.5 1.5 0 0 1 20 5.5v13a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18.5zM4 16l4.5-4.5 4 4L15 13l5 5M15.5 9.5h.01",
  film: "M4 5h16v14H4zM8 5v14M16 5v14M4 9h4M4 15h4M16 9h4M16 15h4",
  target: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM12 12h.01",
  layers: "M12 3 2 8l10 5 10-5zM2 13l10 5 10-5M2 17.5l10 5 10-5",
  access: "M12 6a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3zM5 8l7 1.5L19 8M12 9.5V14l-3 7M12 14l3 7",
  gauge: "M12 21a9 9 0 1 1 9-9M12 12l4.5-4.5M7 16h.01M5 12h.01M7 8h.01M12 6h.01",
  alert: "M12 3 2 20h20zM12 10v4.5M12 17.5h.01",
  file: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
  list: "M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01",
  back: "M15 6l-6 6 6 6",
  external: "M14 4h6v6M20 4l-9 9M18 14v5.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 19.5v-11A1.5 1.5 0 0 1 5.5 7H11",
  network: "M12 5a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM5 23a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM19 23a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM12 5v7M12 12l-7 7M12 12l7 7",
  terminal: "M4 5h16v14H4zM8 10l3 2.5L8 15M13 15h4",
  wand: "M15 4V2M15 10V8M19 6h2M9 6h2M17.8 3.2 19.2 1.8M12.2 8.8 10.8 10.2M17.8 8.8l1.4 1.4M3 21 13 11",
  send: "M4 12 20 4l-6 16-3-7-7-1zM11 13l4-4",
  chat: "M4 5h16v11H9l-5 4z",
  analytics: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  evidence: "M4 4h11l5 5v11H4zM14 4v6h6M8 14l2.5 2.5L16 11",
  play2: "M7 4v16l13-8z",
};
export type IconName = keyof typeof P;
export function Icon({ name, size = 16, className }: { name: IconName; size?: number; className?: string }) {
  if (!P[name]) return null;
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round"
    strokeLinejoin="round" aria-hidden="true" className={className}><path d={P[name]} /></svg>;
}

// ---------- notificações ----------
export type ToastT = { id: number; m: string; err?: boolean };
export function Toasts({ items, dismiss }: { items: ToastT[]; dismiss: (id: number) => void }) {
  return <div className="toasts" role="status" aria-live="polite">{items.map(t => <div key={t.id} className={`toast ${t.err ? "err" : ""}`}>
    <span>{t.m}</span><button className="x" onClick={() => dismiss(t.id)} aria-label="Fechar aviso">×</button></div>)}</div>;
}

// ---------- senha ----------
export function passwordScore(pw: string): number {
  if (!pw) return 0;
  let s = 0;
  if (pw.length >= 12) s++;
  if (pw.length >= 16) s++;
  if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) s++;
  if (/\d/.test(pw) && /[^\w\s]/.test(pw)) s++;
  if (pw.length < 12) s = Math.min(s, 1);
  return Math.max(1, Math.min(4, s));
}
export function PasswordInput({ value, onChange, autoComplete = "current-password", meter = false, label = "Senha", id }:
  { value: string; onChange: (v: string) => void; autoComplete?: string; meter?: boolean; label?: string; id?: string }) {
  const [show, setShow] = useState(false);
  const sc = passwordScore(value);
  return <label className="f">{label}
    <span className="pwwrap"><input id={id} type={show ? "text" : "password"} autoComplete={autoComplete} value={value} onChange={e => onChange(e.target.value)} />
      <button type="button" onClick={() => setShow(!show)} aria-pressed={show} aria-label={show ? "Ocultar senha" : "Mostrar senha"}>{show ? "Ocultar" : "Mostrar"}</button></span>
    {meter && value && <span className={`meter s${sc}`} aria-label={`Força da senha: ${["", "fraca", "razoável", "boa", "forte"][sc]}`}><i /><i /><i /><i /></span>}
  </label>;
}

// Botões de exportação reutilizáveis (usados na Observabilidade, Execuções, Relatórios)
import { downloadExport } from "./api";
export function ExportButtons({ kind, filters = {}, compact = false }: { kind: string; filters?: Record<string, any>; compact?: boolean }) {
  const { toast } = useApp();
  const go = async (format: string) => { try { await downloadExport({ kind, format, ...filters }); } catch (e: any) { toast(e.message, true); } };
  return <span className="inline" role="group" aria-label="Exportar">{!compact && <span className="sub" style={{ margin: 0 }}>Exportar:</span>}
    {["xlsx", "csv", "html", "json"].map(f => <button key={f} className="btn sm" onClick={() => go(f)}>{f.toUpperCase()}</button>)}</span>;
}

// Pergunta curta em diálogo próprio (substitui o prompt() do navegador): acessível, com tema e validação.
export function askText(o: { title: string; label: string; initial?: string; placeholder?: string; optional?: boolean; multiline?: boolean; ok?: string; help?: string }): Promise<string | null> {
  return new Promise(resolve => {
    const host = document.createElement("div"); document.body.appendChild(host);
    const root = createRoot(host);
    const done = (v: string | null) => { root.unmount(); host.remove(); resolve(v); };
    function Ask() {
      const [v, setV] = useState(o.initial ?? "");
      const ok = o.optional || v.trim().length > 0;
      const submit = () => ok && done(v.trim());
      return <div className="modal-bg ask-bg" onClick={() => done(null)}>
        <form className="modal" role="dialog" aria-modal="true" aria-label={o.title} onClick={e => e.stopPropagation()} onSubmit={e => { e.preventDefault(); submit(); }}
          onKeyDown={e => e.key === "Escape" && done(null)}>
          <h2 style={{ margin: 0 }}>{o.title}</h2>
          <label className="f">{o.label}
            {o.multiline ? <textarea autoFocus rows={4} value={v} placeholder={o.placeholder} onChange={e => setV(e.target.value)} />
              : <input autoFocus value={v} placeholder={o.placeholder} onChange={e => setV(e.target.value)} />}</label>
          {o.help && <div className="sub" style={{ margin: 0 }}>{o.help}</div>}
          <div className="inline" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => done(null)}>Cancelar</button>
            <button type="submit" className="btn p" disabled={!ok}>{o.ok ?? "Confirmar"}</button></div>
        </form></div>;
    }
    root.render(<Ask />);
  });
}

// ---------- arquivo OU texto: uma escolha clara, área de soltar e o arquivo escolhido visível ----------
export function FileOrText({ accept, hint, file, onFile, text, onText, textLabel = "Conteúdo", textPlaceholder, mono = false, rows = 10, allowText = true }: {
  accept?: string; hint?: ReactNode; file: File | null; onFile: (f: File | null) => void; text: string; onText: (t: string) => void;
  textLabel?: string; textPlaceholder?: string; mono?: boolean; rows?: number; allowText?: boolean;
}) {
  const [tab, setTab] = useState<"file" | "text">(text && !file ? "text" : "file");
  const [drag, setDrag] = useState(false);
  const id = useId();
  const kb = (n: number) => n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
  return <div className="stack" style={{ gap: 10 }}>
    {allowText && <div className="seg" role="tablist" aria-label="Como enviar">
      <button role="tab" aria-selected={tab === "file"} className={tab === "file" ? "on" : ""} onClick={() => { setTab("file"); onText(""); }}><Icon name="upload" size={14} />Enviar arquivo</button>
      <button role="tab" aria-selected={tab === "text"} className={tab === "text" ? "on" : ""} onClick={() => { setTab("text"); onFile(null); }}><Icon name="file" size={14} />Colar texto</button></div>}
    {tab === "file" ? (file
      ? <div className="filechip"><Icon name="file" size={20} /><div style={{ minWidth: 0, flex: 1 }}><b title={file.name}>{file.name}</b><div className="sub" style={{ margin: 0 }}>{kb(file.size)}{file.type ? ` · ${file.type}` : ""}</div></div>
          <label className="btn sm" htmlFor={id}>Trocar</label><button className="btn sm ghost" onClick={() => onFile(null)}>Remover</button>
          <input id={id} type="file" accept={accept} className="sr" onChange={e => onFile(e.target.files?.[0] ?? null)} /></div>
      : <label htmlFor={id} className={`dropzone ${drag ? "over" : ""}`} onDragOver={e => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
          onDrop={e => { e.preventDefault(); setDrag(false); const f = e.dataTransfer.files?.[0]; if (f) onFile(f); }}>
          <Icon name="upload" size={24} /><b>Arraste o arquivo aqui ou clique para escolher</b>
          {hint && <span className="sub" style={{ margin: 0 }}>{hint}</span>}
          <input id={id} type="file" accept={accept} className="sr" onChange={e => onFile(e.target.files?.[0] ?? null)} /></label>)
      : <label className="f">{textLabel}<textarea rows={rows} className={mono ? "mono" : undefined} value={text} onChange={e => onText(e.target.value)} placeholder={textPlaceholder} autoFocus /></label>}
  </div>;
}
