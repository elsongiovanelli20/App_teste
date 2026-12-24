"""Motor FreeFall (agente de tela) e modo de entrada "os" (mouse/teclado reais do Windows), sem mexer no mouse de ninguém."""
import sys
from pathlib import Path

import pytest

from testpilot.core.errors import AppError
from testpilot.services.admin import _validate_agents
from testpilot.services.freefall_cfg import KEY_ENV, spec_for

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runner"))


def test_provider_spec_mapping():
    assert spec_for("openai_compatible", "https://api.openai.com/v1", "gpt-4.1-mini") == "openai:gpt-4.1-mini"
    assert spec_for("openai_compatible", "http://127.0.0.1:11434/v1", "qwen2.5vl") == "ollama:qwen2.5vl"
    assert spec_for("anthropic", "https://api.anthropic.com", "claude-sonnet-5-6") == "anthropic:claude-sonnet-5-6"
    assert spec_for("openai_compatible", "https://openrouter.ai/api/v1", "x/y") == "openrouter:x/y"
    # endereço desconhecido: o FreeFall não recebe a chave de um provedor que ele não sabe usar
    assert spec_for("openai_compatible", "https://evil.example.com/v1", "m") is None
    assert spec_for("azure_openai", "https://x.openai.azure.com", "m") is None
    assert KEY_ENV["openai"] == "OPENAI_API_KEY"


def test_agent_settings_accept_freefall_and_validate_limits():
    out = _validate_agents({"engine": "freefall", "freefall": {"provider": "openai", "model": "gpt-4.1-mini",
                                                               "executor": "os", "max_turns": 20}})
    assert out["engine"] == "freefall" and out["freefall"] == {"provider": "openai", "model": "gpt-4.1-mini",
                                                               "executor": "os", "max_turns": 20}
    with pytest.raises(AppError):
        _validate_agents({"freefall": {"executor": "robo"}})
    with pytest.raises(AppError):
        _validate_agents({"freefall": {"max_turns": 999}})       # limite alto demais = jeito de desligar o limite
    with pytest.raises(AppError):
        _validate_agents({"engine": "outro"})


def test_typed_text_never_reaches_logs():
    from tprunner.engines.freefall import Session
    assert Session._safe_line('type "Senha-Teste-123"') == 'type "[15 caracteres]"'
    assert Session._safe_line('type #4 "segredo"') == 'type #4 "[7 caracteres]"'
    assert Session._safe_line("click 10 20") == "click 10 20"


def test_task_text_keeps_credentials_as_placeholders():
    from tprunner.engines.freefall import build_task
    start, task = build_task({"title": "Login", "steps": ['abrir "/login"', 'preencher "E-mail" com "{{usuario}}"',
                                                         'preencher "Senha" com "{{senha}}"', 'clicar "Entrar"'],
                              "expected": 'Exibe "Bem-vindo"'})
    assert start == "/login"
    assert "{{senha}}" in task and "Bem-vindo" in task and "abrir" not in task


class _FakePage:
    """Página de mentira: janela em (100, 50), barra de 80 px, DPI 125%."""

    def __init__(self):
        self.last_move = None

    def title(self):
        return "Teste"

    def evaluate(self, js, *a):
        if "screenX" in js:
            return {"sx": 100, "sy": 50, "ow": 1382, "oh": 900, "iw": 1366, "ih": 812, "dpr": 1.25}
        if "innerWidth" in js:
            return [1366, 812]
        if "__pvxMouse" in js and "return" not in js and "=>" in js and "addEventListener" in js:
            return None
        if js.strip() == "() => window.__pvxMouse":
            return {"x": 683 + 2, "y": 284.2 + 3}       # o navegador recebeu 2,3 px além do esperado
        return None


def test_os_input_recorder_plans_events_and_calibrates_without_moving_mouse():
    from testpilot_kit import osinput
    rec = osinput.make(_FakePage(), live=False)
    assert isinstance(rec, osinput.Recorder)
    cal = rec.calibrate()
    assert cal["calibrated"] and cal["error_px"] > 0
    rec.click(200, 300)
    rec.type_text("Senha-Teste-123")
    rec.press("ctrl+a")
    ev = rec.events
    assert "left down" in ev and "left up" in ev
    assert ev.count("char") == len("Senha-Teste-123")
    assert not any("S" in e for e in ev if e.startswith("char"))       # o caractere em si nunca é registrado
    assert "vk 0x11 down" in ev and "vk 0x41 down" in ev and ev.index("vk 0x41 up") < ev.index("vk 0x11 up")
    # coordenada da página → tela usa o deslocamento corrigido e a escala de DPI
    x, y = rec.page_to_screen(0, 0)
    assert rec.scale == 1.25 and abs(x - (108 * 1.25 - 2.5)) < 0.01


def test_os_input_stops_when_someone_moves_the_mouse():
    from testpilot_kit import osinput
    rec = osinput.make(_FakePage(), live=False)
    rec.calibrate()
    rec.move(100, 100)
    rec.cursor = lambda: (rec.last[0] + 50, rec.last[1])                # a pessoa mexeu no mouse
    with pytest.raises(osinput.UserInterference):
        rec.click(300, 300)


def test_element_lines_use_the_table_the_brain_planned_with():
    """Um turno tem várias linhas planejadas sobre o MESMO quadro; depois da 1ª ação a página muda e chega tabela nova.
    `press #3` precisa usar a tabela citada pelo cérebro, não a mais nova (senão clica em outro elemento)."""
    from tprunner.engines.freefall import Session
    s = object.__new__(Session)
    s.tables = {"t1": [{"n": 3, "x": 10, "y": 10, "w": 20, "h": 10, "title": "Entrar"}],
                "t2": [{"n": 3, "x": 500, "y": 400, "w": 20, "h": 10, "title": "Excluir"}]}
    s.elements = s.tables["t2"]
    x, y, el = s._point_for({"element": {"table": "t1", "n": 3}}, ["#3"])
    assert (x, y, el["title"]) == (20, 15, "Entrar")
    with pytest.raises(ValueError):
        s._point_for({"element": {"table": "t0", "n": 3}}, ["#3"])     # tabela já descartada: não chuta


def test_agent_wait_from_ai_is_normalized_and_capped():
    """'Espere uns 2 segundos' → a IA respondeu wait 2000: sem normalizar, a máquina ficaria 33 min parada."""
    from tprunner.agent import _norm_wait
    assert _norm_wait({"args": [2000]}) == [2.0]
    assert _norm_wait({"args": ["3"]}) == [3.0]
    assert _norm_wait({"args": [50]}) == [30.0]
    assert _norm_wait({"args": ["x"]}) == [2.0]
