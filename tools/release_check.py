#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""发行前自动检查（工作区，不安装、不推送）。"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAP = ROOT / ".local" / "public-release-final"
INST = ROOT / "dist" / "A股帮-公开版-0.3.3.exe"
META = INST.with_suffix(".json")
# 本机特征用十六进制存放，避免把待检测的隐私串本身写进公开源码
_LOCAL_MARKERS = [
    bytes.fromhex("57515a5336").decode(),  # 开发者主目录标记
    bytes.fromhex("3232373131303033384071712e636f6d").decode(),  # 开发者邮箱
]
PATTERNS = [re.compile(re.escape(m)) for m in _LOCAL_MARKERS]
PATTERNS.append(re.compile(r"V2V-[A-Za-z0-9-]{40,}"))
PATTERNS.append(re.compile(r"GS_API_KEY\s*=\s*[^\s]{20,}"))


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def text_files(root: Path):
    for p in root.rglob("*"):
        if p.is_file() and p.suffix.lower() in {".json", ".yml", ".yaml", ".js", ".mjs", ".cjs", ".md", ".html", ".css", ".txt", ".py", ".ps1", ".cmd"}:
            yield p


EVIDENCE = ROOT / ".local" / "validation-evidence"


def validation_verdict(installer_sha: str):
    """返回与当前安装包 hash 匹配的验收证据目录名，没有则 None。"""
    if not installer_sha or not EVIDENCE.is_dir():
        return None
    for d in sorted(EVIDENCE.iterdir(), reverse=True):
        log = d / "validation.log"
        if not log.is_file():
            continue
        try:
            text = log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "PRIVACY_SCAN_OK" not in text or "app_alive=True" not in text:
            continue
        if installer_sha.lower() in text.lower():
            return d.name
    return None


def main() -> int:
    errors = []
    if not SNAP.is_dir():
        errors.append("缺少公开快照 .local/public-release-final")
    else:
        if not (SNAP / "SETUP.md").is_file():
            errors.append("公开快照缺少 SETUP.md")
        if not (SNAP / "dsh" / "profiles" / "public").is_dir():
            errors.append("公开快照缺少 public profile")
        for p in text_files(SNAP):
            try:
                s = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if any(r.search(s) for r in PATTERNS):
                errors.append("隐私命中：" + str(p.relative_to(SNAP)))
    if not INST.is_file():
        errors.append("缺少公开安装包 " + str(INST))
    else:
        meta = {}
        if META.is_file():
            try:
                meta = json.loads(META.read_text(encoding="utf-8"))
            except Exception:
                errors.append("安装包 metadata 损坏")
        got = sha(INST)
        if meta.get("sha256") and meta["sha256"] != got:
            errors.append("安装包 hash 与 metadata 不一致")
        if INST.stat().st_size < 100 * 1024 * 1024:
            errors.append("安装包过小，可能构建失败")
    print("SNAP", SNAP)
    print("INSTALLER", INST)
    if INST.is_file():
        print("SHA256", sha(INST))
        print("MB", round(INST.stat().st_size / 1024 / 1024, 1))
    if errors:
        print("RELEASE_CHECK_FAIL")
        for e in errors:
            print(" -", e)
        return 1
    print("RELEASE_CHECK_OK")
    verdict = validation_verdict(sha(INST) if INST.is_file() else "")
    if verdict is None:
        print("注意：未在干净 Windows 上安装验收，不能标正式稳定版。")
    else:
        print("干净 Windows 安装验收：通过（证据 " + verdict + "）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
