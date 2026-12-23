"""Login, MFA, sessões, usuários, perfis e tokens de API."""
from __future__ import annotations

import secrets as _secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from testpilot.config import get_settings
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, Conflict, NotFound, Unauthorized
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.security import vault
from testpilot.security.auth import (Principal, burn_password_check, decode_access_token, hash_password,
                                     issue_access_token, new_opaque_token, new_totp_secret, password_problems, sha256,
                                     totp_step, totp_uri, verify_password)

# Com MFA obrigatório pela política e ainda não configurado, a sessão só pode chamar estas funções
MFA_ENROLL_ALLOWED = {"auth.me", "auth.mfa_setup", "auth.mfa_enable", "license.status"}
PASSWORD_CHANGE_ALLOWED = {"auth.me", "auth.change_password", "license.status"}
MAX_MFA_FAILURES = 5
from testpilot.services.audit import record


async def _policy(conn) -> dict:
    return await conn.fetchval("SELECT value FROM core.settings WHERE key='security'") or {}


def _ip_allowed(pol: dict, ip: str | None) -> bool:
    """Política allowed_cidrs (ex.: ["10.0.0.0/8"]). Vazia = qualquer rede. Loopback é sempre aceito (console local)."""
    import ipaddress
    cidrs = pol.get("allowed_cidrs") or []
    if not cidrs or not ip:
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    for c in cidrs:
        try:
            if addr in ipaddress.ip_network(str(c), strict=False):
                return True
        except ValueError:
            continue
    return False


def _check_network(pol: dict, ip: str | None) -> None:
    if not _ip_allowed(pol, ip):
        from testpilot.core.errors import Forbidden
        raise Forbidden("network_denied", "Acesso não permitido a partir desta rede (política de segurança)")


async def _permissions(conn, user_id: int) -> tuple[frozenset[str], frozenset[int] | None]:
    recs = await conn.fetch(
        """SELECT ur.project_id, rp.permission_code FROM sec.user_roles ur
           JOIN sec.role_permissions rp ON rp.role_id = ur.role_id WHERE ur.user_id = $1""", user_id)
    perms = frozenset(r["permission_code"] for r in recs)
    global_role = any(r["project_id"] is None for r in recs)
    scope = None if global_role or not recs else frozenset(r["project_id"] for r in recs if r["project_id"])
    return perms, scope


async def bootstrap_admin(email: str, password: str, name: str = "Administrador") -> int:
    email = (email or "").strip()
    if "@" not in email or len(email) > 254:
        raise AppError("bad_email", "Informe um e-mail válido")
    problems = password_problems(password, email=email, name=name)
    if problems:
        raise AppError("weak_password", "Senha fraca: " + ", ".join(problems))
    async with transaction() as conn:
        if await conn.fetchval("SELECT count(*) FROM sec.users"):
            raise Conflict("already_initialized", "Já existe usuário cadastrado")
        uid = await conn.fetchval("INSERT INTO sec.users (email, display_name, password_hash) VALUES ($1,$2,$3) RETURNING id",
                                  email, name, hash_password(password))
        await conn.execute("INSERT INTO sec.user_roles (user_id, role_id) VALUES ($1, 1)", uid)
    return uid


async def needs_setup() -> bool:
    async with connection() as conn:
        return not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM sec.users)")


