"""Máquinas de execução, telemetria, agentes (aprovações), observabilidade, alertas e logs."""
from __future__ import annotations

from pathlib import Path

import shutil
from datetime import datetime, timezone

from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.licensing.manager import license_manager
from testpilot.security.auth import new_opaque_token, sha256


# ---------------- máquinas ----------------
@capability("machines.list", permission="executions.read")
async def machines_list(ctx: Ctx) -> list[dict]:
    """Máquinas de execução com status, capacidades e última telemetria."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT m.id, m.code, m.hostname, m.os, m.kind, m.pool, m.capabilities, m.cpu_cores, m.ram_gb, m.gpu, m.max_slots,
                      m.status, m.agent_version, m.last_heartbeat_at, mm.cpu, mm.ram, mm.gpu gpu_pct, mm.disk, mm.net_kbps, mm.temp_c, mm.active_slots
               FROM run.machines m LEFT JOIN LATERAL (SELECT * FROM obs.machine_metrics x WHERE x.machine_id=m.id ORDER BY ts DESC LIMIT 1) mm ON true
               ORDER BY m.code"""))


@capability("machines.enroll", permission="machines.manage", mutates=True)
async def machines_enroll(ctx: Ctx, code: str, hostname: str, kind: str = "web", pool: str = "default", max_slots: int = 2) -> dict:
    """Cadastra máquina de execução e devolve o token do runner (aparece uma única vez)."""
    async with connection() as conn:
        n = await conn.fetchval("SELECT count(*) FROM run.machines WHERE status <> 'disabled'")
    if n >= license_manager.limit("max_machines"):
        raise AppError("license_limit", f"Limite de {license_manager.limit('max_machines')} máquinas da licença atingido")
    token = new_opaque_token("tpm")
    async with connection() as conn:
        mid = await conn.fetchval("INSERT INTO run.machines (code, hostname, kind, pool, max_slots, token_hash) VALUES ($1,$2,$3,$4,$5,$6) RETURNING id",
                                  code, hostname, kind, pool, max_slots, sha256(token))
    # pasta de instalação = ...\app\backend\testpilot\services\monitoring.py → 4 níveis acima
    install_dir = Path(__file__).resolve().parents[4]
    script = install_dir / "scripts" / "install-runner.ps1"
    return {"id": mid, "code": code, "runner_token": token, "install_script": str(script),
            "install_cmd": f'powershell -ExecutionPolicy Bypass -File "{script}" -Token {token} -Slots {max_slots}'}


@capability("machines.set_status", permission="machines.manage", mutates=True)
async def machines_set_status(ctx: Ctx, machine_id: int, status: str) -> dict:
    """draining = termina o que está rodando e não pega novos · disabled = desliga."""
    if status not in ("online", "draining", "disabled"):
        raise AppError("bad_status", "Status inválido")
    async with connection() as conn:
        await conn.execute("UPDATE run.machines SET status=$2 WHERE id=$1", machine_id, status)
    return {"ok": True}


async def machine_from_token(token: str) -> dict:
    async with connection() as conn:
        m = await conn.fetchrow("SELECT * FROM run.machines WHERE token_hash=$1 AND status <> 'disabled'", sha256(token))
    if not m:
        from testpilot.core.errors import Unauthorized
        raise Unauthorized("invalid_runner", "Token do runner inválido")
    return dict(m)


async def heartbeat(machine: dict, body: dict) -> dict:
    mt = body.get("metrics", {})
    async with transaction() as conn:
        await conn.execute(
            """UPDATE run.machines SET hostname=$2, os=$3, capabilities=$4, cpu_cores=$5, ram_gb=$6, gpu=$7, agent_version=$8,
                   last_heartbeat_at=now(), status = CASE WHEN status IN ('draining','disabled') THEN status ELSE 'online' END WHERE id=$1""",
            machine["id"], body.get("hostname", machine["hostname"]), body.get("os"), body.get("capabilities", []), body.get("cpu_cores"),
            body.get("ram_gb"), body.get("gpu"), body.get("version"))
        await conn.execute("INSERT INTO obs.machine_metrics (machine_id, ts, cpu, ram, gpu, disk, net_kbps, temp_c, active_slots) "
                           "VALUES ($1, now(), $2,$3,$4,$5,$6,$7,$8)", machine["id"], mt.get("cpu"), mt.get("ram"), mt.get("gpu"),
                           mt.get("disk"), mt.get("net_kbps"), mt.get("temp_c"), body.get("active_slots", 0))
        abort = [r["id"] for r in await conn.fetch(
            """SELECT cr.id FROM run.case_runs cr JOIN run.executions e ON e.id=cr.execution_id
               WHERE cr.machine_id=$1 AND cr.status IN ('running','retrying','waiting_human') AND e.status='aborted'""", machine["id"])]
        decisions = rows(await conn.fetch(
            """SELECT a.id, a.session_id, a.case_run_id, a.kind, a.decision FROM agent.approvals a LEFT JOIN agent.sessions s ON s.id=a.session_id
               WHERE coalesce(s.machine_id, a.machine_id)=$1 AND a.decision IS NOT NULL AND a.decided_at > now() - interval '10 minutes'""", machine["id"]))
    return {"abort_case_runs": abort, "approvals": decisions, "license": license_manager.status}


