"""Massa de dados para validação humana (UAT).

Depois da bateria de regressão, se o caminho feliz passou e as telas não estão quebradas, o Provixa.IA gera uma
automação Python (pytest + testpilot_kit) que preenche o app real do ambiente de teste com registros novos e
realistas — derivados dos casos do caminho feliz que PASSARAM — e entrega à pessoa que valida um roteiro: o link do
app, os dados de cada registro, o identificador capturado (ex.: protocolo), o vídeo do preenchimento e o que conferir.

Regras de segurança: nunca em ambiente de produção; a senha vem do cofre na hora da execução (o script usa
{{usuario}}/{{senha}}, nunca o valor); textos livres levam a marca [MASSA PROVIXA]; e-mails usam example.com.
"""
from __future__ import annotations

import json
import random
import re
from datetime import datetime
from html import escape

from testpilot.ai import heuristic
from testpilot.core import queue
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, transaction
from testpilot.services import testdata

PLAN_NAME = "Massa para validação humana"
TAG = "massa-uat"
HAPPY_KINDS = {"positive", "smoke", "e2e", "regression", "business_rule"}
NOT_HAPPY = {"negative", "security", "boundary", "performance", "accessibility", "exploratory"}
NEG_TITLE = re.compile(r"negativ|inv[aá]lid|erro|sem preencher|obrigat[oó]rio vazio|recus|bloque|n[aã]o deve", re.I)
BREAKING = {"blank_screen", "no_css", "text_overlap", "grid_overlap", "offscreen_cut", "control_covered", "template_leak", "collapsed"}


def is_happy(kinds: list[str] | None, title: str) -> bool:
    k = set(kinds or [])
    if k & NOT_HAPPY:
        return False
    if k & HAPPY_KINDS:
        return not NEG_TITLE.search(title or "")
    return not NEG_TITLE.search(title or "")


async def gate(conn, execution_id: int) -> dict:
    """O app está "minimamente ok" para receber massa e ser validado por uma pessoa?"""
    from testpilot.services.baseline import _read
    from testpilot.services.triage import classify
    e = await conn.fetchrow("""SELECT e.id, e.code, e.project_id, e.plan_id, e.version_id, e.status, e.environment_id, env.kind env_kind,
                                      env.name env_name, env.base_url, pl.tags
                               FROM run.executions e LEFT JOIN core.environments env ON env.id=e.environment_id
                               LEFT JOIN plan.plans pl ON pl.id=e.plan_id WHERE e.id=$1""", execution_id)
    if not e:
        raise NotFound("execution_not_found", "Execução não encontrada")
    blockers, warnings = [], []
    if e["status"] in ("queued", "running"):
        blockers.append("a execução ainda não terminou")
    if TAG in (e["tags"] or []):
        blockers.append("esta execução já é de massa de validação")
    if not e["env_kind"] or str(e["env_kind"]).startswith("prod"):
        blockers.append("massa de teste só é gerada em ambiente não produtivo (dev, qa, hml, preview)")
    cases = await conn.fetch("""SELECT cr.id, cr.case_code, cr.status, cr.error->>'message' msg, cr.quality, c.id case_id, c.title, c.kinds
                                FROM run.case_runs cr LEFT JOIN plan.cases c ON c.id=cr.case_id WHERE cr.execution_id=$1""", execution_id)
    happy = [c for c in cases if c["case_id"] and is_happy(c["kinds"], c["title"])]
    passed = [c for c in happy if c["status"] == "passed"]
    if not happy:
        blockers.append("nenhum caso de caminho feliz nesta execução")
    elif not passed:
        blockers.append("nenhum caso do caminho feliz passou")
    for c in happy:
        if c["status"] in ("failed", "error") and classify(c["msg"] or "") == "product":
            blockers.append(f"caminho feliz quebrado no produto: {c['case_code']}")
        elif c["status"] in ("failed", "error"):
            warnings.append(f"{c['case_code']} falhou por {classify(c['msg'] or '')}: fica fora da massa")
        elif c["status"] == "blocked":
            blockers.append(f"caminho feliz bloqueado: {c['case_code']}")
    # telas quebradas nos casos que vão virar massa
    ids = [c["id"] for c in passed]
    broken = []
    if ids:
        for ev in await conn.fetch("SELECT case_run_id, path FROM run.evidences WHERE case_run_id = ANY($1) AND kind='ux'", ids):
            for screen, u in (_read(ev["path"]) or {}).items():
                for f in u.get("findings") or []:
                    if f["code"] in BREAKING and f["severity"] in ("critical", "high"):
                        broken.append(f"{f['title']} em {screen.split(' · ')[-1]}")
                    elif f["code"] in ("text_clipped", "broken_image", "overflow_container"):
                        warnings.append(f"{f['title']} em {screen.split(' · ')[-1]}")
    if broken:
        blockers.append("tela quebrada no caminho feliz: " + "; ".join(sorted(set(broken))[:5]))
    js = sum((c["quality"] or {}).get("console_errors") or 0 for c in passed)
    if js:
        warnings.append(f"{js} erro(s) de JavaScript nos casos do caminho feliz (não impede; confira na validação)")
    if not e["base_url"]:
        blockers.append("o ambiente não tem URL do app")
    return {"ok": not blockers, "blockers": blockers, "warnings": sorted(set(warnings))[:20], "execution": e["code"],
            "environment": e["env_name"], "base_url": e["base_url"], "templates": [c["case_code"] for c in passed],
            "_e": dict(e), "_passed": [dict(c) for c in passed]}


