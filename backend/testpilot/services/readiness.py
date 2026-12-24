"""Ciclo de esclarecimento: antes de montar o plano, a IA analisa tudo o que o usuário enviou (fontes, app, ambiente,
mapeamento, código) e pergunta o que falta. O plano só é gerado quando não há lacunas bloqueantes (ou o usuário dispensa).
Também decide a estratégia de automação: ler o código-fonte, navegar no app web, explorar o app desktop (UIA) ou imagens."""
from __future__ import annotations

import json
import re

from testpilot.ai import heuristic
from testpilot.ai.providers import complete, extract_json
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, rows, transaction
from testpilot.security import vault

QUESTION_SYSTEM = ("Você é analista de testes. Liste o que falta para montar um plano de testes executável sem suposições. "
                   'Responda JSON {"questions":[{"question":"...","kind":"general|expected|ambiguous_step|conflict","target":{}}]}. '
                   "Pergunte só o que não está nas fontes.")


async def _texts(conn, project_id: int) -> str:
    return "\n".join(r["content"] for r in await conn.fetch(
        "SELECT c.content FROM kb.chunks c JOIN kb.sources s ON s.id=c.source_id WHERE s.project_id=$1 AND s.status='ready' ORDER BY c.source_id, c.ord",
        project_id))


def decide_strategy(app_type: str, has_git: bool, has_url: bool, has_exe: bool, has_images: bool) -> dict:
    steps, why = [], []
    if has_git:
        steps.append("code")
        why.append("O código-fonte está disponível: a IA lê rotas, componentes, data-testid e validações para montar scripts estáveis.")
    if app_type in ("web", "mixed", "api") and has_url:
        steps.append("live_web")
        why.append("O app web está acessível: a IA navega pelas telas e extrai id, CSS, XPath, ordem de Tab, posição e recorte de imagem de cada elemento.")
    if app_type in ("desktop", "sap_gui", "mixed") and has_exe:
        steps.append("live_desktop")
        why.append("App desktop: a IA abre o executável na máquina Windows e lê a árvore de automação (UI Automation) — AutomationId, nome, tipo, posição e imagem.")
    if has_images:
        steps.append("image")
        why.append("Há imagens das telas: o OCR identifica textos, botões e campos para clique por texto/imagem quando não houver seletor.")
    primary = "code" if has_git else ("live_desktop" if "live_desktop" in steps else ("live_web" if "live_web" in steps else ("image" if has_images else None)))
    return {"primary": primary, "modes": steps, "why": why,
            "locator_order": ["testid/AutomationId", "papel acessível/nome", "CSS", "XPath", "texto", "OCR", "imagem", "Tab", "coordenadas"]}


