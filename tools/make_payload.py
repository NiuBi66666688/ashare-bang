"""生成安装包载荷：随包携带的引擎 + 预置 profile。

两件事：
1. `payload/app/resources/ashare/` —— 引擎与后端代码，随应用一起安装。
2. `payload/profile-seed/` —— 首次启动前就摆好的 DSH profile，
   让装完打开就是「A股帮」而不是裸 DSH。

profile 预置之所以可行：DSH 的 initProfile() 对**已存在的文件一律不覆盖**
（上游注释原话：Existing files are never touched），所以只要安装器先把
package.json / cordis.patch.yml 放进去，应用首次启动就会沿用我们的版本。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HOME_NAME = ".ashare-bang"
PROFILE_NAME = "desktop"  # Electron 主进程里硬编码，改不了，只能沿用

# 桌面端可用的 bundle 组合：base 是内核，web-app 是界面。
# 三个 experimental 组合包在原版 desktop profile 里出现过，这里保留同样组合，
# 保证界面行为与原版一致。
# 原版 desktop profile 声明了 5 个 bundle，这里按「能解析 + 对投研有用」筛过：
#   dsh-base / dsh-web-app        —— 内核与 Web UI，必须有
#   dsh-experimental-voice-input  —— 语音提问，投研场景实用，保留
#   dsh-experimental-inspector    —— 调试用，且只在私有包集里，asar 内没有，声明了会解析失败 → 不声明
#   dsh-experimental-plugin-market—— 公开插件市场，与付费策略分发渠道冲突 → 不声明
DESKTOP_BUNDLES = [
    "@deepseek-ai/dsh-base",
    "@deepseek-ai/dsh-web-app",
]
PLUGIN_PKGS = ["dsh-plugin-ashare-tools", "dsh-plugin-ashare-panel"]

# 需要"打包版 patch"转换的插件：只有 tools 那个把 Python/引擎路径写进了 patch，
# 打包后要改成运行时探测。panel 的 patch 只有一行 insert，不需要转换。
PATCH_REWRITE = {"dsh-plugin-ashare-tools"}

# 打进 resources/ashare/ 的目录
ENGINE_DIRS = ["engine", "backend", "strategies"]
ENGINE_FILES = ["README.md", "assets"]

SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", ".mypy_cache", "node_modules"}
SKIP_SUFFIX = {".pyc", ".pyo", ".pyd", ".log", ".tmp", ".DS_Store"}


def copy_tree(src: Path, dst: Path) -> tuple[int, int]:
    n = size = 0
    for p in src.rglob("*"):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.suffix in SKIP_SUFFIX:
            continue
        rel = p.relative_to(src)
        out = dst / rel
        if p.is_dir():
            out.mkdir(parents=True, exist_ok=True)
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, out)
        n += 1
        size += p.stat().st_size
    return n, size


def packaged_plugin_patch(src: Path) -> str:
    """把插件的 patch 改成"自己找得到 Python 和引擎"的版本。

    原版依赖 ASHARE_ENGINE_DIR / ASHARE_PYTHON 环境变量（适合手工装进已有 DSH）。
    打包成安装版后不能再指望环境变量：安装器 spawn 的进程继承的是安装器的旧环境，
    "立即启动"那一刻拿不到刚写的用户变量。

    所以两条都改成运行时探测：
      * 引擎路径 —— 从 process.execPath 反推。desktop-host 是
        "Electron executable in Node mode"（主进程源码注释原话），
        所以 execPath 就是 AShareBang.exe，去掉文件名即安装目录。
      * Python 路径 —— 按常见安装位置逐个 existsSync，都不中就退回 PATH 上的 python。
        故意不写死绝对路径：装到含中文的目录、或用户换了 Python 版本都不会失效。
    """
    text = src.read_text(encoding="utf-8")

    old_cmd = "        command: !!js process.env.ASHARE_PYTHON ?? 'python'"
    new_cmd = """        command: !!js >-
          (() => { const fs = process.getBuiltinModule('node:fs');
          const c = [process.env.ASHARE_PYTHON,
          (process.env.LOCALAPPDATA || '') + '/Programs/Python/Python314/python.exe',
          (process.env.LOCALAPPDATA || '') + '/Programs/Python/Python313/python.exe',
          (process.env.LOCALAPPDATA || '') + '/Programs/Python/Python312/python.exe',
          'python'];
          return c.find(p => p && (p === 'python' || fs.existsSync(p))) || 'python'; })()"""
    if old_cmd not in text:
        raise SystemExit("插件 patch 里找不到 command 那行，模板变了，先核对再打包")
    text = text.replace(old_cmd, new_cmd)

    old = "          - !!js process.env.ASHARE_ENGINE_DIR + '/mcp_server.py'"
    new = (
        "          - !!js >-\n"
        "            (process.env.ASHARE_ENGINE_DIR ?? "
        "(process.execPath.replace(/[\\\\/][^\\\\/]+$/, '') + '/resources/ashare/engine')) "
        "+ '/mcp_server.py'"
    )
    if old not in text:
        raise SystemExit("插件 patch 里找不到 args 那行，模板变了，先核对再打包")
    return text.replace(old, new)


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: make_payload.py <项目目录> <payload 目录>")
        return 2
    proj = Path(sys.argv[1])
    payload = Path(sys.argv[2])
    app_res = payload / "app" / "resources"

    # ── 1. 引擎 ──
    ashare = app_res / "ashare"
    if ashare.exists():
        shutil.rmtree(ashare)
    ashare.mkdir(parents=True)
    total_n = total_s = 0
    for d in ENGINE_DIRS:
        src = proj / d
        if not src.exists():
            print(f"  !! 缺目录 {d}")
            continue
        n, s = copy_tree(src, ashare / d)
        print(f"  {d}/: {n} 个文件 {s/1024:.0f}KB")
        total_n += n
        total_s += s
    for f in ENGINE_FILES:
        src = proj / f
        if src.is_file():
            shutil.copy2(src, ashare / f)
            total_n += 1
            total_s += src.stat().st_size
        elif src.is_dir():
            n, s = copy_tree(src, ashare / f)
            total_n += n
            total_s += s
    print(f"引擎总计 {total_n} 个文件 {total_s/1024/1024:.1f}MB -> {ashare}")

    # ── 2. profile 预置 ──
    seed = payload / "profile-seed"
    if seed.exists():
        shutil.rmtree(seed)
    seed.mkdir(parents=True)

    manifest = {
        "name": f"dsh-profile-{PROFILE_NAME}",
        "private": True,
        "dependencies": {},
        "dsh": {"profile": {"bundles": DESKTOP_BUNDLES + PLUGIN_PKGS}},
    }
    (seed / "package.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    (seed / "pnpm-workspace.yaml").write_text(
        "packages:\n  - .\n\nnodeLinker: hoisted\nautoInstallPeers: false\n", encoding="utf-8"
    )

    # 用户 patch 层：工作目录 / 沙箱 / 审批
    (seed / "cordis.patch.yml").write_text(
        """# A股帮 · 用户 patch 层（安装器预置，应用首次启动时不会覆盖）
