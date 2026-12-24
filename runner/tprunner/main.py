"""Runner das máquinas de execução (Windows 10/11, Windows Server 2016+ ou Linux).

Leve: um processo Python, sem banco local. Faz heartbeat com telemetria, pega trabalhos da fila do servidor,
roda scripts pytest determinísticos ou sessões de agente, e transmite passos, evidências e logs em tempo real.

Configuração (variáveis ou runner.json ao lado):
  TP_SERVER=http://servidor:8470   TP_RUNNER_TOKEN=tpm_...   TP_SLOTS=2   TP_WORK_DIR=C:\\TestPilotRunner
"""
from __future__ import annotations

import io
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from pathlib import Path

import httpx

VERSION = "1.4.0"


def load_config() -> dict:
    cfg = {}
    f = Path(os.environ.get("TP_RUNNER_CONFIG", Path(__file__).with_name("runner.json")))
    if f.exists():
        cfg = json.loads(f.read_text(encoding="utf-8-sig"))
    env = {"server": "TP_SERVER", "token": "TP_RUNNER_TOKEN", "slots": "TP_SLOTS", "work_dir": "TP_WORK_DIR",
           "browser_mode": "TP_BROWSER_MODE", "profile_dir": "TP_BROWSER_PROFILE_DIR", "cdp_url": "TP_CDP_URL",
           "browser_channel": "TP_BROWSER_CHANNEL", "browser_executable": "TP_BROWSER_EXECUTABLE", "headless": "TP_HEADLESS",
           "proxy": "TP_PROXY", "no_proxy": "TP_NO_PROXY", "ca_bundle": "TP_CA_BUNDLE", "system_trust": "TP_SYSTEM_TRUST"}
    for k, e in env.items():
        if os.environ.get(e):
            cfg[k] = os.environ[e]
    cfg.setdefault("slots", 2)
    cfg.setdefault("work_dir", str(Path.home() / "TestPilotRunner"))
    cfg.setdefault("headless", "1")
    return cfg


def detect_capabilities(cfg: dict) -> list[str]:
    caps = ["python", "http"]
    try:
        import playwright  # noqa: F401
        if cfg.get("browser_channel") or cfg.get("browser_executable") or _playwright_browser_installed():
            caps.append("browser")
    except ImportError:
        pass
    if os.name == "nt":
        try:
            import pywinauto  # noqa: F401
            caps.append("desktop")
        except ImportError:
            pass
    try:
        import rapidocr_onnxruntime  # noqa: F401
        caps.append("ocr")
    except ImportError:
        pass
    try:   # Chrome/Edge instalado: permite rodar no navegador do próprio usuário (sistemas que bloqueiam o Playwright)
        from testpilot_kit import find_user_browser
        if cfg.get("browser_mode") in ("profile", "attach") or cfg.get("browser_executable") or find_user_browser():
            caps.append("user_browser")
    except Exception:  # noqa: BLE001
        if cfg.get("browser_mode") in ("profile", "attach"):
            caps.append("user_browser")
    caps.append("agent")  # o agente embutido sempre existe (usa a IA do servidor ou o planejador determinístico)
    if shutil.which("picoclaw"):
        caps.append("picoclaw")
    try:   # FreeFall (opcional, MIT): agente de tela, instalado num ambiente isolado do Provixa
        from tprunner.engines.freefall import freefall_exe
        if freefall_exe(cfg):
            caps.append("freefall")
    except Exception:  # noqa: BLE001
        pass
    # mouse e teclado reais do Windows: só numa sessão de usuário (serviço do Windows não tem área de trabalho)
    if sys.platform == "win32" and cfg.get("os_input", True) is not False and _interactive_desktop():
        caps.append("os_input")
    return caps


def _interactive_desktop() -> bool:
    try:
        import ctypes
        sid = ctypes.c_ulong(0)
        ok = ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))  # type: ignore[attr-defined]
        return bool(ok) and sid.value != 0          # sessão 0 = serviços: sem tela nem mouse
    except Exception:  # noqa: BLE001
        return False


