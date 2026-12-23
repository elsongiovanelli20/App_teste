"""1.4: linha de base e regressões entre versões, revisão de código de automação, triagem com sinais do app,
SSO/convites/senha temporária e rede corporativa."""
import os

import pytest

os.environ.setdefault("TP_JWT_SECRET", "teste-" + "x" * 40)

from testpilot import netcfg  # noqa: E402
from testpilot.ai import heuristic  # noqa: E402
from testpilot.core.capability import Ctx  # noqa: E402
from testpilot.core.errors import AppError  # noqa: E402
from testpilot.security.auth import SYSTEM  # noqa: E402
from testpilot.services import baseline, codereview, identity, sso, triage  # noqa: E402

ASYNC = pytest.mark.asyncio(loop_scope="session")


def _snap(**kw):
    base = {"frontend": {}, "api": {}, "code": {}, "database": None, "rules": {}, "contracts": {}, "behavior": {}, "quality": {},
            "security": {}, "a11y": {}}
    base.update(kw)
    return base


# ---------------- linha de base: o que mudou e o que regrediu ----------------
def test_compare_detects_regressions_in_every_layer():
    old = _snap(
        behavior={"SIN-01": {"status": "passed", "title": "Abrir sinistro"}, "SIN-02": {"status": "failed", "title": "Acompanhar"}},
        frontend={"http://app/#/registro · Dados do condutor": {"heading": "Dados do condutor", "fields": {
            "CPF": {"required": True, "type": "text", "maxlength": 14}, "CNH": {"required": True}, "Placa": {"required": False},
            "Tipo de sinistro": {"required": True, "options": ["Colisão", "Roubo", "Furto"]}}, "buttons": ["Próximo", "Voltar"]}},
        api={"POST /api/sinistros": {"status": {"201": 3}, "ms_avg": 200, "shape": {"protocolo": "string", "status": "string"}}},
        database={"tables": {"public.sinistro": {"columns": {"cpf": {"type": "text", "nullable": False}, "placa": {"type": "text", "nullable": True}},
                                                 "constraints": ["PRIMARY KEY sinistro_pkey"]}}},
        rules={"RN-01": {"kind": "business_rule", "text": "CPF obrigatório", "h": "a"}})
    new = _snap(
        behavior={"SIN-01": {"status": "failed", "title": "Abrir sinistro", "failed_step": "clicar Próximo", "message": "x"},
                  "SIN-02": {"status": "passed", "title": "Acompanhar"}},
        frontend={"http://app/#/registro · Dados do condutor": {"heading": "Dados do condutor", "fields": {
            "CPF": {"required": False, "type": "text", "maxlength": 14}, "Placa": {"required": False},
            "Tipo de sinistro": {"required": True, "options": ["Colisão", "Roubo"]}, "E-mail": {"required": True}}, "buttons": ["Próximo"]}},
        api={"POST /api/sinistros": {"status": {"500": 2}, "ms_avg": 900, "shape": {"status": "number"}}},
        database={"tables": {"public.sinistro": {"columns": {"cpf": {"type": "text", "nullable": True}}, "constraints": []}}},
        rules={"RN-01": {"kind": "business_rule", "text": "CPF opcional", "h": "b"}},
        contracts={"Dados do condutor|CNH": {"screen": "Dados do condutor", "field": "CNH", "required": True, "rule": None}})
    f = baseline.compare(old, new)
    kinds = {x["kind"] for x in f}
    assert {"regression", "fixed", "field_removed", "required_dropped", "options_removed", "buttons_removed", "field_added",
            "api_5xx", "contract_break", "api_slower", "column_dropped", "column_nullable", "constraint_dropped", "rule_changed",
            "contract_field_missing"} <= kinds
    reg = next(x for x in f if x["kind"] == "regression")
    assert reg["severity"] == "critical" and reg["regression"] and "SIN-01" in reg["title"]
    cnh = next(x for x in f if x["kind"] == "field_removed")
    assert cnh["field"] == "CNH" and cnh["regression"]          # era obrigatório e sumiu
    assert f[0]["regression"]                                   # regressões primeiro
    s = baseline.summarize(f)
    assert s["verdict"] == "reprovado" and s["regressions"] >= 8 and s["fixed"] == 1


def test_compare_ignores_unvisited_screens_and_new_cases():
    old = _snap(frontend={"a · Tela A": {"heading": "Tela A", "fields": {"X": {"required": True}}, "buttons": []}})
    new = _snap(behavior={"N-1": {"status": "passed", "title": "novo"}})
    f = baseline.compare(old, new)
    assert not [x for x in f if x["regression"]]
    assert {x["kind"] for x in f} == {"screen_not_seen", "new_case"}


# ---------------- revisão de código de automação ----------------
BAD = '''
import time, os
from playwright.sync_api import sync_playwright

SENHA = "Sup3rS3cr3t!"

def test_login():
    p = sync_playwright().start()
    b = p.chromium.launch()
    page = b.new_page()
    page.goto("https://app")
    time.sleep(5)
    page.click("/html/body/div[2]/div[1]/button", force=True)
    try:
        page.fill("#senha", SENHA)
    except Exception:
        pass
    for i in range(10):
        for j in range(10):
            page.locator("#linha").click()
            time.sleep(1)

def test_dup_a(page):
    page.goto("https://app/a")
    page.fill("#nome", "Ana")
    page.fill("#cpf", "123")
    page.fill("#placa", "ABC1234")
    page.click("#salvar")
    assert page.url

def test_dup_b(page):
    page.goto("https://app/a")
    page.fill("#nome", "Bia")
    page.fill("#cpf", "456")
    page.fill("#placa", "XYZ9876")
    page.click("#salvar")
    assert page.url
'''


