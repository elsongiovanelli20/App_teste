"""Revisão de automações em Python (high-code: Playwright, Selenium, pytest, RPA em Python).

Como um QA/engenheiro de automação sênior revisaria: o código roda? (sintaxe, nomes indefinidos), o teste testa?
(sem asserção, exceção engolida), é estável? (esperas fixas, localizadores frágeis, force=True), é eficiente?
(navegador aberto por teste, sleep em laço, código duplicado, laço aninhado com chamadas ao navegador),
é seguro? (senha/token no código, verify=False). Gera nota, achados com linha e sugestão, e parecer da IA.
Análise estática: ast (biblioteca padrão) + pyflakes (MIT) quando instalado. O código nunca é executado.
"""
from __future__ import annotations

import ast
import hashlib
import io
import json
import re
from collections import defaultdict

from testpilot.ai.providers import complete
from testpilot.core import queue
from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import AppError, NotFound
from testpilot.db.pool import connection, row, rows, transaction
from testpilot.services.audit import record

MAX_TOTAL = 2_000_000
SEV_W = {"critical": 15, "high": 8, "medium": 3, "low": 1, "info": 0}
WAIT_CALLS = {"sleep", "wait_for_timeout", "implicitly_wait"}
NAV_CALLS = {"goto", "click", "fill", "type", "press", "locator", "find_element", "find_elements", "get_by_role", "get_by_text",
             "query_selector", "wait_for_selector", "screenshot", "evaluate", "select_option", "check"}
LAUNCH_CALLS = {"launch", "launch_persistent_context", "Chrome", "Firefox", "Edge", "new_context", "sync_playwright", "webdriver"}
SECRET_RX = re.compile(r"""(?i)\b(pass(word)?|senha|pwd|secret|token|api[_-]?key|client[_-]?secret)\b\s*[=:]\s*["']([^"'{}\s]{4,})["']""")
KEY_RX = re.compile(r"""["'](sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[bp]-[A-Za-z0-9-]{10,})["']""")


def _f(file, line, sev, cat, title, detail, fix, **kw) -> dict:
    return {"file": file, "line": line, "severity": sev, "category": cat, "title": title, "detail": detail, "suggestion": fix, **kw}


def _call_name(n: ast.Call) -> str:
    f = n.func
    if isinstance(f, ast.Attribute):
        return f.attr
    if isinstance(f, ast.Name):
        return f.id
    return ""


def _num(n) -> float | None:
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) else None


def _complexity(fn: ast.AST) -> int:
    c = 1
    for n in ast.walk(fn):
        if isinstance(n, (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.With, ast.IfExp, ast.comprehension, ast.Assert)):
            c += 1
        elif isinstance(n, ast.BoolOp):
            c += len(n.values) - 1
    return c


