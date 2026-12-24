"""Fontes de conhecimento: envio, extração de texto, requisitos, lacunas, Git e BPM."""
from __future__ import annotations

import base64
import hashlib
import io
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from testpilot.ai import heuristic
from testpilot.core import queue
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.licensing.manager import license_manager
from testpilot.services.admin import project_dir

KIND_BY_EXT = {".pdf": "document", ".docx": "document", ".md": "document", ".txt": "test_plan_text",
               ".bpmn": "bpmn", ".png": "screenshot", ".jpg": "screenshot", ".jpeg": "screenshot",
               ".mp4": "video", ".mov": "video", ".vtt": "transcript", ".srt": "transcript", ".eml": "conversation",
               ".json": "openapi", ".yaml": "openapi", ".yml": "openapi", ".drawio": "diagram"}
MODULE_BY_KIND = {"screenshot": "visual_ocr", "git_repo": "code_analysis", "bpmn": "bpm", "bpm_engine": "bpm"}


async def _store(project_id: int, filename: str, data: bytes) -> tuple[str, bytes]:
    async with connection() as conn:
        key = await conn.fetchval("SELECT key FROM core.projects WHERE id=$1", project_id)
    if not key:
        raise NotFound("project_not_found", "Projeto não encontrado")
    digest = hashlib.sha256(data).digest()
    safe = re.sub(r"[^\w.\- ]", "_", Path(filename).name)
    dest = (await project_dir(key)) / "fontes" / f"{digest.hex()[:8]}_{safe}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return str(dest), digest


async def add_source_bytes(ctx: Ctx, project_id: int, filename: str, data: bytes, kind: str | None = None,
                           title: str | None = None, confidential: bool = False) -> dict:
    kind = kind or KIND_BY_EXT.get(Path(filename).suffix.lower(), "document")
    if kind in MODULE_BY_KIND:
        license_manager.ensure_module(MODULE_BY_KIND[kind])
    path, digest = await _store(project_id, filename, data)
    async with transaction() as conn:
        ex = await conn.fetchrow("SELECT id, status FROM kb.sources WHERE project_id=$1 AND sha256=$2", project_id, digest)
        if ex:
            active = await conn.fetchval("""SELECT EXISTS (SELECT 1 FROM run.jobs WHERE kind='ingest_source' AND status IN ('ready','leased')
                                             AND (payload->>'source_id')::bigint=$1)""", ex["id"])
            if ex["status"] == "error" or (ex["status"] in ("pending", "processing") and not active):
                # mesma fonte enviada de novo depois de uma leitura que não terminou: lê outra vez
                await conn.execute("UPDATE kb.sources SET status='pending', error=NULL, progress=0 WHERE id=$1", ex["id"])
                await queue.enqueue(conn, kind="ingest_source", payload={"source_id": ex["id"]}, project_id=project_id, priority=60)
                return {"id": ex["id"], "duplicate": True, "status": "pending", "reprocessing": True}
            return {"id": ex["id"], "duplicate": True, "status": ex["status"]}
        sid = await conn.fetchval(
            """INSERT INTO kb.sources (project_id, kind, title, file_path, sha256, size_bytes, confidential, created_by)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8) RETURNING id""",
            project_id, kind, title or filename, path, digest, len(data), confidential, ctx.principal.user_id)
        await queue.enqueue(conn, kind="ingest_source", payload={"source_id": sid}, project_id=project_id, priority=60)
    return {"id": sid, "kind": kind, "status": "pending"}


def split_chunks(txt: str, size: int = 4000) -> list[str]:
    """Divide o texto em blocos de até ~size caracteres sem cortar linhas (passos de teste ficam inteiros)."""
    out, cur, n = [], [], 0
    for line in txt.split("\n"):
        while len(line) > size:              # linha gigante (raro): corta nela mesma
            if cur:
                out.append("\n".join(cur)); cur, n = [], 0
            out.append(line[:size]); line = line[size:]
        if n + len(line) + 1 > size and cur:
            out.append("\n".join(cur)); cur, n = [], 0
        cur.append(line); n += len(line) + 1
    if cur:
        out.append("\n".join(cur))
    return out


