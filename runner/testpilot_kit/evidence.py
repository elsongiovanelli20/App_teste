"""Coleta de evidências do caso (navegador): trace do Playwright, console, rede, acessibilidade (axe-core),
desempenho da página, caixa do elemento alvo, máscara de dados sensíveis e redação de segredos.

Tudo é configurado pelo servidor (Configurações → Geral → Evidências) e chega como variáveis TP_* do trabalho.
Nada aqui pode derrubar o teste: cada coleta falha em silêncio e só deixa de produzir aquela evidência.
"""
from __future__ import annotations

import json
import os
import re
import time
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

VENDOR = Path(__file__).with_name("vendor")
SENSITIVE_HEADERS = {"authorization", "cookie", "set-cookie", "x-api-key", "proxy-authorization", "x-auth-token", "x-csrf-token"}
SENSITIVE_QS = re.compile(r"(token|senha|password|passwd|pass|secret|key|code|auth|session|sig|cpf|cnpj)", re.I)
MASK_DEFAULT = ["input[type=password]", "[data-sensitive]", "[data-tp-mask]", "[autocomplete='cc-number']", "[autocomplete='one-time-code']"]
A11Y_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
PERF_JS = """() => new Promise(res => {
  const nav = performance.getEntriesByType('navigation')[0];
  let lcp = null, cls = 0;
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) lcp = e.startTime; }).observe({type: 'largest-contentful-paint', buffered: true}); } catch (e) {}
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) cls += e.value; }).observe({type: 'layout-shift', buffered: true}); } catch (e) {}
  setTimeout(() => res({
    ttfb_ms: nav ? Math.round(nav.responseStart) : null,
    dom_ready_ms: nav ? Math.round(nav.domContentLoadedEventEnd) : null,
    load_ms: nav && nav.loadEventEnd ? Math.round(nav.loadEventEnd) : null,
    lcp_ms: lcp === null ? null : Math.round(lcp),
    cls: Math.round(cls * 1000) / 1000,
    transfer_kb: nav ? Math.round((nav.transferSize || 0) / 1024) : null,
    requests: performance.getEntriesByType('resource').length + 1,
    dom_nodes: document.getElementsByTagName('*').length,
  }), 200);
})"""
AXE_RUN_JS = """async (tags) => {
  const r = await axe.run({exclude: [['#__tp_overlay']]}, {runOnly: {type: 'tag', values: tags}, resultTypes: ['violations']});
  return r.violations.map(v => ({id: v.id, impact: v.impact, help: v.help, help_url: v.helpUrl, tags: v.tags.filter(t => t.startsWith('wcag')),
    nodes: v.nodes.length, targets: v.nodes.slice(0, 5).map(n => ({target: n.target.join(' '), html: (n.html || '').slice(0, 200),
      summary: (n.failureSummary || '').slice(0, 300)}))}));
}"""


SLOW_API_MS = 1500