class _Visitor(ast.NodeVisitor):
    def __init__(self, file: str, out: list, metrics: dict):
        self.file, self.out, self.m = file, out, metrics
        self.loop_depth = 0
        self.fn_stack: list[str] = []
        self.locators: dict[str, list[int]] = defaultdict(list)

    def visit_FunctionDef(self, node):  # noqa: N802
        self.fn_stack.append(node.name)
        self.m["functions"] += 1
        length = (getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno + 1
        cx = _complexity(node)
        is_test = node.name.startswith("test")
        if is_test:
            self.m["tests"] += 1
            has_check = any(isinstance(n, ast.Assert) or (isinstance(n, ast.Call) and re.match(
                r"^(expect\w*|assert\w*|to_\w+|should\w*|verify\w*|check\w*|expect_text|expect_url|expect_field)$", _call_name(n) or ""))
                for n in ast.walk(node))
            if not has_check:
                self.out.append(_f(self.file, node.lineno, "high", "confiabilidade", f"Teste sem verificação: {node.name}",
                                   "Nenhum assert/expect: o teste passa mesmo se o app estiver errado (falso positivo).",
                                   "Verifique o resultado esperado (ex.: expect(page.get_by_text('Sinistro registrado')).to_be_visible())."))
            if any(isinstance(n, ast.Call) and _call_name(n) in LAUNCH_CALLS for n in ast.walk(node)):
                self.m["launch_in_test"] += 1
                self.out.append(_f(self.file, node.lineno, "medium", "desempenho", f"Navegador aberto dentro do teste {node.name}",
                                   "Abrir/fechar o navegador em cada teste custa de 1 a 3 s por caso.",
                                   "Use uma fixture de sessão (browser) e um contexto novo por teste (isolamento sem o custo de abrir o navegador)."))
        if length > 80:
            self.out.append(_f(self.file, node.lineno, "low", "manutenção", f"Função longa: {node.name} ({length} linhas)",
                               "Difícil de manter e de diagnosticar quando falha.", "Quebre em passos/Page Objects com nomes do negócio."))
        if cx > 12:
            self.out.append(_f(self.file, node.lineno, "low", "manutenção", f"Complexidade alta: {node.name} (ciclomática {cx})",
                               "Muitos caminhos: o teste pode estar decidindo coisas que deveriam ser casos separados.",
                               "Separe cenários em testes parametrizados (pytest.mark.parametrize)."))
        for d in node.args.defaults:
            if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                self.out.append(_f(self.file, node.lineno, "medium", "erro", f"Argumento padrão mutável em {node.name}",
                                   "O mesmo objeto é compartilhado entre chamadas (estado vaza entre testes).", "Use None e crie dentro da função."))
        self.generic_visit(node)
        self.fn_stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def _loop(self, node):
        self.loop_depth += 1
        if self.loop_depth >= 2:
            inner = [n for n in ast.walk(node) if isinstance(n, ast.Call) and _call_name(n) in NAV_CALLS]
            if inner:
                self.out.append(_f(self.file, node.lineno, "medium", "desempenho", "Laço aninhado com chamadas ao navegador",
                                   f"{len(inner)} chamada(s) de UI dentro de laço duplo: o tempo cresce ao quadrado.",
                                   "Busque a lista uma vez (locator.all_inner_texts() / evaluate) e processe em Python."))
        self.generic_visit(node)
        self.loop_depth -= 1

    visit_For = visit_While = visit_AsyncFor = _loop

    def visit_Try(self, node):  # noqa: N802
        for h in node.handlers:
            broad = h.type is None or (isinstance(h.type, ast.Name) and h.type.id in ("Exception", "BaseException"))
            swallow = all(isinstance(b, (ast.Pass, ast.Continue)) or (isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant))
                          for b in h.body)
            if broad and swallow:
                self.out.append(_f(self.file, h.lineno, "high", "confiabilidade", "Exceção engolida (except: pass)",
                                   "Erros do app ou do teste somem: o teste passa sem ter feito o que devia.",
                                   "Capture só a exceção esperada e registre/relance; nunca 'except Exception: pass' em teste."))
            elif h.type is None:
                self.out.append(_f(self.file, h.lineno, "medium", "confiabilidade", "except sem tipo",
                                   "Captura até KeyboardInterrupt/SystemExit.", "Use except <ErroEsperado>."))
        self.generic_visit(node)

    def visit_Call(self, node):  # noqa: N802
        name = _call_name(node)
        if name in WAIT_CALLS:
            secs = _num(node.args[0]) if node.args else None
            if secs is not None and name == "wait_for_timeout":
                secs = secs / 1000
            self.m["fixed_waits"] += 1
            if secs:
                self.m["fixed_wait_s"] += secs * (5 if self.loop_depth else 1)
            sev = "high" if self.loop_depth else "medium"
            self.out.append(_f(self.file, node.lineno, sev, "desempenho", f"Espera fixa {name}({secs if secs is not None else '?'})" +
                               (" dentro de laço" if self.loop_depth else ""),
                               "Espera fixa deixa o teste lento quando o app é rápido e instável quando o app é lento.",
                               "Espere uma condição: expect(locator).to_be_visible(), page.wait_for_url(), wait_for_response()."))
        if name in ("click", "fill", "check") and any(k.arg == "force" and isinstance(k.value, ast.Constant) and k.value.value is True
                                                       for k in node.keywords):
            self.out.append(_f(self.file, node.lineno, "medium", "confiabilidade", f"{name}(force=True)",
                               "Força a ação mesmo com o elemento coberto/desabilitado: esconde defeito que o usuário real veria.",
                               "Remova force=True e trate a causa (modal, overlay, elemento desabilitado)."))
        if name in ("get", "post", "put", "delete", "patch", "request") and isinstance(node.func, ast.Attribute) and \
                isinstance(node.func.value, ast.Name) and node.func.value.id in ("requests", "httpx"):
            kws = {k.arg for k in node.keywords}
            if "timeout" not in kws and node.func.value.id == "requests":
                self.out.append(_f(self.file, node.lineno, "medium", "confiabilidade", "Chamada HTTP sem timeout",
                                   "requests espera para sempre se o servidor não responder: a automação trava.", "Passe timeout=(5, 30)."))
            if any(k.arg == "verify" and isinstance(k.value, ast.Constant) and k.value.value is False for k in node.keywords):
                self.out.append(_f(self.file, node.lineno, "high", "segurança", "verify=False (TLS desligado)",
                                   "Aceita qualquer certificado: permite interceptação.", "Use o certificado da empresa (truststore ou REQUESTS_CA_BUNDLE)."))
        for a in list(node.args[:1]) + [k.value for k in node.keywords if k.arg in ("selector", "xpath")]:
            if isinstance(a, ast.Constant) and isinstance(a.value, str) and name in NAV_CALLS | {"find_element", "By"}:
                v = a.value
                if len(v) >= 3:
                    self.locators[v].append(node.lineno)
                if v.startswith(("/html", "//html", "html/body")) or re.search(r"/div\[\d+\]/div\[\d+\]", v):
                    self.out.append(_f(self.file, node.lineno, "medium", "confiabilidade", "XPath absoluto/posicional",
                                       f"{v[:80]} quebra com qualquer mudança de layout.",
                                       "Prefira papel acessível, rótulo ou data-testid (get_by_role/get_by_label/get_by_test_id)."))
                elif re.search(r":nth-(child|of-type)\(\d+\)", v):
                    self.out.append(_f(self.file, node.lineno, "low", "confiabilidade", "Seletor por posição (nth-child)",
                                       v[:80], "Use texto/rótulo/data-testid."))
        if name == "print" and self.fn_stack:
            self.m["prints"] += 1
        if name == "open" and not isinstance(getattr(node, "_parent", None), ast.withitem):
            pass
        self.generic_visit(node)


