"""Vendas Demo — app local para testar o Orqion Provixa.

Login + 4 telas (Clientes, Pedidos, Agenda, Perfil) com campos variados e API JSON.
Rodar:  python vendas_demo.py   (abre em http://127.0.0.1:8090)
Usuários de teste: demo / Demo@123 e bloqueio / Bloq@123 (3 erros seguidos bloqueiam por 60 s)

Defeito proposital (para o teste encontrar): em Pedidos, desconto acima de 10% é ignorado no total.
"""
from __future__ import annotations

import html
import re
import secrets
import time
from datetime import date, datetime

import uvicorn
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

app = FastAPI(title="Vendas Demo")
USERS = {"demo": {"senha": "Demo@123", "nome": "Usuário Demo", "email": "demo@vendas.local"},
         "bloqueio": {"senha": "Bloq@123", "nome": "Usuário de Bloqueio", "email": "bloqueio@vendas.local"}}
SESSIONS: dict[str, str] = {}
FAILS: dict[str, list] = {}
DB = {"clientes": [], "pedidos": [], "agenda": [], "perfil": {"tema": "claro", "idioma": "pt", "notif": ["email"]}}
PRODUTOS = {"NB-14": ("Notebook 14\"", 4200.00), "MN-27": ("Monitor 27\"", 1650.00), "TC-01": ("Teclado mecânico", 380.00), "MS-02": ("Mouse sem fio", 120.00)}
UFS = ["AC", "AL", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA", "PB", "PE", "PI", "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO"]

CSS = """
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,Segoe UI,Arial;background:#f4f6f8;color:#1c2430}
header{background:#0f3d5e;color:#fff;display:flex;align-items:center;gap:24px;padding:10px 24px}
header b{font-size:17px}nav a{color:#cfe3f3;text-decoration:none;margin-right:16px;padding:6px 2px}nav a.on{color:#fff;border-bottom:2px solid #ffd166}
header .sp{flex:1}main{max-width:900px;margin:24px auto;padding:0 16px}
.card{background:#fff;border:1px solid #dde3ea;border-radius:10px;padding:22px;margin-bottom:18px}
h1{font-size:22px;margin:0 0 4px}p.sub{color:#5b6775;margin:0 0 18px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px 18px}.full{grid-column:1/-1}
label{display:block;font-weight:600;font-size:13px;margin-bottom:4px}
input[type=text],input[type=email],input[type=password],input[type=number],input[type=date],input[type=time],input[type=tel],select,textarea{width:100%;padding:8px 10px;border:1px solid #b9c3cf;border-radius:6px;font:inherit;background:#fff}
textarea{min-height:70px}.opts label{display:inline-flex;align-items:center;gap:6px;font-weight:400;margin-right:14px}
button,.btn{background:#0f6fb5;color:#fff;border:0;border-radius:6px;padding:9px 18px;font:inherit;font-weight:600;cursor:pointer}
button.sec{background:#e7edf3;color:#1c2430}
.msg{padding:10px 12px;border-radius:6px;margin-bottom:14px}.ok{background:#e3f6ea;color:#14532d}.err{background:#fde8e8;color:#7f1d1d}
.erro-campo{color:#b42318;font-size:12px;margin-top:3px}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid #e5e9ee}
.total{font-size:20px;font-weight:700}
.login{max-width:380px;margin:80px auto}
"""

def page(title: str, body: str, user: str | None = None, active: str = "") -> HTMLResponse:
    nav = ""
    if user:
        links = [("clientes", "Clientes"), ("pedidos", "Pedidos"), ("agenda", "Agenda"), ("perfil", "Perfil")]
        nav = "<nav>" + "".join(f'<a id="menu-{k}" data-testid="menu-{k}" href="/app/{k}" class="{"on" if k == active else ""}">{v}</a>' for k, v in links) + "</nav>"
        nav = f'<header><b>Vendas Demo</b>{nav}<span class="sp"></span><span id="usuario-logado">{html.escape(USERS[user]["nome"])}</span><a id="sair" data-testid="sair" href="/logout" style="color:#ffd166;margin-left:14px">Sair</a></header>'
    return HTMLResponse(f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>{title} · Vendas Demo</title><meta name="viewport" content="width=device-width,initial-scale=1"><style>{CSS}</style></head><body>{nav}{body}</body></html>')

def current(req: Request) -> str | None:
    return SESSIONS.get(req.cookies.get("vd_sess", ""))

def guard(req: Request):
    u = current(req)
    return (u, None) if u else (None, RedirectResponse("/login?next=" + req.url.path, 303))

def err(errors: dict, k: str) -> str:
    return f'<div class="erro-campo" id="erro-{k}" role="alert">{html.escape(errors[k])}</div>' if k in errors else ""

def cpf_ok(cpf: str) -> bool:
    d = re.sub(r"\D", "", cpf)
    if len(d) != 11 or d == d[0] * 11:
        return False
    for n in (9, 10):
        s = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        if (s * 10 % 11) % 10 != int(d[n]):
            return False
    return True

def age(d: date) -> int:
    t = date.today()
    return t.year - d.year - ((t.month, t.day) < (d.month, d.day))

# ---------------- login ----------------
@app.get("/", include_in_schema=False)
def root(req: Request):
    return RedirectResponse("/app/clientes" if current(req) else "/login", 303)

def login_form(msg: str = "", user: str = "", next_: str = "/app/clientes") -> HTMLResponse:
    m = f'<div class="msg err" id="msg-login" role="alert">{html.escape(msg)}</div>' if msg else ""
    return page("Entrar", f'''<div class="login card"><h1>Entrar</h1><p class="sub">Use o usuário de teste.</p>{m}
<form method="post" action="/login" id="form-login"><input type="hidden" name="next" value="{html.escape(next_)}">
<div style="margin-bottom:12px"><label for="usuario">Usuário</label><input type="text" id="usuario" name="usuario" data-testid="usuario" autocomplete="username" value="{html.escape(user)}"></div>
<div style="margin-bottom:16px"><label for="senha">Senha</label><input type="password" id="senha" name="senha" data-testid="senha" autocomplete="current-password"></div>
<button type="submit" id="entrar" data-testid="entrar">Entrar</button></form></div>''')

@app.get("/login")
def login_get(next: str = "/app/clientes"):
    return login_form(next_=next)

def _check_login(usuario: str, senha: str) -> str | None:
    now = time.time()
    f = [t for t in FAILS.get(usuario, []) if now - t < 60]
    FAILS[usuario] = f
    if len(f) >= 3:
        return "Usuário bloqueado por 60 segundos após 3 tentativas inválidas."
    if not usuario or not senha:
        return "Informe usuário e senha."
    u = USERS.get(usuario)
    if not u or u["senha"] != senha:
        f.append(now)
        return "Usuário ou senha inválidos." if len(f) < 3 else "Usuário bloqueado por 60 segundos após 3 tentativas inválidas."
    FAILS[usuario] = []
    return None

@app.post("/login")
def login_post(usuario: str = Form(""), senha: str = Form(""), next: str = Form("/app/clientes")):
    e = _check_login(usuario.strip(), senha)
    if e:
        return login_form(e, usuario)
    tok = secrets.token_urlsafe(24)
    SESSIONS[tok] = usuario.strip()
    r = RedirectResponse(next if next.startswith("/app/") else "/app/clientes", 303)
    r.set_cookie("vd_sess", tok, httponly=True, samesite="lax")
    return r

@app.get("/logout")
def logout(req: Request):
    SESSIONS.pop(req.cookies.get("vd_sess", ""), None)
    r = RedirectResponse("/login", 303)
    r.delete_cookie("vd_sess")
    return r

# ---------------- clientes ----------------
def clientes_page(user, errors=None, v=None, ok=""):
    errors, v = errors or {}, v or {}
    g = lambda k, d="": html.escape(str(v.get(k, d)))
    ufs = "".join(f'<option value="{u}" {"selected" if v.get("uf") == u else ""}>{u}</option>' for u in UFS)
    rows = "".join(f'<tr><td>{html.escape(c["nome"])}</td><td>{c["cpf"]}</td><td>{html.escape(c["email"])}</td><td>{c["uf"]}</td></tr>' for c in DB["clientes"]) or '<tr><td colspan="4" id="sem-clientes">Nenhum cliente cadastrado.</td></tr>'
    m = f'<div class="msg ok" id="msg-sucesso" role="status">{ok}</div>' if ok else ("<div class='msg err' id='msg-erro' role='alert'>Corrija os campos destacados.</div>" if errors else "")
    sexo = "".join(f'<label><input type="radio" name="sexo" value="{k}" id="sexo-{k}" {"checked" if v.get("sexo") == k else ""}> {t}</label>' for k, t in [("F", "Feminino"), ("M", "Masculino"), ("N", "Prefiro não informar")])
    return page("Clientes", f'''<main><div class="card"><h1>Cadastro de cliente</h1><p class="sub">Campos com * são obrigatórios.</p>{m}
<form method="post" action="/app/clientes" id="form-cliente" novalidate><div class="grid">
<div class="full"><label for="nome">Nome completo *</label><input type="text" id="nome" name="nome" data-testid="nome" value="{g("nome")}">{err(errors, "nome")}</div>
<div><label for="cpf">CPF *</label><input type="text" id="cpf" name="cpf" data-testid="cpf" placeholder="000.000.000-00" value="{g("cpf")}">{err(errors, "cpf")}</div>
<div><label for="email">E-mail *</label><input type="email" id="email" name="email" data-testid="email" value="{g("email")}">{err(errors, "email")}</div>
<div><label for="telefone">Telefone</label><input type="tel" id="telefone" name="telefone" data-testid="telefone" placeholder="(11) 90000-0000" value="{g("telefone")}">{err(errors, "telefone")}</div>
<div><label for="nascimento">Data de nascimento *</label><input type="date" id="nascimento" name="nascimento" data-testid="nascimento" value="{g("nascimento")}">{err(errors, "nascimento")}</div>
<div><label for="uf">Estado *</label><select id="uf" name="uf" data-testid="uf"><option value="">Selecione</option>{ufs}</select>{err(errors, "uf")}</div>
<div><label>Sexo</label><div class="opts">{sexo}</div></div>
<div class="full opts"><label><input type="checkbox" id="newsletter" name="newsletter" value="1" {"checked" if v.get("newsletter") else ""}> Receber novidades por e-mail</label></div>
<div class="full"><label for="observacoes">Observações (máx. 200)</label><textarea id="observacoes" name="observacoes" maxlength="200">{g("observacoes")}</textarea></div>
<div class="full"><button type="submit" id="salvar-cliente" data-testid="salvar-cliente">Salvar cliente</button> <button type="reset" class="sec" id="limpar-cliente">Limpar</button></div>
</div></form></div>
<div class="card"><h1>Clientes cadastrados</h1><table id="tabela-clientes"><thead><tr><th>Nome</th><th>CPF</th><th>E-mail</th><th>UF</th></tr></thead><tbody>{rows}</tbody></table></div></main>''', user, "clientes")

def validar_cliente(v: dict) -> dict:
    e = {}
    if len(v.get("nome", "").strip()) < 3:
        e["nome"] = "Informe o nome completo (mínimo 3 letras)."
    if not cpf_ok(v.get("cpf", "")):
        e["cpf"] = "CPF inválido."
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}", v.get("email", "").strip()):
        e["email"] = "E-mail inválido."
    tel = re.sub(r"\D", "", v.get("telefone", ""))
    if tel and len(tel) not in (10, 11):
        e["telefone"] = "Telefone deve ter DDD + 8 ou 9 dígitos."
    try:
        n = date.fromisoformat(v.get("nascimento", ""))
        if n > date.today():
            e["nascimento"] = "Data no futuro."
        elif age(n) < 18:
            e["nascimento"] = "Cliente deve ser maior de 18 anos."
    except ValueError:
        e["nascimento"] = "Informe a data de nascimento."
    if v.get("uf") not in UFS:
        e["uf"] = "Selecione o estado."
    return e

def salvar_cliente(v: dict) -> dict:
    d = re.sub(r"\D", "", v["cpf"])
    c = {"id": len(DB["clientes"]) + 1, "nome": v["nome"].strip(), "cpf": f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}", "email": v["email"].strip().lower(),
         "telefone": v.get("telefone", ""), "nascimento": v["nascimento"], "uf": v["uf"], "sexo": v.get("sexo", ""), "newsletter": bool(v.get("newsletter")), "observacoes": v.get("observacoes", "")[:200]}
    DB["clientes"].append(c)
    return c

