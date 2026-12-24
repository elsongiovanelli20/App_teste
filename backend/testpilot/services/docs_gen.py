"""PDD e SDD gerados pela análise (quando o projeto não os tem) e contratos de campo.

O PDD (negócio) e o SDD (técnico) viram o parâmetro inicial: as próximas versões são comparadas com eles
(campo obrigatório que sumiu, regra alterada, endpoint removido, coluna que virou opcional...).
Fontes usadas, nesta ordem de confiança: documentos enviados → código (Git) → o app em execução (telas, campos,
API observada) → banco (esquema) → BPMN/escopo. Tudo que não tem evidência é marcado "a confirmar".
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from testpilot.ai.providers import complete
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.core import queue
from testpilot.db.pool import connection, rows, transaction
from testpilot.services.admin import project_dir
from testpilot.services.audit import record


async def collect_facts(conn, project_id: int) -> dict:
    p = await conn.fetchrow("SELECT key, name, description, app_type, scope_mode, scope_notes FROM core.projects WHERE id=$1", project_id)
    facts: dict = {"projeto": dict(p)}
    facts["areas"] = [dict(r) for r in await conn.fetch(
        "SELECT name, goal, persona, entry, flows FROM core.scope_areas WHERE project_id=$1 ORDER BY ord, id", project_id)]
    facts["requisitos"] = [dict(r) for r in await conn.fetch(
        "SELECT code, kind, text FROM kb.requirements WHERE project_id=$1 ORDER BY kind, code LIMIT 400", project_id)]
    snap = await conn.fetchval("SELECT snapshot FROM qa.baselines WHERE project_id=$1 ORDER BY is_reference DESC, created_at DESC LIMIT 1",
                               project_id)
    if not snap:
        from testpilot.services.baseline import build_snapshot
        last = await conn.fetchval("SELECT id FROM run.executions WHERE project_id=$1 AND status NOT IN ('queued','running') "
                                   "ORDER BY finished_at DESC NULLS LAST LIMIT 1", project_id)
        snap = await build_snapshot(conn, project_id, last)
    facts["telas"] = {k: {"titulo": v.get("heading"), "url": v.get("url"), "campos": v["fields"], "botoes": v.get("buttons", [])}
                      for k, v in (snap.get("frontend") or {}).items()}
    facts["api_observada"] = {k: {"status": v.get("status"), "ms": v.get("ms_avg"), "resposta": v.get("shape")}
                              for k, v in (snap.get("api") or {}).items()}
    facts["codigo"] = snap.get("code") or {}
    facts["banco"] = snap.get("database")
    facts["seguranca_observada"] = list((snap.get("security") or {}).values())[:30]
    repo = await conn.fetchrow("SELECT url, branch, stack, last_commit FROM kb.git_repos WHERE project_id=$1 ORDER BY id LIMIT 1", project_id)
    facts["repositorio"] = dict(repo) if repo else None
    facts["mapeamento"] = [dict(r) for r in await conn.fetch(
        """SELECT s.name tela, s.route, array_agg(o.label ORDER BY o.tab_index NULLS LAST) FILTER (WHERE o.label IS NOT NULL) campos
           FROM map.screens s LEFT JOIN map.objects o ON o.screen_id=s.id WHERE s.project_id=$1 AND NOT s.out_of_scope
           GROUP BY s.id ORDER BY s.name LIMIT 80""", project_id)]
    # o que os documentos enviados dizem (trecho inicial de cada fonte não gerada): base para objetivo, atores e fluxos
    facts["documentos"] = [dict(r) for r in await conn.fetch(
        """SELECT s.title, s.kind, left(string_agg(c.content, E'\n' ORDER BY c.id), 6000) trecho
           FROM kb.sources s JOIN kb.chunks c ON c.source_id=s.id
           WHERE s.project_id=$1 AND NOT coalesce(s.generated, false) AND s.status='ready'
           GROUP BY s.id, s.title, s.kind ORDER BY s.id LIMIT 25""", project_id)]
    facts["bpmn"] = [dict(r) for r in await conn.fetch(
        "SELECT DISTINCT ON (process_key) process_key, name, version FROM kb.bpm_processes WHERE project_id=$1 ORDER BY process_key, version DESC",
        project_id)]
    return facts


def _table(headers: list[str], data: list[list]) -> str:
    if not data:
        return "_Nada encontrado nas fontes analisadas._\n"
    esc = lambda v: str(v if v not in (None, "") else "—").replace("|", "\\|").replace("\n", " ")  # noqa: E731
    return "| " + " | ".join(headers) + " |\n|" + "---|" * len(headers) + "\n" + \
        "".join("| " + " | ".join(esc(c) for c in r) + " |\n" for r in data)


def pdd_heuristic(f: dict) -> str:
    p = f["projeto"]
    out = [f"# PDD — {p['name']} ({p['key']})", "",
           f"_Documento de definição do processo gerado pelo Provixa.IA em {datetime.now():%d/%m/%Y %H:%M} a partir das fontes "
           "disponíveis. Serve de parâmetro inicial para detectar regressão de regra de negócio. Revise e aprove._", "",
           "## 1. Objetivo", p.get("description") or "_A confirmar com a área de negócio._", "",
           "## 2. Atores e áreas"]
    out.append(_table(["Área", "Ator", "Objetivo", "Entrada"], [[a["name"], a.get("persona"), a.get("goal"), a.get("entry")] for a in f["areas"]]))
    from testpilot.services import diagrams
    out += ["## 3. Fluxos do processo", "", diagrams.pdd_diagrams(f)]
    for a in f["areas"]:
        for fl in (a.get("flows") or [])[:10]:
            name = fl.get("name") if isinstance(fl, dict) else str(fl)
            steps = fl.get("steps") if isinstance(fl, dict) else None
            out.append(f"- **{a['name']} · {name}**" + (": " + " → ".join(steps) if steps else ""))
    for b in f["bpmn"]:
        out.append(f"- Processo BPMN **{b['name'] or b['process_key']}** v{b['version']}")
    out += ["", "## 4. Regras de negócio"]
    out.append(_table(["Código", "Tipo", "Regra"], [[r["code"], {"business_rule": "regra", "requirement": "requisito",
                                                                   "acceptance_criterion": "critério de aceite"}.get(r["kind"], r["kind"]), r["text"]]
                                                       for r in f["requisitos"]]))
    vals = list((f["codigo"].get("validation") or {}).items())
    if vals:
        out += ["### Validações encontradas no código", _table(["Mensagem", "Arquivo"], [[k, v] for k, v in vals[:120]])]
    out += ["## 5. Telas e campos (contrato de dados)",
            "_Obrigatório = marcado como obrigatório na tela (required, aria-required ou *). É o que as próximas versões precisam manter._", ""]
    for key, t in f["telas"].items():
        out.append(f"### {t.get('titulo') or key}")
        out.append(_table(["Campo", "Tipo", "Obrigatório", "Tamanho máx.", "Formato", "Opções"],
                          [[n, c.get("type") or c.get("tag"), "sim" if c.get("required") else "não", c.get("maxlength"), c.get("pattern"),
                            ", ".join((c.get("options") or [])[:8])] for n, c in t["campos"].items()]))
        if t.get("botoes"):
            out.append("Ações: " + ", ".join(t["botoes"][:20]) + "\n")
    if f.get("documentos"):
        out += ["## 6. Fontes consideradas", _table(["Fonte", "Tipo", "Resumo (início do documento)"],
                [[d["title"], d["kind"], " ".join((d["trecho"] or "").split())[:260] + "…"] for d in f["documentos"]])]
    out += ["## 7. Pontos a confirmar",
            "- Regras sem evidência no código ou nas telas foram mantidas como estão nas fontes.",
            "- Campos vistos só em parte do fluxo podem ter obrigatoriedade condicional."]
    return "\n".join(out)


def sdd_heuristic(f: dict) -> str:
    p = f["projeto"]
    repo = f.get("repositorio") or {}
    stack = (repo.get("stack") or {}).get("languages") or []
    out = [f"# SDD — {p['name']} ({p['key']})", "",
           f"_Documento técnico gerado pelo Provixa.IA em {datetime.now():%d/%m/%Y %H:%M}. Base para comparar versões: rotas, "
           "API, dados e requisitos não funcionais._", "",
           "## 1. Visão geral", f"- Tipo: {p['app_type']}", f"- Stack: {', '.join(stack) or '_a confirmar_'}",
           f"- Repositório: {repo.get('url') or '_não conectado_'} ({repo.get('branch') or '—'}) · commit {(repo.get('last_commit') or '—')[:10]}", "",
           "## 1.1 Diagramas de arquitetura", ""]
    from testpilot.services import diagrams
    out += [diagrams.sdd_diagrams(f), "## 2. Rotas / telas"]
    out.append(_table(["Rota", "Arquivo"], [[k, v] for k, v in list((f["codigo"].get("route") or {}).items())[:150]]))
    out += ["## 3. API", "### 3.1 Endpoints no código"]
    out.append(_table(["Endpoint", "Arquivo"], [[k, v] for k, v in list((f["codigo"].get("endpoint") or {}).items())[:150]]))
    out += ["### 3.2 Endpoints observados durante os testes"]
    out.append(_table(["Endpoint", "Status", "Tempo médio (ms)", "Resposta (formato)"],
                      [[k, json.dumps(v["status"]), v["ms"], json.dumps(v["resposta"], ensure_ascii=False)[:300] if v["resposta"] else "—"]
                       for k, v in f["api_observada"].items()]))
    out += ["## 4. Modelo de dados"]
    db = f.get("banco") or {}
    if db.get("tables"):
        for t, tv in list(db["tables"].items())[:80]:
            out.append(f"### {t}")
            out.append(_table(["Coluna", "Tipo", "Aceita vazio", "Padrão"], [[c, v["type"] + (f"({v['max']})" if v.get("max") else ""),
                                                                              "sim" if v["nullable"] else "não", v.get("default")]
                                                                             for c, v in tv["columns"].items()]))
    else:
        out.append(db.get("error") or "_Sem acesso ao banco. Configure em Projeto > Ambientes > Banco (somente leitura) ou envie o DDL._\n")
    out += ["## 5. Segurança observada"]
    out.append(_table(["Severidade", "Achado", "Onde"], [[s.get("severity"), s.get("title"), s.get("where")] for s in f["seguranca_observada"]]))
    out += ["## 6. Componentes"]
    comps = list((f["codigo"].get("component") or {}).keys())
    out.append(", ".join(comps[:200]) if comps else "_—_")
    return "\n".join(out)


PROMPTS = {
    "pdd": ("Você é analista de negócios e QA sênior. Escreva o PDD (Process Definition Document) minucioso em Markdown, em português do "
            "Brasil, a partir dos FATOS em JSON. Seções: 1 Objetivo; 2 Atores e papéis; 3 Fluxos (caminho feliz e alternativos, passo a "
            "passo); 4 Regras de negócio numeradas (RN-01...), cada uma com a evidência (documento, código ou tela); 5 Telas e campos, com "
            "tabela Campo | Tipo | Obrigatório | Regra/Validação | Mensagem de erro; 6 Estados e transições (ex.: status do processo); "
            "7 Exceções e mensagens; 8 Pontos a confirmar. Sempre que ajudar o entendimento, inclua diagramas Mermaid em blocos "
            "```mermaid (flowchart do caminho feliz e alternativos, stateDiagram-v2 dos status, sequenceDiagram entre atores). Use só o que está nos fatos; o que inferir, marque como (inferido). "
            "Não invente campos que não estão nos fatos."),
    "sdd": ("Você é arquiteto de software e QA sênior. Escreva o SDD (Solution Design Document) minucioso em Markdown, em português do "
            "Brasil, a partir dos FATOS em JSON. Seções: 1 Visão geral e stack; 2 Componentes e rotas; 3 API (tabela método | rota | "
            "propósito | status esperados | formato da resposta); 4 Modelo de dados (tabelas, colunas, obrigatoriedade, chaves); "
            "5 Integrações externas; 6 Segurança (autenticação, cabeçalhos, armazenamento de tokens, achados); 7 Requisitos não "
            "funcionais observados (tempos); 8 Riscos técnicos e pontos a confirmar. Inclua diagramas Mermaid em blocos ```mermaid "
            "sempre que ajudarem: arquitetura (flowchart em camadas, nível contêiner do C4), padrões de arquitetura usados, "
            "sequenceDiagram das chamadas principais e erDiagram do modelo de dados. Use só os fatos; inferências marcadas (inferido)."),
}


async def generate(project_id: int, kinds: list[str], user_id: int | None = None) -> dict:
    async with connection() as conn:
        facts = await collect_facts(conn, project_id)
        key = facts["projeto"]["key"]
    out_dir = (await project_dir(key)) / "fontes" / "gerados"
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {}
    for kind in kinds:
        base = pdd_heuristic(facts) if kind == "pdd" else sdd_heuristic(facts)
        text, provider = base, "heuristic"
        from testpilot.ai.compact import pack
        compact, saved = pack(facts)
        res = await complete("docs", PROMPTS[kind], compact[:90000], project_id=project_id,
                             ground_facts=json.dumps(facts, ensure_ascii=False, default=str), saved_tokens=saved)
        if res and len(res.text.strip()) > 400:
            # o texto da IA vem primeiro; o inventário determinístico fica como anexo verificável
            text = res.text.strip() + "\n\n---\n\n## Anexo — inventário levantado automaticamente\n\n" + base.split("\n", 4)[-1]
            provider = res.provider
        path = out_dir / f"{kind.upper()}-{key}-{datetime.now():%Y%m%d-%H%M}.md"
        path.write_text(text, encoding="utf-8")
        async with transaction() as conn:
            sid = await conn.fetchval(
                """INSERT INTO kb.sources (project_id, kind, title, file_path, size_bytes, mime, status, progress, summary, ai_provider,
                                           created_by, generated) VALUES ($1,$2,$3,$4,$5,'text/markdown','ready',100,$6,$7,$8,true) RETURNING id""",
                project_id, kind, f"{kind.upper()} gerado pela análise ({datetime.now():%d/%m/%Y})", str(path), path.stat().st_size,
                {"generated": True, "screens": len(facts["telas"]), "rules": len(facts["requisitos"])}, provider, user_id)
            if kind == "pdd":
                n = await _contracts_from_facts(conn, project_id, sid, facts)
                result["contracts"] = n
        result[kind] = {"source_id": sid, "path": str(path), "ai_provider": provider, "chars": len(text)}
    return result


async def _contracts_from_facts(conn, project_id: int, source_id: int, facts: dict) -> int:
    """Contratos de campo a partir das telas observadas: não sobrescreve contratos de documento enviado."""
    n = 0
    for t in facts["telas"].values():
        screen = (t.get("titulo") or t.get("url") or "")[:120]
        for name, c in t["campos"].items():
            r = await conn.execute(
                """INSERT INTO kb.field_contracts (project_id, source_id, screen, field, required, ftype, rule, origin)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,'generated')
                   ON CONFLICT (project_id, screen, field) DO UPDATE SET required=EXCLUDED.required, ftype=EXCLUDED.ftype, rule=EXCLUDED.rule,
                     source_id=EXCLUDED.source_id WHERE kb.field_contracts.origin='generated'""",
                project_id, source_id, screen, name[:120], bool(c.get("required")), c.get("type") or c.get("tag"),
                ("máx. " + str(c["maxlength"]) if c.get("maxlength") else None))
            n += r.endswith("1")
    return n


async def ensure_docs(project_id: int) -> None:
    """Chamado depois da análise do Git: sem PDD/SDD, gera os dois (primeira coisa que um QA sênior faria)."""
    async with connection() as conn:
        have = {r["kind"] for r in await conn.fetch("SELECT DISTINCT kind FROM kb.sources WHERE project_id=$1 AND kind IN ('pdd','sdd')", project_id)}
        missing = [k for k in ("pdd", "sdd") if k not in have]
        pending = await conn.fetchval("""SELECT count(*) FROM run.jobs WHERE kind='generate_docs' AND project_id=$1
                                        AND status IN ('ready','leased')""", project_id)
        if missing and not pending:
            await queue.enqueue(conn, kind="generate_docs", payload={"project_id": project_id, "kinds": missing}, project_id=project_id,
                                priority=40)


# ---------------- capacidades ----------------
@capability("docs.generate", permission="sources.write", mutates=True)
async def docs_generate(ctx: Ctx, project_id: int, kinds: list[str] | None = None) -> dict:
    """Gera o PDD e/ou o SDD a partir de tudo que o Provixa.IA sabe do app (documentos, código, telas, API, banco).
    Roda em segundo plano; o resultado aparece em Fontes como documento gerado."""
    ctx.require_project(project_id)
    kinds = [k for k in (kinds or ["pdd", "sdd"]) if k in ("pdd", "sdd")]
    if not kinds:
        raise AppError("bad_kinds", "kinds: pdd e/ou sdd")
    async with connection() as conn:
        jid = await queue.enqueue(conn, kind="generate_docs", payload={"project_id": project_id, "kinds": kinds,
                                                                        "user_id": ctx.principal.user_id}, project_id=project_id, priority=60)
    await record(ctx, action="docs.generate", target_kind="project", target_id=project_id, project_id=project_id, details={"kinds": kinds})
    return {"job_id": jid, "kinds": kinds}


@capability("docs.list", permission="projects.read")
async def docs_list(ctx: Ctx, project_id: int) -> list[dict]:
    ctx.require_project(project_id)
    async with connection() as conn:
        return rows(await conn.fetch("""SELECT id, kind, title, generated, ai_provider, status, summary, created_at FROM kb.sources
                                        WHERE project_id=$1 AND kind IN ('pdd','sdd') ORDER BY created_at DESC""", project_id))


@capability("docs.read", permission="projects.read")
async def docs_read(ctx: Ctx, source_id: int) -> dict:
    """Conteúdo (Markdown) de um PDD/SDD gerado."""
    async with connection() as conn:
        s = await conn.fetchrow("SELECT project_id, kind, title, file_path, generated FROM kb.sources WHERE id=$1", source_id)
    if not s or s["kind"] not in ("pdd", "sdd"):
        raise NotFound("doc_not_found", "Documento não encontrado")
    ctx.require_project(s["project_id"])
    text = Path(s["file_path"]).read_text(encoding="utf-8") if s["generated"] and s["file_path"] and Path(s["file_path"]).exists() else None
    return {"title": s["title"], "kind": s["kind"], "generated": s["generated"], "markdown": text}


@capability("contracts.list", permission="projects.read")
async def contracts_list(ctx: Ctx, project_id: int) -> list[dict]:
    """Contratos de campo (o que o PDD/SDD exige de cada campo) usados na detecção de regressão de regra."""
    ctx.require_project(project_id)
    async with connection() as conn:
        return rows(await conn.fetch("SELECT id, screen, field, required, ftype, rule, origin FROM kb.field_contracts WHERE project_id=$1 "
                                     "ORDER BY screen, field", project_id))


@capability("contracts.save", permission="sources.write", mutates=True)
async def contracts_save(ctx: Ctx, project_id: int, field: str, screen: str = "", required: bool = True, ftype: str | None = None,
                         rule: str | None = None) -> dict:
    """Cria/ajusta um contrato de campo à mão (origem 'document': não é sobrescrito pela geração automática)."""
    ctx.require_project(project_id)
    async with connection() as conn:
        cid = await conn.fetchval("""INSERT INTO kb.field_contracts (project_id, screen, field, required, ftype, rule, origin)
                                     VALUES ($1,$2,$3,$4,$5,$6,'document') ON CONFLICT (project_id, screen, field) DO UPDATE
                                     SET required=EXCLUDED.required, ftype=EXCLUDED.ftype, rule=EXCLUDED.rule, origin='document' RETURNING id""",
                                  project_id, screen.strip()[:120], field.strip()[:120], required, ftype, rule)
    return {"id": cid}


@capability("contracts.delete", permission="sources.write", mutates=True)
async def contracts_delete(ctx: Ctx, contract_id: int) -> dict:
    async with connection() as conn:
        pid = await conn.fetchval("SELECT project_id FROM kb.field_contracts WHERE id=$1", contract_id)
        if not pid:
            raise NotFound("contract_not_found", "Contrato não encontrado")
        ctx.require_project(pid)
        await conn.execute("DELETE FROM kb.field_contracts WHERE id=$1", contract_id)
    return {"ok": True}



# ---------------- exportação (.md / .docx) ----------------
def markdown_to_docx(md: str) -> bytes:
    """Markdown do PDD/SDD → Word: títulos, parágrafos, listas, tabelas e código. Diagramas Mermaid vão como texto
    (o Word não desenha Mermaid; a prévia no app desenha)."""
    import io as _io
    import re as _re
    import docx
    d = docx.Document()
    lines = md.replace("\r\n", "\n").split("\n")
    i = 0

    def runs(par, text):
        for part in _re.split(r"(\*\*[^*]+\*\*|`[^`]+`|_[^_\s][^_]*_)", text):
            if not part:
                continue
            if part.startswith("**"):
                par.add_run(part[2:-2]).bold = True
            elif part.startswith("`"):
                r = par.add_run(part[1:-1]); r.font.name = "Consolas"
            elif part.startswith("_") and part.endswith("_"):
                par.add_run(part[1:-1]).italic = True
            else:
                par.add_run(part)
    while i < len(lines):
        l = lines[i]
        if l.startswith("```"):
            lang = l[3:].strip(); buf = []; i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                buf.append(lines[i]); i += 1
            i += 1
            if lang == "mermaid":
                d.add_paragraph("Diagrama (Mermaid — veja desenhado na prévia do Provixa.IA):").italic = True
            p = d.add_paragraph(); r = p.add_run("\n".join(buf)); r.font.name = "Consolas"
            continue
        m = _re.match(r"^(#{1,6})\s+(.*)$", l)
        if m:
            d.add_heading(m.group(2).replace("**", ""), level=min(4, len(m.group(1)) - 1 if len(m.group(1)) > 1 else 0)); i += 1; continue
        if l.startswith("|") and i + 1 < len(lines) and _re.match(r"^\|?\s*:?-{2,}", lines[i + 1]):
            cells = lambda s: [c.strip().replace("\\|", "|") for c in _re.split(r"(?<!\\)\|", s.strip().strip("|"))]  # noqa: E731
            head = cells(l); i += 2; body = []
            while i < len(lines) and lines[i].startswith("|"):
                body.append(cells(lines[i])); i += 1
            t = d.add_table(rows=1, cols=len(head)); t.style = "Table Grid"
            for n, c in enumerate(head):
                t.rows[0].cells[n].text = c.replace("**", "")
                for r in t.rows[0].cells[n].paragraphs[0].runs:
                    r.bold = True
            for row in body:
                cs = t.add_row().cells
                for n in range(len(head)):
                    cs[n].text = (row[n] if n < len(row) else "").replace("**", "")
            continue
        m = _re.match(r"^\s*([-*+]|\d+[.)])\s+(.*)$", l)
        if m:
            runs(d.add_paragraph(style="List Number" if m.group(1)[0].isdigit() else "List Bullet"), m.group(2)); i += 1; continue
        if l.strip() in ("---", "***"):
            i += 1; continue
        if l.strip():
            runs(d.add_paragraph(), l.lstrip("> "))
        i += 1
    buf = _io.BytesIO(); d.save(buf)
    return buf.getvalue()


async def doc_export(source_id: int) -> tuple[str, str, bytes]:
    async with connection() as conn:
        s = await conn.fetchrow("SELECT project_id, kind, title, file_path FROM kb.sources WHERE id=$1 AND kind IN ('pdd','sdd')", source_id)
    if not s or not s["file_path"] or not Path(s["file_path"]).exists():
        raise NotFound("doc_not_found", "Documento não encontrado")
    return s["file_path"], str(s["project_id"]), Path(s["file_path"]).read_bytes()
