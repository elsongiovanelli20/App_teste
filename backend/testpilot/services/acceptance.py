"""Parecer da IA (aceitável ou não), contestação do usuário com reanálise/ajuste/reexecução, e gate de qualidade."""
from __future__ import annotations

import json

from testpilot.ai import heuristic
from testpilot.ai.providers import complete, extract_json
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.security.auth import SYSTEM

VERDICT_SYSTEM = ('Você julga se o resultado de um caso de teste é ACEITÁVEL para o negócio. Responda JSON '
                  '{"decision":"acceptable|not_acceptable|uncertain","confidence":0..1,"rationale":"..."}.')


async def ai_verdict(case_run_id: int) -> dict:
    async with connection() as conn:
        cr = await conn.fetchrow("SELECT * FROM run.case_runs WHERE id=$1", case_run_id)
        case = row(await conn.fetchrow("SELECT code, title, expected, exec_mode FROM plan.cases WHERE id=$1", cr["case_id"])) or {}
        steps = rows(await conn.fetch("SELECT ord, name, status, message, locator_used FROM run.step_runs WHERE case_run_id=$1 ORDER BY ord", case_run_id))
        rules = [r["text"] for r in await conn.fetch("SELECT text FROM plan.acceptance_rules WHERE project_id=$1 AND active", cr["project_id"])]
    result = {"status": cr["status"], "error": cr["error"], "autocorrected": cr["autocorrected"], "steps": steps,
              "quality": cr["quality"] or {}}
    v = None
    from testpilot.services import replay
    async with connection() as conn:
        pol = await replay.policy(conn)
        rp = await replay.check(conn, case_run_id)
        await conn.execute("UPDATE run.case_runs SET quality = coalesce(quality, '{}'::jsonb) || jsonb_build_object('replay', $2::jsonb) WHERE id=$1",
                           case_run_id, {k: rp[k] for k in ("score", "level", "signals", "reference") if k in rp})
    result["silent_error_check"] = rp
    base = heuristic.judge(case, result, rules)
    use_ai, mode = True, "deep" if cr["status"] != "passed" else "full"
    if pol["enabled"] and cr["status"] == "passed":
        if rp["level"] != "suspect" and pol["on_pass"] != "always" and base["decision"] == "acceptable":
            use_ai, mode = False, "deterministic"
        elif rp["level"] == "suspect" and pol["on_pass"] == "never":
            use_ai, mode = False, "deterministic"
        elif rp["level"] == "suspect":
            mode = "signals"
    ai = None
    if use_ai:
        payload = {"case": case, "result": result, "rules": rules} if mode != "signals" else {
            "case": {k: case.get(k) for k in ("code", "title", "expected")}, "status": "passed",
            "pergunta": "O script passou, mas a verificação encontrou sinais de erro silencioso. O resultado é confiável?",
            "sinais": rp["signals"], "passos": [{"ord": s["ord"], "name": s["name"]} for s in steps]}
        from testpilot.ai.compact import pack
        ptxt, saved = pack(payload)
        ai = await complete("verdict", VERDICT_SYSTEM, ptxt, project_id=cr["project_id"], saved_tokens=saved)
    if ai:
        try:
            v = extract_json(ai.text)
            assert v["decision"] in ("acceptable", "not_acceptable", "uncertain")
        except Exception:  # noqa: BLE001
            v = None
    if v:
        v = cross_check(v, base, result)
    if not v and mode == "deterministic":
        n = len(rp["signals"])
        ref = (rp.get("reference") or {}).get("execution")
        v = {"decision": "acceptable" if rp["level"] != "suspect" else "uncertain", "confidence": 0.9 if rp["level"] == "clean" else 0.75,
             "rationale": f"[sem IA] Script determinístico passou e a verificação de erro silencioso "
                          + (f"contra a referência {ref} " if ref else "") + ("não achou nada." if not n else
                             f"achou {n} sinal(is) leve(s): " + "; ".join(x["message"] for x in rp["signals"][:3]) + ".")}
    elif not v and mode == "signals":
        v = {"decision": "uncertain", "confidence": 0.5, "rationale": "Script passou, mas há sinais de erro silencioso e a IA não está disponível: "
             + "; ".join(x["message"] for x in rp["signals"][:4]) + ". Confira o vídeo e as telas dos passos indicados."}
    v = v or base
    v["analysis_mode"] = mode
    evidence = [{"step": s["ord"], "status": s["status"]} for s in steps if s["status"] == "failed"][:5]
    async with connection() as conn:
        await conn.execute("UPDATE run.case_runs SET quality = jsonb_set(coalesce(quality, '{}'::jsonb), '{replay,mode}', to_jsonb($2::text), true) WHERE id=$1",
                           case_run_id, mode)
        vid = await conn.fetchval(
            """INSERT INTO run.verdicts (execution_id, case_run_id, case_code, author, decision, confidence, rationale, evidence_refs)
               VALUES ($1,$2,$3,'ai',$4,$5,$6,$7) RETURNING id""", cr["execution_id"], case_run_id, cr["case_code"],
            v["decision"], v.get("confidence"), v["rationale"], evidence)
    return {"verdict_id": vid, **v}


