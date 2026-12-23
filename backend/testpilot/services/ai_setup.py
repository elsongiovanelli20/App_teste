"""Assistente de configuração de IA: lista os modelos do provedor, testa a conexão com uma chamada real e grava
endereço, modelos e chave (no cofre) de uma vez. A chave digitada só trafega neste pedido: nunca volta pela API."""
from __future__ import annotations

import time

import httpx

from testpilot.ai.providers import _call
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row
from testpilot.licensing.manager import license_manager
from testpilot.security import vault
from testpilot.services.audit import record

VENDORS = {"openai_compatible", "anthropic", "gemini", "azure_openai"}


def _hint(e: Exception) -> str:
    """Mensagem útil para o erro de conexão mais comum de cada caso."""
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        body = e.response.text[:300]
        if code == 401:
            return "Chave recusada (401). Confira se copiou a chave inteira e se ela não foi revogada."
        if code == 403:
            return f"Acesso negado (403): a chave não tem permissão para este modelo ou projeto. {body}"
        if code == 404:
            return "Endereço ou modelo não encontrado (404). Confira a URL base e o nome do modelo."
        if code == 429:
            return "Limite de uso ou de crédito atingido (429). Verifique o saldo/limites da conta no provedor."
        return f"O provedor respondeu {code}: {body}"
    from testpilot.netcfg import explain_tls_error
    tls = explain_tls_error(e)
    if tls:
        return tls
    if isinstance(e, httpx.ConnectError):
        return "Não consegui conectar. O serviço está no ar? Para modelos locais, confira se o Ollama/LM Studio está rodando."
    if isinstance(e, httpx.TimeoutException):
        return "O provedor não respondeu a tempo. Modelos locais grandes podem demorar no primeiro uso; tente de novo."
    return str(e)[:300]


