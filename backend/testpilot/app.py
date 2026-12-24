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
from testpilot.db.pool import close_pool, connection, init_pool, init_pool_waiting
from testpilot.licensing.manager import license_manager
from testpilot.security.auth import Principal
from testpilot.security.ratelimit import hook_limiter, login_limiter, mfa_limiter, setup_limiter
from testpilot.services import identity

log = logging.getLogger("testpilot")
VERSION = "1.4.0"
MAX_UPLOAD_BYTES = 200 * 1024 * 1024          # fontes (documentos, vídeos curtos)
MAX_EVIDENCE_BYTES = 300 * 1024 * 1024        # evidências do runner (vídeo/trace)
EVIDENCE_KINDS = {"screenshot", "video", "log", "har", "trace", "dom", "json", "other", "a11y", "perf", "network", "console", "api", "security", "ux"}

# CSP da interface: só scripts do próprio servidor; estilos inline do React; imagens de evidência via blob/data.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self' blob:; connect-src 'self'; font-src 'self' data:; object-src 'none'; base-uri 'none'; "
       # visualizador interno: logs, Word, Excel e PDF abrem num iframe blob: com sandbox (sem frame-src o
       # default-src bloqueava e o navegador mostrava o símbolo de "proibido")
       "frame-src 'self' blob:; form-action 'self'; frame-ancestors 'none'")
# HTML gerado a partir de dados de teste (relatórios, evidências): isolado em origem opaca, sem scripts
SANDBOX_CSP = "sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'"
# Trace Viewer do Playwright: aplicação estática com service worker e iframes das capturas de DOM (mesma origem).
# Scripts das telas capturadas são removidos pelo próprio Trace Viewer; aqui só scripts do servidor ('self').
TRACE_CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
             "img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self' data:; connect-src 'self' blob: data:; "
             "frame-src 'self' blob:; frame-ancestors 'self'; object-src 'none'; base-uri 'none'; form-action 'none'")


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
    path = request.url.path
    if "auth.mfa_pending" in p.permissions and not path.startswith("/api/auth/"):
        raise Unauthorized("mfa_required", "Confirme o código de verificação em duas etapas")
    if "auth.password_change" in p.permissions and not (
            path.startswith("/api/auth/") or path.removeprefix("/api/cap/") in identity.PASSWORD_CHANGE_ALLOWED):
        raise Unauthorized("password_change_required", "Troque a senha temporária para continuar")
    if "auth.mfa_enroll" in p.permissions and not (
            path.startswith("/api/auth/") or path.removeprefix("/api/cap/") in identity.MFA_ENROLL_ALLOWED):
        raise Unauthorized("mfa_setup_required", "A política de segurança exige configurar a verificação em duas etapas")
    return p


def _is_loopback(ip: str | None) -> bool:
    import ipaddress
    try:
        return bool(ip) and ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def require_setup_origin(request: Request) -> None:
    """A configuração inicial (licença e 1º administrador) só pode ser feita no próprio servidor, ou com o
    TP_SETUP_TOKEN mostrado pelo instalador. Evita que alguém na rede "ganhe a corrida" e vire administrador."""
    import os
    ip = client_ip(request)
    setup_limiter.hit(ip or "?")
    if _is_loopback(ip):
        return
    expected = os.environ.get("TP_SETUP_TOKEN", "")
    given = request.headers.get("x-setup-token", "")
    if expected and hmac.compare_digest(expected, given):
        return
    raise Forbidden("setup_local_only", "A configuração inicial só pode ser feita no próprio servidor (http://localhost:8470)")


def _body_dict(body: Any) -> dict:
    if not isinstance(body, dict):
        raise AppError("bad_body", "Envie um objeto JSON", status=422)
    return body


def _need(body: dict, *keys: str) -> list[Any]:
    missing = [k for k in keys if not isinstance(body.get(k), str) or not body.get(k)]
    if missing:
        raise AppError("missing_fields", f"Campos obrigatórios: {', '.join(missing)}", status=422)
    return [body[k] for k in keys]


async def _read_limited(file: UploadFile, limit: int) -> bytes:
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise AppError("file_too_large", f"Arquivo maior que {limit // (1024 * 1024)} MB", status=413)
    return data


async def _scope_allows_path(p: Principal, root: Path, f: Path) -> bool:
    """Arquivos ficam em <raiz>/<CHAVE-DO-PROJETO>/...: usuário com escopo só abre os dos seus projetos."""
    if p.project_scope is None:
        return True
    rel = f.relative_to(root).parts
    if not rel:
        return False
    async with connection() as conn:
        pid = await conn.fetchval("SELECT id FROM core.projects WHERE upper(key)=upper($1)", rel[0])
    return pid is not None and pid in p.project_scope


