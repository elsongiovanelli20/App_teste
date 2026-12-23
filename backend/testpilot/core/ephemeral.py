"""Credencial temporária por execução: só na memória do servidor.

Para rodar a bateria com um usuário diferente do habitual (ex.: validar um perfil específico) sem gravar nada no
cofre. Nunca vai ao banco, log, disco, trace ou evidência; some quando a execução termina, após o prazo, ou se o
servidor reiniciar (aí a execução pede a senha de novo).
"""
from __future__ import annotations

import threading
import time

TTL_S = 12 * 3600
_store: dict[int, tuple[float, dict]] = {}
_lock = threading.Lock()


def put(execution_id: int, cred: dict, ttl_s: int = TTL_S) -> None:
    with _lock:
        _store[int(execution_id)] = (time.monotonic() + ttl_s, dict(cred))


def get(execution_id: int) -> dict | None:
    with _lock:
        item = _store.get(int(execution_id))
        if not item:
            return None
        if item[0] < time.monotonic():
            _store.pop(int(execution_id), None)
            return None
        return dict(item[1])


def drop(execution_id: int) -> None:
    with _lock:
        _store.pop(int(execution_id), None)


def has(execution_id: int) -> bool:
    return get(execution_id) is not None
