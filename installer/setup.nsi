; HESB-Lens-Setup.exe. Built on Linux by build.sh with makensis 3.09.
Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"
!include "WinVer.nsh"

Name "HESB Lens"
OutFile "${OUT}"
InstallDir "$PROFILE\HESB-Lens"
InstallDirRegKey HKCU "Software\HESB Lens" "Folder"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64
BrandingText "HESB Lens ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "HESB Lens"
VIAddVersionKey "FileDescription" "HESB Lens setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "HESB Lens"
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\HESB Lens"

Var Result

!define MUI_ICON "${STAGE}\hesb-lens.ico"
!define MUI_UNICON "${STAGE}\hesb-lens.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${STAGE}\..\side.bmp"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Install HESB Lens ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "This sets up everything HESB Lens needs on this computer:$\r$\n$\r$\n  -  HESB Lens itself, with its own Python$\r$\n  -  Ollama, the free program that runs the AI$\r$\n  -  Qwen3.5 4B, the free AI that reads the bills$\r$\n$\r$\nOllama and the AI are downloaded now, about 6 GB. After that, HESB Lens works without the internet, and the bills stay on this computer.$\r$\n$\r$\nNo administrator password is needed."
!insertmacro MUI_PAGE_WELCOME
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckFolder
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_PAGE_CUSTOMFUNCTION_PRE FinishText
!define MUI_FINISHPAGE_TITLE "$FinishTitle"
!define MUI_FINISHPAGE_TEXT "$FinishBody"
!define MUI_FINISHPAGE_TEXT_LARGE
!define MUI_FINISHPAGE_RUN "$INSTDIR\runtime\HESB Lens.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open HESB Lens"
Var FinishTitle
Var FinishBody
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "HESB Lens needs 64-bit Windows." /SD IDOK
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "HESB Lens needs Windows 10 or 11." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

; What our own uninstaller leaves: the bills in data\ and settings.toml, and nothing else. $2 becomes 1.
Function LeftByUs
  StrCpy $2 0
  ${IfNot} ${FileExists} "$INSTDIR\data\hesb-lens.db"
  ${AndIfNot} ${FileExists} "$INSTDIR\data\last-check.json"
  ${AndIfNot} ${FileExists} "$INSTDIR\data\hesb-lens.log"
    Return
  ${EndIf}
  StrCpy $2 1
  FindFirst $3 $4 "$INSTDIR\*.*"
  ${DoWhile} $4 != ""
    ${If} $4 != "."
    ${AndIf} $4 != ".."
    ${AndIf} $4 != "data"
    ${AndIf} $4 != "settings.toml"
    ${AndIf} $4 != "uninstall.exe"
      StrCpy $2 0
    ${EndIf}
    FindNext $3 $4
  ${Loop}
  FindClose $3
FunctionEnd

; Never write into a folder that this setup did not make, above all not into another HESB Lens with its bills.
Function FolderProblem
  StrCpy $0 ""
  ${If} ${FileExists} "$INSTDIR\setup\finish_setup.py"
    ${If} ${FileExists} "$INSTDIR\runtime\python312.dll"  ; in use by HESB Lens.exe and by python.exe
      ClearErrors
      FileOpen $1 "$INSTDIR\runtime\python312.dll" a
      ${If} ${Errors}
        StrCpy $0 "HESB Lens is open. Close its window, then try again."
      ${Else}
        FileClose $1
      ${EndIf}
    ${EndIf}
  ${ElseIf} ${FileExists} "$INSTDIR\*.*"
    ${DirState} "$INSTDIR" $1
    Call LeftByUs
    ${If} $1 = 1
    ${AndIf} $2 = 0
      StrCpy $0 "This folder already has other files in it:$\r$\n$INSTDIR$\r$\n$\r$\nChoose a new or empty folder."
    ${EndIf}
  ${EndIf}
FunctionEnd

Function CheckFolder
  Call FolderProblem
  ${If} $0 != ""
    MessageBox MB_ICONEXCLAMATION "$0"
    Abort
  ${EndIf}
FunctionEnd