@app.get("/app/clientes")
def clientes_get(req: Request):
    u, r = guard(req)
    return r or clientes_page(u)

@app.post("/app/clientes")
async def clientes_post(req: Request):
    u, r = guard(req)
    if r:
        return r
    v = dict(await req.form())
    e = validar_cliente(v)
    if e:
        return clientes_page(u, e, v)
    c = salvar_cliente(v)
    return clientes_page(u, ok=f"Cliente {html.escape(c['nome'])} cadastrado com sucesso (código {c['id']}).")

# ---------------- pedidos ----------------
BUILD = {"versao": "1.0.0", "desconto_corrigido": False}


def calc_total(prod: str, qtd: int, desc: int) -> float:
    preco = PRODUTOS[prod][1]
    bruto = preco * qtd
    # DEFEITO PROPOSITAL na 1.0.0: desconto > 10% é ignorado (corrigido na 1.0.1)
    aplicado = desc if (desc <= 10 or BUILD["desconto_corrigido"]) else 0
    return round(bruto * (1 - aplicado / 100), 2)

def brl(v: float) -> str:
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

def pedidos_page(user, errors=None, v=None, ok=""):
    errors, v = errors or {}, v or {}
    g = lambda k, d="": html.escape(str(v.get(k, d)))
    clis = "".join(f'<option value="{c["id"]}" {"selected" if str(c["id"]) == v.get("cliente") else ""}>{html.escape(c["nome"])}</option>' for c in DB["clientes"])
    prods = "".join(f'<option value="{k}" data-preco="{p}" {"selected" if v.get("produto") == k else ""}>{html.escape(n)} — {brl(p)}</option>' for k, (n, p) in PRODUTOS.items())
    pag = "".join(f'<label><input type="radio" name="pagamento" value="{k}" id="pag-{k}" {"checked" if v.get("pagamento", "pix") == k else ""}> {t}</label>' for k, t in [("pix", "Pix"), ("boleto", "Boleto"), ("cartao", "Cartão de crédito")])
    parc = "".join(f'<option value="{i}" {"selected" if v.get("parcelas") == str(i) else ""}>{i}x</option>' for i in range(1, 13))
    rows = "".join(f'<tr><td>{p["id"]}</td><td>{html.escape(p["cliente"])}</td><td>{html.escape(p["produto"])}</td><td>{p["quantidade"]}</td><td>{p["desconto"]}%</td><td class="t">{brl(p["total"])}</td></tr>' for p in DB["pedidos"]) or '<tr><td colspan="6">Nenhum pedido.</td></tr>'
    m = f'<div class="msg ok" id="msg-sucesso" role="status">{ok}</div>' if ok else ("<div class='msg err' id='msg-erro' role='alert'>Corrija os campos destacados.</div>" if errors else "")
    js = """<script>
const f=document.getElementById('form-pedido');function upd(){const o=f.produto.selectedOptions[0];const p=o?+o.dataset.preco:0;const q=+f.quantidade.value||0;const d=+f.desconto.value||0;
document.getElementById('desconto-valor').textContent=d+'%';const ap=(d<=10||window.DESC_OK)?d:0;const t=p*q*(1-ap/100);
document.getElementById('total').textContent=t.toLocaleString('pt-BR',{style:'currency',currency:'BRL'});
f.parcelas.disabled=!document.getElementById('pag-cartao').checked;}
window.DESC_OK=__DESC_OK__;f.addEventListener('input',upd);f.addEventListener('change',upd);upd();</script>"""
    js = js.replace("__DESC_OK__", "true" if BUILD["desconto_corrigido"] else "false")
    return page("Pedidos", f'''<main><div class="card"><h1>Novo pedido</h1><p class="sub">O total é recalculado ao alterar produto, quantidade ou desconto.</p>{m}
<form method="post" action="/app/pedidos" id="form-pedido" novalidate><div class="grid">
<div><label for="cliente">Cliente *</label><select id="cliente" name="cliente" data-testid="cliente"><option value="">Selecione</option>{clis}</select>{err(errors, "cliente")}</div>
<div><label for="produto">Produto *</label><select id="produto" name="produto" data-testid="produto">{prods}</select></div>
<div><label for="quantidade">Quantidade (1 a 100) *</label><input type="number" id="quantidade" name="quantidade" data-testid="quantidade" min="1" max="100" value="{g("quantidade", "1")}">{err(errors, "quantidade")}</div>
<div><label for="desconto">Desconto: <span id="desconto-valor">0%</span></label><input type="range" id="desconto" name="desconto" data-testid="desconto" min="0" max="20" step="1" value="{g("desconto", "0")}"></div>
<div><label>Forma de pagamento</label><div class="opts">{pag}</div></div>
<div><label for="parcelas">Parcelas (cartão)</label><select id="parcelas" name="parcelas">{parc}</select></div>
<div><label for="entrega">Data de entrega *</label><input type="date" id="entrega" name="entrega" data-testid="entrega" value="{g("entrega")}">{err(errors, "entrega")}</div>
<div class="opts" style="align-self:end"><label><input type="checkbox" id="urgente" name="urgente" value="1"> Entrega urgente</label></div>
<div class="full">Total: <span class="total" id="total" data-testid="total">R$ 0,00</span></div>
<div class="full"><button type="submit" id="salvar-pedido" data-testid="salvar-pedido">Registrar pedido</button></div>
</div></form></div><div class="card"><h1>Pedidos</h1><table id="tabela-pedidos"><thead><tr><th>Nº</th><th>Cliente</th><th>Produto</th><th>Qtd</th><th>Desc.</th><th>Total</th></tr></thead><tbody>{rows}</tbody></table></div></main>{js}''', user, "pedidos")

