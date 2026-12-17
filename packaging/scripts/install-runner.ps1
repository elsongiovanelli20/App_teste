# Orqion Provixa - instalação do RUNNER (máquina de execução: navegador, app desktop, agente, telemetria)
# Instale na conta do usuário que vai rodar os testes: o runner sobe quando esse usuário entra no Windows,
# porque apps desktop (UI Automation) e o navegador logado do usuário precisam de uma sessão interativa.
param(
    [string]$Server = "",                 # ex.: http://servidor-qa:8470
    [string]$Token = "",                  # token do runner (Configurações > Máquinas > Cadastrar)
    [int]$Slots = 2,
    [ValidateSet("isolated", "profile", "attach")][string]$BrowserMode = "isolated",
    [switch]$ShowBrowser                  # navegador visível (necessário para uma pessoa resolver desafios na tela)
)
. "$PSScriptRoot\common.ps1"
Assert-Admin
$Install = Split-Path $PSScriptRoot -Parent
$Data = Get-DataDir
New-Item -ItemType Directory -Force -Path $Data | Out-Null
Start-Transcript -Path (Join-Path $Data "instalacao-runner.log") -Append | Out-Null
# atualização: reaproveita servidor e token do runner já configurado
$oldCfg = Join-Path $Data "runner.json"
if ((Test-Path $oldCfg) -and (-not $Server -or -not $Token)) {
    try { $o = Get-Content $oldCfg -Raw | ConvertFrom-Json; if (-not $Server) { $Server = $o.server }; if (-not $Token) { $Token = $o.token } } catch {}
}
foreach ($t in $LegacyTasks) { if ($t -like "*Runner") { Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue; Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue } }

if (-not $Server) { $Server = Read-Host "Endereço do servidor Orqion Provixa (ex.: http://servidor:8470)" }
if (-not $Token) { $Token = Read-Host "Token do runner (tpm_...)" }

Write-Step "1/5 Python 3.12"
$py = Install-Python312 (Join-Path $Install "prereq")

Write-Step "2/5 Pacotes (Playwright, OCR, pywinauto, OpenCV) - offline"
New-Venv $py "$Install\venv-runner" "$Install\wheelhouse" "$Install\requirements-runner.txt"

Write-Step "3/5 Navegador"
$chrome = @("$PF64\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$PF64\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
$cfg = [ordered]@{ server = $Server.TrimEnd("/"); token = $Token; slots = $Slots; work_dir = "C:\OrqionProvixaRunner"; headless = $(if ($ShowBrowser) { "0" } else { "1" }); browser_mode = $BrowserMode }
if ($chrome) { $cfg.browser_executable = $chrome; Write-Ok "Usando Google Chrome: $chrome" }
elseif ($edge) { $cfg.browser_executable = $edge; Write-Ok "Usando Microsoft Edge: $edge" }
else {
    Write-Host "    Nenhum Chrome/Edge encontrado; baixando Chromium do Playwright (requer internet)..."
    & "$Install\venv-runner\Scripts\python.exe" -m playwright install chromium
    if ($LASTEXITCODE) { Write-Warn2 "Não foi possível baixar o Chromium. Instale Chrome ou Edge e rode este instalador de novo." }
}

if ($BrowserMode -ne "isolated") {
    $profileDir = Join-Path $env:LOCALAPPDATA "OrqionProvixa\PerfilNavegador"
    New-Item -ItemType Directory -Force -Path $profileDir | Out-Null
    $cfg.profile_dir = $profileDir
    $cfg.cdp_url = "http://127.0.0.1:9222"
    $browserExe = if ($chrome) { $chrome } else { $edge }
    if ($browserExe) {
        # Perfil DEDICADO aos testes: o usuário entra uma vez nos apps (SSO, MFA) e a sessão fica salva.
        # O Chrome recente não aceita depuração remota no perfil padrão, por isso a pasta própria.
        New-Shortcut "$env:Public\Desktop\Navegador de testes (Orqion).lnk" $browserExe "--user-data-dir=`"$profileDir`" --remote-debugging-port=9222 --no-first-run"
        Write-Ok "Atalho 'Navegador de testes (Orqion)' criado: abra, faça login nos apps uma vez e deixe aberto (modo attach) ou feche (modo profile)."
    }
}
($cfg | ConvertTo-Json) | Set-Content -Path (Join-Path $Data "runner.json") -Encoding UTF8
icacls (Join-Path $Data "runner.json") /inheritance:r /grant:r "Administrators:F" "SYSTEM:F" "$env:USERDOMAIN\$($env:USERNAME):R" | Out-Null
Write-Ok "Configuração em $Data\runner.json"

Write-Step "4/5 Teste de conexão com o servidor"
try { Invoke-WebRequest "$($cfg.server)/api/health" -UseBasicParsing -TimeoutSec 5 | Out-Null; Write-Ok "Servidor acessível" }
catch { Write-Warn2 "Servidor não respondeu em $($cfg.server). Verifique endereço, firewall e se o servidor foi instalado com -ListenOnNetwork." }

Write-Step "5/5 Inicialização automática (ao entrar no Windows)"
$cmd = "/c set TP_RUNNER_CONFIG=$Data\runner.json&& set PYTHONPATH=$Install\app\runner&& `"$Install\venv-runner\Scripts\python.exe`" -m tprunner >> `"$Data\runner.log`" 2>&1"
Register-TPTask -Name $TaskRunner -Exe "$env:SystemRoot\System32\cmd.exe" -Arguments $cmd -WorkDir "$Install\app\runner" -AtLogon
Start-ScheduledTask -TaskName $TaskRunner
Write-Host ""
Write-Host "Runner instalado. Ele aparece em 'Monitor ao vivo' em alguns segundos." -ForegroundColor Green
Stop-Transcript | Out-Null
