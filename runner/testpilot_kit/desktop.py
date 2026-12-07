"""Execução determinística em app desktop Windows (pywinauto/UIA). Usado pelo TP quando TP_APP_KIND=desktop.

Localização em ordem: AutomationId → nome+tipo → recorte de imagem (OpenCV na captura da janela) → Tab → coordenada gravada.
"""
from __future__ import annotations

import os
import time


class DesktopDriver:
    def __init__(self, tp):
        from pywinauto import Application  # type: ignore[import-not-found]
        self.tp = tp
        self.app = Application(backend="uia").start(os.environ["TP_EXECUTABLE"])
        time.sleep(float(os.environ.get("TP_DESKTOP_START_WAIT_S", "3")))
        self.win = self.app.top_window()

    def close(self):
        try:
            self.app.kill()
        except Exception:  # noqa: BLE001
            pass

    def _uia(self, label: str):
        obj = self.tp.objects.get(label) or {}
        for loc in obj.get("locators", []):
            if loc["strategy"] == "uia":
                v = loc["value"]
                crit = {k: v[k] for k in ("auto_id", "title", "control_type") if v.get(k)}
                c = self.win.child_window(**crit)
                if c.exists(timeout=2):
                    self.tp._locator_used = "uia"
                    return c
        for crit in ({"auto_id": label}, {"title": label}, {"title_re": f".*{label}.*"}):
            c = self.win.child_window(**crit)
            if c.exists(timeout=1):
                self.tp._locator_used = "uia"
                return c
        return None

    def _point(self, label: str):
        import pywinauto.mouse as mouse  # type: ignore[import-not-found]
        fb = self.tp._object_fallback_point_desktop(label, self.win)
        if fb:
            self.tp._locator_used = fb[0]
            return mouse, fb[1]
        return mouse, None

    def click(self, label: str):
        c = self._uia(label)
        if c:
            c.click_input()
            return
        mouse, pt = self._point(label)
        if pt:
            mouse.click(coords=(int(pt[0]), int(pt[1])))
            return
        raise AssertionError(f'Controle "{label}" não encontrado (AutomationId, nome, imagem, coordenada)')

    def fill(self, label: str, value: str):
        c = self._uia(label)
        if c:
            c.set_edit_text(value) if hasattr(c, "set_edit_text") else c.type_keys(value, with_spaces=True)
            return
        mouse, pt = self._point(label)
        if pt:
            mouse.click(coords=(int(pt[0]), int(pt[1])))
            from pywinauto.keyboard import send_keys  # type: ignore[import-not-found]
            send_keys(value, with_spaces=True)
            return
        raise AssertionError(f'Campo "{label}" não encontrado')

    def expect_text(self, text: str):
        end = time.time() + self.tp.timeout_ms / 1000
        while time.time() < end:
            if self.win.child_window(title_re=f".*{text}.*").exists(timeout=0.5):
                self.tp._locator_used = "uia"
                return
        raise AssertionError(f'Texto esperado não apareceu: "{text}"')
