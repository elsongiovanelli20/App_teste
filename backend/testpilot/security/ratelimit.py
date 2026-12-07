"""Limite de requisições em memória (janela deslizante) para rotas sensíveis: login, MFA, setup e webhooks.

Complementa o bloqueio de conta por tentativas: o bloqueio protege a conta, o limite protege o servidor
contra força bruta distribuída por muitos e-mails a partir do mesmo IP. Processo único → memória basta.
"""
from __future__ import annotations

import time
from collections import deque

from testpilot.core.errors import AppError


class TooManyRequests(AppError):
    status = 429


class RateLimiter:
    def __init__(self, limit: int, window_s: float) -> None:
        self.limit, self.window = limit, window_s
        self._hits: dict[str, deque[float]] = {}
        self._last_sweep = time.monotonic()

    def hit(self, key: str, *, now: float | None = None) -> None:
        t = now if now is not None else time.monotonic()
        q = self._hits.setdefault(key, deque())
        while q and q[0] <= t - self.window:
            q.popleft()
        if len(q) >= self.limit:
            retry = max(1, int(q[0] + self.window - t))
            raise TooManyRequests("rate_limited", f"Muitas tentativas. Aguarde {retry} s e tente de novo.", retry_after=retry)
        q.append(t)
        if t - self._last_sweep > 300:          # não deixa o dicionário crescer sem limite
            self._last_sweep = t
            for k in [k for k, v in self._hits.items() if not v or v[-1] <= t - self.window]:
                self._hits.pop(k, None)


login_limiter = RateLimiter(limit=10, window_s=60)      # por IP
mfa_limiter = RateLimiter(limit=6, window_s=60)         # por sessão
setup_limiter = RateLimiter(limit=10, window_s=300)     # por IP
hook_limiter = RateLimiter(limit=120, window_s=60)      # por projeto