def _duplicates(files: dict[str, str]) -> list[dict]:
    """Blocos de 5+ linhas repetidos (ignorando espaços e literais): candidatos a função/Page Object."""
    win = 5
    seen: dict[str, tuple[str, int]] = {}
    hits: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for name, src in files.items():
        lines = [re.sub(r"(['\"]).*?\1", "S", ln.strip()) for ln in src.splitlines()]
        sig = [(i + 1, ln) for i, ln in enumerate(lines) if ln and not ln.startswith(("#", "import ", "from ", "@", "def ", "class "))]
        for j in range(len(sig) - win + 1):
            block = "\n".join(ln for _, ln in sig[j:j + win])
            if len(block) < 60:
                continue
            h = hashlib.sha1(block.encode()).hexdigest()
            if h in seen:
                hits[h].append((name, sig[j][0]))
            else:
                seen[h] = (name, sig[j][0])
    out, used = [], set()
    for h, locs in hits.items():
        first = seen[h]
        if first in used:
            continue
        used.add(first)
        where = ", ".join(f"{n}:{ln}" for n, ln in locs[:6])
        out.append(_f(first[0], first[1], "medium", "redundância", f"Bloco duplicado ({len(locs) + 1}×)",
                      f"Mesmo trecho também em {where}.", "Extraia para uma função/fixture/Page Object e reutilize."))
    return out[:40]


