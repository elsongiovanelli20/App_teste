"""Licença, configurações, cofre de segredos, provedores de IA, projetos, ambientes e pastas."""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, Conflict, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.licensing.manager import license_manager
from testpilot.security import vault


# ---------------- licença ----------------
@capability("license.status", license_exempt=True)
async def license_status(ctx: Ctx) -> dict:
    """Estado da licença: ativa/expirada, validade, módulos, limites e código da instalação."""
    return license_manager.describe()


@capability("license.install", license_exempt=True, permission="license.manage", mutates=True)
async def license_install(ctx: Ctx, token: str) -> dict:
    """Instala uma nova chave de liberação (texto da chave ou conteúdo do arquivo .lic)."""
    return await license_manager.install(token, ctx.principal.user_id)


@capability("license.history", license_exempt=True, permission="license.manage")
async def license_history(ctx: Ctx) -> list[dict]:
    """Histórico de chaves instaladas."""
    async with connection() as conn:
        return rows(await conn.fetch(
            "SELECT license_id, seq, customer, edition, modules, valid_from, valid_until, installed_at, right(token, 6) key_suffix "
            "FROM lic.licenses ORDER BY installed_at DESC"))


# ---------------- configurações ----------------
SETTING_KEYS = {"paths", "evidence", "execution", "ai_policy", "queue_priority", "agents", "defects", "notifications", "ai_guard"}
AGENT_ENGINES = {"auto", "builtin", "picoclaw", "freefall"}
FREEFALL_EXECUTORS = {"playwright", "os"}


def _validate_agents(value: dict) -> dict:
    """Motor e limites dos agentes: valores fora da faixa seriam um jeito fácil de desligar os limites."""
    out: dict = {}
    if "engine" in value:
        if value["engine"] not in AGENT_ENGINES:
            raise AppError("bad_setting", "Motor do agente: auto, builtin, picoclaw ou freefall")
        out["engine"] = value["engine"]
    if "freefall" in value:
        ff = value["freefall"] or {}
        if not isinstance(ff, dict):
            raise AppError("bad_setting", "freefall: objeto com provider, model, executor e max_turns")
        o: dict = {}
        if ff.get("provider"):
            o["provider"] = str(ff["provider"])[:40]
        if ff.get("model"):
            o["model"] = str(ff["model"])[:120]
        ex = ff.get("executor", "playwright")
        if ex not in FREEFALL_EXECUTORS:
            raise AppError("bad_setting", "freefall.executor: playwright ou os")
        o["executor"] = ex
        try:
            o["max_turns"] = int(ff.get("max_turns", 15))
        except (TypeError, ValueError):
            raise AppError("bad_setting", "freefall.max_turns: número inteiro") from None
        if not 1 <= o["max_turns"] <= 60:
            raise AppError("bad_setting", "freefall.max_turns: entre 1 e 60")
        out["freefall"] = o
    for k, lo, hi in (("max_minutes", 1, 240), ("max_actions_per_step", 1, 100), ("max_actions_total", 1, 2000)):
        if k in value:
            try:
                n = int(value[k])
            except (TypeError, ValueError):
                raise AppError("bad_setting", f"{k}: número inteiro") from None
            if not lo <= n <= hi:
                raise AppError("bad_setting", f"{k}: entre {lo} e {hi}")
            out[k] = n
    if "approval_for" in value:
        words = value["approval_for"]
        if isinstance(words, str):
            words = [w.strip() for w in words.split(",")]
        if not isinstance(words, list) or len(words) > 50:
            raise AppError("bad_setting", "approval_for: lista de até 50 palavras")
        out["approval_for"] = [str(w).strip()[:60] for w in words if str(w).strip()]
    return out


@capability("settings.get", permission="projects.read")
async def settings_get(ctx: Ctx) -> dict:
    """Configurações do app (diretório raiz, evidências, execução, política de IA)."""
    async with connection() as conn:
        return {r["key"]: r["value"] for r in await conn.fetch("SELECT key, value FROM core.settings WHERE key = ANY($1)",
                                                               list(SETTING_KEYS))}


