"""Análise do código-fonte do app sob teste (somente leitura): stack, rotas, componentes, endpoints,
validações e data-testid, além do histórico de commits para seleção de testes por impacto."""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
from pathlib import Path

from testpilot.db.pool import connection, transaction
from testpilot.services.admin import project_dir, secret_value

PATTERNS = {
    "route": [re.compile(r"""<Route[^>]*\bpath=["']([^"']+)["']"""), re.compile(r"""\bpath:\s*["'](/[^"']*)["']"""),
              re.compile(r"""@(?:app|router)\.(?:get|route)\(\s*["'](/[^"']*)["']""")],
    "endpoint": [re.compile(r"""\b(?:app|router)\.(get|post|put|patch|delete)\(\s*["'](/[^"']*)["']"""),
                 re.compile(r"""\[Http(Get|Post|Put|Patch|Delete)\(\s*"([^"]*)"\s*\)\]"""),
                 re.compile(r"""@(?:app|router)\.(post|put|patch|delete)\(\s*["'](/[^"']*)["']""")],
    "component": [re.compile(r"""export\s+(?:default\s+)?function\s+([A-Z]\w+)"""), re.compile(r"""export\s+const\s+([A-Z]\w+)\s*[:=]\s*\(""")],
    "test_id": [re.compile(r"""data-testid=["']([^"']+)["']""")],
    "validation": [re.compile(r"""(?:throw new \w*Error|raise \w*(?:Error|Exception)|ValidationError|BadRequest)\(\s*[f]?["']([^"']{6,140})["']"""),
                   # mensagens de validação acumuladas em dicionário (e["cpf"] = "CPF inválido.") — comum em Python/JS
                   re.compile(r"""\b(?:e|err|errs|errors|erros)\[["'][\w.-]+["']\]\s*=\s*f?["']([^"'{}]{6,140})["']""")],
}
CODE_EXT = {".ts", ".tsx", ".js", ".jsx", ".py", ".cs", ".java", ".vue", ".html"}


_BRANCH_RX = re.compile(r"^(?!-)(?!.*\.\.)[\w./+-]{1,200}$")


def validate_repo_url(url: str) -> str:
    """Aceita https://, ssh://, git@host:org/repo e caminho local. Nunca algo que o git leia como opção (-...)
    nem transportes que executam comandos (ext::, fd::)."""
    url = (url or "").strip()
    from testpilot.core.errors import AppError
    if not url or url.startswith("-") or any(c in url for c in ("\r", "\n", "\x00")) or len(url) > 500:
        raise AppError("bad_repo_url", "URL do repositório inválida")
    low = url.lower()
    if "::" in low.split("/")[0] or low.startswith(("ext:", "fd:")):
        raise AppError("bad_repo_url", "Transporte do Git não permitido")
    if low.startswith(("http://",)):
        raise AppError("insecure_repo_url", "Use HTTPS (http:// envia o código e a credencial sem criptografia)")
    return url


def validate_branch(branch: str) -> str:
    from testpilot.core.errors import AppError
    branch = (branch or "").strip()
    if not _BRANCH_RX.match(branch):
        raise AppError("bad_branch", "Nome de branch inválido")
    return branch


def _git(args: list[str], cwd: Path | None = None, env: dict | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True, timeout=600).stdout


def scan(root: Path, include: list[str], exclude: list[str]) -> tuple[list[dict], dict]:
    entities, stack = [], {}
    for p in root.rglob("*"):
        rel = p.relative_to(root).as_posix()
        if not p.is_file() or p.suffix not in CODE_EXT or any(rel.startswith(e) or f"/{e}" in f"/{rel}" for e in exclude) or "/.git/" in f"/{rel}":
            continue
        if include and not any(rel.startswith(i) for i in include):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        stack[p.suffix] = stack.get(p.suffix, 0) + 1
        for i, line in enumerate(text.splitlines(), 1):
            for kind, rxs in PATTERNS.items():
                for rx in rxs:
                    for m in rx.finditer(line):
                        g = m.groups()
                        name = f"{g[0].upper()} {g[1]}" if kind == "endpoint" and len(g) == 2 else g[-1]
                        entities.append({"kind": kind, "name": name, "file_path": rel, "line": i})
    seen, uniq = set(), []
    for e in entities:   # dois padrões podem achar a mesma rota na mesma linha
        k = (e["kind"], e["name"], e["file_path"], e["line"])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    entities = uniq
    langs = {".tsx": "React/TypeScript", ".ts": "TypeScript", ".py": "Python", ".cs": ".NET", ".java": "Java", ".vue": "Vue", ".js": "JavaScript"}
    return entities, {"languages": sorted({langs[k] for k in stack if k in langs}), "files": sum(stack.values())}


