"""Planos de teste: geração pela IA, versões, edição, aprovação, comparação, pastas e filtros."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from testpilot.ai import heuristic
from testpilot.ai.providers import complete, extract_json
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, Conflict, NotFound
from testpilot.db.pool import connection, row, rows, transaction

PLAN_SYSTEM = ("Você é um analista de testes. Estruture o plano de testes em JSON com o formato "
               '{"suites":[{"code":"S1","name":"...","cases":[{"code":"CT-001","title":"...","steps":[{"action":"..."}],'
               '"expected":"...","kinds":["positive"],"priority":"high","requirement_codes":["REQ-1"],"exec_mode":"script"}]}]}. '
               "Use nos passos a linguagem: abrir <rota>; preencher \"campo\" com \"valor\"; clicar \"texto\"; "
               "verificar texto \"x\"; verificar url contém \"trecho\"; selecionar \"campo\" opção \"valor\"; marcar \"rótulo\"; "
               "api POST /caminho {json} => 201. Para login use os marcadores {{usuario}} e {{senha}} (nunca escreva senhas reais). "
               "Cada caso precisa de um resultado esperado verificável (o que deve aparecer na tela ou mudar de estado). "
               "Cubra caminho feliz, validações (campos obrigatórios, formatos, limites) e regras de negócio. Responda só o JSON.")


def unique_case_codes(structured: dict) -> dict:
    """Códigos de caso únicos na versão. O mesmo caso vindo duas vezes (trechos sobrepostos de um documento, fluxo do
    escopo repetido no texto) entra uma vez só; um código repetido com conteúdo diferente ganha sufixo (-2, -3...)."""
    seen: dict[str, str] = {}
    for s in structured.get("suites") or []:
        keep = []
        for c in s.get("cases") or []:
            code = (c.get("code") or "").strip() or f"CT-{len(seen) + 1:03d}"
            sig = json.dumps([c.get("title"), [st.get("action") if isinstance(st, dict) else st for st in c.get("steps") or []]],
                             sort_keys=True, default=str)
            if code in seen:
                if seen[code] == sig:
                    continue
                n = 2
                while f"{code}-{n}" in seen:
                    n += 1
                code = f"{code}-{n}"
            seen[code] = sig
            c["code"] = code
            keep.append(c)
        s["cases"] = keep
    structured["suites"] = [s for s in structured.get("suites") or [] if s.get("cases")]
    return structured


async def _insert_version(conn, plan_id: int, structured: dict, *, generated_by: str, user_id: int | None,
                          major: int, minor: int, parent_id: int | None, source_ids: list[int] | None = None,
                          change_summary: dict | None = None) -> int:
    structured = unique_case_codes(structured)
    # passos sem valor recebem massa gerada pelo que o caso testa (válido no positivo, inválido no negativo)
    from testpilot.services.testdata import fill_plan
    pid_ = await conn.fetchval("SELECT project_id FROM plan.plans WHERE id=$1", plan_id)
    contracts = [dict(r) for r in await conn.fetch("SELECT screen, field, required, ftype, rule FROM kb.field_contracts WHERE project_id=$1", pid_)]
    massa = fill_plan(structured, contracts, seed=plan_id)
    if massa["filled_steps"]:
        change_summary = {**(change_summary or {}), "massa_gerada": {"passos": massa["filled_steps"], "campos": [f["field"] for f in massa["fields"]]}}
    content_hash = hashlib.sha256(json.dumps(structured, sort_keys=True, default=str).encode()).digest()
    vid = await conn.fetchval(
        """INSERT INTO plan.versions (plan_id, major, minor, generated_by, source_ids, parent_id, change_summary,
                                      content_hash, created_by) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING id""",
        plan_id, major, minor, generated_by, source_ids or [], parent_id, change_summary or {}, content_hash, user_id)
    project_id = await conn.fetchval("SELECT project_id FROM plan.plans WHERE id=$1", plan_id)
    req_ids = {r["code"]: r["id"] for r in await conn.fetch("SELECT id, code FROM kb.requirements WHERE project_id=$1", project_id)}
    ord_case = 0
    for si, s in enumerate(structured["suites"]):
        suite_id = await conn.fetchval("INSERT INTO plan.suites (version_id, code, name, ord) VALUES ($1,$2,$3,$4) RETURNING id",
                                       vid, s["code"], s["name"], si)
        for c in s["cases"]:
            ord_case += 1
            cid = await conn.fetchval(
                """INSERT INTO plan.cases (version_id, suite_id, code, title, priority, kinds, exec_mode, preconditions,
                                           test_data, expected, agent_instructions, traceability, ord)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13) RETURNING id""",
                vid, suite_id, c["code"], c["title"], c.get("priority", "medium"), c.get("kinds", []),
                c.get("exec_mode", "script"), c.get("preconditions"), c.get("test_data", {}), c.get("expected"),
                c.get("agent_instructions"), c.get("traceability", {}), ord_case)
            for i, st in enumerate(c.get("steps", [])):
                action = st["action"] if isinstance(st, dict) else str(st)
                await conn.execute("INSERT INTO plan.steps (case_id, ord, action, data, expected) VALUES ($1,$2,$3,$4,$5)",
                                   cid, i + 1, action, st.get("data") if isinstance(st, dict) else None,
                                   st.get("expected") if isinstance(st, dict) else None)
            for code in c.get("requirement_codes", []):
                if code in req_ids:
                    await conn.execute("INSERT INTO plan.case_requirements VALUES ($1,$2) ON CONFLICT DO NOTHING", cid, req_ids[code])
    await conn.execute("UPDATE plan.plans SET latest_version_id=$2, status=CASE WHEN status='approved' THEN 'approved' ELSE 'draft' END "
                       "WHERE id=$1", plan_id, vid)
    return vid


async def load_version(conn, version_id: int) -> dict:
    v = row(await conn.fetchrow("SELECT v.*, p.project_id, p.name plan_name FROM plan.versions v JOIN plan.plans p ON p.id=v.plan_id "
                                "WHERE v.id=$1", version_id))
    if not v:
        raise NotFound("version_not_found", "Versão não encontrada")
    v.pop("content_hash", None)
    suites = rows(await conn.fetch("SELECT id, code, name FROM plan.suites WHERE version_id=$1 ORDER BY ord", version_id))
    cases = rows(await conn.fetch(
        """SELECT c.*, coalesce((SELECT array_agg(r.code ORDER BY r.code) FROM plan.case_requirements cr
                                  JOIN kb.requirements r ON r.id=cr.requirement_id WHERE cr.case_id=c.id), '{}') requirement_codes
           FROM plan.cases c WHERE c.version_id=$1 ORDER BY c.ord""", version_id))
    steps = rows(await conn.fetch("SELECT s.case_id, s.ord, s.action, s.data, s.expected FROM plan.steps s JOIN plan.cases c ON c.id=s.case_id "
                                  "WHERE c.version_id=$1 ORDER BY s.case_id, s.ord", version_id))
    by_case: dict[int, list] = {}
    for st in steps:
        st["parsed"] = heuristic.parse_step(st["action"])
        by_case.setdefault(st["case_id"], []).append(st)
    for c in cases:
        c["steps"] = by_case.get(c["id"], [])
    for s in suites:
        s["cases"] = [c for c in cases if c["suite_id"] == s["id"]]
    v["suites"] = suites
    v["stats"] = {"suites": len(suites), "cases": len(cases)}
    return v


def _structured_from_loaded(v: dict) -> dict:
    return {"suites": [{"code": s["code"], "name": s["name"], "cases": [
        {k: c[k] for k in ("code", "title", "priority", "kinds", "exec_mode", "preconditions", "test_data", "expected",
                           "agent_instructions", "traceability", "requirement_codes")} | {
            "steps": [{"action": st["action"], "data": st["data"], "expected": st["expected"]} for st in c["steps"]]}
        for c in s["cases"]]} for s in v["suites"]]}


@capability("plans.list", permission="plans.read")
async def plans_list(ctx: Ctx, project_id: int | None = None, folder_id: int | None = None, status: str | None = None,
                     tag: str | None = None, search: str | None = None, mode: str | None = None, limit: int = 200) -> list[dict]:
    """Lista planos com filtros (pasta inclui subpastas, status, tag, busca aproximada, modo)."""
    scope = ctx.principal.project_scope
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT p.id, p.project_id, pr.key project_key, p.name, p.status, p.tags, p.default_mode, f.path::text folder,
                      cv.label current_version, lv.label latest_version, lv.status latest_status,
                      (SELECT count(*) FROM plan.cases c WHERE c.version_id = coalesce(p.current_version_id, p.latest_version_id)) cases,
                      le.code last_execution, le.status last_status, le.summary last_summary, u.display_name owner, p.updated_at
               FROM plan.plans p JOIN core.projects pr ON pr.id=p.project_id
               LEFT JOIN core.folders f ON f.id=p.folder_id
               LEFT JOIN plan.versions cv ON cv.id=p.current_version_id
               LEFT JOIN plan.versions lv ON lv.id=p.latest_version_id
               LEFT JOIN sec.users u ON u.id=p.owner_id
               LEFT JOIN LATERAL (SELECT code, status, summary FROM run.executions e WHERE e.plan_id=p.id ORDER BY queued_at DESC LIMIT 1) le ON true
               WHERE ($1::bigint IS NULL OR p.project_id=$1)
                 AND ($2::bigint IS NULL OR f.path <@ (SELECT path FROM core.folders WHERE id=$2))
                 AND ($3::text IS NULL OR p.status=$3)
                 AND ($4::text IS NULL OR p.tags @> ARRAY[$4])
                 AND ($5::text IS NULL OR p.name ILIKE '%' || $5 || '%' OR p.name % $5)
                 AND ($6::text IS NULL OR p.default_mode=$6)
                 AND ($7::bigint[] IS NULL OR p.project_id = ANY($7))
               ORDER BY p.updated_at DESC LIMIT $8""",
            project_id, folder_id, status, tag, search, mode, list(scope) if scope is not None else None, min(limit, 1000)))


