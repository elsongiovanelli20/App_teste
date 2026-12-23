"""Evidências: visão completa do caso (linha do tempo dos passos com tela, alvo, console, rede, acessibilidade e
desempenho), galeria, diff visual contra a baseline, documento de evidência para impressão/PDF e pacote com manifesto
SHA-256 (cadeia de custódia). Os arquivos são servidos por links assinados de curta duração: dá para usar em <img>,
<video> e no Trace Viewer do Playwright sem expor o token da sessão.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import io
import json
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from testpilot.config import get_settings
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import Forbidden, NotFound
from testpilot.db.pool import connection, row, rows

LINK_TTL = 60 * 60          # 1 h: cobre uma sessão de análise; o link vale para um único arquivo
IMG_KINDS = {"screenshot", "diff"}
KIND_LABEL = {"screenshot": "Tela", "video": "Vídeo", "trace": "Trace (passo a passo com DOM e rede)", "log": "Log", "har": "HAR",
              "dom": "HTML da tela", "json": "Dados", "a11y": "Acessibilidade", "perf": "Desempenho", "network": "Rede",
              "console": "Console", "diff": "Diff visual", "report": "Relatório", "other": "Arquivo",
              "api": "API observada (backend)", "security": "Segurança", "ux": "Usabilidade (UI/UX)"}


# ---------- links assinados ----------
def _key() -> bytes:
    s = get_settings().jwt_secret or "dev-secret"
    return hashlib.sha256(b"evidence-link:" + s.encode()).digest()


def sign_path(path: str, ttl: int = LINK_TTL) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"p": path, "e": int(time.time()) + ttl}, separators=(",", ":")).encode()).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(hmac.new(_key(), body.encode(), hashlib.sha256).digest()[:18]).decode().rstrip("=")
    return f"{body}.{sig}"


def verify_token(token: str) -> str:
    try:
        body, sig = token.split(".", 1)
        good = base64.urlsafe_b64encode(hmac.new(_key(), body.encode(), hashlib.sha256).digest()[:18]).decode().rstrip("=")
        if not hmac.compare_digest(sig, good):
            raise ValueError
        d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except Exception:  # noqa: BLE001
        raise Forbidden("bad_link", "Link de evidência inválido") from None
    if d["e"] < time.time():
        raise Forbidden("link_expired", "Link de evidência expirado: abra a evidência de novo")
    return d["p"]


def link(path: str | None) -> str | None:
    if not path:
        return None
    return f"/api/ev/{sign_path(path)}/{Path(path).name}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------- visão do caso ----------
async def _case_row(conn, case_run_id: int):
    cr = row(await conn.fetchrow(
        """SELECT cr.*, e.code execution_code, e.status execution_status, e.build_label, e.root_path, e.baseline_id, e.trigger,
                  e.mode execution_mode, p.key project_key, p.name project_name, c.title, c.expected, c.preconditions, c.priority,
                  c.traceability, m.code machine, m.hostname machine_host, pl.name plan_name, v.label plan_version,
                  fs.title failure_title, fs.id failure_signature, fs.defect_key, fs.defect_url, b.code baseline_code
           FROM run.case_runs cr JOIN run.executions e ON e.id=cr.execution_id JOIN core.projects p ON p.id=cr.project_id
           LEFT JOIN plan.cases c ON c.id=cr.case_id LEFT JOIN run.machines m ON m.id=cr.machine_id
           LEFT JOIN plan.plans pl ON pl.id=e.plan_id LEFT JOIN plan.versions v ON v.id=e.version_id
           LEFT JOIN run.failure_signatures fs ON fs.id=cr.failure_signature_id LEFT JOIN run.executions b ON b.id=e.baseline_id
           WHERE cr.id=$1""", case_run_id))
    if not cr:
        raise NotFound("case_run_not_found", "Caso não encontrado")
    return cr


async def case_evidence(conn, case_run_id: int, *, with_links: bool = True) -> dict:
    cr = await _case_row(conn, case_run_id)
    evs = rows(await conn.fetch("SELECT id, kind, path, size_bytes, encode(sha256, 'hex') sha256, created_at FROM run.evidences "
                                "WHERE case_run_id=$1 ORDER BY id", case_run_id))
    by_name = {Path(e["path"]).name: e for e in evs}
    steps = rows(await conn.fetch("SELECT ord, name, status, duration_ms, locator_used, screenshot, message, details, created_at "
                                  "FROM run.step_runs WHERE case_run_id=$1 ORDER BY ord, id", case_run_id))
    plan_steps = {}
    if cr.get("case_id"):
        plan_steps = {r["ord"]: r for r in await conn.fetch("SELECT ord, action, expected FROM plan.steps WHERE case_id=$1", cr["case_id"])}
    for st in steps:
        d = st.get("details") or {}
        ev = by_name.get(Path(st["screenshot"]).name) if st.get("screenshot") else None
        st["shot"] = ev["path"] if ev else None
        st["full_page"] = by_name.get(d.get("full_page") or "", {}).get("path")
        st["dom"] = by_name.get(d.get("dom") or "", {}).get("path")
        ps = plan_steps.get(st["ord"])
        st["expected"] = ps["expected"] if ps else None
        vis = d.get("visual") or {}
        if with_links:
            st["shot_url"] = link(st["shot"])
            st["full_page_url"] = link(st["full_page"])
            st["dom_url"] = link(st["dom"])
            if vis:
                vis["diff_url"] = link(vis.get("diff_path"))
                vis["baseline_url"] = link(vis.get("baseline_path"))
    for e in evs:
        e["label"] = KIND_LABEL.get(e["kind"], e["kind"])
        e["name"] = Path(e["path"]).name
        if with_links:
            e["url"] = link(e["path"])
    trace = next((e for e in evs if e["kind"] == "trace"), None)
    video = next((e for e in evs if e["kind"] == "video"), None)
    a11y = _read_json(next((e["path"] for e in evs if e["kind"] == "a11y"), None))
    perf = _read_json(next((e["path"] for e in evs if e["kind"] == "perf"), None))
    security = _read_json(next((e["path"] for e in evs if e["kind"] == "security"), None))
    api = _read_json(next((e["path"] for e in evs if e["kind"] == "api"), None))
    screens = _read_json(next((e["path"] for e in evs if e["path"].endswith("telas.json")), None))
    verdict = row(await conn.fetchrow("SELECT decision, author, confidence, rationale, created_at FROM run.verdicts "
                                      "WHERE case_run_id=$1 ORDER BY created_at DESC LIMIT 1", case_run_id))
    attempts = rows(await conn.fetch("SELECT id, attempt, status, duration_ms, finished_at FROM run.case_runs "
                                     "WHERE execution_id=$1 AND case_code=$2 ORDER BY attempt, id", cr["execution_id"], cr["case_code"]))
    cr.pop("root_path", None)
    return {"case": cr, "steps": steps, "evidences": evs, "verdict": verdict, "attempts": attempts,
            "a11y": a11y, "perf": perf, "quality": cr.get("quality") or {}, "security": security, "api": api, "screens": screens,
            "trace_url": link(trace["path"]) if trace and with_links else None,
            "video_url": link(video["path"]) if video and with_links else None,
            "integrity": {"files": len(evs), "hashed": sum(1 for e in evs if e.get("sha256")),
                          "total_bytes": sum(e.get("size_bytes") or 0 for e in evs)}}


def _read_json(path: str | None):
    if not path:
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


@capability("evidence.case", permission="executions.read")
async def evidence_case(ctx: Ctx, case_run_id: int) -> dict:
    """Evidências completas de um caso executado: passos com tela, elemento alvo, console, rede, acessibilidade,
    desempenho, diff visual contra a baseline, trace, vídeo, parecer e integridade (SHA-256)."""
    async with connection() as conn:
        pid = await conn.fetchval("SELECT project_id FROM run.case_runs WHERE id=$1", case_run_id)
        if pid is None:
            raise NotFound("case_run_not_found", "Caso não encontrado")
        ctx.require_project(pid)
        return await case_evidence(conn, case_run_id)


@capability("evidence.list", permission="executions.read")
async def evidence_list(ctx: Ctx, project_id: int | None = None, status: str | None = None, days: int = 14,
                        query: str | None = None, only_issues: bool = False, limit: int = 60) -> list[dict]:
    """Galeria de evidências: casos executados recentes com miniatura da última tela, contagem por tipo e resumo de qualidade.
    only_issues=True mostra só casos com falha, erro de console, HTTP 5xx, violação de acessibilidade grave ou mudança visual."""
    scope = ctx.principal.project_scope
    if project_id is not None:
        ctx.require_project(project_id)
    async with connection() as conn:
        rs = rows(await conn.fetch(
            """SELECT cr.id, cr.case_code, c.title, cr.status, cr.regression, cr.attempt, cr.duration_ms, cr.finished_at, cr.quality,
                      e.id execution_id, e.code execution_code, e.build_label, p.key project_key, p.name project_name,
                      (SELECT path FROM run.evidences ev WHERE ev.case_run_id=cr.id AND ev.kind='screenshot' ORDER BY ev.id DESC LIMIT 1) thumb,
                      (SELECT json_object_agg(kind, n) FROM (SELECT kind, count(*) n FROM run.evidences ev WHERE ev.case_run_id=cr.id GROUP BY kind) k) kinds,
                      (SELECT count(*) FROM run.step_runs s WHERE s.case_run_id=cr.id) steps
               FROM run.case_runs cr JOIN run.executions e ON e.id=cr.execution_id JOIN core.projects p ON p.id=cr.project_id
               LEFT JOIN plan.cases c ON c.id=cr.case_id
               WHERE cr.finished_at > now() - make_interval(days => $1)
                 AND ($2::bigint IS NULL OR cr.project_id=$2) AND ($3::text IS NULL OR cr.status=$3)
                 AND ($4::bigint[] IS NULL OR cr.project_id = ANY($4))
                 AND ($5::text IS NULL OR cr.case_code ILIKE '%'||$5||'%' OR c.title ILIKE '%'||$5||'%' OR e.code ILIKE '%'||$5||'%')
                 AND (NOT $6 OR cr.status IN ('failed','error') OR cr.regression
                      OR coalesce((cr.quality->>'console_errors')::int, 0) > 0 OR coalesce((cr.quality->>'http_errors')::int, 0) > 0
                      OR coalesce((cr.quality->'a11y'->>'critical')::int, 0) + coalesce((cr.quality->'a11y'->>'serious')::int, 0) > 0
                      OR coalesce((cr.quality->'visual'->>'changed')::int, 0) > 0)
               ORDER BY cr.finished_at DESC LIMIT $7""",
            max(1, min(days, 365)), project_id, status, list(scope) if scope is not None else None, query or None, only_issues,
            max(1, min(limit, 300))))
    for r in rs:
        r["thumb_url"] = link(r.pop("thumb"))
        r["kinds"] = r["kinds"] or {}
    return rs


# ---------- diff visual contra a baseline ----------
async def visual_diff_execution(execution_id: int) -> dict:
    """Compara cada tela desta execução com a mesma tela (caso + passo) da baseline. Grava a imagem de diferença
    (kind=diff), a fração de pixels alterados em step_runs.details.visual e o resumo em case_runs.quality.visual."""
    try:
        from PIL import Image, ImageChops
    except Exception:  # noqa: BLE001
        return {"skipped": "Pillow não instalado no servidor"}
    async with connection() as conn:
        e = await conn.fetchrow("SELECT id, baseline_id FROM run.executions WHERE id=$1", execution_id)
        cfg = await conn.fetchval("SELECT value FROM core.settings WHERE key='evidence'") or {}
        if not e or not e["baseline_id"] or cfg.get("visual_diff") is False:
            return {"skipped": "sem baseline ou diff visual desligado"}
        threshold = float(cfg.get("visual_threshold") or 0.01)
        cases = await conn.fetch("SELECT id, case_code, quality FROM run.case_runs WHERE execution_id=$1 AND status <> 'running'", execution_id)
        compared = changed = 0
        for c in cases:
            b = await conn.fetchval("SELECT id FROM run.case_runs WHERE execution_id=$1 AND case_code=$2 ORDER BY attempt DESC, id DESC LIMIT 1",
                                    e["baseline_id"], c["case_code"])
            if not b:
                continue
            cur = await case_evidence(conn, c["id"], with_links=False)
            base = await case_evidence(conn, b, with_links=False)
            base_by = {(s["ord"], s["name"]): s for s in base["steps"] if s.get("shot")}
            case_changed, case_cmp, worst = 0, 0, 0.0
            for st in cur["steps"]:
                bs = base_by.get((st["ord"], st["name"]))
                if not st.get("shot") or not bs:
                    continue
                try:
                    ratio, diff_img = _diff(Image, ImageChops, Path(st["shot"]), Path(bs["shot"]))
                except Exception:  # noqa: BLE001
                    continue
                case_cmp += 1
                vis = {"ratio": round(ratio, 5), "baseline_path": bs["shot"], "baseline_case_run_id": b, "changed": ratio > threshold}
                if ratio > threshold and diff_img is not None:
                    dp = Path(st["shot"]).with_name(Path(st["shot"]).stem + "_diff.png")
                    diff_img.save(dp)
                    vis["diff_path"] = str(dp)
                    await conn.execute("INSERT INTO run.evidences (case_run_id, execution_id, kind, path, size_bytes, sha256) "
                                       "VALUES ($1,$2,'diff',$3,$4,$5)", c["id"], execution_id, str(dp), dp.stat().st_size,
                                       bytes.fromhex(sha256_file(dp)))
                    case_changed += 1
                worst = max(worst, ratio)
                await conn.execute("UPDATE run.step_runs SET details = details || jsonb_build_object('visual', $3::jsonb) "
                                   "WHERE case_run_id=$1 AND ord=$2", c["id"], st["ord"], vis)
            if case_cmp:
                compared += case_cmp
                changed += case_changed
                await conn.execute("UPDATE run.case_runs SET quality = quality || jsonb_build_object('visual', $2::jsonb) WHERE id=$1",
                                   c["id"], {"compared": case_cmp, "changed": case_changed, "max_ratio": round(worst, 5)})
    return {"compared": compared, "changed": changed}


def _diff(Image, ImageChops, cur: Path, base: Path):
    """Fração de pixels que mudaram (tolerância a antisserrilhado) e imagem: base esmaecida com as mudanças em magenta."""
    a = Image.open(cur).convert("RGB")
    b = Image.open(base).convert("RGB")
    if a.size != b.size:
        b = b.resize(a.size)
    d = ImageChops.difference(a, b).convert("L")
    mask = d.point(lambda v: 255 if v > 32 else 0)
    hist = mask.histogram()
    ratio = hist[255] / float(a.size[0] * a.size[1])
    if not hist[255]:
        return 0.0, None
    faded = Image.blend(b, Image.new("RGB", b.size, (255, 255, 255)), 0.65)
    hot = Image.new("RGB", a.size, (236, 72, 153))
    faded.paste(hot, (0, 0), mask)
    return ratio, faded


# ---------- documento de evidência e pacote ----------
def _img_data(path: str | None, max_bytes: int = 3_000_000) -> str | None:
    if not path:
        return None
    p = Path(path)
    try:
        if p.stat().st_size > max_bytes:
            return None
        return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()
    except OSError:
        return None


STATUS_PT = {"passed": "Passou", "failed": "Falhou", "error": "Erro", "skipped": "Pulado", "blocked": "Bloqueado",
             "aborted": "Interrompido", "running": "Em execução", "queued": "Na fila", "waiting_human": "Aguardando pessoa"}


def render_document(d: dict, generated_by: str) -> str:
    """Documento de evidência do caso (HTML autocontido, pronto para imprimir ou salvar em PDF)."""
    c = d["case"]
    esc = lambda v: html.escape(str(v)) if v is not None else "—"   # noqa: E731
    now = datetime.now(timezone.utc).astimezone().strftime("%d/%m/%Y %H:%M")
    q = d.get("quality") or {}
    st_cls = {"passed": "ok", "failed": "bad", "error": "bad"}.get(c["status"], "nt")
    parts = [f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Evidência {esc(c['case_code'])} · {esc(c['execution_code'])}</title>
<style>
:root{{--ink:#0f172a;--mut:#64748b;--line:#e2e8f0;--ok:#15803d;--bad:#b91c1c;--acc:#4f46e5}}
*{{box-sizing:border-box}}body{{font:13px/1.5 "Segoe UI",system-ui,sans-serif;color:var(--ink);margin:0;padding:32px 40px;background:#fff}}
h1{{font-size:22px;margin:0 0 4px}}h2{{font-size:15px;margin:28px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--line)}}
.mut{{color:var(--mut)}}.grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:8px 20px;margin-top:14px}}
.grid div b{{display:block;font-size:11px;color:var(--mut);font-weight:600;text-transform:uppercase;letter-spacing:.04em}}
.pill{{display:inline-block;padding:2px 10px;border-radius:99px;font-weight:600;font-size:12px}}
.pill.ok{{background:#dcfce7;color:var(--ok)}}.pill.bad{{background:#fee2e2;color:var(--bad)}}.pill.nt{{background:#f1f5f9;color:#334155}}
.step{{border:1px solid var(--line);border-radius:10px;padding:14px;margin:12px 0;page-break-inside:avoid}}
.step h3{{margin:0 0 6px;font-size:14px;display:flex;gap:8px;align-items:center}}
.shot{{position:relative;margin-top:10px;border:1px solid var(--line);border-radius:6px;overflow:hidden}}.shot img{{display:block;width:100%}}
.box{{position:absolute;border:3px solid #f43f5e;border-radius:4px;box-shadow:0 0 0 9999px rgba(15,23,42,.06)}}
table{{border-collapse:collapse;width:100%;font-size:12px}}td,th{{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left;vertical-align:top}}
th{{color:var(--mut);font-weight:600}}.mono{{font-family:Consolas,monospace;font-size:11px;word-break:break-all}}
.err{{color:var(--bad)}}.foot{{margin-top:30px;color:var(--mut);font-size:11px}}
@media print{{body{{padding:0}}.step{{break-inside:avoid}}}}
</style></head><body>
<div class="mut">{esc(c['project_name'])} · {esc(c['plan_name'])} {esc(c['plan_version'])}</div>
<h1>{esc(c['case_code'])} · {esc(c['title'])}</h1>
<span class="pill {st_cls}">{STATUS_PT.get(c['status'], c['status'])}</span>{' <span class="pill bad">regressão</span>' if c.get('regression') else ''}
<div class="grid">
<div><b>Execução</b>{esc(c['execution_code'])}</div><div><b>Build</b>{esc(c['build_label'])}</div>
<div><b>Tentativa</b>{esc(c['attempt'])}</div><div><b>Duração</b>{esc(round((c.get('duration_ms') or 0) / 1000, 1))} s</div>
<div><b>Início</b>{esc(_fmt(c.get('started_at')))}</div><div><b>Fim</b>{esc(_fmt(c.get('finished_at')))}</div>
<div><b>Máquina</b>{esc(c['machine'])} {esc(c.get('machine_host') or '')}</div><div><b>Baseline</b>{esc(c.get('baseline_code'))}</div>
</div>"""]
    if c.get("preconditions"):
        parts.append(f"<h2>Pré-condições</h2><p>{esc(c['preconditions'])}</p>")
    if c.get("expected"):
        parts.append(f"<h2>Resultado esperado</h2><p>{esc(c['expected'])}</p>")
    if (c.get("error") or {}).get("message"):
        parts.append(f"<h2>Resultado obtido</h2><p class='err'>{esc(c['error']['message'])}</p>")
    if d.get("verdict"):
        v = d["verdict"]
        parts.append(f"<h2>Parecer</h2><p><b>{esc(v['decision'])}</b> ({esc(v['author'])}, confiança {esc(v.get('confidence'))}) — {esc(v.get('rationale'))}</p>")
    qa = q.get("a11y") or {}
    pf = q.get("perf") or {}
    parts.append("<h2>Qualidade observada</h2><table><tr><th>Console</th><th>Rede</th><th>Acessibilidade (WCAG 2.2 AA)</th><th>Desempenho</th><th>Visual</th></tr><tr>"
                 f"<td>{q.get('console_errors', 0)} erro(s), {q.get('console_warnings', 0)} aviso(s)</td>"
                 f"<td>{q.get('http_errors', 0)} HTTP 5xx, {q.get('http_client_errors', 0)} HTTP 4xx, {q.get('network_failures', 0)} falha(s)</td>"
                 f"<td>{qa.get('total', '—')} regra(s) violada(s): {qa.get('critical', 0)} crítica(s), {qa.get('serious', 0)} grave(s)</td>"
                 f"<td>LCP máx. {pf.get('lcp_max_ms', '—')} ms · CLS máx. {pf.get('cls_max', '—')}</td>"
                 f"<td>{(q.get('visual') or {}).get('changed', '—')} tela(s) mudaram</td></tr></table>")
    parts.append("<h2>Passos executados</h2>")
    for s in d["steps"]:
        det = s.get("details") or {}
        cls = {"passed": "ok", "failed": "bad"}.get(s["status"], "nt")
        img = _img_data(s.get("shot"))
        box = ""
        vp = det.get("viewport") or {}
        b = det.get("box")
        if img and b and vp.get("w") and vp.get("h"):
            box = (f'<div class="box" style="left:{b["x"] / vp["w"] * 100:.2f}%;top:{b["y"] / vp["h"] * 100:.2f}%;'
                   f'width:{b["width"] / vp["w"] * 100:.2f}%;height:{b["height"] / vp["h"] * 100:.2f}%"></div>')
        parts.append(f"""<div class="step"><h3><span class="pill {cls}">{STATUS_PT.get(s['status'], s['status'])}</span>{esc(s['ord'])}. {esc(s['name'])}</h3>
<div class="mut">{esc(_fmt(s.get('created_at')))} · {esc(s.get('duration_ms'))} ms · localizado por {esc(s.get('locator_used'))} · <span class="mono">{esc(det.get('url'))}</span></div>""")
        if s.get("expected"):
            parts.append(f"<div><b>Esperado:</b> {esc(s['expected'])}</div>")
        if s.get("message"):
            parts.append(f"<div class='err'><b>Obtido:</b> {esc(s['message'])}</div>")
        for item in (det.get("console") or [])[:5]:
            parts.append(f"<div class='mono err'>console {esc(item['type'])}: {esc(item['text'][:300])}</div>")
        for item in (det.get("network") or [])[:5]:
            parts.append(f"<div class='mono err'>{esc(item['method'])} {esc(item['url'][:160])} → {esc(item.get('status') or item.get('error'))}</div>")
        if img:
            parts.append(f'<div class="shot"><img src="{img}" alt="Tela do passo {esc(s["ord"])}">{box}</div>')
        parts.append("</div>")
    parts.append("<h2>Integridade dos arquivos (SHA-256)</h2><table><tr><th>Arquivo</th><th>Tipo</th><th>Tamanho</th><th>SHA-256</th></tr>")
    for e in d["evidences"]:
        parts.append(f"<tr><td>{esc(e['name'])}</td><td>{esc(e['label'])}</td><td>{esc(e.get('size_bytes'))}</td><td class='mono'>{esc(e.get('sha256'))}</td></tr>")
    parts.append(f"</table><div class='foot'>Gerado pelo Orqion Provixa em {now} por {esc(generated_by)}. Os hashes permitem conferir que os "
                 "arquivos do pacote são os mesmos capturados na execução.</div></body></html>")
    return "".join(parts)