def analyze(files: dict[str, str]) -> tuple[list[dict], dict]:
    out: list[dict] = []
    m = {"files": len(files), "lines": 0, "functions": 0, "tests": 0, "fixed_waits": 0, "fixed_wait_s": 0.0, "launch_in_test": 0,
         "prints": 0, "duplicates": 0, "syntax_errors": 0}
    all_locators: dict[str, list[str]] = defaultdict(list)
    for name, src in files.items():
        m["lines"] += src.count("\n") + 1
        try:
            tree = ast.parse(src, filename=name)
        except SyntaxError as e:
            m["syntax_errors"] += 1
            out.append(_f(name, e.lineno or 1, "critical", "erro", "Erro de sintaxe", f"{e.msg}: {(e.text or '').strip()[:120]}",
                          "Corrija a sintaxe: o arquivo nem chega a rodar."))
            continue
        v = _Visitor(name, out, m)
        v.visit(tree)
        for loc, lines in v.locators.items():
            all_locators[loc] += [f"{name}:{ln}" for ln in lines]
        for i, ln in enumerate(src.splitlines(), 1):
            if SECRET_RX.search(ln) and "{{" not in ln and "environ" not in ln and "getenv" not in ln:
                out.append(_f(name, i, "critical", "segurança", "Senha/segredo no código",
                              "Credencial em texto no repositório: vaza para qualquer um com acesso ao código.",
                              "Leia do cofre/variável de ambiente (no Provixa.IA: {{usuario}}/{{senha}} do ambiente)."))
            if KEY_RX.search(ln):
                out.append(_f(name, i, "critical", "segurança", "Chave de API no código", "Chave com formato conhecido (OpenAI, GitHub, AWS, Slack).",
                              "Revogue a chave e mova para o cofre."))
        try:
            from pyflakes import api as pf_api
            from pyflakes import reporter as pf_rep
            buf_out, buf_err = io.StringIO(), io.StringIO()
            pf_api.check(src, name, pf_rep.Reporter(buf_out, buf_err))
            for line in buf_out.getvalue().splitlines():
                mm = re.match(r"^.*?:(\d+):(?:\d+:)?\s*(.*)$", line)
                if not mm:
                    continue
                ln, msg = int(mm.group(1)), mm.group(2)
                if "undefined name" in msg:
                    out.append(_f(name, ln, "high", "erro", "Nome indefinido", msg, "Importe/defina o nome; isto quebra na execução."))
                elif "imported but unused" in msg or "is assigned to but never used" in msg or "redefinition of unused" in msg:
                    out.append(_f(name, ln, "low", "redundância", "Código sem uso", msg, "Remova o que não é usado."))
                elif "f-string is missing placeholders" not in msg:
                    out.append(_f(name, ln, "low", "erro", "Aviso do analisador", msg, "Revise a linha."))
        except ImportError:
            pass
    for loc, where in all_locators.items():
        if len(where) >= 4:
            out.append(_f(where[0].split(":")[0], int(where[0].split(":")[1]), "low", "redundância", f"Seletor repetido {len(where)}×",
                          f"“{loc[:70]}” em {', '.join(where[:5])}", "Centralize em um Page Object/constante: uma mudança na tela = um ajuste."))
    dups = _duplicates(files)
    m["duplicates"] = len(dups)
    out += dups
    if m["tests"] and m["launch_in_test"] / m["tests"] > 0.5:
        m["est_waste_s_per_run"] = round(m["fixed_wait_s"] + m["launch_in_test"] * 2, 1)
    else:
        m["est_waste_s_per_run"] = round(m["fixed_wait_s"], 1)
    m["fixed_wait_s"] = round(m["fixed_wait_s"], 1)
    return out, m


def score(findings: list[dict]) -> int:
    pen = sum(SEV_W.get(f["severity"], 0) for f in findings)
    return max(0, min(100, round(100 - pen * 100 / (pen + 60))))


async def run_review(review_id: int) -> None:
    async with transaction() as conn:
        r = await conn.fetchrow("UPDATE qa.code_reviews SET status='running' WHERE id=$1 RETURNING project_id, files, title", review_id)
    if not r:
        return
    files = r["files"] or {}
    try:
        findings, metrics = analyze(files)
        sc = score(findings)
        advice, provider = None, "heuristic"
        top = sorted(findings, key=lambda f: -SEV_W.get(f["severity"], 0))[:30]
        code = "\n\n".join(f"# ==== {n} ====\n{src[:12000]}" for n, src in list(files.items())[:6])[:40000]
        res = await complete("review", "Você é engenheiro de automação de testes sênior (Python, Playwright/Selenium, pytest). Revise o código: "
                             "1) erros que quebram a execução; 2) falsos positivos (teste que passa sem testar); 3) instabilidade; "
                             "4) desempenho e redundância (quanto tempo dá para ganhar); 5) segurança. Para os 5 problemas mais importantes, "
                             "mostre o trecho atual e a versão corrigida. Português do Brasil, objetivo. Não repita achados triviais.",
                             json.dumps({"achados_estaticos": top, "metricas": metrics}, ensure_ascii=False) + "\n\nCÓDIGO:\n" + code,
                             project_id=r["project_id"], ground_facts=code + json.dumps(findings, ensure_ascii=False))
        if res and res.text.strip():
            advice, provider = res.text.strip(), res.provider
        else:
            advice = _advice_fallback(findings, metrics, sc)
        async with transaction() as conn:
            await conn.execute("UPDATE qa.code_reviews SET status='done', score=$2, findings=$3, metrics=$4, advice=$5, ai_provider=$6 WHERE id=$1",
                               review_id, sc, findings, metrics, advice, provider)
    except Exception as e:  # noqa: BLE001
        async with transaction() as conn:
            await conn.execute("UPDATE qa.code_reviews SET status='error', advice=$2 WHERE id=$1", review_id, f"Falha na revisão: {e}"[:500])