async def analyze_repo(repo_id: int) -> dict:
    async with connection() as conn:
        r = await conn.fetchrow("SELECT g.*, p.key FROM kb.git_repos g JOIN core.projects p ON p.id=g.project_id WHERE g.id=$1", repo_id)
        token = await secret_value(conn, r["auth_secret_id"]) if r["auth_secret_id"] else None
    dest = (await project_dir(r["key"])) / "repositorio-git" / "fonte"
    url = r["url"]
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    # o serviço roda como SYSTEM: repositórios locais de outro usuário precisam ser marcados como seguros
    url = validate_repo_url(url)
    branch = validate_branch(r["branch"])
    # transportes que executam comandos ficam desligados; hooks do repositório clonado nunca rodam
    cfg = [("safe.directory", "*"), ("protocol.ext.allow", "never"), ("protocol.fd.allow", "never"),
           ("core.hooksPath", os.devnull), ("http.followRedirects", "false")]
    if os.name == "nt":
        # Git for Windows com Schannel usa o repositório de certificados do Windows (CA corporativa/inspeção de TLS)
        cfg.append(("http.sslBackend", "schannel"))
    if os.environ.get("HTTPS_PROXY"):
        cfg.append(("http.proxy", os.environ["HTTPS_PROXY"]))
    if token and url.startswith("https://"):
        cfg.append(("http.extraHeader", f"Authorization: Bearer {token}"))
    env["GIT_CONFIG_COUNT"] = str(len(cfg))
    for i, (k, v) in enumerate(cfg):
        env[f"GIT_CONFIG_KEY_{i}"] = k
        env[f"GIT_CONFIG_VALUE_{i}"] = v

    def sync():
        if (dest / ".git").exists():
            _git(["fetch", "--depth", "200", "origin", "--", branch], dest, env)
            _git(["checkout", "-q", "FETCH_HEAD"], dest, env)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            _git(["clone", "-q", "--depth", "200", "--branch", branch, "--", url, str(dest)], None, env)
        head = _git(["rev-parse", "HEAD"], dest).strip()
        log = _git(["log", "-n", "100", "--name-only", "--format=@@%H|%an|%aI|%s"], dest)
        entities, stack = scan(dest, r["include_paths"], r["exclude_paths"])
        return head, log, entities, stack

    head, log, entities, stack = await asyncio.to_thread(sync)
    commits, cur = [], None
    for line in log.splitlines():
        if line.startswith("@@"):
            sha, author, date, msg = line[2:].split("|", 3)
            cur = {"sha": sha, "author": author, "date": date, "message": msg, "files": []}
            commits.append(cur)
        elif line.strip() and cur:
            cur["files"].append(line.strip())
    async with transaction() as conn:
        await conn.execute("DELETE FROM kb.code_entities WHERE repo_id=$1", repo_id)
        await conn.executemany("INSERT INTO kb.code_entities (repo_id, kind, name, file_path, line) VALUES ($1,$2,$3,$4,$5)",
                               [(repo_id, e["kind"], e["name"][:300], e["file_path"], e["line"]) for e in entities])
        for c in commits:
            await conn.execute("INSERT INTO kb.git_commits (repo_id, sha, author, committed_at, message, files) VALUES ($1,$2,$3,$4::timestamptz,$5,$6) "
                               "ON CONFLICT (repo_id, sha) DO NOTHING", repo_id, c["sha"], c["author"], c["date"], c["message"], c["files"])
        tids = sum(1 for e in entities if e["kind"] == "test_id")
        stack["test_ids"] = tids
        await conn.execute("UPDATE kb.git_repos SET last_commit=$2, last_synced_at=now(), stack=$3 WHERE id=$1", repo_id, head, stack)
        # validações viram regras de negócio candidatas (rastreáveis ao arquivo/linha)
        for i, e in enumerate([e for e in entities if e["kind"] == "validation"][:200]):
            await conn.execute("""INSERT INTO kb.requirements (project_id, code, kind, text, locator) VALUES ($1,$2,'business_rule',$3,$4)
                                  ON CONFLICT (project_id, code) DO UPDATE SET text=EXCLUDED.text, locator=EXCLUDED.locator""",
                               r["project_id"], f"COD-{i + 1:03d}", e["name"], f"{e['file_path']}:{e['line']}")
    return {"head": head, "entities": len(entities), "commits": len(commits)}


async def impacted_cases(project_id: int, files: list[str]) -> list[str]:
    """Casos cujo título/passos citam rotas/componentes definidos nos arquivos alterados."""
    async with connection() as conn:
        names = [r["name"] for r in await conn.fetch(
            "SELECT DISTINCT e.name FROM kb.code_entities e JOIN kb.git_repos g ON g.id=e.repo_id WHERE g.project_id=$1 AND e.file_path = ANY($2) "
            "AND e.kind IN ('route','component','endpoint','test_id')", project_id, files)]
        if not names:
            return []
        recs = await conn.fetch(
            """SELECT DISTINCT c.code FROM plan.plans p JOIN plan.cases c ON c.version_id=p.current_version_id
               LEFT JOIN plan.steps s ON s.case_id=c.id
               WHERE p.project_id=$1 AND EXISTS (SELECT 1 FROM unnest($2::text[]) n WHERE (position(' ' in n) > 0 AND s.action ILIKE '%' || split_part(n,' ',2) || '%')
                                                 OR s.action ILIKE '%' || n || '%' OR c.title ILIKE '%' || n || '%')""", project_id, names)
    return sorted(r["code"] for r in recs)
