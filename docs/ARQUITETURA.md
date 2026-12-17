# Orqion Provixa: arquitetura

```
 Navegador (React)     Claude/IDE/CI (MCP)      Webhooks Git/BPM
        │  REST /api/cap/<função>   │  /mcp (streamable HTTP)
        └─────────────┬─────────────┘
              FastAPI (uvicorn) — um processo
   ┌─────────────────────────────────────────────────────┐
   │ Registro de capacidades (@capability) — 102 funções  │
   │   cada uma vira endpoint REST e ferramenta MCP        │
   │   invoke(): licença ativa → módulo → permissão →      │
   │     escopo de projeto (inclusive pelos IDs) → auditoria│
   │ Worker (fila no Postgres) · Agendador · Licença       │
   └─────────────────────────────────────────────────────┘
              │ asyncpg                     ▲ long-poll /api/runner/lease
        PostgreSQL 15/16                    │ eventos, evidências, telemetria
                                    Runner (1..N máquinas Windows)
                     pytest + testpilot_kit (Playwright / pywinauto / OCR / imagem)
                     agente IA embutido (ou PicoClaw via MCP local + ponte com aprovação; docs/AGENTE-PICOCLAW.md)
```

## Banco (13 schemas)

| Schema | Conteúdo |
|---|---|
| `core` | projetos, pastas (ltree), ambientes, configurações, fila de jobs, locks de recursos |
| `sec` | usuários (argon2id), perfis/permissões, sessões, tokens de API, MFA |
| `lic` | licença instalada e estado anti-retrocesso do relógio (HMAC) |
| `kb` | fontes (PDD/SDD/diagramas/vídeo/transcrições/Git/BPM), requisitos, lacunas (perguntas da IA) |
| `map` | telas e objetos mapeados (id, css, xpath, bbox, ordem de Tab, recorte de imagem) |
| `plan` | planos, versões (major.minor), casos, aprovação, comparação |
| `code` | artefatos gerados (pytest), revisão |
| `run` | execuções e case_runs, **particionadas por mês**, passos, evidências |
| `agent` | sessões do agente, ações, aprovações (ação arriscada, desafio humano) |
| `sched` | agendamentos (criados pela IA, editáveis), conflitos |
| `ai` | provedores, rotas por tarefa, chamadas (custo/latência) |
| `obs` | métricas de máquinas (particionadas), alertas, regras |
| `audit` | trilha append-only com encadeamento de hash (verificável) |

Índices:
- BRIN nas séries temporais;
- índices parciais para filas ("status='queued'");
- GIN em jsonb e trigramas para busca.

Os jobs saem com `FOR UPDATE SKIP LOCKED`, o que deixa vários projetos e tipos de teste rodarem em paralelo sem disputa.

## Licenciamento

O token tem o formato `TP1.<payload base64url>.<assinatura Ed25519>`. O payload traz:
- cliente, edição e sequência;
- validade (nbf/exp);
- código da instalação (MachineGuid + número de série do volume);
- módulos e limites.

O servidor contém apenas a chave pública. Ele confere a licença a cada minuto e bloqueia tudo com HTTP 423 quando:
- a licença vence;
- o relógio é atrasado;
- a máquina é outra;
- a sequência é anterior à instalada.

## Fluxo principal

1. Fontes entram: documentos, vídeo, transcrição, Git, BPMN e imagens de tela.
2. A IA extrai requisitos e abre **lacunas**. A interface pergunta até ficar tudo claro.
3. Estratégia: se há código-fonte → análise do repositório. Se não → navegação simulada (web via Playwright, desktop via UI Automation) e mapeamento dos objetos.
4. A IA estrutura o plano, o usuário aprova e a versão é congelada.
5. A IA pergunta se gera Python. O pytest gerado usa `testpilot_kit`, com fallback de localizadores nesta ordem: testid → aria → CSS → XPath → texto → OCR → imagem → Tab → coordenada.
6. A execução roda por scripts determinísticos ou pelo agente IA, com guarda-corpos e aprovação de cliques arriscados.
7. A IA dá o parecer de aceitação. O usuário pode contestar, e então a IA reanalisa, ajusta (vX.1) e reexecuta.
8. O gate de qualidade avalia a história, a IA cria o agendamento, e as falhas viram alertas e relatórios exportáveis (CSV/XLSX/JSON/HTML).

## IA

O provedor é configurável por tarefa, com fallback:
- local: Ollama, LM Studio ou vLLM (API compatível com OpenAI);
- OpenAI, Anthropic, Gemini e Azure OpenAI.

Há também o provedor **heurístico** embutido, que funciona sem nenhuma IA e garante que o app rode totalmente offline. CPF, CNPJ, valores e e-mails são mascarados antes de ir para a nuvem (política configurável).

## Segurança (1.2)

- **Escopo por recurso:** antes de cada função, `invoke()` resolve o projeto dono de cada ID recebido (plano, versão, execução, caso, artefato, agenda, aprovação...) e recusa o que estiver fora do escopo do usuário. Vale para REST e MCP (`core/capability.py`).
- **Runner:** só acessa casos, artefatos e mapeamentos de trabalhos que ele mesmo reservou e ainda está executando.
- **Sessão:** JWT de 15 min + refresh rotativo; MFA TOTP com anti-replay e limite de tentativas; política de MFA obrigatório e de redes permitidas aplicadas pelo servidor.
- **Conteúdo de terceiros** (relatórios e evidências HTML) é servido com CSP `sandbox`. A interface usa CSP restrita (`script-src 'self'`).
- **Git:** URL e branch validados, `--` antes dos argumentos, transportes `ext`/`fd` desligados, hooks desativados.