@capability("plans.get", permission="plans.read")
async def plans_get(ctx: Ctx, plan_id: int, version_id: int | None = None) -> dict:
    """Plano com a versão pedida (padrão: última) e o histórico de versões."""
    async with connection() as conn:
        p = row(await conn.fetchrow("SELECT * FROM plan.plans WHERE id=$1", plan_id))
        if not p:
            raise NotFound("plan_not_found", "Plano não encontrado")
        ctx.require_project(p["project_id"])
        vid = version_id or p["latest_version_id"]
        p["version"] = await load_version(conn, vid) if vid else None
        p["versions"] = rows(await conn.fetch(
            """SELECT v.id, v.label, v.status, v.generated_by, v.change_summary, v.created_at, v.approved_at,
                      a.display_name approved_by, c.display_name created_by
               FROM plan.versions v LEFT JOIN sec.users a ON a.id=v.approved_by LEFT JOIN sec.users c ON c.id=v.created_by
               WHERE v.plan_id=$1 ORDER BY v.major DESC, v.minor DESC""", plan_id))
        if vid:
            p["coverage"] = row(await conn.fetchrow(
                """SELECT count(DISTINCT r.id) total, count(DISTINCT cr.requirement_id) covered,
                          coalesce(array_agg(DISTINCT r.code) FILTER (WHERE cr.requirement_id IS NULL), '{}') uncovered
                   FROM kb.requirements r
                   LEFT JOIN plan.case_requirements cr ON cr.requirement_id=r.id
                        AND cr.case_id IN (SELECT id FROM plan.cases WHERE version_id=$2)
                   WHERE r.project_id=$1 AND r.active""", p["project_id"], vid))
    return p


