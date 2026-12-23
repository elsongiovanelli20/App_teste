"""Configurações > Rede: proxy, CAs adicionais e diagnóstico de conectividade/TLS para ambientes corporativos."""
from __future__ import annotations

import asyncio
import os
from urllib.parse import urlsplit

from testpilot import netcfg
from testpilot.config import get_settings
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError
from testpilot.db.pool import connection
from testpilot.services.audit import record


def _ca_file():
    return get_settings().data_dir / "ca-adicionais.pem"


async def load_network_settings() -> None:
    """Na subida do servidor: aplica o que foi salvo na tela (sobrepõe o arquivo de configuração)."""
    async with connection() as conn:
        cfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='network'") or {}
    _apply_live(cfg)


def _apply_live(cfg: dict) -> None:
    proxy = (cfg.get("proxy") or "").strip()
    if proxy:
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
            os.environ[k] = proxy
        netcfg._STATE["proxy"] = netcfg._mask_proxy(proxy)
    elif cfg.get("proxy") == "":
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
            os.environ.pop(k, None)
        netcfg._STATE["proxy"] = None
    extra = ",".join(x for x in (cfg.get("no_proxy"), netcfg.LOCAL) if x)
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = extra
    if _ca_file().exists() and netcfg._STATE.get("ca_bundle") != str(_ca_file()):
        netcfg._STATE["ca_bundle"] = str(_ca_file())
        netcfg._extend_default_context(str(_ca_file()))


@capability("network.get", permission="settings.manage")
async def network_get(ctx: Ctx) -> dict:
    """Situação da rede deste servidor: certificados do Windows, proxy, CAs adicionais."""
    async with connection() as conn:
        cfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='network'") or {}
    st = netcfg.state()
    ca = _ca_file()
    count = ca.read_text(encoding="ascii", errors="ignore").count("BEGIN CERTIFICATE") if ca.exists() else 0
    return {"system_trust": st["system_trust"], "system_trust_error": st["error"], "proxy": st["proxy"],
            "no_proxy": cfg.get("no_proxy", ""), "proxy_configured": bool(cfg.get("proxy")), "extra_cas": count,
            "env_proxy": bool(os.environ.get("HTTPS_PROXY"))}


@capability("network.set", permission="settings.manage", mutates=True)
async def network_set(ctx: Ctx, proxy: str | None = None, no_proxy: str | None = None, ca_pem: str | None = None,
                      clear_cas: bool = False) -> dict:
    """Proxy de saída (http://usuario:senha@proxy:8080), exceções (dominio.local,10.0.0.0/8) e certificados
    de CA adicionais em PEM (ex.: a CA da inspeção de TLS, quando não estiver no Windows). Vale na hora."""
    async with connection() as conn:
        cfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='network'") or {}
        if proxy is not None:
            p = proxy.strip()
            if p and not urlsplit(p if "://" in p else f"http://{p}").hostname:
                raise AppError("bad_proxy", "Endereço de proxy inválido")
            cfg["proxy"] = p
        if no_proxy is not None:
            cfg["no_proxy"] = no_proxy.strip()
        await conn.execute("INSERT INTO core.settings (key, value) VALUES ('network', $1) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", cfg)
    if clear_cas and _ca_file().exists():
        _ca_file().unlink()
    if ca_pem:
        from cryptography import x509
        try:
            certs = x509.load_pem_x509_certificates(ca_pem.encode())
        except Exception as e:  # noqa: BLE001
            raise AppError("bad_pem", "Conteúdo não é certificado PEM (-----BEGIN CERTIFICATE-----)") from e
        old = _ca_file().read_text(encoding="ascii") if _ca_file().exists() else ""
        from cryptography.hazmat.primitives.serialization import Encoding
        _ca_file().write_text(old + "".join(c.public_bytes(Encoding.PEM).decode() for c in certs), encoding="ascii")
    _apply_live(cfg)
    await record(ctx, action="network.updated", target_kind="settings", target_id="network",
                 details={"proxy": bool(cfg.get("proxy")), "cas_added": bool(ca_pem), "cleared": clear_cas})
    return await network_get(ctx)


@capability("network.diagnose", permission="settings.manage")
async def network_diagnose(ctx: Ctx, urls: list[str] | None = None) -> dict:
    """Testa DNS, conexão e TLS dos endereços que o Provixa.IA usa (provedores de IA, Git, SSO) e mostra quem
    assinou o certificado: emissor desconhecido = inspeção de TLS do proxy corporativo."""
    targets = list(urls or [])
    async with connection() as conn:
        for r in await conn.fetch("SELECT base_url FROM ai.providers WHERE enabled AND base_url IS NOT NULL"):
            targets.append(r["base_url"])
        for r in await conn.fetch("SELECT url FROM kb.git_repos"):
            if r["url"].startswith("https://"):
                targets.append(r["url"])
        sso = await conn.fetchval("SELECT value->>'issuer' FROM core.settings WHERE key='sso'")
        if sso:
            targets.append(sso)
    if not targets:
        targets = ["https://api.openai.com", "https://api.anthropic.com", "https://github.com"]
    seen, out = set(), []
    for t in targets:
        u = urlsplit(t if "://" in t else f"https://{t}")
        if not u.hostname or u.hostname in seen or u.hostname in ("127.0.0.1", "localhost"):
            continue
        seen.add(u.hostname)
        out.append(await asyncio.to_thread(netcfg.probe, f"{u.scheme}://{u.hostname}{f':{u.port}' if u.port else ''}"))
    note = None
    if os.environ.get("HTTPS_PROXY"):
        note = ("Com proxy configurado, o teste direto de TLS pode falhar mesmo com o app funcionando (o proxy faz a conexão). "
                "Use o 'Testar conexão' do provedor de IA para o caminho real.")
    return {"state": netcfg.state(), "results": out, "note": note}
