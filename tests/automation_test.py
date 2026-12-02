#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""自动化底座测试：任务/目标价/推送通道/授权。"""
from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.automation import authorization, store  # noqa: E402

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
        store.init_schema(db)
        tasks = store.list_tasks(db)
        check(len(tasks) == 3, "默认任务已种下")
        t = store.upsert_task({
            "name": "盘中扫描", "type": "intraday_scan", "schedule": "10:00,13:05",
            "days": "1-5", "strategy_id": "aaagu-core", "params": {"top_n": 5},
        }, db)
        check(t["schedule"] == "10:00,13:05" and t["enabled"], "任务写入")
        check(store.get_task(t["id"], db)["name"] == "盘中扫描", "任务读取")
        store.delete_task(t["id"], db)
        check(store.get_task(t["id"], db) is None, "任务删除")

        w = store.upsert_target({"code": "600519", "name": "贵州茅台", "target_price": 1500, "direction": "above"}, db)
        check(w["code"] == "600519" and w["target_price"] == 1500, "目标价写入")
        check(len(store.list_targets(db)) == 1, "目标价读取")
        store.mark_target_triggered(w["id"], "2026-11-22T10:00:00", db)
        check(store.list_targets(db)[0]["last_triggered_at"].startswith("2026-11-22"), "目标价触发留痕")
        store.delete_target(w["id"], db)
        check(store.list_targets(db) == [], "目标价删除")

        c = store.upsert_channel({"kind": "feishu", "name": "飞书", "config": {"webhook": "https://example.invalid/hook"}}, db)
        check(c["kind"] == "feishu" and c["enabled"], "推送通道写入")
        check(len(store.list_channels(db)) == 1, "推送通道读取")
        conn = sqlite3.connect(db)
        try:
            raw_cfg = conn.execute("SELECT config FROM push_channels WHERE id=?", (c["id"],)).fetchone()[0]
        finally:
            conn.close()
        check(raw_cfg.startswith("dpapi:"), "推送配置已 DPAPI 加密")
        check("example.invalid" not in raw_cfg, "密文不包含明文 webhook")
        store.delete_channel(c["id"], db)
        check(store.list_channels(db) == [], "推送通道删除")

        check(store.get_authorization(db)["level"] == "A0", "默认授权 A0")
        store.set_authorization("A2", db)
        check(store.get_authorization(db)["level"] == "A2", "授权写入")
        eff = authorization.effective(user_level="A3", strategy_level="A4", phase_level="A2", order_level="A4", broker_level="A4")
        check(eff["effective"] == "A2" and eff["can_auto"] is False, "有效授权取交集")
        eff2 = authorization.effective(user_level="A4", strategy_level="A3", phase_level="A4", order_level="A4", broker_level="A4")
        check(eff2["effective"] == "A3" and eff2["can_auto"] is True, "A3 可预授权")

    print(f"AUTOMATION_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
