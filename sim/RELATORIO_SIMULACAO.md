# Relatório da simulação ponta a ponta · TestPilot AI

Executado em 28/11/2026 22:25 · **79 de 79 verificações passaram**

| # | Verificação | Resultado | Detalhe |
|---|---|---|---|
| 1 | Migrações aplicadas em banco novo | ✅ | Migrações aplicadas: 8 |
| 2 | Gerador criou par de chaves Ed25519 do emissor | ✅ | LIy+i0RanO2n… |
| 3 | Sem licença: estado 'missing' e código da instalação exibido | ✅ | TPA-AGFM-TIKB-ZBKF-GW3W |
| 4 | Chave emitida para outra máquina é recusada | ✅ | Esta chave foi emitida para outra instalação (TPA-AAAA-BBBB-CCCC-DDDD) |
| 5 | Chave adulterada é recusada (assinatura) | ✅ |  |
| 6 | Arquivo .lic do gerador ativa a instalação | ✅ | 202 dias, 13 módulos |
| 7 | Senha fraca recusada no primeiro administrador | ✅ |  |
| 8 | Segundo 'primeiro administrador' é bloqueado | ✅ |  |
| 9 | Login retorna que MFA precisa ser configurado | ✅ |  |
| 10 | Com MFA ligado, nada funciona antes do código | ✅ |  |
| 11 | Código TOTP correto libera a sessão | ✅ |  |
| 12 | 5 tentativas erradas bloqueiam a conta | ✅ |  |
| 13 | Diretório raiz: teste de gravação | ✅ | /tmp/tp_sim/raiz · 30.4 GB livres |
| 14 | Projeto cria a estrutura de pastas no diretório raiz | ✅ |  |
| 15 | Fonte processada e requisitos extraídos | ✅ | AC-1, AC-2, REQ-030, REQ-040, RN-22 |
| 16 | Busca textual em português nas fontes | ✅ |  |
| 17 | Faltando informação, a IA não gera o plano e pergunta | ✅ | 2 perguntas: base_url, expected |
| 18 | Respostas aplicadas: URL no ambiente e resultado esperado no caso | ✅ |  |
| 19 | Com tudo claro, o plano é gerado com a resposta incorporada | ✅ |  |
| 20 | Estratégia de automação escolhida (navegação web sem Git) | ✅ | O app web está acessível: a IA navega pelas telas e extrai id, CSS, XPath, ordem de Tab, posição e recorte de imagem de cada elemento. |
| 21 | IA orienta sobre CAPTCHA (chaves de teste ou header de liberação) | ✅ |  |
| 22 | Plano com login: IA pede a credencial de teste antes de gerar | ✅ | Os testes envolvem login. Qual usuário e senha de teste devo usar? (responda no formato us |
| 23 | Credencial guardada no cofre e ligada ao ambiente (não aparece em texto) | ✅ |  |
| 24 | Plano gerado com suítes, casos e rastreabilidade | ✅ | 4 suítes, 7 casos, cobertura 5/5 |
| 25 | Perfil desenvolvedor não pode aprovar plano | ✅ |  |
| 26 | Aprovação pergunta se pode gerar o código | ✅ |  |
| 27 | Código Python gerado e verificado (sintaxe) | ✅ | 12 arquivos em /tmp/tp_sim/raiz/ERP-FIN/codigo/contas_a_pagar/v1/r1 |
| 28 | Script usa a linguagem determinística do kit | ✅ |  |
| 29 | Runner online com telemetria (CPU, RAM, disco) | ✅ | caps=python,http,browser,agent cpu=0.0% ram=9.0% |
| 30 | Navegou pelas telas sem enviar formulários | ✅ | 3 telas · {'live': {'pages': 3, 'objects': 7, 'image_anchors': 7}} |
| 31 | Botão com data-testid, CSS, XPath, texto, imagem e coordenada | ✅ | testid → css → xpath → text → image_anchor → coordinates |
| 32 | Campo com ordem de Tab e posição na tela | ✅ | Tab 2 · {'h': 21, 'w': 185, 'x': 32, 'y': 201} |
| 33 | Código regenerado leva os recortes de imagem para clique por imagem | ✅ | 7 recortes |
| 34 | Agente pediu aprovação para ação sensível | ✅ | Ação sensível: Clique em "Enviar relatório" |
| 35 | Monitor ao vivo mostrou casos em andamento | ✅ |  |
| 36 | CAPTCHA com chave real: teste pausou e pediu uma pessoa (sem tentar resolver sozinho) | ✅ | Desafio recaptcha com chave real na tela (sitekey a1b2c3d4-real-site-key-0000). Resolva na tela da máquina de teste e co |
| 37 | Execução 1 concluída: todos os casos passaram | ✅ | {"CT-001": "passed", "CT-002": "passed", "CT-003": "passed", "CT-004": "passed", "CT-005": "passed", "CT-006": "passed", "CT-007": "passed"} |
| 38 | CAPTCHA com chave de TESTE oficial: segue sem intervenção | ✅ |  |
| 39 | Passos registrados com estratégia de localização e prints | ✅ | 1:url, 2:css, 3:css, 4:css, 5:testid, 6:text |
| 40 | Evidências gravadas no diretório raiz da execução | ✅ | /tmp/tp_sim/raiz/ERP-FIN/execucoes/2026-11-28_E-1000/evidencias/CT-001 |
| 41 | Relatório HTML e JUnit XML gerados | ✅ |  |
| 42 | IA deu parecer de aceitação para cada caso | ✅ | {"acceptable": 7, "not_acceptable": 0, "uncertain": 0, "contested": 0} |
| 43 | Regressão detectada comparando com a execução anterior | ✅ | regressões=['CT-003'] baseline=E-1000 |
| 44 | Diagnóstico do erro aponta o valor esperado x obtido | ✅ | GET /api/juros?valor=1250&dias=30: resposta não contém "12.38". Resposta: {"valor":1250.0,"dias":30,"juros":18.75} |
| 45 | Gate da história FIN-1312: não aceitável (regressão) | ✅ | Critérios de aceite: ok; Regressão: blocking; Falhas novas: ok; Parecer de aceitação: blocking; Casos bloqueados: ok |
| 46 | IA concordou e registrou o motivo | ✅ | Reanalisado com o critério do usuário: O histórico precisa mostrar "Centro de custo" (regr |
| 47 | Plano ganhou versão ajustada v1.1 aguardando aprovação | ✅ |  |
| 48 | Reexecução automática encontrou o defeito real | ✅ | E-1002: Texto esperado não apareceu: "Centro de custo" |
| 49 | Regra de aceitação aprendida para os próximos pareceres | ✅ |  |
| 50 | Histórico da contestação completo (IA → usuário → IA) | ✅ |  |
| 51 | IA criou agendamento com justificativa e próxima execução | ✅ | Regressão Contas a Pagar · 0 1 * * 1-5 · 7 casos levam cerca de 1 min. Madrugada em dia útil evita us |
| 52 | Usuário alterou horário e prioridade | ✅ |  |
| 53 | Restaurar sugestão da IA desfaz a alteração | ✅ |  |
| 54 | Conflito entre projetos no mesmo horário detectado com sugestão | ✅ | “Regressão Contas a Pagar” e “Regressão API RH” disputam capacidade (3 vagas) às 01:00. Sugestão: mover “Regressão Contas a Pagar” 20 min. |
| 55 | Linha do tempo de ocupação das próximas horas | ✅ |  |
| 56 | Servidor MCP lista as ferramentas (uma por capacidade) | ✅ | 102 ferramentas |
| 57 | Ferramenta MCP chamada com token de API devolve dados | ✅ |  |
| 58 | MCP respeita permissões do usuário do token | ✅ | { "ok": false, "error": "permission_denied", "message": "Permissão necessá |
| 59 | Saúde: banco, fila, máquinas, diretório raiz e licença | ✅ |  |
| 60 | Indicadores 24 h com série por hora | ✅ | 3 execuções, 15 casos, sucesso 0.8667 |
| 61 | Logs de erro pesquisáveis | ✅ |  |
| 62 | Trilha de auditoria íntegra (cadeia de hashes) | ✅ | 49 registros |
| 63 | Aprovação do plano registrada na auditoria | ✅ |  |
| 64 | Execuções do projeto exportadas em Excel (XLSX) | ✅ | 5500 bytes |
| 65 | Casos com falha exportados em CSV (filtro por status) | ✅ | 2 linhas |
| 66 | Logs do período exportados em HTML imprimível (filtro por componente) | ✅ |  |
| 67 | Telemetria das máquinas exportada em JSON | ✅ |  |
| 68 | Exportação respeita permissões (desenvolvedor não exporta auditoria) | ✅ |  |
| 69 | Login com MFA pela interface e navegação por todas as telas | ✅ | 20/20 telas · prints em sim/telas |
| 70 | Nenhum erro de JavaScript nas telas | ✅ |  |
| 71 | Exportação pela interface baixa o arquivo | ✅ | testpilot_executions_2026-10-30_2026-11-29.xlsx |
| 72 | Módulo não contratado fica indisponível (agenda) | ✅ |  |
| 73 | Limite de usuários da licença respeitado | ✅ |  |
| 74 | Chave mais antiga não substitui a atual | ✅ |  |
| 75 | Com a licença vencida, as funções retornam 423 (bloqueado) | ✅ | Licença expirada |
| 76 | Runners não recebem trabalho com a licença vencida | ✅ |  |
| 77 | Tela de licença continua acessível ao administrador | ✅ |  |
| 78 | Nova chave desbloqueia na hora | ✅ | 365 dias |
| 79 | Voltar o relógio do servidor é detectado e bloqueia | ✅ | Alteração no relógio ou no estado da licença detectada. Insira a chave novamente. |
