"""Aplicação FastAPI: REST (/api), MCP (/mcp), runners (/api/runner), webhooks (/api/hooks) e o frontend (/)."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from testpilot import services  # noqa: F401  (registra as capacidades)
from testpilot.config import get_settings
from testpilot.core.capability import REGISTRY, Ctx, invoke
from testpilot.core.errors import AppError, Forbidden, Unauthorized
from testpilot.db.pool import close_pool, connection, init_pool
from testpilot.licensing.manager import license_manager
from testpilot.security.auth import Principal
from testpilot.services import identity

log = logging.getLogger("testpilot")


def jsonable(v: Any) -> Any:
    return json.loads(json.dumps(v, default=_default, ensure_ascii=False))


def _default(o):
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    if isinstance(o, (uuid.UUID, Path)):
        return str(o)
    if isinstance(o, Decimal):
        return float(o)
    if isinstance(o, (bytes, memoryview)):
        return bytes(o).hex()
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    return str(o)


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def principal_from_header(authorization: str | None, ip: str | None) -> Principal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise Unauthorized("missing_token", "Autenticação necessária")
    token = authorization.split(" ", 1)[1].strip()
    if token.startswith("tpk_"):
        return await identity.principal_from_api_token(token, ip)
    return await identity.principal_from_access(token, ip)


async def current_principal(request: Request, authorization: str | None = Header(default=None)) -> Principal:
    p = await principal_from_header(authorization, client_ip(request))
    if "auth.mfa_pending" in p.permissions and not request.url.path.startswith("/api/auth/"):
        raise Unauthorized("mfa_required", "Confirme o código de verificação em duas etapas")
    return p


def create_app(*, start_background: bool = True) -> FastAPI:
    s = get_settings()
    from testpilot.mcp_server import build_mcp
    mcp = build_mcp()
    mcp_app = mcp.streamable_http_app(streamable_http_path="/", stateless_http=True, json_response=True, host="0.0.0.0")

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        await init_pool(s.database_url, s.db_pool_min, s.db_pool_max)
        license_manager.configure(s.license_public_key)
        await license_manager.refresh()
        stop = asyncio.Event()
        tasks = []
        if start_background:
            from testpilot.background import scheduler_loop, worker_loop
            tasks = [asyncio.create_task(worker_loop(stop)), asyncio.create_task(scheduler_loop(stop))]
        async with mcp.session_manager.run():
            yield
        stop.set()
        for t in tasks:
            t.cancel()
        await close_pool()

    app = FastAPI(title="Orqion Qortex", version="1.0.0", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")

    @app.exception_handler(AppError)
    async def app_error(_: Request, e: AppError):
        return JSONResponse(jsonable(e.to_dict()), status_code=e.status)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        await license_manager.maybe_refresh(s.license_check_seconds)
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-License-Status"] = license_manager.status
        return resp

    # ---------- públicos ----------
    @app.get("/api/health")
    async def health():
        async with connection() as conn:
            await conn.fetchval("SELECT 1")
        return {"ok": True, "license": license_manager.status, "version": "1.0.0"}

    @app.get("/api/public/bootstrap")
    async def bootstrap():
        """O que a tela inicial precisa saber antes do login: setup pendente e estado da licença."""
        d = license_manager.describe()
        return jsonable({"needs_setup": await identity.needs_setup(), "license": {k: d[k] for k in
                         ("status", "reason", "installation_code", "customer", "valid_until", "days_left", "modules")}})

    @app.post("/api/setup/admin")
    async def setup_admin(body: dict):
        uid = await identity.bootstrap_admin(body["email"], body["password"], body.get("name", "Administrador"))
        return {"user_id": uid}

    @app.post("/api/setup/license")
    async def setup_license(body: dict):
        """Ativação inicial (antes de existir usuário) — depois disso só administradores instalam chaves."""
        if not await identity.needs_setup() and license_manager.status == "active":
            raise Forbidden("use_admin", "Use a tela de licença com um administrador")
        if not await identity.needs_setup():
            raise Forbidden("use_admin", "Entre como administrador para inserir a nova chave")
        return jsonable(await license_manager.install(body["token"], None))

    # ---------- autenticação ----------
    @app.post("/api/auth/login")
    async def login(body: dict, request: Request):
        return await identity.login(body["email"], body["password"], client_ip(request), request.headers.get("user-agent"))

    @app.post("/api/auth/mfa")
    async def mfa(body: dict, p: Principal = Depends(current_principal)):
        return await identity.verify_mfa(p, body["code"])

    @app.post("/api/auth/refresh")
    async def refresh(body: dict):
        return await identity.refresh_session(body["refresh_token"])

    @app.post("/api/auth/logout")
    async def logout(p: Principal = Depends(current_principal)):
        await identity.logout(p)
        return {"ok": True}

    # ---------- capacidades (mesmas do MCP) ----------
    @app.get("/api/cap")
    async def list_caps(p: Principal = Depends(current_principal)):
        mods = license_manager.current.claims.modules if license_manager.current else []
        return [{"name": c.name, "module": c.module, "permission": c.permission, "description": c.description,
                 "allowed": (c.permission is None or p.can(c.permission)) and (c.license_exempt or c.module in mods),
                 "params": [{"name": x.name, "required": x.default is x.empty, "type": str(x.annotation)} for x in c.params]}
                for c in REGISTRY.values()]

    @app.post("/api/cap/{name}")
    async def call_cap(name: str, request: Request, p: Principal = Depends(current_principal)):
        body = await request.json() if (await request.body()) else {}
        return jsonable(await invoke(name, Ctx(principal=p, request_id=request.headers.get("x-request-id")), **body))

    @app.post("/api/sources/upload")
    async def upload(project_id: int = Form(...), kind: str | None = Form(None), confidential: bool = Form(False),
                     file: UploadFile = File(...), p: Principal = Depends(current_principal)):
        from testpilot.services.knowledge import add_source_bytes
        license_manager.ensure_active()
        ctx = Ctx(principal=p)
        ctx.require("sources.write")
        ctx.require_project(project_id)
        return jsonable(await add_source_bytes(ctx, project_id, file.filename or "arquivo", await file.read(), kind, None, confidential))

    @app.get("/api/files")
    async def get_file(path: str, p: Principal = Depends(current_principal)):
        """Evidências e relatórios — só dentro do diretório raiz."""
        from testpilot.services.admin import root_dir
        license_manager.ensure_active()
        Ctx(principal=p).require("executions.read")
        root = (await root_dir()).resolve()
        f = Path(path).resolve()
        if root not in f.parents or not f.is_file():
            raise Forbidden("path_denied", "Arquivo fora do diretório raiz")
        return FileResponse(f)

    # ---------- runners ----------
    async def runner(x_runner_token: str | None = Header(default=None)) -> dict:
        from testpilot.services.monitoring import machine_from_token
        if not x_runner_token:
            raise Unauthorized("missing_runner_token", "Token do runner ausente")
        return await machine_from_token(x_runner_token)

    @app.post("/api/runner/heartbeat")
    async def runner_heartbeat(body: dict, m: dict = Depends(runner)):
        from testpilot.services.monitoring import heartbeat
        return jsonable(await heartbeat(m, body))

    @app.post("/api/runner/lease")
    async def runner_lease(body: dict, m: dict = Depends(runner)):
        from testpilot.core import queue
        if license_manager.status != "active" or m["status"] == "draining":
            return {"jobs": [], "license": license_manager.status}
        jobs = await queue.lease(target="runner", worker=m["code"], capabilities=m["capabilities"],
                                 limit=max(0, int(body.get("slots", 1))), lease_seconds=s.runner_lease_seconds)
        for j in jobs:
            if j["payload"].get("mode") == "agent":
                license_manager.ensure_module("agents")
        return jsonable({"jobs": [{"id": j["id"], "kind": j["kind"], "attempt": j["attempts"], **j["payload"],
                                   "modules": license_manager.current.claims.modules} for j in jobs]})

    @app.post("/api/runner/jobs/{job_id}/extend")
    async def runner_extend(job_id: int, m: dict = Depends(runner)):
        from testpilot.core import queue
        await queue.extend(job_id, m["code"], s.runner_lease_seconds)
        return {"ok": True}

    @app.post("/api/runner/jobs/{job_id}/done")
    async def runner_done(job_id: int, body: dict, m: dict = Depends(runner)):
        from testpilot.core import queue
        await queue.complete(job_id, ok=bool(body.get("ok")), error=body.get("error"))
        return {"ok": True}

    @app.post("/api/runner/events")
    async def runner_events(body: dict, m: dict = Depends(runner)):
        from testpilot.services.executions import handle_runner_event
        out = [await handle_runner_event(m["id"], ev) for ev in body.get("events", [])]
        return jsonable({"ok": True, "results": out})

    @app.get("/api/runner/artifact/{artifact_id}.zip")
    async def runner_artifact(artifact_id: int, m: dict = Depends(runner)):
        from testpilot.services.codegen import artifact_zip
        return Response(await artifact_zip(artifact_id), media_type="application/zip")

    @app.post("/api/runner/evidence")
    async def runner_evidence(case_run_id: int = Form(...), kind: str = Form(...), name: str = Form(...),
                              file: UploadFile = File(...), m: dict = Depends(runner)):
        from testpilot.services.executions import handle_runner_event
        async with connection() as conn:
            r = await conn.fetchrow("SELECT e.root_path, cr.case_code FROM run.case_runs cr JOIN run.executions e ON e.id=cr.execution_id "
                                    "WHERE cr.id=$1", case_run_id)
        sub = "logs" if kind in ("log", "har", "trace") else "evidencias"
        dest = Path(r["root_path"]) / sub / r["case_code"] / Path(name).name
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = await file.read()
        dest.write_bytes(data)
        await handle_runner_event(m["id"], {"type": "evidence", "case_run_id": case_run_id, "kind": kind, "path": str(dest),
                                            "size_bytes": len(data)})
        return {"path": str(dest)}

    @app.post("/api/runner/map_result")
    async def runner_map_result(body: dict, m: dict = Depends(runner)):
        from testpilot.services.mapping import store_live_result
        async with connection() as conn:
            pid = await conn.fetchval("SELECT project_id FROM map.runs WHERE id=$1", body["map_run_id"])
        return await store_live_result(pid, body["map_run_id"], body.get("pages", []))

    @app.post("/api/runner/ai_plan")
    async def runner_ai_plan(body: dict, m: dict = Depends(runner)):
        """O agente pergunta a próxima ação à IA configurada para a tarefa 'agent' (chaves ficam só no servidor)."""
        from testpilot.ai.providers import complete, extract_json
        license_manager.ensure_module("agents")
        system = ('Você controla um navegador para executar um passo de teste. Responda só JSON '
                  '{"tool":"open|click|fill|select|expect_text|wait","args":[...]} ou {"tool":null} se impossível.')
        res = await complete("agent", system, json.dumps(body, ensure_ascii=False)[:12000])
        if not res:
            return {"action": None, "provider": "heuristico"}
        try:
            a = extract_json(res.text)
            return {"action": a if a.get("tool") else None, "provider": res.provider}
        except Exception:  # noqa: BLE001
            return {"action": None, "provider": res.provider}

    @app.post("/api/runner/secret")
    async def runner_secret(body: dict, m: dict = Depends(runner)):
        """Credencial do ambiente, entregue só para um trabalho que esta máquina está executando."""
        from testpilot.services.admin import secret_value
        async with connection() as conn:
            ok = await conn.fetchval("SELECT 1 FROM run.jobs WHERE id=$1 AND leased_by=$2 AND status='leased' "
                                     "AND $3 IN ((payload->>'credential_secret_id')::bigint, (payload->>'bypass_secret_id')::bigint)",
                                     body["job_id"], m["code"], body["secret_id"])
            if not ok:
                raise Forbidden("secret_denied", "Credencial não pertence a um trabalho desta máquina")
            return {"value": await secret_value(conn, body["secret_id"])}

    # ---------- webhooks (Git e BPM) ----------
    @app.post("/api/hooks/{source}/{project_key}")
    async def hooks(source: str, project_key: str, request: Request):
        from testpilot.services.schedules import on_event
        raw = await request.body()
        async with connection() as conn:
            proj = await conn.fetchrow("SELECT id FROM core.projects WHERE key=$1", project_key.upper())
            secret = await conn.fetchval("SELECT s.ref FROM kb.git_repos g JOIN sec.secrets s ON s.id=g.webhook_secret_id WHERE g.project_id=$1",
                                         proj["id"]) if proj else None
            from testpilot.services.admin import secret_value
            key = await secret_value(conn, ref=secret) if secret else None
        if not proj:
            raise AppError("project_not_found", "Projeto não encontrado", status=404)
        license_manager.ensure_module("ci_cd")
        sig = request.headers.get("x-hub-signature-256") or request.headers.get("x-testpilot-signature") or ""
        if key and not hmac.compare_digest(sig, "sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()):
            raise Unauthorized("bad_signature", "Assinatura do webhook inválida")
        body = json.loads(raw or b"{}")
        if source == "git":
            if "pull_request" in body:
                pr = body["pull_request"]
                kind, data = "pull_request", {"pr": body.get("number") or pr.get("number"), "branch": pr.get("head", {}).get("ref"),
                                              "story": body.get("story"), "title": pr.get("title")}
            else:
                kind, data = "push", {"branch": (body.get("ref") or "").split("/")[-1], "commit": body.get("after"),
                                      "files": sorted({f for c in body.get("commits", []) for f in c.get("modified", []) + c.get("added", [])})}
        elif source == "bpm":
            kind, data = "deploy_bpm", {"process_key": body.get("process_key"), "version": body.get("version")}
        else:
            raise AppError("bad_source", "Origem do webhook inválida")
        fired = await on_event(kind, proj["id"], data)
        return jsonable({"event": kind, "executions": fired})

    @app.get("/api/reports/export")
    async def export_report(request: Request, kind: str, format: str = "csv", date_from: str | None = None, date_to: str | None = None,
                            last_days: int | None = 30, project_id: int | None = None, plan_id: int | None = None,
                            filter_value: str | None = None, p: Principal = Depends(current_principal)):
        """Exporta relatórios filtrados (CSV, XLSX, JSON, HTML). Mesma regra de licença/permissão das demais funções."""
        from testpilot.services.audit import record
        from testpilot.services.reports import render, run_report
        license_manager.ensure_active()
        ctx = Ctx(principal=p)
        rep = await run_report(ctx, kind, date_from=date_from, date_to=date_to, last_days=last_days, project_id=project_id,
                               plan_id=plan_id, filter_value=filter_value)
        data, mime, name = render(rep, format)
        await record(ctx, action="reports.exported", target_kind="report", target_id=kind, project_id=project_id,
                     details={"format": format, "rows": rep["count"], "from": rep["from"], "to": rep["to"]})
        return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/executions/{code}/report.html", response_class=HTMLResponse)
    async def report(code: str, p: Principal = Depends(current_principal)):
        Ctx(principal=p).require("executions.read")
        async with connection() as conn:
            root = await conn.fetchval("SELECT root_path FROM run.executions WHERE code=$1", code)
        f = Path(root or "") / "relatorios" / "relatorio.html"
        if not f.exists():
            raise AppError("report_not_ready", "Relatório ainda não gerado", status=404)
        return HTMLResponse(f.read_text(encoding="utf-8"))

    # ---------- MCP ----------
    app.mount("/mcp", mcp_app)

    # ---------- frontend ----------
    web = s.web_dir or Path(__file__).parent / "web"
    if (web / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=web / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa(full_path: str):
            f = web / full_path
            if full_path and f.is_file() and web in f.resolve().parents:
                return FileResponse(f)
            return FileResponse(web / "index.html")
    return app