def _playwright_browser_installed() -> bool:
    base = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ("AppData/Local/ms-playwright" if os.name == "nt" else ".cache/ms-playwright")))
    return base.exists() and any(base.glob("chromium*"))


def metrics() -> dict:
    import psutil
    disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/")
    net = psutil.net_io_counters()
    m = {"cpu": psutil.cpu_percent(interval=None), "ram": psutil.virtual_memory().percent, "disk": disk.percent,
         "net_bytes": net.bytes_sent + net.bytes_recv}
    try:
        temps = psutil.sensors_temperatures() if hasattr(psutil, "sensors_temperatures") else {}
        vals = [t.current for arr in temps.values() for t in arr if t.current]
        m["temp_c"] = max(vals) if vals else None
    except Exception:  # noqa: BLE001
        m["temp_c"] = None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=3)
        m["gpu"] = float(out.stdout.strip().splitlines()[0]) if out.returncode == 0 else None
    except Exception:  # noqa: BLE001
        m["gpu"] = None
    return m


class Runner:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.http = httpx.Client(base_url=cfg["server"].rstrip("/"), headers={"X-Runner-Token": cfg["token"]}, timeout=60)
        self.slots = 1 if cfg.get("browser_mode") in ("profile", "attach") else int(cfg["slots"])
        self.active: dict[int, threading.Thread] = {}
        self.user_browser_lock = threading.Lock()   # um caso por vez no navegador do usuário (um perfil, uma janela)
        self.abort: set[int] = set()
        self.approvals: dict[int, str] = {}
        self.caps = detect_capabilities(cfg)
        self.work = Path(cfg["work_dir"])
        self.work.mkdir(parents=True, exist_ok=True)
        self._last_net = None
        self.license = "unknown"
        self.stop = threading.Event()
        self.pending_human: dict[int, tuple[str, int]] = {}

    # ---------- servidor ----------
    def post(self, path: str, **kw):
        r = self.http.post(path, **kw)
        r.raise_for_status()
        return r.json()

    def heartbeat(self) -> None:
        import psutil
        m = metrics()
        now = time.time()
        if self._last_net:
            dt = now - self._last_net[0]
            m["net_kbps"] = round((m["net_bytes"] - self._last_net[1]) * 8 / 1000 / max(dt, 0.1), 1)
        self._last_net = (now, m.pop("net_bytes"))
        body = {"hostname": socket.gethostname(), "os": f"{platform.system()} {platform.release()}", "capabilities": self.caps,
                "cpu_cores": psutil.cpu_count(), "ram_gb": round(psutil.virtual_memory().total / 2**30), "version": VERSION,
                "metrics": m, "active_slots": len(self.active)}
        res = self.post("/api/runner/heartbeat", json=body)
        self.abort.update(res.get("abort_case_runs", []))
        for a in res.get("approvals", []):
            self.approvals[a["id"]] = a["decision"]
        self.license = res.get("license", "unknown")
        for aid, decision in list(self.approvals.items()):   # pessoa resolveu o desafio / decidiu
            item = self.pending_human.pop(aid, None)
            if item:
                path, cr = item
                Path(path).write_text(json.dumps({"decision": decision}), encoding="utf-8")
                self.approvals.pop(aid, None)
                try:
                    self.events([{"type": "case_status", "case_run_id": cr, "status": "running"}])
                except Exception:  # noqa: BLE001
                    pass

    def events(self, evs: list[dict]) -> list[dict]:
        return self.post("/api/runner/events", json={"events": evs}).get("results", [])

    def evidence(self, case_run_id: int, kind: str, path: Path) -> None:
        with path.open("rb") as f:
            self.http.post("/api/runner/evidence", data={"case_run_id": case_run_id, "kind": kind, "name": path.name},
                           files={"file": (path.name, f)}).raise_for_status()

    # ---------- laço principal ----------
    def run_forever(self) -> None:
        print(f"Provixa.IA runner {VERSION} · {socket.gethostname()} · capacidades: {', '.join(self.caps)}")
        threading.Thread(target=self._hb_loop, daemon=True).start()
        while not self.stop.is_set():
            free = self.slots - len(self.active)
            if free > 0 and self.license == "active":
                try:
                    jobs = self.post("/api/runner/lease", json={"slots": free}).get("jobs", [])
                except Exception as e:  # noqa: BLE001
                    print("lease falhou:", e)
                    jobs = []
                for job in jobs:
                    t = threading.Thread(target=self._run_job, args=(job,), daemon=True)
                    self.active[job["id"]] = t
                    t.start()
            self.stop.wait(1.0 if self.active else 2.0)
            for jid, t in list(self.active.items()):
                if not t.is_alive():
                    self.active.pop(jid, None)

    def _hb_loop(self) -> None:
        while not self.stop.is_set():
            try:
                self.heartbeat()
            except Exception as e:  # noqa: BLE001
                print("heartbeat falhou:", e)
            self.stop.wait(5)

    def _extend_loop(self, job_id: int, done: threading.Event) -> None:
        while not done.wait(30):
            try:
                self.post(f"/api/runner/jobs/{job_id}/extend")
            except Exception:  # noqa: BLE001
                pass

    def job_env(self, job: dict) -> dict:
        """Ambiente do caso: política de evidências do servidor, credencial do ambiente e header de liberação.
        Os valores secretos vêm do cofre do servidor só para este trabalho e só existem no processo do teste."""
        env: dict[str, str] = {}
        ev = job.get("evidence") or {}
        for key, var in (("trace", "TP_TRACE"), ("console", "TP_CONSOLE"), ("network", "TP_NETWORK"), ("a11y", "TP_A11Y"),
                         ("perf", "TP_PERF"), ("mask_sensitive", "TP_MASK"), ("video", "TP_VIDEO"), ("ux", "TP_UX")):
            if key in ev:
                env[var] = "1" if ev[key] else "0"
        if ev.get("mask_selectors"):
            env["TP_MASK_SELECTORS"] = json.dumps(ev["mask_selectors"])
        env["TP_CASE_CODE"] = str(job.get("case_code") or "")
        env["TP_INPUT_MODE"] = str(job.get("input_mode") or "fast")
        env["TP_SECURITY_ACTIVE"] = "1" if job.get("security_active") else "0"
        for key, var in (("viewport", "TP_VIEWPORT"), ("timezone", "TP_TIMEZONE"), ("clock", "TP_CLOCK"), ("random_seed", "TP_RANDOM_SEED")):
            if (job.get("browser") or {}).get(key):
                env[var] = str(job["browser"][key])
        if job.get("credential_secret_id") or job.get("ephemeral_credential"):
            try:
                req = {"job_id": job["id"], "ephemeral": True} if job.get("ephemeral_credential") else \
                    {"job_id": job["id"], "secret_id": job["credential_secret_id"]}
                v = self.post("/api/runner/secret", json=req)["value"]
                user, pw = parse_credential(v)
                env["TP_CRED_USER"], env["TP_CRED_PASS"] = user, pw
            except Exception as e:  # noqa: BLE001
                print("credencial indisponível:", e)
        if job.get("bypass_header") and job.get("bypass_secret_id"):
            try:
                v = self.post("/api/runner/secret", json={"job_id": job["id"], "secret_id": job["bypass_secret_id"]})["value"]
                env["TP_EXTRA_HEADERS"] = json.dumps({job["bypass_header"]: v})
            except Exception as e:  # noqa: BLE001
                print("bypass indisponível:", e)
        return env

    def watch_human(self, cr: int, events_file: Path, done: threading.Event) -> None:
        """Acompanha pedidos de intervenção humana (ex.: CAPTCHA com chave real) e abre a aprovação no servidor."""
        pos = 0
        while not done.wait(0.5):
            if not events_file.exists():
                continue
            with events_file.open("rb") as f:
                f.seek(pos)
                chunk = f.read()
            cut = chunk.rfind(b"\n") + 1   # só consome linhas completas (o pytest pode estar no meio de uma escrita)
            pos += cut
            for ln in chunk[:cut].decode("utf-8", errors="replace").splitlines():
                if not ln.strip():
                    continue
                try:
                    ev = json.loads(ln)
                except ValueError:
                    continue
                if ev.get("type") != "human_needed":
                    continue
                try:
                    res = self.events([{"type": "approval_request", "kind": "human_challenge", "case_run_id": cr,
                                        "action": {"vendor": ev.get("vendor"), "headless": ev.get("headless")}, "reason": ev["reason"]},
                                       {"type": "case_status", "case_run_id": cr, "status": "waiting_human"}])
                    aid = res[0].get("approval_id")
                    if aid:
                        self.pending_human[aid] = (str(events_file.with_name("resume.json")), cr)
                except Exception as e:  # noqa: BLE001
                    print("pedido humano falhou:", e)

    def browser_mode(self, job: dict) -> str | None:
        """Navegador do caso: o escolhido na execução vale mais que o padrão desta máquina."""
        return job.get("browser_mode") or self.cfg.get("browser_mode")

    def _browser_slot(self, job: dict):
        import contextlib
        return self.user_browser_lock if self.browser_mode(job) in ("profile", "attach") else contextlib.nullcontext()

    def _run_job(self, job: dict) -> None:
        done = threading.Event()
        threading.Thread(target=self._extend_loop, args=(job["id"], done), daemon=True).start()
        ok, err = True, None
        try:
            if job["kind"] == "map_app":
                if job.get("app_kind") == "desktop":
                    from tprunner.desktop import explore
                    pages = explore(job["executable"])
                else:
                    from tprunner.crawler import crawl
                    pages = crawl(job["base_url"], int(job.get("max_pages", 30)), self.cfg)
                self.post("/api/runner/map_result", json={"map_run_id": job["map_run_id"], "pages": pages})
            elif job["kind"] == "agent_session" or job.get("mode") == "agent":
                from tprunner.agent import run_agent_job
                with self._browser_slot(job):
                    run_agent_job(self, job)
            else:
                with self._browser_slot(job):
                    self._run_script(job)
        except Exception as e:  # noqa: BLE001
            ok, err = False, f"{e}\n{traceback.format_exc()[-1200:]}"
            print(f"trabalho {job['id']} ({job['kind']}) falhou: {e}")
            if job.get("case_run_id"):
                try:
                    self.events([{"type": "case_finished", "case_run_id": job["case_run_id"], "status": "error",
                                  "error": {"message": str(e)[:500]}}])
                except Exception:  # noqa: BLE001
                    pass
        finally:
            done.set()
            try:
                self.post(f"/api/runner/jobs/{job['id']}/done", json={"ok": ok, "error": err})
            except Exception:  # noqa: BLE001
                pass

    _ws_locks: dict = {}
    _ws_guard = threading.Lock()

    def _workspace(self, artifact_id: int) -> Path:
        d = self.work / "artefatos" / str(artifact_id)
        with self._ws_guard:
            lock = self._ws_locks.setdefault(artifact_id, threading.Lock())
        with lock:                     # casos paralelos do mesmo artefato: um extrai, os outros esperam
            if (d / "conftest.py").exists():
                return d
            r = self.http.get(f"/api/runner/artifact/{artifact_id}.zip")
            r.raise_for_status()
            tmp = d.with_name(f"{d.name}.tmp-{os.getpid()}")
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            root = os.path.normcase(os.path.abspath(tmp))
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                for member in z.namelist():      # nenhum arquivo do pacote pode cair fora da pasta do artefato
                    target = os.path.normcase(os.path.abspath(os.path.join(root, member)))
                    if os.path.isabs(member) or ":" in member or not (target == root or target.startswith(root + os.sep)):
                        shutil.rmtree(tmp, ignore_errors=True)
                        raise RuntimeError(f"Pacote de artefato com caminho inválido: {member}")
                z.extractall(tmp)
            shutil.rmtree(d, ignore_errors=True)  # resto de extração incompleta anterior
            os.replace(tmp, d)                    # só aparece completo
        return d

    def _run_script(self, job: dict) -> None:
        cr = job["case_run_id"]
        ws = self._workspace(job["artifact_id"])
        run_dir = self.work / "execucoes" / str(cr)
        if run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)
        run_dir.mkdir(parents=True)
        events_file = run_dir / "events.jsonl"
        hdone = threading.Event()
        threading.Thread(target=self.watch_human, args=(cr, events_file, hdone), daemon=True).start()
        env = dict(os.environ, **self.job_env(job), TP_BASE_URL=job.get("base_url") or "", TP_EVIDENCE_DIR=str(run_dir / "evidencias"),
                   TP_EVENTS_FILE=str(events_file), TP_CASE_RUN_ID=str(cr), TP_OBJECTS=str(ws / "objects.json"), TP_STEP_OFFSET="0",
                   TP_MODULES=",".join(job.get("modules", [])), TP_HEADLESS=str(self.cfg.get("headless", "1")),
                   TP_APP_KIND=job.get("app_kind") or "web", TP_EXECUTABLE=job.get("executable") or "",
                   PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parent.parent), os.environ.get("PYTHONPATH", "")]))
        if self.cfg.get("browser_channel"):
            env["TP_BROWSER_CHANNEL"] = self.cfg["browser_channel"]
        for k, e in (("browser_mode", "TP_BROWSER_MODE"), ("profile_dir", "TP_BROWSER_PROFILE_DIR"), ("cdp_url", "TP_CDP_URL")):
            if self.cfg.get(k):
                env[e] = str(self.cfg[k])
        if self.browser_mode(job):
            env["TP_BROWSER_MODE"] = self.browser_mode(job)
        if self.cfg.get("browser_executable"):
            env["TP_BROWSER_EXECUTABLE"] = self.cfg["browser_executable"]
        self.events([{"type": "case_started", "case_run_id": cr, "attempt": job.get("attempt", 1), "case_code": job["case_code"]}])
        t0 = time.time()
        # saída direto em arquivo: com PIPE lido só no fim, um traceback maior que o buffer do pipe (~4 KB no Windows)
        # deixava o pytest travado para sempre no flush final
        log_path = run_dir / "pytest.log"
        log_fh = log_path.open("w", encoding="utf-8", errors="replace")
        proc = subprocess.Popen([sys.executable, "-m", "pytest", job["test_file"], "-q", "-p", "no:cacheprovider", "--no-header",
                                 "-rN", f"--junitxml={run_dir / 'junit.xml'}"], cwd=ws, env=env,
                                stdout=log_fh, stderr=subprocess.STDOUT, text=True)
        pos, result, uploaded = 0, None, set()
        while True:
            finished = proc.poll() is not None
            if cr in self.abort:
                proc.kill()
                result = {"status": "aborted", "message": "Interrompido pelo usuário"}
                break
            if events_file.exists():
                with events_file.open("rb") as f:
                    f.seek(pos)
                    chunk = f.read()
                cut = chunk.rfind(b"\n") + 1   # só linhas completas; o resto fica para a próxima leitura
                pos += cut
                batch = []
                for ln in chunk[:cut].decode("utf-8", errors="replace").splitlines():
                    if not ln.strip():
                        continue
                    try:
                        ev = json.loads(ln)
                    except ValueError:
                        continue
                    if ev["type"] in ("step", "log", "case_quality"):
                        batch.append(ev)
                    elif ev["type"] == "case_result":
                        result = ev
                    elif ev["type"] == "evidence_file" and ev["path"] not in uploaded:
                        uploaded.add(ev["path"])
                        try:
                            ep = Path(ev["path"]).resolve()
                            if not ep.is_relative_to(run_dir.resolve()) or not ep.is_file():   # só arquivos desta execução
                                continue
                            self.evidence(cr, ev["kind"], ep)
                        except Exception:  # noqa: BLE001
                            pass
                if batch:
                    self.events(batch)
            if finished:
                break
            time.sleep(0.3)
        hdone.set()
        if proc.poll() is None:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        log_fh.close()
        out = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
        for f in [run_dir / "pytest.log", run_dir / "junit.xml", *sorted((run_dir / "evidencias").glob("*.txt"))]:
            if f.exists():
                try:
                    self.evidence(cr, "log", f)
                except Exception:  # noqa: BLE001
                    pass
        if result is None:
            result = {"status": "error", "message": out[-1500:] or f"pytest terminou com código {proc.returncode}"}
        status = {"passed": "passed", "failed": "failed", "skipped": "skipped", "aborted": "aborted"}.get(result["status"], "error")
        if status in ("failed", "error", "skipped") and job.get("engine") == "auto" and "agents" in job.get("modules", []):
            # decisão automática: falha de AUTOMAÇÃO (não do produto) passa para o motor seguinte (tprunner.router)
            from tprunner.router import escalate
            if escalate(self, job, "script", status, result.get("message") or ""):
                return
        if status == "skipped" and "requer agente" in (result.get("message") or "") and "agents" in job.get("modules", []):
            from tprunner.agent import run_agent_job
            job = {**job, "mode": "agent", "resume_from_script": True}
            run_agent_job(self, job)
            return
        self.events([{"type": "case_finished", "case_run_id": cr, "status": status, "duration_ms": int((time.time() - t0) * 1000),
                      "error": {"message": result.get("message")} if status in ("failed", "error") else None}])


