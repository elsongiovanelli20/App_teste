"""Conformidade, guardrails de IA (limite, loop, fundamentação), parecer cruzado, diagramas e anti-loop do agente."""
import pytest
import sys
from pathlib import Path

from testpilot.ai import guard
from testpilot.services import compliance, diagrams
from testpilot.services.acceptance import cross_check


def _c(**kw):
    base = {"found": {}, "probes": set(), "detect": {"mfa": False, "consent": False, "testing": True, "baseline": False,
                                                       "test_data": True, "review": False},
            "has_personal_data": True, "execution": "EX-1", "review_id": None, "screens": 3}
    base.update(kw)
    return base


def test_compliance_maps_findings_to_frameworks():
    r = compliance.evaluate(_c(found={"csp_missing": [{"title": "Sem CSP", "where": "/", "severity": "medium"}],
                                      "xss_executed": [{"title": "XSS", "where": "chat", "severity": "critical"}]},
                               probes={"probe_auth"}))
    st = {c["id"]: c["status"] for c in r["checks"]}
    assert st["headers"] == "fail" and st["xss"] == "fail" and st["access_control"] == "pass"
    assert st["upload"] == "not_tested" and st["secrets_in_code"] == "not_tested"
    assert st["consent"] == "fail" and st["mfa"] == "fail"           # há dado pessoal e nenhuma tela de aceite/2º fator
    owasp = {c["id"]: c["status"] for c in r["frameworks"]["owasp"]["controls"]}
    assert owasp["A03"] == "fail" and owasp["A01"] == "pass" and owasp["A06"] == "manual"
    iso = {c["id"]: c["status"] for c in r["frameworks"]["iso27001"]["controls"]}
    assert iso["A.8.28"] == "fail" and iso["A.8.29"] == "pass" and iso["A.8.15"] == "manual"
    assert all(fw in r["frameworks"] for fw in ("lgpd", "pci", "asvs", "cwe", "ssdf", "csf", "owasp_api"))


def test_compliance_no_personal_data_consent_na():
    r = compliance.evaluate(_c(has_personal_data=False))
    assert {c["id"]: c["status"] for c in r["checks"]}["consent"] == "na"


def test_guard_blocks_repeated_prompt_and_rate():
    guard._recent.clear(); guard._minute.clear()
    cfg = {"max_same_prompt": 2, "max_calls_per_minute": 100}
    h = guard.prompt_hash("plan", "s", "p")
    assert guard.check_before(cfg, "plan", h, 0) is None
    assert guard.check_before(cfg, "plan", h, 0) is None
    assert "loop" in guard.check_before(cfg, "plan", h, 0)
    assert guard.check_before(cfg, "plan", guard.prompt_hash("plan", "s", "outro"), 0) is None
    assert "diário" in guard.check_before({"max_tokens_per_day": 10}, "x", "y", 11)
    guard._recent.clear(); guard._minute.clear()


def test_guard_breaker_and_cost():
    cfg = {"breaker_failures": 2, "breaker_pause_min": 1}
    guard.record_result("p1", False, cfg)
    assert not guard.provider_paused("p1")
    guard.record_result("p1", False, cfg)
    assert guard.provider_paused("p1")
    guard._paused.clear()
    assert guard.cost_cents({"prices_per_mtok_usd": {"gpt-4o-mini": [0.15, 0.6], "gpt-4o": [2.5, 10]}}, "gpt-4o-mini-2024", 1_000_000, 1_000_000) == 75


def test_grounding_flags_invented_citations():
    facts = '{"casos": ["SIN-001", "SIN-002"], "api": "POST /api/sinistros", "campo": "Placa do veículo"}'
    ans = 'SIN-001 falhou em POST /api/sinistros/{id}. O campo "Placa do veículo" e o campo "Chassi" sumiram; ver SIN-099 e GET /api/fantasma.'
    g = guard.grounding(ans, facts)
    assert set(g["unknown"]) == {"SIN-099", "GET /api/fantasma", "“Chassi”"}
    assert "não foram encontradas" in guard.annotate(ans, g)
    assert guard.grounding("SIN-001 ok", facts)["unknown"] == []


def test_verdict_cross_check():
    ok_base = {"decision": "acceptable", "confidence": 0.9, "rationale": "tudo ok"}
    bad_base = {"decision": "uncertain", "confidence": 0.55, "rationale": "erro de JS"}
    v = cross_check({"decision": "acceptable", "confidence": 0.95, "rationale": "parece bom"}, ok_base, {"status": "failed"})
    assert v["decision"] == "uncertain" and "falhou" not in v.get("contradiction", "") and "failed" in v["contradiction"]
    v = cross_check({"decision": "acceptable", "confidence": 0.95, "rationale": "ok"}, bad_base, {"status": "passed"})
    assert v["decision"] == "uncertain"
    v = cross_check({"decision": "acceptable", "confidence": 0.8, "rationale": "ok"}, ok_base, {"status": "passed"})
    assert v["decision"] == "acceptable" and v["confidence"] == 0.9


