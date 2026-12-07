"""Agendamentos: sugestão automática pela IA, edição pelo usuário, detecção/resolução de conflitos e disparo."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from croniter import croniter

from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.security.auth import SYSTEM

EDITABLE = ("name", "trigger_kind", "cron", "timezone", "event_filter", "run_once_at", "mode", "priority", "machine_pool",
            "max_parallel", "blackout", "on_failure", "test_types", "plan_id")


def next_run(cron: str | None, tz: str, after: datetime | None = None) -> datetime | None:
    if not cron:
        return None
    base = (after or datetime.now(timezone.utc)).astimezone(ZoneInfo(tz))
    return croniter(cron, base).get_next(datetime).astimezone(timezone.utc)


def _in_blackout(when: datetime, tz: str, blackout: list[dict]) -> bool:
    local = when.astimezone(ZoneInfo(tz))
    for b in blackout or []:
        days = b.get("days", "0-6")
        lo, _, hi = days.partition("-")
        dow = (local.isoweekday() % 7)  # 0=domingo
        if not (int(lo) <= dow <= int(hi or lo)):
            continue
        if b.get("from", "00:00") <= local.strftime("%H:%M") < b.get("to", "23:59"):
            return True
    return False


@capability("schedules.list", module="scheduler", permission="schedules.read")
async def schedules_list(ctx: Ctx, project_id: int | None = None) -> list[dict]:
    """Agendamentos de todos os projetos (ou de um) com próxima execução, origem e por que a IA sugeriu."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT s.*, p.key project_key, p.name project_name, pl.name plan_name, u.display_name edited_by_name,
                      (s.ai_suggestion IS NOT NULL AND s.edited_by IS NOT NULL) edited
               FROM sched.schedules s LEFT JOIN core.projects p ON p.id=s.project_id LEFT JOIN plan.plans pl ON pl.id=s.plan_id
               LEFT JOIN sec.users u ON u.id=s.edited_by
               WHERE ($1::bigint IS NULL OR s.project_id=$1 OR s.project_id IS NULL) ORDER BY s.next_run_at NULLS LAST, s.id""", project_id))


@capability("schedules.create", module="scheduler", permission="schedules.write", mutates=True)
async def schedules_create(ctx: Ctx, name: str, trigger_kind: str, project_id: int | None = None, plan_id: int | None = None,
                           cron: str | None = None, timezone_name: str = "America/Sao_Paulo", event_filter: dict | None = None,
                           mode: str = "script", priority: int = 50, machine_pool: str = "any", max_parallel: int = 1,
                           blackout: list[dict] | None = None, test_types: list[str] | None = None) -> dict:
    """Cria agendamento manual (origem: usuário)."""
    if cron and not croniter.is_valid(cron):
        raise AppError("bad_cron", "Expressão cron inválida")
    async with connection() as conn:
        sid = await conn.fetchval(
            """INSERT INTO sched.schedules (project_id, plan_id, name, trigger_kind, cron, timezone, event_filter, mode, priority, machine_pool,
                   max_parallel, blackout, test_types, origin, edited_by, next_run_at)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,'user',$14,$15) RETURNING id""",
            project_id, plan_id, name, trigger_kind, cron, timezone_name, event_filter or {}, mode, priority, machine_pool,
            max_parallel, blackout or [], test_types or [], ctx.principal.user_id, next_run(cron, timezone_name))
    await detect_conflicts()
    return {"id": sid}


@capability("schedules.update", module="scheduler", permission="schedules.write", mutates=True)
async def schedules_update(ctx: Ctx, schedule_id: int, changes: dict) -> dict:
    """Altera um agendamento (a IA respeita os valores alterados ao reorganizar a agenda)."""
    bad = set(changes) - set(EDITABLE)
    if bad:
        raise AppError("bad_fields", f"Campos não editáveis: {', '.join(sorted(bad))}")
    if changes.get("cron") and not croniter.is_valid(changes["cron"]):
        raise AppError("bad_cron", "Expressão cron inválida")
    async with transaction() as conn:
        s = await conn.fetchrow("SELECT * FROM sched.schedules WHERE id=$1 FOR UPDATE", schedule_id)
        if not s:
            raise NotFound("schedule_not_found", "Agendamento não encontrado")
        sets, args = [], [schedule_id]
        for k, v in changes.items():
            args.append(v)
            sets.append(f"{k} = ${len(args)}")
        args.append(ctx.principal.user_id)
        sets.append(f"edited_by = ${len(args)}")
        await conn.execute(f"UPDATE sched.schedules SET {', '.join(sets)} WHERE id=$1", *args)
        s2 = await conn.fetchrow("SELECT cron, timezone FROM sched.schedules WHERE id=$1", schedule_id)
        await conn.execute("UPDATE sched.schedules SET next_run_at=$2 WHERE id=$1", schedule_id, next_run(s2["cron"], s2["timezone"]))
    await detect_conflicts()
    async with connection() as conn:
        return row(await conn.fetchrow("SELECT * FROM sched.schedules WHERE id=$1", schedule_id))


@capability("schedules.restore_ai", module="scheduler", permission="schedules.write", mutates=True)
async def schedules_restore_ai(ctx: Ctx, schedule_id: int) -> dict:
    """Desfaz as alterações do usuário e volta para a sugestão original da IA."""
    async with transaction() as conn:
        s = await conn.fetchrow("SELECT ai_suggestion FROM sched.schedules WHERE id=$1", schedule_id)
        if not s or not s["ai_suggestion"]:
            raise AppError("no_ai_suggestion", "Este agendamento não foi criado pela IA")
        sug = s["ai_suggestion"]
        await conn.execute("""UPDATE sched.schedules SET cron=$2, mode=$3, priority=$4, machine_pool=$5, max_parallel=$6, blackout=$7,
                                  name=$8, edited_by=NULL WHERE id=$1""", schedule_id, sug.get("cron"), sug["mode"], sug["priority"],
                           sug["machine_pool"], sug["max_parallel"], sug.get("blackout", []), sug["name"])
        tz = await conn.fetchval("SELECT timezone FROM sched.schedules WHERE id=$1", schedule_id)
        await conn.execute("UPDATE sched.schedules SET next_run_at=$2 WHERE id=$1", schedule_id, next_run(sug.get("cron"), tz))
    return {"ok": True}


@capability("schedules.set_enabled", module="scheduler", permission="schedules.write", mutates=True)
async def schedules_set_enabled(ctx: Ctx, schedule_id: int, enabled: bool) -> dict:
    """Pausa ou reativa um agendamento."""
    async with connection() as conn:
        await conn.execute("UPDATE sched.schedules SET enabled=$2 WHERE id=$1", schedule_id, enabled)
    return {"ok": True}


@capability("schedules.run_now", module="scheduler", permission="executions.run")
async def schedules_run_now(ctx: Ctx, schedule_id: int) -> dict:
    """Dispara o agendamento agora."""
    return await fire(schedule_id, ctx=ctx, trigger_ref={"manual": True})


@capability("schedules.suggest", module="scheduler", permission="schedules.write", mutates=True)
async def schedules_suggest(ctx: Ctx, project_id: int | None = None) -> dict:
    """A IA cria a agenda a partir dos planos aprovados, do Git, do BPM e da duração das execuções anteriores."""
    created = []
    async with transaction() as conn:
        projects = await conn.fetch("SELECT id, key, name FROM core.projects WHERE archived_at IS NULL AND ($1::bigint IS NULL OR id=$1) ORDER BY id",
                                    project_id)
        for idx, p in enumerate(projects):
            plans = await conn.fetch("""SELECT pl.id, pl.name, pl.default_mode,
                                               (SELECT count(*) FROM plan.cases c WHERE c.version_id=pl.current_version_id) n_cases,
                                               (SELECT count(*) FROM plan.cases c WHERE c.version_id=pl.current_version_id AND 'smoke' = ANY(c.kinds)) n_smoke,
                                               (SELECT avg(extract(epoch FROM finished_at-started_at)) FROM run.executions e
                                                 WHERE e.plan_id=pl.id AND e.finished_at IS NOT NULL) avg_s
                                        FROM plan.plans pl WHERE pl.project_id=$1 AND pl.current_version_id IS NOT NULL""", p["id"])
            has_git = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM kb.git_repos WHERE project_id=$1)", p["id"])
            has_bpm = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM kb.bpm_processes WHERE project_id=$1)", p["id"])
            for pl in plans:
                minute = (idx * 25) % 60
                hour = 1 + (idx * 25) // 60
                dur = int(pl["avg_s"] or pl["n_cases"] * 20)
                sugs = [{"name": f"Regressão {pl['name']}", "trigger_kind": "cron", "cron": f"{minute} {hour} * * 1-5",
                         "mode": pl["default_mode"], "priority": 50, "machine_pool": "any", "max_parallel": 3 if pl["n_cases"] > 20 else 1,
                         "blackout": [{"days": "1-5", "from": "08:00", "to": "18:00"}],
                         "why": f"{pl['n_cases']} casos levam cerca de {max(1, dur // 60)} min. Madrugada em dia útil evita uso do ambiente "
                                f"pelo time; horário escalonado para não disputar máquinas com outros projetos."}]
                if pl["n_smoke"] and has_git:
                    sugs.append({"name": f"Smoke {pl['name']}", "trigger_kind": "push", "event_filter": {"branch": "develop"},
                                 "mode": "script", "priority": 80, "machine_pool": "any", "max_parallel": 2,
                                 "why": f"{pl['n_smoke']} casos smoke rodam rápido; executar a cada push dá retorno imediato ao desenvolvedor."})
                if has_git:
                    sugs.append({"name": f"Validação de PR · {pl['name']}", "trigger_kind": "pull_request", "event_filter": {},
                                 "mode": "script", "priority": 90, "machine_pool": "any", "max_parallel": 2,
                                 "why": "Roda os casos impactados pelo diff e publica o gate de qualidade no PR antes do merge."})
                if has_bpm:
                    sugs.append({"name": f"Processo BPM · {pl['name']}", "trigger_kind": "deploy_bpm", "event_filter": {},
                                 "mode": "hybrid", "priority": 85, "machine_pool": "any", "max_parallel": 2,
                                 "why": "Cada nova versão do processo precisa ter caminhos e tabelas de decisão validados."})
                for sg in sugs:
                    exists = await conn.fetchval("SELECT id FROM sched.schedules WHERE project_id=$1 AND name=$2", p["id"], sg["name"])
                    if exists:
                        continue
                    sug = {k: sg.get(k) for k in ("name", "cron", "mode", "priority", "machine_pool", "max_parallel", "blackout")}
                    sid = await conn.fetchval(
                        """INSERT INTO sched.schedules (project_id, plan_id, name, trigger_kind, cron, event_filter, mode, priority, machine_pool,
                               max_parallel, blackout, origin, ai_rationale, ai_suggestion, next_run_at)
                           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,'ai',$12,$13,$14) RETURNING id""",
                        p["id"], pl["id"], sg["name"], sg["trigger_kind"], sg.get("cron"), sg.get("event_filter", {}), sg["mode"], sg["priority"],
                        sg["machine_pool"], sg["max_parallel"], sg.get("blackout", []), sg["why"], sug,
                        next_run(sg.get("cron"), "America/Sao_Paulo"))
                    created.append({"id": sid, "name": sg["name"]})
    conflicts = await detect_conflicts()
    return {"created": created, "conflicts": conflicts}


async def detect_conflicts(hours: int = 72) -> list[dict]:
    """Simula as próximas horas: soma a demanda de máquinas por janela e aponta disputas e travas de ambiente."""
    now = datetime.now(timezone.utc)
    async with transaction() as conn:
        scheds = await conn.fetch("""SELECT s.id, s.name, s.cron, s.timezone, s.max_parallel, s.priority, s.project_id, s.edited_by,
                                            coalesce((SELECT avg(extract(epoch FROM e.finished_at-e.started_at)) FROM run.executions e
                                                      WHERE e.plan_id=s.plan_id AND e.finished_at IS NOT NULL), 900) dur
                                     FROM sched.schedules s WHERE s.enabled AND s.trigger_kind='cron'""")
        capacity = max(1, await conn.fetchval("SELECT coalesce(sum(max_slots),0) FROM run.machines WHERE status <> 'disabled' AND kind <> 'reserve'") or 1)
        occ = []
        for s in scheds:
            it = croniter(s["cron"], now.astimezone(ZoneInfo(s["timezone"])))
            while True:
                t = it.get_next(datetime).astimezone(timezone.utc)
                if t > now + timedelta(hours=hours):
                    break
                occ.append({"s": s, "start": t, "end": t + timedelta(seconds=float(s["dur"]))})
        found = []
        for i, a in enumerate(occ):
            for b in occ[i + 1:]:
                if a["s"]["id"] == b["s"]["id"] or a["start"] >= b["end"] or b["start"] >= a["end"]:
                    continue
                demand = a["s"]["max_parallel"] + b["s"]["max_parallel"]
                same_project = a["s"]["project_id"] == b["s"]["project_id"]
                if demand <= capacity and not same_project:
                    continue
                low, high = (a, b) if a["s"]["priority"] < b["s"]["priority"] else (b, a)
                if low["s"]["edited_by"] and not high["s"]["edited_by"]:
                    low, high = high, low   # não mexe no que o usuário definiu
                shift = int((high["end"] - low["start"]).total_seconds() // 60) + 5
                resource = "ambiente compartilhado" if same_project else f"capacidade ({capacity} vagas)"
                exists = await conn.fetchval("SELECT id FROM sched.conflicts WHERE status='open' AND schedule_a=$1 AND schedule_b=$2",
                                             high["s"]["id"], low["s"]["id"])
                if exists:
                    continue
                cid = await conn.fetchval(
                    "INSERT INTO sched.conflicts (schedule_a, schedule_b, resource, resolution) VALUES ($1,$2,$3,$4) RETURNING id",
                    high["s"]["id"], low["s"]["id"], resource,
                    {"action": "shift", "schedule_id": low["s"]["id"], "minutes": shift,
                     "message": f"“{low['s']['name']}” e “{high['s']['name']}” disputam {resource} às "
                                f"{low['start'].astimezone(ZoneInfo(low['s']['timezone'])):%H:%M}. Sugestão: mover “{low['s']['name']}” {shift} min."})
                found.append({"id": cid, "a": high["s"]["name"], "b": low["s"]["name"], "shift_minutes": shift})
    return found


@capability("schedules.conflicts", module="scheduler", permission="schedules.read")
async def schedules_conflicts(ctx: Ctx) -> list[dict]:
    """Conflitos de agenda abertos com a resolução proposta."""
    async with connection() as conn:
        return rows(await conn.fetch("SELECT c.*, a.name a_name, b.name b_name FROM sched.conflicts c JOIN sched.schedules a ON a.id=c.schedule_a "
                                     "JOIN sched.schedules b ON b.id=c.schedule_b WHERE c.status='open' ORDER BY c.detected_at DESC"))


@capability("schedules.resolve_conflict", module="scheduler", permission="schedules.write", mutates=True)
async def schedules_resolve_conflict(ctx: Ctx, conflict_id: int, action: str) -> dict:
    """accept = aplica a sugestão (desloca o horário) · parallel = mantém e deixa a fila ordenar · dismiss = ignora."""
    async with transaction() as conn:
        c = await conn.fetchrow("SELECT * FROM sched.conflicts WHERE id=$1 AND status='open' FOR UPDATE", conflict_id)
        if not c:
            raise NotFound("conflict_not_found", "Conflito não encontrado")
        if action == "accept":
            res = c["resolution"]
            s = await conn.fetchrow("SELECT cron, timezone FROM sched.schedules WHERE id=$1", res["schedule_id"])
            parts = s["cron"].split()
            if parts[0].isdigit() and parts[1].isdigit():
                total = int(parts[1]) * 60 + int(parts[0]) + int(res["minutes"])
                parts[0], parts[1] = str(total % 60), str((total // 60) % 24)
                cron = " ".join(parts)
                await conn.execute("UPDATE sched.schedules SET cron=$2, next_run_at=$3 WHERE id=$1", res["schedule_id"], cron,
                                   next_run(cron, s["timezone"]))
            status = "accepted"
        elif action in ("parallel", "dismiss"):
            status = "dismissed"
        else:
            raise AppError("bad_action", "Use accept, parallel ou dismiss")
        await conn.execute("UPDATE sched.conflicts SET status=$2 WHERE id=$1", conflict_id, status)
    return {"ok": True, "status": status}


@capability("schedules.timeline", module="scheduler", permission="schedules.read")
async def schedules_timeline(ctx: Ctx, hours: int = 24) -> list[dict]:
    """Ocupação prevista: próximas execuções por agendamento com início, fim estimado e projeto."""
    now = datetime.now(timezone.utc)
    out = []
    async with connection() as conn:
        scheds = await conn.fetch("""SELECT s.id, s.name, s.cron, s.timezone, s.max_parallel, p.key project_key, s.machine_pool,
                                            coalesce((SELECT avg(extract(epoch FROM e.finished_at-e.started_at)) FROM run.executions e
                                                      WHERE e.plan_id=s.plan_id AND e.finished_at IS NOT NULL), 900) dur
                                     FROM sched.schedules s LEFT JOIN core.projects p ON p.id=s.project_id WHERE s.enabled AND s.trigger_kind='cron'""")
    for s in scheds:
        it = croniter(s["cron"], now.astimezone(ZoneInfo(s["timezone"])))
        for _ in range(48):
            t = it.get_next(datetime).astimezone(timezone.utc)
            if t > now + timedelta(hours=hours):
                break
            out.append({"schedule_id": s["id"], "name": s["name"], "project_key": s["project_key"], "start": t.isoformat(),
                        "end": (t + timedelta(seconds=float(s["dur"]))).isoformat(), "parallel": s["max_parallel"]})
    return sorted(out, key=lambda x: x["start"])


async def fire(schedule_id: int, *, ctx: Ctx | None = None, trigger: str = "schedule", trigger_ref: dict | None = None) -> dict:
    from testpilot.services.executions import start_execution
    async with connection() as conn:
        s = await conn.fetchrow("SELECT * FROM sched.schedules WHERE id=$1", schedule_id)
    if not s or not s["plan_id"]:
        raise AppError("schedule_without_plan", "Agendamento sem plano associado")
    res = await start_execution(ctx or Ctx(principal=SYSTEM, via="scheduler"), plan_id=s["plan_id"], mode=s["mode"], trigger=trigger,
                                trigger_ref=trigger_ref or {}, priority=s["priority"], schedule_id=schedule_id)
    async with connection() as conn:
        await conn.execute("UPDATE sched.schedules SET last_run_at=now(), next_run_at=$2 WHERE id=$1", schedule_id,
                           next_run(s["cron"], s["timezone"]))
    return res


async def tick() -> list[dict]:
    """Chamado a cada 30 s pelo agendador: dispara o que venceu (respeitando horários bloqueados)."""
    fired = []
    async with connection() as conn:
        due = await conn.fetch("SELECT id, cron, timezone, blackout FROM sched.schedules WHERE enabled AND trigger_kind='cron' "
                               "AND next_run_at <= now() ORDER BY priority DESC")
    for s in due:
        now = datetime.now(timezone.utc)
        if _in_blackout(now, s["timezone"], s["blackout"]):
            async with connection() as conn:
                await conn.execute("UPDATE sched.schedules SET next_run_at=$2 WHERE id=$1", s["id"], next_run(s["cron"], s["timezone"]))
            continue
        try:
            fired.append(await fire(s["id"]))
        except Exception as e:  # noqa: BLE001
            async with connection() as conn:
                await conn.execute("INSERT INTO obs.logs (level, component, message) VALUES (40,'agendador',$1)", f"Agendamento {s['id']}: {e}")
                await conn.execute("UPDATE sched.schedules SET next_run_at=$2 WHERE id=$1", s["id"], next_run(s["cron"], s["timezone"]))
    return fired


async def on_event(kind: str, project_id: int, data: dict) -> list[dict]:
    """Eventos de Git (push/PR) e BPM (deploy) disparam os agendamentos correspondentes."""
    from testpilot.services.acceptance import evaluate_gate  # noqa: F401  (gate é avaliado no fim da execução)
    out = []
    async with connection() as conn:
        scheds = await conn.fetch("SELECT id, event_filter FROM sched.schedules WHERE enabled AND trigger_kind=$1 AND project_id=$2",
                                  kind, project_id)
    for s in scheds:
        f = s["event_filter"] or {}
        if f.get("branch") and f["branch"] != data.get("branch"):
            continue
        if f.get("process_key") and f["process_key"] != data.get("process_key"):
            continue
        out.append(await fire(s["id"], trigger=kind, trigger_ref=data))
    return out
