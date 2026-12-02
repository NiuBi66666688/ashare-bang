#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从 asar 里抽一个文件，打印某字符串的上下文，用来判断「这是 UI 文案还是标识符」。

品牌化最容易犯的错：把包名 `@deepseek-ai/xxx` 里的 deepseek 也替换了，
结果 require 解析不到、整个 UI 白屏。所以每一处都要先看上下文再决定改不改。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from asar_peek import read_header, walk  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")


def read_entry(asar: Path, path: str) -> str | None:
    header, base = read_header(asar)
    for p, e in walk(header):
        if p == path and "offset" in e and not e.get("unpacked"):
            with open(asar, "rb") as f:
                f.seek(base + int(e["offset"]))
                return f.read(int(e["size"])).decode("utf-8", errors="replace")
    return None


def main() -> int:
    if len(sys.argv) < 4:
        print("用法: ctx.py <app.asar> <entry path> <needle> [limit]")
        return 2
    asar = Path(sys.argv[1])
    entry = sys.argv[2]
    needle = sys.argv[3]
    limit = int(sys.argv[4]) if len(sys.argv) > 4 else 12

    text = read_entry(asar, entry)
    if text is None:
        print(f"没找到 {entry}")
        return 1

    print(f"### {entry}  ({len(text)} 字符)")
    seen = 0
    for m in re.finditer(re.escape(needle), text):
        if seen >= limit:
            print(f"... 还有更多，已截断到 {limit} 处")
            break
        a = max(0, m.start() - 110)
        b = min(len(text), m.end() + 110)
        print(f"\n[{m.start()}]")
        print(repr(text[a:b]))
        seen += 1
    print(f"\n共 {text.count(needle)} 处")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
