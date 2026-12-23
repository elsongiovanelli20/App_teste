"""Assistente de IA para analisar os resultados (caso, execução ou projeto) e relatório consolidado da execução.

O assistente responde só com base nos fatos do Provixa.IA (passos, mensagens, evidências, qualidade, regressões,
mudanças entre versões, comparação dos modos de entrada) e cita de onde tirou. Sem IA configurada, responde com
uma análise determinística dos mesmos fatos.
"""
from __future__ import annotations

import json
from datetime import datetime
from html import escape

from testpilot.ai.providers import complete
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection

ASSISTANT_SYSTEM = (
    "Você é o assistente de QA do Provixa.IA, um QA sênior. Responda em português do Brasil, direto e útil, usando SOMENTE os FATOS "
    "em JSON (resultados, passos, mensagens, erros de JavaScript, chamadas de API, segurança, acessibilidade, desempenho, regressões "
    "entre versões, comparação entre preenchimento direto e usuário real). Quando citar algo, diga a fonte (ex.: caso SIN-03, passo 4; "
    "API POST /api/sinistros 500). Diferencie defeito do produto, problema do teste e ambiente. Se os fatos não bastam, diga o que "
    "falta e como obter. Termine com próximos passos concretos quando fizer sentido. Não invente."
)


async def _case_facts(conn, case_run_id: int) -> dict:
    from testpilot.services.evidence import case_evidence
    d = await case_evidence(conn, case_run_id, with_links=False)
    steps = [{"n": s.get("ord"), "passo": s.get("name"), "status": s.get("status"), "mensagem": s.get("message"),
              "esperado": s.get("expected"), "url": (s.get("details") or {}).get("url"),
              "console": [c.get("text") for c in ((s.get("details") or {}).get("console") or [])][:5],
              "rede": [(n.get("status"), n.get("method"), n.get("url")) for n in ((s.get("details") or {}).get("network") or [])][:6],
              "notas": (s.get("details") or {}).get("notes")} for s in d.get("steps") or []]
    c = d["case"]
    return {"caso": c.get("case_code"), "titulo": c.get("title"), "status": c.get("status"), "erro": c.get("error"),
            "esperado": c.get("expected"), "qualidade": d.get("quality"), "parecer": d.get("verdict"), "passos": steps,
            "seguranca": [x.get("title") for x in (d.get("security") or [])][:10],
            "api": [(a.get("method"), a.get("route"), a.get("status"), a.get("ms_max")) for a in (d.get("api") or [])][:25]}


async def _execution_facts(conn, execution_id: int) -> dict:
    from testpilot.services.triage import classify
    e = await conn.fetchrow("""SELECT e.id, e.code, e.status, e.summary, e.mode, e.input_mode, e.pair_id, e.build_label, e.project_id,
                                      pl.name plano, e.started_at, e.finished_at FROM run.executions e LEFT JOIN plan.plans pl ON pl.id=e.plan_id
                               WHERE e.id=$1""", execution_id)
    if not e:
        raise NotFound("execution_not_found", "Execução não encontrada")
    cases = await conn.fetch(
        """SELECT cr.id, cr.case_code, c.title, cr.status, cr.regression, cr.duration_ms, cr.error->>'message' msg, cr.quality,
                  (SELECT sr.name FROM run.step_runs sr WHERE sr.case_run_id=cr.id AND sr.status='failed' ORDER BY sr.ord LIMIT 1) passo,
                  fs.sample_message sig
           FROM run.case_runs cr LEFT JOIN plan.cases c ON c.id=cr.case_id LEFT JOIN run.failure_signatures fs ON fs.id=cr.failure_signature_id
           WHERE cr.execution_id=$1 ORDER BY cr.case_code""", execution_id)
    q_tot = {"console_errors": 0, "http_errors": 0, "security_high": 0, "a11y_critical": 0}
    for c in cases:
        q = c["quality"] or {}
        q_tot["console_errors"] += q.get("console_errors") or 0
        q_tot["http_errors"] += q.get("http_errors") or 0
        q_tot["security_high"] += (q.get("security") or {}).get("high", 0) + (q.get("security") or {}).get("critical", 0)
        q_tot["a11y_critical"] += ((q.get("a11y") or {}).get("by_impact") or {}).get("critical", 0)
    ch = await conn.fetchrow("""SELECT c.summary, c.narrative, c.diff FROM qa.change_reports c JOIN qa.baselines b ON b.id=c.to_id
                                WHERE b.execution_id=$1 ORDER BY c.created_at DESC LIMIT 1""", execution_id)
    facts = {"execucao": e["code"], "plano": e["plano"], "status": e["status"], "resumo": e["summary"], "modo_entrada": e["input_mode"],
             "build": e["build_label"],
             "casos": [{"caso": c["case_code"], "titulo": c["title"], "status": c["status"], "regressao": c["regression"],
                        "passo_que_falhou": c["passo"], "mensagem": (c["sig"] or c["msg"] or "")[:400] or None,
                        "categoria": classify(c["sig"] or c["msg"] or "") if c["status"] in ("failed", "error") else None,
                        "duracao_s": round((c["duration_ms"] or 0) / 1000, 1)} for c in cases],
             "qualidade_total": q_tot}
    if ch:
        facts["mudancas_desde_referencia"] = {"resumo": ch["summary"], "regressoes": [f for f in (ch["diff"] or []) if f.get("regression")][:25]}
    pair = e["pair_id"] or await conn.fetchval("SELECT id FROM run.executions WHERE pair_id=$1", execution_id)
    if pair:
        other = {r["case_code"]: r["status"] for r in await conn.fetch("SELECT case_code, status FROM run.case_runs WHERE execution_id=$1", pair)}
        facts["comparacao_modos"] = [{"caso": c["case_code"], e["input_mode"]: c["status"], ("human" if e["input_mode"] == "fast" else "fast"):
                                      other.get(c["case_code"])} for c in cases if other.get(c["case_code"]) and other[c["case_code"]] != c["status"]]
    facts["_project_id"] = e["project_id"]
    return facts


