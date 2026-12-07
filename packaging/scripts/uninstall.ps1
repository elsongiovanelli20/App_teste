# Orqion Qortex - remoção (mantém banco, diretório raiz e chaves, a menos que -RemoveData)
param([switch]$RemoveData)
. "$PSScriptRoot\common.ps1"
Assert-Admin
foreach ($t in @($TaskServer, $TaskRunner) + $LegacyTasks) {
    Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue
}
Get-NetFirewallRule -DisplayName "Orqion Qortex*", "TestPilot AI*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Remove-Item "$env:Public\Desktop\Orqion Qortex.lnk", "$env:Public\Desktop\Navegador de testes (Orqion).lnk", "$env:Public\Desktop\Gerador de Licenças Orqion.lnk" -ErrorAction SilentlyContinue
Remove-Item "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Orqion Qortex" -Recurse -ErrorAction SilentlyContinue
if ($RemoveData) {
    $d = Get-DataDir
    Write-Warn2 "Removendo configuração em $d (o banco PostgreSQL e o diretório raiz NÃO são apagados)."
    Remove-Item $d -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Ok "Orqion Qortex removido."
