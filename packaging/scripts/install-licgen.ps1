# Orqion Provixa - instalação do GERADOR DE LICENÇAS (uso exclusivo do fornecedor)
. "$PSScriptRoot\common.ps1"
Assert-Admin
Remove-Item "$env:Public\Desktop\Gerador de Licenças TestPilot.lnk" -ErrorAction SilentlyContinue
$Install = Split-Path $PSScriptRoot -Parent

Write-Step "1/3 Python 3.12 (com Tkinter para a interface)"
$py = Install-Python312 (Join-Path $Install "prereq")

Write-Step "2/3 Pacotes (offline)"
New-Venv $py "$Install\venv-licgen" "$Install\wheelhouse" "$Install\requirements-licgen.txt"
& "$Install\venv-licgen\Scripts\python.exe" -c "import tkinter" 2>$null
if ($LASTEXITCODE) { Write-Warn2 "Tkinter indisponível neste Python: a interface gráfica não abre, mas o comando tplicgen funciona." }

Write-Step "3/3 Atalhos"
$pyw = "$Install\venv-licgen\Scripts\pythonw.exe"
$dir = "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Orqion Provixa"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
New-Shortcut "$dir\Gerador de Licenças.lnk" $pyw "-m tplicgen gui" "$Install\app\license-generator" -Icon "$Install\scripts\provixa.ico"
New-Shortcut "$env:Public\Desktop\Gerador de Licenças Orqion.lnk" $pyw "-m tplicgen gui" "$Install\app\license-generator" -Icon "$Install\scripts\provixa.ico"
@"
@echo off
cd /d "$Install\app\license-generator"
"$Install\venv-licgen\Scripts\python.exe" -m tplicgen %*
"@ | Set-Content -Path "$Install\tplicgen.cmd" -Encoding ASCII
Write-Host ""
Write-Host "Gerador instalado. Abra 'Gerador de Licenças Orqion' na área de trabalho." -ForegroundColor Green
Write-Host "Na primeira abertura ele cria o par de chaves do emissor: FAÇA BACKUP da pasta %APPDATA%\TestPilotLicenseGenerator."
Write-Host "Linha de comando: $Install\tplicgen.cmd issue --customer ... --fingerprint TPA-... --days 365"
Start-Process $pyw -ArgumentList "-m tplicgen gui" -WorkingDirectory "$Install\app\license-generator"