def validar_pedido(v):
    e = {}
    cli = next((c for c in DB["clientes"] if str(c["id"]) == v.get("cliente")), None)
    if not cli:
        e["cliente"] = "Selecione um cliente."
    try:
        q = int(v.get("quantidade", ""))
        if not 1 <= q <= 100:
            raise ValueError
    except ValueError:
        e["quantidade"] = "Quantidade deve estar entre 1 e 100."
    try:
        if date.fromisoformat(v.get("entrega", "")) <= date.today():
            e["entrega"] = "A entrega deve ser a partir de amanhã."
    except ValueError:
        e["entrega"] = "Informe a data de entrega."
    if v.get("produto") not in PRODUTOS:
        e["produto"] = "Produto inválido."
    return e, cli

def salvar_pedido(v, cli):
    q, d = int(v["quantidade"]), int(v.get("desconto") or 0)
    p = {"id": len(DB["pedidos"]) + 1, "cliente": cli["nome"], "produto": PRODUTOS[v["produto"]][0], "quantidade": q, "desconto": d,
         "pagamento": v.get("pagamento", "pix"), "parcelas": int(v.get("parcelas") or 1) if v.get("pagamento") == "cartao" else 1,
         "entrega": v["entrega"], "urgente": bool(v.get("urgente")), "total": calc_total(v["produto"], q, d)}
    DB["pedidos"].append(p)
    return p

