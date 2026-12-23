# Provixa.IA - instalação do SERVIDOR (API + MCP + interface web + worker + agendador)
# Windows 10/11 ou Windows Server 2016+. Execute como Administrador (o Setup.exe já faz isso).
param(
    [int]$Port = 8470,
    [switch]$ListenOnNetwork,               # libera acesso de outras máquinas (runners, navegadores do time)
    [string]$RootDir = "",                   # diretório raiz de evidências, logs, relatórios e código (padrão C:\OrqionProvixa; numa atualização mantém o atual)
    [string]$LicensePublicKey = "",          # chave pública do emissor (base64). Se vazio, procura a do gerador nesta máquina
    [string]$PgSuperPassword = "",           # senha do postgres (se o PostgreSQL já existir)
    [string]$PostgresInstaller = "",         # caminho de um instalador EDB já baixado (máquina sem internet)
    [string]$InstallDir = ""                 # pasta do programa (padrão: a pasta acima de scripts)
)
. "$PSScriptRoot\common.ps1"
Assert-Admin
$Install = if ($InstallDir) { $InstallDir } else { Split-Path $PSScriptRoot -Parent }
$Data = Get-DataDir
$upgrade = Test-Path (Join-Path $Data "testpilot.env")
if (-not $RootDir -and -not $upgrade) { $RootDir = "C:\OrqionProvixa" }
New-Item -ItemType Directory -Force -Path $Data | Out-Null
if ($RootDir) { New-Item -ItemType Directory -Force -Path $RootDir | Out-Null }
$log = Join-Path $Data "instalacao-servidor.log"
Start-Transcript -Path $log -Append | Out-Null

Write-Host "Provixa.IA - instalação do servidor" -ForegroundColor White
if ($upgrade) { Write-Host "Atualização: mantendo banco, licença, cofre e configuração de $Data" -ForegroundColor White }
Remove-LegacyInstall

Write-Step "1/8 Python 3.12"
$py = Install-Python312 (Join-Path $Install "prereq")

Write-Step "2/8 Pacotes Python (offline)"
New-Venv $py "$Install\venv-server" "$Install\wheelhouse" "$Install\requirements-server.txt"

