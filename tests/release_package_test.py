#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""0.3.3 更新包：可安装、不含密钥/数据/测试。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="ashare_pkg_"))
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "build_release_package.py"), "--out", str(tmp)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    check(r.returncode == 0, f"打包成功：{r.stderr[:200]}")
    zpath = tmp / "A股帮-0.3.3-更新包.zip"
    check(zpath.is_file() and zpath.stat().st_size > 0, "zip 存在")
    with zipfile.ZipFile(zpath) as z:
        names = set(z.namelist())
    check("VERSION.json" in names, "含 VERSION.json")
    check("engine/mcp_server.py" in names, "含引擎")
    check("dsh/plugins/ashare-panel/lib/client.js" in names, "含面板")
    check("tools/install_profile.py" in names, "含安装器")
    check("backend/app/engine/formulas.dshb" in names, "含 8 公式加密包")
    with zipfile.ZipFile(zpath) as z:
        loader = z.read("backend/app/engine/formulas.py").decode("utf-8", "replace")
    check("加密 pack loader" in loader, "发布包公式入口是 loader")
    check("def f1_capacity" not in loader, "发布包不带公式源码")
    check("tools/license_server.py" not in names, "不含卖家 license server")
    check("tools/license_tool.py" not in names, "不含卖家 license 签发工具")
    for bad in ("keys/ashare_private.pem", "licenses/", "data/", "reports/", "tests/", "tmp/"):
        check(not any(n == bad or n.startswith(bad) for n in names), f"不含 {bad}")
    check(not any(n.lower().endswith((".exe", ".db", ".parquet", ".log")) for n in names), "不含 exe/db/parquet/log")
    print(f"RELEASE_PACKAGE_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
