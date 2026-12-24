"""Motor determinístico (sem LLM). Garante que o app funcione offline e serve de rede de segurança
quando um provedor de IA falha ou devolve algo inválido.

Também define a pequena linguagem de passos que o gerador de código transforma em Python:
  abrir <rota ou URL>
  preencher "<campo>" com "<valor>"
  selecionar "<campo>" opção "<valor>"
  clicar "<texto do botão/link>"
  verificar texto "<texto>"            | verificar ausente "<texto>"
  verificar campo "<campo>" igual "<valor>"
  verificar url contém "<trecho>"
  marcar "<rótulo>"  | desmarcar "<rótulo>"     (caixas de seleção e opções de rádio)
  api <MÉTODO> <caminho> [json] => <status> [contém "<texto>"] [em até <N> ms]
  aguardar <segundos>
  enviar arquivo "<caminho na massa de teste>" em "<campo>"
  verificar habilitado "<rótulo>"      | verificar desabilitado "<rótulo>"
  verificar visível "<texto/rótulo>"    | verificar oculto "<texto/rótulo>"
  confirmar diálogo [contém "<texto>"]  | cancelar diálogo [contém "<texto>"]
  pressionar "<tecla>"                  (Enter, Tab, Escape, Control+S...)
  testar xss em "<campo>" · verificar sem xss · testar acesso sem login "<rota>"
  testar upload proibido "<arquivo>" em "<campo>"   (sondagens ativas: só com segurança ativa no ambiente)

  capturar protocolo ["<seletor ou texto ao lado>"]   (o valor vira {{protocolo}} nos passos seguintes)

Diretivas do caso (linhas "- chave: valor"): esperado, modo (script|agent|hybrid), rastreia, tipo, prioridade,
  massa: 10 (planilha de casos simulados; "tipo: ponta a ponta" já usa 10), depende de: CT-004,
  javascript: registrar (erro de JS vira defeito e o fluxo segue), verificações: continuar (verificação reprovada
  é registrada e o fluxo segue; ações interrompem), navegador: anônimo.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

REQ_RX = re.compile(r"^\s*[-*•]?\s*\(?((?:REQ|RF|RNF|RN|AC|BR)[-_ ]?\d+)\)?\s*[:\-–.)]\s*(.+)$", re.I)
STORY_RX = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
CASE_RX = re.compile(r"^\s*(?:#+\s*)?(?:(CT-\d+|[A-Z]{2,4}-\d{2,4})\s*[:\-–·]?\s*|Cen[aá]rio\s*[:\-–]\s*|Caso\s*[:\-–]\s*)(.+)$", re.I)
SUITE_RX = re.compile(r"^\s*(?:#+\s*)?(?:Su[ií]te|Funcionalidade|M[oó]dulo)\s*[:\-–]\s*(.+)$", re.I)
STEP_RX = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*(.+)$")
NEGATIVE_HINTS = ("não pode", "nao pode", "não deve", "nao deve", "bloque", "inválid", "invalid", "rejeit",
                  "acima de", "abaixo de", "limite", "proib", "erro", "não aceita", "obrigatóri")

ACTION_RX = [
    ("open", re.compile(r'^abrir\s+(\S+)$', re.I)),
    ("fill", re.compile(r'^preencher\s+"([^"]+)"\s+com\s+"([^"]*)"$', re.I)),
    ("fill", re.compile(r'^preencher\s+"([^"]+)"()$', re.I)),          # sem valor: o Provixa.IA gera a massa
    ("select", re.compile(r'^selecionar\s+"([^"]+)"\s+op[cç][aã]o\s+"([^"]*)"$', re.I)),
    ("click", re.compile(r'^clicar(?:\s+em)?\s+"([^"]+)"$', re.I)),
    ("expect_text", re.compile(r'^verificar\s+texto\s+"([^"]+)"$', re.I)),
    ("expect_absent", re.compile(r'^verificar\s+ausente\s+"([^"]+)"$', re.I)),
    ("expect_field", re.compile(r'^verificar\s+campo\s+"([^"]+)"\s+igual\s+"([^"]*)"$', re.I)),
    ("expect_url", re.compile(r'^verificar\s+url\s+cont[eé]m\s+"([^"]+)"$', re.I)),
    ("check", re.compile(r'^marcar\s+"([^"]+)"$', re.I)),
    ("uncheck", re.compile(r'^desmarcar\s+"([^"]+)"$', re.I)),
    ("api", re.compile(r'^api\s+(GET|POST|PUT|PATCH|DELETE)\s+(\S+)(?:\s+(\{.*\}))?\s*=>\s*(\d{3})(?:\s+cont[eé]m\s+"([^"]+)")?(?:\s+em\s+at[eé]\s+(\d+)\s*ms)?$', re.I)),
    ("wait", re.compile(r'^aguardar\s+(\d+(?:[.,]\d+)?)$', re.I)),
    ("upload", re.compile(r'^enviar\s+arquivo\s+"([^"]+)"\s+(?:em|no campo|para)\s+"([^"]+)"$', re.I)),
    ("expect_enabled", re.compile(r'^verificar\s+habilitado\s+"([^"]+)"$', re.I)),
    ("expect_disabled", re.compile(r'^verificar\s+desabilitado\s+"([^"]+)"$', re.I)),
    ("expect_visible", re.compile(r'^verificar\s+vis[ií]vel\s+"([^"]+)"$', re.I)),
    ("expect_hidden", re.compile(r'^verificar\s+oculto\s+"([^"]+)"$', re.I)),
    ("dialog", re.compile(r'^(confirmar|cancelar)\s+di[aá]logo(?:\s+cont[eé]m\s+"([^"]+)")?$', re.I)),
    ("press", re.compile(r'^pressionar\s+"([^"]+)"$', re.I)),
    ("probe_xss", re.compile(r'^testar\s+xss\s+(?:em|no campo)\s+"([^"]+)"$', re.I)),
    ("expect_no_xss", re.compile(r'^verificar\s+sem\s+xss$', re.I)),
    ("probe_auth", re.compile(r'^testar\s+acesso\s+sem\s+login\s+(?:a|em|na rota)?\s*"([^"]+)"$', re.I)),
    ("capture", re.compile(r'^capturar\s+(?:identificador|protocolo|n[uú]mero)(?:\s+"([^"]+)")?$', re.I)),
    ("probe_upload", re.compile(r'^testar\s+upload\s+proibido\s+"([^"]+)"\s+(?:em|no campo)\s+"([^"]+)"$', re.I)),
]


KIND_ALIASES = {
    "funcional": "positive", "positivo": "positive", "negativo": "negative", "validacao": "negative", "validacao de campos": "negative",
    "smoke": "smoke", "fumaca": "smoke", "regressao": "regression", "api": "api", "integracao": "api",
    "desempenho": "performance", "performance": "performance", "seguranca": "security", "limite": "boundary",
    "valor limite": "boundary", "fronteira": "boundary", "e2e": "e2e", "ponta a ponta": "e2e", "regra de negocio": "business_rule",
    "calculo": "business_rule", "exploratorio": "exploratory", "usabilidade": "usability", "acessibilidade": "accessibility",
    "visual": "visual", "bpm": "bpm",
}


def _norm(s: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", s.strip().lower()) if unicodedata.category(ch) != "Mn")


PRIVATE_WORDS = re.compile(r"an[oô]nim|privad|inprivate|in-private|incognit", re.I)
PRIVATE_RX = re.compile(r"(janela|aba|modo|navega[cç][aã]o|guia|sess[aã]o)\s+(an[oô]nima|privada|inprivate|in-private|incognito|an[oô]nimo)"
                        r"|\binprivate\b|\bincognito\b|\bincógnito\b|modo\s+privado", re.I)
PRIVATE_NEG = re.compile(r"(n[aã]o|sem)\s+(precisa|necessita|exige|usar|use|é necess[aá]rio)[^.\n]{0,40}$", re.I)


def detect_private_browsing(text: str) -> dict | None:
    """As fontes dizem que o app só abre (ou deve ser testado) em janela anônima/InPrivate? Devolve o trecho que justifica.
    Ignora menções negadas ("não precisa abrir em janela anônima")."""
    for m in PRIVATE_RX.finditer(text or ""):
        before = text[max(0, m.start() - 60):m.start()]
        if PRIVATE_NEG.search(before):
            continue
        a, b = max(0, m.start() - 80), min(len(text), m.end() + 80)
        return {"private": True, "why": " ".join(text[a:b].split())}
    return None


def parse_step(text: str) -> dict | None:
    t = text.strip().rstrip(".")
    for kind, rx in ACTION_RX:
        m = rx.match(t)
        if m:
            return {"kind": kind, "args": [g for g in m.groups()]}
    return None


@dataclass
class DraftCase:
    code: str
    title: str
    steps: list[dict] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    priority: str = "medium"
    requirement_codes: list[str] = field(default_factory=list)
    expected: str | None = None
    exec_mode: str = "script"
    explicit_kinds: list[str] = field(default_factory=list)
    explicit_priority: str | None = None
    test_data: dict = field(default_factory=dict)


def extract_requirements(text: str, default_story: str | None = None) -> list[dict]:
    out, seen = [], set()
    story = default_story
    for line in text.splitlines():
        sm = re.search(r"Hist[oó]ria\s*[:\-–]?\s*([A-Z][A-Z0-9]+-\d+)", line)
        if sm:
            story = sm.group(1)
        m = REQ_RX.match(line)
        if not m:
            continue
        code = m.group(1).upper().replace("_", "-").replace(" ", "-")
        if not re.search(r"-\d", code):
            code = re.sub(r"(\D+)(\d+)", r"\1-\2", code)
        if code in seen:
            continue
        seen.add(code)
        kind = "acceptance_criterion" if code.startswith("AC") else "business_rule" if code.startswith(("RN", "BR")) else "requirement"
        out.append({"code": code, "kind": kind, "text": m.group(2).strip(), "story_key": story if kind == "acceptance_criterion" else None})
    return out


def structure_plan(plan_text: str, requirements: list[dict]) -> dict:
    """Transforma texto livre do usuário + requisitos extraídos em suítes e casos estruturados."""
    suites: list[dict] = []
    current_suite = None
    current_case: DraftCase | None = None
    n = 0
    # códigos escritos pelo usuário são reservados: a numeração automática (casos sem código) pula esses números
    reserved = set()
    for x in plan_text.splitlines():
        m = None if STEP_RX.match(x) else CASE_RX.match(x.rstrip())
        if m and m.group(1):
            reserved.add(m.group(1).upper())

    def new_suite(name: str):
        nonlocal current_suite
        current_suite = {"code": f"S{len(suites) + 1}", "name": name.strip(), "cases": []}
        suites.append(current_suite)

    for raw in plan_text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        sm = SUITE_RX.match(line)
        if sm:
            new_suite(sm.group(1))
            current_case = None
            continue
        if REQ_RX.match(line):   # linhas de requisito/regra/critério não são casos
            continue
        cm = CASE_RX.match(line)
        if cm and not STEP_RX.match(line):
            if current_suite is None:
                new_suite("Geral")
            if cm.group(1):
                code = cm.group(1).upper()
            else:
                n += 1
                while f"CT-{n:03d}" in reserved:
                    n += 1
                code = f"CT-{n:03d}"
                reserved.add(code)
            title = cm.group(2).strip()
            current_case = DraftCase(code=code, title=title)
            current_case.requirement_codes = [c.upper() for c in re.findall(r"\b(?:REQ|RN|AC|RF)-\d+\b", title, re.I)]
            current_suite["cases"].append(current_case)
            continue
        st = STEP_RX.match(line)
        if st and current_case is not None:
            body = st.group(1).strip()
            low = body.lower()
            if low.startswith(("esperado:", "resultado esperado:")):
                current_case.expected = body.split(":", 1)[1].strip()
                continue
            if low.startswith("modo:"):
                current_case.exec_mode = body.split(":", 1)[1].strip().lower()
                continue
            if low.startswith("tipo:") or low.startswith("tipos:"):
                current_case.explicit_kinds += [KIND_ALIASES.get(_norm(k), _norm(k)) for k in body.split(":", 1)[1].split(",") if k.strip()]
                continue
            if low.startswith("prioridade:"):
                current_case.explicit_priority = {"alta": "high", "média": "medium", "media": "medium", "baixa": "low"}.get(
                    body.split(":", 1)[1].strip().lower(), "medium")
                continue
            if low.startswith("navegador:"):
                v = _norm(body.split(":", 1)[1])
                current_case.test_data["navegador"] = "private" if PRIVATE_WORDS.search(v) else "isolated"
                continue
            if low.startswith(("massa:", "dados:", "planilha:")):
                # teste orientado a dados: a planilha de massa tem N linhas (padrão 10); os valores literais dos passos
                # viram colunas e a 1ª linha é exatamente o que o plano escreveu
                v = body.split(":", 1)[1].strip().lower()
                mnum = re.search(r"\d+", v)
                current_case.test_data["planilha"] = max(1, min(50, int(mnum.group()))) if mnum else 10
                continue
            if low.startswith(("depende de:", "depende:", "pré-requisito:", "pre-requisito:", "requer caso:")):
                current_case.test_data["depende_de"] = [c.strip().upper() for c in re.split(r"[,;]", body.split(":", 1)[1]) if c.strip()]
                continue
            if low.startswith(("verificações:", "verificacoes:", "verificação:", "verificacao:", "falhas de verificação:")):
                current_case.test_data["verificacoes"] = "continuar" if re.search(r"contin|segu|registr|suave", low) else "interromper"
                continue
            if low.startswith(("javascript:", "erros de javascript:", "erro de javascript:")):
                # "registrar": a exceção JS vira defeito registrado e o fluxo segue (o caso é reprovado no fim mesmo assim)
                current_case.test_data["js"] = "registrar" if re.search(r"registr|tolera|continu|segu", low) else "interromper"
                continue
            if low.startswith("rastreia:"):
                current_case.requirement_codes += [c.strip().upper() for c in body.split(":", 1)[1].split(",")]
                continue
            parsed = parse_step(body)
            current_case.steps.append({"action": body, "parsed": parsed})

    # requisitos sem caso explícito viram casos (agente executa a partir da descrição quando não há passos)
    covered = {c for s in suites for case in s["cases"] for c in case.requirement_codes}
    pending = [r for r in requirements if r["code"] not in covered]
    if pending:
        new_suite("Cobertura de requisitos")
        for r in pending:
            n += 1
            while f"CT-{n:03d}" in reserved:
                n += 1
            reserved.add(f"CT-{n:03d}")
            current_suite["cases"].append(DraftCase(code=f"CT-{n:03d}", title=f"{r['code']} · {r['text'][:120]}",
                                                    requirement_codes=[r["code"]], exec_mode="agent",
                                                    expected=r["text"]))

    for s in suites:
        for c in s["cases"]:
            low = (c.title + " " + (c.expected or "")).lower()
            kinds = {"positive"}
            if any(h in low for h in NEGATIVE_HINTS):
                kinds = {"negative"}
            if any(st["parsed"] and st["parsed"]["kind"] == "api" for st in c.steps):
                kinds.add("api")
            if "smoke" in s["name"].lower():
                kinds.add("smoke")
            kinds.add("regression")
            if c.explicit_kinds:
                kinds = set(c.explicit_kinds) | {"regression"}
                if any(st["parsed"] and st["parsed"]["kind"] == "api" for st in c.steps):
                    kinds.add("api")
            c.kinds = sorted(kinds)
            if "e2e" in kinds and "planilha" not in c.test_data and c.steps:
                c.test_data["planilha"] = 10    # ponta a ponta sempre roda com a planilha de 10 casos simulados
            c.priority = c.explicit_priority or ("high" if kinds & {"negative", "smoke", "security"} else "medium")
            if c.steps and any(st["parsed"] is None for st in c.steps) and c.exec_mode == "script":
                c.exec_mode = "hybrid"   # passos livres: o script roda o que entende e o agente cobre o resto
            elif not c.steps:
                c.exec_mode = "agent"
    return {
        "suites": [{"code": s["code"], "name": s["name"], "cases": [{k: v for k, v in c.__dict__.items() if not k.startswith("explicit_")} for c in s["cases"]]} for s in suites],
        "stats": {"suites": len(suites), "cases": sum(len(s["cases"]) for s in suites),
                  "requirements_total": len(requirements),
                  "requirements_covered": len({c for s in suites for case in s["cases"] for c in case.requirement_codes})},
    }


def judge(case: dict, result: dict, rules: list[str]) -> dict:
    """Parecer determinístico de aceitação a partir do resultado e das regras aprendidas."""
    status = result.get("status")
    if status == "passed" and result.get("autocorrected"):
        return {"decision": "acceptable", "confidence": 0.86,
                "rationale": "Passou após localizar o elemento por estratégia alternativa (seletor original quebrou)."}
    q = result.get("quality") or {}
    if status == "passed":
        # passou nos passos, mas o app mostrou sinais de defeito: não é aceite automático
        issues = []
        if q.get("console_errors"):
            issues.append(f"{q['console_errors']} erro(s) de JavaScript na página")
        if q.get("http_errors") or (q.get("api") or {}).get("errors_5xx"):
            issues.append(f"{q.get('http_errors') or q['api']['errors_5xx']} resposta(s) 5xx da API")
        if (q.get("security") or {}).get("high") or (q.get("security") or {}).get("critical"):
            issues.append("achado de segurança alto")
        if issues:
            return {"decision": "uncertain", "confidence": 0.55,
                    "rationale": "Os passos passaram, mas houve " + "; ".join(issues) + ". Confira as evidências antes de aceitar."}
        conf = 0.9 if case.get("expected") else 0.7
        if not case.get("expected"):
            conf = 0.7
        txt = "Todos os passos e verificações passaram." + ("" if case.get("expected") else
                                                             " O caso não tem resultado esperado explícito: confiança menor.")
        if rules:
            txt += f" Regras de aceitação do projeto consideradas: {len(rules)}."
        return {"decision": "acceptable", "confidence": conf, "rationale": txt}
    if status in ("failed", "error"):
        err = (result.get("error") or {}).get("message", "falha em verificação")
        return {"decision": "not_acceptable", "confidence": 0.95, "rationale": f"Falhou: {err}"}
    return {"decision": "uncertain", "confidence": 0.5, "rationale": f"Resultado {status}: precisa de revisão humana."}


def reanalyze(case: dict, user_decision: str, user_reason: str) -> dict:
    """Quando o usuário contesta, a regra informada passa a valer; propõe ajustes concretos."""
    adjustments = []
    m = re.search(r'"([^"]+)"', user_reason)
    must_see = m.group(1) if m else None
    if user_decision == "not_acceptable" and must_see:
        adjustments.append({"target": "plan_case", "description": f'Nova verificação: texto "{must_see}" deve aparecer',
                            "step": f'verificar texto "{must_see}"'})
    elif user_decision == "not_acceptable":
        adjustments.append({"target": "plan_case", "description": "Critério informado pelo usuário adicionado ao resultado esperado",
                            "expected_append": user_reason})
    if case.get("exec_mode") in ("agent", "hybrid"):
        adjustments.append({"target": "agent_instructions", "description": "Instrução do agente atualizada com o critério do usuário",
                            "instructions_append": user_reason})
    return {"agree": True, "decision": user_decision,
            "rationale": f"Reanalisado com o critério do usuário: {user_reason}. O teste anterior não verificava este ponto.",
            "rule": user_reason, "adjustments": adjustments}


# etapa interna de um fluxo (passo 2+, revisão, confirmação, pagamento...): abrir direto pula o que a cria
DEEP_STATE = re.compile(r"(passo|step|etapa)[-_ ]?0*([2-9]|\d{2,})|revis|confirma|sucesso|checkout|pagamento|finaliz|protocolo-gerado|upload-doc", re.I)


def lint_plan(structured: dict, known_reqs: set[str]) -> list[dict]:
    """Avisos de qualidade do plano (não bloqueiam): o que pode fazer o teste não representar o uso real."""
    out: list[dict] = []
    codes = {c["code"] for s in structured.get("suites", []) for c in s.get("cases", [])}
    for s in structured.get("suites", []):
        for c in s.get("cases", []):
            steps = c.get("steps") or []
            first = next((st for st in steps if st.get("parsed")), None)
            if first and first["parsed"]["kind"] == "open":
                path = first["parsed"]["args"][0] or ""
                frag = path.split("#", 1)[1] if "#" in path else path.rsplit("/", 1)[-1]
                if DEEP_STATE.search(frag) and not (c.get("test_data") or {}).get("depende_de"):
                    out.append({"case": c["code"], "kind": "url_direta",
                                "message": f"{c['code']} começa direto em {path}: as etapas anteriores não aconteceram, então o estado "
                                           "que o app espera (dados das telas anteriores) não existe — o resultado pode não representar "
                                           "o fluxo real. Inclua as etapas anteriores ou indique 'depende de: CT-…'."})
            cited = list(dict.fromkeys([*(c.get("requirement_codes") or []),
                                        *[x.upper() for x in re.findall(r"\b(?:REQ|RN|AC|RF)-\d+\b", c.get("title") or "", re.I)]]))
            for r in cited:
                if known_reqs and r not in known_reqs:
                    out.append({"case": c["code"], "kind": "regra_sem_fonte",
                                "message": f"{c['code']} cita {r}, que não aparece em nenhuma fonte: confirme a regra ou corrija o código."})
            for d in (c.get("test_data") or {}).get("depende_de") or []:
                if d not in codes:
                    out.append({"case": c["code"], "kind": "dependencia",
                                "message": f"{c['code']} depende de {d}, que não existe no plano: o caso ficará bloqueado."})
            captured = False
            for st in steps:
                p = st.get("parsed")
                if p and p["kind"] == "capture":
                    captured = True
                elif re.search(r"\{\{\s*(protocolo|identificador|numero)\s*\}\}", st.get("action") or "") and not captured:
                    out.append({"case": c["code"], "kind": "variavel_sem_captura",
                                "message": f"{c['code']} usa o protocolo capturado antes de um passo 'capturar protocolo': inclua a captura antes."})
                    break
    return out
