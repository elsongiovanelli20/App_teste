"""Escolha automática do motor (tprunner.router): troca só por falha de AUTOMAÇÃO, nunca por defeito do produto."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner"))
from tprunner import router  # noqa: E402


class FakeRunner:
    def __init__(self, caps=("python", "agent", "freefall")):
        self.caps = list(caps)
        self.cfg = {}
        self.sent = []

    def events(self, evs):
        self.sent += evs
        return [{}]


FF = {"provider": "openai:gpt-6-luna", "is_cloud": True}


def job(**kw):
    base = {"case_run_id": 7, "engine": "auto", "exec_mode": "hybrid", "modules": ["agents", "scripts"], "freefall": FF,
            "env_kind": "homologacao", "steps": ['abrir /x', 'clicar "Salvar"'], "title": "Salvar"}
    base.update(kw)
    return base


def test_failure_kinds_follow_triage_priority():
    assert router.failure_kind('Elemento clicável "Salvar" não encontrado (testid, papel, texto, OCR)') == "automation"
    assert router.failure_kind("passo sem tradução no script: arrastar") == "automation"
    assert router.failure_kind('Texto esperado não apareceu: "Pedido confirmado"') == "product"
    # o sintoma é "não encontrado", mas houve erro de JavaScript: defeito do produto, não troca de motor
    assert router.failure_kind("Exceção JavaScript não tratada na página: TypeError x — botão não encontrado") == "product"
    assert router.failure_kind("net::ERR_CONNECTION_REFUSED") == "environment"
    assert router.failure_kind("Registro já cadastrado") == "data"


def test_initial_engine_picks_screen_agent_only_for_visual_cases():
    r = FakeRunner()
    assert router.initial_agent_engine(r, job(steps=["Arraste a bolinha até o fim da barra"]))[0] == "freefall"
    assert router.initial_agent_engine(r, job(steps=["Preencha o nome e salve"]))[0] == "builtin"
    # sem FreeFall na máquina: embutido, com o motivo
    eng, why = router.initial_agent_engine(FakeRunner(caps=("python", "agent")), job(steps=["assine no quadro"]))
    assert eng in ("builtin",) or "freefall" not in why
    assert router.initial_agent_engine(r, job(engine="builtin", steps=["arraste"]))[0] == "builtin"   # motor fixo manda


def test_escalation_only_on_automation_failures():
    r = FakeRunner()
    assert router.next_engine(r, job(), "script", "failed", 'Elemento clicável "Salvar" não encontrado')[0] == "freefall"
    assert router.next_engine(r, job(), "script", "failed", 'Texto esperado não apareceu: "Salvo"')[0] is None
    assert router.next_engine(r, job(exec_mode="script"), "script", "failed", "não encontrado")[0] is None
    assert router.next_engine(r, job(engine="builtin"), "script", "failed", "não encontrado")[0] is None
    assert router.next_engine(r, job(engines_tried=["script"]), "freefall", "failed", "FreeFall não concluiu")[0] is None
    # produção + provedor em nuvem: o FreeFall não entra (enviaria imagens da tela)
    nxt, why = router.next_engine(r, job(env_kind="producao"), "script", "failed", "não encontrado")
    assert nxt is None and "produção" in why
    # passo em texto livre: embutido (barato); passo visual em texto livre: agente de tela
    assert router.next_engine(r, job(), "script", "skipped", "Passo em linguagem natural: requer agente")[0] == "builtin"
    assert router.next_engine(r, job(steps=["arrastar a bolinha"]), "script", "skipped", "requer agente")[0] == "freefall"
    # o embutido não conseguiu agir: sobe para o agente de tela
    assert router.next_engine(r, job(engines_tried=["script"]), "builtin", "failed", "IA não soube executar: Aperte Sim")[0] == "freefall"
    # sem FreeFall, passo em linguagem natural ainda vai para o embutido
    r2 = FakeRunner(caps=("python", "agent"))
    assert router.next_engine(r2, job(), "script", "skipped", "Passo em linguagem natural: requer agente")[0] == "builtin"


def test_escalate_hands_over_with_new_step_range_and_records_route(monkeypatch):
    r = FakeRunner()
    calls = []
    import tprunner.agent as agent
    monkeypatch.setattr(agent, "run_agent_job", lambda runner, j: calls.append(j))
    assert router.escalate(r, job(), "script", "failed", 'Elemento clicável "Salvar" não encontrado')
    j = calls[0]
    assert j["forced_engine"] == "freefall" and j["resume_from_script"] and j["step_offset"] == 1000
    q = next(e for e in r.sent if e["type"] == "case_quality")["quality"]
    assert q["automation_review"] and q["engine_route"][0]["engine"] == "script"
    assert not router.escalate(r, job(), "script", "failed", 'Texto esperado não apareceu: "Salvo"')
