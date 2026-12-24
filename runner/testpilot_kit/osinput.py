"""Mouse e teclado REAIS do Windows (SendInput) para quando o Playwright não basta: anti-robô que olha a origem do evento,
diálogos e componentes que só respondem a entrada de sistema, plugins, apps remotos, "o que o usuário vê é o que ele clica".

Como o Provixa usa isso sem atropelar a pessoa na máquina:
  * Só roda com o modo ligado explicitamente (TP_INPUT_MODE=os) e navegador visível; em modo sem janela, recusa.
  * Antes de cada movimento confere que o cursor está onde o Provixa o deixou e que a janela em primeiro plano é o
    navegador do teste. Se a pessoa mexeu no mouse ou trocou de janela, o passo para com UserInterference (nada é
    clicado "no escuro" em outro programa).
  * Coordenadas da página → tela: estimativa pela geometria da janela e CALIBRAÇÃO com um evento real (move o cursor e
    lê o clientX/clientY que o navegador recebeu). Escala de tela (DPI) e barra do navegador entram na conta.
  * Digitação por caracteres Unicode (KEYEVENTF_UNICODE): acentos e símbolos saem iguais em qualquer layout de teclado.

`Recorder` (dry-run) implementa a mesma interface sem postar nada: usado nos testes automatizados e para conferir o
plano de movimentos sem tocar na máquina.
"""
from __future__ import annotations

import ctypes
import math
import random
import sys
import time
from ctypes import wintypes

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_VIRTUALDESK = 0x0001, 0x8000, 0x4000
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0001, 0x0002, 0x0004
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
# marca nossos eventos (dwExtraInfo), como o FreeFall faz: dá para distinguir do usuário em ganchos de entrada
OUR_TAG = 0x50525658  # "PRVX"

VK = {"backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10, "control": 0x11, "ctrl": 0x11,
      "alt": 0x12, "pause": 0x13, "capslock": 0x14, "escape": 0x1B, "esc": 0x1B, "space": 0x20, "pageup": 0x21,
      "pagedown": 0x22, "end": 0x23, "home": 0x24, "left": 0x25, "arrowleft": 0x25, "up": 0x26, "arrowup": 0x26,
      "right": 0x27, "arrowright": 0x27, "down": 0x28, "arrowdown": 0x28, "insert": 0x2D, "delete": 0x2E, "del": 0x2E,
      "meta": 0x5B, "win": 0x5B, "option": 0x12, "cmd": 0x11, "command": 0x11, "super": 0x5B}
VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B}


class UserInterference(RuntimeError):
    """A pessoa mexeu no mouse/teclado ou trocou de janela durante a entrada real: o Provixa para em vez de disputar."""


class OSInputUnavailable(RuntimeError):
    pass


