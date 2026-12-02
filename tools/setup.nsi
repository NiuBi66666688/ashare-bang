; A股帮 安装程序（NSIS 3.x）
;
; 编译：
;   makensis /DPAYLOADDIR=<payload 绝对路径> /DOUTFILE=<输出 exe> setup.nsi
;
; 设计要点：
;   * RequestExecutionLevel user —— 装到 %LOCALAPPDATA%，不需要管理员，不碰系统目录
;   * 安装目录、DSH home、数据目录全部独立，原版 DeepSeek Harness 一个字节都不动
;   * profile 预置只在不存在时写配置，重装不会覆盖用户自己的 patch 层

Unicode true
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"

!define APPNAME "A股帮"
!define APPVER "0.3.3"
!define EXENAME "AShareBang.exe"
!define APPID "AShareBang"
!define PUBLISHER "A股帮"
!define HOMEDIR ".ashare-bang"

!ifndef PAYLOADDIR
  !error "必须指定 /DPAYLOADDIR=<payload 绝对路径>"
!endif
!ifndef OUTFILE
  !define OUTFILE "A股帮-安装程序-${APPVER}.exe"
!endif

Name "${APPNAME}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\AShareBang"
InstallDirRegKey HKCU "Software\${APPID}" "InstallDir"
RequestExecutionLevel user
SetCompressor zlib
SetCompressorDictSize 64
BrandingText "${APPNAME} ${APPVER}"

VIProductVersion "0.3.3.0"
VIAddVersionKey "ProductName" "${APPNAME}"
VIAddVersionKey "FileDescription" "${APPNAME} 安装程序"
VIAddVersionKey "FileVersion" "${APPVER}"
VIAddVersionKey "ProductVersion" "${APPVER}"
VIAddVersionKey "LegalCopyright" "基于 DeepSeek Harness（MIT）构建"

!define MUI_ICON "${PAYLOADDIR}\app\resources\app.ico"
!define MUI_UNICON "${PAYLOADDIR}\app\resources\app.ico"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXENAME}"
!define MUI_FINISHPAGE_RUN_TEXT "立即启动 ${APPNAME}"
!define MUI_WELCOMEPAGE_TITLE "${APPNAME} 安装向导"
!define MUI_WELCOMEPAGE_TEXT "即将安装 ${APPNAME} —— 一个本地优先的个人 A 股投研智能体。$\r$\n$\r$\n它会安装到你的用户目录，不需要管理员权限，也不会修改你已有的 DeepSeek Harness。$\r$\n$\r$\n所有行情数据、持仓记录只保存在本机。"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

Var PythonFound

Function .onInit
  ; 检测 Python：引擎（pandas/numpy/akshare）跑在系统 Python 上。
  ; NSIS 3.11 的 FileFunc.nsh 没有 SearchPath 宏，这里直接枚举常见安装位置，
  ; 不调 cmd（避免安装时闪一个黑窗）。
  StrCpy $PythonFound ""
  ${If} $PythonFound == ""
    ${If} ${FileExists} "$LOCALAPPDATA\Programs\Python\Python314\python.exe"
      StrCpy $PythonFound "$LOCALAPPDATA\Programs\Python\Python314\python.exe"
    ${EndIf}
  ${EndIf}
  ${If} $PythonFound == ""
    ${If} ${FileExists} "$LOCALAPPDATA\Programs\Python\Python313\python.exe"
      StrCpy $PythonFound "$LOCALAPPDATA\Programs\Python\Python313\python.exe"
    ${EndIf}
  ${EndIf}
  ${If} $PythonFound == ""
    ${If} ${FileExists} "$LOCALAPPDATA\Programs\Python\Python312\python.exe"
      StrCpy $PythonFound "$LOCALAPPDATA\Programs\Python\Python312\python.exe"
    ${EndIf}
  ${EndIf}
  ${If} $PythonFound == ""
    ${If} ${FileExists} "$PROGRAMFILES64\Python314\python.exe"
      StrCpy $PythonFound "$PROGRAMFILES64\Python314\python.exe"
    ${EndIf}
  ${EndIf}
  ${If} $PythonFound == ""
    ${If} ${FileExists} "$PROGRAMFILES64\Python313\python.exe"
      StrCpy $PythonFound "$PROGRAMFILES64\Python313\python.exe"
    ${EndIf}
  ${EndIf}
  ${If} $PythonFound == ""
    ${If} ${FileExists} "$PROGRAMFILES\Python314\python.exe"
      StrCpy $PythonFound "$PROGRAMFILES\Python314\python.exe"
    ${EndIf}
  ${EndIf}
