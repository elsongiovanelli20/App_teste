"""SSO por OpenID Connect (Keycloak em primeiro lugar; serve para Entra ID, Okta, Google Workspace, Authentik...),
convites de acesso e senhas temporárias.

Fluxo do login SSO (Authorization Code + PKCE):
  /api/auth/sso/start  → guarda state/nonce/verifier e redireciona para o provedor
  /api/auth/sso/callback → troca o code pelo id_token, valida (assinatura JWKS, iss, aud, exp, nonce), acha/cria o usuário
                           e redireciona para a interface com um código de uso único (#/sso/<código>), nunca com tokens na URL
  /api/auth/sso/exchange → a interface troca o código (válido por 2 minutos, uma vez) pela sessão
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
import string
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx

from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, Conflict, NotFound, Unauthorized
from testpilot.db.pool import connection, rows, transaction
from testpilot.security.auth import hash_password, new_opaque_token, password_problems, sha256
from testpilot.services.audit import record

_DISCOVERY: dict[str, tuple[float, dict]] = {}
_JWKS: dict[str, Any] = {}


# ---------------- utilidades ----------------
def generate_password(length: int = 16) -> str:
    """Senha forte e legível (sem 0/O, 1/l/I): letras, dígitos e um símbolo."""
    alpha = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    while True:
        core = [secrets.choice(alpha) for _ in range(length - 2)] + [secrets.choice("23456789"), secrets.choice("!@#%*+?")]
        secrets.SystemRandom().shuffle(core)
        pw = "".join(core)
        if any(c.islower() for c in pw) and any(c.isupper() for c in pw):
            return pw


async def sso_settings(conn=None) -> dict:
    async def q(c):
        return await c.fetchval("SELECT value FROM core.settings WHERE key='sso'") or {}
    if conn is not None:
        return await q(conn)
    async with connection() as c:
        return await q(c)


async def _discovery(issuer: str) -> dict:
    issuer = issuer.rstrip("/")
    hit = _DISCOVERY.get(issuer)
    if hit and hit[0] > time.time():
        return hit[1]
    async with httpx.AsyncClient(timeout=15) as http:
        r = await http.get(f"{issuer}/.well-known/openid-configuration")
        r.raise_for_status()
        d = r.json()
    if d.get("issuer", "").rstrip("/") != issuer:
        raise AppError("sso_issuer_mismatch", f"O provedor se identifica como {d.get('issuer')!r}, diferente do emissor configurado")
    _DISCOVERY[issuer] = (time.time() + 3600, d)
    return d


async def _client_secret(conn, cfg: dict) -> str | None:
    from testpilot.services.admin import secret_value
    ref = cfg.get("client_secret_ref")
    return await secret_value(conn, ref=ref) if ref else None


def _redirect_uri(cfg: dict, base: str) -> str:
    return (cfg.get("public_url") or base).rstrip("/") + "/api/auth/sso/callback"


def _claim(claims: dict, path: str) -> Any:
    cur: Any = claims
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def idp_roles(claims: dict, client_id: str) -> set[str]:
    """Papéis do Keycloak (realm e do client) e grupos, como o Provixa.IA enxerga para o mapeamento."""
    out: set[str] = set()
    for r in (_claim(claims, "realm_access.roles") or []):
        out.add(f"realm:{r}")
        out.add(str(r))
    for r in (_claim(claims, f"resource_access.{client_id}.roles") or []):
        out.add(f"client:{r}")
        out.add(str(r))
    for g in (claims.get("groups") or []):
        out.add(f"group:{str(g).strip('/')}")
    for r in (claims.get("roles") or []):           # Entra ID / Okta
        out.add(str(r))
    return out


def map_roles(cfg: dict, claims: dict) -> list[str]:
    mapping: dict = cfg.get("role_map") or {}
    have = idp_roles(claims, cfg.get("client_id", ""))
    return sorted({prov for idp, prov in mapping.items() if idp in have})


# ---------------- configuração (Administração > SSO) ----------------
@capability("sso.get", permission="users.manage")
async def sso_get(ctx: Ctx) -> dict:
    """Configuração do SSO (sem o segredo do client)."""
    cfg = await sso_settings()
    return {**{k: v for k, v in cfg.items() if k != "client_secret_ref"}, "has_secret": bool(cfg.get("client_secret_ref"))}


@capability("sso.configure", permission="users.manage", mutates=True)
async def sso_configure(ctx: Ctx, issuer: str, client_id: str, client_secret: str | None = None, enabled: bool = True,
                        provider: str = "keycloak", scopes: str = "openid profile email", auto_provision: bool = False,
                        default_roles: list[str] | None = None, role_map: dict | None = None, allowed_domains: list[str] | None = None,
                        button_label: str = "Entrar com SSO", local_login: str = "all", public_url: str | None = None) -> dict:
    """Configura o SSO OpenID Connect. issuer do Keycloak: https://<host>/realms/<realm>.
    local_login: all (senha local para todos), admins (só administradores, para emergência) ou off."""
    from testpilot.services.admin import vault
    issuer = issuer.strip().rstrip("/")
    if not issuer.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        raise AppError("sso_https", "Use HTTPS no emissor (http só para testes locais)")
    if local_login not in ("all", "admins", "off"):
        raise AppError("bad_local_login", "local_login: all, admins ou off")
    if local_login == "off" and enabled:
        raise AppError("keep_breakglass", "Mantenha ao menos 'admins' para ter acesso de emergência se o provedor cair")
    async with transaction() as conn:
        roles = {r["code"] for r in await conn.fetch("SELECT code FROM sec.roles")}
        bad = [r for r in (default_roles or []) + list((role_map or {}).values()) if r not in roles]
        if bad:
            raise AppError("unknown_role", f"Perfis desconhecidos: {', '.join(sorted(set(bad)))}")
        cfg = await sso_settings(conn)
        ref = cfg.get("client_secret_ref") or "cofre://sso/oidc"
        if client_secret:
            nonce, ct = vault.encrypt(client_secret.encode(), aad=ref.encode())
            await conn.execute("""INSERT INTO sec.secrets (ref, kind, nonce, ciphertext, created_by) VALUES ($1,'sso',$2,$3,$4)
                                  ON CONFLICT (ref) DO UPDATE SET nonce=EXCLUDED.nonce, ciphertext=EXCLUDED.ciphertext, rotated_at=now()""",
                               ref, nonce, ct, ctx.principal.user_id)
        new = {"enabled": enabled, "provider": provider, "issuer": issuer, "client_id": client_id.strip(),
               "client_secret_ref": ref if (client_secret or cfg.get("client_secret_ref")) else None,
               "scopes": scopes, "auto_provision": auto_provision, "default_roles": default_roles or ["viewer"],
               "role_map": role_map or {}, "allowed_domains": [d.lower().lstrip("@") for d in (allowed_domains or []) if d.strip()],
               "button_label": button_label or "Entrar com SSO", "local_login": local_login,
               "public_url": (public_url or "").rstrip("/") or None}
        await conn.execute("INSERT INTO core.settings (key, value) VALUES ('sso', $1) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", new)
    _DISCOVERY.pop(issuer, None)
    await record(ctx, action="sso.configured", target_kind="settings", target_id="sso",
                 details={"issuer": issuer, "client_id": client_id, "enabled": enabled, "local_login": local_login})
    return {"ok": True}


@capability("sso.test", permission="users.manage")
async def sso_test(ctx: Ctx, issuer: str | None = None, client_id: str | None = None, client_secret: str | None = None) -> dict:
    """Testa o provedor passo a passo: descoberta, chaves de assinatura (JWKS) e credencial do client."""
    from testpilot.netcfg import explain_tls_error
    cfg = await sso_settings()
    issuer = (issuer or cfg.get("issuer") or "").rstrip("/")
    client_id = client_id or cfg.get("client_id")
    steps: list[dict] = []

    def step(name, ok, detail="", hint=None):
        steps.append({"name": name, "ok": ok, "detail": detail, **({"hint": hint} if hint else {})})
    if not issuer:
        return {"ok": False, "steps": [{"name": "Emissor", "ok": False, "detail": "Informe o emissor (issuer)"}]}
    try:
        d = await _discovery(issuer)
        step("Descoberta (.well-known/openid-configuration)", True, d.get("issuer", ""))
    except Exception as e:  # noqa: BLE001
        step("Descoberta (.well-known/openid-configuration)", False, str(e)[:300],
             explain_tls_error(e) or "Confira o emissor: no Keycloak é https://<host>/realms/<realm>")
        return {"ok": False, "steps": steps}
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            j = (await http.get(d["jwks_uri"])).json()
        step("Chaves de assinatura (JWKS)", bool(j.get("keys")), f"{len(j.get('keys', []))} chave(s)")
    except Exception as e:  # noqa: BLE001
        step("Chaves de assinatura (JWKS)", False, str(e)[:300], explain_tls_error(e))
    pkce = "S256" in (d.get("code_challenge_methods_supported") or ["S256"])
    step("PKCE S256", pkce, "suportado" if pkce else "o provedor não anuncia PKCE S256")
    if client_id:
        secret = client_secret
        if not secret:
            async with connection() as conn:
                secret = await _client_secret(conn, cfg)
        # client_credentials só funciona com "Service accounts" ligado; o erro distingue client inexistente de segredo errado
        try:
            async with httpx.AsyncClient(timeout=15) as http:
                r = await http.post(d["token_endpoint"], data={"grant_type": "client_credentials", "client_id": client_id,
                                                               **({"client_secret": secret} if secret else {})})
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            err = body.get("error")
            if r.status_code == 200 or err in ("unauthorized_client", "unsupported_grant_type"):
                step("Client e segredo", True, "aceitos pelo provedor" if r.status_code == 200 else
                     "client existe (Service accounts desligado: normal para login de usuários)")
            elif err == "invalid_client":
                step("Client e segredo", False, body.get("error_description", "invalid_client"),
                     "Client ID ou segredo errado. No Keycloak: Clients > <client> > Credentials > Client secret.")
            else:
                step("Client e segredo", False, f"{r.status_code} {err or ''} {body.get('error_description', '')}".strip())
        except Exception as e:  # noqa: BLE001
            step("Client e segredo", False, str(e)[:300], explain_tls_error(e))
    return {"ok": all(s["ok"] for s in steps), "steps": steps,
            "redirect_uri_hint": "Cadastre no client do Keycloak: Valid redirect URIs = <endereço do Provixa.IA>/api/auth/sso/callback"}


# ---------------- login SSO ----------------
async def public_config() -> dict:
    cfg = await sso_settings()
    ok = bool(cfg.get("enabled") and cfg.get("issuer") and cfg.get("client_id"))
    return {"enabled": ok, "button_label": cfg.get("button_label") or "Entrar com SSO",
            "provider": cfg.get("provider") or "keycloak", "local_login": cfg.get("local_login", "all")}


async def start(base_url: str, invite_token: str | None = None) -> str:
    cfg = await sso_settings()
    if not (cfg.get("enabled") and cfg.get("issuer") and cfg.get("client_id")):
        raise AppError("sso_disabled", "SSO não configurado")
    d = await _discovery(cfg["issuer"])
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    async with transaction() as conn:
        await conn.execute("DELETE FROM sec.sso_flows WHERE created_at < now() - interval '1 hour'")
        await conn.execute("INSERT INTO sec.sso_flows (state, nonce, verifier, invite_hash) VALUES ($1,$2,$3,$4)",
                           state, nonce, verifier, sha256(invite_token) if invite_token else None)
    q = {"response_type": "code", "client_id": cfg["client_id"], "redirect_uri": _redirect_uri(cfg, base_url),
         "scope": cfg.get("scopes") or "openid profile email", "state": state, "nonce": nonce,
         "code_challenge": challenge, "code_challenge_method": "S256"}
    return f"{d['authorization_endpoint']}?{urlencode(q)}"


async def callback(base_url: str, code: str, state: str, ip: str | None) -> str:
    """Valida o retorno do provedor e devolve o caminho da interface com o código de uso único."""
    import jwt
    cfg = await sso_settings()
    async with transaction() as conn:
        flow = await conn.fetchrow("DELETE FROM sec.sso_flows WHERE state=$1 AND created_at > now() - interval '10 minutes' "
                                   "AND used_at IS NULL RETURNING *", state)
    if not flow:
        raise Unauthorized("sso_state", "Login SSO expirado ou repetido. Tente entrar de novo.")
    d = await _discovery(cfg["issuer"])
    async with connection() as conn:
        secret = await _client_secret(conn, cfg)
    async with httpx.AsyncClient(timeout=20) as http:
        r = await http.post(d["token_endpoint"], data={"grant_type": "authorization_code", "code": code,
                                                       "redirect_uri": _redirect_uri(cfg, base_url), "client_id": cfg["client_id"],
                                                       "code_verifier": flow["verifier"], **({"client_secret": secret} if secret else {})})
    if r.status_code != 200:
        raise Unauthorized("sso_token", f"O provedor recusou o código: {r.text[:200]}")
    id_token = r.json().get("id_token")
    if not id_token:
        raise Unauthorized("sso_no_id_token", "O provedor não devolveu id_token (inclua o escopo openid)")
    jwk_client = _JWKS.get(d["jwks_uri"]) or _JWKS.setdefault(d["jwks_uri"], jwt.PyJWKClient(d["jwks_uri"], cache_keys=True))
    key = await asyncio.to_thread(jwk_client.get_signing_key_from_jwt, id_token)
    claims = jwt.decode(id_token, key.key, algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "PS256"],
                        audience=cfg["client_id"], issuer=d["issuer"], leeway=60,
                        options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    if claims.get("nonce") != flow["nonce"]:
        raise Unauthorized("sso_nonce", "Resposta do provedor não corresponde a este login")
    user_id = await _resolve_user(cfg, claims, flow["invite_hash"], ip)
    handoff = secrets.token_urlsafe(32)
    async with transaction() as conn:
        await conn.execute("INSERT INTO sec.sso_flows (state, nonce, verifier, handoff_hash, user_id) VALUES ($1,'-','-',$2,$3)",
                           "h:" + secrets.token_urlsafe(16), sha256(handoff), user_id)
    return f"/#/sso/{handoff}"


async def _resolve_user(cfg: dict, claims: dict, invite_hash: bytes | None, ip: str | None) -> int:
    from testpilot.services.identity import _set_roles
    sub = str(claims["sub"])
    email = (claims.get("email") or claims.get("preferred_username") or "").strip().lower()
    verified = claims.get("email_verified", True) is not False
    name = claims.get("name") or " ".join(x for x in (claims.get("given_name"), claims.get("family_name")) if x) or email
    mapped = map_roles(cfg, claims)
    async with transaction() as conn:
        u = await conn.fetchrow("SELECT id, status FROM sec.users WHERE external_id=$1 AND auth_provider IN ('oidc','local')", sub)
        if not u and email and verified:
            u = await conn.fetchrow("SELECT id, status FROM sec.users WHERE email=$1", email)
            if u:
                await conn.execute("UPDATE sec.users SET external_id=$2 WHERE id=$1 AND external_id IS NULL", u["id"], sub)
        created = False
        if not u:
            inv = None
            if invite_hash:
                inv = await conn.fetchrow("SELECT * FROM sec.invites WHERE token_hash=$1 AND accepted_at IS NULL AND revoked_at IS NULL "
                                          "AND expires_at > now() FOR UPDATE", invite_hash)
                if inv and inv["email"].lower() != email:
                    raise Unauthorized("sso_invite_email", f"Este convite é para {inv['email']}; você entrou no provedor como {email}.")
            if not inv:
                inv = await conn.fetchrow("SELECT * FROM sec.invites WHERE email=$1 AND accepted_at IS NULL AND revoked_at IS NULL "
                                          "AND expires_at > now() ORDER BY created_at DESC LIMIT 1 FOR UPDATE", email) if email else None
            domain = email.rsplit("@", 1)[-1] if "@" in email else ""
            allowed = cfg.get("allowed_domains") or []
            if not inv and not (cfg.get("auto_provision") and verified and email and (not allowed or domain in allowed)):
                raise Unauthorized("sso_not_allowed", f"{email or 'Este usuário'} ainda não tem acesso ao Provixa.IA. "
                                                      "Peça um convite a um administrador.")
            from testpilot.licensing.manager import license_manager
            n = await conn.fetchval("SELECT count(*) FROM sec.users WHERE status <> 'disabled'")
            if n >= license_manager.limit("max_users"):
                raise Unauthorized("license_limit", "Limite de usuários da licença atingido")
            uid = await conn.fetchval("INSERT INTO sec.users (email, display_name, auth_provider, external_id, invited_by) "
                                      "VALUES ($1,$2,'oidc',$3,$4) RETURNING id", email, (inv and inv["display_name"]) or name, sub,
                                      inv["invited_by"] if inv else None)
            if inv:
                await _apply_invite_roles(conn, uid, inv)
                await conn.execute("UPDATE sec.invites SET accepted_at=now(), user_id=$2 WHERE id=$1", inv["id"], uid)
            else:
                await _set_roles(conn, uid, mapped or list(cfg.get("default_roles") or ["viewer"]))
            u = {"id": uid, "status": "active"}
            created = True
        if u["status"] != "active":
            raise Unauthorized("user_disabled", "Usuário desativado no Provixa.IA")
        if mapped and not created:
            await _sync_roles(conn, u["id"], mapped)
        await conn.execute("UPDATE sec.users SET last_login_at=now() WHERE id=$1", u["id"])
        await conn.execute("INSERT INTO audit.events (actor_kind, actor_id, action, ip, details) VALUES ('user',$1,'auth.sso_login',$2::inet,$3)",
                           str(u["id"]), ip, {"sub": sub, "created": created, "roles": mapped})
    return u["id"]


async def _sync_roles(conn, user_id: int, roles: list[str]) -> None:
    """Papéis globais vêm do provedor; nunca tira o último administrador ativo."""
    from testpilot.services.identity import _set_roles
    is_admin = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM sec.user_roles WHERE user_id=$1 AND role_id=1 AND project_id IS NULL)", user_id)
    if is_admin and "admin" not in roles:
        others = await conn.fetchval("""SELECT count(DISTINCT u.id) FROM sec.users u JOIN sec.user_roles ur ON ur.user_id=u.id
                                        WHERE ur.role_id=1 AND ur.project_id IS NULL AND u.status='active' AND u.id<>$1""", user_id)
        if not others:
            roles = roles + ["admin"]
    await _set_roles(conn, user_id, roles)


async def _apply_invite_roles(conn, user_id: int, inv) -> None:
    from testpilot.services.identity import _set_roles
    roles = list(inv["roles"] or ["viewer"])
    if inv["project_ids"]:
        for pid in inv["project_ids"]:
            await _set_roles(conn, user_id, roles, pid)
    else:
        await _set_roles(conn, user_id, roles)


async def exchange(handoff: str, ip: str | None, user_agent: str | None) -> dict:
    from testpilot.config import get_settings
    from testpilot.security.auth import issue_access_token
    s = get_settings()
    async with transaction() as conn:
        f = await conn.fetchrow("UPDATE sec.sso_flows SET used_at=now() WHERE handoff_hash=$1 AND used_at IS NULL "
                                "AND created_at > now() - interval '2 minutes' RETURNING user_id, state", sha256(handoff))
        if not f:
            raise Unauthorized("sso_handoff", "Código de entrada expirado. Entre de novo.")
        await conn.execute("DELETE FROM sec.sso_flows WHERE state=$1", f["state"])
        refresh = new_opaque_token("tpr")
        # a verificação em duas etapas fica a cargo do provedor (Keycloak: OTP/WebAuthn na política do realm)
        sid = await conn.fetchval("""INSERT INTO sec.sessions (user_id, refresh_hash, mfa_passed, ip, user_agent, expires_at)
                                     VALUES ($1,$2,true,$3::inet,$4, now() + make_interval(hours => $5)) RETURNING id""",
                                  f["user_id"], sha256(refresh), ip, user_agent, s.refresh_token_hours)
    return {"access_token": issue_access_token(s.jwt_secret, user_id=f["user_id"], session_id=str(sid), mfa=True,
                                               minutes=s.access_token_minutes),
            "refresh_token": refresh, "mfa_required": False, "mfa_setup_required": False, "sso": True}


# ---------------- convites ----------------
@capability("users.invite", permission="users.manage", mutates=True)
async def users_invite(ctx: Ctx, email: str, roles: list[str], display_name: str | None = None, project_ids: list[int] | None = None,
                       method: str = "any", expires_days: int = 7, message: str | None = None) -> dict:
    """Convida uma pessoa: gera um link de uso único (o token só aparece agora). method: password (cria senha),
    sso (entra pelo provedor) ou any. Com project_ids, os perfis valem só nesses projetos."""
    from testpilot.services.identity import _set_roles  # noqa: F401 - valida perfis abaixo
    email = (email or "").strip().lower()
    if "@" not in email or len(email) > 254:
        raise AppError("bad_email", "Informe um e-mail válido")
    if method not in ("password", "sso", "any"):
        raise AppError("bad_method", "method: password, sso ou any")
    async with transaction() as conn:
        if await conn.fetchval("SELECT 1 FROM sec.users WHERE email=$1", email):
            raise Conflict("email_exists", "Já existe usuário com este e-mail")
        known = {r["code"] for r in await conn.fetch("SELECT code FROM sec.roles")}
        if not roles or any(r not in known for r in roles):
            raise AppError("unknown_role", "Escolha perfis válidos")
        await conn.execute("UPDATE sec.invites SET revoked_at=now() WHERE email=$1 AND accepted_at IS NULL AND revoked_at IS NULL", email)
        token = new_opaque_token("tpi")
        iid = await conn.fetchval(
            """INSERT INTO sec.invites (token_hash, email, display_name, roles, project_ids, method, message, invited_by, expires_at)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8, now() + make_interval(days => $9)) RETURNING id""",
            sha256(token), email, display_name, roles, project_ids or [], method, message, ctx.principal.user_id,
            max(1, min(int(expires_days), 30)))
    await record(ctx, action="users.invited", target_kind="invite", target_id=iid, details={"email": email, "roles": roles})
    return {"id": iid, "path": f"/#/convite/{token}", "expires_days": expires_days}


@capability("users.invites", permission="users.manage")
async def users_invites(ctx: Ctx) -> list[dict]:
    """Convites pendentes, aceitos e expirados."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT i.id, i.email, i.display_name, i.roles, i.project_ids, i.method, i.expires_at, i.accepted_at, i.revoked_at, i.created_at,
                      u.display_name invited_by,
                      CASE WHEN i.accepted_at IS NOT NULL THEN 'accepted' WHEN i.revoked_at IS NOT NULL THEN 'revoked'
                           WHEN i.expires_at < now() THEN 'expired' ELSE 'pending' END status
               FROM sec.invites i LEFT JOIN sec.users u ON u.id=i.invited_by ORDER BY i.created_at DESC LIMIT 300"""))


@capability("users.invite_revoke", permission="users.manage", mutates=True)
async def users_invite_revoke(ctx: Ctx, invite_id: int) -> dict:
    async with connection() as conn:
        ok = await conn.fetchval("UPDATE sec.invites SET revoked_at=now() WHERE id=$1 AND accepted_at IS NULL RETURNING true", invite_id)
    if not ok:
        raise NotFound("invite_not_found", "Convite não encontrado ou já aceito")
    await record(ctx, action="users.invite_revoked", target_kind="invite", target_id=invite_id)
    return {"ok": True}


async def invite_info(token: str) -> dict:
    async with connection() as conn:
        i = await conn.fetchrow("SELECT email, display_name, method, expires_at, message, roles FROM sec.invites WHERE token_hash=$1 "
                                "AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now()", sha256(token))
        if not i:
            raise NotFound("invite_invalid", "Convite inválido, expirado ou já usado")
        roles = [r["name"] for r in await conn.fetch("SELECT name FROM sec.roles WHERE code = ANY($1)", i["roles"])]
        pol = await conn.fetchval("SELECT value FROM core.settings WHERE key='security'") or {}
    sso = await public_config()
    return {"email": i["email"], "display_name": i["display_name"], "method": i["method"], "expires_at": i["expires_at"].isoformat(),
            "message": i["message"], "roles": roles, "sso": sso["enabled"] and i["method"] in ("sso", "any"),
            "password": i["method"] in ("password", "any") and sso.get("local_login") != "off",
            "password_min_length": pol.get("password_min_length", 12), "mfa_required": bool(pol.get("mfa_required"))}


async def invite_accept(token: str, display_name: str, password: str, ip: str | None) -> dict:
    async with transaction() as conn:
        i = await conn.fetchrow("SELECT * FROM sec.invites WHERE token_hash=$1 AND accepted_at IS NULL AND revoked_at IS NULL "
                                "AND expires_at > now() FOR UPDATE", sha256(token))
        if not i:
            raise NotFound("invite_invalid", "Convite inválido, expirado ou já usado")
        if i["method"] == "sso":
            raise AppError("invite_sso_only", "Este convite é para entrar pelo SSO da empresa")
        pol = await conn.fetchval("SELECT value FROM core.settings WHERE key='security'") or {}
        name = (display_name or i["display_name"] or i["email"]).strip()[:120]
        problems = password_problems(password, pol.get("password_min_length", 12), email=i["email"], name=name)
        if problems:
            raise AppError("weak_password", "Senha fraca: " + ", ".join(problems))
        if await conn.fetchval("SELECT 1 FROM sec.users WHERE email=$1", i["email"]):
            raise Conflict("email_exists", "Já existe usuário com este e-mail")
        from testpilot.licensing.manager import license_manager
        n = await conn.fetchval("SELECT count(*) FROM sec.users WHERE status <> 'disabled'")
        if n >= license_manager.limit("max_users"):
            raise AppError("license_limit", "Limite de usuários da licença atingido")
        uid = await conn.fetchval("INSERT INTO sec.users (email, display_name, password_hash, invited_by) VALUES ($1,$2,$3,$4) RETURNING id",
                                  i["email"], name, hash_password(password), i["invited_by"])
        await _apply_invite_roles(conn, uid, i)
        await conn.execute("UPDATE sec.invites SET accepted_at=now(), user_id=$2 WHERE id=$1", i["id"], uid)
        await conn.execute("INSERT INTO audit.events (actor_kind, actor_id, action, ip) VALUES ('user',$1,'users.invite_accepted',$2::inet)",
                           str(uid), ip)
    return {"ok": True, "email": i["email"]}


# ---------------- senhas ----------------
@capability("users.reset_password", permission="users.manage", mutates=True)
async def users_reset_password(ctx: Ctx, user_id: int) -> dict:
    """Gera uma senha temporária (aparece só agora), encerra as sessões e exige a troca no próximo acesso."""
    pw = generate_password()
    async with transaction() as conn:
        u = await conn.fetchrow("SELECT email, auth_provider FROM sec.users WHERE id=$1 FOR UPDATE", user_id)
        if not u:
            raise NotFound("user_not_found", "Usuário não encontrado")
        if u["auth_provider"] == "oidc":
            raise AppError("external_auth", "A senha deste usuário é gerenciada pelo SSO (Keycloak)")
        await conn.execute("UPDATE sec.users SET password_hash=$2, must_change_password=true, failed_attempts=0, locked_until=NULL, "
                           "password_changed_at=now() WHERE id=$1", user_id, hash_password(pw))
        await conn.execute("UPDATE sec.sessions SET revoked_at=now() WHERE user_id=$1 AND revoked_at IS NULL", user_id)
    await record(ctx, action="users.password_reset", target_kind="user", target_id=user_id)
    return {"temporary_password": pw, "email": u["email"], "must_change": True}


@capability("users.generate_password", permission="users.manage")
async def users_generate_password(ctx: Ctx, length: int = 16) -> dict:
    """Sugere uma senha forte (não grava nada)."""
    return {"password": generate_password(max(12, min(int(length), 64)))}
