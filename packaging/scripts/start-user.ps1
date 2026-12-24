# Provixa.IA (instalação por usuário): sobe o banco, o servidor e o runner do perfil, se ainda não estiverem rodando.
param([switch]$Open)
$ErrorActionPreference = "Continue"
$Install = Split-Path $PSScriptRoot -Parent
$Data = (Get-Content "$Install\data-dir.txt" -Raw).Trim()
$cfg = @{}
Get-Content "$Data\testpilot.env" | ForEach-Object { if ($_ -match '^([A-Z_]+)=(.*)$') { $cfg[$Matches[1]] = $Matches[2] } }
$env:TP_DATA_DIR = $Data
New-Item -ItemType Directory -Force -Path "$Data\logs" | Out-Null
function Test-Port([int]$p) { try { $c = New-Object Net.Sockets.TcpClient; $c.Connect("127.0.0.1", $p); $c.Close(); return $true } catch { return $false } }
$vpy = "$Install\venv\Scripts\python.exe"

if (-not (Test-Port ([int]$cfg.TP_PG_PORT))) {
    # desligamento brusco deixa um postmaster.pid velho: se o PID não é de um postgres vivo, o arquivo é removido
    $pidFile = "$Data\pgdata\postmaster.pid"
    if (Test-Path $pidFile) {
        $old = [int]((Get-Content $pidFile -TotalCount 1) -as [int])
        $p = if ($old) { Get-Process -Id $old -ErrorAction SilentlyContinue } else { $null }
        if (-not $p -or $p.ProcessName -notmatch "postgres") { Remove-Item $pidFile -Force -ErrorAction SilentlyContinue }
    }
    Start-Process -FilePath "$($cfg.TP_PG_BIN)\pg_ctl.exe" -ArgumentList "-D `"$Data\pgdata`" -l `"$Data\logs\postgres.log`" -o `"-p $($cfg.TP_PG_PORT) -c listen_addresses=127.0.0.1`" start" -WindowStyle Hidden
    for ($i = 0; $i -lt 60 -and -not (Test-Port ([int]$cfg.TP_PG_PORT)); $i++) { Start-Sleep 1 }
}
$port = [int]$cfg.TP_PORT
# servidor já iniciado e ainda esperando o banco (recuperação após desligamento brusco) não abriu a porta: não sobe outro
$srv = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match "testpilot serve" -and $_.ExecutablePath -like "$Install\*" }
if (-not (Test-Port $port) -and -not $srv) {
    Start-Process -FilePath "$env:ComSpec" -ArgumentList "/c `"`"$vpy`" -m testpilot serve >> `"$Data\logs\server.log`" 2>&1`"" -WorkingDirectory "$Install\app\backend" -WindowStyle Hidden
    for ($i = 0; $i -lt 60 -and -not (Test-Port $port); $i++) { Start-Sleep 1 }
}

# runner local: cadastra na primeira vez (precisa de licença ativa) e sobe se não estiver rodando
$rcfg = Join-Path $Data "runner.json"
if (-not (Test-Path $rcfg) -and (Test-Port $port)) {
    $browser = if (Test-Path "$Data\browser.txt") { (Get-Content "$Data\browser.txt" -Raw).Trim() } else { "" }
    Push-Location "$Install\app\backend"
    & $vpy -m testpilot enroll-runner --config $rcfg --server "http://127.0.0.1:$port" --work-dir "$Data\runner" --executable "$browser" 2>&1 | Out-File -Append "$Data\logs\runner.log"
    Pop-Location
}
$running = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match "tprunner" -and $_.ExecutablePath -like "$Install\*" }
if ((Test-Path $rcfg) -and -not $running) {
    $env:TP_RUNNER_CONFIG = $rcfg
    if (Test-Path "$Data\ms-playwright") { $env:PLAYWRIGHT_BROWSERS_PATH = "$Data\ms-playwright" }
    Start-Process -FilePath "$env:ComSpec" -ArgumentList "/c `"`"$vpy`" -m tprunner >> `"$Data\logs\runner.log`" 2>&1`"" -WorkingDirectory "$Install\app\runner" -WindowStyle Hidden
}
if ($Open) { Start-Process "http://localhost:$port/" }