# ---------------- agentes ----------------
@capability("agents.sessions", module="agents", permission="executions.read")
async def agents_sessions(ctx: Ctx, active_only: bool = False) -> list[dict]:
    """Sessões de agente (motor, provedor, status, tokens, custo)."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT s.*, m.code machine, e.code execution_code,
                      (SELECT count(*) FROM agent.approvals a WHERE a.session_id=s.id AND a.decision IS NULL) pending_approvals
               FROM agent.sessions s LEFT JOIN run.machines m ON m.id=s.machine_id LEFT JOIN run.executions e ON e.id=s.execution_id
               WHERE NOT $1 OR s.status IN ('starting','running','waiting_human','paused') ORDER BY s.started_at DESC LIMIT 100""", active_only))


@capability("agents.session_detail", module="agents", permission="executions.read")
async def agents_session_detail(ctx: Ctx, session_id: int) -> dict:
    """Raciocínio e ações do agente, com aprovações."""
    async with connection() as conn:
        s = row(await conn.fetchrow("SELECT * FROM agent.sessions WHERE id=$1", session_id))
        if not s:
            raise NotFound("session_not_found", "Sessão não encontrada")
        s["actions"] = rows(await conn.fetch("SELECT ord, kind, payload, created_at FROM agent.actions WHERE session_id=$1 ORDER BY ord", session_id))
        s["approvals"] = rows(await conn.fetch("SELECT * FROM agent.approvals WHERE session_id=$1 ORDER BY id", session_id))
    return s


@capability("agents.approvals_pending", permission="agents.approve")
async def agents_approvals_pending(ctx: Ctx) -> list[dict]:
    """Ações de agentes aguardando aprovação humana."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT a.id, a.session_id, a.kind, a.case_run_id, s.code session_code, a.action, a.reason, a.requested_at, m.code machine,
                      cr.case_code
               FROM agent.approvals a LEFT JOIN agent.sessions s ON s.id=a.session_id
               LEFT JOIN run.machines m ON m.id=coalesce(s.machine_id, a.machine_id) LEFT JOIN run.case_runs cr ON cr.id=a.case_run_id
               WHERE a.decision IS NULL ORDER BY a.requested_at"""))


@capability("agents.approve", permission="agents.approve", mutates=True)
async def agents_approve(ctx: Ctx, approval_id: int, decision: str) -> dict:
    """Permitir, negar ou pular uma ação pedida pelo agente. Para 'human_challenge' (CAPTCHA no app):
    resolva o desafio na tela da máquina de teste e responda allow para o teste continuar."""
    if decision not in ("allow", "deny", "skip"):
        raise AppError("bad_decision", "Use allow, deny ou skip")
    async with transaction() as conn:
        r = await conn.fetchrow("UPDATE agent.approvals SET decision=$2, decided_by=$3, decided_at=now() WHERE id=$1 AND decision IS NULL "
                                "RETURNING session_id, case_run_id", approval_id, decision, ctx.principal.user_id)
        if not r:
            raise NotFound("approval_not_found", "Aprovação não encontrada ou já decidida")
        if r["session_id"]:
            await conn.execute("UPDATE agent.sessions SET status='running' WHERE id=$1 AND status='waiting_human'", r["session_id"])
    return {"ok": True}


