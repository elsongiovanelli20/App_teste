"""Estado da licença em tempo de execução: bloqueio total, módulos liberados, limites e proteção de relógio."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any

from testpilot.core.errors import AppError, Forbidden, Locked
from testpilot.db.pool import transaction, connection
from testpilot.security import vault

from .fingerprint import installation_code
from .format import MODULES
from .verifier import LicenseError, VerifiedLicense, load_public_key, verify_token

CLOCK_TOLERANCE = timedelta(minutes=10)


def _state_mac(active_id: int | None, last_seen: datetime, tamper: bool) -> bytes:
    return vault.mac(f"{active_id}|{last_seen.astimezone(timezone.utc).isoformat()}|{tamper}".encode())


class LicenseManager:
    def __init__(self) -> None:
        self.public_key = None
        self.current: VerifiedLicense | None = None
        self.status: str = "missing"          # active | expired | missing | tampered | invalid
        self.reason: str = "Nenhuma licença instalada"
        self._last_refresh = 0.0

    def configure(self, public_key_value: str) -> None:
        self.public_key = load_public_key(public_key_value)

    # ---------- carga e verificação periódica ----------
    async def refresh(self, now: float | None = None) -> None:
        now_ts = now if now is not None else time.time()
        now_dt = datetime.fromtimestamp(now_ts, timezone.utc)
        async with transaction() as conn:
            st = await conn.fetchrow("SELECT * FROM lic.state WHERE id = 1 FOR UPDATE")
            lic = None
            if st["active_license_id"]:
                lic = await conn.fetchrow("SELECT * FROM lic.licenses WHERE id = $1", st["active_license_id"])

            tamper = st["tamper_detected"]
            if st["mac"] is not None and st["mac"] != _state_mac(st["active_license_id"], st["last_seen_at"], tamper):
                tamper = True
                await self._event(conn, "state_tampered", {})
            if st["mac"] is not None and now_dt + CLOCK_TOLERANCE < st["last_seen_at"]:
                tamper = True
                await self._event(conn, "clock_rollback", {"now": now_dt.isoformat(),
                                                           "last_seen": st["last_seen_at"].isoformat()})
            last_seen = max(st["last_seen_at"], now_dt)
            await conn.execute("UPDATE lic.state SET last_seen_at = $1, tamper_detected = $2, mac = $3 WHERE id = 1",
                               last_seen, tamper, _state_mac(st["active_license_id"], last_seen, tamper))

        self._last_refresh = now_ts
        if tamper:
            self.current, self.status = None, "tampered"
            self.reason = "Alteração no relógio ou no estado da licença detectada. Insira a chave novamente."
            return
        if not lic:
            self.current, self.status, self.reason = None, "missing", "Nenhuma licença instalada"
            return
        try:
            v = verify_token(lic["token"], self.public_key, check_time=False)
        except LicenseError as e:
            self.current, self.status, self.reason = None, "invalid", e.message
            return
        self.current = v
        if now_ts >= v.claims.exp:
            self.status, self.reason = "expired", "Licença expirada"
        elif now_ts < v.claims.nbf:
            self.status, self.reason = "invalid", "A licença ainda não começou a valer"
        else:
            self.status, self.reason = "active", "Licença ativa"

    async def maybe_refresh(self, every_seconds: int = 60) -> None:
        if time.time() - self._last_refresh >= every_seconds:
            await self.refresh()

    # ---------- instalação ----------
    async def install(self, token: str, user_id: int | None) -> dict[str, Any]:
        # aceita o conteúdo inteiro do arquivo .lic (linhas de comentário + linha TP1)
        token = next((ln.strip() for ln in token.splitlines() if ln.strip().startswith("TP1.")), token.strip())
        try:
            v = verify_token(token, self.public_key)
        except LicenseError as e:
            async with connection() as conn:
                await self._event(conn, "rejected", {"code": e.code, "message": e.message})
            raise AppError(e.code, e.message, status=422) from e
        c = v.claims
        async with transaction() as conn:
            prev = await conn.fetchrow("SELECT l.seq, l.license_id FROM lic.state s JOIN lic.licenses l "
                                       "ON l.id = s.active_license_id WHERE s.id = 1")
            if prev and c.seq < prev["seq"]:
                raise AppError("older_license", "Esta chave é mais antiga que a licença atual", status=422)
            lic_id = await conn.fetchval(
                """INSERT INTO lic.licenses (license_id, seq, customer, edition, modules, limits, fingerprint,
                       valid_from, valid_until, token, installed_by)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,to_timestamp($8),to_timestamp($9),$10,$11)
                   ON CONFLICT (license_id) DO UPDATE SET installed_at = now(), installed_by = EXCLUDED.installed_by
                   RETURNING id""",
                c.lid, c.seq, c.customer, c.edition, c.modules, c.limits, c.fp, c.nbf, c.exp, token, user_id)
            now = datetime.now(timezone.utc)
            await conn.execute("UPDATE lic.state SET active_license_id = $1, tamper_detected = false, last_seen_at = $2,"
                               " mac = $3 WHERE id = 1", lic_id, now, _state_mac(lic_id, now, False))
            await self._event(conn, "installed", {"lid": c.lid, "seq": c.seq, "exp": c.exp})
        await self.refresh()
        return self.describe()

    # ---------- consultas ----------
    def describe(self) -> dict[str, Any]:
        c = self.current.claims if self.current else None
        return {
            "status": self.status,
            "reason": self.reason,
            "installation_code": installation_code(),
            "customer": c.customer if c else None,
            "edition": c.edition if c else None,
            "valid_from": datetime.fromtimestamp(c.nbf, timezone.utc).isoformat() if c else None,
            "valid_until": datetime.fromtimestamp(c.exp, timezone.utc).isoformat() if c else None,
            "days_left": self.current.days_left if self.current and self.status == "active" else 0,
            "modules": c.modules if c else [],
            "limits": c.limits if c else {},
            "all_modules": MODULES,
            "license_id": c.lid if c else None,
            "key_suffix": self.current.token[-6:] if self.current else None,
        }

    def ensure_active(self) -> None:
        if self.status != "active":
            raise Locked(f"license_{self.status}", self.reason, installation_code=installation_code())

    def ensure_module(self, module: str) -> None:
        self.ensure_active()
        if module not in self.current.claims.modules:
            raise Forbidden("module_not_licensed", f"Módulo “{MODULES.get(module, module)}” não está liberado na licença",
                            module=module)

    def limit(self, name: str) -> int:
        self.ensure_active()
        return int(self.current.claims.limits.get(name, 0))

    @staticmethod
    async def _event(conn, kind: str, details: dict) -> None:
        await conn.execute("INSERT INTO lic.events (kind, details) VALUES ($1, $2)", kind, details)


license_manager = LicenseManager()