async def login(email: str, password: str, ip: str | None, user_agent: str | None) -> dict[str, Any]:
    s = get_settings()
    fail: AppError | None = None
    async with transaction() as conn:
        pol = await _policy(conn)
        _check_network(pol, ip)
        u = await conn.fetchrow("SELECT * FROM sec.users WHERE email = $1 FOR UPDATE", (email or "").strip())
        now = datetime.now(timezone.utc)
        if not u or u["status"] != "active":
            burn_password_check(password)
            fail = Unauthorized("invalid_credentials", "Usuário ou senha inválidos")
        elif u["locked_until"] and u["locked_until"] > now:
            fail = Unauthorized("account_locked", "Conta bloqueada temporariamente por tentativas erradas",
                                until=u["locked_until"].isoformat())
        elif not verify_password(u["password_hash"], password):
            attempts = u["failed_attempts"] + 1
            locked = now + timedelta(minutes=pol.get("lockout_minutes", 15)) if attempts >= pol.get("lockout_attempts", 5) else None
            await conn.execute("UPDATE sec.users SET failed_attempts=$2, locked_until=$3 WHERE id=$1",
                               u["id"], 0 if locked else attempts, locked)
            await conn.execute("INSERT INTO audit.events (actor_kind, actor_id, action, ip, details) VALUES "
                               "('user',$1,'auth.login_failed',$2::inet,$3)", str(u["id"]), ip, {"locked": bool(locked)})
            fail = Unauthorized("invalid_credentials", "Usuário ou senha inválidos")
        elif await _sso_blocks_local(conn, u["id"]):
            fail = Unauthorized("sso_required", "Este acesso é pelo SSO da empresa: use o botão de SSO")
        else:
            mfa_required = bool(u["mfa_enabled"])
            refresh = new_opaque_token("tpr")
            sid = await conn.fetchval(
                """INSERT INTO sec.sessions (user_id, refresh_hash, mfa_passed, ip, user_agent, expires_at)
                   VALUES ($1,$2,$3,$4::inet,$5, now() + make_interval(hours => $6)) RETURNING id""",
                u["id"], sha256(refresh), not mfa_required, ip, user_agent, s.refresh_token_hours)
            await conn.execute("UPDATE sec.users SET failed_attempts=0, locked_until=NULL, last_login_at=now() WHERE id=$1", u["id"])
            await conn.execute("INSERT INTO audit.events (actor_kind, actor_id, action, ip) VALUES ('user',$1,'auth.login',$2::inet)",
                               str(u["id"]), ip)
    if fail:  # a transação já foi gravada (contagem de tentativas/bloqueio) antes de responder
        raise fail
    return {"access_token": issue_access_token(s.jwt_secret, user_id=u["id"], session_id=str(sid),
                                               mfa=not mfa_required, minutes=s.access_token_minutes),
            "refresh_token": refresh, "mfa_required": mfa_required,
            "mfa_setup_required": bool(pol.get("mfa_required")) and not u["mfa_enabled"],
            "password_change_required": bool(u["must_change_password"])}


async def _sso_blocks_local(conn, user_id: int) -> bool:
    """Com SSO ligado e senha local restrita, só administradores entram com senha (acesso de emergência)."""
    cfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='sso'") or {}
    if not cfg.get("enabled") or cfg.get("local_login", "all") == "all":
        return False
    if cfg.get("local_login") == "off":
        return True
    return not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM sec.user_roles WHERE user_id=$1 AND role_id=1 AND project_id IS NULL)",
                                   user_id)


async def _accept_totp(conn, user_id: int, secret_enc: bytes | None, code: str) -> bool:
    """Confere o código e grava o passo usado: o mesmo código não serve duas vezes."""
    if not secret_enc:
        return False
    step = totp_step(vault.unseal(secret_enc).decode(), code)
    if step is None:
        return False
    ok = await conn.fetchval("UPDATE sec.users SET mfa_last_step=$2 WHERE id=$1 AND (mfa_last_step IS NULL OR mfa_last_step < $2) "
                             "RETURNING true", user_id, step)
    return bool(ok)