@capability("sources.add_text", permission="sources.write", mutates=True)
async def sources_add_text(ctx: Ctx, project_id: int, title: str, content: str, kind: str = "test_plan_text",
                           confidential: bool = False) -> dict:
    """Envia texto (plano de testes do usuário, história com critérios, transcrição, conversa)."""
    return await add_source_bytes(ctx, project_id, f"{title}.txt", content.encode("utf-8"), kind, title, confidential)


@capability("sources.upload", permission="sources.write", mutates=True)
async def sources_upload(ctx: Ctx, project_id: int, filename: str, content_base64: str, kind: str | None = None,
                         confidential: bool = False) -> dict:
    """Envia arquivo em base64 (PDD, SDD, PDF, DOCX, BPMN, imagens das telas, vídeo, transcrição)."""
    return await add_source_bytes(ctx, project_id, filename, base64.b64decode(content_base64), kind, None, confidential)


@capability("sources.list", permission="projects.read")
async def sources_list(ctx: Ctx, project_id: int) -> list[dict]:
    """Fontes do projeto com status de processamento e resumo do que a IA extraiu."""
    async with connection() as conn:
        return rows(await conn.fetch("SELECT id, kind, title, status, progress, summary, ai_provider, confidential, error, created_at "
                                     "FROM kb.sources WHERE project_id=$1 ORDER BY created_at DESC", project_id))


@capability("knowledge.summary", permission="projects.read")
async def knowledge_summary(ctx: Ctx, project_id: int) -> dict:
    """O que a IA entendeu do projeto: requisitos, regras, critérios e lacunas abertas."""
    async with connection() as conn:
        counts = {r["kind"]: r["n"] for r in await conn.fetch(
            "SELECT kind, count(*) n FROM kb.requirements WHERE project_id=$1 AND active GROUP BY kind", project_id)}
        gaps = rows(await conn.fetch("SELECT id, question FROM kb.gaps WHERE project_id=$1 AND status='open' ORDER BY id", project_id))
        reqs = rows(await conn.fetch("SELECT id, code, kind, story_key, text FROM kb.requirements WHERE project_id=$1 AND active "
                                     "ORDER BY code", project_id))
    return {"counts": counts, "gaps": gaps, "requirements": reqs}


@capability("knowledge.search", permission="projects.read")
async def knowledge_search(ctx: Ctx, project_id: int, query: str, limit: int = 10) -> list[dict]:
    """Busca textual (português) nos trechos das fontes."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT c.source_id, s.title, c.locator, ts_headline('portuguese', c.content, q) snippet, ts_rank(c.tsv, q) rank
               FROM kb.chunks c JOIN kb.sources s ON s.id=c.source_id, websearch_to_tsquery('portuguese', $2) q
               WHERE c.project_id=$1 AND c.tsv @@ q ORDER BY rank DESC LIMIT $3""", project_id, query, limit))


@capability("git.connect", module="code_analysis", permission="sources.write", mutates=True)
async def git_connect(ctx: Ctx, project_id: int, url: str, branch: str = "", auth_ref: str | None = None,
                      include_paths: list[str] | None = None) -> dict:
    """Conecta um repositório Git (somente leitura) e agenda a análise do código-fonte."""
    from testpilot.services.repo_analysis import validate_branch, validate_repo_url
    url, branch = validate_repo_url(url), validate_branch(branch)
    async with transaction() as conn:
        sid = None
        if auth_ref:
            sec = await conn.fetchrow("SELECT id, kind FROM sec.secrets WHERE ref=$1", auth_ref)
            if not sec:
                raise AppError("secret_not_found", "Referência do cofre não encontrada")
            # só credenciais marcadas como Git: impede mandar a chave da IA (ou outra) para um servidor qualquer
            if sec["kind"] != "git" and not ctx.principal.can("settings.manage"):
                raise AppError("secret_kind", "Use um segredo do tipo 'git' (cadastrado no cofre por um administrador)", status=403)
            if not url.startswith("https://"):
                raise AppError("secret_needs_https", "Credencial só é enviada por HTTPS")
            sid = sec["id"]
        rid = await conn.fetchval(
            """INSERT INTO kb.git_repos (project_id, url, branch, auth_secret_id, include_paths) VALUES ($1,$2,$3,$4,$5)
               ON CONFLICT (project_id, url) DO UPDATE SET branch=EXCLUDED.branch, auth_secret_id=EXCLUDED.auth_secret_id
               RETURNING id""", project_id, url, branch, sid, include_paths or [])
        await queue.enqueue(conn, kind="analyze_repo", payload={"repo_id": rid}, project_id=project_id)
    return {"repo_id": rid}


