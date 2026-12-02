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
PATTERNS = [re.compile(r"user"), re.compile(r"227110038@qq\.com"), re.compile(r"V2V-[A-Za-z0-9-]{40,}"), re.compile(r"GS_API_KEY\s*=\s*[\"\']?[A-Za-z0-9-]{20,}")]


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
    print("注意：未在干净 Windows 上安装验收，不能标正式稳定版。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
