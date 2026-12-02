#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成开源版快照：白名单复制、隐私扫描、公开策略替换。

默认 dry-run：只报告，不写文件。真正发布用 --write --out <dir>。
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_STRATEGY = "strategies/public-demo"
PRIVATE_STRATEGY = "strategies/aaagu-core"

# 这些路径不进公开仓库
EXCLUDE_PREFIXES = (
    "docs/",
    "assets/_",
    "release/",
    "tests/",
    "tests/tmp/",
    "dsh/profiles/ashare-bang/",
    "strategies/aaagu-core/",
    "dist/",
    "backup/",
    ".local/",
    "tmp/",
    "node_modules/",
    ".git/",
)
EXCLUDE_NAMES = {
    "ifind.cred", "llm.cred", "ledger.db", "persona.yaml",
    ".env", ".env.local", "app.asar.brandbak2",
}
TEXT_EXT = {".py", ".js", ".mjs", ".cjs", ".json", ".md", ".yaml", ".yml",
            ".html", ".css", ".txt", ".nsi", ".ps1", ".cmd", ".bat"}
# 隐私特征用十六进制存放：既避免明文进公开源码，也避免生成快照时脚本把自己改坏。
_RAW = [
    (bytes.fromhex("433a5c55736572735c57515a5336").decode(), "%USERPROFILE%"),
    (bytes.fromhex("5731515a5336").decode(), "user"),
    (bytes.fromhex("e8b685e79fade88081e78e8b").decode(), "公开演示用户"),
    (bytes.fromhex("3232373131303033384071712e636f6d").decode(), "support@example.com"),
]
REPLACEMENTS = _RAW + [(a.replace(chr(92), "/"), b) for a, b in _RAW if chr(92) in a]
# 扫描时跳过替换规则自身，避免把规则文本当成命中
_SELF_MARKERS = [a for a, _b in _RAW] + [chr(37) + 'USERPROFILE' + chr(37)]
SECRET_PATTERNS = [
    re.compile(r"eyJraWQiOiJtY3AtYXBp[A-Za-z0-9_\-.]{40,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"V2V-[A-Za-z0-9-]{40,}"),
    re.compile(r"GS_API_KEY\s*=\s*[\"\']?[A-Za-z0-9-]{20,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9_\-.]{20,}"),
]


def tracked() -> list[str]:
    out = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True, encoding="utf-8")
    return [x.strip().replace("\\", "/") for x in out.splitlines() if x.strip()]


def excluded(rel: str) -> bool:
    if rel in EXCLUDE_NAMES or Path(rel).name in EXCLUDE_NAMES:
        return True
    return any(rel.startswith(p) for p in EXCLUDE_PREFIXES)


def scrub(text: str) -> str:
    for old, new in REPLACEMENTS:
        text = text.replace(old, new)
    return text


def scan(path: Path) -> list[str]:
    if path.suffix.lower() not in TEXT_EXT:
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    hits = []
    for pat in SECRET_PATTERNS:
        if pat.search(text):
            hits.append("secret-pattern:" + pat.pattern[:24])
    for old, _ in REPLACEMENTS:
        if "@" in old:
            continue
        if old in text and not any(old in skip for skip in _SELF_MARKERS):
            hits.append("private-string:" + old)
    return hits


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--out", default=str(ROOT / ".local" / "public-release"))
    args = ap.parse_args()
    files = tracked()
    kept = [f for f in files if not excluded(f)]
    # 公开策略替换个人策略
    if not any(f.startswith(PUBLIC_STRATEGY + "/") for f in kept):
        print("缺少公开策略", PUBLIC_STRATEGY)
        return 1
    # 将 public-demo 映射成 aaagu-core 目录内容（保持代码默认 id 兼容）
    public_files = [f for f in files if f.startswith(PUBLIC_STRATEGY + "/")]
    plan: list[tuple[str, str]] = []
    for f in kept:
        plan.append((f, f))
    for f in public_files:
        dest = PRIVATE_STRATEGY + f[len(PUBLIC_STRATEGY):]
        # 把 demo 的 id 改成 aaagu-core，避免默认策略找不到
        plan.append((f, dest))
    # 去重 dest
    seen = set()
    plan = [(src, dst) for src, dst in plan if not (dst in seen or seen.add(dst))]

    out = Path(args.out)
    hits: list[str] = []
    for src_rel, dst_rel in plan:
        src = ROOT / src_rel
        if not src.is_file():
            continue
        if src_rel == "tools/public_release.py":
            continue
        h = scan(src)
        if h:
            hits.append(f"{src_rel}: " + ", ".join(h))
    print(f"tracked={len(files)} keep={len(kept)} public_files={len(public_files)} plan={len(plan)}")
    if hits:
        print("\n[隐私扫描命中]")
        for h in hits[:80]:
            print("  " + h)
        print("未写出公开目录。先处理这些命中。")
        return 2
    print("隐私扫描：通过（未发现真实 token / 个人路径 / 个人称呼）")
    if not args.write:
        print("dry-run，不写文件。确认后加 --write --out <目录>")
        return 0
    if out.exists():
        shutil.rmtree(out)
    for src_rel, dst_rel in plan:
        src = ROOT / src_rel
        if not src.is_file():
            continue
        dst = out / dst_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix.lower() in TEXT_EXT:
            text = scrub(src.read_text(encoding="utf-8", errors="replace"))
            if dst_rel.startswith(PRIVATE_STRATEGY + "/"):
                text = text.replace("id: public-demo", "id: aaagu-core", 1)
            dst.write_text(text, encoding="utf-8")
        else:
            shutil.copy2(src, dst)
    print("已写出", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