def _fmt(v) -> str:
    if not v:
        return "—"
    if isinstance(v, str):
        try:
            v = datetime.fromisoformat(v)
        except ValueError:
            return v
    return v.astimezone().strftime("%d/%m/%Y %H:%M:%S")


async def build_package(case_run_id: int, generated_by: str) -> tuple[bytes, str]:
    """Pacote zip com todos os arquivos, o documento de evidência e manifest.json (hashes conferidos agora)."""
    async with connection() as conn:
        d = await case_evidence(conn, case_run_id, with_links=False)
    buf = io.BytesIO()
    files = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for e in d["evidences"]:
            p = Path(e["path"])
            if not p.is_file():
                files.append({"name": e["name"], "kind": e["kind"], "missing": True})
                continue
            now_hash = sha256_file(p)
            arc = f"{e['kind']}/{p.name}"
            z.write(p, arc)
            files.append({"name": arc, "kind": e["kind"], "bytes": p.stat().st_size, "sha256": now_hash,
                          "sha256_at_capture": e.get("sha256"), "intact": e.get("sha256") in (None, now_hash)})
        z.writestr("documento-de-evidencia.html", render_document(d, generated_by))
        c = d["case"]
        manifest = {"generator": "Orqion Provixa", "generated_at": datetime.now(timezone.utc).isoformat(), "generated_by": generated_by,
                    "project": c["project_key"], "execution": c["execution_code"], "case": c["case_code"], "title": c["title"],
                    "status": c["status"], "attempt": c["attempt"], "build": c["build_label"], "machine": c["machine"],
                    "steps": [{k: s.get(k) for k in ("ord", "name", "status", "duration_ms", "locator_used", "message")} for s in d["steps"]],
                    "files": files}
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2, default=str))
    return buf.getvalue(), f"evidencias-{c['execution_code']}-{c['case_code']}.zip"


async def document_html(case_run_id: int, generated_by: str) -> str:
    async with connection() as conn:
        d = await case_evidence(conn, case_run_id, with_links=False)
    return render_document(d, generated_by)


# ---------- Trace Viewer do Playwright (Apache-2.0), servido pelo próprio servidor ----------
def trace_viewer_dir() -> Path | None:
    import os
    import sys
    env = os.environ.get("TP_TRACE_VIEWER_DIR")
    cands = [Path(env)] if env else []
    root = Path(sys.executable).resolve().parents[2]        # <instalação>\venv-server\Scripts\python.exe
    cands += [root / "app" / "trace-viewer"]
    for venv in ("venv-runner", "venv-server"):
        cands.append(root / venv / "Lib" / "site-packages" / "playwright" / "driver" / "package" / "lib" / "vite" / "traceViewer")
    try:
        import playwright  # type: ignore[import-not-found]
        cands.append(Path(playwright.__file__).parent / "driver" / "package" / "lib" / "vite" / "traceViewer")
    except Exception:  # noqa: BLE001
        pass
    return next((c for c in cands if (c / "index.html").is_file()), None)
