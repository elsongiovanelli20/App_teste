"""Adaptador opcional para o PicoClaw (https://github.com/sipeed/picoclaw, MIT).

O PicoClaw roda como processo separado e controla os apps pelas MESMAS ferramentas do agente embutido,
expostas por um servidor MCP local (stdio) — `python -m tprunner.mcp_tools`. Os limites (aprovação humana,
tempo máximo) continuam valendo porque as ferramentas sensíveis passam pelo runner.

Observação: o próprio projeto PicoClaw avisa que ainda está em desenvolvimento inicial (pré-1.0); por isso o
motor padrão é o embutido e este fica como opção.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time


def run_picoclaw(runner, job: dict) -> None:
    exe = shutil.which("picoclaw")
    cr = job["case_run_id"]
    if not exe:
        runner.events([{"type": "case_finished", "case_run_id": cr, "status": "error",
                        "error": {"message": "TP_AGENT_ENGINE=picoclaw mas o executável picoclaw não está no PATH"}}])
        return
    cfg_dir = tempfile.mkdtemp(prefix="tp_picoclaw_")
    cfg = {"mcp": {"servers": {"testpilot": {"command": sys.executable, "args": ["-m", "tprunner.mcp_tools"],
                                             "env": {"TP_CASE_RUN_ID": str(cr), "TP_BASE_URL": job.get("base_url") or "",
                                                     "TP_SERVER": runner.cfg["server"], "TP_RUNNER_TOKEN": runner.cfg["token"]}}}}}
    with open(os.path.join(cfg_dir, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    task = (f"Você é um agente de testes. Objetivo: {job.get('title')}. Passos: {'; '.join(job.get('steps') or [])}. "
            f"Resultado esperado: {job.get('expected') or '-'}. Use somente as ferramentas testpilot_*. "
            "Ao final chame testpilot_finish com passed=true/false e o motivo.")
    runner.events([{"type": "case_started", "case_run_id": cr}])
    t0 = time.time()
    p = subprocess.run([exe, "agent", "-m", task], env=dict(os.environ, PICOCLAW_HOME=cfg_dir), capture_output=True, text=True,
                       timeout=int((job.get("guardrails") or {}).get("max_minutes", 45)) * 60)
    result_file = os.path.join(tempfile.gettempdir(), f"tp_finish_{cr}.json")
    res = json.load(open(result_file, encoding="utf-8")) if os.path.exists(result_file) else {"passed": False, "reason": p.stdout[-800:]}
    runner.events([{"type": "case_finished", "case_run_id": cr, "status": "passed" if res.get("passed") else "failed",
                    "duration_ms": int((time.time() - t0) * 1000), "error": None if res.get("passed") else {"message": res.get("reason")}}])
