import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, session, setHandlers } from "./api";
import { AppCtx, Drawer, peekClick, registerRouter, Icon, IconName, License, Logo, Me, PanelSpec, ProjectSelect, Toasts, ToastT, useApp, useCap } from "./ui";
import { Activation, FirstAdmin, Locked, Login, MfaEnroll } from "./pages/Access";
import { Dashboard } from "./pages/Dashboard";
import { Sources, GitPage, MappingPage } from "./pages/Knowledge";
import { ProjectsPage, ProjectWorkspace } from "./pages/Projects";
import { AssistantPage } from "./pages/Assistant";
import { AnalyticsPage } from "./pages/Analytics";
import { EvidencePage } from "./pages/Evidence";
import { ExecutionView } from "./pages/Run";
import { PlansPage, PlanDetail, CodePage } from "./pages/Plans";
import { ExecutionsPage, LivePage, AgentsPage } from "./pages/Runs";
import { VerdictsPage, GatesPage } from "./pages/Acceptance";
import { SchedulesPage } from "./pages/Schedules";
import { ConfigPage } from "./pages/Admin";
import { ReportsPage } from "./pages/Reports";
import { AccountPage } from "./pages/Account";
import { TriagePage } from "./pages/Triage";

export const VERSION = "1.4.0";

// Menu agrupado pelo momento de uso: preparar → planejar → executar → avaliar; a administração fica num item só (com abas).
type NavItem = [string, string, IconName, string?, string?];   // rota, rótulo, ícone, módulo de licença, permissão
const NAV: { sec: string; items: NavItem[]; admin?: boolean }[] = [
  { sec: "Início", items: [["", "Visão geral", "home"], ["assistente", "Assistente", "chat"]] },
  { sec: "Projetos", items: [["projetos", "Apps em teste", "folder"], ["planos", "Planos de teste", "plan"], ["agenda", "Agendamentos", "calendar", "scheduler"]] },
  { sec: "Executar", items: [["execucoes", "Execuções", "play"], ["aovivo", "Monitor ao vivo", "pulse", "observability"],
    ["agentes", "Agentes e aprovações", "bot", "agents"]] },
  { sec: "Resultados", items: [["evidencias", "Evidências", "evidence"], ["analises", "Análises e painéis", "analytics"], ["triagem", "Triagem de falhas", "flow"],
    ["parecer", "Parecer da IA", "spark"], ["entrega", "Validação de entrega", "shield", "quality_gate"], ["relatorios", "Relatórios e exportação", "download"]] },
  { sec: "Administração", admin: true, items: [["config", "Configurações", "gear"]] },
];
const CONFIG_SUB: [string, string, IconName][] = [["config/geral", "Geral e diretórios", "gear"], ["config/ia", "Motor de IA", "cpu"], ["config/maquinas", "Máquinas de execução", "server"],
  ["config/cofre", "Cofre de segredos", "lock"], ["config/integracoes", "Integrações e notificações", "bell"], ["config/usuarios", "Usuários e acesso", "users"], ["config/licenca", "Licença", "key"]];
const ALL_ITEMS = [...NAV.flatMap(g => g.items.filter(i => i[0] !== "config").map(i => ({ sec: g.sec, admin: !!g.admin, route: i[0], label: i[1], icon: i[2], module: i[3] }))),
  ...CONFIG_SUB.map(([route, label, icon]) => ({ sec: "Configurações", admin: true, route, label, icon, module: undefined as string | undefined }))];

// Grupos do menu que o usuário recolheu (lembrado no navegador)
function useCollapsed(): [Set<string>, (s: string) => void] {
  const [c, setC] = useState<Set<string>>(() => new Set(JSON.parse(localStorage.getItem("tp_nav_closed") || "[]")));
  return [c, (sec: string) => setC(prev => { const n = new Set(prev); n.has(sec) ? n.delete(sec) : n.add(sec); localStorage.setItem("tp_nav_closed", JSON.stringify([...n])); return n; })];
}

