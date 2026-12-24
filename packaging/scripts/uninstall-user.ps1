# Provixa.IA (instalação por usuário): remove o programa, os atalhos e a entrada em "Aplicativos instalados".
# Os dados (banco, cofre, licença) em %LOCALAPPDATA%\Provixa.IA e as evidências ficam, a menos que use -RemoveData.
param([switch]$RemoveData)
$ErrorActionPreference = "Continue"
$Install = Split-Path $PSScriptRoot -Parent
$Data = (Get-Content "$Install\data-dir.txt" -Raw).Trim()
& "$PSScriptRoot\stop-user.ps1"
$menu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Provixa.IA"
Remove-Item $menu -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Provixa.IA.lnk") -ErrorAction SilentlyContinue
schtasks /Delete /TN "Provixa.IA - manter no ar ($env:USERNAME)" /F 2>$null | Out-Null
Remove-Item (Join-Path ([Environment]::GetFolderPath("Desktop")) "Provixa.IA.lnk") -ErrorAction SilentlyContinue
Remove-Item "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ProvixaIA-Usuario" -Recurse -ErrorAction SilentlyContinue
if ($RemoveData) { Remove-Item $Data -Recurse -Force -ErrorAction SilentlyContinue }
Start-Sleep 1
# a pasta do programa é removida por um processo à parte (este script está dentro dela)
Start-Process -FilePath "$env:ComSpec" -ArgumentList "/c timeout /t 2 >nul & rmdir /s /q `"$Install`"" -WindowStyle Hidden
Write-Host "Provixa.IA removido do seu perfil.$(if (-not $RemoveData) { " Dados mantidos em $Data." })"