@app.get("/app/pedidos")
def pedidos_get(req: Request):
    u, r = guard(req)
    return r or pedidos_page(u)

@app.post("/app/pedidos")
async def pedidos_post(req: Request):
    u, r = guard(req)
    if r:
        return r
    v = dict(await req.form())
    e, cli = validar_pedido(v)
    if e:
        return pedidos_page(u, e, v)
    p = salvar_pedido(v, cli)
    return pedidos_page(u, ok=f"Pedido {p['id']} registrado. Total {brl(p['total'])}.")

# ---------------- agenda ----------------
SALAS = ["Sala Azul", "Sala Verde", "Auditório"]
PESSOAS = ["Ana", "Bruno", "Carla", "Diego"]

def agenda_page(user, errors=None, v=None, ok=""):
    errors, v = errors or {}, v or {}
    g = lambda k, d="": html.escape(str(v.get(k, d)))
    salas = "".join(f'<option {"selected" if v.get("sala") == s else ""}>{s}</option>' for s in SALAS)
    dur = "".join(f'<option value="{m}" {"selected" if v.get("duracao") == str(m) else ""}>{m} min</option>' for m in (30, 60, 90, 120))
    part = "".join(f'<label><input type="checkbox" name="participantes" value="{p}" id="part-{p.lower()}"> {p}</label>' for p in PESSOAS)
    rows = "".join(f'<tr><td>{html.escape(a["titulo"])}</td><td>{a["data"]} {a["hora"]}</td><td>{a["duracao"]} min</td><td>{a["sala"]}</td><td>{", ".join(a["participantes"])}</td></tr>' for a in DB["agenda"]) or '<tr><td colspan="5">Nenhuma reunião.</td></tr>'
    m = f'<div class="msg ok" id="msg-sucesso" role="status">{ok}</div>' if ok else ("<div class='msg err' id='msg-erro' role='alert'>Corrija os campos destacados.</div>" if errors else "")
    return page("Agenda", f'''<main><div class="card"><h1>Agendar reunião</h1><p class="sub">Horário comercial: 08:00 às 18:00, dias úteis.</p>{m}
<form method="post" action="/app/agenda" id="form-agenda" novalidate><div class="grid">
<div class="full"><label for="titulo">Título *</label><input type="text" id="titulo" name="titulo" data-testid="titulo" value="{g("titulo")}">{err(errors, "titulo")}</div>
<div><label for="data">Data *</label><input type="date" id="data" name="data" data-testid="data" value="{g("data")}">{err(errors, "data")}</div>
<div><label for="hora">Hora *</label><input type="time" id="hora" name="hora" data-testid="hora" value="{g("hora")}">{err(errors, "hora")}</div>
<div><label for="duracao">Duração</label><select id="duracao" name="duracao">{dur}</select></div>
<div><label for="sala">Sala *</label><select id="sala" name="sala" data-testid="sala">{salas}</select>{err(errors, "sala")}</div>
<div class="full"><label>Participantes * (ao menos 1)</label><div class="opts">{part}</div>{err(errors, "participantes")}</div>
<div class="full opts"><label><input type="checkbox" id="lembrete" name="lembrete" value="1" checked> Lembrete 15 min antes</label></div>
<div class="full"><button type="submit" id="salvar-agenda" data-testid="salvar-agenda">Agendar</button></div>
</div></form></div><div class="card"><h1>Próximas reuniões</h1><table id="tabela-agenda"><thead><tr><th>Título</th><th>Quando</th><th>Duração</th><th>Sala</th><th>Participantes</th></tr></thead><tbody>{rows}</tbody></table></div></main>''', user, "agenda")

