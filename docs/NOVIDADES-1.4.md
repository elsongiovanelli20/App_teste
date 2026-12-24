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

## 15. Motor de agente FreeFall, mouse e teclado reais do Windows e exploração de estados no mapeamento

**FreeFall como motor de agente opcional** (`agents.engine = "freefall"`, ver `AGENTE-FREEFALL.md`).
- Agente de tela: vê a imagem do navegador do teste e age por mouse e teclado.
- O runner é o cliente do protocolo v1 do FreeFall. O cérebro roda isolado, com token de dono.
- A chave fica no cofre e é entregue por caso, com auditoria.
- Senhas ficam só nos marcadores `{{usuario}}`/`{{senha}}`.
- Valem os mesmos limites e aprovações dos outros motores.
- O veredito é do oráculo do plano, não do agente.

**Modo de entrada `os`: mouse e teclado REAIS do Windows (SendInput)**, para apps em que o Playwright não serve.
- Calibrado para a janela do navegador e compatível com DPI.
- Para se alguém mexer no mouse ou trocar de janela.
- Nunca registra o texto digitado.
- Disponível ao executar um plano ("Mouse e teclado REAIS do Windows"), como executor do FreeFall e no pacote exportado
  (`executar.py --windows`).
- Simulação sem postar nada: `TP_OS_INPUT_DRYRUN=1`.

**Mapeamento com estados de SPA** (inspirado no Crawljax).
- Além dos links, o mapeamento aciona gatilhos de navegação: abas, `#`, `aria-controls`/`aria-expanded`, `<summary>`,
  botões de abrir menu.
- Nunca aciona submit nem rótulos de risco.
- Desligável com `explore_states: false`.

| App | Telas antes | Telas depois | Elementos antes → depois |
|---|---|---|---|
| Portal de Sinistros (protótipo) | 4 | **8** | 8 → **25** |
| S11 (abas) | 1 | **2** | 2 → 4 |
| S17 (SPA com telas ocultas) | 1 | **2** | 2 → 4 |
| S07 (assistente "Continuar") e S10 (modal sem `aria-haspopup`) | 1 | 1 | sem mudança: são botões de ação, que o mapeamento não aciona por regra |

**Correções encontradas na validação**:
- `tp.wait` agora tem limite de 120 s. A espera pedida pela IA ao agente embutido passa a ser normalizada: "wait 2000" para
  "espere 2 segundos" travava a máquina por 33 minutos.
- O CHECK de `agent.sessions.engine` passou a aceitar `freefall`.

### FreeFall: métrica de ganho
Benchmark com **28 casos** dos 20 apps simulados, mais 2 casos novos em que o Playwright e os seletores não bastam:
um botão desenhado em canvas e um controle que só se move arrastando.

Regras do benchmark:
- mesmos casos e mesmo navegador para todos os motores;
- veredito pelas verificações do plano e pelo gabarito de defeitos intencionais;
- o "done" do agente não conta;
- credenciais fictícias;
- modelo `gpt-6-luna` (o recomendado pelo FreeFall) para os dois agentes;
- preço pela tabela do FreeFall: US$ 0,10 por milhão de tokens de entrada e US$ 0,50 de saída.

| Motor | Entrada | Veredito correto | Tempo mediano/caso | Tempo total | Tokens (entrada/saída) | Custo |
|---|---|---|---|---|---|---|
| Script (kit determinístico) | passos estruturados do plano | **27/28 (96%)** | **7,1 s** | 224 s | 0 | US$ 0 |
| Agente embutido + IA | passos em linguagem natural | 24/28 (86%) | 11,9 s | 356 s | 7,2 mil / 7,4 mil | US$ 0,004 |
| **FreeFall** | passos em linguagem natural | **25/28 (89%)** | 14,8 s | 606 s | 217 mil / 9,9 mil | US$ 0,027 |
| **Script + FreeFall onde o script não alcança** | — | **28/28 (100%)** | — | — | — | — |

Leitura:
- **Ganho real do FreeFall**:
  - casos que nenhum outro motor resolveu: o controle de arrastar (S22);
  - upload sem seletor (S08), resolvido com o arquivo da massa respondendo ao seletor de arquivos;
  - o formulário de pagamento (S20 CT-002), em que o embutido não preencheu "Titular".
  - Como reserva do script, leva o acerto de **96% para 100%**.
- **Custo do ganho**: cerca de **30 vezes mais tokens** que o embutido (imagens) e cerca de 2,7 vezes o tempo do script.
  Ainda assim, ~US$ 0,001 por caso.
