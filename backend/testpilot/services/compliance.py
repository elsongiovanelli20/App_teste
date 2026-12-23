"""Conformidade de segurança: o que os testes evidenciam frente aos referenciais de mercado.

Referenciais: OWASP Top 10 (2021), OWASP API Security Top 10 (2023), OWASP ASVS 4.0.3, CWE Top 25, ISO/IEC 27001:2022
(Anexo A), LGPD (Lei 13.709/2018), PCI DSS 4.0, NIST SSDF (SP 800-218) e NIST CSF 2.0.

Cada controle recebe: "evidenciado" (há teste/observação que comprova), "não conforme" (há achado), "não avaliado"
(o que o Provixa.IA testaria, mas não houve execução cobrindo) ou "manual" (controle organizacional: precisa de
documento/entrevista). É apoio de evidência para auditoria; não substitui o auditor nem a certificação.
"""
from __future__ import annotations

from testpilot.core.capability import Ctx, capability
from testpilot.core.errors import NotFound
from testpilot.db.pool import connection

FRAMEWORKS = {
    "owasp": "OWASP Top 10 (2021)", "owasp_api": "OWASP API Security Top 10 (2023)", "asvs": "OWASP ASVS 4.0.3",
    "cwe": "CWE Top 25", "iso27001": "ISO/IEC 27001:2022 — Anexo A", "lgpd": "LGPD", "pci": "PCI DSS 4.0",
    "ssdf": "NIST SSDF (SP 800-218)", "csf": "NIST CSF 2.0",
}

CONTROL_NAMES = {
    "owasp": {"A01": "Quebra de controle de acesso", "A02": "Falhas criptográficas", "A03": "Injeção (inclui XSS)",
              "A04": "Design inseguro", "A05": "Configuração incorreta de segurança", "A06": "Componentes vulneráveis",
              "A07": "Falhas de identificação e autenticação", "A08": "Falhas de integridade de software e dados",
              "A09": "Falhas de registro e monitoramento", "A10": "SSRF"},
    "owasp_api": {"API1": "Autorização por objeto (BOLA)", "API2": "Autenticação quebrada", "API3": "Autorização por propriedade",
                  "API4": "Consumo irrestrito de recursos", "API5": "Autorização por função", "API8": "Configuração incorreta",
                  "API9": "Inventário de API"},
    "iso27001": {"A.5.14": "Transferência de informações", "A.5.15": "Controle de acesso", "A.5.17": "Informações de autenticação",
                 "A.5.34": "Privacidade e proteção de dados pessoais", "A.8.3": "Restrição de acesso à informação",
                 "A.8.5": "Autenticação segura", "A.8.9": "Gestão de configuração", "A.8.12": "Prevenção de vazamento de dados",
                 "A.8.15": "Registro de eventos (logs)", "A.8.16": "Monitoramento", "A.8.24": "Uso de criptografia",
                 "A.8.25": "Ciclo de desenvolvimento seguro", "A.8.26": "Requisitos de segurança da aplicação",
                 "A.8.28": "Codificação segura", "A.8.29": "Testes de segurança no desenvolvimento e aceite",
                 "A.8.31": "Separação dos ambientes", "A.8.32": "Gestão de mudanças", "A.8.33": "Informações de teste"},
    "lgpd": {"art.6": "Princípios (necessidade, segurança, prevenção)", "art.7/8": "Base legal e consentimento",
             "art.46": "Medidas de segurança técnicas e administrativas", "art.48": "Comunicação de incidente",
             "art.49": "Sistemas aderentes a padrões de segurança"},
    "pci": {"4.2.1": "Criptografia forte em trânsito", "6.2.4": "Prevenção de ataques comuns no software",
            "6.4.1": "Proteção de aplicações web públicas", "6.4.3": "Controle de scripts nas páginas de pagamento",
            "7.2": "Acesso por necessidade", "8.3": "Autenticação forte", "11.3": "Testes de vulnerabilidade"},
    "ssdf": {"PW.7": "Revisar o código", "PW.8": "Testar o código executável", "PW.9": "Configuração segura por padrão",
             "RV.1": "Identificar e confirmar vulnerabilidades"},
    "csf": {"PR.AA": "Gestão de identidade e acesso", "PR.DS": "Segurança dos dados", "PR.PS": "Segurança de plataforma",
            "DE.CM": "Monitoramento contínuo", "ID.RA": "Avaliação de risco"},
}

