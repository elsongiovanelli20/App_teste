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

# Heurísticas de usabilidade por tela (Nielsen + WCAG 2.2 + boas práticas de formulários). Só lê a página.
UX_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(); const st = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none' && !e.closest('#__tp_overlay'); };
  const txt = e => (e.innerText || e.value || e.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
  const sel = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (e.name ? '[name=' + e.name + ']' : '');
  const out = []; const add = (code, sev, title, detail, n, examples) => out.push({ code, severity: sev, title, detail, count: n, examples: (examples || []).slice(0, 5) });
  const vw = innerWidth;
  const clickables = [...document.querySelectorAll('a[href],button,[role=button],input[type=submit],input[type=button],input[type=checkbox],input[type=radio],select')].filter(vis);
  const small = clickables.filter(e => { const r = e.getBoundingClientRect(); return (r.width < 24 || r.height < 24) && !e.closest('p,li,td'); });
  if (small.length) add('target_size', vw < 600 ? 'high' : 'medium', 'Alvos de clique pequenos (< 24 px)', 'WCAG 2.5.8: difícil de acertar, principalmente no celular.', small.length, small.map(e => txt(e).slice(0, 40) || sel(e)));
  const texts = [...document.querySelectorAll('p,span,label,td,li,a,button,small')].filter(e => vis(e) && e.childElementCount === 0 && txt(e).length > 2);
  const tiny = texts.filter(e => parseFloat(getComputedStyle(e).fontSize) < 12);
  if (tiny.length > 2) add('tiny_text', 'medium', 'Texto pequeno demais (< 12 px)', 'Leitura difícil; mínimo recomendado 14 px no corpo.', tiny.length, tiny.map(e => txt(e).slice(0, 40)));
  const fields = [...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]),select,textarea')].filter(vis);
  const phOnly = fields.filter(e => !(e.labels && e.labels.length) && !e.getAttribute('aria-label') && !e.getAttribute('aria-labelledby') && e.placeholder);
  if (phOnly.length) add('placeholder_label', 'medium', 'Campo sem rótulo (só placeholder)', 'O texto some ao digitar: o usuário esquece o que o campo pede.', phOnly.length, phOnly.map(e => e.placeholder));
  const noLabel = fields.filter(e => !(e.labels && e.labels.length) && !e.getAttribute('aria-label') && !e.getAttribute('aria-labelledby') && !e.placeholder && !e.title);
  if (noLabel.length) add('no_label', 'high', 'Campo sem nenhum rótulo', 'Ninguém (nem leitor de tela) sabe o que preencher.', noLabel.length, noLabel.map(sel));
  if (fields.length > 15) add('long_form', 'medium', 'Formulário longo numa tela (' + fields.length + ' campos)', 'Divida em etapas ou agrupe; reduza campos opcionais.', fields.length);
  const reqMarked = fields.filter(e => e.required || e.getAttribute('aria-required') === 'true');
  const star = [...document.querySelectorAll('label')].some(l => /\*/.test(l.innerText));
  if (reqMarked.length && !star && !document.body.innerText.match(/obrigat[óo]ri/i)) add('required_hint', 'low', 'Obrigatoriedade não sinalizada', reqMarked.length + ' campo(s) obrigatório(s) sem * ou legenda.', reqMarked.length);
  const vague = clickables.filter(e => /^(ok|clique aqui|aqui|enviar|click here|sim|não|continuar)$/i.test(txt(e)));
  if (vague.length > 1) add('vague_action', 'low', 'Ações com texto genérico', 'Prefira verbos que dizem o resultado ("Registrar sinistro").', vague.length, vague.map(txt));
  const iconOnly = clickables.filter(e => !txt(e) && !e.title);
  if (iconOnly.length) add('icon_only', 'medium', 'Botão só com ícone, sem nome', 'Sem texto, título ou aria-label: o significado depende de adivinhação.', iconOnly.length, iconOnly.map(sel));
  const invalid = fields.filter(e => e.getAttribute('aria-invalid') === 'true' && !e.getAttribute('aria-describedby') && !e.getAttribute('aria-errormessage'));
  if (invalid.length) add('error_unlinked', 'medium', 'Erro de campo sem mensagem ligada ao campo', 'Use aria-describedby para o leitor de tela e foco no primeiro erro.', invalid.length, invalid.map(sel));
  if (document.documentElement.scrollWidth > vw + 4) add('h_scroll', vw < 600 ? 'high' : 'medium', 'Rolagem horizontal', 'Conteúdo mais largo que a tela (' + document.documentElement.scrollWidth + ' px em ' + vw + ' px).', 1);
  const fonts = new Set(texts.slice(0, 400).map(e => getComputedStyle(e).fontFamily.split(',')[0].trim().toLowerCase()));
  if (fonts.size > 3) add('font_mix', 'low', 'Muitas famílias de fonte (' + fonts.size + ')', 'Inconsistência visual.', fonts.size, [...fonts]);
  const longLines = [...document.querySelectorAll('p')].filter(e => vis(e) && e.getBoundingClientRect().width > 900 && txt(e).length > 160);
  if (longLines.length) add('line_length', 'low', 'Linhas de texto muito longas', 'Acima de ~90 caracteres por linha a leitura cansa.', longLines.length);
  const btnStyles = new Set(clickables.filter(e => e.tagName === 'BUTTON').slice(0, 60).map(e => { const st = getComputedStyle(e); return st.borderRadius + '|' + st.fontSize + '|' + st.height; }));
  if (btnStyles.size > 6) add('button_inconsistency', 'low', 'Botões com estilos muito diferentes (' + btnStyles.size + ')', 'Falta padrão visual (tamanho, cantos, fonte).', btnStyles.size);
  const autoc = fields.filter(e => /cpf|cep|telefone|celular|e-?mail|nome/i.test((e.labels && e.labels[0] && e.labels[0].innerText) || e.name || e.placeholder || '') && !e.autocomplete && !e.inputMode && e.type === 'text');
  if (autoc.length) add('input_hints', 'low', 'Campos sem teclado/autopreenchimento adequado', 'Use inputmode/type (numeric, email, tel) e autocomplete: menos digitação, menos erro.', autoc.length, autoc.map(e => (e.labels && e.labels[0] ? e.labels[0].innerText : e.name).slice(0, 40)));
  const w = { high: 12, medium: 5, low: 2 };
  const score = Math.max(0, 100 - out.reduce((a, f) => a + (w[f.severity] || 0), 0));
  return { score, viewport: vw + 'x' + innerHeight, findings: out };
}"""

# Layout quebrado: texto cortado ou sobreposto, elementos/grades que se sobrepõem, conteúdo vazando do contêiner, imagem
# quebrada, tela em branco/sem estilo, campo encoberto e "vazamento" de template (undefined, NaN, {{x}}). Devolve a caixa
# de cada ocorrência (coordenadas da janela) para marcar no print do passo.
LAYOUT_JS = r"""() => {
  const R = e => e.getBoundingClientRect();
  const vis = e => { const r = R(e); const st = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && st.visibility !== 'hidden' && st.display !== 'none' && +st.opacity > 0.05 && !e.closest('#__tp_overlay,[aria-hidden=true]'); };
  const inView = r => r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
  const box = r => ({ x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) });
  const txt = e => (e.innerText || e.value || '').replace(/\s+/g, ' ').trim();
  const name = e => (txt(e).slice(0, 50) || e.getAttribute('aria-label') || e.tagName.toLowerCase() + (e.id ? '#' + e.id : (e.className && typeof e.className === 'string' ? '.' + e.className.split(' ')[0] : '')));
  const out = []; const add = (code, sev, title, detail, items) => { if (items.length) out.push({ code, severity: sev, title, detail, count: items.length,
    examples: items.slice(0, 6).map(i => i.label), boxes: items.slice(0, 12).map(i => ({ ...i.box, label: i.label })) }); };
  const all = [...document.body.querySelectorAll('*')].slice(0, 6000);
  const bodyTxt = (document.body.innerText || '').trim();
  // tela em branco / sem estilo
  if (bodyTxt.length < 15 && !document.querySelector('img,svg,canvas,video,iframe'))
    add('blank_screen', 'critical', 'Tela em branco', 'A página carregou sem conteúdo visível (erro de renderização ou rota quebrada).', [{ label: location.pathname, box: { x: 0, y: 0, w: innerWidth, h: innerHeight } }]);
  const sheets = [...document.styleSheets].length + document.querySelectorAll('[style]').length;
  if (sheets === 0 && all.length > 30) add('no_css', 'high', 'Tela sem estilo (CSS não carregou)', 'Nenhuma folha de estilo aplicada: o layout aparece cru.', [{ label: location.pathname, box: { x: 0, y: 0, w: innerWidth, h: innerHeight } }]);
  // folhas de texto (um nó de texto direto)
  const leaves = all.filter(e => e.childElementCount === 0 && txt(e).length > 1 && !/^(SCRIPT|STYLE|NOSCRIPT|OPTION|svg|path)$/i.test(e.tagName) && vis(e));
  // texto cortado: conteúdo maior que a caixa com overflow escondido (sem reticências) ou reticências sem dica
  const clipped = [], ellipsis = [];
  for (const e of leaves.concat(all.filter(e => /^(BUTTON|A|LABEL|TH|TD)$/.test(e.tagName) && vis(e)))) {
    const st = getComputedStyle(e);
    const hid = /(hidden|clip)/.test(st.overflowX + st.overflow) ;
    const overW = e.scrollWidth > e.clientWidth + 2 && e.clientWidth > 0, overH = e.scrollHeight > e.clientHeight + 3 && e.clientHeight > 0 && /(hidden|clip)/.test(st.overflowY + st.overflow);
    if ((overW && hid) || overH) {
      const it = { label: name(e), box: box(R(e)) };
      if (st.textOverflow === 'ellipsis' && !overH) { if (!e.title && !e.getAttribute('aria-label')) ellipsis.push(it); }
      else clipped.push(it);
    }
  }
  add('text_clipped', 'high', 'Texto cortado', 'O texto não cabe na caixa e parte dele fica escondida (sem reticências).', clipped);
  add('text_truncated', 'low', 'Texto truncado sem dica', 'Termina em "…" sem title/tooltip: o usuário não tem como ler o texto completo.', ellipsis);
  // texto sobreposto: duas folhas de texto (sem relação de parentesco) com interseção relevante
  const tl = leaves.filter(e => inView(R(e))).slice(0, 700).map(e => ({ e, r: R(e) }));
  const over = []; const seen = new Set();
  for (let i = 0; i < tl.length && over.length < 30; i++) for (let j = i + 1; j < tl.length; j++) {
    const a = tl[i], b = tl[j];
    const ix = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left), iy = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
    if (ix <= 2 || iy <= 2) continue;
    if (a.e.contains(b.e) || b.e.contains(a.e)) continue;
    const small = Math.min(a.r.width * a.r.height, b.r.width * b.r.height);
    if (ix * iy < small * 0.25) continue;
    const pa = getComputedStyle(a.e).position, pb = getComputedStyle(b.e).position;
    if (/(absolute|fixed)/.test(pa + pb) && (a.e.closest('[role=tooltip],[role=dialog],[role=menu],[role=listbox]') || b.e.closest('[role=tooltip],[role=dialog],[role=menu],[role=listbox]'))) continue;
    const k = name(a.e) + '|' + name(b.e); if (seen.has(k)) continue; seen.add(k);
    const r = { left: Math.min(a.r.left, b.r.left), top: Math.min(a.r.top, b.r.top), right: Math.max(a.r.right, b.r.right), bottom: Math.max(a.r.bottom, b.r.bottom) };
    over.push({ label: '“' + name(a.e).slice(0, 30) + '” × “' + name(b.e).slice(0, 30) + '”', box: box({ left: r.left, top: r.top, width: r.right - r.left, height: r.bottom - r.top }) });
  }
  add('text_overlap', 'high', 'Textos sobrepostos', 'Dois textos ocupam o mesmo espaço e ficam ilegíveis.', over);
  // grades/listas/flex: irmãos que se sobrepõem
  const gridOver = [];
  for (const c of all.filter(e => { const d = getComputedStyle(e).display; return /grid|flex/.test(d) || e.tagName === 'TABLE' || e.tagName === 'UL'; }).slice(0, 300)) {
    const kids = [...c.children].filter(k => vis(k) && !/(absolute|fixed)/.test(getComputedStyle(k).position)).slice(0, 60).map(k => ({ k, r: R(k) }));
    for (let i = 0; i < kids.length; i++) for (let j = i + 1; j < kids.length; j++) {
      const a = kids[i].r, b = kids[j].r;
      const ix = Math.min(a.right, b.right) - Math.max(a.left, b.left), iy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      if (ix > 4 && iy > 4 && ix * iy > 0.1 * Math.min(a.width * a.height, b.width * b.height)) {
        gridOver.push({ label: name(c).slice(0, 30) + ': itens ' + (i + 1) + ' e ' + (j + 1), box: box(c.getBoundingClientRect()) }); i = kids.length; break; }
    }
    if (gridOver.length > 15) break;
  }
  add('grid_overlap', 'high', 'Itens de grade/lista sobrepostos', 'Cartões, colunas ou linhas ocupam o mesmo espaço (layout quebrado).', gridOver);
  // conteúdo vazando do contêiner (sem rolagem): filho além da borda do pai visível
  const leak = [];
  for (const e of leaves.slice(0, 1500)) {
    const p = e.parentElement; if (!p || p === document.body) continue;
    const st = getComputedStyle(p); if (/(auto|scroll|hidden|clip)/.test(st.overflow + st.overflowX)) continue;
    const r = R(e), pr = R(p);
    if (pr.width > 20 && (r.right > pr.right + 8 || r.left < pr.left - 8) && /(block|grid|flex|table-cell)/.test(st.display))
      leak.push({ label: name(e), box: box(r) });
    if (leak.length > 20) break;
  }
  add('overflow_container', 'medium', 'Conteúdo vazando da caixa', 'Texto/elemento passa da borda do contêiner (ex.: célula de grade estreita).', leak);
  // cortado pela borda da tela
  const edge = leaves.filter(e => { const r = R(e); return r.right > innerWidth + 2 && r.left < innerWidth && document.documentElement.scrollWidth <= innerWidth + 4; }).map(e => ({ label: name(e), box: box(R(e)) }));
  add('offscreen_cut', 'high', 'Conteúdo cortado na borda da tela', 'Parte do elemento fica fora da tela e não dá para rolar até ele.', edge);
  // controles sobrepostos / campo encoberto
  const ctrls = [...document.querySelectorAll('input:not([type=hidden]),select,textarea,button,a[href],[role=button]')].filter(vis).filter(e => inView(R(e))).slice(0, 300);
  const covered = [];
  for (const e of ctrls) { const r = R(e); const x = r.left + r.width / 2, y = r.top + r.height / 2;
    if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) continue;
    const top = document.elementFromPoint(x, y);
    if (top && top !== e && !e.contains(top) && !top.contains(e) && !(e.labels && [...e.labels].some(l => l.contains(top))) && !top.closest('#__tp_overlay') && !(e.closest('label') && e.closest('label').contains(top)))
      covered.push({ label: name(e) + ' (coberto por ' + name(top).slice(0, 30) + ')', box: box(r) }); }
  add('control_covered', 'high', 'Campo ou botão encoberto', 'Outro elemento fica por cima do controle: o usuário não consegue clicar/digitar.', covered);
  // imagens quebradas
  const broken = [...document.images].filter(i => vis(i) && i.complete && i.naturalWidth === 0).map(i => ({ label: (i.alt || i.src.split('/').pop() || 'imagem').slice(0, 50), box: box(R(i)) }));
  add('broken_image', 'medium', 'Imagem quebrada', 'A imagem não carregou (ícone de imagem quebrada ou espaço vazio).', broken);
  // vazamento de template / valor técnico na tela
  const leakTxt = leaves.filter(e => /(^|\s)(undefined|null|NaN|\[object Object\]|Invalid Date)(\s|$)|\{\{[^}]+\}\}|\$\{[^}]+\}|lorem ipsum/i.test(txt(e))).map(e => ({ label: txt(e).slice(0, 60), box: box(R(e)) }));
  add('template_leak', 'high', 'Valor técnico exibido ao usuário', 'Texto como "undefined", "NaN", "{{campo}}" ou "Lorem ipsum" na tela.', leakTxt);
  // botões/textos com altura zero que deveriam aparecer (contêiner colapsado com conteúdo)
  const collapsed = all.filter(e => e.childElementCount > 0 && txt(e).length > 3 && R(e).height < 2 && getComputedStyle(e).overflow.includes('hidden') && getComputedStyle(e).display !== 'none' && e.offsetParent).slice(0, 10).map(e => ({ label: name(e), box: box(R(e)) }));
  add('collapsed', 'medium', 'Bloco com conteúdo, mas sem altura', 'O conteúdo existe mas fica invisível (altura 0 com overflow escondido).', collapsed);
  return { viewport: innerWidth + 'x' + innerHeight, findings: out };
}"""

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
# Identidade do elemento alvo (sem valores): tag, tipo, id, name, rótulo associado e a seção/título mais próximo.
FINGERPRINT_JS = r"""e => {
  const clean = t => (t || '').replace(/\s+/g, ' ').replace(/[*:]\s*$/, '').trim().slice(0, 80);
  let label = '';
  if (e.labels && e.labels.length) label = e.labels[0].innerText;
  if (!label && e.getAttribute('aria-labelledby')) { const r = document.getElementById(e.getAttribute('aria-labelledby')); label = r ? r.innerText : ''; }
  label = clean(label || e.getAttribute('aria-label') || e.placeholder || (e.tagName === 'BUTTON' || e.tagName === 'A' ? e.innerText : '') || e.title);
  let sec = ''; let n = e;
  for (let i = 0; i < 8 && n && !sec; i++) { n = n.parentElement; if (!n) break;
    const h = n.querySelector(':scope > h1, :scope > h2, :scope > h3, :scope > legend, :scope > [role=heading]'); if (h) sec = clean(h.innerText); }
  const form = e.form ? (e.form.id || e.form.name || e.form.getAttribute('action') || '') : '';
  return { tag: e.tagName.toLowerCase(), type: (e.type || e.getAttribute('role') || '').toLowerCase(), id: e.id || null, name: e.getAttribute('name') || null,
           label: label || null, section: sec || null, form: form || null };
}"""

LAYOUT_CODES = {"blank_screen", "no_css", "text_clipped", "text_truncated", "text_overlap", "grid_overlap", "overflow_container",
                "offscreen_cut", "control_covered", "broken_image", "template_leak", "collapsed"}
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
        self.ux: dict[str, dict] = {}               # tela → nota e achados de usabilidade
        self._layout_runs = 0
        self.captured: dict[str, str] = {}          # identificadores lidos na tela (massa para validação humana)
        self.captured_url: str | None = None
        self.data_row: dict | None = None             # linha da planilha usada (testes com massa)
        self.filled: dict[str, str] = {}               # campo → valor digitado/selecionado (senhas mascaradas)
        self.layout_count = 0                       # ocorrências de layout quebrado (texto cortado/sobreposto, grade...)
        self.ux_on = _flag("TP_UX")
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
                # ícone da aba que o servidor não tem (404 do favicon) não é erro do app: só polui o sinal
                if "favicon" in (loc.get("url") or "").lower() or ("favicon" in (msg.text or "").lower()):
                    return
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
        self.target = None
        self.read = None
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
        if self.target:
            d["target"] = self.target
        if self.read:
            d["readback"] = self.read
        # a caixa do alvo só vale se a tela não mudou depois da ação
        if self.box and doc_key(url) == doc_key(self._url_before):
            d["box"] = self.box
        key = doc_key(url) if url.startswith("http") else None
        if key:
            self._inventory(key)
            lay = self._layout(key)
            if lay:
                d["layout"] = lay
        try:
            fired = self.page.evaluate("() => window.__tpXss || null")
            if fired:
                self._sec("xss_executed", "critical", "XSS: script injetado foi executado",
                          f"O marcador inofensivo do Provixa.IA executou nesta tela (origem: {str(fired)[:120]}). "
                          "Entrada do usuário é exibida sem escapar: roubo de sessão e ações em nome do usuário.", redact_url(url))
                d["xss"] = str(fired)[:200]
        except Exception:  # noqa: BLE001
            pass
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
        if self.ux_on and sk not in self.ux and len(self.ux) < 60:
            try:
                self.ux[sk] = self.page.evaluate(UX_JS)
            except Exception:  # noqa: BLE001
                pass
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

    def _layout(self, key: str) -> list[dict] | None:
        """Quebras de layout no estado atual da tela (depois da ação do passo: mensagens de erro, grades com dados)."""
        if not self.ux_on or self._layout_runs >= 400:
            return None
        self._layout_runs += 1
        try:
            r = self.page.evaluate(LAYOUT_JS)
        except Exception:  # noqa: BLE001
            return None
        found = r.get("findings") or []
        if not found:
            return None
        sk = next((k for k in reversed(list(self.screens)) if k.startswith(key)), key)
        u = self.ux.setdefault(sk, {"score": 100, "viewport": r.get("viewport"), "findings": []})
        have = {(f["code"], tuple(f.get("examples") or [])) for f in u["findings"]}
        for f in found:
            if (f["code"], tuple(f.get("examples") or [])) not in have and not any(x["code"] == f["code"] for x in u["findings"]):
                u["findings"].append({k: v for k, v in f.items() if k != "boxes"})
        w = {"critical": 25, "high": 12, "medium": 5, "low": 2}
        u["score"] = max(0, 100 - sum(w.get(f["severity"], 0) for f in u["findings"]))
        self.layout_count += sum(f["count"] for f in found)
        return found

    def mark_element(self, el) -> None:
        try:
            b = el.bounding_box()
            if b:
                self.box = {k: round(v) for k, v in b.items()}
        except Exception:  # noqa: BLE001
            pass
        try:   # identidade do alvo: base para detectar "passou, mas mexeu no elemento errado" contra a execução de referência
            self.target = el.evaluate(FINGERPRINT_JS)
        except Exception:  # noqa: BLE001
            self.target = None

    def readback(self, label: str, expected: str, got: str | None, secret: bool) -> None:
        """Valor lido do campo depois de preencher (sem guardar segredo)."""
        def norm(v):
            return re.sub(r"[\s.\-/()]", "", (v or "")).lower()
        ok = got is not None and (norm(got) == norm(expected) or norm(expected) in norm(got))
        self.read = {"label": label[:80], "ok": ok, **({} if secret else {"expected": expected[:120], "got": (got or "")[:120]})}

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
        if self.captured or self.data_row or self.filled:
            # massa usada no caso (linha da planilha) e o que foi gerado na tela (protocolo): evidência e roteiro da validação humana
            p = self.dir / "massa.json"
            p.write_text(json.dumps({**(self.data_row or {}), "preenchidos": self.filled, "captured": self.captured, "url": self.captured_url},
                                    ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            out.append(("json", p))
        if self.ux:
            p = self.dir / "ux.json"
            p.write_text(json.dumps(self.ux, ensure_ascii=False, indent=1), encoding="utf-8")
            out.append(("ux", p))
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
        if self.ux:
            scores = [u.get("score", 100) for u in self.ux.values()]
            q["ux"] = {"screens": len(scores), "score_min": min(scores), "score_avg": round(sum(scores) / len(scores)),
                       "high": sum(1 for u in self.ux.values() for f in u.get("findings", []) if f["severity"] in ("high", "critical")),
                       "layout": self.layout_count,
                       "layout_codes": sorted({f["code"] for u in self.ux.values() for f in u.get("findings", [])
                                               if f["code"] in LAYOUT_CODES})}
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