@capability("settings.set", permission="settings.manage", mutates=True)
async def settings_set(ctx: Ctx, key: str, value: dict) -> dict:
    """Altera um grupo de configurações (mescla com o valor atual)."""
    if key not in SETTING_KEYS:
        raise AppError("bad_setting", f"Configuração desconhecida: {key}")
    if key == "ai_policy" and value.get("allow_cloud"):
        license_manager.ensure_module("cloud_ai")
    if key == "agents":
        license_manager.ensure_module("agents")
        value = _validate_agents(value)
    if key == "ai_guard":
        ints = {"max_calls_per_minute": (1, 10000), "max_tokens_per_day": (1000, 10**10), "max_same_prompt": (2, 100), "same_prompt_window_min": (1, 1440),
                "breaker_failures": (1, 100), "breaker_pause_min": (1, 1440), "compress_min_chars": (1000, 10**7)}
        clean = {}
        for k, v in (value or {}).items():
            if k in ints and v is not None:
                lo, hi = ints[k]
                clean[k] = max(lo, min(int(v), hi))
            elif k == "compress_rate" and v is not None:
                clean[k] = max(0.3, min(float(v), 0.9))
            elif k == "compress_prose":
                clean[k] = bool(v)
            elif k == "prices_per_mtok_usd" and isinstance(v, dict):
                clean[k] = v
        value = clean
    if key == "defects":
        from testpilot.services.triage import validate_defects_setting
        value = validate_defects_setting(value)
    if key == "notifications":
        from testpilot.services.triage import _validate_url
        value = {"public_url": _validate_url(value["public_url"]) if value.get("public_url") else ""}
    async with connection() as conn:
        return await conn.fetchval("INSERT INTO core.settings (key, value, updated_by) VALUES ($1, $2, $3) "
                                   "ON CONFLICT (key) DO UPDATE SET value = core.settings.value || EXCLUDED.value, "
                                   "updated_by=EXCLUDED.updated_by, updated_at=now() RETURNING value", key, value, ctx.principal.user_id)


async def root_dir() -> Path:
    async with connection() as conn:
        v = await conn.fetchval("SELECT value->>'root' FROM core.settings WHERE key='paths'")
    return Path(v)


PROJECT_TREE = ["fontes", "repositorio-git", "mapeamento", "planos", "codigo", "execucoes"]


async def project_dir(project_key: str) -> Path:
    async with connection() as conn:
        sub = await conn.fetchval("SELECT root_subdir FROM core.projects WHERE key=$1", project_key)
    return (await root_dir()) / (sub or project_key)


@capability("settings.test_root", permission="settings.manage")
async def settings_test_root(ctx: Ctx, path: str | None = None) -> dict:
    """Testa leitura e gravação no diretório raiz e informa o espaço livre."""
    p = Path(path) if path else await root_dir()
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".tp_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        free = shutil.disk_usage(p).free
        return {"ok": True, "path": str(p), "free_gb": round(free / 1e9, 1), "account": os.environ.get("USERNAME") or os.environ.get("USER")}
    except OSError as e:
        return {"ok": False, "path": str(p), "error": str(e)}


# ---------------- cofre ----------------
@capability("secrets.put", permission="settings.manage", mutates=True)
async def secrets_put(ctx: Ctx, ref: str, value: str, kind: str = "generic") -> dict:
    """Grava/atualiza um segredo no cofre (ex.: cofre://ia/openai). O valor nunca é devolvido pela API."""
    if not ref.startswith("cofre://"):
        raise AppError("bad_ref", "A referência deve começar com cofre://")
    nonce, ct = vault.encrypt(value.encode(), aad=ref.encode())
    async with connection() as conn:
        sid = await conn.fetchval(
            """INSERT INTO sec.secrets (ref, kind, nonce, ciphertext, created_by) VALUES ($1,$2,$3,$4,$5)
               ON CONFLICT (ref) DO UPDATE SET nonce=EXCLUDED.nonce, ciphertext=EXCLUDED.ciphertext, rotated_at=now()
               RETURNING id""", ref, kind, nonce, ct, ctx.principal.user_id)
    return {"id": sid, "ref": ref}


@capability("secrets.list", permission="settings.manage")
async def secrets_list(ctx: Ctx) -> list[dict]:
    """Lista referências do cofre (sem valores)."""
    async with connection() as conn:
        return rows(await conn.fetch("SELECT id, ref, kind, created_at, rotated_at FROM sec.secrets ORDER BY ref"))


async def secret_value(conn, secret_id: int | None = None, ref: str | None = None) -> str | None:
    r = await conn.fetchrow("SELECT ref, nonce, ciphertext FROM sec.secrets WHERE id=$1 OR ref=$2", secret_id, ref)
    if not r:
        return None
    return vault.decrypt(r["nonce"], r["ciphertext"], aad=r["ref"].encode()).decode()


