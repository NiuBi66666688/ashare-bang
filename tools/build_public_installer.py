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
import os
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


SIGNTOOL = Path(r"C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x64\signtool.exe")
TIMESTAMP_URL = "http://timestamp.digicert.com"


def _find_signtool() -> Path | None:
    """优先环境变量，其次常见 SDK 路径。"""
    env = os.environ.get("SIGNTOOL")
    if env and Path(env).is_file():
        return Path(env)
    if SIGNTOOL.is_file():
        return SIGNTOOL
    kits = Path(r"C:\Program Files (x86)\Windows Kits\10\bin")
    if kits.is_dir():
        cands = sorted(kits.glob("*/x64/signtool.exe"), reverse=True)
        if cands:
            return cands[0]
    return None


def signing_config() -> dict[str, str] | None:
    """从环境变量读签名配置；缺任何一项返回 None。"""
    pfx = os.environ.get("CERT_PFX", "").strip()
    pwd = os.environ.get("CERT_PASSWORD", "").strip()
    if not pfx or not pwd:
        return None
    if not Path(pfx).is_file():
        print("CERT_PFX 指向的文件不存在：", pfx, file=sys.stderr)
        return None
    return {"pfx": pfx, "password": pwd}


def sign_file(path: Path, cfg: dict[str, str]) -> bool:
    """用一个带时间戳的 SHA256 签名给单个文件签名。"""
    tool = _find_signtool()
    if tool is None:
        print("找不到 signtool.exe，设置 SIGNTOOL 环境变量指向它", file=sys.stderr)
        return False
    cmd = [
        str(tool), "sign", "/fd", "sha256",
        "/tr", TIMESTAMP_URL, "/td", "sha256",
        "/f", cfg["pfx"], "/p", cfg["password"],
        str(path),
    ]
    rc = subprocess.call(cmd)
    if rc != 0:
        print("签名失败 rc=", rc, path.name, file=sys.stderr)
        return False
    return verify_signature(path)


def verify_signature(path: Path) -> bool:
    tool = _find_signtool()
    if tool is None:
        return False
    rc = subprocess.call([str(tool), "verify", "/pa", "/q", str(path)])
    if rc != 0:
        print("签名校验失败：", path.name, file=sys.stderr)
    return rc == 0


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
    ap.add_argument("--sign", action="store_true", help="构建后签名（需 CERT_PFX / CERT_PASSWORD 环境变量）")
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

    cfg = signing_config() if args.sign else None
    if args.sign and cfg is None:
        print("--sign 已指定，但未设置 CERT_PFX / CERT_PASSWORD，跳过签名")
    if cfg is not None:
        inner = payload / "app" / "AShareBang.exe"
        if inner.is_file():
            print("签名应用本体：", inner.name)
            if not sign_file(inner, cfg):
                print("应用本体签名失败，中止构建", file=sys.stderr)
                return 3
        else:
            print("未找到", inner, file=sys.stderr)
            return 3
    out = ROOT / "dist" / f"A股帮-公开版-{args.version}.exe"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    cmd = [str(MAKENSIS), f"/DPAYLOADDIR={payload}", f"/DOUTFILE={out}", str(NSI)]
    rc = subprocess.call(cmd)
    if rc != 0 or not out.is_file():
        print("构建失败 rc=", rc, file=sys.stderr)
        return rc or 1
    signed = False
    if cfg is not None:
        print("签名安装包：", out.name)
        signed = sign_file(out, cfg)
        if not signed:
            print("安装包签名失败", file=sys.stderr)
            return 4
    meta = {"file": out.name, "bytes": out.stat().st_size, "sha256": sha256(out),
            "built_at": datetime.now().isoformat(timespec="seconds"), "payload": str(payload),
            "signed": signed}
    (out.with_suffix(".json")).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
