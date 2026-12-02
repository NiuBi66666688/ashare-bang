#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把已安装 profile 装配一遍并打印结果，用于验证 patch 层是否生效。

为什么需要这支工具：
  `dsh --profile desktop --dump-config` 会被 CLI 直接拒绝 ——
  `error: profile "desktop" is managed exclusively by the Electron application`。
  桌面版的 profile 名在 Electron 主进程里硬编码，CLI 不肯读。
  绕过办法：把 profile 复制到一个临时 DSH_HOME 下改个名字再装配。

  另外必须 pop 掉 ELECTRON_RUN_AS_NODE 与 NODE_OPTIONS ——
  在 WorkBuddy 的 shell 里这两个变量是给自家 Electron 用的，
  继承给 dsh.cmd 会让它跑成纯 node，报一堆莫名的错。

用法：
  python tools/dump_config.py                       # 打印全部
  python tools/dump_config.py -g telemetry          # 只看含该关键字的行
  python tools/dump_config.py -o dump.yml           # 存文件
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

INST = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "AShareBang"
PROFILE = Path.home() / ".ashare-bang" / "profiles" / "desktop"


def dump(inst: Path = INST, prof: Path = PROFILE, timeout: int = 240) -> tuple[int, str]:
    dsh_cli = inst / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    if not dsh_cli.is_file():
        return 1, f"找不到 {dsh_cli}"
    with tempfile.TemporaryDirectory() as td:
        home = Path(td) / "home"
        (home / "profiles").mkdir(parents=True)
        shutil.copytree(prof, home / "profiles" / "verify")
        env = dict(os.environ)
        env["DSH_HOME"] = str(home)
        env.pop("ELECTRON_RUN_AS_NODE", None)
        env["NODE_OPTIONS"] = ""
        try:
            proc = subprocess.run(
                ["cmd", "/c", str(dsh_cli), "--profile", "verify", "--dump-config"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                env=env, timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return 1, f"超时 {timeout}s"
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-g", "--grep", default="")
    ap.add_argument("-o", "--out", default="")
    args = ap.parse_args()

    code, out = dump()
    print(f"exit={code}  行数={out.count(chr(10))}")
    if code != 0:
        print("---- 输出尾部 ----")
        print("\n".join(out.splitlines()[-15:]))
        return code

    if args.out:
        Path(args.out).write_text(out, encoding="utf-8")
        print(f"已写入 {args.out}")

    if args.grep:
        lines = out.splitlines()
        for i, line in enumerate(lines):
            if args.grep in line:
                # 命中行连同后两行一起打，config 是缩进在下面的
                print(f"{i + 1:5d} | " + "\n        ".join(lines[i : i + 3]))
    elif not args.out:
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
