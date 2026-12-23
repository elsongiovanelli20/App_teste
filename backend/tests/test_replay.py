"""Repetição econômica: detecção de erro silencioso contra a execução de referência."""
from testpilot.services.replay import compare_steps


def st(ord_, name, target=None, url="http://app/sinistro", readback=None, net=None, locator="label"):
    d = {"url": url}
    if target:
        d["target"] = target
    if readback:
        d["readback"] = readback
    if net:
        d["network"] = net
    return {"ord": ord_, "name": name, "status": "passed", "locator_used": locator, "details": d}


T_CPF = {"tag": "input", "type": "text", "id": "cpf", "name": "cpf", "label": "CPF", "section": "Dados do segurado"}
T_TEL = {"tag": "input", "type": "text", "id": "tel", "name": "telefone", "label": "Telefone", "section": "Dados do segurado"}
SAVE = [{"method": "POST", "url": "http://app/api/sinistros", "status": 201}]


def test_clean_run_needs_no_ai():
    ref = [st(1, 'preencher "CPF"', T_CPF), st(2, 'clicar "Salvar"', net=SAVE)]
    r = compare_steps(ref, ref)
    assert r["level"] == "clean" and r["score"] == 0


def test_wrong_field_is_caught_even_when_green():
    ref = [st(1, 'preencher "CPF"', T_CPF), st(2, 'clicar "Salvar"', net=SAVE)]
    now = [st(1, 'preencher "CPF"', T_TEL), st(2, 'clicar "Salvar"', net=SAVE)]
    r = compare_steps(now, ref)
    assert r["level"] == "suspect" and any(s["code"] == "target_changed" and s["step"] == 1 for s in r["signals"])


def test_id_moved_but_same_field_is_not_suspect():
    ref = [st(1, 'preencher "CPF"', T_CPF)]
    now = [st(1, 'preencher "CPF"', {**T_CPF, "id": "cpf_v2"})]
    r = compare_steps(now, ref)
    assert r["level"] == "clean" and r["signals"][0]["code"] == "id_changed"


def test_readback_and_missing_save_call():
    ref = [st(1, 'preencher "Placa"', T_CPF), st(2, 'clicar "Salvar"', net=SAVE)]
    now = [st(1, 'preencher "Placa"', T_CPF, readback={"label": "Placa", "ok": False, "expected": "ABC1D23", "got": "ABC1"}),
           st(2, 'clicar "Salvar"', net=[])]
    codes = {s["code"] for s in compare_steps(now, ref)["signals"]}
    assert {"readback_mismatch", "write_call_missing"} <= codes


def test_no_reference_still_checks_readback():
    now = [st(1, 'preencher "CPF"', T_CPF, readback={"label": "CPF", "ok": False})]
    assert compare_steps(now, [])["level"] == "suspect"
