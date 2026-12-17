# Orqion Provixa - funções comuns dos instaladores (PowerShell 5.1: Windows 10/11 e Windows Server 2016+)
$ErrorActionPreference = "Stop"
# Program Files de 64 bits mesmo se o PowerShell for de 32 bits
$PF64 = if ($env:ProgramW6432) { $env:ProgramW6432 } else { $env:ProgramFiles }
$AppName = "Orqion Provixa"
$TaskServer = "Orqion Provixa Servidor"
$TaskRunner = "Orqion Provixa Runner"
$LegacyTasks = @("TestPilot AI Servidor", "TestPilot AI Runner", "Orqion Qortex Servidor", "Orqion Qortex Runner")

# Pasta de dados: a da versão 1.0 (TestPilot) é reaproveitada se já existir, para manter banco, cofre e licença
function Get-DataDir {
    $new = Join-Path $env:ProgramData "OrqionProvixa"
    if (-not (Test-Path "$new\testpilot.env")) {
        foreach ($old in (Join-Path $env:ProgramData "OrqionQortex"), (Join-Path $env:ProgramData "TestPilot")) {
            if (Test-Path "$old\testpilot.env") { return $old }
        }
    }
    return $new
}

# O instalador NSIS é 32 bits: a entrada de "Programas e Recursos" fica em WOW6432Node. Remove das duas visões.
function Remove-UninstallKey($Key) {
    foreach ($root in "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall") {
        Remove-Item "$root\$Key" -Recurse -ErrorAction SilentlyContinue
    }
}

# Para e remove as tarefas das versões com nome antigo (TestPilot AI 1.0, Orqion Qortex 1.1-1.3)
# e encerra o servidor antigo, liberando a porta. Banco, cofre, licença e dados ficam.
function Remove-LegacyInstall {
    $olds = @(
        @{ Name = "TestPilot AI";  Dir = "$PF64\TestPilot AI";  Key = "TestPilotAI";   Runner = "TestPilot AI Runner";
           Links = @("$env:Public\Desktop\TestPilot AI.lnk", "$env:Public\Desktop\Gerador de Licenças TestPilot.lnk", "$env:Public\Desktop\Navegador de testes (TestPilot).lnk") },
        @{ Name = "Orqion Qortex"; Dir = "$PF64\Orqion Qortex"; Key = "OrqionQortex";  Runner = "Orqion Qortex Runner";
           Links = @("$env:Public\Desktop\Orqion Qortex.lnk") })
    $hadRunner = @{}
    foreach ($o in $olds) { $hadRunner[$o.Name] = [bool](Get-ScheduledTask -TaskName $o.Runner -ErrorAction SilentlyContinue) }
    foreach ($t in $LegacyTasks) {
        if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) {
            Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue
            Write-Ok "Tarefa antiga '$t' removida"
        }
    }
    foreach ($o in $olds) {
        $d = $o.Dir
        Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.ExecutablePath -like "$d\venv-*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Remove-Item $o.Links -ErrorAction SilentlyContinue
        Remove-Item "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\$($o.Name)" -Recurse -ErrorAction SilentlyContinue
        Get-NetFirewallRule -DisplayName "$($o.Name)*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
        # a pasta do programa antigo só tem código e ambientes Python (os dados ficam em ProgramData): pode sair,
        # exceto se um runner antigo ainda estiver configurado nela (ele é migrado pelo instalador do runner)
        if ((Test-Path $d) -and -not $hadRunner[$o.Name] -and ($PSScriptRoot -notlike "$d*")) {
            Start-Sleep 2
            Remove-Item $d -Recurse -Force -ErrorAction SilentlyContinue
            Remove-UninstallKey $o.Key
            if (-not (Test-Path $d)) { Write-Ok "Versão antiga ($($o.Name)) removida de $d" }
        }
    }
}
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$PythonVersion = "3.12.10"   # última versão 3.12 com instalador oficial para Windows
$PythonUrl = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-amd64.exe"