@capability("git.test", module="code_analysis", permission="sources.write")
async def git_test(ctx: Ctx, url: str, auth_ref: str | None = None) -> dict:
    """Testa o acesso ao repositório (sem clonar): responde se conecta, o branch padrão e os branches."""
    import asyncio
    from testpilot.services.admin import secret_value
    from testpilot.services.repo_analysis import GitError, remote_info, validate_repo_url
    url = validate_repo_url(url)
    token = None
    if auth_ref:
        async with connection() as conn:
            sec = await conn.fetchrow("SELECT id, kind FROM sec.secrets WHERE ref=$1", auth_ref)
            if not sec:
                raise AppError("secret_not_found", "Referência do cofre não encontrada")
            if sec["kind"] != "git" and not ctx.principal.can("settings.manage"):
                raise AppError("secret_kind", "Use um segredo do tipo 'git'", status=403)
            token = await secret_value(conn, sec["id"])
    try:
        info = await asyncio.to_thread(remote_info, url, token)
    except GitError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, **info}


@capability("git.analysis", module="code_analysis", permission="projects.read")
async def git_analysis(ctx: Ctx, project_id: int) -> dict:
    """Resultado da análise: stack, rotas, componentes, validações, cobertura de data-testid e impacto por commit."""
    async with connection() as conn:
        repo = row(await conn.fetchrow("SELECT * FROM kb.git_repos WHERE project_id=$1 ORDER BY id LIMIT 1", project_id))
        if not repo:
            return {"repo": None}
        counts = {r["kind"]: r["n"] for r in await conn.fetch("SELECT kind, count(*) n FROM kb.code_entities WHERE repo_id=$1 GROUP BY kind", repo["id"])}
        routes = rows(await conn.fetch("SELECT name, file_path, line, meta FROM kb.code_entities WHERE repo_id=$1 AND kind='route' ORDER BY name LIMIT 200", repo["id"]))
        commits = rows(await conn.fetch("SELECT sha, author, committed_at, message, files FROM kb.git_commits WHERE repo_id=$1 "
                                        "ORDER BY committed_at DESC NULLS LAST LIMIT 20", repo["id"]))
    repo.pop("auth_secret_id", None)
    repo.pop("webhook_secret_id", None)
    return {"repo": repo, "counts": counts, "routes": routes, "commits": commits}