def parse_credential(v: str) -> tuple[str, str]:
    """Credencial do ambiente: JSON {"usuario","senha"}, "usuario:senha", "usuario / senha" ou duas linhas.
    Rótulos como "user:", "login:", "senha:" são aceitos."""
    v = (v or "").strip()
    try:
        d = json.loads(v)
        if isinstance(d, dict):
            u = d.get("usuario") or d.get("user") or d.get("login") or d.get("email") or ""
            return str(u), str(d.get("senha") or d.get("password") or d.get("pass") or "")
    except ValueError:
        pass
    import re as _re
    lab = _re.compile(r"^\s*(usu[aá]rio|user(name)?|login|e-?mail|senha|password|pass)\s*[:=]\s*", _re.I)
    lines = [ln for ln in _re.split(r"[\r\n]+", v) if ln.strip()]
    if len(lines) >= 2:
        vals = {}
        for ln in lines:
            m = lab.match(ln)
            k = (m.group(1).lower() if m else "")
            val = lab.sub("", ln).strip()
            vals["pw" if k.startswith(("senha", "pass")) else "user" if k else ("user" if "user" not in vals else "pw")] = val
        return vals.get("user", ""), vals.get("pw", "")
    for sep in (" / ", "|", " "):
        if sep in v:
            a, b = v.split(sep, 1)
            return lab.sub("", a).strip(), lab.sub("", b).strip()
    if ":" in v and "@" in v.split(":", 1)[0]:
        a, b = v.split(":", 1)
        return a.strip(), b.strip()
    return "", v


def main() -> None:
    cfg = load_config()
    from tprunner import netcfg
    net = netcfg.apply(proxy=cfg.get("proxy") or None, no_proxy=cfg.get("no_proxy") or None,
                       ca_bundle=cfg.get("ca_bundle") or None, system_trust=str(cfg.get("system_trust", "1")) not in ("0", "false"))
    if cfg.get("ca_bundle"):
        os.environ["TP_CA_BUNDLE"] = cfg["ca_bundle"]
    print(f"rede: certificados do Windows {'ativos' if net['system_trust'] else 'INATIVOS (' + str(net['error']) + ')'}"
          f"{' · proxy ' + net['proxy'] if net['proxy'] else ''}{' · CAs extras ' + net['ca_bundle'] if net['ca_bundle'] else ''}")
    if not cfg.get("server") or not cfg.get("token"):
        sys.exit("Configure TP_SERVER e TP_RUNNER_TOKEN (ou runner.json).")
    Runner(cfg).run_forever()


if __name__ == "__main__":
    main()