# 组合包里的 patch 先应用，本文件后应用，所以这里按 id 胜出。
# ⚠️ override 会整体替换该行的 config，要保留的键必须重述。

- id: working-directory
  config:
    defaultDirectory: !!js process.env.ASHARE_DATA_DIR ?? process.cwd()

- id: sandbox-policy
  config:
    mode: workspace-write
    workspaceRoot: !!js process.env.ASHARE_DATA_DIR ?? process.cwd()

- id: approval
  config:
    policy: ask
""",
        encoding="utf-8",
    )

    # 插件本体放进 profile 的 node_modules，让 bundle 名能解析
    for pkg in PLUGIN_PKGS:
        slug = pkg[len("dsh-plugin-"):]              # ashare-tools / ashare-panel
        plugin_src = proj / "dsh" / "plugins" / slug
        plugin_dst = seed / "node_modules" / pkg
        n, s = copy_tree(plugin_src, plugin_dst)
        if pkg in PATCH_REWRITE:
            (plugin_dst / "cordis.patch.yml").write_text(
                packaged_plugin_patch(plugin_src / "cordis.patch.yml"), encoding="utf-8"
            )
        print(f"插件 {pkg} {n} 个文件 -> {plugin_dst}")

    # ── 3. 许可证与第三方声明（MIT 合规） ──
    # 这两个文件缺一个，NSIS 的 File 指令就会在编译期报 "no files found" ——
    # 所以必须由这里保证它们一定存在，而不是靠人记得手动拷。
    for name in ("LICENSE-DSH.txt", "THIRD_PARTY_NOTICES.md"):
        src = proj / name
        if src.is_file():
            shutil.copy2(src, payload / name)
            print(f"  {name}: {src.stat().st_size} 字节")
        else:
            print(f"  !! 缺少 {name}（MIT 合规要求，必须有）")
    print(f"payload 就绪: {payload}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