@capability("bpm.import_bpmn", module="bpm", permission="sources.write", mutates=True)
async def bpm_import(ctx: Ctx, project_id: int, bpmn_xml: str, process_key: str | None = None) -> dict:
    """Importa um BPMN 2.0 (arquivo ou exportado do motor): elementos, raias e fluxos para cálculo de caminhos."""
    ns = {"b": "http://www.omg.org/spec/BPMN/20100524/MODEL"}
    root = ET.fromstring(bpmn_xml)
    proc = root.find("b:process", ns)
    if proc is None:
        raise AppError("bad_bpmn", "BPMN sem <process>")
    key = process_key or proc.get("id")
    name = proc.get("name") or key
    lanes = {}
    for lane in proc.iter(f"{{{ns['b']}}}lane"):
        for ref in lane.findall("b:flowNodeRef", ns):
            lanes[ref.text] = lane.get("name")
    flows = {}
    for f in proc.findall("b:sequenceFlow", ns):
        flows.setdefault(f.get("sourceRef"), []).append(f.get("targetRef"))
    async with transaction() as conn:
        version = (await conn.fetchval("SELECT max(version) FROM kb.bpm_processes WHERE project_id=$1 AND process_key=$2",
                                       project_id, key) or 0) + 1
        pid = await conn.fetchval("INSERT INTO kb.bpm_processes (project_id, process_key, version, name, bpmn_xml) VALUES "
                                  "($1,$2,$3,$4,$5) RETURNING id", project_id, key, version, name, bpmn_xml)
        n = 0
        for el in proc:
            tag = el.tag.split("}")[1]
            if tag in ("sequenceFlow", "laneSet", "extensionElements", "documentation"):
                continue
            await conn.execute("INSERT INTO kb.bpm_elements (process_id, element_id, kind, name, lane, outgoing) VALUES ($1,$2,$3,$4,$5,$6)",
                               pid, el.get("id"), tag, el.get("name"), lanes.get(el.get("id")), flows.get(el.get("id"), []))
            n += 1
    return {"process_id": pid, "process_key": key, "version": version, "elements": n}


@capability("bpm.paths", module="bpm", permission="projects.read")
async def bpm_paths(ctx: Ctx, process_id: int, max_paths: int = 50) -> dict:
    """Enumera os caminhos do início ao fim (cada saída de gateway gera um caminho) para planejar cobertura."""
    async with connection() as conn:
        paths, els = await _walk_paths(conn, process_id, max_paths)
    return {"paths": [{"code": f"P{i + 1}", "elements": p, "names": [els[x]["name"] or x for x in p if x in els]}
                      for i, p in enumerate(paths)], "elements": list(els.values())}


async def process_paths(conn, process_id: int, max_paths: int = 50) -> list[list[str]]:
    """Caminhos do processo como nomes legíveis das etapas (para o escopo do teste)."""
    paths, els = await _walk_paths(conn, process_id, max_paths)
    return [[els[x]["name"] or x for x in p if x in els and els[x]["kind"] not in ("sequenceFlow",)] for p in paths]


async def _walk_paths(conn, process_id: int, max_paths: int):
    els = {r["element_id"]: dict(r) for r in await conn.fetch("SELECT element_id, kind, name, lane, outgoing FROM kb.bpm_elements "
                                                              "WHERE process_id=$1", process_id)}
    starts = [e for e in els.values() if e["kind"] == "startEvent"]
    paths: list[list[str]] = []

    def walk(eid: str, acc: list[str]):
        if len(paths) >= max_paths:
            return
        if eid in acc:  # laço (ex.: correção → reenvio): registra uma volta e encerra
            paths.append(acc + [eid])
            return
        e = els.get(eid)
        if not e:
            return
        acc = acc + [eid]
        if not e["outgoing"] or e["kind"] == "endEvent":
            paths.append(acc)
            return
        for nxt in e["outgoing"]:
            walk(nxt, acc)

    for s in starts:
        walk(s["element_id"], [])
    return paths, els


# ---------------- processamento (worker) ----------------
def _markitdown(p: Path) -> str | None:
    """Microsoft MarkItDown (MIT), quando instalado: Word/Excel/PowerPoint/HTML → Markdown com títulos, listas e tabelas
    (estrutura que a IA entende melhor e com menos ruído que o texto cru)."""
    try:
        from markitdown import MarkItDown
    except Exception:  # noqa: BLE001
        return None
    try:
        r = MarkItDown(enable_plugins=False).convert(str(p))
        return (r.text_content or "").strip() or None
    except Exception:  # noqa: BLE001
        return None


