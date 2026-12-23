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
