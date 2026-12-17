"""Senhas (argon2id), tokens de acesso (JWT HS256), MFA (TOTP), tokens de API e o "Principal" da requisição."""
from __future__ import annotations

import hashlib
import hmac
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


_DUMMY_HASH = _ph.hash(secrets.token_urlsafe(16))


def burn_password_check(pw: str) -> None:
    """Gasta o mesmo tempo de uma verificação real quando o usuário não existe (evita descobrir e-mails pelo tempo)."""
    verify_password(_DUMMY_HASH, pw)


# senhas óbvias recusadas mesmo cumprindo tamanho/letras/números
_COMMON = {"password123", "senha123456", "123456789abc", "qwerty123456", "admin1234567", "orqionprovixa1", "orqionqortex1", "testpilot123",
           "abcdef123456", "mudar123456", "trocar123456", "senha1234567", "password1234"}


def password_problems(pw: str, min_len: int = 12, *, email: str | None = None, name: str | None = None) -> list[str]:
    p = []
    if len(pw) < min_len:
        p.append(f"mínimo de {min_len} caracteres")
    if len(pw) > 256:
        p.append("no máximo 256 caracteres")
    if not any(c.isdigit() for c in pw):
        p.append("ao menos um número")
    if not any(c.isalpha() for c in pw):
        p.append("ao menos uma letra")
    low = pw.lower()
    if low in _COMMON or len(set(low)) < 5:
        p.append("não pode ser uma senha comum ou repetitiva")
    for part in ((email or "").split("@")[0], *(name or "").split()):
        if len(part) >= 4 and part.lower() in low:
            p.append("não pode conter seu nome ou e-mail")
            break
    return p


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="Orqion Provixa")


def totp_step(secret: str, code: str, *, now: float | None = None) -> int | None:
    """Janela de 30 s em que o código vale (aceita ±1 janela de desvio de relógio) ou None se inválido.
    Guardar o último passo aceito impede reusar o mesmo código (replay)."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != 6:
        return None
    t = pyotp.TOTP(secret)
    ts = now if now is not None else time.time()
    step = int(ts // t.interval)
    for off in (0, -1, 1):
        if hmac.compare_digest(t.at((step + off) * t.interval), code):
            return step + off
    return None


def verify_totp(secret: str, code: str) -> bool:
    return totp_step(secret, code) is not None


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
