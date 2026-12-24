"""Clientes mínimos (httpx) para provedores de IA. Sem SDKs proprietários.

openai_compatible cobre OpenAI, Ollama, vLLM, LM Studio, llama.cpp server e qualquer endpoint /v1/chat/completions.
"""
from __future__ import annotations

import asyncio
import os
import json
import re
import time
from dataclasses import dataclass

import httpx

from testpilot.db.pool import connection


@dataclass
class AIResult:
    text: str
    provider: str
    model: str | None
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    grounding: dict | None = None


PII_PATTERNS = [
    (re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"), "[CPF]"),
    (re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b"), "[CNPJ]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[EMAIL]"),
    (re.compile(r"R\$\s?\d{1,3}(\.\d{3})*(,\d{2})?"), "[VALOR]"),
]


def mask_pii(text: str) -> str:
    for rx, rep in PII_PATTERNS:
        text = rx.sub(rep, text)
    return text


def _reasoning_model(model: str) -> bool:
    m = (model or "").lower().split("/")[-1]
    return m.startswith(("gpt-5", "o1", "o3", "o4"))


# IA local (Ollama na CPU) responde em 1-2 min e não aguenta pedidos em paralelo: fila de 1 e prazo maior.
# Nuvem: 120 s, em paralelo. TP_AI_LOCAL_TIMEOUT_S / TP_AI_LOCAL_CONCURRENCY ajustam.
LOCAL_TIMEOUT_S = float(os.environ.get("TP_AI_LOCAL_TIMEOUT_S", "420"))
_local_sem: asyncio.Semaphore | None = None


def _local_gate() -> asyncio.Semaphore:
    global _local_sem
    if _local_sem is None:
        _local_sem = asyncio.Semaphore(int(os.environ.get("TP_AI_LOCAL_CONCURRENCY", "1")))
    return _local_sem


async def _call(vendor: str, base_url: str, api_key: str | None, model: str, system: str, prompt: str,
                max_tokens: int = 4000, timeout: float = 120) -> AIResult:
    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=timeout) as http:
        if vendor in ("openai_compatible", "azure_openai"):
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            if vendor == "azure_openai":
                headers = {"api-key": api_key or ""}
            body = {"model": model, "max_tokens": max_tokens, "temperature": 0,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
            if _reasoning_model(model):   # GPT-5 / o-series: max_completion_tokens e temperatura padrão
                body.pop("temperature")
                body["max_completion_tokens"] = body.pop("max_tokens") * 4
            r = await http.post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, json=body)
            if r.status_code == 400 and ("max_tokens" in r.text or "temperature" in r.text) and "max_tokens" in body:
                body.pop("temperature", None)
                body["max_completion_tokens"] = body.pop("max_tokens") * 4
                r = await http.post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, json=body)
            r.raise_for_status()
            d = r.json()
            u = d.get("usage", {})
            return AIResult(d["choices"][0]["message"]["content"], vendor, model, u.get("prompt_tokens", 0),
                            u.get("completion_tokens", 0), int((time.perf_counter() - t0) * 1000))
        if vendor == "anthropic":
            r = await http.post(f"{base_url.rstrip('/')}/v1/messages", headers={
                "x-api-key": api_key or "", "anthropic-version": "2023-06-01"}, json={
                "model": model, "max_tokens": max_tokens, "system": system, "temperature": 0,
                "messages": [{"role": "user", "content": prompt}]})
            r.raise_for_status()
            d = r.json()
            txt = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
            u = d.get("usage", {})
            return AIResult(txt, vendor, model, u.get("input_tokens", 0), u.get("output_tokens", 0),
                            int((time.perf_counter() - t0) * 1000))
        if vendor == "gemini":
            r = await http.post(f"{base_url.rstrip('/')}/v1beta/models/{model}:generateContent",
                                params={"key": api_key or ""}, json={
                                    "systemInstruction": {"parts": [{"text": system}]},
                                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                                    "generationConfig": {"temperature": 0, "maxOutputTokens": max_tokens}})
            r.raise_for_status()
            d = r.json()
            txt = "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
            u = d.get("usageMetadata", {})
            return AIResult(txt, vendor, model, u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0),
                            int((time.perf_counter() - t0) * 1000))
    raise ValueError(f"Fornecedor não suportado: {vendor}")


# validade do cache por tarefa (min). Parecer/diagnóstico dependem só dos fatos do caso → podem ser reaproveitados;
# assistente tem janela curta (mesma pergunta com os mesmos dados, em seguida).
CACHE_TTL_MIN = {"docs": 10080, "review": 10080, "plan": 1440, "ingest": 10080, "report": 1440, "diagnosis": 1440, "verdict": 1440,
                 "assistant": 10}


