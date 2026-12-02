"""把 A股帮 装成一个 DSH profile（幂等，可重复执行）。

为什么用 Python 而不是 .cmd 写全部逻辑：
  cmd 按系统代码页解析脚本，中文路径 + 嵌套引号 + 多行续行极易被拆坏；
  而引擎本来就依赖 Python，用它处理路径和 JSON 最稳。

做四件事：
  1. 从 web 模板创建 profile（已存在则不动，保留用户改动）
  2. 用 junction 把本项目的 dsh/plugins/ashare-tools 接进 profile
     （不用 `dsh plugin add`：pnpm 对含中文的 `link:` 路径会静默装空）
  3. 写 profile 的 package.json（bundles 有序列表）与 cordis.patch.yml
  4. `--dump-config` 验收，确认我们的层真的被加载

用法：
    python tools/install_profile.py
    python tools/install_profile.py --dsh-dir "D:\\DeepSeek Harness"
    python tools/install_profile.py --profile ashare-bang --print-only
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SRC = ROOT / "dsh" / "plugins" / "ashare-tools"
PANEL_SRC = ROOT / "dsh" / "plugins" / "ashare-panel"
PROFILE_PATCH = ROOT / "dsh" / "profiles" / "ashare-bang" / "cordis.patch.yml"

# 我们的 bundle 必须排在 web-app 之后，这样 personaPrefix 与 MCP 行才由我们说了算。
# panel 必须排在 tools 之后：它只负责拉起面板数据服务 + 挂载侧边栏。
BUNDLES = [
    "@deepseek-ai/dsh-base",
    "@deepseek-ai/dsh-web-app",
    "dsh-plugin-ashare-tools",
    "dsh-plugin-ashare-panel",
]

DSH_DIR_CANDIDATES = [
    os.environ.get("DSH_INSTALL_DIR", ""),
    r"D:\新建文件夹 (6)",
    str(Path.home() / "AppData" / "Local" / "Programs" / "DeepSeek Harness"),
    r"C:\Program Files\DeepSeek Harness",
]


def say(msg: str = "") -> None:
    print(msg, flush=True)


def find_dsh_dir(explicit: str | None) -> Path | None:
    cands = [explicit] if explicit else []
    cands += DSH_DIR_CANDIDATES
    for c in cands:
        if not c:
            continue
        d = Path(c)
        if (d / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd").exists():
            return d
    return None


def run(cmd: list[str], cwd: Path | None = None, quiet: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )


def step1_create_profile(dsh_cmd: Path, profile: str, profile_dir: Path) -> bool:
    if (profile_dir / "package.json").exists():
        say(f"[1/4] profile 已存在，跳过创建：{profile_dir}")
        return True

    say(f"[1/4] 从 web 模板创建 profile: {profile}")
    r = run([str(dsh_cmd), "--profile", profile, "--from-default-profile", "web", "--dump-config"])
    if not (profile_dir / "package.json").exists():
        say("      创建失败：")
        say((r.stderr or r.stdout or "")[:1500])
        return False
    say("      完成")
    return True


def step2_link_plugins(profile_dir: Path) -> bool:
    say("[2/4] 接入插件目录（junction：tools + panel）")
    nm = profile_dir / "node_modules"
    nm.mkdir(exist_ok=True)
    links = [
        (nm / "dsh-plugin-ashare-tools", PLUGIN_SRC),
        (nm / "dsh-plugin-ashare-panel", PANEL_SRC),
    ]
    for link, src in links:
        if not src.exists():
            say(f"      失败：找不到插件目录 {src}")
            return False
        if link.exists() or link.is_symlink():
            # rmdir 对 junction 有效；Path.unlink 对目录会失败
            run(["cmd", "/c", "rmdir", str(link)])
        r = run(["cmd", "/c", "mklink", "/J", str(link), str(src)])
        if not (link / "package.json").exists():
            say(f"      失败：mklink 没能建立链接 {link.name}")
            say((r.stderr or r.stdout or "").strip()[:500])
            say("      处理：右键以管理员身份运行，或开启 Windows 开发者模式")
            return False
        say(f"      完成 → {link}")
    return True


def build_profile_package() -> dict:
    """profile 的 package.json 内容；单独抽出来便于测试。"""
    return {
        "name": "dsh-profile-ashare-bang",
        "private": True,
        "version": "0.3.3",
        "dependencies": {
            # 用正斜杠，pnpm 与 Node 都认
            "dsh-plugin-ashare-tools": "link:" + PLUGIN_SRC.as_posix(),
            "dsh-plugin-ashare-panel": "link:" + PANEL_SRC.as_posix(),
        },
        "dsh": {"profile": {"bundles": BUNDLES}},
    }


def step3_write_config(profile_dir: Path) -> bool:
    say("[3/4] 写入 profile 配置")

    pkg = build_profile_package()
    (profile_dir / "package.json").write_text(
        json.dumps(pkg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    if not PROFILE_PATCH.exists():
        say(f"      失败：找不到 {PROFILE_PATCH}")
        return False
    shutil.copyfile(PROFILE_PATCH, profile_dir / "cordis.patch.yml")

    say(f"      package.json + cordis.patch.yml → {profile_dir}")
    return True


def step4_verify(dsh_cmd: Path, profile: str) -> bool:
    say("[4/4] 验收：dump-config 看层")
    r = run([str(dsh_cmd), "--profile", profile, "--dump-config"])
    out = (r.stdout or "") + (r.stderr or "")

    if r.returncode != 0:
        say(f"      dump 失败（退出码 {r.returncode}）：")
        say(out[:2000])
        return False

    checks = [
        ("我们的 bundle 层", "# == dsh-plugin-ashare-tools" in out or
         "patched by dsh-plugin-ashare-tools" in out),
        ("面板 host 行", "ashare-panel-host" in out or "dsh-plugin-ashare-panel" in out),
        ("MCP 行", "mcp-ashare-engine" in out),
        ("A股帮 persona", "A股帮" in out),
        ("遥测已关", "session-telemetry-otel" in out and "disabled: true" in out),
        ("工作目录", "defaultDirectory" in out),
    ]
    ok = True
    for name, passed in checks:
        say(f"      {'OK  ' if passed else 'FAIL'}  {name}")
        ok = ok and passed

    if not ok:
        say("")
        say("      以下是完整 dump 的前 60 行，便于排查：")
        for line in out.splitlines()[:60]:
            say("      " + line)
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description="把 A股帮 装成 DSH profile")
    ap.add_argument("--dsh-dir", default=None, help="DeepSeek Harness 安装目录")
    ap.add_argument("--profile", default="ashare-bang")
    ap.add_argument("--dsh-home", default=None, help="DSH home 目录，默认 用户目录/.dsh")
    ap.add_argument("--print-only", action="store_true", help="只打印将要做什么")
    args = ap.parse_args()

    dsh_home = Path(args.dsh_home) if args.dsh_home else Path.home() / ".dsh"
    profile_dir = dsh_home / "profiles" / args.profile

    say("=== A股帮 安装器 ===")
    say(f"  项目目录: {ROOT}")
    say(f"  profile : {profile_dir}")

    for src in (PLUGIN_SRC, PANEL_SRC):
        if not src.exists():
            say(f"[错误] 找不到插件目录：{src}")
            return 1

    dsh_dir = find_dsh_dir(args.dsh_dir)
    if dsh_dir is None:
        say("[错误] 找不到 DeepSeek Harness 安装目录。")
        say("       试过这些位置：")
        for c in DSH_DIR_CANDIDATES:
            if c:
                say(f"         {c}")
        say('       请指定：python tools/install_profile.py --dsh-dir "D:\\你的路径"')
        return 1

    dsh_cmd = dsh_dir / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
    say(f"  DSH 安装: {dsh_dir}")
    say("")

    if args.print_only:
        say(f"将要创建/更新 profile：{profile_dir}")
        say(f"将要接入插件：{PLUGIN_SRC}")
        say(f"                {PANEL_SRC}")
        say(f"bundles：{BUNDLES}")
        return 0

    if not step1_create_profile(dsh_cmd, args.profile, profile_dir):
        return 1
    if not step2_link_plugins(profile_dir):
        return 1
    if not step3_write_config(profile_dir):
        return 1
    if not step4_verify(dsh_cmd, args.profile):
        return 1

    say("")
    say("安装完成。双击「启动A股帮.cmd」即可使用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
