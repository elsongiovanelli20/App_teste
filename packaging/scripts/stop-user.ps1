# Provixa.IA (instalação por usuário): para o servidor, o runner e o banco deste perfil.
param([switch]$KeepDatabase)
$ErrorActionPreference = "Continue"
$Install = Split-Path $PSScriptRoot -Parent
$Data = (Get-Content "$Install\data-dir.txt" -Raw).Trim()
Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -like "$Install\*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
if (-not $KeepDatabase) {
    $cfg = @{}
    Get-Content "$Data\testpilot.env" | ForEach-Object { if ($_ -match '^([A-Z_]+)=(.*)$') { $cfg[$Matches[1]] = $Matches[2] } }
    & "$($cfg.TP_PG_BIN)\pg_ctl.exe" -D "$Data\pgdata" -m fast stop 2>$null | Out-Null
}
