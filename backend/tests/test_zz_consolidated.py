"""Roda por último: usa as execuções que os outros testes criaram para o relatório consolidado e a efetividade."""
import pytest


@pytest.mark.asyncio(loop_scope="session")
async def test_consolidated_and_effectiveness_on_real_execution(db, tmp_path):
    from testpilot.background import write_consolidated
    from testpilot.db.pool import connection
    from testpilot.services.insights import consolidated, render_consolidated
    async with connection() as conn:
        ex = await conn.fetchval("SELECT id FROM run.executions WHERE status NOT IN ('queued','running') ORDER BY id DESC LIMIT 1")
        assert ex, "nenhuma execução concluída criada pelos testes anteriores"
        await conn.execute("UPDATE run.executions SET root_path=$2 WHERE id=$1", ex, str(tmp_path))
    d = await consolidated(ex)
    e = d["effectiveness"]
    assert e["verdict"] in ("efetivo", "parcialmente efetivo", "não efetivo") and 0 <= e["score"] <= 100
    assert len(e["dimensions"]) == 8 and e["release"]["decision"] and e["actions"]
    assert "O teste foi efetivo?" in render_consolidated(d, "teste")
    await write_consolidated(ex)
    assert (tmp_path / "relatorios" / "consolidado.html").exists() and (tmp_path / "relatorios" / "consolidado.json").exists()
    async with connection() as conn:
        s = await conn.fetchval("SELECT summary FROM run.executions WHERE id=$1", ex)
    assert s["effectiveness"]["verdict"] == e["verdict"]


@pytest.mark.asyncio(loop_scope="session")
async def test_round_zip_and_uat_gate(db):
    import zipfile
    from testpilot.db.pool import connection
    from testpilot.services import uat
    from testpilot.services.files_view import execution_package
    async with connection() as conn:
        ex = await conn.fetchval("SELECT id FROM run.executions WHERE status NOT IN ('queued','running') ORDER BY id DESC LIMIT 1")
        g = await uat.gate(conn, ex)
    assert not g["ok"] and g["blockers"]                   # execução com falhas não libera massa
    tmp, name = await execution_package(ex, "teste")
    try:
        with zipfile.ZipFile(tmp) as z:
            names = z.namelist()
        base = name[:-4]
        assert f"{base}/LEIA-ME.html" in names and f"{base}/manifest.json" in names and f"{base}/relatorio-consolidado.html" in names
        assert any("/casos/" in n and n.endswith("documento-de-evidencia.html") for n in names)
    finally:
        tmp.unlink(missing_ok=True)


@pytest.mark.asyncio(loop_scope="session")
async def test_temp_credential_is_never_persisted(db, monkeypatch):
    from testpilot.core import ephemeral
    from testpilot.core.capability import Ctx
    from testpilot.db.pool import connection
    from testpilot.security.auth import SYSTEM
    from testpilot.services import executions
    from testpilot.licensing.manager import license_manager
    monkeypatch.setattr(license_manager, "ensure_module", lambda name: None)
    async with connection() as conn:
        pid = await conn.fetchval("SELECT id FROM core.projects ORDER BY id LIMIT 1")
        plan = await conn.fetchval("INSERT INTO plan.plans (project_id, name) VALUES ($1,'Plano credencial temporária') RETURNING id", pid)
        vid = await conn.fetchval("INSERT INTO plan.versions (plan_id, major, status, generated_by) VALUES ($1,1,'approved','user') RETURNING id", plan)
        sid = await conn.fetchval("INSERT INTO plan.suites (version_id, code, name, ord) VALUES ($1,'S1','Login',1) RETURNING id", vid)
        cid = await conn.fetchval("INSERT INTO plan.cases (version_id, suite_id, code, title, exec_mode, ord) VALUES ($1,$2,'CT-TMP','Login perfil B','agent',1) RETURNING id", vid, sid)
        await conn.execute("INSERT INTO plan.steps (case_id, ord, action) VALUES ($1,1,'Entrar com {{usuario}} e {{senha}}')", cid)
        await conn.execute("UPDATE plan.plans SET current_version_id=$2 WHERE id=$1", plan, vid)
    with pytest.raises(Exception):
        await executions.executions_start(Ctx(principal=SYSTEM), plan_id=plan, temp_user="so.usuario")
    r = await executions.executions_start(Ctx(principal=SYSTEM), plan_id=plan, mode="agent", temp_user="perfil.b", temp_password="Temp#123")
    eid = r["execution_id"]
    async with connection() as conn:
        dump = await conn.fetchval("SELECT string_agg(payload::text, ' ') FROM run.jobs WHERE execution_id=$1", eid)
        audit = await conn.fetchval("SELECT coalesce(string_agg(details::text, ' '), '') FROM audit.events WHERE target_id=$1", r["code"])
        secrets = await conn.fetchval("SELECT count(*) FROM sec.secrets WHERE ref LIKE '%temp%'")
    assert "Temp#123" not in dump and '"ephemeral_credential": true' in dump and '"credential_secret_id": null' in dump
    assert "Temp#123" not in audit and "perfil.b" not in audit and secrets == 0
    assert ephemeral.get(eid)["senha"] == "Temp#123"
    await executions.executions_abort(Ctx(principal=SYSTEM), execution_id=eid)
    assert ephemeral.get(eid) is None


@pytest.mark.asyncio(loop_scope="session")
async def test_security_failure_blocks_release(db):
    from testpilot.db.pool import connection
    from testpilot.services import effectiveness
    async with connection() as conn:
        ex = await conn.fetchval("SELECT id FROM run.executions WHERE status NOT IN ('queued','running') ORDER BY id DESC LIMIT 1")
        cr = await conn.fetchval("SELECT id FROM run.case_runs WHERE execution_id=$1 ORDER BY id LIMIT 1", ex)
        await conn.execute("UPDATE run.case_runs SET status='failed', error=$2 WHERE id=$1", cr,
                           {"message": "XSS: o marcador injetado foi executado pela página"})
        r = await effectiveness.assess(conn, ex)
    assert r["release"]["decision"] in ("não liberar", "sem base para decidir")
    if r["release"]["decision"] == "não liberar":
        assert "segurança" in r["release"]["why"]