if sys.platform == "win32":
    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _human_path(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    """Trajeto curvo com aceleração e leve tremor, como a mão de uma pessoa (não um teletransporte em linha reta)."""
    dist = math.hypot(x1 - x0, y1 - y0)
    n = max(6, min(40, int(dist / 18)))
    cx = (x0 + x1) / 2 + random.uniform(-0.15, 0.15) * dist
    cy = (y0 + y1) / 2 + random.uniform(-0.15, 0.15) * dist
    pts = []
    for i in range(1, n + 1):
        t = i / n
        t = t * t * (3 - 2 * t)          # suaviza início e fim
        x = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t * t * x1
        y = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t * t * y1
        if i < n:
            x += random.uniform(-0.8, 0.8)
            y += random.uniform(-0.8, 0.8)
        pts.append((x, y))
    return pts


class _Base:
    """Interface comum: page_to_screen + mover/clicar/rolar/digitar/teclas. Subclasses implementam o _post_*."""

    def __init__(self, page):
        self.page = page
        self.offset: tuple[float, float] | None = None     # tela = offset + cliente * escala
        self.scale = 1.0
        self.last: tuple[int, int] | None = None
        self.events: list[str] = []

    def page_title(self) -> str:
        try:
            return (self.page.title() or "").strip()
        except Exception:  # noqa: BLE001
            return ""

    # ---- geometria ----
    def estimate(self) -> None:
        g = self.page.evaluate("""() => ({sx: window.screenX, sy: window.screenY, ow: window.outerWidth, oh: window.outerHeight,
                                         iw: window.innerWidth, ih: window.innerHeight, dpr: window.devicePixelRatio || 1})""")
        border = max(0.0, (g["ow"] - g["iw"]) / 2)
        top = max(0.0, g["oh"] - g["ih"] - border)
        self.scale = float(g["dpr"])
        self.offset = ((g["sx"] + border) * self.scale, (g["sy"] + top) * self.scale)

    def calibrate(self) -> dict:
        """Move o cursor até um ponto estimado da página e lê o que o navegador recebeu: corrige o deslocamento real."""
        self.estimate()
        self.page.evaluate("""() => { window.__pvxMouse = null;
            if (!window.__pvxHook) { window.__pvxHook = true;
              addEventListener('mousemove', e => { window.__pvxMouse = {x: e.clientX, y: e.clientY}; }, true); } }""")
        vw, vh = self.page.evaluate("() => [innerWidth, innerHeight]")
        target = (vw * 0.5, vh * 0.35)
        sx, sy = self.page_to_screen(*target)
        self._post_move(int(sx), int(sy))
        self.last = (int(sx), int(sy))
        time.sleep(0.05)
        self._post_move(int(sx) + 1, int(sy))            # um segundo movimento garante o evento
        self._post_move(int(sx), int(sy))
        time.sleep(0.12)
        got = self.page.evaluate("() => window.__pvxMouse")
        if got:
            dx = (got["x"] - target[0]) * self.scale
            dy = (got["y"] - target[1]) * self.scale
            self.offset = (self.offset[0] - dx, self.offset[1] - dy)
            return {"calibrated": True, "error_px": round(math.hypot(dx, dy), 1)}
        return {"calibrated": False, "error_px": None}

    def page_to_screen(self, x: float, y: float) -> tuple[float, float]:
        if self.offset is None:
            self.estimate()
        return self.offset[0] + x * self.scale, self.offset[1] + y * self.scale

    # ---- ações de alto nível (coordenadas da página, em px CSS) ----
    def move(self, x: float, y: float) -> tuple[int, int]:
        self.guard()
        tx, ty = self.page_to_screen(x, y)
        x0, y0 = self.last or self.cursor() or (tx, ty)
        for px, py in _human_path(x0, y0, tx, ty):
            self._post_move(int(round(px)), int(round(py)))
            time.sleep(random.uniform(0.004, 0.012))
        self.last = (int(round(tx)), int(round(ty)))
        self._post_move(*self.last)
        return self.last

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        self.move(x, y)
        time.sleep(random.uniform(0.05, 0.15))
        for _ in range(max(1, count)):
            self.guard()
            self._post_button(button, True)
            time.sleep(random.uniform(0.04, 0.11))
            self._post_button(button, False)
            time.sleep(random.uniform(0.06, 0.12))

    def scroll(self, x: float, y: float, dy: float) -> None:
        self.move(x, y)
        steps = max(1, int(abs(dy) / 100))
        for _ in range(steps):
            self.guard()
            self._post_wheel(-120 if dy > 0 else 120)
            time.sleep(0.03)

    def type_text(self, text: str) -> None:
        for ch in text:
            self.guard(mouse=False)
            if ch == "\n":
                self.press("enter")
            else:
                self._post_unicode(ch)
            time.sleep(random.uniform(0.03, 0.11))

    def press(self, combo: str) -> None:
        """'ctrl+a', 'shift+tab', 'enter'. Modificadores são soltos na ordem inversa."""
        keys = [k.strip().lower() for k in combo.replace(" ", "").split("+") if k.strip()]
        vks = []
        for k in keys:
            if k in VK:
                vks.append(VK[k])
            elif len(k) == 1 and k.isalnum():
                vks.append(ord(k.upper()))
            else:
                raise ValueError(f"tecla desconhecida: {k}")
        self.guard(mouse=False)
        for v in vks:
            self._post_vk(v, True)
            time.sleep(0.02)
        for v in reversed(vks):
            self._post_vk(v, False)
            time.sleep(0.02)

    # ---- proteção contra disputar o mouse com a pessoa ----
    def guard(self, mouse: bool = True) -> None:
        if mouse and self.last is not None:
            cur = self.cursor()
            if cur and math.hypot(cur[0] - self.last[0], cur[1] - self.last[1]) > 6:
                raise UserInterference("O mouse foi movido por alguém durante o modo usuário real (Windows): o Provixa parou o passo "
                                       "para não clicar no lugar errado. Deixe o mouse parado enquanto o teste roda.")
        if not self.is_test_window_foreground():
            raise UserInterference("Outra janela ficou em primeiro plano durante o modo usuário real (Windows): o Provixa parou "
                                   "para não digitar em outro programa.")

    # implementados pelas subclasses
    def cursor(self) -> tuple[int, int] | None: ...
    def is_test_window_foreground(self) -> bool: ...
    def _post_move(self, x: int, y: int) -> None: ...
    def _post_button(self, button: str, down: bool) -> None: ...
    def _post_wheel(self, delta: int) -> None: ...
    def _post_unicode(self, ch: str) -> None: ...
    def _post_vk(self, vk: int, down: bool) -> None: ...


class Recorder(_Base):
    """Dry-run: guarda o plano de eventos e simula o cursor; nada é enviado ao sistema."""

    def cursor(self):
        return self.last

    def is_test_window_foreground(self):
        return True

    def _post_move(self, x, y):
        self.events.append(f"move {x} {y}")
        self.last = (x, y)

    def _post_button(self, button, down):
        self.events.append(f"{button} {'down' if down else 'up'}")

    def _post_wheel(self, delta):
        self.events.append(f"wheel {delta}")

    def _post_unicode(self, ch):
        self.events.append("char")          # nunca registra o caractere (pode ser senha)

    def _post_vk(self, vk, down):
        self.events.append(f"vk {vk:#04x} {'down' if down else 'up'}")


class WindowsInput(_Base):
    """Entrada real via SendInput. Exige Windows, sessão interativa e o navegador visível em primeiro plano."""

    BROWSERS = ("msedge.exe", "chrome.exe", "chromium.exe", "firefox.exe", "brave.exe")

    def __init__(self, page):
        if sys.platform != "win32":
            raise OSInputUnavailable("Modo usuário real (Windows) só funciona no Windows")
        super().__init__(page)
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        try:   # coordenadas físicas: sem isso a escala de tela (125%, 150%) desloca o clique
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        except Exception:  # noqa: BLE001
            try:
                self.user32.SetProcessDPIAware()
            except Exception:  # noqa: BLE001
                pass
        if not self.user32.GetForegroundWindow():
            raise OSInputUnavailable("Sem área de trabalho interativa (sessão bloqueada ou serviço): o modo usuário real (Windows) "
                                     "precisa de uma sessão aberta com a tela visível")

    def bring_to_front(self) -> None:
        """Traz o navegador do teste para frente (o Windows só deixa quem já tem o foco trocar de janela: ALT destrava)."""
        try:
            self.page.bring_to_front()
        except Exception:  # noqa: BLE001
            pass
        hwnd = self._browser_hwnd()
        if hwnd:
            self._post_vk(0x12, True)
            self._post_vk(0x12, False)
            self.user32.SetForegroundWindow(hwnd)
            time.sleep(0.25)

    def _title(self, hwnd) -> str:
        n = self.user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        self.user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _exe(self, hwnd) -> str:
        pid = wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
            return buf.value.rsplit("\\", 1)[-1].lower() if ok else ""
        finally:
            k32.CloseHandle(h)

    def _is_test_window(self, hwnd) -> bool:
        if not hwnd or self._exe(hwnd) not in self.BROWSERS:
            return False
        title = self.page_title()
        return not title or title in self._title(hwnd)

    def _browser_hwnd(self):
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _):
            if self.user32.IsWindowVisible(hwnd) and self._is_test_window(hwnd):
                found.append(hwnd)
                return False
            return True
        self.user32.EnumWindows(cb, 0)
        return found[0] if found else None

    def cursor(self):
        pt = wintypes.POINT()
        return (pt.x, pt.y) if self.user32.GetCursorPos(ctypes.byref(pt)) else None

    def is_test_window_foreground(self):
        return self._is_test_window(self.user32.GetForegroundWindow())

    def _send(self, inp) -> None:
        if self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
            raise OSInputUnavailable(f"O Windows recusou a entrada (SendInput erro {ctypes.get_last_error()}): janela de outro "
                                     "usuário/administrador em primeiro plano ou sessão bloqueada")

    def _post_move(self, x, y):
        vx, vy = self.user32.GetSystemMetrics(SM_XVIRTUALSCREEN), self.user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw, vh = self.user32.GetSystemMetrics(SM_CXVIRTUALSCREEN), self.user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        nx = int(round((x - vx) * 65535 / max(1, vw - 1)))
        ny = int(round((y - vy) * 65535 / max(1, vh - 1)))
        inp = INPUT(type=INPUT_MOUSE)
        inp.u.mi = MOUSEINPUT(nx, ny, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, OUR_TAG)
        self._send(inp)
        self.last = (x, y)

    def _post_button(self, button, down):
        flag = {("left", True): MOUSEEVENTF_LEFTDOWN, ("left", False): MOUSEEVENTF_LEFTUP,
                ("right", True): MOUSEEVENTF_RIGHTDOWN, ("right", False): MOUSEEVENTF_RIGHTUP,
                ("middle", True): MOUSEEVENTF_MIDDLEDOWN, ("middle", False): MOUSEEVENTF_MIDDLEUP}[(button, down)]
        inp = INPUT(type=INPUT_MOUSE)
        inp.u.mi = MOUSEINPUT(0, 0, 0, flag, 0, OUR_TAG)
        self._send(inp)

    def _post_wheel(self, delta):
        inp = INPUT(type=INPUT_MOUSE)
        inp.u.mi = MOUSEINPUT(0, 0, ctypes.c_ulong(delta & 0xFFFFFFFF).value, MOUSEEVENTF_WHEEL, 0, OUR_TAG)
        self._send(inp)

    def _post_unicode(self, ch):
        code = ord(ch)
        # fora do plano básico (emoji etc.): dois "surrogates" UTF-16
        units = [0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)] if code > 0xFFFF else [code]
        for u in units:
            for up in (False, True):
                inp = INPUT(type=INPUT_KEYBOARD)
                inp.u.ki = KEYBDINPUT(0, u, KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0), 0, OUR_TAG)
                self._send(inp)

    def _post_vk(self, vk, down):
        inp = INPUT(type=INPUT_KEYBOARD)
        flags = (0 if down else KEYEVENTF_KEYUP) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
        inp.u.ki = KEYBDINPUT(vk, 0, flags, 0, OUR_TAG)
        self._send(inp)


def make(page, *, live: bool) -> _Base:
    return WindowsInput(page) if live else Recorder(page)
