"""Linha de base do app e "o que mudou" entre versões, em todas as camadas — como um QA sênior compara builds.

Retrato (snapshot) de uma versão:
  frontend  telas vistas na execução: campos (obrigatório, tipo, limites, opções), botões e títulos
  api       endpoints observados (método + rota normalizada): status, tempo e formato da resposta
  code      rotas, endpoints, componentes e validações do Git (quando conectado) e o commit
  database  tabelas/colunas/nulabilidade/tipos (acesso só leitura, quando configurado no ambiente)
  rules     requisitos, regras de negócio e critérios de aceite (PDD/SDD/histórias) e contratos de campo
  behavior  resultado de cada caso de teste + passo que falhou
  quality   console, segurança, acessibilidade e desempenho por caso

Comparação: mudanças por camada e REGRESSÕES (o que funcionava e quebrou, o campo obrigatório que sumiu,
o endpoint que passou a dar 500, a coluna que virou opcional, a regra que mudou...).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from testpilot.ai.providers import complete
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.services.audit import record

SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def _read(path: str | None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")) if path else None
    except Exception:  # noqa: BLE001
        return None


def _h(t: str) -> str:
    return hashlib.sha1((t or "").strip().lower().encode()).hexdigest()[:12]


def _norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return " ".join("".join(c if c.isalnum() else " " for c in s).split())


# ---------------- retrato ----------------
async def build_snapshot(conn, project_id: int, execution_id: int | None) -> dict:
    snap: dict[str, Any] = {"frontend": {}, "api": {}, "code": {}, "database": None, "rules": {}, "contracts": {},
                            "behavior": {}, "quality": {}, "meta": {}}
    if execution_id:
        e = await conn.fetchrow("SELECT id, code, build_label, input_mode, finished_at FROM run.executions WHERE id=$1", execution_id)
        snap["meta"] = {"execution": e["code"], "build": e["build_label"], "input_mode": e["input_mode"],
                        "finished_at": e["finished_at"].isoformat() if e["finished_at"] else None}
        crs = await conn.fetch(
            """SELECT cr.id, cr.case_code, c.title, cr.status, cr.quality, cr.error->>'message' msg,
                      (SELECT sr.name FROM run.step_runs sr WHERE sr.case_run_id=cr.id AND sr.status='failed' ORDER BY sr.ord LIMIT 1) failed_step
               FROM run.case_runs cr LEFT JOIN plan.cases c ON c.id=cr.case_id WHERE cr.execution_id=$1""", execution_id)
        for c in crs:
            snap["behavior"][c["case_code"]] = {"title": c["title"], "status": c["status"], "failed_step": c["failed_step"],
                                                "message": (c["msg"] or "")[:300] or None}
            snap["quality"][c["case_code"]] = c["quality"] or {}
        evs = await conn.fetch("""SELECT ev.kind, ev.path FROM run.evidences ev JOIN run.case_runs cr ON cr.id=ev.case_run_id
                                  WHERE cr.execution_id=$1 AND (ev.kind IN ('api','security','a11y','ux') OR ev.path LIKE '%telas.json')""",
                               execution_id)
        sec: dict[str, dict] = {}
        a11y: dict[str, dict] = {}
        layout: dict[str, dict] = {}
        for ev in evs:
            data = _read(ev["path"])
            if data is None:
                continue
            if ev["path"].endswith("telas.json"):
                for key, scr in data.items():
                    cur = snap["frontend"].setdefault(key, {"url": scr.get("url"), "heading": scr.get("heading"), "fields": {},
                                                           "buttons": [], "headings": []})
                    cur["fields"].update(scr.get("fields") or {})
                    cur["buttons"] = sorted(set(cur["buttons"]) | set(scr.get("buttons") or []))
                    cur["headings"] = sorted(set(cur["headings"]) | set(scr.get("headings") or []))
            elif ev["kind"] == "api":
                for a in data:
                    k = f"{a['method']} {a['route']}"
                    cur = snap["api"].get(k)
                    if not cur:
                        snap["api"][k] = {kk: a.get(kk) for kk in ("method", "route", "host", "status", "ms_avg", "ms_max", "shape", "content_type")}
                    else:
                        for st, n in (a.get("status") or {}).items():
                            cur["status"][st] = cur["status"].get(st, 0) + n
                        cur["ms_max"] = max(cur.get("ms_max") or 0, a.get("ms_max") or 0) or None
                        cur["shape"] = cur.get("shape") or a.get("shape")
            elif ev["kind"] == "security":
                for f in data:
                    sec[f"{f['code']}|{f.get('where', '')}"] = f
            elif ev["kind"] == "a11y":
                for page, vs in (data.get("pages") or {}).items():
                    for v in vs:
                        a11y[f"{v['id']}|{page}"] = {"id": v["id"], "impact": v.get("impact"), "help": v.get("help"), "page": page,
                                                      "nodes": v.get("nodes")}
            elif ev["kind"] == "ux":
                from testpilot.services.insights import LAYOUT_CODES
                for screen, u in (data or {}).items():
                    for x in u.get("findings") or []:
                        if x["code"] in LAYOUT_CODES:
                            layout[f"{x['code']}|{screen}"] = {"code": x["code"], "title": x["title"], "severity": x["severity"],
                                                               "screen": screen, "examples": (x.get("examples") or [])[:3]}
        snap["layout"] = layout
        snap["security"] = sec
        snap["a11y"] = a11y
    repo = await conn.fetchrow("SELECT id, last_commit, stack FROM kb.git_repos WHERE project_id=$1 ORDER BY id LIMIT 1", project_id)
    if repo:
        ents = await conn.fetch("SELECT kind, name, file_path FROM kb.code_entities WHERE repo_id=$1 AND kind IN ('route','endpoint','validation','component')",
                                repo["id"])
        code: dict[str, dict] = {"route": {}, "endpoint": {}, "validation": {}, "component": {}}
        for x in ents:
            code[x["kind"]][x["name"]] = x["file_path"]
        snap["code"] = {"commit": repo["last_commit"], **code}
    for r in await conn.fetch("SELECT code, kind, text FROM kb.requirements WHERE project_id=$1", project_id):
        snap["rules"][r["code"]] = {"kind": r["kind"], "text": r["text"][:500], "h": _h(r["text"])}
    for c in await conn.fetch("SELECT screen, field, required, ftype, rule FROM kb.field_contracts WHERE project_id=$1", project_id):
        snap["contracts"][f"{c['screen']}|{c['field']}"] = dict(c)
    snap["database"] = await _db_schema(conn, project_id)
    return snap


async def _db_schema(conn, project_id: int) -> dict | None:
    """Esquema do banco do app (só leitura). Hoje: PostgreSQL. Outros bancos: informe o DDL como fonte."""
    env = await conn.fetchrow("SELECT db_secret_id FROM core.environments WHERE project_id=$1 AND db_secret_id IS NOT NULL ORDER BY id LIMIT 1",
                              project_id)
    if not env:
        return None
    from testpilot.services.admin import secret_value
    dsn = await secret_value(conn, env["db_secret_id"])
    if not dsn or not dsn.startswith(("postgres://", "postgresql://")):
        return {"error": "Só PostgreSQL é lido direto nesta versão; para outro banco, envie o DDL como fonte (SDD)."}
    import asyncpg
    try:
        c = await asyncpg.connect(dsn, timeout=10, server_settings={"default_transaction_read_only": "on",
                                                                     "statement_timeout": "15000", "application_name": "provixa-ia-baseline"})
    except Exception as e:  # noqa: BLE001
        return {"error": f"Sem acesso ao banco: {str(e)[:200]}"}
    try:
        cols = await c.fetch("""SELECT table_schema||'.'||table_name t, column_name, data_type, is_nullable, column_default, character_maximum_length
                                FROM information_schema.columns WHERE table_schema NOT IN ('pg_catalog','information_schema')
                                ORDER BY 1, ordinal_position LIMIT 20000""")
        cons = await c.fetch("""SELECT tc.table_schema||'.'||tc.table_name t, tc.constraint_type ct, tc.constraint_name n
                                FROM information_schema.table_constraints tc WHERE tc.table_schema NOT IN ('pg_catalog','information_schema')
                                  AND tc.constraint_type IN ('PRIMARY KEY','FOREIGN KEY','UNIQUE','CHECK') LIMIT 20000""")
    finally:
        await c.close()
    tables: dict[str, dict] = {}
    for r in cols:
        t = tables.setdefault(r["t"], {"columns": {}, "constraints": []})
        t["columns"][r["column_name"]] = {"type": r["data_type"], "nullable": r["is_nullable"] == "YES",
                                          "default": (r["column_default"] or None) and str(r["column_default"])[:80],
                                          "max": r["character_maximum_length"]}
    for r in cons:
        if r["t"] in tables and not r["n"].endswith("_not_null"):
            tables[r["t"]]["constraints"].append(f"{r['ct']} {r['n']}")
    return {"tables": tables}


def _stats(s: dict) -> dict:
    beh = s.get("behavior") or {}
    return {"screens": len(s.get("frontend") or {}), "fields": sum(len(x["fields"]) for x in (s.get("frontend") or {}).values()),
            "endpoints": len(s.get("api") or {}), "rules": len(s.get("rules") or {}), "contracts": len(s.get("contracts") or {}),
            "tables": len(((s.get("database") or {}).get("tables")) or {}), "cases": len(beh),
            "passed": sum(1 for b in beh.values() if b["status"] == "passed"),
            "security": len(s.get("security") or {}), "a11y": len(s.get("a11y") or {})}


async def capture(project_id: int, execution_id: int | None, label: str | None = None, user_id: int | None = None,
                  reference: bool | None = None) -> dict:
    async with transaction() as conn:
        snap = await build_snapshot(conn, project_id, execution_id)
        has_ref = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM qa.baselines WHERE project_id=$1 AND is_reference)", project_id)
        ref = (not has_ref) if reference is None else reference
        if ref:
            await conn.execute("UPDATE qa.baselines SET is_reference=false WHERE project_id=$1", project_id)
        lbl = label or snap["meta"].get("build") or snap["meta"].get("execution") or "retrato manual"
        bid = await conn.fetchval("""INSERT INTO qa.baselines (project_id, label, build_label, execution_id, is_reference, snapshot, stats, created_by)
                                     VALUES ($1,$2,$3,$4,$5,$6,$7,$8) RETURNING id""",
                                  project_id, lbl[:120], snap["meta"].get("build"), execution_id, ref, snap, _stats(snap), user_id)
    return {"id": bid, "is_reference": ref, "stats": _stats(snap)}


# ---------------- comparação ----------------
def _pack(obj) -> str:
    from testpilot.ai.compact import pack
    return pack(obj)[0]


def _f(layer: str, sev: str, kind: str, title: str, detail: str = "", regression: bool = False, where: str = "", **extra) -> dict:
    return {"layer": layer, "severity": sev, "kind": kind, "title": title, "detail": detail, "regression": regression, "where": where, **extra}


def _ok_status(st: dict) -> bool:
    return any(k.startswith(("2", "3")) for k in (st or {}))


def _err5(st: dict) -> int:
    return sum(n for k, n in (st or {}).items() if k.startswith("5") or k == "falha")


def _shape_diff(a, b, path="") -> list[str]:
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a:
            if k not in b:
                out.append(f"campo removido: {path}{k}")
            else:
                out += _shape_diff(a[k], b[k], f"{path}{k}.")
        for k in b:
            if k not in a:
                out.append(f"campo novo: {path}{k}")
    elif isinstance(a, list) and isinstance(b, list):
        if a and b:
            out += _shape_diff(a[0], b[0], f"{path}[].")
    elif a != b and "?" not in (a, b) and "null" not in (a, b):
        out.append(f"tipo mudou: {path.rstrip('.')} {a} → {b}")
    return out


def compare(old: dict, new: dict) -> list[dict]:
    out: list[dict] = []
    # --- comportamento: o que funcionava e quebrou ---
    ob, nb = old.get("behavior") or {}, new.get("behavior") or {}
    for code, n in nb.items():
        o = ob.get(code)
        if o and o["status"] == "passed" and n["status"] in ("failed", "error"):
            out.append(_f("behavior", "critical", "regression", f"{code} funcionava e agora falha",
                          f"{n.get('title') or ''} · passo: {n.get('failed_step') or '—'} · {n.get('message') or ''}", True, code, case_code=code))
        elif o and o["status"] in ("failed", "error") and n["status"] == "passed":
            out.append(_f("behavior", "info", "fixed", f"{code} foi corrigido", n.get("title") or "", where=code, case_code=code))
        elif o and o["status"] == "passed" and n["status"] == "blocked":
            out.append(_f("behavior", "high", "blocked", f"{code} ficou bloqueado", n.get("message") or "", True, code, case_code=code))
        elif not o:
            out.append(_f("behavior", "info", "new_case", f"Caso novo: {code}", n.get("title") or "", where=code))
    for code in ob:
        if code not in nb:
            out.append(_f("behavior", "low", "case_not_run", f"{code} não foi executado nesta versão", ob[code].get("title") or "", where=code))
    # --- frontend: telas, campos, obrigatoriedade, botões ---
    of, nf = old.get("frontend") or {}, new.get("frontend") or {}
    nmap = {_norm(k): k for k in nf}
    for key, scr in of.items():
        nk = nmap.get(_norm(key))
        if not nk:
            # a tela só some de fato se o comportamento chegou até ela antes; tela não visitada não é regressão
            out.append(_f("frontend", "low", "screen_not_seen", f"Tela não visitada nesta versão: {scr.get('heading') or key}", "", where=key))
            continue
        ns = nf[nk]
        nfields = {_norm(k): (k, v) for k, v in ns["fields"].items()}
        for fl, fv in scr["fields"].items():
            hit = nfields.get(_norm(fl))
            if not hit:
                out.append(_f("frontend", "high" if fv.get("required") else "medium", "field_removed",
                              f"Campo sumiu: “{fl}”" + (" (era obrigatório)" if fv.get("required") else ""),
                              f"Tela {scr.get('heading') or key}", bool(fv.get("required")), key, field=fl))
                continue
            nv = hit[1]
            if fv.get("required") and not nv.get("required"):
                out.append(_f("frontend", "high", "required_dropped", f"“{fl}” deixou de ser obrigatório", f"Tela {scr.get('heading') or key}",
                              True, key, field=fl))
            elif not fv.get("required") and nv.get("required"):
                out.append(_f("frontend", "medium", "required_added", f"“{fl}” passou a ser obrigatório", f"Tela {scr.get('heading') or key}",
                              where=key, field=fl))
            for attr, label in (("type", "tipo"), ("maxlength", "tamanho máximo"), ("pattern", "formato"), ("disabled", "desabilitado"),
                                ("readonly", "somente leitura")):
                if (fv.get(attr) or None) != (nv.get(attr) or None):
                    out.append(_f("frontend", "medium" if attr in ("maxlength", "pattern", "type") else "low", "field_changed",
                                  f"“{fl}”: {label} mudou", f"{fv.get(attr)!s} → {nv.get(attr)!s}", attr in ("maxlength", "pattern") and
                                  bool(fv.get(attr)) and not nv.get(attr), key, field=fl))
            if fv.get("options") and nv.get("options"):
                gone = [o for o in fv["options"] if o not in nv["options"]]
                if gone:
                    out.append(_f("frontend", "medium", "options_removed", f"“{fl}”: opções removidas", ", ".join(gone[:10]), True, key, field=fl))
        old_norm = {_norm(k) for k in scr["fields"]}
        for nfl, nv in ns["fields"].items():
            if _norm(nfl) not in old_norm:
                out.append(_f("frontend", "info", "field_added", f"Campo novo: “{nfl}”" + (" (obrigatório)" if nv.get("required") else ""),
                              f"Tela {ns.get('heading') or nk}", where=nk, field=nfl))
        gone_btn = [b for b in scr.get("buttons", []) if b not in ns.get("buttons", [])]
        if gone_btn:
            out.append(_f("frontend", "medium", "buttons_removed", "Ações sumiram da tela", ", ".join(gone_btn[:10]), True, key))
    for key, scr in nf.items():
        if _norm(key) not in {_norm(k) for k in of}:
            out.append(_f("frontend", "info", "screen_added", f"Tela nova: {scr.get('heading') or key}", "", where=key))
    # --- contratos do PDD/SDD x tela atual ---
    for ck, c in (new.get("contracts") or {}).items():
        if not c.get("required"):
            continue
        field = _norm(c["field"])
        found = [(k, v) for scr in nf.values() for k, v in scr["fields"].items() if _norm(k) == field or field in _norm(k)]
        screens_ok = not c.get("screen") or any(_norm(c["screen"]) in _norm(k) for k in nf)
        if not nf or not screens_ok:
            continue
        if not found:
            out.append(_f("rules", "high", "contract_field_missing", f"PDD exige “{c['field']}” e o campo não aparece no app",
                          f"Tela {c.get('screen') or '—'} · {c.get('rule') or ''}", True, c.get("screen") or "", field=c["field"]))
        elif not any(v.get("required") for _, v in found):
            out.append(_f("rules", "medium", "contract_not_required", f"PDD exige “{c['field']}” obrigatório; no app ele é opcional",
                          "Confirme se o app valida no envio (o atributo required/asterisco não está na tela)", True, c.get("screen") or "",
                          field=c["field"]))
    # --- API observada ---
    oa, na = old.get("api") or {}, new.get("api") or {}
    for k, o in oa.items():
        n = na.get(k)
        if not n:
            out.append(_f("api", "medium", "endpoint_not_called", f"Endpoint não chamado nesta versão: {k}",
                          "Pode ter sido removido/renomeado ou o fluxo não chegou até ele", where=k))
            continue
        if _ok_status(o["status"]) and _err5(n["status"]) and not _err5(o["status"]):
            out.append(_f("api", "critical", "api_5xx", f"{k} passou a responder erro de servidor",
                          f"antes {o['status']} · agora {n['status']}", True, k))
        sd = _shape_diff(o.get("shape"), n.get("shape")) if o.get("shape") and n.get("shape") else []
        removed = [x for x in sd if x.startswith(("campo removido", "tipo mudou"))]
        if removed:
            out.append(_f("api", "high", "contract_break", f"Contrato de {k} mudou", "; ".join(removed[:8]), True, k))
        elif sd:
            out.append(_f("api", "info", "contract_extended", f"{k} ganhou campos", "; ".join(sd[:8]), where=k))
        oms, nms = o.get("ms_avg") or o.get("ms_max"), n.get("ms_avg") or n.get("ms_max")
        if oms and nms and nms > max(oms * 1.5, oms + 300):
            out.append(_f("api", "medium", "api_slower", f"{k} ficou mais lento", f"{oms} ms → {nms} ms", True, k))
    for k in na:
        if k not in oa:
            out.append(_f("api", "info", "endpoint_new", f"Endpoint novo: {k}", "", where=k))
    # --- código ---
    oc, nc = old.get("code") or {}, new.get("code") or {}
    if oc and nc:
        for kind, label in (("route", "Rota"), ("endpoint", "Endpoint"), ("validation", "Validação")):
            for name in set(oc.get(kind, {})) - set(nc.get(kind, {})):
                out.append(_f("code", "high" if kind == "validation" else "medium", f"{kind}_removed", f"{label} removida do código: {name}",
                              oc[kind][name], kind == "validation", name))
            for name in set(nc.get(kind, {})) - set(oc.get(kind, {})):
                out.append(_f("code", "info", f"{kind}_added", f"{label} nova no código: {name}", nc[kind][name], where=name))
    # --- banco ---
    od, nd = ((old.get("database") or {}).get("tables") or {}), ((new.get("database") or {}).get("tables") or {})
    if od and nd:
        for t, tv in od.items():
            if t not in nd:
                out.append(_f("database", "critical", "table_dropped", f"Tabela removida: {t}", "", True, t))
                continue
            for col, cv in tv["columns"].items():
                nv = nd[t]["columns"].get(col)
                if not nv:
                    out.append(_f("database", "high", "column_dropped", f"Coluna removida: {t}.{col}", cv["type"], True, f"{t}.{col}"))
                    continue
                if cv["type"] != nv["type"] or (cv.get("max") or 0) > (nv.get("max") or 10**9):
                    out.append(_f("database", "high", "column_type", f"Tipo mudou: {t}.{col}", f"{cv['type']}({cv.get('max')}) → {nv['type']}({nv.get('max')})",
                                  True, f"{t}.{col}"))
                if not cv["nullable"] and nv["nullable"]:
                    out.append(_f("database", "high", "column_nullable", f"{t}.{col} passou a aceitar vazio (NULL)",
                                  "Regra de obrigatoriedade pode ter sido perdida no banco", True, f"{t}.{col}"))
            gone = set(tv["constraints"]) - set(nd[t]["constraints"])
            if gone:
                out.append(_f("database", "high", "constraint_dropped", f"Restrições removidas em {t}", ", ".join(sorted(gone)[:6]), True, t))
        for t in set(nd) - set(od):
            out.append(_f("database", "info", "table_added", f"Tabela nova: {t}", "", where=t))
    # --- regras / documentos ---
    orl, nrl = old.get("rules") or {}, new.get("rules") or {}
    for code, r in orl.items():
        n = nrl.get(code)
        if not n:
            out.append(_f("rules", "medium", "rule_removed", f"Regra/requisito removido: {code}", r["text"][:200], where=code))
        elif n["h"] != r["h"]:
            out.append(_f("rules", "medium", "rule_changed", f"Regra/requisito alterado: {code}", f"{r['text'][:160]} → {n['text'][:160]}", where=code))
    for code in set(nrl) - set(orl):
        out.append(_f("rules", "info", "rule_added", f"Regra/requisito novo: {code}", nrl[code]["text"][:200], where=code))
    # --- segurança e acessibilidade ---
    for k, f in (new.get("security") or {}).items():
        if k not in (old.get("security") or {}):
            out.append(_f("security", f.get("severity", "medium"), "security_new", f"Segurança: {f['title']}", f.get("detail", ""),
                          bool(old.get("security") is not None and f.get("severity") in ("high", "critical")), f.get("where", "")))
    for k, f in (old.get("security") or {}).items():
        if k not in (new.get("security") or {}) and new.get("security") is not None:
            out.append(_f("security", "info", "security_fixed", f"Segurança corrigida: {f['title']}", f.get("where", "")))
    for k, v in (new.get("a11y") or {}).items():
        if k not in (old.get("a11y") or {}) and v.get("impact") in ("critical", "serious"):
            out.append(_f("a11y", "medium", "a11y_new", f"Acessibilidade: {v.get('help') or v['id']}", f"{v.get('page')} · {v.get('nodes')} elemento(s)",
                          True, v.get("page") or ""))
    if old.get("layout") is not None:
        for k, v in (new.get("layout") or {}).items():
            if k not in old["layout"] and v["severity"] in ("critical", "high", "medium"):
                out.append(_f("frontend", "high" if v["severity"] in ("critical", "high") else "medium", "layout_broken",
                              f"Tela quebrou: {v['title']} — {v['screen'].split(' · ')[-1]}", ", ".join(v.get("examples") or []),
                              True, v["screen"]))
        for k, v in old["layout"].items():
            if k not in (new.get("layout") or {}):
                out.append(_f("frontend", "info", "layout_fixed", f"Layout corrigido: {v['title']} — {v['screen'].split(' · ')[-1]}", ""))
    # --- desempenho do caso ---
    for code, q in (new.get("quality") or {}).items():
        oq = (old.get("quality") or {}).get(code) or {}
        o_lcp, n_lcp = ((oq.get("perf") or {}).get("lcp_max_ms")), ((q.get("perf") or {}).get("lcp_max_ms"))
        if o_lcp and n_lcp and n_lcp > max(o_lcp * 1.4, o_lcp + 500):
            out.append(_f("performance", "medium", "lcp_slower", f"{code}: página ficou mais lenta (LCP)", f"{o_lcp} ms → {n_lcp} ms", True, code))
        if (q.get("console_errors") or 0) > (oq.get("console_errors") or 0) and oq:
            out.append(_f("frontend", "medium", "console_errors_up", f"{code}: mais erros de JavaScript", f"{oq.get('console_errors', 0)} → {q['console_errors']}",
                          True, code))
    out.sort(key=lambda f: (not f["regression"], SEV_RANK.get(f["severity"], 9), f["layer"]))
    return out


def summarize(findings: list[dict]) -> dict:
    by_layer: dict[str, int] = {}
    for f in findings:
        if f["severity"] != "info":
            by_layer[f["layer"]] = by_layer.get(f["layer"], 0) + 1
    reg = [f for f in findings if f["regression"]]
    return {"total": len(findings), "regressions": len(reg), "critical": sum(1 for f in reg if f["severity"] == "critical"),
            "high": sum(1 for f in reg if f["severity"] == "high"), "by_layer": by_layer,
            "fixed": sum(1 for f in findings if f["kind"] in ("fixed", "security_fixed")),
            "added": sum(1 for f in findings if f["kind"].endswith(("_added", "_new")) and f["severity"] == "info"),
            "verdict": "reprovado" if any(f["severity"] == "critical" for f in reg) else
                       "atenção" if reg else "sem regressões"}


def narrative_fallback(summary: dict, findings: list[dict], old_label: str, new_label: str) -> str:
    lines = [f"Comparação {old_label} → {new_label}: {summary['verdict'].upper()}.",
             f"{summary['regressions']} regressão(ões) ({summary['critical']} crítica(s), {summary['high']} alta(s)); "
             f"{summary['fixed']} correção(ões); {summary['added']} novidade(s)."]
    for f in [f for f in findings if f["regression"]][:8]:
        lines.append(f"- [{f['layer']}] {f['title']}" + (f" — {f['detail'][:160]}" if f["detail"] else ""))
    return "\n".join(lines)


async def compare_baselines(project_id: int, from_id: int | None = None, to_id: int | None = None) -> dict:
    async with connection() as conn:
        if not to_id:
            to_id = await conn.fetchval("SELECT id FROM qa.baselines WHERE project_id=$1 ORDER BY created_at DESC LIMIT 1", project_id)
        if not from_id:
            from_id = await conn.fetchval("SELECT id FROM qa.baselines WHERE project_id=$1 AND is_reference AND id<>$2 ORDER BY created_at DESC LIMIT 1",
                                          project_id, to_id) or await conn.fetchval(
                "SELECT id FROM qa.baselines WHERE project_id=$1 AND id<$2 ORDER BY created_at DESC LIMIT 1", project_id, to_id)
        if not from_id or not to_id:
            raise AppError("need_two_baselines", "É preciso ter duas linhas de base (a de referência e a atual) para comparar")
        a = await conn.fetchrow("SELECT id, label, snapshot FROM qa.baselines WHERE id=$1 AND project_id=$2", from_id, project_id)
        b = await conn.fetchrow("SELECT id, label, snapshot FROM qa.baselines WHERE id=$1 AND project_id=$2", to_id, project_id)
    if not a or not b:
        raise NotFound("baseline_not_found", "Linha de base não encontrada")
    findings = compare(a["snapshot"], b["snapshot"])
    summary = summarize(findings)
    narrative, provider = narrative_fallback(summary, findings, a["label"], b["label"]), "heuristic"
    regs = [f for f in findings if f["severity"] != "info"][:40]
    if regs:
        res = await complete("report", "Você é um QA sênior. Escreva em português do Brasil, direto, para o time de desenvolvimento e o gestor. "
                             "Explique o que mudou entre as versões, as regressões (o que funcionava e quebrou) e o risco de negócio, "
                             "e termine com ações recomendadas numeradas. Não invente nada além dos achados. Máximo 250 palavras.",
                             _pack({"de": a["label"], "para": b["label"], "resumo": summary, "achados": regs}),
                             project_id=project_id,
                             ground_facts=json.dumps({"achados": findings, "a": a["label"], "b": b["label"]}, ensure_ascii=False))
        if res and res.text.strip():
            narrative, provider = res.text.strip(), res.provider
    async with transaction() as conn:
        rid = await conn.fetchval("""INSERT INTO qa.change_reports (project_id, from_id, to_id, diff, summary, narrative, ai_provider)
                                     VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING id""",
                                  project_id, from_id, to_id, findings, summary, narrative, provider)
    return {"id": rid, "from": {"id": a["id"], "label": a["label"]}, "to": {"id": b["id"], "label": b["label"]},
            "summary": summary, "findings": findings, "narrative": narrative, "ai_provider": provider}


async def after_execution(execution_id: int) -> None:
    """Depois de cada execução: tira o retrato e compara com a referência (a 1ª vira a referência)."""
    async with connection() as conn:
        e = await conn.fetchrow("SELECT project_id, status FROM run.executions WHERE id=$1", execution_id)
    if not e or e["status"] in ("queued", "running", "aborted"):
        return
    cap = await capture(e["project_id"], execution_id)
    if not cap["is_reference"]:
        await compare_baselines(e["project_id"], to_id=cap["id"])


# ---------------- capacidades ----------------
@capability("baseline.capture", permission="executions.run", mutates=True)
async def baseline_capture(ctx: Ctx, project_id: int, execution_id: int | None = None, label: str | None = None,
                           reference: bool | None = None) -> dict:
    """Tira o retrato do app (telas, API, código, banco, regras, resultados). Sem execution_id usa a última execução."""
    ctx.require_project(project_id)
    if execution_id is None:
        async with connection() as conn:
            execution_id = await conn.fetchval("SELECT id FROM run.executions WHERE project_id=$1 AND status NOT IN ('queued','running') "
                                               "ORDER BY finished_at DESC NULLS LAST LIMIT 1", project_id)
    r = await capture(project_id, execution_id, label, ctx.principal.user_id, reference)
    await record(ctx, action="baseline.captured", target_kind="baseline", target_id=r["id"], project_id=project_id)
    return r


@capability("baseline.list", permission="executions.read")
async def baseline_list(ctx: Ctx, project_id: int) -> list[dict]:
    ctx.require_project(project_id)
    async with connection() as conn:
        return rows(await conn.fetch("""SELECT b.id, b.label, b.build_label, b.is_reference, b.stats, b.created_at, e.code execution
                                        FROM qa.baselines b LEFT JOIN run.executions e ON e.id=b.execution_id
                                        WHERE b.project_id=$1 ORDER BY b.created_at DESC LIMIT 100""", project_id))


@capability("baseline.set_reference", permission="executions.run", mutates=True)
async def baseline_set_reference(ctx: Ctx, baseline_id: int) -> dict:
    """Marca a versão aprovada: as próximas execuções são comparadas com ela."""
    async with transaction() as conn:
        pid = await conn.fetchval("SELECT project_id FROM qa.baselines WHERE id=$1", baseline_id)
        if not pid:
            raise NotFound("baseline_not_found", "Linha de base não encontrada")
        ctx.require_project(pid)
        await conn.execute("UPDATE qa.baselines SET is_reference=(id=$2) WHERE project_id=$1", pid, baseline_id)
    await record(ctx, action="baseline.reference_set", target_kind="baseline", target_id=baseline_id, project_id=pid)
    return {"ok": True}


@capability("baseline.get", permission="executions.read")
async def baseline_get(ctx: Ctx, baseline_id: int) -> dict:
    async with connection() as conn:
        b = row(await conn.fetchrow("SELECT * FROM qa.baselines WHERE id=$1", baseline_id))
    if not b:
        raise NotFound("baseline_not_found", "Linha de base não encontrada")
    ctx.require_project(b["project_id"])
    return b


@capability("changes.compare", permission="executions.read", mutates=True)
async def changes_compare(ctx: Ctx, project_id: int, from_id: int | None = None, to_id: int | None = None) -> dict:
    """O que mudou entre duas versões (padrão: referência → última) e as regressões, com parecer da IA."""
    ctx.require_project(project_id)
    return await compare_baselines(project_id, from_id, to_id)


@capability("changes.list", permission="executions.read")
async def changes_list(ctx: Ctx, project_id: int) -> list[dict]:
    ctx.require_project(project_id)
    async with connection() as conn:
        return rows(await conn.fetch("""SELECT c.id, c.summary, c.created_at, c.ai_provider, a.label from_label, b.label to_label,
                                               b.execution_id, e.code execution
                                        FROM qa.change_reports c JOIN qa.baselines a ON a.id=c.from_id JOIN qa.baselines b ON b.id=c.to_id
                                        LEFT JOIN run.executions e ON e.id=b.execution_id
                                        WHERE c.project_id=$1 ORDER BY c.created_at DESC LIMIT 100""", project_id))


@capability("changes.get", permission="executions.read")
async def changes_get(ctx: Ctx, report_id: int) -> dict:
    async with connection() as conn:
        r = row(await conn.fetchrow("""SELECT c.*, a.label from_label, b.label to_label FROM qa.change_reports c
                                       JOIN qa.baselines a ON a.id=c.from_id JOIN qa.baselines b ON b.id=c.to_id WHERE c.id=$1""", report_id))
    if not r:
        raise NotFound("change_report_not_found", "Relatório de mudanças não encontrado")
    ctx.require_project(r["project_id"])
    return r


@capability("environments.set_security", permission="projects.write", mutates=True)
async def environments_set_security(ctx: Ctx, environment_id: int, active: bool) -> dict:
    """Liga as sondagens de segurança ativas (XSS com marcador inofensivo, acesso sem login, upload proibido) neste
    ambiente. Recusado em produção. Fica registrado na auditoria."""
    async with transaction() as conn:
        env = await conn.fetchrow("SELECT id, project_id, kind, name FROM core.environments WHERE id=$1", environment_id)
        if not env:
            raise NotFound("environment_not_found", "Ambiente não encontrado")
        ctx.require_project(env["project_id"])
        if active and str(env["kind"]).startswith("prod"):
            raise AppError("prod_forbidden", "Sondagem ativa não é permitida em ambiente de produção")
        await conn.execute("UPDATE core.environments SET security_active=$2 WHERE id=$1", environment_id, active)
    await record(ctx, action="environment.security_active", target_kind="environment", target_id=environment_id,
                 project_id=env["project_id"], details={"active": active, "environment": env["name"]})
    return {"ok": True, "active": active}


@capability("environments.set_database", permission="projects.write", mutates=True)
async def environments_set_database(ctx: Ctx, environment_id: int, dsn: str | None = None, api_spec_url: str | None = None) -> dict:
    """Acesso SÓ LEITURA ao banco do app (postgresql://usuario:senha@host:5432/banco) para comparar o esquema entre
    versões, e a URL da especificação OpenAPI. A string de conexão vai para o cofre. Use um usuário só de leitura."""
    from testpilot.services.admin import vault
    async with transaction() as conn:
        env = await conn.fetchrow("SELECT id, project_id FROM core.environments WHERE id=$1", environment_id)
        if not env:
            raise NotFound("environment_not_found", "Ambiente não encontrado")
        ctx.require_project(env["project_id"])
        if dsn:
            ref = f"cofre://projeto/{env['project_id']}/ambiente/{environment_id}/banco"
            nonce, ct = vault.encrypt(dsn.encode(), aad=ref.encode())
            sid = await conn.fetchval("""INSERT INTO sec.secrets (ref, kind, nonce, ciphertext, created_by) VALUES ($1,'database',$2,$3,$4)
                                         ON CONFLICT (ref) DO UPDATE SET nonce=EXCLUDED.nonce, ciphertext=EXCLUDED.ciphertext, rotated_at=now()
                                         RETURNING id""", ref, nonce, ct, ctx.principal.user_id)
            await conn.execute("UPDATE core.environments SET db_secret_id=$2 WHERE id=$1", environment_id, sid)
        if api_spec_url is not None:
            await conn.execute("UPDATE core.environments SET api_spec_url=$2 WHERE id=$1", environment_id, api_spec_url or None)
    await record(ctx, action="environment.database_set", target_kind="environment", target_id=environment_id, project_id=env["project_id"])
    test = None
    if dsn:
        async with connection() as conn:
            test = await _db_schema(conn, env["project_id"])
        test = {"ok": "error" not in (test or {}), "tables": len((test or {}).get("tables") or {}), "error": (test or {}).get("error")}
    return {"ok": True, "test": test}
