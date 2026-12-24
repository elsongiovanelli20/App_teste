"""Repetição econômica: o script Python determinístico roda os testes sem IA; a IA só entra quando precisa.

Política (Configurações > IA > Economia):
- caso FALHOU → análise profunda: parecer da IA + diagnóstico com os passos, o erro e a comparação com a referência;
- caso PASSOU e a verificação determinística não acha nada → parecer sem IA (zero token);
- caso PASSOU mas há sinal de erro silencioso → a IA revisa só os sinais (poucos tokens); sem IA, fica "em dúvida".

Erro silencioso = o script terminou "verde", mas fez a coisa errada. Comparando cada passo com a última execução boa
de referência (linha de base de referência ou a última em que o caso passou):
- o elemento usado mudou de identidade (outro rótulo/name/seção: "preencheu o campo errado");
- o valor lido do campo depois de preencher não é o digitado (máscara cortou, campo trocado);
- a tela/URL do passo mudou; passos a menos; o localizador precisou ser corrigido em execução;
- uma chamada de gravação (POST/PUT/PATCH/DELETE) que existia não aconteceu (registro pode não ter sido salvo);
- erro novo de JavaScript, mudança visual grande ou duração muito menor que a referência.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

W = {"target_changed": 4, "readback_mismatch": 4, "write_call_missing": 4, "url_changed": 2, "steps_missing": 2, "autocorrected": 2,
     "js_errors_new": 2, "visual_changed": 2, "too_fast": 1, "locator_changed": 1, "id_changed": 0}
LEVEL_SUSPECT = 3

DEFAULT_POLICY = {"enabled": True, "on_pass": "on_signal"}     # on_signal | always | never


async def policy(conn) -> dict:
    p = await conn.fetchval("SELECT value FROM core.settings WHERE key='ai_policy'") or {}
    return {**DEFAULT_POLICY, **(p.get("economy") or {})}


async def reference_run(conn, cr) -> int | None:
    """Caso equivalente na execução de referência; senão, a última vez em que o caso passou antes desta."""
    ref = await conn.fetchval("""SELECT x.id FROM qa.baselines b JOIN run.case_runs x ON x.execution_id=b.execution_id
                                 WHERE b.project_id=$1 AND b.is_reference AND x.case_code=$2 AND x.status='passed' AND x.execution_id<>$3
                                 ORDER BY b.created_at DESC, x.attempt DESC LIMIT 1""", cr["project_id"], cr["case_code"], cr["execution_id"])
    return ref or await conn.fetchval("""SELECT id FROM run.case_runs WHERE project_id=$1 AND case_code=$2 AND status='passed'
                                         AND execution_id<>$3 AND created_at < $4 ORDER BY created_at DESC LIMIT 1""",
                                      cr["project_id"], cr["case_code"], cr["execution_id"], cr["created_at"])


def _path(u: str | None) -> str:
    return re.sub(r"/\d+(?=/|$)", "/{id}", urlsplit(u or "").path or "")


def _writes(steps) -> set[str]:
    out = set()
    for s in steps:
        for n in (s["details"] or {}).get("network") or []:
            if str(n.get("method", "")).upper() in ("POST", "PUT", "PATCH", "DELETE") and (n.get("status") or 0) < 400:
                out.add(f"{n['method'].upper()} {_path(n.get('url'))}")
    return out


def compare_steps(now: list, ref: list, cur_quality: dict | None = None, ref_quality: dict | None = None,
                  autocorrected: bool = False, dur_now: int | None = None, dur_ref: int | None = None) -> dict:
    sig: list[dict] = []
    add = lambda code, msg, step=None: sig.append({"code": code, "weight": W[code], "message": msg, "step": step})  # noqa: E731
    by_name = {}
    for r in ref:
        by_name.setdefault(r["name"], r)
    for s in now:
        r = by_name.get(s["name"])
        d = s["details"] or {}
        rb = d.get("readback")
        if rb and not rb.get("ok"):
            add("readback_mismatch", f"“{rb.get('label')}”: digitado {rb.get('expected', '•••')!r}, o campo ficou com {rb.get('got', '•••')!r}", s["ord"])
        if not r:
            continue
        rd = r["details"] or {}
        t, rt = d.get("target"), rd.get("target")
        ident = lambda x: (x.get("label") or x.get("name") or x.get("id") or x.get("selector") or "").strip()  # noqa: E731
        if t and rt and ident(t) and ident(rt):
            # só compara elementos identificáveis; "None → None" não diz nada a ninguém
            if ident(t).lower() != ident(rt).lower() \
                    or (t.get("section") and rt.get("section") and t["section"] != rt["section"]) \
                    or (t.get("tag") and rt.get("tag") and t["tag"] != rt["tag"]):
                add("target_changed", f"passo usou outro elemento: antes “{ident(rt)}” ({rt.get('section') or rt.get('tag') or '—'}), "
                                      f"agora “{ident(t)}” ({t.get('section') or t.get('tag') or '—'})", s["ord"])
            elif t.get("id") != rt.get("id"):
                add("id_changed", f"id do elemento mudou ({rt.get('id')} → {t.get('id')}), mas rótulo e seção são os mesmos", s["ord"])
        if s.get("locator_used") and r.get("locator_used") and s["locator_used"] != r["locator_used"]:
            add("locator_changed", f"localizador diferente da referência ({r['locator_used']} → {s['locator_used']})", s["ord"])
        if d.get("url") and rd.get("url") and _path(d["url"]) != _path(rd["url"]):
            add("url_changed", f"tela diferente: {_path(rd['url'])} → {_path(d['url'])}", s["ord"])
        vis = d.get("visual") or {}
        if (vis.get("ratio") or vis.get("changed_ratio") or 0) > 0.15:
            add("visual_changed", f"tela {round(100 * (vis.get('ratio') or vis.get('changed_ratio')))}% diferente da referência", s["ord"])
    if len(now) < len(ref):
        add("steps_missing", f"{len(ref) - len(now)} passo(s) a menos que a referência")
    missing = _writes(ref) - _writes(now)
    if missing:
        add("write_call_missing", "chamada(s) de gravação que aconteciam e não aconteceram: " + ", ".join(sorted(missing)[:4]))
    if autocorrected:
        add("autocorrected", "o localizador precisou ser corrigido durante a execução")
    js_now, js_ref = (cur_quality or {}).get("console_errors") or 0, (ref_quality or {}).get("console_errors") or 0
    if js_now > js_ref:
        add("js_errors_new", f"{js_now - js_ref} erro(s) de JavaScript a mais que a referência")
    if dur_now and dur_ref and dur_ref > 3000 and dur_now < 0.4 * dur_ref:
        add("too_fast", f"rodou em {round(dur_now / 1000, 1)} s; a referência levou {round(dur_ref / 1000, 1)} s")
    score = sum(x["weight"] for x in sig)
    return {"score": score, "level": "suspect" if score >= LEVEL_SUSPECT else "low" if score else "clean", "signals": sig}


async def check(conn, case_run_id: int) -> dict:
    cr = await conn.fetchrow("SELECT id, project_id, execution_id, case_code, created_at, status, autocorrected, quality, duration_ms "
                             "FROM run.case_runs WHERE id=$1", case_run_id)
    q = "SELECT ord, name, status, locator_used, details FROM run.step_runs WHERE case_run_id=$1 ORDER BY ord, id"
    now = [dict(r) for r in await conn.fetch(q, case_run_id)]
    ref_id = await reference_run(conn, cr)
    if not ref_id:
        r = compare_steps(now, [], cr["quality"], None, cr["autocorrected"])
        r.update(reference=None, note="sem execução de referência: esta passa a servir de base quando aprovada")
        return r
    ref = [dict(x) for x in await conn.fetch(q, ref_id)]
    rq = await conn.fetchrow("SELECT quality, duration_ms, execution_id FROM run.case_runs WHERE id=$1", ref_id)
    r = compare_steps(now, ref, cr["quality"], rq["quality"], cr["autocorrected"], cr["duration_ms"], rq["duration_ms"])
    r["reference"] = {"case_run_id": ref_id, "execution": await conn.fetchval("SELECT code FROM run.executions WHERE id=$1", rq["execution_id"])}
    return r
