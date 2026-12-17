"""Cofre local: AES-256-GCM com chave-mestra protegida pelo Windows (DPAPI, escopo da máquina).

Em outros sistemas a chave fica em arquivo com permissão 0600 (uso em desenvolvimento).
A chave-mestra também deriva a chave de HMAC do estado da licença.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_master: bytes | None = None


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = BLOB()
    CRYPTPROTECT_LOCAL_MACHINE = 0x4
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    args = (ctypes.byref(blob_in), None, None, None, None, CRYPTPROTECT_LOCAL_MACHINE, ctypes.byref(blob_out)) \
        if protect else (ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
    if not fn(*args):
        raise OSError("Falha no DPAPI")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def load_or_create_master_key(path: Path) -> bytes:
    global _master
    if _master:
        return _master
    if path.exists():
        try:
            raw = path.read_bytes()
        except PermissionError:
            raise RuntimeError(
                f"Sem permissão para ler {path}. A conta que roda o servidor precisa de leitura nesse arquivo. "
                f'Como administrador: icacls "{path}" /grant "<conta do serviço>:R"') from None
        _master = _dpapi(raw, protect=False) if os.name == "nt" else raw
    else:
        key = AESGCM.generate_key(bit_length=256)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_dpapi(key, protect=True) if os.name == "nt" else key)
        if os.name != "nt":
            os.chmod(path, 0o600)
        else:
            # DPAPI de escopo da máquina: qualquer conta local que LEIA o arquivo consegue decifrá-lo.
            # Por isso o arquivo fica restrito a Administradores, SYSTEM e a conta que roda o servidor
            # (SIDs, independe do idioma do Windows). Sem a conta do serviço, ele não leria a própria chave.
            restrict_key_file(path)
        _master = key
    return _master


def _current_sid() -> str | None:
    import subprocess
    try:
        out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=15).stdout.strip()
        sid = out.rsplit(",", 1)[-1].strip().strip('"')
        return sid if sid.startswith("S-1-") else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def restrict_key_file(path: Path) -> None:
    import subprocess
    grants = ["*S-1-5-32-544:F", "*S-1-5-18:F"]
    sid = _current_sid()
    if sid:
        grants.append(f"*{sid}:F")
    else:   # sem SID não restringe: melhor herdar a ACL da pasta do que travar o próprio serviço
        return
    args = ["icacls", str(path), "/inheritance:r"]
    for g in grants:
        args += ["/grant:r", g]
    subprocess.run(args, capture_output=True, check=False)


def set_master_key_for_tests(key: bytes) -> None:
    global _master
    _master = key


def master_key() -> bytes:
    if _master is None:
        from testpilot.config import get_settings
        return load_or_create_master_key(get_settings().master_key_file)
    return _master


def subkey(purpose: str) -> bytes:
    return hmac.new(master_key(), purpose.encode(), hashlib.sha256).digest()


def encrypt(plaintext: bytes, aad: bytes = b"") -> tuple[bytes, bytes]:
    nonce = os.urandom(12)
    return nonce, AESGCM(subkey("vault-v1")).encrypt(nonce, plaintext, aad)


def decrypt(nonce: bytes, ciphertext: bytes, aad: bytes = b"") -> bytes:
    return AESGCM(subkey("vault-v1")).decrypt(nonce, ciphertext, aad)


def seal(plaintext: bytes) -> bytes:
    """Formato compacto nonce||ciphertext (para colunas bytea únicas, ex.: segredo do MFA)."""
    n, c = encrypt(plaintext)
    return n + c


def unseal(blob: bytes) -> bytes:
    return decrypt(blob[:12], blob[12:])


def mac(data: bytes) -> bytes:
    return hmac.new(subkey("license-state-v1"), data, hashlib.sha256).digest()