def test_codereview_finds_real_automation_problems():
    findings, m = codereview.analyze({"test_sinistro.py": BAD, "quebrado.py": "def x(:\n  pass"})
    titles = " | ".join(f["title"] for f in findings)
    assert "Erro de sintaxe" in titles
    assert "Teste sem verificação: test_login" in titles
    assert "Exceção engolida" in titles
    assert "Senha/segredo no código" in titles
    assert "XPath absoluto" in titles and "force=True" in titles
    assert "Laço aninhado" in titles
    assert "Navegador aberto dentro do teste test_login" in titles
    assert "Bloco duplicado" in titles
    assert m["fixed_waits"] == 2 and m["fixed_wait_s"] >= 10 and m["tests"] == 3
    assert codereview.score(findings) < 50
    assert codereview.score([]) == 100


# ---------------- triagem e parecer ----------------
def test_js_error_is_product_even_when_symptom_is_timeout():
    msg = "Timeout 10000ms exceeded esperando 'Próximo' [erro de JavaScript na página: TypeError: Cannot read properties of null (reading 'insertBefore')]"
    assert triage.classify(msg) == "product"
    assert triage.classify("Timeout 10000ms exceeded") == "environment"


def test_verdict_does_not_auto_accept_with_js_errors():
    v = heuristic.judge({"expected": "Sinistro registrado"}, {"status": "passed", "quality": {"console_errors": 2}}, [])
    assert v["decision"] == "uncertain" and v["confidence"] < 0.6
    ok = heuristic.judge({"expected": "x"}, {"status": "passed", "quality": {}}, [])
    assert ok["decision"] == "acceptable"


# ---------------- rede corporativa ----------------
def test_tls_errors_are_explained():
    h = netcfg.explain_tls_error("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate")
    assert "inspeção de TLS" in h and "Windows" in h
    assert "autenticação" in netcfg.explain_tls_error("407 Proxy Authentication Required")
    assert netcfg.explain_tls_error("tudo certo") is None
    assert netcfg._mask_proxy("http://joao:segredo@proxy.corp:8080") == "http://***@proxy.corp:8080"


# ---------------- SSO, convites e senhas ----------------
def test_generated_password_is_strong_and_unambiguous():
    from testpilot.security.auth import password_problems
    for _ in range(50):
        p = sso.generate_password()
        assert len(p) == 16 and not password_problems(p, 12)
        assert not set(p) & set("0O1lI")


def test_keycloak_role_mapping():
    claims = {"realm_access": {"roles": ["qa-lider", "offline_access"]}, "resource_access": {"provixa": {"roles": ["admin"]}},
              "groups": ["/QA/Sinistros"]}
    cfg = {"client_id": "provixa", "role_map": {"realm:qa-lider": "qa_lead", "group:QA/Sinistros": "analyst", "client:admin": "admin",
                                                 "realm:ninguem": "viewer"}}
    assert sso.map_roles(cfg, claims) == ["admin", "analyst", "qa_lead"]


@ASYNC
async def test_invite_accept_and_temporary_password_flow(db, monkeypatch):
    from testpilot.licensing.manager import license_manager
    monkeypatch.setattr(license_manager, "limit", lambda name: 100)
    ctx = Ctx(principal=SYSTEM)
    inv = await sso.users_invite(ctx, email="Ana.Analista@Empresa.com", roles=["analyst"], display_name="Ana", method="password")
    token = inv["path"].rsplit("/", 1)[1]
    info = await sso.invite_info(token)
    assert info["email"] == "ana.analista@empresa.com" and info["password"] and "Analista de testes" in info["roles"]
    with pytest.raises(AppError):
        await sso.invite_accept(token, "Ana", "fraca", None)
    await sso.invite_accept(token, "Ana Analista", "Sinistro#Seguro2026", None)
    with pytest.raises(AppError):                       # uso único
        await sso.invite_accept(token, "Ana", "Sinistro#Seguro2026", None)
    r = await identity.login("ana.analista@empresa.com", "Sinistro#Seguro2026", "127.0.0.1", "pytest")
    assert r["access_token"] and not r["password_change_required"]

    users = {u["email"]: u for u in await identity.users_list(ctx)}
    uid = users["ana.analista@empresa.com"]["id"]
    assert users["ana.analista@empresa.com"]["roles"] == ["analyst"]
    tmp = await sso.users_reset_password(ctx, user_id=uid)
    r = await identity.login("ana.analista@empresa.com", tmp["temporary_password"], "127.0.0.1", "pytest")
    assert r["password_change_required"]
    p = await identity.principal_from_access(r["access_token"], "127.0.0.1")
    assert p.permissions == frozenset({"auth.password_change"})

    # SSO ligado com senha local só para administradores: a analista é recusada, com mensagem clara
    from testpilot.db.pool import connection
    async with connection() as conn:
        await conn.execute("UPDATE core.settings SET value = value || '{\"enabled\": true, \"local_login\": \"admins\"}'::jsonb WHERE key='sso'")
    try:
        with pytest.raises(AppError) as e:
            await identity.login("ana.analista@empresa.com", tmp["temporary_password"], "127.0.0.1", "pytest")
        assert e.value.code == "sso_required"
    finally:
        async with connection() as conn:
            await conn.execute("UPDATE core.settings SET value = value || '{\"enabled\": false, \"local_login\": \"all\"}'::jsonb WHERE key='sso'")
            # o teste ponta a ponta de segurança parte de um banco sem usuários
            await conn.execute("DELETE FROM sec.invites")
            await conn.execute("DELETE FROM sec.sessions WHERE user_id=$1", uid)
            await conn.execute("DELETE FROM sec.user_roles WHERE user_id=$1", uid)
            await conn.execute("DELETE FROM sec.users WHERE id=$1", uid)
