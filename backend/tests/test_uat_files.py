"""Massa para validação humana (dados válidos, caso derivado, portão) e visualizador de arquivos."""
import re

from testpilot.services import files_view, testdata, uat


def _cpf_ok(s):
    d = [int(c) for c in re.sub(r"\D", "", s)]
    for n in (9, 10):
        r = sum(x * w for x, w in zip(d[:n], range(n + 1, 1, -1))) * 10 % 11
        if (0 if r == 10 else r) != d[n]:
            return False
    return len(set(d)) > 1


def _cnpj_ok(s):
    d = [int(c) for c in re.sub(r"\D", "", s)]
    for n, w in ((12, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]), (13, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])):
        r = sum(x * y for x, y in zip(d[:n], w)) % 11
        if (0 if r < 2 else 11 - r) != d[n]:
            return False
    return True


def test_generated_documents_are_valid():
    recs = testdata.records(40, seed=7)
    assert all(_cpf_ok(r["cpf"]) and _cnpj_ok(r["cnpj"]) for r in recs)
    assert all(re.fullmatch(r"[A-Z]{3}\d[A-Z]\d{2}", r["placa"]) for r in recs)          # Mercosul
    assert all(len(r["chassi"]) == 17 and not set("IOQ") & set(r["chassi"]) for r in recs)
    assert all(r["email"].endswith("@example.com") for r in recs)
    assert testdata.records(3, seed=7) == recs[:3]                                         # reprodutível pela semente


def test_value_for_keeps_credentials_and_format():
    r = testdata.records(1, seed=1)[0]
    assert testdata.value_for("Senha", "x", r, 0) is None
    assert testdata.value_for("Usuário", "{{usuario}}", r, 0) is None
    assert testdata.value_for("Campo desconhecido", "abc", r, 0) is None
    assert testdata.value_for("CPF do condutor", "12345678909", r, 0).isdigit()           # sem máscara como no original
    assert testdata.value_for("CPF do condutor", "123.456.789-09", r, 0) == r["cpf"]
    assert testdata.value_for("Descrição do ocorrido", "bateu", r, 0).startswith(testdata.MARK)
    assert testdata.value_for("Placa do veículo", "ABC1D23", r, 0) == r["placa"]


def test_derive_case_swaps_values_and_follows_checks():
    rec = testdata.records(1, seed=3)[0]
    steps = [{"action": 'preencher "Usuário" com "{{usuario}}"'}, {"action": 'preencher "Placa" com "ABC1D23"'},
             {"action": 'selecionar "Tipo" opção "Colisão"'}, {"action": 'clicar em "Registrar"'},
             {"action": 'verificar campo "Placa" igual "ABC1D23"'}, {"action": 'verificar texto "ABC1D23"'}]
    c = uat.derive_case({"case_code": "SIN-001", "title": "Abrir sinistro de colisão", "expected": "Protocolo exibido"}, steps, rec, 0)
    acts = [s["action"] for s in c["steps"]]
    assert acts[0] == 'preencher "Usuário" com "{{usuario}}"' and acts[2] == steps[2]["action"]
    assert acts[1] == f'preencher "Placa" com "{rec["placa"]}"' and rec["placa"] in acts[4] and rec["placa"] in acts[5]
    assert acts[-1] == "capturar identificador" and c["code"] == "MASSA-SIN-001-01" and c["test_data"]["dados"]["Placa"] == rec["placa"]


def test_happy_path_classification():
    assert uat.is_happy(["positive"], "Abrir sinistro de colisão")
    assert not uat.is_happy(["negative"], "Placa inválida")
    assert not uat.is_happy(["positive"], "Não deve aceitar placa inválida")
    assert not uat.is_happy(["security"], "XSS no chat")
    assert uat.is_happy([], "Consultar status do sinistro")


def test_capture_step_parses_and_generates():
    from testpilot.ai import heuristic
    from testpilot.services.codegen import render_case
    assert heuristic.parse_step("capturar identificador")["kind"] == "capture"
    code = render_case({"code": "M-1", "title": "t", "steps": [{"ord": 1, "action": "capturar identificador"},
                                                                {"ord": 2, "action": 'capturar protocolo "Protocolo"'}]}, "p", "v1")
    assert 'tp.capture_id(None, name="identificador", required=False)' in code
    assert 'tp.capture_id("Protocolo", name="protocolo", required=False)' in code


def test_preview_office_and_text(tmp_path):
    import docx
    from openpyxl import Workbook
    d = docx.Document()
    d.add_heading("Plano de teste", 1)
    d.add_paragraph("Fluxo <script>alert(1)</script> de sinistro")
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Campo", "Placa"
    d.save(tmp_path / "a.docx")
    mode, html = files_view.preview(tmp_path / "a.docx")
    assert mode == "html" and "<h2>Plano de teste</h2>" in html and "&lt;script&gt;" in html and "<td>Placa</td>" in html
    wb = Workbook()
    wb.active.append(["Caso", "Status"])
    wb.active.append(["SIN-1", "passou"])
    wb.save(tmp_path / "b.xlsx")
    assert "<td>SIN-1</td>" in files_view.preview(tmp_path / "b.xlsx")[1]
    (tmp_path / "c.csv").write_text("a;b\n1;2\n", encoding="utf-8")
    assert "<td>2</td>" in files_view.preview(tmp_path / "c.csv")[1]
    (tmp_path / "d.json").write_text('{"x": "<b>"}', encoding="utf-8")
    assert "&lt;b&gt;" in files_view.preview(tmp_path / "d.json")[1]
    (tmp_path / "e.png").write_bytes(b"\x89PNG")
    assert files_view.preview(tmp_path / "e.png") == ("inline", None)
    assert files_view.kind_of(tmp_path / "x.pdf") == "pdf" and files_view.kind_of(tmp_path / "x.webm") == "video"
