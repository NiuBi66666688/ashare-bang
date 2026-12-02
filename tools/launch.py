"""启动 A股帮（DeepSeek Harness + ashare-bang profile）。

为什么需要这个中间层：
  `cordis.patch.yml` 里的 `!!js process.env.ASHARE_ENGINE_DIR` 是在 DSH
  进程内求值的，所以三个环境变量必须在启动 DSH 之前就设好。
  而 .cmd 脚本按系统代码页解析，写死中文路径会被拆坏 —— 所以环境准备
  放在 Python 里，.cmd 只做一行转发。

用法：
    python tools/launch.py                # 正常启动
    python tools/launch.py --no-open      # 不自动开浏览器
    python tools/launch.py --port 8899
    python tools/launch.py --check        # 只做自检，不启动
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE_DIR = ROOT / "engine"
MCP_ENTRY = ENGINE_DIR / "mcp_server.py"

DSH_DIR_CANDIDATES = [
    os.environ.get("DSH_INSTALL_DIR", ""),
    r"D:\新建文件夹 (6)",
    str(Path.home() / "AppData" / "Local" / "Programs" / "DeepSeek Harness"),
    r"C:\Program Files\DeepSeek Harness",
]

PY_CANDIDATES = [
    os.environ.get("ASHARE_PYTHON", ""),
    str(Path.home() / "AppData" / "Local" / "Programs" / "Python" / "Python314" / "python.exe"),
    "python",
]


def say(msg: str = "") -> None:
    print(msg, flush=True)


def find_dsh_dir() -> Path | None:
    for c in DSH_DIR_CANDIDATES:
        if not c:
            continue
        d = Path(c)
        if (d / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd").exists():
            return d
    return None


def pick_python() -> str:
    for c in PY_CANDIDATES:
        if not c:
            continue
        p = Path(c)
        if p.is_absolute() and p.exists():
            return str(p)
        if not p.is_absolute():
            return c  # 交给 PATH
    return "python"


def python_has_pandas(py: str) -> bool:
    try:
        r = subprocess.run(
            [py, "-c", "import pandas, numpy, cryptography"],
            capture_output=True, timeout=60,
        )
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def preflight() -> tuple[bool, Path, str]:
    ok = True

    dsh_dir = find_dsh_dir()
    if dsh_dir is None:
        say("[错误] 找不到 DeepSeek Harness 安装目录。试过：")
        for c in DSH_DIR_CANDIDATES:
            if c:
                say(f"         {c}")
        say('       可用环境变量指定：set DSH_INSTALL_DIR=你的安装目录')
        ok = False
    else:
        say(f"  DSH      : {dsh_dir}")

    if not MCP_ENTRY.exists():
        say(f"[错误] 找不到引擎入口：{MCP_ENTRY}")
        ok = False
    else:
        say(f"  引擎     : {ENGINE_DIR}")

    py = pick_python()
    say(f"  Python   : {py}")
    if not python_has_pandas(py):
        say("  [警告] 该 Python 缺少 pandas / numpy / cryptography，选股与授权会失败")
        say("         请设 ASHARE_PYTHON 指向已装依赖的解释器")
    else:
        say("  依赖     : pandas / numpy / cryptography 齐全")

    data_dir = Path(os.environ.get("ASHARE_DATA_DIR") or (Path.home() / "AppData" / "Local" / "AShareBang"))
    say(f"  数据目录 : {data_dir}")

    return ok, (dsh_dir or Path(".")), py


def main() -> int:
    ap = argparse.ArgumentParser(description="启动 A股帮")
    ap.add_argument("--check", action="store_true", help="只自检，不启动")
    ap.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    ap.add_argument("--port", default=None, help="监听端口，默认由 DSH 决定")
    ap.add_argument("--host", default=None)
    args, passthrough = ap.parse_known_args()

    say("")
    say("  A股帮")
    say("  ---------------------------------------------")
    ok, dsh_dir, py = preflight()
    say("  ---------------------------------------------")
    say("")

    if not ok:
        return 1
    if args.check:
        say("自检完成（未启动）。")
        return 0

    env = dict(os.environ)
    env["ASHARE_ENGINE_DIR"] = str(ENGINE_DIR)
    env["ASHARE_PYTHON"] = py
    env.setdefault("ASHARE_DATA_DIR", str(Path.home() / "AppData" / "Local" / "AShareBang"))
    # Windows 控制台里中文股票名必须走 UTF-8
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    dsh_cmd = dsh_dir / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    cmd = ["cmd", "/c", str(dsh_cmd), "--profile", "ashare-bang"]
    if args.no_open:
        cmd.append("--no-open")
    if args.port:
        cmd += ["--port", str(args.port)]
    if args.host:
        cmd += ["--host", str(args.host)]
    cmd += passthrough

    try:
        return subprocess.call(cmd, env=env, cwd=str(ROOT))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