# ---------------- processamento (worker) ----------------
def extract_text(path: str, kind: str) -> list[tuple[str, str]]:
    """Devolve [(localizador, texto)]."""
    p = Path(path)
    suf = p.suffix.lower()
    data = p.read_bytes()
    if suf == ".pdf":
        from pypdf import PdfReader
        r = PdfReader(io.BytesIO(data))
        return [(f"p. {i + 1}", pg.extract_text() or "") for i, pg in enumerate(r.pages)]
    if suf in (".docx", ".xlsx", ".pptx", ".html", ".htm", ".xls"):
        md = _markitdown(p)
        if md:
            return [("doc", md)]
    if suf == ".docx":
        # parágrafos E tabelas, na ordem do documento (especificações guardam campos e regras em tabelas)
        import docx
        d = docx.Document(io.BytesIO(data))
        out = []
        for child in d.element.body.iterchildren():
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                t = docx.text.paragraph.Paragraph(child, d).text
                if t.strip():
                    out.append(t)
            elif tag == "tbl":
                t = docx.table.Table(child, d)
                for r in t.rows:
                    out.append("| " + " | ".join(c.text.strip().replace("\n", " ") for c in r.cells) + " |")
        return [("doc", "\n".join(out))]
    if suf == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return [(ws.title, "\n".join("| " + " | ".join("" if v is None else str(v) for v in r) + " |"
                                     for r in ws.iter_rows(values_only=True))) for ws in wb.worksheets]
    if suf in (".png", ".jpg", ".jpeg"):
        from testpilot.services.vision import ocr_image
        return [(p.name, "\n".join(t["text"] for t in ocr_image(data)))]
    if suf in (".mp4", ".mov"):
        return [(p.name, "")]  # transcrição opcional (faster-whisper) — ver docs
    if suf == ".bpmn":
        root = ET.fromstring(data)
        return [("bpmn", "\n".join(f"{el.tag.split('}')[1]}: {el.get('name')}" for el in root.iter() if el.get("name")))]
    return [("texto", data.decode("utf-8", errors="replace"))]


async def process_source(source_id: int) -> None:
    async with connection() as conn:
        s = await conn.fetchrow("UPDATE kb.sources SET status='processing', progress=10 WHERE id=$1 RETURNING *", source_id)
    try:
        parts = extract_text(s["file_path"], s["kind"]) if s["file_path"] else []
        full = "\n".join(t for _, t in parts)
        reqs = heuristic.extract_requirements(full)
        async with transaction() as conn:
            await conn.execute("DELETE FROM kb.chunks WHERE source_id=$1", source_id)
            for i, (loc, txt) in enumerate(parts):
                for j, chunk in enumerate(split_chunks(txt)):
                    if chunk.strip():
                        await conn.execute("INSERT INTO kb.chunks (source_id, project_id, ord, locator, content) VALUES ($1,$2,$3,$4,$5)",
                                           source_id, s["project_id"], i * 1000 + j, loc, chunk)
            for r in reqs:
                await conn.execute(
                    """INSERT INTO kb.requirements (project_id, source_id, code, kind, story_key, text) VALUES ($1,$2,$3,$4,$5,$6)
                       ON CONFLICT (project_id, code) DO UPDATE SET text=EXCLUDED.text, source_id=EXCLUDED.source_id,
                           story_key=COALESCE(EXCLUDED.story_key, kb.requirements.story_key)""",
                    s["project_id"], source_id, r["code"], r["kind"], r["story_key"], r["text"])
            if s["kind"] == "bpmn":
                pass  # BPMN também pode ser importado por bpm.import_bpmn para caminhos
            summary = {"requirements": sum(1 for r in reqs if r["kind"] == "requirement"),
                       "rules": sum(1 for r in reqs if r["kind"] == "business_rule"),
                       "acceptance_criteria": sum(1 for r in reqs if r["kind"] == "acceptance_criterion"),
                       "chars": len(full)}
            await conn.execute("UPDATE kb.sources SET status='ready', progress=100, summary=$2, ai_provider='heuristico' WHERE id=$1",
                               source_id, summary)
    except Exception as e:  # noqa: BLE001
        async with connection() as conn:
            await conn.execute("UPDATE kb.sources SET status='error', error=$2 WHERE id=$1", source_id, str(e)[:500])
        raise
