"""tplicgen — gerador de chaves de liberação do Orqion Provixa (uso exclusivo do fornecedor).

  tplicgen init                          cria o par de chaves do emissor (guarde o backup!)
  tplicgen public-key                    mostra a chave pública para configurar no servidor (TP_LICENSE_PUBLIC_KEY)
  tplicgen modules                       lista os módulos
  tplicgen issue --customer ACME --fingerprint TPA-... --days 365 --modules scripts,agents --max-users 25 --out acme.lic
  tplicgen list                          licenças emitidas
  tplicgen verify arquivo.lic|TOKEN      confere assinatura e mostra o conteúdo
  tplicgen gui                           abre a interface gráfica
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .core import Issuer, default_home, token_from_text, write_lic_file
from .format import MODULES


def _date(s: str) -> datetime:
    d = datetime.strptime(s, "%d/%m/%Y") if "/" in s else datetime.strptime(s, "%Y-%m-%d")
    return d.replace(hour=23, minute=59, second=59, tzinfo=timezone.utc)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="tplicgen", description="Gerador de licenças do Orqion Provixa")
    ap.add_argument("--home", type=Path, default=default_home(), help="pasta das chaves e do registro")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    pk = sub.add_parser("public-key")
    pk.add_argument("--format", choices=["pem", "base64"], default="base64")
    sub.add_parser("modules")
    i = sub.add_parser("issue")
    i.add_argument("--customer", required=True)
    i.add_argument("--fingerprint", required=True, help="código da instalação TPA-... ou * (qualquer máquina)")
    g = i.add_mutually_exclusive_group(required=True)
    g.add_argument("--days", type=int)
    g.add_argument("--until", type=_date, help="dd/mm/aaaa")
    i.add_argument("--from", dest="from_", type=_date)
    i.add_argument("--modules", default="all", help="lista separada por vírgula ou 'all'")
    i.add_argument("--edition", default="Enterprise on-premise")
    i.add_argument("--max-users", type=int, default=25)
    i.add_argument("--max-agents", type=int, default=5)
    i.add_argument("--max-projects", type=int, default=20)
    i.add_argument("--max-machines", type=int, default=10)
    i.add_argument("--notes")
    i.add_argument("--out", type=Path)
    sub.add_parser("list")
    v = sub.add_parser("verify")
    v.add_argument("value")
    sub.add_parser("gui")
    a = ap.parse_args(argv)
    iss = Issuer(a.home)

    if a.cmd == "gui":
        from .gui import run
        run(iss)
        return
    if a.cmd == "init":
        p1 = _pass("Nova frase-senha da chave do emissor: ")
        if _pass("Repita: ") != p1:
            sys.exit("As frases-senha não conferem")
        iss.init_keys(p1)
        print(f"Chaves criadas em {a.home}\nChave pública (configure no servidor como TP_LICENSE_PUBLIC_KEY):\n{iss.public_key_b64()}")
        print("IMPORTANTE: faça backup de issuer_private.pem e da frase-senha. Sem eles não é possível emitir novas licenças.")
    elif a.cmd == "public-key":
        print(iss.public_key_pem() if a.format == "pem" else iss.public_key_b64())
    elif a.cmd == "modules":
        for k, d in MODULES.items():
            print(f"{k:15} {d}")
    elif a.cmd == "issue":
        mods = list(MODULES) if a.modules == "all" else [m.strip() for m in a.modules.split(",") if m.strip()]
        until = a.until or (datetime.now(timezone.utc) + timedelta(days=a.days)).replace(hour=23, minute=59, second=59)
        res = iss.issue(passphrase=_pass("Frase-senha do emissor: "), customer=a.customer, fingerprint=a.fingerprint, modules=mods,
                        valid_until=until, valid_from=a.from_, edition=a.edition, notes=a.notes,
                        limits={"max_users": a.max_users, "max_agents": a.max_agents, "max_projects": a.max_projects,
                                "max_machines": a.max_machines})
        if a.out:
            write_lic_file(a.out, res)
            print(f"Arquivo gravado: {a.out}")
        print(f"Licença #{res['seq']} para {res['customer']} até {datetime.fromtimestamp(res['exp'], timezone.utc):%d/%m/%Y}")
        print(res["token"])
    elif a.cmd == "list":
        for r in iss.list():
            print(f"#{r['seq']:<4} {r['customer']:<30} até {datetime.fromtimestamp(r['valid_until'], timezone.utc):%d/%m/%Y}  "
                  f"{r['fingerprint']}  {', '.join(json.loads(r['modules']))}")
    elif a.cmd == "verify":
        txt = Path(a.value).read_text(encoding="utf-8") if Path(a.value).exists() else a.value
        print(json.dumps(iss.verify(token_from_text(txt)), indent=2, ensure_ascii=False))


def _pass(prompt: str) -> str:
    import os
    return os.environ.get("TPLICGEN_PASSPHRASE") or getpass.getpass(prompt)


if __name__ == "__main__":
    main()