def cross_check(ai: dict, base: dict, result: dict) -> dict:
    """Anti-alucinação do parecer: a IA não aprova caso que falhou nem contradiz fatos objetivos (erro de JS, API 5xx,
    achado de segurança alto). Contradição vira "incerto" para revisão humana, com o motivo registrado."""
    contra = None
    if ai["decision"] == "acceptable" and result.get("status") not in ("passed",):
        contra = f"a IA aprovou, mas o caso terminou como {result.get('status')}"
    elif ai["decision"] == "acceptable" and base["decision"] != "acceptable":
        contra = "a IA aprovou, mas a verificação objetiva encontrou sinais de problema"
    elif ai["decision"] == "not_acceptable" and result.get("status") == "passed" and base["decision"] == "acceptable" \
            and not str(ai.get("rationale") or "").strip():
        contra = "a IA reprovou sem justificar um caso que passou em todas as verificações"
    if not contra:
        conf = ai.get("confidence")
        if isinstance(conf, (int, float)) and base["decision"] == ai["decision"]:
            ai["confidence"] = round(min(0.99, max(conf, base.get("confidence") or 0)), 2)
        return ai
    return {"decision": "uncertain", "confidence": 0.5,
            "rationale": f"Revisão humana necessária: {contra}. Parecer da IA: {ai.get('rationale') or '—'} | Verificação objetiva: {base['rationale']}",
            "contradiction": contra}


