"""Agente de execução leve (embutido). Decide a próxima ação a cada passo, com limites e aprovação humana.

Motores:
  builtin  — este módulo. Planejamento: IA configurada no servidor (rota "agent") ou, sem IA, um interpretador
             determinístico de frases em português ("clique em ...", "preencha ... com ...", "verifique ...").
  picoclaw — opcional (MIT, binário Go). Usa as mesmas ferramentas via MCP (tprunner.mcp_tools), com os
             mesmos limites e aprovações. Escolha em Configurações → Motor de IA → Agentes de execução (ou, na
             máquina, TP_AGENT_ENGINE=picoclaw). Ver docs/AGENTE-PICOCLAW.md.
  freefall — opcional (MIT). Agente de tela: vê a imagem do navegador do teste e age por mouse/teclado (do navegador ou
             reais do Windows), com o portão de segurança dele e os limites/aprovações do Provixa. Ver docs/AGENTE-FREEFALL.md.
Ferramentas: navegador (Playwright) e desktop Windows (pywinauto, se instalado). OCR quando liberado.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any

RISKY = re.compile(r"\b(enviar|envie|excluir|exclua|apagar|delete|remover|pagar|transferir|send|aprovar pagamento)\b", re.I)

NL = [
    ("open", re.compile(r'^(?:abr(?:a|ir)|acesse|acessar|navegue para)\s+(?:a\s+)?(?:p[aá]gina|tela|rota)?\s*"?(\S+?)"?\.?$', re.I)),
    ("fill", re.compile(r'^(?:preencha|preencher|digite|informe|insira)\s+(?:o\s+campo\s+|em\s+)?"([^"]+)"\s+com\s+"([^"]*)"', re.I)),
    ("select", re.compile(r'^(?:selecione|escolha)\s+"([^"]*)"\s+em\s+"([^"]+)"', re.I)),
    ("click", re.compile(r'^(?:clique|clicar|pressione|aperte)\s+(?:em|no|na|o|a)?\s*(?:bot[aã]o\s+)?"([^"]+)"', re.I)),
    ("expect_text", re.compile(r'^(?:verifique|confirme|valide|garanta)\s+(?:que\s+)?(?:aparece|aparecer|exibe|mostra|o\s+texto)?\s*"([^"]+)"', re.I)),
    ("expect_text", re.compile(r'^deve\s+(?:aparecer|exibir|mostrar)\s+"([^"]+)"', re.I)),
    ("check", re.compile(r'^(?:marque|marcar|ative)\s+(?:a\s+op[cç][aã]o\s+)?"([^"]+)"', re.I)),
    ("wait", re.compile(r'^(?:aguarde|espere)\s+(\d+)\s*s', re.I)),
]
DSL = [
    ("open", re.compile(r'^abrir\s+(\S+)$', re.I)),
    ("fill", re.compile(r'^preencher\s+"([^"]+)"\s+com\s+"([^"]*)"$', re.I)),
    ("click", re.compile(r'^clicar(?:\s+em)?\s+"([^"]+)"$', re.I)),
    ("expect_text", re.compile(r'^verificar\s+texto\s+"([^"]+)"$', re.I)),
]


def interpret(step: str) -> dict | None:
    s = step.strip().rstrip(".")
    for kind, rx in DSL + NL:
        m = rx.match(s)
        if m:
            args = list(m.groups())
            if kind == "select":
                args = [args[1], args[0]]
            return {"tool": kind, "args": args}
    return None


class Guardrails:
    def __init__(self, cfg: dict | None):
        cfg = cfg or {}
        self.max_actions = int(cfg.get("max_actions_per_step", 25))
        self.max_seconds = int(cfg.get("max_minutes", 45)) * 60
        self.approval_words = cfg.get("approval_for") or []
        self.started = time.time()
        # anti-loop ("Ralph loop"): o agente repetindo a mesma ação, ou girando num ciclo curto, sem progresso
        self.max_repeat = int(cfg.get("max_same_action", 3))
        self.history: list[str] = []

    def loop_check(self, action: dict) -> str | None:
        sig = f"{action.get('tool')}|{'|'.join(str(a)[:120] for a in action.get('args', []))}".lower()
        self.history.append(sig)
        h = self.history[-12:]
        limit = self.max_repeat
        if re.search(r"pr[oó]xim|avan[cç]ar|continuar|seguinte|next", sig):
            limit = max(limit, 10)        # assistentes de várias etapas: "Próximo" repetido é o caminho normal
        if len(h) >= limit and len(set(h[-limit:])) == 1:
            return f"repetiu {self.max_repeat}× a mesma ação ({sig[:80]})"
        for period in (2, 3):     # A,B,A,B,A,B  ou  A,B,C,A,B,C,A,B,C
            n = period * 3
            if len(h) >= n and all(h[-n + i] == h[-n + i % period] for i in range(n)) and len(set(h[-period:])) > 1:
                return f"ciclo de {period} ações repetido 3× sem progresso"
        return None

    def needs_approval(self, step: str, action: dict) -> bool:
        """Só ações que disparam algo (clique) em elementos cujo texto indica envio, exclusão, pagamento..."""
        if action.get("tool") != "click":
            return False
        label = " ".join(map(str, action.get("args", [])))
        return bool(RISKY.search(label)) or any(w.lower() in label.lower() for w in self.approval_words)

    def timed_out(self) -> bool:
        return time.time() - self.started > self.max_seconds


SECRET_ENV = ("TP_RUNNER_TOKEN", "TP_TOKEN", "TP_EXTRA_HEADERS", "TP_SERVER", "TP_SETUP_TOKEN")


def safe_env() -> dict:
    """Ambiente para processos de terceiros: sem token do runner nem segredos de testes."""
    return {k: v for k, v in os.environ.items() if k not in SECRET_ENV and not k.startswith("TP_SECRET_")}


def run_agent_job(runner, job: dict) -> None:
    # a máquina pode forçar o motor (TP_AGENT_ENGINE); senão vale a configuração do servidor enviada no job
    engine = os.environ.get("TP_AGENT_ENGINE") or job.get("forced_engine") or job.get("engine") or "builtin"
    os.environ["TP_STEP_OFFSET"] = str(int(job.get("step_offset") or 0))
    if engine == "auto":
        # decisão automática (tprunner.router): o motivo fica registrado no caso
        from tprunner.router import initial_agent_engine
        engine, why = initial_agent_engine(runner, job)
        runner.events([{"type": "log", "case_run_id": job["case_run_id"], "level": 20,
                        "message": f"Motor escolhido automaticamente: {engine} — {why}"}])
    if engine == "picoclaw":
        from tprunner.engines.picoclaw import run_picoclaw
        return run_picoclaw(runner, job)
    if engine == "freefall":
        from tprunner.engines.freefall import run_freefall
        return run_freefall(runner, job)
    return _run_builtin(runner, job)


def _run_builtin(runner, job: dict) -> None:
    from testpilot_kit import TP, StepFailed

    cr = job["case_run_id"]
    run_dir = runner.work / "execucoes" / f"{cr}_agente"
    run_dir.mkdir(parents=True, exist_ok=True)
    os.environ.update(TP_BASE_URL=job.get("base_url") or "", TP_EVIDENCE_DIR=str(run_dir / "evidencias"),
                      TP_EVENTS_FILE=str(run_dir / "events.jsonl"), TP_CASE_RUN_ID=str(cr),
                      TP_MODULES=",".join(job.get("modules", [])), TP_HEADLESS=str(runner.cfg.get("headless", "1")))
    if runner.cfg.get("browser_channel"):
        os.environ["TP_BROWSER_CHANNEL"] = runner.cfg["browser_channel"]
    if runner.cfg.get("browser_executable"):
        os.environ["TP_BROWSER_EXECUTABLE"] = runner.cfg["browser_executable"]
    os.environ.update(runner.job_env(job))
    for k, e in (("browser_mode", "TP_BROWSER_MODE"), ("profile_dir", "TP_BROWSER_PROFILE_DIR"), ("cdp_url", "TP_CDP_URL")):
        if runner.cfg.get(k):
            os.environ[e] = str(runner.cfg[k])
    if runner.browser_mode(job):
        os.environ["TP_BROWSER_MODE"] = runner.browser_mode(job)
    tp = TP()
    import threading
    hdone = threading.Event()
    threading.Thread(target=runner.watch_human, args=(cr, tp.events_file, hdone), daemon=True).start()
    guard = Guardrails(job.get("guardrails"))
    if not job.get("resume_from_script"):
        runner.events([{"type": "case_started", "case_run_id": cr, "attempt": job.get("attempt", 1)}])
    sess = runner.events([{"type": "agent_session_started", "case_run_id": cr, "engine": "builtin",
                           "guardrails": {"max_actions_per_step": guard.max_actions, "max_minutes": guard.max_seconds // 60}}])
    session_id = sess[0].get("session_id") if sess else None
    ordn = 0

    def act(kind: str, payload: dict) -> None:
        nonlocal ordn
        ordn += 1
        if session_id:
            runner.events([{"type": "agent_action", "session_id": session_id, "ord": ordn, "kind": kind, "payload": payload}])

    steps = job.get("steps") or []
    goal = job.get("title") or ""
    if not steps:
        steps = [s.strip() for s in re.split(r"[\n;]+", job.get("instructions") or "") if s.strip()] or [goal]
    t0 = time.time()
    status, error = "passed", None
    try:
        for i, step in enumerate(steps, 1):
            if cr in runner.abort:
                status, error = "aborted", "Interrompido pelo usuário"
                break
            if guard.timed_out():
                status, error = "failed", "Tempo máximo do agente excedido"
                break
            action = interpret(step)
            act("thought", {"step": step, "plan": action or "pedir à IA do servidor"})
            from_ai = action is None
            if action is None:
                action = _ask_server(runner, goal, step, tp)
                if action:
                    act("thought", {"source": "ia", "plan": action})
            if action is None:
                # sem IA que entenda o passo o caso não foi testado: fica bloqueado (não é defeito do app nem falha do teste)
                act("blocked", {"step": step})
                if not job.get("steps"):
                    # caso criado só a partir da regra/requisito (o plano não tem passos para ele): a causa real é a falta de passos
                    status, error = "blocked", (f"Não executado: “{(job.get('title') or step)[:160]}” não tem passos no plano — só a "
                                                "descrição da regra. Escreva os passos no plano (ex.: preencher/clicar/verificar) "
                                                "ou configure um provedor de IA para o agente explorar (Administração → IA, tarefa Agente)")
                else:
                    status, error = "blocked", (f"Não executado: o passo “{step[:160]}” não está numa forma que o script entenda "
                                                "(ex.: clicar \"Salvar\", preencher \"Campo\" com \"valor\") e não há provedor de IA para o "
                                                "agente interpretá-lo (Administração → IA, tarefa Agente)")
                break
            loop = guard.loop_check(action) if from_ai else None
            if loop:
                act("loop_detected", {"reason": loop})
                status, error = "failed", f"Agente interrompido: {loop}"
                break
            if guard.needs_approval(step, action):
                aid = runner.events([{"type": "approval_request", "session_id": session_id, "case_run_id": cr, "action": action,
                                      "reason": f"Ação sensível: {step}"}])[0].get("approval_id")
                act("approval_request", {"approval_id": aid, "step": step})
                decision = _wait_approval(runner, aid, cr)
                runner.events([{"type": "case_status", "case_run_id": cr, "status": "running"}])
                act("approval_result", {"decision": decision})
                if decision == "deny":
                    status, error = "blocked", f"Ação negada pelo usuário: {step}"
                    break
                if decision == "skip":
                    continue
            with _step_ctx(tp, i, step):
                getattr(tp, action["tool"])(*action["args"])
                act(action["tool"], {"args": action["args"], "locator": tp._locator_used})
            _flush(runner, tp, cr)
        if status == "passed" and job.get("expected"):
            m = re.search(r'"([^"]+)"', job["expected"])
            if m:
                with _step_ctx(tp, len(steps) + 1, f'verificar resultado esperado "{m.group(1)}"'):
                    tp.expect_text(m.group(1))
    except (StepFailed, AssertionError) as e:
        status, error = "failed", str(e)
    except Exception as e:  # noqa: BLE001
        status, error = "error", str(e)[:800]
    finally:
        hdone.set()
        _flush(runner, tp, cr)
        tp.close()
        if session_id:
            runner.events([{"type": "agent_session_finished", "session_id": session_id, "status": "finished" if status == "passed" else "failed"}])
        from tprunner.router import escalate
        if status != "passed" and escalate(runner, job, "builtin", status, error or ""):
            return                                   # o motor seguinte assumiu o caso (e fecha o resultado)
        runner.events([{"type": "case_finished", "case_run_id": cr, "status": status, "duration_ms": int((time.time() - t0) * 1000),
                        "error": {"message": error} if error else None}])


class _step_ctx:
    def __init__(self, tp, n, name):
        self.cm = tp.step(n, name)

    def __enter__(self):
        return self.cm.__enter__()

    def __exit__(self, *exc):
        return self.cm.__exit__(*exc)


_pos: dict[int, int] = {}


def _flush(runner, tp, cr: int, evidence_root=None) -> None:
    f = tp.events_file
    if not f.exists():
        return
    with f.open(encoding="utf-8") as fh:
        fh.seek(_pos.get(cr, 0))
        lines = fh.readlines()
        _pos[cr] = fh.tell()
    from pathlib import Path
    steps = []
    for ln in lines:
        ev = json.loads(ln)
        if ev["type"] in ("step", "log"):
            steps.append(ev)
        elif ev["type"] == "evidence_file":
            try:
                p = Path(ev["path"]).resolve()
                root = Path(evidence_root or f.parent).resolve()
                if not p.is_relative_to(root) or not p.is_file():   # só arquivos da pasta desta execução
                    continue
                runner.evidence(cr, ev["kind"], p)
            except Exception:  # noqa: BLE001
                pass
    if steps:
        runner.events(steps)


def _ask_server(runner, goal: str, step: str, tp) -> dict | None:
    page_text = ""
    try:
        if tp.page:
            page_text = tp.page.inner_text("body")[:6000]
    except Exception:  # noqa: BLE001
        pass
    try:
        r = runner.post("/api/runner/ai_plan", json={"goal": goal, "step": step, "page_text": page_text})
        a = r.get("action")
        if a and a.get("tool") in ("open", "fill", "click", "select", "expect_text", "wait"):
            return {"tool": a["tool"], "args": _norm_wait(a) if a["tool"] == "wait" else a.get("args", [])}
    except Exception:  # noqa: BLE001
        return None
    return None


def _norm_wait(a: dict) -> list:
    """A IA às vezes responde a espera em milissegundos ("wait 2000" para "espere 2 segundos"): acima de 60 vira ms;
    no máximo 30 s por passo do agente."""
    try:
        v = float((a.get("args") or [2])[0])
    except (TypeError, ValueError):
        v = 2.0
    if v > 60:
        v = v / 1000
    return [min(max(v, 0.0), 30.0)]


def _wait_approval(runner, approval_id: int | None, cr: int, timeout_s: int = 1800) -> str:
    end = time.time() + timeout_s
    while time.time() < end:
        if approval_id in runner.approvals:
            return runner.approvals.pop(approval_id)
        if cr in runner.abort:
            return "deny"
        time.sleep(1)
    return "deny"
