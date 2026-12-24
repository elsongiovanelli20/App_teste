"""Pacote de automação: massa por planilha (origem dos valores), anexos fictícios, render orientado a dados e lint."""
from testpilot.ai import heuristic
from testpilot.services import automation
from testpilot.services.codegen import render_case

PLAN = """REQ-001: Registro gera protocolo
CT-001 Registro ponta a ponta (REQ-001)
- tipo: ponta a ponta
- preencher "Placa do Veículo" com "BRA2E19"
- preencher "#full-name-found" com "Maria Alice de Souza"
- preencher "#cep" com "01310100"
- preencher "#descricao" com "Colisão traseira."
- enviar arquivo "cnh.pdf" em "#upload-cnh"
- verificar texto "BRA2E19"
- capturar protocolo "#protocolo-numero"
- preencher "#searchInput" com "{{protocolo}}"
CT-002 Revisão direto (REQ-009)
- depende de: CT-404
- abrir /app.html#sinistro-passo-6
- verificar texto "{{protocolo}}"
"""


def _case():
    st = heuristic.structure_plan(PLAN, [{"code": "REQ-001", "kind": "requirement", "text": "x"}])
    return st, st["suites"][0]["cases"][0]


def test_e2e_case_defaults_to_10_rows_and_dataset_origins():
    st, c = _case()
    assert c["test_data"]["planilha"] == 10
    for i, s in enumerate(c["steps"], 1):
        s["ord"] = i
    texts = [("Mapeamento de regras", "Lista de placas mockadas: `BRA2E19`, `ABC1D23`, `XYZ9F45`")]
    ds = automation.build_dataset(c, 10, texts, lambda label: [], seed=1)
    cols = {d["coluna"]: d for d in ds["dictionary"]}
    placas = [r["placa_do_veiculo"] for r in ds["rows"]]
    assert placas[0] == "BRA2E19" and set(placas) == {"BRA2E19", "ABC1D23", "XYZ9F45"}      # só valores das fontes
    assert "fontes" in cols["placa_do_veiculo"]["origem"]
    assert len({r["full_name_found"] for r in ds["rows"]}) > 5 and "gerado" in cols["full_name_found"]["origem"]
    assert {r["cep"] for r in ds["rows"]} == {"01310100"} and cols["cep"]["origem"].startswith("plano")   # sem fonte: não inventa
    assert ds["rows"][0]["descricao"] == "Colisão traseira." and "[MASSA PROVIXA]" in ds["rows"][3]["descricao"]
    code = render_case(c, "p", "v1", ds["subst"], 10)
    compile(code, "t.py", "exec")
    assert 'massa("CT-001")' in code and "tp.use_data(linha, 8)" in code
    assert 'tp.expect_text("{{placa_do_veiculo}}")' in code                        # oráculo acompanha a coluna
    assert 'tp.capture_id("#protocolo-numero", name="protocolo", required=True)' in code


def test_expected_text_containing_filled_value_follows_the_row():
    """Nome varia por linha: "Cadastro concluído para Ana Lima" fixo daria falso defeito nas linhas 2..10."""
    plan = ("CT-001 Cadastro (REQ-001)\n- massa: 3\n- abrir /x\n- preencher \"Nome\" com \"Ana Lima\"\n"
            "- clicar \"Salvar\"\n- verificar texto \"Cadastro concluído para Ana Lima\"\n")
    c = heuristic.structure_plan(plan, [])["suites"][0]["cases"][0]
    for i, st in enumerate(c["steps"], 1):
        st["ord"] = i
    ds = automation.build_dataset(c, 3, [], lambda label: [], seed=3)
    code = render_case(c, "P", "v1", ds["subst"], 3)
    assert 'tp.expect_text("Cadastro concluído para {{nome}}")' in code
    assert len({r["nome"] for r in ds["rows"]}) == 3


