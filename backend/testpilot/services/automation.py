"""Pacote de automação Python completo e independente para cada plano.

O zip do código gerado roda sozinho (sem o Provixa.IA instalado), seguindo um padrão de automação em Python:

    README.md                  como instalar, configurar e executar; o que cada pasta contém
    executar.py                ponto de entrada (linha de comando): ambiente, credenciais, filtros, relatório
    pytest.ini · conftest.py   configuração do pytest; o kit embutido em lib/ é usado fora do Provixa.IA
    config/ambiente.exemplo.env  URL e controles (relógio, semente); credenciais NUNCA ficam em arquivo
    dados/massa.xlsx           planilha de casos simulados (10 linhas por teste orientado a dados) + dicionário
    dados/<caso>.csv           a mesma massa em texto (diff/revisão)
    anexos/                    imagens e documentos que os testes enviam (das fontes ou fictícios, marcados FAKE)
    fontes/                    cópia das fontes usadas para gerar plano e massa (rastreabilidade)
    tests/                     um arquivo por caso do plano (+ _massa.py, leitor da planilha)
    lib/testpilot_kit/         kit de execução (Playwright) embutido
    objects.json · ancoras/    mapa de objetos e recortes de imagem (localizador de último recurso)
    relatorios/                saída de cada execução: resumo.html/json, junit.xml, evidências por caso/linha

Massa (valores de cada linha) — sem inventar o que precisa existir no app:
  1. linha 1 = exatamente os valores do plano;
  2. valores do mesmo formato que as FONTES listam junto do valor do plano (ex.: a lista de placas cadastradas) ou
     que a TELA do app mostra na descrição/dica do campo (mapeamento);
  3. campos de dado pessoal/livre (nome, telefone, e-mail, CPF, data passada, descrição): gerados válidos, marcados;
  4. o resto (consultas a cadastro, códigos, opções): mantém o valor do plano — variar sem fonte daria falso defeito.
  O dicionário da planilha diz, coluna a coluna, de onde veio cada valor.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import random
import re
import shutil
from datetime import datetime
from pathlib import Path

from testpilot.services import testdata as td

N_DEFAULT = 10
FREE_VARY = {"nome", "primeiro_nome", "sobrenome", "telefone", "email", "cpf", "cnpj", "data_ocorrido", "datahora",
             "nascimento", "hora", "texto"}
SELECTOR = re.compile(r"^(css=|xpath=|#|\.|\[|//)")


def col_name(label: str, used: set[str]) -> str:
    base = label
    m = re.match(r"^(?:css=)?#([\w-]+)$", label.strip())
    if m:
        base = m.group(1)
    base = re.sub(r"([a-z])([A-Z])", r"\1_\2", base)
    import unicodedata
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")[:40] or "campo"
    if base[0].isdigit():
        base = "c_" + base
    name, i = base, 2
    while name in used:
        name, i = f"{base}_{i}", i + 1
    used.add(name)
    return name


def shape_rx(value: str) -> re.Pattern | None:
    """Regex do 'formato' do valor do plano: BRA2E19 → [A-Z]{3}\\d[A-Z]\\d{2}. Só para códigos (com dígitos)."""
    v = value.strip()
    if not (3 <= len(v) <= 24) or not re.search(r"\d", v) or " " in v:
        return None
    out = ""
    for ch in v:
        out += r"\d" if ch.isdigit() else "[A-Z]" if ch.isupper() else "[a-z]" if ch.islower() else re.escape(ch)
    return re.compile(r"(?<![\w-])" + out + r"(?![\w-])")


def source_values(literal: str, label: str, texts: list[tuple[str, str]], hints: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Valores do mesmo formato que o literal, onde a fonte/tela os lista: na mesma linha do valor do plano (lista de
    exemplos/cadastro) ou na dica do próprio campo. Devolve [(valor, origem)] sem repetir, o literal primeiro."""
    rx = shape_rx(literal)
    if not rx:
        return []
    found: list[tuple[str, str]] = [(literal, "plano")]
    seen = {literal}
    for origin, text in hints:                      # o que o app mostra no campo vale mais
        for m in rx.finditer(text or ""):
            if m.group(0) not in seen:
                seen.add(m.group(0))
                found.append((m.group(0), origin))
    for origin, text in texts:
        for line in (text or "").splitlines():
            if literal not in line:
                continue
            for m in rx.finditer(line):
                if m.group(0) not in seen:
                    seen.add(m.group(0))
                    found.append((m.group(0), origin))
    return found if len(found) > 1 else []


def _keep_format(v: str, original: str, key: str) -> str:
    if key in ("cpf", "cnpj", "cep", "telefone") and original and not re.search(r"\D", original):
        return re.sub(r"\D", "", v)
    return v


