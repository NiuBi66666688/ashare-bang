#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""快通道 pick_today 的离线测试（不访问真实 iFinD）。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
os.environ["ASHARE_DATA_DIR"] = tempfile.mkdtemp(prefix="ashare_pick_test_")

from app.pipeline.pick_today import PickTodayError, _build_query, pick_today

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


class FakeClient:
    configured = True

    def smart_select(self, query):
        return {
            "ok": True,
            "parsed": {"items": [
                {"thscode": "600001.SH", "name": "测试一"},
                {"thscode": "600002.SH", "name": "测试二"},
                {"thscode": "600003.SH", "name": "测试三"},
                {"thscode": "300001.SZ", "name": "创业板测试"},
                {"thscode": "600004.SH", "name": "测试四"},
            ]},
            "text": "",
        }

    def quotes(self, symbols, indicators, data_mode):
        rows = {
            "600001": {"thscode": "600001.SH", "name": "测试一", "最新价": 10.5, "涨跌幅": 3.2,
                       "成交额": 12e8, "换手率": 5.0, "量比": 1.8, "流通市值": 80e8},
            "600002": {"thscode": "600002.SH", "name": "测试二", "最新价": 15.0, "涨跌幅": 2.0,
                       "成交额": 20e8, "换手率": 4.0, "量比": 1.2, "流通市值": 50e8},
            "600003": {"thscode": "600003.SH", "name": "测试三", "最新价": 8.0, "涨跌幅": 1.0,
                       "成交额": 8e8, "换手率": 2.0, "量比": 0.9, "流通市值": 40e8},
            "300001": {"thscode": "300001.SZ", "name": "创业板测试", "最新价": 9.0, "涨跌幅": 4.0,
                       "成交额": 30e8, "换手率": 6.0, "量比": 2.0, "流通市值": 30e8},
            "600004": {"thscode": "600004.SH", "name": "测试四", "最新价": 8.0, "涨跌幅": 5.0,
                       "成交额": 20e8, "换手率": 7.0, "量比": 2.2, "流通市值": 60e8},
        }
        wanted = [s for s in symbols.split(",") if s]
        return {"ok": True, "parsed": {"items": [rows[c] for c in wanted if c in rows]}, "text": ""}


class NoKeyClient:
    configured = False


class EmptyClient:
    configured = True

    def smart_select(self, query):
        return {"ok": True, "parsed": {"items": []}, "text": ""}

    def quotes(self, symbols, indicators, data_mode):
        return {"ok": True, "parsed": {"items": []}, "text": ""}


def main():
    print("[1] query builder")
    q = _build_query({"price_max": 12, "float_mv_max": 100, "turnover_min": 10, "board": "main", "exclude_st": True})
    check("A股" in q, "包含 A股")
    check("非ST" in q, "包含 非ST")
    check("主板" in q, "包含 主板")
    check("股价小于等于12元" in q, "包含 价格上限")
    check("流通市值小于等于100亿" in q, "包含 市值上限")
    check("成交额大于等于10亿" in q, "包含 成交额下限")

    print("[2] pick_today")
    res = pick_today(client=FakeClient(), top_n=5, use_cache=False)
    check(res["ok"] is True, "返回 ok")
    check(res["strategy"] == "aaagu-core", "默认策略")
    check(len(res["picks"]) == 2, f"过滤后剩 2 只，实际 {len(res['picks'])}")
    codes = [p["code"] for p in res["picks"]]
    check("600001" in codes and "600004" in codes, "保留符合参数的票")
    check("600002" not in codes, "价格超限被剔除")
    check("600003" not in codes, "成交额不足被剔除")
    check("300001" not in codes, "非主板被剔除")
    for p in res["picks"]:
        check(p["stop_loss"] < p["entry_low"] < p["entry_high"], f"{p['code']} 买点/止损有序")
        check(p["qty"] % 100 == 0, f"{p['code']} 数量整手")
        check(p["score"] > 0, f"{p['code']} 分数 > 0")
        check(p["reason"], f"{p['code']} 有理由")
        check("as_of" in p, f"{p['code']} 有数据时间字段")
    check(set(res["elapsed_ms"]) >= {"search", "quotes", "score", "total"}, "耗时拆解")

    print("[3] 错误路径")
    try:
        pick_today(client=NoKeyClient(), use_cache=False)
    except PickTodayError as e:
        check("数据源" in str(e), "未配置时明确提示数据源")
    else:
        check(False, "未配置应报错")

    empty = pick_today(client=EmptyClient(), use_cache=False)
    check(empty["ok"] is False and "没有返回" in empty["reason"], "空候选明确返回")

    print("[4] 缓存")
    c = FakeClient()
    a = pick_today(client=c, top_n=3, use_cache=True)
    b = pick_today(client=c, top_n=3, use_cache=True)
    check(a["ok"] and b["ok"], "缓存命中仍返回")
    check(b["elapsed_ms"]["search"] == 0.0, "第二次 search 走缓存")
    check(b["elapsed_ms"]["quotes"] == 0.0, "第二次 quotes 走缓存")

    print(f"PICK_TODAY_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
