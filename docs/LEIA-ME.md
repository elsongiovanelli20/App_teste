# Orqion Provixa 1.2: instalação e primeira licença

Dois instaladores:

| Arquivo | Para quem | O que instala |
|---|---|---|
| `OrqionProvixa-Setup-1.2.0.exe` | cliente (e você, para testar) | servidor (API + MCP + interface web + worker + agendador), PostgreSQL, runner opcional |
| `OrqionProvixa-GeradorLicencas-Setup-1.2.0.exe` | **só você** (fornecedor) | gerador de chaves de liberação (interface gráfica e linha de comando) |

Requisitos: Windows 10/11 ou Windows Server 2016+ (64 bits), PowerShell 5.1 (já vem no Windows), 4 GB de RAM livres e 3 GB de disco. Internet só é necessária se o Python 3.12 ou o PostgreSQL ainda não estiverem instalados. Para máquinas sem internet, coloque `python-3.12.10-amd64.exe` e o instalador do PostgreSQL (EDB) na pasta `prereq` antes de rodar.

> Os instaladores não são assinados digitalmente. O SmartScreen do Windows vai avisar: clique em **Mais informações → Executar assim mesmo**. Para distribuir aos clientes, assine com um certificado de assinatura de código (`signtool sign /fd sha256 ...`).

## Atualizando da 1.1 para a 1.2

Rode o novo Setup com a opção **Servidor** marcada. A migração de banco é aplicada sozinha. Antes, leia **docs/NOVIDADES-1.2.md** e **docs/NOVIDADES-1.3.md** (triagem de falhas, defeitos, quarentena e notificações). Quatro comportamentos mudaram por segurança:
- webhooks precisam de segredo configurado;
- a configuração inicial só é feita no próprio servidor (localhost);
- a política "MFA obrigatório" passa a valer: cada usuário configura o app autenticador no próximo login;
- usuários restritos a projetos não acessam mais recursos de outros projetos.

## Atualizando a partir do TestPilot AI 1.0

Rode o `OrqionProvixa-Setup-1.2.0.exe` com a opção **Servidor** marcada. Ele detecta a versão 1.0 e faz assim:
- para e remove as tarefas antigas (*TestPilot AI Servidor/Runner*);
- instala o programa em `C:\Program Files\Orqion Provixa`;
- **mantém** banco, licença, cofre, usuários, projetos e o diretório raiz. A configuração continua em `C:\ProgramData\TestPilot`;
- remove a pasta antiga do programa, quando não há runner antigo configurado nela.

Não é preciso gerar uma licença nova: o código da instalação é o mesmo.
O gerador de licenças continua usando as mesmas chaves (`%APPDATA%\TestPilotLicenseGenerator`). Para atualizar só o nome e a interface dele, rode o novo instalador do gerador.

## Passo 1: instalar o gerador e criar suas chaves de emissor

1. Rode `OrqionProvixa-GeradorLicencas-Setup-1.2.0.exe`.
2. O Gerador abre sozinho. Na primeira vez ele pede uma **senha do emissor** (mínimo 10 caracteres) e cria o par de chaves Ed25519.
3. **Faça backup** da pasta `%APPDATA%\TestPilotLicenseGenerator`. Ela guarda a chave privada (cifrada com a sua senha) e o registro das licenças emitidas. Sem ela você não consegue renovar licenças dos clientes já instalados.
4. Na aba **Chave pública**, copie a chave. Ela vai embutida em cada servidor e só serve para *conferir* licenças, nunca para criá-las.

## Passo 2: instalar o servidor

1. Rode `OrqionProvixa-Setup-1.2.0.exe` como administrador e deixe marcado **Servidor**.
2. Uma janela do PowerShell mostra as 8 etapas: Python, pacotes (offline), PostgreSQL (16, ou 15 no Windows Server 2016), banco, chave pública, configuração, migrações e inicialização automática.
   - Se o Gerador estiver na mesma máquina, a chave pública é lida automaticamente. Se não, cole a chave quando for pedida.
3. No fim, a janela mostra o **código desta instalação** (`TPA-XXXX-XXXX-XXXX-XXXX`) e o navegador abre em `http://localhost:8470`.

Para runners em outras máquinas acessarem o servidor, reinstale com acesso pela rede:

```powershell
powershell -ExecutionPolicy Bypass -File "C:\Program Files\Orqion Provixa\scripts\install-server.ps1" -ListenOnNetwork
```

## Passo 3: gerar o seu token

**Pela interface:** na aba **Emitir licença**, preencha:
- cliente;
- código da instalação (o `TPA-...` do passo 2);
- validade (dias ou data final);
- módulos;
- limites (usuários, agentes, projetos, máquinas).

Depois clique em **Gerar chave** e use **Copiar** ou **Salvar arquivo .lic**.

**Pela linha de comando:**

```bat
"C:\Program Files\Orqion Provixa Gerador de Licencas\tplicgen.cmd" modules
"C:\Program Files\Orqion Provixa Gerador de Licencas\tplicgen.cmd" issue --customer "Minha Empresa" --fingerprint TPA-XXXX-XXXX-XXXX-XXXX --days 365 --modules all --max-users 25 --max-agents 5 --out minha-empresa.lic
```

Opções:
- `--until 31/12/2027` em vez de `--days`;
- `--modules scripts,agents,observability` para liberar só parte dos módulos;
- `--fingerprint *` gera uma chave que vale em qualquer máquina (use só para demonstração).

