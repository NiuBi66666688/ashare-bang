#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""验收安装结果：装完之后跑这一支，确认「装上了」而不只是「装完了」。

为什么需要它：
  安装包能双击、进度条能走完，不代表装出来的东西能用。真正决定能不能用的
  是三件事——profile 里的 bundle 能被解析、MCP 引擎能被拉起来、原版 DSH 没被
  碰过。这三件在 GUI 里看不出来，只能从命令行验。

用法：
  python tools/verify_install.py                 # 验默认位置
  python tools/verify_install.py --dir <安装目录>
  python tools/verify_install.py --home <DSH home>

退出码 0 = 全绿；非 0 = 有硬失败项。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

EXENAME = "AShareBang.exe"
PLUGIN_PKG = "dsh-plugin-ashare-tools"
PANEL_PKG = "dsh-plugin-ashare-panel"
EXPECTED_BUNDLES = {
    "@deepseek-ai/dsh-base",
    "@deepseek-ai/dsh-web-app",
    PLUGIN_PKG,
    PANEL_PKG,
}

# 隐私承诺：这些行必须从层上关掉。行 id 都已在真实装配结果里核对过。
TELEMETRY_ROWS = [
    "session-telemetry-otel",
    "desktop-product-telemetry",
    "product-analytics",
    "message-feedback",
    "ui-message-feedback",
]


def row_disabled(dump_text: str, row_id: str) -> bool:
    """在 dump-config 输出里检查某一行是否 disabled。

    必须按「行块」判断：有些行的 config 长达几十行，`disabled` 落在很后面，
    用固定窗口去 grep 会误判成没关（第一版就踩了，`session-telemetry-otel`
    的 disabled 在第 18 行，而 message-feedback 的在 config 之后）。
    """
    lines = dump_text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip() == f"- id: {row_id}":
            start = i
            break
    if start is None:
        return False
    for line in lines[start + 1 :]:
        if line.startswith("- id:") or line.startswith("# =="):
            break
        if line.strip() == "disabled: true":
            return True
    return False


results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> bool:
    results.append((ok, name, detail))
    mark = "OK  " if ok else "FAIL"
    line = f"[{mark}] {name}"
    if detail:
        line += f" — {detail}"
    print(line)
    return ok


def find_python() -> str:
    """复刻 patch 里的探测顺序，保证验的和跑的是同一个解释器。"""
    cands = [os.environ.get("ASHARE_PYTHON", "")]
    lad = os.environ.get("LOCALAPPDATA", "")
    for v in ("314", "313", "312"):
        cands.append(f"{lad}/Programs/Python/Python{v}/python.exe")
    cands.append("python")
    for c in cands:
        if not c:
            continue
        if c == "python":
            return c
        if Path(c).is_file():
            return c
    return "python"


def installed_dir_from_registry() -> str | None:
    """读注册表里记录的安装目录。

    安装脚本里有 `InstallDirRegKey HKCU "Software\\AShareBang" "InstallDir"`，
    意思是"上次装在哪就还装在哪"。所以用户完全可能不在默认路径 ——
    这个脚本如果只认默认路径，就会出现"验的是另一份旧安装，全绿但没用"，
    这个坑已经踩过一次（D:\\AShareBang 装了新版，C: 那份还是旧的）。
    """
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\AShareBang") as k:
            val, _ = winreg.QueryValueEx(k, "InstallDir")
            return str(val) if val else None
    except OSError:
        return None


