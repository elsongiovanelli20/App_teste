# Agente FreeFall (opcional) e modo “mouse e teclado reais do Windows” · Provixa.IA 1.4.x

## O que é
O [FreeFall](https://github.com/walidboulanouar/freefall) (MIT, v0.3, Windows em “preview”) é um **agente de tela**.
Um modelo com visão olha a imagem e planeja ações de mouse e teclado. Um portão de segurança julga cada ação antes dela rodar.

No Provixa, ele é o motor de agente `freefall`. O runner faz o papel de **cliente do protocolo v1** do FreeFall
(WebSocket local). O cérebro do FreeFall (`freefall serve`) roda num ambiente Python isolado e é iniciado por caso,
em `127.0.0.1`, numa porta aleatória. Ele recebe um token de dono aleatório, e só aquele caso consegue falar com ele.

| | Embutido | FreeFall |
|---|---|---|
| Entende o passo por | texto da página (DOM) | **imagem** da página + tabela de elementos |
| Bom para | passos escritos, formulários comuns | canvas, gráficos, componentes sem rótulo, arrastar, telas “desenhadas” |
| Custo de IA | baixo (texto) | maior (imagens; ver métrica abaixo) |

## Quando o app usa o FreeFall
No modo automático (o padrão), o app decide por caso. Ele começa pelo script; texto livre vai para o agente embutido; o
FreeFall entra quando o caso é visual ou de gesto, ou quando a automação não conseguiu agir na tela. Nunca troca de motor
por defeito do produto. Detalhes em `NOVIDADES-1.4.md`, seção 16.

## O que o FreeFall vê e o que não vê
- Ele recebe **somente a imagem do navegador do teste** (o screenshot do Playwright) e a tabela de elementos daquela página
  (papel, rótulo, placeholder e posição). Não recebe a sua área de trabalho.
- **Senhas não saem da máquina**. O texto da tarefa usa `{{usuario}}`/`{{senha}}`, e o modelo digita esse marcador.
  O runner troca o marcador pelo valor do cofre só no momento de digitar. A tabela de elementos nunca leva o valor de
  campos de senha, e a tela mostra só pontos.
- A imagem pode conter **dados da tela**, e o mascaramento de texto do Provixa não se aplica a imagens. Use o FreeFall em
  ambientes com dados fictícios, ou aponte-o para um modelo local (Ollama).
- O log do FreeFall (pedidos e respostas do modelo) é **apagado** ao fim de cada caso.

## Limites e aprovações (iguais aos dos outros motores)
- Tempo máximo, orçamento de ações e interrupção pelo usuário.
- Quando o portão do FreeFall pede confirmação, decide a política do Provixa:
  - ação comum segue sozinha;
  - ação **sensível** (enviar, excluir, pagar, confirmar, transferir…) vira **aprovação humana** no Provixa.
- `open` (abrir outros programas ou links) é recusado. O agente age só na página do teste.
- **O veredito é do Provixa, não do agente.** Quando ele diz “done”, o Provixa confere o resultado esperado do plano.

## Quem executa as ações
- **Navegador de teste** (padrão): o mouse e o teclado do Playwright. O seu cursor não é usado.
- **Mouse e teclado REAIS do Windows** (`executor: os`): eventos SendInput, calibrados para a janela do navegador
  e compatíveis com DPI. Serve para apps em que o Playwright não basta: proteção contra automação, plug-ins,
  componentes que só reagem a eventos “de verdade”. A máquina fica ocupada durante o teste. **Se alguém mexer no mouse
  ou trocar de janela, o passo para** (para não clicar ou digitar no lugar errado). Os eventos levam uma marca própria
  (`dwExtraInfo`), e o texto digitado nunca é registrado.

O mesmo modo de entrada existe **sem IA**, para scripts:
- ao executar um plano, escolha **“Mouse e teclado REAIS do Windows”** (`input_mode = os`). Só máquinas numa sessão de
  usuário anunciam a capacidade `os_input`; um serviço do Windows não tem área de trabalho;
- no pacote de automação exportado, use `python executar.py --windows`;
- para simular sem postar nada, use `TP_OS_INPUT_DRYRUN=1`: o kit planeja os eventos e não move o mouse.

## Como ativar
1. Na máquina de execução, rode
   `powershell -ExecutionPolicy Bypass -File install-freefall.ps1 -Source <pasta do FreeFall>`.
   Ele cria `%LOCALAPPDATA%\Provixa.IA\engines\freefall\venv`. Reinicie o runner, que passa a anunciar `freefall`.
2. No Provixa, vá em **Configurações → Motor de IA → Agentes de execução → FreeFall** e escolha:
   - o provedor (código do provedor em Motor de IA, ex.: `openai`);
   - o modelo com visão;
   - o executor;
   - os turnos máximos.
3. A chave do provedor **nunca vai no trabalho**. O runner a pede em `/api/runner/freefall_key` só para um caso de
   agente que ele está executando naquele momento, e só se a política de IA permitir nuvem. Cada entrega é auditada
   (`agents.freefall_key`). A chave vive apenas no ambiente do processo do FreeFall.

Provedores aceitos: OpenAI, Anthropic, Gemini, OpenRouter e Ollama local. Outro endereço “compatível com OpenAI” é
recusado, para a chave não ir a um destino que o FreeFall não sabe usar.

## Métrica de ganho
Ver `NOVIDADES-1.4.md`, seção “FreeFall: métrica de ganho”.
