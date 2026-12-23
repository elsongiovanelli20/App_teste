"""Plugin pytest: fixture `tp`, marcador tp_case e eventos de início/fim de caso."""
from __future__ import annotations

import time

import pytest

from testpilot_kit import TP, AgentRequired


def pytest_configure(config):
    # o teste roda em outro processo: herda proxy/bundle pelo ambiente; a confiança no Windows é refeita aqui
    import os
    if os.environ.get("TP_SYSTEM_TRUST", "1") not in ("0", "false"):
        try:
            import truststore
            truststore.inject_into_ssl()
        except Exception:  # noqa: BLE001
            pass
    config.addinivalue_line("markers", "tp_case(code, title, reqs): caso do plano Provixa.IA")


@pytest.fixture
def tp(request):
    t = TP()
    m = request.node.get_closest_marker("tp_case")
    t.emit(type="case_progress", case_code=m.args[0] if m else request.node.name, started=time.time())
    yield t
    t.close()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if call.excinfo is not None and call.excinfo.errisinstance(AgentRequired):
        rep.outcome = "skipped"
        rep.longrepr = (str(item.fspath), 0, f"requer agente: {call.excinfo.value}")
    if rep.when == "call" or (rep.when == "setup" and rep.outcome != "passed"):
        msg = None
        if rep.outcome == "failed":
            exc = call.excinfo.value if call.excinfo else None
            msg = str(exc) if exc else str(rep.longrepr)[-1500:]
        elif rep.outcome == "skipped":
            msg = rep.longrepr[2] if isinstance(rep.longrepr, tuple) else str(rep.longrepr)
        tp = item.funcargs.get("tp")
        if tp:
            tp.emit(type="case_result", status=rep.outcome, message=msg, duration_ms=int(rep.duration * 1000))