def test_hint_on_screen_is_a_source():
    _, c = _case()
    for i, s in enumerate(c["steps"], 1):
        s["ord"] = i
    hints = lambda label: [("tela do app: Passo 1 · campo Placa", "Use BRA2E19 ou PQR8K56 para teste")] if "Placa" in label else []
    ds = automation.build_dataset(c, 4, [], hints, seed=2)
    assert [r["placa_do_veiculo"] for r in ds["rows"]] == ["BRA2E19", "PQR8K56", "BRA2E19", "PQR8K56"]
    assert "tela do app" in ds["dictionary"][0]["origem"]


def test_fakes_are_valid_files():
    assert automation.fake_pdf("cnh.pdf").startswith(b"%PDF-1.4") and b"%%EOF" in automation.fake_pdf("x.pdf")
    from PIL import Image
    import io
    im = Image.open(io.BytesIO(automation.fake_image("frente.jpg")))
    assert im.size == (1024, 768)


def test_lint_flags_deep_url_missing_dependency_and_capture_order():
    st, _ = _case()
    kinds = {(w["case"], w["kind"]) for w in heuristic.lint_plan(st, {"REQ-001"})}
    assert ("CT-002", "regra_sem_fonte") in kinds and ("CT-002", "dependencia") in kinds
    assert ("CT-002", "variavel_sem_captura") in kinds
    assert ("CT-001", "variavel_sem_captura") not in kinds
    st2 = heuristic.structure_plan('CT-009 Revisão\n- abrir /app.html#sinistro-passo-6\n- clicar "Enviar"\n', [])
    assert any(w["kind"] == "url_direta" for w in heuristic.lint_plan(st2, set()))
    st3 = heuristic.structure_plan('CT-010 Início\n- abrir /app.html#sinistro-passo-1\n', [])
    assert not heuristic.lint_plan(st3, set())


def test_plugin_aggregates_rows():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner"))
    from testpilot_kit.pytest_plugin import aggregate
    a = aggregate([{"linha": 1, "status": "passed", "message": None, "duration_ms": 5},
                   {"linha": 2, "status": "failed", "message": "Texto esperado não apareceu", "duration_ms": 7}])
    assert a["status"] == "failed" and "1/2" in a["message"] and "linha 02" in a["message"]


import pytest


@pytest.mark.asyncio(loop_scope="session")
async def test_plan_generation_keeps_repeatability_controls(db):
    from testpilot.core.capability import Ctx
    from testpilot.db.pool import connection
    from testpilot.security.auth import SYSTEM
    from testpilot.services import plans
    async with connection() as conn:
        pid = await conn.fetchval("INSERT INTO core.projects (key, name, root_subdir) VALUES ('CTRL','Controles','CTRL') RETURNING id")
        await conn.execute("INSERT INTO core.folders (project_id, name, path) VALUES ($1, 'Raiz', 'raiz')", pid)
        sid = await conn.fetchval("INSERT INTO kb.sources (project_id, kind, title, status) VALUES ($1,'test_plan_text','p','ready') RETURNING id", pid)
        await conn.execute("INSERT INTO kb.chunks (source_id, project_id, ord, content) VALUES ($1,$2,0,$3)", sid, pid,
                           'CT-001 Abrir\n- abrir /x\n- verificar texto "Olá"\n')
    ctx = Ctx(principal=SYSTEM)
    await plans.projects_set_controls(ctx, project_id=pid, random_seed=7, clock="2026-01-15T10:00:00-03:00")
    await plans.plans_generate(ctx, project_id=pid, name="P", source_ids=[sid], ignore_gaps=True)
    async with connection() as conn:
        b = await conn.fetchval("SELECT profile->'browser' FROM core.projects WHERE id=$1", pid)
    b = b if isinstance(b, dict) else __import__("json").loads(b)
    assert b["random_seed"] == 7 and b["clock"].startswith("2026-01-15") and b["source"] == "fontes"
