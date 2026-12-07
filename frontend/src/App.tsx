import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, session, setHandlers } from "./api";
import { AppCtx, License, Logo, Me } from "./ui";
import { Activation, FirstAdmin, Locked, Login } from "./pages/Access";
import { Dashboard } from "./pages/Dashboard";
import { Sources, GitPage, MappingPage, BpmPage } from "./pages/Knowledge";
import { PlansPage, PlanDetail, CodePage } from "./pages/Plans";
import { ExecutionsPage, ExecutionDetail, LivePage, AgentsPage } from "./pages/Runs";
import { VerdictsPage, GatesPage } from "./pages/Acceptance";
import { SchedulesPage } from "./pages/Schedules";
import { SettingsPage, UsersPage, LicensePage, ObservabilityPage } from "./pages/Admin";
import { ReportsPage } from "./pages/Reports";

// Menu agrupado pelo momento de uso: preparar → planejar → executar → avaliar; a parametrização fica junta no fim.
const NAV: { sec: string; items: [string, string][]; admin?: boolean }[] = [
  { sec: "Início", items: [["", "Visão geral"]] },
  { sec: "Preparar o projeto", items: [["fontes", "Projetos e fontes"], ["git", "Código-fonte (Git)"], ["mapa", "Mapeamento de telas"], ["bpm", "Processos (BPM)"]] },
  { sec: "Planejar", items: [["planos", "Planos de teste"], ["agenda", "Agendamentos"]] },
  { sec: "Executar e acompanhar", items: [["execucoes", "Execuções"], ["aovivo", "Monitor ao vivo"], ["agentes", "Agentes e aprovações"], ["obs", "Observabilidade"]] },
  { sec: "Avaliar e entregar", items: [["parecer", "Parecer da IA"], ["entrega", "Validação de entrega"], ["relatorios", "Relatórios e exportação"]] },
  { sec: "Parametrização", admin: true, items: [["config/geral", "Geral e diretórios"], ["config/ia", "Motor de IA"], ["config/maquinas", "Máquinas de execução"],
    ["config/cofre", "Cofre de segredos"], ["usuarios", "Usuários e acesso"], ["licenca", "Licença"]] },
];

