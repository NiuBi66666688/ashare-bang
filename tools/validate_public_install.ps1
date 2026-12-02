param(
  [Parameter(Mandatory=$true)][string]$Installer,
  [string]$WorkDir = "C:\AShareBangPublicTest",
  [string]$OutputDir = "",
  [string]$ExpectedSha256 = "ef090a23f280628104d7615b6aa1c888c2b4d603a6d13d970b4ef718edd9c859",
  [switch]$Keep
)
$ErrorActionPreference = "Stop"
function Fail($m) { Write-Host "FAIL: $m" -ForegroundColor Red; exit 2 }
$log = @()
function Say($m) { Write-Host $m; $script:log += $m }
if (-not (Test-Path $Installer)) { Fail "installer missing: $Installer" }
$got = (Get-FileHash $Installer -Algorithm SHA256).Hash.ToLower()
Say "installer SHA256=$got"
if ($ExpectedSha256 -and $got -ne $ExpectedSha256.ToLower()) { Fail "SHA256 mismatch" }
if (Test-Path $WorkDir) { Remove-Item $WorkDir -Recurse -Force }
New-Item -ItemType Directory -Force $WorkDir | Out-Null
Say "silent install -> $WorkDir"
$p = Start-Process -FilePath $Installer -ArgumentList @("/S", "/D=$WorkDir") -Wait -PassThru
if ($p.ExitCode -ne 0) { Fail "installer exit $($p.ExitCode)" }
$exe = Get-ChildItem $WorkDir -Recurse -File -Filter "AShareBang.exe" | Select-Object -First 1
if (-not $exe) { Fail "AShareBang.exe not found after install" }
Say "exe=$($exe.FullName)"
$env:ASHARE_EDITION = "personal"
$env:ASHARE_DATA_DIR = Join-Path $WorkDir ".test-data"
$env:ASHARE_ENGINE_DIR = Join-Path $WorkDir "resources\ashare\engine"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$app = Start-Process -FilePath $exe.FullName -WorkingDirectory $exe.DirectoryName -PassThru
Start-Sleep -Seconds 20
$alive = -not $app.HasExited
Say "app_alive=$alive pid=$($app.Id)"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
$shot = Join-Path $WorkDir "startup.png"
$bmp.Save($shot, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
Say "screenshot=$shot"
# local-identity markers stored as hex so the literals never ship in public source
$hexUser = "57515a5336"
$hexMail = "3232373131303033384071712e636f6d"
function ConvertFrom-Hex([string]$hex) {
  $bytes = for ($i = 0; $i -lt $hex.Length; $i += 2) { [Convert]::ToByte($hex.Substring($i, 2), 16) }
  return -join ($bytes | ForEach-Object { [char]$_ })
}
$privateUser = ConvertFrom-Hex $hexUser
$privateMail = ConvertFrom-Hex $hexMail
$patterns = @($privateUser, $privateMail, "V2V-", "GS_API_KEY")
$hits = @()
Get-ChildItem $WorkDir -Recurse -File -Include *.js,*.json,*.yml,*.yaml,*.md,*.html,*.txt -ErrorAction SilentlyContinue | ForEach-Object {
  $txt = Get-Content $_.FullName -Raw -ErrorAction SilentlyContinue
  foreach ($pat in $patterns) { if ($txt -and $txt.Contains($pat)) { $hits += "$($_.FullName): $pat" } }
}
if ($hits.Count) { Say "PRIVACY_HITS"; $hits | Select-Object -First 20; } else { Say "PRIVACY_SCAN_OK" }
if ($OutputDir) {
  New-Item -ItemType Directory -Force $OutputDir | Out-Null
  Copy-Item $shot (Join-Path $OutputDir "startup.png") -Force -ErrorAction SilentlyContinue
  $log | Set-Content (Join-Path $OutputDir "validation.log") -Encoding UTF8
}
if (-not $Keep) {
  if (-not $app.HasExited) { Stop-Process -Id $app.Id -Force -ErrorAction SilentlyContinue }
  $un = Get-ChildItem $WorkDir -Recurse -File -Filter "Uninstall.exe" | Select-Object -First 1
  if ($un) { Start-Process -FilePath $un.FullName -ArgumentList "/S" -Wait -ErrorAction SilentlyContinue }
}
Say "DONE"
