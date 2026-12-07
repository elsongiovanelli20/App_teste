"""Relatórios e exportação: consultas filtradas por período, projeto, plano, status, máquina etc.
Formatos: CSV (Excel abre direto), XLSX (openpyxl, MIT), JSON e HTML (imprimível em PDF pelo navegador)."""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timedelta, timezone
from html import escape

from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError
from testpilot.db.pool import connection, rows

# kind → (título, permissão, SQL com filtros nomeados, colunas)
REPORTS: dict[str, dict] = {
    "executions": {"title": "Execuções", "perm": "executions.read", "sql": """
        SELECT e.code execucao, p.key projeto, pl.name plano, v.label versao, e.mode modo, e.trigger gatilho, e.build_label build, e.status,
               (e.summary->>'total')::int casos, (e.summary->>'passed')::int passou, (e.summary->>'failed')::int falhou,
               (e.summary->>'regression')::int regressao, (e.summary->>'blocked')::int bloqueado,
               round(extract(epoch FROM e.finished_at - e.started_at))::int duracao_s, e.started_at inicio, e.finished_at fim
        FROM run.executions e JOIN core.projects p ON p.id=e.project_id LEFT JOIN plan.plans pl ON pl.id=e.plan_id LEFT JOIN plan.versions v ON v.id=e.version_id
        WHERE e.queued_at >= $1 AND e.queued_at < $2 AND ($3::bigint IS NULL OR e.project_id=$3) AND ($4::bigint IS NULL OR e.plan_id=$4)
          AND ($5::text IS NULL OR e.status=$5) ORDER BY e.queued_at DESC LIMIT $6"""},
    "cases": {"title": "Casos executados", "perm": "executions.read", "sql": """
        SELECT e.code execucao, p.key projeto, pl.name plano, cr.case_code caso, c.title titulo, cr.status, cr.regression regressao,
               cr.autocorrected autocorrigido, cr.attempt tentativa, m.code maquina, cr.duration_ms duracao_ms, cr.error->>'message' erro,
               (SELECT decision FROM run.verdicts vd WHERE vd.case_run_id=cr.id ORDER BY created_at DESC, id DESC LIMIT 1) parecer,
               cr.started_at inicio
        FROM run.case_runs cr JOIN run.executions e ON e.id=cr.execution_id JOIN core.projects p ON p.id=cr.project_id
        LEFT JOIN plan.plans pl ON pl.id=e.plan_id LEFT JOIN plan.cases c ON c.id=cr.case_id LEFT JOIN run.machines m ON m.id=cr.machine_id
        WHERE cr.created_at >= $1 AND cr.created_at < $2 AND ($3::bigint IS NULL OR cr.project_id=$3) AND ($4::bigint IS NULL OR e.plan_id=$4)
          AND ($5::text IS NULL OR cr.status=$5) ORDER BY cr.created_at DESC LIMIT $6"""},
    "verdicts": {"title": "Pareceres e contestações", "perm": "executions.read", "sql": """
        SELECT e.code execucao, p.key projeto, v.case_code caso, v.author autor, u.display_name usuario, v.decision decisao, v.confidence confianca,
               v.rationale motivo, v.created_at quando
        FROM run.verdicts v JOIN run.executions e ON e.id=v.execution_id JOIN core.projects p ON p.id=e.project_id LEFT JOIN sec.users u ON u.id=v.user_id
        WHERE v.created_at >= $1 AND v.created_at < $2 AND ($3::bigint IS NULL OR e.project_id=$3) AND ($4::bigint IS NULL OR e.plan_id=$4)
          AND ($5::text IS NULL OR v.decision=$5) ORDER BY v.created_at DESC LIMIT $6"""},
    "gates": {"title": "Validação de entregas", "perm": "executions.read", "sql": """
        SELECT p.key projeto, g.ref_kind tipo, g.ref_key referencia, g.verdict veredito, e.code execucao, g.created_at quando,
               (SELECT string_agg(c->>'label' || ': ' || (c->>'status'), '; ') FROM jsonb_array_elements(g.criteria) c WHERE c ? 'label') criterios
        FROM run.quality_gates g JOIN core.projects p ON p.id=g.project_id LEFT JOIN run.executions e ON e.id=g.execution_id
        WHERE g.created_at >= $1 AND g.created_at < $2 AND ($3::bigint IS NULL OR g.project_id=$3) AND ($4::bigint IS NULL OR e.plan_id=$4)
          AND ($5::text IS NULL OR g.verdict=$5) ORDER BY g.created_at DESC LIMIT $6"""},
    "logs": {"title": "Logs", "perm": "observability.read", "module": "observability", "sql": """
        SELECT l.ts quando, CASE l.level WHEN 10 THEN 'DEBUG' WHEN 20 THEN 'INFO' WHEN 30 THEN 'AVISO' ELSE 'ERRO' END nivel, l.component componente,
               e.code execucao, m.code maquina, l.message mensagem
        FROM obs.logs l LEFT JOIN run.executions e ON e.id=l.execution_id LEFT JOIN run.machines m ON m.id=l.machine_id
        WHERE l.ts >= $1 AND l.ts < $2 AND ($3::bigint IS NULL OR e.project_id=$3) AND ($4::bigint IS NULL OR e.plan_id=$4)
          AND ($5::text IS NULL OR l.component=$5) ORDER BY l.ts DESC LIMIT $6"""},
    "machine_metrics": {"title": "Telemetria das máquinas", "perm": "observability.read", "module": "observability", "sql": """
        SELECT m.code maquina, date_trunc('minute', x.ts) minuto, round(avg(x.cpu)::numeric,1) cpu, round(avg(x.ram)::numeric,1) ram,
               round(avg(x.gpu)::numeric,1) gpu, round(avg(x.disk)::numeric,1) disco, round(avg(x.net_kbps)::numeric,1) rede_kbps,
               round(max(x.temp_c)::numeric,1) temp_max, max(x.active_slots) testes_ativos
        FROM obs.machine_metrics x JOIN run.machines m ON m.id=x.machine_id
        WHERE x.ts >= $1 AND x.ts < $2 AND ($3::bigint IS NULL OR true) AND ($4::bigint IS NULL OR true) AND ($5::text IS NULL OR m.code=$5)
        GROUP BY m.code, 2 ORDER BY 2 DESC, 1 LIMIT $6"""},
    "ai_calls": {"title": "Uso de IA", "perm": "observability.read", "module": "observability", "sql": """
        SELECT c.created_at quando, c.provider provedor, c.model modelo, c.task tarefa, p.key projeto, c.tokens_in, c.tokens_out,
               round(c.cost_cents/100.0, 2) custo_reais, c.latency_ms, c.ok, c.masked mascarado, c.error erro
        FROM ai.calls c LEFT JOIN core.projects p ON p.id=c.project_id
        WHERE c.created_at >= $1 AND c.created_at < $2 AND ($3::bigint IS NULL OR c.project_id=$3) AND ($4::bigint IS NULL OR true)
          AND ($5::text IS NULL OR c.provider=$5) ORDER BY c.created_at DESC LIMIT $6"""},
    "alerts": {"title": "Alertas", "perm": "observability.read", "module": "observability", "sql": """
        SELECT a.opened_at aberto, a.resolved_at resolvido, r.severity severidade, a.rule_code regra, a.title titulo, a.status
        FROM obs.alerts a JOIN obs.alert_rules r ON r.code=a.rule_code
        WHERE a.opened_at >= $1 AND a.opened_at < $2 AND ($3::bigint IS NULL OR true) AND ($4::bigint IS NULL OR true)
          AND ($5::text IS NULL OR a.status=$5) ORDER BY a.opened_at DESC LIMIT $6"""},
    "flaky": {"title": "Testes instáveis", "perm": "observability.read", "module": "observability", "sql": """
        SELECT p.key projeto, f.case_code caso, f.failures falhas, f.runs execucoes
        FROM run.mv_flaky_cases f JOIN core.projects p ON p.id=f.project_id
        WHERE $1::timestamptz IS NOT NULL AND $2::timestamptz IS NOT NULL AND ($3::bigint IS NULL OR f.project_id=$3) AND ($4::bigint IS NULL OR true)
          AND ($5::text IS NULL OR true) ORDER BY f.failures DESC LIMIT $6"""},
    "schedules": {"title": "Agendamentos", "perm": "schedules.read", "module": "scheduler", "sql": """
        SELECT s.name nome, p.key projeto, s.trigger_kind gatilho, s.cron, s.mode modo, s.priority prioridade, s.origin origem, s.enabled ativo,
               s.next_run_at proxima, s.last_run_at ultima
        FROM sched.schedules s LEFT JOIN core.projects p ON p.id=s.project_id
        WHERE s.created_at < $2 AND $1::timestamptz IS NOT NULL AND ($3::bigint IS NULL OR s.project_id=$3) AND ($4::bigint IS NULL OR s.plan_id=$4)
          AND ($5::text IS NULL OR s.trigger_kind=$5) ORDER BY s.next_run_at NULLS LAST LIMIT $6"""},
    "audit": {"title": "Auditoria", "perm": "audit.read", "sql": """
        SELECT a.ts quando, a.actor_kind tipo_ator, a.actor_id ator, a.action acao, a.target_kind alvo, a.target_id alvo_id, host(a.ip) ip,
               a.details::text detalhes
        FROM audit.events a
        WHERE a.ts >= $1 AND a.ts < $2 AND ($3::bigint IS NULL OR a.project_id=$3) AND ($4::bigint IS NULL OR true)
          AND ($5::text IS NULL OR a.action LIKE $5 || '%') ORDER BY a.ts DESC LIMIT $6"""},
}


