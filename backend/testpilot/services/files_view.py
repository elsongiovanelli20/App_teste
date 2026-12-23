"""Ver evidências e documentos no próprio app, e baixar a rodada inteira num zip.

Pré-visualização: imagens, vídeo e PDF são servidos como estão (o navegador mostra); Word (.docx), Excel (.xlsx/.csv),
JSON/HAR, texto/log/Markdown/Python e HTML capturado viram uma página HTML sem scripts (CSP default-src 'none').
Zip da rodada: relatórios, roteiro de validação, código Python executado, e uma pasta por caso com o documento de
evidência, prints, vídeo, trace, logs e manifest.json com SHA-256 de cada arquivo.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import NotFound
from testpilot.db.pool import connection

INLINE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
          ".bmp": "image/bmp", ".pdf": "application/pdf", ".webm": "video/webm", ".mp4": "video/mp4", ".mp3": "audio/mpeg",
          ".wav": "audio/wav"}
TEXT = {".txt", ".log", ".md", ".py", ".js", ".ts", ".css", ".xml", ".yaml", ".yml", ".ini", ".toml", ".sql", ".feature",
        ".bpmn", ".jsonl", ".har", ".json", ".csv", ".tsv", ".robot", ".java", ".cs", ".properties"}
MAX_ROWS = 500
MAX_TEXT = 2_000_000
PREVIEW_CSP = "default-src 'none'; img-src data:; media-src 'self'; style-src 'unsafe-inline'"

CSS = """body{font:14px/1.55 Segoe UI,system-ui,sans-serif;color:#0b1324;margin:0;padding:20px 24px;background:#fff}
h1{font-size:16px;margin:0 0 12px;color:#4b5768;font-weight:600}pre{white-space:pre-wrap;word-break:break-word;font:12.5px/1.5 Consolas,monospace;
background:#f8fafc;border:1px solid #e3e8f0;border-radius:8px;padding:12px}table{border-collapse:collapse;font-size:13px;margin:8px 0}
td,th{border:1px solid #e3e8f0;padding:4px 8px;vertical-align:top;text-align:left}th{background:#f5f7fb}img{max-width:100%}
.tabs a{display:inline-block;margin:0 6px 8px 0;padding:3px 10px;border:1px solid #d5dbe5;border-radius:6px;text-decoration:none;color:#2f5bd3}
.note{color:#4b5768;font-size:12px}.k{color:#2f5bd3}.s{color:#0a7a4f}.n{color:#9a6700}"""


def page(title: str, body: str) -> str:
    return f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>{escape(title)}</title><style>{CSS}</style></head><body>{body}</body></html>'


def _docx(p: Path) -> str:
    import docx
    from docx.oxml.ns import qn
    d = docx.Document(str(p))
    rels = {r.rId: r for r in d.part.rels.values() if "image" in r.reltype}
    out = []
    body = d.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = docx.text.paragraph.Paragraph(child, d)
            style = (para.style.name if para.style is not None else "") or ""
            html = ""
            for run in para.runs:
                t = escape(run.text)
                if run.bold:
                    t = f"<b>{t}</b>"
                if run.italic:
                    t = f"<i>{t}</i>"
                html += t
                for blip in run.element.iter(qn("a:blip")):
                    rid = blip.get(qn("r:embed"))
                    if rid in rels:
                        part = rels[rid].target_part
                        html += f'<img src="data:{part.content_type};base64,{base64.b64encode(part.blob).decode()}">'
            m = re.match(r"(?:Heading|Título)\s*(\d)", style)
            if m:
                lvl = min(int(m.group(1)) + 1, 6)
                out.append(f"<h{lvl}>{html}</h{lvl}>")
            elif style.lower().startswith(("list", "lista")):
                out.append(f"<li>{html}</li>")
            elif html.strip():
                out.append(f"<p>{html}</p>")
        elif tag == "tbl":
            t = docx.table.Table(child, d)
            rows = "".join("<tr>" + "".join(f"<td>{escape(c.text)}</td>" for c in r.cells) + "</tr>" for r in t.rows[:MAX_ROWS])
            out.append(f"<table>{rows}</table>")
    return "".join(out) or "<p class=note>Documento sem texto.</p>"


def _xlsx(p: Path) -> str:
    from openpyxl import load_workbook
    wb = load_workbook(str(p), read_only=True, data_only=True)
    tabs = "".join(f'<a href="#s{i}">{escape(ws.title)}</a>' for i, ws in enumerate(wb.worksheets))
    parts = [f"<div class=tabs>{tabs}</div>"]
    for i, ws in enumerate(wb.worksheets):
        rows, n = [], 0
        for r in ws.iter_rows(values_only=True):
            n += 1
            if n > MAX_ROWS:
                break
            tag = "th" if n == 1 else "td"
            rows.append("<tr>" + "".join(f"<{tag}>{escape('' if v is None else str(v))}</{tag}>" for v in r) + "</tr>")
        parts.append(f'<h1 id="s{i}">{escape(ws.title)}</h1><table>{"".join(rows)}</table>'
                     + (f"<p class=note>Mostrando as primeiras {MAX_ROWS} linhas.</p>" if n > MAX_ROWS else ""))
    return "".join(parts)


def _csv(text: str, delim: str) -> str:
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))[:MAX_ROWS]
    return "<table>" + "".join("<tr>" + "".join(f"<{'th' if i == 0 else 'td'}>{escape(c)}</{'th' if i == 0 else 'td'}>" for c in r) + "</tr>"
                                for i, r in enumerate(rows)) + "</table>"


def _json_html(v, depth=0) -> str:
    return f"<pre>{escape(json.dumps(v, ensure_ascii=False, indent=2)[:MAX_TEXT])}</pre>"


def _pdf_info(p: Path) -> str:
    try:
        from pypdf import PdfReader
        r = PdfReader(str(p))
        return f"{len(r.pages)} página(s)"
    except Exception:  # noqa: BLE001
        return ""


def _zip_list(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        items = z.infolist()[:2000]
    trace = any(i.filename.endswith(".trace") or i.filename == "trace.trace" for i in items)
    rows = "".join(f"<tr><td>{escape(i.filename)}</td><td>{i.file_size:,}</td></tr>".replace(",", ".") for i in items)
    return (("<p>É um trace do Playwright: abra pelo botão “Abrir no Trace Viewer” da evidência.</p>" if trace else "")
            + f"<table><tr><th>Arquivo</th><th>Bytes</th></tr>{rows}</table>")


def kind_of(p: Path) -> str:
    s = p.suffix.lower()
    if s in INLINE:
        return INLINE[s].split("/")[0] if s != ".pdf" else "pdf"
    if s == ".docx":
        return "word"
    if s in (".xlsx", ".xlsm"):
        return "excel"
    if s in (".csv", ".tsv"):
        return "table"
    if s in (".html", ".htm"):
        return "html"
    if s == ".zip":
        return "zip"
    if s in TEXT:
        return "text"
    return "binary"


def preview(p: Path) -> tuple[str, str | None]:
    """('inline', None) para servir o arquivo como está; ('html', página) para os convertidos."""
    k = kind_of(p)
    if k in ("image", "video", "audio", "pdf"):
        return "inline", None
    title = p.name
    try:
        if k == "word":
            body = _docx(p)
        elif k == "excel":
            body = _xlsx(p)
        elif k == "table":
            body = _csv(p.read_text(encoding="utf-8", errors="replace")[:MAX_TEXT], "\t" if p.suffix.lower() == ".tsv" else ";"
                        if p.read_text(encoding="utf-8", errors="replace")[:2000].count(";") > p.read_text(encoding="utf-8", errors="replace")[:2000].count(",") else ",")
        elif k == "zip":
            body = _zip_list(p)
        elif k == "html":
            # HTML capturado do app testado: exibido sem scripts, formulários nem recursos externos (CSP da resposta)
            return "html", p.read_text(encoding="utf-8", errors="replace")[:MAX_TEXT]
        elif k == "text":
            raw = p.read_text(encoding="utf-8", errors="replace")[:MAX_TEXT]
            if p.suffix.lower() in (".json", ".har"):
                try:
                    body = _json_html(json.loads(raw))
                except ValueError:
                    body = f"<pre>{escape(raw)}</pre>"
            else:
                body = f"<pre>{escape(raw)}</pre>"
        else:
            body = "<p>Este tipo de arquivo não tem pré-visualização. Use “Baixar”.</p>"
    except Exception as e:  # noqa: BLE001
        body = f"<p>Não foi possível ler o arquivo ({escape(type(e).__name__)}). Use “Baixar”.</p>"
    return "html", page(title, f"<h1>{escape(title)}</h1>{body}")


# ---------------- zip da rodada ----------------
def _sha(p: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _safe(s: str) -> str:
    return re.sub(r"[^\w.\-]+", "_", s or "")[:60].strip("_") or "x"


async def execution_package(execution_id: int, generated_by: str, videos: bool = True, traces: bool = True) -> tuple[Path, str]:
    """Gera o zip num arquivo temporário (vídeos podem ser grandes) e devolve o caminho e o nome para download."""
    from testpilot.services.evidence import case_evidence, render_document
    from testpilot.services.insights import consolidated, render_consolidated
    async with connection() as conn:
        e = await conn.fetchrow("""SELECT e.id, e.code, e.status, e.root_path, e.artifact_id, e.summary, e.build_label, e.input_mode,
                                          p.key, p.name FROM run.executions e JOIN core.projects p ON p.id=e.project_id WHERE e.id=$1""", execution_id)
        if not e:
            raise NotFound("execution_not_found", "Execução não encontrada")
        crs = await conn.fetch("SELECT id, case_code, status FROM run.case_runs WHERE execution_id=$1 ORDER BY case_code, attempt", execution_id)
        docs = []
        for cr in crs:
            docs.append((cr, await case_evidence(conn, cr["id"], with_links=False)))
        art = await conn.fetchrow("SELECT storage_path FROM code.artifacts WHERE id=$1", e["artifact_id"]) if e["artifact_id"] else None
        is_uat = await conn.fetchval("SELECT 'massa-uat' = ANY(pl.tags) FROM run.executions x JOIN plan.plans pl ON pl.id=x.plan_id WHERE x.id=$1",
                                     execution_id)
        uat_m = None
        if is_uat:
            from testpilot.services.uat import manifest
            uat_m = await manifest(conn, execution_id)
    base = f"{_safe(e['key'])}-{_safe(e['code'])}"
    fd, tmp_name = tempfile.mkstemp(prefix="provixa-", suffix=".zip")
    import os
    os.close(fd)                     # no Windows o descritor aberto impede apagar o arquivo depois do download
    tmp = Path(tmp_name)
    files = []
    status_pt = {"passed": "passou", "failed": "falhou", "error": "erro", "blocked": "bloqueado", "skipped": "pulado"}
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        def put(src: Path, arc: str, kind: str):
            if not src.is_file():
                files.append({"name": arc, "kind": kind, "missing": True})
                return
            comp = zipfile.ZIP_STORED if src.suffix.lower() in (".webm", ".mp4", ".zip", ".png", ".jpg", ".jpeg") else zipfile.ZIP_DEFLATED
            z.write(src, f"{base}/{arc}", compress_type=comp)
            files.append({"name": arc, "kind": kind, "bytes": src.stat().st_size, "sha256": _sha(src)})

        try:
            d = await consolidated(execution_id)
            z.writestr(f"{base}/relatorio-consolidado.html", render_consolidated(d, generated_by))
        except Exception:  # noqa: BLE001
            d = None
        if e["root_path"]:
            rep = Path(e["root_path"]) / "relatorios"
            for f in ("relatorio.html", "junit.xml", "consolidado.json"):
                put(rep / f, f"relatorios/{f}", "report")
        if uat_m:
            from testpilot.services.uat import render_manifest
            z.writestr(f"{base}/roteiro-de-validacao-humana.html", render_manifest(uat_m))
        if art and art["storage_path"]:
            ap = Path(art["storage_path"])
            if ap.is_dir():
                for f in sorted(ap.rglob("*")):
                    if f.is_file() and "__pycache__" not in f.parts and f.suffix.lower() in (".py", ".ini", ".txt", ".json", ".md", ".cfg", ".toml"):
                        put(f, f"codigo-python/{f.relative_to(ap).as_posix()}", "code")
        index = []
        for cr, ev in docs:
            folder = f"casos/{_safe(cr['case_code'])}-{status_pt.get(cr['status'], cr['status'])}"
            z.writestr(f"{base}/{folder}/documento-de-evidencia.html", render_document(ev, generated_by))
            for x in ev["evidences"]:
                if (x["kind"] == "video" and not videos) or (x["kind"] == "trace" and not traces):
                    continue
                put(Path(x["path"]), f"{folder}/{x['kind']}/{Path(x['path']).name}", x["kind"])
            index.append((cr, folder, ev))
        rows = "".join(f"<tr><td>{escape(cr['case_code'])}</td><td>{escape((ev['case'].get('title') or ''))}</td>"
                       f"<td>{status_pt.get(cr['status'], cr['status'])}</td><td><a href='{folder}/documento-de-evidencia.html'>evidência</a></td></tr>"
                       for cr, folder, ev in index)
        eff = (d or {}).get("effectiveness") or {}
        z.writestr(f"{base}/LEIA-ME.html", page(f"{e['name']} · {e['code']}", f"""<h1>Provixa.IA · pacote da rodada</h1>
<h2 style="margin:0">{escape(e['name'])} · execução {escape(e['code'])}</h2>
<p>Build {escape(e['build_label'] or '—')} · entrada {'usuário real' if e['input_mode'] == 'human' else 'preenchimento direto'} ·
gerado por {escape(generated_by)} em {datetime.now():%d/%m/%Y %H:%M}</p>
{f"<p><b>Efetividade do teste:</b> {eff.get('score')}/100 · {escape(eff.get('verdict', ''))} · decisão: {escape((eff.get('release') or {}).get('decision', ''))}</p>" if eff else ""}
<p><a href="relatorio-consolidado.html">Relatório consolidado</a>{' · <a href="roteiro-de-validacao-humana.html">Roteiro de validação humana</a>' if uat_m else ''}
 · <a href="codigo-python/">Código Python executado</a></p>
<table><tr><th>Caso</th><th>Título</th><th>Resultado</th><th></th></tr>{rows}</table>
<p class=note>manifest.json traz o SHA-256 de cada arquivo para conferir a integridade.{'' if videos else ' Vídeos não incluídos.'}{'' if traces else ' Traces não incluídos.'}</p>"""))
        z.writestr(f"{base}/manifest.json", json.dumps({
            "generator": "Provixa.IA", "generated_at": datetime.now(timezone.utc).isoformat(), "generated_by": generated_by,
            "project": e["key"], "execution": e["code"], "status": e["status"], "summary": e["summary"], "effectiveness": eff or None,
            "cases": [{"case": cr["case_code"], "status": cr["status"], "folder": folder} for cr, folder, _ in index], "files": files},
            ensure_ascii=False, indent=2, default=str))
    return tmp, f"{base}.zip"


@capability("evidence.execution_files", permission="executions.read")
async def execution_files(ctx: Ctx, execution_id: int, kind: str | None = None) -> dict:
    """Todos os arquivos da rodada (prints, vídeos, traces, logs, relatórios, documentos) com tipo de visualização, para a
    galeria do app: cada um abre no visualizador interno ou é baixado."""
    async with connection() as conn:
        e = await conn.fetchrow("SELECT id, code, project_id, root_path FROM run.executions WHERE id=$1", execution_id)
        if not e:
            raise NotFound("execution_not_found", "Execução não encontrada")
        ctx.require_project(e["project_id"])
        evs = await conn.fetch("""SELECT ev.id, ev.kind, ev.path, ev.size_bytes, cr.id case_run_id, cr.case_code, cr.status
                                  FROM run.evidences ev JOIN run.case_runs cr ON cr.id=ev.case_run_id
                                  WHERE cr.execution_id=$1 AND ($2::text IS NULL OR ev.kind=$2) ORDER BY cr.case_code, ev.id""", execution_id, kind)
    items = [{"id": r["id"], "kind": r["kind"], "name": Path(r["path"]).name, "path": r["path"], "bytes": r["size_bytes"],
              "view": kind_of(Path(r["path"])), "case_run_id": r["case_run_id"], "case": r["case_code"], "status": r["status"]} for r in evs]
    reports = []
    if e["root_path"]:
        for f in sorted((Path(e["root_path"]) / "relatorios").glob("*")):
            if f.is_file():
                reports.append({"name": f.name, "path": str(f), "bytes": f.stat().st_size, "view": kind_of(f)})
    by_kind: dict[str, int] = {}
    for i in items:
        by_kind[i["kind"]] = by_kind.get(i["kind"], 0) + 1
    return {"execution": e["code"], "files": items, "reports": reports, "by_kind": by_kind,
            "total_bytes": sum(i["bytes"] or 0 for i in items)}
