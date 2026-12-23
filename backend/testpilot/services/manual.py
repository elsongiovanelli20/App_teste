"""Manual do próprio Provixa.IA, por tópico: o assistente usa para responder "como funciona" sem inventar.

Cada tópico tem palavras-chave; só os relevantes para a pergunta vão para a IA (poucos tokens). Sem IA, a resposta é o
próprio texto do tópico mais próximo.
"""
from __future__ import annotations

import re
import unicodedata

TOPICS = [
    ("visao", "O que é o Provixa.IA", ["o que e", "provixa", "funciona", "serve", "visao geral"],
     "Plataforma on-premise de testes com IA. Fluxo: 1) Projeto (app a testar, ambientes, credencial no cofre); 2) Fontes (documentos, "
     "BPMN, repositório Git, mapeamento automático das telas) — sem PDD/SDD, a análise gera os dois como linha de base; 3) Escopo (o que "
     "testar quando não é o app inteiro); 4) Plano de teste (gerado pela IA ou heurística, revisado e aprovado por pessoa); 5) Código Python "
     "determinístico (pytest + Playwright) gerado do plano aprovado; 6) Execução nas máquinas (runner) com evidências; 7) Avaliação: parecer, "
     "triagem, regressão entre versões, efetividade do teste, conformidade, relatório consolidado e massa para validação humana."),
    ("execucao", "Como uma execução funciona e seus status", ["execucao", "execucoes", "rodada", "status", "fila", "andamento", "rodando", "terminou", "iniciada", "progresso"],
     "Status: Na fila (aguardando máquina livre), Executando (casos em andamento; a tela mostra o caso e o passo atuais), Passou, Falhou "
     "(algum caso falhou), Parcial, Interrompido (alguém parou), Erro (problema de ambiente/automação). Cada caso tem status próprio "
     "(passou, falhou, erro, bloqueado, pulado) e pode ter nova tentativa automática. Ao terminar: relatório técnico, JUnit, diff visual, "
     "linha de base da versão e comparação com a referência, relatório consolidado com a efetividade do teste e a decisão de liberação. "
     "Em Execuções > (a rodada) você acompanha ao vivo, abre a evidência de cada caso e baixa o zip da rodada."),
    ("economia", "Economia de IA na repetição", ["token", "economia", "custo", "script", "repetir", "deterministico", "sem ia", "erro silencioso"],
     "O plano aprovado vira um script Python que roda sem IA. Depois de cada caso: se FALHOU, a IA faz análise profunda (parecer + "
     "diagnóstico com a comparação contra a última execução boa); se PASSOU e a verificação determinística não acha sinal, o parecer sai sem "
     "IA (zero token); se PASSOU mas há sinal de erro silencioso — outro campo usado, valor lido diferente do digitado, tela diferente, "
     "gravação que não aconteceu, localizador corrigido — a IA revisa só os sinais. Configure em Configurações > IA > Economia."),
    ("evidencias", "Evidências", ["evidencia", "print", "video", "gravacao", "trace", "zip", "baixar", "download", "pdf", "word", "visualizar"],
     "Por caso: print de cada passo com o elemento alvo marcado, vídeo da execução, trace do Playwright (Trace Viewer), console, rede/HAR, API "
     "observada, segurança passiva, UX e layout (caixas sobre o print), acessibilidade (axe-core), desempenho e hash SHA-256 de cada arquivo. "
     "O visualizador interno abre imagem, vídeo, PDF, Word, Excel, CSV, JSON e texto. A rodada inteira baixa num zip com relatórios, código "
     "Python e uma pasta por caso."),
    ("modos", "Preenchimento direto × usuário real", ["modo", "digitacao", "usuario real", "direto", "background", "humano", "mascara"],
     "Direto: preenche o valor no campo (rápido). Usuário real: clica, digita tecla a tecla, usa Tab e confere o valor (pega máscara, evento "
     "de teclado e campo coberto). “Os dois” roda o plano duas vezes e compara caso a caso."),
    ("regressao", "Regressão entre versões", ["regressao", "versao", "mudou", "linha de base", "baseline", "pdd", "sdd", "campo obrigatorio", "sumiu"],
     "Cada execução gera uma linha de base (telas e campos, API, banco se conectado, regras, código, segurança, acessibilidade, layout, "
     "resultados). A comparação com a referência aponta campo removido, obrigatório que deixou de ser, endpoint que mudou contrato, coluna "
     "removida, tela que quebrou etc. Sem PDD/SDD, o Provixa.IA gera os dois (com diagramas) para servir de contrato."),
    ("efetividade", "O teste foi efetivo?", ["efetivo", "efetividade", "liberar", "decisao", "cobertura", "qualidade do teste"],
     "Nota de 0 a 100 em 8 dimensões: requisitos cobertos, força das verificações, execução completa, telas e campos obrigatórios, evidências, "
     "estabilidade, confiança dos pareceres e ambiente. Veredito: efetivo, parcialmente efetivo ou não efetivo. A decisão de liberar só é dada "
     "quando o teste foi efetivo."),
    ("seguranca", "Segurança e conformidade", ["seguranca", "iso", "27001", "owasp", "lgpd", "pci", "nist", "conformidade", "xss"],
     "Segurança passiva em toda execução (cabeçalhos, cookies, tokens no navegador, dados sensíveis na URL/console). Sondas ativas (XSS com "
     "marcador inofensivo, acesso sem login, upload proibido) só em ambiente marcado e nunca em produção. Os achados são ligados a OWASP Top 10, "
     "API Top 10, ASVS, CWE, ISO/IEC 27001:2022, LGPD, PCI DSS e NIST; controles organizacionais aparecem como verificação manual. Apoio à "
     "auditoria, não substitui o auditor."),
    ("massa", "Massa para validação humana", ["massa", "validacao humana", "uat", "dados de teste", "homologacao"],
     "Se o caminho feliz passou e as telas não estão quebradas, o Provixa.IA gera um script Python que cria registros novos e realistas "
     "(CPF/CNPJ válidos, placa Mercosul, e-mail @example.com, marca [MASSA PROVIXA]) no app de teste e entrega um roteiro com link, dados e "
     "protocolo de cada registro para a pessoa conferir e aprovar. Nunca em produção."),
    ("ia", "IA, provedores e proteções", ["ia", "openai", "ollama", "provedor", "modelo", "alucina", "loop", "chave", "api key"],
     "Provedores configurados por assistente com teste de conexão; chaves só no cofre. Proteções: limite por minuto e por dia, bloqueio do mesmo "
     "pedido repetido (loop), pausa de provedor que falha, verificação das citações da resposta contra os dados reais e parecer da IA cruzado "
     "com a verificação objetiva (contradição vira 'em dúvida')."),
    ("acesso", "Acesso, SSO e convites", ["login", "sso", "keycloak", "convite", "senha", "usuario", "perfil", "mfa", "administracao"],
     "Administração > Pessoas: convite por link, senha temporária gerada (troca obrigatória no primeiro acesso), perfis e projetos por pessoa. "
     "SSO via OpenID Connect (Keycloak, Entra ID…) com teste da configuração; MFA por aplicativo autenticador."),
    ("rede", "Rede corporativa", ["proxy", "certificado", "ca", "rede", "firewall", "corporativa", "tls"],
     "Usa o repositório de certificados do Windows (CA corporativa reconhecida), aceita proxy com exceções e CA extra. Administração > Rede "
     "diagnostica DNS, conexão, TLS e interceptação para provedores de IA, Git e SSO."),
    ("novo", "Testar um app novo", ["novo app", "app novo", "comecar", "criar projeto", "primeiro teste", "onboarding", "como testar"],
     "Use “Testar um app novo” no assistente: ele pergunta nome, tipo, URL do ambiente, login (credencial vai direto ao cofre), o que o app faz, "
     "escopo, caminho feliz, regras, documentos, repositório, banco e segurança; depois cria o projeto, mapeia as telas, gera PDD/SDD e o plano "
     "para você revisar e aprovar."),
]


def _n(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def relevant(question: str, k: int = 3) -> list[dict]:
    q = _n(question)
    words = set(re.findall(r"[a-z0-9]{3,}", q))
    scored = []
    for tid, title, keys, text in TOPICS:
        sc = sum(3 for kw in keys if kw in q) + sum(1 for w in words if w in _n(title + " " + text))
        scored.append((sc, {"topico": title, "texto": text}))
    scored.sort(key=lambda x: -x[0])
    return [t for s, t in scored[:k] if s > 0] or [scored[0][1]]


def is_about_app(question: str) -> bool:
    q = _n(question)
    return bool(re.search(r"\b(como (funciona|faco|eu|uso|configuro|vejo)|o que (e|faz|significa)|para que serve|onde (vejo|fica|encontro)|provixa)\b", q))
