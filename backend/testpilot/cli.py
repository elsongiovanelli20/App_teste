"""Linha de comando: python -m testpilot <comando>"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import secrets
import sys


def main() -> None:
    ap = argparse.ArgumentParser(prog="testpilot", description="Provixa.IA — servidor on-premise")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="Sobe API + MCP + worker + agendador")
    sub.add_parser("migrate", help="Aplica as migrações do banco")
    ad = sub.add_parser("create-admin", help="Cria o primeiro administrador")
    ad.add_argument("--email", required=True)
    ad.add_argument("--name", default="Administrador")
    sub.add_parser("installation-code", help="Mostra o código desta instalação (para pedir a licença)")
    sub.add_parser("gen-secret", help="Gera um segredo aleatório para TP_JWT_SECRET")
    sr = sub.add_parser("set-root", help="Define o diretório raiz de evidências/logs/relatórios")
    sr.add_argument("path")
    lic = sub.add_parser("install-license", help="Instala chave de liberação a partir de texto ou arquivo .lic")
    lic.add_argument("value")
    er = sub.add_parser("enroll-runner", help="Cadastra o runner desta máquina e grava runner.json (instalação por usuário)")
    er.add_argument("--config", required=True, help="caminho do runner.json a gravar")
    er.add_argument("--server", required=True)
    er.add_argument("--work-dir", required=True)
    er.add_argument("--channel", default="")
    er.add_argument("--executable", default="")
    a = ap.parse_args()
    _network()

    if a.cmd == "serve":
        import uvicorn
        from testpilot.config import get_settings
        s = get_settings()
        if not s.jwt_secret:
            sys.exit("TP_JWT_SECRET não configurado (rode o instalador ou 'testpilot gen-secret').")
        uvicorn.run("testpilot.app:create_app", factory=True, host=s.host, port=s.port, log_level="info", proxy_headers=False)
    elif a.cmd == "migrate":
        from testpilot.db.migrate import main as m
        sys.argv = sys.argv[:1]
        m()
    elif a.cmd == "create-admin":
        asyncio.run(_create_admin(a.email, a.name))
    elif a.cmd == "installation-code":
        from testpilot.licensing.fingerprint import installation_code
        print(installation_code())
    elif a.cmd == "gen-secret":
        print(secrets.token_urlsafe(48))
    elif a.cmd == "set-root":
        asyncio.run(_set_root(a.path))
    elif a.cmd == "install-license":
        asyncio.run(_install(a.value))
    elif a.cmd == "enroll-runner":
        asyncio.run(_enroll_runner(a))


def _network() -> None:
    """Antes de qualquer conexão: CAs do Windows (inspeção de TLS corporativa), proxy e CAs adicionais."""
    from testpilot import netcfg
    from testpilot.config import get_settings
    s = get_settings()
    extra = s.ca_bundle or (str(s.data_dir / "ca-adicionais.pem") if (s.data_dir / "ca-adicionais.pem").exists() else "")
    netcfg.apply(proxy=s.proxy or None, no_proxy=s.no_proxy or None, ca_bundle=extra or None, system_trust=s.system_trust)


async def _create_admin(email: str, name: str) -> None:
    from testpilot.config import get_settings
    from testpilot.db.pool import close_pool, init_pool
    from testpilot.services.identity import bootstrap_admin
    pw = getpass.getpass("Senha do administrador: ")
    await init_pool(get_settings().database_url, 1, 2)
    try:
        print("Usuário criado:", await bootstrap_admin(email, pw, name))
    finally:
        await close_pool()


async def _install(value: str) -> None:
    from pathlib import Path
    from testpilot.config import get_settings
    from testpilot.db.pool import close_pool, init_pool
    from testpilot.licensing.manager import license_manager
    s = get_settings()
    token = Path(value).read_text(encoding="utf-8").strip() if Path(value).exists() else value
    await init_pool(s.database_url, 1, 2)
    try:
        license_manager.configure(s.license_public_key)
        await license_manager.refresh()
        d = await license_manager.install(token, None)
        print(f"Licença {d['status']} · {d['customer']} · válida até {d['valid_until']} · módulos: {', '.join(d['modules'])}")
    finally:
        await close_pool()


async def _set_root(path: str) -> None:
    import asyncpg
    from testpilot.config import get_settings
    c = await asyncpg.connect(get_settings().database_url)
    try:
        await c.execute("UPDATE core.settings SET value = jsonb_set(value, '{root}', to_jsonb($1::text)) WHERE key='paths'", path)
    finally:
        await c.close()
    print("Diretório raiz:", path)


async def _enroll_runner(a) -> None:
    """Cadastra a máquina local como runner (só quando ainda não há runner.json válido) e grava a configuração."""
    import json
    import platform
    from pathlib import Path
    from testpilot.config import get_settings
    from testpilot.core.capability import Ctx
    from testpilot.db.pool import connection, init_pool
    from testpilot.licensing.manager import license_manager
    from testpilot.security.auth import SYSTEM
    from testpilot.services.monitoring import machines_enroll
    cfg_path = Path(a.config)
    s = get_settings()
    await init_pool(s.database_url)
    license_manager.configure(s.license_public_key)
    await license_manager.refresh()
    host = platform.node() or "local"
    code = f"LOCAL-{host}"[:40].upper()
    async with connection() as conn:
        exists = await conn.fetchval("SELECT 1 FROM run.machines WHERE code=$1 AND status <> 'disabled'", code)
        if exists and cfg_path.exists():
            print("runner já cadastrado"); return
        if exists:
            await conn.execute("UPDATE run.machines SET status='disabled', code=code || '-old-' || id WHERE code=$1", code)
    r = await machines_enroll(Ctx(principal=SYSTEM), code=code, hostname=host, kind="web", max_slots=2)
    cfg = {"server": a.server, "token": r["runner_token"], "slots": 2, "work_dir": a.work_dir, "headless": "1", "browser_mode": "isolated"}
    if a.executable:
        cfg["browser_executable"] = a.executable
    elif a.channel:
        cfg["browser_channel"] = a.channel
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    print(f"runner {code} cadastrado")
