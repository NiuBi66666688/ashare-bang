Add-Type @"
using System;
using System.Runtime.InteropServices;
public class ASBMax {
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr after, int x, int y, int cx, int cy, uint flags);
}
"@
$p = Get-Process AShareBang -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -like '*A股帮*' } | Select-Object -First 1
if ($p) {
  $h = $p.MainWindowHandle
  [ASBMax]::ShowWindow($h, 3) | Out-Null
  # 临时置顶，把 DSH/其他窗口压到后面；随后恢复普通层级
  [ASBMax]::SetWindowPos($h, [IntPtr](-1), 0, 0, 0, 0, 0x0001 -bor 0x0002 -bor 0x0040) | Out-Null
  [ASBMax]::SetForegroundWindow($h) | Out-Null
  Start-Sleep -Milliseconds 700
  [ASBMax]::SetWindowPos($h, [IntPtr](-2), 0, 0, 0, 0, 0x0001 -bor 0x0002) | Out-Null
}
