"""Análise: tendência de aprovação, estabilidade, causas de falha, qualidade observada (console, rede, acessibilidade,
desempenho, mudanças visuais), casos mais problemáticos e cobertura por área do escopo. Uma consulta por bloco,
sempre filtrada pelo escopo de projetos do usuário."""
from __future__ import annotations

from collections import Counter

from testpilot.core.capability import Ctx, capability
from testpilot.db.pool import connection, rows
from testpilot.services.triage import CATEGORIES, classify


@capability("analytics.overview", permission="executions.read")
async def analytics_overview(ctx: Ctx, project_id: int | None = None, days: int = 30) -> dict:
    """Painel de análise do período: série diária (execuções, casos, taxa de aprovação, duração), totais, causas de falha
    por categoria, casos que mais falham ou oscilam, qualidade observada pelas evidências e cobertura por área."""
    days = max(1, min(int(days or 30), 365))
    scope = ctx.principal.project_scope
    if project_id is not None:
        ctx.require_project(project_id)
    sc = list(scope) if scope is not None else None
    args = (days, project_id, sc)
    where = ("cr.finished_at > now() - make_interval(days => $1) AND ($2::bigint IS NULL OR cr.project_id=$2) "
             "AND ($3::bigint[] IS NULL OR cr.project_id = ANY($3))")
    async with connection() as conn:
        series = rows(await conn.fetch(
            f"""SELECT date_trunc('day', cr.finished_at)::date d, count(DISTINCT cr.execution_id) executions, count(*) cases,
                       count(*) FILTER (WHERE cr.status='passed') passed,
                       count(*) FILTER (WHERE cr.status IN ('failed','error')) failed,
                       count(*) FILTER (WHERE cr.regression) regressions,
                       round(avg(cr.duration_ms))::int avg_ms
                FROM run.case_runs cr WHERE {where} AND cr.status NOT IN ('queued','running') GROUP BY 1 ORDER BY 1""", *args))
        for s in series:
            s["pass_rate"] = round(s["passed"] / s["cases"], 4) if s["cases"] else None
        tot = rows(await conn.fetch(
            f"""SELECT count(*) cases, count(*) FILTER (WHERE cr.status='passed') passed,
                       count(*) FILTER (WHERE cr.status IN ('failed','error')) failed, count(*) FILTER (WHERE cr.regression) regressions,
                       count(*) FILTER (WHERE cr.autocorrected) autocorrected, count(*) FILTER (WHERE cr.quarantined) quarantined,
                       count(DISTINCT cr.execution_id) executions, count(DISTINCT cr.case_code) distinct_cases,
                       percentile_disc(0.5) WITHIN GROUP (ORDER BY cr.duration_ms) p50_ms,
                       percentile_disc(0.9) WITHIN GROUP (ORDER BY cr.duration_ms) p90_ms,
                       sum(coalesce((cr.quality->>'console_errors')::int, 0)) console_errors,
                       sum(coalesce((cr.quality->>'http_errors')::int, 0)) http_5xx,
                       sum(coalesce((cr.quality->>'network_failures')::int, 0)) network_failures,
                       sum(coalesce((cr.quality->'a11y'->>'critical')::int, 0)) a11y_critical,
                       sum(coalesce((cr.quality->'a11y'->>'serious')::int, 0)) a11y_serious,
                       sum(coalesce((cr.quality->'visual'->>'changed')::int, 0)) visual_changed,
                       max(coalesce((cr.quality->'perf'->>'lcp_max_ms')::int, 0)) lcp_worst_ms
                FROM run.case_runs cr WHERE {where} AND cr.status NOT IN ('queued','running')""", *args))[0]
        tot["pass_rate"] = round(tot["passed"] / tot["cases"], 4) if tot["cases"] else None
        prev = await conn.fetchrow(
            """SELECT count(*) cases, count(*) FILTER (WHERE cr.status='passed') passed FROM run.case_runs cr
               WHERE cr.finished_at BETWEEN now() - make_interval(days => $1 * 2) AND now() - make_interval(days => $1)
                 AND ($2::bigint IS NULL OR cr.project_id=$2) AND ($3::bigint[] IS NULL OR cr.project_id = ANY($3))""", *args)
        tot["pass_rate_prev"] = round(prev["passed"] / prev["cases"], 4) if prev["cases"] else None
        sigs = await conn.fetch(
            f"""SELECT fs.id, fs.title, fs.sample_message, fs.step_name, count(*) n, max(cr.finished_at) last_at, fs.defect_key
                FROM run.case_runs cr JOIN run.failure_signatures fs ON fs.id=cr.failure_signature_id
                WHERE {where} GROUP BY fs.id ORDER BY n DESC LIMIT 50""", *args)
        cats = Counter()
        top_causes = []
        for s in sigs:
            c = classify(s["sample_message"] or s["title"])
            cats[c] += s["n"]
            if len(top_causes) < 8:
                top_causes.append({"id": s["id"], "title": s["title"], "step": s["step_name"], "occurrences": s["n"], "category": c,
                                   "category_label": CATEGORIES[c], "last_at": s["last_at"], "defect_key": s["defect_key"]})
        worst = rows(await conn.fetch(
            f"""SELECT cr.case_code, max(c.title) title, p.key project_key, count(*) runs,
                       count(*) FILTER (WHERE cr.status IN ('failed','error')) failures,
                       round(avg(cr.duration_ms))::int avg_ms,
                       (array_agg(cr.status ORDER BY cr.finished_at DESC))[1:8] recent
                FROM run.case_runs cr JOIN core.projects p ON p.id=cr.project_id LEFT JOIN plan.cases c ON c.id=cr.case_id
                WHERE {where} AND cr.status NOT IN ('queued','running') GROUP BY cr.case_code, p.key
                HAVING count(*) FILTER (WHERE cr.status IN ('failed','error')) > 0
                ORDER BY failures DESC, runs DESC LIMIT 10""", *args))
        for w in worst:
            seq = [s for s in reversed(w["recent"] or []) if s in ("passed", "failed", "error")]
            w["flips"] = sum(1 for a, b in zip(seq, seq[1:]) if (a == "passed") != (b == "passed"))
            w["flaky"] = w["flips"] >= 2 and w["failures"] < w["runs"]
        slow = rows(await conn.fetch(
            f"""SELECT cr.case_code, max(c.title) title, percentile_disc(0.9) WITHIN GROUP (ORDER BY cr.duration_ms) p90_ms, count(*) runs
                FROM run.case_runs cr LEFT JOIN plan.cases c ON c.id=cr.case_id
                WHERE {where} AND cr.status='passed' AND cr.duration_ms IS NOT NULL GROUP BY cr.case_code ORDER BY 3 DESC LIMIT 6""", *args))
        a11y_rules = rows(await conn.fetch(
            f"""SELECT r rule, count(*) n FROM run.case_runs cr, jsonb_array_elements_text(coalesce(cr.quality->'a11y'->'rules', '[]')) r
                WHERE {where} GROUP BY r ORDER BY n DESC LIMIT 8""", *args))
        areas = []
        if project_id is not None:
            areas = rows(await conn.fetch(
                """SELECT a.name, a.included, a.priority,
                          (SELECT count(*) FROM plan.cases c JOIN plan.plans p ON p.current_version_id=c.version_id
                            WHERE p.project_id=a.project_id AND c.traceability->>'area' = a.name) cases,
                          (SELECT count(*) FILTER (WHERE cr.status='passed') FROM run.case_runs cr JOIN plan.cases c ON c.id=cr.case_id
                            WHERE cr.project_id=a.project_id AND c.traceability->>'area' = a.name
                              AND cr.finished_at > now() - make_interval(days => $2)) passed,
                          (SELECT count(*) FROM run.case_runs cr JOIN plan.cases c ON c.id=cr.case_id
                            WHERE cr.project_id=a.project_id AND c.traceability->>'area' = a.name
                              AND cr.finished_at > now() - make_interval(days => $2) AND cr.status NOT IN ('queued','running')) runs
                   FROM core.scope_areas a WHERE a.project_id=$1 ORDER BY a.ord, a.id""", project_id, days))
    return {"days": days, "project_id": project_id, "totals": tot, "series": series,
            "causes": {"by_category": [{"category": k, "label": CATEGORIES[k], "n": v} for k, v in cats.most_common()],
                       "top": top_causes},
            "worst_cases": worst, "slowest": slow, "a11y_rules": a11y_rules, "areas": areas}