# ---------------- IA ----------------
@capability("ai.providers_list", permission="projects.read")
async def ai_providers_list(ctx: Ctx) -> dict:
    """Provedores de IA e roteamento por tarefa."""
    async with connection() as conn:
        prov = rows(await conn.fetch("SELECT p.id, p.code, p.vendor, p.display, p.base_url, p.models, p.is_cloud, p.enabled,"
                                     " s.ref secret_ref FROM ai.providers p LEFT JOIN sec.secrets s ON s.id=p.secret_id ORDER BY p.id"))
        routes = rows(await conn.fetch("SELECT r.task, p.code provider, r.model, fp.code fallback, r.fallback_model FROM ai.task_routes r "
                                       "JOIN ai.providers p ON p.id=r.provider_id LEFT JOIN ai.providers fp ON fp.id=r.fallback_provider"))
    return {"providers": prov, "routes": routes}


@capability("ai.provider_set", permission="settings.manage", mutates=True)
async def ai_provider_set(ctx: Ctx, code: str, enabled: bool | None = None, base_url: str | None = None,
                          secret_ref: str | None = None, models: list[str] | None = None) -> dict:
    """Configura um provedor (endpoint, referência da chave no cofre, modelos, ligado/desligado)."""
    async with connection() as conn:
        p = await conn.fetchrow("SELECT * FROM ai.providers WHERE code=$1", code)
        if not p:
            raise NotFound("provider_not_found", "Provedor não encontrado")
        if enabled and p["is_cloud"]:
            license_manager.ensure_module("cloud_ai")
        sid = await conn.fetchval("SELECT id FROM sec.secrets WHERE ref=$1", secret_ref) if secret_ref else p["secret_id"]
        if secret_ref and not sid:
            raise NotFound("secret_not_found", "Referência não existe no cofre")
        return row(await conn.fetchrow(
            """UPDATE ai.providers SET enabled=COALESCE($2,enabled), base_url=COALESCE($3,base_url), secret_id=$4,
                      models=COALESCE($5,models) WHERE code=$1 RETURNING id, code, enabled, base_url, models""",
            code, enabled, base_url, sid, models))


@capability("ai.route_set", permission="settings.manage", mutates=True)
async def ai_route_set(ctx: Ctx, task: str, provider: str, model: str | None = None,
                       fallback: str | None = None, fallback_model: str | None = None) -> dict:
    """Define qual provedor/modelo atende cada tarefa e qual é o reserva."""
    async with connection() as conn:
        pid = await conn.fetchval("SELECT id FROM ai.providers WHERE code=$1", provider)
        fid = await conn.fetchval("SELECT id FROM ai.providers WHERE code=$1", fallback) if fallback else None
        if not pid:
            raise NotFound("provider_not_found", "Provedor não encontrado")
        await conn.execute("UPDATE ai.task_routes SET provider_id=$2, model=$3, fallback_provider=$4, fallback_model=$5 WHERE task=$1",
                           task, pid, model, fid, fallback_model)
    return {"ok": True}


