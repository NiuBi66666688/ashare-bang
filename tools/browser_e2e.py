"""在真实浏览器里把面板五个页签点一遍。

为什么需要这支工具：
  `tests/panel_render_test.mjs` 验的是**源码里有没有那些结构**，
  `tools/verify_install.py` 验的是**模块有没有进启动图**。
  两者都证明不了「用户点开真的能看到东西」—— 中间还隔着 React 渲染、
  插槽注册、跨源请求三件事。这台机器的 Electron 渲染进程起不来
  （`apply()` 不执行、截图全黑），所以只能绕到 web 模式：
  起 DSH 的 web 服务 + 真 Chrome，用 token 登进去点。

它验的是四件事：
  1. 侧边栏出现「A股帮」入口 —— 说明 `sidebar.panellist` 插槽注册成功
  2. 点进去能渲染出五个页签 —— 说明 `main` 插槽 key 对得上
  3. 每个页签点开都有内容、且没有 JS 报错 —— 说明组件没在渲染期炸
  4. 面板自己往 `/api/booted` 上报了 `health=ok` —— 说明跨源通道真的通

用法：
  python tools/browser_e2e.py                # 无头，跑完给结论
  python tools/browser_e2e.py --headed       # 看得见窗口（人工复核用）
  python tools/browser_e2e.py --shots D:\\tmp\\shots
"""

from __future__ import annotations

import argparse
import http.cookiejar
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import winreg
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
URL_RE = re.compile(r"(http://127\.0\.0\.1:\d+/\?token=[A-Za-z0-9_\-]+)")

# 面板自己会从 8765 开始逐个探测；放第一个口子最省事
PANEL_PORT = 8765
WEB_PORT = 8913

TABS = [
    ("今日榜单", ["今日榜单", "A股帮"]),
    ("持仓", ["持仓"]),
    ("个股诊断", ["个股诊断", "诊断"]),
    ("策略", ["策略"]),
    ("告警", ["告警"]),
]

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> bool:
    results.append((bool(ok), name, detail))
    mark = "OK  " if ok else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""), flush=True)
    return bool(ok)


def install_dir() -> Path:
    """安装目录：先读注册表，安装器会沿用上次的位置。"""
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\AShareBang")
        d = Path(winreg.QueryValueEx(k, "InstallDir")[0])
        if (d / "AShareBang.exe").is_file():
            return d
    except OSError:
        pass
    return Path(os.environ["LOCALAPPDATA"]) / "Programs" / "AShareBang"


INST = install_dir()
PROFILE = Path.home() / ".ashare-bang" / "profiles" / "desktop"


def port_free(port: int) -> bool:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def wait_http(url: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.4)
    return False