async def _runner_owns(m: dict, key: str, value: Any) -> bool:
    """O runner só mexe em casos/artefatos/mapeamentos de trabalhos que ELE reservou e ainda executa."""
    async with connection() as conn:
        return bool(await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM run.jobs WHERE leased_by=$1 AND status='leased' AND payload->>$2 = $3)",
            m["code"], key, str(value)))


def create_app(*, start_background: bool = True) -> FastAPI:
    s = get_settings()
    from testpilot.mcp_server import build_mcp
    mcp = build_mcp()
    mcp_app = mcp.streamable_http_app(streamable_http_path="/", stateless_http=True, json_response=True, host="0.0.0.0")

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        await init_pool_waiting(s.database_url, s.db_pool_min, s.db_pool_max)
        license_manager.configure(s.license_public_key)
        await license_manager.refresh()
        try:   # proxy/CAs definidos na tela Configurações > Rede (sobrepõem o arquivo de configuração)
            from testpilot.services.netdiag import load_network_settings
            await load_network_settings()
        except Exception:  # noqa: BLE001
            pass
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

    # documentação interativa da API só em modo desenvolvimento (em produção use /api/cap e o MCP)
    docs = {"docs_url": "/api/docs", "openapi_url": "/api/openapi.json"} if s.dev_mode else \
        {"docs_url": None, "redoc_url": None, "openapi_url": None}
    app = FastAPI(title="Provixa.IA", version=VERSION, lifespan=lifespan, **docs)

    @app.exception_handler(AppError)
    async def app_error(_: Request, e: AppError):
        return JSONResponse(jsonable(e.to_dict()), status_code=e.status)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        await license_manager.maybe_refresh(s.license_check_seconds)
        resp = await call_next(request)
        h = resp.headers
        h["X-Content-Type-Options"] = "nosniff"
        trace_viewer = request.url.path.startswith("/trace-viewer/")
        h["X-Frame-Options"] = "SAMEORIGIN" if trace_viewer else "DENY"
        if trace_viewer:
            h["Content-Security-Policy"] = TRACE_CSP
        h["Referrer-Policy"] = "no-referrer"
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        h["Cross-Origin-Resource-Policy"] = "same-origin"
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
        h.setdefault("Content-Security-Policy", CSP)
        if request.url.scheme == "https":
            h["Strict-Transport-Security"] = "max-age=31536000"
        if request.url.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        h["X-License-Status"] = license_manager.status
        return resp

    @app.exception_handler(json.JSONDecodeError)
    async def bad_json(_: Request, e: json.JSONDecodeError):
        return JSONResponse({"error": "bad_json", "message": "JSON inválido"}, status_code=422)

    @app.exception_handler(KeyError)
    async def missing_key(_: Request, e: KeyError):
        return JSONResponse({"error": "missing_fields", "message": f"Campo obrigatório ausente: {e.args[0]}"}, status_code=422)

    # ---------- públicos ----------
    @app.get("/api/health")
    async def health():
        async with connection() as conn:
            await conn.fetchval("SELECT 1")
        return {"ok": True, "license": license_manager.status, "version": VERSION}

    @app.get("/api/public/bootstrap")
    async def bootstrap():
        """O que a tela inicial precisa saber antes do login: setup pendente e estado da licença."""
        d = license_manager.describe()
        return jsonable({"needs_setup": await identity.needs_setup(), "license": {k: d[k] for k in
                         ("status", "reason", "installation_code", "customer", "valid_until", "days_left", "modules")}})

    @app.post("/api/setup/admin")
    async def setup_admin(body: dict, request: Request):
        require_setup_origin(request)
        email, password = _need(_body_dict(body), "email", "password")
        uid = await identity.bootstrap_admin(email, password, body.get("name") or "Administrador")
        return {"user_id": uid}

    @app.post("/api/setup/license")
    async def setup_license(body: dict, request: Request):
        """Ativação inicial (antes de existir usuário) — depois disso só administradores instalam chaves."""
        if not await identity.needs_setup() and license_manager.status == "active":
            raise Forbidden("use_admin", "Use a tela de licença com um administrador")
        if not await identity.needs_setup():
            raise Forbidden("use_admin", "Entre como administrador para inserir a nova chave")
        require_setup_origin(request)
        (token,) = _need(_body_dict(body), "token")
        return jsonable(await license_manager.install(token, None))

    # ---------- autenticação ----------
    @app.post("/api/auth/login")
    async def login(body: dict, request: Request):
        login_limiter.hit(client_ip(request) or "?")
        email, password = _need(_body_dict(body), "email", "password")
        return await identity.login(email[:254], password[:1024], client_ip(request), (request.headers.get("user-agent") or "")[:400])

    @app.post("/api/auth/mfa")
    async def mfa(body: dict, p: Principal = Depends(current_principal)):
        mfa_limiter.hit(p.session_id or "?")
        (code,) = _need(_body_dict(body), "code")
        return await identity.verify_mfa(p, code)

    @app.post("/api/auth/refresh")
    async def refresh(body: dict, request: Request):
        login_limiter.hit("refresh:" + (client_ip(request) or "?"))
        (token,) = _need(_body_dict(body), "refresh_token")
        return await identity.refresh_session(token)

    # ---------- SSO (OpenID Connect / Keycloak) e convites ----------
    from testpilot.services import sso as sso_svc
    from fastapi.responses import RedirectResponse

    def _base(request: Request) -> str:
        return f"{request.url.scheme}://{request.headers.get('host') or request.url.netloc}"

    @app.get("/api/auth/sso/config")
    async def sso_config():
        return await sso_svc.public_config()

    @app.get("/api/auth/sso/start")
    async def sso_start(request: Request, invite: str | None = None):
        login_limiter.hit("sso:" + (client_ip(request) or "?"))
        try:
            return RedirectResponse(await sso_svc.start(_base(request), invite), status_code=302)
        except AppError as e:
            return RedirectResponse(f"/#/entrar?erro={e.code}", status_code=302)

    @app.get("/api/auth/sso/callback")
    async def sso_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None,
                           error_description: str | None = None):
        from urllib.parse import quote
        if error or not code or not state:
            return RedirectResponse(f"/#/entrar?erro=sso&detalhe={quote((error_description or error or 'cancelado')[:200])}", status_code=302)
        try:
            return RedirectResponse(await sso_svc.callback(_base(request), code, state, client_ip(request)), status_code=302)
        except AppError as e:
            return RedirectResponse(f"/#/entrar?erro={e.code}&detalhe={quote(e.message[:200])}", status_code=302)
        except Exception as e:  # noqa: BLE001 - assinatura/validação do id_token
            log.warning("sso callback: %s", e)
            return RedirectResponse(f"/#/entrar?erro=sso_invalid&detalhe={quote('Resposta do provedor inválida')}", status_code=302)

    @app.post("/api/auth/sso/exchange")
    async def sso_exchange(body: dict, request: Request):
        login_limiter.hit("ssox:" + (client_ip(request) or "?"))
        (code,) = _need(_body_dict(body), "code")
        return await sso_svc.exchange(code, client_ip(request), (request.headers.get("user-agent") or "")[:400])

    @app.get("/api/auth/invite/{token}")
    async def invite_get(token: str, request: Request):
        login_limiter.hit("inv:" + (client_ip(request) or "?"))
        return jsonable(await sso_svc.invite_info(token))

    @app.post("/api/auth/invite/accept")
    async def invite_accept(body: dict, request: Request):
        login_limiter.hit("inv:" + (client_ip(request) or "?"))
        token, password = _need(_body_dict(body), "token", "password")
        return await sso_svc.invite_accept(token, str(_body_dict(body).get("display_name") or ""), password, client_ip(request))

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
        body = _body_dict(await request.json()) if (await request.body()) else {}
        if "auth.mfa_enroll" in p.permissions and name not in identity.MFA_ENROLL_ALLOWED:
            raise Unauthorized("mfa_setup_required", "A política de segurança exige configurar a verificação em duas etapas")
        return jsonable(await invoke(name, Ctx(principal=p, request_id=request.headers.get("x-request-id")), **body))

    @app.post("/api/sources/upload")
    async def upload(project_id: int = Form(...), kind: str | None = Form(None), confidential: bool = Form(False),
                     file: UploadFile = File(...), p: Principal = Depends(current_principal)):
        from testpilot.services.knowledge import add_source_bytes
        license_manager.ensure_active()
        ctx = Ctx(principal=p)
        ctx.require("sources.write")
        ctx.require_project(project_id)
        data = await _read_limited(file, MAX_UPLOAD_BYTES)
        return jsonable(await add_source_bytes(ctx, project_id, Path(file.filename or "arquivo").name, data, kind, None, confidential))

    async def _allowed_file(path: str, p: Principal) -> Path:
        from testpilot.services.admin import root_dir
        license_manager.ensure_active()
        Ctx(principal=p).require("executions.read")
        root = (await root_dir()).resolve()
        f = Path(path).resolve()
        if root not in f.parents or not f.is_file():
            raise Forbidden("path_denied", "Arquivo fora do diretório raiz")
        if not await _scope_allows_path(p, root, f):
            raise Forbidden("project_denied", "Sem acesso a este projeto")
        return f

    @app.get("/api/files")
    async def get_file(path: str, download: bool = False, p: Principal = Depends(current_principal)):
        """Evidências e relatórios — só dentro do diretório raiz. download=1 força o download."""
        f = await _allowed_file(path, p)
        resp = FileResponse(f)
        # HTML/SVG vindos dos apps testados nunca rodam script na origem do Provixa
        resp.headers["Content-Security-Policy"] = SANDBOX_CSP
        if download or f.suffix.lower() in (".html", ".htm", ".svg", ".xml", ".xhtml"):
            resp.headers["Content-Disposition"] = f'attachment; filename="{f.name}"'
        return resp

    @app.get("/api/files/preview")
    async def preview_file(path: str, p: Principal = Depends(current_principal)):
        """Visualizador interno: imagem/vídeo/PDF como estão; Word, Excel, CSV, JSON, texto e HTML capturado viram página sem scripts."""
        from testpilot.services.files_view import PREVIEW_CSP, preview
        f = await _allowed_file(path, p)
        mode, html = preview(f)
        if mode == "inline":
            resp = FileResponse(f)
            resp.headers["Content-Disposition"] = f'inline; filename="{f.name}"'
            # PDF precisa do visualizador do navegador (sem "sandbox"); demais binários seguem isolados
            resp.headers["Content-Security-Policy"] = "default-src 'none'; object-src 'self'" if f.suffix.lower() == ".pdf" else SANDBOX_CSP
            return resp
        csp = SANDBOX_CSP if f.suffix.lower() in (".html", ".htm") else PREVIEW_CSP
        return HTMLResponse(html, headers={"Content-Security-Policy": csp, "X-Frame-Options": "SAMEORIGIN"})

    @app.get("/api/executions/{execution_id}/package.zip")
    async def execution_package(execution_id: int, videos: bool = True, traces: bool = True, p: Principal = Depends(current_principal)):
        """Zip da rodada inteira: relatórios, roteiro de validação, código Python e uma pasta por caso com todas as evidências."""
        from starlette.background import BackgroundTask
        from testpilot.services.audit import record
        from testpilot.services.files_view import execution_package as build
        license_manager.ensure_active()
        ctx = Ctx(principal=p)
        ctx.require("executions.read")
        async with connection() as conn:
            pid = await conn.fetchval("SELECT project_id FROM run.executions WHERE id=$1", execution_id)
        if pid is None:
            raise AppError("execution_not_found", "Execução não encontrada", status=404)
        ctx.require_project(pid)
        tmp, name = await build(execution_id, p.display, videos=videos, traces=traces)
        await record(ctx, action="execution.package", target_kind="execution", target_id=str(execution_id))
        return FileResponse(tmp, media_type="application/zip", filename=name, background=BackgroundTask(tmp.unlink, missing_ok=True))

    @app.get("/api/uat/{execution_id}/roteiro.html", response_class=HTMLResponse)
    async def uat_roteiro(execution_id: int, p: Principal = Depends(current_principal)):
        from testpilot.services.uat import manifest, render_manifest
        license_manager.ensure_active()
        ctx = Ctx(principal=p)
        ctx.require("executions.read")
        async with connection() as conn:
            pid = await conn.fetchval("SELECT project_id FROM run.executions WHERE id=$1", execution_id)
            if pid is None:
                raise AppError("execution_not_found", "Execução não encontrada", status=404)
            ctx.require_project(pid)
            m = await manifest(conn, execution_id)
        return HTMLResponse(render_manifest(m), headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})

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
        agent_cfg = None
        evidence_cfg = None
        if jobs:
            async with connection() as conn:
                evidence_cfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='evidence'") or {}
        for j in jobs:
            if j["payload"].get("mode") == "agent":
                license_manager.ensure_module("agents")
                if agent_cfg is None:
                    async with connection() as conn:
                        agent_cfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='agents'") or {}
        if jobs and agent_cfg is None and any(j["kind"] == "case_run" for j in jobs):
            async with connection() as conn:    # script também: no modo automático ele pode passar para um agente
                agent_cfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='agents'") or {}
        extra = {"guardrails": agent_cfg, "engine": (agent_cfg or {}).get("engine", "auto")} if agent_cfg is not None else {}
        if extra.get("engine") in ("freefall", "auto"):
            from testpilot.services import freefall_cfg
            async with connection() as conn:
                extra["freefall"] = await freefall_cfg.resolve(conn, agent_cfg)
        return jsonable({"jobs": [{"id": j["id"], "kind": j["kind"], "attempt": j["attempts"], **j["payload"],
                                   **(extra if j["payload"].get("mode") == "agent" or extra.get("engine") == "auto" else {}),
                                   "evidence": evidence_cfg or {},
                                   "modules": license_manager.current.claims.modules} for j in jobs]})

    @app.post("/api/runner/jobs/{job_id}/extend")
    async def runner_extend(job_id: int, m: dict = Depends(runner)):
        from testpilot.core import queue
        await queue.extend(job_id, m["code"], s.runner_lease_seconds)
        return {"ok": True}

    @app.post("/api/runner/jobs/{job_id}/done")
    async def runner_done(job_id: int, body: dict, m: dict = Depends(runner)):
        from testpilot.core import queue
        async with connection() as conn:
            mine = await conn.fetchval("SELECT leased_by=$2 AND status='leased' FROM run.jobs WHERE id=$1", job_id, m["code"])
        if not mine:
            raise Forbidden("job_not_leased", "Este trabalho não está reservado para esta máquina")
        err = body.get("error")
        await queue.complete(job_id, ok=bool(body.get("ok")), error=str(err)[:4000] if err else None)
        return {"ok": True}

    @app.post("/api/runner/events")
    async def runner_events(body: dict, m: dict = Depends(runner)):
        from testpilot.services.executions import handle_runner_event
        evs = body.get("events", [])
        if not isinstance(evs, list) or len(evs) > 500:
            raise AppError("bad_events", "Lista de eventos inválida", status=422)
        out = []
        for ev in evs:
            if not isinstance(ev, dict):
                continue
            if ev.get("type") == "evidence":    # evidência só pelo upload, que grava o arquivo no lugar certo
                out.append({"ignored": "evidence"})
                continue
            if ev.get("case_run_id") is not None and not await _runner_owns(m, "case_run_id", ev["case_run_id"]):
                raise Forbidden("case_not_leased", "Caso não pertence a um trabalho desta máquina")
            if ev.get("session_id") is not None:     # ações do agente: a sessão precisa ser de um caso desta máquina
                async with connection() as conn:
                    cr_of = await conn.fetchval("SELECT case_run_id FROM agent.sessions WHERE id=$1", ev["session_id"])
                if cr_of is None or not await _runner_owns(m, "case_run_id", cr_of):
                    raise Forbidden("session_not_leased", "Sessão do agente não pertence a um trabalho desta máquina")
            out.append(await handle_runner_event(m["id"], ev))
        return jsonable({"ok": True, "results": out})

    @app.get("/api/runner/artifact/{artifact_id}.zip")
    async def runner_artifact(artifact_id: int, m: dict = Depends(runner)):
        from testpilot.services.codegen import artifact_zip
        if not await _runner_owns(m, "artifact_id", artifact_id):
            raise Forbidden("artifact_not_leased", "Artefato não pertence a um trabalho desta máquina")
        return Response(await artifact_zip(artifact_id), media_type="application/zip")

    @app.post("/api/runner/evidence")
    async def runner_evidence(case_run_id: int = Form(...), kind: str = Form(...), name: str = Form(...),
                              file: UploadFile = File(...), m: dict = Depends(runner)):
        import re as _re
        from testpilot.services.executions import handle_runner_event
        if kind not in EVIDENCE_KINDS:
            raise AppError("bad_kind", "Tipo de evidência inválido", status=422)
        if not await _runner_owns(m, "case_run_id", case_run_id):
            raise Forbidden("case_not_leased", "Caso não pertence a um trabalho desta máquina")
        async with connection() as conn:
            r = await conn.fetchrow("SELECT e.root_path, cr.case_code FROM run.case_runs cr JOIN run.executions e ON e.id=cr.execution_id "
                                    "WHERE cr.id=$1", case_run_id)
        if not r:
            raise AppError("case_not_found", "Caso não encontrado", status=404)
        safe = _re.sub(r"[^\w.\-]+", "_", Path(name.replace("\\", "/")).name).lstrip(".")[:120] or "evidencia"
        sub = "logs" if kind in ("log", "har", "trace") else "evidencias"
        base = (Path(r["root_path"]) / sub / Path(r["case_code"]).name).resolve()
        dest = (base / safe).resolve()
        if base not in dest.parents:
            raise Forbidden("path_denied", "Nome de arquivo inválido")
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = await _read_limited(file, MAX_EVIDENCE_BYTES)
        dest.write_bytes(data)
        # hash no recebimento: o pacote de evidências confere depois que o arquivo não mudou (cadeia de custódia)
        await handle_runner_event(m["id"], {"type": "evidence", "case_run_id": case_run_id, "kind": kind, "path": str(dest),
                                            "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        return {"path": str(dest)}

    @app.post("/api/runner/map_result")
    async def runner_map_result(body: dict, m: dict = Depends(runner)):
        from testpilot.services.mapping import store_live_result
        if not await _runner_owns(m, "map_run_id", body.get("map_run_id")):
            raise Forbidden("map_not_leased", "Mapeamento não pertence a um trabalho desta máquina")
        async with connection() as conn:
            pid = await conn.fetchval("SELECT project_id FROM map.runs WHERE id=$1", body["map_run_id"])
        return await store_live_result(pid, body["map_run_id"], body.get("pages", []))

    @app.post("/api/runner/ai_plan")
    async def runner_ai_plan(body: dict, m: dict = Depends(runner)):
        """O agente pergunta a próxima ação à IA configurada para a tarefa 'agent' (chaves ficam só no servidor)."""
        from testpilot.ai.providers import complete, extract_json
        license_manager.ensure_module("agents")
        async with connection() as conn:
            busy = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM run.jobs WHERE leased_by=$1 AND status='leased')", m["code"])
        if not busy:   # a IA (e o custo dela) só atende runner com trabalho em andamento
            raise Forbidden("no_active_job", "Nenhum trabalho em andamento nesta máquina")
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
        if body.get("ephemeral"):
            from testpilot.core import ephemeral
            async with connection() as conn:
                eid = await conn.fetchval("SELECT execution_id FROM run.jobs WHERE id=$1 AND leased_by=$2 AND status='leased' "
                                          "AND (payload->>'ephemeral_credential')::boolean", body["job_id"], m["code"])
            cred = ephemeral.get(eid) if eid else None
            if not cred:
                raise Forbidden("temp_credential_gone", "A senha temporária desta execução expirou ou o servidor reiniciou: inicie de novo informando-a")
            return {"value": json.dumps(cred, ensure_ascii=False)}
        async with connection() as conn:
            ok = await conn.fetchval("SELECT 1 FROM run.jobs WHERE id=$1 AND leased_by=$2 AND status='leased' "
                                     "AND $3 IN ((payload->>'credential_secret_id')::bigint, (payload->>'bypass_secret_id')::bigint)",
                                     body["job_id"], m["code"], body["secret_id"])
            if not ok:
                raise Forbidden("secret_denied", "Credencial não pertence a um trabalho desta máquina")
            return {"value": await secret_value(conn, body["secret_id"])}

    @app.post("/api/runner/freefall_key")
    async def runner_freefall_key(body: dict, m: dict = Depends(runner)):
        """Chave do provedor do FreeFall: só para um caso de agente que esta máquina está executando agora, com o motor
        FreeFall ligado e a política de IA permitindo o provedor. Vai para o ambiente do processo; nunca para disco."""
        from testpilot.security.auth import SYSTEM
        from testpilot.services import freefall_cfg
        from testpilot.services.audit import record
        async with connection() as conn:
            ok = await conn.fetchval("SELECT 1 FROM run.jobs WHERE id=$1 AND leased_by=$2 AND status='leased' "
                                     "AND (payload->>'mode'='agent' OR kind='case_run')", body.get("job_id"), m["code"])
            agents = await conn.fetchval("SELECT value FROM core.settings WHERE key='agents'") or {}
            if not ok or agents.get("engine") not in ("freefall", "auto"):
                raise Forbidden("secret_denied", "Nenhum caso do FreeFall desta máquina em execução")
            cfg = await freefall_cfg.resolve(conn, agents)
            if cfg.get("error"):
                raise Forbidden("freefall_provider", cfg["error"])
            await record(Ctx(principal=SYSTEM), action="agents.freefall_key", target_kind="job", target_id=str(body.get("job_id")),
                         details={"machine": m["code"], "provider": cfg["provider_code"]}, conn=conn)
            return {"env": await freefall_cfg.key_env(conn, cfg["provider_code"])}

    # ---------- webhooks (Git e BPM) ----------
    @app.post("/api/hooks/{source}/{project_key}")
    async def hooks(source: str, project_key: str, request: Request):
        from testpilot.services.schedules import on_event
        hook_limiter.hit(project_key.upper())
        raw = await request.body()
        if len(raw) > 5 * 1024 * 1024:
            raise AppError("payload_too_large", "Payload do webhook muito grande", status=413)
        async with connection() as conn:
            proj = await conn.fetchrow("SELECT id FROM core.projects WHERE key=$1", project_key.upper())
            secret = await conn.fetchval("SELECT s.ref FROM kb.git_repos g JOIN sec.secrets s ON s.id=g.webhook_secret_id WHERE g.project_id=$1",
                                         proj["id"]) if proj else None
            from testpilot.services.admin import secret_value
            key = await secret_value(conn, ref=secret) if secret else None
        # mesma resposta para projeto inexistente e assinatura errada: não revela quais chaves de projeto existem
        sig = request.headers.get("x-hub-signature-256") or request.headers.get("x-provixa-signature") \
            or request.headers.get("x-qortex-signature") \
            or request.headers.get("x-testpilot-signature") or ""
        if not proj or not key:
            raise Unauthorized("webhook_not_configured",
                               "Webhook sem segredo configurado. Defina o segredo do webhook no repositório do projeto.")
        if not hmac.compare_digest(sig, "sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()):
            raise Unauthorized("bad_signature", "Assinatura do webhook inválida")
        license_manager.ensure_module("ci_cd")
        delivery = request.headers.get("x-github-delivery") or request.headers.get("x-gitlab-event-uuid") \
            or request.headers.get("x-provixa-delivery") or request.headers.get("x-qortex-delivery")
        if delivery:
            async with connection() as conn:
                fresh = await conn.fetchval("INSERT INTO core.webhook_deliveries (delivery_id, project_id) VALUES ($1,$2) "
                                            "ON CONFLICT DO NOTHING RETURNING true", f"{source}:{delivery}"[:200], proj["id"])
            if not fresh:
                return {"event": "duplicate", "executions": []}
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

    # ---------- evidências: links assinados, documento, pacote e Trace Viewer ----------
    @app.get("/api/ev/{token}/{name}")
    async def evidence_link(token: str, name: str):
        """Arquivo de evidência por link assinado (1 h, um arquivo). Usado por <img>, <video> e pelo Trace Viewer."""
        from testpilot.services.admin import root_dir
        from testpilot.services.evidence import verify_token
        license_manager.ensure_active()
        f = Path(verify_token(token)).resolve()
        root = (await root_dir()).resolve()
        if root not in f.parents or not f.is_file():
            raise Forbidden("path_denied", "Arquivo fora do diretório raiz")
        resp = FileResponse(f, headers={"Cache-Control": "private, max-age=3600"})
        if f.suffix.lower() in (".html", ".htm", ".svg", ".xml", ".xhtml"):
            resp.headers["Content-Security-Policy"] = SANDBOX_CSP
            resp.headers["Content-Disposition"] = f'attachment; filename="{f.name}"'
        return resp

    async def _case_access(case_run_id: int, p: Principal) -> Ctx:
        license_manager.ensure_active()
        ctx = Ctx(principal=p)
        ctx.require("executions.read")
        async with connection() as conn:
            pid = await conn.fetchval("SELECT project_id FROM run.case_runs WHERE id=$1", case_run_id)
        if pid is None:
            raise AppError("case_run_not_found", "Caso não encontrado", status=404)
        ctx.require_project(pid)
        return ctx

    @app.get("/api/evidence/case/{case_run_id}/document.html", response_class=HTMLResponse)
    async def evidence_document(case_run_id: int, p: Principal = Depends(current_principal)):
        from testpilot.services.evidence import document_html
        await _case_access(case_run_id, p)
        # sem scripts; imagens embutidas (data:) — pronto para imprimir ou salvar em PDF
        return HTMLResponse(await document_html(case_run_id, p.display),
                            headers={"Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'"})

    @app.get("/api/reports/consolidated/{execution_id}.html", response_class=HTMLResponse)
    async def report_consolidated(execution_id: int, p: Principal = Depends(current_principal)):
        from testpilot.services.insights import consolidated, render_consolidated
        license_manager.ensure_active()
        ctx = Ctx(principal=p)
        ctx.require("executions.read")
        async with connection() as conn:
            pid = await conn.fetchval("SELECT project_id FROM run.executions WHERE id=$1", execution_id)
        if pid is None:
            raise AppError("execution_not_found", "Execução não encontrada", status=404)
        ctx.require_project(pid)
        d = await consolidated(execution_id)
        return HTMLResponse(render_consolidated(d, p.display),
                            headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})

    @app.get("/api/evidence/case/{case_run_id}/package.zip")
    async def evidence_package(case_run_id: int, p: Principal = Depends(current_principal)):
        from testpilot.services.audit import record
        from testpilot.services.evidence import build_package
        ctx = await _case_access(case_run_id, p)
        data, name = await build_package(case_run_id, p.display)
        await record(ctx, action="evidence.package", target_kind="case_run", target_id=str(case_run_id))
        return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/trace-viewer/{path:path}", include_in_schema=False)
    async def trace_viewer(path: str):
        from testpilot.services.evidence import trace_viewer_dir
        d = trace_viewer_dir()
        if d is None:
            return HTMLResponse("<h1>Trace Viewer indisponível</h1><p>Instale o runner (Playwright) neste servidor ou defina "
                                "TP_TRACE_VIEWER_DIR.</p>", status_code=404)
        f = (d / (path or "index.html")).resolve()
        if f != d.resolve() and d.resolve() not in f.parents or not f.is_file():
            f = d / "index.html"
        return FileResponse(f, headers={"Cache-Control": "no-cache"} if f.suffix == ".html" else None)

    @app.get("/api/docs/{source_id}.{fmt}")
    async def doc_download(source_id: int, fmt: str, p: Principal = Depends(current_principal)):
        """PDD/SDD gerado: .md (original) ou .docx (Word)."""
        from testpilot.services.docs_gen import doc_export, markdown_to_docx
        license_manager.ensure_active()
        ctx = Ctx(principal=p)
        ctx.require("projects.read")
        path, pid, data = await doc_export(source_id)
        ctx.require_project(int(pid))
        name = Path(path).stem
        if fmt == "docx":
            return Response(markdown_to_docx(data.decode("utf-8")), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            headers={"Content-Disposition": f'attachment; filename="{name}.docx"'})
        if fmt == "md":
            return Response(data, media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}.md"'})
        raise AppError("bad_format", "Formato: md ou docx", status=400)

    @app.get("/api/code/{artifact_id}.zip")
    async def code_zip(artifact_id: int, p: Principal = Depends(current_principal)):
        """Pacote do código gerado (para rodar fora do Provixa.IA)."""
        from testpilot.services.codegen import artifact_zip
        license_manager.ensure_active()
        ctx = Ctx(principal=p)
        ctx.require("plans.read")
        async with connection() as conn:
            pid = await conn.fetchval("""SELECT pl.project_id FROM code.artifacts a JOIN plan.versions v ON v.id=a.version_id
                                         JOIN plan.plans pl ON pl.id=v.plan_id WHERE a.id=$1""", artifact_id)
        if pid is None:
            raise AppError("artifact_not_found", "Código não encontrado", status=404)
        ctx.require_project(pid)
        return Response(await artifact_zip(artifact_id), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="codigo-{artifact_id}.zip"'})

    @app.get("/api/executions/{code}/report.html", response_class=HTMLResponse)
    async def report(code: str, p: Principal = Depends(current_principal)):
        license_manager.ensure_active()
        ctx = Ctx(principal=p)
        ctx.require("executions.read")
        async with connection() as conn:
            e = await conn.fetchrow("SELECT root_path, project_id FROM run.executions WHERE code=$1", code)
        if not e:
            raise AppError("execution_not_found", "Execução não encontrada", status=404)
        ctx.require_project(e["project_id"])
        f = Path(e["root_path"] or "") / "relatorios" / "relatorio.html"
        if not f.exists():
            raise AppError("report_not_ready", "Relatório ainda não gerado", status=404)
        return HTMLResponse(f.read_text(encoding="utf-8"), headers={"Content-Security-Policy": SANDBOX_CSP})

    # ---------- MCP ----------
    app.mount("/mcp", mcp_app)

    # ---------- frontend ----------
    web = s.web_dir or Path(__file__).parent / "web"
    if (web / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=web / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa(full_path: str):
            if full_path.startswith(("api/", "mcp")):
                return JSONResponse({"error": "not_found", "message": "Rota inexistente"}, status_code=404)
            f = (web / full_path).resolve()
            if full_path and f.is_file() and web.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(web / "index.html", headers={"Cache-Control": "no-cache"})
    return app