@capability("plans.generate", permission="plans.write", mutates=True)
async def plans_generate(ctx: Ctx, project_id: int, name: str, source_ids: list[int] | None = None,
                         folder_id: int | None = None, tags: list[str] | None = None, ignore_gaps: bool = False) -> dict:
    """A IA estrutura o plano a partir das fontes (texto livre do usuário + requisitos) e cria uma versão rascunho.
    Antes, analisa o que falta: se houver perguntas bloqueantes, devolve as perguntas em vez de gerar (ciclo de esclarecimento)."""
    from testpilot.services.readiness import apply_answers, assess
    readiness = await assess(project_id, ctx.principal.user_id)
    if not readiness["ready"] and not ignore_gaps:
        return {"needs_clarification": True, "questions": readiness["questions"], "strategy": readiness["strategy"],
                "message": f"Antes de montar o plano preciso de {readiness['blocking']} resposta(s). Responda as perguntas ou dispense as que não se aplicam."}
    from testpilot.services.scope import filter_chunks, load_scope, scope_plan_text, scope_prompt, tag_areas
    async with connection() as conn:
        sc = await load_scope(conn, project_id)
        srcs = await conn.fetch("SELECT id FROM kb.sources WHERE project_id=$1 AND status='ready' AND ($2::bigint[] IS NULL OR id = ANY($2))",
                                project_id, source_ids)
        ids = [r["id"] for r in srcs]
        text = "\n".join(filter_chunks(sc, [r["content"] for r in await conn.fetch(
            "SELECT c.content FROM kb.chunks c JOIN kb.sources s ON s.id=c.source_id WHERE c.source_id = ANY($1) "
            "AND s.kind IN ('test_plan_text','user_story','document','pdd','sdd','transcript','conversation') ORDER BY c.source_id, c.ord", ids)]))
        all_reqs = rows(await conn.fetch("SELECT code, kind, text, story_key, source_id FROM kb.requirements WHERE project_id=$1 AND active", project_id))
        # plano a partir de fontes escolhidas: cobre os requisitos DESSAS fontes (os outros planos cobrem os demais)
        in_text = {m.upper() for m in re.findall(r"\b(?:REQ|RN|AC|RF|US)-\d+\b", text, re.I)}
        reqs = [{k: r[k] for k in ("code", "kind", "text", "story_key")} for r in all_reqs
                if source_ids is None or r["code"] in in_text or r["source_id"] in ids]
        confidential = await conn.fetchval("SELECT bool_or(confidential) FROM kb.sources WHERE id = ANY($1)", ids) or False
        rules = [r["text"] for r in await conn.fetch("SELECT text FROM plan.acceptance_rules WHERE project_id=$1 AND active", project_id)]
    scope_txt = scope_prompt(sc)
    scope_flows = scope_plan_text(sc, sources_have_cases=any(heuristic.CASE_RX.match(x) and not heuristic.STEP_RX.match(x) and not heuristic.REQ_RX.match(x)
                                                             for x in text.splitlines()))
    if not text.strip() and not reqs and not scope_flows.strip():
        raise AppError("no_sources", "Nenhuma fonte processada para gerar o plano")
    structured, provider = None, "heuristico"
    from testpilot.ai.compact import encode
    from testpilot.ai.compress import compress_prose
    async with connection() as conn:
        gcfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='ai_guard'") or {}
    doc_text, saved = compress_prose(text, gcfg)
    ai = await complete("plan", PLAN_SYSTEM, (scope_txt + "\n\n" if scope_txt else "")
                        + f"Requisitos:\n{encode(reqs)}\n\nRegras de aceitação:\n"
                        f"{encode(rules)}\n\nTexto do usuário e documentos:\n{doc_text[:60000]}",
                        project_id=project_id, confidential=confidential, saved_tokens=saved)
    if ai:
        try:
            structured = extract_json(ai.text)
            provider = ai.provider
            for s in structured["suites"]:
                for c in s["cases"]:
                    c.setdefault("steps", [])
        except Exception:  # noqa: BLE001
            structured = None
    if structured is None:
        # sem IA: os fluxos do escopo vêm primeiro (cada área vira suíte), depois o texto das fontes
        structured = heuristic.structure_plan((scope_flows + "\n" + text) if scope_flows else text, reqs)
    structured = unique_case_codes(tag_areas(sc, structured))
    lint = heuristic.lint_plan(structured, {r["code"] for r in all_reqs})
    # web: o app só abre (ou deve ser testado) em janela anônima/InPrivate? decide pelas fontes; o ajuste manual vale mais
    private = heuristic.detect_private_browsing("\n".join([scope_txt or "", scope_flows or "", text]))
    async with connection() as conn:
        prof = await conn.fetchval("SELECT profile FROM core.projects WHERE id=$1", project_id) or {}
        if (prof.get("browser") or {}).get("source") != "manual":
            newb = {"private": bool(private), "why": (private or {}).get("why"), "source": "fontes"}
            cur = prof.get("browser") or {}
            if any(cur.get(k) != v for k, v in newb.items()):
                # só a decisão de janela anônima muda: relógio/semente/fuso/tela (repetibilidade) são preservados
                await conn.execute("UPDATE core.projects SET profile = coalesce(profile, '{}'::jsonb) || jsonb_build_object('browser', "
                                   "coalesce(profile->'browser', '{}'::jsonb) || $2::jsonb) WHERE id=$1", project_id, newb)
            prof["browser"] = {**cur, **newb}
    if isinstance(structured.get("stats"), dict):
        structured["stats"]["cases"] = sum(len(s["cases"]) for s in structured["suites"])
    async with transaction() as conn:
        structured = await apply_answers(conn, project_id, structured)
        plan = await conn.fetchrow("SELECT id FROM plan.plans WHERE project_id=$1 AND name=$2", project_id, name)
        if plan:
            pid = plan["id"]
            last = await conn.fetchrow("SELECT max(major) major FROM plan.versions WHERE plan_id=$1", pid)
            major, parent = (last["major"] or 0) + 1, await conn.fetchval("SELECT latest_version_id FROM plan.plans WHERE id=$1", pid)
        else:
            if folder_id is None:
                folder_id = await conn.fetchval("SELECT id FROM core.folders WHERE project_id=$1 ORDER BY nlevel(path) LIMIT 1", project_id)
            pid = await conn.fetchval("INSERT INTO plan.plans (project_id, folder_id, name, tags, owner_id) VALUES ($1,$2,$3,$4,$5) RETURNING id",
                                      project_id, folder_id, name, tags or [], ctx.principal.user_id)
            major, parent = 1, None
        vid = await _insert_version(conn, pid, structured, generated_by="ai", user_id=ctx.principal.user_id,
                                    major=major, minor=0, parent_id=parent, source_ids=ids)
        await conn.execute("UPDATE plan.versions SET status='in_review' WHERE id=$1", vid)
        await conn.execute("UPDATE plan.plans SET status=CASE WHEN current_version_id IS NULL THEN 'in_review' ELSE status END WHERE id=$1", pid)
    stats = structured.get("stats") or {"cases": sum(len(s["cases"]) for s in structured["suites"]), "suites": len(structured["suites"])}
    async with connection() as conn:
        cs = await conn.fetchval("SELECT change_summary FROM plan.versions WHERE id=$1", vid) or {}
    if cs.get("massa_gerada"):
        stats["massa_gerada"] = cs["massa_gerada"]
    if lint:
        async with connection() as conn:
            await conn.execute("UPDATE plan.versions SET change_summary = coalesce(change_summary,'{}'::jsonb) || jsonb_build_object('avisos', $2::jsonb) "
                               "WHERE id=$1", vid, lint)
    return {"plan_id": pid, "version_id": vid, "provider": provider, "stats": stats, "strategy": readiness["strategy"],
            "open_questions": readiness["open"], "warnings": lint,
            "message": f"Estruturei {stats.get('suites')} suítes e {stats.get('cases')} casos."
                       + (f" Gerei massa para {stats['massa_gerada']['passos']} passo(s) sem valor "
                          f"({', '.join(stats['massa_gerada']['campos'][:6])})." if stats.get("massa_gerada") else "")
                       + (" As fontes indicam que o app abre em janela anônima/InPrivate: os casos web vão rodar assim."
                          if (prof.get("browser") or {}).get("private") else "")
                       + (f" {len(lint)} aviso(s) de qualidade para revisar (ex.: {lint[0]['message'][:140]})" if lint else "")
                       + " Revise e aprove o plano."}


