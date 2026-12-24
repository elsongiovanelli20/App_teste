"""Execuções: disparo (manual, agenda, Git, PR, BPM, release), fila para os runners, eventos, regressão e relatório."""
from __future__ import annotations

import json

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from testpilot.core import queue
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.licensing.manager import license_manager
from testpilot.services.admin import project_dir
from testpilot.services.audit import record

# Versão do critério de avaliação (o que reprova um passo). Suba ao mudar regra que torna reprovável o que antes
# passava — 2: exceção JavaScript não tratada reprova o passo (1.4).
CRITERIA_VERSION = 2
FINAL = ("passed", "failed", "error", "skipped", "blocked", "aborted")


def _requires(case: dict, mode: str, app_type: str = "web") -> list[str]:
    kinds = set(case.get("kinds") or [])
    steps = case.get("steps") or []
    ui = any(s.get("parsed") and s["parsed"]["kind"] not in ("api", "wait") for s in steps)
    req = ["python"]
    if mode == "agent":
        req.append("agent")
    elif ui:
        req.append("browser")
    if "desktop" in kinds or app_type in ("desktop", "sap_gui"):
        req = [r for r in req if r != "browser"] + ["desktop"]
    return req


async def start_execution(ctx: Ctx, *, plan_id: int, version_id: int | None = None, mode: str | None = None,
                          case_codes: list[str] | None = None, trigger: str = "manual", trigger_ref: dict | None = None,
                          environment: str | None = None, priority: int | None = None, schedule_id: int | None = None,
                          build_label: str | None = None, allow_review: bool = False, input_mode: str = "fast",
                          pair_of: int | None = None, temp_user: str | None = None, temp_password: str | None = None,
                          browser_mode: str | None = None) -> dict:
    from testpilot.services.codegen import build_artifact
    from testpilot.core import ephemeral
    if browser_mode == "":
        browser_mode = None      # automático: anônimo/InPrivate quando o caso ou o projeto exige, senão isolado
    if browser_mode not in (None, "isolated", "private", "profile", "attach"):
        raise AppError("bad_browser_mode", "Navegador: isolated, private (janela anônima/InPrivate), profile (meu navegador) "
                                           "ou attach (meu navegador já aberto)")
    temp = None
    if temp_user or temp_password:
        if not (temp_user or "").strip() or not temp_password:
            raise AppError("temp_credential_incomplete", "Informe usuário e senha temporários (os dois)")
        temp = {"usuario": temp_user.strip(), "senha": temp_password}

    if input_mode == "both":
        # duas execuções iguais, uma por modo de entrada; a segunda aponta para a primeira (e vice-versa)
        kw = dict(plan_id=plan_id, version_id=version_id, mode=mode, case_codes=case_codes, trigger=trigger, trigger_ref=trigger_ref,
                  environment=environment, priority=priority, schedule_id=schedule_id, build_label=build_label, allow_review=allow_review,
                  temp_user=temp_user, temp_password=temp_password, browser_mode=browser_mode)
        a = await start_execution(ctx, **kw, input_mode="fast")
        b = await start_execution(ctx, **kw, input_mode="human", pair_of=a["execution_id"])
        async with connection() as conn:
            await conn.execute("UPDATE run.executions SET pair_id=$2 WHERE id=$1", a["execution_id"], b["execution_id"])
        return {**a, "pair": b, "input_mode": "both"}
    if input_mode not in ("fast", "human", "os"):
        raise AppError("bad_input_mode", "Modo de entrada: fast, human, os (mouse e teclado reais do Windows) ou both")
    from testpilot.services.plans import load_version

    async with connection() as conn:
        p = await conn.fetchrow("SELECT * FROM plan.plans WHERE id=$1", plan_id)
        if not p:
            raise NotFound("plan_not_found", "Plano não encontrado")
        ctx.require_project(p["project_id"])
        vid = version_id or p["current_version_id"]
        if not vid:
            raise AppError("no_approved_version", "O plano não tem versão aprovada")
        v = await load_version(conn, vid)
        if v["status"] not in ("approved", "superseded") and not (allow_review and v["status"] == "in_review"):
            raise AppError("not_approved", "Só versões aprovadas podem ser executadas")
        explicit_mode = mode                      # escolhido por quem iniciou (o padrão do plano não conta como escolha)
        mode = mode or p["default_mode"]
        cases = [c for s in v["suites"] for c in s["cases"] if not case_codes or c["code"] in case_codes]
        if not cases:
            raise AppError("no_cases", "Nenhum caso selecionado")
        needs_agent = mode in ("agent", "hybrid") or any(c["exec_mode"] != "script" for c in cases)
        if mode != "agent":
            license_manager.ensure_module("scripts")
        if needs_agent and mode != "script":
            license_manager.ensure_module("agents")
        # motor FreeFall: só máquinas com ele instalado pegam os casos de agente
        agent_engine = ((await conn.fetchval("SELECT value FROM core.settings WHERE key='agents'")) or {}).get("engine", "auto")
        art = await conn.fetchrow("SELECT id FROM code.artifacts WHERE version_id=$1 AND status='ready' ORDER BY revision DESC LIMIT 1", vid)
        env = await conn.fetchrow("SELECT * FROM core.environments WHERE project_id=$1 AND ($2::text IS NULL OR name=$2) ORDER BY id LIMIT 1",
                                  p["project_id"], environment)
        proj_key, app_type = await conn.fetchrow("SELECT key, app_type FROM core.projects WHERE id=$1", p["project_id"])
        baseline = await conn.fetchval("SELECT id FROM run.executions WHERE plan_id=$1 AND status IN ('passed','failed','partial') "
                                       "ORDER BY finished_at DESC NULLS LAST LIMIT 1", plan_id)
        pri_order = await conn.fetchval("SELECT value FROM core.settings WHERE key='queue_priority'") or []
    if not art and mode != "agent":
        built = await build_artifact(await _new_artifact(vid, ctx.principal.user_id))
        art_id = built["artifact_id"]
    else:
        art_id = art["id"] if art else None
    if priority is None:
        t = {"pull_request": "pull_request", "push": "push", "release": "release", "deploy_bpm": "deploy_bpm",
             "schedule": "schedule"}.get(trigger, "manual")
        priority = 100 - 10 * (pri_order.index(t) if t in pri_order else len(pri_order))
    async with transaction() as conn:
        code = "E-" + str(await conn.fetchval("SELECT nextval('run.execution_code_seq')"))
        root = (await project_dir(proj_key)) / "execucoes" / f"{datetime.now():%Y-%m-%d}_{code}"
        types = sorted({k for c in cases for k in (c.get("kinds") or []) if k in ("api", "visual", "bpm", "performance")} |
                       ({"ui"} if any(any(s.get("parsed") and s["parsed"]["kind"] != "api" for s in c["steps"]) for c in cases) else set()) |
                       ({"agent"} if needs_agent and mode != "script" else set()))
        eid = await conn.fetchval(
            """INSERT INTO run.executions (code, project_id, plan_id, version_id, artifact_id, environment_id, schedule_id, trigger,
                   trigger_ref, mode, test_types, priority, build_label, baseline_id, case_filter, requested_by, root_path, input_mode, pair_id,
                   criteria_version)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20) RETURNING id""",
            code, p["project_id"], plan_id, vid, art_id, env["id"] if env else None, schedule_id, trigger, trigger_ref or {},
            mode, types, priority, build_label, baseline, case_codes, ctx.principal.user_id, str(root), input_mode, pair_of, CRITERIA_VERSION)
        locks = [f"env:{env['id']}:write"] if env and env["write_lock"] else []
        bypass_secret = await conn.fetchval("SELECT id FROM sec.secrets WHERE ref=$1", (env["bypass"] or {}).get("secret_ref")) \
            if env and (env["bypass"] or {}).get("secret_ref") else None
        prof = await conn.fetchval("SELECT profile FROM core.projects WHERE id=$1", p["project_id"]) or {}
        proj_private = bool((prof.get("browser") or {}).get("private")) and app_type not in ("desktop", "sap_gui", "api")
        # casos primeiro (para ligar dependências), trabalhos depois
        cr_ids: dict[str, int] = {}
        for c in cases:
            rows_n = int((c.get("test_data") or {}).get("planilha") or 0)
            cr_ids[c["code"]] = await conn.fetchval(
                "INSERT INTO run.case_runs (execution_id, project_id, case_id, case_code, total_steps) VALUES ($1,$2,$3,$4,$5) RETURNING id",
                eid, p["project_id"], c["id"], c["code"], len(c["steps"]) * max(1, rows_n))
        for c in cases:
            bmode = browser_mode or (c.get("test_data") or {}).get("navegador") or ("private" if proj_private else None)
            if bmode == "isolated":
                bmode = None
            effective = c["exec_mode"] if mode == "hybrid" else ("agent" if mode == "agent" else
                                                                ("script" if c["steps"] else "agent"))
            if effective != "script" and mode == "script":
                effective = "script"  # modo script força tudo determinístico; passos livres viram "pendente de agente"
            cr = cr_ids[c["code"]]
            deps = [d for d in (c.get("test_data") or {}).get("depende_de") or [] if d != c["code"]]
            missing = [d for d in deps if d not in cr_ids]
            if missing:
                # pré-requisito fora desta execução: não dá para saber se o cenário existe — bloqueia com a causa real
                await conn.execute("UPDATE run.case_runs SET status='blocked', finished_at=now(), error=$2 WHERE id=$1", cr,
                                   {"message": f"Bloqueado: depende de {', '.join(missing)}, que não está nesta execução",
                                    "blocked_by": missing, "cause": "dependency"})
                continue
            await queue.enqueue(conn, kind="agent_session" if effective == "agent" else "case_run", target="runner",
                                project_id=p["project_id"], execution_id=eid, priority=priority,
                                requires=_requires(c, effective, app_type) + (["user_browser"] if bmode in ("profile", "attach") else [])
                                + (["os_input"] if input_mode == "os" else [])
                                + (["freefall"] if effective == "agent" and agent_engine == "freefall" else []),
                                locks=locks, max_attempts=2,
                                payload={"case_run_id": cr, "case_code": c["code"], "artifact_id": art_id,
                                         "test_file": f"tests/test_{_slug(c['code'])}.py", "mode": effective,
                                         "title": c["title"], "expected": c.get("expected"),
                                         "instructions": c.get("agent_instructions"),
                                         "steps": [s["action"] for s in c["steps"]],
                                         "base_url": env["base_url"] if env else None,
                                         "credential_secret_id": None if temp else (env["credential_secret_id"] if env else None),
                                         "ephemeral_credential": bool(temp),
                                         "bypass_header": (env["bypass"] or {}).get("header") if env else None,
                                         "app_kind": "desktop" if app_type in ("desktop", "sap_gui") else "web",
                                         "executable": env["executable"] if env else None,
                                         "input_mode": input_mode,
                                         # só "script" ESCOLHIDO impede a troca automática de motor (tprunner.router)
                                         "exec_mode": explicit_mode or "auto",
                                         "env_kind": str(env["kind"]) if env else None,
                                         "browser_mode": bmode,
                                         "security_active": bool(env and env["security_active"] and not str(env["kind"]).startswith("prod")),
                                         # relógio e Math.random controlados (apps que usam data atual/aleatoriedade): repetível
                                         "browser": {k: v for k, v in (prof.get("browser") or {}).items()
                                                     if k in ("viewport", "timezone", "clock", "random_seed") and v},
                                         "bypass_secret_id": bypass_secret,
                                         **({"after": [cr_ids[d] for d in deps], "depends_on": deps} if deps else {})})
    if temp:
        ephemeral.put(eid, temp)          # só em memória do servidor: nunca vai ao cofre, banco, log ou disco
    await record(ctx, action="executions.started", target_kind="execution", target_id=code, project_id=p["project_id"],
                 details={"trigger": trigger, "cases": len(cases), "mode": mode,
                          **({"credencial": "temporária (usuário " + temp["usuario"][:2] + "***)"} if temp else {}),
                          **({"navegador": browser_mode} if browser_mode else {}),
                          **({"janela_anonima": "pelo projeto"} if proj_private and not browser_mode else {})})
    return {"execution_id": eid, "code": code, "cases": len(cases), "root_path": str(root)}


