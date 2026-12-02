# A股帮 0.3.3 安装器构建脚本（卖家/构建机用，不进客户端 zip）
#
# 前置：
#   - 已有一个“品牌化 app 载荷”目录，里面有 app\AShareBang.exe 与 app\resources
#   - NSIS 3.11 可用
#   - Python 依赖已装
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File tools\build_installer.ps1
#   powershell ... -Payload D:\ashare-build\payload-033 -Out D:\out\A股帮-安装程序-0.3.3.exe
#
# 产物：dist\A股帮-安装程序-0.3.3.exe（未签名；签名在发布流水线做）

param(
  [string]$Payload = "D:\ashare-build\payload-033",
  [string]$Nsis = "D:\ashare-build\nsis\nsis-3.11\makensis.exe",
  [string]$Out = "",
  [switch]$SkipPayload
)

$ErrorActionPreference = "Stop"
$Project = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $Out) { $Out = Join-Path $Project "dist\A股帮-安装程序-0.3.3.exe" }
$Payload = (Resolve-Path $Payload).Path
$Nsi = Join-Path $Project "tools\setup.nsi"

if (-not (Test-Path (Join-Path $Payload "app\AShareBang.exe"))) {
  throw "payload 缺 app\AShareBang.exe：$Payload"
}
if (-not (Test-Path (Join-Path $Payload "app\resources\app.asar"))) {
  throw "payload 缺 app\resources\app.asar：$Payload"
}
if (-not (Test-Path $Nsis)) { throw "找不到 NSIS：$Nsis" }
if (-not (Test-Path $Nsi)) { throw "找不到 setup.nsi：$Nsi" }

if (-not $SkipPayload) {
  Write-Host "[1/2] 刷新引擎/插件/profile-seed …"
  & python (Join-Path $Project "tools\make_payload.py") $Project $Payload
  if ($LASTEXITCODE -ne 0) { throw "make_payload 失败：$LASTEXITCODE" }
}

Write-Host "[1.5/2] 加密 8 公式（只改 payload 副本）…"
& python (Join-Path $Project "tools\encrypt_paid_pack.py") "--target" (Join-Path $Payload "app\resources\ashare\backend\app\engine")
if ($LASTEXITCODE -ne 0) { throw "8 公式加密失败：$LASTEXITCODE" }

Write-Host "[2/2] 编译 NSIS 安装器（约 5–10 分钟，lzma 压缩）…"
$dir = Split-Path $Out -Parent
if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
if (Test-Path $Out) { Remove-Item $Out -Force }

& $Nsis "/DPAYLOADDIR=$Payload" "/DOUTFILE=$Out" $Nsi
if ($LASTEXITCODE -ne 0) { throw "makensis 失败：$LASTEXITCODE" }

$f = Get-Item $Out
$hash = (Get-FileHash $Out -Algorithm SHA256).Hash
Write-Host ""
Write-Host ("输出: " + $f.FullName)
Write-Host ("大小: " + [math]::Round($f.Length / 1MB, 1) + " MB")
Write-Host ("SHA256: " + $hash)
Write-Host "未签名；发布前需代码签名。"
