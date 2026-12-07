"""Senhas (argon2id), tokens de acesso (JWT HS256), MFA (TOTP), tokens de API e o "Principal" da requisição."""
from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_ph = PasswordHasher()  # argon2id com parâmetros padrão recomendados


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw_hash: str | None, pw: str) -> bool:
    if not pw_hash:
        return False
    try:
        return _ph.verify(pw_hash, pw)
    except (VerificationError, InvalidHashError):
        return False


def password_problems(pw: str, min_len: int = 12) -> list[str]:
    p = []
    if len(pw) < min_len:
        p.append(f"mínimo de {min_len} caracteres")
    if not any(c.isdigit() for c in pw):
        p.append("ao menos um número")
    if not any(c.isalpha() for c in pw):
        p.append("ao menos uma letra")
    return p


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="Orqion Qortex")


def verify_totp(secret: str, code: str) -> bool:
    return pyotp.TOTP(secret).verify(code.strip(), valid_window=1)


def sha256(data: str | bytes) -> bytes:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).digest()


def new_opaque_token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"


def issue_access_token(secret: str, *, user_id: int, session_id: str, mfa: bool, minutes: int) -> str:
    now = int(time.time())
    return jwt.encode({"sub": str(user_id), "sid": session_id, "mfa": mfa, "iat": now, "exp": now + minutes * 60,
                       "typ": "access"}, secret, algorithm="HS256")


def decode_access_token(secret: str, token: str) -> dict[str, Any]:
    return jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub", "sid"]})


@dataclass
class Principal:
    """Quem está chamando: usuário (navegador), token de API (CI/MCP), runner ou sistema."""
    kind: str                       # user | api_token | runner | system
    user_id: int | None
    display: str
    permissions: frozenset[str] = field(default_factory=frozenset)
    project_scope: frozenset[int] | None = None   # None = todos os projetos
    session_id: str | None = None
    machine_id: int | None = None
    ip: str | None = None

    def can(self, perm: str) -> bool:
        return self.kind == "system" or perm in self.permissions

    @property
    def actor_kind(self) -> str:
        return {"api_token": "mcp", "user": "user", "runner": "runner"}.get(self.kind, "system")


SYSTEM = Principal(kind="system", user_id=None, display="sistema")