# ---------------- observabilidade ----------------
@capability("obs.health", module="observability", permission="observability.read")
async def obs_health(ctx: Ctx) -> dict:
    """Saúde da plataforma: banco, fila, workers/máquinas, provedores de IA, diretório raiz e licença."""
    from testpilot.services.admin import root_dir
    async with connection() as conn:
        db_ms = await conn.fetchval("SELECT extract(milliseconds FROM clock_timestamp() - now())")
        queue = row(await conn.fetchrow("SELECT count(*) FILTER (WHERE status='ready') ready, count(*) FILTER (WHERE status='leased') leased, "
                                        "count(*) FILTER (WHERE status='dead' AND finished_at > now() - interval '24 hours') dead_24h, "
                                        "extract(epoch FROM avg(now()-run_after) FILTER (WHERE status='ready'))::int avg_wait_s FROM run.jobs"))
        machines = row(await conn.fetchrow("SELECT count(*) total, count(*) FILTER (WHERE status='online' AND last_heartbeat_at > now() - interval '60 seconds') online "
                                           "FROM run.machines WHERE status <> 'disabled'"))
        ai = rows(await conn.fetch(
            """SELECT provider, count(*) calls, count(*) FILTER (WHERE NOT ok) errors,
                      percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) p95_ms
               FROM ai.calls WHERE created_at > now() - interval '24 hours' GROUP BY provider"""))
        db_size = await conn.fetchval("SELECT pg_size_pretty(pg_database_size(current_database()))")
    root = await root_dir()
    try:
        free = round(shutil.disk_usage(root).free / 1e9, 1)
    except OSError:
        free = None
    return {"database": {"ok": True, "size": db_size}, "queue": queue, "machines": machines, "ai": ai,
            "root_dir": {"path": str(root), "free_gb": free}, "license": license_manager.describe()}


@capability("obs.summary", module="observability", permission="observability.read")
async def obs_summary(ctx: Ctx, hours: int = 24, project_id: int | None = None) -> dict:
    """Indicadores do período: execuções, casos, taxa de sucesso, duração média, instáveis, custo de IA e série por hora."""
    async with connection() as conn:
        k = row(await conn.fetchrow(
            """SELECT count(DISTINCT e.id) executions, count(cr.id) cases,
                      round(avg((cr.status='passed')::int) FILTER (WHERE cr.status IN ('passed','failed','error')), 4) success_rate,
                      round(avg(extract(epoch FROM e.finished_at - e.started_at)))::int avg_duration_s
               FROM run.executions e LEFT JOIN run.case_runs cr ON cr.execution_id=e.id
               WHERE e.queued_at > now() - make_interval(hours => $1) AND ($2::bigint IS NULL OR e.project_id=$2)""", hours, project_id))
        series = rows(await conn.fetch(
            """SELECT date_trunc('hour', finished_at) h, count(*) FILTER (WHERE status='passed') passed,
                      count(*) FILTER (WHERE status IN ('failed','error')) failed
               FROM run.case_runs WHERE finished_at > now() - make_interval(hours => $1) AND ($2::bigint IS NULL OR project_id=$2)
               GROUP BY 1 ORDER BY 1""", hours, project_id))
        cost = row(await conn.fetchrow("SELECT coalesce(sum(cost_cents) FILTER (WHERE created_at > date_trunc('day', now())),0) today_cents, "
                                       "coalesce(sum(cost_cents) FILTER (WHERE created_at > date_trunc('month', now())),0) month_cents FROM ai.calls"))
        flaky = await conn.fetchval("SELECT count(*) FROM run.mv_flaky_cases WHERE ($1::bigint IS NULL OR project_id=$1)", project_id)
        by_provider = rows(await conn.fetch("SELECT provider, sum(tokens_in+tokens_out) tokens, sum(cost_cents) cost_cents, count(*) calls "
                                            "FROM ai.calls WHERE created_at > now() - make_interval(hours => $1) GROUP BY provider", hours))
    return {**k, "flaky": flaky, "ai_cost": cost, "hourly": series, "ai_by_provider": by_provider}


@capability("obs.flaky", module="observability", permission="observability.read")
async def obs_flaky(ctx: Ctx, project_id: int | None = None, refresh: bool = False) -> list[dict]:
    """Casos instáveis (alternam passou/falhou nas últimas 10 execuções)."""
    async with connection() as conn:
        if refresh:
            await conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY run.mv_flaky_cases")
        return rows(await conn.fetch("SELECT f.*, p.key project_key FROM run.mv_flaky_cases f JOIN core.projects p ON p.id=f.project_id "
                                     "WHERE ($1::bigint IS NULL OR f.project_id=$1) ORDER BY failures DESC", project_id))


