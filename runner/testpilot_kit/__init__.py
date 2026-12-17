"""testpilot_kit — biblioteca usada pelos scripts Python gerados (execução determinística).

Localização de elementos com fallback, nesta ordem:
  1. repositório de objetos do mapeamento (objects.json)
  2. data-testid → papel acessível (botão/link) → label → placeholder → texto
  3. OCR na captura de tela (RapidOCR, se instalado e módulo visual_ocr liberado) → clique por coordenada
Cada passo gera evento (JSONL), captura de tela e registra qual estratégia funcionou.
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Any

__all__ = ["TP", "StepFailed"]


class StepFailed(AssertionError):
    pass


class AgentRequired(Exception):
    """Passo em linguagem natural: precisa do agente (modo híbrido) — o runner assume."""


class ChallengeUnresolved(AssertionError):
    pass


# Chaves de teste oficiais publicadas pelos provedores para automação (sempre passam).
# reCAPTCHA v2: Google · hCaptcha: docs.hcaptcha.com · Turnstile: developers.cloudflare.com
TEST_SITEKEYS = {
    "6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI": "recaptcha",
    "10000000-ffff-ffff-ffff-000000000001": "hcaptcha",
    "1x00000000000000000000AA": "turnstile", "1x00000000000000000000BB": "turnstile",
}
CHALLENGE_JS = """() => {
  const out = [];
  const sk = el => el.getAttribute('data-sitekey') || (new URL(el.src || 'http://x', location.href).searchParams.get('k')) ||
                   (new URL(el.src || 'http://x', location.href).searchParams.get('sitekey')) || null;
  document.querySelectorAll('.g-recaptcha,[data-sitekey],iframe[src*="recaptcha"],iframe[src*="hcaptcha"],iframe[src*="challenges.cloudflare.com"],.h-captcha,.cf-turnstile')
    .forEach(el => { const s = (el.className || '') + ' ' + (el.src || '');
      out.push({vendor: /hcaptcha/.test(s) ? 'hcaptcha' : /cloudflare|turnstile/.test(s) ? 'turnstile' : 'recaptcha', sitekey: sk(el)}); });
  return out;
}"""


def _slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


class TP:
    def __init__(self) -> None:
        self.base_url = os.environ.get("TP_BASE_URL", "").rstrip("/")
        self.evidence_dir = Path(os.environ.get("TP_EVIDENCE_DIR", "evidencias"))
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.events_file = Path(os.environ.get("TP_EVENTS_FILE", "events.jsonl"))
        self.case_run_id = int(os.environ.get("TP_CASE_RUN_ID", "0"))
        self.vision = os.environ.get("TP_VISION", "fallback") != "off" and "visual_ocr" in os.environ.get("TP_MODULES", "visual_ocr")
        self.headless = os.environ.get("TP_HEADLESS", "1") == "1"
        self.timeout_ms = int(float(os.environ.get("TP_STEP_TIMEOUT_S", "10")) * 1000)
        objs = Path(os.environ.get("TP_OBJECTS", "objects.json"))
        self.objects: dict[str, Any] = json.loads(objs.read_text(encoding="utf-8")) if objs.exists() else {}
        self._pw = self._browser = self.page = None
        self._attached = False
        self._persistent = None
        self.app_kind = os.environ.get("TP_APP_KIND", "web")
        self._desktop = None
        self._http = None
        self._locator_used: str | None = None
        self._expected: str | None = None
        self.last_response = None

    # ---------- eventos ----------
    def emit(self, **ev: Any) -> None:
        ev.setdefault("case_run_id", self.case_run_id)
        ev.setdefault("ts", time.time())
        with self.events_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")

    @contextmanager
    def step(self, n: int, name: str):
        self._locator_used = None
        t0 = time.perf_counter()
        status, msg = "passed", None
        try:
            yield
        except AgentRequired:
            status, msg = "skipped", "Passo em linguagem natural: requer agente (modo híbrido)"
            raise
        except Exception as e:  # noqa: BLE001
            status, msg = "failed", str(e)[:1500]
            raise
        finally:
            shot = self._screenshot(f"{n:02d}_{_slug(name)[:40]}") if self.page else None
            self.emit(type="step", ord=n, name=name, status=status, duration_ms=int((time.perf_counter() - t0) * 1000),
                      locator=self._locator_used, screenshot=shot, message=msg)

    def _screenshot(self, name: str) -> str | None:
        try:
            p = self.evidence_dir / f"{name}.png"
            self.page.screenshot(path=str(p), full_page=False)
            self.emit(type="evidence_file", kind="screenshot", path=str(p))
            return str(p)
        except Exception:  # noqa: BLE001
            return None

    # ---------- navegador ----------
    def _ensure_page(self):
        """Modos de navegador (TP_BROWSER_MODE):
          isolated — navegador limpo a cada caso (padrão, mais determinístico)
          profile  — perfil persistente do usuário (TP_BROWSER_PROFILE_DIR): sessões, cookies e logins já feitos continuam
                     valendo, o que evita refazer login e reduz desafios anti-robô nos SEUS apps
          attach   — conecta ao Chrome que o usuário já abriu logado (TP_CDP_URL, ex.: http://127.0.0.1:9222)
        """
        if self.page:
            return self.page
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        mode = os.environ.get("TP_BROWSER_MODE", "isolated")
        kw: dict[str, Any] = {"headless": self.headless}
        exe = os.environ.get("TP_BROWSER_EXECUTABLE")
        channel = os.environ.get("TP_BROWSER_CHANNEL")
        if exe:
            kw["executable_path"] = exe
        elif channel:
            kw["channel"] = channel
        video = {"record_video_dir": str(self.evidence_dir / "video")} if os.environ.get("TP_VIDEO") == "1" else {}
        if mode == "attach":
            self._browser = self._pw.chromium.connect_over_cdp(os.environ.get("TP_CDP_URL", "http://127.0.0.1:9222"))
            ctx = self._browser.contexts[0] if self._browser.contexts else self._browser.new_context()
            self._attached = True
        elif mode == "profile":
            prof = os.environ.get("TP_BROWSER_PROFILE_DIR") or str(Path.home() / "TestPilotBrowserProfile")
            ctx = self._pw.chromium.launch_persistent_context(prof, viewport={"width": 1366, "height": 768}, locale="pt-BR",
                                                              **{**kw, "headless": False if os.environ.get("TP_HEADLESS") != "1" else True}, **video)
            self._persistent = ctx
        else:
            self._browser = self._pw.chromium.launch(**kw)
            ctx = self._browser.new_context(viewport={"width": 1366, "height": 768}, locale="pt-BR", **video)
        extra = json.loads(os.environ.get("TP_EXTRA_HEADERS", "{}") or "{}")
        if extra:  # liberação do ambiente de teste (ex.: header que o backend do app aceita só em HML)
            ctx.set_extra_http_headers(extra)
        self.page = ctx.new_page()
        self.page.set_default_timeout(self.timeout_ms)
        return self.page

    # ---------- desafios anti-robô (CAPTCHA) ----------
    def check_challenge(self) -> None:
        """Se a tela tem CAPTCHA: com chave de teste oficial, segue; com chave real, pausa e pede uma pessoa."""
        if not self.page:
            return
        try:
            found = self.page.evaluate(CHALLENGE_JS)
        except Exception:  # noqa: BLE001
            return
        if not found:
            return
        real = [c for c in found if c.get("sitekey") not in TEST_SITEKEYS]
        if not real:
            self.emit(type="log", level=20, component="captcha", message=f"Desafio {found[0]['vendor']} com chave de TESTE: segue normalmente")
            return
        c = real[0]
        self._screenshot("desafio_captcha")
        self.emit(type="human_needed", reason=f"Desafio {c['vendor']} com chave real na tela (sitekey {c.get('sitekey') or '?'}). "
                  "Resolva na tela da máquina de teste e confirme no Orqion Provixa. Para evitar a pausa, use chaves de teste ou um header de liberação no ambiente.",
                  vendor=c["vendor"], headless=self.headless)
        resume = self.events_file.with_name("resume.json")
        end = time.time() + float(os.environ.get("TP_HUMAN_TIMEOUT_S", "900"))
        while time.time() < end:
            if resume.exists():
                d = json.loads(resume.read_text(encoding="utf-8"))
                resume.unlink()
                if d.get("decision") != "allow":
                    raise ChallengeUnresolved("Desafio anti-robô não resolvido (negado ou pulado)")
                self._locator_used = "human"
                return
            time.sleep(1)
        raise ChallengeUnresolved("Desafio anti-robô não resolvido no tempo limite")

    def close(self) -> None:
        if self._desktop:
            self._desktop.close()
        try:
            if self._attached:   # navegador do usuário: fecha só a aba do teste, nunca o Chrome dele
                if self.page:
                    self.page.close()
            elif self._persistent:
                self._persistent.close()
            elif self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()
        finally:
            if self._http:
                self._http.close()

    def _url(self, path: str) -> str:
        return path if re.match(r"^https?://", path) else f"{self.base_url}/{path.lstrip('/')}"

    @property
    def desktop(self):
        if self.app_kind != "desktop":
            return None
        if self._desktop is None:
            from testpilot_kit.desktop import DesktopDriver
            self._desktop = DesktopDriver(self)
        return self._desktop

    def _object_fallback_point_desktop(self, label: str, win):
        obj = self.objects.get(label) or {}
        for loc in obj.get("locators", []):
            st, val = loc["strategy"], loc["value"]
            if st == "image_anchor" and self.vision:
                try:
                    import cv2  # type: ignore[import-not-found]
                    import numpy as np
                    img = np.array(win.capture_as_image().convert("RGB"))[:, :, ::-1]
                    p = Path(os.environ.get("TP_OBJECTS", "objects.json")).parent / val["image"]
                    tpl = cv2.imread(str(p), cv2.IMREAD_COLOR)
                    res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
                    _, score, _, at = cv2.minMaxLoc(res)
                    if score >= float(val.get("threshold", 0.85)):
                        r = win.rectangle()
                        return "image_anchor", (r.left + at[0] + tpl.shape[1] / 2, r.top + at[1] + tpl.shape[0] / 2)
                except Exception:  # noqa: BLE001
                    pass
            if st == "coordinates":
                return "coordinates", (float(val["x"]), float(val["y"]))
        return None

    def open(self, path: str) -> None:
        if self.desktop:
            self._locator_used = "app"
            return
        self._ensure_page().goto(self._url(path), wait_until="domcontentloaded")
        self._locator_used = "url"
        self.check_challenge()

    def _candidates(self, label: str, kind: str):
        pg = self._ensure_page()
        obj = self.objects.get(label)
        if obj:
            for loc in obj.get("locators", []):
                st, val = loc["strategy"], loc["value"]
                if st == "testid":
                    yield "testid", pg.get_by_test_id(val["selector"])
                elif st in ("css", "aria"):
                    yield st, pg.locator(val["selector"])
                elif st == "xpath":
                    yield st, pg.locator(f"xpath={val['selector']}")
        yield "testid", pg.get_by_test_id(_slug(label))
        if kind == "click":
            yield "aria", pg.get_by_role("button", name=label, exact=True)
            yield "aria", pg.get_by_role("link", name=label, exact=True)
            yield "text", pg.get_by_text(label, exact=True)
        else:
            yield "aria", pg.get_by_label(label, exact=True)
            yield "aria", pg.get_by_placeholder(label, exact=True)
            yield "css", pg.locator(f"[name='{_slug(label)}']")

    def _find(self, label: str, kind: str):
        for strategy, loc in self._candidates(label, kind):
            try:
                if loc.count() > 0 and loc.first.is_visible():
                    self._locator_used = strategy
                    return loc.first
            except Exception:  # noqa: BLE001
                continue
        return None

    def _object_fallback_point(self, label: str) -> tuple[str, tuple[float, float]] | None:
        """Último recurso do repositório de objetos: recorte de imagem (OpenCV) e depois coordenada gravada."""
        obj = self.objects.get(label) or {}
        for loc in obj.get("locators", []):
            st, val = loc["strategy"], loc["value"]
            if st == "image_anchor":
                pt = self._image_point(val.get("image"), float(val.get("threshold", 0.85)))
                if pt:
                    return "image_anchor", pt
            if st == "coordinates" and val.get("relative_to", "viewport") in ("viewport", "window"):
                return "coordinates", (float(val["x"]), float(val["y"]))
        return None

    def _image_point(self, image: str | None, threshold: float) -> tuple[float, float] | None:
        if not image or not self.vision:
            return None
        try:
            import cv2  # type: ignore[import-not-found]
            import numpy as np
        except Exception:  # noqa: BLE001
            return None
        p = Path(image)
        if not p.is_absolute():
            p = Path(os.environ.get("TP_OBJECTS", "objects.json")).parent / image
        if not p.exists():
            return None
        screen = cv2.imdecode(np.frombuffer(self.page.screenshot(), np.uint8), cv2.IMREAD_COLOR)
        tpl = cv2.imread(str(p), cv2.IMREAD_COLOR)
        if tpl is None or tpl.shape[0] > screen.shape[0] or tpl.shape[1] > screen.shape[1]:
            return None
        res = cv2.matchTemplate(screen, tpl, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(res)
        if score < threshold:
            return None
        return loc[0] + tpl.shape[1] / 2, loc[1] + tpl.shape[0] / 2

    def _tab_to(self, label: str) -> bool:
        """Navega com Tab até o elemento cuja ordem foi gravada no mapeamento."""
        obj = self.objects.get(label) or {}
        idx = obj.get("tab_index")
        if idx is None:
            return False
        self.page.locator("body").focus()
        for _ in range(int(idx)):
            self.page.keyboard.press("Tab")
        self._locator_used = "tab"
        return True

    def _ocr_point(self, text: str, below: bool = False) -> tuple[float, float] | None:
        if not self.vision:
            return None
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]
        except Exception:  # noqa: BLE001
            return None
        import numpy as np
        import cv2  # type: ignore[import-not-found]
        png = self.page.screenshot()
        img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        res, _ = RapidOCR()(img)
        target = _slug(text)
        for box, t, conf in res or []:
            if _slug(t) == target or target in _slug(t):
                xs, ys = [p[0] for p in box], [p[1] for p in box]
                x, y = sum(xs) / 4, sum(ys) / 4
                return (x, max(ys) + 18) if below else (x, y)
        return None

    def click(self, label: str) -> None:
        if self.desktop:
            return self.desktop.click(label)
        el = self._find(label, "click")
        if el:
            el.click()
            self.check_challenge()
            return
        pt = self._ocr_point(label)
        if pt:
            self.page.mouse.click(*pt)
            self._locator_used = "ocr_text"
            self.check_challenge()
            return
        fb = self._object_fallback_point(label)
        if fb:
            self._locator_used = fb[0]
            self.page.mouse.click(*fb[1])
            self.check_challenge()
            return
        if self._tab_to(label):
            self.page.keyboard.press("Enter")
            return
        raise StepFailed(f'Elemento clicável "{label}" não encontrado (testid, papel, texto' + (", OCR)" if self.vision else ")"))

    def fill(self, label: str, value: str) -> None:
        if self.desktop:
            return self.desktop.fill(label, value)
        el = self._find(label, "fill")
        if el:
            kind = (el.get_attribute("type") or "").lower()
            if kind in ("range", "color"):
                # controles deslizantes e de cor não aceitam digitação: define o valor e dispara os eventos
                el.evaluate("(e, v) => { e.value = v; e.dispatchEvent(new Event('input', {bubbles: true}));"
                            " e.dispatchEvent(new Event('change', {bubbles: true})); }", value)
            else:
                el.fill(value)
            return
        pt = self._ocr_point(label, below=True)
        if pt:
            self.page.mouse.click(*pt)
            self.page.keyboard.type(value)
            self._locator_used = "ocr_text"
            return
        fb = self._object_fallback_point(label)
        if fb:
            self.page.mouse.click(*fb[1])
            self.page.keyboard.type(value)
            self._locator_used = fb[0]
            return
        if self._tab_to(label):
            self.page.keyboard.type(value)
            return
        raise StepFailed(f'Campo "{label}" não encontrado')

    def select(self, label: str, value: str) -> None:
        el = self._find(label, "fill")
        if not el:
            raise StepFailed(f'Lista "{label}" não encontrada')
        for attempt in ({"label": value}, {"value": value}):
            try:
                el.select_option(**attempt, timeout=2000)
                return
            except Exception:  # noqa: BLE001
                pass
        # texto parcial da opção (ex.: "Mouse sem fio" em "Mouse sem fio — R$ 120,00")
        opts = el.evaluate("e => [...e.options].map(o => [o.value, o.textContent.trim()])")
        hit = next((v for v, t in opts if value.lower() in t.lower()), None)
        if hit is None:
            raise StepFailed(f'Opção "{value}" não existe em "{label}". Opções: {", ".join(t for _, t in opts)[:300]}')
        el.select_option(value=hit)

    def check(self, label: str, on: bool = True) -> None:
        """Marca/desmarca caixa de seleção ou opção de rádio pelo rótulo."""
        pg = self._ensure_page()
        for strategy, loc in (("aria", pg.get_by_label(label, exact=True)), ("aria", pg.get_by_role("checkbox", name=label)),
                              ("aria", pg.get_by_role("radio", name=label)), ("testid", pg.get_by_test_id(_slug(label)))):
            try:
                if loc.count() > 0:
                    loc.first.set_checked(on)
                    self._locator_used = strategy
                    return
            except Exception:  # noqa: BLE001
                continue
        raise StepFailed(f'Opção "{label}" não encontrada para {"marcar" if on else "desmarcar"}')

    def expect_url(self, part: str) -> None:
        pg = self._ensure_page()
        try:
            pg.wait_for_url(lambda u: part in u, timeout=self.timeout_ms)
            self._locator_used = "url"
        except Exception as e:  # noqa: BLE001
            raise StepFailed(f'URL esperada contendo "{part}", atual: {pg.url}') from e

    def expect_text(self, text: str) -> None:
        if self.desktop:
            return self.desktop.expect_text(text)
        loc = self._ensure_page().get_by_text(text)
        try:
            loc.first.wait_for(state="visible", timeout=self.timeout_ms)
            self._locator_used = "text"
        except Exception as e:  # noqa: BLE001
            raise StepFailed(f'Texto esperado não apareceu: "{text}"') from e

    def expect_absent(self, text: str) -> None:
        if self._ensure_page().get_by_text(text).count() > 0:
            raise StepFailed(f'Texto não deveria aparecer: "{text}"')

    def expect_field(self, label: str, value: str) -> None:
        el = self._find(label, "fill")
        if not el:
            raise StepFailed(f'Campo "{label}" não encontrado')
        got = el.input_value()
        if got != value:
            raise StepFailed(f'Campo "{label}": esperado "{value}", obtido "{got}"')

    # ---------- API ----------
    def api(self, method: str, path: str, json: Any = None, status: int = 200, contains: str | None = None, max_ms: int | None = None):
        import httpx
        if self._http is None:
            self._http = httpx.Client(timeout=30)
        t0 = time.perf_counter()
        r = self._http.request(method, self._url(path), json=json)
        elapsed = (time.perf_counter() - t0) * 1000
        self.last_response = r
        # sessão de API automática: um login que devolve token passa a autenticar os próximos passos do caso
        if r.status_code < 300 and "json" in r.headers.get("content-type", ""):
            try:
                tok = r.json().get("token") or r.json().get("access_token")
            except Exception:  # noqa: BLE001
                tok = None
            if isinstance(tok, str) and tok:
                self._http.headers["Authorization"] = f"Bearer {tok}"
        self._locator_used = "http"
        body = r.text[:4000]
        (self.evidence_dir / f"api_{method}_{_slug(path)[:40]}.txt").write_text(f"{method} {path} -> {r.status_code}\n{body}", encoding="utf-8")
        if r.status_code != status:
            raise StepFailed(f"{method} {path}: status esperado {status}, obtido {r.status_code}. Resposta: {body[:300]}")
        if contains and contains not in r.text:
            raise StepFailed(f'{method} {path}: resposta não contém "{contains}". Resposta: {body[:300]}')
        if max_ms is not None and elapsed > max_ms:
            raise StepFailed(f"{method} {path}: respondeu em {elapsed:.0f} ms, acima do limite de {max_ms} ms")
        self.emit(type="log", level="info", message=f"{method} {path} → {r.status_code} em {elapsed:.0f} ms")
        return r

    def wait(self, seconds: float) -> None:
        time.sleep(seconds)

    def note_expected(self, text: str) -> None:
        self._expected = text

    # ---------- passos para o agente ----------
    def agent_step(self, text: str) -> None:
        raise AgentRequired(text)

    def agent_task(self, title: str, expected: str | None = None, instructions: str | None = None) -> None:
        raise AgentRequired(title)