def build_dataset(case: dict, n: int, texts: list[tuple[str, str]], hints_for, seed: int) -> dict:
    """Colunas + linhas + dicionário para um caso orientado a dados.
    Retorna {"columns": [...], "rows": [{col: valor}], "dictionary": [...], "subst": {step_ord: {arg_idx: col}}}."""
    used: set[str] = set()
    columns: list[dict] = []
    subst: dict[int, dict[int, str]] = {}
    literal_col: dict[str, str] = {}
    for st in case["steps"]:
        p = st.get("parsed")
        if not p:
            continue
        a = p["args"]
        if p["kind"] in ("fill", "select") and len(a) > 1 and a[1] and "{{" not in a[1]:
            if td.NEVER.search(a[0]) or re.search(r"otp|2fa|c[oó]digo", a[0], re.I):
                continue     # credencial e código de verificação nunca viram massa
            c = col_name(a[0], used)
            columns.append({"col": c, "label": a[0], "kind": p["kind"], "literal": a[1]})
            subst.setdefault(st["ord"], {})[1] = c
            literal_col.setdefault(a[1], c)
        elif p["kind"] == "upload" and a[0]:
            c = col_name("arquivo_" + re.sub(r"^#|^css=", "", a[1] or "anexo"), used)
            columns.append({"col": c, "label": a[1], "kind": "upload", "literal": a[0]})
            subst.setdefault(st["ord"], {})[0] = c
    # oráculos que repetem um valor preenchido passam a seguir a coluna (a revisão mostra a placa digitada)
    for st in case["steps"]:
        p = st.get("parsed")
        if not p:
            continue
        a = p["args"]
        idx = 0 if p["kind"] in ("expect_text", "expect_absent") else 1 if p["kind"] == "expect_field" and len(a) > 1 else None
        if idx is None or not a[idx]:
            continue
        if a[idx] in literal_col:
            subst.setdefault(st["ord"], {})[idx] = literal_col[a[idx]]
            continue
        # "Cadastro concluído para Ana Lima": o texto esperado contém o valor preenchido → só esse trecho segue a coluna
        tpl = a[idx]
        for lit in sorted(literal_col, key=len, reverse=True):
            if len(lit) >= 4 and lit in tpl and not SELECTOR.match(lit):
                tpl = tpl.replace(lit, "{{" + literal_col[lit] + "}}")
        if tpl != a[idx]:
            subst.setdefault(st["ord"], {})[idx] = tpl
    rng = random.Random(seed)
    people = td.records(n, seed)
    rows = [{} for _ in range(n)]
    dictionary = []
    for col in columns:
        lit, label = col["literal"], col["label"]
        key = td.key_for(label) if col["kind"] != "upload" else "arquivo"
        vals: list[str]
        if col["kind"] == "upload":
            vals, origin = [lit] * n, "anexo do plano (arquivo em anexos/)"
        else:
            src = source_values(lit, label, texts, hints_for(label))
            if src:
                vals = [src[i % len(src)][0] for i in range(n)]
                origins = sorted({o for _, o in src if o != "plano"})
                origin = "fontes: " + "; ".join(origins) + (f" ({len(src)} valores, repetidos em ciclo)" if len(src) < n else "")
            elif col["kind"] == "fill" and key in FREE_VARY and not SELECTOR.match(lit or "") and key != "texto" or \
                    (key == "texto" and td.FREE_TEXT.search(label.replace("-", " ").replace("_", " "))):
                vals = [lit]
                for i in range(1, n):
                    if key == "texto":
                        vals.append(f"{td.MARK} {people[i]['evento']} — caso simulado {i + 1:02d}")
                    else:
                        vals.append(_keep_format(people[i].get(key) or lit, lit, key))
                origin = f"gerado (dado sintético válido: {key})"
            else:
                vals = [lit] * n
                origin = "plano (sem fonte para variar: consulta/código/opção — variar inventando daria falso defeito)"
        for i in range(n):
            rows[i][col["col"]] = vals[i]
        dictionary.append({"coluna": col["col"], "campo": label, "acao": col["kind"], "valor_do_plano": lit, "origem": origin,
                           "tipo": key or "-"})
    _ = rng
    return {"columns": columns, "rows": rows, "dictionary": dictionary, "subst": subst}