def start_panel(shots: Path) -> subprocess.Popen:
    py = sys.executable
    srv = INST / "resources" / "ashare" / "engine" / "panel_server.py"
    if not srv.is_file():
        raise SystemExit(f"找不到面板服务：{srv}")
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    p = subprocess.Popen(
        [py, str(srv), "--port", str(PANEL_PORT)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace", env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if not wait_http(f"http://127.0.0.1:{PANEL_PORT}/api/health", 40):
        p.kill()
        raise SystemExit("面板服务没起来")
    return p


def start_web() -> tuple[subprocess.Popen, str, str]:
    """起 DSH web，返回 (进程, 带 token 的 URL, 临时 home)。"""
    cli = INST / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    if not cli.is_file():
        raise SystemExit(f"找不到 dsh CLI：{cli}")
    if not PROFILE.is_dir():
        raise SystemExit(f"找不到 profile：{PROFILE}")

    td = tempfile.mkdtemp(prefix="dsh_e2e_")
    home = Path(td) / "home"
    (home / "profiles").mkdir(parents=True)
    shutil.copytree(PROFILE, home / "profiles" / "verify")

    env = dict(os.environ)
    env["DSH_HOME"] = str(home)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env["NODE_OPTIONS"] = ""

    # `dsh [--profile] <name> [options]`：<name> 是位置参数，后面不能再跟 `web`
    proc = subprocess.Popen(
        [str(cli), "--profile", "verify", "--port", str(WEB_PORT)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace", env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    url = ""
    lines: list[str] = []

    def pump() -> None:
        nonlocal url
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line.rstrip())
            if not url:
                m = URL_RE.search(line)
                if m:
                    url = m.group(1)

    threading.Thread(target=pump, daemon=True).start()
    deadline = time.time() + 100
    while time.time() < deadline and not url and proc.poll() is None:
        time.sleep(0.2)
    if not url:
        proc.kill()
        raise SystemExit("没等到带 token 的 URL：\n" + "\n".join(lines[-20:]))
    return proc, url, td


def dismiss_modals(page, rounds: int = 3) -> list[str]:
    """关掉首启弹窗。

    「预览版说明」这类对话框带一层全屏遮罩，遮罩会拦掉所有点击 ——
    表现是「元素明明可见、就是点不动」。所以必须先关弹窗再点侧边栏。
    返回关掉的按钮文案，便于报告里说清楚点掉了什么。
    """
    closed: list[str] = []
    for _ in range(rounds):
        hit = False
        for label in ("继续", "知道了", "我知道了", "开始使用", "稍后", "关闭"):
            try:
                btn = page.get_by_role("button", name=label, exact=True)
                if btn.count() > 0 and btn.first.is_visible():
                    btn.first.click(timeout=4000)
                    closed.append(label)
                    hit = True
                    page.wait_for_timeout(1200)
                    break
            except Exception:  # noqa: BLE001
                continue
        if not hit:
            break
    return closed


def chrome_path() -> str | None:
    for c in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ):
        if Path(c).is_file():
            return c
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    ap.add_argument("--shots", default="", help="截图目录，默认临时目录")
    ap.add_argument("--keep", action="store_true", help="跑完不关服务，便于人工接着看")
    args = ap.parse_args()

    shots = Path(args.shots) if args.shots else Path(tempfile.mkdtemp(prefix="ashare_e2e_"))
    shots.mkdir(parents=True, exist_ok=True)

    exe = chrome_path()
    if exe is None:
        print("没有可用的 Chrome/Edge，无法做浏览器验证")
        return 2

    for p in (PANEL_PORT, WEB_PORT):
        if not port_free(p):
            print(f"端口 {p} 被占用，先关掉占用它的进程再跑")
            return 2

    print(f"安装目录: {INST}")
    print(f"截图目录: {shots}\n")

    panel = None
    web = None
    home_td = ""
    boot_before = 0
    boot_log = Path(os.environ["LOCALAPPDATA"]) / "AShareBang" / "client-boot.log"
    if boot_log.is_file():
        boot_before = boot_log.stat().st_size

    try:
        panel = start_panel(shots)
        check(True, "面板服务已启动", f"127.0.0.1:{PANEL_PORT}")

        web, url, home_td = start_web()
        check(True, "DSH web 已启动", f"127.0.0.1:{WEB_PORT}")

        from playwright.sync_api import sync_playwright

        console: list[str] = []
        pageerrors: list[str] = []
        failed: list[str] = []

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=not args.headed, executable_path=exe)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900},
                                      locale="zh-CN")
            page = ctx.new_page()
            page.on("console", lambda m: console.append(f"{m.type}: {m.text}") if m.type == "error" else None)
            page.on("pageerror", lambda e: pageerrors.append(str(e)))
            page.on("requestfailed", lambda r: failed.append(f"[{r.failure}] {r.url[:90]}"))

            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(6000)
            page.screenshot(path=str(shots / "01-shell.png"))

            closed = dismiss_modals(page)
            if closed:
                page.screenshot(path=str(shots / "01b-after-modal.png"))
                check(True, "首启弹窗已关闭", "点了 " + "、".join(closed))

            # 侧边栏入口。**不能**用 get_by_text("A股帮") —— 左上角品牌 Logo
            # 也是这三个字，`.first` 会点到 Logo 上，界面毫无反应还不报错。
            # 真正的入口是 nav 里的 <button>（面板插槽 sidebar.panellist 渲染出来的）。
            entry = page.locator("nav button").filter(has_text="A股帮").first
            try:
                entry.wait_for(state="visible", timeout=45000)
                found = entry.count() > 0
            except Exception:  # noqa: BLE001
                found = False
            check(found, "侧边栏出现「A股帮」入口",
                  "" if found else "45 秒内没出现，页面可能停在登录/引导页")

            if found:
                entry.click()
                page.wait_for_timeout(4000)
                page.screenshot(path=str(shots / "02-board.png"))

                body = page.inner_text("body")
                missing = [t for t, _ in TABS if t not in body]
                check(not missing, "五个页签全部渲染出来",
                      "缺：" + "、".join(missing) if missing else "今日榜单/持仓/个股诊断/策略/告警")

                for i, (label, markers) in enumerate(TABS):
                    try:
                        page.get_by_role("button", name=label, exact=True).first.click(timeout=8000)
                    except Exception:  # noqa: BLE001
                        page.get_by_text(label, exact=True).first.click(timeout=8000)
                    page.wait_for_timeout(2500)
                    page.screenshot(path=str(shots / f"{i + 3:02d}-{label}.png"))
                    text = page.inner_text("body")
                    hit = [m for m in markers if m in text]
                    # 内容非空：切页签后正文长度应明显超过只剩导航
                    check(bool(hit) and len(text) > 120, f"页签「{label}」有内容",
                          f"正文 {len(text)} 字，命中 {hit}")
                    # 引擎/数据不可用时页面必须给出原因，不能白屏
                    if "连不上" in text or "没有数据" in text:
                        print(f"       注意：「{label}」显示数据不可用（浏览器侧正常，是引擎数据源问题）")

            errors = [e for e in pageerrors if "ResizeObserver" not in e]
            check(not errors, "没有未捕获的 JS 异常",
                  "" if not errors else errors[0][:160])

            # 诊断上报那一条会被记成 ERR_ABORTED：关首启弹窗时页面重渲染，
            # 把还在途中的 no-cors 请求打断了。服务端其实已经收到并写了日志
            # （下面「浏览器侧上报了启动痕迹」就是证据），所以不算真失败。
            # 但**只**放过这一条，别的失败照样算数 —— 否则这个检查就成了摆设。
            real_failed = [f for f in failed if "/api/booted/ping" not in f]
            check(not real_failed, "没有真正失败的请求",
                  f"{len(real_failed)} 个" + (f"，首个：{real_failed[0][:140]}" if real_failed else ""))
            if len(failed) > len(real_failed):
                print("       说明：/api/booted/ping 被记为 ERR_ABORTED —— "
                      "关弹窗时页面重渲染打断了在途请求，服务端已收到")

            if args.keep:
                print("\n--keep：服务保持运行，浏览器 60 秒后关闭")
                page.wait_for_timeout(60000)
            browser.close()

        # 面板上报的痕迹：浏览器真的调到了面板服务
        time.sleep(1.5)
        grew = boot_log.is_file() and boot_log.stat().st_size > boot_before
        last = ""
        if boot_log.is_file():
            tail = boot_log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            last = tail[-1] if tail else ""
        check(grew, "浏览器侧上报了启动痕迹", last[:150])
        check('"health": "ok"' in last or '"health":"ok"' in last,
              "上报里 health=ok（跨源通道真的通）", last[:150])

    finally:
        for proc in (web, panel):
            if proc is None:
                continue
            try:
                proc.terminate()
                proc.wait(timeout=8)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        if home_td:
            shutil.rmtree(home_td, ignore_errors=True)

    passed = sum(1 for ok, _, _ in results if ok)
    total = len(results)
    print("\n" + "=" * 58)
    print(f"通过 {passed}/{total}")
    if passed < total:
        print("未通过的项：")
        for ok, name, detail in results:
            if not ok:
                print(f"  - {name} {detail}")
        print(f"\n截图在 {shots}，先看截图再改代码。")
        return 1
    print(f"截图在 {shots}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
