"""Mini ERP usado como app sob teste na simulação (não faz parte do produto).

Telas: /contas-pagar/novo (cadastro), /contas-pagar/historico (lista)
API:   POST /api/titulos, GET /api/titulos, GET /api/juros?valor=&dias=
Defeitos controláveis (simulam um build novo): POST /__build/{nome} com nome = ok | juros_errado
"""
from __future__ import annotations

from datetime import date
from html import escape

from fastapi import FastAPI, Form
from fastapi.responses import HTMLResponse, JSONResponse

app = FastAPI()
STATE = {"build": "4.2.17", "bug": None, "titulos": []}

PAGE = """<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>{t}</title>
<style>body{{font-family:Segoe UI,Arial;margin:32px}}label{{display:block;margin-top:10px}}.ok{{color:green}}.err{{color:#b00}}</style>
<h1>{t}</h1><p><small>build {b}</small></p>{body}</html>"""


def page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(PAGE.format(t=title, b=STATE["build"], body=body))


FORM = """<form method="post" action="/contas-pagar/novo">
<label for="fornecedor">Fornecedor</label><input id="fornecedor" name="fornecedor">
<label for="valor">Valor</label><input id="valor" name="valor">
<label for="vencimento">Vencimento</label><input id="vencimento" name="vencimento" type="date">
<p><button type="submit" data-testid="salvar-titulo">Salvar título</button></p></form>"""


@app.get("/")
def home():
    return page("ERP Financeiro", '<ul><li><a href="/contas-pagar/novo">Novo título</a></li>'
                '<li><a href="/contas-pagar/historico">Histórico de títulos</a></li></ul>')


@app.get("/contas-pagar/novo")
def novo():
    return page("Novo título a pagar", FORM)


@app.post("/contas-pagar/novo")
def salvar(fornecedor: str = Form(""), valor: str = Form(""), vencimento: str = Form("")):
    try:
        venc = date.fromisoformat(vencimento)
    except ValueError:
        return page("Novo título a pagar", '<p class="err">Vencimento inválido</p>' + FORM)
    if venc < date.today():
        return page("Novo título a pagar", '<p class="err">Vencimento não pode ser anterior a hoje</p>' + FORM)
    STATE["titulos"].append({"fornecedor": fornecedor, "valor": valor, "vencimento": vencimento})
    return page("Novo título a pagar", f'<p class="ok">Título salvo: {escape(fornecedor)}</p>' + FORM)


@app.get("/contas-pagar/historico")
def historico():
    rows = "".join(f"<tr><td>{escape(t['fornecedor'])}</td><td>{escape(t['valor'])}</td><td>{t['vencimento']}</td></tr>"
                   for t in STATE["titulos"])
    # Defeito real proposital: a regra RN-31 exige "Centro de custo" no histórico, e a tela não mostra.
    return page("Histórico de títulos", f"<table><tr><th>Fornecedor</th><th>Valor</th><th>Vencimento</th></tr>{rows}</table>"
                '<p><button onclick="this.textContent=\'Relatório enviado\'">Enviar relatório</button></p>')


ACESSO = """<form method="post" action="{action}"><label for="usuario">Usuário</label><input id="usuario" name="usuario">
<div class="h-captcha" data-sitekey="{key}"></div><p><button type="submit">Entrar</button></p></form>"""


@app.get("/acesso")
def acesso():   # hCaptcha com a chave de TESTE oficial (sempre passa) — como deve ser em homologação
    return page("Acesso", ACESSO.format(action="/acesso", key="10000000-ffff-ffff-ffff-000000000001"))


@app.get("/acesso-real")
def acesso_real():   # simulação de ambiente com chave real: o teste deve pausar e pedir uma pessoa
    return page("Acesso", ACESSO.format(action="/acesso", key="a1b2c3d4-real-site-key-0000"))


@app.post("/acesso")
def acesso_post(usuario: str = Form("")):
    return page("Acesso", f'<p class="ok">Acesso liberado para {escape(usuario)}</p>')


@app.get("/api/titulos")
def listar():
    return STATE["titulos"]


@app.post("/api/titulos", status_code=201)
def criar(body: dict):
    if date.fromisoformat(body["vencimento"]) < date.today():
        return JSONResponse({"erro": "Vencimento não pode ser anterior a hoje"}, status_code=422)
    STATE["titulos"].append(body)
    return body


@app.get("/api/juros")
def juros(valor: float, dias: int):
    taxa = 0.0005 if STATE["bug"] == "juros_errado" else 0.00033
    return {"valor": valor, "dias": dias, "juros": round(valor * taxa * dias, 2)}


@app.post("/__build/{nome}")
def build(nome: str):
    STATE["bug"] = None if nome == "ok" else nome
    STATE["build"] = "4.2.18" if nome != "ok" else "4.2.17"
    return STATE
