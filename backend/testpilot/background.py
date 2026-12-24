"""Trabalhos do servidor (fila 'server') e o agendador. Rodam no mesmo processo da API como tarefas asyncio
— um único serviço Windows — ou separados (`testpilot worker`) quando houver carga."""
from __future__ import annotations

import asyncio
import logging
import socket
import traceback

from testpilot.core import queue
from testpilot.db.pool import connection
from testpilot.licensing.manager import license_manager

log = logging.getLogger("testpilot.worker")
WORKER_ID = f"srv-{socket.gethostname()}"


async def run_job(job: dict) -> None:
    kind, p = job["kind"], job["payload"]
    if kind == "ingest_source":
        from testpilot.services.knowledge import process_source
        await process_source(p["source_id"])
        # fontes enviadas sem PDD/SDD: quando a fila de leitura do projeto esvazia, o Provixa.IA gera os dois
        try:
            from testpilot.db.pool import connection
            from testpilot.services.docs_gen import ensure_docs
            async with connection() as conn:
                pid = await conn.fetchval("SELECT project_id FROM kb.sources WHERE id=$1", p["source_id"])
                busy = await conn.fetchval("SELECT count(*) FROM kb.sources WHERE project_id=$1 AND status IN ('pending','processing')", pid)
                gen = await conn.fetchval("SELECT generated FROM kb.sources WHERE id=$1", p["source_id"])
            if pid and not busy and not gen:
                await ensure_docs(pid)
        except Exception:  # noqa: BLE001
            pass
    elif kind == "generate_code":
        from testpilot.services.codegen import build_artifact
        await build_artifact(p["artifact_id"])
    elif kind == "selftest_code":
        from testpilot.services.automation import run_selftest
        await run_selftest(p["artifact_id"], p.get("rows") or "1-2")
    elif kind == "verdict":
        from testpilot.services.acceptance import ai_verdict
        await ai_verdict(p["case_run_id"])
    elif kind == "report":
        from testpilot.services.evidence import visual_diff_execution
        from testpilot.services.executions import write_report
        try:   # diff visual contra a baseline antes do relatório (o relatório e a triagem já mostram as mudanças)
            await visual_diff_execution(p["execution_id"])
        except Exception:  # noqa: BLE001
            log.exception("diff visual falhou na execução %s", p["execution_id"])
        await write_report(p["execution_id"])
        try:   # linha de base da versão e "o que mudou" contra a referência (front, API, banco, regras, resultados)
            from testpilot.services.baseline import after_execution
            await after_execution(p["execution_id"])
        except Exception:  # noqa: BLE001
            log.exception("linha de base falhou na execução %s", p["execution_id"])
        try:   # relatório consolidado (efetividade do teste, decisão de liberação, sugestões de correção) junto das evidências
            await write_consolidated(p["execution_id"])
        except Exception:  # noqa: BLE001
            log.exception("relatório consolidado falhou na execução %s", p["execution_id"])
        try:   # massa para validação humana automática (opção do projeto, desligada por padrão)
            await _auto_uat(p["execution_id"])
        except Exception:  # noqa: BLE001
            log.exception("massa de validação falhou na execução %s", p["execution_id"])
        await _gate_after_execution(p["execution_id"])
        await _notify_execution(p["execution_id"])
    elif kind == "uat_seed":
        from testpilot.services.uat import after_seed_job
        await after_seed_job(p)
    elif kind == "notify":
        from testpilot.services.notify import deliver
        await deliver(p["delivery_id"], p["message"])
    elif kind == "analyze_repo":
        from testpilot.services.repo_analysis import analyze_repo
        await analyze_repo(p["repo_id"])
        try:   # sem PDD/SDD no projeto, a análise do código já gera os dois (parâmetro inicial de regressão)
            from testpilot.services.docs_gen import ensure_docs
            async with connection() as conn:
                pid = await conn.fetchval("SELECT project_id FROM kb.git_repos WHERE id=$1", p["repo_id"])
            if pid and not busy and not gen:
                await ensure_docs(pid)
        except Exception:  # noqa: BLE001
            log.exception("geração automática de PDD/SDD falhou")
    elif kind == "generate_docs":
        from testpilot.services.docs_gen import generate
        await generate(p["project_id"], p.get("kinds") or ["pdd", "sdd"], p.get("user_id"))
    elif kind == "code_review":
        from testpilot.services.codereview import run_review
        await run_review(p["review_id"])
    else:
        raise ValueError(f"Trabalho desconhecido: {kind}")