@capability("obs.logs", module="observability", permission="observability.read")
async def obs_logs(ctx: Ctx, min_level: int = 20, component: str | None = None, execution_id: int | None = None,
                   contains: str | None = None, limit: int = 200) -> list[dict]:
    """Busca nos logs (nível, componente, execução, texto)."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT l.ts, l.level, l.component, e.code execution_code, l.case_run_id, m.code machine, l.message
               FROM obs.logs l LEFT JOIN run.executions e ON e.id=l.execution_id LEFT JOIN run.machines m ON m.id=l.machine_id
               WHERE l.ts > now() - interval '7 days' AND l.level >= $1 AND ($2::text IS NULL OR l.component=$2)
                 AND ($3::bigint IS NULL OR l.execution_id=$3) AND ($4::text IS NULL OR l.message ILIKE '%' || $4 || '%')
               ORDER BY l.ts DESC LIMIT $5""", min_level, component, execution_id, contains, min(limit, 2000)))


@capability("obs.trace", module="observability", permission="observability.read")
async def obs_trace(ctx: Ctx, execution_id: int) -> dict:
    """Linha do tempo da execução (casos e passos com início/duração) para o rastreamento."""
    async with connection() as conn:
        e = await conn.fetchrow("SELECT code, queued_at, started_at, finished_at FROM run.executions WHERE id=$1", execution_id)
        spans = rows(await conn.fetch(
            """SELECT cr.case_code name, 'case' kind, cr.status, cr.started_at start, cr.finished_at "end", m.code machine
               FROM run.case_runs cr LEFT JOIN run.machines m ON m.id=cr.machine_id WHERE cr.execution_id=$1 ORDER BY cr.started_at""", execution_id))
    return {"execution": dict(e) if e else None, "spans": spans}


@capability("obs.alerts", module="observability", permission="observability.read")
async def obs_alerts(ctx: Ctx, include_resolved: bool = False) -> list[dict]:
    """Alertas abertos (e resolvidos, se pedido)."""
    async with connection() as conn:
        return rows(await conn.fetch("SELECT a.*, r.severity, r.channels FROM obs.alerts a JOIN obs.alert_rules r ON r.code=a.rule_code "
                                     "WHERE $1 OR a.status <> 'resolved' ORDER BY a.opened_at DESC LIMIT 100", include_resolved))


async def evaluate_alerts() -> None:
    """Executado pelo agendador: abre/resolve alertas a partir das regras."""
    async with transaction() as conn:
        async def toggle(code: str, firing: bool, title: str, details: dict):
            if firing:
                new = await conn.fetchval("INSERT INTO obs.alerts (rule_code, title, details) VALUES ($1,$2,$3) "
                                          "ON CONFLICT (rule_code) WHERE status='open' DO NOTHING RETURNING id", code, title, details)
                if not new:   # alerta já aberto: o título e os números acompanham o valor atual (não ficam no da abertura)
                    await conn.execute("UPDATE obs.alerts SET title=$2, details=$3 WHERE rule_code=$1 AND status='open'", code, title, details)
                if new:
                    from testpilot.services.notify import emit
                    sev = await conn.fetchval("SELECT severity FROM obs.alert_rules WHERE code=$1", code)
                    await emit(conn, "alert_opened", project_id=None, title=f"Alerta: {title}", severity="bad" if sev in ("serious", "critical") else "warn",
                               facts={"Regra": code, "Gravidade": sev}, path="obs")
            else:
                await conn.execute("UPDATE obs.alerts SET status='resolved', resolved_at=now() WHERE rule_code=$1 AND status='open'", code)
        off = await conn.fetch("SELECT code FROM run.machines WHERE status='online' AND last_heartbeat_at < now() - interval '60 seconds'")
        await conn.execute("UPDATE run.machines SET status='offline' WHERE status='online' AND last_heartbeat_at < now() - interval '60 seconds'")
        await toggle("machine_offline", bool(off), "Máquina sem sinal: " + ", ".join(r["code"] for r in off), {"machines": [r["code"] for r in off]})
        sr = await conn.fetchval("SELECT avg((status='passed')::int) FROM run.case_runs WHERE finished_at > now() - interval '24 hours' "
                                 "AND status IN ('passed','failed','error')")
        await toggle("success_rate_low", sr is not None and sr < 0.95, f"Taxa de sucesso em 24 h: {round((sr or 0) * 100, 1)}%", {"rate": float(sr) if sr is not None else None})
        hot = await conn.fetch("SELECT m.code FROM run.machines m JOIN LATERAL (SELECT avg(cpu) c FROM obs.machine_metrics x WHERE x.machine_id=m.id "
                               "AND ts > now() - interval '5 minutes') a ON true WHERE a.c > 85")
        await toggle("machine_overload", bool(hot), "CPU alta: " + ", ".join(r["code"] for r in hot), {})
        lic = license_manager.describe()
        await toggle("license_expiring", lic["status"] == "active" and lic["days_left"] <= 30, f"Licença vence em {lic['days_left']} dias", {})


