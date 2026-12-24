"""Escopo do teste: o que analisar no app quando não for testar tudo.

Cada projeto tem um modo (full = app inteiro; focused = só as áreas incluídas) e áreas com objetivo em linguagem
natural, tela de entrada, persona, palavras-chave e fluxos. O escopo orienta:
  - a geração do plano (IA e motor heurístico): só as áreas incluídas, com prioridade e persona;
  - a filtragem das fontes no modo focado (trechos sem relação com nenhuma área ficam de fora);
  - a rastreabilidade (cada caso guarda a área em traceability.area) e a cobertura por área;
  - os agentes (PicoClaw, FreeFall): o objetivo da área entra nas instruções.
Processos BPMN importados viram sugestões de fluxo da área correspondente.
"""
from __future__ import annotations

import json
import re
import unicodedata

from testpilot.ai.providers import complete, extract_json
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.services.audit import record


def _norm(s: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", (s or "").lower()) if unicodedata.category(ch) != "Mn")


def _clean_keywords(kws) -> list[str]:
    out = []
    for k in kws or []:
        k = str(k).strip()
        if k and k.lower() not in (x.lower() for x in out):
            out.append(k[:60])
    return out[:30]


def _clean_flows(flows) -> list[dict]:
    out = []
    for f in flows or []:
        if isinstance(f, str):
            f = {"name": f, "steps": []}
        if not isinstance(f, dict) or not str(f.get("name", "")).strip():
            continue
        steps = [str(s).strip()[:500] for s in (f.get("steps") or []) if str(s).strip()][:60]
        out.append({"name": str(f["name"]).strip()[:200], "steps": steps, "expected": (str(f.get("expected") or "").strip()[:1000] or None),
                    "source": f.get("source") if f.get("source") in ("manual", "bpmn", "ia", "mapeamento") else "manual"})
    return out[:40]


async def load_scope(conn, project_id: int) -> dict:
    p = await conn.fetchrow("SELECT id, scope_mode, scope_notes FROM core.projects WHERE id=$1", project_id)
    if not p:
        raise NotFound("project_not_found", "Projeto não encontrado")
    areas = rows(await conn.fetch("SELECT id, name, goal, entry, persona, keywords, flows, included, priority, ord, updated_at "
                                  "FROM core.scope_areas WHERE project_id=$1 ORDER BY ord, id", project_id))
    return {"project_id": project_id, "mode": p["scope_mode"], "notes": p["scope_notes"], "areas": areas}


@capability("scope.get", permission="projects.read")
async def scope_get(ctx: Ctx, project_id: int) -> dict:
    """Escopo do teste do projeto: modo (app inteiro ou focado), observações e áreas com objetivo, entrada, persona,
    palavras-chave e fluxos. Inclui a cobertura atual (casos do plano aprovado mais recente por área)."""
    ctx.require_project(project_id)
    async with connection() as conn:
        sc = await load_scope(conn, project_id)
        cov = await conn.fetch(
            """SELECT c.traceability->>'area' area, count(*) n FROM plan.cases c JOIN plan.plans p ON p.current_version_id=c.version_id
               WHERE p.project_id=$1 GROUP BY 1""", project_id)
        sc["coverage"] = {r["area"] or "": r["n"] for r in cov}
        sc["bpm_processes"] = rows(await conn.fetch("SELECT DISTINCT ON (process_key) id, process_key, name FROM kb.bpm_processes WHERE project_id=$1 ORDER BY process_key, version DESC", project_id)) \
            if await conn.fetchval("SELECT to_regclass('kb.bpm_processes') IS NOT NULL") else []
    return sc


@capability("scope.set_mode", permission="projects.write", mutates=True)
async def scope_set_mode(ctx: Ctx, project_id: int, mode: str, notes: str | None = None) -> dict:
    """Define se o teste cobre o app inteiro (full) ou só as áreas incluídas (focused), com observações gerais."""
    ctx.require_project(project_id)
    if mode not in ("full", "focused"):
        raise AppError("bad_mode", "Modo deve ser full (app inteiro) ou focused (áreas escolhidas)")
    async with connection() as conn:
        if mode == "focused" and not await conn.fetchval("SELECT count(*) FROM core.scope_areas WHERE project_id=$1 AND included", project_id):
            raise AppError("scope_empty", "Cadastre ao menos uma área incluída antes de focar o teste")
        await conn.execute("UPDATE core.projects SET scope_mode=$2, scope_notes=$3 WHERE id=$1", project_id, mode, (notes or "").strip()[:4000] or None)
    await record(ctx, action="scope.mode", target_kind="project", target_id=str(project_id), project_id=project_id, details={"mode": mode})
    return {"ok": True, "mode": mode}


@capability("scope.save_area", permission="projects.write", mutates=True)
async def scope_save_area(ctx: Ctx, project_id: int, name: str, goal: str = "", area_id: int | None = None, entry: str | None = None,
                          persona: str | None = None, keywords: list[str] | None = None, flows: list | None = None,
                          included: bool = True, priority: int = 2) -> dict:
    """Cria ou atualiza uma área do escopo. goal = o que analisar (ex.: "abrir sinistro de colisão e acompanhar o status
    até a análise"); flows = fluxos a cobrir, cada um com passos na linguagem do plano (abrir, preencher, clicar, verificar)."""
    ctx.require_project(project_id)
    name = (name or "").strip()
    if not name:
        raise AppError("name_required", "Dê um nome à área")
    if priority not in (1, 2, 3):
        raise AppError("bad_priority", "Prioridade 1 (alta), 2 (média) ou 3 (baixa)")
    args = (name[:120], (goal or "").strip()[:4000], (entry or "").strip()[:500] or None, (persona or "").strip()[:120] or None,
            _clean_keywords(keywords), _clean_flows(flows), bool(included), priority)
    async with transaction() as conn:
        if area_id:
            got = await conn.fetchval("UPDATE core.scope_areas SET name=$3, goal=$4, entry=$5, persona=$6, keywords=$7, flows=$8, "
                                      "included=$9, priority=$10 WHERE id=$1 AND project_id=$2 RETURNING id", area_id, project_id, *args)
            if not got:
                raise NotFound("area_not_found", "Área não encontrada")
        else:
            if await conn.fetchval("SELECT 1 FROM core.scope_areas WHERE project_id=$1 AND lower(name)=lower($2)", project_id, name):
                raise AppError("area_exists", f"Já existe uma área chamada {name}")
            ord_ = await conn.fetchval("SELECT coalesce(max(ord), 0) + 1 FROM core.scope_areas WHERE project_id=$1", project_id)
            area_id = await conn.fetchval("INSERT INTO core.scope_areas (project_id, name, goal, entry, persona, keywords, flows, included, "
                                          "priority, ord, created_by) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11) RETURNING id",
                                          project_id, *args, ord_, ctx.principal.user_id)
    await record(ctx, action="scope.area_saved", target_kind="scope_area", target_id=str(area_id), project_id=project_id,
                 details={"name": name, "included": included})
    return {"id": area_id, "ok": True}


@capability("scope.delete_area", permission="projects.write", mutates=True)
async def scope_delete_area(ctx: Ctx, area_id: int) -> dict:
    async with transaction() as conn:
        a = await conn.fetchrow("SELECT project_id, name FROM core.scope_areas WHERE id=$1", area_id)
        if not a:
            raise NotFound("area_not_found", "Área não encontrada")
        ctx.require_project(a["project_id"])
        await conn.execute("DELETE FROM core.scope_areas WHERE id=$1", area_id)
        if not await conn.fetchval("SELECT count(*) FROM core.scope_areas WHERE project_id=$1 AND included", a["project_id"]):
            await conn.execute("UPDATE core.projects SET scope_mode='full' WHERE id=$1", a["project_id"])
    await record(ctx, action="scope.area_deleted", target_kind="scope_area", target_id=str(area_id), project_id=a["project_id"],
                 details={"name": a["name"]})
    return {"ok": True}


SUGGEST_SYSTEM = ("Você é um analista de testes. A partir das telas mapeadas, dos títulos dos documentos e dos processos de negócio, "
                  "proponha as ÁREAS de teste do sistema (agrupe telas por funcionalidade de negócio). Responda só JSON: "
                  '{"areas":[{"name":"...","goal":"o que analisar, em uma ou duas frases","entry":"rota ou tela inicial",'
                  '"persona":"quem usa","keywords":["..."],"priority":1}]}. No máximo 8 áreas, nomes curtos em português.')


@capability("scope.suggest", permission="projects.read")
async def scope_suggest(ctx: Ctx, project_id: int) -> dict:
    """Sugere áreas de teste a partir do mapeamento de telas, das fontes e dos processos BPMN (IA, com reserva heurística).
    Não grava nada: o usuário escolhe o que entra no escopo."""
    ctx.require_project(project_id)
    async with connection() as conn:
        screens = rows(await conn.fetch("SELECT name, route FROM map.screens WHERE project_id=$1 AND NOT out_of_scope ORDER BY id LIMIT 120", project_id)) \
            if await conn.fetchval("SELECT to_regclass('map.screens') IS NOT NULL") else []
        docs = [r["title"] for r in await conn.fetch("SELECT title FROM kb.sources WHERE project_id=$1 ORDER BY id LIMIT 80", project_id)]
        heads = [r["h"] for r in await conn.fetch(
            r"""SELECT DISTINCT substring(content from '(?m)^#{1,3}\s+([^\n]{3,80})') h FROM kb.chunks WHERE project_id=$1 LIMIT 200""", project_id) if r["h"]]
        bpm = await _bpm_flows(conn, project_id)
        existing = {r["name"].lower() for r in await conn.fetch("SELECT name FROM core.scope_areas WHERE project_id=$1", project_id)}
    areas: list[dict] = []
    ai = await complete("plan", SUGGEST_SYSTEM, json.dumps({"telas": screens, "documentos": docs, "secoes": heads[:120],
                                                           "processos": [b["name"] for b in bpm]}, ensure_ascii=False),
                        project_id=project_id)
    provider = "heuristico"
    if ai:
        try:
            areas = [a for a in extract_json(ai.text).get("areas", []) if isinstance(a, dict) and a.get("name")]
            provider = ai.provider
        except Exception:  # noqa: BLE001
            areas = []
    if not areas:
        areas = _heuristic_areas(screens, heads)
    for b in bpm:     # processo de negócio: sempre vira sugestão com os caminhos como fluxos
        areas.append({"name": f"Processo: {b['name']}"[:120], "goal": f"Percorrer os caminhos do processo {b['name']} e validar cada decisão",
                      "keywords": [b["name"]], "flows": b["flows"], "priority": 1, "source": "bpmn"})
    for a in areas:
        a["exists"] = a["name"].lower() in existing
        a["keywords"] = _clean_keywords(a.get("keywords"))
        a["flows"] = _clean_flows(a.get("flows"))
    return {"provider": provider, "areas": areas[:16]}


def _heuristic_areas(screens: list[dict], heads: list[str]) -> list[dict]:
    groups: dict[str, list[str]] = {}
    for s in screens:
        r = (s.get("route") or "").split("?")[0]
        seg = next((p for p in re.split(r"[/#]+", r) if p and not p.endswith(".html")), None) or (s["name"].split(" ")[0] if s.get("name") else "Geral")
        groups.setdefault(seg.capitalize(), []).append(s["name"])
    out = [{"name": k[:60], "goal": f"Validar as telas de {k}: {', '.join(v[:5])}", "keywords": [k], "priority": 2} for k, v in groups.items()]
    if not out:
        out = [{"name": h[:60], "goal": f"Validar {h}", "keywords": [h.split(" ")[0]], "priority": 2} for h in heads[:6]]
    return out[:8]


async def _bpm_flows(conn, project_id: int) -> list[dict]:
    if not await conn.fetchval("SELECT to_regclass('kb.bpm_processes') IS NOT NULL"):
        return []
    from testpilot.services.knowledge import process_paths
    out = []
    for p in await conn.fetch("SELECT DISTINCT ON (process_key) id, name FROM kb.bpm_processes WHERE project_id=$1 "
                                  "ORDER BY process_key, version DESC", project_id):
        try:
            paths = await process_paths(conn, p["id"], max_paths=12)
        except Exception:  # noqa: BLE001
            paths = []
        out.append({"name": p["name"], "flows": [{"name": f"Caminho {i + 1}: {' → '.join(pt[:4])}{'…' if len(pt) > 4 else ''}",
                                                  "steps": [f"etapa: {t}" for t in pt], "source": "bpmn"} for i, pt in enumerate(paths)]})
    return out


# ---------- uso na geração do plano ----------
def scope_prompt(sc: dict) -> str:
    inc = [a for a in sc["areas"] if a["included"]]
    exc = [a for a in sc["areas"] if not a["included"]]
    if not sc["areas"]:
        return ""
    lines = ["ESCOPO DO TESTE " + ("(FOCADO: gere casos SOMENTE para as áreas abaixo)" if sc["mode"] == "focused" else "(app inteiro; priorize as áreas abaixo)")]
    for a in sorted(inc, key=lambda x: (x["priority"], x["ord"])):
        lines.append(f"- Área \"{a['name']}\" (prioridade {['alta', 'média', 'baixa'][a['priority'] - 1]}"
                     + (f", persona {a['persona']}" if a.get("persona") else "") + (f", entrada {a['entry']}" if a.get("entry") else "")
                     + f"): {a['goal']}")
        for f in a["flows"]:
            lines.append(f"  · fluxo {f['name']}" + (": " + " | ".join(f["steps"][:12]) if f["steps"] else ""))
    if exc:
        lines.append("FORA DO ESCOPO (não gere casos): " + "; ".join(a["name"] + (f" ({a['goal'][:80]})" if a["goal"] else "") for a in exc))
    if sc.get("notes"):
        lines.append("Observações: " + sc["notes"])
    lines.append('Em cada caso, preencha "traceability": {"area": "<nome exato da área>"}.')
    return "\n".join(lines)


def scope_plan_text(sc: dict, sources_have_cases: bool = False) -> str:
    """Fluxos das áreas na linguagem do plano, para o motor heurístico: cada área vira suíte e cada fluxo vira caso.
    Área sem fluxo vira um caso exploratório só quando as fontes não trazem casos prontos (senão duplicaria o plano do usuário)."""
    out = []
    for a in sorted([a for a in sc["areas"] if a["included"]], key=lambda x: (x["priority"], x["ord"])):
        if not a["flows"] and sources_have_cases:
            continue
        flows = a["flows"] or ([{"name": a["goal"] or a["name"], "steps": [f"abrir {a['entry']}"] if a.get("entry") else [], "expected": a["goal"]}])
        out.append(f"Suíte: {a['name']}")
        for f in flows:
            out.append(f"Caso: {f['name']}")
            out += [f"- {s}" for s in f["steps"] if not s.lower().startswith("etapa:")]
            if f.get("expected") or a["goal"]:
                out.append(f"- esperado: {f.get('expected') or a['goal']}")
            out.append(f"- prioridade: {['alta', 'média', 'baixa'][a['priority'] - 1]}")
    return "\n".join(out)


def filter_chunks(sc: dict, chunks: list[str]) -> list[str]:
    """Modo focado: só trechos das fontes que falam de alguma área incluída (por nome ou palavra-chave)."""
    if sc["mode"] != "focused":
        return chunks
    terms = {_norm(t) for a in sc["areas"] if a["included"] for t in [a["name"], *a["keywords"]] if len(t) >= 3}
    terms |= {_norm(w) for a in sc["areas"] if a["included"] for w in re.findall(r"[\wÀ-ú]{5,}", a["name"])}
    return [c for c in chunks if any(t in _norm(c) for t in terms)]


def tag_areas(sc: dict, structured: dict) -> dict:
    """Marca traceability.area em cada caso (a IA às vezes esquece): pela suíte com o nome da área ou por palavra-chave."""
    areas = [a for a in sc["areas"] if a["included"]]
    if not areas:
        return structured
    for s in structured.get("suites", []):
        suite_hit = next((a for a in areas if _norm(a["name"]) == _norm(s.get("name", ""))), None)
        for c in s.get("cases", []):
            tr = c.setdefault("traceability", {}) if isinstance(c.get("traceability"), dict) else c.setdefault("traceability", {})
            if tr.get("area") and any(_norm(tr["area"]) == _norm(a["name"]) for a in areas):
                continue
            text = _norm(" ".join([s.get("name", ""), c.get("title", ""), c.get("expected") or ""]))
            words = set(re.findall(r"\w+", text))

            def score(a):   # nome inteiro, palavra-chave ou palavras do nome ("BPM/Análise" casa com "Atendimento e análise (BPM)")
                whole = sum(2 for k in [a["name"], *a["keywords"]] if _norm(k) and _norm(k) in text)
                toks = {t for t in re.findall(r"\w+", _norm(a["name"])) if len(t) >= 3}
                return whole + sum(1 for t in toks if t in words)
            hit = suite_hit or max(areas, key=score)
            if suite_hit or score(hit) > 0:
                tr["area"] = hit["name"]
    return structured
