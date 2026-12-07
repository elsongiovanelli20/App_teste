import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";

// ---------- contexto global ----------
export type Me = { email: string; display_name: string; permissions: string[]; mfa_enabled: boolean };
export type License = { status: string; reason: string; days_left: number; modules: string[]; customer?: string; valid_until?: string; installation_code: string };
type Ctx = {
  me: Me; license: License; projectId: number | null; setProjectId: (id: number | null) => void;
  projects: any[]; reloadProjects: () => void; toast: (m: string, err?: boolean) => void; can: (p: string) => boolean; has: (m: string) => boolean;
  refreshLicense: () => void;
};
export const AppCtx = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(AppCtx);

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

export function Page({ kicker, title, sub, actions, children }: { kicker?: string; title: string; sub?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return <>
    <header className="head"><div>{kicker && <div className="lbl">{kicker}</div>}<h1 style={{ marginTop: 4 }}>{title}</h1>{sub && <div className="sub">{sub}</div>}</div>
      {actions && <div className="inline">{actions}</div>}</header>
    {children}
  </>;
}

export function Card({ title, actions, children, className = "", style }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; style?: React.CSSProperties }) {
  return <section className={`card ${className}`} style={style}>
    {(title || actions) && <div className="inline" style={{ justifyContent: "space-between", padding: "14px 16px 0" }}><h2>{title}</h2>{actions}</div>}
    <div style={{ padding: 16 }}>{children}</div>
  </section>;
}

export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  useEffect(() => { const h = (e: KeyboardEvent) => e.key === "Escape" && onClose(); window.addEventListener("keydown", h); return () => window.removeEventListener("keydown", h); }, [onClose]);
  return <div className="modal-bg" onClick={onClose}><div className="modal" role="dialog" aria-modal="true" aria-label={title} onClick={e => e.stopPropagation()}>
    <div className="inline" style={{ justifyContent: "space-between" }}><h2>{title}</h2><button className="btn sm" onClick={onClose} aria-label="Fechar">Fechar</button></div>
    {children}</div></div>;
}

export function Loading({ what = "Carregando" }: { what?: string }) { return <div className="empty">{what}…</div>; }
export function ErrorBox({ e }: { e: ApiError | null }) { return e ? <div className="msg bad">{e.message}</div> : null; }

export function ProjectSelect({ allowAll = false }: { allowAll?: boolean }) {
  const { projects, projectId, setProjectId } = useApp();
  return <label className="inline" style={{ fontSize: 13 }}><span className="sr">Projeto</span>
    <select value={projectId ?? ""} onChange={e => setProjectId(e.target.value ? Number(e.target.value) : null)} style={{ width: 240 }}>
      {allowAll && <option value="">Todos os projetos</option>}
      {projects.map(p => <option key={p.id} value={p.id}>{p.name} ({p.key})</option>)}
    </select></label>;
}

export function Logo({ size = 30 }: { size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 28 28" aria-hidden="true"><rect x="1" y="1" width="26" height="26" rx="7" fill="#1D4ED8" /><path d="M8 14.5l4 4 8-9" stroke="#fff" strokeWidth="2.5" fill="none" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}

// Botões de exportação reutilizáveis (usados na Observabilidade, Execuções, Relatórios)
import { downloadExport } from "./api";
export function ExportButtons({ kind, filters = {}, compact = false }: { kind: string; filters?: Record<string, any>; compact?: boolean }) {
  const { toast } = useApp();
  const go = async (format: string) => { try { await downloadExport({ kind, format, ...filters }); } catch (e: any) { toast(e.message, true); } };
  return <span className="inline" role="group" aria-label="Exportar">{!compact && <span className="sub" style={{ margin: 0 }}>Exportar:</span>}
    {["xlsx", "csv", "html", "json"].map(f => <button key={f} className="btn sm" onClick={() => go(f)}>{f.toUpperCase()}</button>)}</span>;
}
