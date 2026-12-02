#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""事件驱动回测：T+1、涨跌停、费用、止损/止盈、最大持有。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ["ASHARE_DATA_DIR"] = tempfile.mkdtemp(prefix="ashare_bt_test_")

from app.backtest.engine import run_signal_backtest

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def bar(d, o, h, l, c, pre=None, **kw):
    return {"date": d, "open": o, "high": h, "low": l, "close": c,
            "pre_close": pre if pre is not None else c, **kw}


def main():
    bars = [
        bar("2026-01-05", 9.8, 10.1, 9.7, 10.0),
        bar("2026-01-06", 10.0, 10.2, 9.9, 10.1, 10.0),
        bar("2026-01-07", 10.2, 10.6, 10.1, 10.5, 10.1),
        bar("2026-01-08", 10.6, 11.1, 10.5, 11.0, 10.5),
        bar("2026-01-09", 11.0, 11.2, 10.8, 11.0, 11.0),
    ]

    print("[1] 下一交易日开盘买 / 止盈")
    r = run_signal_backtest(bars, ["2026-01-05"], {"take_profit_pct": 10, "max_hold_days": 5})
    check(r["ok"] and len(r["trades"]) == 1, "产生 1 笔交易")
    t = r["trades"][0]
    check(t["entry_date"] == "2026-01-06", "信号次日开盘买（不偷看当天收盘）")
    check(abs(t["entry_price"] - 10.0) < 1e-6, "买入价是次日开盘")
    check(t["exit_date"] == "2026-01-08" and t["reason"] == "target", "触及止盈")
    check(t["qty"] % 100 == 0 and t["qty"] >= 100, "整手")
    check(t["fees"] > 0, "计入费用")
    check(t["pnl"] > 0, "盈利")
    check(r["metrics"]["total_return_pct"] > 0, "总收益为正")
    check(r["metrics"]["max_drawdown_pct"] <= 0, "最大回撤 <= 0")
    check(r["metrics"]["buy_fees"] > 0 and r["metrics"]["sell_fees"] > 0, "买卖费用分开记")

    print("[2] 涨停买不进")
    b2 = [dict(x) for x in bars]
    b2[1]["limit_up"] = True
    r2 = run_signal_backtest(b2, ["2026-01-05"], {"take_profit_pct": 10})
    check(r2["ok"] and len(r2["trades"]) == 0, "涨停开盘不买")
    check(r2["open_position"] is None, "没有持仓")

    print("[3] T+1：买入当天触发止损也不卖")
    b3 = [
        bar("2026-01-05", 9.8, 10.1, 9.7, 10.0),
        bar("2026-01-06", 10.0, 10.2, 8.0, 9.0, 10.0),
        bar("2026-01-07", 9.0, 9.2, 8.8, 9.0, 9.0),
    ]
    r3 = run_signal_backtest(b3, ["2026-01-05"], {"stop_loss_pct": 7})
    check(len(r3["trades"]) == 1, "T+1 后卖出")
    t3 = r3["trades"][0]
    check(t3["entry_date"] == "2026-01-06" and t3["exit_date"] == "2026-01-07", "不在买入日卖")
    check(t3["reason"] == "stop_gap" and abs(t3["exit_price"] - 9.0) < 1e-6, "跳空按开盘价止损")

    print("[4] 跌停卖不出，次日再卖")
    b4 = [
        bar("2026-01-05", 9.8, 10.1, 9.7, 10.0),
        bar("2026-01-06", 10.0, 10.2, 9.9, 10.0, 10.0),
        bar("2026-01-07", 9.5, 9.6, 8.0, 8.5, 10.0, limit_down=True),
        bar("2026-01-08", 8.8, 9.0, 8.5, 8.8, 8.5),
    ]
    r4 = run_signal_backtest(b4, ["2026-01-05"], {"stop_loss_pct": 7})
    check(len(r4["trades"]) == 1, "最终卖出")
    check(r4["trades"][0]["exit_date"] == "2026-01-08", "跌停日不卖")

    print("[5] 最大持有")
    b5 = [
        bar("2026-01-05", 9.8, 10.1, 9.7, 10.0),
        bar("2026-01-06", 10.0, 10.2, 9.9, 10.0, 10.0),
        bar("2026-01-07", 10.0, 10.1, 9.9, 10.0, 10.0),
        bar("2026-01-08", 10.0, 10.1, 9.9, 10.0, 10.0),
        bar("2026-01-09", 10.0, 10.1, 9.9, 10.0, 10.0),
    ]
    r5 = run_signal_backtest(b5, ["2026-01-05"], {"max_hold_days": 3, "stop_loss_pct": 50, "take_profit_pct": 50})
    check(len(r5["trades"]) == 1 and r5["trades"][0]["reason"] == "max_hold", "到最大持有日收盘卖")

    print("[6] 错误输入")
    for bad_bars, bad_sig, label in [([], ["2026-01-05"], "空 bars"), (bars, [], "空 signals")]:
        try:
            run_signal_backtest(bad_bars, bad_sig)
        except ValueError:
            check(True, label + " 拒绝")
        else:
            check(False, label + " 应拒绝")

    print(f"BACKTEST_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