async def verify_mfa(principal: Principal, code: str) -> dict[str, Any]:
    s = get_settings()
    fail: AppError | None = None
    async with transaction() as conn:
        u = await conn.fetchrow("SELECT mfa_secret_enc FROM sec.users WHERE id=$1", principal.user_id)
        if not u or not await _accept_totp(conn, principal.user_id, u["mfa_secret_enc"], code):
            n = await conn.fetchval("UPDATE sec.sessions SET mfa_failures = mfa_failures + 1 WHERE id=$1::uuid RETURNING mfa_failures",
                                    principal.session_id)
            if (n or 0) >= MAX_MFA_FAILURES:
                await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE id=$1::uuid", principal.session_id)
                await conn.execute("INSERT INTO audit.events (actor_kind, actor_id, action, ip) VALUES ('user',$1,'auth.mfa_locked',$2::inet)",
                                   str(principal.user_id), principal.ip)
                fail = Unauthorized("mfa_locked", "Muitos códigos errados. Entre de novo com e-mail e senha.")
            else:
                fail = Unauthorized("invalid_mfa", "Código de verificação inválido")
        else:
            await conn.execute("UPDATE sec.sessions SET mfa_passed = true, mfa_failures = 0 WHERE id = $1::uuid", principal.session_id)
    if fail:
        raise fail
    return {"access_token": issue_access_token(s.jwt_secret, user_id=principal.user_id, session_id=principal.session_id,
                                               mfa=True, minutes=s.access_token_minutes)}


async def refresh_session(refresh_token: str) -> dict[str, Any]:
    s = get_settings()
    async with transaction() as conn:
        sess = await conn.fetchrow("SELECT * FROM sec.sessions WHERE refresh_hash=$1 AND revoked_at IS NULL "
                                   "AND expires_at > now() FOR UPDATE", sha256(refresh_token))
        if not sess:
            raise Unauthorized("invalid_refresh", "Sessão expirada")
        pol = await _policy(conn)
        idle = timedelta(minutes=pol.get("session_idle_minutes", 30))
        if sess["last_seen_at"] + idle < datetime.now(timezone.utc):
            await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE id=$1", sess["id"])
            raise Unauthorized("session_idle", "Sessão expirou por inatividade")
        new_refresh = new_opaque_token("tpr")
        await conn.execute("UPDATE sec.sessions SET refresh_hash=$2, last_seen_at=now() WHERE id=$1",
                           sess["id"], sha256(new_refresh))
    return {"access_token": issue_access_token(s.jwt_secret, user_id=sess["user_id"], session_id=str(sess["id"]),
                                               mfa=sess["mfa_passed"], minutes=s.access_token_minutes),
            "refresh_token": new_refresh}


async def logout(principal: Principal) -> None:
    async with connection() as conn:
        await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE id=$1::uuid", principal.session_id)


async def principal_from_access(token: str, ip: str | None) -> Principal:
    try:
        claims = decode_access_token(get_settings().jwt_secret, token)
    except Exception as e:  # noqa: BLE001
        raise Unauthorized("invalid_token", "Token inválido ou expirado") from e
    async with connection() as conn:
        u = await conn.fetchrow(
            """SELECT u.id, u.display_name, u.status, u.mfa_enabled, u.must_change_password, u.auth_provider, s.revoked_at, s.expires_at FROM sec.users u
               JOIN sec.sessions s ON s.id = $2::uuid AND s.user_id = u.id WHERE u.id = $1""",
            int(claims["sub"]), claims["sid"])
        if not u or u["status"] != "active" or u["revoked_at"] or u["expires_at"] < datetime.now(timezone.utc):
            raise Unauthorized("invalid_session", "Sessão encerrada")
        pol = await _policy(conn)
        _check_network(pol, ip)
        perms, scope = await _permissions(conn, u["id"])
    if not claims.get("mfa"):
        perms = frozenset({"auth.mfa_pending"})
    elif u["must_change_password"]:
        perms = frozenset({"auth.password_change"})   # senha temporária: só pode trocá-la
    elif pol.get("mfa_required") and not u["mfa_enabled"] and u["auth_provider"] != "oidc":
        perms = frozenset({"auth.mfa_enroll"})   # política exige MFA: só pode configurá-lo (no SSO, o provedor cuida)
    return Principal(kind="user", user_id=u["id"], display=u["display_name"], permissions=perms,
                     project_scope=scope, session_id=claims["sid"], ip=ip)