@capability("verdicts.list", permission="executions.read")
async def verdicts_list(ctx: Ctx, execution_id: int) -> dict:
    """Pareceres por caso (mais recente), com histórico completo da contestação e ajustes."""
    async with connection() as conn:
        allv = rows(await conn.fetch(
            """SELECT v.id, v.case_run_id, v.case_code, v.author, u.display_name user_name, v.decision, v.confidence, v.rationale,
                      v.evidence_refs, v.supersedes_id, v.created_at
               FROM run.verdicts v LEFT JOIN sec.users u ON u.id=v.user_id WHERE v.execution_id=$1 ORDER BY v.created_at, v.id""",
            execution_id))
        adj = rows(await conn.fetch(
            """SELECT a.*, e.code rerun_code, e.status rerun_status FROM run.adjustments a JOIN run.verdicts v ON v.id=a.verdict_id
               LEFT JOIN run.executions e ON e.id=a.rerun_execution_id WHERE v.execution_id=$1 ORDER BY a.id""", execution_id))
        proj = await conn.fetchval("SELECT project_id FROM run.executions WHERE id=$1", execution_id)
        accuracy = await conn.fetchrow(
            """SELECT count(*) total, count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM run.verdicts u WHERE u.case_run_id=v.case_run_id
                       AND u.author='user' AND u.decision<>v.decision)) agreed
               FROM run.verdicts v JOIN run.executions e ON e.id=v.execution_id
               WHERE v.author='ai' AND v.supersedes_id IS NULL AND e.project_id=$1 AND v.created_at > now() - interval '30 days'""", proj)
        rules_list = rows(await conn.fetch("SELECT id, text, origin, confirmations, created_at FROM plan.acceptance_rules WHERE project_id=$1 AND active "
                                           "ORDER BY created_at DESC", proj))
    by_case: dict[str, dict] = {}
    for v in allv:
        c = by_case.setdefault(v["case_code"], {"case_code": v["case_code"], "case_run_id": v["case_run_id"], "history": []})
        c["history"].append(v)
    for c in by_case.values():
        ai_first = next((h for h in c["history"] if h["author"] == "ai"), None)
        user = [h for h in c["history"] if h["author"] == "user"]
        c["ai_decision"] = ai_first["decision"] if ai_first else None
        c["current"] = c["history"][-1]["decision"]
        c["contested"] = bool(user and ai_first and user[0]["decision"] != ai_first["decision"])
        c["user_decision"] = user[-1]["decision"] if user else None
        c["adjustments"] = [a for a in adj if any(a["verdict_id"] == h["id"] for h in c["history"])]
    items = sorted(by_case.values(), key=lambda c: (not c["contested"], c["current"] != "uncertain", c["case_code"]))
    total = accuracy["total"] or 0
    return {"items": items, "counts": {
        "acceptable": sum(1 for c in items if c["current"] == "acceptable"),
        "not_acceptable": sum(1 for c in items if c["current"] == "not_acceptable"),
        "uncertain": sum(1 for c in items if c["current"] == "uncertain"),
        "contested": sum(1 for c in items if c["contested"])},
        "ai_accuracy_30d": round(accuracy["agreed"] / total, 3) if total else None, "rules": rules_list}


