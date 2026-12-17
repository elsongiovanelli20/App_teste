# Orqion Provixa 1.2: segurança, visual novo e recursos de conta

A versão 1.2 corrige falhas de segurança encontradas na revisão da 1.1, renova a interface e acrescenta recursos de autogestão de conta. A atualização aplica a migração `0009_security_hardening.sql` automaticamente e mantém todos os dados.

## Antes de atualizar: o que muda no comportamento

| Mudança | Impacto | O que fazer |
|---|---|---|
| Webhooks (`/api/hooks/...`) exigem segredo | Webhook sem segredo configurado passa a responder 401. Na 1.1 ele disparava execuções sem autenticação. | Cadastre o segredo do webhook no repositório do projeto e configure o mesmo valor no GitHub/GitLab/Azure DevOps. |
| Configuração inicial só no próprio servidor | Ativar a licença e criar o 1º administrador só funciona por `http://localhost:8470`. | Faça a configuração inicial na máquina do servidor. Para configurar remotamente, defina `TP_SETUP_TOKEN` e envie o cabeçalho `X-Setup-Token`. |
| A política "MFA obrigatório" é imposta pelo servidor | Usuários sem MFA, com a política ligada (padrão), só conseguem cadastrar o MFA. Antes a exigência era ignorada. | Avise o time: no próximo login cada pessoa configura o app autenticador (leva 1 minuto). |
| Usuário restrito a alguns projetos | Não acessa mais recursos de outros projetos pelo ID. Com acesso a 2 ou mais projetos, as listas pedem o projeto. | Nada a fazer: as telas já enviam o projeto selecionado. Integrações via MCP/CI com usuário restrito devem informar `project_id`. |
| `/api/docs` e `/api/openapi.json` | Só existem com `TP_DEV_MODE=true`. | Use `/api/cap` (lista de funções) ou o MCP. |
| Tokens de API | A validade vai de 1 a 365 dias (antes podia ser infinita). Um token não cria outro token. | Renove anualmente os tokens de CI. |

## Segurança: o que foi corrigido

### Críticas
1. **Execução de comandos pelo Git (RCE como SYSTEM).** Uma URL ou branch começando com `-` (ex.: `--upload-pack=...`) virava opção do `git clone/fetch`. Agora URL e branch são validados, o `git` recebe `--` antes dos argumentos, os transportes `ext::`/`fd::` ficam desligados, os hooks do repositório nunca rodam e não há redirecionamento HTTP.
2. **Vazamento de segredos do cofre pelo Git.** Qualquer usuário com `sources.write` podia ligar um repositório de um servidor dele a qualquer segredo do cofre (ex.: a chave da OpenAI) e recebê-lo no cabeçalho `Authorization`. Agora só segredos do tipo `git` (ou um administrador), e só por HTTPS.
3. **Escopo de projeto contornável.** Um usuário com acesso a um só projeto lia e alterava planos, execuções, código, agendas, aprovações etc. de outros projetos passando o ID do recurso. Agora `invoke()` resolve o projeto dono de cada ID (`plan_id`, `execution_id`, `artifact_id`, `schedule_id` e mais 15 tipos) antes de executar, para REST e MCP. Arquivos de evidência e o relatório HTML também respeitam o escopo.
4. **Webhooks sem autenticação** quando o projeto não tinha segredo: qualquer pessoa na rede disparava execuções. Agora o segredo é obrigatório, a resposta é igual para projeto inexistente e assinatura errada (não revela as chaves dos projetos), e a mesma entrega não é processada duas vezes (`X-GitHub-Delivery`).
5. **MFA desligável por sessão roubada.** `auth.mfa_setup` desligava o MFA na hora. Agora, com MFA ativo, a troca de aparelho exige o código atual, e o MFA antigo vale até o novo ser confirmado.
6. **Política "MFA obrigatório" não era imposta.** Só a interface conhecia a política, e mesmo ela a ignorava. Agora o servidor restringe a sessão ao cadastro do MFA.

### Altas
7. **Runner podia mexer em trabalhos de outros runners.** Qualquer máquina cadastrada concluía trabalhos, enviava eventos/evidências e baixava código gerado de qualquer projeto. Agora cada rota confere se o trabalho está reservado para aquela máquina.
8. **XSS armazenado no relatório HTML.** Rótulo da versão, status e código entravam sem escape, e o `escape` usado não tratava aspas (injeção de atributo no JUnit). Agora tudo é escapado, e relatórios e evidências HTML são servidos com `Content-Security-Policy: sandbox` (origem isolada, sem scripts).
9. **Força bruta no MFA.** Não havia limite de tentativas do código de 6 dígitos. Agora 5 erros encerram a sessão, há limite por minuto, e o mesmo código não serve duas vezes (anti-replay).
10. **Corrida na configuração inicial.** Com `-ListenOnNetwork`, qualquer máquina da rede podia criar o primeiro administrador antes do dono. Agora só pelo localhost ou com `TP_SETUP_TOKEN`.
11. **Chave-mestra do cofre legível.** A DPAPI usa o escopo da máquina, então qualquer conta local que leia `master.key` consegue decifrá-la. O arquivo agora fica restrito a Administradores e SYSTEM.