@app.get("/app/agenda")
def agenda_get(req: Request):
    u, r = guard(req)
    return r or agenda_page(u)

@app.post("/app/agenda")
async def agenda_post(req: Request):
    u, r = guard(req)
    if r:
        return r
    form = await req.form()
    v = {k: form.get(k) for k in form.keys()}
    parts = form.getlist("participantes")
    e = {}
    if not (v.get("titulo") or "").strip():
        e["titulo"] = "Informe o título."
    try:
        d = date.fromisoformat(v.get("data", ""))
        if d < date.today():
            e["data"] = "Data no passado."
        elif d.weekday() >= 5:
            e["data"] = "Escolha um dia útil."
    except ValueError:
        e["data"] = "Informe a data."
    try:
        h = datetime.strptime(v.get("hora", ""), "%H:%M").time()
        if not (8 <= h.hour < 18):
            e["hora"] = "Fora do horário comercial (08:00–18:00)."
    except ValueError:
        e["hora"] = "Informe a hora."
    if v.get("sala") not in SALAS:
        e["sala"] = "Sala inválida."
    if not parts:
        e["participantes"] = "Selecione ao menos um participante."
    if e:
        return agenda_page(u, e, v)
    DB["agenda"].append({"titulo": v["titulo"].strip(), "data": v["data"], "hora": v["hora"], "duracao": int(v.get("duracao") or 30), "sala": v["sala"], "participantes": parts})
    return agenda_page(u, ok=f"Reunião “{html.escape(v['titulo'].strip())}” agendada.")

