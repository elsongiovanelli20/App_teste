"""testpilot_kit — biblioteca usada pelos scripts Python gerados (execução determinística).

Localização de elementos com fallback, nesta ordem:
  1. repositório de objetos do mapeamento (objects.json)
  2. data-testid → papel acessível (botão/link) → label → placeholder → texto
  3. OCR na captura de tela (RapidOCR, se instalado e módulo visual_ocr liberado) → clique por coordenada
Cada passo gera evento (JSONL), captura de tela e registra qual estratégia funcionou. O coletor de evidências
(evidence.py) acrescenta trace do Playwright, console, rede, acessibilidade, desempenho e a caixa do elemento alvo.

Credenciais: nos passos use {{usuario}} e {{senha}} (ou {{user}}/{{password}}); o valor vem do cofre do servidor
só durante o trabalho, nunca aparece no plano, no código gerado, nos logs nem no trace.
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from testpilot_kit.evidence import Recorder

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


def _norm_input(v: str) -> str:
    """Compara digitado x gravado ignorando o que máscaras costumam acrescentar (pontos, traços, espaços, R$)."""
    return re.sub(r"[\s.\-/()_:,]", "", re.sub(r"R\$", "", v or "")).lower()


# Qual elemento recebe o clique no ponto (x, y): o próprio alvo (ou um filho) ou algo por cima dele.
HIT_JS = """(e, p) => { const t = document.elementFromPoint(p.x, p.y);
  if (!t) return { ok: false, over: 'nada (fora da tela)' };
  if (e === t || e.contains(t) || t.contains(e) || (e.labels && [...e.labels].some(l => l.contains(t)))) return { ok: true };
  const d = t.closest('label'); if (d && (d.control === e)) return { ok: true };
  const cls = (t.className && typeof t.className === 'string') ? '.' + t.className.trim().split(/\\s+/).slice(0, 2).join('.') : '';
  let fixed = false; for (let n = t; n && n !== document.body; n = n.parentElement) {
    const pos = getComputedStyle(n).position; if (pos === 'fixed' || pos === 'sticky') { fixed = true; break; } }
  return { ok: false, fixed, over: t.tagName.toLowerCase() + (t.id ? '#' + t.id : '') + cls }; }"""

def find_user_browser() -> str | None:
    """Chrome ou Edge instalado na máquina (o navegador "de verdade" do usuário)."""
    import shutil
    cands = []
    if os.name == "nt":
        for base in (os.environ.get("PROGRAMFILES", r"C:\Program Files"), os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                     os.environ.get("LOCALAPPDATA", "")):
            cands += [Path(base) / "Google/Chrome/Application/chrome.exe", Path(base) / "Microsoft/Edge/Application/msedge.exe"]
    else:
        cands += [Path(p) for p in (shutil.which("google-chrome") or "", shutil.which("chromium") or "", shutil.which("microsoft-edge") or "") if p]
        cands.append(Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
    return next((str(c) for c in cands if str(c) and c.exists()), None)


def user_browser_profile() -> str:
    """Perfil de testes do usuário: separado do perfil pessoal (o Chrome não permite automação no perfil padrão)."""
    base = Path(os.environ.get("TP_DATA_DIR") or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Provixa.IA"))
    return str(base / "navegador-perfil")


def _cdp_alive(url: str) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/json/version", timeout=1.5) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def launch_user_browser(cdp_url: str, profile: str, url: str | None = None) -> None:
    """Abre o Chrome/Edge do usuário com o perfil de testes e a porta de depuração local (só 127.0.0.1)."""
    import subprocess
    from urllib.parse import urlsplit
    exe = os.environ.get("TP_BROWSER_EXECUTABLE") or find_user_browser()
    if not exe:
        raise RuntimeError("Chrome ou Edge não encontrado nesta máquina para o modo 'meu navegador'")
    port = urlsplit(cdp_url).port or 9222
    Path(profile).mkdir(parents=True, exist_ok=True)
    subprocess.Popen([exe, f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1", f"--user-data-dir={profile}",
                      "--no-first-run", "--no-default-browser-check", *( [url] if url else [] )],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    end = time.time() + 20
    while time.time() < end and not _cdp_alive(cdp_url):
        time.sleep(0.3)
    if not _cdp_alive(cdp_url):
        raise RuntimeError("O navegador do usuário abriu, mas não respondeu na porta de depuração local")


# Camada visual só para o vídeo: cursor, clique e teclas. pointer-events:none e aria-hidden: não interfere no app.
OVERLAY_JS = r"""(() => { if (window.__tpOverlay) return; window.__tpOverlay = 1;
  const mk = () => { if (!document.body) return requestAnimationFrame(mk);
    const o = document.createElement('div'); o.id = '__tp_overlay'; o.setAttribute('aria-hidden', 'true');
    o.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483647';
    o.innerHTML = '<div id="__tp_c" style="position:fixed;width:18px;height:18px;margin:-9px 0 0 -9px;border-radius:50%;'
      + 'background:rgba(244,114,48,.35);border:2px solid #f47230;left:-40px;top:-40px;transition:transform .08s"></div>'
      + '<div id="__tp_k" style="position:fixed;left:16px;bottom:16px;font:600 13px Segoe UI,system-ui;color:#fff;'
      + 'background:rgba(11,19,36,.82);padding:6px 10px;border-radius:8px;display:none;max-width:60vw;white-space:nowrap;overflow:hidden"></div>'
      + '<div style="position:fixed;right:12px;top:10px;font:600 11px Segoe UI,system-ui;color:#fff;background:rgba(37,125,224,.85);'
      + 'padding:3px 8px;border-radius:6px">Provixa.IA · modo __MODE__</div>';
    document.documentElement.appendChild(o);
    const c = o.querySelector('#__tp_c'), k = o.querySelector('#__tp_k'); let buf = '', tm;
    addEventListener('mousemove', e => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true);
    addEventListener('mousedown', () => { c.style.transform = 'scale(.6)'; c.style.background = 'rgba(244,114,48,.8)'; }, true);
    addEventListener('mouseup', () => { c.style.transform = ''; c.style.background = 'rgba(244,114,48,.35)'; }, true);
    addEventListener('keydown', e => { const t = e.target || {};
      const hide = t.type === 'password' || (t.closest && t.closest('[data-sensitive],[data-tp-mask]')) || /cc-|one-time/.test(t.autocomplete || '');
      const key = e.key.length === 1 ? (hide ? '•' : e.key) : '⟨' + e.key + '⟩';
      buf = (buf + key).slice(-48); k.textContent = '⌨ ' + buf; k.style.display = 'block';
      clearTimeout(tm); tm = setTimeout(() => { k.style.display = 'none'; buf = ''; }, 1400); }, true);
  }; mk(); })();"""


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
        self._ctx = None
        self._attached = False
        self._pageerrors: list[str] = []
        self._persistent = None
        self.app_kind = os.environ.get("TP_APP_KIND", "web")
        self._desktop = None
        self._http = None
        self._locator_used: str | None = None
        self._expected: str | None = None
        self.last_response = None
        self.credentials = {"usuario": os.environ.get("TP_CRED_USER", ""), "senha": os.environ.get("TP_CRED_PASS", "")}
        self.credentials |= {"user": self.credentials["usuario"], "password": self.credentials["senha"],
                             "login": self.credentials["usuario"], "email": self.credentials["usuario"]}
        self.rec = Recorder(self.evidence_dir, self.emit, [self.credentials["senha"]])
        # a gravação do teste é evidência padrão (desligue com evidence.video=false)
        self.video = os.environ.get("TP_VIDEO", "1") != "0"
        # fast: preenchimento direto (como uma integração/automação) · human: mouse e teclado como uma pessoa
        # tela (TP_VIEWPORT=390x844 simula celular), fuso, relógio e aleatoriedade (TP_CLOCK, TP_RANDOM_SEED) controlados:
        # testes repetíveis em apps que usam data atual ou Math.random
        vp = (os.environ.get("TP_VIEWPORT") or "1366x768").lower().split("x")
        self.viewport = {"width": int(vp[0]), "height": int(vp[1])} if len(vp) == 2 and all(x.isdigit() for x in vp) else {"width": 1366, "height": 768}
        self.timezone = os.environ.get("TP_TIMEZONE") or "America/Sao_Paulo"
        self.dialogs: list[dict] = []
        self._dialog_policy: tuple[bool, str | None] | None = None
        _im = os.environ.get("TP_INPUT_MODE", "fast").lower()
        # human: movimento e digitação de pessoa via navegador (Playwright); os: mouse e teclado REAIS do Windows (SendInput)
        self.input_mode = ("os" if _im in ("os", "windows", "sistema", "os-real") else
                           "human" if _im in ("human", "usuario", "real") else "fast")
        self._osi = None
        if self.input_mode == "os":
            self.headless = False            # entrada real precisa da janela do navegador visível
        self.vars: dict[str, str] = {}      # valores capturados na tela durante o caso ({{protocolo}})
        self.data: dict[str, Any] = {}      # linha da planilha de massa ({{coluna}})
        self.row: int | None = None
        self.step_offset = 0
        self.attempt_offset = int(os.environ.get("TP_STEP_OFFSET", "0") or 0)   # tentativa seguinte (outro motor): passos 1001+
        self.soft_js = False                # "- javascript: registrar" no plano
        self.soft_checks = False            # "- verificações: continuar" no plano
        self.soft_failures: list[str] = []

    def _val(self, value: str) -> str:
        """Troca {{usuario}}/{{senha}} pelo valor do cofre, {{protocolo}} (e outros) pelo que foi capturado na tela
        e {{coluna}} pela linha da planilha de massa. Placeholder sem valor é erro claro (nunca vira texto literal)."""
        def rep(m):
            k = m.group(1).strip().lower()
            if k in self.credentials:
                if not self.credentials[k]:
                    raise StepFailed(f"O passo usa {{{{{k}}}}}, mas o ambiente não tem credencial no cofre "
                                     "(Projeto → Ambientes → Credencial de acesso)")
                return self.credentials[k]
            if k in self.vars:
                return str(self.vars[k])
            if k in self.data:
                return "" if self.data[k] is None else str(self.data[k])
            if self.data or self.vars or k in ("protocolo", "identificador", "numero"):
                raise StepFailed(f"O passo usa {{{{{k}}}}}, mas não há coluna \"{k}\" na planilha da massa nem valor capturado "
                                 "antes (capturar protocolo)")
            return m.group(0)
        return re.sub(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}", rep, value) if isinstance(value, str) else value

    def use_data(self, row: dict, n_steps: int = 0) -> None:
        """Linha da planilha de massa deste teste: {{coluna}} nos passos usa estes valores; os passos são numerados
        por linha (linha 3 de 40 passos começa no passo 81) e a massa usada fica na evidência (massa.json)."""
        self.row = int(row.get("_linha") or 1)
        self.data = {str(k).strip().lower(): v for k, v in row.items() if not str(k).startswith("_")}
        self.step_offset = (self.row - 1) * int(n_steps or 0)
        self.rec.data_row = {"linha": self.row, "dados": {k: v for k, v in self.data.items()
                                                          if not any(w in k for w in ("senha", "password", "token"))}}
        self.rec.note(f"Massa: linha {self.row:02d} da planilha")

    # ---------- eventos ----------
    def emit(self, **ev: Any) -> None:
        ev.setdefault("case_run_id", self.case_run_id)
        ev.setdefault("ts", time.time())
        with self.events_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")

    @contextmanager
    def step(self, n: int, name: str, check: bool = False):
        n = n + self.step_offset + self.attempt_offset         # massa (linha N) e nova tentativa com outro motor
        if self.row:
            name = f"Linha {self.row:02d} · {name}"
        self._locator_used = None
        self.rec.step_begin(n, name)
        t0 = time.perf_counter()
        status, msg = "passed", None
        err0 = len(self._pageerrors)
        try:
            yield
            # exceção JavaScript não tratada durante o passo: a tela quebrou mesmo que o passo "tenha funcionado"
            if self.page and os.environ.get("TP_FAIL_ON_PAGEERROR", "1") != "0":
                self.page.wait_for_timeout(150)
                if len(self._pageerrors) > err0:
                    msg_js = f"Exceção JavaScript não tratada na página durante o passo: {self._pageerrors[err0][:300]}"
                    if not self.soft_js:
                        raise StepFailed(msg_js)
                    # plano pediu "javascript: registrar": o defeito fica registrado, o fluxo continua para mostrar
                    # até onde o app vai — e o caso é reprovado no fim (tp.finish), nunca passa com erro de JS
                    self.soft_failures.append(f"passo {n}: {msg_js}")
                    self.emit(type="log", level=40, message=f"Defeito registrado (o teste segue): {msg_js}")
        except AgentRequired:
            status, msg = "skipped", "Passo em linguagem natural: requer agente (modo híbrido)"
            raise
        except StepFailed as e:
            status, msg = "failed", str(e)[:1500]
            if not (check and self.soft_checks):
                if self.soft_failures:
                    # a causa costuma ser o defeito registrado antes; a interrupção aparece depois dele
                    raise StepFailed("Defeito(s) registrado(s) antes: " + " · ".join(self.soft_failures[:3])
                                     + f" — depois o fluxo parou no passo {n}: {msg[:400]}") from e
                raise
            # plano pediu "verificações: continuar": a verificação reprovada fica registrada e o fluxo segue
            # (ações continuam interrompendo); o caso é reprovado no fim por tp.finish()
            self.soft_failures.append(f"passo {n}: {msg[:300]}")
        except Exception as e:  # noqa: BLE001
            status, msg = "failed", str(e)[:1500]
            raise
        finally:
            duration = int((time.perf_counter() - t0) * 1000)
            details = self.rec.step_end(status == "failed") if self.page else {}
            base = f"{n:02d}_{_slug(name)[:40]}"
            shot = self._screenshot(base) if self.page else None
            if status == "failed" and self.page:
                # na falha: página inteira e o HTML da tela, para o diagnóstico (a IA e quem analisa)
                full = self._screenshot(f"{base}_falha_pagina_inteira", full_page=True)
                if full:
                    details["full_page"] = Path(full).name
                dom = self.evidence_dir / f"{base}_falha_dom.html"
                if self.rec.dom_snapshot(dom):
                    self.emit(type="evidence_file", kind="dom", path=str(dom))
                    details["dom"] = dom.name
            self.emit(type="step", ord=n, name=name, status=status, duration_ms=duration,
                      locator=self._locator_used, screenshot=shot, message=self.rec.scrub(msg) if msg else msg, details=details)

    def _screenshot(self, name: str, full_page: bool = False) -> str | None:
        p = self.evidence_dir / f"{name}.png"
        if not self.rec.screenshot(p, full_page=full_page):
            return None
        self.emit(type="evidence_file", kind="screenshot", path=str(p))
        return str(p)

    # ---------- navegador ----------
    def _ensure_page(self):
        """Modos de navegador (TP_BROWSER_MODE):
          isolated — navegador limpo a cada caso (padrão, mais determinístico)
          profile  — perfil persistente do usuário (TP_BROWSER_PROFILE_DIR): sessões, cookies e logins já feitos continuam
                     valendo, o que evita refazer login e reduz desafios anti-robô nos SEUS apps
          attach   — conecta ao Chrome que o usuário já abriu logado (TP_CDP_URL, ex.: http://127.0.0.1:9222)
          private  — Chrome/Edge instalado em janela anônima/InPrivate (apps que só abrem sem sessão/cache anteriores)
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
        video = {"record_video_dir": str(self.evidence_dir / "video"), "record_video_size": dict(self.viewport)} if self.video else {}
        cdp = os.environ.get("TP_CDP_URL", "http://127.0.0.1:9222")
        prof = os.environ.get("TP_BROWSER_PROFILE_DIR") or user_browser_profile()
        if mode == "profile" and _cdp_alive(cdp):
            mode = "attach"     # o navegador de testes do usuário já está aberto com esse perfil: usa ele em vez de abrir outro
        if mode == "attach":
            if not _cdp_alive(cdp):
                launch_user_browser(cdp, prof)
            self._browser = self._pw.chromium.connect_over_cdp(cdp)
            ctx = self._browser.contexts[0] if self._browser.contexts else self._browser.new_context()
            self._attached = True
            self.rec.note("Navegador do usuário (conectado): Chrome/Edge real, sem marcas de automação; vídeo não disponível neste modo")
        elif mode == "profile":
            # Chrome/Edge instalado + perfil próprio de testes, sem os sinais que sistemas anti-robô procuram
            # (--enable-automation, navigator.webdriver): sessões e logins feitos nesse perfil continuam valendo
            exe = os.environ.get("TP_BROWSER_EXECUTABLE") or find_user_browser()
            pkw = {"executable_path": exe} if exe else ({"channel": channel} if channel else {"channel": "msedge" if os.name == "nt" else "chrome"})
            ctx = self._pw.chromium.launch_persistent_context(
                prof, headless=False, viewport={"width": 1366, "height": 768}, locale="pt-BR",
                ignore_default_args=["--enable-automation"], args=["--disable-blink-features=AutomationControlled", "--no-first-run"],
                **pkw, **video)
            self._persistent = ctx
            self.rec.note("Navegador do usuário (perfil de testes): Chrome/Edge real, sem marcas de automação")
        elif mode == "private":
            # janela anônima/InPrivate do Chrome/Edge instalado: sem cookies, cache ou sessão de antes (há apps que só abrem assim)
            exe = os.environ.get("TP_BROWSER_EXECUTABLE") or find_user_browser()
            pkw = {"executable_path": exe} if exe else ({"channel": channel} if channel else {})
            flag = "-inprivate" if "edge" in (exe or channel or "").lower() else "--incognito"
            self._browser = self._pw.chromium.launch(headless=self.headless, ignore_default_args=["--enable-automation"],
                                                     args=[flag, "--disable-blink-features=AutomationControlled", "--no-first-run"], **pkw)
            ctx = self._browser.new_context(viewport=self.viewport, locale="pt-BR", timezone_id=self.timezone, **video)
            self.rec.note("Janela anônima/InPrivate do " + ("Edge" if flag == "-inprivate" else "Chrome") + ": sem cookies, cache ou sessão anteriores")
        else:
            self._browser = self._pw.chromium.launch(**kw)
            ctx = self._browser.new_context(viewport=self.viewport, locale="pt-BR", timezone_id=self.timezone,
                                            is_mobile=self.viewport["width"] < 600, has_touch=self.viewport["width"] < 600, **video)
        if not self._attached:   # no navegador real do usuário não injeta relógio/semente/cursor (valeriam para todas as abas dele)
            self._install_controls(ctx)
        if self.video and not self._attached:
            try:   # cursor, clique e teclas visíveis no vídeo (somem nos prints; senhas aparecem como •)
                ctx.add_init_script(OVERLAY_JS.replace("__MODE__", "usuário real (Windows)" if self.input_mode == "os" else "usuário real" if self.input_mode == "human" else "rápido"))
            except Exception:  # noqa: BLE001
                pass
        extra = json.loads(os.environ.get("TP_EXTRA_HEADERS", "{}") or "{}")
        if extra and not self._attached:  # liberação do ambiente de teste (ex.: header que o backend do app aceita só em HML)
            ctx.set_extra_http_headers(extra)
        self.page = ctx.new_page()
        if self._attached and extra:
            self.page.set_extra_http_headers(extra)
        self.page.set_default_timeout(self.timeout_ms)
        # abrir página espera mais que um passo: apps reais carregam CSS/JS de CDN antes do DOM ficar pronto
        self.page.set_default_navigation_timeout(max(self.timeout_ms, int(float(os.environ.get("TP_NAV_TIMEOUT_S", "45")) * 1000)))
        self.page.on("dialog", self._on_dialog)
        self.page.on("pageerror", lambda e: self._pageerrors.append(self.rec.scrub(str(e))))
        self._ctx = ctx
        self.rec.attach(ctx, self.page)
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
                  "Resolva na tela da máquina de teste e confirme no Provixa.IA. Para evitar a pausa, use chaves de teste ou um header de liberação no ambiente.",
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
        video = None
        if self.page is not None:
            for kind, path in self.rec.finish():
                self.emit(type="evidence_file", kind=kind, path=str(path))
            self.emit(type="case_quality", quality=self.rec.quality())
            try:
                video = self.page.video.path() if self.video and self.page.video else None
                # página que nunca saiu do about:blank (ex.: caso só com sondagem sem login): vídeo em branco não é evidência
                if video and (self.page.url or "about:blank") == "about:blank":
                    self._blank_video = video
                    video = None
            except Exception:  # noqa: BLE001
                video = None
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
            if video and Path(video).exists():   # o vídeo só fica completo depois que o contexto fecha
                self.emit(type="evidence_file", kind="video", path=str(video))
            blank = getattr(self, "_blank_video", None)
            if blank:
                try:
                    Path(blank).unlink(missing_ok=True)
                except OSError:
                    pass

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
        path = self._val(path)
        if self.desktop:
            self._locator_used = "app"
            return
        self._ensure_page().goto(self._url(path), wait_until="domcontentloaded")
        self._locator_used = "url"
        self.check_challenge()

    def _explicit(self, label: str):
        """Seletor explícito escrito pelo testador: "#id", "[data-x=y]", "css=...", "xpath=..." (ou None se for um rótulo)."""
        pg = self._ensure_page()
        if label.startswith(("#", "[", "css=")):
            return "css", pg.locator(label[4:] if label.startswith("css=") else label)
        if label.startswith(("xpath=", "//")):
            return "xpath", pg.locator(label if label.startswith("xpath=") else "xpath=" + label)
        return None

    def _candidates(self, label: str, kind: str):
        pg = self._ensure_page()
        ex = self._explicit(label)
        if ex:
            yield ex
            return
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
            # <label>Cor <select>…</select></label>: o nome acessível vira "Cor --" (inclui a opção escolhida);
            # aceita rótulo que COMEÇA com o texto pedido, só se for o único campo assim (nunca chuta entre vários)
            if label.strip():
                yield "aria-prefix", pg.get_by_label(re.compile(r"^\s*" + re.escape(label.strip()) + r"(?![\w])", re.I))

    def _find(self, label: str, kind: str):
        for strategy, loc in self._candidates(label, kind):
            try:
                if strategy == "aria-prefix":
                    vis = [x for x in loc.all() if x.is_visible()]
                    if len(vis) == 1:
                        self._locator_used = "aria"
                        return vis[0]
                    continue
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

    # ---------- controles do ambiente do navegador ----------
    def _install_controls(self, ctx) -> None:
        clock = os.environ.get("TP_CLOCK")
        if clock:
            try:
                from datetime import datetime as _dt
                ctx.clock.set_fixed_time(_dt.fromisoformat(clock)) if os.environ.get("TP_CLOCK_FIXED") == "1" else ctx.clock.install(time=_dt.fromisoformat(clock))
            except Exception as e:  # noqa: BLE001
                self.emit(type="log", level=30, message=f"relógio controlado indisponível: {e}")
        seed = os.environ.get("TP_RANDOM_SEED")
        if seed:
            # semente + linha da massa: repetível, e cada linha gera valores próprios (protocolos diferentes)
            base_seed = (int(seed) if seed.isdigit() else 42) + (self.row or 0)
            ctx.add_init_script("(() => { let s = %d >>> 0; Math.random = () => { s = (s + 0x6D2B79F5) >>> 0; let t = s;"
                                " t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61);"
                                " return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; })();" % base_seed)
            self.rec.note(f"Math.random controlado (semente {base_seed})")

    def _on_dialog(self, d) -> None:
        """alert/confirm/prompt: registra o texto (evidência) e responde conforme o passo pediu (padrão: aceitar)."""
        self.dialogs.append({"type": d.type, "message": self.rec.scrub(d.message)[:500]})
        self.rec.note(f"Diálogo {d.type}: {self.rec.scrub(d.message)[:200]}")
        accept = self._dialog_policy[0] if self._dialog_policy else True
        try:
            d.accept() if accept else d.dismiss()
        except Exception:  # noqa: BLE001
            pass

    def expect_dialog(self, accept: bool = True, contains: str | None = None) -> None:
        """Confirma/cancela o próximo diálogo (ou o que acabou de abrir) e verifica o texto."""
        self._dialog_policy = (accept, contains)
        deadline = time.time() + self.timeout_ms / 1000
        n0 = len(self.dialogs)
        while time.time() < deadline and not self.dialogs:
            self.page.wait_for_timeout(100)
        last = self.dialogs[-1] if self.dialogs else None
        if not last:
            raise StepFailed("Nenhum diálogo (alert/confirm) apareceu")
        if contains and contains.lower() not in last["message"].lower():
            raise StepFailed(f'Diálogo diz "{last["message"][:200]}", esperado conter "{contains}"')
        _ = n0

    def upload(self, label: str, path: str) -> None:
        """Envia arquivo da massa de teste (pasta 'massa' do código gerado ou caminho absoluto) no campo de arquivo."""
        label, path = self._val(label), self._val(path)
        p = Path(path)
        if not p.is_absolute():
            for base in (Path.cwd() / "anexos", Path.cwd() / "massa", Path.cwd(), self.evidence_dir.parent):
                if (base / path).exists():
                    p = base / path
                    break
        if not p.exists():
            raise StepFailed(f'Arquivo de massa "{path}" não encontrado (coloque em anexos/ do pacote)')
        pg = self._ensure_page()
        ex = self._explicit(label)
        if ex:
            # seletor explícito vale só ele (nunca cai em "o primeiro campo de arquivo da tela"); se apontar para um
            # botão/área, usa o input de arquivo de dentro
            inner = ex[1].locator("input[type=file]")
            cands = [ex[1]] if self._is_file_input(ex[1]) else [inner]
        else:
            files = pg.locator("input[type=file]")
            cands = [pg.get_by_label(label, exact=False), pg.locator(f'input[type=file][name="{label}"]')]
            try:
                if files.count() == 1:          # rótulo não achado, mas só existe um campo de arquivo: sem ambiguidade
                    cands.append(files)
            except Exception:  # noqa: BLE001
                pass
        for loc in cands:
            try:
                if loc.count() > 0:
                    if self.input_mode in ("human", "os") and ex and not loc.first.is_visible():
                        # campo escondido atrás de um botão estilizado: o seletor do plano aponta o input; envia direto
                        loc.first.set_input_files(str(p))
                        self.rec.note(f"Upload em {label}: campo escondido, arquivo enviado direto ao input")
                        self._locator_used = ex[0]
                        return
                    if self.input_mode in ("human", "os"):
                        with pg.expect_file_chooser(timeout=self.timeout_ms) as fc:
                            trigger = pg.get_by_text(label, exact=False).first
                            self._human_click(trigger if trigger.count() else loc.first, label)
                        fc.value.set_files(str(p))
                    else:
                        loc.first.set_input_files(str(p))
                    self._locator_used = ex[0] if ex else "aria"
                    return
            except StepFailed:
                raise
            except Exception:  # noqa: BLE001
                continue
        raise StepFailed(f'Campo de arquivo "{label}" não encontrado')

    def _is_file_input(self, loc) -> bool:
        try:
            return loc.count() > 0 and (loc.first.evaluate("e => e.tagName === 'INPUT' && e.type === 'file'") is True)
        except Exception:  # noqa: BLE001
            return False

    def _any(self, label: str):
        pg = self._ensure_page()
        ex = self._explicit(label)
        if ex:     # seletor explícito: só ele vale (não cai para texto parecido)
            try:
                if ex[1].count() > 0:
                    self._locator_used = ex[0]
                    return ex[1].first
            except Exception:  # noqa: BLE001
                pass
            return None
        for strategy, loc in (("aria", pg.get_by_label(label, exact=True)), ("aria", pg.get_by_role("button", name=label)),
                              ("aria", pg.get_by_role("link", name=label)), ("testid", pg.get_by_test_id(_slug(label))),
                              ("text", pg.get_by_text(label, exact=True)), ("text", pg.get_by_text(label))):
            try:
                if loc.count() > 0:
                    self._locator_used = strategy
                    return loc.first
            except Exception:  # noqa: BLE001
                continue
        return None

    def expect_enabled(self, label: str, enabled: bool = True) -> None:
        label = self._val(label)
        el = self._any(label)
        if el is None:
            raise StepFailed(f'"{label}" não encontrado')
        self.rec.mark_element(el)
        now = el.is_enabled()
        if now != enabled:
            raise StepFailed(f'"{label}" está {"habilitado" if now else "desabilitado"}; esperado {"habilitado" if enabled else "desabilitado"}')

    def expect_visible(self, label: str, visible: bool = True) -> None:
        label = self._val(label)
        pg = self._ensure_page()
        deadline = time.time() + (self.timeout_ms / 1000 if visible else 2)
        while True:
            el = self._any(label)
            if el is not None and not el.is_visible():
                ex = self._explicit(label)          # seletor com várias ocorrências: procura uma visível
                alt = self._first_visible(ex[1], 0) if ex else None
                el = alt or el
            now = bool(el is not None and el.is_visible())
            if now == visible:
                if el is not None:
                    self.rec.mark_element(el)
                return
            if time.time() > deadline:
                raise StepFailed(f'"{label}" {"não está visível" if visible else "continua visível"}')
            pg.wait_for_timeout(150)

    # ---------- sondagens de segurança ativas (só com TP_SECURITY_ACTIVE=1, nunca em produção) ----------
    def _active_allowed(self) -> None:
        if os.environ.get("TP_SECURITY_ACTIVE") != "1":
            raise AgentRequired("Sondagem de segurança ativa desligada neste ambiente (Projeto > Ambientes > Segurança ativa)")

    # imagem data: inválida dispara onerror sem pedir nada ao servidor (src=x gerava um 404 falso no console do app)
    XSS_PAYLOAD = '<img src="data:image/png;base64,tp" onerror="window.__tpXss=\'{tag}\'">"><svg onload="window.__tpXss=\'{tag}\'">'

    def probe_xss(self, label: str) -> None:
        """Preenche o campo com um marcador inofensivo (não faz requisição nem altera nada além do texto).
        Se em QUALQUER passo seguinte o marcador executar, o Recorder registra XSS (refletido ou armazenado)."""
        self._active_allowed()
        tag = f"{os.environ.get('TP_CASE_CODE', 'caso')}:{_slug(label)[:30]}"
        self.fill(label, self.XSS_PAYLOAD.format(tag=tag))
        self.rec.note(f'Marcador de XSS inserido em "{label}"')

    def expect_no_xss(self) -> None:
        fired = self._ensure_page().evaluate("() => window.__tpXss || null")
        if fired:
            raise StepFailed(f"XSS: o marcador injetado em {fired} foi executado pela página")

    def probe_auth(self, path: str, login_hint: str = "login") -> None:
        """Abre a rota num navegador SEM sessão: o app deve pedir login (redirecionar ou negar)."""
        self._active_allowed()
        pg = self._ensure_page()
        browser = pg.context.browser
        if browser is None:
            raise AgentRequired("Sondagem sem sessão precisa do modo de navegador isolado")
        # o navegador sem sessão também é gravado: é ele que mostra o que aconteceu (a página principal fica em branco)
        rec = {"record_video_dir": str(self.evidence_dir / "video"), "record_video_size": dict(self.viewport)} if self.video else {}
        ctx = browser.new_context(viewport=self.viewport, locale="pt-BR", **rec)
        p2 = None
        try:
            p2 = ctx.new_page()
            p2.set_default_navigation_timeout(int(float(os.environ.get("TP_NAV_TIMEOUT_S", "45")) * 1000))
            resp = p2.goto(self._url(path), wait_until="domcontentloaded")
            p2.wait_for_timeout(800)
            url, body = p2.url.lower(), (p2.inner_text("body") or "").lower()
            asks_login = any(w in url for w in (login_hint, "signin", "entrar", "auth", "sso")) or \
                any(w in body for w in ("entrar", "login", "senha", "acesso negado", "não autorizado", "unauthorized", "forbidden")) or \
                (resp is not None and resp.status in (401, 403))
            if not asks_login:
                shot = self.evidence_dir / f"sem_login_{_slug(path)[:40]}.png"
                try:
                    p2.screenshot(path=str(shot))
                    self.emit(type="evidence_file", kind="screenshot", path=str(shot))
                except Exception:  # noqa: BLE001
                    pass
                self.rec._sec("auth_missing", "critical", "Tela protegida acessível sem login",
                              f"{path} abriu o conteúdo sem sessão (status {resp.status if resp else '?'}).", self._url(path))
                raise StepFailed(f'"{path}" abriu sem login: falta controle de acesso (OWASP A01)')
        finally:
            vid = None
            try:
                vid = p2.video.path() if (p2 is not None and self.video and p2.video) else None
            except Exception:  # noqa: BLE001
                vid = None
            ctx.close()
            if vid and Path(vid).exists():
                dst = Path(vid).with_name(f"sem_login_{_slug(path)[:40]}.webm")
                try:
                    Path(vid).replace(dst)
                    vid = dst
                except OSError:
                    pass
                self.emit(type="evidence_file", kind="video", path=str(vid))

    def probe_upload(self, label: str, path: str, error_text: str | None = None) -> None:
        """Envia um arquivo que o app deveria recusar (ex.: .exe, .html, arquivo gigante): espera mensagem de erro
        ou que o arquivo não seja aceito."""
        self._active_allowed()
        self.upload(label, path)
        pg = self._ensure_page()
        pg.wait_for_timeout(1200)
        body = (pg.inner_text("body") or "").lower()
        rejected = (error_text and error_text.lower() in body) or any(w in body for w in (
            "não permitido", "nao permitido", "inválido", "invalido", "formato", "tipo de arquivo", "não suportado", "extensão"))
        if not rejected:
            name = Path(path).name
            if name.lower() in body:
                self.rec._sec("upload_unrestricted", "high", "Upload aceita tipo de arquivo proibido",
                              f'"{name}" foi aceito em "{label}" sem aviso.', self.rec._url())
                raise StepFailed(f'O app aceitou "{name}" em "{label}" (sem validação de tipo: OWASP A04/ASVS 12.2)')

    def press(self, key: str) -> None:
        self._ensure_page().keyboard.press(key)

    # ---------- simulação de usuário real ----------
    def _pause(self, a: float = 0.06, b: float = 0.22) -> None:
        time.sleep(random.uniform(a, b))

    def _human_click(self, el, label: str) -> None:
        """Move o mouse até um ponto do elemento e clica nas coordenadas, como uma pessoa. Antes confere se é o
        próprio elemento que recebe o clique: banner, modal ou overlay por cima é falha real que el.click() mascara."""
        el.scroll_into_view_if_needed(timeout=self.timeout_ms)
        el.wait_for(state="visible", timeout=self.timeout_ms)
        b = el.bounding_box()
        if not b:
            raise StepFailed(f'"{label}" não tem área visível para o usuário clicar')
        x = b["x"] + b["width"] * random.uniform(0.35, 0.65)
        y = b["y"] + b["height"] * random.uniform(0.35, 0.65)
        hit = el.evaluate(HIT_JS, {"x": x, "y": y})
        if not hit["ok"] and hit.get("fixed"):
            # barra fixa (rodapé/cabeçalho) por cima: uma pessoa rola a tela até o campo ficar livre. Centraliza e confere de novo;
            # só é falha se o campo continua coberto mesmo no meio da tela
            el.evaluate("e => e.scrollIntoView({block: 'center', inline: 'nearest'})")
            self.page.wait_for_timeout(150)
            b = el.bounding_box() or b
            x = b["x"] + b["width"] * random.uniform(0.35, 0.65)
            y = b["y"] + b["height"] * random.uniform(0.35, 0.65)
            hit = el.evaluate(HIT_JS, {"x": x, "y": y})
        if not hit["ok"]:
            raise StepFailed(f'No modo usuário real o clique em "{label}" cai em outro elemento ({hit["over"]}) que está por cima. '
                             "Uma pessoa não consegue clicar aqui; o preenchimento direto (fast) não percebe isso.")
        if self.input_mode == "os":
            self._os_input().click(x, y)
            return
        self.page.mouse.move(x, y, steps=random.randint(8, 18))
        self._pause()
        self.page.mouse.click(x, y, delay=random.randint(40, 110))

    def _os_input(self):
        """Mouse/teclado reais do Windows, calibrados para a página atual (TP_OS_INPUT_DRYRUN=1: só planeja, não posta)."""
        from . import osinput
        if self._osi is None or self._osi.page is not self.page:
            live = os.environ.get("TP_OS_INPUT_DRYRUN", "0") != "1"
            try:
                self._osi = osinput.make(self.page, live=live)
                if live:
                    self._osi.bring_to_front()
                cal = self._osi.calibrate()
            except osinput.OSInputUnavailable as e:
                raise StepFailed(str(e)) from e
            self.emit(type="log", level=20, message=f"Modo usuário real (Windows){'' if live else ' — simulação, nada postado'}: "
                                                    f"calibração {cal}")
        return self._osi

    def _kb_press(self, combo: str) -> None:
        if self.input_mode == "os":
            self._os_input().press(combo.replace("Control", "ctrl").replace("Meta", "ctrl"))
        else:
            self.page.keyboard.press(combo)

    def _kb_type(self, text: str) -> None:
        if self.input_mode == "os":
            self._os_input().type_text(text)
        else:
            self.page.keyboard.type(text)

    def _human_type(self, el, label: str, value: str) -> None:
        """Clica no campo, apaga o conteúdo com o teclado, digita tecla a tecla e sai com Tab (dispara blur/validação).
        Depois confere o que ficou no campo: máscara que come caractere, campo que só aceita colar etc."""
        self._human_click(el, label)
        mod = "Meta" if sys.platform == "darwin" else "Control"
        self._kb_press(f"{mod}+A")
        self._kb_press("Backspace")
        if self.input_mode == "os":
            self._os_input().type_text(value)       # já digita no ritmo de uma pessoa
        else:
            for ch in value:
                self.page.keyboard.type(ch)
                time.sleep(random.uniform(0.03, 0.11))
        self._pause(0.1, 0.3)
        try:
            got = el.input_value(timeout=1500)
        except Exception:  # noqa: BLE001 - contenteditable, componentes próprios
            got = None
        self._kb_press("Tab")
        if got is None:
            return
        secret = value in (self.credentials.get("senha"),)
        if not got and value:
            raise StepFailed(f'Digitado em "{label}" pelo teclado, mas o campo ficou vazio (o app não aceitou a digitação)')
        if _norm_input(got) != _norm_input(value):
            if len(_norm_input(got)) < len(_norm_input(value)):
                shown = "•••" if secret else f'"{got[:80]}"'
                raise StepFailed(f'Digitado "{"•••" if secret else value[:80]}" em "{label}", mas o campo ficou {shown}: '
                                 "a digitação perdeu caracteres (máscara, limite ou evento de teclado)")
            self.rec.note(f'"{label}": o app reformatou o valor digitado para "{"•••" if secret else got[:80]}"')

    def click(self, label: str) -> None:
        label = self._val(label)
        if self.desktop:
            return self.desktop.click(label)
        el = self._find(label, "click")
        if el:
            self.rec.mark_element(el)
            try:
                if self.input_mode in ("human", "os"):
                    self._human_click(el, label)
                else:
                    el.click()
            except StepFailed:
                raise
            except Exception as e:  # noqa: BLE001
                raise StepFailed(self._why_not_clickable(el, label) or f'Não foi possível clicar em "{label}": {str(e).splitlines()[0][:200]}') from e
            self.check_challenge()
            return
        pt = self._ocr_point(label)
        if pt:
            self.rec.mark_point(*pt)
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

    def _why_not_clickable(self, el, label: str) -> str | None:
        """Motivo legível quando o app não deixa clicar: desabilitado, sem receber clique (pointer-events), escondido."""
        try:
            st = el.evaluate("""e => ({disabled: !!e.disabled || e.getAttribute('aria-disabled') === 'true',
                pe: getComputedStyle(e).pointerEvents, visible: !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length)})""")
        except Exception:  # noqa: BLE001
            return None
        if st.get("disabled"):
            if self._pageerrors:
                return (f'"{label}" está desabilitado: o app não liberou a ação. Causa provável: exceção JavaScript na página '
                        f'antes deste passo ({self._pageerrors[-1][:200]}) — o código que libera o botão pode não ter rodado')
            return f'"{label}" está desabilitado: o app não liberou a ação (algum campo obrigatório não foi aceito ou a tela não terminou de carregar)'
        if st.get("pe") == "none":
            return f'"{label}" não aceita clique (pointer-events: none): o app não liberou a ação'
        if not st.get("visible"):
            return f'"{label}" existe mas não está visível na tela'
        return None

    def fill(self, label: str, value: str) -> None:
        value = self._val(value)
        self.rec.filled[label] = self.rec.scrub(str(value))
        if self.desktop:
            return self.desktop.fill(label, value)
        el = self._find(label, "fill")
        if el:
            self.rec.mark_element(el)
            kind = (el.get_attribute("type") or "").lower()
            if kind in ("range", "color", "date", "time", "datetime-local", "month", "week", "file"):
                # controles sem digitação livre: define o valor e dispara os eventos
                if kind in ("date", "time", "datetime-local", "month", "week"):
                    el.fill(value)
                else:
                    el.evaluate("(e, v) => { e.value = v; e.dispatchEvent(new Event('input', {bubbles: true}));"
                                " e.dispatchEvent(new Event('change', {bubbles: true})); }", value)
            elif self.input_mode in ("human", "os"):
                self._human_type(el, label, value)
            else:
                el.fill(value)
            try:
                got = el.input_value(timeout=2000)
            except Exception:  # noqa: BLE001
                got = None
            self.rec.readback(label, value, got, secret=value in (self.credentials.get("senha"),) and bool(value))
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
        value = self._val(value)
        self.rec.filled[label] = self.rec.scrub(str(value))
        el = self._find(label, "fill")
        if not el:
            raise StepFailed(f'Lista "{label}" não encontrada')
        self.rec.mark_element(el)
        if self.input_mode in ("human", "os"):
            self._human_click(el, label)       # a pessoa abre a lista antes de escolher
            self._kb_press("Escape")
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
        label = self._val(label)
        pg = self._ensure_page()
        ex = self._explicit(label)
        for strategy, loc in ((ex,) if ex else (("aria", pg.get_by_label(label, exact=True)), ("aria", pg.get_by_role("checkbox", name=label)),
                              ("aria", pg.get_by_role("radio", name=label)), ("testid", pg.get_by_test_id(_slug(label))))):
            try:
                if loc.count() > 0:
                    self.rec.mark_element(loc.first)
                    if self.input_mode in ("human", "os") and loc.first.is_checked() != on:
                        self._human_click(loc.first, label)
                        if loc.first.is_checked() != on:
                            raise StepFailed(f'Clique do usuário em "{label}" não mudou a marcação')
                    else:
                        loc.first.set_checked(on)
                    self._locator_used = strategy
                    return
            except Exception:  # noqa: BLE001
                continue
        raise StepFailed(f'Opção "{label}" não encontrada para {"marcar" if on else "desmarcar"}')

    def expect_url(self, part: str) -> None:
        part = self._val(part)
        pg = self._ensure_page()
        try:
            pg.wait_for_url(lambda u: part in u, timeout=self.timeout_ms)
            self._locator_used = "url"
        except Exception as e:  # noqa: BLE001
            raise StepFailed(f'URL esperada contendo "{part}", atual: {pg.url}') from e

    def expect_text(self, text: str) -> None:
        text = self._val(text)
        if self.desktop:
            return self.desktop.expect_text(text)
        pg = self._ensure_page()
        # o mesmo texto pode existir em telas escondidas (SPA): vale qualquer ocorrência VISÍVEL, não só a primeira do DOM
        el = self._first_visible(pg.get_by_text(text), self.timeout_ms)
        if el is None:
            raise StepFailed(f'Texto esperado não apareceu: "{text}"')
        self.rec.mark_element(el)
        self._locator_used = "text"

    def _first_visible(self, loc, timeout_ms: int):
        """Primeiro elemento visível entre os que casam (até 50), esperando até timeout_ms."""
        deadline = time.time() + timeout_ms / 1000
        while True:
            try:
                n = min(loc.count(), 50)
                for i in range(n):
                    if loc.nth(i).is_visible():
                        return loc.nth(i)
            except Exception:  # noqa: BLE001
                pass
            if time.time() > deadline:
                return None
            self.page.wait_for_timeout(150)

    def expect_absent(self, text: str) -> None:
        text = self._val(text)
        pg = self._ensure_page()
        pg.wait_for_timeout(300)
        if self._first_visible(pg.get_by_text(text), 0) is not None:   # escondido em outra tela não conta como "aparece"
            raise StepFailed(f'Texto não deveria aparecer: "{text}"')

    def expect_field(self, label: str, value: str) -> None:
        el = self._find(label, "fill")
        if not el:
            raise StepFailed(f'Campo "{label}" não encontrado')
        value = self._val(value)
        self.rec.mark_element(el)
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
        """Espera fixa, limitada (TP_MAX_WAIT_S, padrão 120 s): uma espera enorme por engano (ex.: milissegundos lidos como
        segundos) travaria a máquina de execução por horas."""
        s = float(seconds)
        cap = float(os.environ.get("TP_MAX_WAIT_S", "120"))
        if s > cap:
            self.emit(type="log", level=30, message=f"Espera de {s:g} s limitada a {cap:g} s")
            s = cap
        time.sleep(max(0.0, s))

    CAPTURE_RX = [
        r"(protocolo|n[uú]mero do sinistro|sinistro|registro|ticket|chamado|pedido|solicita[cç][aã]o|processo|aviso)\s*(?:n[ºo°.]*)?\s*[:#nº°-]?\s*([A-Z]{0,6}[-/]?\d[\d./-]{3,}[A-Z0-9]*)",
        r"\b([A-Z]{2,6}-\d{4,}(?:-\d+)?)\b",
    ]

    def capture_id(self, label: str | None = None, name: str = "protocolo", required: bool = False) -> str | None:
        """Lê na tela o identificador criado (protocolo, nº do sinistro...): guarda para o roteiro da validação humana e
        como {{protocolo}} para os passos seguintes (ex.: buscar o protocolo no BPM). label pode ser o texto ao lado
        do número ou um seletor (#protocolo-numero). Sem 'required', não falha se não achar."""
        try:
            text = self.page.inner_text("body", timeout=5000)
        except Exception:  # noqa: BLE001
            text = ""
        found = None
        if label and (label.startswith(("#", "css=", "[", ".", "//", "xpath=")) or label in self.objects):
            try:
                el = self._any(label)
                if el is None:
                    self._ensure_page().wait_for_timeout(min(self.timeout_ms, 3000))
                    el = self._any(label)
                val = ""
                if el is not None:
                    tag = (el.evaluate("e => e.tagName") or "").lower()
                    val = (el.input_value() if tag in ("input", "textarea") else el.inner_text(timeout=self.timeout_ms)).strip()
                if val:
                    found = (name.capitalize(), val.split()[0] if len(val.split()) == 1 else val)
            except Exception:  # noqa: BLE001
                found = None
        elif label:
            m = re.search(re.escape(label) + r"\s*[:#nº°-]?\s*([A-Z0-9][\w./-]{3,})", text, re.I)
            if m:
                found = (label, m.group(1))
        if not found:
            for rx in self.CAPTURE_RX:
                m = re.search(rx, text, re.I)
                if m:
                    found = (m.group(1).strip().capitalize(), m.group(2)) if m.lastindex and m.lastindex >= 2 else ("Identificador", m.group(1))
                    break
        try:
            self.rec.captured_url = self.page.url
        except Exception:  # noqa: BLE001
            pass
        if found:
            val = found[1].rstrip(".-/")
            self.rec.captured[found[0]] = val
            self.vars[_slug(name or "protocolo").replace("-", "_")] = val
            self.vars.setdefault("identificador", val)
            self.rec.note(f"Identificador capturado: {found[0]} {val}")
            self._locator_used = "texto"
            return val
        self.rec.note("Nenhum identificador encontrado na tela final")
        if required:
            raise StepFailed(f"Nenhum {name} encontrado na tela" + (f' em "{label}"' if label else ""))
        return None

    def finish(self) -> None:
        """Fim do caso: defeitos registrados sem interromper (erro de JavaScript tolerado) reprovam o caso aqui."""
        if self.soft_failures:
            raise StepFailed("O fluxo chegou ao fim, mas houve defeito registrado: " + " · ".join(self.soft_failures[:5]))

    def note_expected(self, text: str) -> None:
        self._expected = text

    # ---------- passos para o agente ----------
    def agent_step(self, text: str) -> None:
        raise AgentRequired(text)

    def agent_task(self, title: str, expected: str | None = None, instructions: str | None = None) -> None:
        raise AgentRequired(title)