def derive_case(tmpl: dict, steps: list[dict], rec: dict, i: int) -> dict:
    """Cópia do caso aprovado com os valores trocados pelos do registro; verificações acompanham os novos valores."""
    new_steps, data, swap = [], {}, {}
    for st in steps:
        action = st["action"]
        p = heuristic.parse_step(action)
        if p and p["kind"] == "fill":
            label, old = p["args"][0], p["args"][1]
            v = testdata.value_for(label, old, rec, i)
            if v is not None:
                action = f'preencher "{label}" com "{v}"'
                data[label] = v
                if old and len(old) >= 3:
                    swap[old] = v
        elif p and p["kind"] == "expect_field" and p["args"][1] in swap:
            action = f'verificar campo "{p["args"][0]}" igual "{swap[p["args"][1]]}"'
        elif p and p["kind"] == "expect_text" and p["args"][0] in swap:
            action = f'verificar texto "{swap[p["args"][0]]}"'
        new_steps.append({"action": action, "expected": st.get("expected")})
    new_steps.append({"action": "capturar identificador", "expected": "Número de protocolo/registro exibido ao final"})
    return {"code": f"MASSA-{tmpl['case_code']}-{i + 1:02d}", "title": f"Registro {i + 1} · {tmpl['title']}"[:200],
            "priority": "medium", "kinds": ["uat"], "exec_mode": "script", "expected": tmpl.get("expected"),
            "test_data": {"registro": i + 1, "dados": data}, "steps": new_steps,
            "traceability": {"uat_of": tmpl["case_code"], "source": "massa de validação humana"}}


