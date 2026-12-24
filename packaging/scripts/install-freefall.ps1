# Provixa.IA - instala o motor de agente opcional FreeFall (MIT) num ambiente Python ISOLADO da maquina de execucao.
# Uso:  powershell -ExecutionPolicy Bypass -File install-freefall.ps1 -Source C:\caminho\freefall
#   -Source: pasta do codigo do FreeFall (clone de https://github.com/walidboulanouar/freefall, versao conferida)
#            ou um arquivo .whl. Nada e baixado de outro lugar alem das dependencias do proprio FreeFall (pip).
# Depois: Configuracoes > Motor de IA > Agentes de execucao > FreeFall. O runner detecta sozinho (capacidade "freefall").
param([Parameter(Mandatory = $true)][string]$Source, [string]$Python = "py")
$ErrorActionPreference = "Stop"
$data = Join-Path $env:LOCALAPPDATA "Provixa.IA\engines\freefall"
$venv = Join-Path $data "venv"
if (-not (Test-Path $Source)) { throw "Origem nao encontrada: $Source" }
New-Item -ItemType Directory -Force $data | Out-Null
if (-not (Test-Path (Join-Path $venv "Scripts\python.exe"))) {
    if ($Python -eq "py") { & py -3.12 -m venv $venv } else { & $Python -m venv $venv }
    if ($LASTEXITCODE -ne 0) { throw "Falha ao criar o ambiente Python (precisa do Python 3.12+)" }
}
# -I: o codigo do FreeFall nao entra no caminho de importacao do pip (ele tem um types.py que sombrearia a biblioteca padrao)
Push-Location $env:TEMP
try {
    & (Join-Path $venv "Scripts\python.exe") -I -m pip install --upgrade pip | Out-Null
    & (Join-Path $venv "Scripts\python.exe") -I -m pip install (Resolve-Path $Source).Path
    if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar o FreeFall" }
} finally { Pop-Location }
$exe = Join-Path $venv "Scripts\freefall.exe"
& $exe --version
Write-Host "FreeFall instalado em $exe. Reinicie o runner para ele anunciar a capacidade 'freefall'."