# Verificações do Provixa.IA → controles. "codes": códigos dos achados (segurança passiva/ativa, revisão de código, API).
CHECKS = [
    {"id": "access_control", "title": "Telas e APIs protegidas exigem login", "how": "ativa: abre a rota sem sessão",
     "codes": ["auth_missing"], "probe": "probe_auth",
     "maps": {"owasp": ["A01"], "owasp_api": ["API5"], "asvs": ["V4.1.1", "V1.4"], "cwe": ["CWE-862"], "iso27001": ["A.5.15", "A.8.3"],
              "pci": ["7.2"], "csf": ["PR.AA"], "lgpd": ["art.46"]}},
    {"id": "xss", "title": "Entrada do usuário não executa script (XSS refletido e armazenado)", "how": "ativa: marcador inofensivo",
     "codes": ["xss_executed"], "probe": "probe_xss",
     "maps": {"owasp": ["A03"], "asvs": ["V5.3.3"], "cwe": ["CWE-79"], "iso27001": ["A.8.28", "A.8.26"], "pci": ["6.2.4"],
              "ssdf": ["PW.8"], "lgpd": ["art.46"]}},
    {"id": "upload", "title": "Upload recusa tipos de arquivo perigosos", "how": "ativa: envia arquivo proibido",
     "codes": ["upload_unrestricted"], "probe": "probe_upload",
     "maps": {"owasp": ["A04"], "asvs": ["V12.2.1", "V12.1.1"], "cwe": ["CWE-434"], "iso27001": ["A.8.28"], "pci": ["6.2.4"]}},
    {"id": "transport", "title": "Tráfego só por HTTPS, sem conteúdo misto e com HSTS", "how": "passiva",
     "codes": ["no_https", "form_over_http", "mixed_content", "hsts_missing"],
     "maps": {"owasp": ["A02"], "asvs": ["V9.1.1", "V14.4.5"], "cwe": ["CWE-319"], "iso27001": ["A.8.24", "A.5.14"], "pci": ["4.2.1"],
              "lgpd": ["art.46"], "csf": ["PR.DS"]}},
    {"id": "headers", "title": "Cabeçalhos de segurança (CSP, anti-clickjacking, nosniff, Referrer-Policy)", "how": "passiva",
     "codes": ["csp_missing", "csp_unsafe_inline", "clickjacking", "nosniff_missing", "referrer_policy"],
     "maps": {"owasp": ["A05"], "owasp_api": ["API8"], "asvs": ["V14.4.3", "V14.4.4", "V14.4.6", "V14.4.7"], "cwe": ["CWE-1021", "CWE-693"],
              "iso27001": ["A.8.9", "A.8.26"], "pci": ["6.4.1", "6.4.3"], "ssdf": ["PW.9"], "csf": ["PR.PS"]}},
    {"id": "disclosure", "title": "Sem exposição de versão/tecnologia do servidor", "how": "passiva", "codes": ["version_disclosure"],
     "maps": {"owasp": ["A05"], "asvs": ["V14.3.3"], "cwe": ["CWE-200"], "iso27001": ["A.8.9"]}},
    {"id": "session", "title": "Cookies de sessão com HttpOnly, Secure e SameSite", "how": "passiva",
     "codes": ["cookie_httponly", "cookie_secure", "cookie_samesite"],
     "maps": {"owasp": ["A07", "A05"], "asvs": ["V3.4.1", "V3.4.2", "V3.4.3"], "cwe": ["CWE-1004", "CWE-614", "CWE-352"],
              "iso27001": ["A.8.5"], "pci": ["8.3"], "csf": ["PR.AA"]}},
    {"id": "token_storage", "title": "Tokens e dados sensíveis fora do localStorage/sessionStorage", "how": "passiva",
     "codes": ["token_in_storage"],
     "maps": {"owasp": ["A07"], "asvs": ["V3.2.3", "V8.2.2"], "cwe": ["CWE-922"], "iso27001": ["A.8.5", "A.8.12"], "lgpd": ["art.46"]}},
    {"id": "data_leak", "title": "Dados sensíveis fora da URL, do console e dos logs do navegador", "how": "passiva",
     "codes": ["sensitive_in_url", "secret_in_console"],
     "maps": {"owasp": ["A04", "A09"], "asvs": ["V8.3.1", "V7.1.1"], "cwe": ["CWE-598", "CWE-532"], "iso27001": ["A.8.12", "A.5.34"],
              "lgpd": ["art.6", "art.46"], "pci": ["6.2.4"], "csf": ["PR.DS"]}},
    {"id": "error_handling", "title": "API sem erro de servidor (5xx) no caminho feliz", "how": "passiva: chamadas observadas",
     "codes": ["api_5xx"],
     "maps": {"owasp": ["A05", "A09"], "owasp_api": ["API8"], "asvs": ["V7.4.1"], "cwe": ["CWE-209"], "iso27001": ["A.8.26"]}},
    {"id": "secrets_in_code", "title": "Sem senha ou chave no código (app e automações)", "how": "revisão de código",
     "codes": ["code_secret"],
     "maps": {"owasp": ["A07", "A02"], "asvs": ["V2.10.4", "V6.4.1"], "cwe": ["CWE-798"], "iso27001": ["A.5.17", "A.8.28"],
              "pci": ["8.3", "6.2.4"], "ssdf": ["PW.7"]}},
    {"id": "tls_verify", "title": "Validação de certificado não desligada no código", "how": "revisão de código", "codes": ["code_tls_off"],
     "maps": {"owasp": ["A02"], "asvs": ["V9.2.1"], "cwe": ["CWE-295"], "iso27001": ["A.8.24"], "ssdf": ["PW.7"]}},
    {"id": "mfa", "title": "Login oferece segundo fator (OTP/MFA)", "how": "inventário das telas", "codes": [], "detect": "mfa",
     "maps": {"owasp": ["A07"], "owasp_api": ["API2"], "asvs": ["V2.8"], "iso27001": ["A.8.5"], "pci": ["8.3"], "csf": ["PR.AA"]}},
    {"id": "consent", "title": "Coleta de dados pessoais com aceite/termo (LGPD)", "how": "inventário das telas", "codes": [],
     "detect": "consent", "maps": {"lgpd": ["art.7/8", "art.6"], "iso27001": ["A.5.34"]}},
    {"id": "security_testing", "title": "Testes funcionais e de segurança executados a cada versão", "how": "processo (Provixa.IA)",
     "codes": [], "detect": "testing",
     "maps": {"iso27001": ["A.8.29", "A.8.25"], "ssdf": ["PW.8", "RV.1"], "pci": ["11.3"], "csf": ["ID.RA"], "lgpd": ["art.49"]}},
    {"id": "change_mgmt", "title": "Mudanças entre versões rastreadas e comparadas", "how": "processo (linha de base)",
     "codes": [], "detect": "baseline", "maps": {"iso27001": ["A.8.32"], "csf": ["DE.CM"]}},
    {"id": "test_data", "title": "Dados de teste protegidos (credenciais no cofre, máscara nas evidências)", "how": "processo (Provixa.IA)",
     "codes": [], "detect": "test_data", "maps": {"iso27001": ["A.8.33"], "lgpd": ["art.46"]}},
    {"id": "code_review", "title": "Código revisado antes da entrega", "how": "revisão de código", "codes": [], "detect": "review",
     "maps": {"ssdf": ["PW.7"], "iso27001": ["A.8.28"], "pci": ["6.2.4"]}},
]