async def prepare(ctx: Ctx, execution_id: int, records: int = 3, seed: int | None = None, run: bool = True,
                  input_mode: str = "human") -> dict:
    from testpilot.services.plans import _insert_version
    records = max(1, min(int(records), 50))
    async with connection() as conn:
        g = await gate(conn, execution_id)
        if not g["ok"]:
            raise AppError("uat_blocked", "O app não está pronto para validação humana: " + "; ".join(g["blockers"]))
        e = g["_e"]
        ctx.require_project(e["project_id"])
        tmpl_steps = {}
        for c in g["_passed"]:
            tmpl_steps[c["case_code"]] = [dict(r) for r in await conn.fetch(
                "SELECT ord, action, expected FROM plan.steps WHERE case_id=$1 ORDER BY ord", c["case_id"])]
            c["expected"] = await conn.fetchval("SELECT expected FROM plan.cases WHERE id=$1", c["case_id"])
    seed = seed if seed is not None else random.SystemRandom().randint(1, 10 ** 9)
    recs = testdata.records(records * max(1, len(g["_passed"])), seed)
    cases, k = [], 0
    for c in g["_passed"]:
        if not tmpl_steps[c["case_code"]]:
            continue
        for i in range(records):
            cases.append(derive_case(c, tmpl_steps[c["case_code"]], recs[k], i))
            k += 1
    if not cases:
        raise AppError("uat_no_steps", "Os casos do caminho feliz não têm passos objetivos para virar automação")
    structured = {"suites": [{"code": "UAT", "name": f"Massa derivada da execução {g['execution']}", "cases": cases}]}
    async with transaction() as conn:
        plan = await conn.fetchrow("SELECT id FROM plan.plans WHERE project_id=$1 AND name=$2", e["project_id"], PLAN_NAME)
        if plan:
            pid = plan["id"]
            last = await conn.fetchrow("SELECT max(major) major, (array_agg(id ORDER BY major DESC, minor DESC))[1] last_id FROM plan.versions WHERE plan_id=$1", pid)
            major, parent = (last["major"] or 0) + 1, last["last_id"]
        else:
            folder = await conn.fetchval("SELECT folder_id FROM plan.plans WHERE id=$1", e["plan_id"])
            pid = await conn.fetchval("INSERT INTO plan.plans (project_id, folder_id, name, tags, owner_id) VALUES ($1,$2,$3,$4,$5) RETURNING id",
                                      e["project_id"], folder, PLAN_NAME, [TAG], ctx.principal.user_id)
            major, parent = 1, None
        vid = await _insert_version(conn, pid, structured, generated_by="ai", user_id=ctx.principal.user_id, major=major, minor=0,
                                    parent_id=parent, change_summary={"uat_from_execution": g["execution"], "seed": seed, "records": records})
        # derivado só de casos já aprovados que passaram: muda apenas os dados, não o comportamento testado
        await conn.execute("UPDATE plan.versions SET status='superseded' WHERE plan_id=$1 AND status='approved'", pid)
        await conn.execute("UPDATE plan.versions SET status='approved', approved_by=$2, approved_at=now() WHERE id=$1", vid, ctx.principal.user_id)
        await conn.execute("UPDATE plan.plans SET status='approved', current_version_id=$2, tags=array(SELECT DISTINCT unnest(tags || $3::text[])) WHERE id=$1",
                           pid, vid, [TAG])
        rev = (await conn.fetchval("SELECT max(revision) FROM code.artifacts WHERE version_id=$1", vid) or 0) + 1
        aid = await conn.fetchval("INSERT INTO code.artifacts (version_id, revision, framework, vision_mode, created_by) VALUES "
                                  "($1,$2,'playwright','fallback',$3) RETURNING id", vid, rev, ctx.principal.user_id)
        await queue.enqueue(conn, kind="uat_seed", payload={"artifact_id": aid, "plan_id": pid, "version_id": vid, "run": run,
                                                            "environment": g["environment"], "input_mode": input_mode,
                                                            "source_execution_id": execution_id, "user_id": ctx.principal.user_id})
    return {"plan_id": pid, "version_id": vid, "artifact_id": aid, "cases": len(cases), "seed": seed, "warnings": g["warnings"],
            "message": f"Gerando a automação de {len(cases)} registro(s) para validação humana em {g['environment']}."}


async def after_seed_job(p: dict) -> None:
    """Job: gera o código Python e (se pedido) executa a massa no ambiente, no modo usuário real."""
    from testpilot.security.auth import SYSTEM
    from testpilot.services.codegen import build_artifact
    from testpilot.services.executions import start_execution
    await build_artifact(p["artifact_id"])
    if p.get("run"):
        async with connection() as conn:
            src = await conn.fetchval("SELECT code FROM run.executions WHERE id=$1", p["source_execution_id"])
        await start_execution(Ctx(principal=SYSTEM), plan_id=p["plan_id"], version_id=p["version_id"], trigger="manual",
                              trigger_ref={"uat_from": src}, environment=p.get("environment"), build_label=f"massa de {src}",
                              input_mode=p.get("input_mode") or "human")