function Write-Step($msg) { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg) { Write-Host "    OK  $msg" -ForegroundColor Green }
function Write-Warn2($msg) { Write-Host "    !   $msg" -ForegroundColor Yellow }

function Assert-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Execute como Administrador."
    }
}

function New-RandomSecret([int]$bytes = 36) {
    $b = New-Object byte[] $bytes
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    return ([Convert]::ToBase64String($b)).Replace("+", "A").Replace("/", "B").Replace("=", "")
}

function Find-Python312 {
    $cands = @("$PF64\Python312\python.exe", "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe")
    foreach ($c in $cands) { if (Test-Path $c) { return $c } }
    try { $p = & py -3.12 -c "import sys; print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0 -and $p) { return $p.Trim() } } catch {}
    return $null
}

# Instala o Python 3.12 oficial (com tkinter, usado pelo gerador de licenças) se não houver.
# Para máquinas sem internet: coloque python-3.12.10-amd64.exe na pasta prereq do instalador.
function Install-Python312($PrereqDir) {
    $py = Find-Python312
    if ($py) { Write-Ok "Python 3.12 encontrado: $py"; return $py }
    $exe = Join-Path $PrereqDir "python-$PythonVersion-amd64.exe"
    if (-not (Test-Path $exe)) {
        Write-Host "    Baixando Python $PythonVersion de python.org..."
        $exe = Join-Path $env:TEMP "python-$PythonVersion-amd64.exe"
        Invoke-WebRequest -Uri $PythonUrl -OutFile $exe -UseBasicParsing
    }
    Write-Host "    Instalando Python $PythonVersion (silencioso)..."
    $p = Start-Process -FilePath $exe -ArgumentList "/quiet InstallAllUsers=1 PrependPath=0 Include_tcltk=1 Include_test=0 Include_launcher=1 TargetDir=`"$PF64\Python312`"" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "Falha ao instalar o Python (código $($p.ExitCode))" }
    $py = "$PF64\Python312\python.exe"
    Write-Ok "Python instalado: $py"
    return $py
}

function New-Venv($Python, $VenvDir, $Wheelhouse, $Requirements) {
    if (-not (Test-Path "$VenvDir\Scripts\python.exe")) { & $Python -m venv $VenvDir; if ($LASTEXITCODE) { throw "Falha ao criar o ambiente Python" } }
    & "$VenvDir\Scripts\python.exe" -m pip install --quiet --no-index --find-links $Wheelhouse -r $Requirements
    if ($LASTEXITCODE) { throw "Falha ao instalar os pacotes (pip)" }
    Write-Ok "Pacotes instalados em $VenvDir (offline, a partir de wheelhouse)"
}

function Register-TPTask($Name, $Exe, $Arguments, $WorkDir, [switch]$AtLogon, $EnvFile) {
    $action = New-ScheduledTaskAction -Execute $Exe -Argument $Arguments -WorkingDirectory $WorkDir
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
    if ($AtLogon) {
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
        $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    } else {
        $trigger = New-ScheduledTaskTrigger -AtStartup
        $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    }
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false -ErrorAction SilentlyContinue
    Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger -Settings $settings -Principal $principal | Out-Null
    Write-Ok "Tarefa '$Name' registrada ($(if ($AtLogon) { 'ao entrar no Windows' } else { 'na inicialização, como SYSTEM' }))"
}

function New-Shortcut($Path, $Target, $Arguments = "", $WorkDir = "", $Icon = "") {
    $sh = New-Object -ComObject WScript.Shell
    $lnk = $sh.CreateShortcut($Path)
    $lnk.TargetPath = $Target; $lnk.Arguments = $Arguments
    if ($WorkDir) { $lnk.WorkingDirectory = $WorkDir }
    if ($Icon) { $lnk.IconLocation = $Icon }
    $lnk.Save()
}