async def _project_facts(conn, project_id: int) -> dict:
    p = await conn.fetchrow("SELECT key, name, app_type, scope_mode FROM core.projects WHERE id=$1", project_id)
    last = await conn.fetch("""SELECT code, status, summary, input_mode, finished_at FROM run.executions WHERE project_id=$1
                               ORDER BY queued_at DESC LIMIT 8""", project_id)
    ch = await conn.fetchrow("SELECT summary, narrative FROM qa.change_reports WHERE project_id=$1 ORDER BY created_at DESC LIMIT 1", project_id)
    flaky = await conn.fetch("""SELECT case_code, count(*) FILTER (WHERE status='passed') ok, count(*) FILTER (WHERE status IN ('failed','error')) nok
                                FROM run.case_runs WHERE project_id=$1 AND created_at > now() - interval '30 days'
                                GROUP BY case_code HAVING count(*) FILTER (WHERE status='passed') > 0
                                   AND count(*) FILTER (WHERE status IN ('failed','error')) > 0 ORDER BY 3 DESC LIMIT 10""", project_id)
    rev = await conn.fetchrow("SELECT title, score, metrics FROM qa.code_reviews WHERE project_id=$1 AND status='done' ORDER BY created_at DESC LIMIT 1",
                              project_id)
    return {"projeto": dict(p), "ultimas_execucoes": [dict(r) for r in last],
            "ultima_comparacao": dict(ch) if ch else None, "instaveis_30d": [dict(r) for r in flaky],
            "revisao_codigo": dict(rev) if rev else None,
            "o_que_o_app_fez_30d": await _activity(conn, project_id)}


async def _activity(conn, project_id: int) -> dict:
    jobs = await conn.fetch("""SELECT kind, status, count(*) n, max(coalesce(finished_at, created_at)) ultimo,
                                      max(last_error) FILTER (WHERE status IN ('failed','dead')) erro
                               FROM run.jobs WHERE project_id=$1 AND created_at > now() - interval '30 days' AND kind <> 'case_run'
                               GROUP BY kind, status ORDER BY 4 DESC LIMIT 30""", project_id)
    acts = await conn.fetch("SELECT ts, actor_kind, action, target_kind, target_id FROM audit.events WHERE project_id=$1 ORDER BY ts DESC LIMIT 25", project_id)
    docs = await conn.fetch("SELECT kind, title, status, created_at FROM kb.sources WHERE project_id=$1 ORDER BY created_at DESC LIMIT 15", project_id)
    plans = await conn.fetch("""SELECT pl.name, v.label, v.status, v.generated_by, (SELECT count(*) FROM plan.cases c WHERE c.version_id=v.id) casos
                                FROM plan.plans pl JOIN plan.versions v ON v.id=pl.latest_version_id WHERE pl.project_id=$1 ORDER BY pl.id DESC LIMIT 10""",
                             project_id)
    screens = await conn.fetchval("SELECT count(*) FROM map.screens WHERE project_id=$1 AND NOT out_of_scope", project_id)
    eco = await conn.fetchrow("""SELECT count(*) FILTER (WHERE quality->'replay'->>'mode'='deterministic') sem_ia,
                                        count(*) FILTER (WHERE quality->'replay'->>'mode'='signals') ia_so_nos_sinais,
                                        count(*) FILTER (WHERE quality->'replay'->>'mode' IN ('deep','full')) ia_completa
                                 FROM run.case_runs WHERE project_id=$1 AND created_at > now() - interval '30 days'""", project_id)
    ai = await conn.fetchrow("""SELECT count(*) chamadas, coalesce(sum(tokens_in + tokens_out),0) tokens, count(*) FILTER (WHERE blocked IS NOT NULL) bloqueadas
                                FROM ai.calls WHERE project_id=$1 AND created_at > now() - interval '30 days'""", project_id)
    return {"trabalhos": [dict(r) for r in jobs], "acoes_recentes": [dict(r) for r in acts], "fontes_e_documentos": [dict(r) for r in docs],
            "planos": [dict(r) for r in plans], "telas_mapeadas": screens, "economia_ia_casos": dict(eco), "uso_ia": dict(ai)}