async def manifest(conn, execution_id: int) -> dict:
    """Roteiro para a pessoa que valida: link, dados de cada registro, identificador capturado, vídeo e o que conferir."""
    from testpilot.services.baseline import _read
    e = await conn.fetchrow("""SELECT e.id, e.code, e.status, e.project_id, e.trigger_ref, e.finished_at, env.name env, env.base_url, pl.tags,
                                      pr.name project FROM run.executions e JOIN core.projects pr ON pr.id=e.project_id
                               LEFT JOIN core.environments env ON env.id=e.environment_id LEFT JOIN plan.plans pl ON pl.id=e.plan_id
                               WHERE e.id=$1""", execution_id)
    if not e or TAG not in (e["tags"] or []):
        raise NotFound("uat_not_found", "Esta execução não é de massa para validação humana")
    rows_ = await conn.fetch("""SELECT cr.id, cr.case_code, cr.status, cr.error->>'message' msg, c.title, c.test_data, c.expected,
                                       c.traceability->>'uat_of' origem FROM run.case_runs cr JOIN plan.cases c ON c.id=cr.case_id
                                WHERE cr.execution_id=$1 ORDER BY cr.case_code""", execution_id)
    out = []
    for r in rows_:
        evs = await conn.fetch("SELECT id, kind, path FROM run.evidences WHERE case_run_id=$1", r["id"])
        captured, last_url = {}, None
        for ev in evs:
            if ev["path"].endswith("massa.json"):
                d = _read(ev["path"]) or {}
                captured.update(d.get("captured") or {})
                last_url = d.get("url") or last_url
        video = next((ev["id"] for ev in evs if ev["kind"] == "video"), None)
        verdict = await conn.fetchrow("""SELECT author, decision, rationale FROM run.verdicts WHERE case_run_id=$1 AND author='user'
                                         ORDER BY created_at DESC LIMIT 1""", r["id"])
        out.append({"case_run_id": r["id"], "code": r["case_code"], "title": r["title"], "status": r["status"], "origin": r["origem"],
                    "data": (r["test_data"] or {}).get("dados") or {}, "captured": captured, "url": last_url, "video_evidence_id": video,
                    "check": r["expected"], "error": r["msg"] if r["status"] != "passed" else None,
                    "human": dict(verdict) if verdict else None})
    created = [x for x in out if x["status"] == "passed"]
    return {"execution": e["code"], "project": e["project"], "environment": e["env"], "app_url": e["base_url"],
            "source": (e["trigger_ref"] or {}).get("uat_from"), "finished_at": e["finished_at"], "records": out,
            "created": len(created), "failed": len(out) - len(created),
            "validated": sum(1 for x in out if x["human"]), "approved": sum(1 for x in out if x["human"] and x["human"]["decision"] == "acceptable")}


