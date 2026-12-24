"""Análise de repositório Git de ponta a ponta com um repositório local real (sem rede)."""
import json
import subprocess

import pytest

from testpilot.db.pool import connection


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "Dev", "GIT_AUTHOR_EMAIL": "dev@example.invalid",
                        "GIT_COMMITTER_NAME": "Dev", "GIT_COMMITTER_EMAIL": "dev@example.invalid",
                        "PATH": __import__("os").environ["PATH"], "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")})


@pytest.mark.asyncio(loop_scope="session")
async def test_analyze_local_repo_records_commits_and_imports_docs(db, tmp_path, monkeypatch):
    from testpilot.services import repo_analysis
    src = tmp_path / "origem"
    (src / "docs").mkdir(parents=True)
    (src / "README.md").write_text("# Loja\n\nO carrinho aceita no máximo 10 itens.\n", encoding="utf-8")
    (src / "docs" / "regras.md").write_text("## Regras\n\n- RN-01: CPF obrigatório\n", encoding="utf-8")
    (src / "app.py").write_text("def checkout(itens):\n    if len(itens) > 10:\n        raise ValueError('máximo 10')\n", encoding="utf-8")
    _git(src, "init", "-q", "-b", "trunk")
    _git(src, "add", ".")
    _git(src, "commit", "-q", "-m", "primeiro commit")
    root = tmp_path / "raiz"
    root.mkdir()
    async with connection() as conn:
        await conn.execute("INSERT INTO core.settings (key, value) VALUES ('paths', $1) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
                           {"root": str(root)})
        pid = await conn.fetchval("INSERT INTO core.projects (key, name, root_subdir) VALUES ('GITT','Git teste','GITT') RETURNING id")
        rid = await conn.fetchval("INSERT INTO kb.git_repos (project_id, url, branch) VALUES ($1,$2,'') RETURNING id", pid, str(src))
    # branch vazio = padrão do repositório ("trunk" aqui, nem main nem develop)
    out = await repo_analysis.analyze_repo(rid)
    assert out["commits"] == 1 and out["docs"] >= 2
    async with connection() as conn:
        c = await conn.fetchrow("SELECT committed_at, message FROM kb.git_commits WHERE repo_id=$1", rid)
        stack = await conn.fetchval("SELECT stack FROM kb.git_repos WHERE id=$1", rid)
        titles = {r["title"] for r in await conn.fetch("SELECT title FROM kb.sources WHERE project_id=$1", pid)}
    assert c["committed_at"] is not None and c["message"] == "primeiro commit"
    stack = stack if isinstance(stack, dict) else json.loads(stack)
    assert "error" not in stack
    assert any(t.startswith("Git: README") for t in titles) and any("regras" in t for t in titles)