async def principal_from_api_token(token: str, ip: str | None) -> Principal:
    async with transaction() as conn:
        t = await conn.fetchrow(
            """UPDATE sec.api_tokens SET last_used_at = now() WHERE token_hash=$1 AND revoked_at IS NULL
                 AND (expires_at IS NULL OR expires_at > now())
               RETURNING id, user_id, scopes, name""", sha256(token))
        if not t:
            raise Unauthorized("invalid_api_token", "Token de API inválido")
        u = await conn.fetchrow("SELECT display_name, status FROM sec.users WHERE id=$1", t["user_id"])
        if u["status"] != "active":
            raise Unauthorized("user_disabled", "Usuário do token está desativado")
        _check_network(await _policy(conn), ip)
        perms, scope = await _permissions(conn, t["user_id"])
    if t["scopes"]:
        perms = perms & frozenset(t["scopes"])
    return Principal(kind="api_token", user_id=t["user_id"], display=f"{u['display_name']} · {t['name']}",
                     permissions=perms, project_scope=scope, ip=ip)


# ---------------- capacidades ----------------
@capability("auth.me", license_exempt=True)
async def me(ctx: Ctx) -> dict:
    """Dados do usuário autenticado e suas permissões."""
    p = ctx.principal
    async with connection() as conn:
        u = row(await conn.fetchrow("SELECT public_id, email, display_name, mfa_enabled, auth_provider FROM sec.users WHERE id=$1",
                                    p.user_id)) if p.user_id else {}
    return {**(u or {}), "permissions": sorted(p.permissions),
            "projects": None if p.project_scope is None else sorted(p.project_scope),
            "mfa_enroll_required": "auth.mfa_enroll" in p.permissions}


def _user_only(ctx: Ctx) -> None:
    if ctx.principal.kind != "user" or not ctx.principal.user_id:
        from testpilot.core.errors import Forbidden
        raise Forbidden("user_session_required", "Disponível só para a sessão do próprio usuário (não por token de API)")


@capability("auth.mfa_setup", license_exempt=True, mutates=True)
async def mfa_setup(ctx: Ctx, current_code: str | None = None) -> dict:
    """Gera um novo segredo TOTP (fica pendente até auth.mfa_enable). Se o MFA já estiver ligado, exige o código atual:
    trocar de aparelho não desliga a proteção nem permite que uma sessão roubada a desligue."""
    _user_only(ctx)
    secret = new_totp_secret()
    async with transaction() as conn:
        u = await conn.fetchrow("SELECT email, mfa_enabled, mfa_secret_enc FROM sec.users WHERE id=$1 FOR UPDATE", ctx.principal.user_id)
        if u["mfa_enabled"] and not await _accept_totp(conn, ctx.principal.user_id, u["mfa_secret_enc"], current_code or ""):
            raise AppError("current_mfa_required", "Informe o código atual do app autenticador para trocar de aparelho", status=403)
        await conn.execute("UPDATE sec.users SET mfa_pending_enc=$2 WHERE id=$1", ctx.principal.user_id, vault.seal(secret.encode()))
    return {"secret": secret, "otpauth_uri": totp_uri(secret, u["email"])}


@capability("auth.mfa_enable", license_exempt=True, mutates=True)
async def mfa_enable(ctx: Ctx, code: str) -> dict:
    """Confirma o código do app autenticador e liga o MFA com o novo segredo."""
    _user_only(ctx)
    async with transaction() as conn:
        u = await conn.fetchrow("SELECT mfa_pending_enc, mfa_secret_enc, mfa_enabled FROM sec.users WHERE id=$1 FOR UPDATE",
                                ctx.principal.user_id)
        pending = u["mfa_pending_enc"] or (None if u["mfa_enabled"] else u["mfa_secret_enc"])
        if not pending:
            raise AppError("mfa_setup_first", "Gere o segredo antes (auth.mfa_setup)")
        step = totp_step(vault.unseal(pending).decode(), code)
        if step is None:
            raise AppError("invalid_mfa", "Código inválido")
        await conn.execute("UPDATE sec.users SET mfa_secret_enc=$2, mfa_pending_enc=NULL, mfa_enabled=true, mfa_last_step=$3 WHERE id=$1",
                           ctx.principal.user_id, pending, step)
        # outras sessões abertas antes do MFA precisam entrar de novo
        await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE user_id=$1 AND id<>$2::uuid AND revoked_at IS NULL",
                           ctx.principal.user_id, ctx.principal.session_id)
        await conn.execute("UPDATE sec.sessions SET mfa_passed=true WHERE id=$1::uuid", ctx.principal.session_id)
    s = get_settings()
    return {"mfa_enabled": True,
            "access_token": issue_access_token(s.jwt_secret, user_id=ctx.principal.user_id, session_id=ctx.principal.session_id,
                                               mfa=True, minutes=s.access_token_minutes)}


