# Abre o navegador de testes do usuário (Chrome/Edge instalado, perfil de testes separado do pessoal, porta de depuração só em 127.0.0.1).
# Entre por ele uma vez nos sistemas que serão testados (SSO, 2FA): os testes no modo "Meu navegador" reaproveitam essas sessões.
param([string]$Url = "", [int]$Port = 9222)
$ErrorActionPreference = "Stop"
$Data = Join-Path $env:LOCALAPPDATA "Provixa.IA"
$browser = if (Test-Path "$Data\browser.txt") { (Get-Content "$Data\browser.txt" -Raw).Trim() } else { "" }
if (-not $browser -or -not (Test-Path $browser)) {
    $browser = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
                 "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
                 "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $browser) { throw "Chrome ou Edge não encontrado nesta máquina" }
$profileDir = Join-Path $Data "navegador-perfil"
New-Item -ItemType Directory -Force -Path $profileDir | Out-Null
$argv = @("--remote-debugging-port=$Port", "--remote-debugging-address=127.0.0.1", "--user-data-dir=`"$profileDir`"", "--no-first-run", "--no-default-browser-check")
if ($Url) { $argv += $Url }
Start-Process -FilePath $browser -ArgumentList $argv
