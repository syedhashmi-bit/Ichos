; Ichos-Setup.exe: installs for the current user only, so no admin rights are needed.
Unicode true
!include MUI2.nsh
!define UNINST "Software\Microsoft\Windows\CurrentVersion\Uninstall\Ichos"
Name "Ichos"
OutFile "dist\Ichos-Setup.exe"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\Ichos"
SetCompress off ; Ichos.exe is already compressed
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Ichos"
VIAddVersionKey "FileDescription" "Ichos setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" ""
!define MUI_ICON "build\icon.ico"
!define MUI_UNICON "build\icon.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\Ichos.exe"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Section
  SetOutPath "$INSTDIR"
  File "dist\Ichos.exe"
  File "build\licences.txt"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\Ichos.lnk" "$INSTDIR\Ichos.exe"
  WriteRegStr HKCU "${UNINST}" "DisplayName" "Ichos"
  WriteRegStr HKCU "${UNINST}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST}" "DisplayIcon" "$INSTDIR\Ichos.exe"
  WriteRegStr HKCU "${UNINST}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINST}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  ClearErrors
  Delete "$INSTDIR\Ichos.exe"
  IfErrors 0 +3
    MessageBox MB_OK|MB_ICONEXCLAMATION "Close Ichos first, then uninstall it again." /SD IDOK
    Abort
  Delete "$INSTDIR\licences.txt"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\Ichos.lnk"
  RMDir /r "$LOCALAPPDATA\Ichos" ; the unpacked FFmpeg and window settings, never the user's recordings
  DeleteRegKey HKCU "${UNINST}"
SectionEnd