@capability("auth.change_password", license_exempt=True, mutates=True)
async def change_password(ctx: Ctx, current_password: str, new_password: str) -> dict:
    """Troca a própria senha (exige a senha atual) e encerra as outras sessões."""
    _user_only(ctx)
    async with transaction() as conn:
        u = await conn.fetchrow("SELECT email, display_name, password_hash, auth_provider FROM sec.users WHERE id=$1 FOR UPDATE",
                                ctx.principal.user_id)
        if u["auth_provider"] != "local":
            raise AppError("external_auth", "A senha deste usuário é gerenciada pelo provedor externo")
        if not verify_password(u["password_hash"], current_password):
            raise AppError("bad_current_password", "Senha atual incorreta", status=403)
        if verify_password(u["password_hash"], new_password):
            raise AppError("same_password", "A nova senha precisa ser diferente da atual")
        problems = password_problems(new_password, (await _policy(conn)).get("password_min_length", 12),
                                     email=u["email"], name=u["display_name"])
        if problems:
            raise AppError("weak_password", "Senha fraca: " + ", ".join(problems))
        await conn.execute("UPDATE sec.users SET password_hash=$2, password_changed_at=now(), must_change_password=false WHERE id=$1",
                           ctx.principal.user_id, hash_password(new_password))
        await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE user_id=$1 AND id<>$2::uuid AND revoked_at IS NULL",
                           ctx.principal.user_id, ctx.principal.session_id)
    return {"ok": True}