### Médias e baixas
- Limite de requisições por IP no login, refresh e setup (429 com `retry_after`), além do bloqueio de conta que já existia.
- Política `allowed_cidrs` (redes permitidas) passa a valer de fato no login, nas sessões e nos tokens de API. O localhost nunca é bloqueado, e o servidor recusa salvar uma faixa que tranque o próprio administrador.
- Tempo de resposta igual para e-mail inexistente (impede descobrir usuários pelo tempo).
- Senhas: recusa senhas comuns, repetitivas ou que contenham o nome ou o e-mail.
- Não é possível desativar a si mesmo nem remover o último administrador. Mudar os perfis de alguém encerra as sessões dele.
- Cabeçalhos: `Content-Security-Policy`, `Permissions-Policy`, `Cross-Origin-Opener/Resource-Policy`, `Cache-Control: no-store` na API e HSTS quando servido por HTTPS.
- Uploads com tamanho máximo (fontes 200 MB, evidências 300 MB), nome de arquivo saneado e tipo de evidência validado.
- Runner: o pacote de artefato é conferido antes de extrair (zip slip).
- A auditoria nunca grava senhas, códigos, tokens nem XML do BPMN.

## Novos recursos

- **Minha conta** (avatar no rodapé do menu): troca de senha (encerra as outras sessões), ativação do MFA e troca de aparelho, **sessões abertas** com navegador e IP, e encerramento remoto.
- **Tokens de API** com validade escolhida e **escopo por permissão** (ex.: um token de CI que só inicia execuções).
- **Redefinir MFA** de um usuário que perdeu o aparelho (administrador).
- **Redes permitidas** editáveis em Usuários e acesso → Políticas de segurança.
- **Paleta de comandos** (`Ctrl+K`): vai para qualquer tela, troca de projeto, alterna o tema e sai da sessão.
- **Tema claro, escuro ou automático** (botão no rodapé do menu).
- **Interface responsiva:** em telas estreitas o menu vira gaveta, com barra superior.
- Novas funções (REST e MCP): `auth.change_password`, `auth.sessions_list`, `auth.sessions_revoke`, `users.reset_mfa`.

## Visual

Os tokens de cor foram unificados para os temas claro e escuro, e a nova identidade usa um degradê índigo→ciano e um novo símbolo "Q". A navegação ganhou ícones, os módulos não licenciados somem do menu, e foram acrescentados esqueletos de carregamento, notificações empilháveis, campo de senha com "mostrar" e medidor de força, foco visível para teclado e suporte a "reduzir movimento".

## Verificação feita

- 22 testes automatizados passam (`backend/tests`): os 8 da 1.1 e 14 novos para as proteções acima.
- A interface foi aberta no Edge (Playwright) nos temas claro e escuro e no celular, sem erros de JavaScript nem violações de CSP.
- **Não verificado nesta máquina:** a simulação ponta a ponta `sim/run_simulation.py`, que é só para Linux, e os instaladores NSIS/PowerShell. Faça uma instalação de teste numa VM Windows antes de entregar.

Para rodar os testes: `TP_TEST_DB=postgresql://postgres@127.0.0.1:5432/tp_test python -m pytest backend/tests` (o banco precisa se chamar `tp_test*`; ele é recriado a cada execução).

---

# 1.2.1 · Menus reorganizados e agente PicoClaw seguro

## Interface
- **Visão geral com os projetos em cards**: o projeto ativo é escolhido clicando no card, sem combobox no topo.
  Cada card traz atalhos para Fontes, Git e Editar, e há um card “+ Novo projeto”.
- **Painel lateral**: configuração, edição e detalhes abrem num painel por cima da tela atual, sem trocar de menu.
  Vale para Git, BPMN, gerar plano, editar projeto e ambiente, cadastrar máquina, detalhe de plano, código gerado
  e detalhe de execução. O painel tem “Abrir em tela cheia” e fecha com Esc.
- **Projeto ativo na barra lateral** (chip “Projeto”), com troca por cards. Os seletores de projeto saíram do topo
  das páginas; Execuções e Agendamentos têm “Todos os projetos”.
- **Menu**: grupos Preparar, Planejar, Executar e Avaliar, que recolhem; contador de aprovações pendentes em
  “Agentes e aprovações”; um único item **Configurações**, com abas (Geral, Motor de IA, Máquinas, Cofre,
  Usuários, Licença).
- Primeiros passos com barra de progresso e ações que abrem o painel certo; área de envio de fontes redesenhada;
  ambiente de teste editável mesmo quando ainda não existe.

## Agentes
- Nova configuração **Agentes de execução** (motor, tempo máximo, limites de ações, palavras que exigem aprovação),
  validada no servidor e enviada a cada caso em modo agente (migração 0010).
- Motor PicoClaw reescrito (ver `AGENTE-PICOCLAW.md`):
  - esquema de configuração atual (`tools.mcp`) e `PICOCLAW_CONFIG`;
  - ponte local sem o token do runner;
  - aprovação humana também para cliques do PicoClaw (antes ele clicava sem pedir aprovação);
  - sessão, ações, passos, prints e log enviados ao servidor;
  - interrupção e tempo máximo;
  - cinco ferramentas novas;
  - uma pasta por tentativa.

## Correções
- `master.key` (1.2.0): a restrição de acesso agora inclui a conta que roda o servidor. Antes, um serviço que não
  rodasse como SYSTEM ou Administrador não conseguia ler a própria chave depois de reiniciar. Quando falta
  permissão, o erro agora explica como corrigir.
- O runner só envia evidências de arquivos dentro da pasta da execução.
