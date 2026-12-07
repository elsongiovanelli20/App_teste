"""Formato da chave de liberação — compartilhado com o gerador de licenças (manter os dois idênticos).

Token:  TP1.<payload base64url>.<assinatura Ed25519 base64url>
Payload (JSON canônico, chaves ordenadas):
  v, lid (uuid), seq (int), customer, edition, iat, nbf, exp (epoch s),
  fp ("TPA-XXXX-..." ou "*" para qualquer máquina), modules [..], limits {..}
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any

PREFIX = "TP1"

# Módulos que podem ser liberados. "core" sempre vem junto (login, projetos, planos, relatórios).
MODULES: dict[str, str] = {
    "core": "Núcleo: projetos, fontes, planos, relatórios",
    "scripts": "Execução por scripts Python determinísticos",
    "agents": "Execução por agentes de IA",
    "code_analysis": "Análise de código-fonte (Git)",
    "visual_ocr": "Mapeamento visual e OCR",
    "bpm": "Testes de processo BPM e DMN",
    "quality_gate": "Validação de entrega (PR/história)",
    "ci_cd": "Integração CI/CD e webhooks",
    "observability": "Observabilidade e monitor ao vivo",
    "scheduler": "Agendamentos automáticos",
    "cloud_ai": "Provedores de IA em nuvem",
    "mcp": "Servidor MCP",
    "multi_server": "Vários servidores de execução",
}

DEFAULT_LIMITS: dict[str, int] = {"max_users": 5, "max_agents": 1, "max_projects": 3, "max_machines": 2}


def b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


@dataclass
class LicenseClaims:
    lid: str
    seq: int
    customer: str
    edition: str
    iat: int
    nbf: int
    exp: int
    fp: str
    modules: list[str]
    limits: dict[str, int] = field(default_factory=dict)
    v: int = 1

    @classmethod
    def from_payload(cls, p: dict[str, Any]) -> "LicenseClaims":
        return cls(v=p.get("v", 1), lid=p["lid"], seq=int(p["seq"]), customer=p["customer"], edition=p["edition"],
                   iat=int(p["iat"]), nbf=int(p["nbf"]), exp=int(p["exp"]), fp=p["fp"],
                   modules=sorted(set(p["modules"]) | {"core"}), limits={**DEFAULT_LIMITS, **p.get("limits", {})})

    def to_payload(self) -> dict[str, Any]:
        return {"v": self.v, "lid": self.lid, "seq": self.seq, "customer": self.customer, "edition": self.edition,
                "iat": self.iat, "nbf": self.nbf, "exp": self.exp, "fp": self.fp,
                "modules": sorted(set(self.modules) | {"core"}), "limits": self.limits}


def split_token(token: str) -> tuple[dict[str, Any], bytes, bytes]:
    token = "".join(token.split())  # aceita quebras de linha/espaços ao colar
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise ValueError("Formato de chave inválido")
    raw = b64d(parts[1])
    return json.loads(raw), raw, b64d(parts[2])


def join_token(payload_raw: bytes, signature: bytes) -> str:
    return f"{PREFIX}.{b64e(payload_raw)}.{b64e(signature)}"