@capability("plans.save_version", permission="plans.write", mutates=True)
async def plans_save_version(ctx: Ctx, plan_id: int, suites: list[dict], note: str | None = None) -> dict:
    """Salva edição manual do plano como nova versão (minor) em revisão."""
    async with transaction() as conn:
        last = await conn.fetchrow("SELECT id, major, minor FROM plan.versions WHERE plan_id=$1 ORDER BY major DESC, minor DESC LIMIT 1", plan_id)
        if not last:
            raise NotFound("plan_not_found", "Plano sem versões")
        vid = await _insert_version(conn, plan_id, {"suites": suites}, generated_by="user", user_id=ctx.principal.user_id,
                                    major=last["major"], minor=last["minor"] + 1, parent_id=last["id"],
                                    change_summary={"note": note} if note else {})
        await conn.execute("UPDATE plan.versions SET status='in_review' WHERE id=$1", vid)
    return {"version_id": vid}


@capability("plans.approve", permission="plans.approve", mutates=True)
async def plans_approve(ctx: Ctx, plan_id: int, version_id: int) -> dict:
    """Aprova a versão. A anterior aprovada fica 'superseded'. Em seguida o app pergunta se pode gerar o código."""
    async with transaction() as conn:
        v = await conn.fetchrow("SELECT status, label FROM plan.versions WHERE id=$1 AND plan_id=$2 FOR UPDATE", version_id, plan_id)
        if not v:
            raise NotFound("version_not_found", "Versão não encontrada")
        if v["status"] == "approved":
            raise Conflict("already_approved", "Versão já aprovada")
        await conn.execute("UPDATE plan.versions SET status='superseded' WHERE plan_id=$1 AND status='approved'", plan_id)
        await conn.execute("UPDATE plan.versions SET status='approved', approved_by=$2, approved_at=now() WHERE id=$1",
                           version_id, ctx.principal.user_id)
        await conn.execute("UPDATE plan.plans SET status='approved', current_version_id=$2 WHERE id=$1", plan_id, version_id)
    return {"approved": v["label"], "next": {"question": f"Plano {v['label']} aprovado. Posso gerar o código Python de execução?",
                                             "capability": "code.generate", "args": {"version_id": version_id}}}


