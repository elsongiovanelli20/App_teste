"""Escolha automática do motor de execução, caso a caso (agents.engine = "auto").

Regras, nesta ordem (determinísticas, e cada decisão fica registrada no caso com o motivo):

1. Passos estruturados do plano → SCRIPT (kit determinístico): é o mais rápido, barato e repetível (96% no benchmark).
2. Caso sem passos estruturados (linguagem natural) → AGENTE EMBUTIDO, que lê a página como texto (barato);
   se o caso pede algo VISUAL ou de GESTO (arrastar, desenhar, assinatura, canvas, gráfico, mapa, deslizar...) e o
   FreeFall está disponível → FREEFALL direto.
3. Escada quando falha a AUTOMAÇÃO (o teste não conseguiu agir: elemento não encontrado, passo sem tradução, IA não soube):
       script → FreeFall      (se disponível; senão, passo em linguagem natural ainda vai para o embutido)
       embutido → FreeFall
   O caso é refeito do início no motor seguinte e o veredito continua sendo o ORÁCULO DO PLANO.
4. NUNCA troca de motor quando a falha é do PRODUTO (resultado esperado não apareceu, erro de JavaScript, 5xx), de
   AMBIENTE (timeout de rede, navegador fechou) ou de MASSA: outro motor só esconderia o defeito.
5. O FreeFall só entra se a máquina o tem, o provedor está liberado pela política de IA e o ambiente não é produção
   (ele envia imagens da tela ao modelo). Execução em modo "script" escolhido pelo usuário nunca troca de motor.

A falha original nunca some: fica nos passos da 1ª tentativa e o caso ganha a anotação "automação a revisar"
(o seletor/tela mudou e o script precisa de manutenção), mesmo quando o motor seguinte passa.
"""
from __future__ import annotations

import re

# mesma ordem de prioridade da triagem do servidor (services/triage.py): sinais do produto vencem
_PRODUCT_FIRST = re.compile(r"\[erro de javascript|exce[çc][ãa]o javascript|pageerror|typeerror|referenceerror|"
                            r"cannot read propert|is not a function|is not defined|uncaught|\[api respondeu 5\d\d|"
                            r"\bXSS\b|abriu sem login|controle de acesso|defeito\(s\) registrado", re.I)
_ENVIRONMENT = re.compile(r"net::|err_connection|connection (refused|reset)|econn|dns|502|503|504|bad gateway|"
                          r"service unavailable|certificate|ssl|navegador fechou|target closed|browser has been closed|"
                          r"executable doesn't exist|credencial no cofre|senha tempor[áa]ria", re.I)
_DATA = re.compile(r"j[áa] (existe|cadastrad)|duplicad|duplicate|sem saldo|registro inexistente|n[ãa]o h[áa] coluna", re.I)
_AUTOMATION = re.compile(r"n[ãa]o encontrad|not found|no element|seletor|strict mode violation|detached|"
                         r"n[ãa]o est[áa] numa forma|sem tradu[çc][ãa]o|requer agente|ia n[ãa]o soube|"
                         r"interpretar este passo|outro elemento (cobre|est[áa] sobre)|intercepts pointer|"
                         r"not (visible|enabled|editable)|n[ãa]o (vis[íi]vel|clic[áa]vel|edit[áa]vel)|"
                         r"freefall n[ãa]o concluiu|or[çc]amento de a[çc][õo]es|tempo m[áa]ximo do agente", re.I)
_PRODUCT = re.compile(r"esperad|expected|n[ãa]o apareceu|n[ãa]o deveria aparecer|diferente|mismatch|status (4|5)\d\d|"
                      r"erro interno|di[áa]logo", re.I)

VISUAL = re.compile(r"\b(arrast\w*|soltar|drag|desenh\w*|assinatura|assine|rubric\w*|canvas|gr[áa]fico|mapa|"
                    r"desliz\w*|slider|controle deslizante|captcha visual|imagem|na figura|cor (verde|vermelh|azul)|"
                    r"[íi]cone|clique no ponto|zoom|girar|rotacion\w*)\b", re.I)


def failure_kind(message: str) -> str:
    """automation | product | environment | data | unknown — só "automation" autoriza trocar de motor."""
    m = message or ""
    if _PRODUCT_FIRST.search(m):
        return "product"
    if _ENVIRONMENT.search(m):
        return "environment"
    if _DATA.search(m):
        return "data"
    if _AUTOMATION.search(m):
        return "automation"
    if _PRODUCT.search(m):
        return "product"
    return "unknown"