async def assess(project_id: int, user_id: int | None = None) -> dict:
    found: list[dict] = []
    async with connection() as conn:
        p = await conn.fetchrow("SELECT * FROM core.projects WHERE id=$1", project_id)
        if not p:
            raise NotFound("project_not_found", "Projeto não encontrado")
        env = await conn.fetchrow("SELECT * FROM core.environments WHERE project_id=$1 ORDER BY id LIMIT 1", project_id)
        n_sources = await conn.fetchval("SELECT count(*) FROM kb.sources WHERE project_id=$1 AND status='ready'", project_id)
        has_git = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM kb.git_repos WHERE project_id=$1)", project_id)
        has_img = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM kb.sources WHERE project_id=$1 AND kind='screenshot')", project_id)
        text = await _texts(conn, project_id)
        reqs = rows(await conn.fetch("SELECT code, kind, text FROM kb.requirements WHERE project_id=$1 AND active", project_id))
        labels = {(r["label"] or "").strip().lower() for r in await conn.fetch("SELECT label FROM map.objects WHERE project_id=$1", project_id)}
        answered = {r["question"] for r in await conn.fetch("SELECT question FROM kb.gaps WHERE project_id=$1 AND status <> 'open'", project_id)}

    def add(kind: str, question: str, target: dict | None = None, blocking: bool = True):
        if question not in answered:
            found.append({"kind": kind, "question": question, "target": target or {}, "blocking": blocking})

    if not n_sources:
        add("no_sources", "Envie pelo menos uma fonte: plano de testes, história com critérios de aceite, PDD/SDD, vídeo, prints ou o Git do app.")
    if p["app_type"] in ("web", "mixed", "api") and not (env and env["base_url"]):
        add("base_url", f"Qual é a URL do ambiente de teste de {p['name']}? (ex.: https://app-hml.empresa.local)")
    if p["app_type"] in ("desktop", "sap_gui") and not (env and env["executable"]):
        add("executable", f"Qual é o caminho do executável de {p['name']} na máquina de teste? (ex.: C:\\Program Files\\App\\app.exe)")
    if env and not env["credential_secret_id"] and re.search(r"\b(login|entrar|senha|password|autentica[cç][aã]o)\b", text, re.I):
        add("credentials", "Os testes envolvem login. Qual usuário e senha de teste devo usar? (responda no formato usuario / senha — fica guardado no cofre)")

    if re.search(r"captcha|hcaptcha|recaptcha|turnstile|n[aã]o sou (um )?rob[oô]", text, re.I) and not (env and (env["bypass"] or {}).get("header")):
        add("general", "As fontes citam CAPTCHA. No ambiente de teste use as chaves de teste do provedor (reCAPTCHA, hCaptcha, Turnstile) "
                       "ou informe um header de liberação que o backend do app aceite só em HML. Qual opção será usada? "
                       "(sem isso o teste pausa e pede que uma pessoa resolva o desafio na tela)", {"topic": "captcha"}, blocking=False)
    plan = heuristic.structure_plan(text, reqs) if text else {"suites": []}
    unknown: dict[str, list[str]] = {}     # uma pergunta por campo, com todos os casos que o usam
    for s in plan["suites"]:
        for c in s["cases"]:
            has_check = any((st["parsed"] and st["parsed"]["kind"].startswith(("expect", "api", "probe_"))) or
                            re.search(r"\b(verifi|confirm|valid|deve (aparecer|exibir|mostrar)|garanta)", st["action"], re.I)
                            for st in c["steps"])
            if not c.get("expected") and not has_check:
                add("expected", f"Qual é o resultado esperado de {c['code']} — “{c['title']}”? (o que deve aparecer ou acontecer)", {"case_code": c["code"]})
            for st in c["steps"]:
                pr = st["parsed"]
                if pr and pr["kind"] in ("fill", "select", "expect_field") and labels and pr["args"][0].strip().lower() not in labels \
                        and not pr["args"][0].strip().startswith(("#", "[", "css=", "xpath=", "//")):
                    unknown.setdefault(pr["args"][0], [])
                    if c["code"] not in unknown[pr["args"][0]]:
                        unknown[pr["args"][0]].append(c["code"])
                if pr is None and c.get("exec_mode") == "script":
                    add("ambiguous_step", f"Em {c['code']}, o passo “{st['action']}” não está claro. Descreva a ação (ex.: clicar \"Salvar\").",
                        {"case_code": c["code"]}, blocking=False)
    covered = {code for s in plan["suites"] for c in s["cases"] for code in c["requirement_codes"]}
    for r in reqs:
        if r["code"] not in covered and r["kind"] != "business_rule" and not r["code"].startswith("COD-"):
            add("requirement_untested", f"Como verificar {r['code']} — “{r['text'][:120]}”? Informe passos ou o resultado esperado (senão o agente testa pela descrição).",
                {"requirement": r["code"]}, blocking=False)
    nums: dict[str, set] = {}
    for r in reqs:
        for m in re.finditer(r"(\d+[.,]\d+)\s*%", r["text"]):
            nums.setdefault(re.sub(r"\d+[.,]\d+\s*%", "", r["text"])[:40].lower(), set()).add(m.group(1))
    for k, vals in nums.items():
        if len(vals) > 1:
            add("conflict", f"As fontes trazem valores diferentes para “{k.strip()}”: {', '.join(sorted(vals))}. Qual é o correto?")

    if text:
        ai = await complete("ingest", QUESTION_SYSTEM, json.dumps({"app": p["name"], "requirements": reqs, "text": text[:30000]}, ensure_ascii=False),
                            project_id=project_id)
        if ai:
            try:
                for q in extract_json(ai.text).get("questions", [])[:10]:
                    add(q.get("kind", "general") if q.get("kind") in ("general", "expected", "ambiguous_step", "conflict") else "general",
                        q["question"], q.get("target"), blocking=False)
            except Exception:  # noqa: BLE001
                pass

    for label, codes in unknown.items():
        add("field_unknown", f"O campo “{label}” ({', '.join(codes[:6])}{'…' if len(codes) > 6 else ''}) não foi encontrado no mapeamento "
                             "do app. Qual é o nome exato na tela?", {"case_codes": codes, "case_code": codes[0], "label": label}, blocking=False)
    async with transaction() as conn:
        # pergunta automática que a nova análise já não levanta (fonte corrigida, regra nova) sai sozinha da fila
        await conn.execute("""UPDATE kb.gaps SET status='dismissed', answer='Resolvida: a análise atual das fontes não levanta mais esta dúvida',
                                     answered_at=now() WHERE project_id=$1 AND status='open' AND source='heuristic' AND NOT (question = ANY($2))""",
                           project_id, [g["question"] for g in found])
        for g in found:
            await conn.execute("""INSERT INTO kb.gaps (project_id, question, kind, target, blocking, source) VALUES ($1,$2,$3,$4,$5,'heuristic')
                                  ON CONFLICT (project_id, kind, md5(question)) WHERE status='open' DO NOTHING""",
                               project_id, g["question"], g["kind"], g["target"], g["blocking"])
        strategy = decide_strategy(p["app_type"], has_git, bool(env and env["base_url"]), bool(env and env["executable"]), has_img)
        await conn.execute("UPDATE core.projects SET strategy=$2 WHERE id=$1", project_id, strategy)
        open_gaps = rows(await conn.fetch("SELECT id, kind, question, target, blocking FROM kb.gaps WHERE project_id=$1 AND status='open' ORDER BY blocking DESC, id",
                                          project_id))
    blocking = [g for g in open_gaps if g["blocking"]]
    return {"ready": not blocking, "blocking": len(blocking), "open": len(open_gaps), "questions": open_gaps, "strategy": strategy,
            "stats": {"sources": n_sources, "requirements": len(reqs), "draft_cases": sum(len(s["cases"]) for s in plan["suites"])}}