async def _live(conn, project_id: int | None, scope) -> list[dict]:
    """Execuções na fila, em andamento e as terminadas nas últimas 24 h, com progresso e caso atual."""
    rs = await conn.fetch("""SELECT e.code, p.key projeto, e.status, e.input_mode, e.queued_at, e.started_at, e.finished_at, pl.name plano,
                                    count(cr.id) casos, count(cr.id) FILTER (WHERE cr.status NOT IN ('queued','running')) concluidos,
                                    count(cr.id) FILTER (WHERE cr.status IN ('failed','error')) falhas,
                                    max(cr.case_code) FILTER (WHERE cr.status='running') caso_atual
                             FROM run.executions e JOIN core.projects p ON p.id=e.project_id LEFT JOIN plan.plans pl ON pl.id=e.plan_id
                             LEFT JOIN run.case_runs cr ON cr.execution_id=e.id
                             WHERE ($1::bigint IS NULL OR e.project_id=$1) AND ($2::bigint[] IS NULL OR e.project_id = ANY($2))
                               AND (e.status IN ('queued','running') OR e.finished_at > now() - interval '24 hours')
                             GROUP BY e.id, p.key, pl.name ORDER BY e.queued_at DESC LIMIT 15""", project_id, list(scope) if scope is not None else None)
    status = {"queued": "na fila", "running": "executando", "passed": "terminou: passou", "failed": "terminou: com falhas", "partial": "terminou: parcial",
              "aborted": "interrompida", "error": "erro"}
    return [{**dict(r), "situacao": status.get(r["status"], r["status"])} for r in rs]


async def _global_facts(conn, scope) -> dict:
    ps = await conn.fetch("""SELECT p.id, p.key, p.name, p.app_type,
                                    (SELECT json_build_object('codigo', e.code, 'status', e.status, 'resumo', e.summary, 'quando', e.finished_at)
                                       FROM run.executions e WHERE e.project_id=p.id ORDER BY e.queued_at DESC LIMIT 1) ultima
                             FROM core.projects p WHERE p.archived_at IS NULL AND ($1::bigint[] IS NULL OR p.id = ANY($1)) ORDER BY p.name""",
                          list(scope) if scope is not None else None)
    return {"projetos": [dict(r) for r in ps]}


def _fallback_answer(question: str, facts: dict) -> str:
    import re as _re
    from testpilot.services import manual
    ql = (question or "").lower()
    lines = []
    if manual.is_about_app(question) and not _re.search(r"\b(falhou|falha|erro|regress)", ql):
        t = facts.get("como_o_provixa_funciona") or manual.relevant(question)
        return "\n\n".join(f"**{x['topico']}** — {x['texto']}" for x in t[:2]) + \
            "\n\n(Resposta do manual do Provixa.IA, sem IA generativa.)"
    if _re.search(r"status|andamento|rodando|executando|fila|terminou|termin|iniciad|progresso|como est", ql) and facts.get("execucoes_agora") is not None:
        live = facts["execucoes_agora"]
        if not live:
            return "Nenhuma execução na fila, em andamento ou terminada nas últimas 24 horas."
        out = []
        for e in live:
            prog = f"{e['concluidos']}/{e['casos']} casos" + (f", {e['falhas']} com falha" if e["falhas"] else "")
            cur = f", agora em {e['caso_atual']}" if e.get("caso_atual") else ""
            out.append(f"• {e['code']} ({e['projeto']}, {e['plano'] or 'sem plano'}): {e['situacao']} — {prog}{cur}.")
        return "Execuções agora e nas últimas 24 h:\n" + "\n".join(out)
    if "projetos" in facts and "projeto" not in facts:
        ps = facts["projetos"]
        return ("Projetos: " + "; ".join(f"{p['name']} ({p['key']}) — última execução " + (f"{p['ultima']['codigo']} {p['ultima']['status']}" if p.get("ultima") else "nenhuma")
                                         for p in ps) + "." if ps else "Ainda não há projetos. Use “Testar um app novo” para começar.")
    if "casos" in facts:
        bad = [c for c in facts["casos"] if c["status"] in ("failed", "error", "blocked")]
        s = facts.get("resumo") or {}
        lines.append(f"Execução {facts['execucao']}: {s.get('passed', 0)}/{s.get('total', 0)} passaram, {len(bad)} com problema.")
        cats: dict[str, list] = {}
        for c in bad:
            cats.setdefault(c.get("categoria") or "a analisar", []).append(c)
        names = {"product": "possível defeito do produto", "test": "manutenção do teste", "environment": "ambiente",
                 "data": "massa de dados", "unknown": "a analisar"}
        for cat, cs in cats.items():
            lines.append(f"• {names.get(cat, cat)} ({len(cs)}): " + "; ".join(
                f"{c['caso']} no passo “{c['passo_que_falhou'] or '—'}” — {(c['mensagem'] or '')[:140]}" for c in cs[:4]))
        reg = (facts.get("mudancas_desde_referencia") or {}).get("regressoes") or []
        if reg and ("regress" in ql or "mud" in ql or not ql.strip() or True):
            lines.append(f"Regressões em relação à versão de referência: {len(reg)}. " + "; ".join(r["title"] for r in reg[:5]))
        if facts.get("comparacao_modos"):
            lines.append("Diferença entre preenchimento direto e usuário real: " + "; ".join(
                f"{x['caso']} ({', '.join(f'{k}={v}' for k, v in x.items() if k != 'caso')})" for x in facts["comparacao_modos"][:5]))
        qt = facts.get("qualidade_total") or {}
        extra = [f"{v} {k.replace('_', ' ')}" for k, v in qt.items() if v]
        if extra:
            lines.append("Sinais de qualidade: " + ", ".join(extra) + ".")
    elif "passos" in facts:
        lines.append(f"Caso {facts['caso']} ({facts['titulo']}): {facts['status']}.")
        for s in facts["passos"]:
            if s["status"] == "failed":
                lines.append(f"Falhou no passo {s['n']} “{s['passo']}”: {s['mensagem']}")
                if s.get("console"):
                    lines.append("Erros de JavaScript nesse passo: " + "; ".join(str(x) for x in s["console"][:3]) +
                                 " → provável defeito do app, não do teste.")
                if any((r[0] or 0) >= 500 for r in s.get("rede") or []):
                    lines.append("A API respondeu erro 5xx nesse passo → verifique o backend.")
        if facts.get("esperado"):
            lines.append(f"Resultado esperado do caso: {facts['esperado']}")
    else:
        ue = facts.get("ultimas_execucoes") or []
        lines.append(f"Projeto {facts['projeto']['name']}: últimas execuções " + ", ".join(f"{e['code']} {e['status']}" for e in ue[:5]) + ".")
        if facts.get("instaveis_30d"):
            lines.append("Casos instáveis (passam e falham): " + ", ".join(f["case_code"] for f in facts["instaveis_30d"][:6]))
        if facts.get("ultima_comparacao"):
            lines.append("Última comparação de versões: " + json.dumps(facts["ultima_comparacao"]["summary"], ensure_ascii=False))
    lines.append("(Resposta sem IA generativa: configure um provedor em Configurações > IA para análises em linguagem natural.)")
    return "\n".join(lines)


