"""Assistente guiado: montar o teste completo de um app novo por perguntas.

Perguntas determinísticas (sem gastar tokens), na ordem em que um QA sênior levanta o contexto: o que é o app, onde
roda, como entra, o que testar, qual o caminho feliz, regras, documentos, código, banco, segurança e modo de
preenchimento. No fim, cria o projeto, o ambiente, o escopo e o briefing; dispara mapeamento das telas, análise do
repositório, PDD/SDD e o plano — que continua precisando de aprovação humana.

A senha do app NUNCA passa pelo chat: a pergunta de credencial é um formulário seguro que grava direto no cofre.
"""
from __future__ import annotations

import re
import unicodedata

from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError

APP_TYPES = [("web", "Web (navegador)"), ("api", "API"), ("desktop", "Desktop (Windows)"), ("mobile", "Mobile"), ("mixed", "Misto"), ("sap_gui", "SAP GUI")]
ENV_KINDS = [("hml", "Homologação"), ("qa", "QA"), ("dev", "Desenvolvimento"), ("preview", "Preview")]

QUESTIONS = [
    {"id": "name", "type": "text", "q": "Qual é o nome do app que vamos testar?", "placeholder": "Ex.: Portal de Sinistros"},
    {"id": "key", "type": "text", "q": "Sigla do projeto (2 a 32 letras/números) — aparece nos códigos dos casos.", "suggest": "key"},
    {"id": "app_type", "type": "choice", "q": "Que tipo de app é?", "options": APP_TYPES},
    {"id": "base_url", "type": "url", "q": "Qual é a URL do ambiente de teste?", "when": lambda a: a.get("app_type") in ("web", "api", "mixed", "mobile"),
     "placeholder": "https://hml.minhaempresa.com.br"},
    {"id": "env_kind", "type": "choice", "q": "Que ambiente é esse? (produção não é permitido para testes que gravam dados)", "options": ENV_KINDS},
    {"id": "login", "type": "choice", "q": "O app pede login?", "options": [("sim", "Sim"), ("nao", "Não"), ("sso", "Sim, por SSO corporativo")]},
    {"id": "private", "type": "choice", "q": "O app precisa abrir em janela anônima/InPrivate (ex.: só funciona sem login, cookies ou cache anteriores)?",
     "options": [("auto", "Não sei — o Provixa.IA decide pelos documentos"), ("sim", "Sim, sempre em janela anônima"), ("nao", "Não")],
     "when": lambda a: a.get("app_type") in ("web", "mixed"), "optional": True},
    {"id": "goal", "type": "textarea", "q": "Em poucas frases: o que o app faz e quem usa?",
     "placeholder": "Ex.: o segurado abre um sinistro de colisão e acompanha o status; o analista avalia e decide."},
    {"id": "scope_mode", "type": "choice", "q": "Vamos testar o app inteiro ou só algumas áreas?", "options": [("full", "O app inteiro"), ("partial", "Só algumas áreas")]},
    {"id": "areas", "type": "textarea", "q": "Quais áreas testar? Uma por linha, no formato “Nome: o que verificar”.",
     "when": lambda a: a.get("scope_mode") == "partial", "placeholder": "Sinistro: abrir sinistro de colisão e acompanhar o status\nAnálise: analista aprova ou recusa"},
    {"id": "happy_path", "type": "textarea", "q": "Descreva o caminho feliz principal, um passo por linha (como você faria à mão).",
     "placeholder": "Abrir o portal\nEntrar com usuário e senha\nClicar em Novo sinistro\nPreencher a placa\nEnviar\nVer o número do protocolo"},
    {"id": "expected", "type": "text", "q": "O que prova que deu certo no fim do caminho feliz?", "placeholder": "Ex.: aparece “Sinistro registrado” e o número do protocolo"},
    {"id": "rules", "type": "textarea", "q": "Regras de negócio importantes (campos obrigatórios, validações, cálculos, prazos). Pode pular.", "optional": True,
     "placeholder": "Placa obrigatória no formato Mercosul\nData do ocorrido não pode ser futura"},
    {"id": "negatives", "type": "textarea", "q": "Erros que o app precisa barrar (casos negativos). Pode pular.", "optional": True,
     "placeholder": "Enviar sem placa deve mostrar “Placa obrigatória”"},
    {"id": "docs", "type": "upload", "q": "Tem documentos (PDD, SDD, manual, BPMN, prints, planilhas)? Envie agora ou pule — sem eles o Provixa.IA gera PDD e SDD a partir das telas.",
     "optional": True},
    {"id": "repo", "type": "url", "q": "URL do repositório Git do app (opcional — melhora a análise de regras e a regressão).", "optional": True},
    {"id": "database", "type": "choice", "q": "Quer comparar o banco de dados entre versões? (conexão só leitura, guardada no cofre)",
     "options": [("nao", "Não agora"), ("sim", "Sim")]},
    {"id": "security", "type": "choice", "q": "Ativar testes de segurança ativos neste ambiente (XSS com marcador inofensivo, acesso sem login, upload proibido)?",
     "options": [("sim", "Sim, é ambiente de teste"), ("nao", "Não")]},
    {"id": "input_mode", "type": "choice", "q": "Como preencher os formulários nos testes?",
     "options": [("both", "Os dois e comparar (recomendado)"), ("human", "Como usuário real (digitando)"), ("fast", "Direto (mais rápido)")]},
    {"id": "uat", "type": "choice", "q": "Ao final, se o caminho feliz passar, gerar massa de dados para uma pessoa validar no app?",
     "options": [("sim", "Sim"), ("nao", "Não")]},
]


