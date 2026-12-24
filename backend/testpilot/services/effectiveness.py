"""O teste foi efetivo? Indicadores para a decisão, separados da pergunta "o produto está bom?".

Um teste que passa pode não provar nada: caso sem verificação, tela obrigatória não visitada, requisito sem caso,
fluxo bloqueado, evidência faltando, resultado instável ou falhas de ambiente mascarando o produto. Cada dimensão tem
nota 0–100, peso e o porquê; a nota final define "efetivo", "parcialmente efetivo" ou "não efetivo". A recomendação de
liberação só é dada quando o teste foi efetivo.
"""
from __future__ import annotations

import re

ASSERT_RX = re.compile(r"\b(verificar|validar|conferir|confirmar|esperar que|deve(m)? (aparecer|exibir|mostrar|estar)|expect|assert|"
                       r"checar|garantir|resultado esperado)\b", re.I)

# sondagens de segurança também são oráculo: o próprio passo decide passou/falhou
PROBE_RX = re.compile(r"^testar\s+(acesso\s+sem\s+login|xss|upload\s+proibido)\b", re.I)
# o mapa pode guardar restos de varredura antiga: listagem de pasta do servidor e arquivos não são telas do app
NON_SCREEN_RX = re.compile(r"^(directory listing for|index of)\b|\.(md|txt|pdf|docx?|xlsx?|csv|json|xml|zip|png|jpe?g|gif|svg|ico|webp|mp4|js|css|map)$", re.I)

SECURITY_RX = re.compile(r"\bXSS\b|OWASP|sem login|controle de acesso|upload proibido|inje[cç][aã]o|CSRF|IDOR", re.I)

WEIGHTS = {"requirements": 20, "assertions": 20, "completion": 15, "screens": 10, "evidence": 10, "stability": 10,
           "confidence": 10, "environment": 5}
LABEL = {"requirements": "Cobertura de requisitos", "assertions": "Força das verificações", "completion": "Execução completa",
         "screens": "Cobertura de telas e campos obrigatórios", "evidence": "Evidências completas", "stability": "Estabilidade",
         "confidence": "Confiança dos pareceres", "environment": "Ambiente saudável"}


def _pct(a: int, b: int) -> int | None:
    return round(100 * a / b) if b else None