@capability("plans.compare", permission="plans.read")
async def plans_compare(ctx: Ctx, version_a: int, version_b: int) -> dict:
    """Compara duas versões por código de caso: adicionados, removidos e alterados."""
    async with connection() as conn:
        a = await load_version(conn, version_a)
        b = await load_version(conn, version_b)

    def flat(v):
        return {c["code"]: c for s in v["suites"] for c in s["cases"]}
    fa, fb = flat(a), flat(b)
    changed = []
    for code in fa.keys() & fb.keys():
        ca, cb = fa[code], fb[code]
        diff = [k for k in ("title", "expected", "priority", "exec_mode", "agent_instructions") if ca[k] != cb[k]]
        if [s["action"] for s in ca["steps"]] != [s["action"] for s in cb["steps"]]:
            diff.append("steps")
        if diff:
            changed.append({"code": code, "fields": diff})
    return {"added": sorted(fb.keys() - fa.keys()), "removed": sorted(fa.keys() - fb.keys()), "changed": changed,
            "a": a["label"], "b": b["label"]}


@capability("plans.restore_version", permission="plans.write", mutates=True)
async def plans_restore(ctx: Ctx, plan_id: int, version_id: int) -> dict:
    """Cria nova versão em revisão com o conteúdo de uma versão antiga."""
    async with transaction() as conn:
        v = await load_version(conn, version_id)
        last = await conn.fetchrow("SELECT id, major, minor FROM plan.versions WHERE plan_id=$1 ORDER BY major DESC, minor DESC LIMIT 1", plan_id)
        nid = await _insert_version(conn, plan_id, _structured_from_loaded(v), generated_by="user", user_id=ctx.principal.user_id,
                                    major=last["major"], minor=last["minor"] + 1, parent_id=last["id"],
                                    change_summary={"restored_from": v["label"]})
        await conn.execute("UPDATE plan.versions SET status='in_review' WHERE id=$1", nid)
    return {"version_id": nid}


