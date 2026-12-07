"""Simulação ponta a ponta do TestPilot AI contra o mini ERP de demonstração.

Sobe: PostgreSQL (já em execução), app alvo (8600), servidor TestPilot (8470) e um runner. Exercita licença, segurança,
fontes, plano pela IA, aprovação, código Python, execução real no navegador e por API, agente com aprovação humana,
regressão em build novo, gate de qualidade, contestação com ajuste e reexecução, agenda, MCP, observabilidade e bloqueio.
Gera sim/RELATORIO_SIMULACAO.md.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pyotp

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
DB = os.environ.get("SIM_DB", "postgresql://postgres@/tp_sim?host=/tmp")
API = "http://127.0.0.1:8470"
DEMO = "http://127.0.0.1:8600"
WORK = Path(os.environ.get("SIM_WORK", "/tmp/tp_sim"))
results: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> bool:
    results.append((name, bool(cond), detail))
    print(("  ✓ " if cond else "  ✗ ") + name + (f" — {detail}" if detail else ""))
    return cond


def wait_http(url: str, timeout: float = 30) -> None:
    end = time.time() + timeout
    while time.time() < end:
        try:
            httpx.get(url, timeout=2)
            return
        except Exception:  # noqa: BLE001
            time.sleep(0.3)
    raise RuntimeError(f"{url} não respondeu")


class Client:
    def __init__(self, token: str | None = None):
        self.h = httpx.Client(base_url=API, timeout=60)
        self.token = token

    def cap(self, _cap: str, expect: int = 200, /, **kw):
        name = _cap
        r = self.h.post(f"/api/cap/{name}", json=kw, headers={"Authorization": f"Bearer {self.token}"} if self.token else {})
        if r.status_code != expect:
            raise AssertionError(f"{name}: HTTP {r.status_code} {r.text[:400]}")
        return r.json()


def main() -> None:
    procs = []
    if WORK.exists():
        subprocess.run(["rm", "-rf", str(WORK)])
    WORK.mkdir(parents=True)
    lic_home = WORK / "emissor"
    env_gen = dict(os.environ, TPLICGEN_HOME=str(lic_home), TPLICGEN_PASSPHRASE="frase-do-emissor-simulacao")
    gen = [PY, "-m", "tplicgen"]
    gen_cwd = ROOT / "license-generator"

    print("\n[1] Preparação: banco, emissor de licenças, app alvo e servidor")
    subprocess.run(["psql", "-h", "/tmp", "-U", "postgres", "-qc", "DROP DATABASE IF EXISTS tp_sim"], check=True)
    subprocess.run(["psql", "-h", "/tmp", "-U", "postgres", "-qc", "CREATE DATABASE tp_sim"], check=True)
    out = subprocess.run([PY, "-m", "testpilot", "migrate"], cwd=ROOT / "backend", env=dict(os.environ, TP_DATABASE_URL=DB),
                         capture_output=True, text=True)
    check("Migrações aplicadas em banco novo", "Migrações aplicadas: 8" in out.stdout, out.stdout.strip().splitlines()[-1] if out.stdout else out.stderr[-200:])
    subprocess.run(gen + ["init"], cwd=gen_cwd, env=env_gen, capture_output=True, check=True)
    pub = subprocess.run(gen + ["public-key"], cwd=gen_cwd, env=env_gen, capture_output=True, text=True, check=True).stdout.strip()
    check("Gerador criou par de chaves Ed25519 do emissor", len(pub) == 44, pub[:12] + "…")

    srv_env = dict(os.environ, TP_DATABASE_URL=DB, TP_JWT_SECRET="segredo-simulacao-" + "x" * 30, TP_LICENSE_PUBLIC_KEY=pub,
                   TP_DATA_DIR=str(WORK / "dados"), TP_PORT="8470", TP_LICENSE_CHECK_SECONDS="2")
    procs.append(subprocess.Popen([PY, "-m", "uvicorn", "demo_erp:app", "--port", "8600", "--log-level", "warning"], cwd=ROOT / "sim"))
    procs.append(subprocess.Popen([PY, "-m", "testpilot", "serve"], cwd=ROOT / "backend", env=srv_env,
                                  stdout=open(WORK / "server.log", "w"), stderr=subprocess.STDOUT))
    wait_http(DEMO + "/api/titulos")
    wait_http(API + "/api/health")
    try:
        run_scenarios(gen, gen_cwd, env_gen, srv_env, procs)
    finally:
        for p in procs:
            p.terminate()
        write_report()


def run_scenarios(gen, gen_cwd, env_gen, srv_env, procs) -> None:
    anon = httpx.Client(base_url=API, timeout=30)

    print("\n[2] Licença: bloqueio total sem chave, ativação, adulteração e chave de outra máquina")
    b = anon.get("/api/public/bootstrap").json()
    check("Sem licença: estado 'missing' e código da instalação exibido", b["license"]["status"] == "missing" and b["license"]["installation_code"].startswith("TPA-"),
          b["license"]["installation_code"])
    fp = b["license"]["installation_code"]
    other = subprocess.run(gen + ["issue", "--customer", "Outro", "--fingerprint", "TPA-AAAA-BBBB-CCCC-DDDD", "--days", "30"], cwd=gen_cwd,
                           env=env_gen, capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1]
    r = anon.post("/api/setup/license", json={"token": other})
    check("Chave emitida para outra máquina é recusada", r.status_code == 422 and r.json()["error"] == "wrong_machine", r.json().get("message", ""))
    lic_file = WORK / "acme.lic"
    subprocess.run(gen + ["issue", "--customer", "ACME Ltda", "--fingerprint", fp, "--days", "202", "--modules", "all",
                          "--max-users", "25", "--out", str(lic_file)], cwd=gen_cwd, env=env_gen, capture_output=True, check=True)
    tok = [ln for ln in lic_file.read_text().splitlines() if ln.startswith("TP1.")][0]
    bad = tok[:-6] + ("A" if tok[-6] != "A" else "B") + tok[-5:]
    r = anon.post("/api/setup/license", json={"token": bad})
    check("Chave adulterada é recusada (assinatura)", r.status_code == 422 and r.json()["error"] == "bad_signature")
    r = anon.post("/api/setup/license", json={"token": lic_file.read_text()})
    check("Arquivo .lic do gerador ativa a instalação", r.status_code == 200 and r.json()["status"] == "active",
          f"{r.json().get('days_left')} dias, {len(r.json().get('modules', []))} módulos")

    print("\n[3] Segurança: primeiro administrador, login, MFA obrigatório, bloqueio por tentativas, perfis")
    r = anon.post("/api/setup/admin", json={"email": "admin@acme.local", "password": "curta"})
    check("Senha fraca recusada no primeiro administrador", r.status_code == 400)
    anon.post("/api/setup/admin", json={"email": "admin@acme.local", "password": "Senha-Forte-2026", "name": "Carlos Lima"}).raise_for_status()
    r = anon.post("/api/setup/admin", json={"email": "x@acme.local", "password": "Senha-Forte-2026"})
    check("Segundo 'primeiro administrador' é bloqueado", r.status_code == 409)
    tokens = anon.post("/api/auth/login", json={"email": "admin@acme.local", "password": "Senha-Forte-2026"}).json()
    check("Login retorna que MFA precisa ser configurado", tokens["mfa_setup_required"] is True)
    adm = Client(tokens["access_token"])
    setup = adm.cap("auth.mfa_setup")
    adm.cap("auth.mfa_enable", code=pyotp.TOTP(setup["secret"]).now())
    t2 = anon.post("/api/auth/login", json={"email": "admin@acme.local", "password": "Senha-Forte-2026"}).json()
    pending = Client(t2["access_token"])
    r = pending.h.post("/api/cap/projects.list", json={}, headers={"Authorization": f"Bearer {t2['access_token']}"})
    check("Com MFA ligado, nada funciona antes do código", t2["mfa_required"] and r.status_code == 401)
    mfa = anon.post("/api/auth/mfa", json={"code": pyotp.TOTP(setup["secret"]).now()}, headers={"Authorization": f"Bearer {t2['access_token']}"}).json()
    adm = Client(mfa["access_token"])
    check("Código TOTP correto libera a sessão", "access_token" in mfa)
    adm.cap("security.policies_set", policies={"mfa_required": False})
    adm.cap("users.create", email="viewer@acme.local", display_name="Marta Alves", roles=["viewer"], password="Senha-Viewer-2026")
    adm.cap("users.create", email="ana@acme.local", display_name="Ana Ribeiro", roles=["qa_lead"], password="Senha-Ana-2026x")
    for _ in range(5):
        anon.post("/api/auth/login", json={"email": "viewer@acme.local", "password": "errada"})
    r = anon.post("/api/auth/login", json={"email": "viewer@acme.local", "password": "Senha-Viewer-2026"})
    check("5 tentativas erradas bloqueiam a conta", r.status_code == 401 and r.json()["error"] == "account_locked")
    ana = Client(anon.post("/api/auth/login", json={"email": "ana@acme.local", "password": "Senha-Ana-2026x"}).json()["access_token"])

    print("\n[4] Projeto, fontes e o que a IA entendeu")
    root = WORK / "raiz"
    adm.cap("settings.set", key="paths", value={"root": str(root)})
    tr = adm.cap("settings.test_root")
    check("Diretório raiz: teste de gravação", tr["ok"], f"{tr['path']} · {tr['free_gb']} GB livres")
    proj = adm.cap("projects.create", key="ERP-FIN", name="ERP Financeiro", base_url=DEMO, environment="HML", max_machines=2)
    check("Projeto cria a estrutura de pastas no diretório raiz", all((root / "ERP-FIN" / d).is_dir() for d in
                                                                      ("fontes", "mapeamento", "planos", "codigo", "execucoes")))
    pid = proj["id"]
    plan_text = (ROOT / "sim" / "plano_usuario.txt").read_text(encoding="utf-8")
    src = ana.cap("sources.add_text", project_id=pid, title="Plano de testes do usuário", content=plan_text)
    for _ in range(40):
        s = ana.cap("sources.list", project_id=pid)
        if s[0]["status"] == "ready":
            break
        time.sleep(0.5)
    ks = ana.cap("knowledge.summary", project_id=pid)
    check("Fonte processada e requisitos extraídos", s[0]["status"] == "ready" and len(ks["requirements"]) >= 4,
          ", ".join(r["code"] for r in ks["requirements"]))
    hits = ana.cap("knowledge.search", project_id=pid, query="vencimento retroativo")
    check("Busca textual em português nas fontes", len(hits) >= 1)

    print("\n[4b] Ciclo de esclarecimento: a IA pergunta o que falta antes de montar o plano")
    rh = adm.cap("projects.create", key="RH", name="RH e Folha", app_type="web")
    ana.cap("sources.add_text", project_id=rh["id"], title="Pedido do time de RH",
            content="Precisamos testar o cálculo de horas extras.\nCT-001 Calcular horas extras\n- abrir /folha\n- clicar \"Calcular\"\n")
    time.sleep(2)
    g1 = ana.cap("plans.generate", project_id=rh["id"], name="Folha")
    kinds = sorted({q["kind"] for q in g1.get("questions", [])})
    check("Faltando informação, a IA não gera o plano e pergunta", g1.get("needs_clarification") is True and "base_url" in kinds and "expected" in kinds,
          f"{len(g1['questions'])} perguntas: {', '.join(kinds)}")
    qs = {q["kind"]: q for q in g1["questions"]}
    ana.cap("gaps.respond", gap_id=qs["base_url"]["id"], answer=DEMO)
    a2 = ana.cap("gaps.respond", gap_id=qs["expected"]["id"], answer='Deve aparecer "Horas extras calculadas"')
    check("Respostas aplicadas: URL no ambiente e resultado esperado no caso", a2["ready"] is True and
          ana.cap("projects.get", project_id=rh["id"])["environments"][0]["base_url"] == DEMO)
    g2 = ana.cap("plans.generate", project_id=rh["id"], name="Folha")
    c1 = ana.cap("plans.get", plan_id=g2["plan_id"])["version"]["suites"][0]["cases"][0]
    check("Com tudo claro, o plano é gerado com a resposta incorporada", c1["expected"] == 'Deve aparecer "Horas extras calculadas"'
          and any('verificar texto "Horas extras calculadas"' == s["action"] for s in c1["steps"]))
    st = ana.cap("knowledge.assess", project_id=pid)["strategy"]
    check("Estratégia de automação escolhida (navegação web sem Git)", st["primary"] == "live_web", " · ".join(st["why"])[:150])
    capq = [q for q in ana.cap("gaps.list", project_id=pid) if "CAPTCHA" in q["question"]]
    check("IA orienta sobre CAPTCHA (chaves de teste ou header de liberação)", len(capq) == 1 and not capq[0]["blocking"])

    print("\n[5] Plano estruturado pela IA → revisão → aprovação → código Python")
    gp = ana.cap("plans.generate", project_id=pid, name="Contas a Pagar", tags=["regressão"])
    if gp.get("needs_clarification"):
        cred = [q for q in gp["questions"] if q["kind"] == "credentials"]
        check("Plano com login: IA pede a credencial de teste antes de gerar", bool(cred) and all(q["kind"] == "credentials" for q in gp["questions"] if q["blocking"]),
              cred[0]["question"][:90] if cred else json.dumps(gp["questions"])[:120])
        ana.cap("gaps.respond", gap_id=cred[0]["id"], answer="analista / Senha-de-teste-1")
        env0 = ana.cap("projects.get", project_id=pid)["environments"][0]
        check("Credencial guardada no cofre e ligada ao ambiente (não aparece em texto)", env0["has_credential"] is True)
        gp = ana.cap("plans.generate", project_id=pid, name="Contas a Pagar", tags=["regressão"])
    plan = ana.cap("plans.get", plan_id=gp["plan_id"])
    cases = [c for s in plan["version"]["suites"] for c in s["cases"]]
    check("Plano gerado com suítes, casos e rastreabilidade", len(cases) == 7 and plan["coverage"]["covered"] == plan["coverage"]["total"],
          f"{len(plan['version']['suites'])} suítes, {len(cases)} casos, cobertura {plan['coverage']['covered']}/{plan['coverage']['total']}")
    dev = Client(anon.post("/api/auth/login", json={"email": "ana@acme.local", "password": "Senha-Ana-2026x"}).json()["access_token"])
    adm.cap("users.create", email="joao@acme.local", display_name="João Pereira", roles=["developer"], password="Senha-Joao-2026")
    dev = Client(anon.post("/api/auth/login", json={"email": "joao@acme.local", "password": "Senha-Joao-2026"}).json()["access_token"])
    r = dev.h.post("/api/cap/plans.approve", json={"plan_id": gp["plan_id"], "version_id": gp["version_id"]},
                   headers={"Authorization": f"Bearer {dev.token}"})
    check("Perfil desenvolvedor não pode aprovar plano", r.status_code == 403)
    ap = ana.cap("plans.approve", plan_id=gp["plan_id"], version_id=gp["version_id"])
    check("Aprovação pergunta se pode gerar o código", "Posso gerar o código" in ap["next"]["question"])
    code = ana.cap("code.generate", version_id=gp["version_id"])
    check("Código Python gerado e verificado (sintaxe)", code["status"] == "ready" and not code["checks"]["syntax_errors"],
          f"{code['files']} arquivos em {code['path']}")
    f = ana.cap("code.read_file", artifact_id=code["artifact_id"], path="tests/test_ct_001.py")["content"]
    check("Script usa a linguagem determinística do kit", 'tp.fill("Fornecedor", "FORN-0091")' in f and 'tp.click("Salvar título")' in f)

    print("\n[6] Máquina de execução (runner) com telemetria")
    m = adm.cap("machines.enroll", code="WRK-01", hostname="simulacao", kind="web", max_slots=3)
    renv = dict(os.environ, TP_SERVER=API, TP_RUNNER_TOKEN=m["runner_token"], TP_SLOTS="3", TP_WORK_DIR=str(WORK / "runner"),
                TP_BROWSER_EXECUTABLE=os.environ.get("SIM_CHROME", "/usr/bin/google-chrome"), PYTHONPATH=str(ROOT / "runner"))
    procs.append(subprocess.Popen([PY, "-m", "tprunner"], cwd=ROOT / "runner", env=renv, stdout=open(WORK / "runner.log", "w"),
                                  stderr=subprocess.STDOUT))
    for _ in range(30):
        ms = adm.cap("machines.list")
        if ms and ms[0]["status"] == "online" and ms[0]["cpu"] is not None:
            break
        time.sleep(1)
    check("Runner online com telemetria (CPU, RAM, disco)", ms[0]["status"] == "online" and ms[0]["ram"] is not None,
          f"caps={','.join(ms[0]['capabilities'])} cpu={ms[0]['cpu']}% ram={ms[0]['ram']}%")

    print("\n[6b] Mapeamento ao vivo: id, CSS, XPath, Tab, posição e recorte de imagem")
    ana.cap("mapping.start", project_id=pid, modes=["live"])
    for _ in range(60):
        runs = ana.cap("mapping.runs", project_id=pid)
        if runs[0]["status"] == "finished":
            break
        time.sleep(1)
    scr = ana.cap("mapping.screens", project_id=pid)
    novo = next((x for x in scr if x["route"] == "/contas-pagar/novo"), None)
    objs = ana.cap("mapping.objects", screen_id=novo["id"]) if novo else []
    salvar = next((o for o in objs if o["label"] == "Salvar título"), {})
    strategies = [l["strategy"] for l in salvar.get("locators", [])]
    check("Navegou pelas telas sem enviar formulários", runs[0]["status"] == "finished" and len(scr) >= 3, f"{len(scr)} telas · {runs[0]['stats']}")
    check("Botão com data-testid, CSS, XPath, texto, imagem e coordenada", all(x in strategies for x in ("testid", "css", "xpath", "text", "image_anchor", "coordinates")),
          " → ".join(strategies))
    campo = next((o for o in objs if o["label"] == "Valor"), {})
    check("Campo com ordem de Tab e posição na tela", campo.get("tab_index") and campo.get("bbox"), f"Tab {campo.get('tab_index')} · {campo.get('bbox')}")
    code2 = ana.cap("code.generate", version_id=gp["version_id"])
    check("Código regenerado leva os recortes de imagem para clique por imagem", code2["checks"]["image_anchors"] > 0, f"{code2['checks']['image_anchors']} recortes")

    print("\n[7] Execução 1 (build 4.2.17): navegador real + API + agente com aprovação humana")
    ex = ana.cap("executions.start", plan_id=gp["plan_id"], mode="hybrid", build_label="4.2.17")
    saw_live = approved = False
    human_seen = None
    for _ in range(240):
        live = ana.cap("executions.live")
        saw_live = saw_live or bool(live["live"])
        for pnd in adm.cap("agents.approvals_pending"):
            if pnd["kind"] == "human_challenge":
                human_seen = pnd
            elif not approved:
                check("Agente pediu aprovação para ação sensível", "Enviar" in json.dumps(pnd["action"], ensure_ascii=False), pnd["reason"])
                approved = True
            adm.cap("agents.approve", approval_id=pnd["id"], decision="allow")
        e = ana.cap("executions.get", execution_id=ex["execution_id"])
        if e["status"] in ("passed", "failed", "partial"):
            break
        time.sleep(1)
    check("Monitor ao vivo mostrou casos em andamento", saw_live)
    check("CAPTCHA com chave real: teste pausou e pediu uma pessoa (sem tentar resolver sozinho)",
          human_seen is not None and human_seen["case_code"] == "CT-007", (human_seen or {}).get("reason", "")[:120])
    st = {c["case_code"]: c["status"] for c in e["cases"]}
    check("Execução 1 concluída: todos os casos passaram", e["status"] == "passed", json.dumps(st))
    det = ana.cap("executions.case_detail", case_run_id=next(c["id"] for c in e["cases"] if c["case_code"] == "CT-001"))
    ct6 = ana.cap("executions.case_detail", case_run_id=next(c["id"] for c in e["cases"] if c["case_code"] == "CT-006"))
    check("CAPTCHA com chave de TESTE oficial: segue sem intervenção", ct6["status"] == "passed" and any("chave de TESTE" in l["message"] for l in ct6["logs"]))
    check("Passos registrados com estratégia de localização e prints", len(det["steps"]) >= 6 and any(s["screenshot"] for s in det["steps"])
          and any(ev["kind"] == "screenshot" for ev in det["evidences"]),
          ", ".join(f"{s['ord']}:{s['locator_used']}" for s in det["steps"]))
    ev_dir = Path(e["root_path"]) / "evidencias" / "CT-001"
    check("Evidências gravadas no diretório raiz da execução", ev_dir.is_dir() and any(ev_dir.glob("*.png")), str(ev_dir))
    time.sleep(3)
    rep = Path(e["root_path"]) / "relatorios"
    check("Relatório HTML e JUnit XML gerados", (rep / "relatorio.html").exists() and (rep / "junit.xml").exists())
    v = ana.cap("verdicts.list", execution_id=ex["execution_id"])
    check("IA deu parecer de aceitação para cada caso", v["counts"]["acceptable"] == 7, json.dumps(v["counts"]))

    print("\n[8] Execução 2 (build 4.2.18 com defeito de juros): regressão e gate de qualidade")
    httpx.post(DEMO + "/__build/juros_errado")
    ex2 = ana.cap("executions.start", plan_id=gp["plan_id"], mode="hybrid", build_label="4.2.18")
    for _ in range(240):
        for pnd in adm.cap("agents.approvals_pending"):
            adm.cap("agents.approve", approval_id=pnd["id"], decision="allow")
        e2 = ana.cap("executions.get", execution_id=ex2["execution_id"])
        if e2["status"] in ("passed", "failed", "partial"):
            break
        time.sleep(1)
    reg = [c["case_code"] for c in e2["cases"] if c["regression"]]
    check("Regressão detectada comparando com a execução anterior", reg == ["CT-003"], f"regressões={reg} baseline={e2['baseline_code']}")
    ct3 = next(c for c in e2["cases"] if c["case_code"] == "CT-003")
    check("Diagnóstico do erro aponta o valor esperado x obtido", "12.38" in json.dumps(ct3["error"]) and "18.75" in json.dumps(ct3["error"]),
          (ct3["error"] or {}).get("message", "")[:120])
    time.sleep(2)
    g = ana.cap("gates.evaluate", project_id=pid, ref_kind="story", ref_key="FIN-1312", execution_id=ex2["execution_id"], story_key="FIN-1312")
    check("Gate da história FIN-1312: não aceitável (regressão)", g["verdict"] == "not_acceptable",
          "; ".join(f"{c['label']}: {c['status']}" for c in g["criteria"]))
    httpx.post(DEMO + "/__build/ok")

    print("\n[9] Contestação: usuário marca como não aceitável → IA reanalisa, ajusta e reexecuta")
    ct4 = next(c for c in e["cases"] if c["case_code"] == "CT-004")
    con = ana.cap("verdicts.contest", case_run_id=ct4["id"], decision="not_acceptable",
                  reason='O histórico precisa mostrar "Centro de custo" (regra RN-31 do PDD)')
    check("IA concordou e registrou o motivo", con["ai"]["agree"] and con["new_version_id"], con["ai"]["rationale"][:90])
    pv = ana.cap("plans.get", plan_id=gp["plan_id"])
    check("Plano ganhou versão ajustada v1.1 aguardando aprovação", pv["versions"][0]["label"] == "v1.1" and pv["versions"][0]["status"] == "in_review")
    for _ in range(90):
        e3 = ana.cap("executions.get", execution_id=con["rerun"]["execution_id"])
        if e3["status"] in ("passed", "failed", "partial"):
            break
        time.sleep(1)
    check("Reexecução automática encontrou o defeito real", e3["status"] == "failed" and "Centro de custo" in json.dumps(e3["cases"][0]["error"], ensure_ascii=False),
          f"{e3['code']}: {(e3['cases'][0]['error'] or {}).get('message', '')[:80]}")
    rules = ana.cap("rules.list", project_id=pid)
    check("Regra de aceitação aprendida para os próximos pareceres", any("Centro de custo" in r["text"] for r in rules))
    vl = ana.cap("verdicts.list", execution_id=ex["execution_id"])
    item = next(i for i in vl["items"] if i["case_code"] == "CT-004")
    check("Histórico da contestação completo (IA → usuário → IA)", [h["author"] for h in item["history"]] == ["ai", "user", "ai"] and item["contested"])

    print("\n[10] Agenda criada pela IA, edição pelo usuário e restauração")
    sg = ana.cap("schedules.suggest", project_id=pid)
    sl = ana.cap("schedules.list", project_id=pid)
    check("IA criou agendamento com justificativa e próxima execução", sl and sl[0]["origin"] == "ai" and sl[0]["ai_rationale"] and sl[0]["next_run_at"],
          f"{sl[0]['name']} · {sl[0]['cron']} · {sl[0]['ai_rationale'][:60]}")
    up = ana.cap("schedules.update", schedule_id=sl[0]["id"], changes={"cron": "30 3 * * 1-5", "priority": 70})
    check("Usuário alterou horário e prioridade", up["cron"] == "30 3 * * 1-5" and up["edited_by"])
    ana.cap("schedules.restore_ai", schedule_id=sl[0]["id"])
    back = next(s for s in ana.cap("schedules.list", project_id=pid) if s["id"] == sl[0]["id"])
    check("Restaurar sugestão da IA desfaz a alteração", back["cron"] == sl[0]["cron"] and back["edited_by"] is None)
    adm.cap("schedules.create", name="Regressão API RH", trigger_kind="cron", cron=sl[0]["cron"], project_id=rh["id"], max_parallel=3)
    adm.cap("machines.set_status", machine_id=ms[0]["id"], status="online")
    conf = ana.cap("schedules.conflicts")
    check("Conflito entre projetos no mesmo horário detectado com sugestão", len(conf) >= 1, conf[0]["resolution"]["message"] if conf else "")
    tl = ana.cap("schedules.timeline", hours=48)
    check("Linha do tempo de ocupação das próximas horas", len(tl) >= 2)

    print("\n[11] MCP: todas as funcionalidades como ferramentas")
    api_tok = ana.cap("api_tokens.create", name="Claude Desktop")["token"]
    tools, proj_list, denied = asyncio.run(mcp_checks(api_tok))
    check("Servidor MCP lista as ferramentas (uma por capacidade)", len(tools) >= 90, f"{len(tools)} ferramentas")
    check("Ferramenta MCP chamada com token de API devolve dados", "ERP-FIN" in proj_list)
    check("MCP respeita permissões do usuário do token", "permission_denied" in denied or "Permissão" in denied, denied[:80])

    print("\n[12] Observabilidade")
    h = adm.cap("obs.health")
    check("Saúde: banco, fila, máquinas, diretório raiz e licença", h["database"]["ok"] and h["machines"]["online"] >= 1 and h["license"]["status"] == "active")
    sm = adm.cap("obs.summary", hours=24)
    check("Indicadores 24 h com série por hora", sm["executions"] >= 3 and sm["hourly"], f"{sm['executions']} execuções, {sm['cases']} casos, sucesso {sm['success_rate']}")
    lg = adm.cap("obs.logs", min_level=40)
    check("Logs de erro pesquisáveis", any("18.75" in x["message"] or "Centro de custo" in x["message"] for x in lg))
    au = adm.cap("audit.verify_chain")
    check("Trilha de auditoria íntegra (cadeia de hashes)", au["ok"], f"{au['checked']} registros")
    ex_ok = adm.cap("audit.list", action_prefix="plans.approve")
    check("Aprovação do plano registrada na auditoria", len(ex_ok) >= 1)

    print("\n[12b] Exportação de relatórios com filtros")
    hdr = {"Authorization": f"Bearer {adm.token}"}
    xl = httpx.get(API + "/api/reports/export", params={"kind": "executions", "format": "xlsx", "project_id": pid, "last_days": 7}, headers=hdr)
    check("Execuções do projeto exportadas em Excel (XLSX)", xl.status_code == 200 and xl.content[:2] == b"PK", f"{len(xl.content)} bytes")
    cs = httpx.get(API + "/api/reports/export", params={"kind": "cases", "format": "csv", "project_id": pid, "filter_value": "failed"}, headers=hdr)
    lines_csv = cs.content.decode("utf-8-sig").strip().splitlines()
    check("Casos com falha exportados em CSV (filtro por status)", cs.status_code == 200 and len(lines_csv) >= 3 and all(";failed;" in ln for ln in lines_csv[1:]),
          f"{len(lines_csv) - 1} linhas")
    today = datetime.now().strftime("%Y-%m-%d")
    hl = httpx.get(API + "/api/reports/export", params={"kind": "logs", "format": "html", "date_from": today, "date_to": today, "filter_value": "captcha"}, headers=hdr)
    check("Logs do período exportados em HTML imprimível (filtro por componente)", hl.status_code == 200 and "captcha" in hl.text and "Imprimir" in hl.text)
    js = httpx.get(API + "/api/reports/export", params={"kind": "machine_metrics", "format": "json", "last_days": 1}, headers=hdr).json()
    check("Telemetria das máquinas exportada em JSON", js["count"] >= 1 and "cpu" in js["columns"])
    dv = httpx.get(API + "/api/reports/export", params={"kind": "audit", "format": "csv"}, headers={"Authorization": f"Bearer {dev.token}"})
    check("Exportação respeita permissões (desenvolvedor não exporta auditoria)", dv.status_code == 403)

    print("\n[12c] Interface web: todas as telas abrem sem erro, com dados reais")
    ui_smoke(setup["secret"])

    print("\n[13] Limites e módulos da licença")
    lim = subprocess.run(gen + ["issue", "--customer", "ACME Ltda", "--fingerprint", fp, "--days", "30", "--modules", "scripts",
                                "--max-users", "3"], cwd=gen_cwd, env=env_gen, capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1]
    adm.cap("license.install", token=lim)
    r = adm.h.post("/api/cap/schedules.list", json={}, headers={"Authorization": f"Bearer {adm.token}"})
    check("Módulo não contratado fica indisponível (agenda)", r.status_code == 403 and r.json()["error"] == "module_not_licensed")
    r = adm.h.post("/api/cap/users.create", json={"email": "z@acme.local", "display_name": "Z", "roles": ["viewer"], "password": "Senha-Zzz-2026"},
                   headers={"Authorization": f"Bearer {adm.token}"})
    check("Limite de usuários da licença respeitado", r.status_code == 400 and r.json()["error"] == "license_limit")
    full = subprocess.run(gen + ["issue", "--customer", "ACME Ltda", "--fingerprint", fp, "--days", "202", "--modules", "all"],
                          cwd=gen_cwd, env=env_gen, capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1]
    adm.cap("license.install", token=full)
    r = adm.h.post("/api/cap/license.install", json={"token": lim}, headers={"Authorization": f"Bearer {adm.token}"})
    check("Chave mais antiga não substitui a atual", r.status_code == 422 and r.json()["error"] == "older_license")

    print("\n[14] Expiração: o app inteiro trava até inserir nova chave")
    asyncio.run(simulate_expiry(srv_env))
    for _ in range(10):
        r = ana.h.post("/api/cap/projects.list", json={}, headers={"Authorization": f"Bearer {ana.token}"})
        if r.status_code == 423:
            break
        time.sleep(1)
    check("Com a licença vencida, as funções retornam 423 (bloqueado)", r.status_code == 423, r.json().get("message", ""))
    lease = httpx.post(API + "/api/runner/lease", json={"slots": 2}, headers={"X-Runner-Token": m["runner_token"]}).json()
    check("Runners não recebem trabalho com a licença vencida", lease["jobs"] == [])
    st = adm.cap("license.status")
    check("Tela de licença continua acessível ao administrador", st["status"] == "expired")
    renew = subprocess.run(gen + ["issue", "--customer", "ACME Ltda", "--fingerprint", fp, "--days", "365", "--modules", "all"],
                           cwd=gen_cwd, env=env_gen, capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1]
    nl = adm.cap("license.install", token=renew)
    r = ana.h.post("/api/cap/projects.list", json={}, headers={"Authorization": f"Bearer {ana.token}"})
    check("Nova chave desbloqueia na hora", nl["status"] == "active" and r.status_code == 200, f"{nl['days_left']} dias")
    asyncio.run(simulate_clock_rollback(srv_env))
    time.sleep(3)
    st = adm.cap("license.status")
    check("Voltar o relógio do servidor é detectado e bloqueia", st["status"] == "tampered", st["reason"])


ROUTES = ["", "fontes", "git", "mapa", "planos", "planos/1", "codigo/1", "execucoes", "execucoes/1", "aovivo", "agentes", "agenda",
          "entrega", "parecer/1", "bpm", "relatorios", "config", "obs", "usuarios", "licenca"]


def ui_smoke(mfa_secret: str) -> None:
    from playwright.sync_api import sync_playwright
    shots = ROOT / "sim" / "telas"
    shots.mkdir(exist_ok=True)
    errors: list[str] = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=os.environ.get("SIM_CHROME", "/usr/bin/google-chrome"))
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.on("pageerror", lambda e: errors.append(f"{pg.url}: {e}"))
        pg.goto(API + "/")
        pg.get_by_label("E-mail").fill("admin@acme.local")
        pg.get_by_label("Senha").fill("Senha-Forte-2026")
        pg.get_by_role("button", name="Continuar").click()
        pg.get_by_label("Código").fill(pyotp.TOTP(mfa_secret).now())
        pg.get_by_role("button", name="Verificar e entrar").click()
        pg.get_by_text("Execuções recentes").wait_for(timeout=15000)
        ok_pages = 0
        for r in ROUTES:
            pg.goto(f"{API}/#/{r}")
            pg.wait_for_timeout(1200)
            body = pg.inner_text("body")
            if "Página não encontrada" not in body and len(body) > 200:
                ok_pages += 1
            pg.screenshot(path=str(shots / f"{(r or 'dashboard').replace('/', '_')}.png"))
        pg.goto(f"{API}/#/relatorios")
        pg.wait_for_timeout(800)
        with pg.expect_download() as dl:
            pg.get_by_role("button", name="XLSX").first.click()
        name = dl.value.suggested_filename
        b.close()
    check("Login com MFA pela interface e navegação por todas as telas", ok_pages == len(ROUTES), f"{ok_pages}/{len(ROUTES)} telas · prints em sim/telas")
    check("Nenhum erro de JavaScript nas telas", not errors, "; ".join(errors)[:200])
    check("Exportação pela interface baixa o arquivo", name.endswith(".xlsx"), name)


async def mcp_checks(token: str):
    from mcp.client.streamable_http import streamable_http_client
    from mcp.client.session import ClientSession
    headers = {"Authorization": f"Bearer {token}"}
    import httpx2
    async with httpx2.AsyncClient(headers=headers, timeout=60) as http:
        async with streamable_http_client(API + "/mcp/", http_client=http) as (r, w, *_):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = (await s.list_tools()).tools
                res = await s.call_tool("projects_list", {})
                txt = "".join(getattr(c, "text", "") for c in res.content)
                den = await s.call_tool("license_install", {"token": "x"})
                dtxt = "".join(getattr(c, "text", "") for c in den.content)
    return [t.name for t in tools], txt, dtxt


async def simulate_expiry(srv_env) -> None:
    """Simula a passagem do tempo: a licença ativa passa a ter vencimento no passado (mesma assinatura não serve;
    então instala direto no banco uma chave já vencida emitida pelo emissor, como aconteceria no dia seguinte ao vencimento)."""
    import asyncpg
    gen = [PY, "-m", "tplicgen"]
    env_gen = dict(os.environ, TPLICGEN_HOME=str(WORK / "emissor"), TPLICGEN_PASSPHRASE="frase-do-emissor-simulacao")
    fp = httpx.get(API + "/api/public/bootstrap").json()["license"]["installation_code"]
    past = subprocess.run(gen + ["issue", "--customer", "ACME Ltda", "--fingerprint", fp, "--from", "01/01/2025", "--until", "31/12/2025",
                                 "--modules", "all"], cwd=ROOT / "license-generator", env=env_gen, capture_output=True, text=True,
                          check=True).stdout.strip().splitlines()[-1]
    conn = await asyncpg.connect(DB)
    lid = await conn.fetchval("""INSERT INTO lic.licenses (license_id, seq, customer, edition, modules, limits, fingerprint, valid_from, valid_until, token)
                                 VALUES (gen_random_uuid(), 0, 'ACME Ltda', 'sim', '{}', '{}', $1, now() - interval '1 year', now() - interval '1 day', $2)
                                 RETURNING id""", fp, past)
    await conn.execute("UPDATE lic.state SET active_license_id=$1, mac=NULL WHERE id=1", lid)
    await conn.close()


async def simulate_clock_rollback(srv_env) -> None:
    import asyncpg
    conn = await asyncpg.connect(DB)
    # o servidor já viu um instante "no futuro" (equivalente a alguém atrasar o relógio do Windows depois)
    await conn.execute("UPDATE lic.state SET last_seen_at = now() + interval '3 days' WHERE id=1")
    await conn.close()


def write_report() -> None:
    ok = sum(1 for _, c, _ in results if c)
    lines = [f"# Relatório da simulação ponta a ponta · TestPilot AI", "",
             f"Executado em {datetime.now():%d/%m/%Y %H:%M} · **{ok} de {len(results)} verificações passaram**", "",
             "| # | Verificação | Resultado | Detalhe |", "|---|---|---|---|"]
    for i, (n, c, d) in enumerate(results, 1):
        lines.append(f"| {i} | {n} | {'✅' if c else '❌'} | {' '.join(d.replace('|', '/').split())[:160]} |")
    (ROOT / "sim" / "RELATORIO_SIMULACAO.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{ok}/{len(results)} verificações OK")


if __name__ == "__main__":
    main()