async def assess(conn, execution_id: int) -> dict:
    from testpilot.services.triage import classify, normalize
    e = await conn.fetchrow("SELECT id, project_id, pair_id, input_mode FROM run.executions WHERE id=$1", execution_id)
    pid = e["project_id"]
    cases = await conn.fetch("""SELECT cr.id, cr.case_code, cr.case_id, cr.status, cr.attempt, cr.autocorrected, cr.error->>'message' msg,
                                       c.priority, c.kinds, c.traceability->>'area' area, c.title
                                FROM run.case_runs cr LEFT JOIN plan.cases c ON c.id=cr.case_id WHERE cr.execution_id=$1""", execution_id)
    total = len(cases)
    dims: dict[str, dict] = {}
    # 1. requisitos: quantos requisitos do projeto têm caso ligado E executado nesta execução
    reqs = await conn.fetch("""SELECT r.code, r.kind, bool_or(cr.status IN ('passed','failed','error')) executed, bool_or(cr.status='passed') passed
                               FROM kb.requirements r LEFT JOIN plan.case_requirements x ON x.requirement_id=r.id
                               LEFT JOIN run.case_runs cr ON cr.case_id=x.case_id AND cr.execution_id=$2
                               WHERE r.project_id=$1 GROUP BY r.id, r.code, r.kind""", pid, execution_id)
    req_exec = [r for r in reqs if r["executed"]]
    not_cov = [r["code"] for r in reqs if not r["executed"]]
    dims["requirements"] = {"score": _pct(len(req_exec), len(reqs)), "value": f"{len(req_exec)}/{len(reqs)} requisitos exercitados",
                            "gaps": not_cov[:30]}
    # 2. verificações: caso que só navega e nunca confere nada "passa" sem provar o resultado
    steps = await conn.fetch("""SELECT sr.case_run_id, sr.name FROM run.step_runs sr JOIN run.case_runs cr ON cr.id=sr.case_run_id
                                WHERE cr.execution_id=$1""", execution_id)
    by_case: dict[int, list[str]] = {}
    for s in steps:
        by_case.setdefault(s["case_run_id"], []).append(s["name"] or "")
    # o oráculo é do plano: caso que quebrou antes de chegar ao "verificar" continua tendo verificação
    planned: dict[int, list[str]] = {}
    for p in await conn.fetch("""SELECT s.case_id, s.action, s.expected FROM plan.steps s
                                 WHERE s.case_id = ANY($1::bigint[])""", [c["case_id"] for c in cases if c["case_id"]]):
        planned.setdefault(p["case_id"], []).append(p["action"] or "")
        if (p["expected"] or "").strip():
            planned[p["case_id"]].append("verificar " + p["expected"])
    is_check = lambda n: bool(ASSERT_RX.search(n) or PROBE_RX.search(n.strip()))  # noqa: E731
    weak = [c["case_code"] for c in cases
            if not any(is_check(n) for n in by_case.get(c["id"], []) + planned.get(c["case_id"], []))]
    asserts = sum(1 for names in by_case.values() for n in names if is_check(n))
    dims["assertions"] = {"score": _pct(total - len(weak), total),
                          "value": f"{total - len(weak)}/{total} casos conferem o resultado · {asserts} verificações",
                          "gaps": weak[:30]}
    # 3. execução completa: bloqueado, pulado ou interrompido não é aprovado
    incomplete = [c["case_code"] for c in cases if c["status"] in ("blocked", "skipped", "aborted", "queued", "running")]
    dims["completion"] = {"score": _pct(total - len(incomplete), total), "value": f"{total - len(incomplete)}/{total} casos concluídos",
                          "gaps": incomplete[:30]}
    # 4. telas e campos obrigatórios: mapeados x visitados nos testes; contratos obrigatórios exercitados
    mapped = {r["name"] for r in await conn.fetch("SELECT name, route FROM map.screens WHERE project_id=$1 AND NOT out_of_scope", pid)
              if not NON_SCREEN_RX.search((r["name"] or "").strip()) and not NON_SCREEN_RX.search((r["route"] or "").strip())}
    from testpilot.services.baseline import _read
    seen_screens, seen_fields, seen_titles = set(), set(), set()
    for ev in await conn.fetch("""SELECT ev.path FROM run.evidences ev JOIN run.case_runs cr ON cr.id=ev.case_run_id
                                  WHERE cr.execution_id=$1 AND ev.path LIKE '%telas.json'""", execution_id):
        for k, t in (_read(ev["path"]) or {}).items():
            seen_screens.add((t.get("heading") or k).lower())
            if t.get("title"):
                seen_titles.add(t["title"].lower())      # o mapa nomeia a página pelo título; o teste vê o título também
            seen_fields.update(f.lower() for f in (t.get("fields") or {}))
    contracts = await conn.fetch("SELECT screen, field FROM kb.field_contracts WHERE project_id=$1 AND required", pid)
    miss_f = [f"{c['screen'] or '—'}: {c['field']}" for c in contracts if c["field"].lower() not in seen_fields]
    seen_any = seen_screens | seen_titles
    miss_s = [s for s in mapped if s.lower() not in seen_any and not any(s.lower() in x or x in s.lower() for x in seen_screens)]
    parts = [p for p in (_pct(len(mapped) - len(miss_s), len(mapped)), _pct(len(contracts) - len(miss_f), len(contracts))) if p is not None]
    dims["screens"] = {"score": round(sum(parts) / len(parts)) if parts else (100 if seen_screens else None),
                       "value": f"{len(seen_screens)} telas visitadas · {len(mapped) - len(miss_s)}/{len(mapped)} mapeadas · "
                                f"{len(contracts) - len(miss_f)}/{len(contracts)} campos obrigatórios",
                       "gaps": (miss_s[:15] + miss_f[:15])}
    # 5. evidências: cada caso concluído com print + (vídeo ou trace)
    ev_kinds: dict[int, set] = {}
    for r in await conn.fetch("""SELECT ev.case_run_id, ev.kind FROM run.evidences ev JOIN run.case_runs cr ON cr.id=ev.case_run_id
                                 WHERE cr.execution_id=$1""", execution_id):
        ev_kinds.setdefault(r["case_run_id"], set()).add(r["kind"])
    done = [c for c in cases if c["status"] in ("passed", "failed", "error")]
    no_ev = [c["case_code"] for c in done if not ({"screenshot"} <= ev_kinds.get(c["id"], set()) and ev_kinds.get(c["id"], set()) & {"video", "trace"})]
    dims["evidence"] = {"score": _pct(len(done) - len(no_ev), len(done)), "value": f"{len(done) - len(no_ev)}/{len(done)} casos com print e vídeo/trace",
                        "gaps": no_ev[:30]}
    # 6. estabilidade: oscilação nos últimos 30 dias, retentativas e localizador autocorrigido
    flaky = {r["case_code"] for r in await conn.fetch(
        """SELECT case_code FROM run.case_runs WHERE project_id=$1 AND created_at > now() - interval '30 days'
           GROUP BY case_code HAVING count(*) FILTER (WHERE status='passed') > 0 AND count(*) FILTER (WHERE status IN ('failed','error')) > 0""", pid)}
    unstable = sorted({c["case_code"] for c in cases if c["case_code"] in flaky or c["attempt"] > 1 or c["autocorrected"]})
    dims["stability"] = {"score": _pct(total - len(unstable), total), "value": f"{len(unstable)} caso(s) instáveis, com retentativa ou localizador corrigido",
                         "gaps": unstable[:30]}
    # 7. confiança: pareceres incertos/contraditórios sem decisão humana
    vs = await conn.fetch("""SELECT DISTINCT ON (case_code) case_code, author, decision, confidence, rationale FROM run.verdicts
                             WHERE execution_id=$1 ORDER BY case_code, created_at DESC""", execution_id)
    pending = [v["case_code"] for v in vs if v["decision"] == "uncertain"]
    contra = [v["case_code"] for v in vs if "Revisão humana necessária" in (v["rationale"] or "")]
    dims["confidence"] = {"score": _pct(len(vs) - len(pending), len(vs)) if vs else None,
                          "value": f"{len(pending)} parecer(es) aguardando decisão humana · {len(contra)} contradição(ões) IA × fatos",
                          "gaps": pending[:30]}
    # 8. ambiente: falha de ambiente/dados não diz nada sobre o produto
    env_f = [c["case_code"] for c in cases if c["status"] in ("failed", "error") and classify(c["msg"] or "") in ("environment", "data", "automation")]
    tool_blocked = [c["case_code"] for c in cases if c["status"] == "blocked"]     # a ferramenta não conseguiu executar
    dims["environment"] = {"score": _pct(total - len(env_f) - len(tool_blocked), total),
                           "value": f"{len(env_f)} falha(s) de ambiente, dados ou automação · {len(tool_blocked)} caso(s) que a automação não executou",
                           "gaps": (env_f + tool_blocked)[:30]}
    # áreas do escopo sem caso executado
    areas = [r["name"] for r in await conn.fetch("SELECT name FROM core.scope_areas WHERE project_id=$1", pid)]
    run_areas = {c["area"] for c in cases if c["area"]}
    area_gaps = [a for a in areas if a not in run_areas] if run_areas else []
    # modos de entrada
    mode_diff = None
    pair = e["pair_id"] or await conn.fetchval("SELECT id FROM run.executions WHERE pair_id=$1", execution_id)
    if pair:
        other = {r["case_code"]: r["status"] for r in await conn.fetch("SELECT case_code, status FROM run.case_runs WHERE execution_id=$1", pair)}
        mode_diff = [c["case_code"] for c in cases if other.get(c["case_code"]) and other[c["case_code"]] != c["status"]]
    # nota
    wsum = sum(WEIGHTS[k] for k, d in dims.items() if d["score"] is not None)
    score = round(sum(WEIGHTS[k] * d["score"] for k, d in dims.items() if d["score"] is not None) / wsum) if wsum else 0
    critical_gaps = []
    if dims["completion"]["gaps"]:
        critical_gaps.append("há casos bloqueados/não concluídos")
    if total and len(weak) / total > 0.3:
        critical_gaps.append("mais de 30% dos casos não conferem o resultado")
    crit_not_run = [c["case_code"] for c in cases if c["priority"] == "critical" and c["status"] not in ("passed", "failed", "error")]
    if crit_not_run:
        critical_gaps.append(f"casos críticos sem conclusão: {', '.join(crit_not_run[:5])}")
    verdict = "efetivo" if score >= 80 and not critical_gaps else "parcialmente efetivo" if score >= 55 else "não efetivo"
    if critical_gaps and verdict == "efetivo":
        verdict = "parcialmente efetivo"
    # liberação (só quando o teste é confiável)
    failed = [c for c in cases if c["status"] in ("failed", "error") and c["case_code"] not in env_f]
    # falha "a analisar" (sem causa provável) não é contada como defeito de produto: vai para análise humana
    to_analyze = [c["case_code"] for c in failed if classify(c["msg"] or "") == "unknown"]
    prod_fail = [c["case_code"] for c in failed if c["case_code"] not in to_analyze]
    # a decisão conta DEFEITOS, não casos: a mesma exceção em 3 casos é 1 causa
    causes: dict[str, list[str]] = {}
    cause_info: dict[str, dict] = {}
    for c in failed:
        if c["case_code"] in prod_fail:
            k = normalize(c["msg"] or c["case_code"])
            causes.setdefault(k, []).append(c["case_code"])
            # nome legível: o que o caso queria provar; a mensagem técnica vai junto, sem normalização
            cause_info.setdefault(k, {"title": f'{c["case_code"]} · {c["title"] or "falha"}', "message": (c["msg"] or "")[:300]})
    crit_fail = [c["case_code"] for c in cases if c["status"] in ("failed", "error") and c["priority"] == "critical"]
    # vulnerabilidade comprovada ou smoke quebrado bloqueiam a versão, qualquer que seja a prioridade escrita no caso
    sec_fail = [c["case_code"] for c in cases if c["status"] == "failed" and c["case_code"] in prod_fail
                and (SECURITY_RX.search(c["msg"] or "") or "security" in (c["kinds"] or []))]
    smoke_fail = [c["case_code"] for c in cases if c["status"] in ("failed", "error") and c["case_code"] in prod_fail
                  and "smoke" in (c["kinds"] or [])]
    many = total >= 5 and len(causes) / total > 0.3
    blockers = []
    if crit_fail:
        blockers.append(f"falha em caso crítico: {', '.join(crit_fail[:5])}")
    if sec_fail:
        blockers.append(f"vulnerabilidade de segurança comprovada: {', '.join(sec_fail[:5])}")
    if smoke_fail:
        blockers.append(f"caminho principal (smoke) quebrado: {', '.join(smoke_fail[:5])}")
    if many:
        done_n = sum(1 for c in cases if c["status"] in ("passed", "failed", "error"))
        blockers.append(f"{len(causes)} defeitos de produto distintos; {len(prod_fail)} de {done_n} casos executados falharam")
    if verdict == "não efetivo":
        release = {"decision": "sem base para decidir", "why": "o teste não cobriu o suficiente para afirmar que a versão está boa ou ruim"}
    elif blockers:
        release = {"decision": "não liberar", "why": "; ".join(blockers)}
    elif prod_fail or pending or to_analyze:
        release = {"decision": "liberar com ressalvas", "why": f"{len(causes)} defeito(s) de produto, {len(to_analyze)} falha(s) a analisar "
                                                                f"e {len(pending)} parecer(es) pendente(s)"}
    elif verdict == "efetivo":
        release = {"decision": "liberar", "why": "teste efetivo e sem falhas de produto"}
    else:
        release = {"decision": "liberar com ressalvas", "why": "sem falhas, mas a cobertura do teste é parcial"}
    actions = []
    if dims["requirements"]["gaps"]:
        actions.append(f"Criar casos para {len(dims['requirements']['gaps'])} requisito(s) sem cobertura (ex.: {', '.join(dims['requirements']['gaps'][:4])}).")
    if weak:
        actions.append(f"Acrescentar verificação do resultado em {len(weak)} caso(s) que só navegam (ex.: {', '.join(weak[:4])}).")
    if area_gaps:
        actions.append("Áreas do escopo sem caso executado: " + ", ".join(area_gaps[:6]) + ".")
    if dims["screens"]["gaps"]:
        actions.append("Telas/campos obrigatórios não exercitados: " + ", ".join(dims["screens"]["gaps"][:5]) + ".")
    if unstable:
        actions.append(f"Estabilizar {len(unstable)} caso(s) instável(is) antes de confiar no resultado.")
    if env_f:
        actions.append(f"Reexecutar {len(env_f)} caso(s) que falharam por ambiente/dados após corrigir o ambiente.")
    if pending:
        actions.append(f"Decidir os {len(pending)} parecer(es) incertos na tela de execução.")
    if mode_diff:
        actions.append(f"{len(mode_diff)} caso(s) mudam de resultado entre preenchimento direto e digitação: investigar máscaras/eventos.")
    if not pair:
        actions.append("Rodar também no modo usuário real (digitação) para pegar falhas que o preenchimento direto esconde.")
    release["defects"] = [{"title": cause_info[k]["title"], "message": cause_info[k]["message"], "cause": k[:200], "cases": v}
                          for k, v in causes.items()]
    release["to_analyze"] = to_analyze
    return {"score": score, "verdict": verdict, "critical_gaps": critical_gaps, "release": release,
            "dimensions": [{"id": k, "label": LABEL[k], "weight": WEIGHTS[k], **d} for k, d in dims.items()],
            "area_gaps": area_gaps, "mode_diff": mode_diff, "actions": actions}
