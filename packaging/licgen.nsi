; Orqion Qortex - Gerador de Licenças (uso exclusivo do fornecedor; NÃO entregue aos clientes)
Unicode true
SetCompressor /SOLID lzma
RequestExecutionLevel admin
!include "MUI2.nsh"

!define APP "Orqion Qortex - Gerador de Licenças"
!define VER "1.1.0"
Name "${APP}"
OutFile "..\dist\OrqionQortex-GeradorLicencas-Setup-${VER}.exe"
InstallDir "$PROGRAMFILES64\Orqion Qortex Gerador de Licencas"
VIProductVersion "1.1.0.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "FileVersion" "${VER}"
VIAddVersionKey "FileDescription" "Instalador do Gerador de Licenças"
VIAddVersionKey "LegalCopyright" "Orqion"

!define MUI_WELCOMEPAGE_TEXT "Emite as chaves de liberação dos clientes: validade, módulos e limites.$\r$\n$\r$\nA chave privada do emissor fica só nesta máquina, protegida por senha, em %APPDATA%\TestPilotLicenseGenerator. Faça backup dessa pasta: sem ela não dá para renovar licenças."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "PortugueseBR"

Section "Gerador"
  SetOutPath "$INSTDIR"
  File /r "..\build\licgen\*.*"
  WriteUninstaller "$INSTDIR\Desinstalar.exe"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionQortexLicGen" "DisplayName" "${APP}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionQortexLicGen" "DisplayVersion" "${VER}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionQortexLicGen" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  ExecWait '"$WINDIR\sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\scripts\install-licgen.ps1"' $0
  StrCmp $0 0 +2
    MessageBox MB_ICONEXCLAMATION "A instalação terminou com erro ($0)."
SectionEnd

Section "Uninstall"
  SetShellVarContext all
  Delete "$DESKTOP\Gerador de Licenças Orqion.lnk"
  Delete "$SMPROGRAMS\Orqion Qortex\Gerador de Licenças.lnk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionQortexLicGen"
  ; a pasta de chaves (%APPDATA%\TestPilotLicenseGenerator) é mantida de propósito
SectionEnd