def suggest_key(name: str) -> str:
    n = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().upper()
    words = [w for w in re.findall(r"[A-Z0-9]+", n) if w not in ("DE", "DA", "DO", "DAS", "DOS", "E", "THE", "OF")]
    k = "".join(w[0] for w in words) if len(words) > 1 else (words[0][:6] if words else "APP")
    return (k if len(k) >= 2 else (words[0][:4] if words else "APP"))[:12]


def _visible(q: dict, a: dict) -> bool:
    return q.get("when") is None or q["when"](a)


def validate(qid: str, value, a: dict):
    q = next(x for x in QUESTIONS if x["id"] == qid)
    if q["type"] in ("text", "textarea", "url"):
        value = (value or "").strip()
        if not value and not q.get("optional"):
            raise AppError("answer_required", "Preciso dessa resposta para continuar")
    if qid == "key" and value:
        value = value.upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,31}", value):
            raise AppError("bad_key", "Use letras maiúsculas, números, - e _ (2 a 32)")
    if q["type"] == "url" and value and not re.match(r"^(https?://|git@|ssh://)", value):
        raise AppError("bad_url", "Informe o endereço completo, começando com http:// ou https://")
    if q["type"] == "choice" and value not in [o[0] for o in q["options"]]:
        raise AppError("bad_choice", "Escolha uma das opções")
    return value


def next_question(a: dict) -> dict | None:
    for q in QUESTIONS:
        if q["id"] in a or not _visible(q, a):
            continue
        out = {k: v for k, v in q.items() if k != "when"}
        if q.get("suggest") == "key":
            out["default"] = suggest_key(a.get("name", ""))
        if q["id"] == "login" and a.get("login") is None:
            out["note"] = "Se for “Sim”, eu abro um campo seguro para usuário e senha: eles vão direto para o cofre, não para esta conversa."
        total = sum(1 for x in QUESTIONS if _visible(x, a))
        out["progress"] = {"answered": sum(1 for x in QUESTIONS if x["id"] in a and _visible(x, a)), "total": total}
        return out
    return None