# ---------------- perfil ----------------
def perfil_page(user, errors=None, ok=""):
    errors = errors or {}
    p = DB["perfil"]
    u = USERS[user]
    temas = "".join(f'<option value="{k}" {"selected" if p["tema"] == k else ""}>{t}</option>' for k, t in [("claro", "Claro"), ("escuro", "Escuro"), ("sistema", "Igual ao sistema")])
    idi = "".join(f'<label><input type="radio" name="idioma" value="{k}" id="idioma-{k}" {"checked" if p["idioma"] == k else ""}> {t}</label>' for k, t in [("pt", "Português"), ("en", "English"), ("es", "Español")])
    notif = "".join(f'<label><input type="checkbox" name="notif" value="{k}" id="notif-{k}" {"checked" if k in p["notif"] else ""}> {t}</label>' for k, t in [("email", "E-mail"), ("sms", "SMS"), ("push", "Push")])
    m = f'<div class="msg ok" id="msg-sucesso" role="status">{ok}</div>' if ok else ("<div class='msg err' id='msg-erro' role='alert'>Corrija os campos destacados.</div>" if errors else "")
    return page("Perfil", f'''<main><div class="card"><h1>Meu perfil</h1><p class="sub">Preferências e troca de senha.</p>{m}
<form method="post" action="/app/perfil" id="form-perfil" enctype="multipart/form-data" novalidate><div class="grid">
<div><label for="nome-perfil">Nome</label><input type="text" id="nome-perfil" name="nome" value="{html.escape(u["nome"])}">{err(errors, "nome")}</div>
<div><label for="email-perfil">E-mail</label><input type="email" id="email-perfil" name="email" value="{html.escape(u["email"])}">{err(errors, "email")}</div>
<div><label for="tema">Tema</label><select id="tema" name="tema">{temas}</select></div>
<div><label>Idioma</label><div class="opts">{idi}</div></div>
<div class="full"><label>Notificações</label><div class="opts">{notif}</div></div>
<div class="full"><label for="foto">Foto (PNG ou JPG, até 1 MB)</label><input type="file" id="foto" name="foto" accept="image/png,image/jpeg">{err(errors, "foto")}</div>
<div><label for="senha-atual">Senha atual</label><input type="password" id="senha-atual" name="senha_atual" autocomplete="current-password">{err(errors, "senha_atual")}</div>
<div></div>
<div><label for="nova-senha">Nova senha (8+, maiúscula, número e símbolo)</label><input type="password" id="nova-senha" name="nova_senha" autocomplete="new-password">{err(errors, "nova_senha")}</div>
<div><label for="confirmar-senha">Confirmar nova senha</label><input type="password" id="confirmar-senha" name="confirmar_senha" autocomplete="new-password">{err(errors, "confirmar_senha")}</div>
<div class="full"><button type="submit" id="salvar-perfil" data-testid="salvar-perfil">Salvar perfil</button></div>
</div></form></div></main>''', user, "perfil")