@capability("assistant.ask", permission="executions.read")
async def assistant_ask(ctx: Ctx, question: str, project_id: int | None = None, execution_id: int | None = None,
                        case_run_id: int | None = None, history: list[dict] | None = None) -> dict:
    """Pergunte sobre um caso, uma execução ou o projeto: por que falhou, o que mudou, é defeito ou teste, o que fazer."""
    question = (question or "").strip()[:2000]
    if not question:
        raise AppError("empty_question", "Escreva a pergunta")
    async with connection() as conn:
        if case_run_id:
            pid = await conn.fetchval("SELECT project_id FROM run.case_runs WHERE id=$1", case_run_id)
            if not pid:
                raise NotFound("case_not_found", "Caso não encontrado")
            ctx.require_project(pid)
            facts, scope = await _case_facts(conn, case_run_id), "caso"
            ex = await conn.fetchval("SELECT execution_id FROM run.case_runs WHERE id=$1", case_run_id)
            ef = await _execution_facts(conn, ex)
            facts["contexto_execucao"] = {k: ef[k] for k in ("execucao", "resumo", "modo_entrada") if k in ef}
            facts["contexto_execucao"]["mudancas"] = (ef.get("mudancas_desde_referencia") or {}).get("resumo")
        elif execution_id:
            facts = await _execution_facts(conn, execution_id)
            pid = facts.pop("_project_id")
            ctx.require_project(pid)
            scope = "execução"
        elif project_id:
            ctx.require_project(project_id)
            pid, facts, scope = project_id, await _project_facts(conn, project_id), "projeto"
        else:
            pid, facts, scope = None, await _global_facts(conn, ctx.principal.project_scope), "geral"
    from testpilot.services import manual
    facts["como_o_provixa_funciona"] = manual.relevant(question)
    async with connection() as conn:
        facts["execucoes_agora"] = await _live(conn, pid, ctx.principal.project_scope)
    hist = [{"role": h.get("role"), "text": str(h.get("text"))[:1500]} for h in (history or [])[-6:] if h.get("role") in ("user", "assistant")]
    import re as _re
    status_q = bool(_re.search(r"\b(status|andamento|rodando|executando|na fila|terminou|terminad|iniciad|progresso)\b", question.lower()))
    if status_q and scope in ("geral", "projeto"):
        res = None              # status vem exato do banco: sem IA, sem token
    else:
        if manual.is_about_app(question) and scope == "geral":
            facts = {"como_o_provixa_funciona": facts["como_o_provixa_funciona"]}     # pergunta sobre o app: só o manual (poucos tokens)
        from testpilot.ai.compact import pack
        prompt, saved = pack({"escopo": scope, "fatos": facts, "conversa_anterior": hist, "pergunta": question})
        res = await complete("assistant", ASSISTANT_SYSTEM, prompt[:60000], project_id=pid, ground_facts=prompt, saved_tokens=saved)
    if res and res.text.strip():
        answer, provider = res.text.strip(), res.provider
    else:
        answer, provider = _fallback_answer(question, facts), "heuristic"
    sugg = {"caso": ["Por que este caso falhou?", "É defeito do app ou do teste?", "Como reproduzir manualmente?"],
            "execução": ["Resuma os defeitos do produto", "O que mudou desde a versão de referência?", "O que só falha com usuário real?"],
            "projeto": ["Quais casos estão instáveis?", "Qual o status das execuções?", "O que o Provixa.IA fez neste projeto?"],
            "geral": ["Qual o status das execuções?", "Como funciona a economia de IA?", "Como testar um app novo?"]}[scope]
    g = getattr(res, "grounding", None) if res else None
    return {"answer": answer, "provider": provider, "scope": scope, "suggestions": sugg,
            "grounding": g, "grounded": not (g and g.get("unknown"))}