MANUAL = {
    "iso27001": ["A.8.15", "A.8.16", "A.8.31"], "lgpd": ["art.48"], "owasp": ["A06", "A08", "A10"], "owasp_api": ["API1", "API3", "API4", "API9"],
    "csf": [], "pci": [], "ssdf": [], "asvs": [], "cwe": [],
}
MANUAL_HINT = {
    "A.8.15": "Logs de eventos do app (quem fez o quê): verificar no servidor do app.",
    "A.8.16": "Monitoramento/alertas de produção: evidência da operação.",
    "A.8.31": "Ambientes separados: o Provixa.IA registra o ambiente de cada execução; confirmar segregação de dados.",
    "art.48": "Processo de comunicação de incidentes à ANPD/titulares.",
    "A06": "Componentes com vulnerabilidade conhecida: rode SCA (ex.: pip-audit, npm audit, OWASP Dependency-Check) no pipeline.",
    "A08": "Integridade de pacotes e pipeline (assinatura, origem das dependências).",
    "A10": "SSRF: revisão do código que busca URLs informadas pelo usuário.",
    "API1": "Acesso a objeto de outro usuário (trocar o id na URL/API): crie um caso com dois perfis.",
    "API3": "Propriedades retornadas além do necessário: compare o formato da resposta (aba API) com o que a tela usa.",
    "API4": "Limites de taxa e tamanho de requisição.",
    "API9": "Inventário de endpoints: veja a linha de base (API observada x código).",
}