@capability("verdicts.contest", permission="verdicts.write", mutates=True)
async def verdicts_contest(ctx: Ctx, case_run_id: int, decision: str, reason: str, rerun: bool = True) -> dict:
    """Usuário registra aceitável/não aceitável com o motivo. A IA reanalisa, ajusta plano/script/agente e reexecuta."""
    from testpilot.services.codegen import build_artifact
    from testpilot.services.executions import _new_artifact, start_execution
    from testpilot.services.plans import new_minor_from_adjustment

    if decision not in ("acceptable", "not_acceptable"):
        raise AppError("bad_decision", "Use acceptable ou not_acceptable")
    async with transaction() as conn:
        cr = await conn.fetchrow("SELECT * FROM run.case_runs WHERE id=$1", case_run_id)
        if not cr:
            raise NotFound("case_run_not_found", "Caso não encontrado")
        ctx.require_project(cr["project_id"])
        last = await conn.fetchval("SELECT id FROM run.verdicts WHERE case_run_id=$1 ORDER BY created_at DESC, id DESC LIMIT 1", case_run_id)
        uv = await conn.fetchval("INSERT INTO run.verdicts (execution_id, case_run_id, case_code, author, user_id, decision, rationale, supersedes_id)"
                                 " VALUES ($1,$2,$3,'user',$4,$5,$6,$7) RETURNING id", cr["execution_id"], case_run_id, cr["case_code"],
                                 ctx.principal.user_id, decision, reason, last)
        case = row(await conn.fetchrow("SELECT id, code, title, expected, exec_mode, agent_instructions FROM plan.cases WHERE id=$1", cr["case_id"]))
        analysis = heuristic.reanalyze(case, decision, reason)
        av = await conn.fetchval("INSERT INTO run.verdicts (execution_id, case_run_id, case_code, author, decision, confidence, rationale, supersedes_id)"
                                 " VALUES ($1,$2,$3,'ai',$4,0.9,$5,$6) RETURNING id", cr["execution_id"], case_run_id, cr["case_code"],
                                 decision, analysis["rationale"], uv)
        await conn.execute("INSERT INTO plan.acceptance_rules (project_id, text, origin, created_by) VALUES ($1,$2,'contestation',$3)",
                           cr["project_id"], analysis["rule"], ctx.principal.user_id)
        new_version = new_case = None
        adj_ids = []
        if decision == "not_acceptable" and analysis["adjustments"]:
            step = next((a.get("step") for a in analysis["adjustments"] if a.get("step")), None)
            exp = next((a.get("expected_append") for a in analysis["adjustments"] if a.get("expected_append")), None)
            ins = next((a.get("instructions_append") for a in analysis["adjustments"] if a.get("instructions_append")), None)
            new_version, new_case = await new_minor_from_adjustment(conn, case["id"], add_step=step, expected_append=exp,
                                                                     instructions_append=ins, user_id=ctx.principal.user_id)
            await conn.execute("UPDATE plan.versions SET status='in_review' WHERE id=$1", new_version)
            for a in analysis["adjustments"]:
                adj_ids.append(await conn.fetchval("INSERT INTO run.adjustments (verdict_id, target, description, diff, applied) VALUES "
                                                   "($1,$2,$3,$4,true) RETURNING id", av, a["target"] if a["target"] != "plan_case" else "script",
                                                   a["description"], ("+ " + a["step"]) if a.get("step") else None))
        plan_id = await conn.fetchval("SELECT plan_id FROM run.executions WHERE id=$1", cr["execution_id"])
    rerun_info = None
    if rerun and new_version:
        art = await _new_artifact(new_version, ctx.principal.user_id)
        await build_artifact(art)
        rerun_info = await start_execution(ctx, plan_id=plan_id, version_id=new_version, case_codes=[cr["case_code"]],
                                           trigger="rerun", trigger_ref={"contest_verdict": uv}, allow_review=True)
        async with connection() as conn:
            await conn.execute("UPDATE run.adjustments SET rerun_execution_id=$2 WHERE id = ANY($1)", adj_ids, rerun_info["execution_id"])
    return {"user_verdict_id": uv, "ai_verdict_id": av, "ai": analysis, "new_version_id": new_version, "rerun": rerun_info}


@capability("rules.list", permission="plans.read")
async def rules_list(ctx: Ctx, project_id: int) -> list[dict]:
    """Regras de aceitação aprendidas do projeto."""
    async with connection() as conn:
        return rows(await conn.fetch("SELECT id, text, origin, confirmations, active, created_at FROM plan.acceptance_rules WHERE project_id=$1 "
                                     "ORDER BY created_at DESC", project_id))


@capability("rules.update", permission="plans.write", mutates=True)
async def rules_update(ctx: Ctx, rule_id: int, text: str | None = None, active: bool | None = None) -> dict:
    """Edita ou desativa uma regra de aceitação aprendida."""
    async with connection() as conn:
        return row(await conn.fetchrow("UPDATE plan.acceptance_rules SET text=COALESCE($2,text), active=COALESCE($3,active) WHERE id=$1 "
                                       "RETURNING id, text, active", rule_id, text, active))