def _period(date_from: str | None, date_to: str | None, last_days: int | None) -> tuple[datetime, datetime]:
    """Datas do filtro são dias do calendário local do servidor (ex.: Brasília), não dias UTC."""
    local = datetime.now().astimezone().tzinfo
    now = datetime.now(timezone.utc)
    to = (datetime.combine(date.fromisoformat(date_to), datetime.min.time(), local) + timedelta(days=1)).astimezone(timezone.utc) \
        if date_to else now + timedelta(minutes=1)
    if date_from:
        fr = datetime.combine(date.fromisoformat(date_from), datetime.min.time(), local).astimezone(timezone.utc)
    else:
        fr = to - timedelta(days=last_days or 30)
    if fr >= to:
        raise AppError("bad_period", "A data inicial precisa ser anterior à final")
    return fr, to


async def run_report(ctx: Ctx, kind: str, *, date_from: str | None = None, date_to: str | None = None, last_days: int | None = 30,
                     project_id: int | None = None, plan_id: int | None = None, filter_value: str | None = None, limit: int = 50000) -> dict:
    from testpilot.licensing.manager import license_manager
    rep = REPORTS.get(kind)
    if not rep:
        raise AppError("bad_report", f"Relatório desconhecido. Use: {', '.join(REPORTS)}")
    ctx.require(rep["perm"])
    if rep.get("module"):
        license_manager.ensure_module(rep["module"])
    ctx.require_project(project_id)
    fr, to = _period(date_from, date_to, last_days)
    async with connection() as conn:
        data = rows(await conn.fetch(rep["sql"], fr, to, project_id, plan_id, filter_value or None, min(limit, 200000)))
    scope = ctx.principal.project_scope
    if scope is not None and data and "projeto" in data[0]:
        async with connection() as conn:
            keys = {r["key"] for r in await conn.fetch("SELECT key FROM core.projects WHERE id = ANY($1)", list(scope))}
        data = [r for r in data if r.get("projeto") in keys]
    return {"kind": kind, "title": rep["title"], "from": fr.isoformat(), "to": to.isoformat(), "rows": data,
            "columns": list(data[0].keys()) if data else [], "count": len(data)}


