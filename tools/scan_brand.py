#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""扫描 asar 里某个字符串的分布：哪个文件出现多少次。

为什么需要：品牌化第一步是知道"DeepSeek"到底露在哪。
肉眼看界面只能看到标题栏和几处文案，实际可能还藏在
window title、favicon alt、about 页、模型选择器、i18n 资源里。
按字节偏移反查所属文件，一次把所有落点列全。
"""
from __future__ import annotations

import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from asar_peek import read_header, walk  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: scan_brand.py <app.asar> <needle> [needle2 ...]")
        return 2
    asar = Path(sys.argv[1])
    needles = [n.encode("utf-8") for n in sys.argv[2:]]

    header, base = read_header(asar)
    data = asar.read_bytes()

    # 先把「文件区偏移区间」建成有序表，避免每个命中都全树遍历
    spans: list[tuple[int, int, str]] = []
    for path, e in walk(header):
        if "offset" not in e or e.get("unpacked"):
            continue
        o = int(e["offset"])
        spans.append((o, o + int(e["size"]), path))
    spans.sort()

    def owner(rel: int) -> str | None:
        # 二分：文件区通常上千个文件，线性扫太慢
        lo, hi = 0, len(spans) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            a, b, path = spans[mid]
            if rel < a:
                hi = mid - 1
            elif rel >= b:
                lo = mid + 1
            else:
                return path
        return None

    for needle in needles:
        hits: collections.Counter[str] = collections.Counter()
        i = 0
        while True:
            i = data.find(needle, i)
            if i < 0:
                break
            path = owner(i - base)
            if path:
                hits[path] += 1
            i += 1
        label = needle.decode("utf-8")
        print(f"\n===== {label} — {sum(hits.values())} 处，{len(hits)} 个文件 =====")
        for path, n in hits.most_common(40):
            print(f"{n:>5}  {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
