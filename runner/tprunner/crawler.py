"""Exploração do app ao vivo (mapeamento). Não envia formulários nem clica em ações: só navega por links e lê a tela.

Web (Playwright): para cada campo/botão/link coleta data-testid, id, name, rótulo, papel, CSS, XPath, posição (bbox),
ordem de Tab e um recorte de imagem do elemento (para clique por imagem quando não houver seletor).
Desktop Windows (pywinauto/UI Automation): ver tprunner.desktop.explore.
"""
from __future__ import annotations

import re
import base64
from urllib.parse import urljoin, urlparse

JS = """() => {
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
  const out = []; let idx = 0;
  const push = (el, kind, label) => { const r = el.getBoundingClientRect(); if (!r.width || !r.height) return;
    el.setAttribute('data-tp-idx', String(idx));
    out.push({idx: idx++, kind, label, name: el.name || null, type: el.type || null, testid: el.dataset.testid || null, id: el.id || null,
      aria: !!el.getAttribute('aria-label'), css: css(el), xpath: xp(el), tab_index: focusable.indexOf(el) + 1 || null,
      bbox: {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)},
      options: el.tagName === 'SELECT' ? [...el.options].map(o => o.text).slice(0, 20) : null}); };
  document.querySelectorAll('input:not([type=hidden]),select,textarea').forEach(el => push(el, el.tagName === 'SELECT' ? 'select' : 'input', lab(el)));
  document.querySelectorAll('button,[role=button],input[type=submit]').forEach(el => push(el, 'button', (el.innerText || el.value || el.getAttribute('aria-label') || '').trim()));
  const links = [...document.querySelectorAll('a[href]')];
  links.forEach(a => a.innerText.trim() && push(a, 'link', a.innerText.trim()));
  return {title: document.title, elements: out, links: links.map(a => a.href)};
}"""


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
        b.close()
    return pages