# Inventário da tela (sem valores digitados): campos, obrigatoriedade, limites, opções, botões e títulos.
# É a camada "frontend" da linha de base: base para "o campo obrigatório do PDD sumiu" e para o diff entre versões.
FORMS_JS = r"""() => {
  const clean = t => (t || '').replace(/\s+/g, ' ').replace(/[*:]\s*$/, '').trim().slice(0, 80);
  const lab = e => { let t = '';
    if (e.labels && e.labels.length) t = e.labels[0].innerText;
    if (!t && e.getAttribute('aria-labelledby')) { const r = document.getElementById(e.getAttribute('aria-labelledby')); t = r ? r.innerText : ''; }
    return clean(t || e.getAttribute('aria-label') || e.placeholder || e.name || e.id); };
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length) && getComputedStyle(e).visibility !== 'hidden';
  const fields = [];
  for (const e of document.querySelectorAll('input,select,textarea,[contenteditable=true],[role=combobox],[role=textbox]')) {
    if (e.type === 'hidden' || (e.closest && e.closest('#__tp_overlay'))) continue;
    const l = lab(e); if (!l) continue;
    const star = !!(e.labels && e.labels[0] && /\*/.test(e.labels[0].innerText));
    fields.push({ label: l, tag: e.tagName.toLowerCase(), type: (e.type || e.getAttribute('role') || '').toLowerCase(), name: e.name || null,
      required: !!(e.required || e.getAttribute('aria-required') === 'true' || star), maxlength: e.maxLength > 0 ? e.maxLength : null,
      minlength: e.minLength > 0 ? e.minLength : null, pattern: e.pattern || null, inputmode: e.inputMode || null,
      disabled: !!e.disabled, readonly: !!e.readOnly, visible: vis(e),
      options: e.tagName === 'SELECT' ? [...e.options].slice(0, 40).map(o => o.textContent.trim().slice(0, 60)) : undefined });
  }
  const buttons = [...new Set([...document.querySelectorAll('button,[role=button],input[type=submit],a.btn')]
    .filter(vis).map(b => clean(b.innerText || b.value || b.getAttribute('aria-label'))).filter(Boolean))].slice(0, 60);
  const headings = [...document.querySelectorAll('h1,h2,h3,[role=heading]')].filter(vis).map(h => clean(h.innerText)).filter(Boolean).slice(0, 12);
  return { fields: fields.slice(0, 200), buttons, headings, title: document.title.slice(0, 120) };
}"""
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

# Nomes de chaves no localStorage/sessionStorage que guardam token ou dado sensível (só nomes saem da página).
STORAGE_JS = r"""() => {
  const out = []; const jwt = /^eyJ[\w-]{8,}\.[\w-]{8,}\./;
  const sens = /(senha|password|passwd|pwd|secret|cpf|cartao|card.?number|cvv)/i;
  for (const [store, s] of [["localStorage", window.localStorage], ["sessionStorage", window.sessionStorage]]) {
    try { for (let i = 0; i < s.length; i++) { const k = s.key(i); const v = String(s.getItem(k) || "");
      if (jwt.test(v) || /token|bearer|jwt/i.test(k) && v.length > 20) out.push({ store, key: k.slice(0, 80), kind: "jwt" });
      else if (sens.test(k)) out.push({ store, key: k.slice(0, 80), kind: "sensitive" }); } } catch (e) {}
  }
  return out.slice(0, 30);
}"""

_ID_SEG = re.compile(r"^(\d+|[0-9a-f]{8}-[0-9a-f-]{27,}|[0-9a-f]{16,}|[A-Z]{2,5}-\d{3,}(-\d+)*)$", re.I)


def api_route(url: str) -> str:
    """/api/sinistros/123/anexos?x=1 → /api/sinistros/{id}/anexos (identificadores viram {id})."""
    path = urlsplit(url).path or "/"
    return "/".join("{id}" if _ID_SEG.match(seg) else seg for seg in path.split("/"))[:300]


def json_shape(v: Any, depth: int = 0) -> Any:
    """Formato da resposta (tipos e chaves, sem valores): base para detectar mudança de contrato da API."""
    if depth > 3:
        return "…"
    if isinstance(v, dict):
        return {k[:60]: json_shape(x, depth + 1) for k, x in list(v.items())[:40]}
    if isinstance(v, list):
        return [json_shape(v[0], depth + 1)] if v else []
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"
    if v is None:
        return "null"
    return "string"


def _flag(name: str, default: bool = True) -> bool:
    v = os.environ.get(name)
    return default if v is None or v == "" else v not in ("0", "false", "False", "off")


def redact_url(url: str) -> str:
    try:
        u = urlsplit(url)
        if not u.query:
            return url
        q = [(k, "***" if SENSITIVE_QS.search(k) else v) for k, v in parse_qsl(u.query, keep_blank_values=True)]
        return urlunsplit((u.scheme, u.netloc, u.path, urlencode(q), u.fragment))
    except Exception:  # noqa: BLE001
        return url


