"""Exploração do app ao vivo (mapeamento). Não envia formulários nem clica em ações: só navega por links e lê a tela.

Estados de SPA (inspirado no Crawljax, que modela o app como um grafo de estados): além dos links, a exploração aciona
GATILHOS DE NAVEGAÇÃO da própria tela — abas, links "#", elementos com aria-controls/aria-expanded, <summary>, botões que
abrem modal — e guarda cada estado novo (assinatura do que ficou visível) como uma tela. Nunca aciona submit de formulário
nem rótulos de risco (enviar, excluir, pagar...); cada gatilho parte da tela recarregada (profundidade 1, limitada).

Web (Playwright): para cada campo/botão/link coleta data-testid, id, name, rótulo, papel, CSS, XPath, posição (bbox),
ordem de Tab e um recorte de imagem do elemento (para clique por imagem quando não houver seletor).
Desktop Windows (pywinauto/UI Automation): ver tprunner.desktop.explore.
"""
from __future__ import annotations

import re
import base64
from urllib.parse import urljoin, urlparse

JS = r"""() => {
  const lab = el => { if (el.labels && el.labels.length) return el.labels[0].innerText.trim();
    return el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('title') || ''; };
  const xp = el => { if (el.id) return `//*[@id="${el.id}"]`; const parts = [];
    for (; el && el.nodeType === 1; el = el.parentNode) { let i = 1;
      for (let s = el.previousElementSibling; s; s = s.previousElementSibling) if (s.nodeName === el.nodeName) i++;
      parts.unshift(`${el.nodeName.toLowerCase()}[${i}]`); } return '/' + parts.join('/'); };
  const css = el => el.dataset.testid ? `[data-testid="${el.dataset.testid}"]` : el.id ? '#' + CSS.escape(el.id) :
    el.name ? `${el.tagName.toLowerCase()}[name="${el.name}"]` : null;
  const focusable = [...document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,[tabindex]')]
    .filter(e => !e.disabled && e.tabIndex >= 0 && e.offsetParent !== null)
    .sort((a, b) => (a.tabIndex || 1e6) - (b.tabIndex || 1e6));
  // texto de ajuda do campo (descrição/dica/exemplos que o próprio app mostra): vira fonte de valores válidos da massa
  const hint = el => { const parts = [];
    (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean).forEach(id => { const d = document.getElementById(id); if (d) parts.push(d.innerText); });
    const box = el.closest('mat-form-field,.form-group,.field,.form-field,label,div');
    if (box) box.querySelectorAll('mat-hint,small,.hint,.help,.helper,.form-text,.description,[class*="hint"],[class*="help"],[class*="desc"]')
      .forEach(h => { if (h !== el && h.innerText) parts.push(h.innerText); });
    return [...new Set(parts.map(t => t.trim()).filter(Boolean))].join(' | ').slice(0, 400) || null; };
  const out = []; let idx = 0;
  const push = (el, kind, label) => { const r = el.getBoundingClientRect(); if (!r.width || !r.height) return;
    el.setAttribute('data-tp-idx', String(idx));
    out.push({idx: idx++, kind, label, name: el.name || null, type: el.type || null, testid: el.dataset.testid || null, id: el.id || null,
      aria: !!el.getAttribute('aria-label'), css: css(el), xpath: xp(el), tab_index: focusable.indexOf(el) + 1 || null,
      bbox: {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)},
      options: el.tagName === 'SELECT' ? [...el.options].map(o => o.text).slice(0, 20) : null,
      placeholder: el.getAttribute && el.getAttribute('placeholder') || null,
      hint: (kind === 'input' || kind === 'select') ? hint(el) : null}); };
  document.querySelectorAll('input:not([type=hidden]),select,textarea').forEach(el => push(el, el.tagName === 'SELECT' ? 'select' : 'input', lab(el)));
  document.querySelectorAll('button,[role=button],input[type=submit]').forEach(el => push(el, 'button', (el.innerText || el.value || el.getAttribute('aria-label') || '').trim()));
  const links = [...document.querySelectorAll('a[href]')];
  links.forEach(a => a.innerText.trim() && push(a, 'link', a.innerText.trim()));
  return {title: document.title, elements: out, links: links.map(a => a.href)};
}"""


TRIGGERS_JS = r"""() => {
  const risky = /\b(enviar|salvar|gravar|excluir|apagar|remover|deletar|pagar|comprar|confirmar|finalizar|transferir|assinar|sair|logout|registrar|cadastrar|submit|delete|remove|pay|send|save)\b/i;
  const sel = 'a[href^="#"],[role=tab],[aria-controls],[aria-expanded],summary,[data-bs-toggle],[data-toggle],nav button,[role=tablist] button,button[aria-haspopup]';
  const seen = new Set(), out = [];
  for (const e of document.querySelectorAll(sel)) {
    if (seen.has(e)) continue; seen.add(e);
    const r = e.getBoundingClientRect(); if (!r.width || !r.height || e.disabled) continue;
    const t = (e.innerText || e.getAttribute('aria-label') || e.title || '').trim().slice(0, 60);
    if (!t || risky.test(t)) continue;
    if (e.closest('form') && (e.type === 'submit' || (e.tagName === 'BUTTON' && !e.getAttribute('type')))) continue;
    const href = e.getAttribute('href'); if (href === '#' ) continue;
    e.setAttribute('data-tp-trig', String(out.length)); out.push({n: out.length, label: t, href});
    if (out.length >= 15) break;
  }
  return out;
}"""
SIG_JS = r"""() => [...document.querySelectorAll('h1,h2,h3,h4,label,button,input,select,textarea,a,[role=tab],[role=dialog],p,td,li')]
  .filter(e => { const r = e.getBoundingClientRect(); return r.width && r.height && getComputedStyle(e).visibility !== 'hidden'; })
  .map(e => e.tagName + ':' + (e.innerText || e.placeholder || e.name || '').trim().slice(0, 40)).join('|').slice(0, 20000)"""