async def _list_models(http: httpx.AsyncClient, vendor: str, base: str, key: str | None) -> list[str]:
    base = base.rstrip("/")
    if vendor == "anthropic":
        r = await http.get(f"{base}/v1/models", headers={"x-api-key": key or "", "anthropic-version": "2023-06-01"})
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]
    if vendor == "gemini":
        r = await http.get(f"{base}/v1beta/models", params={"key": key or ""})
        r.raise_for_status()
        return [m["name"].split("/", 1)[-1] for m in r.json().get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
    if vendor == "azure_openai":
        return []
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    r = await http.get(f"{base}/models", headers=headers)
    if r.status_code == 404 and base.endswith("/v1"):       # Ollama antigo: /api/tags
        r2 = await http.get(base[:-3] + "/api/tags")
        r2.raise_for_status()
        return [m["name"] for m in r2.json().get("models", [])]
    r.raise_for_status()
    ids = [m["id"] for m in r.json().get("data", [])]
    if "api.openai.com" in base:     # só modelos de conversa, os mais úteis primeiro
        ids = [i for i in ids if i.startswith(("gpt-", "o1", "o3", "o4", "chatgpt")) and not any(
            x in i for x in ("audio", "realtime", "transcribe", "tts", "image", "search", "embedding"))]
        ids.sort(key=lambda i: (not i.startswith("gpt-5"), not i.startswith("gpt-4.1"), i))
    return ids


async def _key_for(conn, code: str | None, api_key: str | None) -> str | None:
    if api_key:
        return api_key.strip()
    if code:
        sid = await conn.fetchval("SELECT secret_id FROM ai.providers WHERE code=$1", code)
        if sid:
            from testpilot.services.admin import secret_value
            return await secret_value(conn, sid)
    return None


@capability("ai.provider_test", permission="settings.manage")
async def ai_provider_test(ctx: Ctx, vendor: str, base_url: str, model: str | None = None, api_key: str | None = None,
                           code: str | None = None) -> dict:
    """Testa a conexão com um provedor de IA: lista os modelos e faz uma chamada curta de verdade (latência, resposta).
    api_key é opcional: sem ela, usa a chave já guardada no cofre para o provedor `code`."""
    if vendor not in VENDORS:
        raise AppError("bad_vendor", "Tipo de provedor inválido")
    if not base_url or not base_url.startswith(("http://", "https://")):
        raise AppError("bad_url", "Informe o endereço do provedor (http:// ou https://)")
    async with connection() as conn:
        key = await _key_for(conn, code, api_key)
    out: dict = {"ok": False, "steps": []}
    async with httpx.AsyncClient(timeout=30) as http:
        t0 = time.perf_counter()
        try:
            models = await _list_models(http, vendor, base_url, key)
            out["models"] = models[:200]
            out["steps"].append({"step": "Conexão e autenticação", "ok": True,
                                 "detail": f"{len(models)} modelo(s) disponível(is) em {int((time.perf_counter() - t0) * 1000)} ms"})
        except Exception as e:  # noqa: BLE001
            out["steps"].append({"step": "Conexão e autenticação", "ok": False, "detail": _hint(e)})
            out["models"] = []
            if not model:
                return out
    if not model:
        model = out["models"][0] if out["models"] else None
    if not model:
        out["steps"].append({"step": "Chamada de teste", "ok": False, "detail": "Escolha um modelo para testar"})
        return out
    try:
        res = await _call(vendor, base_url, key, model, "Você é um verificador de conexão.",
                          "Responda exatamente com a palavra OK.", max_tokens=16)
        out["steps"].append({"step": "Chamada de teste", "ok": True,
                             "detail": f"{model} respondeu “{res.text.strip()[:40]}” em {res.latency_ms} ms"})
        out.update(ok=True, model=model, latency_ms=res.latency_ms, reply=res.text.strip()[:200])
    except Exception as e:  # noqa: BLE001
        out["steps"].append({"step": "Chamada de teste", "ok": False, "detail": _hint(e)})
    return out


@capability("ai.provider_configure", permission="settings.manage", mutates=True)
async def ai_provider_configure(ctx: Ctx, code: str, vendor: str, base_url: str, models: list[str], display: str | None = None,
                                api_key: str | None = None, enabled: bool = True, is_cloud: bool | None = None,
                                tasks: list[str] | None = None, fallback_heuristic: bool = True) -> dict:
    """Grava o provedor de uma vez (fim do assistente): endereço, modelos, chave no cofre (cofre://ia/<code>), ligado,
    e opcionalmente as tarefas que ele passa a atender (com o heurístico como reserva)."""
    if vendor not in VENDORS:
        raise AppError("bad_vendor", "Tipo de provedor inválido")
    code = (code or "").strip().lower()
    if not code.replace("_", "").replace("-", "").isalnum():
        raise AppError("bad_code", "Código do provedor: letras, números, - e _")
    cloud = is_cloud if is_cloud is not None else not any(h in base_url for h in ("127.0.0.1", "localhost", "0.0.0.0"))
    if enabled and cloud:
        license_manager.ensure_module("cloud_ai")
    async with connection() as conn:
        async with conn.transaction():
            sid = None
            if api_key:
                ref = f"cofre://ia/{code}"
                nonce, ct = vault.encrypt(api_key.strip().encode(), aad=ref.encode())
                sid = await conn.fetchval("""INSERT INTO sec.secrets (ref, kind, nonce, ciphertext, created_by) VALUES ($1,'api_key',$2,$3,$4)
                                             ON CONFLICT (ref) DO UPDATE SET nonce=EXCLUDED.nonce, ciphertext=EXCLUDED.ciphertext, rotated_at=now()
                                             RETURNING id""", ref, nonce, ct, ctx.principal.user_id)
            exists = await conn.fetchrow("SELECT id, secret_id FROM ai.providers WHERE code=$1", code)
            if exists:
                await conn.execute("UPDATE ai.providers SET vendor=$2, display=COALESCE($3, display), base_url=$4, models=$5, is_cloud=$6, "
                                   "enabled=$7, secret_id=COALESCE($8, secret_id) WHERE code=$1",
                                   code, vendor, display, base_url, models, cloud, enabled, sid)
            else:
                await conn.execute("INSERT INTO ai.providers (code, vendor, display, base_url, models, is_cloud, enabled, secret_id) "
                                   "VALUES ($1,$2,$3,$4,$5,$6,$7,$8)", code, vendor, display or code, base_url, models, cloud, enabled, sid)
            if tasks:
                pid = await conn.fetchval("SELECT id FROM ai.providers WHERE code=$1", code)
                hid = await conn.fetchval("SELECT id FROM ai.providers WHERE code='heuristico'")
                for t in tasks:
                    await conn.execute("UPDATE ai.task_routes SET provider_id=$2, model=$3, fallback_provider=$4 WHERE task=$1",
                                       t, pid, models[0] if models else None, hid if fallback_heuristic else None)
            if cloud and enabled:   # ligar um provedor de nuvem pelo assistente libera o envio (com mascaramento)
                await conn.execute("UPDATE core.settings SET value = value || '{\"allow_cloud\": true}'::jsonb WHERE key='ai_policy'")
            p = row(await conn.fetchrow("SELECT code, vendor, display, base_url, models, is_cloud, enabled, secret_id IS NOT NULL has_key "
                                        "FROM ai.providers WHERE code=$1", code))
    await record(ctx, action="ai.provider_configured", target_kind="ai_provider", target_id=code,
                 details={"vendor": vendor, "base_url": base_url, "models": models, "tasks": tasks or [], "key_changed": bool(api_key)})
    return p


@capability("ai.provider_remove_key", permission="settings.manage", mutates=True)
async def ai_provider_remove_key(ctx: Ctx, code: str) -> dict:
    """Desliga o provedor e apaga a chave dele do cofre (ex.: chave vazada ou rotação)."""
    async with connection() as conn:
        p = await conn.fetchrow("SELECT id, secret_id FROM ai.providers WHERE code=$1", code)
        if not p:
            raise NotFound("provider_not_found", "Provedor não encontrado")
        hid = await conn.fetchval("SELECT id FROM ai.providers WHERE code='heuristico'")
        async with conn.transaction():
            await conn.execute("UPDATE ai.task_routes SET provider_id=$2, model=NULL WHERE provider_id=$1", p["id"], hid)
            await conn.execute("UPDATE ai.task_routes SET fallback_provider=NULL WHERE fallback_provider=$1", p["id"])
            await conn.execute("UPDATE ai.providers SET enabled=false, secret_id=NULL WHERE id=$1", p["id"])
            if p["secret_id"]:
                await conn.execute("DELETE FROM sec.secrets WHERE id=$1", p["secret_id"])
    await record(ctx, action="ai.provider_key_removed", target_kind="ai_provider", target_id=code)
    return {"ok": True}
