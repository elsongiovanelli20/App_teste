# Provixa.IA - instalação POR USUÁRIO (sem administrador)
# Tudo fica no perfil do usuário: programa em %LOCALAPPDATA%\Programs\Provixa.IA, dados (banco, cofre, licença, logs)
# em %LOCALAPPDATA%\Provixa.IA e evidências em %USERPROFILE%\Provixa.IA. Não cria serviço do Windows: o servidor, o
# banco e o runner sobem quando o usuário entra no Windows (atalho na pasta Inicializar) e pelo atalho do menu Iniciar.
param(
    [int]$Port = 8480,                 # porta da interface; se estiver em uso, usa a próxima livre
    [int]$PgPort = 55480,              # porta do PostgreSQL do usuário (só 127.0.0.1)
    [string]$InstallDir = "",
    [string]$DataDir = "",
    [string]$RootDir = "",
    [string]$LicensePublicKey = "",    # chave pública do emissor (base64); numa atualização mantém a atual
    [switch]$NoStartup,                # não subir junto com o Windows
    [switch]$NoBrowser
)
. "$PSScriptRoot\common.ps1"
# ferramentas nativas (pip, initdb, psql) escrevem avisos em stderr: os erros são checados pelo código de saída
$ErrorActionPreference = "Continue"
$Src = Split-Path $PSScriptRoot -Parent
$Install = if ($InstallDir) { $InstallDir } else { Join-Path $env:LOCALAPPDATA "Programs\Provixa.IA" }
$Data = if ($DataDir) { $DataDir } else { Join-Path $env:LOCALAPPDATA "Provixa.IA" }
$Root = if ($RootDir) { $RootDir } else { Join-Path $env:USERPROFILE "Provixa.IA" }
New-Item -ItemType Directory -Force -Path $Install, $Data, "$Data\logs", $Root | Out-Null
$log = Join-Path $Data "logs\instalacao.log"
Start-Transcript -Path $log -Append | Out-Null
$envFile = Join-Path $Data "testpilot.env"
$upgrade = Test-Path $envFile
$old = @{}
if ($upgrade) { Get-Content $envFile | ForEach-Object { if ($_ -match '^([A-Z_]+)=(.*)$') { $old[$Matches[1]] = $Matches[2] } } }

function Test-Port([int]$p) { try { $c = New-Object Net.Sockets.TcpClient; $c.Connect("127.0.0.1", $p); $c.Close(); return $true } catch { return $false } }
function Get-FreePort([int]$start) { for ($p = $start; $p -lt $start + 40; $p++) { if (-not (Test-Port $p)) { return $p } }; throw "Nenhuma porta livre a partir de $start" }

Write-Host "Provixa.IA - instalação por usuário ($env:USERNAME), sem administrador" -ForegroundColor White
if ($upgrade) { Write-Host "Atualização: banco, licença, cofre e configuração de $Data são mantidos" -ForegroundColor White }

Write-Step "1/9 Arquivos do programa"
if ((Resolve-Path $Src).Path -ne (Resolve-Path $Install).Path) {
    if (Test-Path "$Install\scripts\stop-user.ps1") { & powershell -NoProfile -ExecutionPolicy Bypass -File "$Install\scripts\stop-user.ps1" -KeepDatabase | Out-Null }
    robocopy $Src $Install /E /XD venv pgsql python __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Falha ao copiar os arquivos (robocopy $LASTEXITCODE)" }
}
Set-Content -Path "$Install\data-dir.txt" -Value $Data -Encoding UTF8
Write-Ok "Programa em $Install"

