"""本地账本（SQLite，单用户）。

为什么是 SQLite：
- 单文件，复制一个文件就是全量备份
- 零运维，不需要装数据库
- 用户能用任意工具打开看 —— 数据是他的

设计要点：
- 所有写操作带显式事务
- 推荐留痕永久保留（自证材料：复盘"我当时为什么买"）
- disposition 字段记录个人处置（采纳/跳过），这是个人化学习的数据源
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

from app.core.config import LEDGER_DB

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS profile (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  name TEXT, style TEXT, hold_days INTEGER,
  risk TEXT, capital REAL, boards TEXT,
  updated_at TEXT
);

CREATE TABLE IF NOT EXISTS positions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT NOT NULL, name TEXT,
  open_date TEXT NOT NULL, open_price REAL NOT NULL, qty INTEGER NOT NULL,
  stop_loss REAL, target REAL,
  mode TEXT, strategy_id TEXT,
  status TEXT NOT NULL DEFAULT 'open',
  close_date TEXT, close_price REAL,
  pnl REAL, pnl_pct REAL, exit_reason TEXT,
  mood TEXT, note TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_pos_status ON positions(status);
CREATE INDEX IF NOT EXISTS idx_pos_code ON positions(code);

CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  position_id INTEGER REFERENCES positions(id) ON DELETE CASCADE,
  side TEXT NOT NULL, price REAL NOT NULL, qty INTEGER NOT NULL,
  fee REAL DEFAULT 0, traded_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS recommendations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  trade_date TEXT NOT NULL, code TEXT NOT NULL, name TEXT,
  strategy_id TEXT, strategy_version TEXT,
  score REAL, score_basis REAL,
  hit_formulas TEXT, mode TEXT,
  entry_low REAL, entry_high REAL, stop_loss REAL,
  reasons TEXT,
  disposition TEXT DEFAULT 'pending',   -- pending/adopted/skipped/watch/rejected
  generated_at TEXT DEFAULT (datetime('now')),
  UNIQUE(trade_date, code, strategy_id)
);
CREATE INDEX IF NOT EXISTS idx_rec_date ON recommendations(trade_date);

CREATE TABLE IF NOT EXISTS daily_review (
  trade_date TEXT PRIMARY KEY,
  regime TEXT, market_score REAL,
  limit_up INTEGER, max_streak INTEGER,
  emotion_score REAL,
  hit_rate REAL, portfolio_pnl REAL,
  note TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS alerts_sent (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL, code TEXT, payload TEXT,
  channel TEXT, sent_at TEXT DEFAULT (datetime('now')),
  dedup_key TEXT UNIQUE
);

CREATE TABLE IF NOT EXISTS param_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  strategy_id TEXT, key TEXT, old_value TEXT, new_value TEXT,
  changed_at TEXT DEFAULT (datetime('now'))
);
"""


@contextmanager
def connect(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    path = db_path or LEDGER_DB
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | None = None) -> Path:
    path = db_path or LEDGER_DB
    with connect(path) as conn:
        conn.executescript(SCHEMA)
    return path


# ---------------------------------------------------------------------------
# 持仓
# ---------------------------------------------------------------------------


def add_position(
    code: str,
    name: str,
    open_price: float,
    qty: int,
    open_date: date | None = None,
    stop_loss: float | None = None,
    target: float | None = None,
    mode: str = "",
    strategy_id: str = "",
    note: str = "",
    db_path: Path | None = None,
) -> int:
    with connect(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO positions
               (code, name, open_date, open_price, qty, stop_loss, target, mode, strategy_id, note)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (str(code).zfill(6), name, str(open_date or date.today()),
             open_price, qty, stop_loss, target, mode, strategy_id, note),
        )
        pid = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO trades (position_id, side, price, qty) VALUES (?,?,?,?)",
            (pid, "buy", open_price, qty),
        )
    return pid


