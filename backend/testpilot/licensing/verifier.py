"""Verificação offline da chave de liberação (Ed25519)."""
from __future__ import annotations

import base64
import time
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from .format import LicenseClaims, split_token
from .fingerprint import installation_code


class LicenseError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def load_public_key(value: str) -> Ed25519PublicKey:
    value = value.strip()
    if not value:
        raise LicenseError("no_public_key", "Chave pública do emissor não configurada")
    if value.startswith("-----BEGIN"):
        key = load_pem_public_key(value.encode())
    else:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(value))
    if not isinstance(key, Ed25519PublicKey):
        raise LicenseError("bad_public_key", "A chave pública precisa ser Ed25519")
    return key


@dataclass
class VerifiedLicense:
    claims: LicenseClaims
    token: str

    @property
    def days_left(self) -> int:
        return max(0, int((self.claims.exp - time.time()) // 86400))


def verify_token(token: str, public_key: Ed25519PublicKey, *, now: float | None = None,
                 fingerprint: str | None = None, check_time: bool = True) -> VerifiedLicense:
    try:
        payload, raw, sig = split_token(token)
    except Exception as e:  # noqa: BLE001
        raise LicenseError("malformed", "Chave de liberação mal formatada") from e
    try:
        public_key.verify(sig, raw)
    except InvalidSignature as e:
        raise LicenseError("bad_signature", "Assinatura inválida: a chave não foi emitida pelo fornecedor") from e
    claims = LicenseClaims.from_payload(payload)
    fp = fingerprint or installation_code()
    if claims.fp != "*" and claims.fp != fp:
        raise LicenseError("wrong_machine", f"Esta chave foi emitida para outra instalação ({claims.fp})")
    if check_time:
        t = now if now is not None else time.time()
        if t < claims.nbf:
            raise LicenseError("not_yet_valid", "A licença ainda não começou a valer")
        if t >= claims.exp:
            raise LicenseError("expired", "Licença expirada")
    return VerifiedLicense(claims=claims, token=token)