- **Onde o FreeFall errou**:
  - S06: entrou em laço e estourou o orçamento de ações;
  - S07 e S20 CT-001: o modelo devolveu resposta vazia ("the planner returned no text").
  - Não houve falso positivo do agente: o oráculo pegou os três.
- **Com `gpt-4.1-mini`**, o FreeFall errou a mira em canvas e arrastar (15 turnos sem concluir). O modelo importa mais que
  o motor.
- Limite do benchmark: **uma rodada por motor**. A diferença entre embutido (86%) e FreeFall (89%) é de 1 caso e não é
  estatisticamente conclusiva. Já o arrastar (S22) se repetiu em todas as 4 rodadas: o FreeFall resolveu e os outros não.
  No canvas (S21), o script e o embutido também acertaram, usando o OCR do kit como recurso de reserva.

Recomendação:
- manter o **script como padrão**;
- usar o **FreeFall como reserva** para casos em que o script fica bloqueado: telas desenhadas, arrastar, componentes sem
  rótulo, upload sem seletor;
- em ambientes com dados reais, usar o FreeFall só com modelo local, porque ele envia imagens da tela.

### Web crawling open source: comparação
| Ferramenta | Licença | Para que serve | Serve ao Provixa? |
|---|---|---|---|
| Crawl4AI | Apache-2.0 | página → markdown para LLM, extração | Não para mapear telas de teste: produz conteúdo, não elementos acionáveis nem localizadores |
| Firecrawl | AGPL-3.0 (núcleo) | raspagem/markdown como serviço | Não: AGPL contamina um produto distribuído, e o recurso anti-bot é da versão em nuvem |
| Crawlee (Python) | Apache-2.0 | fila, repetição, concorrência, sessões sobre Playwright | Útil só se o mapeamento passar de centenas de telas; hoje o crawler é sequencial e suficiente |
| Katana (ProjectDiscovery) | MIT | descoberta de endpoints/JS para segurança | Sim, como opção futura para os testes de segurança (superfície de API), não para o mapeamento de UI |
| Crawljax | Apache-2.0 (Java) | grafo de estados de apps AJAX acionando eventos | **A ideia é a que falta**: aplicada ao crawler do Provixa (exploração de estados acima), sem trazer Java |

## 16. O app escolhe o motor sozinho, caso a caso (`agents.engine = "auto"`, novo padrão)
As regras estão em `runner/tprunner/router.py`. Cada escolha fica registrada no caso: há um log
"Motor escolhido/trocado… Motivo…" e `quality.engine_route`.

1. **Passos do plano → script.** É o mais rápido, barato e repetível.
2. **Passo em texto livre → agente embutido**, que lê a página como texto e é barato.
   Se o caso pede algo **visual ou de gesto** (arrastar, desenhar, assinatura, canvas, gráfico, mapa, deslizar…),
   vai direto para o **FreeFall**.
3. **Quando a automação não consegue agir** (elemento não encontrado, passo sem tradução, IA não soube), o motor sobe:
   script → FreeFall e embutido → FreeFall.
   - O caso é refeito desde o início, com os passos numerados a partir de 1001, 2001…, para a 1ª tentativa continuar visível.
   - O veredito continua sendo o oráculo do plano.
   - O caso fica marcado "automação a revisar".
4. **Nunca troca de motor por falha do produto** (esperado não apareceu, erro de JavaScript, 5xx), de ambiente ou de massa:
   outro motor só esconderia o defeito.
5. **O FreeFall não entra** sem estar instalado na máquina, sem provedor liberado ou em ambiente de produção com provedor em
   nuvem (ele envia imagens da tela).
   - Uma execução iniciada como **"Só script Python"** nunca troca de motor.
   - O modo padrão da tela de execução passou a se chamar **"Automático (recomendado)"**.

Instalações que estavam com o motor padrão (embutido) passaram a "auto" (migração 0019). Quem escolheu outro motor de
propósito mantém a escolha.

Validação pelo app, com a fila real:

| Plano | Caminho escolhido pelo app | Resultado |
|---|---|---|
| S01 (passos simples) | script | aprovado, sem IA |
| S21 (botão em canvas) | script, que resolveu com o OCR do kit | aprovado, sem IA |
| S22 (arrastar) | script parou no passo "arrastar" → **FreeFall** (motivo: ação visual) | aprovado, passos 1001+ |
| S20 (defeito intencional) | script; **não trocou** ("falha de produto: mantém o resultado") | defeito reprovado nas 10 linhas |