@app.get("/app/perfil")
def perfil_get(req: Request):
    u, r = guard(req)
    return r or perfil_page(u)

@app.post("/app/perfil")
async def perfil_post(req: Request):
    u, r = guard(req)
    if r:
        return r
    form = await req.form()
    e = {}
    nome, email = (form.get("nome") or "").strip(), (form.get("email") or "").strip()
    if len(nome) < 3:
        e["nome"] = "Nome muito curto."
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}", email):
        e["email"] = "E-mail inválido."
    foto = form.get("foto")
    if foto is not None and getattr(foto, "filename", ""):
        data = await foto.read()
        if foto.content_type not in ("image/png", "image/jpeg"):
            e["foto"] = "Envie PNG ou JPG."
        elif len(data) > 1_000_000:
            e["foto"] = "Arquivo maior que 1 MB."
    nova, conf, atual = form.get("nova_senha") or "", form.get("confirmar_senha") or "", form.get("senha_atual") or ""
    if nova or conf or atual:
        if atual != USERS[u]["senha"]:
            e["senha_atual"] = "Senha atual incorreta."
        if not (len(nova) >= 8 and re.search(r"[A-Z]", nova) and re.search(r"\d", nova) and re.search(r"\W", nova)):
            e["nova_senha"] = "Senha fraca."
        if nova != conf:
            e["confirmar_senha"] = "As senhas não conferem."
    if e:
        return perfil_page(u, e)
    USERS[u]["nome"], USERS[u]["email"] = nome, email
    DB["perfil"].update(tema=form.get("tema") or "claro", idioma=form.get("idioma") or "pt", notif=form.getlist("notif"))
    if nova:
        USERS[u]["senha"] = nova
    return perfil_page(u, ok="Perfil atualizado.")