function useHash() {
  const [h, setH] = useState(location.hash.slice(2));
  useEffect(() => { const f = () => setH(location.hash.slice(2)); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
  return h;
}

export default function App() {
  const [boot, setBoot] = useState<any>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [license, setLicense] = useState<License | null>(null);
  const [locked, setLocked] = useState<ApiError | null>(null);
  const [projects, setProjects] = useState<any[]>([]);
  const [projectId, setProjectIdState] = useState<number | null>(Number(localStorage.getItem("tp_project")) || null);
  const [toastMsg, setToast] = useState<{ m: string; err?: boolean } | null>(null);
  const hash = useHash();

  const toast = useCallback((m: string, err?: boolean) => { setToast({ m, err }); setTimeout(() => setToast(null), 4500); }, []);
  const loadBoot = useCallback(() => api.get("/api/public/bootstrap").then(setBoot).catch(() => setBoot({ error: true })), []);
  const refreshLicense = useCallback(async () => {
    try { const l = await api.cap<License>("license.status"); setLicense(l); if (l.status === "active") setLocked(null); } catch { /* */ }
  }, []);
  const loadMe = useCallback(async () => {
    if (!session.access) return;
    try { setMe(await api.cap<Me>("auth.me")); await refreshLicense(); } catch (e) { if ((e as ApiError).status === 401) { session.set(null, null); setMe(null); } }
  }, [refreshLicense]);
  const reloadProjects = useCallback(() => {
    api.cap<any[]>("projects.list").then(ps => { setProjects(ps); if (!projectId && ps[0]) setProjectId(ps[0].id); }).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const setProjectId = (id: number | null) => { setProjectIdState(id); id ? localStorage.setItem("tp_project", String(id)) : localStorage.removeItem("tp_project"); };

  useEffect(() => { setHandlers(e => { setLocked(e); refreshLicense(); }, () => setMe(null)); loadBoot(); loadMe(); }, [loadBoot, loadMe, refreshLicense]);
  useEffect(() => { if (me && license?.status === "active") reloadProjects(); }, [me, license?.status, reloadProjects]);

  const ctx = useMemo(() => me && license ? {
    me, license, projectId, setProjectId, projects, reloadProjects, toast, refreshLicense,
    can: (p: string) => me.permissions.includes(p), has: (m: string) => license.modules.includes(m),
  } : null, [me, license, projectId, projects, reloadProjects, toast, refreshLicense]);

  const toastEl = toastMsg && <div className={`toast ${toastMsg.err ? "err" : ""}`} role="status">{toastMsg.m}</div>;
  if (!boot) return <div className="lockwrap"><div style={{ color: "#fff" }}>Carregando…</div></div>;
  if (boot.error) return <div className="lockwrap"><div className="lockcard"><h1>Servidor indisponível</h1><p>Verifique se o serviço do Orqion Qortex está em execução.</p></div></div>;

  if (boot.needs_setup) {
    if (boot.license.status !== "active") return <>{toastEl}<Activation code={boot.license.installation_code} onDone={loadBoot} toast={toast} /></>;
    return <>{toastEl}<FirstAdmin onDone={loadBoot} toast={toast} /></>;
  }
  if (!me) return <>{toastEl}<Login onLogged={loadMe} toast={toast} licenseStatus={boot.license.status} /></>;
  if (!license || license.status !== "active" || locked) {
    return <>{toastEl}<Locked license={license} isAdmin={me.permissions.includes("license.manage")} toast={toast}
      onRenewed={async () => { setLocked(null); await refreshLicense(); loadBoot(); }} onLogout={() => { session.set(null, null); setMe(null); }} /></>;
  }

  const [page, ...rest] = hash.split("/");
  const param = rest.join("/");
  const route = (() => {
    switch (page) {
      case "": return <Dashboard />;
      case "fontes": return <Sources />;
      case "git": return <GitPage />;
      case "mapa": return <MappingPage />;
      case "bpm": return <BpmPage />;
      case "planos": return param === "gerar" ? <PlansPage openGenerate /> : param ? <PlanDetail id={Number(param)} /> : <PlansPage />;
      case "codigo": return <CodePage versionId={Number(param)} />;
      case "execucoes": return param ? <ExecutionDetail id={Number(param)} /> : <ExecutionsPage />;
      case "aovivo": return <LivePage />;
      case "agentes": return <AgentsPage />;
      case "agenda": return <SchedulesPage />;
      case "entrega": return <GatesPage />;
      case "parecer": return <VerdictsPage executionId={param ? Number(param) : null} />;
      case "relatorios": return <ReportsPage />;
      case "config": return <SettingsPage section={param || "geral"} />;
      case "obs": return <ObservabilityPage />;
      case "usuarios": return <UsersPage />;
      case "licenca": return <LicensePage />;
      default: return <div className="empty">Página não encontrada</div>;
    }
  })();
  const lic = ctx!.license;
  return <AppCtx.Provider value={ctx!}>
    <div className="app">
      <nav className="side" aria-label="Navegação principal">
        <div className="brand"><Logo /><div><b>Orqion Qortex</b><small>Testes com IA · on-premise · v1.1</small></div></div>
        {NAV.map(g => <div className="nav" key={g.sec}><div className="navsec">{g.sec}</div>
          {g.items.map(([k, l]) => {
            const on = hash === k || (k !== "" && (hash.startsWith(k + "/") || (k === "config/geral" && hash === "config")));
            return <a key={k} href={`#/${k}`} className={on ? "on" : ""} aria-current={on ? "page" : undefined}>{l}</a>;
          })}</div>)}
        <a className="licbox" href="#/licenca">Licença {lic.customer ? `· ${lic.customer}` : ""}<b>{lic.days_left} dias restantes</b>
          <div className="bar"><i style={{ width: `${Math.min(100, lic.days_left / 3.65)}%` }} /></div></a>
        <div className="inline" style={{ padding: "0 6px", justifyContent: "space-between" }}>
          <div><div style={{ color: "#fff", fontWeight: 600, fontSize: 13 }}>{me!.display_name}</div><div style={{ color: "#94A3B8", fontSize: 12 }}>{me!.email}</div></div>
          <button className="btn sm" onClick={async () => { await api.post("/api/auth/logout").catch(() => {}); session.set(null, null); setMe(null); }}>Sair</button>
        </div>
      </nav>
      <main className="content">{route}</main>
    </div>
    {toastEl}
  </AppCtx.Provider>;
}