@capability("reports.list")
async def reports_list(ctx: Ctx) -> list[dict]:
    """Relatórios disponíveis para exportação."""
    return [{"kind": k, "title": v["title"], "allowed": ctx.principal.can(v["perm"])} for k, v in REPORTS.items()]


@capability("reports.query", permission="executions.read")
async def reports_query(ctx: Ctx, kind: str, date_from: str | None = None, date_to: str | None = None, last_days: int | None = 30,
                        project_id: int | None = None, plan_id: int | None = None, filter_value: str | None = None, limit: int = 500) -> dict:
    """Consulta um relatório (pré-visualização) com filtros de período (AAAA-MM-DD), projeto, plano e um filtro extra
    (status, componente, provedor, máquina ou prefixo da ação, conforme o relatório)."""
    return await run_report(ctx, kind, date_from=date_from, date_to=date_to, last_days=last_days, project_id=project_id,
                            plan_id=plan_id, filter_value=filter_value, limit=limit)


def _cell(v):
    if isinstance(v, datetime):
        return v.astimezone(timezone(timedelta(hours=-3))).strftime("%d/%m/%Y %H:%M:%S")
    if isinstance(v, bool):
        return "sim" if v else "não"
    if v is None:
        return ""
    return v if isinstance(v, (int, float)) else str(v)


def render(rep: dict, fmt: str) -> tuple[bytes, str, str]:
    name = f"testpilot_{rep['kind']}_{rep['from'][:10]}_{rep['to'][:10]}"
    cols = rep["columns"]
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")   # ; para o Excel em português abrir direto
        w.writerow(cols)
        for r in rep["rows"]:
            w.writerow([_cell(r[c]) for c in cols])
        return ("﻿" + buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8", name + ".csv"
    if fmt == "json":
        return json.dumps(rep, default=str, ensure_ascii=False, indent=1).encode(), "application/json", name + ".json"
    if fmt == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font
        wb = Workbook()
        ws = wb.active
        ws.title = rep["title"][:31]
        ws.append(cols)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rep["rows"]:
            ws.append([_cell(r[c]) for c in cols])
        ws.freeze_panes = "A2"
        for i, c in enumerate(cols, 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = min(60, max(10, len(c) + 4))
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", name + ".xlsx"
    if fmt == "html":
        head = "".join(f"<th>{escape(c)}</th>" for c in cols)
        body = "".join("<tr>" + "".join(f"<td>{escape(str(_cell(r[c])))}</td>" for c in cols) + "</tr>" for r in rep["rows"])
        html = (f"<!doctype html><html lang='pt-BR'><meta charset='utf-8'><title>{escape(rep['title'])}</title>"
                "<style>body{font-family:Segoe UI,Arial;margin:24px;font-size:12px}table{border-collapse:collapse;width:100%}"
                "th,td{border-bottom:1px solid #ddd;padding:5px 8px;text-align:left;vertical-align:top}th{background:#f1f5f9}"
                "@media print{button{display:none}}</style><button onclick='print()'>Imprimir / salvar em PDF</button>"
                f"<h1>{escape(rep['title'])}</h1><p>Período: {rep['from'][:10]} a {rep['to'][:10]} · {rep['count']} registros · "
                f"gerado em {datetime.now():%d/%m/%Y %H:%M}</p><table><tr>{head}</tr>{body}</table></html>")
        return html.encode(), "text/html; charset=utf-8", name + ".html"
    raise AppError("bad_format", "Formato: csv, xlsx, json ou html")