@capability("knowledge.assess", permission="projects.read", mutates=True)
async def knowledge_assess(ctx: Ctx, project_id: int) -> dict:
    """A IA analisa tudo o que foi enviado, lista o que falta (perguntas) e escolhe a estratégia de automação."""
    return await assess(project_id, ctx.principal.user_id)


@capability("gaps.list", permission="projects.read")
async def gaps_list(ctx: Ctx, project_id: int, include_closed: bool = False) -> list[dict]:
    """Perguntas da IA (abertas e, se pedido, respondidas)."""
    async with connection() as conn:
        return rows(await conn.fetch("SELECT id, kind, question, answer, status, target, blocking, created_at, answered_at FROM kb.gaps "
                                     "WHERE project_id=$1 AND ($2 OR status='open') ORDER BY status, blocking DESC, id", project_id, include_closed))


@capability("gaps.respond", permission="sources.write", mutates=True)
async def gaps_respond(ctx: Ctx, gap_id: int, answer: str | None = None, dismiss: bool = False) -> dict:
    """Responde (ou dispensa) uma pergunta. Respostas são aplicadas: URL/executável no ambiente, credencial no cofre,
    resultado esperado no caso. Depois a análise roda de novo para ver se ainda falta algo."""
    async with transaction() as conn:
        g = await conn.fetchrow("SELECT * FROM kb.gaps WHERE id=$1 AND status='open' FOR UPDATE", gap_id)
        if not g:
            raise NotFound("gap_not_found", "Pergunta não encontrada ou já respondida")
        if dismiss:
            await conn.execute("UPDATE kb.gaps SET status='dismissed', answered_by=$2, answered_at=now() WHERE id=$1", gap_id, ctx.principal.user_id)
        else:
            if not answer or not answer.strip():
                raise AppError("answer_required", "Informe a resposta")
            env = await conn.fetchrow("SELECT id FROM core.environments WHERE project_id=$1 ORDER BY id LIMIT 1", g["project_id"])
            if g["kind"] == "base_url" and env:
                await conn.execute("UPDATE core.environments SET base_url=$2 WHERE id=$1", env["id"], answer.strip())
            elif g["kind"] == "executable" and env:
                await conn.execute("UPDATE core.environments SET executable=$2 WHERE id=$1", env["id"], answer.strip())
            elif g["kind"] == "credentials" and env:
                ref = f"cofre://projeto/{g['project_id']}/credencial"
                nonce, ct = vault.encrypt(answer.strip().encode(), aad=ref.encode())
                sid = await conn.fetchval("""INSERT INTO sec.secrets (ref, kind, nonce, ciphertext, created_by) VALUES ($1,'credential',$2,$3,$4)
                                             ON CONFLICT (ref) DO UPDATE SET nonce=EXCLUDED.nonce, ciphertext=EXCLUDED.ciphertext, rotated_at=now()
                                             RETURNING id""", ref, nonce, ct, ctx.principal.user_id)
                await conn.execute("UPDATE core.environments SET credential_secret_id=$2 WHERE id=$1", env["id"], sid)
                answer = "[guardado no cofre]"
            await conn.execute("UPDATE kb.gaps SET answer=$2, status='answered', answered_by=$3, answered_at=now() WHERE id=$1",
                               gap_id, answer, ctx.principal.user_id)
            if g["kind"] not in ("credentials",):
                sid = await conn.fetchval("SELECT id FROM kb.sources WHERE project_id=$1 AND title='Esclarecimentos' AND kind='conversation'", g["project_id"])
                if not sid:
                    sid = await conn.fetchval("INSERT INTO kb.sources (project_id, kind, title, status, created_by) VALUES ($1,'conversation','Esclarecimentos','ready',$2) RETURNING id",
                                              g["project_id"], ctx.principal.user_id)
                n = await conn.fetchval("SELECT count(*) FROM kb.chunks WHERE source_id=$1", sid)
                await conn.execute("INSERT INTO kb.chunks (source_id, project_id, ord, locator, content) VALUES ($1,$2,$3,'esclarecimento',$4)",
                                   sid, g["project_id"], n, f"Pergunta: {g['question']}\nResposta: {answer}")
    return await assess(g["project_id"], ctx.principal.user_id)


async def apply_answers(conn, project_id: int, structured: dict) -> dict:
    """Aplica respostas tipadas ao plano estruturado (resultado esperado, nome de campo)."""
    ans = await conn.fetch("SELECT kind, target, answer FROM kb.gaps WHERE project_id=$1 AND status='answered' AND kind IN ('expected','field_unknown')", project_id)
    for a in ans:
        codes = (a["target"] or {}).get("case_codes") or [(a["target"] or {}).get("case_code")]
        for s in structured["suites"]:
            for c in s["cases"]:
                if c["code"] not in codes:
                    continue
                if a["kind"] == "expected":
                    c["expected"] = a["answer"]
                    m = re.search(r'"([^"]+)"', a["answer"])
                    if m and not any("verificar texto" in (st["action"] if isinstance(st, dict) else st) for st in c["steps"]):
                        c["steps"].append({"action": f'verificar texto "{m.group(1)}"', "parsed": heuristic.parse_step(f'verificar texto "{m.group(1)}"')})
                elif a["kind"] == "field_unknown":
                    old = (a["target"] or {}).get("label")
                    for st in c["steps"]:
                        st["action"] = st["action"].replace(f'"{old}"', f'"{a["answer"].strip()}"')
    return structured
