"""Geração do código Python determinístico (pytest + testpilot_kit) a partir de uma versão aprovada."""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

from testpilot.ai import heuristic
from testpilot.core import queue
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.licensing.manager import license_manager
from testpilot.services.admin import project_dir
from testpilot.services.plans import load_version


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:50] or "caso"


def _py(s: str | None) -> str:
    return "None" if s is None else json.dumps(s, ensure_ascii=False)


def render_case(case: dict, plan_name: str, label: str) -> str:
    reqs = case.get("requirement_codes") or []
    lines = [
        f"# Gerado pelo Provixa.IA · {plan_name} {label} · {case['code']}",
        "# Não edite à mão: ajustes devem ser feitos no plano (o código é regenerado).",
        "import pytest",
        "",
        "",
        f"@pytest.mark.tp_case({_py(case['code'])}, title={_py(case['title'])}, reqs={json.dumps(reqs)})",
        f"def test_{_slug(case['code'])}_{_slug(case['title'])[:30]}(tp):",
    ]
    if not case["steps"]:
        lines.append(f"    tp.agent_task({_py(case['title'])}, expected={_py(case.get('expected'))},"
                     f" instructions={_py(case.get('agent_instructions'))})")
    for st in case["steps"]:
        p = st.get("parsed") or heuristic.parse_step(st["action"])
        n = st["ord"]
        label_txt = _py(st["action"])
        if not p:
            call = f"tp.agent_step({label_txt})"
        else:
            a = p["args"]
            call = {
                "open": lambda: f"tp.open({_py(a[0])})",
                "fill": lambda: f"tp.fill({_py(a[0])}, {_py(a[1])})",
                "select": lambda: f"tp.select({_py(a[0])}, {_py(a[1])})",
                "click": lambda: f"tp.click({_py(a[0])})",
                "expect_text": lambda: f"tp.expect_text({_py(a[0])})",
                "expect_absent": lambda: f"tp.expect_absent({_py(a[0])})",
                "expect_field": lambda: f"tp.expect_field({_py(a[0])}, {_py(a[1])})",
                "api": lambda: f"tp.api({_py(a[0].upper())}, {_py(a[1])}, json={a[2] or 'None'}, status={a[3]}, contains={_py(a[4])}"
                               + (f", max_ms={a[5]})" if len(a) > 5 and a[5] else ")"),
                "expect_url": lambda: f"tp.expect_url({_py(a[0])})",
                "check": lambda: f"tp.check({_py(a[0])})",
                "uncheck": lambda: f"tp.check({_py(a[0])}, False)",
                "wait": lambda: f"tp.wait({a[0].replace(',', '.')})",
                "upload": lambda: f"tp.upload({_py(a[1])}, {_py(a[0])})",
                "expect_enabled": lambda: f"tp.expect_enabled({_py(a[0])})",
                "expect_disabled": lambda: f"tp.expect_enabled({_py(a[0])}, False)",
                "expect_visible": lambda: f"tp.expect_visible({_py(a[0])})",
                "expect_hidden": lambda: f"tp.expect_visible({_py(a[0])}, False)",
                "dialog": lambda: f"tp.expect_dialog(accept={a[0].lower().startswith('confirm')}, contains={_py(a[1])})",
                "press": lambda: f"tp.press({_py(a[0])})",
                "probe_xss": lambda: f"tp.probe_xss({_py(a[0])})",
                "expect_no_xss": lambda: "tp.expect_no_xss()",
                "probe_auth": lambda: f"tp.probe_auth({_py(a[0])})",
                "probe_upload": lambda: f"tp.probe_upload({_py(a[1])}, {_py(a[0])})",
                "capture": lambda: f"tp.capture_id({_py(a[0]) if a and a[0] else ''})",
            }[p["kind"]]()
        lines.append(f"    with tp.step({n}, {label_txt}):")
        lines.append(f"        {call}")
    if case.get("expected") and case["steps"]:
        lines.append(f"    tp.note_expected({_py(case['expected'])})")
    return "\n".join(lines) + "\n"


