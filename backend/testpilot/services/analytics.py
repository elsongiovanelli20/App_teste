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
                FROM run.case_runs cr WHERE {where} AND cr.status IN ('passed','failed','error') GROUP BY 1 ORDER BY 1""", *args))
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
                FROM run.case_runs cr WHERE {where} AND cr.status IN ('passed','failed','error')""", *args))[0]
        tot["pass_rate"] = round(tot["passed"] / tot["cases"], 4) if tot["cases"] else None
        prev = await conn.fetchrow(
            """SELECT count(*) cases, count(*) FILTER (WHERE cr.status='passed') passed FROM run.case_runs cr
               WHERE cr.finished_at BETWEEN now() - make_interval(days => $1 * 2) AND now() - make_interval(days => $1)
                 AND cr.status IN ('passed','failed','error') AND ($2::bigint IS NULL OR cr.project_id=$2) AND ($3::bigint[] IS NULL OR cr.project_id = ANY($3))""", *args)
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
                WHERE {where} AND cr.status IN ('passed','failed','error') GROUP BY cr.case_code, p.key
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
                              AND cr.finished_at > now() - make_interval(days => $2) AND cr.status IN ('passed','failed','error')) runs
                   FROM core.scope_areas a WHERE a.project_id=$1 ORDER BY a.ord, a.id""", project_id, days))
    return {"days": days, "project_id": project_id, "totals": tot, "series": series,
            "causes": {"by_category": [{"category": k, "label": CATEGORIES[k], "n": v} for k, v in cats.most_common()],
                       "top": top_causes},
            "worst_cases": worst, "slowest": slow, "a11y_rules": a11y_rules, "areas": areas}


@capability("analytics.ai", permission="executions.read")
async def analytics_ai(ctx: Ctx, days: int = 30, project_id: int | None = None) -> dict:
    """Uso e controle da IA: chamadas, tokens, custo estimado, latência, falhas, bloqueios dos guardrails (limite,
    loop, disjuntor), respostas com citação não verificada e loops de agente interrompidos."""
    days = max(1, min(int(days), 365))
    if project_id:
        ctx.require_project(project_id)
    async with connection() as conn:
        args = (days, project_id)
        where = "created_at > now() - make_interval(days => $1) AND ($2::bigint IS NULL OR project_id=$2)"
        tot = await conn.fetchrow(f"""SELECT count(*) calls, count(*) FILTER (WHERE ok) ok, count(*) FILTER (WHERE NOT ok AND blocked IS NULL) errors,
                count(*) FILTER (WHERE blocked IS NOT NULL) blocked, coalesce(sum(tokens_in),0) tin, coalesce(sum(tokens_out),0) tout,
                coalesce(sum(cost_cents),0) cost, percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) p50,
                percentile_cont(0.9) WITHIN GROUP (ORDER BY latency_ms) p90,
                count(*) FILTER (WHERE grounding IS NOT NULL) grounded_checked,
                count(*) FILTER (WHERE jsonb_array_length(coalesce(grounding->'unknown','[]'::jsonb)) > 0) ungrounded,
                count(*) FILTER (WHERE masked) masked, coalesce(sum(saved_tokens),0) saved_tokens,
                count(*) FILTER (WHERE provider='cache') cache_hits FROM ai.calls WHERE {where}""", *args)
        no_ai = await conn.fetchrow("""SELECT count(*) FILTER (WHERE quality->'replay'->>'mode'='deterministic') no_ai,
                count(*) FILTER (WHERE quality->'replay'->>'mode'='signals') signals, count(*) FILTER (WHERE quality->'replay'->>'mode' IN ('deep','full')) deep
                FROM run.case_runs WHERE created_at > now() - make_interval(days => $1) AND ($2::bigint IS NULL OR project_id=$2)""", *args)
        daily = await conn.fetch(f"""SELECT date_trunc('day', created_at)::date d, count(*) calls, count(*) FILTER (WHERE NOT ok AND blocked IS NULL) errors,
                count(*) FILTER (WHERE blocked IS NOT NULL) blocked, coalesce(sum(tokens_in + tokens_out),0) tokens, coalesce(sum(cost_cents),0) cost
                FROM ai.calls WHERE {where} GROUP BY 1 ORDER BY 1""", *args)
        by_task = await conn.fetch(f"""SELECT task, count(*) calls, count(*) FILTER (WHERE ok) ok, coalesce(sum(tokens_in + tokens_out),0) tokens,
                round(avg(latency_ms)) avg_ms, count(*) FILTER (WHERE jsonb_array_length(coalesce(grounding->'unknown','[]'::jsonb)) > 0) ungrounded
                FROM ai.calls WHERE {where} GROUP BY task ORDER BY 2 DESC""", *args)
        by_provider = await conn.fetch(f"""SELECT provider, model, count(*) calls, count(*) FILTER (WHERE ok) ok, coalesce(sum(cost_cents),0) cost,
                round(avg(latency_ms)) avg_ms FROM ai.calls WHERE {where} GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20""", *args)
        blocks = await conn.fetch(f"""SELECT blocked reason, task, count(*) n, max(created_at) last FROM ai.calls WHERE {where} AND blocked IS NOT NULL
                GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20""", *args)
        errors = await conn.fetch(f"""SELECT provider, left(error, 160) error, count(*) n, max(created_at) last FROM ai.calls
                WHERE {where} AND NOT ok AND blocked IS NULL GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 15""", *args)
        loops = await conn.fetchval("""SELECT count(*) FROM agent.actions a JOIN agent.sessions s ON s.id=a.session_id
                WHERE a.kind='loop_detected' AND a.created_at > now() - make_interval(days => $1)""", days) if await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='agent' AND table_name='actions' AND column_name='created_at')") else None
        verdicts = await conn.fetchrow("""SELECT count(*) total, count(*) FILTER (WHERE author='ai') ai, count(*) FILTER (WHERE author='user') human,
                count(*) FILTER (WHERE decision='uncertain') uncertain FROM run.verdicts WHERE created_at > now() - make_interval(days => $1)""", days)
        guard_cfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='ai_guard'") or {}
    t = dict(tot)
    t["success_rate"] = round(t["ok"] / t["calls"], 3) if t["calls"] else None
    t["grounding_rate"] = round(1 - t["ungrounded"] / t["grounded_checked"], 3) if t["grounded_checked"] else None
    return {"totals": t, "daily": rows(daily), "by_task": rows(by_task), "by_provider": rows(by_provider), "blocks": rows(blocks),
            "errors": rows(errors), "agent_loops_stopped": loops, "verdicts": dict(verdicts), "guard": guard_cfg,
            "economy": {**dict(no_ai), "saved_tokens": t["saved_tokens"], "cache_hits": t["cache_hits"]}}


@capability("analytics.layers", permission="executions.read")
async def analytics_layers(ctx: Ctx, project_id: int | None = None, days: int = 30) -> dict:
    """Qualidade por camada ao longo do tempo: segurança, UX, acessibilidade, desempenho, API/backend, JavaScript,
    regressões entre versões e nota da automação."""
    days = max(1, min(int(days), 365))
    if project_id:
        ctx.require_project(project_id)
    scope = ctx.principal.project_scope
    async with connection() as conn:
        daily = await conn.fetch("""
            SELECT date_trunc('day', cr.created_at)::date d, count(*) cases,
                   sum(coalesce((cr.quality->>'console_errors')::int, 0)) js_errors,
                   sum(coalesce((cr.quality->'api'->>'errors_5xx')::int, 0)) api_5xx,
                   sum(coalesce((cr.quality->'api'->>'slow')::int, 0)) api_slow,
                   sum(coalesce((cr.quality->'security'->>'findings')::int, 0)) security,
                   sum(coalesce((cr.quality->'security'->>'high')::int, 0) + coalesce((cr.quality->'security'->>'critical')::int, 0)) security_high,
                   round(avg((cr.quality->'ux'->>'score_avg')::numeric)) ux_score,
                   sum(coalesce((cr.quality->'a11y'->>'violations')::int, (cr.quality->'a11y'->>'total')::int, 0)) a11y,
                   round(avg((cr.quality->'perf'->>'lcp_max_ms')::numeric)) lcp_ms
            FROM run.case_runs cr
            WHERE cr.created_at > now() - make_interval(days => $1) AND ($2::bigint IS NULL OR cr.project_id=$2)
              AND ($3::bigint[] IS NULL OR cr.project_id = ANY($3)) AND cr.status IN ('passed','failed','error')
            GROUP BY 1 ORDER BY 1""", days, project_id, list(scope) if scope is not None else None)
        changes = await conn.fetch("""SELECT c.created_at, (c.summary->>'regressions')::int regressions, (c.summary->>'critical')::int critical,
                    c.summary->>'verdict' verdict, b.label FROM qa.change_reports c JOIN qa.baselines b ON b.id=c.to_id
                    WHERE ($1::bigint IS NULL OR c.project_id=$1) AND c.created_at > now() - make_interval(days => $2)
                    ORDER BY c.created_at""", project_id, days)
        reviews = await conn.fetch("""SELECT created_at, score, title FROM qa.code_reviews WHERE status='done'
                    AND ($1::bigint IS NULL OR project_id=$1) AND created_at > now() - make_interval(days => $2) ORDER BY created_at""",
                                   project_id, days)
        modes = await conn.fetchrow("""SELECT count(*) FILTER (WHERE e.input_mode='human') human_runs, count(*) FILTER (WHERE e.input_mode='fast') fast_runs
                    FROM run.executions e WHERE ($1::bigint IS NULL OR e.project_id=$1) AND e.queued_at > now() - make_interval(days => $2)""",
                                    project_id, days)
        economy = await conn.fetchrow("""SELECT count(*) FILTER (WHERE cr.quality->'replay'->>'mode'='deterministic') no_ai,
                    count(*) FILTER (WHERE cr.quality->'replay'->>'mode'='signals') signals_ai,
                    count(*) FILTER (WHERE cr.quality->'replay'->>'mode' IN ('deep','full')) deep_ai,
                    count(*) FILTER (WHERE cr.quality->'replay'->>'level'='suspect') suspect
                    FROM run.case_runs cr WHERE cr.created_at > now() - make_interval(days => $2) AND ($1::bigint IS NULL OR cr.project_id=$1)""",
                                     project_id, days)
    return {"daily": rows(daily), "changes": rows(changes), "reviews": rows(reviews), "modes": dict(modes), "economy": dict(economy)}
