#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""构建“全能个人版”：与发布版完全隔离。

- 应用壳：从已安装 DSH 复制到工作区 .local/AShareBang-Personal/app
- profile：.local/.../home（独立 DSH_HOME）
- 数据：.local/.../data（独立 ASHARE_DATA_DIR）
- 引擎：.local/.../engine-root（明文 formulas.py，不加密）
- 环境：ASHARE_EDITION=personal，Entitlement 直接 owner，不试用/不 license

不写注册表、不建桌面快捷方式、不碰 D 盘。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = ROOT / ".local" / "AShareBang-Personal"
DEFAULT_APP_SRC = Path(r"D:\新建文件夹 (6)")
PY = Path.home() / "AppData" / "Local" / "Programs" / "Python" / "Python314" / "python.exe"

SKIP = {".git", "__pycache__", ".pytest_cache", "node_modules", "tmp", "data", "reports", "dist", ".local"}


def copy_tree(src: Path, dst: Path, skip_node_modules: bool = True) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    for p in src.rglob("*"):
        rel = p.relative_to(src)
        if any(part in SKIP for part in rel.parts):
            continue
        if skip_node_modules and "node_modules" in rel.parts:
            continue
        out = dst / rel
        if p.is_dir():
            out.mkdir(parents=True, exist_ok=True)
        else:
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default=str(DEFAULT_DEST))
    ap.add_argument("--app-src", default=str(DEFAULT_APP_SRC))
    ap.add_argument("--keep-app", action="store_true", help="复用已复制的 app 壳")
    args = ap.parse_args()

    dest = Path(args.dest).resolve()
    app = dest / "app"
    home = dest / "home"
    engine_root = dest / "engine-root"
    data = dest / "data"
    dest.mkdir(parents=True, exist_ok=True)
    data.mkdir(exist_ok=True)

    if not (args.keep_app and (app / "resources" / "app.asar").is_file()):
        src = Path(args.app_src)
        if not (src / "resources" / "app.asar").is_file():
            print(f"找不到应用壳：{src}")
            return 1
        print(f"[1/5] 复制应用壳 {src} -> {app}")
        if app.exists():
            shutil.rmtree(app)
        shutil.copytree(src, app)
    else:
        print(f"[1/5] 复用应用壳 {app}")

    print("[2/5] 复制引擎（明文 formulas.py）")
    copy_tree(ROOT / "engine", engine_root / "engine")
    copy_tree(ROOT / "backend", engine_root / "backend")
    copy_tree(ROOT / "strategies", engine_root / "strategies")
    pack = engine_root / "backend" / "app" / "engine" / "formulas.dshb"
    if pack.exists():
        pack.unlink()
    f = engine_root / "backend" / "app" / "engine" / "formulas.py"
    if "加密 pack loader" in f.read_text(encoding="utf-8"):
        raise SystemExit("个人版 formulas.py 被加密 loader 覆盖，拒绝构建")

    print("[3/5] 写个人 profile")
    prof = home / "profiles" / "desktop"
    nm = prof / "node_modules"
    if prof.exists():
        shutil.rmtree(prof)
    nm.mkdir(parents=True)
    for name in ("ashare-tools", "ashare-panel"):
        copy_tree(ROOT / "dsh" / "plugins" / name, nm / f"dsh-plugin-{name}", skip_node_modules=False)
    (prof / "package.json").write_text(json.dumps({
        "name": "dsh-profile-desktop",
        "private": True,
        "dependencies": {},
        "dsh": {"profile": {"bundles": [
            "@deepseek-ai/dsh-base",
            "@deepseek-ai/dsh-web-app",
            "dsh-plugin-ashare-tools",
            "dsh-plugin-ashare-panel",
        ]}},
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    patch = ROOT / "dsh" / "profiles" / "ashare-bang" / "cordis.patch.yml"
    shutil.copy2(patch, prof / "cordis.patch.yml")
    (prof / "pnpm-workspace.yaml").write_text("packages:\n  - .\n\nnodeLinker: hoisted\nautoInstallPeers: false\n", encoding="utf-8")

    # CLI 不允许 --profile desktop；个人版另建一个 personal profile
    web_prof = home / "profiles" / "personal"
    if web_prof.exists():
        shutil.rmtree(web_prof)
    shutil.copytree(prof, web_prof)
    pkg = json.loads((web_prof / "package.json").read_text(encoding="utf-8"))
    pkg["name"] = "dsh-profile-personal"
    (web_prof / "package.json").write_text(json.dumps(pkg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("[4/5] 写启动器")
    cmd = rf'''@echo off
setlocal
set "ROOT=%~dp0"
set "ELECTRON_RUN_AS_NODE="
set "NODE_OPTIONS="
set "DSH_HOME=%ROOT%home"
set "ASHARE_EDITION=personal"
set "ASHARE_ENGINE_DIR=%ROOT%engine-root\engine"
set "ASHARE_DATA_DIR=%ROOT%data"
set "ASHARE_PYTHON={PY}"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
start "" /min "%ROOT%app\resources\runtime\cli\bin\dsh.cmd" --profile personal --host 127.0.0.1 --port 8925
'''
    (dest / "启动A股帮-全能版.cmd").write_text(cmd, encoding="utf-8")
    (dest / "EDITION.json").write_text(json.dumps({
        "edition": "personal",
        "decrypted_formulas": True,
        "home": str(home),
        "data": str(data),
        "engine": str(engine_root / "engine"),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"[5/5] 完成：{dest}")
    print("启动：双击 启动A股帮-全能版.cmd")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
