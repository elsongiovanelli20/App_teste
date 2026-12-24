"""Fila de trabalhos sobre PostgreSQL (FOR UPDATE SKIP LOCKED) com travas de recurso e capacidades."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from testpilot.db.pool import connection, transaction


async def enqueue(conn, *, kind: str, target: str = "server", payload: dict | None = None, priority: int = 50,
                  project_id: int | None = None, execution_id: int | None = None, requires: list[str] | None = None,
                  locks: list[str] | None = None, max_attempts: int = 3, run_after: datetime | None = None) -> int:
    job_id = await conn.fetchval(
        """INSERT INTO run.jobs (kind, target, payload, priority, project_id, execution_id, requires, locks,
                                 max_attempts, run_after)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,COALESCE($10, now())) RETURNING id""",
        kind, target, payload or {}, priority, project_id, execution_id, requires or [], locks or [],
        max_attempts, run_after)
    await conn.execute("SELECT pg_notify('tp_jobs', $1)", target)
    return job_id


async def lease(*, target: str, worker: str, capabilities: list[str] | None = None, kinds: list[str] | None = None,
                limit: int = 1, lease_seconds: int = 120, project_caps: bool = True,
                exclude_kinds: list[str] | None = None) -> list[dict[str, Any]]:
    """Reserva até `limit` trabalhos prontos que a máquina consegue executar e cujas travas estão livres.
    Respeita o limite de máquinas por projeto (core.projects.max_machines)."""
    caps = capabilities or []
    out: list[dict[str, Any]] = []
    async with transaction() as conn:
        candidates = await conn.fetch(
            """SELECT j.* FROM run.jobs j
               WHERE j.status = 'ready' AND j.target = $1 AND j.run_after <= now()
                 AND j.requires <@ $2::text[]
                 AND ($3::text[] IS NULL OR j.kind = ANY($3))
                 AND ($4::text[] IS NULL OR NOT (j.kind = ANY($4)))
                 -- caso com pré-requisito ("depende de: CT-004") só sai depois que o pré-requisito terminou
                 AND NOT EXISTS (SELECT 1 FROM run.case_runs p
                                 WHERE j.payload ? 'after' AND p.id IN (SELECT (jsonb_array_elements_text(j.payload->'after'))::bigint)
                                   AND p.status NOT IN ('passed','failed','error','skipped','blocked','aborted'))
               ORDER BY j.priority DESC, j.run_after, j.id
               FOR UPDATE SKIP LOCKED
               LIMIT 25""", target, caps, kinds, exclude_kinds)
        until = datetime.now(timezone.utc) + timedelta(seconds=lease_seconds)
        for j in candidates:
            if len(out) >= limit:
                break
            if j["project_id"] and project_caps and target == "runner":
                busy = await conn.fetchval(
                    """SELECT count(DISTINCT leased_by) FROM run.jobs
                       WHERE status='leased' AND project_id=$1 AND target='runner' AND leased_by <> $2""",
                    j["project_id"], worker)
                cap = await conn.fetchval("SELECT max_machines FROM core.projects WHERE id=$1", j["project_id"])
                if cap is not None and busy >= cap:
                    continue
            holder = f"exec:{j['execution_id']}" if j["execution_id"] else f"job:{j['id']}"
            got_all = True
            for res in j["locks"]:
                ok = await conn.fetchval(
                    """INSERT INTO run.resource_locks (resource, holder, expires_at) VALUES ($1,$2,$3)
                       ON CONFLICT (resource) DO UPDATE SET holder = EXCLUDED.holder, expires_at = EXCLUDED.expires_at
                       WHERE run.resource_locks.expires_at < now() OR run.resource_locks.holder = EXCLUDED.holder
                       RETURNING true""", res, holder, until)
                if not ok:
                    got_all = False
                    break
            if not got_all:
                continue
            await conn.execute(
                "UPDATE run.jobs SET status='leased', leased_by=$2, leased_until=$3, attempts=attempts+1 WHERE id=$1",
                j["id"], worker, until)
            d = dict(j)
            d["attempts"] += 1
            out.append(d)
    return out


async def extend(job_id: int, worker: str, lease_seconds: int = 120) -> None:
    async with connection() as conn:
        until = datetime.now(timezone.utc) + timedelta(seconds=lease_seconds)
        await conn.execute("UPDATE run.jobs SET leased_until=$3 WHERE id=$1 AND leased_by=$2", job_id, worker, until)
        holder = await conn.fetchval("SELECT CASE WHEN execution_id IS NULL THEN 'job:' || id ELSE 'exec:' || execution_id END "
                                     "FROM run.jobs WHERE id=$1", job_id)
        await conn.execute("UPDATE run.resource_locks SET expires_at=greatest(expires_at,$2) WHERE holder=$1", holder, until)


async def complete(job_id: int, *, ok: bool, error: str | None = None, retry_in_s: int = 30) -> None:
    async with transaction() as conn:
        j = await conn.fetchrow("SELECT attempts, max_attempts, execution_id, locks FROM run.jobs WHERE id=$1 FOR UPDATE", job_id)
        if not j:
            return
        if ok:
            await conn.execute("UPDATE run.jobs SET status='done', finished_at=now(), last_error=NULL WHERE id=$1", job_id)
        elif j["attempts"] < j["max_attempts"]:
            await conn.execute("UPDATE run.jobs SET status='ready', leased_by=NULL, leased_until=NULL, last_error=$2,"
                               " run_after = now() + make_interval(secs => $3) WHERE id=$1", job_id, error, retry_in_s)
        else:
            await conn.execute("UPDATE run.jobs SET status='dead', finished_at=now(), last_error=$2 WHERE id=$1",
                               job_id, error)
            await _on_dead(conn, [job_id])
        await release_locks(conn, job_id, j["execution_id"])


async def _on_dead(conn, ids: list[int]) -> None:
    """Trabalho desistido não pode deixar a tela esperando para sempre: a fonte cuja leitura morreu vira erro visível."""
    if not ids:
        return
    await conn.execute(
        """UPDATE kb.sources s SET status='error',
                  error='A leitura não terminou depois de ' || j.attempts || ' tentativa(s) (' || left(coalesce(j.last_error,''),200)
                        || '). Envie a fonte de novo para reprocessar.'
           FROM run.jobs j
           WHERE j.id = ANY($1::bigint[]) AND j.kind='ingest_source' AND j.status='dead'
             AND s.id = (j.payload->>'source_id')::bigint AND s.status IN ('pending','processing')""", ids)


async def reclaim_expired() -> int:
    """Trabalhos cujo runner sumiu voltam para a fila."""
    async with transaction() as conn:
        r = await conn.fetch("""UPDATE run.jobs SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'ready' END,
                                    leased_by=NULL, leased_until=NULL, last_error='lease expirado'
                                WHERE status='leased' AND leased_until < now() RETURNING id, status""")
        await _on_dead(conn, [x["id"] for x in r if x["status"] == "dead"])
        await conn.execute("DELETE FROM run.resource_locks WHERE expires_at < now()")
        return len(r)


async def release_own(worker: str) -> int:
    """No início do processo: o que ainda está reservado em nome deste worker ficou órfão (reinício/atualização).
    Volta para a fila na hora, sem esperar a reserva vencer e sem gastar uma tentativa."""
    async with transaction() as conn:
        r = await conn.fetch("""UPDATE run.jobs SET status='ready', leased_by=NULL, leased_until=NULL,
                                    attempts=greatest(attempts-1, 0), last_error='retomado após reinício do servidor'
                                WHERE status='leased' AND leased_by=$1 RETURNING id, execution_id""", worker)
        for j in r:
            await conn.execute("DELETE FROM run.resource_locks WHERE holder=$1", f"job:{j['id']}")
        return len(r)


async def release_locks(conn, job_id: int, execution_id: int | None) -> None:
    """Libera travas quando não há mais trabalhos ativos do mesmo dono."""
    if execution_id is None:
        await conn.execute("DELETE FROM run.resource_locks WHERE holder=$1", f"job:{job_id}")
        return
    still = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM run.jobs WHERE execution_id=$1 AND id<>$2 "
                                "AND status IN ('leased','ready') AND locks <> '{}')", execution_id, job_id)
    if not still:
        await conn.execute("DELETE FROM run.resource_locks WHERE holder=$1", f"exec:{execution_id}")
