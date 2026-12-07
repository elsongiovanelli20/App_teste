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
    if "project_id" in kwargs:
        ctx.require_project(kwargs.get("project_id"))
    allowed = {p.name for p in cap.params}
    unknown = set(kwargs) - allowed
    if unknown:
        from testpilot.core.errors import AppError
        raise AppError("bad_arguments", f"Parâmetros desconhecidos: {', '.join(sorted(unknown))}", status=422)
    result = await cap.fn(ctx, **kwargs)
    if cap.mutates:
        await record(ctx, action=name, project_id=kwargs.get("project_id"),
                     details={k: v for k, v in kwargs.items() if k not in ("password", "token", "secret", "content", "code",
                                                                       "value", "content_base64")})
    return result