def doc_key(url: str) -> str:
    """Página para efeito de acessibilidade/desempenho: endereço sem consulta; a rota de SPA (#/...) conta como tela."""
    u = urlsplit(url)
    frag = u.fragment if u.fragment.startswith("/") or u.fragment.startswith("!") else ""
    return urlunsplit((u.scheme, u.netloc, u.path, "", frag))


class Recorder:
    def __init__(self, evidence_dir: Path, emit, secrets: list[str]) -> None:
        self.dir = evidence_dir
        self.emit = emit
        self.secrets = [s for s in secrets if s and len(s) >= 3]
        self.trace = _flag("TP_TRACE")
        self.console_on = _flag("TP_CONSOLE")
        self.network_on = _flag("TP_NETWORK")
        self.a11y_on = _flag("TP_A11Y")
        self.perf_on = _flag("TP_PERF")
        self.mask_on = _flag("TP_MASK")
        try:
            extra = json.loads(os.environ.get("TP_MASK_SELECTORS") or "[]")
        except ValueError:
            extra = []
        self.mask_selectors = MASK_DEFAULT + [s for s in extra if isinstance(s, str) and s.strip()]
        self.ctx = self.page = None
        self.notes: list[str] = []
        self.console: list[dict] = []
        self.network: list[dict] = []
        self.a11y: dict[str, list[dict]] = {}      # página → violações
        self.perf: dict[str, dict] = {}            # página → métricas
        self.box: dict | None = None
        self.api: dict[str, dict] = {}              # "GET /api/x/{id}" → status, tempos, formato da resposta
        self.sec: dict[str, dict] = {}              # achados de segurança (chave → achado)
        self._docs_seen: set[str] = set()
        self.screens: dict[str, dict] = {}          # tela → campos/botões/títulos vistos
        self._marks = (0, 0)
        self._url_before = ""
        self._axe: str | None = None
        self._grouped = False

    # ---------- ligação com o navegador ----------
    def attach(self, ctx, page) -> None:
        self.ctx, self.page = ctx, page
        if self.trace:
            try:
                ctx.tracing.start(screenshots=True, snapshots=True, sources=False, title=os.environ.get("TP_CASE_CODE") or None)
            except Exception:  # noqa: BLE001
                self.trace = False
        if self.console_on:
            page.on("console", self._on_console)
            page.on("pageerror", lambda e: self._push(self.console, {"type": "pageerror", "text": self.scrub(str(e))[:800]}))
        if self.network_on:
            page.on("requestfailed", self._on_failed)
            page.on("response", self._on_response)

    def _push(self, buf: list, item: dict) -> None:
        if len(buf) < 2000:
            item["t"] = round(time.time(), 3)
            buf.append(item)

    def _on_console(self, msg) -> None:
        try:
            if msg.type in ("error", "warning", "assert"):
                loc = msg.location or {}
                self._push(self.console, {"type": msg.type, "text": self.scrub(msg.text)[:800],
                                          "source": redact_url(loc.get("url") or "")[:300], "line": loc.get("lineNumber")})
        except Exception:  # noqa: BLE001
            pass

    def _on_failed(self, req) -> None:
        try:
            if req.resource_type in ("xhr", "fetch"):
                self._api_note(req.method, req.url, None, None, None, req.failure)
            self._push(self.network, {"method": req.method, "url": redact_url(req.url)[:500], "status": None,
                                      "error": (req.failure or "falhou")[:200], "resource": req.resource_type})
        except Exception:  # noqa: BLE001
            pass

    def _on_response(self, resp) -> None:
        try:
            req = resp.request
            rtype = req.resource_type
            if rtype in ("xhr", "fetch"):
                timing = req.timing or {}
                ms = (timing.get("responseEnd") or 0) - max(timing.get("requestStart") or 0, 0)
                self._api_note(req.method, resp.url, resp.status, round(ms) if ms > 0 else None, resp)
            elif rtype == "document" and resp.frame == resp.frame.page.main_frame:
                self._sec_document(resp)
            self._sec_request(req)
        except Exception:  # noqa: BLE001
            pass
        try:
            if resp.status >= 400:
                req = resp.request
                timing = req.timing or {}
                self._push(self.network, {"method": req.method, "url": redact_url(resp.url)[:500], "status": resp.status,
                                          "resource": req.resource_type, "ms": round(timing.get("responseEnd", 0) or 0) or None})
        except Exception:  # noqa: BLE001
            pass

    # ---------- backend / API observada ----------
    def _api_note(self, method: str, url: str, status, ms, resp=None, error=None) -> None:
        key = f"{method} {api_route(url)}"
        e = self.api.get(key)
        if e is None:
            if len(self.api) >= 400:
                return
            e = self.api[key] = {"method": method, "route": api_route(url), "host": urlsplit(url).netloc, "calls": 0,
                                 "status": {}, "ms_max": None, "ms_sum": 0, "ms_n": 0, "shape": None, "content_type": None}
        e["calls"] += 1
        st = str(status) if status is not None else "falha"
        e["status"][st] = e["status"].get(st, 0) + 1
        if error:
            e["error"] = str(error)[:200]
        if ms is not None:
            e["ms_sum"] += ms
            e["ms_n"] += 1
            e["ms_max"] = max(e["ms_max"] or 0, ms)
        if resp is not None and e["shape"] is None and status is not None and status < 400:
            try:
                ct = (resp.headers or {}).get("content-type", "")
                e["content_type"] = ct.split(";")[0][:80]
                if "json" in ct:
                    body = resp.body()
                    if len(body) <= 300_000:
                        e["shape"] = json_shape(json.loads(body))
            except Exception:  # noqa: BLE001
                e["shape"] = "?"

    # ---------- segurança (passiva: só observa o que o app já faz) ----------
    def _sec(self, code: str, sev: str, title: str, detail: str, where: str = "") -> None:
        k = f"{code}|{where}"
        if k in self.sec or len(self.sec) >= 200:
            return
        self.sec[k] = {"code": code, "severity": sev, "title": title, "detail": detail[:400], "where": where[:300]}

    def _sec_document(self, resp) -> None:
        url = resp.url
        key = doc_key(url)
        if key in self._docs_seen:
            return
        self._docs_seen.add(key)
        h = {k.lower(): v for k, v in (resp.headers or {}).items()}
        where = redact_url(url)
        https = url.startswith("https://")
        csp = h.get("content-security-policy", "")
        if not csp:
            self._sec("csp_missing", "medium", "Sem Content-Security-Policy",
                      "A página não declara CSP: um XSS consegue carregar script de qualquer origem.", where)
        elif "'unsafe-inline'" in csp and "script-src" in csp:
            self._sec("csp_unsafe_inline", "low", "CSP permite script inline", "script-src com 'unsafe-inline' enfraquece a proteção contra XSS.", where)
        if https and "strict-transport-security" not in h:
            self._sec("hsts_missing", "medium", "Sem HSTS", "Strict-Transport-Security ausente: o navegador aceita voltar para HTTP.", where)
        if h.get("x-content-type-options", "").lower() != "nosniff":
            self._sec("nosniff_missing", "low", "Sem X-Content-Type-Options: nosniff", "O navegador pode reinterpretar o tipo do conteúdo.", where)
        if "x-frame-options" not in h and "frame-ancestors" not in csp:
            self._sec("clickjacking", "medium", "Página pode ser embutida em iframe", "Sem X-Frame-Options nem CSP frame-ancestors (clickjacking).", where)
        if "referrer-policy" not in h:
            self._sec("referrer_policy", "info", "Sem Referrer-Policy", "Endereços completos podem vazar para outros sites no Referer.", where)
        for hk in ("server", "x-powered-by", "x-aspnet-version", "x-aspnetmvc-version"):
            v = h.get(hk, "")
            if v and any(ch.isdigit() for ch in v):
                self._sec("version_disclosure", "low", "Versão do servidor exposta", f"{hk}: {v[:80]}", where)
        if not https and not urlsplit(url).hostname in ("127.0.0.1", "localhost"):
            self._sec("no_https", "high", "Página servida sem HTTPS", "Dados e sessão trafegam sem criptografia.", where)

    SENSITIVE_Q = ("password", "senha", "pass", "pwd", "token", "secret", "apikey", "api_key", "cpf", "cartao", "card")

    def _sec_request(self, req) -> None:
        url = req.url
        u = urlsplit(url)
        if u.query:
            names = [q.split("=", 1)[0].lower() for q in u.query.split("&")]
            hit = [n for n in names if any(sn in n for sn in self.SENSITIVE_Q)]
            if hit:
                self._sec("sensitive_in_url", "high", "Dado sensível na URL",
                          f"Parâmetro(s) {', '.join(sorted(set(hit))[:5])} na query string ficam em logs, histórico e Referer.", redact_url(url))
        try:
            page_url = self._url()
            if page_url.startswith("https://") and url.startswith("http://"):
                self._sec("mixed_content", "medium", "Conteúdo misto (HTTP em página HTTPS)", req.resource_type, redact_url(url))
        except Exception:  # noqa: BLE001
            pass
        if req.method in ("POST", "PUT") and url.startswith("http://") and urlsplit(url).hostname not in ("127.0.0.1", "localhost"):
            self._sec("form_over_http", "high", "Envio de dados sem HTTPS", f"{req.method} para endereço HTTP.", redact_url(url))

    def _sec_finish(self) -> None:
        """Cookies e armazenamento do navegador ao fim do caso: só nomes e atributos, nunca valores."""
        try:
            for c in self.ctx.cookies():
                name = c.get("name", "")
                sessionish = any(w in name.lower() for w in ("sess", "auth", "token", "jwt", "sid", "asp.net", "identity"))
                where = f"cookie {name} ({c.get('domain', '')})"
                if sessionish and not c.get("httpOnly"):
                    self._sec("cookie_httponly", "high", "Cookie de sessão sem HttpOnly", "Um script na página consegue ler o cookie.", where)
                if sessionish and not c.get("secure") and (c.get("domain", "").strip(".") not in ("127.0.0.1", "localhost")):
                    self._sec("cookie_secure", "medium", "Cookie de sessão sem Secure", "O cookie pode trafegar por HTTP.", where)
                if c.get("sameSite") in (None, "None") and sessionish:
                    self._sec("cookie_samesite", "low", "Cookie de sessão com SameSite=None", "Maior exposição a CSRF.", where)
        except Exception:  # noqa: BLE001
            pass
        try:
            found = self.page.evaluate(STORAGE_JS) if self.page is not None else []
            for f in found or []:
                self._sec("token_in_storage", "medium" if f["kind"] == "jwt" else "high",
                          "Token no armazenamento do navegador" if f["kind"] == "jwt" else "Dado sensível no armazenamento do navegador",
                          f"{f['store']}['{f['key']}'] ({f['kind']}): acessível a qualquer script da página (XSS).", f"{f['store']}.{f['key']}")
        except Exception:  # noqa: BLE001
            pass
        for c in self.console:
            if "[redigido]" in c.get("text", ""):
                self._sec("secret_in_console", "high", "Segredo escrito no console do navegador",
                          "O app registrou no console um valor que é credencial de teste.", c.get("source") or "")
                break

    def api_summary(self) -> list[dict]:
        out = []
        for e in self.api.values():
            avg = round(e["ms_sum"] / e["ms_n"]) if e["ms_n"] else None
            out.append({k: e[k] for k in ("method", "route", "host", "calls", "status", "ms_max", "shape", "content_type")}
                       | {"ms_avg": avg, **({"error": e["error"]} if e.get("error") else {})})
        return sorted(out, key=lambda x: x["route"])

    # ---------- passo ----------
    def note(self, text: str) -> None:
        """Observação do passo (ex.: o app reformatou o valor digitado) que não é falha."""
        if len(self.notes) < 20:
            self.notes.append(self.scrub(text)[:300])

    def step_begin(self, n: int, name: str) -> None:
        self.notes: list[str] = []
        self.box = None
        self._marks = (len(self.console), len(self.network))
        self._url_before = self._url()
        if self.trace and self.ctx is not None:
            try:
                self.ctx.tracing.group(f"{n}. {name}"[:200])
                self._grouped = True
            except Exception:  # noqa: BLE001
                self._grouped = False

    def step_end(self, failed: bool) -> dict:
        if self._grouped:
            try:
                self.ctx.tracing.group_end()
            except Exception:  # noqa: BLE001
                pass
            self._grouped = False
        d: dict[str, Any] = {}
        if self.page is None:
            return d
        url = self._url()
        d["url"] = redact_url(url)[:500]
        try:
            d["title"] = self.page.title()[:200]
        except Exception:  # noqa: BLE001
            pass
        try:
            vp = self.page.viewport_size or {}
            d["viewport"] = {"w": vp.get("width"), "h": vp.get("height")}
        except Exception:  # noqa: BLE001
            pass
        if getattr(self, "notes", None):
            d["notes"] = list(self.notes)
        c0, n0 = self._marks
        if self.console[c0:]:
            d["console"] = self.console[c0:c0 + 20]
        if self.network[n0:]:
            d["network"] = self.network[n0:n0 + 20]
        # a caixa do alvo só vale se a tela não mudou depois da ação
        if self.box and doc_key(url) == doc_key(self._url_before):
            d["box"] = self.box
        key = doc_key(url) if url.startswith("http") else None
        if key:
            self._inventory(key)
        if key and self.perf_on and key not in self.perf:
            m = self._perf()
            if m:
                self.perf[key] = m
                d["perf"] = m
        if key and self.a11y_on and (key not in self.a11y or failed):
            v = self._a11y_scan()
            if v is not None:
                self.a11y[key] = v
                d["a11y"] = _a11y_summary(v)
        return d

    def _inventory(self, key: str) -> None:
        try:
            inv = self.page.evaluate(FORMS_JS)
        except Exception:  # noqa: BLE001
            return
        name = (inv.get("headings") or [inv.get("title") or ""])[0]
        sk = f"{key} · {name}"[:300]
        cur = self.screens.get(sk)
        if cur is None:
            if len(self.screens) >= 120:
                return
            self.screens[sk] = {"url": key, "heading": name, "title": inv.get("title"), "fields": {}, "buttons": [], "headings": []}
            cur = self.screens[sk]
        for f in inv.get("fields") or []:
            old = cur["fields"].get(f["label"])
            if old is None or (f["visible"] and not old.get("visible")):
                cur["fields"][f["label"]] = {k: v for k, v in f.items() if v not in (None, False) or k in ("required", "visible")}
        cur["buttons"] = sorted(set(cur["buttons"]) | set(inv.get("buttons") or []))[:80]
        cur["headings"] = sorted(set(cur["headings"]) | set(inv.get("headings") or []))[:20]

    def mark_element(self, el) -> None:
        try:
            b = el.bounding_box()
            if b:
                self.box = {k: round(v) for k, v in b.items()}
        except Exception:  # noqa: BLE001
            pass

    def mark_point(self, x: float, y: float) -> None:
        self.box = {"x": round(x - 14), "y": round(y - 14), "width": 28, "height": 28}

    def _url(self) -> str:
        try:
            return self.page.url if self.page else ""
        except Exception:  # noqa: BLE001
            return ""

    def _perf(self) -> dict | None:
        try:
            return self.page.evaluate(PERF_JS)
        except Exception:  # noqa: BLE001
            return None

    def _a11y_scan(self) -> list[dict] | None:
        try:
            if self._axe is None:
                self._axe = (VENDOR / "axe.min.js").read_text(encoding="utf-8")
            if not self.page.evaluate("() => typeof window.axe !== 'undefined'"):
                self.page.evaluate(self._axe)     # evaluate não sofre CSP do app testado
            return self.page.evaluate(AXE_RUN_JS, A11Y_TAGS)
        except Exception:  # noqa: BLE001
            return None

    # ---------- capturas ----------
    def screenshot(self, path: Path, full_page: bool = False) -> bool:
        if self.page is None:
            return False
        kw: dict[str, Any] = {"path": str(path), "full_page": full_page, "animations": "disabled",
                              "style": "#__tp_overlay{display:none!important}"}
        if self.mask_on:
            try:
                kw["mask"] = [self.page.locator(s) for s in self.mask_selectors]
                kw["mask_color"] = "#111827"
            except Exception:  # noqa: BLE001
                pass
        try:
            self.page.screenshot(**kw)
            return True
        except Exception:  # noqa: BLE001
            try:   # seletor de máscara inválido (ou Playwright antigo sem 'style') não pode impedir o print
                kw.pop("mask", None)
                kw.pop("style", None)
                self.page.screenshot(**kw)
                return True
            except Exception:  # noqa: BLE001
                return False

    def dom_snapshot(self, path: Path) -> bool:
        try:
            html = re.sub(r"<div id=\"__tp_overlay\".*?</div></div>", "", self.page.content(), flags=re.S)
            path.write_text(self.scrub(html), encoding="utf-8")
            return True
        except Exception:  # noqa: BLE001
            return False

    # ---------- fim do caso ----------
    def finish(self) -> list[tuple[str, Path]]:
        out: list[tuple[str, Path]] = []
        if self.trace and self.ctx is not None:
            p = self.dir / "trace.zip"
            try:
                self.ctx.tracing.stop(path=str(p))
                self.redact_trace(p)
                out.append(("trace", p))
            except Exception:  # noqa: BLE001
                pass
        for kind, data in (("console", self.console), ("network", self.network)):
            if data:
                p = self.dir / f"{kind}.json"
                p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                out.append((kind, p))
        if self.a11y:
            p = self.dir / "acessibilidade.json"
            p.write_text(json.dumps({"tags": A11Y_TAGS, "engine": "axe-core 4.14.1", "pages": self.a11y}, ensure_ascii=False, indent=1),
                         encoding="utf-8")
            out.append(("a11y", p))
        if self.perf:
            p = self.dir / "desempenho.json"
            p.write_text(json.dumps(self.perf, ensure_ascii=False, indent=1), encoding="utf-8")
            out.append(("perf", p))
        if self.screens:
            p = self.dir / "telas.json"
            p.write_text(json.dumps(self.screens, ensure_ascii=False, indent=1), encoding="utf-8")
            out.append(("json", p))
        if self.network_on:
            if self.api:
                p = self.dir / "api.json"
                p.write_text(json.dumps(self.api_summary(), ensure_ascii=False, indent=1), encoding="utf-8")
                out.append(("api", p))
            self._sec_finish()
            if self.sec:
                p = self.dir / "seguranca.json"
                p.write_text(json.dumps(sorted(self.sec.values(), key=lambda f: SEV_ORDER.get(f["severity"], 9)),
                                        ensure_ascii=False, indent=1), encoding="utf-8")
                out.append(("security", p))
        return out

    def quality(self) -> dict:
        """Resumo do caso, para painéis e triagem."""
        allv = [v for vs in self.a11y.values() for v in vs]
        q: dict[str, Any] = {
            "console_errors": sum(1 for c in self.console if c["type"] in ("error", "pageerror")),
            "console_warnings": sum(1 for c in self.console if c["type"] == "warning"),
            "http_errors": sum(1 for n in self.network if (n.get("status") or 0) >= 500),
            "http_client_errors": sum(1 for n in self.network if 400 <= (n.get("status") or 0) < 500),
            "network_failures": sum(1 for n in self.network if n.get("status") is None),
        }
        if self.a11y:
            q["a11y"] = _a11y_summary(allv) | {"pages": len(self.a11y)}
        if self.api:
            apis = self.api_summary()
            q["api"] = {"endpoints": len(apis), "calls": sum(a["calls"] for a in apis),
                        "errors_5xx": sum(n for a in apis for st, n in a["status"].items() if st.startswith("5")),
                        "slow": sum(1 for a in apis if (a["ms_max"] or 0) >= SLOW_API_MS),
                        "ms_max": max((a["ms_max"] or 0) for a in apis) or None}
        if self.sec:
            by: dict[str, int] = {}
            for f in self.sec.values():
                by[f["severity"]] = by.get(f["severity"], 0) + 1
            q["security"] = {"findings": len(self.sec), **by}
        if self.perf:
            lcps = [m["lcp_ms"] for m in self.perf.values() if m.get("lcp_ms") is not None]
            q["perf"] = {"pages": len(self.perf), "lcp_max_ms": max(lcps) if lcps else None,
                         "cls_max": max((m.get("cls") or 0) for m in self.perf.values()),
                         "load_max_ms": max((m.get("load_ms") or 0) for m in self.perf.values()) or None}
        return q

    # ---------- redação ----------
    def scrub(self, text: str) -> str:
        for s in self.secrets:
            text = text.replace(s, "•••")
        return text

    def redact_trace(self, path: Path) -> None:
        """Tira do trace cabeçalhos de autenticação, cookies e os valores secretos usados no caso."""
        tmp = path.with_suffix(".tmp")
        with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename.endswith((".trace", ".network")) or (self.secrets and _is_text(data)):
                    try:
                        txt = data.decode("utf-8")
                        if info.filename.endswith((".trace", ".network")):
                            txt = "\n".join(_redact_line(ln) for ln in txt.split("\n"))
                        data = self.scrub(txt).encode("utf-8")
                    except UnicodeDecodeError:
                        pass
                zout.writestr(info, data)
        tmp.replace(path)


