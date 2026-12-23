// Visualizador interno de evidências e documentos: imagem (com as caixas dos achados), vídeo, PDF, Word, Excel, CSV,
// JSON/HAR, texto e HTML capturado (sem scripts). Navega entre os arquivos da lista e baixa o original.
import { useEffect, useState } from "react";
import { downloadProtected, downloadUrl, fmtBytes, previewUrl, protectedBlob } from "./api";
import { Icon, useApp } from "./ui";

export type ViewFile = { path: string; name: string; view?: string; kind?: string; bytes?: number | null; caption?: string;
  boxes?: { x: number; y: number; w: number; h: number; label?: string; tone?: string }[]; viewport?: { w: number; h: number } };

const VIEW_LABEL: Record<string, string> = { image: "Imagem", video: "Vídeo", audio: "Áudio", pdf: "PDF", word: "Word", excel: "Excel", table: "Planilha",
  html: "Página capturada", text: "Texto", zip: "Pacote", binary: "Arquivo" };
export const viewOf = (name: string) => {
  const s = name.toLowerCase().split(".").pop() ?? "";
  if (["png", "jpg", "jpeg", "gif", "webp", "bmp"].includes(s)) return "image";
  if (["webm", "mp4"].includes(s)) return "video";
  if (s === "pdf") return "pdf"; if (s === "docx") return "word"; if (["xlsx", "xlsm"].includes(s)) return "excel";
  if (["csv", "tsv"].includes(s)) return "table"; if (["html", "htm"].includes(s)) return "html"; if (s === "zip") return "zip";
  return ["txt", "log", "md", "py", "json", "jsonl", "har", "xml", "yaml", "yml", "sql", "bpmn", "feature"].includes(s) ? "text" : "binary";
};

export function Shot({ src, boxes, viewport, alt }: { src: string; boxes?: ViewFile["boxes"]; viewport?: { w: number; h: number }; alt: string }) {
  const [nat, setNat] = useState<{ w: number; h: number } | null>(null);
  const base = viewport ?? nat;
  return <div className="shotbox">
    <img src={src} alt={alt} onLoad={e => setNat({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })} />
    {base && boxes?.map((b, i) => <span key={i} className={`hl ${b.tone ?? "bad"}`} title={b.label}
      style={{ left: `${(b.x / base.w) * 100}%`, top: `${(b.y / base.h) * 100}%`, width: `${(b.w / base.w) * 100}%`, height: `${(b.h / base.h) * 100}%` }}>
      {b.label && <em>{b.label}</em>}</span>)}
  </div>;
}

export function FileViewer({ files, start = 0 }: { files: ViewFile[]; start?: number }) {
  const { toast } = useApp();
  const [i, setI] = useState(start);
  const [blob, setBlob] = useState<{ url: string; type: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const f = files[i];
  const view = f?.view ?? viewOf(f?.name ?? "");
  useEffect(() => {
    if (!f) return;
    let url: string | null = null; setBlob(null); setErr(null);
    if (view === "binary") return;
    protectedBlob(previewUrl(f.path)).then(b => { url = b.url; setBlob(b); }).catch(e => setErr(e.message));
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [f?.path, view]);
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "ArrowRight") setI(x => Math.min(files.length - 1, x + 1)); if (e.key === "ArrowLeft") setI(x => Math.max(0, x - 1)); };
    window.addEventListener("keydown", h); return () => window.removeEventListener("keydown", h);
  }, [files.length]);
  if (!f) return <div className="empty">Nenhum arquivo.</div>;
  return <div className="fviewer">
    <div className="fv-bar">
      <button className="iconbtn" disabled={i === 0} onClick={() => setI(i - 1)} aria-label="Anterior"><Icon name="back" /></button>
      <div className="fv-name"><b title={f.name}>{f.name}</b><span className="sub">{VIEW_LABEL[view] ?? view}{f.bytes ? ` · ${fmtBytes(f.bytes)}` : ""} · {i + 1} de {files.length}{f.caption ? ` · ${f.caption}` : ""}</span></div>
      <button className="iconbtn" disabled={i === files.length - 1} onClick={() => setI(i + 1)} aria-label="Próximo"><Icon name="chevron" /></button>
      <button className="btn sm" onClick={() => downloadProtected(downloadUrl(f.path), f.name).catch(e => toast(e.message, true))}><Icon name="download" size={14} />Baixar</button>
    </div>
    <div className="fv-body">
      {err && <div className="msg bad">{err}</div>}
      {view === "binary" && <div className="empty">Sem pré-visualização para este tipo. Use “Baixar”.</div>}
      {!blob && !err && view !== "binary" && <div className="empty"><span className="spin" role="status" aria-label="Carregando" /></div>}
      {blob && view === "image" && <Shot src={blob.url} boxes={f.boxes} viewport={f.viewport} alt={f.caption ?? f.name} />}
      {blob && view === "video" && <video src={blob.url} controls autoPlay={false} className="fv-media" />}
      {blob && view === "audio" && <audio src={blob.url} controls />}
      {blob && view === "pdf" && <iframe src={blob.url} title={f.name} className="fv-frame" />}
      {blob && !["image", "video", "audio", "pdf", "binary"].includes(view) &&
        <iframe src={blob.url} title={f.name} className="fv-frame" sandbox="" referrerPolicy="no-referrer" />}
    </div>
    {files.length > 1 && <div className="fv-strip" role="list">{files.map((x, n) => <button key={x.path + n} role="listitem" className={n === i ? "on" : ""} onClick={() => setI(n)}
      title={x.name}><Icon name={(({ image: "image", video: "film", pdf: "file", word: "file", excel: "list", table: "list", html: "external", text: "terminal", zip: "layers" } as any)[x.view ?? viewOf(x.name)] ?? "file")} size={14} />
      <span>{x.caption ?? x.name}</span></button>)}</div>}
  </div>;
}

export function useViewer() {
  const { panel } = useApp();
  return (files: ViewFile[], start = 0, title = "Visualizador") => panel({ title, width: "xl", body: <FileViewer files={files} start={start} /> });
}