Section "HESB Lens"
  Call FolderProblem
  ${If} $0 != ""
    MessageBox MB_ICONSTOP "$0" /SD IDOK
    SetErrorLevel 3
    Abort "$0"
  ${EndIf}
  ; An update: the old program goes, data\ and settings.toml stay.
  ${If} ${FileExists} "$INSTDIR\setup\finish_setup.py"
    RMDir /r "$INSTDIR\hesb_lens"
    RMDir /r "$INSTDIR\runtime"
  ${EndIf}
  SetOutPath "$INSTDIR"
  SetOverwrite off
  File "${STAGE}\settings.toml"
  SetOverwrite on
  File /r /x settings.toml "${STAGE}\*.*"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "Software\HESB Lens" "Folder" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "HESB Lens"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\hesb-lens.ico"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $1 $2 $3
  WriteRegDWORD HKCU "${UNKEY}" "EstimatedSize" "$1"
  CreateShortCut "$DESKTOP\HESB Lens.lnk" "$INSTDIR\runtime\HESB Lens.exe" "" "$INSTDIR\hesb-lens.ico"
  CreateDirectory "$SMPROGRAMS\HESB Lens"
  CreateShortCut "$SMPROGRAMS\HESB Lens\HESB Lens.lnk" "$INSTDIR\runtime\HESB Lens.exe" "" "$INSTDIR\hesb-lens.ico"
  CreateShortCut "$SMPROGRAMS\HESB Lens\Test HESB Lens.lnk" "$INSTDIR\CHECK.cmd" "" "$INSTDIR\hesb-lens.ico"
  CreateShortCut "$SMPROGRAMS\HESB Lens\Finish or repair the setup.lnk" "$INSTDIR\SETUP.cmd" "" "$INSTDIR\hesb-lens.ico"
  ; /S unpacks only. An IT person then runs SETUP.cmd.
  StrCpy $Result 1
  ${IfNot} ${Silent}
    DetailPrint "Setting up Ollama and the AI in the black window. Follow the progress there."
    ExecWait '"$SYSDIR\cmd.exe" /c ""$INSTDIR\SETUP.cmd" /auto"' $Result
  ${EndIf}
SectionEnd

Function FinishText
  ${If} $Result = 0
    StrCpy $FinishTitle "HESB Lens is ready"
    StrCpy $FinishBody "Everything is installed, and the AI read two sample receipts.$\r$\n$\r$\nOpen HESB Lens from the desktop. It opens in its own window, and closing the window stops it."
  ${ElseIf} $Result = 2
    StrCpy $FinishTitle "HESB Lens is installed"
    StrCpy $FinishBody "Everything is installed, but the test with the sample receipts found something. You can open HESB Lens and try a bill.$\r$\n$\r$\nTo test again, choose Test HESB Lens in the Start menu."
  ${Else}
    StrCpy $FinishTitle "The setup is not finished yet"
    StrCpy $FinishBody "HESB Lens is on this computer, but Ollama or the AI is still missing.$\r$\n$\r$\nCheck the internet connection. Then choose Finish or repair the setup in the Start menu, under HESB Lens. It goes on where it stopped."
  ${EndIf}
FunctionEnd

Section "Uninstall"
  ClearErrors
  FileOpen $1 "$INSTDIR\runtime\python312.dll" a
  ${If} ${Errors}
    MessageBox MB_ICONSTOP "HESB Lens is open. Close its window, then try again." /SD IDOK
    Abort
  ${EndIf}
  FileClose $1
  RMDir /r "$INSTDIR\hesb_lens"
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\samples"
  RMDir /r "$INSTDIR\setup"
  RMDir /r "$INSTDIR\tools"
  Delete "$INSTDIR\START.cmd"
  Delete "$INSTDIR\CHECK.cmd"
  Delete "$INSTDIR\SETUP.cmd"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\THIRD-PARTY.txt"
  Delete "$INSTDIR\hesb-lens.ico"
  Delete "$INSTDIR\uninstall.exe"
  Delete "$DESKTOP\HESB Lens.lnk"
  RMDir /r "$SMPROGRAMS\HESB Lens"
  RMDir /r "$LOCALAPPDATA\HESB Lens\window"
  RMDir "$LOCALAPPDATA\HESB Lens"
  DeleteRegKey HKCU "${UNKEY}"
  DeleteRegKey HKCU "Software\HESB Lens"
  ${If} ${FileExists} "$INSTDIR\data\*.*"
    MessageBox MB_ICONINFORMATION "HESB Lens is removed. Your bills and answers were kept in:$\r$\n$INSTDIR\data$\r$\nWhen you install HESB Lens there again, they come back.$\r$\n$\r$\nOllama and the AI were kept too, because other programs may use them. You can remove Ollama in Windows Settings, under Apps." /SD IDOK
  ${Else}
    Delete "$INSTDIR\settings.toml"
    RMDir "$INSTDIR"
  ${EndIf}
SectionEnd