# ---------------- anexos fictícios ----------------
def fake_image(name: str, w: int = 1024, h: int = 768) -> bytes:
    from PIL import Image, ImageDraw
    seed = int(hashlib.sha256(name.encode()).hexdigest()[:6], 16)
    img = Image.new("RGB", (w, h), ((seed >> 16) % 120 + 90, (seed >> 8) % 120 + 90, seed % 120 + 90))
    d = ImageDraw.Draw(img)
    for i in range(0, w, 64):
        d.line([(i, 0), (i + h // 2, h)], fill=(235, 235, 235), width=2)
    d.rectangle([40, h // 2 - 90, w - 40, h // 2 + 90], fill=(255, 255, 255), outline=(200, 30, 30), width=6)
    d.text((70, h // 2 - 60), "IMAGEM FICTICIA (FAKE) - SOMENTE PARA TESTE", fill=(200, 30, 30))
    d.text((70, h // 2 - 20), f"Arquivo: {name}", fill=(20, 20, 20))
    d.text((70, h // 2 + 20), "Gerada pelo Provixa.IA porque as fontes nao traziam este anexo.", fill=(20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, "PNG" if name.lower().endswith(".png") else "JPEG", quality=85)
    return buf.getvalue()


def fake_pdf(name: str) -> bytes:
    """PDF mínimo válido (1 página, texto) sem dependências."""
    lines = ["DOCUMENTO FICTICIO (FAKE) - SOMENTE PARA TESTE", f"Arquivo: {name}",
             "Gerado pelo Provixa.IA porque as fontes nao traziam este documento.", "Sem valor legal."]
    text = "BT /F1 16 Tf 60 760 Td " + " ".join(f"({ln.replace('(', '[').replace(')', ']')}) Tj 0 -28 Td" for ln in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(text)} >>\nstream\n{text}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def fake_file(name: str) -> bytes:
    low = name.lower()
    if low.endswith((".jpg", ".jpeg", ".png")):
        return fake_image(name)
    if low.endswith(".pdf"):
        return fake_pdf(name)
    if low.endswith(".docx"):
        import docx
        d = docx.Document()
        d.add_heading("DOCUMENTO FICTÍCIO (FAKE) — SOMENTE PARA TESTE", 1)
        d.add_paragraph(f"Arquivo: {name}. Gerado pelo Provixa.IA porque as fontes não traziam este documento.")
        buf = io.BytesIO()
        d.save(buf)
        return buf.getvalue()
    return f"ARQUIVO FICTÍCIO (FAKE) — {name} — gerado pelo Provixa.IA para teste.\n".encode("utf-8")


def kit_dir() -> Path | None:
    import testpilot
    here = Path(testpilot.__file__).resolve().parent        # .../backend/testpilot
    for cand in (here.parents[1] / "runner" / "testpilot_kit", here.parents[0] / "runner" / "testpilot_kit"):
        if (cand / "__init__.py").exists():
            return cand
    return None


def write_xlsx(path: Path, datasets: dict[str, dict], plan_name: str) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    info = wb.active
    info.title = "LEIA-ME"
    info.append([f"Massa de teste · {plan_name}"])
    info["A1"].font = Font(bold=True, size=14)
    info.append(["Cada aba é um teste orientado a dados; cada linha, um caso simulado. A linha 1 é o valor escrito no plano."])
    info.append(["A aba 'dicionario' diz de onde veio cada coluna (plano, fontes, tela do app ou dado sintético)."])
    info.append(["Textos com [MASSA PROVIXA] e anexos FAKE são fictícios: identifique e remova estes registros no ambiente."])
    info.column_dimensions["A"].width = 120
    head = PatternFill("solid", fgColor="DDE7FF")
    dic = wb.create_sheet("dicionario")
    dic.append(["caso", "coluna", "campo no app", "ação", "valor do plano", "origem dos valores", "tipo"])
    for code, ds in datasets.items():
        ws = wb.create_sheet(code[:31])
        cols = ["linha"] + [c["col"] for c in ds["columns"]]
        ws.append(cols)
        for i, r in enumerate(ds["rows"], 1):
            ws.append([i] + [r.get(c) for c in cols[1:]])
        for cell in ws[1]:
            cell.font, cell.fill = Font(bold=True), head
        for i, c in enumerate(cols, 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = max(12, min(48, len(c) + 6))
        ws.freeze_panes = "B2"
        for d in ds["dictionary"]:
            dic.append([code, d["coluna"], d["campo"], d["acao"], d["valor_do_plano"], d["origem"], d["tipo"]])
    for cell in dic[1]:
        cell.font, cell.fill = Font(bold=True), head
    for col, w in zip("ABCDEFG", (10, 26, 34, 10, 30, 80, 14)):
        dic.column_dimensions[col].width = w
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def csv_text(ds: dict) -> str:
    buf = io.StringIO()
    cols = ["linha"] + [c["col"] for c in ds["columns"]]
    w = csv.writer(buf, delimiter=";", lineterminator="\n")
    w.writerow(cols)
    for i, r in enumerate(ds["rows"], 1):
        w.writerow([i] + [r.get(c) for c in cols[1:]])
    return buf.getvalue()


MASSA_PY = '''"""Leitor da planilha de massa (dados/massa.xlsx; sem openpyxl, usa dados/<caso>.csv).
Filtre linhas com a variável TP_LINHAS (ex.: "1-3,7") ou executar.py --linhas 1-3,7."""
import csv
import os
from pathlib import Path

DADOS = Path(__file__).resolve().parent.parent / "dados"


def _wanted(n):
    spec = (os.environ.get("TP_LINHAS") or "").strip()
    if not spec:
        return True
    for part in spec.split(","):
        a, _, b = part.strip().partition("-")
        if a.isdigit() and (n == int(a) if not b else int(a) <= n <= int(b or a)):
            return True
    return False


def massa(caso):
    rows = []
    try:
        from openpyxl import load_workbook
        ws = load_workbook(DADOS / "massa.xlsx", read_only=True, data_only=True)[caso[:31]]
        it = ws.iter_rows(values_only=True)
        head = [str(h) for h in next(it)]
        for r in it:
            if r and r[0] is not None:
                rows.append(dict(zip(head, ["" if v is None else v for v in r])))
    except ImportError:
        with (DADOS / f"{caso}.csv").open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f, delimiter=";"))
    out = []
    for r in rows:
        n = int(r.pop("linha"))
        if _wanted(n):
            out.append({"_linha": n, **{k: ("" if v is None else str(v)) for k, v in r.items()}})
    return out
'''

CONFTEST = '''# Gerado pelo Provixa.IA.
# Dentro do Provixa.IA o runner usa o kit instalado na máquina; fora dele (executar.py, TP_STANDALONE=1)
# o kit embutido em lib/ é usado — o pacote roda sozinho.
import os
import sys
from pathlib import Path

_LIB = Path(__file__).resolve().parent / "lib"
if os.environ.get("TP_STANDALONE") == "1":
    sys.path.insert(0, str(_LIB))
else:
    try:
        import testpilot_kit  # noqa: F401
    except ImportError:
        sys.path.insert(0, str(_LIB))

pytest_plugins = ["testpilot_kit.pytest_plugin"]
'''

PYTEST_INI = '''[pytest]
testpaths = tests
addopts = -p no:cacheprovider
markers =
    tp_case(code, title, reqs, rows): caso do plano Provixa.IA
'''


def executar_py(meta: dict) -> str:
    return '''#!/usr/bin/env python
"""Executa os testes deste pacote fora do Provixa.IA e gera o relatório em relatorios/<data-hora>/.

    python executar.py                         todos os casos, todas as linhas da massa
    python executar.py --casos CT-020          só um caso (vários: CT-001,CT-020)
    python executar.py --linhas 1-3            só as linhas 1 a 3 das planilhas
    python executar.py --visivel               mostra o navegador
    python executar.py --verificar             só confere o pacote (planilha, anexos, coleta dos testes), sem abrir o app

Configuração: config/ambiente.env (copie de config/ambiente.exemplo.env) ou variáveis de ambiente.
Credenciais: TP_CRED_USER / TP_CRED_PASS no ambiente, ou digitadas na hora (nunca gravadas em arquivo).
"""
import argparse
import getpass
import html
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
META = json.loads((ROOT / "plan.json").read_text(encoding="utf-8"))


def load_env_file(p):
    if not p.exists():
        return
    for ln in p.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#") and "=" in ln:
            k, v = ln.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def check_package():
    """Confere o que o pacote precisa para rodar o que o plano propõe."""
    probs = []
    for case in META.get("cases", []):
        f = ROOT / case["file"]
        if not f.exists():
            probs.append(f"{case['code']}: arquivo {case['file']} não existe")
        for a in case.get("attachments", []):
            if not (ROOT / "anexos" / a).exists():
                probs.append(f"{case['code']}: anexo anexos/{a} não existe")
        if case.get("rows"):
            sys.path.insert(0, str(ROOT / "tests"))
            from _massa import massa
            keep = os.environ.pop("TP_LINHAS", None)      # confere a planilha inteira; o filtro volta logo depois
            try:
                rows = massa(case["code"])
            finally:
                if keep is not None:
                    os.environ["TP_LINHAS"] = keep
            if len(rows) != case["rows"]:
                probs.append(f"{case['code']}: planilha tem {len(rows)} linha(s), o plano pede {case['rows']}")
            for col in case.get("columns", []):
                if rows and col not in rows[0]:
                    probs.append(f"{case['code']}: coluna {col} ausente na planilha")
    env = {k: v for k, v in os.environ.items() if k != "TP_LINHAS"}
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q"], cwd=ROOT, capture_output=True, text=True,
                       env=dict(env, TP_STANDALONE="1"))
    collected = sum(1 for ln in r.stdout.splitlines() if "::" in ln)
    expected = sum(case.get("rows") or 1 for case in META.get("cases", []))
    if r.returncode != 0 or collected != expected:
        probs.append(f"pytest coletou {collected} teste(s), esperado {expected}: {r.stdout[-800:]}{r.stderr[-400:]}")
    return probs, collected


def report(out, rc):
    events = []
    ef = out / "events.jsonl"
    if ef.exists():
        for ln in ef.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                events.append(json.loads(ln))
            except ValueError:
                pass
    steps = [e for e in events if e.get("type") == "step"]
    results = [e for e in events if e.get("type") == "case_result"]
    data = {"plano": META["plan"], "versao": META["version"], "base_url": os.environ.get("TP_BASE_URL"),
            "inicio": out.name, "codigo_saida": rc, "resultados": results, "passos": steps}
    (out / "resumo.json").write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    def link(s):
        if not s.get("screenshot"):
            return ""
        try:
            rel = os.path.relpath(s["screenshot"], out)
        except ValueError:
            rel = s["screenshot"]
        return '<a href="' + html.escape(rel) + '">tela</a>'

    rows = "".join(
        f"<tr class={html.escape(s.get('status', ''))}><td>{s.get('ord')}</td><td>{html.escape(s.get('name', ''))}</td>"
        f"<td>{html.escape(s.get('status', ''))}</td><td>{s.get('duration_ms', 0)} ms</td>"
        f"<td>{html.escape((s.get('message') or '')[:400])}</td><td>{link(s)}</td></tr>"
        for s in steps)
    res = "".join(f"<li><b>{html.escape(str(r.get('case_code') or ''))}</b> {html.escape(r.get('status', ''))} — "
                  f"{html.escape((r.get('message') or '')[:600])}</li>" for r in results)
    (out / "resumo.html").write_text(
        "<!doctype html><meta charset=utf-8><title>Resumo</title><style>body{font:14px system-ui;margin:24px}"
        "td,th{border-bottom:1px solid #ddd;padding:4px 8px;text-align:left;vertical-align:top}.failed{background:#fde8e8}"
        ".passed{background:#eefaf0}.skipped{background:#fff8e1}</style>"
        f"<h1>{html.escape(META['plan'])} · {html.escape(META['version'])}</h1><p>App: {html.escape(os.environ.get('TP_BASE_URL', ''))}"
        f" · início {html.escape(out.name)} · código de saída {rc}</p><h2>Resultado por caso</h2><ul>{res}</ul>"
        f"<h2>Passos</h2><table><tr><th>#</th><th>passo</th><th>status</th><th>tempo</th><th>mensagem</th><th>evidência</th></tr>{rows}</table>",
        encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Executa o plano " + META["plan"])
    ap.add_argument("--base-url", help="endereço do app (padrão: config ou plan.json)")
    ap.add_argument("--casos", help="códigos dos casos, separados por vírgula")
    ap.add_argument("--linhas", help="linhas da massa, ex.: 1-3,7")
    ap.add_argument("--visivel", action="store_true", help="mostra o navegador")
    ap.add_argument("--humano", action="store_true", help="digita e clica como uma pessoa (mais lento)")
    ap.add_argument("--windows", action="store_true",
                    help="usa o mouse e o teclado REAIS do Windows (para apps em que o Playwright não serve); "
                         "não mexa no mouse durante o teste: o teste para se você mexer")
    ap.add_argument("--verificar", action="store_true", help="só confere o pacote, sem abrir o app")
    ap.add_argument("--sem-perguntas", action="store_true", help="não pergunta credenciais (falha o passo que precisar)")
    a = ap.parse_args()
    load_env_file(ROOT / "config" / "ambiente.env")
    os.environ["TP_STANDALONE"] = "1"
    os.environ.setdefault("TP_BASE_URL", META.get("base_url") or "")
    if a.base_url:
        os.environ["TP_BASE_URL"] = a.base_url
    for k, v in (META.get("controls") or {}).items():     # relógio/semente/fuso/tela do projeto: execução repetível
        os.environ.setdefault(k, str(v))
    if a.linhas:
        os.environ["TP_LINHAS"] = a.linhas
    probs, collected = check_package()
    if probs:
        print("Pacote com problema:")
        for p in probs:
            print("  -", p)
        return 2
    print(f"Pacote conferido: {collected} teste(s) coletado(s).")
    if a.verificar:
        return 0
    if META.get("uses_credentials") and not os.environ.get("TP_CRED_USER") and not a.sem_perguntas:
        os.environ["TP_CRED_USER"] = input("Usuário do app: ")
        os.environ["TP_CRED_PASS"] = getpass.getpass("Senha do app (não é gravada): ")
    out = ROOT / "relatorios" / time.strftime("%Y-%m-%d_%H-%M-%S")
    out.mkdir(parents=True, exist_ok=True)
    os.environ.update(TP_EVENTS_FILE=str(out / "events.jsonl"), TP_EVIDENCE_DIR=str(out / "evidencias"),
                      TP_OBJECTS=str(ROOT / "objects.json"), TP_HEADLESS="0" if a.visivel else "1",
                      TP_INPUT_MODE="os" if a.windows else "human" if a.humano else os.environ.get("TP_INPUT_MODE", "fast"))
    args = [sys.executable, "-m", "pytest", "-q", "--no-header", "-rN", f"--junitxml={out / 'junit.xml'}"]
    if a.casos:
        files = [c["file"] for c in META["cases"] if c["code"] in {x.strip().upper() for x in a.casos.split(",")}]
        if not files:
            print("Nenhum caso com esses códigos.")
            return 2
        args += files
    rc = subprocess.call(args, cwd=ROOT)
    report(out, rc)
    print(f"Relatório: {out / 'resumo.html'}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
'''


def readme(meta: dict, datasets: dict, attachments: dict, sources: list[dict]) -> str:
    lines = [f"# {meta['plan']} · {meta['version']}", "",
             "Pacote de automação gerado pelo Provixa.IA a partir do plano aprovado. Roda sozinho, sem o Provixa.IA.", "",
             "## Instalar (uma vez)", "", "```", "python -m venv .venv", ".venv\\Scripts\\activate      (Linux/macOS: source .venv/bin/activate)",
             "pip install -r requirements.txt",
             "python -m playwright install chromium   (dispensável se a máquina tem Chrome ou Edge e você usar TP_BROWSER_CHANNEL=msedge)",
             "```", "", "## Configurar", "",
             "Copie `config/ambiente.exemplo.env` para `config/ambiente.env` e ajuste a URL. Credenciais não ficam em arquivo: "
             "use as variáveis `TP_CRED_USER`/`TP_CRED_PASS` ou digite quando o executar.py pedir.", "",
             "## Executar", "", "```", "python executar.py --verificar        confere o pacote sem abrir o app",
             "python executar.py                    roda tudo e gera relatorios/<data-hora>/resumo.html",
             "python executar.py --casos CT-020 --linhas 1-3 --visivel", "```", "",
             "Também roda direto pelo pytest (`TP_STANDALONE=1 pytest`).", "",
             "## Estrutura", "",
             "| Pasta/arquivo | Conteúdo |", "|---|---|",
             "| `tests/` | um arquivo por caso do plano; `_massa.py` lê a planilha |",
             "| `dados/massa.xlsx` | casos simulados (uma aba por teste orientado a dados) e o dicionário de origem dos valores |",
             "| `dados/*.csv` | a mesma massa em texto |",
             "| `anexos/` | arquivos que os testes enviam |",
             "| `fontes/` | cópia das fontes usadas para gerar o plano e a massa |",
             "| `lib/testpilot_kit/` | kit de execução embutido (Playwright) |",
             "| `config/` | ambiente e controles de repetibilidade |",
             "| `objects.json`, `ancoras/` | mapa de objetos do app e recortes de imagem |",
             "| `relatorios/` | saída das execuções |", ""]
    if datasets:
        lines += ["## Testes orientados a dados", ""]
        for code, ds in datasets.items():
            lines += [f"### {code} — {len(ds['rows'])} casos simulados", "", "| Coluna | Campo | Origem dos valores |", "|---|---|---|"]
            lines += [f"| `{d['coluna']}` | {d['campo']} | {d['origem']} |" for d in ds["dictionary"]]
            lines.append("")
    if attachments:
        lines += ["## Anexos", "", "| Arquivo | Origem |", "|---|---|"]
        lines += [f"| `anexos/{n}` | {o} |" for n, o in sorted(attachments.items())]
        lines += ["", "Arquivos marcados FAKE são fictícios, gerados porque as fontes não traziam o anexo. Troque por reais em anexos/ "
                  "se quiser (mesmo nome).", ""]
    if sources:
        lines += ["## Fontes", ""] + [f"- {s['title']} ({s['kind']})" + (" — copiada em fontes/" if s.get("copied") else "") for s in sources] + [""]
    lines += ["## Repetibilidade", "", "Se o projeto define relógio e semente do Math.random (Projeto → Navegador → Repetibilidade), "
              "eles vão em `plan.json` e valem aqui também: a mesma execução gera os mesmos protocolos e sorteios.", ""]
    return "\n".join(lines)


async def build_package(conn, v: dict, case_files: dict[str, str], base: Path, render) -> tuple[dict[str, str], list[str], dict]:
    """Arquivos de texto e binários do pacote completo. `render(case, subst)` gera o teste de um caso."""
    pid = v["project_id"]
    texts = [(r["title"], r["content"]) for r in await conn.fetch(
        "SELECT s.title, c.content FROM kb.chunks c JOIN kb.sources s ON s.id=c.source_id "
        "WHERE c.project_id=$1 AND NOT coalesce(s.generated,false) ORDER BY s.id, c.ord", pid)]
    objs = await conn.fetch("SELECT o.label, o.attributes, s.name screen FROM map.objects o JOIN map.screens s ON s.id=o.screen_id "
                            "WHERE o.project_id=$1", pid)

    def hints_for(label: str) -> list[tuple[str, str]]:
        lab = label.lower().lstrip("#").removeprefix("css=#")
        out = []
        for o in objs:
            at = o["attributes"] or {}
            if isinstance(at, str):
                at = json.loads(at)
            if lab and (lab == (o["label"] or "").lower() or lab == str(at.get("id") or "").lower() or lab == str(at.get("name") or "").lower()):
                txt = " ".join(x for x in (at.get("hint"), at.get("placeholder")) if x)
                if txt:
                    out.append((f"tela do app: {o['screen']} · campo {o['label']}", txt))
        return out

    files: dict[str, str] = {}
    binaries: dict[str, bytes] = {}
    datasets: dict[str, dict] = {}
    attachments: dict[str, str] = {}
    meta_cases = []
    src_files = await conn.fetch("SELECT id, kind, title, file_path, mime, coalesce(confidential,false) confidential FROM kb.sources "
                                 "WHERE project_id=$1 AND status='ready' AND NOT coalesce(generated,false) ORDER BY id", pid)
    by_name = {}
    for s in src_files:
        if s["file_path"]:
            by_name[Path(s["file_path"]).name.split("_", 1)[-1].lower()] = s
            by_name[Path(s["file_path"]).name.lower()] = s
    uses_creds = False
    att_src_ids: set[int] = set()
    for s in v["suites"]:
        for c in s["cases"]:
            n = int((c.get("test_data") or {}).get("planilha") or 0)
            subst = {}
            if n:
                ds = build_dataset(c, n, texts, hints_for, seed=int(hashlib.sha256((v["plan_name"] + c["code"]).encode()).hexdigest()[:8], 16))
                datasets[c["code"]] = ds
                subst = ds["subst"]
                files[f"dados/{c['code']}.csv"] = csv_text(ds)
            atts = []
            for st in c["steps"]:
                p = st.get("parsed")
                if p and p["kind"] in ("upload", "probe_upload") and p["args"][0]:
                    name = Path(p["args"][0]).name
                    atts.append(name)
                    if name in attachments:
                        continue
                    src = by_name.get(name.lower())
                    if src and not src["confidential"] and Path(src["file_path"]).exists():
                        binaries[f"anexos/{name}"] = Path(src["file_path"]).read_bytes()
                        attachments[name] = f"fonte enviada: {src['title']}"
                        att_src_ids.add(src["id"])
                    else:
                        binaries[f"anexos/{name}"] = fake_file(name)
                        attachments[name] = "FAKE — gerado pelo Provixa.IA (as fontes não traziam este anexo)"
                if "{{usuario}}" in st["action"] or "{{senha}}" in st["action"]:
                    uses_creds = True
            fn = f"tests/test_{re.sub(r'[^a-z0-9]+', '_', c['code'].lower()).strip('_')}.py"
            files[fn] = render(c, subst, n)
            case_files[fn] = c["code"]
            meta_cases.append({"code": c["code"], "title": c["title"], "file": fn, "rows": n or None, "attachments": sorted(set(atts)),
                               "columns": [x["col"] for x in datasets[c["code"]]["columns"]] if n else [],
                               "steps": len(c["steps"]), "exec_mode": c["exec_mode"]})
    if datasets:
        tmp = base / "dados" / "massa.xlsx"
        write_xlsx(tmp, datasets, v["plan_name"])
        binaries["dados/massa.xlsx"] = tmp.read_bytes()
    files["tests/_massa.py"] = MASSA_PY
    # fontes: copia só as que geraram o plano e as que deram valores à massa (até 25 MB); confidenciais nunca saem no zip
    used_titles = {o.split(": ", 1)[-1] for ds in datasets.values() for d in ds["dictionary"]
                   for o in re.split(r";\s*", d["origem"].removeprefix("fontes: ").split(" (")[0])} if datasets else set()
    plan_srcs = set(v.get("source_ids") or [])
    copied, total, sources_meta = {}, 0, []
    for s in src_files:
        fp = Path(s["file_path"]) if s["file_path"] else None
        item = {"title": s["title"], "kind": s["kind"]}
        wanted = s["id"] in plan_srcs or s["title"] in used_titles
        if s["id"] in att_src_ids and not s["confidential"]:
            item["note"] = "usada como anexo dos testes (em anexos/)"
            wanted = False
        elif s["confidential"]:
            item["note"] = "confidencial — não copiada"
        elif not wanted:
            item["note"] = "fonte do projeto, não usada por este plano — não copiada"
        if wanted and not s["confidential"] and fp and fp.exists() and total + fp.stat().st_size <= 25_000_000:
            name = re.sub(r"[^\w.\- ]+", "_", fp.name)
            binaries[f"fontes/{name}"] = fp.read_bytes()
            total += fp.stat().st_size
            item["copied"] = True
            copied[name] = s["title"]
        sources_meta.append(item)
    files["fontes/INDICE.md"] = "# Fontes usadas\n\n" + "\n".join(
        f"- {s['title']} ({s['kind']})" + (" — copiada" if s.get("copied") else f" — {s.get('note') or 'não copiada (tamanho)'}")
        for s in sources_meta) + "\n"
    controls = {}
    prof = await conn.fetchval("SELECT profile FROM core.projects WHERE id=$1", pid) or {}
    if isinstance(prof, str):
        prof = json.loads(prof)
    for k, var in (("clock", "TP_CLOCK"), ("random_seed", "TP_RANDOM_SEED"), ("timezone", "TP_TIMEZONE"), ("viewport", "TP_VIEWPORT")):
        val = (prof.get("browser") or {}).get(k)
        if val not in (None, ""):
            controls[var] = val
    base_url = await conn.fetchval("SELECT base_url FROM core.environments WHERE project_id=$1 ORDER BY id LIMIT 1", pid)
    meta = {"plan": v["plan_name"], "version": v["label"], "base_url": base_url, "controls": controls, "cases": meta_cases,
            "uses_credentials": uses_creds, "generated_at": datetime.now().isoformat(timespec="seconds"),
            "attachments": attachments, "datasets": {k: {"rows": len(d["rows"]), "dictionary": d["dictionary"]} for k, d in datasets.items()}}
    files["plan.json"] = json.dumps(meta, ensure_ascii=False, indent=1)
    files["executar.py"] = executar_py(meta)
    files["conftest.py"] = CONFTEST
    files["pytest.ini"] = PYTEST_INI
    files["requirements.txt"] = "pytest>=8\nplaywright>=1.40\nhttpx>=0.27\nopenpyxl>=3.1\nPillow>=10\n"
    files["config/ambiente.exemplo.env"] = (
        "# Copie para ambiente.env. NÃO coloque senha aqui: use TP_CRED_USER/TP_CRED_PASS no ambiente ou digite na hora.\n"
        f"TP_BASE_URL={base_url or 'https://seu-app'}\n"
        "# navegador: deixe vazio para o Chromium do Playwright; msedge ou chrome usam o instalado\n"
        "TP_BROWSER_CHANNEL=\n"
        + "".join(f"{k}={val}\n" for k, val in controls.items())
        + "# TP_CLOCK=2026-01-15T10:00:00-03:00   relógio do navegador (data atual controlada)\n"
          "# TP_RANDOM_SEED=7                    Math.random repetível (protocolos, sorteios)\n"
          "TP_STEP_TIMEOUT_S=10\n")
    files["README.md"] = readme(meta, datasets, attachments, sources_meta)
    kd = kit_dir()
    if kd:
        for f in kd.rglob("*"):
            rel = f.relative_to(kd)
            if f.is_file() and "__pycache__" not in rel.parts and "evidencias" not in rel.parts and f.suffix != ".pyc":
                if f.suffix == ".py":
                    files[f"lib/testpilot_kit/{rel.as_posix()}"] = f.read_text(encoding="utf-8")
                else:
                    binaries[f"lib/testpilot_kit/{rel.as_posix()}"] = f.read_bytes()
    return files, binaries, meta


def selftest_classify(events: list[dict], meta: dict) -> dict:
    """Autoteste: o script fez o que o plano propôs? Separa erro do SCRIPT (gerador/pacote: exceção Python, coluna,
    anexo, localizador inexistente no plano) de falha do APP (verificação que não bateu) — sem julgar o app."""
    steps = [e for e in events if e.get("type") == "step"]
    results = [e for e in events if e.get("type") == "case_result"]
    script_err, app_fail, locator = [], [], []
    for s in steps:
        if s.get("status") != "failed":
            continue
        m = s.get("message") or ""
        if re.search(r"Traceback|NameError|TypeError|AttributeError|ImportError|KeyError|SyntaxError|não há coluna|"
                     r"Arquivo de massa .* não encontrado", m):
            script_err.append({"passo": s.get("name"), "mensagem": m[:300]})
        elif re.search(r"não encontrad[oa]|not found|Timeout .*waiting for locator|nenhum elemento", m, re.I):
            locator.append({"passo": s.get("name"), "mensagem": m[:300]})
        else:
            app_fail.append({"passo": s.get("name"), "mensagem": m[:300]})
    expected_tests = sum(c.get("rows") or 1 for c in meta.get("cases", []))
    return {"tests_expected": expected_tests, "steps_executed": len(steps),
            "steps_passed": sum(1 for s in steps if s.get("status") == "passed"),
            "script_errors": script_err, "locator_failures": locator, "app_failures": app_fail,
            "results": [{"case": r.get("case_code"), "status": r.get("status"), "message": (r.get("message") or "")[:400]} for r in results],
            "ok": not script_err}


def copy_tree_files(base: Path, files: dict[str, str], binaries: dict[str, bytes]) -> None:
    for fn, src in files.items():
        dest = base / fn
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(src, encoding="utf-8")
    for fn, data in binaries.items():
        dest = base / fn
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)


_ = shutil


def _parse_cred(v: str) -> tuple[str, str]:
    v = (v or "").strip()
    try:
        d = json.loads(v)
        if isinstance(d, dict):
            return str(d.get("usuario") or d.get("user") or d.get("login") or d.get("email") or ""), \
                str(d.get("senha") or d.get("password") or d.get("pass") or "")
    except ValueError:
        pass
    parts = [p.strip() for p in re.split(r"\n|\s+/\s+", v) if p.strip()]
    if len(parts) >= 2:
        return re.sub(r"^\w+\s*[:=]\s*", "", parts[0]), re.sub(r"^\w+\s*[:=]\s*", "", parts[1])
    if ":" in v:
        u, _, p = v.partition(":")
        return u.strip(), p.strip()
    return v, ""


async def run_selftest(artifact_id: int, rows: str = "1-2", timeout_s: int = 1800) -> dict:
    """Executa o pacote exportado (zip) do jeito que o usuário faria — pasta nova, executar.py, kit embutido — contra o
    ambiente do projeto e confere se o script fez o que o plano propõe. Credencial do cofre só na memória do processo."""
    import asyncio
    import os
    import sys
    import tempfile
    import zipfile
    from testpilot.db.pool import connection
    from testpilot.services.admin import secret_value
    from testpilot.services.codegen import artifact_zip
    async with connection() as conn:
        a = await conn.fetchrow("SELECT a.id, a.version_id, p.project_id FROM code.artifacts a JOIN plan.versions v ON v.id=a.version_id "
                                "JOIN plan.plans p ON p.id=v.plan_id WHERE a.id=$1", artifact_id)
        env_row = await conn.fetchrow("SELECT base_url, credential_secret_id FROM core.environments WHERE project_id=$1 ORDER BY id LIMIT 1",
                                      a["project_id"])
        cred = await secret_value(conn, env_row["credential_secret_id"]) if env_row and env_row["credential_secret_id"] else None
        await conn.execute("UPDATE code.artifacts SET checks = checks || jsonb_build_object('selftest', $2::jsonb) WHERE id=$1",
                           artifact_id, {"status": "running", "rows": rows, "started_at": datetime.now().isoformat(timespec="seconds")})
    data = await artifact_zip(artifact_id)
    work = Path(tempfile.mkdtemp(prefix="provixa_autoteste_"))
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for n in z.namelist():                       # pacote gerado por nós, mas extração segura mesmo assim
                dest = (work / n).resolve()
                if not str(dest).startswith(str(work.resolve())):
                    raise ValueError(f"caminho inválido no zip: {n}")
            z.extractall(work)
    except Exception as e:  # noqa: BLE001
        return await _selftest_store(artifact_id, {"status": "error", "error": str(e)[:500]})
    env = {k: v for k, v in os.environ.items() if not k.startswith("TP_")}
    env.update(TP_BASE_URL=(env_row["base_url"] if env_row else "") or "", PYTHONIOENCODING="utf-8")
    if not env.get("TP_BROWSER_CHANNEL"):
        for exe in (Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
                    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe"):
            if exe.exists():
                env["TP_BROWSER_CHANNEL"] = "msedge"
                break
    if cred:
        env["TP_CRED_USER"], env["TP_CRED_PASS"] = _parse_cred(cred)
    proc = await asyncio.create_subprocess_exec(sys.executable, "executar.py", "--linhas", rows, "--sem-perguntas", cwd=str(work), env=env,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        return await _selftest_store(artifact_id, {"status": "error", "error": f"tempo esgotado ({timeout_s}s)"})
    text = out.decode("utf-8", errors="replace")
    if cred:
        for sct in _parse_cred(cred):
            if sct and len(sct) >= 3:
                text = text.replace(sct, "•••")
    reps = sorted((work / "relatorios").glob("*/events.jsonl"))
    events = []
    if reps:
        for ln in reps[-1].read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                events.append(json.loads(ln))
            except ValueError:
                pass
    meta = json.loads((work / "plan.json").read_text(encoding="utf-8"))
    res = selftest_classify(events, meta)
    res.update(status="ok" if res["ok"] and proc.returncode in (0, 1) else ("package_error" if proc.returncode == 2 else "script_error"),
               exit_code=proc.returncode, rows=rows, output_tail=text[-1500:], finished_at=datetime.now().isoformat(timespec="seconds"))
    shutil.rmtree(work, ignore_errors=True)
    return await _selftest_store(artifact_id, res)


async def _selftest_store(artifact_id: int, res: dict) -> dict:
    from testpilot.db.pool import connection
    async with connection() as conn:
        await conn.execute("UPDATE code.artifacts SET checks = checks || jsonb_build_object('selftest', $2::jsonb) WHERE id=$1",
                           artifact_id, res)
    return res