async def complete(task: str, system: str, prompt: str, *, project_id: int | None = None,
                   confidential: bool = False, ground_facts: str | None = None, saved_tokens: int = 0) -> AIResult | None:
    """Chama o provedor configurado para a tarefa (com reserva). Devolve None quando a rota é o heurístico
    ou quando nenhum provedor respondeu — o chamador então usa a lógica determinística."""
    from testpilot.services.admin import secret_value

    from testpilot.ai import guard
    async with connection() as conn:
        policy = await conn.fetchval("SELECT value FROM core.settings WHERE key='ai_policy'") or {}
        gcfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='ai_guard'") or {}
        route = await conn.fetchrow(
            """SELECT p.code, p.vendor, p.base_url, p.secret_id, p.is_cloud, p.enabled, r.model,
                      fp.code fcode, fp.vendor fvendor, fp.base_url fbase, fp.secret_id fsecret, fp.is_cloud fcloud,
                      fp.enabled fenabled, r.fallback_model
               FROM ai.task_routes r JOIN ai.providers p ON p.id=r.provider_id
               LEFT JOIN ai.providers fp ON fp.id=r.fallback_provider WHERE r.task=$1""", task)
        if not route:
            return None
        h = guard.prompt_hash(task, system, prompt)
        # cache exato (sem perda): a resposta só é reaproveitada se tarefa, instrução, fatos e modelo forem idênticos
        ttl = (gcfg.get("cache_ttl_min") or CACHE_TTL_MIN).get(task, 0) if gcfg.get("cache", True) else 0
        ckey = f"{h}:{route['code']}:{route['model']}"
        if ttl:
            hit = await conn.fetchrow("UPDATE ai.cache SET hits=hits+1, last_hit_at=now() WHERE key=$1 AND created_at > now() - make_interval(mins => $2)"
                                      " RETURNING text, provider, tokens", ckey, int(ttl))
            if hit:
                await conn.execute("INSERT INTO ai.calls (provider, model, task, project_id, ok, prompt_hash, saved_tokens) VALUES ('cache', $1, $2, $3, true, $4, $5)",
                                   route["model"], task, project_id, h, hit["tokens"])
                res = AIResult(text=hit["text"], provider=hit["provider"], model=route["model"])
                res.grounding = guard.grounding(res.text, ground_facts) if ground_facts else None
                return res
        if route["code"] != "heuristico" or route["fcode"]:
            used = await conn.fetchval("SELECT coalesce(sum(tokens_in + tokens_out), 0) FROM ai.calls WHERE created_at > date_trunc('day', now())")
            blocked = guard.check_before(gcfg, task, h, int(used or 0))
            if blocked:
                await conn.execute("INSERT INTO ai.calls (provider, model, task, project_id, ok, error, blocked, prompt_hash)"
                                   " VALUES ('guardrail', NULL, $1, $2, false, $3, $3, $4)", task, project_id, blocked, h)
                return None
        candidates = [(route["code"], route["vendor"], route["base_url"], route["secret_id"], route["is_cloud"],
                       route["enabled"], route["model"])]
        if route["fcode"]:
            candidates.append((route["fcode"], route["fvendor"], route["fbase"], route["fsecret"], route["fcloud"],
                               route["fenabled"], route["fallback_model"]))
        for code, vendor, base, secret_id, is_cloud, enabled, model in candidates:
            if vendor == "heuristic" or not enabled or not base or not model:
                continue
            if guard.provider_paused(code):
                continue
            if is_cloud and (not policy.get("allow_cloud") or (confidential and policy.get("confidential_local_only", True))):
                continue
            masked = bool(is_cloud and policy.get("mask_pii", True))
            p = mask_pii(prompt) if masked else prompt
            key = await secret_value(conn, secret_id) if secret_id else None
            try:
                if is_cloud:
                    res = await _call(vendor, base, key, model, system, p)
                else:
                    async with _local_gate():
                        res = await _call(vendor, base, key, model, system, p, max_tokens=1500, timeout=LOCAL_TIMEOUT_S)
                res.provider = code
                guard.record_result(code, True, gcfg)
                g = guard.grounding(res.text, ground_facts) if ground_facts else None
                if g and g["unknown"]:
                    res.text = guard.annotate(res.text, g)
                res.grounding = g
                await conn.execute("INSERT INTO ai.calls (provider, model, task, project_id, tokens_in, tokens_out, latency_ms, ok, masked,"
                                   " cost_cents, grounding, prompt_hash, saved_tokens) VALUES ($1,$2,$3,$4,$5,$6,$7,true,$8,$9,$10,$11,$12)", code, model, task,
                                   project_id, res.tokens_in, res.tokens_out, res.latency_ms, masked,
                                   guard.cost_cents(gcfg, model, res.tokens_in, res.tokens_out), g, h, saved_tokens)
                if ttl and code == route["code"] and not (g and g.get("unknown")):
                    await conn.execute("INSERT INTO ai.cache (key, task, provider, model, text, tokens) VALUES ($1,$2,$3,$4,$5,$6) "
                                       "ON CONFLICT (key) DO UPDATE SET text=EXCLUDED.text, tokens=EXCLUDED.tokens, created_at=now(), hits=0",
                                       ckey, task, code, model, res.text, res.tokens_in + res.tokens_out)
                return res
            except Exception as e:  # noqa: BLE001
                guard.record_result(code, False, gcfg)
                await conn.execute("INSERT INTO ai.calls (provider, model, task, project_id, ok, error, masked, prompt_hash)"
                                   " VALUES ($1,$2,$3,$4,false,$5,$6,$7)", code, model, task, project_id,
                                   (f"{type(e).__name__}: {e}" if str(e) else type(e).__name__)[:500], masked, h)
    return None


def extract_json(text: str):
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1] if "{" in text else text
    return json.loads(raw)