# ---------------- relatório consolidado ----------------
async def consolidated(execution_id: int) -> dict:
    async with connection() as conn:
        facts = await _execution_facts(conn, execution_id)
        pid = facts["_project_id"]
        proj = await conn.fetchrow("SELECT key, name FROM core.projects WHERE id=$1", pid)
        sec, api_slow, api_err, a11y, layout = [], [], [], {}, {}
        evs = await conn.fetch("""SELECT ev.kind, ev.path, cr.case_code FROM run.evidences ev JOIN run.case_runs cr ON cr.id=ev.case_run_id
                                  WHERE cr.execution_id=$1 AND ev.kind IN ('security','api','a11y','ux')""", execution_id)
        rev = await conn.fetchrow("SELECT title, score, metrics, advice, findings FROM qa.code_reviews WHERE project_id=$1 AND status='done' "
                                  "ORDER BY created_at DESC LIMIT 1", pid)
        from testpilot.services.effectiveness import assess
        eff = await assess(conn, execution_id)
        ch = await conn.fetchrow("""SELECT c.summary, c.narrative, c.diff, a.label from_label, b.label to_label FROM qa.change_reports c
                                    JOIN qa.baselines a ON a.id=c.from_id JOIN qa.baselines b ON b.id=c.to_id
                                    WHERE b.execution_id=$1 ORDER BY c.created_at DESC LIMIT 1""", execution_id)
    from testpilot.services.baseline import _read
    seen = set()
    for ev in evs:
        d = _read(ev["path"])
        if not d:
            continue
        if ev["kind"] == "security":
            for f in d:
                k = (f["code"], f.get("where"))
                if k not in seen:
                    seen.add(k)
                    sec.append(f)
        elif ev["kind"] == "api":
            for a in d:
                if (a.get("ms_max") or 0) >= 1500:
                    api_slow.append({**a, "case": ev["case_code"]})
                if any(s.startswith("5") or s == "falha" for s in (a.get("status") or {})):
                    api_err.append({**a, "case": ev["case_code"]})
        elif ev["kind"] == "ux":
            for screen, u in (d or {}).items():
                for f in u.get("findings") or []:
                    if f["code"] in LAYOUT_CODES:
                        layout.setdefault((f["code"], screen), {**f, "screen": screen, "case": ev["case_code"]})
        elif ev["kind"] == "a11y":
            for page, vs in (d.get("pages") or {}).items():
                for v in vs:
                    a11y.setdefault(v["id"], {"help": v.get("help"), "impact": v.get("impact"), "pages": set()})["pages"].add(page)
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    sec.sort(key=lambda f: order.get(f["severity"], 9))
    recs = _recommendations(facts, sec, api_slow, api_err, a11y, rev, ch)
    lay = sorted(layout.values(), key=lambda f: {"critical": 0, "high": 1, "medium": 2}.get(f["severity"], 3))
    if lay:
        recs.insert(1, f"Layout: {len(lay)} quebra(s) visual(is) em {len({x['screen'] for x in lay})} tela(s) — "
                       + "; ".join(dict.fromkeys(x["title"] for x in lay[:4])) + ".")
    return {"project": dict(proj), "facts": facts, "security": sec[:60], "api_slow": api_slow[:30], "api_errors": api_err[:30],
            "a11y": [{"id": k, **{**v, "pages": sorted(v["pages"])}} for k, v in a11y.items()][:40],
            "code_review": dict(rev) if rev else None, "changes": dict(ch) if ch else None, "recommendations": recs,
            "effectiveness": eff, "layout": lay[:60], "fixes": _fixes(facts, sec, api_err, api_slow, a11y, lay)}


LAYOUT_CODES = {"blank_screen", "no_css", "text_clipped", "text_truncated", "text_overlap", "grid_overlap", "overflow_container",
                "offscreen_cut", "control_covered", "broken_image", "template_leak", "collapsed"}
LAYOUT_FIX = {
    "blank_screen": "Ver o console da tela (erro de JavaScript na renderização) e a rota; a tela não pode abrir vazia.",
    "no_css": "Conferir o caminho/carregamento do CSS (404, CSP bloqueando, base href).",
    "text_clipped": "Permitir quebra de linha (white-space: normal), aumentar a largura ou usar text-overflow: ellipsis com title.",
    "text_truncated": "Mostrar o texto completo em title/tooltip quando cortar com reticências.",
    "text_overlap": "Remover posição absoluta/altura fixa do bloco; use grid/flex com gap e deixe a altura crescer com o conteúdo.",
    "grid_overlap": "Evitar largura fixa maior que a coluna (use minmax(0,1fr), min-width:0 e quebra de palavra nos itens).",
    "overflow_container": "Aplicar overflow-wrap:anywhere/min-width:0 na célula ou ajustar a largura da coluna.",
    "offscreen_cut": "Revisar largura fixa/margem negativa; testar no tamanho de celular (390 px).",
    "control_covered": "Ajustar z-index/posição do elemento fixo (cabeçalho, rodapé, banner) que cobre o campo.",
    "broken_image": "Corrigir o caminho da imagem ou tratar a falha com imagem padrão e alt descritivo.",
    "template_leak": "Tratar valor ausente antes de exibir (formatar, mostrar “—”) e conferir o binding do template.",
    "collapsed": "Remover altura 0/overflow hidden do contêiner ou calcular a altura depois de carregar o conteúdo.",
}


