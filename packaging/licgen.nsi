; Provixa.IA - Gerador de Licenças (uso exclusivo do fornecedor; NÃO entregue aos clientes)
Unicode true
SetCompressor /SOLID lzma
RequestExecutionLevel admin
!include "MUI2.nsh"
!define MUI_ICON "scripts\provixa.ico"
!define MUI_UNICON "scripts\provixa.ico"

!define APP "Provixa.IA - Gerador de Licenças"
!define VER "1.3.1"
Name "${APP}"
OutFile "..\dist\OrqionProvixa-GeradorLicencas-Setup-${VER}.exe"
InstallDir "$PROGRAMFILES64\Orqion Provixa Gerador de Licencas"
VIProductVersion "1.3.1.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "FileVersion" "${VER}"
VIAddVersionKey "FileDescription" "Instalador do Gerador de Licenças"
VIAddVersionKey "LegalCopyright" "Provixa.IA"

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
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionProvixaLicGen" "DisplayName" "${APP}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionProvixaLicGen" "DisplayVersion" "${VER}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionProvixaLicGen" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  ExecWait '"$WINDIR\sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\scripts\install-licgen.ps1"' $0
  StrCmp $0 0 +2
    MessageBox MB_ICONEXCLAMATION "A instalação terminou com erro ($0)."
SectionEnd

Section "Uninstall"
  SetShellVarContext all
  Delete "$DESKTOP\Gerador de Licenças Orqion.lnk"
  Delete "$DESKTOP\Gerador de Licenças Provixa.IA.lnk"
  Delete "$SMPROGRAMS\Orqion Provixa\Gerador de Licenças.lnk"
  Delete "$SMPROGRAMS\Provixa.IA\Gerador de Licenças.lnk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionProvixaLicGen"
  ; a pasta de chaves (%APPDATA%\TestPilotLicenseGenerator) é mantida de propósito
SectionEnd