def _is_text(data: bytes) -> bool:
    return len(data) < 8_000_000 and b"\x00" not in data[:2048]


def _redact_line(ln: str) -> str:
    if not ln or ("eaders" not in ln and "ookie" not in ln):
        return ln
    try:
        obj = json.loads(ln)
    except ValueError:
        return ln
    _walk(obj)
    return json.dumps(obj, ensure_ascii=False)


def _walk(o: Any) -> None:
    if isinstance(o, dict):
        for k, v in list(o.items()):
            if k in ("headers", "requestHeaders", "responseHeaders") and isinstance(v, list):
                for h in v:
                    if isinstance(h, dict) and str(h.get("name", "")).lower() in SENSITIVE_HEADERS:
                        h["value"] = "***"
            elif k == "cookies" and isinstance(v, list):
                for c in v:
                    if isinstance(c, dict) and "value" in c:
                        c["value"] = "***"
            else:
                _walk(v)
    elif isinstance(o, list):
        for x in o:
            _walk(x)


def _a11y_summary(violations: list[dict]) -> dict:
    s = {"critical": 0, "serious": 0, "moderate": 0, "minor": 0}
    for v in violations:
        s[v.get("impact") or "minor"] = s.get(v.get("impact") or "minor", 0) + 1
    s["total"] = len(violations)
    s["rules"] = sorted({v["id"] for v in violations})[:30]
    return s
