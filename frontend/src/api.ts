// Cliente da API. Todas as telas usam as mesmas "capacidades" expostas no MCP (POST /api/cap/<nome>).
export type ApiError = { status: number; error: string; message: string; [k: string]: unknown };

const store = {
  get access() { return sessionStorage.getItem("tp_access"); },
  get refresh() { return sessionStorage.getItem("tp_refresh"); },
  set(access: string | null, refresh?: string | null) {
    access ? sessionStorage.setItem("tp_access", access) : sessionStorage.removeItem("tp_access");
    if (refresh !== undefined) refresh ? sessionStorage.setItem("tp_refresh", refresh) : sessionStorage.removeItem("tp_refresh");
  },
};
export const session = store;

let onLocked: ((e: ApiError) => void) | null = null;
let onAuthLost: (() => void) | null = null;
export function setHandlers(locked: (e: ApiError) => void, authLost: () => void) { onLocked = locked; onAuthLost = authLost; }

async function raw(path: string, init: RequestInit = {}, retry = true): Promise<any> {
  const headers: Record<string, string> = { ...(init.headers as Record<string, string>) };
  if (!(init.body instanceof FormData) && init.body) headers["Content-Type"] = "application/json";
  if (store.access) headers.Authorization = `Bearer ${store.access}`;
  const r = await fetch(path, { ...init, headers });
  if (r.status === 401 && retry && store.refresh && !path.startsWith("/api/auth/")) {
    const rr = await fetch("/api/auth/refresh", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh_token: store.refresh }) });
    if (rr.ok) { const t = await rr.json(); store.set(t.access_token, t.refresh_token); return raw(path, init, false); }
    store.set(null, null); onAuthLost?.();
  }
  const text = await r.text();
  const data = text ? JSON.parse(text) : null;
  if (!r.ok) {
    const err: ApiError = { status: r.status, error: data?.error ?? "erro", message: data?.message ?? data?.detail ?? r.statusText, ...data };
    if (r.status === 423) onLocked?.(err);
    throw err;
  }
  return data;
}

export const api = {
  get: (p: string) => raw(p),
  post: (p: string, body?: unknown) => raw(p, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
  upload: (p: string, form: FormData) => raw(p, { method: "POST", body: form }),
  cap: <T = any>(name: string, args: Record<string, unknown> = {}) => raw(`/api/cap/${name}`, { method: "POST", body: JSON.stringify(args) }) as Promise<T>,
};

export function fmtDate(s?: string | null) {
  if (!s) return "—";
  const d = new Date(s);
  return d.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}
export function fmtDay(s?: string | null) { return s ? new Date(s).toLocaleDateString("pt-BR") : "—"; }
export function fmtDur(sec?: number | null) {
  if (sec == null) return "—";
  const m = Math.floor(sec / 60), s = Math.round(sec % 60);
  return m ? `${m}m ${String(s).padStart(2, "0")}s` : `${s}s`;
}

// Abre arquivo protegido (evidência, relatório) numa nova aba, enviando o token.
export async function openProtected(url: string) {
  const r = await fetch(url, { headers: { Authorization: `Bearer ${session.access}` } });
  if (!r.ok) { alert("Arquivo indisponível"); return; }
  const blob = await r.blob();
  window.open(URL.createObjectURL(blob), "_blank", "noopener");
}
export const fileUrl = (path: string) => `/api/files?path=${encodeURIComponent(path)}`;

// Baixa um relatório exportado (CSV, XLSX, JSON, HTML) respeitando os filtros.
export async function downloadExport(params: Record<string, string | number | null | undefined>) {
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => [k, String(v)]));
  const r = await fetch(`/api/reports/export?${qs}`, { headers: { Authorization: `Bearer ${session.access}` } });
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw { status: r.status, message: e.message ?? "Falha ao exportar" }; }
  const name = (r.headers.get("content-disposition") ?? "").match(/filename="([^"]+)"/)?.[1] ?? "relatorio";
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a"); a.href = url; a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(url), 5000);
}

// Busca protegida → URL local (blob). Usada pelo visualizador interno (iframe/img/video) e pelos downloads.
export async function protectedBlob(url: string): Promise<{ url: string; type: string; name: string }> {
  const r = await fetch(url, { headers: { Authorization: `Bearer ${session.access}` } });
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw { status: r.status, message: e.message ?? "Arquivo indisponível" }; }
  const name = decodeURIComponent((r.headers.get("content-disposition") ?? "").match(/filename\*?=(?:UTF-8'')?"?([^";]+)"?/)?.[1] ?? url.split("/").pop() ?? "arquivo");
  const blob = await r.blob();
  return { url: URL.createObjectURL(blob), type: blob.type, name };
}
export async function downloadProtected(url: string, fallbackName?: string) {
  const b = await protectedBlob(url);
  const a = document.createElement("a"); a.href = b.url; a.download = fallbackName ?? b.name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(b.url), 10000);
}
export const previewUrl = (path: string) => `/api/files/preview?path=${encodeURIComponent(path)}`;
export const downloadUrl = (path: string) => `/api/files?path=${encodeURIComponent(path)}&download=1`;
export function fmtBytes(n?: number | null) {
  if (n == null) return "—";
  const u = ["B", "KB", "MB", "GB"]; let i = 0; let v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(v < 10 && i ? 1 : 0)} ${u[i]}`;
}

/** "Plano v1" + "v1" não vira "Plano v1 v1". */
export function planLabel(plan?: string | null, version?: string | null): string {
  const p = plan ?? "", v = version ?? "";
  return !v || p.endsWith(v) ? p : `${p} ${v}`;
}
