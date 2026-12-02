#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""策略注册表/市场货架基础测试。"""
from __future__ import annotations

import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.strategy import registry  # noqa: E402

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def main():
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "ledger.db"
        registry.sync(db)
        items = registry.list_items(db_path=db)
        check(any(x["id"] == "aaagu-core" and x["source"] == "platform" for x in items), "内置策略同步")
        core = next(x for x in items if x["id"] == "aaagu-core")
        check(core["status"] == "installed", "内置策略默认已安装")
        check(len(registry.versions("aaagu-core", db)) >= 1, "策略版本落库")

        pending = registry.upsert_item({
            "id": "cert-review", "name": "待审策略", "version": "0.1.0",
            "source": "certified", "status": "available", "price_cny": 0,
            "license": "certified", "spec": {"slug": "cert-review"},
        }, db)
        check(pending["review_status"] == "pending", "认证策略默认待审")
        check(not any(x["id"] == "cert-review" for x in registry.list_items(market=True, db_path=db)), "待审策略不进市场")
        registry.review("cert-review", "approve", "测试通过", db)
        check(any(x["id"] == "cert-review" for x in registry.list_items(market=True, db_path=db)), "审核通过后进市场")

        market = registry.upsert_item({
            "id": "cert-demo", "name": "认证演示策略", "version": "0.1.0",
            "source": "certified", "status": "available", "price_cny": 88,
            "license": "certified", "review_status": "approved", "spec": {"slug": "cert-demo"},
        }, db)
        check(market["source"] == "certified", "认证第三方写入")
        check(any(x["id"] == "cert-demo" for x in registry.list_items(market=True, db_path=db)), "市场货架可见")
        try:
            registry.install("cert-demo", db)
            check(False, "付费策略未授权不能安装")
        except ValueError:
            check(True, "付费策略未授权不能安装")
        registry.purchase("cert-demo", "ORDER-TEST-1", db)
        installed = registry.install("cert-demo", db)
        check(installed["status"] == "installed", "购买后市场策略可安装")
        orders = registry.list_orders("cert-demo", db)
        check(len(orders) == 1 and orders[0]["status"] == "paid", "订单状态 paid")
        registry.refund_order(orders[0]["id"], db)
        check(registry.has_entitlement("cert-demo", db) is False, "退款后授权失效")
        updated = registry.set_metrics("cert-demo",
            {"period": "250d", "max_drawdown": -8.5},
            {"horizons": [5, 10, 20], "samples": 42}, db)
        check(updated["backtest"]["max_drawdown"] == -8.5, "回测数据可导入")
        check(updated["tn"]["samples"] == 42, "T+N 数据可导入")
        check(registry.set_enabled("aaagu-core", True, db)["enabled"] is True, "内置策略可启用")

    print(f"STRATEGY_REGISTRY_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
