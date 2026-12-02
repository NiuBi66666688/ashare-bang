#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一条命令构建 A股帮公开安装包（工作区，不安装）。

前提：
- .local/payload-public 已存在（公开 runtime payload）
- D:\ashare-build\setup-fixed.nsi + makensis 已存在
输出：
- dist/A股帮-公开版-<ver>.exe
- dist/A股帮-公开版-<ver>.json（体积/SHA256/时间）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAKENSIS = Path(r"D:\ashare-build\nsis\nsis-3.11\makensis.exe")
NSI = Path(r"D:\ashare-build\setup-fixed.nsi")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sync_public_content(payload: Path) -> None:
    ash = payload / "app" / "resources" / "ashare"
    profile = payload / "profile-seed"
    for src, dst in [
        (ROOT / "engine", ash / "engine"),
        (ROOT / "backend", ash / "backend"),
        (ROOT / "dsh" / "plugins" / "ashare-panel", profile / "node_modules" / "dsh-plugin-ashare-panel"),
        (ROOT / "dsh" / "plugins" / "ashare-panel", ash / "plugins" / "ashare-panel"),
    ]:
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    # 公开策略：删除私有策略，放公开演示策略，并把 id 映射为 aaagu-core
    strategies = ash / "strategies"
    if (strategies / "aaagu-core").exists():
        shutil.rmtree(strategies / "aaagu-core")
    shutil.copytree(ROOT / "strategies" / "public-demo", strategies / "public-demo", dirs_exist_ok=True)
    shutil.copytree(ROOT / "strategies" / "public-demo", strategies / "aaagu-core", dirs_exist_ok=True)
    mf = strategies / "aaagu-core" / "manifest.yaml"
    mf.write_text(mf.read_text(encoding="utf-8").replace("id: public-demo", "id: aaagu-core", 1), encoding="utf-8")
    # 公开 profile 和公开邮箱
    shutil.copy2(ROOT / "dsh" / "profiles" / "public" / "cordis.patch.yml", profile / "cordis.patch.yml")
    for q in [profile / "node_modules" / "dsh-plugin-ashare-panel" / "lib" / "client.js",
              ash / "plugins" / "ashare-panel" / "lib" / "client.js"]:
        if q.is_file():
            q.write_text(q.read_text(encoding="utf-8").replace("support@example.com", "support@example.com"), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", default=str(ROOT / ".local" / "payload-public"))
    ap.add_argument("--version", default="0.3.3")
    ap.add_argument("--skip-sync", action="store_true")
    args = ap.parse_args()
    payload = Path(args.payload).resolve()
    if not payload.is_dir():
        print("payload 不存在：", payload, file=sys.stderr)
        return 2
    if not MAKENSIS.is_file() or not NSI.is_file():
        print("makensis / NSI 不存在", file=sys.stderr)
        return 2
    if not args.skip_sync:
        sync_public_content(payload)
    out = ROOT / "dist" / f"A股帮-公开版-{args.version}.exe"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    cmd = [str(MAKENSIS), f"/DPAYLOADDIR={payload}", f"/DOUTFILE={out}", str(NSI)]
    rc = subprocess.call(cmd)
    if rc != 0 or not out.is_file():
        print("构建失败 rc=", rc, file=sys.stderr)
        return rc or 1
    meta = {"file": out.name, "bytes": out.stat().st_size, "sha256": sha256(out),
            "built_at": datetime.now().isoformat(timespec="seconds"), "payload": str(payload)}
    (out.with_suffix(".json")).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
