"""Motor de agente FreeFall: qual provedor do Provixa ele usa e a entrega da chave só para o trabalho em execução.

A chave do provedor fica no cofre e NUNCA vai no trabalho (payload) nem em arquivo da máquina de execução: o runner pede
`/api/runner/freefall_key` para um trabalho que ELE está executando, e ela vive só no ambiente do processo do FreeFall."""
from __future__ import annotations

from urllib.parse import urlsplit

KEY_ENV = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY",
           "openrouter": "OPENROUTER_API_KEY"}


def spec_for(vendor: str, base_url: str | None, model: str) -> str | None:
    """Provedor do Provixa → especificação do FreeFall ("openai:gpt-4.1-mini"). None: o FreeFall não fala com ele."""
    host = (urlsplit(base_url or "").hostname or "").lower()
    if vendor == "anthropic":
        return f"anthropic:{model}"
    if vendor == "gemini":
        return f"gemini:{model}"
    if vendor == "openai_compatible":
        if host == "api.openai.com":
            return f"openai:{model}"
        if host.endswith("openrouter.ai"):
            return f"openrouter:{model}"
        if host in ("127.0.0.1", "localhost") and (urlsplit(base_url or "").port == 11434):
            return f"ollama:{model}"
    return None


async def resolve(conn, agents_cfg: dict) -> dict:
    """{"provider": spec, "provider_code", "is_cloud", "executor", "max_turns"} ou {"error": motivo}."""
    ff = (agents_cfg or {}).get("freefall") or {}
    code = ff.get("provider") or "openai"
    row = await conn.fetchrow("SELECT code, vendor, base_url, models, is_cloud, enabled, secret_id FROM ai.providers WHERE code=$1", code)
    if not row or not row["enabled"]:
        return {"error": f"Provedor de IA “{code}” não está ligado (Administração → Motor de IA)"}
    model = ff.get("model") or (row["models"][0] if row["models"] else None)
    spec = spec_for(row["vendor"], row["base_url"], model) if model else None
    if not spec:
        return {"error": f"O FreeFall não fala com o provedor “{code}” ({row['vendor']}): use OpenAI, Anthropic, Gemini, "
                         "OpenRouter ou Ollama local"}
    if row["is_cloud"]:
        policy = await conn.fetchval("SELECT value FROM core.settings WHERE key='ai_policy'") or {}
        if not policy.get("allow_cloud"):
            return {"error": "A política de IA não permite provedor em nuvem (Administração → Motor de IA → Política)"}
    return {"provider": spec, "provider_code": code, "is_cloud": bool(row["is_cloud"]),
            "executor": ff.get("executor", "playwright"), "max_turns": int(ff.get("max_turns") or 15)}


async def key_env(conn, provider_code: str) -> dict[str, str]:
    from testpilot.services.admin import secret_value
    row = await conn.fetchrow("SELECT vendor, base_url, secret_id FROM ai.providers WHERE code=$1 AND enabled", provider_code)
    if not row or not row["secret_id"]:
        return {}
    spec = spec_for(row["vendor"], row["base_url"], "x") or ""
    var = KEY_ENV.get(spec.split(":")[0])
    return {var: await secret_value(conn, row["secret_id"])} if var else {}
