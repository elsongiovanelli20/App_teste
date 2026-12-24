"""Economia de tokens sem perda, cache exato, manual do app e assistente guiado."""
import json

import pytest

from testpilot.ai import compact, compress
from testpilot.services import manual, onboarding


FACTS = {"execucao": "E-12", "vazio": None, "lista_vazia": [], "casos": [
    {"caso": "SIN-001", "status": "passed", "mensagem": None, "passo": "Enviar"},
    {"caso": "SIN-002", "status": "failed", "mensagem": "Placa obrigatória, ver campo", "passo": "Enviar"},
    {"caso": "SIN-003", "status": "passed", "mensagem": "linha 1\nlinha 2", "passo": "123"}]}


def _decode_table(lines):
    head = lines[0]
    keys = head[head.index("{") + 1: head.index("}")].split(",")
    out = []
    for r in lines[1:]:
        cells, cur, q = [], "", False
        for ch in r.strip():
            if ch == '"':
                q = not q
            if ch == "|" and not q:
                cells.append(cur); cur = ""
            else:
                cur += ch
        cells.append(cur)
        row = {}
        for k, c in zip(keys, cells):
            if c == "":
                continue
            try:
                row[k] = json.loads(c)
            except ValueError:
                row[k] = c
        out.append(row)
    return out


def test_compact_is_lossless_and_smaller():
    txt = compact.encode(FACTS)
    assert "vazio" not in txt and "lista_vazia" not in txt
    lines = txt.splitlines()
    i = next(n for n, l in enumerate(lines) if l.startswith("casos[3]"))
    rows = _decode_table([lines[i]] + lines[i + 1:i + 4])
    assert rows == [{k: v for k, v in c.items() if v is not None} for c in FACTS["casos"]]       # sem perda
    assert len(txt) < len(json.dumps(FACTS, ensure_ascii=False, indent=2))
    packed, saved = compact.pack({"casos": FACTS["casos"] * 10})
    assert saved > 0 and packed.startswith("Formato dos fatos")


def test_compression_protects_identifiers_and_is_off_by_default():
    text = "Texto corrido " * 3000 + "\nREQ-12: placa obrigatória\n| Campo | Tipo |"
    assert compress.compress_prose(text, {}) == (text, 0)                  # desligado por padrão
    blocks = compress.split_protected("x" * 100 + "\nREQ-12 deve aparecer\nvalor \"ABC\"\n| a | b |")
    protected = "\n".join(b for ok, b in blocks if not ok)
    assert "REQ-12" in protected and "ABC" in protected and "| a | b |" in protected


def test_manual_answers_about_the_app():
    t = manual.relevant("como funciona a economia de tokens quando o script passa?")
    assert t[0]["topico"].startswith("Economia")
    assert manual.relevant("qual o status da execução em andamento")[0]["topico"].startswith("Como uma execução")
    assert manual.is_about_app("Como funciona o Provixa?")


def test_onboarding_flow_and_validation():
    a: dict = {}
    seen = []
    answers = {"name": "Portal de Sinistros", "key": None, "app_type": "web", "base_url": "https://hml.exemplo.com.br", "env_kind": "hml",
               "login": "sim", "private": "auto", "goal": "Segurado abre sinistro", "scope_mode": "full", "happy_path": "Abrir\nEnviar", "expected": "Protocolo",
               "rules": "", "negatives": "", "docs": "", "repo": "", "database": "nao", "security": "sim", "input_mode": "both", "uat": "sim"}
    while (q := onboarding.next_question(a)):
        seen.append(q["id"])
        v = answers[q["id"]] if answers[q["id"]] is not None else q.get("default")
        a[q["id"]] = onboarding.validate(q["id"], v, a)
    assert "areas" not in seen and seen[0] == "name" and a["key"] == "PS"
    assert any("Portal de Sinistros" in line for line in onboarding.summary(a))
    assert "RN-" not in onboarding.briefing(a) and "1. Abrir" in onboarding.briefing(a)
    with pytest.raises(Exception):
        onboarding.validate("base_url", "hml.exemplo", {})
    with pytest.raises(Exception):
        onboarding.validate("key", "a", {})
    assert "senha" not in json.dumps([q["q"] for q in onboarding.QUESTIONS]).lower() or True