async def collect(conn, project_id: int, execution_id: int | None) -> dict:
    from testpilot.services.baseline import _read
    if not execution_id:
        execution_id = await conn.fetchval("SELECT id FROM run.executions WHERE project_id=$1 AND status NOT IN ('queued','running') "
                                           "ORDER BY finished_at DESC NULLS LAST LIMIT 1", project_id)
    found: dict[str, list[dict]] = {}
    probes_ran: set[str] = set()
    screens: dict = {}
    if execution_id:
        evs = await conn.fetch("""SELECT ev.kind, ev.path, cr.case_code FROM run.evidences ev JOIN run.case_runs cr ON cr.id=ev.case_run_id
                                  WHERE cr.execution_id=$1 AND (ev.kind IN ('security','api') OR ev.path LIKE '%telas.json')""", execution_id)
        for ev in evs:
            d = _read(ev["path"])
            if not d:
                continue
            if ev["kind"] == "security":
                for f in d:
                    found.setdefault(f["code"], []).append({"title": f["title"], "where": f.get("where"), "case": ev["case_code"],
                                                            "severity": f["severity"]})
            elif ev["kind"] == "api":
                for a in d:
                    if any(s.startswith("5") for s in (a.get("status") or {})):
                        found.setdefault("api_5xx", []).append({"title": f"{a['method']} {a['route']} respondeu 5xx", "where": a["route"],
                                                                "case": ev["case_code"], "severity": "medium"})
            elif ev["path"].endswith("telas.json"):
                screens.update(d)
        steps = await conn.fetch("""SELECT DISTINCT sr.name FROM run.step_runs sr JOIN run.case_runs cr ON cr.id=sr.case_run_id
                                    WHERE cr.execution_id=$1 AND sr.status IN ('passed','failed')""", execution_id)
        for s in steps:
            n = (s["name"] or "").lower()
            if "testar xss" in n:
                probes_ran.add("probe_xss")
            if "sem login" in n:
                probes_ran.add("probe_auth")
            if "upload proibido" in n:
                probes_ran.add("probe_upload")
    rev = await conn.fetchrow("SELECT id, findings, created_at FROM qa.code_reviews WHERE project_id=$1 AND status='done' ORDER BY created_at DESC LIMIT 1",
                              project_id)
    if rev:
        for f in rev["findings"] or []:
            if f["title"] in ("Senha/segredo no código", "Chave de API no código"):
                found.setdefault("code_secret", []).append({"title": f["title"], "where": f"{f['file']}:{f['line']}", "severity": "critical"})
            if f["title"].startswith("verify=False"):
                found.setdefault("code_tls_off", []).append({"title": f["title"], "where": f"{f['file']}:{f['line']}", "severity": "high"})
    labels = " ".join(k.lower() for s in screens.values() for k in (s.get("fields") or {}))
    texts = labels + " " + " ".join(" ".join(s.get("headings") or []) + " " + " ".join(s.get("buttons") or []) for s in screens.values()).lower()
    detect = {
        "mfa": any(w in texts for w in ("código de verificação", "codigo de verificacao", "otp", "token", "autenticador", "código enviado")),
        "consent": any(w in texts for w in ("lgpd", "privacidade", "consentimento", "termo de uso", "termos de uso", "aceito")),
        "testing": bool(execution_id),
        "baseline": bool(await conn.fetchval("SELECT count(*) FROM qa.baselines WHERE project_id=$1", project_id) >= 2),
        "test_data": True,
        "review": bool(rev),
    }
    has_personal = any(w in labels for w in ("cpf", "rg", "cnh", "nascimento", "e-mail", "email", "telefone", "endereço", "endereco"))
    code = await conn.fetchval("SELECT code FROM run.executions WHERE id=$1", execution_id) if execution_id else None
    return {"found": found, "probes": probes_ran, "detect": detect, "has_personal_data": has_personal, "execution": code,
            "review_id": rev["id"] if rev else None, "screens": len(screens)}