Write-Step "3/8 PostgreSQL"
$os = (Get-CimInstance Win32_OperatingSystem)
$isServer2016 = $os.Caption -match "2016"
$pgMajor = if ($isServer2016) { 15 } else { 16 }    # PostgreSQL 16 não lista o Server 2016 como suportado; 15 lista
$pgSvc = Get-Service -Name "postgresql-x64-*" -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
if (-not $pgSvc) {
    if (-not $PgSuperPassword) { $PgSuperPassword = New-RandomSecret 18 }
    $pgExe = $PostgresInstaller
    if (-not $pgExe) {
        $pgExe = Get-ChildItem (Join-Path $Install "prereq") -Filter "postgresql-*-windows-x64.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
    }
    if (-not $pgExe) {
        # tenta as versões menores mais recentes primeiro (a EDB publica uma por trimestre)
        $minors = if ($pgMajor -eq 15) { 20..13 | ForEach-Object { "15.$_-1" } } else { 16..9 | ForEach-Object { "16.$_-1" } }
        $pgExe = $null
        foreach ($ver in $minors) {
            $url = "https://get.enterprisedb.com/postgresql/postgresql-$ver-windows-x64.exe"
            try { Invoke-WebRequest -Uri $url -Method Head -UseBasicParsing -TimeoutSec 15 | Out-Null } catch { continue }
            Write-Host "    Baixando PostgreSQL $ver (EDB)..."
            $pgExe = Join-Path $env:TEMP "postgresql-$ver-windows-x64.exe"
            Invoke-WebRequest -Uri $url -OutFile $pgExe -UseBasicParsing
            break
        }
        if (-not $pgExe) { throw "Não consegui baixar o PostgreSQL $pgMajor. Baixe em https://www.postgresql.org/download/windows/ e rode de novo com -PostgresInstaller <arquivo>, ou coloque o .exe na pasta prereq." }
    }
    Write-Host "    Instalando PostgreSQL (silencioso, porta 5432)..."
    $p = Start-Process -FilePath $pgExe -ArgumentList "--mode unattended --unattendedmodeui none --superpassword `"$PgSuperPassword`" --serverport 5432 --enable-components server,commandlinetools" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "Falha ao instalar o PostgreSQL (código $($p.ExitCode))" }
    Set-Content -Path (Join-Path $Data "postgres-superuser.txt") -Value $PgSuperPassword
    icacls (Join-Path $Data "postgres-superuser.txt") /inheritance:r /grant:r "Administrators:F" "SYSTEM:F" | Out-Null
    $pgSvc = Get-Service -Name "postgresql-x64-*" | Sort-Object Name -Descending | Select-Object -First 1
    Write-Ok "PostgreSQL instalado (senha do superusuário em $Data\postgres-superuser.txt, acesso só de administradores)"
} else {
    Write-Ok "PostgreSQL encontrado: $($pgSvc.Name)"
    if (-not $PgSuperPassword) {
        $f = Join-Path $Data "postgres-superuser.txt"
        if (Test-Path $f) { $PgSuperPassword = (Get-Content $f -Raw).Trim() }
        else { $sec = Read-Host "Senha do usuário 'postgres'" -AsSecureString; $PgSuperPassword = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)) }
    }
}
if ($pgSvc.Status -ne "Running") { Start-Service $pgSvc.Name }
$psql = Get-ChildItem "$PF64\PostgreSQL\*\bin\psql.exe" | Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
$env:PGPASSWORD = $PgSuperPassword
$dbPass = New-RandomSecret 24
$exists = & $psql -h 127.0.0.1 -U postgres -tAc "SELECT 1 FROM pg_roles WHERE rolname='testpilot'"
if ($exists -ne "1") { & $psql -h 127.0.0.1 -U postgres -c "CREATE ROLE testpilot LOGIN PASSWORD '$dbPass'" | Out-Null }
else {
    $envFile = Join-Path $Data "testpilot.env"
    if (Test-Path $envFile) { $m = Select-String -Path $envFile -Pattern "TP_DATABASE_URL=postgresql://testpilot:([^@]+)@"; if ($m) { $dbPass = $m.Matches[0].Groups[1].Value } }
    else { & $psql -h 127.0.0.1 -U postgres -c "ALTER ROLE testpilot PASSWORD '$dbPass'" | Out-Null }
}
$dbExists = & $psql -h 127.0.0.1 -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='testpilot'"
if ($dbExists -ne "1") { & $psql -h 127.0.0.1 -U postgres -c "CREATE DATABASE testpilot OWNER testpilot ENCODING 'UTF8'" | Out-Null }
# extensões do contrib (vêm com o PostgreSQL) precisam de superusuário na primeira vez
& $psql -h 127.0.0.1 -U postgres -d testpilot -c "CREATE EXTENSION IF NOT EXISTS pgcrypto; CREATE EXTENSION IF NOT EXISTS citext; CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS ltree; CREATE EXTENSION IF NOT EXISTS btree_gin;" | Out-Null
Remove-Item Env:\PGPASSWORD
Write-Ok "Banco 'testpilot' pronto"

Write-Step "4/8 Chave pública do emissor de licenças"
if (-not $LicensePublicKey) {
    $genPub = Get-ChildItem "C:\Users\*\AppData\Roaming\TestPilotLicenseGenerator\issuer_public.pem" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($genPub) {
        $LicensePublicKey = (& "$Install\venv-server\Scripts\python.exe" -c "import base64,sys;from cryptography.hazmat.primitives import serialization as s;k=s.load_pem_public_key(open(sys.argv[1],'rb').read());print(base64.b64encode(k.public_bytes(s.Encoding.Raw,s.PublicFormat.Raw)).decode())" $genPub.FullName).Trim()
        Write-Ok "Usando a chave do Gerador de Licenças desta máquina ($($genPub.FullName))"
    } else {
        $LicensePublicKey = Read-Host "Cole a chave pública do emissor (Gerador de Licenças > aba 'Chave pública')"
    }
}

Write-Step "5/8 Configuração"
$envFile = Join-Path $Data "testpilot.env"
$jwt = New-RandomSecret 48
if (Test-Path $envFile) { $old = Select-String -Path $envFile -Pattern "^TP_JWT_SECRET=(.+)$"; if ($old) { $jwt = $old.Matches[0].Groups[1].Value } }
$bind = if ($ListenOnNetwork) { "0.0.0.0" } else { "127.0.0.1" }
@"
TP_DATABASE_URL=postgresql://testpilot:$dbPass@127.0.0.1:5432/testpilot
TP_JWT_SECRET=$jwt
TP_LICENSE_PUBLIC_KEY=$LicensePublicKey
TP_HOST=$bind
TP_PORT=$Port
TP_DATA_DIR=$Data
"@ | Set-Content -Path $envFile -Encoding ASCII
icacls $envFile /inheritance:r /grant:r "Administrators:F" "SYSTEM:F" | Out-Null
Write-Ok "Configuração em $envFile (acesso só de administradores e SYSTEM)"

Write-Step "6/8 Migrações do banco"
Push-Location "$Install\app\backend"
& "$Install\venv-server\Scripts\python.exe" -m testpilot migrate
if ($LASTEXITCODE) { Pop-Location; throw "Falha nas migrações" }
if ($RootDir) { & "$Install\venv-server\Scripts\python.exe" -m testpilot set-root "$RootDir" }
Pop-Location
Write-Ok "Banco atualizado$(if ($RootDir) { "; diretório raiz = $RootDir" } else { '; diretório raiz mantido' })"

Write-Step "7/8 Serviço (tarefa agendada que sobe com o Windows e reinicia se cair)"
Register-TPTask -Name $TaskServer -Exe "$Install\venv-server\Scripts\python.exe" -Arguments "-m testpilot serve" -WorkDir "$Install\app\backend"
Start-ScheduledTask -TaskName $TaskServer
if ($ListenOnNetwork) {
    New-NetFirewallRule -DisplayName "Provixa.IA ($Port)" -Direction Inbound -Protocol TCP -LocalPort $Port -Action Allow -ErrorAction SilentlyContinue | Out-Null
    Write-Ok "Porta $Port liberada no firewall"
}
$ok = $false
for ($i = 0; $i -lt 40; $i++) { try { Invoke-WebRequest "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec 2 | Out-Null; $ok = $true; break } catch { Start-Sleep 1 } }
if (-not $ok) { Write-Warn2 "O servidor ainda não respondeu. Veja o Agendador de Tarefas e $log" } else { Write-Ok "Servidor respondendo em http://127.0.0.1:$Port" }

Write-Step "8/8 Atalhos"
$url = "http://localhost:$Port/"
Remove-Item "$env:Public\Desktop\Orqion Provixa.lnk", "$env:Public\Desktop\Navegador de testes (Orqion).lnk" -ErrorAction SilentlyContinue
Remove-Item "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Orqion Provixa" -Recurse -ErrorAction SilentlyContinue
New-Shortcut "$env:Public\Desktop\Provixa.IA.lnk" "$env:SystemRoot\explorer.exe" $url -Icon "$Install\scripts\provixa.ico"
New-Item -ItemType Directory -Force -Path "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Provixa.IA" | Out-Null
New-Shortcut "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Provixa.IA\Provixa.IA.lnk" "$env:SystemRoot\explorer.exe" $url  -Icon "$Install\scripts\provixa.ico"
Push-Location "$Install\app\backend"
$code = (& "$Install\venv-server\Scripts\python.exe" -m testpilot installation-code).Trim()
Pop-Location

Write-Host ""
Write-Host "Instalação concluída." -ForegroundColor Green
Write-Host "  Código desta instalação: $code" -ForegroundColor White
Write-Host "  1) Gere a licença no Gerador de Licenças com este código."
Write-Host "  2) Abra $url, cole a chave e crie o primeiro administrador."
Write-Host "  3) Em Configurações > Máquinas, cadastre a máquina de execução e instale o Runner nela."
Stop-Transcript | Out-Null
Start-Process $url
