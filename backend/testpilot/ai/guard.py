"""Guardrails de IA: limites de uso, anti-loop, disjuntor por provedor e verificação de fundamentação.

- Limite de chamadas por minuto e de tokens por dia (configurável em Configurações > IA > Proteções).
- Anti-loop: o MESMO pedido (tarefa + texto) repetido além do limite numa janela curta é bloqueado — é o padrão de um
  processo/agente girando sem progresso ("Ralph loop"). Quem chamou recebe None e segue pelo motor determinístico.
- Disjuntor: N falhas seguidas de um provedor pausam esse provedor por alguns minutos (não martela um serviço fora do ar).
- Fundamentação: o que a resposta cita (códigos de caso/requisito, endpoints, campos entre aspas) precisa existir nos
  fatos enviados; o que não existe é marcado como "não verificado" para quem lê.
"""
from __future__ import annotations

import hashlib
import re
import time
import unicodedata
from collections import defaultdict, deque

_recent: dict[str, deque] = defaultdict(deque)
_fails: dict[str, int] = defaultdict(int)
_paused: dict[str, float] = {}
_minute: deque = deque()


def prompt_hash(task: str, system: str, prompt: str) -> str:
    return hashlib.sha256(f"{task}\x00{system}\x00{prompt}".encode()).hexdigest()[:24]


def check_before(cfg: dict, task: str, h: str, tokens_today: int) -> str | None:
    now = time.time()
    while _minute and now - _minute[0] > 60:
        _minute.popleft()
    if len(_minute) >= int(cfg.get("max_calls_per_minute", 40)):
        return "limite de chamadas por minuto"
    if tokens_today >= int(cfg.get("max_tokens_per_day", 3_000_000)):
        return "limite diário de tokens"
    win = float(cfg.get("same_prompt_window_min", 10)) * 60
    q = _recent[h]
    while q and now - q[0] > win:
        q.popleft()
    if len(q) >= int(cfg.get("max_same_prompt", 3)):
        return f"loop: o mesmo pedido de '{task}' repetido {len(q)}× em {int(win // 60)} min"
    q.append(now)
    _minute.append(now)
    return None


def provider_paused(code: str) -> bool:
    until = _paused.get(code)
    return bool(until and until > time.time())


def record_result(code: str, ok: bool, cfg: dict) -> None:
    if ok:
        _fails[code] = 0
        return
    _fails[code] += 1
    if _fails[code] >= int(cfg.get("breaker_failures", 5)):
        _paused[code] = time.time() + float(cfg.get("breaker_pause_min", 5)) * 60
        _fails[code] = 0


def cost_cents(cfg: dict, model: str | None, tin: int, tout: int) -> int:
    prices = cfg.get("prices_per_mtok_usd") or {}
    m = (model or "").lower()
    best = max((k for k in prices if k.lower() in m), key=len, default=None)
    if not best:
        return 0
    pin, pout = prices[best]
    return round((tin * pin + tout * pout) / 1_000_000 * 100)


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s)


CODE_RX = re.compile(r"\b([A-Z]{2,6}-\d{1,5}(?:-\d+)?)\b")
ENDPOINT_RX = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[\w\-/{}.:]*[\w}/])")
QUOTED_RX = re.compile(r"[“\"]([^”\"\n]{2,60})[”\"]")


def grounding(answer: str, facts: str) -> dict:
    """Confere as citações da resposta contra os fatos. Devolve o que não foi encontrado."""
    nf = _norm(facts)
    unknown: list[str] = []
    checked = 0
    for c in set(CODE_RX.findall(answer or "")):
        checked += 1
        if c.lower() not in nf:
            unknown.append(c)
    for m, p in set(ENDPOINT_RX.findall(answer or "")):
        checked += 1
        base = re.sub(r"\{[^}]+\}", "", p).rstrip("/").lower()
        if base and base not in nf:
            unknown.append(f"{m} {p}")
    for q in set(QUOTED_RX.findall(answer or "")):
        if len(q.split()) > 6:
            continue          # frase longa entre aspas é citação de texto, não nome de campo
        checked += 1
        if _norm(q) not in nf:
            unknown.append(f"“{q}”")
    return {"checked": checked, "unknown": sorted(set(unknown))[:20]}


def annotate(answer: str, g: dict) -> str:
    if not g.get("unknown"):
        return answer
    return answer + ("\n\n⚠ Verificação automática: estas citações não foram encontradas nos dados do Provixa.IA e podem estar "
                     "incorretas: " + ", ".join(g["unknown"][:10]) + ".")