# ---------------- projetos ----------------
@capability("projects.list", permission="projects.read")
async def projects_list(ctx: Ctx, include_archived: bool = False) -> list[dict]:
    """Projetos visíveis ao usuário, com contagem de planos e última execução."""
    scope = ctx.principal.project_scope
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT p.id, p.key, p.name, p.description, p.app_type, p.max_machines, p.archived_at, p.scope_mode,
                      (SELECT count(*) FROM plan.plans pl WHERE pl.project_id=p.id) plans,
                      (SELECT count(*) FROM kb.sources s WHERE s.project_id=p.id) sources,
                      (SELECT count(*) FROM core.scope_areas a WHERE a.project_id=p.id AND a.included) areas,
                      (SELECT base_url FROM core.environments en WHERE en.project_id=p.id ORDER BY en.id LIMIT 1) base_url,
                      (SELECT max(queued_at) FROM run.executions e WHERE e.project_id=p.id) last_execution_at,
                      (SELECT count(*) FROM run.executions e WHERE e.project_id=p.id AND e.queued_at > now() - interval '30 days') executions_30d,
                      (SELECT round(100.0 * count(*) FILTER (WHERE cr.status='passed') / nullif(count(*), 0)) FROM run.case_runs cr
                        WHERE cr.project_id=p.id AND cr.finished_at > now() - interval '30 days'
                          AND cr.status IN ('passed','failed','error')) pass_rate_30d,
                      (SELECT json_build_object('code', e.code, 'status', e.status, 'summary', e.summary) FROM run.executions e
                        WHERE e.project_id=p.id ORDER BY e.queued_at DESC LIMIT 1) last_execution
               FROM core.projects p
               WHERE ($1 OR p.archived_at IS NULL) AND ($2::bigint[] IS NULL OR p.id = ANY($2))
               ORDER BY p.name""", include_archived, list(scope) if scope is not None else None))


@capability("projects.create", permission="projects.write", mutates=True)
async def projects_create(ctx: Ctx, key: str, name: str, app_type: str = "web", description: str | None = None,
                          base_url: str | None = None, environment: str = "HML", max_machines: int = 3) -> dict:
    """Cria projeto, ambiente inicial e a estrutura de pastas no diretório raiz."""
    key = key.upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,31}", key):
        raise AppError("bad_key", "Chave do projeto: letras maiúsculas, números, - e _ (2 a 32)")
    async with transaction() as conn:
        n = await conn.fetchval("SELECT count(*) FROM core.projects WHERE archived_at IS NULL")
        if n >= license_manager.limit("max_projects"):
            raise AppError("license_limit", "Limite de projetos da licença atingido")
        try:
            pid = await conn.fetchval(
                "INSERT INTO core.projects (key, name, app_type, description, root_subdir, max_machines, created_by)"
                " VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING id", key, name, app_type, description, key, max_machines,
                ctx.principal.user_id)
        except Exception as e:  # noqa: BLE001
            if "unique" in str(e).lower():
                raise Conflict("project_exists", "Já existe projeto com esta chave") from e
            raise
        await conn.execute("INSERT INTO core.environments (project_id, name, kind, base_url) VALUES ($1,$2,'hml',$3)",
                           pid, environment, base_url)
        await conn.execute("INSERT INTO core.folders (project_id, name, path) VALUES ($1,$2,$3::ltree)",
                           pid, name, _ltree(key))
    base = (await root_dir()) / key
    for d in PROJECT_TREE:
        try:
            (base / d).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    return {"id": pid, "key": key, "path": str(base)}


def _ltree(*labels: str) -> str:
    return ".".join(re.sub(r"[^A-Za-z0-9_]", "_", lbl) for lbl in labels)


@capability("projects.get", permission="projects.read")
async def projects_get(ctx: Ctx, project_id: int) -> dict:
    """Detalhes do projeto com ambientes."""
    async with connection() as conn:
        p = row(await conn.fetchrow("SELECT * FROM core.projects WHERE id=$1", project_id))
        if not p:
            raise NotFound("project_not_found", "Projeto não encontrado")
        p["environments"] = rows(await conn.fetch("SELECT id, name, kind, base_url, executable, write_lock, bypass, "
                                                  "credential_secret_id IS NOT NULL has_credential, security_active, db_secret_id IS NOT NULL has_database, api_spec_url FROM core.environments "
                                                  "WHERE project_id=$1 ORDER BY id", project_id))
    return p


@capability("projects.update", permission="projects.write", mutates=True)
async def projects_update(ctx: Ctx, project_id: int, name: str | None = None, description: str | None = None,
                          max_machines: int | None = None, max_agents: int | None = None, archived: bool | None = None) -> dict:
    """Altera dados e limites de concorrência do projeto."""
    async with connection() as conn:
        return row(await conn.fetchrow(
            """UPDATE core.projects SET name=COALESCE($2,name), description=COALESCE($3,description),
                   max_machines=COALESCE($4,max_machines), max_agents=COALESCE($5,max_agents),
                   archived_at = CASE WHEN $6::bool IS NULL THEN archived_at WHEN $6 THEN now() ELSE NULL END
               WHERE id=$1 RETURNING id, key, name, max_machines, max_agents, archived_at""",
            project_id, name, description, max_machines, max_agents, archived))


@capability("environments.upsert", permission="projects.write", mutates=True)
async def environments_upsert(ctx: Ctx, project_id: int, name: str, kind: str = "hml", base_url: str | None = None,
                              executable: str | None = None, credential_ref: str | None = None,
                              write_lock: bool = True, bypass_header: str | None = None, bypass_secret_ref: str | None = None) -> dict:
    """Cria ou altera ambiente do app sob teste (URL/executável, credencial do cofre e liberação de CAPTCHA em teste:
    header + segredo que o backend do SEU app aceita somente neste ambiente)."""
    async with connection() as conn:
        sid = await conn.fetchval("SELECT id FROM sec.secrets WHERE ref=$1", credential_ref) if credential_ref else None
        bypass = {"header": bypass_header, "secret_ref": bypass_secret_ref} if bypass_header else {}
        return row(await conn.fetchrow(
            """INSERT INTO core.environments (project_id, name, kind, base_url, executable, credential_secret_id, write_lock, bypass)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8)
               ON CONFLICT (project_id, name) DO UPDATE SET kind=EXCLUDED.kind, base_url=EXCLUDED.base_url,
                   executable=EXCLUDED.executable, credential_secret_id=COALESCE(EXCLUDED.credential_secret_id, core.environments.credential_secret_id),
                   write_lock=EXCLUDED.write_lock, bypass=CASE WHEN EXCLUDED.bypass = '{}' THEN core.environments.bypass ELSE EXCLUDED.bypass END
               RETURNING id, name, kind, base_url, bypass""", project_id, name, kind, base_url, executable, sid, write_lock, bypass))


@capability("environments.set_credential", permission="projects.write", mutates=True)
async def environments_set_credential(ctx: Ctx, environment_id: int, user: str, password: str) -> dict:
    """Grava usuário e senha de acesso ao app sob teste no cofre (só este ambiente). Nos passos do plano use
    {{usuario}} e {{senha}}: o runner recebe o valor só durante o trabalho e ele nunca aparece no plano, código, logs ou trace."""
    import json as _json
    if not user.strip() or not password:
        raise AppError("credential_required", "Informe usuário e senha")
    async with connection() as conn:
        env = await conn.fetchrow("SELECT id, project_id FROM core.environments WHERE id=$1", environment_id)
        if not env:
            raise NotFound("environment_not_found", "Ambiente não encontrado")
        ctx.require_project(env["project_id"])
        ref = f"cofre://projeto/{env['project_id']}/ambiente/{environment_id}/credencial"
        nonce, ct = vault.encrypt(_json.dumps({"usuario": user.strip(), "senha": password}).encode(), aad=ref.encode())
        async with conn.transaction():
            sid = await conn.fetchval("""INSERT INTO sec.secrets (ref, kind, nonce, ciphertext, created_by) VALUES ($1,'credential',$2,$3,$4)
                                         ON CONFLICT (ref) DO UPDATE SET nonce=EXCLUDED.nonce, ciphertext=EXCLUDED.ciphertext, rotated_at=now()
                                         RETURNING id""", ref, nonce, ct, ctx.principal.user_id)
            await conn.execute("UPDATE core.environments SET credential_secret_id=$2 WHERE id=$1", environment_id, sid)
    from testpilot.services.audit import record as _record
    await _record(ctx, action="environment.credential_set", target_kind="environment", target_id=str(environment_id),
                  project_id=env["project_id"])
    masked = user.strip()[:3] + "•••" + (user.strip()[user.strip().find("@"):] if "@" in user else "")
    return {"ok": True, "user_hint": masked}


@capability("folders.list", permission="plans.read")
async def folders_list(ctx: Ctx, project_id: int | None = None) -> list[dict]:
    """Árvore de pastas com contagem de planos (inclui subpastas)."""
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT f.id, f.project_id, f.name, f.path::text path, nlevel(f.path) depth,
                      (SELECT count(*) FROM plan.plans p JOIN core.folders f2 ON f2.id=p.folder_id WHERE f2.path <@ f.path) plans
               FROM core.folders f WHERE ($1::bigint IS NULL OR f.project_id=$1) ORDER BY f.path""", project_id))


@capability("folders.create", permission="plans.write", mutates=True)
async def folders_create(ctx: Ctx, name: str, parent_id: int | None = None, project_id: int | None = None) -> dict:
    """Cria pasta (opcionalmente dentro de outra)."""
    async with connection() as conn:
        parent = await conn.fetchrow("SELECT path::text path, project_id FROM core.folders WHERE id=$1", parent_id) if parent_id else None
        path = (parent["path"] + "." if parent else "") + _ltree(name)
        return row(await conn.fetchrow("INSERT INTO core.folders (project_id, name, path) VALUES ($1,$2,$3::ltree) "
                                       "RETURNING id, name, path::text path",
                                       project_id or (parent["project_id"] if parent else None), name, path))


@capability("roles.list", permission="users.manage")
async def roles_list(ctx: Ctx) -> list[dict]:
    """Perfis e permissões (matriz)."""
    async with connection() as conn:
        return rows(await conn.fetch("SELECT r.code, r.name, array_agg(rp.permission_code ORDER BY rp.permission_code) permissions "
                                     "FROM sec.roles r LEFT JOIN sec.role_permissions rp ON rp.role_id=r.id GROUP BY r.id ORDER BY r.id"))