FIX_BY_CODE = {
    "csp_missing": "Enviar o cabeçalho Content-Security-Policy (comece com default-src 'self') no servidor web/proxy.",
    "csp_unsafe_inline": "Remover 'unsafe-inline' da CSP: mover scripts inline para arquivos ou usar nonce.",
    "hsts_missing": "Enviar Strict-Transport-Security: max-age=31536000; includeSubDomains.",
    "clickjacking": "Enviar X-Frame-Options: DENY ou CSP frame-ancestors 'none'.",
    "nosniff_missing": "Enviar X-Content-Type-Options: nosniff.",
    "referrer_policy": "Enviar Referrer-Policy: strict-origin-when-cross-origin.",
    "version_disclosure": "Ocultar versão do servidor (Server/X-Powered-By) na configuração do servidor.",
    "cookie_httponly": "Marcar o cookie de sessão com HttpOnly.", "cookie_secure": "Marcar o cookie de sessão com Secure.",
    "cookie_samesite": "Definir SameSite=Lax (ou Strict) no cookie de sessão.",
    "token_in_storage": "Guardar o token em cookie HttpOnly em vez de localStorage/sessionStorage.",
    "sensitive_in_url": "Tirar dados sensíveis (token, CPF, senha) da URL: enviar no corpo/cabeçalho.",
    "secret_in_console": "Remover logs de token/senha no console do navegador.",
    "mixed_content": "Carregar todos os recursos por HTTPS.", "no_https": "Servir o app somente por HTTPS.",
    "form_over_http": "Enviar formulários apenas para URLs HTTPS.",
    "xss_executed": "Escapar a saída (textContent em vez de innerHTML) e validar a entrada no servidor; aplicar CSP.",
    "auth_missing": "Exigir sessão válida no servidor para a rota/API; não confiar só no menu escondido.",
    "upload_unrestricted": "Validar tipo e conteúdo do arquivo no servidor (lista de extensões permitidas e verificação do conteúdo).",
}


def _fixes(facts, sec, api_err, api_slow, a11y, layout=()) -> list[dict]:
    """Sugestões de correção concretas, com onde e a evidência que motivou cada uma."""
    out = []
    for c in facts["casos"]:
        if c["status"] in ("failed", "error") and c.get("categoria") == "product":
            out.append({"area": "Produto", "severity": "high", "what": f"{c['caso']}: falha no passo “{c['passo_que_falhou'] or '—'}”",
                        "fix": "Corrigir o comportamento descrito na mensagem e reexecutar o caso; anexar o vídeo do caso ao defeito.",
                        "evidence": (c.get("mensagem") or "")[:200]})
        elif c["status"] in ("failed", "error") and c.get("categoria") in ("automation", "locator"):
            out.append({"area": "Automação", "severity": "medium", "what": f"{c['caso']}: falha da automação, não do produto",
                        "fix": "Revisar o localizador/espera do passo (prefira rótulo/papel acessível e espera por estado).",
                        "evidence": (c.get("mensagem") or "")[:200]})
    seen = set()
    for f in sec:
        if f["code"] in seen:
            continue
        seen.add(f["code"])
        out.append({"area": "Segurança", "severity": f["severity"], "what": f["title"], "fix": FIX_BY_CODE.get(f["code"], f.get("detail") or ""),
                    "evidence": f.get("where") or ""})
    for a in api_err[:10]:
        out.append({"area": "Backend", "severity": "high", "what": f"{a['method']} {a['route']} respondeu com erro",
                    "fix": "Ver o log do servidor no horário do caso; tratar a exceção e devolver 4xx com mensagem quando for erro de entrada.",
                    "evidence": a["case"]})
    for a in api_slow[:10]:
        out.append({"area": "Desempenho", "severity": "medium", "what": f"{a['method']} {a['route']} levou {a.get('ms_max')} ms",
                    "fix": "Verificar consultas sem índice, N+1 e chamadas externas síncronas; paginar respostas grandes.", "evidence": a["case"]})
    for k, v in list(a11y.items())[:10]:
        if v.get("impact") in ("critical", "serious"):
            out.append({"area": "Acessibilidade", "severity": "medium", "what": v.get("help") or k,
                        "fix": f"Corrigir a regra WCAG “{k}” (detalhes e trecho do HTML na aba Acessibilidade da evidência).",
                        "evidence": ", ".join(sorted(v["pages"])[:3])})
    for f in list(layout)[:20]:
        out.append({"area": "Layout", "severity": f["severity"], "what": f"{f['title']} — {f['screen'].split(' · ')[-1]}"
                    + (f" ({', '.join(f.get('examples', [])[:2])})" if f.get("examples") else ""),
                    "fix": LAYOUT_FIX.get(f["code"], ""), "evidence": f.get("case") or ""})
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    return sorted(out, key=lambda x: order.get(x["severity"], 9))[:80]