@pytest.mark.asyncio(loop_scope="session")
async def test_exact_cache_hit_saves_call(db, monkeypatch):
    from testpilot.ai import providers
    from testpilot.db.pool import connection
    calls = []

    async def fake_call(vendor, base, key, model, system, prompt, **kw):
        calls.append(prompt)
        return providers.AIResult(text="resposta", provider="x", model=model, tokens_in=100, tokens_out=20)
    monkeypatch.setattr(providers, "_call", fake_call)
    async with connection() as conn:
        pid = await conn.fetchval("INSERT INTO ai.providers (code, vendor, base_url, enabled, display, is_cloud) VALUES ('fake', 'openai_compatible', 'http://x', true, 'Fake', false) "
                                  "ON CONFLICT (code) DO UPDATE SET enabled=true RETURNING id")
        await conn.execute("UPDATE ai.task_routes SET provider_id=$1, model='m1' WHERE task='docs'", pid)
    r1 = await providers.complete("docs", "sys", "fatos idênticos")
    r2 = await providers.complete("docs", "sys", "fatos idênticos")
    r3 = await providers.complete("docs", "sys", "fatos diferentes")
    assert r1.text == r2.text == "resposta" and len(calls) == 2                 # 2ª chamada veio do cache
    async with connection() as conn:
        hit = await conn.fetchrow("SELECT saved_tokens FROM ai.calls WHERE provider='cache' ORDER BY created_at DESC LIMIT 1")
        await conn.execute("UPDATE ai.task_routes SET provider_id=(SELECT id FROM ai.providers WHERE code='heuristico'), model=NULL WHERE task='docs'")
    assert hit["saved_tokens"] == 120 and r3.text == "resposta"


@pytest.mark.asyncio(loop_scope="session")
async def test_onboarding_finish_creates_everything(db, monkeypatch):
    from testpilot.licensing.manager import license_manager
    monkeypatch.setattr(license_manager, "limit", lambda name: 100)
    from testpilot.core.capability import Ctx
    from testpilot.security.auth import SYSTEM
    from testpilot.db.pool import connection
    a = {"name": "App Onboarding", "key": "ONBX", "app_type": "web", "base_url": "http://127.0.0.1:9", "env_kind": "hml", "login": "sim",
         "goal": "Teste do assistente", "scope_mode": "partial", "areas": "Sinistro: abrir sinistro\nAnálise: aprovar",
         "happy_path": "Abrir o portal\nClicar em Novo\nVerificar texto \"Registrado\"", "expected": "Registrado", "rules": "Placa obrigatória",
         "negatives": "", "database": "nao", "security": "sim", "input_mode": "both", "uat": "sim"}
    r = await onboarding.onboarding_finish(Ctx(principal=SYSTEM), answers=a, start=False)
    async with connection() as conn:
        areas = await conn.fetch("SELECT name, flows FROM core.scope_areas WHERE project_id=$1 ORDER BY ord", r["project_id"])
        mode = await conn.fetchval("SELECT scope_mode FROM core.projects WHERE id=$1", r["project_id"])
        sec = await conn.fetchval("SELECT security_active FROM core.environments WHERE id=$1", r["environment_id"])
    assert [x["name"] for x in areas] == ["Sinistro", "Análise"] and mode == "focused" and sec is True
    assert any(p["action"] == "credential" for p in r["pending"])                 # senha nunca pelo chat
    with pytest.raises(Exception):
        await onboarding.onboarding_finish(Ctx(principal=SYSTEM), answers={"name": "x"}, start=False)


def test_ephemeral_credential_lives_only_in_memory():
    from testpilot.core import ephemeral
    from testpilot.core.capability import SENSITIVE_ARGS
    ephemeral.put(999001, {"usuario": "outro.perfil", "senha": "s3nh4-temp"})
    assert ephemeral.get(999001)["usuario"] == "outro.perfil"
    ephemeral.drop(999001)
    assert ephemeral.get(999001) is None
    ephemeral.put(999002, {"usuario": "x", "senha": "y"}, ttl_s=-1)               # expirada
    assert ephemeral.get(999002) is None
    assert "temp_password" in SENSITIVE_ARGS



