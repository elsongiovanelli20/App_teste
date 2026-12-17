"""Núcleo do gerador: chaves Ed25519 do emissor, emissão de licenças e registro local (SQLite)."""
from __future__ import annotations

import base64
import json
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .format import DEFAULT_LIMITS, MODULES, LicenseClaims, canonical, join_token, split_token


def default_home() -> Path:
    base = os.environ.get("APPDATA") if os.name == "nt" else str(Path.home() / ".config")
    return Path(os.environ.get("TPLICGEN_HOME", Path(base) / "TestPilotLicenseGenerator"))


@dataclass
class Issuer:
    home: Path

    @property
    def private_key_path(self) -> Path:
        return self.home / "issuer_private.pem"

    @property
    def public_key_path(self) -> Path:
        return self.home / "issuer_public.pem"

    @property
    def db_path(self) -> Path:
        return self.home / "licenses.sqlite"

    def has_keys(self) -> bool:
        return self.private_key_path.exists()

    def init_keys(self, passphrase: str) -> str:
        if self.has_keys():
            raise FileExistsError("Já existe um par de chaves. Faça backup antes de substituir.")
        if len(passphrase) < 10:
            raise ValueError("Use uma frase-senha com pelo menos 10 caracteres")
        self.home.mkdir(parents=True, exist_ok=True)
        key = Ed25519PrivateKey.generate()
        self.private_key_path.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(passphrase.encode())))
        pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        self.public_key_path.write_bytes(pub)
        if os.name != "nt":
            os.chmod(self.private_key_path, 0o600)
        return pub.decode()

    def public_key_pem(self) -> str:
        return self.public_key_path.read_text()

    def public_key_b64(self) -> str:
        pk = serialization.load_pem_public_key(self.public_key_path.read_bytes())
        return base64.b64encode(pk.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()

    def _private(self, passphrase: str) -> Ed25519PrivateKey:
        try:
            return serialization.load_pem_private_key(self.private_key_path.read_bytes(), passphrase.encode())  # type: ignore[return-value]
        except (ValueError, TypeError) as e:
            raise ValueError("Frase-senha incorreta") from e

    # ---------- registro ----------
    def _db(self) -> sqlite3.Connection:
        self.home.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(self.db_path)
        c.execute("""CREATE TABLE IF NOT EXISTS licenses (
            lid TEXT PRIMARY KEY, seq INTEGER NOT NULL, customer TEXT NOT NULL, edition TEXT NOT NULL, fingerprint TEXT NOT NULL,
            modules TEXT NOT NULL, limits TEXT NOT NULL, valid_from INTEGER NOT NULL, valid_until INTEGER NOT NULL,
            issued_at INTEGER NOT NULL, notes TEXT, token TEXT NOT NULL)""")
        return c

    def next_seq(self) -> int:
        with self._db() as c:
            return (c.execute("SELECT max(seq) FROM licenses").fetchone()[0] or 0) + 1

    def issue(self, *, passphrase: str, customer: str, fingerprint: str, modules: list[str], valid_until: datetime,
              valid_from: datetime | None = None, edition: str = "Enterprise on-premise", limits: dict | None = None,
              notes: str | None = None) -> dict:
        unknown = set(modules) - set(MODULES)
        if unknown:
            raise ValueError(f"Módulos desconhecidos: {', '.join(sorted(unknown))}")
        if not customer.strip():
            raise ValueError("Informe o cliente")
        fp = fingerprint.strip().upper()
        if fp != "*" and not (fp.startswith("TPA-") and len(fp) == 23):
            raise ValueError("Código da instalação inválido (formato TPA-XXXX-XXXX-XXXX-XXXX) ou * para qualquer máquina")
        nbf = int((valid_from or datetime.now(timezone.utc)).timestamp())
        exp = int(valid_until.timestamp())
        if exp <= nbf:
            raise ValueError("A data final precisa ser depois da inicial")
        claims = LicenseClaims(lid=str(uuid.uuid4()), seq=self.next_seq(), customer=customer.strip(), edition=edition,
                               iat=int(time.time()), nbf=nbf, exp=exp, fp=fp, modules=sorted(set(modules) | {"core"}),
                               limits={**DEFAULT_LIMITS, **(limits or {})})
        raw = canonical(claims.to_payload())
        token = join_token(raw, self._private(passphrase).sign(raw))
        with self._db() as c:
            c.execute("INSERT INTO licenses VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (claims.lid, claims.seq, claims.customer, claims.edition, claims.fp, json.dumps(claims.modules),
                       json.dumps(claims.limits), nbf, exp, claims.iat, notes, token))
        return {"token": token, **claims.to_payload()}

    def list(self) -> list[dict]:
        with self._db() as c:
            c.row_factory = sqlite3.Row
            return [dict(r) for r in c.execute("SELECT * FROM licenses ORDER BY issued_at DESC")]

    def verify(self, token: str) -> dict:
        payload, raw, sig = split_token(token)
        pk = serialization.load_pem_public_key(self.public_key_path.read_bytes())
        assert isinstance(pk, Ed25519PublicKey)
        pk.verify(sig, raw)
        return payload


def write_lic_file(path: Path, issued: dict) -> None:
    """Arquivo .lic: cabeçalho legível + a chave. O app aceita o arquivo inteiro ou só a linha TP1."""
    until = datetime.fromtimestamp(issued["exp"], timezone.utc).strftime("%d/%m/%Y")
    path.write_text(f"# Orqion Provixa · licença\n# Cliente: {issued['customer']}\n# Válida até: {until}\n"
                    f"# Módulos: {', '.join(issued['modules'])}\n{issued['token']}\n", encoding="utf-8")


def token_from_text(text: str) -> str:
    for line in text.splitlines():
        if line.strip().startswith("TP1."):
            return line.strip()
    return text.strip()