# ---------------- gate de qualidade ----------------
async def evaluate_gate(project_id: int, ref_kind: str, ref_key: str, execution_id: int, story_key: str | None = None) -> dict:
    async with connection() as conn:
        e = await conn.fetchrow("SELECT summary, status FROM run.executions WHERE id=$1", execution_id)
        cases = await conn.fetch("SELECT cr.case_code, cr.status, cr.regression, cr.case_id, cr.quarantined FROM run.case_runs cr WHERE cr.execution_id=$1", execution_id)
        verdicts = {r["case_code"]: r["decision"] for r in await conn.fetch(
            "SELECT DISTINCT ON (case_code) case_code, decision FROM run.verdicts WHERE execution_id=$1 ORDER BY case_code, created_at DESC, id DESC",
            execution_id)}
        acs = await conn.fetch(
            """SELECT r.code, r.text, array_agg(DISTINCT c.code) FILTER (WHERE c.code IS NOT NULL) cases
               FROM kb.requirements r LEFT JOIN plan.case_requirements cr ON cr.requirement_id=r.id
               LEFT JOIN plan.cases c ON c.id=cr.case_id AND c.version_id=(SELECT version_id FROM run.executions WHERE id=$3)
               WHERE r.project_id=$1 AND r.kind='acceptance_criterion' AND r.active AND ($2::text IS NULL OR r.story_key=$2)
               GROUP BY r.code, r.text ORDER BY r.code""", project_id, story_key, execution_id)
        ac_source = "critérios de aceite"
        if not acs:   # sem AC-n nas fontes: a entrega é julgada pelos requisitos e regras que o plano cobre
            acs = await conn.fetch(
                """SELECT r.code, r.text, array_agg(DISTINCT c.code) FILTER (WHERE c.code IS NOT NULL) cases
                   FROM kb.requirements r LEFT JOIN plan.case_requirements cr ON cr.requirement_id=r.id
                   LEFT JOIN plan.cases c ON c.id=cr.case_id AND c.version_id=(SELECT version_id FROM run.executions WHERE id=$2)
                   WHERE r.project_id=$1 AND r.active GROUP BY r.code, r.text ORDER BY r.code""", project_id, execution_id)
            ac_source = "requisitos e regras das fontes"
    status_by_code = {c["case_code"]: c for c in cases}
    ac_rows, ac_fail = [], 0
    for a in acs:
        # só caso concluído julga o requisito: bloqueado/pulado não prova nem reprova
        res = [status_by_code[c] for c in (a["cases"] or []) if c in status_by_code
               and status_by_code[c]["status"] in ("passed", "failed", "error")]
        if not res:
            st = "not_tested"
        elif all(r["status"] == "passed" and verdicts.get(r["case_code"]) != "not_acceptable" for r in res):
            st = "met"
        else:
            st = "not_met"
            ac_fail += 1
        ac_rows.append({"code": a["code"], "text": a["text"], "cases": a["cases"] or [], "status": st})
    # casos em quarentena (instáveis, já com responsável) aparecem, mas não bloqueiam
    quarantined = [c["case_code"] for c in cases if c["quarantined"] and c["status"] in ("failed", "error")]
    regressions = [c["case_code"] for c in cases if c["regression"] and not c["quarantined"]]
    failures = [c["case_code"] for c in cases if c["status"] in ("failed", "error") and not c["regression"] and not c["quarantined"]]
    not_acc = [k for k, v in verdicts.items() if v == "not_acceptable" and k not in quarantined]
    uncertain = [k for k, v in verdicts.items() if v == "uncertain"]
    criteria = [
        {"code": "acceptance", "label": "Critérios de aceite" if ac_source == "critérios de aceite" else "Requisitos e regras",
         "status": "blocking" if ac_fail else ("review" if any(r["status"] == "not_tested" for r in ac_rows) else "ok"),
         "detail": f"{sum(1 for r in ac_rows if r['status'] == 'met')}/{len(ac_rows)} atendidos"
                   + (f" · {sum(1 for r in ac_rows if r['status'] == 'not_tested')} sem teste concluído" if any(r["status"] == "not_tested" for r in ac_rows) else "")},
        {"code": "regression", "label": "Regressão", "status": "blocking" if regressions else "ok", "detail": ", ".join(regressions) or "nenhuma"},
        {"code": "failures", "label": "Falhas novas", "status": "blocking" if failures else "ok", "detail": ", ".join(failures) or "nenhuma"},
        {"code": "verdicts", "label": "Parecer de aceitação", "status": "blocking" if not_acc else ("review" if uncertain else "ok"),
         "detail": (f"não aceitável: {', '.join(not_acc)}" if not_acc else "") + (f" · em dúvida: {', '.join(uncertain)}" if uncertain else "")},
        {"code": "quarantine", "label": "Em quarentena (não bloqueia)", "status": "ok",
         "detail": ", ".join(quarantined) or "nenhum"},
        {"code": "blocked", "label": "Casos bloqueados", "status": "review" if (e["summary"] or {}).get("blocked") else "ok",
         "detail": str((e["summary"] or {}).get("blocked", 0))},
    ]
    verdict = "not_acceptable" if any(c["status"] == "blocking" for c in criteria) else ("pending" if any(c["status"] == "review" for c in criteria) else "acceptable")
    async with connection() as conn:
        gid = await conn.fetchval(
            """INSERT INTO run.quality_gates (project_id, ref_kind, ref_key, execution_id, verdict, criteria) VALUES ($1,$2,$3,$4,$5,$6)
               ON CONFLICT (project_id, ref_kind, ref_key, execution_id) DO UPDATE SET verdict=EXCLUDED.verdict, criteria=EXCLUDED.criteria
               RETURNING id""", project_id, ref_kind, ref_key, execution_id, verdict, criteria + [{"code": "ac_detail", "items": ac_rows}])
        if verdict == "not_acceptable":
            from testpilot.services.notify import emit
            await emit(conn, "gate_rejected", project_id=project_id, severity="bad",
                       title=f"Gate reprovado · {ref_kind.replace('_', ' ')} {ref_key}",
                       text="\n".join(f"- {c['label']}: {c['detail']}" for c in criteria if c["status"] == "blocking"),
                       facts={"Referência": f"{ref_kind} {ref_key}", "Execução": execution_id}, path="entrega")
    return {"gate_id": gid, "verdict": verdict, "criteria": criteria, "acceptance_criteria": ac_rows}


