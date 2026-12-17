# Agente PicoClaw (opcional) · Orqion Provixa 1.2.1

## O que é e quando vale a pena
O [PicoClaw](https://github.com/sipeed/picoclaw) (MIT, binário Go, pré-1.0) é um **orquestrador de agente**: um laço
“pensar → usar ferramenta → observar”. Ele **não é um modelo de IA**: usa o provedor configurado nele mesmo.

| Uso | Ganho? | Por quê |
|---|---|---|
| Ler fontes, gerar plano, gerar código, parecer da IA | **Não** | O Provixa já tem roteamento de IA por tarefa (local/nuvem), com mascaramento de dados, “confidencial só local”, orçamento e registro de chamadas. Passar isso pelo PicoClaw tiraria esses controles. |
| Evidências (prints, vídeo, HAR, JUnit, relatórios) | **Não** | São geradas de forma determinística pelo runner; IA não melhora. |
| **Executar casos abertos/longos em modo agente** | **Sim, como opção** | Para casos sem passos estruturados ou com muitas telas, um laço de agente com modelo forte resolve mais do que o interpretador embutido. |

Por isso o motor padrão continua **Embutido**. O PicoClaw é uma opção por instalação.

## Como ativar
1. Na máquina de execução: instale o `picoclaw` no PATH (ou informe `picoclaw_exe` na configuração do runner) e configure
   o provedor de IA dele (`~/.picoclaw/config.json`, ou `picoclaw_config` na configuração do runner).
   Opcional: `picoclaw_model` para escolher o modelo.
2. No Provixa: **Configurações → Motor de IA → Agentes de execução → PicoClaw**. Ali também ficam o tempo máximo,
   os limites de ações e as palavras que exigem aprovação humana.
3. Uma máquina pode forçar o motor com `TP_AGENT_ENGINE=builtin|picoclaw`.

## Garantias de segurança
- **Ponte local**: o servidor MCP (`python -m tprunner.mcp_tools`) não recebe o token do runner nem segredos.
  Ele fala só com uma ponte HTTP em `127.0.0.1`, com porta aleatória e token de uso único por caso.
- **Toda ação passa pela ponte antes de rodar**: interrupção pelo usuário, tempo máximo, limite de ações por caso e
  **aprovação humana** para cliques sensíveis (enviar, excluir, pagar, transferir… e as palavras configuradas).
  Uma ação negada não é executada, e o caso termina como *bloqueado*.
- O PicoClaw roda com o ambiente limpo (sem `TP_RUNNER_TOKEN`), com workspace próprio e `restrict_to_workspace`.
  A configuração temporária é apagada ao final.
- Só são enviadas evidências de arquivos dentro da pasta da execução.
- Atenção: o PicoClaw usa a IA configurada nele, **fora** do mascaramento e do orçamento do Provixa. Para dados
  sensíveis, aponte-o para um modelo local.

## Ferramentas disponíveis ao agente
`testpilot_open`, `testpilot_click`, `testpilot_fill`, `testpilot_select`, `testpilot_check`, `testpilot_expect_text`,
`testpilot_wait`, `testpilot_page_text`, `testpilot_screenshot` e `testpilot_finish`. Cada ação vira um passo com print,
visível ao vivo, no parecer e nos relatórios, como no agente embutido.

## Referências
- https://github.com/sipeed/picoclaw
- https://www.mintlify.com/sipeed/picoclaw/features/mcp
- https://pkg.go.dev/github.com/sipeed/picoclaw@v0.2.4