def _states(pg, url: str, cfg: dict, base_sig: str) -> list[dict]:
    """Estados alcançáveis por um gatilho de navegação a partir da tela (profundidade 1)."""
    if cfg.get("explore_states") is False:
        return []
    import hashlib
    try:
        trigs = pg.evaluate(TRIGGERS_JS)
    except Exception:  # noqa: BLE001
        return []
    sigs, out = {hashlib.sha1(base_sig.encode()).hexdigest()}, []
    for t in trigs:
        try:
            pg.goto(url, wait_until="domcontentloaded", timeout=15000)
            pg.evaluate(TRIGGERS_JS)                           # remarca os gatilhos na tela recarregada
            loc = pg.locator(f'[data-tp-trig="{t["n"]}"]').first
            loc.click(timeout=3000)
            pg.wait_for_timeout(400)
            if urlparse(pg.url).netloc != urlparse(url).netloc:
                continue
            h = hashlib.sha1(pg.evaluate(SIG_JS).encode()).hexdigest()
            if h in sigs:
                continue
            sigs.add(h)
            data = pg.evaluate(JS)
            frag = urlparse(pg.url).fragment
            out.append({"route": (urlparse(pg.url).path or "/") + (f"#{frag}" if frag else ""), "title": data["title"],
                        "elements": data["elements"], "state": t["label"], "via": f'acionar "{t["label"]}"', "links": data["links"]})
        except Exception:  # noqa: BLE001
            continue
    return out


NON_SCREEN = re.compile(r"\.(md|txt|pdf|docx?|xlsx?|csv|json|xml|zip|png|jpe?g|gif|svg|ico|webp|mp4|js|css|map)$", re.I)


def crawl(base_url: str, max_pages: int, cfg: dict, crops: bool = True) -> list[dict]:
    from playwright.sync_api import sync_playwright
    host = urlparse(base_url).netloc
    seen, queue, pages = set(), [base_url], []
    with sync_playwright() as pw:
        kw = {"headless": True}
        if cfg.get("browser_executable"):
            kw["executable_path"] = cfg["browser_executable"]
        elif cfg.get("browser_channel"):
            kw["channel"] = cfg["browser_channel"]
        b = pw.chromium.launch(**kw)
        pg = b.new_page(viewport={"width": 1366, "height": 768})
        while queue and len(pages) < max_pages:
            url = queue.pop(0).split("#")[0]
            if url in seen or urlparse(url).netloc != host:
                continue
            seen.add(url)
            if NON_SCREEN.search(urlparse(url).path):      # documento, imagem, pacote: não é tela do app
                continue
            try:
                resp = pg.goto(url, wait_until="domcontentloaded", timeout=15000)
                ctype = (resp.headers.get("content-type") if resp else "") or ""
                if ctype and "html" not in ctype:
                    continue
                data = pg.evaluate(JS)
            except Exception:  # noqa: BLE001
                continue
            if re.match(r"^(directory listing for|index of)\b", (data.get("title") or "").strip(), re.I):
                queue += [urljoin(url, h) for h in data["links"] if h not in seen]   # listagem de pasta do servidor: segue, não conta
                continue
            if crops:
                for el in data["elements"][:60]:
                    try:
                        png = pg.locator(f'[data-tp-idx="{el["idx"]}"]').first.screenshot(timeout=2000)
                        el["image_b64"] = base64.b64encode(png).decode()
                    except Exception:  # noqa: BLE001
                        pass
            try:
                shot = base64.b64encode(pg.screenshot()).decode()
            except Exception:  # noqa: BLE001
                shot = None
            pages.append({"route": urlparse(url).path or "/", "title": data["title"], "elements": data["elements"], "screenshot_b64": shot,
                          "kind": "web"})
            queue += [urljoin(url, h) for h in data["links"] if h not in seen]
            try:
                base_sig = pg.evaluate(SIG_JS)
            except Exception:  # noqa: BLE001
                base_sig = ""
            for st in _states(pg, url, cfg, base_sig):
                if len(pages) >= max_pages:
                    break
                try:
                    shot = base64.b64encode(pg.screenshot()).decode()
                except Exception:  # noqa: BLE001
                    shot = None
                pages.append({"route": st["route"], "title": st["title"], "elements": st["elements"], "screenshot_b64": shot,
                              "kind": "web", "state": st["state"], "via": st["via"]})
                queue += [urljoin(url, h) for h in st["links"] if h not in seen]
        b.close()
    return pages