def _recommendations(facts, sec, api_slow, api_err, a11y, rev, ch) -> list[str]:
    out = []
    bad = [c for c in facts["casos"] if c["status"] in ("failed", "error")]
    prod = [c for c in bad if c.get("categoria") == "product"]
    if prod:
        out.append(f"Abrir defeito para {len(prod)} falha(s) com sinal de produto: " + ", ".join(c["caso"] for c in prod[:6]) + ".")
    blocked = [c for c in facts["casos"] if c["status"] == "blocked"]
    if blocked:
        out.append(f"{len(blocked)} caso(s) bloqueado(s): o fluxo ponta a ponta não foi verificado; não considerar como aprovado.")
    if ch and (ch["summary"] or {}).get("regressions"):
        out.append(f"Tratar {(ch['summary'] or {})['regressions']} regressão(ões) em relação a {ch['from_label']} antes de liberar a versão.")
    if facts.get("comparacao_modos"):
        out.append("Há diferença entre preenchimento direto e digitação de usuário real: revisar máscaras, eventos de teclado e validações no blur.")
    if api_err:
        out.append(f"Backend: {len(api_err)} endpoint(s) com erro 5xx ou falha de rede durante os testes.")
    if api_slow:
        out.append(f"Desempenho: {len(api_slow)} endpoint(s) acima de 1,5 s.")
    hi = [s for s in sec if s["severity"] in ("critical", "high")]
    if hi:
        out.append("Segurança: " + "; ".join(dict.fromkeys(s["title"] for s in hi[:5])) + ".")
    crit = [k for k, v in a11y.items() if v.get("impact") == "critical"]
    if crit:
        out.append(f"Acessibilidade: {len(crit)} regra(s) WCAG crítica(s) violada(s).")
    if rev and (rev["score"] or 100) < 70:
        out.append(f"Automação: nota {rev['score']}/100 na revisão de código; priorize esperas fixas e duplicação.")
    if not out:
        out.append("Nenhum problema relevante encontrado nesta execução.")
    return out


def _eff_html(e: dict | None) -> str:
    if not e:
        return ""
    color = {"efetivo": "#0a7a4f", "parcialmente efetivo": "#9a6700", "não efetivo": "#b42318"}[e["verdict"]]
    rcolor = {"liberar": "#0a7a4f", "liberar com ressalvas": "#9a6700"}.get(e["release"]["decision"], "#b42318")
    dims = "".join(f"<tr><td>{escape(x['label'])}</td><td class=m>{x['weight']}%</td><td><div class=bar><i style='width:{x['score'] or 0}%'></i></div></td>"
                   f"<td class=m>{'—' if x['score'] is None else x['score']}</td><td>{escape(x['value'])}"
                   + (f"<div class=d>{escape(', '.join(map(str, x['gaps'][:8])))}</div>" if x.get("gaps") else "") + "</td></tr>"
                   for x in e["dimensions"])
    acts = "".join(f"<li>{escape(a)}</li>" for a in e["actions"])
    gaps = "".join(f"<li>{escape(g)}</li>" for g in e["critical_gaps"])
    return f"""<h2>O teste foi efetivo?</h2>
<div class=k style="grid-template-columns:1fr 1fr 1fr"><div>Nota de efetividade<b>{e['score']}/100</b></div>
<div>Veredito do teste<b style="color:{color}">{escape(e['verdict'])}</b></div>
<div>Decisão de liberação<b style="color:{rcolor}">{escape(e['release']['decision'])}</b><span class=d>{escape(e['release']['why'])}</span></div></div>
{f"<p><b>Impede “efetivo”:</b></p><ul>{gaps}</ul>" if gaps else ""}
<table><tr><th>Dimensão</th><th>Peso</th><th style="width:160px"></th><th>Nota</th><th>Situação e lacunas</th></tr>{dims}</table>
{f"<h3>Para tornar o teste mais efetivo</h3><ol>{acts}</ol>" if acts else ""}"""


def _fixes_html(fx: list[dict]) -> str:
    if not fx:
        return ""
    sev = {"critical": "crítica", "high": "alta", "medium": "média", "low": "baixa", "info": "info"}
    rows_ = "".join(f"<tr><td>{sev.get(x['severity'], x['severity'])}</td><td>{escape(x['area'])}</td><td>{escape(x['what'])}</td>"
                    f"<td>{escape(x['fix'])}</td><td class=m>{escape(str(x['evidence']))}</td></tr>" for x in fx)
    return f"<h2>Sugestões de correção</h2><table><tr><th>Prioridade</th><th>Área</th><th>Problema</th><th>Correção sugerida</th><th>Evidência</th></tr>{rows_}</table>"


