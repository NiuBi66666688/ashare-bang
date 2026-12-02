#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""全链路：证据冲突 -> 目标价 -> 策略启用 -> A3 模拟执行。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.finrag import store as finrag  # noqa: E402
from app.strategy import registry  # noqa: E402
from app.automation import store as automation  # noqa: E402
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

        finrag.ingest({"title": "营收A", "content": "营收数据。", "code": "600519",
                       "source_tier": "exchange", "claims": [{"key": "revenue", "value": 100, "unit": "亿元", "period": "2026H1"}]}, db)
        finrag.ingest({"title": "营收B", "content": "营收数据。", "code": "600519",
                       "source_tier": "media", "claims": [{"key": "revenue", "value": 110, "unit": "亿元", "period": "2026H1"}]}, db)
        ctx = finrag.evidence_context("营收", code="600519", db_path=db)
        check(len(ctx["conflicts"]) == 1, "证据冲突")

        target = automation.upsert_target({"code": "600519", "name": "贵州茅台", "target_price": 10, "direction": "above"}, db)
        check(target["code"] == "600519", "目标价落库")

        item = registry.upsert_item({"id": "fullchain", "name": "全链路策略", "version": "1.0.0",
                                     "source": "platform", "status": "available", "price_cny": 0,
                                     "spec": {"slug": "fullchain"}}, db)
        registry.install("fullchain", db)
        enabled = registry.set_enabled("fullchain", True, db)
        check(enabled["enabled"] is True, "策略启用")

        broker.authorization.current = lambda: {"level": "A3"}
        intent = broker.create_intent({"code": "600519", "side": "buy", "qty": 100, "price": 10,
                                       "strategy_id": "fullchain", "strategy_level": "A3"}, db)
        check(intent["status"] == "filled" and intent["broker_id"] == "paper", "A3 模拟执行")

    broker.authorization.current = orig
    print(f"FULL_CHAIN_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