def close_position(
    position_id: int,
    close_price: float,
    close_date: date | None = None,
    exit_reason: str = "",
    fee: float = 0.0,
    db_path: Path | None = None,
) -> dict[str, Any]:
    with connect(db_path) as conn:
        _ensure_extra_columns(conn)
        row = conn.execute(
            "SELECT * FROM positions WHERE id = ? AND status = 'open'", (position_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"持仓 {position_id} 不存在或已平仓")

        buy_amt = row["open_price"] * row["qty"]
        sell_amt = close_price * row["qty"]
        pnl = sell_amt - buy_amt - fee
        pnl_pct = (pnl / buy_amt * 100) if buy_amt else 0.0

        # realized_pnl 与 pnl 同步，否则 portfolio() 汇总已实现盈亏时会漏掉
        # 走这条老路径平掉的仓位
        conn.execute(
            """UPDATE positions SET status='closed', close_date=?, close_price=?,
               pnl=?, pnl_pct=?, realized_pnl=?, exit_reason=?,
               updated_at=datetime('now') WHERE id=?""",
            (str(close_date or date.today()), close_price, round(pnl, 2),
             round(pnl_pct, 2), round(pnl, 2), exit_reason, position_id),
        )
        conn.execute(
            "INSERT INTO trades (position_id, side, price, qty, fee) VALUES (?,?,?,?,?)",
            (position_id, "sell", close_price, row["qty"], fee),
        )
    return {"pnl": round(pnl, 2), "pnl_pct": round(pnl_pct, 2)}


def open_positions(db_path: Path | None = None) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM positions WHERE status='open' ORDER BY open_date"
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# 持仓的「改 / 增 / 减 / 删 / 查」
#
# 建仓（add_position）和全平（close_position）上面已有。这里补的是面板上真正
# 会用到的动作：加仓、减仓、改止损、删掉录错的、查一条的明细。
#
# 成本口径统一用**加权平均**（券商/基金行业的通行做法，也是散户对账单能对上的
# 那一种）。移动加权 vs 先进先出的差别只在分批卖出时体现，这里选加权平均是因为
# 它只需要一个数字就能复述清楚「我的成本是多少」，用户能自己核对。
# ---------------------------------------------------------------------------


def calc_fee(price: float, qty: int, side: str) -> float:
    """按 A 股真实费率算一笔的手续费（佣金 + 印花税 + 过户费）。

    不写死成"万三"这种单一数字，是因为真实成本里印花税只对卖出单边收，
    忽略它会让短线策略的回测系统性虚高 —— 这是方案里写死的红线之一。
    """
    from app.core.config import (
        FEE_COMMISSION_RATE, FEE_MIN_COMMISSION, FEE_STAMP_DUTY, FEE_TRANSFER_RATE,
    )

    amount = abs(price * qty)
    commission = max(amount * FEE_COMMISSION_RATE, FEE_MIN_COMMISSION)
    stamp = amount * FEE_STAMP_DUTY if side == "sell" else 0.0
    transfer = amount * FEE_TRANSFER_RATE
    return round(commission + stamp + transfer, 2)


def _ensure_extra_columns(conn: sqlite3.Connection) -> None:
    """给老库补新列。SQLite 的 ALTER TABLE 只能加列，够用。

    为什么要加列而不是从 trades 反推：加权平均成本在每次加仓时都会变，
    卖出那一刻的均价没有留痕，事后从 trades 反推得到的数字和当时看到的
    对不上。留一列 realized_pnl 是最省事也最不容易算错的做法。
    """
    have = {r[1] for r in conn.execute("PRAGMA table_info(positions)")}
    if "realized_pnl" not in have:
        conn.execute("ALTER TABLE positions ADD COLUMN realized_pnl REAL DEFAULT 0")
    if "updated_at" not in have:
        conn.execute("ALTER TABLE positions ADD COLUMN updated_at TEXT")


def list_positions(
    status: str = "all", db_path: Path | None = None
) -> list[dict[str, Any]]:
    """查：持仓列表。status = all / open / closed。"""
    sql = "SELECT * FROM positions"
    args: tuple[Any, ...] = ()
    if status in ("open", "closed"):
        sql += " WHERE status = ?"
        args = (status,)
    sql += " ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, open_date DESC, id DESC"
    with connect(db_path) as conn:
        _ensure_extra_columns(conn)
        rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def get_position(
    position_id: int, db_path: Path | None = None
) -> dict[str, Any] | None:
    """查单条，连它的成交明细一起返回（对账用）。"""
    with connect(db_path) as conn:
        _ensure_extra_columns(conn)
        row = conn.execute("SELECT * FROM positions WHERE id = ?", (position_id,)).fetchone()
        if row is None:
            return None
        trades = conn.execute(
            "SELECT id, side, price, qty, fee, traded_at FROM trades "
            "WHERE position_id = ? ORDER BY id",
            (position_id,),
        ).fetchall()
    out = dict(row)
    out["trades"] = [dict(t) for t in trades]
    return out


def _recalc_after_buy(
    conn: sqlite3.Connection, position_id: int, price: float, qty: int, fee: float
) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM positions WHERE id = ?", (position_id,)).fetchone()
    if row is None:
        raise ValueError(f"持仓 {position_id} 不存在")
    if row["status"] != "open":
        raise ValueError("已平仓的持仓不能再加仓，请新建一笔")

    old_qty = int(row["qty"])
    old_cost = float(row["open_price"])
    new_qty = old_qty + qty
    # 加权平均：把这次的手续费也摊进成本，否则成本永远偏低、盈亏永远偏高
    new_cost = (old_cost * old_qty + price * qty + fee) / new_qty
    conn.execute(
        "UPDATE positions SET qty = ?, open_price = ?, updated_at = datetime('now') WHERE id = ?",
        (new_qty, round(new_cost, 4), position_id),
    )
    conn.execute(
        "INSERT INTO trades (position_id, side, price, qty, fee) VALUES (?,?,?,?,?)",
        (position_id, "buy", price, qty, fee),
    )
    return {"qty": new_qty, "avg_cost": round(new_cost, 4)}


def _sellable_qty(conn: sqlite3.Connection, position_id: int) -> int:
    """A 股 T+1：今天买的今天不能卖。

    用「总持仓 - 今天买入量」而不是简单拒绝，是因为用户很可能上午加仓、
    下午想减掉昨天的仓位 —— 那种操作是合规的，不该被一刀切拦掉。
    """
    row = conn.execute(
        "SELECT qty FROM positions WHERE id = ?", (position_id,)
    ).fetchone()
    total = int(row["qty"]) if row else 0
    today_buy = conn.execute(
        "SELECT COALESCE(SUM(qty), 0) q FROM trades "
        "WHERE position_id = ? AND side = 'buy' AND date(traded_at) = date('now', 'localtime')",
        (position_id,),
    ).fetchone()["q"]
    return max(total - int(today_buy or 0), 0)


def reduce_position(
    position_id: int,
    price: float,
    qty: int,
    fee: float | None = None,
    close_date: date | None = None,
    exit_reason: str = "",
    db_path: Path | None = None,
) -> dict[str, Any]:
    """减仓：卖出一部分。卖光则自动转成已平仓。"""
    if qty <= 0:
        raise ValueError("减仓数量必须大于 0")
    if fee is None:
        fee = calc_fee(price, qty, "sell")

    with connect(db_path) as conn:
        _ensure_extra_columns(conn)
        row = conn.execute(
            "SELECT * FROM positions WHERE id = ? AND status = 'open'", (position_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"持仓 {position_id} 不存在或已平仓")

        sellable = _sellable_qty(conn, position_id)
        if qty > sellable:
            raise ValueError(
                f"最多只能卖 {sellable} 股（T+1：当日买入的部分今天不能卖）"
            )

        avg_cost = float(row["open_price"])
        realized = round((price - avg_cost) * qty - fee, 2)
        remaining = int(row["qty"]) - qty
        acc = float(row["realized_pnl"] or 0.0) + realized

        conn.execute(
            "INSERT INTO trades (position_id, side, price, qty, fee) VALUES (?,?,?,?,?)",
            (position_id, "sell", price, qty, fee),
        )

        if remaining == 0:
            # 清仓：pnl 记这一整笔的已实现盈亏，pnl_pct 相对初始买入成本
            buy_amt = avg_cost * int(row["qty"])
            pnl_pct = (acc / buy_amt * 100) if buy_amt else 0.0
            conn.execute(
                """UPDATE positions SET status='closed', qty=0, close_date=?, close_price=?,
                   pnl=?, pnl_pct=?, realized_pnl=?, exit_reason=?,
                   updated_at=datetime('now') WHERE id=?""",
                (str(close_date or date.today()), price, round(acc, 2),
                 round(pnl_pct, 2), round(acc, 2), exit_reason, position_id),
            )
            return {
                "status": "closed", "remaining": 0,
                "realized": realized, "total_realized": round(acc, 2),
                "pnl_pct": round(pnl_pct, 2),
            }

        conn.execute(
            "UPDATE positions SET qty=?, realized_pnl=?, updated_at=datetime('now') WHERE id=?",
            (remaining, round(acc, 2), position_id),
        )
        return {
            "status": "open", "remaining": remaining,
            "realized": realized, "total_realized": round(acc, 2),
        }


def update_position(
    position_id: int,
    stop_loss: float | None = None,
    target: float | None = None,
    note: str | None = None,
    strategy_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """改：只允许改这几个字段。

    刻意不允许改 code / open_price / qty —— 那三个是既成事实，
    录错了应该删掉重录，而不是把历史改成想要的样子。
    账本的价值就在它不能被美化。
    """
    sets: list[str] = []
    args: list[Any] = []
    if stop_loss is not None:
        sets.append("stop_loss = ?")
        args.append(float(stop_loss))
    if target is not None:
        sets.append("target = ?")
        args.append(float(target))
    if note is not None:
        sets.append("note = ?")
        args.append(str(note))
    if strategy_id is not None:
        sets.append("strategy_id = ?")
        args.append(str(strategy_id))
    if not sets:
        raise ValueError("没有要修改的字段")

    sets.append("updated_at = datetime('now')")
    args.append(position_id)
    with connect(db_path) as conn:
        _ensure_extra_columns(conn)
        cur = conn.execute(f"UPDATE positions SET {', '.join(sets)} WHERE id = ?", args)
        if cur.rowcount == 0:
            raise ValueError(f"持仓 {position_id} 不存在")
    return get_position(position_id, db_path) or {}


def delete_position(position_id: int, db_path: Path | None = None) -> bool:
    """删：删掉一条持仓，连带它的成交明细（外键 ON DELETE CASCADE）。

    只用于"录错了"。已平仓的持仓建议留着 —— 那是复盘时的自证材料。
    """
    with connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        cur = conn.execute("DELETE FROM positions WHERE id = ?", (position_id,))
        if cur.rowcount == 0:
            return False
        # 老库可能没开外键约束，这里兜底清一次，避免留下孤儿成交
        conn.execute("DELETE FROM trades WHERE position_id = ?", (position_id,))
    return True


def portfolio(db_path: Path | None = None) -> dict[str, Any]:
    """持仓总览：成本、市值口径（按成本算，不用实时价）、浮动与已实现盈亏。"""
    with connect(db_path) as conn:
        _ensure_extra_columns(conn)
        rows = conn.execute("SELECT * FROM positions").fetchall()
    opened = [dict(r) for r in rows if r["status"] == "open"]
    closed = [dict(r) for r in rows if r["status"] == "closed"]
    cost = sum(float(r["open_price"]) * int(r["qty"]) for r in opened)
    realized = sum(float(r["realized_pnl"] or 0) for r in rows)
    wins = [r for r in closed if (r["pnl"] or 0) > 0]
    return {
        "open_count": len(opened),
        "closed_count": len(closed),
        "cost": round(cost, 2),
        "realized_pnl": round(realized, 2),
        "win_rate": round(len(wins) / len(closed) * 100, 1) if closed else 0.0,
    }


# ---------------------------------------------------------------------------
# 推荐留痕
# ---------------------------------------------------------------------------


def save_recommendations(
    trade_date: date, items: list[dict[str, Any]],
    strategy_id: str, strategy_version: str,
    db_path: Path | None = None,
) -> int:
    """写入当日推荐。重复跑同一天会覆盖（幂等），不产生重复记录。"""
    if not items:
        return 0
    with connect(db_path) as conn:
        for it in items:
            conn.execute(
                """INSERT INTO recommendations
                   (trade_date, code, name, strategy_id, strategy_version,
                    score, score_basis, hit_formulas, mode,
                    entry_low, entry_high, stop_loss, reasons)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(trade_date, code, strategy_id) DO UPDATE SET
                     score=excluded.score, score_basis=excluded.score_basis,
                     hit_formulas=excluded.hit_formulas, mode=excluded.mode,
                     entry_low=excluded.entry_low, entry_high=excluded.entry_high,
                     stop_loss=excluded.stop_loss, reasons=excluded.reasons""",
                (
                    str(trade_date), str(it["code"]).zfill(6), it.get("name", ""),
                    strategy_id, strategy_version,
                    it.get("score"), it.get("score_basis"),
                    ",".join(it.get("hit_formulas") or []), it.get("mode", ""),
                    it.get("entry_low"), it.get("entry_high"), it.get("stop_loss"),
                    json.dumps(it.get("reasons") or {}, ensure_ascii=False),
                ),
            )
    return len(items)


def set_disposition(
    trade_date: date, code: str, disposition: str, db_path: Path | None = None
) -> None:
    """记录个人处置：adopted/skipped/watch/rejected。这是个人化学习的数据源。"""
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE recommendations SET disposition=? WHERE trade_date=? AND code=?",
            (disposition, str(trade_date), str(code).zfill(6)),
        )


def recent_recommendations(
    limit_days: int = 20, db_path: Path | None = None
) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        rows = conn.execute(
            """SELECT * FROM recommendations
               ORDER BY trade_date DESC LIMIT ?""",
            (limit_days * 30,),
        ).fetchall()
    return [dict(r) for r in rows]


def disposition_stats(db_path: Path | None = None) -> dict[str, int]:
    """个人偏好统计：你实际采纳了什么、跳过了什么。

    不做"AI 猜你喜欢"，只给可验证的统计。
    """
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT disposition, COUNT(*) c FROM recommendations GROUP BY disposition"
        ).fetchall()
    return {r["disposition"]: r["c"] for r in rows}


# ---------------------------------------------------------------------------
# 复盘
# ---------------------------------------------------------------------------


def save_daily_review(
    trade_date: date,
    regime: str = "",
    market_score: float | None = None,
    limit_up: int | None = None,
    max_streak: int | None = None,
    emotion_score: float | None = None,
    hit_rate: float | None = None,
    portfolio_pnl: float | None = None,
    note: str = "",
    db_path: Path | None = None,
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO daily_review
               (trade_date, regime, market_score, limit_up, max_streak,
                emotion_score, hit_rate, portfolio_pnl, note)
               VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(trade_date) DO UPDATE SET
                 regime=excluded.regime, market_score=excluded.market_score,
                 limit_up=excluded.limit_up, max_streak=excluded.max_streak,
                 emotion_score=excluded.emotion_score, hit_rate=excluded.hit_rate,
                 portfolio_pnl=excluded.portfolio_pnl, note=excluded.note""",
            (str(trade_date), regime, market_score, limit_up, max_streak,
             emotion_score, hit_rate, portfolio_pnl, note),
        )


def stats(db_path: Path | None = None) -> dict[str, Any]:
    """长期统计：命中率、盈亏、交易次数。"""
    with connect(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) c FROM positions").fetchone()["c"]
        closed = conn.execute(
            "SELECT COUNT(*) c, SUM(pnl) p, AVG(pnl_pct) a FROM positions WHERE status='closed'"
        ).fetchone()
        win = conn.execute(
            "SELECT COUNT(*) c FROM positions WHERE status='closed' AND pnl > 0"
        ).fetchone()["c"]
        recs = conn.execute("SELECT COUNT(*) c FROM recommendations").fetchone()["c"]
    closed_n = closed["c"] or 0
    return {
        "positions_total": total,
        "closed": closed_n,
        "open": total - closed_n,
        "win_rate": round(win / closed_n * 100, 1) if closed_n else 0.0,
        "total_pnl": round(closed["p"] or 0.0, 2),
        "avg_pnl_pct": round(closed["a"] or 0.0, 2),
        "recommendations": recs,
    }


# ---------------------------------------------------------------------------
# 告警去重
# ---------------------------------------------------------------------------


def mark_alert(kind: str, code: str, dedup_key: str,
               channel: str = "system", payload: dict | None = None,
               db_path: Path | None = None) -> bool:
    """返回 True 表示本次是新告警；False 表示重复已忽略。"""
    try:
        with connect(db_path) as conn:
            conn.execute(
                "INSERT INTO alerts_sent (kind, code, payload, channel, dedup_key) VALUES (?,?,?,?,?)",
                (kind, code, json.dumps(payload or {}, ensure_ascii=False), channel, dedup_key),
            )
        return True
    except sqlite3.IntegrityError:
        return False
