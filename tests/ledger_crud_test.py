#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""账本增删查改的离线验收。

跑法：python tests/ledger_crud_test.py
全部用临时库，不碰 %LOCALAPPDATA%\\AShareBang\\ledger.db。

覆盖的是「数字对不对」，不是「接口通不通」：
加权平均成本、T+1 可卖量、部分卖出后的已实现盈亏、清仓后的状态与收益率。
这几处是账本唯一可能悄悄算错的地方，错了用户会拿着对账单来骂人。
"""
from __future__ import annotations

import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.ledger import db as ledger  # noqa: E402

PASS = 0
FAIL = 0
FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  OK   {name}")
    else:
        FAIL += 1
        FAILS.append(name)
        print(f"  FAIL {name}  {detail}")


def approx(a: float, b: float, tol: float = 0.02) -> bool:
    return abs(a - b) <= tol


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ashare_ledger_"))
    dbp = tmp / "ledger.db"
    ledger.init_db(dbp)

    print("\n[1] 建仓")
    pid = ledger.add_position("600519", "贵州茅台", 1000.0, 100, date(2026, 10, 20),
                              stop_loss=950.0, target=1200.0, note="首仓", db_path=dbp)
    p = ledger.get_position(pid, dbp)
    check("建仓成功", p is not None and p["qty"] == 100)
    check("建仓写了一条 buy 成交", len(p["trades"]) == 1 and p["trades"][0]["side"] == "buy")
    check("止损/目标落库", p["stop_loss"] == 950.0 and p["target"] == 1200.0)

    print("\n[2] 加仓：加权平均成本")
    # 1000×100 + 1100×100 + 手续费 => 均价略高于 1050
    fee = ledger.calc_fee(1100.0, 100, "buy")
    with ledger.connect(dbp) as conn:
        res = ledger._recalc_after_buy(conn, pid, 1100.0, 100, fee)
    check("加仓后数量 200", res["qty"] == 200, str(res))
    check("均价在 1050~1060 之间（含手续费摊入）",
          1050.0 <= res["avg_cost"] <= 1060.0, str(res["avg_cost"]))
    p = ledger.get_position(pid, dbp)
    check("成交明细两条", len(p["trades"]) == 2)

    print("\n[3] T+1：当日买入不可卖")
    # 两笔 buy 都是今天写的（traded_at 默认 datetime('now')），所以可卖量为 0
    sellable_now = 0
    with ledger.connect(dbp) as conn:
        sellable_now = ledger._sellable_qty(conn, pid)
    check("当日买入后当天可卖量为 0", sellable_now == 0, f"sellable={sellable_now}")
    try:
        ledger.reduce_position(pid, 1150.0, 100, db_path=dbp)
        check("当日减仓应被拒绝", False, "没有抛错")
    except ValueError as e:
        check("当日减仓被拒绝且提示 T+1", "T+1" in str(e), str(e))

    print("\n[4] 把建仓日期挪到昨天，再减仓")
    # 直接把 trades 的时间改到昨天，模拟"昨天买的"
    with ledger.connect(dbp) as conn:
        conn.execute(
            "UPDATE trades SET traded_at = datetime('now','localtime','-1 day') WHERE position_id=?",
            (pid,),
        )
    with ledger.connect(dbp) as conn:
        check("可卖量恢复为 200", ledger._sellable_qty(conn, pid) == 200)

    avg = ledger.get_position(pid, dbp)["open_price"]
    r1 = ledger.reduce_position(pid, 1200.0, 50, db_path=dbp)
    expect_realized = round((1200.0 - avg) * 50 - ledger.calc_fee(1200.0, 50, "sell"), 2)
    check("部分卖出后仍为 open", r1["status"] == "open")
    check("剩余 150 股", r1["remaining"] == 150, str(r1))
    check("单笔已实现盈亏正确", approx(r1["realized"], expect_realized, 0.05),
          f"{r1['realized']} vs {expect_realized}")
    p = ledger.get_position(pid, dbp)
    check("已实现盈亏累计入库", approx(p["realized_pnl"], expect_realized, 0.05), str(p["realized_pnl"]))
    check("部分卖出不改成本价", approx(p["open_price"], avg, 0.0001))

    print("\n[5] 清仓：再卖 150 股")
    r2 = ledger.reduce_position(pid, 1300.0, 150, exit_reason="止盈", db_path=dbp)
    check("卖光后状态 closed", r2["status"] == "closed", str(r2))
    p = ledger.get_position(pid, dbp)
    check("数量归零", p["qty"] == 0)
    check("平仓价记录", p["close_price"] == 1300.0)
    check("离场原因记录", p["exit_reason"] == "止盈")
    total_expect = round(expect_realized + (1300.0 - avg) * 150
                         - ledger.calc_fee(1300.0, 150, "sell"), 2)
    check("总已实现盈亏正确", approx(p["pnl"], total_expect, 0.05),
          f"{p['pnl']} vs {total_expect}")
    check("收益率符号与盈亏一致",
          (p["pnl_pct"] > 0) == (p["pnl"] > 0), f"{p['pnl']}={p['pnl_pct']}%")
    check("成交明细四条", len(p["trades"]) == 4)

    print("\n[6] 改：止损 / 备注")
    pid2 = ledger.add_position("000001", "平安银行", 12.0, 1000, date(2026, 10, 19), db_path=dbp)
    u = ledger.update_position(pid2, stop_loss=11.2, note="试仓", db_path=dbp)
    check("改止损生效", u["stop_loss"] == 11.2)
    check("改备注生效", u["note"] == "试仓")
    try:
        ledger.update_position(pid2, db_path=dbp)
        check("空修改应报错", False)
    except ValueError:
        check("空修改报错", True)

    print("\n[7] 查：列表与筛选")
    allp = ledger.list_positions("all", dbp)
    check("全部 2 条", len(allp) == 2, str(len(allp)))
    check("open 筛选 1 条", len(ledger.list_positions("open", dbp)) == 1)
    check("closed 筛选 1 条", len(ledger.list_positions("closed", dbp)) == 1)
    check("open 排在 closed 前面", allp[0]["status"] == "open")

    print("\n[8] 删")
    check("删除成功", ledger.delete_position(pid2, dbp))
    check("删除后查不到", ledger.get_position(pid2, dbp) is None)
    check("重复删除返回 False", not ledger.delete_position(pid2, dbp))
    with ledger.connect(dbp) as conn:
        orphan = conn.execute("SELECT COUNT(*) c FROM trades WHERE position_id=?", (pid2,)).fetchone()["c"]
    check("成交明细级联清掉", orphan == 0, f"孤儿={orphan}")

    print("\n[9] 总览")
    pf = ledger.portfolio(dbp)
    check("总览 open_count=0", pf["open_count"] == 0, str(pf))
    check("总览 closed_count=1", pf["closed_count"] == 1, str(pf))
    check("已实现盈亏为总览一致", approx(pf["realized_pnl"], p["pnl"], 0.05), str(pf))
    check("胜率 100%", pf["win_rate"] == 100.0, str(pf["win_rate"]))

    print("\n[10] 老库兼容（没有 realized_pnl 列）")
    old = tmp / "old.db"
    import sqlite3
    c = sqlite3.connect(old)
    c.executescript("""
    CREATE TABLE positions (
      id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, name TEXT,
      open_date TEXT NOT NULL, open_price REAL NOT NULL, qty INTEGER NOT NULL,
      stop_loss REAL, target REAL, mode TEXT, strategy_id TEXT,
      status TEXT NOT NULL DEFAULT 'open', close_date TEXT, close_price REAL,
      pnl REAL, pnl_pct REAL, exit_reason TEXT, mood TEXT, note TEXT,
      created_at TEXT DEFAULT (datetime('now')));
    CREATE TABLE trades (id INTEGER PRIMARY KEY AUTOINCREMENT,
      position_id INTEGER, side TEXT NOT NULL, price REAL NOT NULL,
      qty INTEGER NOT NULL, fee REAL DEFAULT 0, traded_at TEXT);
    INSERT INTO positions (code,name,open_date,open_price,qty) VALUES ('600000','浦发银行','2026-10-01',8.0,100);
    """)
    c.commit()
    c.close()
    rows = ledger.list_positions("all", old)
    check("老库能读出来", len(rows) == 1)
    check("老库自动补列后字段存在", "realized_pnl" in rows[0])
    check("老库 realized_pnl 默认 0", (rows[0]["realized_pnl"] or 0) == 0)

    print(f"\n{'=' * 46}\n  {PASS}/{PASS + FAIL} 通过")
    if FAILS:
        print("  失败项：" + "、".join(FAILS))
    print(f"  临时库：{tmp}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
