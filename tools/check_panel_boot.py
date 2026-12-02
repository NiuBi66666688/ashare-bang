#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""验证 A股帮面板的 client 模块是否真的进了前端 boot 清单。

为什么需要它：
  「host 侧 apply 跑了」不等于「界面里能看到入口」。client-ui 插件的加载是
  另一条链路 —— node 侧的 Loader scan 扫每个已挂载行的 package.json，
  读到 `dsh.client` 且 `platform === "web"` 才把它写进 `__DSH_BOOT__`。
  这条链路上任何一环断掉（漏了 exports["./client"]、platform 写错、
  inject 里的包名不存在），表现都是**界面里静默没有入口**，不报错。

  截图不可靠（这台机器 renderer 会随机崩、屏幕也会黑），所以直接抓
  index.html 看注入的 script 行 —— 那是最接近「浏览器到底加载了什么」的证据。

做法：
  1. 把已安装 profile 复制到临时 DSH_HOME，改名 verify（CLI 拒绝读 desktop）
  2. 起一个 web 服务，从 stdout 抓带 token 的 URL
  3. 请求首页，列出所有注入行里与我们相关的部分
  4. 关掉服务

用法：
  python tools/check_panel_boot.py
  python tools/check_panel_boot.py --port 8901
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

INST = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "AShareBang"
PROFILE = Path.home() / ".ashare-bang" / "profiles" / "desktop"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8901)
    args = ap.parse_args()

    cli = INST / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    if not cli.is_file():
        print(f"找不到 {cli}")
        return 2

    td = tempfile.mkdtemp(prefix="ashare-boot-")
    home = Path(td) / "home"
    (home / "profiles").mkdir(parents=True)
    shutil.copytree(PROFILE, home / "profiles" / "verify")

    env = dict(os.environ)
    env["DSH_HOME"] = str(home)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env["NODE_OPTIONS"] = ""
    env["PYTHONUTF8"] = "1"

    proc = subprocess.Popen(
        ["cmd", "/c", str(cli), "--profile", "verify", "--port", str(args.port), "--no-open"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env,
    )

    url = None
    deadline = time.time() + 90
    try:
        while time.time() < deadline:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    break
                continue
            line = line.rstrip()
            print(f"  [cli] {line}")
            m = re.search(r"https?://127\.0\.0\.1:\d+/\?token=[\w.-]+", line)
            if m:
                url = m.group(0)
                break
        if url is None:
            print("没抓到带 token 的地址")
            return 1

        # 等服务真正可访问。web 后端要把所有插件挂完才接请求，冷启动可能十几秒。
        html = ""
        last = ""
        for _ in range(60):
            try:
                with urllib.request.urlopen(url, timeout=8) as r:
                    html = r.read().decode("utf-8", "replace")
                break
            except Exception as e:  # noqa: BLE001 — 各种连接未就绪的形态都要重试
                last = f"{type(e).__name__}: {e}"
                time.sleep(1)
        if not html:
            print(f"首页取不到（最后一次：{last}）")
            return 1

        print(f"\n首页 {len(html)} 字节")
        rows = re.findall(r'<script[^>]*src="([^"]+)"', html)
        print(f"注入的 script 行 {len(rows)} 条：")
        for r in rows:
            print("   ", r)

        # 关键断言
        hit = [r for r in rows if "ashare" in r.lower()]
        boot = "__DSH_BOOT__" in html
        print()
        print(f"  [{'OK  ' if boot else 'FAIL'}] 页面注入了 __DSH_BOOT__")
        print(f"  [{'OK  ' if hit else 'FAIL'}] 清单里有 A股帮面板模块")
        for h in hit:
            print("        ", h)
        if not hit:
            print("      → 说明 client 模块没进 roster。检查 package.json 的")
            print("        dsh.client.platform / exports[\"./client\"] / inject 包名。")
        return 0 if (boot and hit) else 1
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            proc.kill()
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