def summary(a: dict) -> list[str]:
    lab = dict(APP_TYPES) | dict(ENV_KINDS)
    lines = [f"App: {a.get('name')} ({a.get('key')}) · {lab.get(a.get('app_type'), a.get('app_type'))}",
             f"Ambiente: {lab.get(a.get('env_kind'), a.get('env_kind'))} · {a.get('base_url') or '—'} · login: {a.get('login')}",
             f"Escopo: {'app inteiro' if a.get('scope_mode') == 'full' else 'áreas: ' + ', '.join(x.split(':')[0] for x in (a.get('areas') or '').splitlines() if x.strip())}",
             f"Caminho feliz: {len([x for x in (a.get('happy_path') or '').splitlines() if x.strip()])} passo(s) · prova de sucesso: {a.get('expected') or '—'}",
             f"Regras: {len([x for x in (a.get('rules') or '').splitlines() if x.strip()])} · negativos: {len([x for x in (a.get('negatives') or '').splitlines() if x.strip()])}",
             f"Repositório: {a.get('repo') or 'não'} · banco: {a.get('database')} · segurança ativa: {a.get('security')} · preenchimento: {a.get('input_mode')} · massa para validação: {a.get('uat')}"]
    return lines


def briefing(a: dict) -> str:
    def lines(k):
        return [x.strip() for x in (a.get(k) or "").splitlines() if x.strip()]
    out = [f"# Briefing do teste — {a['name']}", "", "## O que o app faz", a.get("goal", ""), "", "## Caminho feliz"]
    out += [f"{i}. {s}" for i, s in enumerate(lines("happy_path"), 1)]
    out += ["", f"Resultado esperado: {a.get('expected') or '—'}"]
    if lines("rules"):
        out += ["", "## Regras de negócio"] + [f"- RN-{i:02d}: {r}" for i, r in enumerate(lines("rules"), 1)]
    if lines("negatives"):
        out += ["", "## Casos negativos (o app deve barrar)"] + [f"- {r}" for r in lines("negatives")]
    if a.get("scope_mode") == "partial":
        out += ["", "## Áreas no escopo"] + [f"- {r}" for r in lines("areas")]
    return "\n".join(out)


@capability("onboarding.next", permission="projects.write")
async def onboarding_next(ctx: Ctx, answers: dict | None = None, question_id: str | None = None, answer=None) -> dict:
    """Assistente “Testar um app novo”: recebe a resposta da pergunta atual e devolve a próxima (ou o resumo para confirmar)."""
    a = dict(answers or {})
    if question_id:
        if question_id not in [q["id"] for q in QUESTIONS]:
            raise AppError("bad_question", "Pergunta desconhecida")
        a[question_id] = validate(question_id, answer, a)
    nq = next_question(a)
    return {"answers": a, "question": nq, "done": nq is None, "summary": summary(a) if nq is None else None}


