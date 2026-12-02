#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""真实 iFinD MCP 验收（客户自己的 key，只放内存，不落盘）。

用法：
    PowerShell:
        $env:ASHARE_IFIND_KEY = "客户的 MCP Key"
        python tools/ifind_acceptance.py

它做四件事：
1. tools/list（确认 key 有权限）
2. search_stocks（智能选股）
3. stock_highfreq_quotes（实时行情）
4. 打印脱敏结果，便于排查返回格式

不会保存 key，不会写 ifind.cred。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.datasource.ifind_mcp import IfindClient, IfindError  # noqa: E402

QUERY = "A股，非ST，主板，股价小于等于12元，流通市值小于等于100亿元，成交额大于等于10亿元"
INDICATORS = "最新价,涨跌幅,成交量,成交额,换手率,量比,总市值,流通市值,市盈率TTM"


def main() -> int:
    key = (os.getenv("ASHARE_IFIND_KEY") or os.getenv("IFIND_MCP_KEY") or "").strip()
    if not key:
        print("缺少 key。请先设置环境变量（只放内存，不要写进仓库）：")
        print('  $env:ASHARE_IFIND_KEY = "客户的 iFinD MCP Key"')
        print("  python tools/ifind_acceptance.py")
        return 2

    print("A股帮 · iFinD MCP 验收")
    print("key 长度：", len(key), "（不打印内容）")
    client = IfindClient(token=key)
    failed = 0

    print("\n[1] tools/list")
    t0 = time.perf_counter()
    try:
        info = client.test()
        ms = (time.perf_counter() - t0) * 1000
        print(f"  ok={info.get('ok')} tools={info.get('tool_count')} elapsed={ms:.0f}ms")
        print("  tools:", ", ".join(info.get("tools") or [])[:500])
    except IfindError as e:
        failed += 1
        print("  FAIL:", e)
        return 1

    print("\n[2] search_stocks")
    t0 = time.perf_counter()
    try:
        res = client.smart_select(QUERY)
        ms = (time.perf_counter() - t0) * 1000
        print(f"  ok={res.get('ok')} elapsed={ms:.0f}ms text_len={len(res.get('text') or '')}")
        parsed = res.get("parsed")
        if parsed is not None:
            print("  parsed:", json.dumps(parsed, ensure_ascii=False)[:1200])
        else:
            print("  text:", (res.get("text") or "")[:800])
        if not res.get("ok"):
            failed += 1
    except IfindError as e:
        failed += 1
        print("  FAIL:", e)

    print("\n[3] stock_highfreq_quotes")
    t0 = time.perf_counter()
    try:
        res = client.quotes("600519,000001", INDICATORS, "real_time")
        ms = (time.perf_counter() - t0) * 1000
        print(f"  ok={res.get('ok')} elapsed={ms:.0f}ms text_len={len(res.get('text') or '')}")
        parsed = res.get("parsed")
        if parsed is not None:
            print("  parsed:", json.dumps(parsed, ensure_ascii=False)[:1200])
        else:
            print("  text:", (res.get("text") or "")[:800])
        if not res.get("ok"):
            failed += 1
    except IfindError as e:
        failed += 1
        print("  FAIL:", e)

    print("\n结果：", "通过" if failed == 0 else f"有 {failed} 项失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