// Contador de ações de agentes aguardando aprovação
function ApprovalBadge() {
  const { can, has } = useApp();
  const q = useCap<any[]>(can("agents.approve") && has("agents") ? "agents.approvals_pending" : null, {}, { poll: 15000 });
  const n = q.data?.length ?? 0;
  return n ? <span className="badge" aria-label={`${n} aguardando aprovação`}>{n}</span> : null;
}

function useHash() {
  const [h, setH] = useState(location.hash.slice(2));
  useEffect(() => { const f = () => setH(location.hash.slice(2)); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
  return h;
}

// Tema: claro, escuro ou o do sistema; guardado no navegador
type Theme = "auto" | "light" | "dark";
function useTheme(): [Theme, () => void] {
  const [t, setT] = useState<Theme>(() => (localStorage.getItem("tp_theme") as Theme) || "auto");
  useEffect(() => { document.documentElement.dataset.theme = t; localStorage.setItem("tp_theme", t); }, [t]);
  return [t, () => setT(t === "auto" ? "light" : t === "light" ? "dark" : "auto")];
}

export function renderRoute(page: string, rest: string[], hash: string) {
  const param = rest.join("/");
    switch (page) {
    case "": return <Dashboard />;
    case "projetos": return param ? <ProjectWorkspace id={Number(rest[0])} tab={rest[1] ?? "resumo"} /> : <ProjectsPage />;
    case "assistente": return <AssistantPage mode={param} />;
    case "analises": return <AnalyticsPage section={param} />;
    case "evidencias": return <EvidencePage id={param ? Number(param) : undefined} />;
    case "fontes": return <Sources />;
    case "git": return <GitPage />;
    case "mapa": return <MappingPage />;
    case "bpm": return <ProjectsPage />;
    case "planos": return param === "gerar" ? <PlansPage openGenerate /> : param ? <PlanDetail id={Number(param)} /> : <PlansPage />;
    case "codigo": return <CodePage versionId={Number(param)} />;
    case "execucoes": return param ? <ExecutionView id={Number(param)} /> : <ExecutionsPage />;
    case "aovivo": return <LivePage />;
    case "agentes": return <AgentsPage />;
    case "agenda": return <SchedulesPage />;
    case "entrega": return <GatesPage />;
    case "triagem": return <TriagePage />;
    case "parecer": return <VerdictsPage executionId={param ? Number(param) : null} />;
    case "relatorios": return <ReportsPage />;
    case "config": return <ConfigPage section={param || "geral"} />;
    case "obs": return <AnalyticsPage section="operacao" />;
    case "usuarios": return <ConfigPage section="usuarios" />;
    case "licenca": return <ConfigPage section="licenca" />;
    case "conta": return <AccountPage />;
    default: return <div className="card empty"><h2>Página não encontrada</h2><p className="sub">O endereço #{hash} não existe. <a href="#/">Voltar ao início</a></p></div>;
  }
}

export default function App() {
  const [boot, setBoot] = useState<any>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [license, setLicense] = useState<License | null>(null);
  const [locked, setLocked] = useState<ApiError | null>(null);
  const [projects, setProjects] = useState<any[]>([]);
  const [projectId, setProjectIdState] = useState<number | null>(Number(localStorage.getItem("tp_project")) || null);
  const [toasts, setToasts] = useState<ToastT[]>([]);
  const [menuOpen, setMenuOpen] = useState(false);
  const [palette, setPalette] = useState(false);
  // pilha de painéis: um painel aberto a partir de outro ganha "Voltar"
  const [panels, setPanels] = useState<PanelSpec[]>([]);
  const panelSpec = panels[panels.length - 1] ?? null;
  const setPanel = useCallback((p: PanelSpec | null) => setPanels(st => !p ? [] : (p.route && st.length ? [...st, p].slice(-8) : [p])), []);
  useEffect(() => { registerRouter(href => { const [pg, ...r] = href.replace(/^#\/?/, "").split("/"); return renderRoute(pg, r, href.slice(2)); }, setPanel); }, [setPanel]);
  const [collapsed, toggleSec] = useCollapsed();
  const [theme, cycleTheme] = useTheme();
  const hash = useHash();
  useEffect(() => { setPanels([]); }, [hash]);   // navegou de verdade: fecha os painéis

  const dismiss = useCallback((id: number) => setToasts(ts => ts.filter(t => t.id !== id)), []);
  const toast = useCallback((m: string, err?: boolean) => {
    const id = Date.now() + Math.random();
    setToasts(ts => [...ts.slice(-3), { id, m, err }]);
    setTimeout(() => dismiss(id), err ? 7000 : 4500);
  }, [dismiss]);
  const loadBoot = useCallback(() => api.get("/api/public/bootstrap").then(setBoot).catch(() => setBoot({ error: true })), []);
  const refreshLicense = useCallback(async () => {
    try { const l = await api.cap<License>("license.status"); setLicense(l); if (l.status === "active") setLocked(null); } catch { /* */ }
  }, []);
  const loadMe = useCallback(async () => {
    if (!session.access) return;
    try { setMe(await api.cap<Me>("auth.me")); await refreshLicense(); } catch (e) { if ((e as ApiError).status === 401) { session.set(null, null); setMe(null); } }
  }, [refreshLicense]);
  const reloadProjects = useCallback(() => {
    api.cap<any[]>("projects.list").then(ps => {
      setProjects(ps);
      setProjectIdState(cur => { const ok = cur && ps.some(p => p.id === cur) ? cur : ps[0]?.id ?? null; ok ? localStorage.setItem("tp_project", String(ok)) : localStorage.removeItem("tp_project"); return ok; });
    }).catch(() => {});
  }, []);
  const setProjectId = (id: number | null) => { setProjectIdState(id); id ? localStorage.setItem("tp_project", String(id)) : localStorage.removeItem("tp_project"); };
  const logout = useCallback(async () => { await api.post("/api/auth/logout").catch(() => {}); session.set(null, null); setMe(null); }, []);

  useEffect(() => { setHandlers(e => { setLocked(e); refreshLicense(); }, () => setMe(null)); loadBoot(); loadMe(); }, [loadBoot, loadMe, refreshLicense]);
  useEffect(() => { if (me && !me.mfa_enroll_required && license?.status === "active") reloadProjects(); }, [me, license?.status, reloadProjects]);
  useEffect(() => { setMenuOpen(false); setPanel(null); window.scrollTo(0, 0); }, [hash]);

  // Ctrl+K / ⌘K abre a paleta de comandos
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette(p => !p); } };
    window.addEventListener("keydown", h); return () => window.removeEventListener("keydown", h);
  }, []);

  const ctx = useMemo(() => me && license ? {
    me, license, projectId, setProjectId, projects, reloadProjects, toast, refreshLicense, panel: setPanel,
    can: (p: string) => me.permissions.includes(p), has: (m: string) => license.modules.includes(m),
  } : null, [me, license, projectId, projects, reloadProjects, toast, refreshLicense]);

  const [page, ...rest] = hash.split("/");
  const current = ALL_ITEMS.find(i => i.route && (hash === i.route || hash.startsWith(i.route + "/"))) ?? (page === "conta" ? { label: "Minha conta" } : page === "config" ? { label: "Configurações" } : ALL_ITEMS[0]);
  useEffect(() => { document.title = `${current?.label ?? "Provixa.IA"} · Provixa.IA`; }, [current?.label]);

  const toastEl = <Toasts items={toasts} dismiss={dismiss} />;
  if (!boot) return <div className="lockwrap"><span className="spin" style={{ color: "#fff", width: 28, height: 28 }} role="status" aria-label="Carregando" /></div>;
  if (boot.error) return <div className="lockwrap"><div className="lockcard"><h1>Servidor indisponível</h1><p className="sub">Verifique se o serviço do Provixa.IA está em execução e recarregue a página.</p>
    <button className="btn p" onClick={() => { setBoot(null); loadBoot(); }}>Tentar de novo</button></div></div>;

  if (boot.needs_setup) {
    if (boot.license.status !== "active") return <>{toastEl}<Activation code={boot.license.installation_code} onDone={loadBoot} toast={toast} /></>;
    return <>{toastEl}<FirstAdmin onDone={loadBoot} toast={toast} /></>;
  }
  if (!me) return <>{toastEl}<Login onLogged={loadMe} toast={toast} licenseStatus={boot.license.status} /></>;
  if (me.mfa_enroll_required) return <>{toastEl}<MfaEnroll me={me} toast={toast} onDone={loadMe} onLogout={logout} /></>;
  if (!license || license.status !== "active" || locked) {
    return <>{toastEl}<Locked license={license} isAdmin={me.permissions.includes("license.manage")} toast={toast}
      onRenewed={async () => { setLocked(null); await refreshLicense(); loadBoot(); }} onLogout={logout} /></>;
  }

  const route = renderRoute(page, rest, hash);
  const lic = ctx!.license;
  const isAdmin = me.permissions.some(p => ["settings.manage", "users.manage", "license.manage", "machines.manage"].includes(p));
  const visible = (i: { admin: boolean; module?: string }) => (!i.admin || isAdmin) && (!i.module || lic.modules.includes(i.module));
  const initials = me.display_name.split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0]?.toUpperCase()).join("") || "?";
  const themeLabel = { auto: "Tema: automático", light: "Tema: claro", dark: "Tema: escuro" }[theme];

  return <AppCtx.Provider value={ctx!}>
    <div className={`app ${menuOpen ? "menu-open" : ""}`}>
      <div className="topbar">
        <button className="iconbtn" onClick={() => setMenuOpen(true)} aria-label="Abrir menu"><Icon name="menu" /></button>
        <Logo size={24} /><b style={{ flex: 1 }}>{current?.label}</b>
        <button className="iconbtn" onClick={() => setPalette(true)} aria-label="Buscar"><Icon name="search" /></button>
      </div>
      <div className="scrim" onClick={() => setMenuOpen(false)} />
      <nav className="side" aria-label="Navegação principal">
        <div className="brand"><Logo /><div><b>Provixa.IA</b><small>Testes com IA · on-premise · v{VERSION}</small></div></div>
        <div className="side-proj">{projects.length > 0 ? <ProjectSelect /> : <a className="projchip" href="#/"><span className="projdot">+</span><span className="pc-t"><small>Projeto</small><b>Criar o primeiro</b></span></a>}</div>
        <button className="search-trigger" onClick={() => setPalette(true)}><Icon name="search" size={14} />Ir para…<kbd>Ctrl K</kbd></button>
        <div className="navscroll">
        {NAV.map(g => {
          const items = g.items.filter(([, , , mod]) => visible({ admin: !!g.admin, module: mod }));
          if (!items.length) return null;
          const closed = collapsed.has(g.sec) && !items.some(([k]) => k !== "" && (hash === k || hash.startsWith(k + "/")));
          return <div className="nav" key={g.sec}>
            {g.sec !== "Início" && <button className="navsec" onClick={() => toggleSec(g.sec)} aria-expanded={!closed}>{g.sec}<Icon name="chevron" size={12} className={closed ? "" : "rot"} /></button>}
            {!closed && items.map(([k, l, ic]) => {
              const on = k === "" ? hash === "" : hash === k || hash.startsWith(k + "/") || (k === "config" && ["usuarios", "licenca"].includes(page));
              return <a key={k} href={`#/${k}`} className={on ? "on" : ""} aria-current={on ? "page" : undefined}><Icon name={ic} />{l}{k === "agentes" && <ApprovalBadge />}</a>;
            })}</div>;
        })}
        </div>
        <a className={`licbox ${lic.days_left <= 30 ? "warn" : ""}`} href={me.permissions.includes("license.manage") ? "#/config/licenca" : "#/"}>Licença {lic.customer ? `· ${lic.customer}` : ""}
          <b>{lic.days_left} dias restantes</b><div className="bar"><i style={{ width: `${Math.min(100, lic.days_left / 3.65)}%` }} /></div></a>
        <div className="userbox">
          <a href="#/conta" className="avatar" title="Minha conta" aria-label="Minha conta">{initials}</a>
          <div className="who"><b>{me.display_name}</b><span>{me.email}</span></div>
          <button className="iconbtn" onClick={cycleTheme} title={themeLabel} aria-label={themeLabel}><Icon name={theme === "dark" ? "moon" : theme === "light" ? "sun" : "auto"} /></button>
          <button className="iconbtn" onClick={logout} title="Sair" aria-label="Sair"><Icon name="logout" /></button>
        </div>
      </nav>
      <main className="content" id="conteudo" onClickCapture={e => peekClick(e)}>{route}</main>
    </div>
    {palette && <Palette onClose={() => setPalette(false)} items={ALL_ITEMS.filter(visible)} projects={projects} setProject={setProjectId}
      extra={[{ label: "Testar um app novo (assistente guiado)", route: "assistente/novo", icon: "plus" as IconName }, { label: "Minha conta e segurança", route: "conta", icon: "user" as IconName },
        { label: "Gerar novo plano de teste", route: "planos/gerar", icon: "spark" as IconName }, { label: "Uso da IA e economia de tokens", route: "analises/ia", icon: "cpu" as IconName }]}
      onTheme={cycleTheme} onLogout={logout} />}
    {panelSpec && <Drawer spec={panelSpec} onClose={() => setPanel(null)} onBack={panels.length > 1 ? () => setPanels(st => st.slice(0, -1)) : undefined} />}
    {toastEl}
  </AppCtx.Provider>;
}

// ---------- paleta de comandos ----------
type PalItem = { label: string; hint?: string; icon: IconName; run: () => void };
function Palette({ onClose, items, projects, setProject, extra, onTheme, onLogout }: {
  onClose: () => void; items: { label: string; sec: string; route: string; icon: IconName }[]; projects: any[]; setProject: (id: number) => void;
  extra: { label: string; route: string; icon: IconName }[]; onTheme: () => void; onLogout: () => void;
}) {
  const [q, setQ] = useState(""); const [sel, setSel] = useState(0);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => { ref.current?.focus(); }, []);
  const go = (r: string) => () => { location.hash = `#/${r}`; };
  const all: PalItem[] = [
    ...items.map(i => ({ label: i.label, hint: i.sec, icon: i.icon, run: go(i.route) })),
    ...extra.map(i => ({ label: i.label, hint: "Ação", icon: i.icon, run: go(i.route) })),
    ...projects.map(p => ({ label: `Projeto: ${p.name}`, hint: p.key, icon: "folder" as IconName, run: () => setProject(p.id) })),
    { label: "Alternar tema (automático / claro / escuro)", hint: "Aparência", icon: "moon", run: onTheme },
    { label: "Sair", hint: "Sessão", icon: "logout", run: onLogout },
  ];
  const norm = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const list = q ? all.filter(i => norm(`${i.label} ${i.hint ?? ""}`).includes(norm(q))) : all;
  const pick = (i?: PalItem) => { if (i) { i.run(); onClose(); } };
  return <div className="modal-bg palette-bg" onClick={onClose}>
    <div className="palette" role="dialog" aria-modal="true" aria-label="Paleta de comandos" onClick={e => e.stopPropagation()}>
      <input ref={ref} value={q} placeholder="Ir para uma tela, trocar de projeto, executar uma ação…" aria-label="Buscar"
        onChange={e => { setQ(e.target.value); setSel(0); }}
        onKeyDown={e => {
          if (e.key === "Escape") onClose();
          else if (e.key === "ArrowDown") { e.preventDefault(); setSel(s => Math.min(s + 1, list.length - 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setSel(s => Math.max(s - 1, 0)); }
          else if (e.key === "Enter") pick(list[sel]);
        }} />
      <ul role="listbox">{list.slice(0, 40).map((i, n) => <li key={i.label + n} role="option" aria-selected={n === sel} className={n === sel ? "on" : ""}
        onMouseEnter={() => setSel(n)} onClick={() => pick(i)}><Icon name={i.icon} />{i.label}{i.hint && <small>{i.hint}</small>}</li>)}
        {!list.length && <li className="sub">Nada encontrado para “{q}”.</li>}</ul>
      <div className="foot"><span><kbd>↑↓</kbd> navegar</span><span><kbd>Enter</kbd> abrir</span><span><kbd>Esc</kbd> fechar</span></div>
    </div>
  </div>;
}