@capability("plans.update", permission="plans.write", mutates=True)
async def plans_update(ctx: Ctx, plan_id: int, name: str | None = None, folder_id: int | None = None,
                       tags: list[str] | None = None, default_mode: str | None = None, archived: bool | None = None) -> dict:
    """Renomeia, move de pasta, altera tags, modo padrão ou arquiva o plano."""
    async with connection() as conn:
        return row(await conn.fetchrow(
            """UPDATE plan.plans SET name=COALESCE($2,name), folder_id=COALESCE($3,folder_id), tags=COALESCE($4,tags),
                   default_mode=COALESCE($5,default_mode),
                   status=CASE WHEN $6::bool THEN 'archived' WHEN $6 = false AND status='archived' THEN 'draft' ELSE status END
               WHERE id=$1 RETURNING id, name, folder_id, tags, default_mode, status""",
            plan_id, name, folder_id, tags, default_mode, archived))


@capability("plans.create", permission="plans.write", mutates=True)
async def plans_create(ctx: Ctx, project_id: int, name: str, folder_id: int | None = None, default_mode: str = "hybrid",
                       suites: list[dict] | None = None) -> dict:
    """Cadastra um plano novo (em branco ou com suítes informadas), sem gerar pelas fontes. Cada projeto pode ter
    quantos planos quiser: regressão, fumaça, ponta a ponta, por módulo…"""
    ctx.require_project(project_id)
    name = (name or "").strip()
    if not name:
        raise AppError("name_required", "Informe o nome do plano")
    async with transaction() as conn:
        if await conn.fetchval("SELECT 1 FROM plan.plans WHERE project_id=$1 AND lower(name)=lower($2)", project_id, name):
            raise AppError("plan_exists", f"Já existe um plano “{name}” neste projeto. Escolha outro nome ou abra o existente.", status=409)
        pid = await conn.fetchval("INSERT INTO plan.plans (project_id, folder_id, name, tags, owner_id, default_mode) VALUES ($1,$2,$3,$4,$5,$6) RETURNING id",
                                  project_id, folder_id, name, [], ctx.principal.user_id, default_mode)
        vid = await _insert_version(conn, pid, {"suites": suites or [{"name": "Suíte 1", "cases": []}]}, generated_by="user",
                                    user_id=ctx.principal.user_id, major=1, minor=0, parent_id=None, change_summary={"created": "manual"})
    return {"plan_id": pid, "version_id": vid}


