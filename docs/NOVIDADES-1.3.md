# Orqion Provixa 1.3 · Triagem de falhas, defeitos, quarentena e notificações

Quatro lacunas que mais custavam tempo ao time de QA:
- 30 casos quebrados pela mesma causa viravam 30 investigações;
- não havia como abrir o defeito a partir da falha;
- um teste instável travava a entrega;
- alertas e pedidos de aprovação não avisavam ninguém fora do app.

## 1. Triagem de falhas por causa (menu Avaliar → Triagem de falhas)
- Cada falha recebe uma **assinatura**: a mensagem normalizada (sem ids, números, datas, tempos e query string) mais o
  passo que falhou, sem os valores digitados. Casos com a mesma assinatura formam **um grupo**.
- Cada grupo mostra:
  - os casos afetados e o número de ocorrências;
  - se a falha é **nova nesta execução** ou **recorrente desde o build X**;
  - as regressões e a **causa provável**: possível defeito no produto, manutenção do teste (seletor ou tela mudou),
    ambiente ou infraestrutura, massa de dados.
- A classificação é feita por regras, sem IA e sem custo. No rascunho do defeito, a rota de IA **Diagnóstico de
  falhas** (que antes não era usada) pode refinar a causa e sugerir a correção. Ela usa o modo confidencial: só
  modelo local, se a política exigir.
- O detalhe da execução ganhou a seção **Causas das falhas**.

## 2. Defeitos (Jira, Azure DevOps, GitHub, GitLab)
- **Abrir defeito** gera um rascunho editável com projeto, execução, build, ambiente, passos para reproduzir,
  esperado x obtido, passo que falhou, casos afetados, primeira ocorrência, parecer da IA e link das evidências.
- Pode ser criado direto no rastreador ou só copiado. Também dá para **vincular** um defeito que já existe.
- O defeito fica ligado ao grupo: as próximas ocorrências da mesma causa já aparecem com ele, sem duplicar.
- Configuração em **Configurações → Integrações**. O token fica no cofre; o endereço é validado e não há
  redirecionamentos.

## 3. Quarentena de testes instáveis (Triagem → Quarentena)
- Caso em quarentena **continua rodando** e aparece nos relatórios, mas a falha dele **não bloqueia o gate** de
  qualidade até a expiração (1 a 90 dias, com motivo obrigatório).
- O gate mostra o critério “Em quarentena (não bloqueia)”, e a execução registra quantas falhas ficaram em quarentena.
- Sugestões só para casos que **alternam** de verdade: pelo menos 4 execuções e 2 trocas entre passar e falhar. Um caso
  que falhou só na última execução não é sugerido, porque é provável regressão.

## 4. Notificações (Teams, Slack, Google Chat, webhook)
- Eventos:
  - execução com falha ou regressão (com as causas novas);
  - execução concluída;
  - gate reprovado;
  - **agente aguardando aprovação**;
  - **alertas de observabilidade** (máquina sem sinal, taxa de sucesso baixa, licença vencendo). Antes eles só
    ficavam na tela.
- O Teams usa cartão adaptativo (Workflows); o Slack, blocos com botão; o Google Chat, texto. O webhook genérico
  manda JSON com `X-Provixa-Signature: sha256=HMAC(segredo, timestamp + "." + corpo)` e `X-Provixa-Timestamp`.
- A URL do webhook é tratada como segredo: fica no cofre e a API só mostra o host.
- A entrega vai pela fila: até 4 tentativas para erro de rede, 5xx ou 429; um 4xx falha de vez. O botão **Testar** e o
  histórico de entregas ajudam a configurar.
- A **URL pública** do Provixa (Integrações) é usada nos links das mensagens e dos defeitos.

## Técnico
- Migração 0011:
  - tabelas `run.failure_signatures`, `run.quarantine`, `core.notification_channels` e `core.notification_deliveries`;
  - colunas `failure_signature_id` e `quarantined` em `run.case_runs`;
  - trabalho de fila `notify`;
  - permissões `defects.write` (administrador, líder de QA, analista, desenvolvedor) e `quarantine.manage`
    (administrador, líder de QA).
- 12 capacidades novas, também disponíveis como ferramentas MCP: `triage.*`, `quarantine.*` e `notifications.*`.
- Testes: 34 no backend, incluindo o fluxo completo, os quatro rastreadores com transporte simulado, a assinatura
  HMAC e a regra das sugestões.

## 1.3.1 · Novo nome: Orqion Provixa

O produto passa a se chamar **Orqion Provixa** (antes Orqion Qortex), com um ícone novo: um "P" com o sinal de verificação dentro. O ícone aparece na interface, no favicon, nos atalhos, no instalador e em Programas e Recursos.

Nada muda nos dados:
- O banco, a licença, o cofre e as configurações continuam onde estão. A pasta de dados antiga (`C:\ProgramData\OrqionQortex` ou `C:\ProgramData\TestPilot`) continua em uso se já existir.
- O instalador remove as tarefas, os atalhos e a regra de firewall com o nome antigo e registra as novas: "Orqion Provixa Servidor" e "Orqion Provixa Runner".
- Webhooks de entrada aceitam o cabeçalho novo `X-Provixa-Signature` e continuam aceitando o antigo `X-Qortex-Signature`.
- As notificações de saída passam a assinar com `X-Provixa-Signature`, `X-Provixa-Timestamp`, `X-Provixa-Event` e `X-Provixa-Delivery`. Se você já tinha um receptor que valida `X-Qortex-*`, atualize o nome do cabeçalho nele.
- O aplicativo de autenticação (MFA) continua funcionando. Só os novos cadastros aparecem como "Orqion Provixa".