def render_consolidated(d: dict, by: str) -> str:
    f = d["facts"]
    s = f.get("resumo") or {}
    st = {"passed": "passou", "failed": "falhou", "error": "erro", "blocked": "bloqueado", "skipped": "pulado"}
    sev = {"critical": "crítica", "high": "alta", "medium": "média", "low": "baixa", "info": "info"}
    rows_ = "".join(f"<tr><td class=m>{escape(c['caso'])}</td><td>{escape(c['titulo'] or '')}</td><td class='s {c['status']}'>"
                    f"{'regressão' if c['regressao'] else st.get(c['status'], c['status'])}</td><td>{escape(c['passo_que_falhou'] or '')}</td>"
                    f"<td>{escape((c['mensagem'] or '')[:220])}</td></tr>" for c in f["casos"])
    ch = d.get("changes")
    regs = "".join(f"<li><b>[{escape(x['layer'])}]</b> {escape(x['title'])} <span class=d>{escape(x.get('detail') or '')[:200]}</span></li>"
                   for x in ((ch or {}).get("diff") or []) if x.get("regression"))[:20000]
    secs = "".join(f"<tr><td>{sev.get(x['severity'], x['severity'])}</td><td>{escape(x['title'])}</td><td>{escape(x.get('detail', ''))}</td>"
                   f"<td class=m>{escape(x.get('where', ''))}</td></tr>" for x in d["security"])
    apis = "".join(f"<tr><td class=m>{escape(a['method'])} {escape(a['route'])}</td><td>{escape(json.dumps(a.get('status')))}</td>"
                   f"<td>{a.get('ms_max') or '—'}</td><td>{escape(a['case'])}</td></tr>" for a in (d["api_errors"] + d["api_slow"])[:40])
    a11 = "".join(f"<tr><td>{escape(a.get('impact') or '')}</td><td>{escape(a.get('help') or a['id'])}</td><td>{len(a['pages'])}</td></tr>" for a in d["a11y"])
    recs = "".join(f"<li>{escape(r)}</li>" for r in d["recommendations"])
    rv = d.get("code_review")
    modes = "".join(f"<li>{escape(x['caso'])}: " + ", ".join(f"{escape(k)}={escape(str(v))}" for k, v in x.items() if k != "caso") + "</li>"
                    for x in f.get("comparacao_modos") or [])
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Relatório consolidado · {escape(f['execucao'])}</title>
<style>body{{font:14px/1.5 Segoe UI,system-ui,sans-serif;color:#0b1324;margin:32px auto;max-width:1100px;padding:0 20px}}
h1{{font-size:24px;margin:0}}h2{{font-size:17px;margin:28px 0 8px;border-bottom:2px solid #e3e8f0;padding-bottom:4px}}
.k{{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:16px 0}}.k div{{border:1px solid #e3e8f0;border-radius:10px;padding:10px 12px}}
.k b{{display:block;font-size:22px}}table{{border-collapse:collapse;width:100%;font-size:13px}}td,th{{border-bottom:1px solid #e3e8f0;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#f5f7fb}}.m{{font-family:Consolas,monospace;font-size:12px}}.s.passed{{color:#0a7a4f}}.s.failed,.s.error{{color:#b42318}}.s.blocked{{color:#9a6700}}
.d{{color:#4b5768}}.bar{{background:#eef1f6;border-radius:4px;height:8px}}.bar i{{display:block;height:8px;border-radius:4px;background:#2f5bd3}}.sub{{color:#4b5768}}pre{{white-space:pre-wrap;background:#f8fafc;border:1px solid #e3e8f0;border-radius:8px;padding:12px}}
@media print{{body{{margin:0}}h2{{break-after:avoid}}tr{{break-inside:avoid}}}}</style></head><body>
<div class=sub>Provixa.IA · relatório consolidado</div><h1>{escape(d['project']['name'])} · execução {escape(f['execucao'])}</h1>
<div class=sub>Plano {escape(f.get('plano') or '—')} · build {escape(f.get('build') or '—')} · entrada {'usuário real' if f.get('modo_entrada') == 'human' else 'preenchimento direto'}
 · gerado por {escape(by)} em {datetime.now():%d/%m/%Y %H:%M}</div>
<div class=k><div>Casos<b>{s.get('total', 0)}</b></div><div>Passaram<b>{s.get('passed', 0)}</b></div><div>Falharam<b>{s.get('failed', 0)}</b></div>
<div>Regressões<b>{s.get('regression', 0)}</b></div><div>Bloqueados<b>{s.get('blocked', 0)}</b></div></div>
{_eff_html(d.get("effectiveness"))}
<h2>Recomendações</h2><ol>{recs}</ol>
{_fixes_html(d.get("fixes") or [])}
{f"<h2>O que mudou desde {escape(ch['from_label'])}</h2><pre>{escape(ch.get('narrative') or '')}</pre><ul>{regs}</ul>" if ch else ""}
{f"<h2>Preenchimento direto × usuário real</h2><ul>{modes}</ul>" if modes else ""}
<h2>Resultado por caso</h2><table><tr><th>Caso</th><th>Título</th><th>Resultado</th><th>Passo</th><th>Mensagem</th></tr>{rows_}</table>
<h2>Backend e API</h2>{f"<table><tr><th>Endpoint</th><th>Status</th><th>Maior tempo (ms)</th><th>Caso</th></tr>{apis}</table>" if apis else "<p class=sub>Nenhum endpoint com erro ou lento.</p>"}
<h2>Segurança (observação passiva)</h2>{f"<table><tr><th>Severidade</th><th>Achado</th><th>Detalhe</th><th>Onde</th></tr>{secs}</table>" if secs else "<p class=sub>Nenhum achado.</p>"}
<h2>Acessibilidade (WCAG 2.2 AA, axe-core)</h2>{f"<table><tr><th>Impacto</th><th>Regra</th><th>Páginas</th></tr>{a11}</table>" if a11 else "<p class=sub>Sem violações registradas.</p>"}
{f"<h2>Qualidade da automação</h2><p>Nota <b>{rv['score']}/100</b> · {escape(rv['title'])}</p><pre>{escape((rv.get('advice') or '')[:6000])}</pre>" if rv else ""}
</body></html>"""


@capability("reports.consolidated", permission="executions.read")
async def reports_consolidated(ctx: Ctx, execution_id: int) -> dict:
    """Relatório consolidado da execução: resultados, regressões e mudanças, backend/API, segurança, acessibilidade,
    comparação dos modos de entrada, qualidade da automação e recomendações."""
    async with connection() as conn:
        pid = await conn.fetchval("SELECT project_id FROM run.executions WHERE id=$1", execution_id)
    if not pid:
        raise NotFound("execution_not_found", "Execução não encontrada")
    ctx.require_project(pid)
    d = await consolidated(execution_id)
    d["facts"].pop("_project_id", None)
    return d