def _advice_fallback(findings: list[dict], m: dict, sc: int) -> str:
    cats: dict[str, int] = defaultdict(int)
    for f in findings:
        cats[f["category"]] += 1
    lines = [f"Nota {sc}/100 · {m['files']} arquivo(s), {m['lines']} linhas, {m['tests']} teste(s)."]
    if m["fixed_wait_s"]:
        lines.append(f"Esperas fixas somam ~{m['fixed_wait_s']} s por execução: trocar por esperas de condição é o maior ganho de tempo.")
    if m["launch_in_test"]:
        lines.append(f"{m['launch_in_test']} teste(s) abrem o navegador sozinhos: com fixture de sessão economiza ~2 s por teste.")
    if m["duplicates"]:
        lines.append(f"{m['duplicates']} bloco(s) duplicado(s): extraia para Page Objects.")
    crit = [f for f in findings if f["severity"] in ("critical", "high")]
    for f in crit[:6]:
        lines.append(f"- {f['file']}:{f['line']} {f['title']} → {f['suggestion']}")
    lines.append("Por categoria: " + ", ".join(f"{k} {v}" for k, v in sorted(cats.items(), key=lambda x: -x[1])))
    return "\n".join(lines)


# ---------------- capacidades ----------------
@capability("codereview.start", permission="executions.run", mutates=True)
async def codereview_start(ctx: Ctx, files: dict[str, str] | None = None, title: str | None = None, project_id: int | None = None,
                           artifact_id: int | None = None) -> dict:
    """Revisa automações em Python. Envie files ({"teste_login.py": "<código>"}) ou artifact_id (código gerado pelo Provixa.IA).
    O código não é executado: análise estática + parecer da IA."""
    if project_id:
        ctx.require_project(project_id)
    origin = "paste"
    if artifact_id:
        async with connection() as conn:
            a = await conn.fetchrow("""SELECT pl.project_id, a.storage_path FROM code.artifacts a JOIN plan.versions v ON v.id=a.version_id
                                       JOIN plan.plans pl ON pl.id=v.plan_id WHERE a.id=$1""", artifact_id)
            if not a or not a["storage_path"]:
                raise NotFound("artifact_not_found", "Código não encontrado")
            ctx.require_project(a["project_id"])
            project_id = a["project_id"]
            paths = [r["path"] for r in await conn.fetch("SELECT path FROM code.files WHERE artifact_id=$1 AND path LIKE '%.py'", artifact_id)]
        from pathlib import Path
        files = {}
        for pth in paths:
            try:
                files[pth] = (Path(a["storage_path"]) / pth).read_text(encoding="utf-8")
            except OSError:
                pass
        origin = "artifact"
    files = {str(k)[:200]: v for k, v in (files or {}).items() if isinstance(v, str) and str(k).lower().endswith((".py", ".pyw"))}
    if not files:
        raise AppError("no_python_files", "Envie ao menos um arquivo .py")
    if sum(len(v) for v in files.values()) > MAX_TOTAL:
        raise AppError("too_big", "Limite de 2 MB de código por revisão")
    async with transaction() as conn:
        rid = await conn.fetchval("""INSERT INTO qa.code_reviews (project_id, title, origin, files, created_by) VALUES ($1,$2,$3,$4,$5) RETURNING id""",
                                  project_id, (title or ", ".join(list(files)[:3]))[:200], origin, files, ctx.principal.user_id)
        await queue.enqueue(conn, kind="code_review", payload={"review_id": rid}, project_id=project_id, priority=60)
    await record(ctx, action="codereview.started", target_kind="code_review", target_id=rid, project_id=project_id,
                 details={"files": len(files)})
    return {"id": rid}


@capability("codereview.list", permission="executions.read")
async def codereview_list(ctx: Ctx, project_id: int | None = None) -> list[dict]:
    scope = ctx.principal.project_scope
    async with connection() as conn:
        return rows(await conn.fetch(
            """SELECT r.id, r.title, r.origin, r.status, r.score, r.metrics, r.created_at, r.project_id, p.name project,
                      jsonb_array_length(r.findings) findings
               FROM qa.code_reviews r LEFT JOIN core.projects p ON p.id=r.project_id
               WHERE ($1::bigint IS NULL OR r.project_id=$1) AND ($2::bigint[] IS NULL OR r.project_id = ANY($2) OR r.project_id IS NULL)
               ORDER BY r.created_at DESC LIMIT 100""", project_id, list(scope) if scope is not None else None))


@capability("codereview.get", permission="executions.read")
async def codereview_get(ctx: Ctx, review_id: int, with_code: bool = False) -> dict:
    async with connection() as conn:
        r = row(await conn.fetchrow("SELECT * FROM qa.code_reviews WHERE id=$1", review_id))
    if not r:
        raise NotFound("review_not_found", "Revisão não encontrada")
    if r["project_id"]:
        ctx.require_project(r["project_id"])
    if not with_code:
        r["files"] = {k: None for k in (r["files"] or {})}
    return r