Write-Step "2/9 Python"
function Find-PythonUser {
    $c = @("$Install\python\python.exe")
    foreach ($v in "3.12", "3.11") {
        foreach ($hive in "HKCU:", "HKLM:") {
            $k = "$hive\Software\Python\PythonCore\$v\InstallPath"
            if (Test-Path $k) { $i = Get-ItemProperty $k; if ($i.ExecutablePath) { $c += $i.ExecutablePath } elseif ($i.'(default)') { $c += (Join-Path $i.'(default)' "python.exe") } }
        }
    }
    $c += "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe", "$PF64\Python312\python.exe", "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"
    foreach ($p in $c) {
        # Python da Microsoft Store redireciona gravações em AppData: não serve para instalar no perfil
        if ($p -and (Test-Path $p) -and ($p -notmatch "WindowsApps")) {
            $ErrorActionPreference = "Continue"
            & $p -c "import sys, struct, venv; sys.exit(0 if sys.version_info[:2] in ((3, 11), (3, 12)) and struct.calcsize('P') == 8 else 1)" 2>$null | Out-Null
            $ok = ($LASTEXITCODE -eq 0); $ErrorActionPreference = "Continue"
            if ($ok) { return $p }
        }
    }
    return $null
}
$py = Find-PythonUser
if (-not $py) {
    $exe = Join-Path $Src "prereq\python-$PythonVersion-amd64.exe"
    if (-not (Test-Path $exe)) { $exe = Join-Path $env:TEMP "python-$PythonVersion-amd64.exe"; Write-Host "    Baixando Python $PythonVersion de python.org..."; Invoke-WebRequest -Uri $PythonUrl -OutFile $exe -UseBasicParsing }
    $p = Start-Process -FilePath $exe -ArgumentList "/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_test=0 Shortcuts=0 AssociateFiles=0 TargetDir=`"$Install\python`"" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "Falha ao instalar o Python no perfil (código $($p.ExitCode))" }
    $py = "$Install\python\python.exe"
}
Write-Ok "Python: $py"

Write-Step "3/9 Pacotes Python"
if (-not (Test-Path "$Install\venv\Scripts\python.exe")) { & $py -m venv "$Install\venv"; if ($LASTEXITCODE) { throw "Falha ao criar o ambiente Python" } }
$vpy = "$Install\venv\Scripts\python.exe"
$reqs = @("-r", "$Install\requirements-server.txt")
if (Test-Path "$Install\requirements-runner.txt") { $reqs += @("-r", "$Install\requirements-runner.txt") }
$ErrorActionPreference = "Continue"
& $vpy -m pip install --quiet --disable-pip-version-check --no-index --find-links "$Install\wheelhouse" @reqs 2>$null | Out-Null
$offline = $LASTEXITCODE
$ErrorActionPreference = "Continue"
if ($offline) {
    Write-Host "    Pacotes offline incompletos para este Python; completando pela internet (respeita o proxy do Windows)..."
    $ErrorActionPreference = "Continue"
    & $vpy -m pip install --quiet --disable-pip-version-check --find-links "$Install\wheelhouse" @reqs 2>&1 | Where-Object { $_ -notmatch "^\s*$" } | Select-Object -Last 5 | ForEach-Object { Write-Host "    $_" }
    $online = $LASTEXITCODE; $ErrorActionPreference = "Continue"
    if ($online) { throw "Falha ao instalar os pacotes (pip). Em rede corporativa, confira proxy e certificados (TP_CA_BUNDLE)." }
}
Write-Ok "Pacotes instalados em $Install\venv"

Write-Step "4/9 PostgreSQL do usuário"
function Find-PgBin {
    $c = @("$Install\pgsql\bin") + @(Get-ChildItem "$PF64\PostgreSQL\*\bin" -Directory -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object { $_.FullName })
    foreach ($b in $c) { if (Test-Path "$b\initdb.exe") { return $b } }
    return $null
}
$pgBin = if ($old.TP_PG_BIN -and (Test-Path "$($old.TP_PG_BIN)\pg_ctl.exe")) { $old.TP_PG_BIN } else { Find-PgBin }
if (-not $pgBin) {
    $zip = Get-ChildItem (Join-Path $Src "prereq") -Filter "postgresql-*-windows-x64-binaries.zip" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
    if (-not $zip) {
        $zip = Join-Path $env:TEMP "postgresql-16-windows-x64-binaries.zip"
        Write-Host "    Baixando os binários portáteis do PostgreSQL 16 (sem instalador, sem admin)..."
        Invoke-WebRequest -Uri "https://get.enterprisedb.com/postgresql/postgresql-16.6-1-windows-x64-binaries.zip" -OutFile $zip -UseBasicParsing
    }
    Expand-Archive -Path $zip -DestinationPath $Install -Force
    $pgBin = "$Install\pgsql\bin"
}
$pgData = Join-Path $Data "pgdata"
$superFile = Join-Path $Data "postgres-superuser.txt"
if ($old.TP_PG_PORT) { $PgPort = [int]$old.TP_PG_PORT }
if (-not (Test-Path "$pgData\PG_VERSION")) {
    if (Test-Port $PgPort) { $PgPort = Get-FreePort ($PgPort + 1) }
    $super = New-RandomSecret 24
    $pw = Join-Path $env:TEMP ("pw-" + [guid]::NewGuid().ToString("N") + ".txt")
    [IO.File]::WriteAllText($pw, $super)
    & "$pgBin\initdb.exe" -D $pgData -U postgres -E UTF8 --locale=C --auth=scram-sha-256 --pwfile=$pw | Out-Null
    $rc = $LASTEXITCODE; Remove-Item $pw -Force
    if ($rc) { throw "Falha ao criar o banco do usuário (initdb $rc)" }
    Set-Content -Path $superFile -Value $super -Encoding ASCII
    Write-Ok "Banco criado em $pgData (senha do superusuário em $superFile, no seu perfil)"
}
$super = (Get-Content $superFile -Raw).Trim()
if (-not (Test-Port $PgPort)) {
    # pg_ctl deixa o postgres herdando a saída: iniciado à parte e aguardado pela porta, para não prender o instalador
    Start-Process -FilePath "$pgBin\pg_ctl.exe" -ArgumentList "-D `"$pgData`" -l `"$Data\logs\postgres.log`" -o `"-p $PgPort -c listen_addresses=127.0.0.1`" start" -WindowStyle Hidden
    for ($i = 0; $i -lt 60 -and -not (Test-Port $PgPort); $i++) { Start-Sleep 1 }
    if (-not (Test-Port $PgPort)) { throw "O PostgreSQL não subiu. Veja $Data\logs\postgres.log" }
}
$env:PGPASSWORD = $super
$psql = "$pgBin\psql.exe"
$dbPass = if ($old.TP_DATABASE_URL -match "testpilot:([^@]+)@") { $Matches[1] } else { New-RandomSecret 24 }
if ((& $psql -h 127.0.0.1 -p $PgPort -U postgres -tAc "SELECT 1 FROM pg_roles WHERE rolname='testpilot'") -ne "1") { & $psql -h 127.0.0.1 -p $PgPort -U postgres -qc "CREATE ROLE testpilot LOGIN PASSWORD '$dbPass'" | Out-Null }
if ((& $psql -h 127.0.0.1 -p $PgPort -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='testpilot'") -ne "1") { & $psql -h 127.0.0.1 -p $PgPort -U postgres -qc "CREATE DATABASE testpilot OWNER testpilot ENCODING 'UTF8'" | Out-Null }
& $psql -h 127.0.0.1 -p $PgPort -U postgres -d testpilot -qc "CREATE EXTENSION IF NOT EXISTS pgcrypto; CREATE EXTENSION IF NOT EXISTS citext; CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS ltree; CREATE EXTENSION IF NOT EXISTS btree_gin;" | Out-Null
Remove-Item Env:\PGPASSWORD
Write-Ok "PostgreSQL do usuário em 127.0.0.1:$PgPort"

Write-Step "5/9 Configuração"
if ($old.TP_PORT) { $Port = [int]$old.TP_PORT } elseif (Test-Port $Port) { $Port = Get-FreePort ($Port + 1) }
$jwt = if ($old.TP_JWT_SECRET) { $old.TP_JWT_SECRET } else { New-RandomSecret 48 }
$pub = if ($LicensePublicKey) { $LicensePublicKey } elseif ($old.TP_LICENSE_PUBLIC_KEY) { $old.TP_LICENSE_PUBLIC_KEY } else { "" }
if (-not $pub) {
    $genPub = Join-Path $env:APPDATA "TestPilotLicenseGenerator\issuer_public.pem"
    if (Test-Path $genPub) { $pub = (& $vpy -c "import base64,sys;from cryptography.hazmat.primitives import serialization as s;k=s.load_pem_public_key(open(sys.argv[1],'rb').read());print(base64.b64encode(k.public_bytes(s.Encoding.Raw,s.PublicFormat.Raw)).decode())" $genPub).Trim() }
}
@"
TP_DATABASE_URL=postgresql://testpilot:$dbPass@127.0.0.1:$PgPort/testpilot
TP_JWT_SECRET=$jwt
TP_LICENSE_PUBLIC_KEY=$pub
TP_HOST=127.0.0.1
TP_PORT=$Port
TP_DATA_DIR=$Data
TP_PG_BIN=$pgBin
TP_PG_PORT=$PgPort
"@ | Set-Content -Path $envFile -Encoding ASCII
icacls $envFile /inheritance:r /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):F" | Out-Null
icacls $superFile /inheritance:r /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):F" | Out-Null
Write-Ok "Configuração em $envFile (só o seu usuário lê)"

Write-Step "6/9 Migrações do banco"
$env:TP_DATA_DIR = $Data
Push-Location "$Install\app\backend"
& $vpy -m testpilot migrate
if ($LASTEXITCODE) { Pop-Location; throw "Falha nas migrações" }
if (-not $upgrade) { & $vpy -m testpilot set-root "$Root" }
$code = (& $vpy -m testpilot installation-code).Trim()
Pop-Location
Write-Ok "Banco atualizado; evidências em $Root"

Write-Step "7/9 Navegador para os testes"
$browser = @("$PF64\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe", "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$PF64\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($browser) { Set-Content -Path "$Data\browser.txt" -Value $browser -Encoding UTF8; Write-Ok "Usando $browser" }
else {
    $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Data "ms-playwright"
    & $vpy -m playwright install chromium
    Set-Content -Path "$Data\browser.txt" -Value "" -Encoding UTF8
    Write-Ok "Chromium do Playwright em $env:PLAYWRIGHT_BROWSERS_PATH"
}

Write-Step "8/9 Atalhos, início automático e desinstalação"
$ps = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$startArgs = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Install\scripts\start-user.ps1`""
$menu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Provixa.IA"
New-Item -ItemType Directory -Force -Path $menu | Out-Null
$ico = "$Install\scripts\provixa.ico"
New-Shortcut "$menu\Provixa.IA.lnk" $ps "$startArgs -Open" $Install $ico
New-Shortcut "$menu\Provixa.IA · Meu navegador de testes.lnk" $ps "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Install\scripts\meu-navegador.ps1`"" $Install $ico
New-Shortcut "$menu\Parar o Provixa.IA.lnk" $ps "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Install\scripts\stop-user.ps1`"" $Install $ico
New-Shortcut "$menu\Desinstalar o Provixa.IA.lnk" $ps "-NoProfile -ExecutionPolicy Bypass -File `"$Install\scripts\uninstall-user.ps1`"" $Install $ico
New-Shortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "Provixa.IA.lnk") $ps "$startArgs -Open" $Install $ico
$startup = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Provixa.IA.lnk"
if ($NoStartup) { Remove-Item $startup -ErrorAction SilentlyContinue } else { New-Shortcut $startup $ps $startArgs $Install $ico }
# vigia: tarefa do próprio usuário (sem administrador) que, ao entrar e a cada 5 min, garante banco, servidor e runner
# no ar — agendamentos não dependem de alguém abrir o app; se algo cair, volta sozinho. start-user.ps1 é idempotente.
$taskName = "Provixa.IA - manter no ar ($env:USERNAME)"
schtasks /Delete /TN $taskName /F 2>$null | Out-Null
if (-not $NoStartup) {
    # conhost --headless: roda sem piscar janela a cada 5 min
    $tr = "conhost.exe --headless `"$ps`" $startArgs"
    schtasks /Create /TN $taskName /SC MINUTE /MO 5 /TR $tr /F /RL LIMITED 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) { Write-Ok "Vigia ativo: verifica a cada 5 min se o Provixa.IA está no ar" }
    else { Write-Warn2 "Não foi possível criar o vigia (o início automático pelo atalho continua valendo)" }
}
$key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ProvixaIA-Usuario"
New-Item -Path $key -Force | Out-Null
$ver = (Select-String -Path "$Install\app\backend\testpilot\app.py" -Pattern '^VERSION = "(.+)"').Matches[0].Groups[1].Value
Set-ItemProperty $key -Name DisplayName -Value "Provixa.IA (usuário $env:USERNAME)"
Set-ItemProperty $key -Name DisplayVersion -Value $ver
Set-ItemProperty $key -Name Publisher -Value "Provixa.IA"
Set-ItemProperty $key -Name DisplayIcon -Value $ico
Set-ItemProperty $key -Name InstallLocation -Value $Install
Set-ItemProperty $key -Name UninstallString -Value "`"$ps`" -NoProfile -ExecutionPolicy Bypass -File `"$Install\scripts\uninstall-user.ps1`""
Set-ItemProperty $key -Name NoModify -Value 1 -Type DWord
Set-ItemProperty $key -Name NoRepair -Value 1 -Type DWord
Write-Ok "Menu Iniciar, área de trabalho$(if (-not $NoStartup) { ', início automático ao entrar no Windows' }) e 'Aplicativos instalados'"

Write-Step "9/9 Iniciando"
& $ps -NoProfile -ExecutionPolicy Bypass -File "$Install\scripts\start-user.ps1"
if (Test-Port $Port) { Write-Ok "Servidor respondendo em http://localhost:$Port" } else { Write-Warn2 "O servidor ainda não respondeu. Veja $Data\logs\server.log" }
Write-Host ""
Write-Host "Instalação concluída (sem administrador)." -ForegroundColor Green
Write-Host "  Endereço: http://localhost:$Port/"
Write-Host "  Código desta instalação: $code"
if (-not $upgrade) { Write-Host "  Abra o endereço, cole a chave de licença gerada para este código e crie o administrador." }
Stop-Transcript | Out-Null
if (-not $NoBrowser) { Start-Process "http://localhost:$Port/" }