Módulos: `core` (sempre incluído), `scripts`, `agents`, `code_analysis`, `visual_ocr`, `bpm`, `quality_gate`, `ci_cd`, `observability`, `scheduler`, `cloud_ai`, `mcp`, `multi_server`.

## Passo 4: ativar e criar o administrador

1. **No próprio servidor**, em `http://localhost:8470`, cole a chave (ou arraste o `.lic`) e clique em **Ativar**.
2. Crie o primeiro administrador. O MFA (TOTP: Google Authenticator, Microsoft Authenticator etc.) pode ser exigido na política de segurança.
3. Em **Licença** você vê validade, módulos e limites. Quando a licença vence, **todo o app trava** (as APIs, o MCP e os runners respondem 423). Só a tela de licença continua acessível ao administrador. Uma chave nova (de sequência maior) libera na hora.

**Renovar:** emita outra licença para o mesmo cliente e o mesmo código. O gerador incrementa a sequência automaticamente, e uma chave mais antiga não substitui a atual.

## Passo 5: runner (máquina que executa os testes)

1. Na interface, vá em **Parametrização → Máquinas de execução → Cadastrar e gerar token** (a janela já mostra o comando de instalação pronto) e copie o token `tpm_...`.
2. Na máquina de execução, rode o Setup e marque só **Runner**. Ou, se o servidor já estiver instalado nela, rode:

   ```powershell
   powershell -ExecutionPolicy Bypass -File "C:\Program Files\Orqion Provixa\scripts\install-runner.ps1" -Server http://SERVIDOR:8470 -Token tpm_... -Slots 2
   ```

3. Instale o runner **na conta do Windows que vai rodar os testes**. Ele sobe quando esse usuário entra no Windows, porque testes de apps desktop (UI Automation) e o navegador logado do usuário precisam de uma sessão interativa. Para um runner sempre disponível, use uma conta dedicada com login automático.
4. O runner usa o Chrome ou o Edge já instalados. Sem nenhum dos dois, ele baixa o Chromium do Playwright.

### Usar o navegador já logado (evita login/CAPTCHA a cada teste)

| Modo | Parâmetro | Como funciona |
|---|---|---|
| isolado (padrão) | `-BrowserMode isolated` | navegador limpo a cada caso; paralelo |
| perfil | `-BrowserMode profile -ShowBrowser` | usa um perfil dedicado do Chrome/Edge em que você já entrou nos apps (SSO, MFA). Sessão e cookies persistem entre execuções |
| conectar | `-BrowserMode attach -ShowBrowser` | o runner se conecta ao navegador **aberto** pelo atalho *Navegador de testes (Orqion)* e abre uma aba nova para cada caso, sem fechar o seu navegador |

Nos modos perfil e conectar, o runner executa um caso por vez (o perfil não pode ser compartilhado). Abra o atalho *Navegador de testes (Orqion)*, entre nos sistemas uma vez e pronto.

O perfil é uma pasta própria (`%LOCALAPPDATA%\OrqionProvixa\PerfilNavegador`), não o seu perfil pessoal: o Chrome recente bloqueia a depuração remota no perfil padrão, e assim os testes não mexem nos seus favoritos e senhas.

### CAPTCHA, hCaptcha, Turnstile

Em ordem de preferência:
1. chave de teste oficial no ambiente de homologação (o runner detecta e passa sozinho);
2. cabeçalho de bypass por ambiente (configurado em **Projetos e fontes → Ambiente de teste → CAPTCHA no ambiente de teste**, com o segredo guardado no cofre);
3. navegador já logado (acima);
4. pausa para uma pessoa resolver: aparece em **Agentes e aprovações** e, depois de **Resolvido**, o teste continua.

O app não resolve CAPTCHAs de produção por IA.

## Onde fica cada coisa

| O quê | Onde |
|---|---|
| Programa | `C:\Program Files\Orqion Provixa` |
| Configuração (DSN, segredo JWT, chave pública) | `C:\ProgramData\OrqionProvixa\testpilot.env` (só administradores) |
| Cofre (chave mestra protegida por DPAPI) | `C:\ProgramData\OrqionProvixa\` |
| Evidências, logs, relatórios, código gerado | diretório raiz (padrão `C:\OrqionProvixa`, alterável em Parametrização → Geral e diretórios) |
| Logs de instalação e do runner | `C:\ProgramData\OrqionProvixa\*.log` |
| Inicialização automática | Agendador de Tarefas: *Orqion Provixa Servidor* (SYSTEM, na inicialização) e *Orqion Provixa Runner* (ao entrar) |
| MCP (todas as funções) | `http://SERVIDOR:8470/mcp` com `Authorization: Bearer tpk_...` (token criado em Usuários e acesso → Tokens de API) |

## Desinstalar

Use **Configurações do Windows → Aplicativos → Orqion Provixa → Desinstalar**. O banco PostgreSQL, o diretório raiz e as chaves do gerador são mantidos de propósito.

## Limitações conhecidas desta versão

- Os caminhos exclusivos de Windows foram escritos para o Windows, mas este pacote foi testado só em Linux. Antes de entregar a um cliente, faça uma instalação de teste em uma VM Windows. Os caminhos são:
  - automação de apps desktop (pywinauto/UIA);
  - DPAPI;
  - código de instalação (MachineGuid + número de série do volume);
  - os scripts PowerShell e o instalador NSIS.
- O clique por OCR (RapidOCR) e por imagem (OpenCV) vem instalado, mas não foi exercitado de ponta a ponta na simulação.
- PostgreSQL 16 não lista o Windows Server 2016 como plataforma suportada. Nele, o instalador usa o PostgreSQL 15 automaticamente.
