"""1.3: agrupamento de falhas por causa, classificação, defeitos, quarentena no gate e notificações."""
import hashlib
import hmac
import json
import os

import httpx
import pytest

os.environ.setdefault("TP_JWT_SECRET", "teste-" + "x" * 40)

from testpilot.core.capability import Ctx  # noqa: E402
from testpilot.core.errors import AppError  # noqa: E402
from testpilot.security.auth import SYSTEM  # noqa: E402
from testpilot.services import notify, triage  # noqa: E402

ASYNC = pytest.mark.asyncio(loop_scope="session")


# ---------------- unidades ----------------
def test_signature_ignores_volatile_parts_and_keeps_cause():
    a = triage.signature_of('Campo "Nome" não encontrado após 10000ms em https://hml.app/pedidos/123?x=9', 'preencher "Nome" com "Ana"')
    b = triage.signature_of('Campo "Nome" não encontrado após 15000ms em https://hml.app/pedidos/877?x=1', 'preencher "Nome" com "Bia"')
    c = triage.signature_of('Campo "CPF" não encontrado após 10000ms em https://hml.app/pedidos/123', 'preencher "CPF" com "1"')
    assert a[1] == b[1]          # mesma causa: só mudaram id, tempo, query e valor digitado
    assert a[1] != c[1]          # outro campo: outra causa
    assert "<tempo>" in a[0] and "123" not in a[0]


def test_classify():
    assert triage.classify('Elemento clicável "Salvar" não encontrado') == "test"
    assert triage.classify("Page.goto: net::ERR_CONNECTION_REFUSED") == "environment"
    assert triage.classify('Texto esperado não apareceu: "Pedido enviado"') == "product"
    assert triage.classify("CPF já cadastrado") == "data"
    assert triage.classify("algo estranho") == "unknown"


def test_defects_setting_validation():
    ok = triage.validate_defects_setting({"system": "jira", "base_url": "https://acme.atlassian.net/", "project_key": "QA",
                                          "token_ref": "cofre://jira/token"})
    assert ok["base_url"] == "https://acme.atlassian.net"
    for bad in ({"system": "trello"}, {"token_ref": "meu-token-em-claro"}, {"base_url": "http://169.254.169.254/latest"},
                {"base_url": "ftp://x"}):
        with pytest.raises(AppError):
            triage.validate_defects_setting(bad)


def test_payloads_per_channel():
    m = {"event": "execution_failed", "title": "E-1 falhou", "text": "Causas novas", "severity": "bad",
         "facts": {"Projeto": "ERP", "Vazio": None}, "link": "https://provixa/#/execucoes/1"}
    t = notify.build_payload("teams", m)
    card = t["attachments"][0]["content"]
    assert card["type"] == "AdaptiveCard" and card["actions"][0]["url"].endswith("/execucoes/1")
    assert all(f["title"] != "Vazio" for f in card["body"][-1]["facts"])
    s = notify.build_payload("slack", m)
    assert s["text"] == "E-1 falhou" and s["blocks"][0]["type"] == "header"
    assert "E-1 falhou" in notify.build_payload("google_chat", m)["text"]
    assert notify.build_payload("webhook", m)["event"] == "execution_failed"


@pytest.mark.parametrize("system,expect_url,resp", [
    ("jira", "https://jira.acme/rest/api/2/issue", {"key": "QA-7"}),
    ("azure_devops", "https://dev.azure.com/acme/ERP/_apis/wit/workitems/$Bug?api-version=7.0",
     {"id": 42, "_links": {"html": {"href": "https://dev.azure.com/acme/ERP/_workitems/edit/42"}}}),
    ("github", "https://api.github.com/repos/acme/erp/issues", {"number": 5, "html_url": "https://github.com/acme/erp/issues/5"}),
    ("gitlab", "https://gitlab.acme/api/v4/projects/grp%2Ferp/issues", {"iid": 3, "web_url": "https://gitlab.acme/grp/erp/-/issues/3"}),
])
@ASYNC
async def test_push_defect_each_tracker(system, expect_url, resp):
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["body"], seen["h"] = str(req.url), req.content, req.headers
        return httpx.Response(201, json=resp)
    cfg = {"system": system, "base_url": {"jira": "https://jira.acme", "azure_devops": "https://dev.azure.com/acme",
                                          "github": "", "gitlab": "https://gitlab.acme"}[system],
           "project_key": {"jira": "QA", "azure_devops": "ERP", "github": "acme/erp", "gitlab": "grp/erp"}[system]}
    d = await triage.push_defect(cfg, "tok", "Título", "*Passos*\n1. abrir", transport=httpx.MockTransport(handler))
    assert seen["url"] == expect_url
    assert d["key"] and d["url"].startswith("https://")
    if system == "azure_devops":
        assert seen["h"]["content-type"] == "application/json-patch+json"
        assert "<b>Passos</b>" in seen["body"].decode()