FunctionEnd

Section "主程序" SecMain
  SectionIn RO
  SetOutPath "$INSTDIR"
  File /r "${PAYLOADDIR}\app\*.*"

  ; ── DSH profile 预置 ──
  ; 插件本体每次都覆盖（那是我们的代码）；
  ; package.json / cordis.patch.yml 只在缺失时写入，避免重装冲掉用户改动。
  SetOutPath "$PROFILE\${HOMEDIR}\profiles\desktop\node_modules"
  File /r "${PAYLOADDIR}\profile-seed\node_modules\*.*"

  SetOutPath "$PROFILE\${HOMEDIR}\profiles\desktop"
  ${IfNot} ${FileExists} "$PROFILE\${HOMEDIR}\profiles\desktop\package.json"
    File "${PAYLOADDIR}\profile-seed\package.json"
    File "${PAYLOADDIR}\profile-seed\cordis.patch.yml"
    File "${PAYLOADDIR}\profile-seed\pnpm-workspace.yaml"
  ${EndIf}

  ; ── 许可证 ──
  SetOutPath "$INSTDIR"
  ; File 是编译期指令，${If} ${FileExists} 是运行期判断，挡不住它 ——
  ; 所以这里用 !if /FileExists 做编译期强校验：缺文件直接编译失败，
  ; 而不是打出一个许可证不全的包（MIT 合规要求）。
  !if /FileExists "${PAYLOADDIR}\LICENSE-DSH.txt"
    File "/oname=LICENSE-DeepSeek-Harness.txt" "${PAYLOADDIR}\LICENSE-DSH.txt"
  !else
    !error "缺少 ${PAYLOADDIR}\LICENSE-DSH.txt，MIT 合规不允许打包"
  !endif

  !if /FileExists "${PAYLOADDIR}\THIRD_PARTY_NOTICES.md"
    File "${PAYLOADDIR}\THIRD_PARTY_NOTICES.md"
  !else
    !error "缺少 ${PAYLOADDIR}\THIRD_PARTY_NOTICES.md，MIT 合规不允许打包"
  !endif

  ; ── 快捷方式（用我们的 ico，exe 内嵌图标保持上游原样） ──
  CreateDirectory "$SMPROGRAMS\${APPNAME}"
  CreateShortCut "$SMPROGRAMS\${APPNAME}\${APPNAME}.lnk" "$INSTDIR\${EXENAME}" "" "$INSTDIR\resources\app.ico" 0
  CreateShortCut "$SMPROGRAMS\${APPNAME}\卸载 ${APPNAME}.lnk" "$INSTDIR\Uninstall.exe"
  CreateShortCut "$DESKTOP\${APPNAME}.lnk" "$INSTDIR\${EXENAME}" "" "$INSTDIR\resources\app.ico" 0

  ; ── 卸载信息 ──
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\${APPID}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "DisplayVersion" "${APPVER}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "DisplayIcon" "$INSTDIR\resources\app.ico"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "EstimatedSize" "$0"
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\${APPNAME}.lnk"
  RMDir /r "$SMPROGRAMS\${APPNAME}"

  RMDir /r "$INSTDIR"

  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}"
  DeleteRegKey HKCU "Software\${APPID}"

  ; 用户数据单独确认：行情缓存、持仓账本、persona 都在这里，删了不可恢复
  MessageBox MB_YESNO|MB_ICONQUESTION \
    "是否同时删除 ${APPNAME} 的本机数据？$\r$\n$\r$\n包含：行情缓存、持仓账本、个人交易风格配置、对话记录。$\r$\n位置：$PROFILE\${HOMEDIR} 与 $LOCALAPPDATA\AShareBang$\r$\n$\r$\n选「否」将保留这些数据，以后重装可直接继续用。" \
    IDNO KeepData
  RMDir /r "$PROFILE\${HOMEDIR}"
  RMDir /r "$LOCALAPPDATA\AShareBang"
  RMDir /r "$APPDATA\${APPNAME}"
KeepData:
SectionEnd

Function .onInstSuccess
  ${If} $PythonFound == ""
    IfSilent +2
    MessageBox MB_OK|MB_ICONEXCLAMATION \
      "没有在系统里找到 python.exe。$\r$\n$\r$\n${APPNAME} 的选股引擎需要 Python 3.12+ 以及 pandas / numpy / akshare。$\r$\n请先安装 Python（勾选 Add to PATH），再运行：$\r$\n    pip install pandas numpy akshare$\r$\n$\r$\n界面可以正常打开，但涉及行情计算的功能会提示数据不可用。"
  ${EndIf}
FunctionEnd