def main() -> int:
    default_dir = installed_dir_from_registry() or str(
        Path(os.environ["LOCALAPPDATA"]) / "Programs" / "AShareBang"
    )
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=default_dir)
    ap.add_argument("--home", default=str(Path.home() / ".ashare-bang"))
    ap.add_argument("--probe", action="store_true", default=True,
                    help="额外验证客户端启动图里有没有面板（起临时 web 服务，约 15 秒）")
    ap.add_argument("--no-probe", dest="probe", action="store_false")
    ap.add_argument("--probe-port", type=int, default=8917)
    args = ap.parse_args()

    inst = Path(args.dir)
    home = Path(args.home)
    print(f"安装目录: {inst}")
    if installed_dir_from_registry() == args.dir:
        print("          （来自注册表 HKCU\\Software\\AShareBang）")
    print(f"DSH home: {home}\n")

    # ── 1. 安装目录 ──
    check(inst.is_dir(), "安装目录存在")
    exe = inst / EXENAME
    check(exe.is_file(), f"{EXENAME} 存在", f"{exe.stat().st_size/1024/1024:.1f}MB" if exe.is_file() else "")

    asar = inst / "resources" / "app.asar"
    check(asar.is_file(), "app.asar 存在", f"{asar.stat().st_size/1024/1024:.1f}MB" if asar.is_file() else "")

    engine = inst / "resources" / "ashare" / "engine" / "mcp_server.py"
    check(engine.is_file(), "引擎入口存在", str(engine) if engine.is_file() else "缺 resources/ashare/engine/mcp_server.py")

    for sub in ("backend", "strategies"):
        p = inst / "resources" / "ashare" / sub
        n = len(list(p.rglob("*.py"))) if p.is_dir() else 0
        check(p.is_dir() and n > 0, f"引擎子目录 {sub}/", f"{n} 个 .py")

    engine_dir = inst / "resources" / "ashare" / "backend" / "app" / "engine"
    pack = engine_dir / "formulas.dshb"
    loader = engine_dir / "formulas.py"
    check(pack.is_file(), "8 公式加密包存在", str(pack) if pack.is_file() else "缺 formulas.dshb")
    loader_text = loader.read_text(encoding="utf-8", errors="replace") if loader.is_file() else ""
    check("加密 pack loader" in loader_text, "公式入口是解密 loader")
    check("def f1_capacity" not in loader_text, "安装包不再带公式源码")

    # ── 2. profile 预置 ──
    prof = home / "profiles" / "desktop"
    manifest = prof / "package.json"
    if check(manifest.is_file(), "profile 清单存在", str(manifest)):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            got = set(data.get("dsh", {}).get("profile", {}).get("bundles", []))
            missing = EXPECTED_BUNDLES - got
            check(not missing, "bundle 清单完整", f"缺 {sorted(missing)}" if missing else f"{len(got)} 个")
        except Exception as exc:  # noqa: BLE001
            check(False, "bundle 清单可解析", repr(exc))

    patch = prof / "cordis.patch.yml"
    check(patch.is_file(), "用户 patch 层存在")
    plugin = prof / "node_modules" / PLUGIN_PKG
    check((plugin / "index.js").is_file(), "插件已就位", str(plugin))
    check((plugin / "prompts" / "ashare-system.md").is_file(), "红线 prompt 已就位")
    panel = prof / "node_modules" / PANEL_PKG
    check((panel / "lib" / "index.js").is_file(), "面板 host 已就位", str(panel))
    check((panel / "lib" / "client.js").is_file(), "面板 client 已就位")

    # ── 3. 装配：dump-config ──
    # CLI 拒绝直接读 desktop（Electron 独占），复制成临时名再验。
    dsh_cli = inst / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    if check(dsh_cli.is_file(), "dsh CLI 存在"):
        with tempfile.TemporaryDirectory() as td:
            tmp_home = Path(td) / "home"
            (tmp_home / "profiles").mkdir(parents=True)
            shutil.copytree(prof, tmp_home / "profiles" / "verify")
            env = dict(os.environ)
            env["DSH_HOME"] = str(tmp_home)
            env.pop("ELECTRON_RUN_AS_NODE", None)
            env.pop("NODE_OPTIONS", None)
            try:
                proc = subprocess.run(
                    ["cmd", "/c", str(dsh_cli), "--profile", "verify", "--dump-config"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    env=env, timeout=180,
                )
                out = (proc.stdout or "") + (proc.stderr or "")
                ok = proc.returncode == 0
                check(ok, "dump-config 装配成功", f"exit={proc.returncode} 行数={out.count(chr(10))}")
                if ok:
                    check("mcp-ashare-engine" in out, "MCP 行进入装配")
                    check("ashare:redlines" in out or "dsh-plugin-ashare-tools" in out,
                          "插件层出现在装配结果里")
                    check("ashare-panel-host" in out or "dsh-plugin-ashare-panel" in out,
                          "面板层出现在装配结果里")
                    # 逐个行块检查。不能只 grep "disabled: true" ——
                    # 有些行的 config 比 disabled 长几十行，窗口设窄了会误判成没关。
                    for row in TELEMETRY_ROWS:
                        check(row_disabled(out, row), f"已停用 {row}")
                else:
                    print("  ---- dump-config 输出尾部 ----")
                    print("\n".join(out.splitlines()[-12:]))
            except subprocess.TimeoutExpired:
                check(False, "dump-config 装配成功", "超时 180s")

    # ── 4. 引擎能不能被拉起来 ──
    py = find_python()
    check(True, "探测到的 Python", py)
    if engine.is_file():
        req = (
            '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05",'
            '"capabilities":{},"clientInfo":{"name":"verify","version":"1"}}}\n'
            '{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
        )
        try:
            proc = subprocess.run(
                [py, str(engine)], input=req, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=120,
                env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
            )
            names = []
            for line in (proc.stdout or "").splitlines():
                try:
                    msg = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if msg.get("id") == 2:
                    names = [t["name"] for t in msg.get("result", {}).get("tools", [])]
            check(len(names) >= 6, "引擎返回工具清单", f"{len(names)} 个: {', '.join(names)}")
        except subprocess.TimeoutExpired:
            check(False, "引擎返回工具清单", "超时 120s（首次导入 pandas 较慢）")
        except Exception as exc:  # noqa: BLE001
            check(False, "引擎返回工具清单", repr(exc))

    # ── 5. 原版 DSH 没被碰 ──
    old_home = Path.home() / ".dsh"
    if old_home.is_dir():
        old_prof = old_home / "profiles" / "desktop" / "package.json"
        if old_prof.is_file():
            try:
                ob = set(json.loads(old_prof.read_text(encoding="utf-8"))
                         .get("dsh", {}).get("profile", {}).get("bundles", []))
                check(PLUGIN_PKG not in ob, "原版 DSH profile 未被注入", f"{len(ob)} 个 bundle，无 A股帮")
            except Exception as exc:  # noqa: BLE001
                check(False, "原版 DSH profile 可读", repr(exc))
        else:
            check(True, "原版 DSH 未装过 desktop profile", "跳过")
    else:
        check(True, "本机无原版 DSH", "无需隔离")

    # ── 客户端启动图（唯一能证明"面板会被浏览器加载"的检查） ──
    # 引擎能起、profile 能解析，都不等于界面里会出现面板 —— 那取决于
    # 服务端拼进首页的启动图里有没有我们的 client 模块。
    # 这一步要起一个临时 web 服务，约 15 秒，可以 --no-probe 跳过。
    if args.probe:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import probe_client_modules as probe  # type: ignore

            html, why = probe.run_probe(args.probe_port)
            if not html:
                check(False, "客户端启动图可读取", why)
            else:
                boot = probe.extract_boot(html)
                if boot is None:
                    check(False, "首页里有启动图", f"首页 {len(html)} 字节但没有 __DSH_BOOT__")
                else:
                    ids = [e.get("id") or "" for e in (boot.get("entries") or [])]
                    found = "dsh-plugin-ashare-panel" in ids
                    check(
                        found,
                        "客户端启动图包含面板插件",
                        f"{len(ids)} 个模块" if found else f"{len(ids)} 个模块，未找到面板",
                    )
        except Exception as exc:  # noqa: BLE001
            check(False, "客户端启动图检查", repr(exc))

    # ── 汇总 ──
    bad = [r for r in results if not r[0]]
    print(f"\n{'='*56}")
    print(f"通过 {len(results)-len(bad)}/{len(results)}")
    if bad:
        print("硬失败：")
        for _, name, detail in bad:
            print(f"  - {name} {detail}")
        return 1
    print("全绿。可以启动 AShareBang.exe。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