def _slug(s: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:50] or "caso"


async def _new_artifact(version_id: int, user_id: int | None) -> int:
    async with connection() as conn:
        rev = (await conn.fetchval("SELECT max(revision) FROM code.artifacts WHERE version_id=$1", version_id) or 0) + 1
        return await conn.fetchval("INSERT INTO code.artifacts (version_id, revision, framework, created_by) VALUES ($1,$2,'playwright',$3) RETURNING id",
                                   version_id, rev, user_id)


@capability("executions.start", permission="executions.run", mutates=False)
async def executions_start(ctx: Ctx, plan_id: int, version_id: int | None = None, mode: str | None = None,
                           case_codes: list[str] | None = None, environment: str | None = None,
                           build_label: str | None = None, input_mode: str = "fast",
                           temp_user: str | None = None, temp_password: str | None = None,
                           browser_mode: str | None = None) -> dict:
    """Executa um plano aprovado (todos os casos ou só os códigos informados) no modo script, agente ou híbrido.
    input_mode: fast (preenchimento direto), human (mouse e teclado como uma pessoa) ou both (as duas, pareadas).
    temp_user/temp_password: usuário diferente do habitual só nesta execução; fica só na memória do servidor, não vai ao cofre.
    browser_mode: isolated (padrão, navegador limpo), profile (Chrome/Edge do usuário com o perfil de testes, sem marcas de
    automação — para sistemas que bloqueiam o Playwright) ou attach (conecta ao navegador de testes do usuário já aberto)."""
    return await start_execution(ctx, plan_id=plan_id, version_id=version_id, mode=mode, case_codes=case_codes,
                                 trigger="mcp" if ctx.via == "mcp" else "manual", environment=environment, build_label=build_label,
                                 input_mode=input_mode, temp_user=temp_user, temp_password=temp_password, browser_mode=browser_mode)


