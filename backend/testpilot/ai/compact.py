"""Serialização compacta e SEM PERDA dos fatos enviados à IA (mesmo princípio do TOON, Token-Oriented Object Notation, MIT).

- remove só o que não carrega informação: null, "", [], {} (a ausência significa o mesmo para quem lê);
- JSON minificado (sem espaços) e sem escapar acentos;
- lista de objetos com as mesmas chaves vira tabela: cabeçalho com as chaves uma vez e uma linha por item —
  é onde mais se gasta token (casos, passos, endpoints, achados).
Nada é truncado nem resumido aqui: códigos, IDs, rótulos e mensagens chegam inteiros.
"""
from __future__ import annotations

import json
from typing import Any


def prune(v: Any) -> Any:
    if isinstance(v, dict):
        out = {k: prune(x) for k, x in v.items()}
        return {k: x for k, x in out.items() if x not in (None, "", [], {})}
    if isinstance(v, (list, tuple)):
        return [prune(x) for x in v if prune(x) not in (None, "", [], {})]
    return v


def _scalar(v: Any) -> str:
    if isinstance(v, str):
        if v and not any(c in v for c in ',|\n"') and v.strip() == v and v not in ("true", "false", "null") and not _looks_number(v):
            return v
        return json.dumps(v, ensure_ascii=False)
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"), default=str)


def _looks_number(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


def _tabular(lst: list) -> list[str] | None:
    if len(lst) < 3 or not all(isinstance(x, dict) for x in lst):
        return None
    keys: list[str] = []
    for x in lst:
        for k in x:
            if k not in keys:
                keys.append(k)
    if len(keys) > 14 or any(isinstance(x.get(k), (dict, list)) and x.get(k) for x in lst for k in keys):
        return None
    rows = ["|".join("" if k not in x else _scalar(x[k]) for k in keys) for x in lst]
    return [f"[{len(lst)}]{{{','.join(keys)}}}:"] + rows


def encode(v: Any, indent: str = "") -> str:
    """Texto compacto e legível por LLM. Listas uniformes viram tabelas; o resto é JSON minificado."""
    v = prune(v)
    if isinstance(v, dict):
        parts = []
        for k, x in v.items():
            if isinstance(x, list) and (t := _tabular(x)):
                parts.append(f"{indent}{k}" + t[0] + "\n" + "\n".join(f"{indent}  {r}" for r in t[1:]))
            elif isinstance(x, dict) and len(json.dumps(x, ensure_ascii=False)) > 160:
                parts.append(f"{indent}{k}:\n" + encode(x, indent + "  "))
            else:
                parts.append(f"{indent}{k}:" + json.dumps(x, ensure_ascii=False, separators=(",", ":"), default=str))
        return "\n".join(parts)
    if isinstance(v, list) and (t := _tabular(v)):
        return indent + t[0] + "\n" + "\n".join(f"{indent}  {r}" for r in t[1:])
    return indent + json.dumps(v, ensure_ascii=False, separators=(",", ":"), default=str)


def pack(obj: Any) -> tuple[str, int]:
    """Fatos compactos + tokens economizados em relação ao JSON indentado que se usaria."""
    raw = json.dumps(obj, ensure_ascii=False, default=str)
    txt = FORMAT_NOTE + "\n" + encode(obj)
    return txt, max(0, estimate_tokens(raw) - estimate_tokens(txt))


def estimate_tokens(s: str) -> int:
    """Estimativa (~4 caracteres por token em português/JSON); usada só para medir a economia."""
    return max(1, len(s) // 4)


FORMAT_NOTE = ("Formato dos fatos: chave:valor; listas como tabela `nome[N]{campo1,campo2}:` seguida de uma linha por item com os "
               "valores separados por | na ordem do cabeçalho (vazio = sem valor).")