def freefall_ready(runner, job: dict) -> tuple[bool, str]:
    ff = job.get("freefall") or {}
    caps = getattr(runner, "caps", None)
    if caps is not None and "freefall" not in caps:      # o que a máquina anunciou ao servidor vale
        return False, "FreeFall não instalado nesta máquina"
    if caps is None:
        try:
            from tprunner.engines.freefall import freefall_exe
            if not freefall_exe(runner.cfg):
                return False, "FreeFall não instalado nesta máquina"
        except Exception:  # noqa: BLE001
            return False, "FreeFall não instalado nesta máquina"
    if ff.get("error") or not ff.get("provider"):
        return False, ff.get("error") or "FreeFall sem provedor configurado"
    if str(job.get("env_kind") or "").lower().startswith("prod") and ff.get("is_cloud"):
        return False, "ambiente de produção: o FreeFall enviaria imagens da tela a um provedor em nuvem"
    if "agents" not in (job.get("modules") or []):
        return False, "licença sem o módulo de agentes"
    return True, ""


def _text(job: dict) -> str:
    return " ".join([job.get("title") or "", job.get("instructions") or "", job.get("expected") or "", *(job.get("steps") or [])])


def initial_agent_engine(runner, job: dict) -> tuple[str, str]:
    """Para um caso em modo agente: qual motor começa, e por quê."""
    configured = job.get("engine") or "builtin"
    if configured != "auto":
        return configured, "motor fixo nas configurações"
    ok, why = freefall_ready(runner, job)
    m = VISUAL.search(_text(job))
    if m and ok:
        return "freefall", f"o caso pede ação visual/gesto (“{m.group(0)}”): agente de tela"
    if m:
        return "builtin", f"o caso pede ação visual (“{m.group(0)}”), mas {why}"
    return "builtin", "passos descritos em texto: agente embutido (lê a página, custo baixo)"


def next_engine(runner, job: dict, current: str, status: str, message: str) -> tuple[str | None, str]:
    """Depois de uma tentativa reprovada/bloqueada: motor seguinte (ou None) e o motivo."""
    if job.get("engine") != "auto":
        return None, ""
    if job.get("exec_mode") == "script":
        return None, "execução em modo script: sem troca de motor"
    if status not in ("failed", "blocked", "error", "skipped"):
        return None, ""
    tried = set(job.get("engines_tried") or []) | {current}
    kind = failure_kind(message)
    if kind != "automation":
        return None, f"falha de {dict(product='produto', environment='ambiente', data='massa').get(kind, 'causa indefinida')}: mantém o resultado"
    ok, why = freefall_ready(runner, job)
    if current == "script" and re.search(r"requer agente|sem tradu|n[ãa]o est[áa] numa forma", message or "", re.I):
        # o script só não sabia ler o passo (texto livre): o agente mais barato que serve; visual → agente de tela
        eng, reason = initial_agent_engine(runner, {**job, "engine": "auto"})
        if eng not in tried:
            return eng, reason
    if "freefall" not in tried and ok:
        return "freefall", "a automação não conseguiu agir na tela; tentando com o agente de tela (FreeFall)"
    if current == "script" and "builtin" not in tried and re.search(r"requer agente|sem tradu|n[ãa]o est[áa] numa forma", message or "", re.I):
        return "builtin", "passo em linguagem natural: agente embutido" + (f" (FreeFall indisponível: {why})" if why else "")
    return None, (f"sem motor seguinte ({why})" if why else "todos os motores possíveis já tentaram")


def escalate(runner, job: dict, current: str, status: str, message: str) -> bool:
    """Tenta o motor seguinte. True = assumiu o caso (quem chamou NÃO deve emitir case_finished)."""
    nxt, why = next_engine(runner, job, current, status, message)
    cr = job["case_run_id"]
    if not nxt:
        if why and job.get("engine") == "auto":
            runner.events([{"type": "log", "case_run_id": cr, "level": 20, "message": f"Motor: {current} mantido — {why}"}])
        return False
    tried = list(job.get("engines_tried") or []) + [current]
    route = list(job.get("engine_route") or []) + [{"engine": current, "status": status, "motivo_falha": (message or "")[:300]}]
    runner.events([{"type": "log", "case_run_id": cr, "level": 30,
                    "message": f"Motor trocado: {current} → {nxt}. Motivo: {why}. Falha anterior: {(message or '')[:200]}"},
                   {"type": "case_quality", "case_run_id": cr,
                    "quality": {"engine_route": route + [{"engine": nxt, "motivo": why}], "automation_review": True}}])
    from tprunner.agent import run_agent_job
    run_agent_job(runner, {**job, "mode": "agent", "resume_from_script": True, "forced_engine": nxt,
                           "engines_tried": tried, "engine_route": route, "step_offset": 1000 * len(tried)})
    return True