@capability("executions.list", permission="executions.read")
async def executions_list(ctx: Ctx, project_id: int | None = None, status: str | None = None, limit: int = 50) -> list[dict]:
    """Execuções recentes com resumo."""
    scope = ctx.principal.project_scope
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT e.id, e.code, e.project_id, e.plan_id, p.key project_key, p.name project, pl.name plan, v.label version, e.mode, e.input_mode, e.pair_id, e.trigger, e.trigger_ref,
                      e.status, e.summary, e.test_types, e.build_label, e.queued_at, e.started_at, e.finished_at,
                      extract(epoch FROM (coalesce(e.finished_at, now()) - e.started_at))::int duration_s
               FROM run.executions e JOIN core.projects p ON p.id=e.project_id
               LEFT JOIN plan.plans pl ON pl.id=e.plan_id LEFT JOIN plan.versions v ON v.id=e.version_id
               WHERE ($1::bigint IS NULL OR e.project_id=$1) AND ($2::text IS NULL OR e.status=$2)
                 AND ($3::bigint[] IS NULL OR e.project_id = ANY($3))
               ORDER BY e.queued_at DESC LIMIT $4""", project_id, status, list(scope) if scope is not None else None, min(limit, 500)))


@capability("executions.get", permission="executions.read")
async def executions_get(ctx: Ctx, execution_id: int | None = None, code: str | None = None) -> dict:
    """Relatório da execução: casos, regressões, diagnóstico, evidências e comparação com a baseline."""
    async with connection() as conn:
        e = row(await conn.fetchrow("SELECT e.*, p.key project_key, pl.name plan, v.label version, b.code baseline_code "
                                    "FROM run.executions e JOIN core.projects p ON p.id=e.project_id LEFT JOIN plan.plans pl ON pl.id=e.plan_id "
                                    "LEFT JOIN plan.versions v ON v.id=e.version_id LEFT JOIN run.executions b ON b.id=e.baseline_id "
                                    "WHERE e.id=$1 OR e.code=$2", execution_id, code))
        if not e:
            raise NotFound("execution_not_found", "Execução não encontrada")
        ctx.require_project(e["project_id"])
        e["cases"] = rows(await conn.fetch(
            """SELECT cr.id, cr.case_code, c.title, cr.status, cr.regression, cr.autocorrected, cr.quarantined, cr.attempt, cr.current_step,
                      cr.total_steps, cr.duration_ms, cr.error, cr.quality, cr.started_at, cr.finished_at, m.code machine,
                      (SELECT status FROM run.case_runs b WHERE b.execution_id=$2 AND b.case_code=cr.case_code LIMIT 1) baseline_status,
                      (SELECT count(*) FROM run.evidences ev WHERE ev.case_run_id=cr.id) evidences,
                      (SELECT json_build_object('decision', decision, 'author', author, 'confidence', confidence, 'rationale', rationale)
                         FROM run.verdicts vd WHERE vd.case_run_id=cr.id ORDER BY created_at DESC LIMIT 1) verdict
               FROM run.case_runs cr LEFT JOIN plan.cases c ON c.id=cr.case_id LEFT JOIN run.machines m ON m.id=cr.machine_id
               WHERE cr.execution_id=$1 ORDER BY cr.case_code""", e["id"], e["baseline_id"]))
    return e


@capability("executions.case_detail", permission="executions.read")
async def executions_case_detail(ctx: Ctx, case_run_id: int) -> dict:
    """Passos, evidências e logs de um caso executado."""
    async with connection() as conn:
        cr = row(await conn.fetchrow("SELECT * FROM run.case_runs WHERE id=$1", case_run_id))
        if not cr:
            raise NotFound("case_run_not_found", "Caso não encontrado")
        ctx.require_project(cr["project_id"])
        cr["steps"] = rows(await conn.fetch("SELECT ord, name, status, duration_ms, locator_used, screenshot, message FROM run.step_runs "
                                            "WHERE case_run_id=$1 ORDER BY ord, id", case_run_id))
        cr["evidences"] = rows(await conn.fetch("SELECT id, kind, path, size_bytes FROM run.evidences WHERE case_run_id=$1 ORDER BY id", case_run_id))
        cr["logs"] = rows(await conn.fetch("SELECT ts, level, component, message FROM obs.logs WHERE case_run_id=$1 ORDER BY ts LIMIT 500", case_run_id))
    return cr


@capability("executions.live", module="observability", permission="executions.read")
async def executions_live(ctx: Ctx, project_id: int | None = None) -> dict:
    """Monitor ao vivo: casos em andamento (status, passo, tempo, máquina, projeto) e telemetria das máquinas."""
    async with connection() as conn:
        live = rows(await conn.fetch(
            """SELECT v.*, extract(epoch FROM (now() - v.started_at))::int elapsed_s
               FROM run.v_live_case_runs v JOIN core.projects p ON p.key=v.project_key
               WHERE ($1::bigint IS NULL OR p.id=$1) ORDER BY v.started_at NULLS LAST, v.id LIMIT 500""", project_id))
        recent = rows(await conn.fetch(
            """SELECT cr.case_code, cr.status, cr.duration_ms, e.code execution_code, p.key project_key, m.code machine_code, cr.finished_at
               FROM run.case_runs cr JOIN run.executions e ON e.id=cr.execution_id JOIN core.projects p ON p.id=cr.project_id
               LEFT JOIN run.machines m ON m.id=cr.machine_id
               WHERE cr.finished_at > now() - interval '30 minutes' AND ($1::bigint IS NULL OR cr.project_id=$1)
               ORDER BY cr.finished_at DESC LIMIT 50""", project_id))
        machines = rows(await conn.fetch(
            """SELECT m.id, m.code, m.hostname, m.os, m.kind, m.status, m.capabilities, m.cpu_cores, m.ram_gb, m.gpu, m.max_slots,
                      m.last_heartbeat_at, mm.cpu, mm.ram, mm.gpu gpu_pct, mm.disk, mm.net_kbps, mm.temp_c, mm.active_slots
               FROM run.machines m LEFT JOIN LATERAL (SELECT * FROM obs.machine_metrics x WHERE x.machine_id=m.id
                                                      AND x.ts > now() - interval '10 minutes' ORDER BY ts DESC LIMIT 1) mm ON true
               ORDER BY m.code"""))
        counts = row(await conn.fetchrow(
            """SELECT count(*) FILTER (WHERE status IN ('running','retrying')) running, count(*) FILTER (WHERE status='queued') queued,
                      count(*) FILTER (WHERE status='waiting_human') waiting_human
               FROM run.case_runs WHERE created_at > now() - interval '2 days' AND status IN ('queued','running','retrying','waiting_human')"""))
    return {"live": live, "recent": recent, "machines": machines, "counts": counts}


@capability("executions.abort", permission="executions.run", mutates=True)
async def executions_abort(ctx: Ctx, execution_id: int) -> dict:
    """Interrompe a execução: cancela o que está na fila e pede aos runners para abortar o que está rodando."""
    async with transaction() as conn:
        await conn.execute("UPDATE run.jobs SET status='cancelled', finished_at=now() WHERE execution_id=$1 AND status='ready'", execution_id)
        await conn.execute("UPDATE run.case_runs SET status='aborted', finished_at=now() WHERE execution_id=$1 AND status='queued'", execution_id)
        await conn.execute("UPDATE run.executions SET status='aborted', finished_at=now() WHERE id=$1 AND status IN ('queued','running','waiting_human')",
                           execution_id)
    from testpilot.core import ephemeral
    ephemeral.drop(execution_id)
    return {"ok": True}


@capability("executions.rerun", permission="executions.run")
async def executions_rerun(ctx: Ctx, execution_id: int, only_failed: bool = True, case_codes: list[str] | None = None) -> dict:
    """Reexecuta falhas (ou os casos informados) com a versão aprovada atual do plano."""
    async with connection() as conn:
        e = await conn.fetchrow("SELECT plan_id, mode, input_mode FROM run.executions WHERE id=$1", execution_id)
        if not e:
            raise NotFound("execution_not_found", "Execução não encontrada")
        if case_codes is None and only_failed:
            case_codes = [r["case_code"] for r in await conn.fetch(
                "SELECT case_code FROM run.case_runs WHERE execution_id=$1 AND status IN ('failed','error','blocked')", execution_id)]
    if not case_codes and only_failed:
        raise AppError("nothing_to_rerun", "Nenhuma falha para reexecutar")
    return await start_execution(ctx, plan_id=e["plan_id"], mode=e["mode"], case_codes=case_codes, trigger="rerun",
                                 trigger_ref={"rerun_of": execution_id}, input_mode=e["input_mode"])


@capability("executions.compare_modes", permission="executions.read")
async def executions_compare_modes(ctx: Ctx, execution_id: int) -> dict:
    """Compara a execução com o par dela (preenchimento direto x usuário real): casos que passam num modo e
    falham no outro indicam defeito que só aparece com digitação/clique de uma pessoa (ou só por integração)."""
    async with connection() as conn:
        e = await conn.fetchrow("SELECT id, code, project_id, input_mode, pair_id FROM run.executions WHERE id=$1", execution_id)
        if not e:
            raise NotFound("execution_not_found", "Execução não encontrada")
        ctx.require_project(e["project_id"])
        pid = e["pair_id"] or await conn.fetchval("SELECT id FROM run.executions WHERE pair_id=$1", execution_id)
        if not pid:
            return {"paired": False, "message": "Execução sem par. Use o modo de entrada 'ambos' para comparar."}
        p = await conn.fetchrow("SELECT id, code, input_mode FROM run.executions WHERE id=$1", pid)
        fast_id, human_id = (e["id"], p["id"]) if e["input_mode"] == "fast" else (p["id"], e["id"])
        q = """SELECT cr.case_code, c.title, cr.status, cr.error->>'message' message, cr.id case_run_id,
                      (SELECT sr.name FROM run.step_runs sr WHERE sr.case_run_id=cr.id AND sr.status='failed' ORDER BY sr.ord LIMIT 1) failed_step
               FROM run.case_runs cr LEFT JOIN plan.cases c ON c.id=cr.case_id WHERE cr.execution_id=$1"""
        fast = {r["case_code"]: dict(r) for r in await conn.fetch(q, fast_id)}
        human = {r["case_code"]: dict(r) for r in await conn.fetch(q, human_id)}
    ok = ("passed",)
    rows_ = []
    for code in sorted(set(fast) | set(human)):
        f, h = fast.get(code), human.get(code)
        fs, hs = (f or {}).get("status"), (h or {}).get("status")
        kind = "igual"
        if fs in ok and hs not in ok and hs not in (None, "queued", "running"):
            kind = "so_usuario_real_falha"
        elif hs in ok and fs not in ok and fs not in (None, "queued", "running"):
            kind = "so_direto_falha"
        rows_.append({"case_code": code, "title": (f or h or {}).get("title"), "fast": fs, "human": hs, "divergence": kind,
                      "fast_case_run_id": (f or {}).get("case_run_id"), "human_case_run_id": (h or {}).get("case_run_id"),
                      "human_message": (h or {}).get("message"), "human_step": (h or {}).get("failed_step"),
                      "fast_message": (f or {}).get("message"), "fast_step": (f or {}).get("failed_step")})
    div = [r for r in rows_ if r["divergence"] != "igual"]
    return {"paired": True, "fast": {"id": fast_id}, "human": {"id": human_id}, "cases": rows_, "divergent": len(div),
            "only_human_fails": sum(1 for r in div if r["divergence"] == "so_usuario_real_falha"),
            "only_fast_fails": sum(1 for r in div if r["divergence"] == "so_direto_falha")}


# ---------------- eventos vindos do runner ----------------
async def handle_runner_event(machine_id: int, ev: dict[str, Any]) -> dict:
    t = ev.get("type")
    cr_id = ev.get("case_run_id")
    async with transaction() as conn:
        cr = await conn.fetchrow("SELECT id, execution_id, project_id, case_code, attempt FROM run.case_runs WHERE id=$1", cr_id) if cr_id else None
        if t == "case_started" and cr:
            await conn.execute("UPDATE run.case_runs SET status='running', machine_id=$2, started_at=coalesce(started_at, now()), "
                               "attempt=$3 WHERE id=$1", cr_id, machine_id, ev.get("attempt", 1))
            await conn.execute("UPDATE run.executions SET status='running', started_at=coalesce(started_at, now()) WHERE id=$1 AND status='queued'",
                               cr["execution_id"])
        elif t == "step" and cr:
            details = ev.get("details") if isinstance(ev.get("details"), dict) else {}
            if len(json.dumps(details, default=str)) > 60_000:      # passo com centenas de erros de console: guarda o resumo
                details = {k: v for k, v in details.items() if k not in ("console", "network")} | {"truncated": True}
            await conn.execute("INSERT INTO run.step_runs (case_run_id, ord, name, status, duration_ms, locator_used, screenshot, message, details) "
                               "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)", cr_id, ev["ord"], ev["name"][:500], ev["status"], ev.get("duration_ms"),
                               ev.get("locator"), ev.get("screenshot"), (ev.get("message") or "")[:2000], details)
            await conn.execute("UPDATE run.case_runs SET current_step=$2, current_step_text=$3, "
                               "autocorrected = autocorrected OR $4 WHERE id=$1", cr_id, ev["ord"], ev["name"][:300],
                               ev.get("locator") in ("ocr_text", "image_anchor", "coordinates", "tab"))
        elif t == "case_status" and cr:
            await conn.execute("UPDATE run.case_runs SET status=$2 WHERE id=$1", cr_id, ev["status"])
            if ev["status"] == "waiting_human":
                await conn.execute("UPDATE run.executions SET status='waiting_human' WHERE id=$1", cr["execution_id"])
        elif t == "case_finished" and cr:
            status = ev["status"]
            e = await conn.fetchrow("""SELECT x.baseline_id, x.criteria_version = b.criteria_version same_criteria
                                       FROM run.executions x LEFT JOIN run.executions b ON b.id=x.baseline_id WHERE x.id=$1""",
                                    cr["execution_id"])
            b = await conn.fetchrow("SELECT status, case_id FROM run.case_runs WHERE execution_id=$1 AND case_code=$2 ORDER BY id DESC LIMIT 1",
                                    e["baseline_id"], cr["case_code"]) if e["baseline_id"] else None
            # regressão = o MESMO teste (mesmos passos) passava na baseline e agora falha; caso alterado é falha nova
            same_test = bool(b) and await conn.fetchval(
                """SELECT (SELECT array_agg(action ORDER BY ord) FROM plan.steps WHERE case_id=$1) IS NOT DISTINCT FROM
                          (SELECT array_agg(action ORDER BY ord) FROM plan.steps WHERE case_id=$2)""",
                b["case_id"], (await conn.fetchval("SELECT case_id FROM run.case_runs WHERE id=$1", cr_id)))
            # e com o MESMO critério: se a ferramenta passou a reprovar algo novo, não é o app que regrediu
            regression = status in ("failed", "error") and bool(b) and b["status"] == "passed" and same_test and bool(e["same_criteria"])
            await conn.execute("UPDATE run.case_runs SET status=$2, finished_at=now(), duration_ms=$3, error=$4, regression=$5 WHERE id=$1",
                               cr_id, status, ev.get("duration_ms"), ev.get("error"), regression)
            from testpilot.services.triage import record_case_result
            await record_case_result(conn, dict(cr), status, ev.get("error"))
            await queue.enqueue(conn, kind="verdict", payload={"case_run_id": cr_id}, project_id=cr["project_id"],
                                execution_id=cr["execution_id"], priority=70)
            if status != "passed":
                await block_dependents(conn, cr_id, cr["case_code"], status, (ev.get("error") or {}).get("message"))
            await _maybe_finalize(conn, cr["execution_id"])
        elif t == "evidence" and cr:
            await conn.execute("INSERT INTO run.evidences (case_run_id, execution_id, kind, path, size_bytes, sha256) VALUES ($1,$2,$3,$4,$5,$6)",
                               cr_id, cr["execution_id"], ev["kind"], ev["path"], ev.get("size_bytes"),
                               bytes.fromhex(ev["sha256"]) if ev.get("sha256") else None)
        elif t == "case_quality" and cr and isinstance(ev.get("quality"), dict):
            await conn.execute("UPDATE run.case_runs SET quality = quality || $2::jsonb WHERE id=$1", cr_id, ev["quality"])
        elif t == "agent_session_started" and cr:
            code = "A-" + str(await conn.fetchval("SELECT nextval('agent.session_code_seq')"))
            sid = await conn.fetchval("INSERT INTO agent.sessions (code, execution_id, case_run_id, machine_id, engine, provider, model, status, guardrails) "
                                      "VALUES ($1,$2,$3,$4,$5,$6,$7,'running',$8) RETURNING id", code, cr["execution_id"], cr_id, machine_id,
                                      ev.get("engine", "builtin"), ev.get("provider"), ev.get("model"), ev.get("guardrails", {}))
            ev["session_id"] = sid
        elif t == "agent_action":
            await conn.execute("INSERT INTO agent.actions (session_id, ord, kind, payload) VALUES ($1,$2,$3,$4)",
                               ev["session_id"], ev["ord"], ev["kind"], ev.get("payload", {}))
            if ev.get("tokens_in") or ev.get("tokens_out"):
                await conn.execute("UPDATE agent.sessions SET tokens_in=tokens_in+$2, tokens_out=tokens_out+$3 WHERE id=$1",
                                   ev["session_id"], ev.get("tokens_in", 0), ev.get("tokens_out", 0))
        elif t == "approval_request":
            aid = await conn.fetchval("INSERT INTO agent.approvals (session_id, case_run_id, machine_id, kind, action, reason) "
                                      "VALUES ($1,$2,$3,$4,$5,$6) RETURNING id", ev.get("session_id"), cr_id, machine_id,
                                      ev.get("kind", "action"), ev.get("action", {}), ev.get("reason", ""))
            if ev.get("session_id"):
                await conn.execute("UPDATE agent.sessions SET status='waiting_human' WHERE id=$1", ev["session_id"])
            if cr:
                await conn.execute("UPDATE run.case_runs SET status='waiting_human' WHERE id=$1", cr_id)
                from testpilot.services.notify import emit
                ex_code = await conn.fetchval("SELECT code FROM run.executions WHERE id=$1", cr["execution_id"])
                await emit(conn, "approval_pending", project_id=cr["project_id"], severity="warn",
                           title=f"Agente aguardando aprovação · {cr['case_code']}",
                           text=str(ev.get("reason") or "Ação sensível")[:500],
                           facts={"Execução": ex_code, "Caso": cr["case_code"],
                                  "Ação": " ".join(map(str, [(ev.get("action") or {}).get("tool", ""), *((ev.get("action") or {}).get("args") or [])]))[:200]},
                           path="agentes")
            ev["approval_id"] = aid
        elif t == "agent_session_finished":
            await conn.execute("UPDATE agent.sessions SET status=$2, finished_at=now() WHERE id=$1", ev["session_id"], ev.get("status", "finished"))
            usage = (ev.get("summary") or {}).get("usage") or {}
            if usage:   # motor FreeFall: tokens do modelo planejador (o embutido registra os dele em ai.calls)
                await conn.execute("UPDATE agent.sessions SET tokens_in=$2, tokens_out=$3 WHERE id=$1", ev["session_id"],
                                   int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0))
        if t in ("log", "step", "case_finished", "case_started"):
            if t == "log":
                raw_lvl = ev.get("level", 20)
                lvl = raw_lvl if isinstance(raw_lvl, int) else {"debug": 10, "info": 20, "warning": 30, "aviso": 30, "error": 40, "erro": 40}.get(str(raw_lvl).lower(), 20)
            else:
                lvl = {"failed": 40, "error": 40}.get(ev.get("status"), 20)
            msg = ev.get("message") or f"{t} {ev.get('name') or ev.get('status') or ''}".strip()
            await conn.execute("INSERT INTO obs.logs (level, component, execution_id, case_run_id, machine_id, message, attrs) "
                               "VALUES ($1,$2,$3,$4,$5,$6,$7)", lvl, ev.get("component", "runner"),
                               cr["execution_id"] if cr else None, cr_id, machine_id, msg[:2000],
                               {k: v for k, v in ev.items() if k in ("case_code", "locator", "duration_ms")})
    return {k: ev[k] for k in ("session_id", "approval_id") if k in ev}


async def _maybe_finalize(conn, execution_id: int) -> None:
    pending = await conn.fetchval("SELECT count(*) FROM run.case_runs WHERE execution_id=$1 AND status NOT IN ('passed','failed','error','skipped','blocked','aborted')",
                                  execution_id)
    if pending:
        return
    s = await conn.fetchrow(
        """SELECT count(*) total, count(*) FILTER (WHERE status='passed') passed,
                  count(*) FILTER (WHERE status IN ('failed','error') AND NOT regression) failed,
                  count(*) FILTER (WHERE regression) regression, count(*) FILTER (WHERE status='blocked') blocked,
                  count(*) FILTER (WHERE autocorrected AND status='passed') autocorrected,
                  count(*) FILTER (WHERE status='skipped') skipped, sum(duration_ms) duration_ms,
                  count(*) FILTER (WHERE quarantined AND status IN ('failed','error')) quarantined
           FROM run.case_runs WHERE execution_id=$1""", execution_id)
    summary = {k: int(s[k] or 0) for k in s.keys()}
    status = "passed" if summary["passed"] == summary["total"] else ("failed" if summary["passed"] == 0 else "partial")
    await conn.execute("UPDATE run.executions SET status=$2, summary=$3, finished_at=now() WHERE id=$1 AND status NOT IN ('aborted')",
                       execution_id, status, summary)
    from testpilot.core import ephemeral
    ephemeral.drop(execution_id)
    await queue.enqueue(conn, kind="report", payload={"execution_id": execution_id}, execution_id=execution_id, priority=40)


async def write_report(execution_id: int) -> str:
    """Relatório HTML + JUnit XML no diretório da execução (pasta relatorios)."""
    from html import escape as _esc

    def escape(v) -> str:      # escapa também aspas (atributos HTML/XML)
        return _esc(str(v if v is not None else ""), quote=True)
    async with connection() as conn:
        e = await conn.fetchrow("SELECT e.*, pl.name plan, v.label FROM run.executions e LEFT JOIN plan.plans pl ON pl.id=e.plan_id "
                                "LEFT JOIN plan.versions v ON v.id=e.version_id WHERE e.id=$1", execution_id)
        cases = await conn.fetch("SELECT cr.case_code, cr.status, cr.regression, cr.duration_ms, cr.error, c.title FROM run.case_runs cr "
                                 "LEFT JOIN plan.cases c ON c.id=cr.case_id WHERE cr.execution_id=$1 ORDER BY cr.case_code", execution_id)
    d = Path(e["root_path"]) / "relatorios"
    d.mkdir(parents=True, exist_ok=True)
    s = e["summary"] or {}
    trs = "".join(f"<tr><td>{escape(c['case_code'])}</td><td>{escape(c['title'] or '')}</td><td class='{escape(c['status'])}'>"
                  f"{'regressão' if c['regression'] else escape(c['status'])}</td><td>{(c['duration_ms'] or 0) / 1000:.1f}s</td>"
                  f"<td>{escape(((c['error'] or {}).get('message') or '')[:300])}</td></tr>" for c in cases)
    html = (f"<!doctype html><html lang='pt-BR'><meta charset='utf-8'><title>{escape(e['code'])}</title><style>body{{font-family:Segoe UI,Arial;margin:32px}}"
            "td,th{padding:6px 10px;border-bottom:1px solid #ddd;text-align:left}.passed{color:#047857}.failed,.error{color:#B91C1C}</style>"
            f"<h1>Execução {escape(e['code'])} · {escape(e['plan'] or '')} {escape(e['label'] or '')}</h1><p>Status: <b>{escape(e['status'])}</b> · "
            f"passou {s.get('passed', 0)} · falhou {s.get('failed', 0)} · regressão {s.get('regression', 0)} · bloqueado {s.get('blocked', 0)}</p>"
            f"<table><tr><th>Caso</th><th>Título</th><th>Resultado</th><th>Duração</th><th>Detalhe</th></tr>{trs}</table></html>")
    (d / "relatorio.html").write_text(html, encoding="utf-8")
    tc = "".join(f'<testcase classname="{escape(e["plan"] or "plano")}" name="{escape(c["case_code"])}" time="{(c["duration_ms"] or 0) / 1000}">'
                 + (f'<failure message="{escape(((c["error"] or {}).get("message") or "falha")[:300])}"/>' if c["status"] in ("failed", "error") else "")
                 + ("<skipped/>" if c["status"] in ("skipped", "blocked") else "") + "</testcase>" for c in cases)
    (d / "junit.xml").write_text(f'<?xml version="1.0" encoding="UTF-8"?><testsuite name="{escape(e["code"])}" tests="{len(cases)}" '
                                 f'failures="{s.get("failed", 0) + s.get("regression", 0)}">{tc}</testsuite>', encoding="utf-8")
    return str(d)


async def block_dependents(conn, cr_id: int, code: str, status: str, message: str | None) -> int:
    """Pré-requisito não passou: os casos que dependem dele (e os que dependem desses) ficam BLOQUEADOS com a causa
    real — qual caso falhou e por quê — em vez de rodar sem o cenário pronto ou aparecer como "precisa de IA"."""
    n, frontier = 0, [(cr_id, code, status, message)]
    while frontier:
        pid, pcode, pst, pmsg = frontier.pop()
        jobs = await conn.fetch("""SELECT j.id, (j.payload->>'case_run_id')::bigint cr, j.payload->>'case_code' code FROM run.jobs j
                                   WHERE j.status='ready' AND j.payload ? 'after' AND j.payload->'after' @> to_jsonb(ARRAY[$1::bigint])""", pid)
        for j in jobs:
            why = {"failed": "falhou", "error": "deu erro", "blocked": "está bloqueado", "aborted": "foi interrompido",
                   "skipped": "foi pulado"}.get(pst, pst)
            msg = f"Bloqueado: o pré-requisito {pcode} {why}" + (f" — {pmsg[:300]}" if pmsg else "")
            await conn.execute("UPDATE run.jobs SET status='done', finished_at=now(), last_error=$2 WHERE id=$1", j["id"], msg)
            await conn.execute("UPDATE run.case_runs SET status='blocked', finished_at=now(), error=$2 WHERE id=$1 AND status='queued'",
                               j["cr"], {"message": msg, "blocked_by": [pcode], "cause": "dependency"})
            n += 1
            frontier.append((j["cr"], j["code"], "blocked", None))
    return n