@capability("auth.sessions_list", license_exempt=True)
async def sessions_list(ctx: Ctx, user_id: int | None = None) -> list[dict]:
    """Sessões abertas (navegadores) do usuário. Outros usuários: exige sessions.manage."""
    target = user_id or ctx.principal.user_id
    if target != ctx.principal.user_id:
        ctx.require("sessions.manage")
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT id, host(ip) ip, user_agent, created_at, last_seen_at, expires_at, mfa_passed, id = $2::uuid AS current
               FROM sec.sessions WHERE user_id=$1 AND revoked_at IS NULL AND expires_at > now() ORDER BY last_seen_at DESC""",
            target, ctx.principal.session_id or "00000000-0000-0000-0000-000000000000"))


@capability("auth.sessions_revoke", license_exempt=True, mutates=True)
async def sessions_revoke(ctx: Ctx, session_id: str | None = None, all_others: bool = False, user_id: int | None = None) -> dict:
    """Encerra uma sessão, ou todas as outras do usuário."""
    target = user_id or ctx.principal.user_id
    if target != ctx.principal.user_id:
        ctx.require("sessions.manage")
    async with connection() as conn:
        if all_others:
            r = await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE user_id=$1 AND revoked_at IS NULL "
                                   "AND id IS DISTINCT FROM $2::uuid", target, ctx.principal.session_id)
        else:
            r = await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE id=$1::uuid AND user_id=$2 AND revoked_at IS NULL",
                                   session_id, target)
    return {"revoked": int(r.split()[-1])}


@capability("users.list", permission="users.manage")
async def users_list(ctx: Ctx) -> list[dict]:
    """Lista usuários com perfis, MFA e último acesso."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT u.id, u.email, u.display_name, u.department, u.auth_provider, u.mfa_enabled, u.status, u.must_change_password,
                      u.external_id IS NOT NULL sso_linked, u.created_at,
                      u.last_login_at, coalesce(array_agg(r.code) FILTER (WHERE r.code IS NOT NULL), '{}') roles
               FROM sec.users u LEFT JOIN sec.user_roles ur ON ur.user_id=u.id LEFT JOIN sec.roles r ON r.id=ur.role_id
               GROUP BY u.id ORDER BY u.display_name"""))


@capability("users.create", permission="users.manage", mutates=True)
async def users_create(ctx: Ctx, email: str, display_name: str, roles: list[str], password: str | None = None,
                       auth_provider: str = "local", department: str | None = None, generate_password: bool = False) -> dict:
    """Cria usuário. Respeita o limite max_users da licença. generate_password: o Provixa.IA cria uma senha
    temporária (devolvida só agora) e exige a troca no primeiro acesso."""
    temp = None
    if generate_password and auth_provider == "local":
        from testpilot.services.sso import generate_password as _gen
        password = temp = _gen()
    from testpilot.licensing.manager import license_manager
    async with transaction() as conn:
        count = await conn.fetchval("SELECT count(*) FROM sec.users WHERE status <> 'disabled'")
        if count >= license_manager.limit("max_users"):
            raise AppError("license_limit", f"Limite de {license_manager.limit('max_users')} usuários da licença atingido")
        pwh = None
        if auth_provider == "local":
            if not password:
                raise AppError("password_required", "Informe a senha inicial")
            problems = password_problems(password, (await _policy(conn)).get("password_min_length", 12),
                                         email=email, name=display_name)
            if problems:
                raise AppError("weak_password", "Senha fraca: " + ", ".join(problems))
            pwh = hash_password(password)
        try:
            uid = await conn.fetchval("INSERT INTO sec.users (email, display_name, password_hash, auth_provider, department, "
                                      "must_change_password, invited_by) VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING id",
                                      email, display_name, pwh, auth_provider, department, temp is not None, ctx.principal.user_id)
        except Exception as e:  # noqa: BLE001
            if "unique" in str(e).lower():
                raise Conflict("email_exists", "E-mail já cadastrado") from e
            raise
        await _set_roles(conn, uid, roles)
    return {"id": uid, **({"temporary_password": temp, "must_change": True} if temp else {})}


async def _set_roles(conn, user_id: int, roles: list[str], project_id: int | None = None) -> None:
    ids = await conn.fetch("SELECT id, code FROM sec.roles WHERE code = ANY($1)", roles)
    if len(ids) != len(set(roles)):
        raise AppError("unknown_role", "Perfil desconhecido")
    await conn.execute("DELETE FROM sec.user_roles WHERE user_id=$1 AND project_id IS NOT DISTINCT FROM $2", user_id, project_id)
    for r in ids:
        await conn.execute("INSERT INTO sec.user_roles (user_id, role_id, project_id) VALUES ($1,$2,$3)", user_id, r["id"], project_id)


async def _ensure_other_admin(conn, user_id: int) -> None:
    """Nunca deixa o sistema sem um administrador global ativo."""
    others = await conn.fetchval(
        """SELECT count(DISTINCT u.id) FROM sec.users u JOIN sec.user_roles ur ON ur.user_id=u.id
           WHERE ur.role_id=1 AND ur.project_id IS NULL AND u.status='active' AND u.id<>$1""", user_id)
    if not others:
        raise Conflict("last_admin", "Este é o último administrador ativo. Cadastre outro administrador antes.")


@capability("users.set_roles", permission="users.manage", mutates=True)
async def users_set_roles(ctx: Ctx, user_id: int, roles: list[str], project_id: int | None = None) -> dict:
    """Define os perfis do usuário (globais ou de um projeto)."""
    async with transaction() as conn:
        if project_id is None and "admin" not in roles:
            await _ensure_other_admin(conn, user_id)
        await _set_roles(conn, user_id, roles, project_id)
        await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE user_id=$1 AND revoked_at IS NULL AND $1<>$2",
                           user_id, ctx.principal.user_id or 0)   # permissões mudaram: entra de novo
    return {"ok": True}


@capability("users.reset_mfa", permission="users.manage", mutates=True)
async def users_reset_mfa(ctx: Ctx, user_id: int) -> dict:
    """Desliga o MFA de outro usuário (aparelho perdido). Ele configura de novo no próximo login."""
    if user_id == ctx.principal.user_id:
        raise AppError("self_reset", "Para o seu próprio MFA, use a troca de aparelho no seu perfil")
    async with transaction() as conn:
        await conn.execute("UPDATE sec.users SET mfa_enabled=false, mfa_secret_enc=NULL, mfa_pending_enc=NULL, mfa_last_step=NULL "
                           "WHERE id=$1", user_id)
        await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE user_id=$1 AND revoked_at IS NULL", user_id)
    return {"ok": True}


@capability("users.set_status", permission="users.manage", mutates=True)
async def users_set_status(ctx: Ctx, user_id: int, status: str) -> dict:
    """Ativa ou desativa um usuário (desativar encerra as sessões)."""
    if status not in ("active", "disabled"):
        raise AppError("bad_status", "Status inválido")
    if status == "disabled" and user_id == ctx.principal.user_id:
        raise AppError("self_disable", "Você não pode desativar o próprio usuário")
    async with transaction() as conn:
        if status == "disabled":
            await _ensure_other_admin(conn, user_id)
        await conn.execute("UPDATE sec.users SET status=$2 WHERE id=$1", user_id, status)
        if status == "disabled":
            await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE user_id=$1 AND revoked_at IS NULL", user_id)
    return {"ok": True}


@capability("api_tokens.create", license_exempt=False, mutates=True)
async def api_tokens_create(ctx: Ctx, name: str, scopes: list[str] | None = None, expires_days: int | None = 90) -> dict:
    """Cria token de API para cliente MCP ou CI. O valor aparece só uma vez."""
    _user_only(ctx)   # token não cria token (evita persistência de um token vazado)
    if expires_days is None or not 1 <= int(expires_days) <= 365:
        raise AppError("bad_expiry", "Validade do token: de 1 a 365 dias")
    if scopes:
        unknown = set(scopes) - set(ctx.principal.permissions)
        if unknown:
            raise AppError("scope_not_owned", f"Você não tem estas permissões: {', '.join(sorted(unknown))}")
    token = new_opaque_token("tpk")
    async with connection() as conn:
        tid = await conn.fetchval(
            """INSERT INTO sec.api_tokens (user_id, name, prefix, token_hash, scopes, expires_at)
               VALUES ($1,$2,$3,$4,$5, CASE WHEN $6::int IS NULL THEN NULL ELSE now() + make_interval(days => $6::int) END)
               RETURNING id""", ctx.principal.user_id, name, token[:10], sha256(token), scopes or [], expires_days)
    return {"id": tid, "token": token}


@capability("api_tokens.list")
async def api_tokens_list(ctx: Ctx) -> list[dict]:
    """Tokens de API do usuário."""
    async with connection() as conn:
        return rows(await conn.fetch("SELECT id, name, prefix, scopes, last_used_at, expires_at, revoked_at, created_at "
                                     "FROM sec.api_tokens WHERE user_id=$1 ORDER BY created_at DESC", ctx.principal.user_id))


@capability("api_tokens.revoke", mutates=True)
async def api_tokens_revoke(ctx: Ctx, token_id: int) -> dict:
    """Revoga um token de API."""
    async with connection() as conn:
        r = await conn.execute("UPDATE sec.api_tokens SET revoked_at=now() WHERE id=$1 AND (user_id=$2 OR $3)",
                               token_id, ctx.principal.user_id, ctx.principal.can("users.manage"))
    if r.endswith("0"):
        raise NotFound("token_not_found", "Token não encontrado")
    return {"ok": True}


@capability("security.policies_get", permission="users.manage")
async def policies_get(ctx: Ctx) -> dict:
    """Políticas de segurança (MFA, sessão, bloqueio, rede)."""
    async with connection() as conn:
        return await _policy(conn)


@capability("security.policies_set", permission="users.manage", mutates=True)
async def policies_set(ctx: Ctx, policies: dict) -> dict:
    """Altera políticas de segurança."""
    allowed = {"mfa_required", "session_idle_minutes", "lockout_attempts", "lockout_minutes", "allowed_cidrs", "password_min_length"}
    bad = set(policies) - allowed
    if bad:
        raise AppError("bad_policy", f"Chaves inválidas: {', '.join(bad)}")
    import ipaddress
    for c in policies.get("allowed_cidrs") or []:
        try:
            ipaddress.ip_network(str(c), strict=False)
        except ValueError as e:
            raise AppError("bad_cidr", f"Faixa de rede inválida: {c}") from e
    ranges = {"session_idle_minutes": (5, 720), "lockout_attempts": (3, 20), "lockout_minutes": (1, 1440), "password_min_length": (10, 64)}
    for k, (lo, hi) in ranges.items():
        if k in policies and not lo <= int(policies[k]) <= hi:
            raise AppError("bad_policy", f"{k}: use um valor entre {lo} e {hi}")
    if policies.get("allowed_cidrs") and ctx.principal.ip and not _ip_allowed(policies, ctx.principal.ip):
        raise AppError("would_lock_out", "A faixa informada não inclui o seu IP atual: você perderia o acesso")
    async with connection() as conn:
        v = await conn.fetchval("UPDATE core.settings SET value = value || $1, updated_by=$2, updated_at=now() "
                                "WHERE key='security' RETURNING value", policies, ctx.principal.user_id)
    return v


@capability("audit.list", permission="audit.read")
async def audit_list(ctx: Ctx, limit: int = 100, action_prefix: str | None = None, actor_id: str | None = None) -> list[dict]:
    """Trilha de auditoria (mais recentes primeiro)."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT id, ts, actor_kind, actor_id, action, target_kind, target_id, project_id, host(ip) ip, details,
                      encode(hash,'hex') hash
               FROM audit.events WHERE ($1::text IS NULL OR action LIKE $1 || '%') AND ($2::text IS NULL OR actor_id=$2)
               ORDER BY ts DESC, id DESC LIMIT $3""", action_prefix, actor_id, min(limit, 1000)))


@capability("audit.verify_chain", permission="audit.read")
async def audit_verify(ctx: Ctx, limit: int = 100000) -> dict:
    """Recalcula a cadeia de hashes (seguindo prev_hash → hash) e aponta o primeiro registro adulterado ou removido."""
    import hashlib
    async with connection() as conn:
        recs = await conn.fetch("SELECT id, ts, actor_kind, actor_id, action, target_kind, target_id, project_id, details::text d,"
                                " prev_hash, hash FROM audit.events LIMIT $1", limit)
        head = bytes(await conn.fetchval("SELECT last_hash FROM audit.chain_head WHERE id=1"))
    by_prev = {bytes(r["prev_hash"]): r for r in recs}
    prev, checked = b"\x00", 0
    while prev in by_prev:
        r = by_prev.pop(prev)
        fields = [r["ts"], r["actor_kind"], r["actor_id"], r["action"], r["target_kind"], r["target_id"], r["project_id"], r["d"]]
        txt = "|".join(_pg_text(x) for x in fields if x is not None)   # mesmo formato do concat_ws no gatilho
        h = hashlib.sha256(prev + txt.encode()).digest()
        if bytes(r["hash"]) != h:
            return {"ok": False, "first_bad_id": r["id"], "checked": checked, "reason": "conteúdo alterado"}
        prev, checked = h, checked + 1
    if by_prev or (len(recs) < limit and prev != head):
        return {"ok": False, "checked": checked, "reason": "registro removido ou cadeia quebrada",
                "orphans": sorted(r["id"] for r in by_prev.values())[:20]}
    return {"ok": True, "checked": checked}


def _pg_text(v) -> str:
    if isinstance(v, datetime):  # mesmo formato do gatilho: to_char(ts AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US')
        v = v.astimezone(timezone.utc)
        return v.strftime("%Y-%m-%d %H:%M:%S") + f".{v.microsecond:06d}"
    return str(v)