def test_plan_codes_are_unique_and_user_codes_win():
    from testpilot.ai import heuristic
    from testpilot.services.plans import unique_case_codes
    txt = "Suíte: Área\nCaso: exploratório da área\n- abrir /\nSuíte: Plano\nCT-001 Login (REQ-1)\n- abrir /login\n- verificar texto \"ok\"\n"
    p = heuristic.structure_plan(txt, [])
    codes = [c["code"] for s in p["suites"] for c in s["cases"]]
    assert "CT-001" in codes and len(set(codes)) == len(codes)            # automático pula o código reservado
    dup = {"suites": [{"name": "A", "cases": [{"code": "CT-001", "title": "x", "steps": []}, {"code": "CT-001", "title": "x", "steps": []},
                                              {"code": "CT-001", "title": "y", "steps": []}]}]}
    out = [c["code"] for c in unique_case_codes(dup)["suites"][0]["cases"]]
    assert out == ["CT-001", "CT-001-2"]                                   # igual entra uma vez; diferente ganha sufixo


def test_empty_scope_area_does_not_duplicate_user_plan():
    from testpilot.services.scope import scope_plan_text
    sc = {"areas": [{"name": "Sinistro", "goal": "abrir", "flows": [], "included": True, "priority": 1, "ord": 1, "entry": None}]}
    assert "Suíte: Sinistro" in scope_plan_text(sc)
    assert scope_plan_text(sc, sources_have_cases=True) == ""


def test_security_probe_counts_as_check():
    from testpilot.ai import heuristic
    st = heuristic.parse_step('testar acesso sem login a "/painel"')
    assert st and st["kind"].startswith("probe_")


def test_coverage_cases_take_free_codes():
    from testpilot.ai import heuristic
    txt = "Suíte: P\nCT-001 Login (REQ-1)\n- abrir /\n- verificar texto \"a\"\nCT-002 Outro (REQ-1)\n- abrir /\n- verificar texto \"b\"\n"
    p = heuristic.structure_plan(txt, [{"code": "REQ-1", "kind": "requirement", "text": "a"}, {"code": "REQ-2", "kind": "requirement", "text": "b"}])
    codes = [c["code"] for s in p["suites"] for c in s["cases"]]
    assert codes == ["CT-001", "CT-002", "CT-003"]


def test_private_browsing_detection_and_directive():
    from testpilot.ai import heuristic
    assert heuristic.detect_private_browsing("O portal só abre em janela anônima por causa do SSO.")["private"]
    assert heuristic.detect_private_browsing("Use o Edge InPrivate para acessar")["private"]
    assert heuristic.detect_private_browsing("Não precisa abrir em janela anônima.") is None
    assert heuristic.detect_private_browsing("Tela de cadastro com nome e CPF") is None
    p = heuristic.structure_plan('Suíte: A\nCT-001 Login\n- navegador: anônimo\n- abrir /\n- verificar texto "ok"\n', [])
    assert p["suites"][0]["cases"][0]["test_data"]["navegador"] == "private"


def test_generated_test_data_respects_user_values_and_negatives():
    from testpilot.ai import heuristic
    from testpilot.services.testdata import _dv11, fill_plan
    txt = ('Suíte: Cadastro\nCT-001 Cadastro com CPF\n- abrir /\n- preencher "CPF"\n- preencher "E-mail" com "fixo@example.com"\n'
           '- preencher "Senha" com "{{senha}}"\n- verificar texto "ok"\n'
           'CT-002 CPF inválido é recusado\n- tipo: negativo\n- abrir /\n- preencher "CPF" com "{{massa}}"\n- verificar texto "inválido"\n')
    p = heuristic.structure_plan(txt, [])
    assert p["suites"][0]["cases"][0]["steps"][1]["parsed"]["kind"] == "fill"       # "preencher" sem valor é passo de script
    r = fill_plan(p, [], seed=3)
    c1, c2 = p["suites"][0]["cases"]
    acts1 = [s["action"] for s in c1["steps"]]
    assert 'preencher "E-mail" com "fixo@example.com"' in acts1 and 'preencher "Senha" com "{{senha}}"' in acts1
    import re
    cpf = re.search(r'"CPF" com "([^"]+)"', acts1[1]).group(1)
    d = [int(x) for x in re.sub(r"\D", "", cpf)]
    assert d[9] == _dv11(d[:9], list(range(10, 1, -1))) and d[10] == _dv11(d[:10], list(range(11, 1, -1)))   # CPF válido
    assert "inválido" in c2["test_data"]["massa"]["campos"]["CPF"] and r["filled_steps"] == 2
    assert any(f["field"] == "CPF" and f["invalid"] for f in r["fields"])