# ---------------- "por que está em atenção?" ----------------
ADVICE = {
    "TimeoutException": "a IA não respondeu dentro do prazo. Na IA local (Ollama na CPU) cada resposta leva 1-2 min: "
                        "use um modelo menor, uma máquina com GPU, ou um provedor em nuvem para as tarefas pesadas (Configurações → IA).",
    "ReadTimeout": "a IA não respondeu dentro do prazo (ver acima).",
    "ConnectError": "o endereço do provedor não respondeu: confira se o serviço (ex.: Ollama) está aberto e a URL em Configurações → IA.",
    "HTTPStatusError": "o provedor recusou o pedido: confira a chave no cofre, o nome do modelo e o limite da conta.",
    "loop": "o guardrail barrou o mesmo pedido repetido em pouco tempo (proteção contra laço e custo). Não é falha: é a proteção funcionando.",
    "orçamento": "o limite diário de tokens foi atingido; ajuste em Configurações → IA → controles.",
}


def _advice(msg: str) -> str:
    for k, v in ADVICE.items():
        if k.lower() in (msg or "").lower():
            return v
    return "veja a mensagem do erro; se repetir, teste a conexão em Configurações → IA."


ALERT_HELP = {
    "success_rate_low": ("A taxa de casos aprovados nas últimas 24 h está abaixo de 95%.",
                         "Abra a Triagem de falhas para ver as causas agrupadas: defeito do produto, manutenção do teste ou ambiente."),
    "machine_offline": ("Uma máquina de execução parou de enviar sinal há mais de 60 s.",
                        "Confira se o runner está aberto nessa máquina (Execução → Agentes e aprovações)."),
}


@capability("obs.explain", module="observability", permission="observability.read")
async def obs_explain(ctx: Ctx, kind: str, key: str, hours: int = 24) -> dict:
    """Detalha um cartão em atenção ou um alerta: motivo, números, ocorrências recentes e o que fazer."""
    async with connection() as conn:
        if kind == "ai":
            errs = rows(await conn.fetch(
                """SELECT created_at, task, model, coalesce(nullif(error,''), 'sem mensagem (provável tempo esgotado)') error, blocked IS NOT NULL AND blocked <> '' blocked
                   FROM ai.calls WHERE provider=$1 AND NOT ok AND created_at > now() - make_interval(hours => $2)
                   ORDER BY created_at DESC LIMIT 30""", key, hours))
            by: dict[str, dict] = {}
            for e in errs:
                k = (e["error"] or "").split(":")[0][:80]
                g = by.setdefault(k, {"cause": k, "count": 0, "tasks": set(), "sample": e["error"], "advice": _advice(e["error"])})
                g["count"] += 1
                g["tasks"].add(e["task"])
            groups = [{**g, "tasks": sorted(g["tasks"])} for g in sorted(by.values(), key=lambda x: -x["count"])]
            tot = await conn.fetchrow("SELECT count(*) calls, count(*) FILTER (WHERE NOT ok) errors FROM ai.calls "
                                      "WHERE provider=$1 AND created_at > now() - make_interval(hours => $2)", key, hours)
            what = ("Proteções da IA (guardrail) barraram chamadas: laço, orçamento ou conteúdo." if key == "guardrail"
                    else f"O provedor de IA “{key}” falhou em {tot['errors']} de {tot['calls']} chamadas nas últimas {hours} h. "
                         "Quando a IA falha, o Provixa.IA usa a lógica determinística — o teste continua, mas sem o parecer/diagnóstico da IA.")
            return {"title": f"IA · {key}", "what": what, "groups": groups, "recent": errs[:15]}
        if kind == "alert":
            a = row(await conn.fetchrow("SELECT a.*, r.severity, r.channels, r.description FROM obs.alerts a JOIN obs.alert_rules r ON r.code=a.rule_code WHERE a.id=$1",
                                        int(key)))
            if not a:
                raise NotFound("alert_not_found", "Alerta não encontrado")
            what, todo = ALERT_HELP.get(a["rule_code"], (a.get("description") or a["title"], "Veja os detalhes abaixo."))
            return {"title": a["title"], "what": what, "todo": todo, "alert": a,
                    "link": "#/triagem" if a["rule_code"] == "success_rate_low" else "#/agentes" if a["rule_code"] == "machine_offline" else None}
    raise NotFound("unknown_kind", "Tipo desconhecido")