CONFTEST = '''# Gerado pelo Provixa.IA. Fixtures fornecidas pelo pacote testpilot_kit (instalado nas máquinas de execução).
pytest_plugins = ["testpilot_kit.pytest_plugin"]
'''


async def build_artifact(artifact_id: int) -> dict:
    async with connection() as conn:
        a = await conn.fetchrow("SELECT * FROM code.artifacts WHERE id=$1", artifact_id)
        v = await load_version(conn, a["version_id"])
        proj = await conn.fetchrow("SELECT key FROM core.projects WHERE id=$1", v["project_id"])
        objects = rows(await conn.fetch(
            """SELECT o.logical_name, o.kind, o.label, s.name screen, o.tab_index, o.anchor_path,
                      coalesce(json_agg(json_build_object('strategy', l.strategy, 'value', l.value) ORDER BY l.priority)
                               FILTER (WHERE l.id IS NOT NULL), '[]') locators
               FROM map.objects o JOIN map.screens s ON s.id=o.screen_id LEFT JOIN map.locators l ON l.object_id=o.id
               WHERE o.project_id=$1 GROUP BY o.id, s.name""", v["project_id"]))
    base = (await project_dir(proj["key"])) / "codigo" / _slug(v["plan_name"]) / v["label"] / f"r{a['revision']}"
    files_bin: list[str] = []
    files: dict[str, str] = {
        "conftest.py": CONFTEST,
        "requirements.txt": "pytest>=8\nplaywright>=1.40\nhttpx>=0.27\ntestpilot_kit\n",
        "objects.json": json.dumps({o["label"] or o["logical_name"]: o for o in objects}, ensure_ascii=False, indent=1, default=str),
        "plan.json": json.dumps({"plan": v["plan_name"], "version": v["label"], "framework": a["framework"],
                                 "vision_mode": a["vision_mode"]}, ensure_ascii=False, indent=1),
    }
    import shutil
    (base / "ancoras").mkdir(parents=True, exist_ok=True)
    for o in objects:   # recortes de imagem viajam junto com o código (clique por imagem no runner)
        if o.get("anchor_path") and Path(o["anchor_path"]).exists():
            shutil.copy2(o["anchor_path"], base / "ancoras" / Path(o["anchor_path"]).name)
            files_bin.append(f"ancoras/{Path(o['anchor_path']).name}")
    case_files: dict[str, str] = {}
    for s in v["suites"]:
        for c in s["cases"]:
            fn = f"tests/test_{_slug(c['code'])}.py"
            files[fn] = render_case(c, v["plan_name"], v["label"])
            case_files[fn] = c["code"]
            if c["exec_mode"] in ("agent", "hybrid") or not c["steps"]:
                files[f"agent/{c['code']}.md"] = (f"# {c['code']} · {c['title']}\n\nResultado esperado: {c.get('expected') or '-'}\n\n"
                                                  f"Instruções: {c.get('agent_instructions') or '-'}\n")
    checks = {"syntax_ok": 0, "syntax_errors": [], "steps_total": 0, "steps_script": 0, "steps_agent": 0}
    for fn, src in files.items():
        if fn.endswith(".py"):
            try:
                compile(src, fn, "exec")
                checks["syntax_ok"] += 1
            except SyntaxError as e:
                checks["syntax_errors"].append(f"{fn}: {e}")
    for s in v["suites"]:
        for c in s["cases"]:
            for st in c["steps"]:
                checks["steps_total"] += 1
                checks["steps_script" if st.get("parsed") else "steps_agent"] += 1
    checks["traceability"] = f"{len(case_files)}/{sum(len(s['cases']) for s in v['suites'])}"
    base.mkdir(parents=True, exist_ok=True)
    async with transaction() as conn:
        await conn.execute("DELETE FROM code.files WHERE artifact_id=$1", artifact_id)
        for fn, src in files.items():
            dest = base / fn
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(src, encoding="utf-8")
            await conn.execute("INSERT INTO code.files (artifact_id, path, sha256, case_code) VALUES ($1,$2,$3,$4)",
                               artifact_id, fn, hashlib.sha256(src.encode()).digest(), case_files.get(fn))
        for fn in files_bin:
            await conn.execute("INSERT INTO code.files (artifact_id, path, sha256) VALUES ($1,$2,$3) ON CONFLICT DO NOTHING",
                               artifact_id, fn, hashlib.sha256((base / fn).read_bytes()).digest())
        status = "failed" if checks["syntax_errors"] else "ready"
        checks["image_anchors"] = len(files_bin)
        await conn.execute("UPDATE code.artifacts SET status=$2, storage_path=$3, files_count=$4, checks=$5, ai_provider='heuristico' WHERE id=$1",
                           artifact_id, status, str(base), len(files) + len(files_bin), checks)
        await conn.execute("UPDATE code.artifacts SET status='superseded' WHERE version_id=$1 AND id<>$2 AND status='ready'",
                           a["version_id"], artifact_id)
    return {"artifact_id": artifact_id, "path": str(base), "files": len(files), "checks": checks, "status": status}