# ---------------- API ----------------
def api_user(req: Request):
    a = req.headers.get("authorization", "")
    return SESSIONS.get(a[7:]) if a.startswith("Bearer ") else current(req)

@app.get("/api/health")
def health():
    return {"status": "ok", "app": "Vendas Demo", "versao": BUILD["versao"]}


@app.post("/api/teste/desbloquear/{usuario}")
def desbloquear(usuario: str):
    """Gancho de teste (só no ambiente de homologação): limpa o bloqueio por tentativas."""
    FAILS.pop(usuario, None)
    return {"usuario": usuario, "desbloqueado": True}


@app.post("/__build/{nome}", include_in_schema=False)
def trocar_build(nome: str):
    """Simula a entrega de uma nova versão: 1.0.0 (com o defeito de desconto) ou 1.0.1 (corrigida)."""
    BUILD.update(versao="1.0.1", desconto_corrigido=True) if nome == "1.0.1" else BUILD.update(versao="1.0.0", desconto_corrigido=False)
    return BUILD

@app.post("/api/login")
async def api_login(req: Request):
    b = await req.json()
    e = _check_login(str(b.get("usuario", "")), str(b.get("senha", "")))
    if e:
        return JSONResponse({"erro": e}, 401 if "bloqueado" not in e else 423)
    tok = secrets.token_urlsafe(24)
    SESSIONS[tok] = b["usuario"]
    return {"token": tok, "usuario": b["usuario"]}

@app.get("/api/clientes")
def api_clientes(req: Request):
    if not api_user(req):
        return JSONResponse({"erro": "não autenticado"}, 401)
    return {"total": len(DB["clientes"]), "itens": DB["clientes"]}

@app.post("/api/clientes")
async def api_cliente_novo(req: Request):
    if not api_user(req):
        return JSONResponse({"erro": "não autenticado"}, 401)
    v = {k: str(x) for k, x in (await req.json()).items()}
    e = validar_cliente(v)
    if e:
        return JSONResponse({"erros": e}, 422)
    return JSONResponse(salvar_cliente(v), 201)

@app.get("/api/pedidos/simular")
def api_simular(req: Request, produto: str, quantidade: int, desconto: int = 0):
    if not api_user(req):
        return JSONResponse({"erro": "não autenticado"}, 401)
    if produto not in PRODUTOS:
        return JSONResponse({"erro": "produto inválido"}, 422)
    return {"produto": produto, "quantidade": quantidade, "desconto": desconto, "total": calc_total(produto, quantidade, desconto)}

if __name__ == "__main__":
    print("Vendas Demo em http://127.0.0.1:8090  (usuário demo / Demo@123)")
    uvicorn.run(app, host="127.0.0.1", port=8090, log_level="warning")
