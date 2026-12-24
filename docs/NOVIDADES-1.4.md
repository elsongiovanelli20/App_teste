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

## 9. Navegador do próprio usuário (sistemas que bloqueiam o Playwright)
- No diálogo **Executar plano**, o campo **Navegador** tem estas opções:
  - **Automático** (padrão): navegador isolado ou janela anônima, conforme a decisão do projeto (veja a seção 10).
  - **Navegador de teste isolado**.
  - **Janela anônima/InPrivate** do Chrome ou Edge.
  - **Meu navegador**: o Chrome ou Edge instalado, com um perfil de testes próprio.
  - **Meu navegador já aberto**: o Provixa.IA conecta à janela que está aberta e, se ela não estiver, abre.
- Nos modos do navegador do usuário, o Chrome ou Edge real abre **sem as marcas de automação** que sistemas anti-robô
  procuram (`--enable-automation`, `navigator.webdriver`).
- O perfil de testes é separado do perfil pessoal, porque o Chrome não permite automação no perfil padrão. Entre uma vez
  nos seus sistemas por ele (SSO, 2FA) e os logins continuam valendo.
- O atalho **Provixa.IA · Meu navegador de testes**, no Menu Iniciar, abre esse perfil. A porta de depuração fica só em
  127.0.0.1.
- Nesses modos os casos rodam um por vez, na janela visível. No modo conectado não há vídeo (prints, trace e logs
  continuam), e o Provixa.IA não injeta relógio, cursor nem headers no navegador do usuário: só na aba do teste.

## 10. Janela anônima/InPrivate decidida na geração do plano
- Ao gerar o plano, o Provixa.IA lê as fontes. Se elas indicam que o app só abre (ou deve ser testado) em janela anônima
  ou InPrivate, os casos web passam a rodar assim. Menções negadas, como "não precisa abrir em janela anônima", são
  ignoradas.
- O motivo fica no projeto, em **Ambientes e acesso → Navegador dos casos web**. Ali dá para deixar automático ou forçar
  sempre ou nunca. O assistente guiado também pergunta isso.
- Um caso pode pedir sozinho, com a linha `- navegador: anônimo` no plano.
- Implementação: Chrome com `--incognito`, Edge com `-inprivate`, sempre sem marcas de automação.

## 11. Massa de dados gerada quando o plano não traz valores
- Passo sem valor é completado pelo Provixa.IA de acordo com o que o caso testa. Contam como passo sem valor:
  `preencher "CPF"`, `com ""`, `{{massa}}`, `<cpf>` e `?`.
- **Caso positivo**: valores válidos e coerentes entre si (mesma pessoa, mesmo veículo).
- **Caso negativo**: um valor inválido do campo citado, com o motivo (dígito verificador errado, data futura, e-mail sem
  domínio...).
- O tipo do campo vem do contrato de campo, do rótulo ou do id técnico. Por exemplo, `#full-name-found` vira nome,
  `#phone-found` vira telefone e `#data-hora` vira data e hora.
- Documentos têm dígito verificador correto e não pertencem a ninguém de propósito; textos levam a marca
  [MASSA PROVIXA]. Valores escritos pelo usuário e credenciais `{{usuario}}`/`{{senha}}` nunca são trocados.
- **Planos → Massa de dados** mostra, campo a campo, os valores **válidos**, os **limites** (tamanho máximo, data de
  hoje) e os **inválidos com o motivo**, pela técnica de partição de equivalência e valor-limite. Mostra também o que foi
  gerado em cada caso.

## 12. Instalação por usuário, sem administrador
- `scripts\install-user.ps1` instala em `%LOCALAPPDATA%\Programs\Provixa.IA`:
  - Python e PostgreSQL próprios do usuário, numa porta local;
  - atalhos no Menu Iniciar e na área de trabalho;
  - início automático ao entrar no Windows;
  - entrada em "Aplicativos instalados".
- Os dados ficam em `%LOCALAPPDATA%\Provixa.IA` e as evidências em `%USERPROFILE%\Provixa.IA`.
- `start-user.ps1`, `stop-user.ps1` e `uninstall-user.ps1` iniciam, param e removem a instalação. Ao desinstalar,
  os dados são mantidos, a menos que se use `-RemoveData`.

## 13. Correções feitas ao validar com o Portal de Sinistros
- A análise de prontidão pedia "resultado esperado" para sondas de segurança, que já verificam sozinhas. Corrigido.
- Uma área do escopo sem fluxo criava um caso genérico que tomava o código CT-001 do plano do usuário. Agora:
  - os códigos escritos pelo usuário são reservados;
  - casos repetidos entram uma vez só;
  - um código repetido com conteúdo diferente ganha sufixo.
- O assistente guiado copiava o caminho feliz para todas as áreas. Agora ele fica só na área principal.
- Perguntas automáticas que a análise atual já não levanta saem sozinhas da fila.
- O runner travava casos com traceback grande, porque a saída do pytest ia para um pipe que só era lido no fim. Agora
  ela vai para um arquivo.
- Seletores explícitos passaram a valer também em marcar, verificar visível e verificar habilitado.
- O modo "usuário real" acusava obstrução quando uma barra fixa (rodapé) cobria o campo. Agora ele centraliza o campo,
  como uma pessoa rolaria a tela, e só então decide.
- Caso de agente sem IA que interprete o passo fica **bloqueado (não executado)**, e não "falhou".
- A liberação passa a ser **não liberar** também quando há:
  - vulnerabilidade comprovada (XSS, acesso sem login...);
  - smoke quebrado;
  - mais de 30% de falhas de produto.
