"""Motor opcional de agente: FreeFall (https://github.com/walidboulanouar/freefall, MIT, v0.3 — Windows em "preview").

O FreeFall é um agente de tela ("vê a tela e age"): um modelo com visão planeja linhas de comando (clicar em X,Y,
digitar, teclas, rolar) e um decisor rápido julga a segurança de cada ação. Aqui o Provixa faz o papel do CLIENTE do
protocolo v1 dele (WebSocket ws://127.0.0.1:<porta>/v1/session, `protocol/freefall-protocol.v1.json`):

  * O cérebro (`freefall serve`) roda num ambiente Python isolado, iniciado por este runner com um token de dono
    aleatório (FREEFALL_OWNER_TOKEN): só esta sessão é atendida — outro programa local não usa o cérebro nem a chave.
  * O FreeFall NÃO captura a sua tela: o cliente manda só a imagem do navegador do teste (screenshot do Playwright) e a
    tabela de elementos da página (papel, rótulo, placeholder, posição), como a "árvore de acessibilidade" do protocolo.
    Campos de senha não têm valor enviado; a imagem já mostra só os pontos.
  * Modo declarado ao cérebro: "background" ligado a um único app (o navegador do teste). Quem executa é o cliente:
      - executor "playwright" (padrão): mouse/teclado do navegador, sem tocar no cursor da pessoa;
      - executor "os": mouse e teclado REAIS do Windows (testpilot_kit.osinput), para quando o Playwright não serve.
  * Tudo passa pelos limites do Provixa antes de rodar: tempo, orçamento de ações, anti-loop, interrupção pelo usuário e
    aprovação humana para cliques sensíveis (enviar, excluir, pagar…) — além do portão de segurança do próprio FreeFall.
  * O resultado NÃO é o "done" do agente: depois que ele termina, o Provixa confere o resultado esperado na página.
  * Senhas: o texto da tarefa leva {{usuario}}/{{senha}}; o modelo digita o marcador e o cliente troca pelo valor do
    cofre só na hora de digitar — a senha nunca vai para o provedor de IA.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HEADER = struct.Struct(">BdI")          # x-media: kind uint8, ts float64, seq uint32
SCREEN_FRAME = 1
MAX_ELEMENTS = 150
CLIENT = "Provixa.IA runner/1.4"

ELEMENTS_JS = r"""(maxN) => {
  const sel = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],[role=tab],[role=checkbox],[role=radio],' +
              '[role=menuitem],[role=option],[role=combobox],[contenteditable=""],[contenteditable=true],[onclick]';
  const vw = innerWidth, vh = innerHeight, out = [];
  const txt = s => (s || '').replace(/\s+/g, ' ').trim().slice(0, 80);
  const labelOf = e => {
    if (e.getAttribute('aria-label')) return e.getAttribute('aria-label');
    if (e.id) { const l = document.querySelector('label[for="' + CSS.escape(e.id) + '"]'); if (l) return l.innerText; }
    const p = e.closest('label'); if (p && p !== e) return p.innerText;
    return '';
  };
  for (const e of document.querySelectorAll(sel)) {
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.right < 0 || r.top > vh || r.left > vw) continue;
    const st = getComputedStyle(e);
    if (st.visibility === 'hidden' || st.display === 'none' || +st.opacity === 0) continue;
    const tag = e.tagName.toLowerCase(), type = (e.getAttribute('type') || '').toLowerCase();
    const role = e.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'select' ? 'combobox' :
                 tag === 'textarea' ? 'textbox' : tag === 'input' ? (['checkbox','radio','button','submit','file','range'].includes(type) ? type : 'textbox') : tag);
    const el = {role, x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height)};
    const t = txt(tag === 'input' || tag === 'select' || tag === 'textarea' ? '' : e.innerText || e.value);
    if (t) el.title = t;
    const l = txt(labelOf(e)); if (l) el.label = l;
    if (e.placeholder) el.placeholder = txt(e.placeholder);
    if (e.id) el.id = e.id.slice(0, 60);
    if (type !== 'password' && (tag === 'input' || tag === 'textarea') && e.value) el.value = txt(e.value);
    if (tag === 'select' && e.selectedOptions && e.selectedOptions[0]) el.value = txt(e.selectedOptions[0].text);
    if (e.disabled || e.getAttribute('aria-disabled') === 'true') el.enabled = false;
    const dlg = e.closest('dialog,[role=dialog],[role=alertdialog]');
    if (dlg) { el.layer = 'dialog'; el.dialog = txt(dlg.getAttribute('aria-label') || dlg.innerText); }
    out.push(el);
    if (out.length >= maxN) break;
  }
  out.sort((a, b) => (b.layer ? 1 : 0) - (a.layer ? 1 : 0));
  return out.map((e, i) => Object.assign({n: i + 1}, e));
}"""

RISKY = re.compile(r"\b(enviar|excluir|apagar|deletar|remover|pagar|comprar|finalizar|confirmar|transferir|assinar|"
                   r"submit|delete|remove|pay|purchase|send|transfer)\b", re.I)
KEYMAP = {"return": "Enter", "enter": "Enter", "esc": "Escape", "escape": "Escape", "tab": "Tab", "backspace": "Backspace",
          "delete": "Delete", "del": "Delete", "space": " ", "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft",
          "right": "ArrowRight", "pageup": "PageUp", "pagedown": "PageDown", "home": "Home", "end": "End",
          "cmd": "Control", "command": "Control", "ctrl": "Control", "control": "Control", "alt": "Alt", "option": "Alt",
          "shift": "Shift", "win": "Meta", "super": "Meta", "meta": "Meta"}


class FreeFallError(RuntimeError):
    pass


def freefall_exe(runner_cfg: dict | None = None) -> str | None:
    """Onde está o `freefall`: configuração da máquina, TP_FREEFALL_EXE, ou o ambiente isolado padrão do Provixa."""
    cands = [(runner_cfg or {}).get("freefall_exe"), os.environ.get("TP_FREEFALL_EXE")]
    base = os.environ.get("LOCALAPPDATA")
    if base:
        cands.append(str(Path(base) / "Provixa.IA" / "engines" / "freefall" / "venv" / "Scripts" / "freefall.exe"))
    for c in cands:
        if c and Path(c).is_file():
            return c
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Brain:
    """`freefall serve` dedicado a uma execução: porta livre em 127.0.0.1, dono por token, chave só no ambiente do processo."""

    def __init__(self, exe: str, provider: str, api_keys: dict[str, str] | None = None, decider: str = "local",
                 max_turns: int = 15, data_dir: str | None = None, max_tokens: int = 4000, max_seconds: float = 600):
        self.exe, self.provider, self.decider = exe, provider, decider
        self.port = _free_port()
        self.owner = secrets.token_hex(32)
        self.data_dir = data_dir or tempfile.mkdtemp(prefix="provixa-freefall-")
        self.runs_dir = str(Path(self.data_dir) / "runs")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("TP_", "OPENAI", "ANTHROPIC", "GEMINI", "OPENROUTER"))}
        env.update(FREEFALL_OWNER_TOKEN=self.owner, FREEFALL_DATA_DIR=self.data_dir, FREEFALL_MAX_TURNS=str(max_turns),
                   PYTHONIOENCODING="utf-8")
        env.update(api_keys or {})
        # --config explícito (confiança total no FreeFall): saída maior para modelos que raciocinam antes de responder
        # (o padrão de 600 tokens corta a resposta deles) e tempo de tarefa igual ao limite do caso no Provixa
        cfg_path = Path(self.data_dir) / "provixa-freefall.toml"
        cfg_path.write_text(f"max_tokens = {int(max_tokens)}\nmax_seconds = {float(max_seconds)}\n", encoding="utf-8")
        self.log_path = Path(self.data_dir) / "brain.log"
        self._log = self.log_path.open("w", encoding="utf-8")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen([exe, "serve", "--host", "127.0.0.1", "--port", str(self.port), "--provider", provider,
                                      "--decider", decider, "--stt", "off", "--only-named-hosted", "--runs-dir", self.runs_dir,
                                      "--config", str(cfg_path)],
                                     env=env, stdout=self._log, stderr=subprocess.STDOUT, cwd=self.data_dir, creationflags=flags)
        deadline = time.time() + 60
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise FreeFallError(f"O FreeFall terminou ao iniciar: {self.tail()}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.3)
        self.close()
        raise FreeFallError("O FreeFall não abriu a porta em 60 s")

    def tail(self, n: int = 1200) -> str:
        try:
            self._log.flush()
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-n:]
        except Exception:  # noqa: BLE001
            return ""

    def close(self) -> None:
        try:
            if self.proc.poll() is None:
                if sys.platform == "win32":
                    # freefall.exe é um lançador: o cérebro é um python.exe filho. Encerra a árvore inteira.
                    subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                else:
                    self.proc.terminate()
                try:
                    self.proc.wait(10)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        finally:
            try:
                self._log.close()
            except Exception:  # noqa: BLE001
                pass


def _owner_proof(token: str, role: bytes, nonce: str) -> str:
    import hashlib
    import hmac
    return hmac.new(token.encode(), role + nonce.encode(), hashlib.sha256).hexdigest()


class Session:
    """Cliente do protocolo v1 (síncrono, para conviver com o Playwright síncrono do kit)."""

    def __init__(self, brain: Brain, tp, *, executor: str = "playwright", approve=None, on_event=None,
                 max_actions: int = 60, max_seconds: int = 600, abort=None, first_step: int = 1, upload_files=None):
        from websockets.sync.client import connect
        self.brain, self.tp, self.executor = brain, tp, executor
        self.approve = approve or (lambda summary: False)
        self.on_event = on_event or (lambda kind, data: None)
        self.abort = abort or (lambda: False)
        self.preapproved: set = set()
        self.tables: dict[str, list] = {}
        self.upload_files = [str(f) for f in (upload_files or []) if Path(f).is_file()]
        self.task_text = ""
        self.uploaded: list[str] = []
        # seletor de arquivo do navegador (o agente não alcança a janela do sistema): responde com um arquivo da massa,
        # de preferência o citado na tarefa. Sem arquivo da massa, o seletor é cancelado e o agente vê que nada mudou.
        tp.page.on("filechooser", self._on_filechooser)
        self.pending: dict = {}
        self.step_n = first_step - 1
        self.max_actions, self.deadline = max_actions, time.time() + max_seconds
        self.ws = connect(f"ws://127.0.0.1:{brain.port}/v1/session", max_size=16 << 20, open_timeout=20)
        self.seq, self.mid = 0, 0
        self.table, self.elements = "", []
        self.actions, self.notes, self.says = 0, [], []
        self.t0 = time.time()
        self.metrics = {"turns": 0, "commands": 0, "frames": 0, "safety_confirms": 0, "errors": []}

    # ---- envio ----
    def _next_step(self) -> int:
        self.step_n += 1
        return self.step_n

    def _send(self, kind: str, data: dict) -> None:
        self.mid += 1
        self.ws.send(json.dumps({"type": kind, "id": f"c{self.mid}", "ts": time.time() - self.t0, "data": data}))

    def frame(self) -> None:
        """Imagem do navegador do teste + tabela de elementos (coordenadas em px CSS = px da imagem)."""
        pg = self.tp.page
        jpeg = pg.screenshot(type="jpeg", quality=70, scale="css")
        vw, vh = pg.evaluate("() => [innerWidth, innerHeight]")
        self.seq += 1
        ts = time.time() - self.t0
        self.ws.send(HEADER.pack(SCREEN_FRAME, ts, self.seq) + jpeg)
        self._send("media.frame.meta", {"seq": self.seq, "width": int(vw), "height": int(vh), "display": 1, "scale": 1,
                                        "changed_rect": [], "captured": ts})
        try:
            self.elements = pg.evaluate(ELEMENTS_JS, MAX_ELEMENTS)
        except Exception:  # noqa: BLE001
            self.elements = []
        self.table = f"t{self.seq}"
        self.tables[self.table] = self.elements
        for old in list(self.tables)[:-40]:          # o cérebro pode citar a tabela do quadro em que planejou o turno
            self.tables.pop(old, None)
        self._send("ax.elements", {"table": self.table, "frame_seq": self.seq, "frame": [int(vw), int(vh)],
                                   "elements": self.elements, "truncated": len(self.elements) >= MAX_ELEMENTS})
        self.metrics["frames"] += 1

    def _on_filechooser(self, fc) -> None:
        if not self.upload_files:
            return
        named = [f for f in self.upload_files if Path(f).name.lower() in self.task_text.lower()]
        pick = (named or self.upload_files)[0]
        try:
            fc.set_files(pick)
            self.uploaded.append(Path(pick).name)
            self.on_event("upload", {"file": Path(pick).name})
        except Exception:  # noqa: BLE001
            pass

    def start(self, task: str) -> dict:
        self.task_text = task
        vw, vh = self.tp.page.evaluate("() => [innerWidth, innerHeight]")
        nonce = secrets.token_hex(24)
        self._send("session.create", {
            "client": CLIENT, "displays": [{"id": 1, "width_pt": int(vw), "height_pt": int(vh), "scale": 1, "origin": [0, 0]}],
            "modes": ["dry-run", "background"], "mode": "background", "input_backend": "background",
            "target_app": "Navegador do teste (Provixa.IA)", "capture": "app", "platform": "windows",
            "capabilities": ["ax.elements", "ax.query"], "owner_nonce": nonce,
            "owner_proof": _owner_proof(self.brain.owner, b"freefall owner app\n", nonce)})
        created = self._wait("session.created", 30)
        expect = _owner_proof(self.brain.owner, b"freefall owner brain\n", nonce)
        if created.get("owner_proof") and created["owner_proof"] != expect:
            raise FreeFallError("O cérebro do FreeFall não provou ser o processo iniciado pelo Provixa")
        self.frame()
        self._send("client.state", {"held": [], "frontmost_app": "Navegador do teste (Provixa.IA)", "pointer": {"x": 0, "y": 0}})
        self._send("input.text.append", {"text": task})
        return created

    def _recv(self, timeout: float):
        msg = self.ws.recv(timeout=timeout)
        if isinstance(msg, bytes):
            return None                     # voz do cérebro: não usamos
        return json.loads(msg)

    def _wait(self, kind: str, timeout: float) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            ev = self._recv(max(0.1, end - time.time()))
            if ev and ev.get("type") == kind:
                return ev.get("data") or {}
            if ev and ev.get("type") == "error":
                raise FreeFallError(f"FreeFall: {ev['data'].get('code')}: {ev['data'].get('message')}")
        raise FreeFallError(f"FreeFall não respondeu {kind} em {timeout:.0f} s")

    # ---- laço principal ----
    def run(self, task: str) -> dict:
        self.start(task)
        outcome, state = None, None
        while True:
            left = self.deadline - time.time()
            if left <= 0:
                outcome = "timeout"
                break
            try:
                ev = self._recv(min(left, 120))
            except TimeoutError:
                outcome = "timeout"
                break
            if not ev:
                continue
            kind, d = ev.get("type"), ev.get("data") or {}
            if kind == "computer.commands":
                self.metrics["turns"] += 1
                for c in d.get("cmds", []):
                    self.pending[c.get("cmd_id")] = c
                results = []
                stop = None
                for cmd in d.get("cmds", []):
                    try:
                        res = self.execute(cmd)
                    except _Stop as s:
                        stop = str(s)
                        res = {"cmd_id": cmd["cmd_id"], "ok": False, "at": time.time() - self.t0, "error": "stopped"}
                    results.append(res)
                    if stop or not res.get("ok"):
                        break
                self._send("computer.command.results", {"results": results})
                if stop:
                    outcome = stop
                    break
                # o cérebro só segue com um quadro capturado DEPOIS da ação (ele confere o efeito)
                try:
                    self.tp.page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:  # noqa: BLE001
                    pass
                self.tp.page.wait_for_timeout(300)
                self.frame()
            elif kind == "confirm.request":
                # o portão do FreeFall pediu confirmação: a política do Provixa decide — ação comum segue sozinha,
                # ação sensível (enviar, excluir, pagar…) vai para aprovação humana no Provixa. Credenciais são
                # sempre marcadores {{usuario}}/{{senha}} (o valor só entra na hora de digitar), então não pedem.
                self.metrics["safety_confirms"] += 1
                summary = d.get("summary", "")
                head = re.sub(r'^(type(?:\s+#\d+)?\s+)"(?:[^"\\]|\\.)*"', r"\1", summary.split("(always asks")[0])  # sem o texto digitado
                risky = bool(RISKY.search(head) or
                             RISKY.search(self._label_of_cmd(d.get("cmd_id"))))
                ok = bool(self.approve(summary)) if risky else True
                if ok and risky:
                    self.preapproved.add(d.get("cmd_id"))
                self.on_event("confirm", {"summary": self._safe_line(summary), "approved": ok, "human": risky})
                self._send("confirm.reply", {"confirm_id": d["confirm_id"], "approved": ok})
            elif kind == "ax.query":
                self._send("ax.result", {"query_id": d["query_id"], "app": None, "elements": self.elements})
            elif kind == "task.updated":
                notes = d.get("notes")
                if notes:
                    self.notes = notes if isinstance(notes, list) else [notes]
                if d.get("state") in ("done", "stopped"):
                    state = d["state"]
                    outcome = outcome or ("completed" if state == "done" else "stopped")
                    break
            elif kind == "say":
                self.says.append(d.get("text", ""))
            elif kind == "error":
                self.metrics["errors"].append(f"{d.get('code')}: {d.get('message')}"[:300])
                if d.get("code") not in ("frame_stale", "busy"):
                    outcome = f"erro do FreeFall: {d.get('code')}: {d.get('message')}"
                    break
        return {"outcome": outcome, "state": state, "notes": self.notes[-5:], "says": self.says[-3:],
                "actions": self.actions, **self.metrics, "seconds": round(time.time() - self.t0, 1)}

    # ---- execução de cada linha ----
    def _point_for(self, cmd: dict, args: list[str]) -> tuple[float, float, dict | None]:
        el = None
        m = re.match(r"#(\d+)", args[0]) if args else None
        if m:
            n = int(m.group(1))
            ref = cmd.get("element") or {}
            table = self.tables.get(ref.get("table")) if ref.get("table") else self.elements
            el = next((e for e in (table or []) if e.get("n") == n), None)
            if not el:
                raise ValueError(f"elemento #{n} não está na tabela {ref.get('table') or 'atual'}")
            return el["x"] + el["w"] / 2, el["y"] + el["h"] / 2, el
        t = cmd.get("target") or {}
        if "x" in t:
            return float(t["x"]), float(t["y"]), None
        return float(args[0]), float(args[1]), None

    def _label_of_cmd(self, cmd_id) -> str:
        c = self.pending.get(cmd_id) or {}
        el = c.get("element") or {}
        table = self.tables.get(el.get("table"), self.elements) if el else []
        e = next((x for x in table if x.get("n") == el.get("n")), None) if el else None
        if e:
            return e.get("title") or e.get("label") or ""
        t = c.get("target") or {}
        return self._label_at(t["x"], t["y"]) if "x" in t else ""

    def _label_at(self, x: float, y: float) -> str:
        try:
            return self.tp.page.evaluate("""([x, y]) => { const e = document.elementFromPoint(x, y); if (!e) return '';
                const b = e.closest('button,a,[role=button],input,label') || e;
                return (b.innerText || b.value || b.getAttribute('aria-label') || '').trim().slice(0, 80); }""", [x, y])
        except Exception:  # noqa: BLE001
            return ""

    def execute(self, cmd: dict) -> dict:
        line = cmd["line"].strip()
        at = time.time() - self.t0
        verb, _, rest = line.partition(" ")
        verb = verb.lower()
        args = re.findall(r'"((?:[^"\\]|\\.)*)"|(\S+)', rest)
        args = [a or b for a, b in args]
        if verb in ("say", "note", "done", "task", "inspect", "ink", "clear", "circle", "arrow", "highlight", "box", "label", "card"):
            return {"cmd_id": cmd["cmd_id"], "ok": True, "at": at, "observed": {"via": "nada a fazer"}}
        if verb in ("open", "copy", "hold", "release", "point"):
            return {"cmd_id": cmd["cmd_id"], "ok": False, "at": at, "error": "not_supported"}
        if self.abort():
            raise _Stop("interrompido pelo usuário")
        self.actions += 1
        if self.actions > self.max_actions:
            raise _Stop(f"orçamento de ações excedido ({self.max_actions})")
        self.metrics["commands"] += 1
        pg = self.tp.page
        osi = self.tp._os_input() if self.executor == "os" else None
        label = None
        try:
            with self.tp.step(self._next_step(), f"FreeFall: {self._safe_line(line)}"):
                if verb in ("click", "double", "move"):
                    x, y, el = self._point_for(cmd, args)
                    label = (el or {}).get("title") or (el or {}).get("label") or self._label_at(x, y)
                    if verb != "move" and label and RISKY.search(label) and cmd["cmd_id"] not in self.preapproved and not self.approve(f"clicar em “{label}”"):
                        raise _Stop(f"ação sensível negada: clicar em “{label}”")
                    button = next((a for a in args if a in ("left", "right", "middle")), "left")
                    count = 2 if verb == "double" else int(next((a[1:] for a in args if re.fullmatch(r"x\d", a)), "1"))
                    if osi:
                        osi.move(x, y) if verb == "move" else osi.click(x, y, button=button, count=count)
                    elif verb == "move":
                        pg.mouse.move(x, y, steps=8)
                    else:
                        pg.mouse.click(x, y, button=button, click_count=count)
                elif verb in ("press", "el_press") and args and args[0].startswith("#"):
                    x, y, el = self._point_for(cmd, args)
                    label = el.get("title") or el.get("label") or ""
                    if label and RISKY.search(label) and cmd["cmd_id"] not in self.preapproved and not self.approve(f"acionar “{label}”"):
                        raise _Stop(f"ação sensível negada: acionar “{label}”")
                    osi.click(x, y) if osi else pg.mouse.click(x, y)
                elif verb == "focus":
                    x, y, _ = self._point_for(cmd, args)
                    osi.click(x, y) if osi else pg.mouse.click(x, y)
                elif verb == "type":
                    if args and args[0].startswith("#"):
                        x, y, el = self._point_for(cmd, args)
                        osi.click(x, y) if osi else pg.mouse.click(x, y)
                        self._kb(osi, "ctrl+a")
                        self._kb(osi, "backspace")
                        text = args[1] if len(args) > 1 else ""
                    else:
                        text = args[0] if args else ""
                    text = self.tp._val(text.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\"))
                    kind = pg.evaluate("() => (document.activeElement && document.activeElement.type) || ''")
                    if kind in ("date", "time", "month", "week", "datetime-local") and not osi:
                        # campo segmentado do navegador: digitar "2099-01-01" tecla a tecla não preenche; o valor vai inteiro
                        pg.locator(":focus").fill(text)
                    else:
                        osi.type_text(text) if osi else pg.keyboard.type(text, delay=25)
                elif verb == "press":
                    for combo in args:
                        self._kb(osi, combo)
                elif verb == "scroll":
                    x, y = float(args[0]), float(args[1])
                    dy = float(args[3]) if len(args) > 3 else float(args[2]) if len(args) > 2 else 300
                    if osi:
                        osi.scroll(x, y, dy)
                    else:
                        pg.mouse.move(x, y)
                        pg.mouse.wheel(0, dy)
                elif verb == "drag":
                    x1, y1, x2, y2 = map(float, args[:4])
                    pg.mouse.move(x1, y1)
                    pg.mouse.down()
                    pg.mouse.move(x2, y2, steps=12)
                    pg.mouse.up()
                elif verb == "wait":
                    pg.wait_for_timeout(min(10000, int(float(args[0]) if args else 500)))
                else:
                    return {"cmd_id": cmd["cmd_id"], "ok": False, "at": at, "error": "unknown_command"}
        except _Stop:
            raise
        except Exception as e:  # noqa: BLE001
            self.on_event("action", {"line": self._safe_line(line), "ok": False, "error": str(e)[:200]})
            return {"cmd_id": cmd["cmd_id"], "ok": False, "at": at, "error": str(e)[:200]}
        self.on_event("action", {"line": self._safe_line(line), "ok": True, "label": label, "via": self.executor})
        return {"cmd_id": cmd["cmd_id"], "ok": True, "at": time.time() - self.t0, "observed": {"via": self.executor}}

    @staticmethod
    def _safe_line(line: str) -> str:
        # texto digitado nunca vai para log/evidência (pode ser senha): fica só o tamanho, como o FreeFall faz
        return re.sub(r'(type(?:\s+#\d+)?\s+)"(?:[^"\\]|\\.)*"', lambda m: f'{m.group(1)}"[{len(m.group(0)) - len(m.group(1)) - 2} caracteres]"', line)

    def _kb(self, osi, combo: str) -> None:
        if osi:
            osi.press(combo)
            return
        keys = [KEYMAP.get(k.lower(), k if len(k) == 1 else k.capitalize()) for k in combo.split("+")]
        self.tp.page.keyboard.press("+".join(keys))

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


class _Stop(Exception):
    pass


_VERIFY = re.compile(r'^\s*verificar\s+(texto|vis[íi]vel|oculto|ausente)\s+"([^"]+)"\s*$', re.I)


def split_oracle(steps: list[str]) -> tuple[list[str], list[str]]:
    """Verificações do plano depois da última ação = oráculo do Provixa (conferido por ele, não pelo agente)."""
    i = len(steps)
    while i > 0 and _VERIFY.match(steps[i - 1]):
        i -= 1
    return steps[:i], steps[i:]


def check_oracle(tp, step: str) -> None:
    m = _VERIFY.match(step)
    kind, text = m.group(1).lower(), m.group(2)
    if kind == "texto":
        tp.expect_text(text)
    elif kind.startswith("vis"):
        tp.expect_visible(text)
    elif kind == "oculto":
        tp.expect_visible(text, visible=False)
    else:
        tp.expect_absent(text)


def build_task(job: dict) -> tuple[str | None, str]:
    """(caminho a abrir antes, texto da tarefa). Um primeiro passo "abrir /x" roda direto; o resto vai para o agente."""
    steps, oracle = split_oracle(list(job.get("steps") or []))
    start = None
    if steps:
        m = re.match(r'\s*(?:abrir|acessar|open)\s+"?([^"\s]+)"?\s*$', steps[0], re.I)
        if m:
            start = m.group(1)
            steps = steps[1:]
    parts = []
    if job.get("title"):
        parts.append(f"Objetivo do teste: {job['title']}.")
    if steps:
        parts.append(f"Faça TODOS os {len(steps)} passos, na ordem:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) +
                     f"\nSó diga done depois de concluir o passo {len(steps)}: {steps[-1]}")
    elif job.get("instructions"):
        parts.append(job["instructions"])
    if job.get("expected"):
        parts.append(f"Resultado esperado: {job['expected']}")
    if oracle:
        parts.append("No fim, a tela deve permitir: " + "; ".join(oracle))
    parts.append("Aja só nesta página do navegador. Para usuário e senha digite exatamente {{usuario}} e {{senha}} "
                 "(o sistema substitui). Quando terminar, diga done com um resumo.")
    return start, "\n".join(parts)


def run_task(tp, task: str, *, exe: str, provider: str, api_keys: dict[str, str] | None = None, executor: str = "playwright",
             approve=None, on_event=None, max_actions: int = 60, max_seconds: int = 600, max_turns: int = 15,
             decider: str = "local", abort=None, first_step: int = 1, upload_files=None) -> dict:
    """Roda uma tarefa do FreeFall sobre o navegador do `tp` (testpilot_kit.TP já com página aberta)."""
    brain = Brain(exe, provider, api_keys, decider=decider, max_turns=max_turns, max_seconds=max_seconds)
    sess = None
    try:
        sess = Session(brain, tp, executor=executor, approve=approve, on_event=on_event, max_actions=max_actions,
                       max_seconds=max_seconds, abort=abort, first_step=first_step, upload_files=upload_files)
        out = sess.run(task)
        out["usage"] = usage_from_runs(brain.runs_dir)
        out["uploaded"] = sess.uploaded
        return out
    finally:
        if sess:
            sess.close()
        brain.close()
        # o registro do FreeFall guarda pedidos e respostas do modelo: não fica na máquina depois do caso
        import shutil
        for _ in range(10):                 # o arquivo de log pode ficar preso por um instante depois do fim do processo
            shutil.rmtree(brain.data_dir, ignore_errors=True)
            if not Path(brain.data_dir).exists():
                break
            time.sleep(0.5)


def usage_from_runs(runs_dir: str) -> dict:
    """Chamadas ao modelo e tokens, do log de tempo que o próprio FreeFall grava (runs/*.jsonl)."""
    calls, tin, tout = 0, 0, 0
    for f in Path(runs_dir).glob("**/*.jsonl"):
        for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                ev = json.loads(ln)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(ev, dict) and ev.get("type") == "turn_done":      # um turno = uma chamada ao modelo planejador
                calls += 1
                tin += int(ev.get("input_tokens") or 0)
                tout += int(ev.get("output_tokens") or 0)
    return {"model_calls": calls, "input_tokens": tin, "output_tokens": tout}


def _massa_files() -> list[str]:
    """Arquivos da massa (anexos/ e massa/ do código do plano, como o tp.upload procura) para o seletor de arquivo."""
    out = []
    for base in (Path.cwd() / "anexos", Path.cwd() / "massa"):
        if base.is_dir():
            out += [str(f) for f in sorted(base.iterdir()) if f.is_file()][:50]
    return out


# ---------------- job do runner ----------------
def run_freefall(runner, job: dict) -> None:
    """Caso em modo agente com o motor FreeFall (agents.engine = "freefall"). Mesmos eventos e evidências do agente embutido."""
    from testpilot_kit import TP, StepFailed
    from tprunner.agent import Guardrails, _flush, _wait_approval

    cr = job["case_run_id"]
    ff = job.get("freefall") or {}
    run_dir = runner.work / "execucoes" / f"{cr}_freefall"
    run_dir.mkdir(parents=True, exist_ok=True)
    os.environ.update(TP_BASE_URL=job.get("base_url") or "", TP_EVIDENCE_DIR=str(run_dir / "evidencias"),
                      TP_EVENTS_FILE=str(run_dir / "events.jsonl"), TP_CASE_RUN_ID=str(cr),
                      TP_MODULES=",".join(job.get("modules", [])), TP_HEADLESS=str(runner.cfg.get("headless", "1")))
    # navegador da máquina: o mesmo que o agente embutido usa (executável, modo, perfil, CDP)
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
    executor = "os" if ff.get("executor") == "os" else "playwright"
    if executor == "os":
        os.environ["TP_INPUT_MODE"] = "os"
    guard = Guardrails(job.get("guardrails"))
    if not job.get("resume_from_script"):
        runner.events([{"type": "case_started", "case_run_id": cr, "attempt": job.get("attempt", 1)}])
    spec = str(ff.get("provider") or "")
    sess = runner.events([{"type": "agent_session_started", "case_run_id": cr, "engine": "freefall",
                           "provider": spec.split(":", 1)[0] or None, "model": spec.split(":", 1)[-1] if ":" in spec else None,
                           "guardrails": {"max_actions_per_step": guard.max_actions, "max_minutes": guard.max_seconds // 60,
                                          "executor": executor, "provider": ff.get("provider")}}])
    session_id = sess[0].get("session_id") if sess else None
    ordn = [0]

    def on_event(kind, data):
        ordn[0] += 1
        if session_id:
            runner.events([{"type": "agent_action", "session_id": session_id, "ord": ordn[0], "kind": f"freefall_{kind}", "payload": data}])
        _flush(runner, tp, cr)

    def approve(summary: str) -> bool:
        aid = runner.events([{"type": "approval_request", "session_id": session_id, "case_run_id": cr,
                              "action": {"tool": "freefall", "args": [summary]}, "reason": f"Ação sensível do FreeFall: {summary}"}])[0].get("approval_id")
        decision = _wait_approval(runner, aid, cr)
        runner.events([{"type": "case_status", "case_run_id": cr, "status": "running"}])
        return decision == "allow" or decision == "approve"

    t0 = time.time()
    status, error, result = "passed", None, {}
    tp = TP()
    try:
        exe = freefall_exe(runner.cfg)
        if not exe:
            raise FreeFallError("FreeFall não está instalado nesta máquina (Administração → Agentes → FreeFall → instalar)")
        if ff.get("error") or not ff.get("provider"):
            raise FreeFallError(ff.get("error") or "Sem modelo com visão para o FreeFall (Administração → Agentes → FreeFall)")
        keys = {}
        if not ff["provider"].startswith(("ollama:", "fake:")):
            keys = runner.post("/api/runner/freefall_key", json={"job_id": job["id"]}).get("env") or {}
        start, task = build_task(job)
        with tp.step(1, f"abrir {start or '/'}"):
            tp.open(start or "/")
        result = run_task(tp, task, exe=exe, provider=ff["provider"], api_keys=keys, executor=executor,
                          approve=approve, on_event=on_event, max_actions=int(ff.get("max_actions") or guard.max_actions * 4),
                          max_seconds=guard.max_seconds, max_turns=int(ff.get("max_turns") or 15),
                          abort=lambda: cr in runner.abort, first_step=2, upload_files=_massa_files())
        if result["outcome"] not in ("completed",):
            status, error = "failed", f"FreeFall não concluiu a tarefa ({result['outcome']})"
        # o veredito é do Provixa, não do agente: confere as verificações do plano e o resultado esperado na página
        n = 2 + result.get("commands", 0)
        oracle = split_oracle(list(job.get("steps") or []))[1]
        m = re.search(r'"([^"]+)"', job.get("expected") or "")
        if status == "passed":
            for st in oracle:
                with tp.step(n, st, check=True):
                    check_oracle(tp, st)
                n += 1
            if m and not any(m.group(1) in st for st in oracle):
                with tp.step(n, f'verificar resultado esperado "{m.group(1)}"'):
                    tp.expect_text(m.group(1))
    except (StepFailed, AssertionError) as e:
        status, error = "failed", str(e)
    except FreeFallError as e:
        status, error = "blocked", str(e)
    except Exception as e:  # noqa: BLE001
        status, error = "error", str(e)[:800]
    finally:
        _flush(runner, tp, cr)
        tp.close()
        if session_id:
            runner.events([{"type": "agent_session_finished", "session_id": session_id, "status": "finished" if status == "passed" else "failed",
                            "summary": {k: result.get(k) for k in ("outcome", "turns", "commands", "seconds", "usage") if k in result}}])
        runner.events([{"type": "case_finished", "case_run_id": cr, "status": status, "duration_ms": int((time.time() - t0) * 1000),
                        "error": {"message": error} if error else None}])
