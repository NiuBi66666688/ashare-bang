#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""验证「前端插件模块有没有被装配进启动图」。

为什么需要这支工具：
  面板到底有没有出现在界面上，用截图证明不了（这台机器的 Electron 渲染进程
  会随机崩，截图全黑），用「读 HTML 源码」也证明不了（页面是 JS 渲染的）。
  但 DSH 的启动图 `globalThis["__DSH_BOOT__"]` 是**服务端拼进首页的**，里面列了
  所有被装配的 client 模块 —— 只要这个图里有我们的包，浏览器就一定会加载它。

  所以这支工具干的事是：拿桌面 profile 起一个 web 服务，把首页抓下来，
  在启动图里找 `dsh-plugin-ashare-panel`。

  它比 `client-boot.log` 更早一步：日志证明"模块跑起来了"，启动图证明
  "服务端已经把它发给浏览器了"。两个都看，才能分清是装配问题还是运行问题。

为什么不能直接用 `--profile desktop`：
  CLI 拒绝读 desktop profile（`managed exclusively by the Electron application`），
  所以复制一份改名 `verify` 再起。

CLI 参数形态（`dsh --help` 实测）：
  `dsh [--profile] <name> [options] [app-args...]`
  `--profile` 只是显式指定，`<name>` 才是位置参数。后面**不能**再跟 `web` ——
  那会被当成传给 app 的多余位置参数，报
  `too many arguments. Expected 0 arguments but got 1: web`。

鉴权（踩过的坑）：
  web 服务的首页要求 cookie。流程是 `GET /?token=<launchToken>` → 303 带
  `Set-Cookie` → 再请求 `/`。必须用带 cookie 容器的 opener 跟随重定向，
  裸请求一律 401 `dsh web authentication required`。

用法：
  python tools/probe_client_modules.py                  # 默认找 ashare 相关包
  python tools/probe_client_modules.py -g dsh-client-ui # 看某个包在不在
  python tools/probe_client_modules.py --all            # 打印全部已装配模块

  也作为 `tools/verify_install.py` 的最后一步自动跑（--no-probe 可跳过）。
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

def _install_dir() -> Path:
    """安装目录：先读注册表（安装器会沿用上次位置），没有才用默认路径。

    写死默认路径会验到另一份旧安装 —— 这个坑在 verify_install.py 里踩过一次。
    """
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\AShareBang") as k:
            val, _ = winreg.QueryValueEx(k, "InstallDir")
            if val:
                return Path(str(val))
    except (ImportError, OSError):
        pass
    return Path(os.environ["LOCALAPPDATA"]) / "Programs" / "AShareBang"


INST = _install_dir()
PROFILE = Path.home() / ".ashare-bang" / "profiles" / "desktop"
URL_RE = re.compile(r"(http://127\.0\.0\.1:\d+/\?token=[A-Za-z0-9_\-]+)")


def run_probe(port: int, timeout: float = 90.0) -> tuple[str, str]:
    """起服务、抓首页。返回 (html, 诊断信息)。"""
    dsh_cli = INST / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    if not dsh_cli.is_file():
        return "", f"找不到 {dsh_cli}"
    if not PROFILE.is_dir():
        return "", f"找不到 profile {PROFILE}"

    td = tempfile.mkdtemp(prefix="dsh_probe_")
    home = Path(td) / "home"
    (home / "profiles").mkdir(parents=True)
    shutil.copytree(PROFILE, home / "profiles" / "verify")

    env = dict(os.environ)
    env["DSH_HOME"] = str(home)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env["NODE_OPTIONS"] = ""

    proc = subprocess.Popen(
        # 参数形态（`dsh --help` 实测）：`dsh [--profile] <name> [options] [app-args]`
        # `--profile` 只是显式指定，<name> 才是位置参数 —— 后面**不能**再跟 `web`，
        # 那会被当成传给 app 的多余位置参数，报
        # "too many arguments. Expected 0 arguments but got 1: web"。
        # `--port` 是 web app 自己的 flag，直接跟在 profile 名后面就行。
        [str(dsh_cli), "--profile", "verify", "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace", env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    url = ""
    lines: list[str] = []
    deadline = time.time() + timeout

    def pump() -> None:
        nonlocal url
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line.rstrip())
            if not url:
                m = URL_RE.search(line)
                if m:
                    url = m.group(1)

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    while time.time() < deadline and not url and proc.poll() is None:
        time.sleep(0.2)

    if not url:
        proc.kill()
        tail = "\n".join(lines[-25:])
        return "", f"没等到带 token 的 URL。输出尾部：\n{tail}"

    # 关键：带 cookie 容器跟随 303，才能拿到首页
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    html = ""
    err = ""
    try:
        with opener.open(url, timeout=25) as r:
            html = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        err = f"HTTP {e.code}: {e.read()[:300]!r}"
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"

    try:
        proc.terminate()
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
    shutil.rmtree(td, ignore_errors=True)

    if not html:
        return "", f"抓首页失败：{err}\n服务输出尾部：\n" + "\n".join(lines[-15:])
    return html, ""


def extract_boot(html: str) -> dict | None:
    """从首页里抠出启动图。

    实际形态是 `globalThis["__DSH_BOOT__"] = {...}`，**不是** `window.__DSH_BOOT__ =`。
    第一版正则写成 `__DSH_BOOT__\\s*=`，被中间的 `"]` 挡住，于是一份明明带着
    我们插件的页面被判成"装配整体失败" —— 诊断工具报假阴性，比没有更糟。
    所以这里不再猜赋值写法：定位变量名，找到后面的第一个 `{`，然后配平括号。
    """
    i = html.find("__DSH_BOOT__")
    if i < 0:
        return None
    j = html.find("{", i)
    if j < 0:
        return None
    depth, in_str, esc = 0, False, False
    for k in range(j, len(html)):
        ch = html[k]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[j : k + 1])
                except json.JSONDecodeError:
                    return None
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8903)
    ap.add_argument("-g", "--grep", default="ashare")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    print(f"[probe] 用桌面 profile 起 web 服务（端口 {args.port}）…")
    html, why = run_probe(args.port)
    if not html:
        print(f"[probe] 失败：{why}")
        return 1
    print(f"[probe] 首页 {len(html)} 字节")

    boot = extract_boot(html)
    if boot is None:
        print("[probe] 首页里没有 __DSH_BOOT__ —— 装配可能整体失败")
        print(html[:600])
        return 1

    entries = boot.get("entries") or []
    names = [e.get("id") or e.get("packageName") or "?" for e in entries]
    print(f"[probe] 启动图 rev={boot.get('rev')} release={boot.get('release')} 模块 {len(names)} 个")

    if args.all:
        for n in sorted(names):
            print("   ", n)
    hits = [n for n in names if args.grep in n]
    print(f"[probe] 含 {args.grep!r} 的模块：{hits or '无'}")

    # 再看一眼首页里注入的 script 行，确认 bundle 路由被写进去了
    # （打包路由的 URL 很长，截断到 90 字，否则一屏全是逗号分隔的包名）
    inject_hits = re.findall(r"[^\s\"'<>]*" + re.escape(args.grep) + r"[^\s\"'<>]*", html)
    uniq = [h if len(h) <= 90 else h[:87] + "…" for h in sorted(set(inject_hits))[:8]]
    print(f"[probe] 首页里出现 {args.grep!r} 的位置：")
    for u in uniq or ["无"]:
        print(f"    {u}")

    return 0 if hits else 2


if __name__ == "__main__":
    raise SystemExit(main())