@capability("code.generate", module="scripts", permission="code.generate", mutates=True)
async def code_generate(ctx: Ctx, version_id: int, framework: str = "playwright", vision_mode: str = "fallback",
                        wait: bool = True) -> dict:
    """Gera o código Python (pytest + Page Objects/localizadores com fallback OCR) para a versão aprovada."""
    if vision_mode != "off":
        pass  # OCR é usado só se o módulo visual_ocr estiver liberado (verificado na execução)
    async with transaction() as conn:
        v = await conn.fetchrow("SELECT status FROM plan.versions WHERE id=$1", version_id)
        if not v:
            raise NotFound("version_not_found", "Versão não encontrada")
        if v["status"] != "approved":
            raise AppError("not_approved", "Só versões aprovadas geram código")
        rev = (await conn.fetchval("SELECT max(revision) FROM code.artifacts WHERE version_id=$1", version_id) or 0) + 1
        aid = await conn.fetchval("INSERT INTO code.artifacts (version_id, revision, framework, vision_mode, created_by) VALUES "
                                  "($1,$2,$3,$4,$5) RETURNING id", version_id, rev, framework, vision_mode, ctx.principal.user_id)
        if not wait:
            await queue.enqueue(conn, kind="generate_code", payload={"artifact_id": aid})
            return {"artifact_id": aid, "status": "generating"}
    return await build_artifact(aid)


@capability("code.get", module="scripts", permission="plans.read")
async def code_get(ctx: Ctx, artifact_id: int | None = None, version_id: int | None = None) -> dict:
    """Artefato de código (arquivos, verificações, caminho no diretório raiz)."""
    async with connection() as conn:
        a = row(await conn.fetchrow("SELECT * FROM code.artifacts WHERE ($1::bigint IS NOT NULL AND id=$1) OR "
                                    "($1::bigint IS NULL AND version_id=$2 AND status='ready') ORDER BY revision DESC LIMIT 1",
                                    artifact_id, version_id))
        if not a:
            raise NotFound("artifact_not_found", "Código ainda não gerado")
        a["files"] = rows(await conn.fetch("SELECT path, case_code, encode(sha256,'hex') sha256 FROM code.files WHERE artifact_id=$1 ORDER BY path", a["id"]))
    return a


@capability("code.read_file", module="scripts", permission="plans.read")
async def code_read_file(ctx: Ctx, artifact_id: int, path: str) -> dict:
    """Conteúdo de um arquivo gerado."""
    async with connection() as conn:
        base = await conn.fetchval("SELECT storage_path FROM code.artifacts WHERE id=$1", artifact_id)
        ok = await conn.fetchval("SELECT 1 FROM code.files WHERE artifact_id=$1 AND path=$2", artifact_id, path)
    if not base or not ok:
        raise NotFound("file_not_found", "Arquivo não encontrado")
    return {"path": path, "content": (Path(base) / path).read_text(encoding="utf-8")}


async def artifact_zip(artifact_id: int) -> bytes:
    async with connection() as conn:
        base = await conn.fetchval("SELECT storage_path FROM code.artifacts WHERE id=$1", artifact_id)
        files = [r["path"] for r in await conn.fetch("SELECT path FROM code.files WHERE artifact_id=$1", artifact_id)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(Path(base) / f, f)
    return buf.getvalue()
