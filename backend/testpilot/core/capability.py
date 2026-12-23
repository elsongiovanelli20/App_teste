"""Registro único de capacidades do app.

Cada função de serviço decorada com @capability fica disponível, com as MESMAS regras, em:
  • REST  → POST /api/cap/<nome>   (e rotas REST amigáveis que chamam invoke())
  • MCP   → ferramenta MCP <nome com _>   (registrada automaticamente em testpilot.mcp.server)
Antes de executar: licença ativa → módulo liberado → permissão do usuário → escopo de projeto → auditoria.
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from testpilot.core.errors import Forbidden, NotFound
from testpilot.security.auth import Principal


@dataclass
class Ctx:
    principal: Principal
    request_id: str | None = None
    via: str = "rest"        # rest | mcp | worker | scheduler

    def require(self, perm: str) -> None:
        if not self.principal.can(perm):
            raise Forbidden("permission_denied", f"Permissão necessária: {perm}")

    def require_project(self, project_id: int | None) -> None:
        scope = self.principal.project_scope
        if project_id is not None and scope is not None and project_id not in scope:
            raise Forbidden("project_denied", "Sem acesso a este projeto")


@dataclass
class Capability:
    name: str
    fn: Callable[..., Awaitable[Any]]
    module: str
    permission: str | None
    description: str
    mutates: bool
    license_exempt: bool = False
    tags: list[str] = field(default_factory=list)

    @property
    def params(self) -> list[inspect.Parameter]:
        return [p for p in inspect.signature(self.fn, eval_str=True).parameters.values() if p.name != "ctx"]


REGISTRY: dict[str, Capability] = {}

# ---------- escopo de projeto ----------
# Usuários com perfil só em alguns projetos não podem tocar recursos de outros projetos passando o ID do recurso
# (plan_id, execution_id, artifact_id...). Cada parâmetro de ID é resolvido para o projeto dono antes da chamada.
# Valor NULL de projeto (ex.: agendamento "todos os projetos") só é permitido para quem tem escopo global.
_PROJECT_OF: dict[str, str] = {
    "plan_id": "SELECT project_id FROM plan.plans WHERE id=$1",
    "version_id": "SELECT p.project_id FROM plan.versions v JOIN plan.plans p ON p.id=v.plan_id WHERE v.id=$1",
    "version_a": "SELECT p.project_id FROM plan.versions v JOIN plan.plans p ON p.id=v.plan_id WHERE v.id=$1",
    "version_b": "SELECT p.project_id FROM plan.versions v JOIN plan.plans p ON p.id=v.plan_id WHERE v.id=$1",
    "artifact_id": "SELECT p.project_id FROM code.artifacts a JOIN plan.versions v ON v.id=a.version_id "
                   "JOIN plan.plans p ON p.id=v.plan_id WHERE a.id=$1",
    "execution_id": "SELECT project_id FROM run.executions WHERE id=$1",
    "case_run_id": "SELECT project_id FROM run.case_runs WHERE id=$1",
    "source_id": "SELECT project_id FROM kb.sources WHERE id=$1",
    "gap_id": "SELECT project_id FROM kb.gaps WHERE id=$1",
    "process_id": "SELECT project_id FROM kb.bpm_processes WHERE id=$1",
    "screen_id": "SELECT project_id FROM map.screens WHERE id=$1",
    "object_id": "SELECT project_id FROM map.objects WHERE id=$1",
    "map_run_id": "SELECT project_id FROM map.runs WHERE id=$1",
    "rule_id": "SELECT project_id FROM plan.acceptance_rules WHERE id=$1",
    "gate_id": "SELECT project_id FROM run.quality_gates WHERE id=$1",
    "schedule_id": "SELECT project_id FROM sched.schedules WHERE id=$1",
    "conflict_id": "SELECT s.project_id FROM sched.conflicts c JOIN sched.schedules s ON s.id=c.schedule_a WHERE c.id=$1",
    "approval_id": "SELECT e.project_id FROM agent.approvals a JOIN agent.sessions s ON s.id=a.session_id "
                   "JOIN run.executions e ON e.id=s.execution_id WHERE a.id=$1",
    "signature_id": "SELECT project_id FROM run.failure_signatures WHERE id=$1",
    "quarantine_id": "SELECT project_id FROM run.quarantine WHERE id=$1",
    "channel_id": "SELECT project_id FROM core.notification_channels WHERE id=$1",
    "area_id": "SELECT project_id FROM core.scope_areas WHERE id=$1",
    "environment_id": "SELECT project_id FROM core.environments WHERE id=$1",
}
# parâmetros com o mesmo nome mas outro significado em capacidades específicas
_PROJECT_OF_BY_CAP: dict[tuple[str, str], str] = {
    ("agents.session_detail", "session_id"): "SELECT e.project_id FROM agent.sessions s JOIN run.executions e "
                                             "ON e.id=s.execution_id WHERE s.id=$1",
    ("executions.get", "code"): "SELECT project_id FROM run.executions WHERE code=$1",
}
# capacidades que já filtram listas pelo escopo do usuário (podem ser chamadas sem project_id)
SCOPE_AWARE = {"projects.list", "executions.list", "plans.list", "reports.query", "evidence.list", "analytics.overview"}


async def _enforce_scope(cap: "Capability", ctx: Ctx, kwargs: dict[str, Any]) -> None:
    scope = ctx.principal.project_scope
    if scope is None or ctx.principal.kind == "system":
        return
    from testpilot.db.pool import connection
    names = {p.name for p in cap.params}
    if "project_id" in names:
        if kwargs.get("project_id") is None and cap.name not in SCOPE_AWARE:
            if len(scope) == 1:      # usuário de um projeto só: assume o projeto dele
                kwargs["project_id"] = next(iter(scope))
            else:
                raise Forbidden("project_required", "Escolha um projeto: seu acesso é restrito a projetos específicos")
        ctx.require_project(kwargs.get("project_id"))
    checks = [(n, _PROJECT_OF_BY_CAP.get((cap.name, n)) or _PROJECT_OF.get(n)) for n in names
              if kwargs.get(n) is not None and n != "project_id"]
    checks = [(n, sql) for n, sql in checks if sql]
    if not checks:
        return
    async with connection() as conn:
        for n, sql in checks:
            rec = await conn.fetchrow(sql, kwargs[n])
            if rec is None:
                continue                      # inexistente: a própria função responde 404
            pid = rec[0]
            if pid is None or pid not in scope:
                raise Forbidden("project_denied", "Sem acesso a este projeto")


def capability(name: str, *, module: str = "core", permission: str | None = None, mutates: bool = False,
               license_exempt: bool = False, description: str | None = None):
    def deco(fn):
        if name in REGISTRY:
            raise RuntimeError(f"Capacidade duplicada: {name}")
        REGISTRY[name] = Capability(name=name, fn=fn, module=module, permission=permission,
                                    description=(description or inspect.getdoc(fn) or name).strip(),
                                    mutates=mutates, license_exempt=license_exempt)
        return fn
    return deco


async def invoke(name: str, ctx: Ctx, /, **kwargs: Any) -> Any:
    from testpilot.licensing.manager import license_manager
    from testpilot.services.audit import record

    cap = REGISTRY.get(name)
    if not cap:
        raise NotFound("unknown_capability", f"Capacidade desconhecida: {name}")
    if not cap.license_exempt:
        license_manager.ensure_module(cap.module)
        if ctx.via == "mcp":
            license_manager.ensure_module("mcp")
    if cap.permission:
        ctx.require(cap.permission)
    allowed = {p.name for p in cap.params}
    unknown = set(kwargs) - allowed
    if unknown:
        from testpilot.core.errors import AppError
        raise AppError("bad_arguments", f"Parâmetros desconhecidos: {', '.join(sorted(unknown))}", status=422)
    await _enforce_scope(cap, ctx, kwargs)
    result = await cap.fn(ctx, **kwargs)
    if cap.mutates:
        await record(ctx, action=name, project_id=kwargs.get("project_id"),
                     details={k: v for k, v in kwargs.items() if k.lower() not in SENSITIVE_ARGS})
    return result


# nunca vão para a trilha de auditoria
SENSITIVE_ARGS = {"password", "new_password", "current_password", "token", "secret", "content", "code", "value",
                  "content_base64", "bpmn_xml", "api_key", "current_code", "temp_password", "answer"}
