#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""打一个 0.3.3 更新包（zip，含安装/启动脚本）。

这不是 Electron 安装器；它是给已经装了 DSH 的客户用的更新包：
解压 -> 双击 安装到DSH.cmd -> 双击 启动A股帮.cmd。

刻意不打包：keys/、licenses/、data/、reports/、tests/、tmp/、dist/、.git/、
asar_out/、__pycache__、*.db、*.parquet、*.log、*.exe。
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.3.3"
INCLUDE = [
    "backend", "engine", "strategies", "dsh", "tools", "assets", "docs",
    "README.md", "LICENSE-DSH.txt", "THIRD_PARTY_NOTICES.md",
    "启动A股帮.cmd", "安装到DSH.cmd",
]
EXCLUDE_NAMES = {
    "__pycache__", ".git", ".pytest_cache", ".mypy_cache", "node_modules",
    "dist", "keys", "licenses", "data", "reports", "tmp", "tests",
    "asar_out", ".code-security", ".vscode", ".idea",
}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".pyd", ".log", ".db", ".db-journal", ".parquet", ".exe", ".zip"}
EXCLUDE_TOOLS = {
    "license_tool.py", "license_server.py", "build_release_package.py",
    "build_installer.ps1", "setup.nsi", "encrypt_paid_pack.py",
}


def ignore(dir_path: str, names: list[str]) -> set[str]:
    p = Path(dir_path)
    out = set()
    for name in names:
        if name in EXCLUDE_NAMES:
            out.add(name)
            continue
        if p.name == "tools" and name in EXCLUDE_TOOLS:
            out.add(name)
            continue
        if Path(name).suffix.lower() in EXCLUDE_SUFFIX:
            out.add(name)
    return out


def build(out_dir: Path) -> tuple[Path, Path]:
    stage = out_dir / f"A股帮-{VERSION}"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    for name in INCLUDE:
        src = ROOT / name
        if not src.exists():
            continue
        dst = stage / name
        if src.is_dir():
            shutil.copytree(src, dst, ignore=ignore)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    # 只对发布副本加密 8 公式；仓库源码保持可读
    engine_dir = stage / "backend" / "app" / "engine"
    if (engine_dir / "formulas.py").is_file():
        r = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "encrypt_paid_pack.py"), "--target", str(engine_dir)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if r.returncode != 0:
            raise SystemExit(f"8 公式加密失败：{r.stderr[:500]}")

    version = {
        "product": "A股帮",
        "version": VERSION,
        "built_at": datetime.now().isoformat(timespec="seconds"),
        "package": "update-zip",
        "note": "解压后运行 安装到DSH.cmd；需要已安装 DeepSeek Harness 与 Python 依赖",
    }
    (stage / "VERSION.json").write_text(json.dumps(version, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    zip_path = out_dir / f"A股帮-{VERSION}-更新包.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(stage.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(stage).as_posix())

    return stage, zip_path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "dist"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stage, zip_path = build(out)
    files = sum(1 for p in stage.rglob("*") if p.is_file())
    print(f"目录：{stage}")
    print(f"文件：{files}")
    print(f"zip ：{zip_path}  {zip_path.stat().st_size / 1024 / 1024:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
