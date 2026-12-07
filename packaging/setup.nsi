; Orqion Qortex - instalador (NSIS, licença zlib: gratuito para uso comercial)
Unicode true
SetCompressor /SOLID lzma
RequestExecutionLevel admin
!include "MUI2.nsh"
!include "Sections.nsh"

!define APP "Orqion Qortex"
!define VER "1.1.0"
Name "${APP} ${VER}"
OutFile "..\dist\OrqionQortex-Setup-${VER}.exe"
InstallDir "$PROGRAMFILES64\Orqion Qortex"
BrandingText "${APP} ${VER}"
VIProductVersion "1.1.0.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "FileVersion" "${VER}"
VIAddVersionKey "FileDescription" "Instalador do ${APP}"
VIAddVersionKey "LegalCopyright" "Orqion"

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Instalação do ${APP}"
!define MUI_WELCOMEPAGE_TEXT "Plataforma on-premise de testes de sistemas com IA.$\r$\n$\r$\nSe a versão 1.0 (TestPilot AI) estiver instalada, ela é atualizada: banco, licença, cofre e configurações são mantidos.$\r$\n$\r$\nO instalador usa o Python 3.12 e o PostgreSQL. Se não existirem, eles são baixados dos sites oficiais (ou lidos da pasta prereq, para máquinas sem internet).$\r$\n$\r$\nCada etapa abre uma janela do PowerShell que mostra o progresso e pode pedir dados (endereço do servidor, token do runner)."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TEXT "Instalação concluída.$\r$\n$\r$\nO navegador abre em http://localhost:8470. Na primeira tela, cole a chave de licença gerada para o código desta instalação e crie o administrador.$\r$\n$\r$\nLogs em C:\ProgramData\OrqionQortex (numa atualização da versão 1.0: C:\ProgramData\TestPilot)."
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "PortugueseBR"

Section "-Arquivos" SecFiles
  SetOutPath "$INSTDIR"
  File /r "..\build\stage\*.*"
  WriteUninstaller "$INSTDIR\Desinstalar.exe"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionQortex" "DisplayName" "${APP}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionQortex" "DisplayVersion" "${VER}"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionQortex" "Publisher" "Orqion"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionQortex" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  WriteRegDWORD HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionQortex" "NoModify" 1
SectionEnd

Section "Servidor (API, MCP, interface web, banco)" SecServer
  DetailPrint "Instalando o servidor (janela do PowerShell)..."
  ExecWait '"$WINDIR\sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\scripts\install-server.ps1"' $0
  StrCmp $0 0 +2
    MessageBox MB_ICONEXCLAMATION "A instalação do servidor terminou com erro ($0). Veja C:\ProgramData\OrqionQortex\instalacao-servidor.log"
SectionEnd

Section "Runner nesta máquina (executa os testes)" SecRunner
  DetailPrint "Instalando o runner (janela do PowerShell)..."
  ExecWait '"$WINDIR\sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\scripts\install-runner.ps1"' $0
  StrCmp $0 0 +2
    MessageBox MB_ICONEXCLAMATION "A instalação do runner terminou com erro ($0). Veja C:\ProgramData\OrqionQortex\instalacao-runner.log"
SectionEnd

LangString DESC_SRV ${LANG_PORTUGUESEBR} "Python 3.12, PostgreSQL (16; 15 no Windows Server 2016), banco, configuração e a tarefa que sobe o servidor com o Windows."
LangString DESC_RUN ${LANG_PORTUGUESEBR} "Agente de execução: navegador, apps desktop, OCR e telemetria. Pede o endereço do servidor e o token do runner (cadastre a máquina na interface antes)."
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecServer} $(DESC_SRV)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecRunner} $(DESC_RUN)
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Function .onInit
  ; o runner precisa do token gerado pelo servidor: na primeira instalação, deixe só o servidor marcado
  !insertmacro UnselectSection ${SecRunner}
FunctionEnd

Section "Uninstall"
  ExecWait '"$WINDIR\sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\scripts\uninstall.ps1"'
  RMDir /r "$INSTDIR"
  DeleteRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\OrqionQortex"
SectionEnd