async def _auto_uat(execution_id: int) -> None:
    from testpilot.core.capability import Ctx
    from testpilot.db.pool import connection
    from testpilot.security.auth import SYSTEM
    from testpilot.services import uat
    async with connection() as conn:
        cfg = await conn.fetchval("""SELECT p.profile->'uat' FROM run.executions e JOIN core.projects p ON p.id=e.project_id
                                     WHERE e.id=$1""", execution_id) or {}
        if not cfg.get("auto"):
            return
        g = await uat.gate(conn, execution_id)
    if g["ok"]:
        await uat.prepare(Ctx(principal=SYSTEM), execution_id, records=int(cfg.get("records") or 3),
                          input_mode=cfg.get("input_mode") or "human")
    else:
        log.info("massa de validação não gerada para a execução %s: %s", execution_id, "; ".join(g["blockers"]))


async def write_consolidated(execution_id: int) -> None:
    import json
    from pathlib import Path

    from testpilot.db.pool import connection
    from testpilot.services.insights import consolidated, render_consolidated
    d = await consolidated(execution_id)
    async with connection() as conn:
        root = await conn.fetchval("SELECT root_path FROM run.executions WHERE id=$1", execution_id)
        e = d["effectiveness"]
        await conn.execute("UPDATE run.executions SET summary = coalesce(summary, '{}'::jsonb) || $2::jsonb WHERE id=$1", execution_id,
                           {"effectiveness": {"score": e["score"], "verdict": e["verdict"], "release": e["release"]["decision"]}})
    if root:
        out = Path(root) / "relatorios"
        out.mkdir(parents=True, exist_ok=True)
        (out / "consolidado.html").write_text(render_consolidated(d, "Provixa.IA (automático)"), encoding="utf-8")
        d["facts"].pop("_project_id", None)
        (out / "consolidado.json").write_text(json.dumps(d, ensure_ascii=False, default=str, indent=1), encoding="utf-8")


async def _gate_after_execution(execution_id: int) -> None:
    from testpilot.services.acceptance import evaluate_gate
    async with connection() as conn:
        e = await conn.fetchrow("SELECT project_id, trigger, trigger_ref FROM run.executions WHERE id=$1", execution_id)
        # aguarda os pareceres pendentes desta execução
        for _ in range(20):
            pend = await conn.fetchval("SELECT count(*) FROM run.jobs WHERE execution_id=$1 AND kind='verdict' AND status IN ('ready','leased')",
                                       execution_id)
            if not pend:
                break
            await asyncio.sleep(0.5)
    ref = e["trigger_ref"] or {}
    if e["trigger"] == "pull_request" and ref.get("pr"):
        await evaluate_gate(e["project_id"], "pull_request", str(ref["pr"]), execution_id, ref.get("story"))
    elif ref.get("story"):
        await evaluate_gate(e["project_id"], "story", ref["story"], execution_id, ref["story"])
    elif e["trigger"] == "release" and ref.get("release"):
        await evaluate_gate(e["project_id"], "release", str(ref["release"]), execution_id)


async def _notify_execution(execution_id: int) -> None:
    """Avisa o fim da execução; com falha ou regressão, inclui as causas (grupos de falha) novas."""
    from testpilot.services.notify import emit
    async with connection() as conn:
        e = await conn.fetchrow("SELECT e.id, e.code, e.status, e.summary, e.build_label, e.project_id, p.name project, pl.name plan "
                                "FROM run.executions e JOIN core.projects p ON p.id=e.project_id LEFT JOIN plan.plans pl ON pl.id=e.plan_id "
                                "WHERE e.id=$1", execution_id)
        if not e:
            return
        s = e["summary"] or {}
        bad = (s.get("failed", 0) + s.get("regression", 0)) > (s.get("quarantined", 0) or 0)
        new = await conn.fetch("SELECT title FROM run.failure_signatures WHERE first_execution_id=$1 ORDER BY occurrences DESC LIMIT 5", execution_id)
        facts = {"Projeto": e["project"], "Plano": e["plan"], "Build": e["build_label"],
                 "Resultado": f"{s.get('passed', 0)}/{s.get('total', 0)} passaram", "Regressões": s.get("regression") or None,
                 "Falhas": s.get("failed") or None, "Em quarentena": s.get("quarantined") or None, "Causas novas": len(new) or None}
        text = ("Causas novas:\n" + "\n".join(f"- {r['title']}" for r in new)) if new else ""
        title = f"{e['code']} · {e['plan'] or 'execução'}: " + ("regressão" if s.get("regression") else "falhou" if bad else "passou")
        async with conn.transaction():
            if bad:
                await emit(conn, "execution_failed", project_id=e["project_id"], title=title, text=text, severity="bad",
                           facts=facts, path=f"execucoes/{execution_id}")
            await emit(conn, "execution_finished", project_id=e["project_id"], title=title, text=text,
                       severity="bad" if bad else "ok", facts=facts, path=f"execucoes/{execution_id}")


