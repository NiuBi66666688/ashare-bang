#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""模拟盘与 A0–A4 执行前校验。"""
from __future__ import annotations

import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.execution import broker  # noqa: E402

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def main():
    orig = broker.authorization.current
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "ledger.db"
        broker.init_schema(db)
        check(any(b["id"] == "paper" for b in broker.list_brokers(db)), "模拟盘已内置")

        broker.authorization.current = lambda: {"level": "A0"}
        try:
            broker.create_intent({"code": "600519", "side": "buy", "qty": 100, "price": 10}, db)
            check(False, "A0 不能下单")
        except ValueError:
            check(True, "A0 不能下单")

        broker.authorization.current = lambda: {"level": "A2"}
        intent = broker.create_intent({"code": "600519", "side": "buy", "qty": 100, "price": 10}, db)
        check(intent["status"] == "pending_confirm", "A2 进入单笔确认")
        filled = broker.confirm_intent(intent["id"], db)
        check(filled["status"] == "filled" and filled["filled_price"] == 10, "A2 确认后模拟成交")
        check(len(broker.list_events(intent["id"], db_path=db)) >= 2, "执行事件留痕")

        broker.authorization.current = lambda: {"level": "A3"}
        auto = broker.create_intent({"code": "000001", "side": "sell", "qty": 100, "price": 12, "strategy_level": "A3"}, db)
        check(auto["status"] == "filled", "A3 自动执行")

        broker.authorization.current = lambda: {"level": "A2"}
        pending = broker.create_intent({"code": "000001", "side": "buy", "qty": 100, "price": 12}, db)
        cancelled = broker.cancel_intent(pending["id"], db)
        check(cancelled["status"] == "cancelled", "A2 未确认可取消")

        custom = broker.add_broker({"kind": "custom", "name": "测试券商", "config": {}}, db)
        check(custom["enabled"] is False, "自定义券商默认禁用")
        tested = broker.test_broker(custom["id"], db)
        check(tested["status"] == "error", "无 base_url 测试失败")
        try:
            broker.enable_broker(custom["id"], True, db)
            check(False, "未测试通过不能启用")
        except ValueError:
            check(True, "未测试通过不能启用")

        broker.authorization.current = lambda: {"level": "A2"}
        try:
            broker.create_intent({"code": "600519", "side": "buy", "qty": 100, "price": 10, "conditional": True, "trigger_price": 9}, db)
            check(False, "A2 不能条件单")
        except ValueError:
            check(True, "A2 不能条件单")
        broker.authorization.current = lambda: {"level": "A3"}
        armed = broker.create_intent({"code": "600519", "side": "buy", "qty": 100, "price": 10, "strategy_level": "A3", "conditional": True, "trigger_price": 9}, db)
        check(armed["status"] == "armed", "A3 条件单武装")
        fired = broker.tick_conditional({"600519": 9.5}, db)
        check(len(fired) == 1 and fired[0]["status"] == "filled", "触发价到达后模拟成交")

    broker.authorization.current = orig
    print(f"EXECUTION_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