# ---------------- com banco ----------------
async def _setup_execution(conn, key="TRI"):
    pid = await conn.fetchval("INSERT INTO core.projects (key, name, root_subdir) VALUES ($1,$1,$1) "
                              "ON CONFLICT (key) DO UPDATE SET name=EXCLUDED.name RETURNING id", key)
    n = await conn.fetchval("SELECT count(*) FROM run.executions")
    eid = await conn.fetchval("INSERT INTO run.executions (code, project_id, trigger, trigger_ref, mode, root_path) "
                              "VALUES ($1,$2,'pull_request','{\"pr\": 9}','script','.') RETURNING id", f"E-T{n + 1}", pid)
    crs = []
    for code in ("C1", "C2", "C3", "C4"):
        crs.append(await conn.fetchval("INSERT INTO run.case_runs (execution_id, project_id, case_code) VALUES ($1,$2,$3) RETURNING id",
                                       eid, pid, code))
    return pid, eid, crs


@ASYNC
async def test_clusters_quarantine_gate_and_notifications(db):
    from testpilot.db.pool import connection
    from testpilot.services.acceptance import evaluate_gate
    from testpilot.services.executions import handle_runner_event

    async with connection() as conn:
        pid, eid, (c1, c2, c3, c4) = await _setup_execution(conn)
        # canal genérico assinado, ouvindo todos os eventos
        ctx = Ctx(principal=SYSTEM)
    ch = await notify.channel_save(ctx, name="CI", kind="webhook", events=list(notify.EVENTS), url="https://hooks.acme/provixa",
                                   signing_secret="s" * 24)
    assert ch["url_host"] == "hooks.acme"
    listed = await notify.channels_list(ctx)
    assert "hooks.acme/provixa" not in json.dumps(listed, default=str)   # a URL não volta pela API

    q = await triage.quarantine_add(ctx, project_id=pid, case_code="C4", reason="instável: TICKET-1", days=7)
    with pytest.raises(AppError):
        await triage.quarantine_add(ctx, project_id=pid, case_code="C4", reason="de novo", days=7)

    for cr in (c1, c2, c3, c4):
        await handle_runner_event(1, {"type": "case_started", "case_run_id": cr})
    # C1 e C2: mesmo botão sumiu (ids diferentes); C3: outro problema; C4: instável em quarentena
    async with connection() as conn:
        for cr, msg in ((c1, 'Elemento clicável "Salvar" não encontrado (pedido 101)'), (c2, 'Elemento clicável "Salvar" não encontrado (pedido 202)'),
                        (c4, "Texto esperado não apareceu: \"ok\"")):
            await conn.execute("INSERT INTO run.step_runs (case_run_id, ord, name, status, message) VALUES ($1,1,'clicar em \"Salvar\"','failed',$2)",
                               cr, msg)
    await handle_runner_event(None, {"type": "case_finished", "case_run_id": c1, "status": "failed", "error": {"message": 'Elemento clicável "Salvar" não encontrado (pedido 101)'}})
    await handle_runner_event(None, {"type": "case_finished", "case_run_id": c2, "status": "failed", "error": {"message": 'Elemento clicável "Salvar" não encontrado (pedido 202)'}})
    await handle_runner_event(None, {"type": "case_finished", "case_run_id": c3, "status": "error", "error": {"message": "net::ERR_CONNECTION_REFUSED"}})
    await handle_runner_event(None, {"type": "case_finished", "case_run_id": c4, "status": "failed", "error": {"message": 'Texto esperado não apareceu: "ok"'}})

    cl = await triage.triage_clusters(ctx, execution_id=eid)
    assert cl["failures"] == 4 and len(cl["groups"]) == 3
    top = cl["groups"][0]
    assert top["affected_cases"] == 2 and top["category"] == "test" and top["is_new"]
    env = next(g for g in cl["groups"] if g["category"] == "environment")
    assert [c["case_code"] for c in env["cases"]] == ["C3"]
    qg = next(g for g in cl["groups"] if g["quarantined"])
    assert qg["cases"][0]["case_code"] == "C4"

    draft = await triage.triage_defect_draft(ctx, signature_id=top["id"], use_ai=False)
    assert "C1" in draft["description"] and "C2" in draft["description"] and draft["title"].startswith("[TRI]")
    with pytest.raises(AppError):           # sem rastreador configurado: explica o que fazer
        await triage.triage_defect_create(ctx, signature_id=top["id"], title=draft["title"], description=draft["description"])
    await triage.triage_defect_link(ctx, signature_id=top["id"], key="QA-9", url="https://jira.acme/browse/QA-9")
    again = await triage.triage_clusters(ctx, execution_id=eid)
    assert again["groups"][0]["defect"]["key"] == "QA-9"

    gate = await evaluate_gate(pid, "pull_request", "9", eid)
    crit = {c["code"]: c for c in gate["criteria"]}
    assert "C4" not in crit["failures"]["detail"] and "C4" in crit["quarantine"]["detail"]
    assert gate["verdict"] == "not_acceptable"      # C1..C3 continuam bloqueando

    async with connection() as conn:
        summary = await conn.fetchval("SELECT summary FROM run.executions WHERE id=$1", eid)
        events = [r["event"] for r in await conn.fetch(
            "SELECT event FROM core.notification_deliveries WHERE channel_id=$1", ch["id"])]
        job = await conn.fetchrow("SELECT payload FROM run.jobs WHERE kind='notify' ORDER BY id DESC LIMIT 1")
    assert summary["quarantined"] == 1
    assert "gate_rejected" in events

    # entrega: assinatura HMAC sobre "timestamp.corpo"
    got = {}

    def handler(req: httpx.Request):
        got["req"] = req
        return httpx.Response(200)
    p = job["payload"]
    r = await notify.deliver(p["delivery_id"], p["message"], transport=httpx.MockTransport(handler))
    assert r["ok"]
    req = got["req"]
    expect = hmac.new(b"s" * 24, req.headers["x-provixa-timestamp"].encode() + b"." + req.content, hashlib.sha256).hexdigest()
    assert req.headers["x-provixa-signature"] == "sha256=" + expect

    # falha 500 vai para nova tentativa (exceção para a fila); 400 falha de vez
    async with connection() as conn:
        did = await conn.fetchval("INSERT INTO core.notification_deliveries (channel_id, event, title) VALUES ($1,'test','x') RETURNING id", ch["id"])
    with pytest.raises(RuntimeError):
        await notify.deliver(did, p["message"], transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    r = await notify.deliver(did, p["message"], transport=httpx.MockTransport(lambda r: httpx.Response(400)))
    assert not r["ok"] and r["http_status"] == 400

    from testpilot.background import _notify_execution
    await _notify_execution(eid)
    async with connection() as conn:
        rows_ = await conn.fetch("SELECT event, title FROM core.notification_deliveries WHERE channel_id=$1", ch["id"])
    ev = {r["event"]: r["title"] for r in rows_}
    assert "execution_failed" in ev and "execution_finished" in ev and "falhou" in ev["execution_failed"]

    await triage.quarantine_release(ctx, quarantine_id=q["id"])
    lst = await triage.quarantine_list(ctx, project_id=pid)
    assert not lst["items"]
    await notify.channel_delete(ctx, channel_id=ch["id"])
    async with connection() as conn:
        assert not await conn.fetchval("SELECT count(*) FROM sec.secrets WHERE ref LIKE $1", f"cofre://notificacoes/{ch['id']}/%")


@ASYNC
async def test_flaky_suggestion_excludes_fresh_regression(db):
    from datetime import datetime, timedelta, timezone
    from testpilot.db.pool import connection
    async with connection() as conn:
        pid, eid, _ = await _setup_execution(conn, key="FLK")
        base = datetime.now(timezone.utc) - timedelta(days=1)
        hist = {"ALTERNA": ["passed", "failed", "passed", "failed", "passed"], "REGRESSAO": ["passed", "passed", "passed", "passed", "failed"]}
        for code, sts in hist.items():
            for i, st in enumerate(sts):
                await conn.execute("INSERT INTO run.case_runs (execution_id, project_id, case_code, status, created_at) VALUES ($1,$2,$3,$4,$5)",
                                   eid, pid, code, st, base + timedelta(minutes=i))
    sug = {s["case_code"] for s in (await triage.quarantine_list(Ctx(principal=SYSTEM), project_id=pid))["suggestions"]}
    assert "ALTERNA" in sug and "REGRESSAO" not in sug