- A taxa de aprovação conta só os casos concluídos. Execuções interrompidas não entram.
- Áreas do escopo são associadas pelas palavras do nome: "BPM/Análise" casa com "Atendimento e análise (BPM)".
- A pergunta de campo não mapeado é feita uma vez por campo, listando os casos que o usam.
- As abas do projeto quebram a linha em vez de esconder as últimas.
- O tempo para abrir página subiu para 45 s (`TP_NAV_TIMEOUT_S`). Apps que carregam CSS e JS de CDN estouravam
  10 s.
- Exceção JavaScript não tratada durante um passo **reprova o passo** (antes o caso podia passar com a tela quebrada).
  Para desligar: `TP_FAIL_ON_PAGEERROR=0`.
- Erro de favicon ausente não conta mais como erro de JavaScript.
- A triagem mantém o texto entre aspas: "202412-003 não encontrado" e "202408-006 não encontrado" são defeitos
  diferentes, não um só.
- Falhas de segurança (XSS, acesso sem login, upload proibido aceito) e exceções JavaScript são classificadas como
  defeito de **produto**.
- Efetividade mais honesta:
  - o requisito só conta como exercitado se o caso concluiu (passou ou falhou);
  - caso bloqueado pela ferramenta pesa na dimensão "ambiente";
  - listagem de pasta do servidor e arquivos (.md, .png, .pdf...) não contam como telas.
- Regressão só é marcada quando a execução de referência usou o mesmo critério de avaliação. Se a ferramenta passou a
  reprovar algo novo (ex.: exceção JavaScript), isso não aparece como regressão do app.
- A decisão de liberação conta defeitos distintos (a mesma causa em 3 casos é 1 defeito), cada um com nome legível.
  Falha sem causa provável vai para análise e não conta como defeito de produto.
- A sonda de XSS não gera mais um 404 falso no console do app.
- A página Evidências abre direto na última rodada concluída.
- O rótulo do plano não repete a versão ("v1 v1").

O exemplo completo está em `exemplos\sinistros\plano-sinistros.txt`: 17 casos em 4 suítes, cobrindo a abertura e o
acompanhamento do sinistro e o atendimento do analista. Inclui oráculos de conteúdo (a revisão não pode mostrar
"Não informado"), verificação restrita ao card do sinistro, 2FA com dígito zero e placa no padrão antigo (RN-01).

## 14. Pacote de automação completo, massa de 10 casos e correções desta leva

**Pacote Python de cada plano** (Código gerado → Baixar .zip): pasta no padrão de automação em Python —
`executar.py` (parâmetros `--base-url`, `--casos`, `--linhas`, `--visivel`, `--humano`, `--verificar`, `--sem-perguntas`),
`tests/` (um arquivo por caso), `dados/massa.xlsx` + CSV por caso (aba LEIA-ME e dicionário com a **origem de cada valor**),
`anexos/` (arquivos das fontes ou fictícios marcados como FAKE), `fontes/` (só as fontes do plano, nunca as confidenciais),
`config/ambiente.exemplo.env`, `lib/testpilot_kit` embutido e `relatorios/<data>/resumo.html` ao final.
- Caso com `massa: 10` (ou `tipo: ponta a ponta`) roda uma vez por linha da planilha; o resultado do caso agrega as linhas.
- Valores da massa: linha 1 = plano; demais vêm das **fontes** (ex.: placas listadas na documentação), da **dica do campo na
  própria tela** (texto de ajuda/placeholder capturado no mapeamento) ou de dado sintético válido (nome, CPF, telefone, data...).
  Sem fonte para variar (consulta, código, opção) o valor do plano é mantido — inventar daria falso defeito.
  Texto esperado que contém o valor preenchido acompanha a linha ("Cadastro concluído para {{nome}}").
- **Autoteste do pacote** (botão "Executar autoteste"): o Provixa.IA extrai o zip numa pasta limpa, roda `executar.py` como
  o usuário rodaria e separa erro do script, localizador não encontrado e falha do app.

**Novas diretivas do caso**: `massa: N`, `depende de: CT-xxx` (o dependente fica *bloqueado* com a causa real quando o
pré-requisito falha), `javascript: registrar`, `verificações: continuar`, `capturar protocolo "#seletor"` → `{{protocolo}}`.

**Avisos de qualidade do plano** (na tela do plano): começo direto em etapa interna por URL, regra citada que não está nas
fontes, dependência inexistente, `{{protocolo}}` usado antes de capturar.

**Repetibilidade** (Projeto → Navegador → Controles): relógio fixo, semente de `Math.random`, fuso e viewport.
A semente torna o comportamento aleatório do app reproduzível — não o elimina.

**PDD/SDD gerados das fontes** quando o projeto não tem: pré-visualização e download Word/Markdown em Fontes.

**Correções**: evidências (vídeo em branco, visualizador de logs), triagem (abrir defeito × ver detalhes), parecer da IA,
validação da entrega, relatórios/exportação, motivos dos alertas do Painel, vários planos por projeto, botão voltar e
painéis no lugar de navegação, janelas de envio de fontes, clonagem Git (data do commit), verificação de texto que pegava
cópia oculta da SPA, envio de arquivo que ignorava o seletor explícito, mensagens de botão desabilitado.

**Fila de trabalhos**: o servidor só reserva o que consegue executar (antes reservava sem vaga e o trabalho podia rodar em
dobro), no máximo metade das vagas para trabalhos longos de IA (a leitura de fontes não fica parada atrás da geração de
PDD/SDD), sem geração de documentos duplicada e, ao reiniciar, os trabalhos que ficaram reservados voltam na hora para a fila.

**Início automático**: o servidor sobe ao entrar no Windows (atalho em Inicializar + tarefa "manter no ar" a cada 5 min) e o
runner tem gatilho de logon. Agendamento vencido com a máquina desligada dispara uma vez quando o servidor volta.
