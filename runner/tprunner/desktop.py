"""Exploração de apps desktop Windows por UI Automation (pywinauto, BSD) — só leitura da árvore de controles.

Para cada controle: AutomationId, nome, tipo, classe, posição (retângulo na tela), ordem de foco (Tab) e recorte de imagem.
Requer Windows e `pip install pywinauto pillow`. Abra o app numa sessão interativa (não como serviço sem área de trabalho).
"""
from __future__ import annotations

import base64
import io
import time

INTERACTIVE = {"Button", "Edit", "ComboBox", "CheckBox", "RadioButton", "MenuItem", "TabItem", "ListItem", "Hyperlink",
               "DataItem", "TreeItem", "Document", "SplitButton", "Spinner"}
KIND = {"Button": "button", "SplitButton": "button", "Edit": "input", "Document": "input", "ComboBox": "select", "CheckBox": "checkbox",
        "RadioButton": "radio", "MenuItem": "menu", "TabItem": "tab", "Hyperlink": "link"}


def explore(executable: str, max_controls: int = 300, wait_s: float = 4.0, crops: bool = True) -> list[dict]:
    from pywinauto import Application  # type: ignore[import-not-found]
    app = Application(backend="uia").start(executable)
    time.sleep(wait_s)
    pages = []
    try:
        for win in app.windows():
            elements, tab = [], 0
            for i, c in enumerate(win.descendants()):
                if len(elements) >= max_controls:
                    break
                info = c.element_info
                ctype = info.control_type
                if ctype not in INTERACTIVE or not c.is_visible():
                    continue
                r = info.rectangle
                focusable = bool(getattr(info, "element", None) and info.element.CurrentIsKeyboardFocusable)
                if focusable:
                    tab += 1
                el = {"kind": KIND.get(ctype, "control"), "label": (info.name or "").strip(), "automation_id": info.automation_id or None,
                      "control_type": ctype, "class_name": info.class_name, "tab_index": tab if focusable else None,
                      "bbox": {"x": r.left, "y": r.top, "w": r.width(), "h": r.height()}}
                if crops:
                    try:
                        buf = io.BytesIO()
                        c.capture_as_image().save(buf, format="PNG")
                        el["image_b64"] = base64.b64encode(buf.getvalue()).decode()
                    except Exception:  # noqa: BLE001
                        pass
                elements.append(el)
            shot = None
            try:
                buf = io.BytesIO()
                win.capture_as_image().save(buf, format="PNG")
                shot = base64.b64encode(buf.getvalue()).decode()
            except Exception:  # noqa: BLE001
                pass
            pages.append({"route": f"janela:{win.window_text()}", "title": win.window_text(), "elements": elements,
                          "screenshot_b64": shot, "kind": "desktop"})
    finally:
        try:
            app.kill()
        except Exception:  # noqa: BLE001
            pass
    return pages