@capability("onboarding.finish", permission="projects.write", mutates=True)
async def onboarding_finish(ctx: Ctx, answers: dict, start: bool = True) -> dict:
    """Cria o projeto com as respostas do assistente e dispara mapeamento, análise do repositório, PDD/SDD e plano."""
    from testpilot.services import admin, baseline, docs_gen, knowledge, mapping, plans, scope, uat
    a = dict(answers or {})
    for q in QUESTIONS:
        if _visible(q, a) and q["id"] not in a and not q.get("optional"):
            raise AppError("incomplete", f"Falta responder: {q['q']}")
    if str(a.get("env_kind", "")).startswith("prod"):
        raise AppError("prod_refused", "Ambiente de produção não é aceito aqui")
    done: list[dict] = []
    p = await admin.projects_create(ctx, key=a["key"], name=a["name"], app_type=a["app_type"], description=a.get("goal"),
                                    base_url=a.get("base_url"), environment="Teste")
    pid = p["id"]
    done.append({"step": "Projeto criado", "detail": f"{a['name']} ({p['key']})", "link": f"#/projetos/{pid}"})
    env = await admin.environments_upsert(ctx, project_id=pid, name="Teste", kind=a["env_kind"], base_url=a.get("base_url"))
    done.append({"step": "Ambiente configurado", "detail": f"{a['env_kind']} · {a.get('base_url') or '—'}"})
    if a.get("security") == "sim":
        await baseline.environments_set_security(ctx, environment_id=env["id"], active=True)
        done.append({"step": "Segurança ativa ligada no ambiente"})
    steps = [x.strip() for x in (a.get("happy_path") or "").splitlines() if x.strip()]
    if a["scope_mode"] == "partial":
        # o caminho feliz é um só: fica na primeira área (a principal); as outras recebem os fluxos delas depois
        for i, line in enumerate([x for x in (a.get("areas") or "").splitlines() if x.strip()]):
            name, _, goal = line.partition(":")
            await scope.scope_save_area(ctx, project_id=pid, name=name.strip()[:80], goal=goal.strip() or name.strip(),
                                        flows=[{"name": "caminho feliz", "steps": steps, "expected": a.get("expected")}] if steps and i == 0 else None)
        done.append({"step": "Escopo por áreas salvo"})
    else:
        await scope.scope_save_area(ctx, project_id=pid, name="Caminho feliz", goal=a.get("expected") or a.get("goal") or "",
                                    flows=[{"name": "principal", "steps": steps, "expected": a.get("expected")}] if steps else None)
    if a.get("private") in ("sim", "nao"):
        await plans.projects_set_browser(ctx, project_id=pid, private=a["private"] == "sim")
        done.append({"step": "Janela anônima/InPrivate: " + ("sempre" if a["private"] == "sim" else "não")})
    await scope.scope_set_mode(ctx, project_id=pid, mode="focused" if a["scope_mode"] == "partial" else "full", notes=a.get("goal"))
    src = await knowledge.sources_add_text(ctx, project_id=pid, title="Briefing do assistente", content=briefing(a), kind="test_plan_text")
    done.append({"step": "Briefing salvo como fonte", "detail": "objetivo, caminho feliz, regras e negativos"})
    if a.get("repo"):
        try:
            await knowledge.git_connect(ctx, project_id=pid, url=a["repo"], branch="main")
            done.append({"step": "Repositório conectado", "detail": a["repo"]})
        except Exception as e:  # noqa: BLE001
            done.append({"step": "Repositório não conectado", "detail": getattr(e, "message", str(e)), "warn": True})
    if a.get("uat") == "sim":
        await uat.uat_configure(ctx, project_id=pid, auto=True, records=3, input_mode="human")
    pending = []
    if a.get("login") == "sim":
        pending.append({"action": "credential", "environment_id": env["id"], "text": "Informe usuário e senha do app (vão direto para o cofre)."})
    if a.get("database") == "sim":
        pending.append({"action": "database", "environment_id": env["id"], "text": "Informe a conexão somente leitura do banco (vai para o cofre)."})
    if a.get("docs") is None or a.get("docs") == "":
        pending.append({"action": "docs", "project_id": pid, "text": "Envie documentos quando tiver; o PDD/SDD é gerado das telas mesmo sem eles."})
    if start:
        if a["app_type"] in ("web", "mixed", "mobile") and a.get("base_url"):
            try:
                await mapping.mapping_start(ctx, project_id=pid, max_pages=30)
                done.append({"step": "Mapeamento das telas iniciado"})
            except Exception as e:  # noqa: BLE001
                done.append({"step": "Mapeamento não iniciado", "detail": getattr(e, "message", str(e)), "warn": True})
        try:
            await docs_gen.docs_generate(ctx, project_id=pid)
            done.append({"step": "PDD e SDD em geração", "detail": "com fluxogramas e arquitetura"})
        except Exception as e:  # noqa: BLE001
            done.append({"step": "PDD/SDD não iniciados", "detail": getattr(e, "message", str(e)), "warn": True})
        try:
            g = await plans.plans_generate(ctx, project_id=pid, name=f"Plano · {a['name']}", source_ids=[src["id"]] if isinstance(src, dict) and src.get("id") else None)
            done.append({"step": "Plano gerado para revisão", "detail": g.get("message"), "link": f"#/planos/{g['plan_id']}"})
        except Exception as e:  # noqa: BLE001
            done.append({"step": "Plano ainda não gerado", "detail": getattr(e, "message", str(e)), "warn": True})
    return {"project_id": pid, "environment_id": env["id"], "done": done, "pending": pending,
            "next": "Revise e aprove o plano; depois o Provixa.IA gera o código Python e você inicia a execução"
                    + (" nos dois modos." if a.get("input_mode") == "both" else ".")}