@capability("gates.evaluate", module="quality_gate", permission="executions.read", mutates=True)
async def gates_evaluate(ctx: Ctx, project_id: int, ref_kind: str, ref_key: str, execution_id: int, story_key: str | None = None) -> dict:
    """Avalia se a entrega (PR, história, release, versão BPM) está aceitável a partir de uma execução."""
    return await evaluate_gate(project_id, ref_kind, ref_key, execution_id, story_key)


@capability("gates.list", module="quality_gate", permission="executions.read")
async def gates_list(ctx: Ctx, project_id: int | None = None, only_pending: bool = False) -> list[dict]:
    """Entregas avaliadas (aguardando aceite ou já decididas)."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT g.id, p.key project_key, g.ref_kind, g.ref_key, g.verdict, g.criteria, e.code execution_code, g.created_at, g.published_at
               FROM run.quality_gates g JOIN core.projects p ON p.id=g.project_id LEFT JOIN run.executions e ON e.id=g.execution_id
               WHERE ($1::bigint IS NULL OR g.project_id=$1) AND (NOT $2 OR g.verdict IN ('pending','not_acceptable'))
               ORDER BY g.created_at DESC LIMIT 100""", project_id, only_pending))


@capability("gates.override", module="quality_gate", permission="gates.override", mutates=True)
async def gates_override(ctx: Ctx, gate_id: int, reason: str) -> dict:
    """Aprova a entrega com ressalva (registrado na auditoria com o motivo)."""
    async with connection() as conn:
        return row(await conn.fetchrow("UPDATE run.quality_gates SET verdict='acceptable_with_caveat', decided_by=$2, "
                                       "criteria = criteria || jsonb_build_array(jsonb_build_object('code','override','reason',$3::text)) "
                                       "WHERE id=$1 RETURNING id, verdict", gate_id, ctx.principal.user_id, reason))