@capability("plans.duplicate", permission="plans.write", mutates=True)
async def plans_duplicate(ctx: Ctx, plan_id: int, new_name: str) -> dict:
    """Duplica o plano (última versão) com outro nome."""
    async with transaction() as conn:
        p = await conn.fetchrow("SELECT * FROM plan.plans WHERE id=$1", plan_id)
        v = await load_version(conn, p["latest_version_id"])
        nid = await conn.fetchval("INSERT INTO plan.plans (project_id, folder_id, name, tags, owner_id, default_mode) VALUES ($1,$2,$3,$4,$5,$6) RETURNING id",
                                  p["project_id"], p["folder_id"], new_name, p["tags"], ctx.principal.user_id, p["default_mode"])
        vid = await _insert_version(conn, nid, _structured_from_loaded(v), generated_by="user", user_id=ctx.principal.user_id,
                                    major=1, minor=0, parent_id=None, change_summary={"duplicated_from": plan_id})
    return {"plan_id": nid, "version_id": vid}


async def new_minor_from_adjustment(conn, case_id: int, *, add_step: str | None, expected_append: str | None,
                                    instructions_append: str | None, user_id: int | None) -> tuple[int, int]:
    """Usado após contestação: copia a versão do caso para uma nova minor com o caso ajustado."""
    vid = await conn.fetchval("SELECT version_id FROM plan.cases WHERE id=$1", case_id)
    code = await conn.fetchval("SELECT code FROM plan.cases WHERE id=$1", case_id)
    v = await load_version(conn, vid)
    st = _structured_from_loaded(v)
    for s in st["suites"]:
        for c in s["cases"]:
            if c["code"] == code:
                if add_step:
                    c["steps"].append({"action": add_step, "data": None, "expected": None})
                if expected_append:
                    c["expected"] = ((c["expected"] or "") + " " + expected_append).strip()
                if instructions_append:
                    c["agent_instructions"] = ((c["agent_instructions"] or "") + "\n" + instructions_append).strip()
    plan_id = v["plan_id"]
    last = await conn.fetchrow("SELECT id, major, minor FROM plan.versions WHERE plan_id=$1 ORDER BY major DESC, minor DESC LIMIT 1", plan_id)
    nid = await _insert_version(conn, plan_id, st, generated_by="ai_adjustment", user_id=user_id, major=last["major"],
                                minor=last["minor"] + 1, parent_id=vid, change_summary={"adjusted_case": code})
    new_case = await conn.fetchval("SELECT id FROM plan.cases WHERE version_id=$1 AND code=$2", nid, code)
    return nid, new_case


@capability("testdata.dataset", permission="plans.read")
async def testdata_dataset(ctx: Ctx, version_id: int) -> dict:
    """Massa de dados da versão do plano, campo a campo: valores válidos, limites e inválidos (com o motivo), pela técnica de
    partição de equivalência e valor-limite, a partir dos campos que os casos preenchem e dos contratos de campo conhecidos.
    Mostra também, por caso, a massa que o Provixa.IA gerou quando o plano não trazia valores."""
    import re as _re
    from testpilot.services.testdata import FILL_RX, variations
    async with connection() as conn:
        v = await conn.fetchrow("SELECT v.id, p.project_id FROM plan.versions v JOIN plan.plans p ON p.id=v.plan_id WHERE v.id=$1", version_id)
        if not v:
            raise NotFound("version_not_found", "Versão não encontrada")
        ctx.require_project(v["project_id"])
        cases = await conn.fetch("SELECT id, code, title, test_data FROM plan.cases WHERE version_id=$1 ORDER BY ord", version_id)
        steps = await conn.fetch("SELECT s.case_id, s.action FROM plan.steps s JOIN plan.cases c ON c.id=s.case_id WHERE c.version_id=$1", version_id)
        contracts = {r["field"].lower(): dict(r) for r in await conn.fetch(
            "SELECT field, required, ftype, rule FROM kb.field_contracts WHERE project_id=$1", v["project_id"])}
    labels: list[str] = []
    for st in steps:
        m = FILL_RX.match((st["action"] or "").strip())
        if m and m.group(2) not in labels and "{{" not in (m.group(3) or ""):
            labels.append(m.group(2))
    for k, c in contracts.items():
        if c["required"] and c["field"] not in labels:
            labels.append(c["field"])
    fields = []
    for i, lb in enumerate(labels):
        ct = contracts.get(lb.lower().lstrip("#")) or contracts.get(lb.lower()) or {}
        fields.append(variations(lb, ct.get("ftype"), bool(ct.get("required")), ct.get("rule"), seed=version_id + i))
    generated = [{"case": c["code"], "title": c["title"], **(c["test_data"] or {}).get("massa", {})}
                 for c in cases if (c["test_data"] or {}).get("massa")]
    return {"version_id": version_id, "fields": [f for f in fields if f["type"] != "credencial"], "generated": generated}


