# Orqion Provixa 1.4 · Projetos, assistente guiado, replay sem IA e instalação sem administrador

## 1. Projetos como área de trabalho (menu Projetos → Apps em teste)
- Cada app em teste aparece como um cartão com:
  - taxa de aprovação dos últimos 30 dias, execuções, planos, fontes e última execução;
  - busca e o atalho **Testar um app novo (guiado)**.
- Ao abrir o projeto, abas de configuração:
  - **Resumo**: indicadores, tendência, últimas execuções, cobertura por área e próximos passos.
  - **Escopo**: áreas e fluxos, além das sugestões.
  - **Fontes**, **Telas**, **Código**.
  - **Ambientes**: credencial no cofre, segurança ativa, banco de comparação.
  - **Planos**, **Execuções**, **Conformidade**.
  - **Massa UAT**, **Ajustes**.
- O antigo menu BPM saiu da navegação. Os testes de processo continuam disponíveis dentro do projeto.

## 2. Assistente (menu Início → Assistente)
- **Conversa**: responde sobre tudo o que o app fez:
  - execuções, falhas, evidências, planos e status em tempo real;
  - como o próprio Provixa funciona.
  - Pode olhar um projeto só ou o ambiente inteiro.
- **Testar um app novo**: perguntas na ordem em que um QA sênior levanta o contexto:
  - app, URL, ambiente, login;
  - escopo total ou por áreas, caminho feliz, regras, casos negativos;
  - documentos, Git, banco, segurança e modo de preenchimento.
- No fim, o assistente cria o projeto, o ambiente, o escopo e o briefing, e dispara mapeamento, PDD/SDD e plano.
- A senha nunca passa pela conversa. Ela é pedida num formulário próprio e vai direto para o cofre.

## 3. Análises e Evidências (menu Resultados)
- **Análises e painéis**, com filtro por projeto e período (7, 30 ou 90 dias):
  - qualidade;
  - camadas (UI, API, banco, segurança);
  - uso da IA e economia de tokens;
  - operação.
- **Evidências**: as rodadas à esquerda e, à direita, os prints, PDF, Word, vídeo e trace da rodada escolhida.
  Cada arquivo pode ser visto no app, baixado sozinho ou num zip da rodada inteira.
- Ao fim de cada execução:
  - relatório consolidado com sugestões de correção;
  - decisão de efetividade;
  - detecção de tela quebrada, grade sobreposta e texto cortado.

## 4. Replay determinístico (sem IA quando passa)
- O script de ponta a ponta roda sem IA.
- **Se falha**: a IA faz a análise profunda (causa, evidência, correção sugerida).
- **Se passa**: uma checagem de sinais suspeitos, como campo preenchido errado, valor que não fixou ou alerta
  escondido, decide se vale gastar IA. O painel mostra quantas execuções não precisaram de IA.

## 5. Economia de tokens sem perder qualidade
- Requisitos e regras vão para a IA em formato compacto sem perda: os mesmos dados com bem menos caracteres.
- Pergunta idêntica dentro da janela usa o **cache exato**, a custo zero.
- A compressão de texto livre (LLMLingua-2, da Microsoft, opcional) vem desligada. Ela protege códigos, valores e
  nomes de campos, e só atua em textos longos.
- Documentos Office e PDF são convertidos em Markdown (MarkItDown, da Microsoft) antes de virar fonte.
- Os limites ficam em **Administração → Configurações**:
  - controles contra alucinação e repetição: chamadas por minuto, tokens por dia, mesma pergunta repetida,
    disjuntor de falhas;
  - preço por milhão de tokens.

## 6. Provedor de IA por assistente, com teste de conexão
- Em **Administração → IA → Adicionar provedor**, o cadastro tem três etapas:
  1. **Tipo**: OpenAI, Anthropic, Gemini, Azure, Ollama, LM Studio ou outro compatível.
  2. **Conexão**: endereço e chave, com um teste real antes de gravar.
  3. **Modelos e tarefas**.
- A chave vai para o cofre (`cofre://ia/<código>`) e nunca volta para a tela.

## 7. Credencial temporária só para uma execução
- No diálogo **Executar plano**, a opção **Usar outro usuário só nesta execução** serve para validar algo com um
  perfil diferente do usual.
- A senha fica **só na memória do servidor** e é apagada quando a execução termina ou é abortada. Ela não vai para
  o cofre, o banco, os logs, a auditoria ou as evidências. A auditoria registra apenas "credencial temporária
  (usuário xx\*\*\*)".

## 8. Seletores explícitos nos passos
- Além de rótulo, texto e placeholder, um passo pode apontar o elemento direto:
  - `preencher "#auth-email" com "{{usuario}}"`
  - `verificar visível "#plate-found-section"`
  - `preencher "css=.otp-input >> nth=0" com "1"`
  - `xpath=//...`
- Seletor explícito não gera pergunta de "campo não encontrado no mapeamento".

## 9. Instalação por usuário, sem administrador
- `scripts\install-user.ps1` instala em `%LOCALAPPDATA%\Programs\Provixa.IA`:
  - Python e PostgreSQL próprios do usuário, numa porta local;
  - atalhos no Menu Iniciar e na área de trabalho;
  - início automático ao entrar no Windows;
  - entrada em "Aplicativos instalados".
- Os dados ficam em `%LOCALAPPDATA%\Provixa.IA` e as evidências em `%USERPROFILE%\Provixa.IA`.
- `start-user.ps1`, `stop-user.ps1` e `uninstall-user.ps1` iniciam, param e removem a instalação. Ao desinstalar,
  os dados são mantidos, a menos que se use `-RemoveData`.

## 10. Correções feitas ao validar com o Portal de Sinistros
- A análise de prontidão pedia "resultado esperado" para sondas de segurança, que já verificam sozinhas. Corrigido.
- Uma área do escopo sem fluxo criava um caso genérico que tomava o código CT-001 do plano do usuário. Agora:
  - os códigos escritos pelo usuário são reservados;
  - casos repetidos entram uma vez só;
  - um código repetido com conteúdo diferente ganha sufixo.
- O assistente guiado copiava o caminho feliz para todas as áreas. Agora ele fica só na área principal.
- Perguntas automáticas que a análise atual já não levanta saem sozinhas da fila.
- O tempo para abrir página subiu para 45 s (`TP_NAV_TIMEOUT_S`). Apps que carregam CSS e JS de CDN estouravam
  10 s.

O exemplo completo está em `exemplos\sinistros\plano-sinistros.txt`: 14 casos em 4 suítes, cobrindo a abertura e o
acompanhamento do sinistro e o atendimento do analista.
