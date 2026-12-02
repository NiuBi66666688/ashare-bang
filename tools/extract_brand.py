#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""提取 asar 里所有含品牌名的「字符串字面量」，用来判断哪些是 UI 文案。

和 scan_brand 的区别：那个只数出现次数，这个把整条字符串取出来，
并按「是 UI 文案还是标识符」分类打标：

  [TEXT]  引号里的自然语言，用户看得见 → 要改
  [ID]    包名、变量名、CSS 类名、locale key → 不能改
  [CODE]  注释 → 可改可不改，优先不动（改注释没有收益，只增加出错面）

用法: extract_brand.py <app.asar> [needle]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from asar_peek import read_header, walk  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")

# 只扫这些前缀，跳过依赖库的 README/文档（那里出现品牌名是正常的说明文字）
SCAN_PREFIXES = ("lib/", "renderer/", "dsh/node_modules/@deepseek-ai/dsh-client-ui-")
SCAN_EXTS = (".js", ".cjs", ".mjs", ".html", ".json", ".css", ".svg", ".webmanifest")

# 一条 JS 字符串：单双引号或反引号，允许转义
STR_RE = re.compile(r'(["\'])((?:\\.|(?!\1)[^\\])*)\1')


def classify(lit: str) -> str:
    if "@deepseek-ai/" in lit or lit.startswith("dsh-") or lit.startswith("--dsw-"):
        return "ID"
    # 自然语言：含空格或中文，且不是标识符形态
    if re.search(r"[\u4e00-\u9fff]", lit):
        return "TEXT"
    if " " in lit and not re.match(r"^[a-z0-9./_-]+$", lit):
        return "TEXT"
    if re.match(r"^[A-Za-z][A-Za-z0-9_.\-/]*$", lit):
        return "ID"
    return "OTHER"


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: extract_brand.py <app.asar> [needle]")
        return 2
    asar = Path(sys.argv[1])
    needle = sys.argv[2] if len(sys.argv) > 2 else "DeepSeek"

    header, base = read_header(asar)
    out: dict[str, dict[str, list[str]]] = {}

    with open(asar, "rb") as f:
        for path, e in walk(header):
            if not path.startswith(SCAN_PREFIXES) or e.get("unpacked") or "offset" not in e:
                continue
            if not path.endswith(SCAN_EXTS):
                continue
            if int(e["size"]) > 4_000_000:
                continue
            f.seek(base + int(e["offset"]))
            text = f.read(int(e["size"])).decode("utf-8", errors="replace")
            if needle not in text:
                continue
            for m in STR_RE.finditer(text):
                lit = m.group(2)
                if needle not in lit:
                    continue
                kind = classify(lit)
                out.setdefault(path, {}).setdefault(kind, [])
                if lit not in out[path][kind]:
                    out[path][kind].append(lit)

    total = 0
    for path in sorted(out):
        print(f"\n### {path}")
        for kind in ("TEXT", "OTHER", "ID"):
            lits = out[path].get(kind, [])
            if not lits:
                continue
            if kind == "ID":
                print(f"  [ID] {len(lits)} 条（不动）: {', '.join(sorted(set(lits))[:3])}")
                continue
            for lit in lits:
                total += 1
                print(f"  [{kind}] {lit}")
    print(f"\n可改文案合计 {total} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
