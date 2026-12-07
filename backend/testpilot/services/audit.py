from __future__ import annotations

import json
from typing import Any

from testpilot.db.pool import connection


def _jsonable(v: Any) -> Any:
    try:
        json.dumps(v)
        return v
    except TypeError:
        return str(v)


async def record(ctx, *, action: str, target_kind: str | None = None, target_id: Any = None,
                 project_id: int | None = None, details: dict | None = None, conn=None) -> None:
    p = ctx.principal
    args = (p.actor_kind, str(p.user_id or p.machine_id or p.display), action, target_kind,
            str(target_id) if target_id is not None else None, project_id, p.ip,
            {k: _jsonable(v) for k, v in (details or {}).items()})
    sql = ("INSERT INTO audit.events (actor_kind, actor_id, action, target_kind, target_id, project_id, ip, details) "
           "VALUES ($1,$2,$3,$4,$5,$6,$7::inet,$8)")
    if conn is not None:
        await conn.execute(sql, *args)
    else:
        async with connection() as c:
            await c.execute(sql, *args)