FACTS = {
    "projeto": {"name": "Sinistros", "key": "SIN", "app_type": "web"},
    "areas": [{"name": "Abertura", "persona": "Segurado", "goal": "Registrar o sinistro", "entry": "/",
               "flows": [{"name": "colisão", "steps": ["Abrir o portal", "Informar a placa", "Verificar documentos", "Enviar"]}]}],
    "telas": {"t1": {"titulo": "Dados do veículo", "campos": {"Placa": {"required": True}}, "botoes": ["Próximo"]},
              "t2": {"titulo": "Acompanhamento", "campos": {"Status do sinistro": {"options": ["Selecione", "Aberto", "Em análise", "Concluído"]}},
                     "botoes": []}},
    "api_observada": {"POST /api/sinistros": {"status": {"201": 1}, "ms": 120}, "GET /api/sinistros/{id}": {"status": {"200": 2}, "ms": 40}},
    "codigo": {"endpoint": {"POST /api/sinistros": "src/controllers/sinistro_controller.py"},
               "component": {"Wizard": "web/components/Wizard.tsx"}},
    "banco": {"tables": {"public.sinistros": {"columns": {"id": {"type": "bigint"}, "veiculo_id": {"type": "bigint"}}},
                         "public.veiculos": {"columns": {"id": {"type": "bigint"}, "placa": {"type": "character varying"}}}}},
    "repositorio": {"stack": {"languages": ["Python", "TypeScript"]}},
}


def test_pdd_diagrams():
    md = diagrams.pdd_diagrams(FACTS)
    assert md.count("```mermaid") >= 4
    assert "flowchart TD" in md and 's3{"Verificar documentos"}' in md        # verificação vira decisão
    assert '|"Próximo"|' in md                                                 # navegação usa o botão de avanço
    assert "stateDiagram-v2" in md and "Selecione" not in md.split("stateDiagram-v2")[1]


def test_sdd_diagrams():
    md = diagrams.sdd_diagrams(FACTS)
    assert "flowchart TB" in md and "sequenceDiagram" in md and "erDiagram" in md
    assert 'veiculos ||--o{ sinistros : "veiculo_id"' in md
    assert "MVC / Controllers" in md and "SPA (componentes)" in md
    assert "A->>D: grava" in md


def test_agent_loop_detection():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner"))
    from tprunner.agent import Guardrails
    g = Guardrails({})
    assert [g.loop_check({"tool": "click", "args": ["Salvar"]}) for _ in range(3)][-1]
    g = Guardrails({})
    assert [g.loop_check({"tool": "click", "args": [x]}) for x in "ABABAB"][-1].startswith("ciclo")
    g = Guardrails({})
    assert not any(g.loop_check({"tool": "click", "args": ["Próximo"]}) for _ in range(8))   # assistente de várias etapas


@pytest.mark.asyncio(loop_scope="session")
async def test_dashboards_and_compliance_queries_run(db):
    from testpilot.core.capability import Ctx
    from testpilot.db.pool import connection
    from testpilot.security.auth import SYSTEM
    from testpilot.services import analytics
    ctx = Ctx(principal=SYSTEM)
    async with connection() as conn:
        pid = await conn.fetchval("SELECT id FROM core.projects ORDER BY id LIMIT 1")
        await conn.execute("INSERT INTO ai.calls (provider, model, task, ok, tokens_in, tokens_out, latency_ms, grounding)"
                           " VALUES ('p', 'gpt-4o-mini', 'assistant', true, 10, 20, 300, $1)", {"checked": 2, "unknown": ["X-1"]})
        await conn.execute("INSERT INTO ai.calls (provider, task, ok, error, blocked) VALUES ('guardrail', 'plan', false, 'loop', 'loop')")
    a = await analytics.analytics_ai(ctx, days=7)
    assert a["totals"]["blocked"] >= 1 and a["totals"]["ungrounded"] >= 1 and a["totals"]["grounding_rate"] is not None
    lay = await analytics.analytics_layers(ctx, days=7)
    assert "daily" in lay and "modes" in lay
    if pid:
        r = await compliance.compliance_report(ctx, project_id=pid)
        assert "iso27001" in r["frameworks"] and r["disclaimer"]


def test_fix_suggestions_are_concrete():
    from testpilot.services.insights import _fixes
    facts = {"casos": [{"caso": "SIN-1", "status": "failed", "categoria": "product", "passo_que_falhou": "Enviar", "mensagem": "500"}]}
    fx = _fixes(facts, [{"code": "token_in_storage", "title": "Token no localStorage", "severity": "high", "where": "/"}],
                [{"method": "POST", "route": "/api/x", "case": "SIN-1"}], [], {})
    areas = [f["area"] for f in fx]
    assert areas.count("Produto") == 1 and "Segurança" in areas and "Backend" in areas
    assert "HttpOnly" in next(f["fix"] for f in fx if f["area"] == "Segurança")


def test_layout_regression_between_versions():
    from testpilot.services import baseline
    old = {"layout": {}}
    new = {"layout": {"text_overlap|/sinistro · Dados": {"code": "text_overlap", "title": "Textos sobrepostos", "severity": "high",
                                                          "screen": "/sinistro · Dados", "examples": ["“Placa” × “Chassi”"]}}}
    f = [x for x in baseline.compare(old, new) if x["kind"] == "layout_broken"]
    assert f and f[0]["regression"] and f[0]["severity"] == "high" and "Dados" in f[0]["title"]
    back = [x for x in baseline.compare(new, old) if x["kind"] == "layout_fixed"]
    assert back and not back[0]["regression"]


def test_layout_fix_suggestion():
    from testpilot.services.insights import _fixes
    fx = _fixes({"casos": []}, [], [], [], {}, [{"code": "grid_overlap", "title": "Itens de grade/lista sobrepostos", "severity": "high",
                                                 "screen": "/x · Painel", "examples": ["cards"], "case": "SIN-3"}])
    assert fx[0]["area"] == "Layout" and "minmax" in fx[0]["fix"]