# trabalhos longos de IA/navegador: no máximo HEAVY_MAX ao mesmo tempo, para a leitura de fontes e o resto não ficarem parados
HEAVY_KINDS = ("generate_docs", "code_review", "selftest_code")


async def worker_loop(stop: asyncio.Event, concurrency: int = 4) -> None:
    heavy_max = max(1, concurrency // 2)
    running = {"all": 0, "heavy": 0}
    try:
        n = await queue.release_own(WORKER_ID)
        if n:
            log.info("worker: %d trabalho(s) órfão(s) do processo anterior voltaram para a fila", n)
    except Exception:  # noqa: BLE001
        log.exception("worker: falha ao retomar trabalhos órfãos")

    async def keep_alive(job_id: int, done: asyncio.Event):
        # trabalho longo (autoteste do pacote, IA local lenta): renova a reserva para não ser retomado em dobro
        while not done.is_set():
            try:
                await asyncio.wait_for(done.wait(), timeout=60)
            except asyncio.TimeoutError:
                try:
                    await queue.extend(job_id, WORKER_ID, lease_seconds=300)
                except Exception:  # noqa: BLE001
                    pass

    async def handle(job):
        heavy = job["kind"] in HEAVY_KINDS
        try:
            done = asyncio.Event()
            ka = asyncio.create_task(keep_alive(job["id"], done))
            try:
                await run_job(job)
                await queue.complete(job["id"], ok=True)
            except Exception as e:  # noqa: BLE001
                log.error("Trabalho %s falhou: %s", job["id"], e)
                await queue.complete(job["id"], ok=False, error=f"{e}\n{traceback.format_exc()[-1500:]}")
            finally:
                done.set()
                ka.cancel()
        finally:
            running["all"] -= 1
            if heavy:
                running["heavy"] -= 1

    while not stop.is_set():
        try:
            if license_manager.status != "active":
                await asyncio.sleep(5)
                continue
            # só reserva o que cabe agora: trabalho reservado e parado esperando vaga perderia a reserva e rodaria em dobro
            free = concurrency - running["all"]
            jobs = []
            if free > 0:
                if running["heavy"] < heavy_max:
                    jobs = await queue.lease(target="server", worker=WORKER_ID, limit=min(free, heavy_max - running["heavy"]),
                                             lease_seconds=300, project_caps=False, kinds=list(HEAVY_KINDS))
                left = free - len(jobs)
                if left > 0:
                    jobs += await queue.lease(target="server", worker=WORKER_ID, limit=left, lease_seconds=300, project_caps=False,
                                              exclude_kinds=list(HEAVY_KINDS))
            for j in jobs:
                running["all"] += 1
                if j["kind"] in HEAVY_KINDS:
                    running["heavy"] += 1
                asyncio.create_task(handle(j))
            if not jobs:
                await asyncio.wait_for(stop.wait(), timeout=1.0)
        except asyncio.TimeoutError:
            pass
        except Exception as e:  # noqa: BLE001
            log.exception("worker: %s", e)
            await asyncio.sleep(2)


async def scheduler_loop(stop: asyncio.Event) -> None:
    from testpilot.services import monitoring, schedules
    tick = 0
    while not stop.is_set():
        try:
            await license_manager.refresh()
            if license_manager.status == "active":
                await queue.reclaim_expired()
                await schedules.tick()
                if tick % 2 == 0:
                    await monitoring.evaluate_alerts()
                if tick % 120 == 0:
                    async with connection() as conn:
                        await conn.execute("SELECT core.ensure_partitions(3)")
                        await conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY run.mv_flaky_cases")
        except Exception as e:  # noqa: BLE001
            log.exception("agendador: %s", e)
        tick += 1
        try:
            await asyncio.wait_for(stop.wait(), timeout=30)
        except asyncio.TimeoutError:
            pass