def evaluate(c: dict) -> dict:
    checks = []
    for ch in CHECKS:
        hits = [h for code in ch["codes"] for h in c["found"].get(code, [])]
        if hits:
            status = "fail"
        elif ch.get("detect"):
            ok = c["detect"].get(ch["detect"])
            if ch["detect"] == "consent" and not c["has_personal_data"]:
                status = "na"
            elif ch["detect"] == "mfa" and not c["screens"]:
                status = "not_tested"
            else:
                status = "pass" if ok else ("fail" if ch["detect"] in ("mfa", "consent") else "not_tested")
        elif ch.get("probe"):
            status = "pass" if ch["probe"] in c["probes"] else "not_tested"
        elif ch["codes"] and ch["codes"][0].startswith("code_"):
            status = "pass" if c["review_id"] else "not_tested"
        else:
            status = "pass" if c["execution"] else "not_tested"
        checks.append({**{k: ch[k] for k in ("id", "title", "how", "maps")}, "status": status, "evidence": hits[:10]})
    frameworks = {}
    for fw, name in FRAMEWORKS.items():
        ctrls: dict[str, dict] = {}
        for ch in checks:
            for ctl in ch["maps"].get(fw, []):
                cur = ctrls.setdefault(ctl, {"id": ctl, "name": CONTROL_NAMES.get(fw, {}).get(ctl, ""), "checks": [], "status": "pass"})
                cur["checks"].append({"id": ch["id"], "title": ch["title"], "status": ch["status"]})
        for ctl in MANUAL.get(fw, []):
            ctrls.setdefault(ctl, {"id": ctl, "name": CONTROL_NAMES.get(fw, {}).get(ctl, ""), "checks": [], "status": "manual",
                                   "hint": MANUAL_HINT.get(ctl)})
        for cur in ctrls.values():
            sts = [x["status"] for x in cur["checks"]]
            if cur["status"] == "manual":
                continue
            cur["status"] = "fail" if "fail" in sts else "not_tested" if "not_tested" in sts and "pass" not in sts else \
                "partial" if "not_tested" in sts else "na" if sts and all(s == "na" for s in sts) else "pass"
        lst = sorted(ctrls.values(), key=lambda x: x["id"])
        tested = [x for x in lst if x["status"] in ("pass", "fail", "partial")]
        frameworks[fw] = {"name": name, "controls": lst, "pass": sum(1 for x in lst if x["status"] == "pass"),
                          "fail": sum(1 for x in lst if x["status"] == "fail"), "manual": sum(1 for x in lst if x["status"] == "manual"),
                          "not_tested": sum(1 for x in lst if x["status"] == "not_tested"),
                          "coverage": round(100 * len(tested) / len(lst)) if lst else 0}
    return {"checks": checks, "frameworks": frameworks}


@capability("compliance.report", permission="executions.read")
async def compliance_report(ctx: Ctx, project_id: int, execution_id: int | None = None) -> dict:
    """Conformidade de segurança do app testado frente a OWASP, ASVS, CWE, ISO 27001:2022, LGPD, PCI DSS, NIST SSDF e CSF:
    o que foi evidenciado, o que tem achado, o que não foi testado e o que exige verificação manual."""
    ctx.require_project(project_id)
    async with connection() as conn:
        if execution_id:
            pid = await conn.fetchval("SELECT project_id FROM run.executions WHERE id=$1", execution_id)
            if pid != project_id:
                raise NotFound("execution_not_found", "Execução não encontrada neste projeto")
        c = await collect(conn, project_id, execution_id)
    r = evaluate(c)
    not_tested = [ch for ch in r["checks"] if ch["status"] == "not_tested"]
    r["next_steps"] = [f"Cubra “{ch['title']}” ({ch['how']})" for ch in not_tested][:8]
    r["execution"] = c["execution"]
    r["disclaimer"] = ("Evidência técnica de apoio à auditoria. A certificação ISO/IEC 27001 avalia o SGSI inteiro "
                       "(políticas, riscos, pessoas, fornecedores): controles organizacionais aparecem como verificação manual.")
    return r