def render_manifest(m: dict) -> str:
    cards = []
    for r in m["records"]:
        data = "".join(f"<tr><td>{escape(k)}</td><td class=m>{escape(str(v))}</td></tr>" for k, v in r["data"].items())
        cap = "".join(f"<span class=tag>{escape(k)}: <b>{escape(str(v))}</b></span>" for k, v in r["captured"].items())
        st = "criado" if r["status"] == "passed" else f"não criado ({escape((r['error'] or r['status'])[:160])})"
        cards.append(f"""<section class="card {'ok' if r['status'] == 'passed' else 'bad'}"><h3>{escape(r['title'])}</h3>
<div class=sub>{escape(r['code'])} · derivado de {escape(r['origin'] or '—')} · {st}</div>
{f"<p>{cap}</p>" if cap else "<p class=sub>Nenhum identificador capturado na tela final: localize pelo nome/placa abaixo.</p>"}
<table>{data}</table>
{f"<p><b>Conferir:</b> {escape(r['check'])}</p>" if r.get('check') else ""}
<p class=sub>☐ Registro encontrado no app &nbsp; ☐ Dados conferem &nbsp; ☐ Status/fluxo correto &nbsp; ☐ Telas sem defeito visual</p></section>""")
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Roteiro de validação · {escape(m['execution'])}</title>
<style>body{{font:14px/1.5 Segoe UI,system-ui,sans-serif;color:#0b1324;margin:32px auto;max-width:960px;padding:0 20px}}
h1{{font-size:22px;margin:0}}h3{{margin:0 0 2px;font-size:15px}}.sub{{color:#4b5768}}.m{{font-family:Consolas,monospace}}
.card{{border:1px solid #e3e8f0;border-left:4px solid #0a7a4f;border-radius:10px;padding:14px 16px;margin:12px 0}}.card.bad{{border-left-color:#b42318}}
table{{border-collapse:collapse;margin:8px 0}}td{{padding:3px 12px 3px 0;border-bottom:1px solid #f0f2f6}}
.tag{{display:inline-block;background:#eef3ff;border-radius:6px;padding:2px 8px;margin-right:6px}}a.btn{{display:inline-block;background:#2f5bd3;color:#fff;
padding:8px 14px;border-radius:8px;text-decoration:none}}@media print{{.card{{break-inside:avoid}}}}</style></head><body>
<div class=sub>Provixa.IA · massa para validação humana</div><h1>{escape(m['project'])} · {escape(m['environment'] or '')}</h1>
<p class=sub>{m['created']} registro(s) criados, {m['failed']} não criados · derivados da execução {escape(m['source'] or '—')} ·
massa {escape(m['execution'])} · {datetime.now():%d/%m/%Y %H:%M}</p>
<p><a class=btn href="{escape(m['app_url'] or '#')}" target="_blank" rel="noopener">Abrir o app</a></p>
<p>Entre com o seu próprio usuário de teste e localize cada registro abaixo. Os textos livres trazem a marca
<b>{escape(testdata.MARK)}</b>. O vídeo de cada preenchimento está na tela de evidências do Provixa.IA.</p>
{''.join(cards)}</body></html>"""


@capability("uat.check", permission="executions.read")
async def uat_check(ctx: Ctx, execution_id: int) -> dict:
    """Verifica se a execução libera a massa para validação humana: caminho feliz passou, sem tela quebrada, ambiente não produtivo."""
    async with connection() as conn:
        g = await gate(conn, execution_id)
    ctx.require_project(g["_e"]["project_id"])
    return {k: v for k, v in g.items() if not k.startswith("_")}


@capability("uat.prepare", permission="executions.run", mutates=True)
async def uat_prepare(ctx: Ctx, execution_id: int, records: int = 3, run: bool = True, input_mode: str = "human",
                      seed: int | None = None) -> dict:
    """Gera a automação Python que cria registros reais e realistas no app do ambiente de teste (a partir do caminho feliz
    aprovado) e, se run=true, executa no modo usuário real. Bloqueado se o app estiver quebrado ou o ambiente for produção."""
    if input_mode not in ("human", "fast"):
        raise AppError("invalid_mode", "Modo de entrada: human ou fast")
    return await prepare(ctx, execution_id, records=records, seed=seed, run=run, input_mode=input_mode)


@capability("uat.manifest", permission="executions.read")
async def uat_manifest(ctx: Ctx, execution_id: int) -> dict:
    """Roteiro da validação humana: link do app, dados e identificador de cada registro criado, vídeo e o que conferir."""
    async with connection() as conn:
        pid = await conn.fetchval("SELECT project_id FROM run.executions WHERE id=$1", execution_id)
        if not pid:
            raise NotFound("execution_not_found", "Execução não encontrada")
        ctx.require_project(pid)
        return await manifest(conn, execution_id)


@capability("uat.configure", permission="projects.write", mutates=True)
async def uat_configure(ctx: Ctx, project_id: int, auto: bool, records: int = 3, input_mode: str = "human") -> dict:
    """Liga/desliga a geração automática da massa para validação humana ao fim de cada rodada aprovada pelo portão."""
    ctx.require_project(project_id)
    cfg = {"auto": bool(auto), "records": max(1, min(int(records), 50)), "input_mode": input_mode if input_mode in ("human", "fast") else "human"}
    async with connection() as conn:
        await conn.execute("UPDATE core.projects SET profile = coalesce(profile, '{}'::jsonb) || jsonb_build_object('uat', $2::jsonb) WHERE id=$1",
                           project_id, cfg)
    return cfg


@capability("uat.list", permission="executions.read")
async def uat_list(ctx: Ctx, project_id: int) -> list[dict]:
    """Massas geradas no projeto, com quantos registros foram criados e validados pela pessoa."""
    ctx.require_project(project_id)
    async with connection() as conn:
        rs = await conn.fetch("""SELECT e.id, e.code, e.status, e.trigger_ref->>'uat_from' source, e.queued_at, e.summary
                                 FROM run.executions e JOIN plan.plans pl ON pl.id=e.plan_id
                                 WHERE e.project_id=$1 AND $2 = ANY(pl.tags) ORDER BY e.queued_at DESC LIMIT 50""", project_id, TAG)
    return [dict(r) for r in rs]
