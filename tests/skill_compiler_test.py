#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""skill.md 编译器 + 策略本存储 + 自定义策略快通道测试。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
os.environ["ASHARE_DATA_DIR"] = tempfile.mkdtemp(prefix="ashare_skill_test_")

from app.strategy.skill_compiler import SKILL_TEMPLATE, SkillStore, compile_skill
from app.pipeline.pick_today import pick_today

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


CUSTOM = """---
slug: test-dip
name: 测试低吸
version: 2.0.0
universe:
  boards: [main]
  price_max: 11
  float_mv_max: 50
  turnover_min: 5
  exclude_st: true
query: "我的低吸条件"
data:
  required: [daily_kline]
  optional: [sector_rank]
ranking:
  - field: pct_chg
    weight: 50
  - field: amount_yi
    weight: 10
risk:
  stop_pct: 5
  risk_per_trade: 0.02
  single_position_cap: 0.3
---

# 测试低吸
"""


class FakeClient:
    configured = True

    def smart_select(self, query):
        return {"ok": True, "parsed": {"items": [
            {"thscode": "600010.SH", "name": "通过"},
            {"thscode": "600011.SH", "name": "价格超限"},
            {"thscode": "600012.SH", "name": "成交额不足"},
            {"thscode": "600013.SH", "name": "市值超限"},
            {"thscode": "300010.SZ", "name": "非主板"},
        ]}, "text": ""}

    def quotes(self, symbols, indicators, data_mode):
        rows = {
            "600010": {"thscode": "600010.SH", "name": "通过", "最新价": 10.0, "涨跌幅": 4.0,
                       "成交额": 8e8, "换手率": 5.0, "量比": 2.0, "流通市值": 40e8},
            "600011": {"thscode": "600011.SH", "name": "价格超限", "最新价": 12.0, "涨跌幅": 3.0,
                       "成交额": 9e8, "换手率": 4.0, "量比": 1.5, "流通市值": 40e8},
            "600012": {"thscode": "600012.SH", "name": "成交额不足", "最新价": 9.0, "涨跌幅": 3.0,
                       "成交额": 4e8, "换手率": 3.0, "量比": 1.5, "流通市值": 30e8},
            "600013": {"thscode": "600013.SH", "name": "市值超限", "最新价": 9.0, "涨跌幅": 3.0,
                       "成交额": 9e8, "换手率": 3.0, "量比": 1.5, "流通市值": 60e8},
            "300010": {"thscode": "300010.SZ", "name": "非主板", "最新价": 9.0, "涨跌幅": 4.0,
                       "成交额": 9e8, "换手率": 3.0, "量比": 1.5, "流通市值": 30e8},
        }
        wanted = [s for s in symbols.split(",") if s]
        return {"ok": True, "parsed": {"items": [rows[c] for c in wanted if c in rows]}, "text": ""}


def main():
    print("[1] 模板编译")
    r = compile_skill(SKILL_TEMPLATE)
    check(r["ok"] is True, "默认模板可编译")
    check(r["spec"]["slug"] == "my-dip", "slug 解析")
    check(r["spec"]["universe"]["price_max"] == 12, "universe.price_max")
    check(len(r["spec"]["ranking"]) == 3, "ranking 解析")
    check(r["spec"]["risk"]["stop_pct"] == 7, "risk.stop_pct")

    print("[2] 错误路径")
    bad = compile_skill("没有 front matter")
    check(bad["ok"] is False, "缺 front matter 报错")
    bad2 = compile_skill(SKILL_TEMPLATE.replace("slug: my-dip", "slug: Bad Slug!"))
    check(bad2["ok"] is False, "非法 slug 报错")
    bad3 = compile_skill(SKILL_TEMPLATE.replace("price_max: 12", "price_max: 9999"))
    check(bad3["ok"] is False, "价格越界报错")
    bad4 = compile_skill(SKILL_TEMPLATE.replace("field: pct_chg", "field: not_a_field"))
    check(bad4["ok"] is False, "未知 ranking 字段报错")

    print("[3] 策略本存储")
    tmp = Path(tempfile.mkdtemp(prefix="ashare_skill_store_"))
    store = SkillStore(tmp)
    spec = compile_skill(CUSTOM)["spec"]
    d = store.save(spec, CUSTOM)
    check((d / "SKILL.md").is_file() and (d / "spec.json").is_file(), "SKILL.md + spec.json 落盘")
    items = store.list()
    check(len(items) == 1 and items[0]["slug"] == "test-dip", "list 返回自定义策略")
    got = store.get("test-dip")
    check(got and got["spec"]["version"] == "2.0.0", "get 读回版本")
    store.activate("test-dip")
    check(store.active() == "test-dip", "active 切换")
    active_res = pick_today(client=FakeClient(), use_cache=False, store=store)
    check(active_res["skill"] and active_res["skill"]["slug"] == "test-dip", "不传 strategy 时使用 active skill")
    store.activate("aaagu-core")
    check(store.active() == "aaagu-core", "active 可切回内置")

    print("[4] 自定义策略跑快通道")
    res = pick_today(strategy="test-dip", client=FakeClient(), use_cache=False, store=store)
    check(res["ok"] is True, "pick_today ok")
    check(res["skill"] and res["skill"]["slug"] == "test-dip", "返回 skill 信息")
    check(res["query"] == "我的低吸条件", "使用 skill 自定义 query")
    check(len(res["picks"]) == 1, f"只留 1 只，实际 {len(res['picks'])}")
    card = res["picks"][0]
    check(card["code"] == "600010", "过滤掉价格/成交额/市值/非主板")
    check(abs(card["stop_loss"] - 9.5) < 0.02, f"自定义止损 5%%，实际 {card['stop_loss']}")
    check(card["qty"] > 0 and card["qty"] % 100 == 0, "仓位整手")
    check(card.get("rank_score") is not None, "自定义 ranking 生效")

    print(f"SKILL_COMPILER_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