@capability("projects.set_browser", permission="plans.write", mutates=True)
async def projects_set_browser(ctx: Ctx, project_id: int, private: bool | None) -> dict:
    """Janela anônima/InPrivate para os casos web do projeto: true (sempre), false (nunca) ou null (o Provixa.IA decide
    pelas fontes na próxima geração do plano)."""
    from testpilot.services.audit import record
    ctx.require_project(project_id)
    val = {"private": None, "why": None, "source": "fontes"} if private is None else \
        {"private": bool(private), "why": "definido manualmente no projeto", "source": "manual"}
    async with connection() as conn:
        await conn.execute("UPDATE core.projects SET profile = coalesce(profile, '{}'::jsonb) || jsonb_build_object('browser', "
                           "coalesce(profile->'browser', '{}'::jsonb) || $2::jsonb) WHERE id=$1", project_id, val)
    await record(ctx, action="projects.browser_set", target_kind="project", target_id=str(project_id), project_id=project_id, details=val)
    return val


@capability("projects.set_controls", permission="plans.write", mutates=True)
async def projects_set_controls(ctx: Ctx, project_id: int, clock: str | None = None, random_seed: int | None = None,
                                timezone: str | None = None, viewport: str | None = None) -> dict:
    """Controles de repetibilidade dos casos web: relógio fixo/inicial do navegador (ISO, ex. 2026-01-15T10:00:00-03:00),
    semente do Math.random, fuso e tamanho de tela (ex. 390x844). Vazio = comportamento real do navegador."""
    from datetime import datetime as _dt
    from testpilot.services.audit import record
    ctx.require_project(project_id)
    if clock:
        try:
            _dt.fromisoformat(clock)
        except ValueError:
            raise AppError("bad_clock", "Relógio: use data/hora ISO, ex. 2026-01-15T10:00:00-03:00")
    if viewport and not re.fullmatch(r"\d{3,4}x\d{3,4}", viewport):
        raise AppError("bad_viewport", "Tela: largura x altura, ex. 1366x768 ou 390x844")
    if timezone and not re.fullmatch(r"[A-Za-z_]+(/[A-Za-z_+-]+){0,2}", timezone):
        raise AppError("bad_timezone", "Fuso IANA, ex. America/Sao_Paulo")
    val = {"clock": clock or None, "random_seed": random_seed, "timezone": timezone or None, "viewport": viewport or None}
    async with connection() as conn:
        await conn.execute("UPDATE core.projects SET profile = coalesce(profile, '{}'::jsonb) || jsonb_build_object('browser', "
                           "coalesce(profile->'browser', '{}'::jsonb) || $2::jsonb) WHERE id=$1", project_id, val)
    await record(ctx, action="projects.controls_set", target_kind="project", target_id=str(project_id), project_id=project_id, details=val)
    return val


@capability("plans.lint", permission="plans.read")
async def plans_lint(ctx: Ctx, version_id: int) -> dict:
    """Avisos de qualidade da versão: começo direto em etapa interna (URL), regra citada sem fonte, dependência
    inexistente, protocolo usado antes de ser capturado."""
    async with connection() as conn:
        v = await load_version(conn, version_id)
        ctx.require_project(v["project_id"])
        known = {r["code"] for r in await conn.fetch("SELECT code FROM kb.requirements WHERE project_id=$1 AND active", v["project_id"])}
    for s in v["suites"]:
        for c in s["cases"]:
            for st in c["steps"]:
                st["parsed"] = st.get("parsed") or heuristic.parse_step(st["action"])
    return {"version_id": version_id, "warnings": heuristic.lint_plan(v, known)}
