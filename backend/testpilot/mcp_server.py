"""Servidor MCP: TODAS as capacidades do app viram ferramentas MCP automaticamente.

Autenticação: header `Authorization: Bearer tpk_...` (token de API criado em api_tokens.create).
As mesmas verificações da REST se aplicam: licença ativa + módulo "mcp" + módulo da capacidade + permissão + escopo.
Endpoint: http://<servidor>:8470/mcp/ (transporte Streamable HTTP, sem estado).
"""
from __future__ import annotations

import inspect
import json
from typing import Any

from mcp.server.mcpserver import Context, MCPServer

from testpilot.core.capability import REGISTRY, Capability, Ctx, invoke
from testpilot.core.errors import AppError

INSTRUCTIONS = (
    "Orqion Provixa: testes de sistemas com IA (on-premise). Fluxo típico: projects_list → sources_add_text/sources_upload → "
    "plans_generate → plans_get → plans_approve → code_generate → executions_start → executions_live/executions_get → "
    "verdicts_list/verdicts_contest → gates_evaluate. Agenda: schedules_suggest/schedules_list/schedules_update. "
    "Todas as ferramentas exigem token de API e respeitam a licença e as permissões do usuário do token."
)


def _tool_for(cap: Capability):
    async def tool(**kwargs: Any) -> Any:
        mcp_ctx: Context = kwargs.pop("mcp_ctx")
        from testpilot.app import jsonable, principal_from_header
        req = mcp_ctx.request_context.request if mcp_ctx and mcp_ctx.request_context else None
        if req is None:
            raise AppError("no_http_request", "Use o transporte HTTP do MCP")
        try:
            principal = await principal_from_header(req.headers.get("authorization"), req.client.host if req.client else None)
            if "auth.mfa_pending" in principal.permissions:
                raise AppError("mfa_required", "Use um token de API para o MCP")
            res = await invoke(cap.name, Ctx(principal=principal, via="mcp"),
                               **{k: v for k, v in kwargs.items() if v is not None or _required(cap, k)})
            return jsonable(res)
        except AppError as e:
            # Erro de negócio vira resultado legível pelo modelo (e não exceção opaca)
            return {"ok": False, **jsonable(e.to_dict())}

    params = [p.replace(kind=inspect.Parameter.KEYWORD_ONLY) for p in cap.params]
    params.append(inspect.Parameter("mcp_ctx", inspect.Parameter.KEYWORD_ONLY, annotation=Context))
    tool.__signature__ = inspect.Signature(params, return_annotation=Any)
    tool.__annotations__ = {p.name: p.annotation for p in params} | {"return": Any}
    tool.__name__ = cap.name.replace(".", "_")
    tool.__doc__ = cap.description
    return tool


def _required(cap: Capability, name: str) -> bool:
    p = next((x for x in cap.params if x.name == name), None)
    return p is not None and p.default is inspect.Parameter.empty


def build_mcp() -> MCPServer:
    from testpilot import services  # noqa: F401

    mcp = MCPServer(name="testpilot", title="Orqion Provixa", instructions=INSTRUCTIONS, version="1.3.1")
    for cap in REGISTRY.values():
        mcp.add_tool(_tool_for(cap), name=cap.name.replace(".", "_"), description=cap.description,
                     structured_output=False)
    return mcp
