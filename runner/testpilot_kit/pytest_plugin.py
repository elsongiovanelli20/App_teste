"""Plugin pytest: fixture `tp`, marcador tp_case e eventos de início/fim de caso.

Testes com planilha de massa (parametrizados por `linha`): cada linha grava evidências na própria pasta (linha_03/)
e, no fim, sai UM resultado do caso — falhou se alguma linha falhou, com as linhas e os motivos na mensagem.
Fora do Provixa.IA (TP_STANDALONE=1, usado pelo executar.py do pacote), cada teste tem sua pasta de evidências.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import pytest

from testpilot_kit import TP, AgentRequired

_ROWS: dict[str, list[dict]] = {}     # caso → resultado de cada linha da massa
_DONE: dict[str, list[str]] = {}      # caso → resultados já obtidos nesta sessão (dependências no modo autônomo)


def pytest_runtest_setup(item):
    """Fora do Provixa.IA (no Provixa a fila cuida disso): caso cujo pré-requisito não passou fica bloqueado."""
    m = item.get_closest_marker("tp_case")
    after = (m.kwargs.get("after") if m else None) or []
    if os.environ.get("TP_STANDALONE") != "1" or not after:
        return
    for d in after:
        res = _DONE.get(d)
        if res and any(r != "passed" for r in res):
            pytest.skip(f"Bloqueado: o pré-requisito {d} não passou")


def pytest_configure(config):
    # o teste roda em outro processo: herda proxy/bundle pelo ambiente; a confiança no Windows é refeita aqui
    if os.environ.get("TP_SYSTEM_TRUST", "1") not in ("0", "false"):
        try:
            import truststore
            truststore.inject_into_ssl()
        except Exception:  # noqa: BLE001
            pass
    config.addinivalue_line("markers", "tp_case(code, title, reqs, rows): caso do plano Provixa.IA")


def _row_of(item) -> dict | None:
    cs = getattr(item, "callspec", None)
    row = cs.params.get("linha") if cs else None
    return row if isinstance(row, dict) else None


def _case_code(item) -> str:
    m = item.get_closest_marker("tp_case")
    return m.args[0] if m else item.name


@pytest.fixture
def tp(request):
    base = os.environ.get("TP_EVIDENCE_DIR", "evidencias")
    sub = None
    if os.environ.get("TP_STANDALONE") == "1":
        sub = Path(base) / re.sub(r"[^A-Za-z0-9_.-]+", "_", _case_code(request.node))
    row = _row_of(request.node)
    if row:
        sub = (sub or Path(base)) / f"linha_{int(row.get('_linha') or 0):02d}"
    if sub:
        os.environ["TP_EVIDENCE_DIR"] = str(sub)
    try:
        t = TP()
    finally:
        os.environ["TP_EVIDENCE_DIR"] = base
    t.emit(type="case_progress", case_code=_case_code(request.node), started=time.time(),
           **({"linha": row.get("_linha")} if row else {}))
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
            msg = re.sub(r"^Skipped:\s*", "", msg or "")
        row = _row_of(item)
        tp = item.funcargs.get("tp")
        if row:
            # o resultado do caso sai uma vez só, agregado, no fim da sessão
            _ROWS.setdefault(_case_code(item), []).append({"linha": row.get("_linha"), "status": rep.outcome, "message": msg,
                                                            "duration_ms": int(rep.duration * 1000)})
            if tp:
                tp.emit(type="log", level=20 if rep.outcome == "passed" else 30,
                        message=f"Linha {int(row.get('_linha') or 0):02d}: {rep.outcome}" + (f" — {msg[:300]}" if msg else ""))
        elif tp:
            tp.emit(type="case_result", case_code=_case_code(item), status=rep.outcome, message=msg, duration_ms=int(rep.duration * 1000))
        else:   # não chegou a criar o tp (ex.: bloqueado por pré-requisito): grava direto
            _emit_direct(type="case_result", case_code=_case_code(item), status="blocked" if "Bloqueado:" in (msg or "") else rep.outcome,
                         message=msg, duration_ms=int(rep.duration * 1000))
        _DONE.setdefault(_case_code(item), []).append(rep.outcome)


def _emit_direct(**ev) -> None:
    ev.setdefault("case_run_id", int(os.environ.get("TP_CASE_RUN_ID", "0")))
    ev.setdefault("ts", time.time())
    with Path(os.environ.get("TP_EVENTS_FILE", "events.jsonl")).open("a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")


def aggregate(rows: list[dict]) -> dict:
    """Uma linha com falha reprova o caso; todas puladas = pulado. A mensagem diz quais linhas e por quê."""
    failed = [r for r in rows if r["status"] == "failed"]
    passed = [r for r in rows if r["status"] == "passed"]
    if failed:
        status = "failed"
    elif passed:
        status = "passed"
    else:
        status = "skipped"
    msg = f"{len(passed)}/{len(rows)} linha(s) da massa passaram"
    if failed:
        msg += " · falharam: " + "; ".join(f"linha {int(r['linha'] or 0):02d}: {(r['message'] or '')[:220]}" for r in failed[:6])
    skipped = [r for r in rows if r["status"] == "skipped"]
    if skipped and not failed and not passed:
        msg = skipped[0]["message"] or msg
    return {"status": status, "message": msg, "duration_ms": sum(r["duration_ms"] for r in rows), "rows": rows}


def pytest_sessionfinish(session, exitstatus):
    if not _ROWS:
        return
    events = Path(os.environ.get("TP_EVENTS_FILE", "events.jsonl"))
    cr = int(os.environ.get("TP_CASE_RUN_ID", "0"))
    with events.open("a", encoding="utf-8") as f:
        for code, rows in _ROWS.items():
            agg = aggregate(rows)
            f.write(json.dumps({"type": "case_result", "case_run_id": cr, "case_code": code, "ts": time.time(), **agg},
                               ensure_ascii=False, default=str) + "\n")
