"""Bateria de testes do Vendas Demo (login + 4 telas) pelo Orqion Provixa, ponta a ponta.

Sobe banco novo, servidor, app alvo (8090) e runner; cria projeto, plano de 10 tipos de teste, aprova, gera código e executa.
Uso: PYTHONPATH=backend:license-generator:runner python sim/bateria_vendas_demo.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
DB = "postgresql://postgres@/tp_vd?host=/tmp"
API = "http://127.0.0.1:8471"
DEMO = "http://127.0.0.1:8090"
WORK = Path("/tmp/tp_vd")
DEMO_DIR = Path(os.environ.get("VD_DIR", "/home/claude/demoapp"))


def wait_http(url, t=40):
    end = time.time() + t
    while time.time() < end:
        try:
            httpx.get(url, timeout=2)
            return
        except Exception:  # noqa: BLE001
            time.sleep(0.3)
    raise RuntimeError(url)


class C:
    def __init__(self, tok):
        self.h = httpx.Client(base_url=API, timeout=60, headers={"Authorization": f"Bearer {tok}"})

    def cap(self, _n, /, **kw):
        r = self.h.post(f"/api/cap/{_n}", json=kw)
        if r.status_code != 200:
            raise AssertionError(f"{_n}: {r.status_code} {r.text[:500]}")
        return r.json()


def run_execution(c, plan_id, label):
    ex = c.cap("executions.start", plan_id=plan_id, mode="hybrid", build_label=label)
    for _ in range(400):
        for p in c.cap("agents.approvals_pending"):
            c.cap("agents.approve", approval_id=p["id"], decision="allow")
        e = c.cap("executions.get", execution_id=ex["execution_id"])
        if e["status"] in ("passed", "failed", "partial"):
            return e
        time.sleep(1)
    raise RuntimeError("execução não terminou")


def main():
    procs = []
    subprocess.run(["rm", "-rf", str(WORK)])
    WORK.mkdir(parents=True)
    env_gen = dict(os.environ, TPLICGEN_HOME=str(WORK / "emissor"), TPLICGEN_PASSPHRASE="frase-do-emissor-vd")
    gen = [PY, "-m", "tplicgen"]
    gcwd = ROOT / "license-generator"
    subprocess.run(["psql", "-h", "/tmp", "-U", "postgres", "-qc", "DROP DATABASE IF EXISTS tp_vd"], check=True)
    subprocess.run(["psql", "-h", "/tmp", "-U", "postgres", "-qc", "CREATE DATABASE tp_vd"], check=True)
    subprocess.run([PY, "-m", "testpilot", "migrate"], cwd=ROOT / "backend", env=dict(os.environ, TP_DATABASE_URL=DB), check=True, capture_output=True)
    subprocess.run(gen + ["init"], cwd=gcwd, env=env_gen, check=True, capture_output=True)
    pub = subprocess.run(gen + ["public-key"], cwd=gcwd, env=env_gen, capture_output=True, text=True, check=True).stdout.strip()
    senv = dict(os.environ, TP_DATABASE_URL=DB, TP_JWT_SECRET="segredo-vd-" + "x" * 30, TP_LICENSE_PUBLIC_KEY=pub,
                TP_DATA_DIR=str(WORK / "dados"), TP_PORT="8471")
    procs.append(subprocess.Popen([PY, "vendas_demo.py"], cwd=DEMO_DIR, stdout=open(WORK / "demo.log", "w"), stderr=subprocess.STDOUT))
    procs.append(subprocess.Popen([PY, "-m", "testpilot", "serve"], cwd=ROOT / "backend", env=senv,
                                  stdout=open(WORK / "server.log", "w"), stderr=subprocess.STDOUT))
    try:
        wait_http(DEMO + "/api/health")
        wait_http(API + "/api/health")
        a = httpx.Client(base_url=API, timeout=30)
        fp = a.get("/api/public/bootstrap").json()["license"]["installation_code"]
        lic = WORK / "vd.lic"
        subprocess.run(gen + ["issue", "--customer", "Orqion", "--fingerprint", fp, "--days", "30", "--out", str(lic)], cwd=gcwd, env=env_gen, check=True, capture_output=True)
        a.post("/api/setup/license", json={"token": lic.read_text()}).raise_for_status()
        a.post("/api/setup/admin", json={"email": "qa@orqion.local", "password": "Senha-Forte-2026", "name": "QA"}).raise_for_status()
        c = C(a.post("/api/auth/login", json={"email": "qa@orqion.local", "password": "Senha-Forte-2026"}).json()["access_token"])
        c.cap("settings.set", key="paths", value={"root": str(WORK / "raiz")})
        pid = c.cap("projects.create", key="VD", name="Vendas Demo", base_url=DEMO, environment="Local", max_machines=1)["id"]
        c.cap("sources.add_text", project_id=pid, title="Plano de testes Vendas Demo", content=(DEMO_DIR / "plano_vendas_demo.txt").read_text(encoding="utf-8"))
        for _ in range(60):
            s = c.cap("sources.list", project_id=pid)
            if s and s[0]["status"] in ("ready", "error"):
                break
            time.sleep(0.5)
        g = c.cap("plans.generate", project_id=pid, name="Vendas Demo - 10 tipos", tags=["regressão"])
        if g.get("needs_clarification"):
            print("PERGUNTAS DA IA:")
            for q in g["questions"]:
                print("  -", q["kind"], "| bloqueia" if q["blocking"] else "", "|", q["question"])
            for q in g["questions"]:
                if q["kind"] == "credentials":
                    c.cap("gaps.respond", gap_id=q["id"], answer="demo / Demo@123")
            g = c.cap("plans.generate", project_id=pid, name="Vendas Demo - 10 tipos", tags=["regressão"], ignore_gaps=True)
        plan = c.cap("plans.get", plan_id=g["plan_id"])
        cases = [x for s in plan["version"]["suites"] for x in s["cases"]]
        print(f"Plano: {len(plan['version']['suites'])} suítes, {len(cases)} casos, cobertura {plan['coverage']}")
        for x in cases:
            print(f"  {x['code']} [{','.join(x['kinds'])}] modo={x['exec_mode']} {x['title'][:60]}")
        c.cap("plans.approve", plan_id=g["plan_id"], version_id=g["version_id"])
        code = c.cap("code.generate", version_id=g["version_id"])
        print("Código:", code["status"], code["checks"])
        m = c.cap("machines.enroll", code="WRK-VD", hostname="cloud", kind="web", max_slots=4)
        renv = dict(os.environ, TP_SERVER=API, TP_RUNNER_TOKEN=m["runner_token"], TP_SLOTS="4", TP_WORK_DIR=str(WORK / "runner"),
                    TP_BROWSER_EXECUTABLE="/usr/bin/google-chrome", PYTHONPATH=str(ROOT / "runner"))
        procs.append(subprocess.Popen([PY, "-m", "tprunner"], cwd=ROOT / "runner", env=renv, stdout=open(WORK / "runner.log", "w"), stderr=subprocess.STDOUT))
        time.sleep(4)
        e = run_execution(c, g["plan_id"], "1.0.0")
        print("\nEXECUÇÃO", e["code"], e["status"])
        for x in e["cases"]:
            print(f"  {x['case_code']:7} {x['status']:8} {json.dumps(x.get('error'), ensure_ascii=False)[:220] if x.get('error') else ''}")
        json.dump(e, open(WORK / "exec1.json", "w"), default=str, ensure_ascii=False, indent=1)
        httpx.post(DEMO + "/__build/1.0.1")
        e2 = run_execution(c, g["plan_id"], "1.0.1")
        print("\nEXECUÇÃO", e2["code"], e2["status"], "(build 1.0.1 com correção do desconto)")
        for x in e2["cases"]:
            print(f"  {x['case_code']:7} {x['status']:8} reg={x['regression']} {json.dumps(x.get('error'), ensure_ascii=False)[:160] if x.get('error') else ''}")
        v = c.cap("verdicts.list", execution_id=e["id"])
        print("Parecer IA exec1:", v["counts"])
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    main()
