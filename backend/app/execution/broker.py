"""券商适配器与订单意向。

只实现本地模拟盘 + 适配器注册；真实券商需用户显式接入，不在本模块内发网络请求。
"""
from __future__ import annotations

import json
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from app.automation import authorization
from app.ledger.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS broker_adapters (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  config TEXT DEFAULT '{}',
  enabled INTEGER DEFAULT 0,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS order_intents (
  id TEXT PRIMARY KEY,
  code TEXT NOT NULL,
  side TEXT NOT NULL,
  qty INTEGER NOT NULL,
  price REAL NOT NULL,
  order_type TEXT DEFAULT 'limit',
  strategy_id TEXT DEFAULT '',
  phase TEXT DEFAULT 'continuous',
  status TEXT NOT NULL,
  auth_level TEXT NOT NULL,
  broker_id TEXT DEFAULT '',
  broker_order_id TEXT DEFAULT '',
  filled_price REAL,
  error TEXT DEFAULT '',
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS execution_events (
  id TEXT PRIMARY KEY,
  intent_id TEXT NOT NULL,
  event TEXT NOT NULL,
  detail TEXT DEFAULT '',
  created_at TEXT DEFAULT (datetime('now'))
);
"""

SIDES = {"buy", "sell"}
STATUSES = {"pending_confirm", "authorized", "submitted", "filled", "cancelled", "rejected"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _uid(prefix: str) -> str:
    return prefix + "_" + uuid.uuid4().hex[:12]


def _ensure_broker_columns(conn) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(broker_adapters)").fetchall()}
    for name, ddl in (
        ("status", "TEXT DEFAULT 'new'"),
        ("last_error", "TEXT DEFAULT ''"),
        ("last_checked", "TEXT DEFAULT ''"),
        ("account_label", "TEXT DEFAULT ''"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE broker_adapters ADD COLUMN {name} {ddl}")
    ocols = {r[1] for r in conn.execute("PRAGMA table_info(order_intents)").fetchall()}
    for name, ddl in (
        ("conditional", "INTEGER DEFAULT 0"),
        ("trigger_price", "REAL"),
        ("trigger_direction", "TEXT DEFAULT 'above'"),
        ("triggered_at", "TEXT DEFAULT ''"),
    ):
        if name not in ocols:
            conn.execute(f"ALTER TABLE order_intents ADD COLUMN {name} {ddl}")


def init_schema(db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        _ensure_broker_columns(conn)
        n = conn.execute("SELECT COUNT(*) AS n FROM broker_adapters").fetchone()["n"]
        if not n:
            conn.execute(
                "INSERT INTO broker_adapters(id,kind,name,config,enabled) "
                "VALUES ('paper','paper','本地模拟盘','{}',1)"
            )


def _broker_row(r) -> dict[str, Any]:
    cfg = json.loads(r["config"] or "{}")
    safe = {k: ("已配置" if k in ("token", "secret") and v else v) for k, v in cfg.items()}
    return {"id": r["id"], "kind": r["kind"], "name": r["name"],
            "config": safe, "enabled": bool(r["enabled"]),
            "status": r["status"] if "status" in r.keys() else "new",
            "last_error": r["last_error"] if "last_error" in r.keys() else "",
            "last_checked": r["last_checked"] if "last_checked" in r.keys() else "",
            "account_label": r["account_label"] if "account_label" in r.keys() else "",
            "created_at": r["created_at"]}


def list_brokers(db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM broker_adapters ORDER BY kind, name").fetchall()
    return [_broker_row(r) for r in rows]


def add_broker(body: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    kind = str(body.get("kind") or "paper")
    if kind not in {"paper", "custom"}:
        raise ValueError("kind 必须是 paper/custom")
    if kind == "paper":
        raise ValueError("本地模拟盘已内置")
    bid = str(body.get("id") or _uid("broker"))
    with connect(db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO broker_adapters(id,kind,name,config,enabled) VALUES (?,?,?,?,0)",
            (bid, kind, str(body.get("name") or "自定义券商"), json.dumps(body.get("config") or {}, ensure_ascii=False)),
        )
    return next(x for x in list_brokers(db_path) if x["id"] == bid)


def _update_broker(conn, bid: str, **fields) -> None:
    if not fields:
        return
    keys = ", ".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE broker_adapters SET {keys} WHERE id=?", (*fields.values(), bid))


def test_broker(broker_id: str, db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM broker_adapters WHERE id=?", (broker_id,)).fetchone()
        if not r:
            raise ValueError("券商适配器不存在")
        if r["kind"] == "paper":
            _update_broker(conn, broker_id, status="ok", last_error="", last_checked=_now())
            return _broker_row(conn.execute("SELECT * FROM broker_adapters WHERE id=?", (broker_id,)).fetchone())
        cfg = json.loads(r["config"] or "{}")
        base = str(cfg.get("base_url") or "").rstrip("/")
        if not base.startswith(("http://", "https://")):
            _update_broker(conn, broker_id, status="error", last_error="base_url 必须是 http/https", last_checked=_now())
            return _broker_row(conn.execute("SELECT * FROM broker_adapters WHERE id=?", (broker_id,)).fetchone())
        path = str(cfg.get("health_path") or "/health")
        req = urllib.request.Request(base + path, headers={"Accept": "application/json"})
        token = str(cfg.get("token") or "")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                ok = 200 <= resp.status < 300
                err = "" if ok else f"HTTP {resp.status}"
        except Exception as e:  # noqa: BLE001
            ok, err = False, f"{type(e).__name__}: {e}"
        _update_broker(conn, broker_id, status="ok" if ok else "error", last_error=err, last_checked=_now())
        return _broker_row(conn.execute("SELECT * FROM broker_adapters WHERE id=?", (broker_id,)).fetchone())


def enable_broker(broker_id: str, enabled: bool, db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM broker_adapters WHERE id=?", (broker_id,)).fetchone()
        if not r:
            raise ValueError("券商适配器不存在")
        if enabled and r["kind"] != "paper" and r["status"] != "ok":
            raise ValueError("先测试通过再启用")
        _update_broker(conn, broker_id, enabled=1 if enabled else 0)
        return _broker_row(conn.execute("SELECT * FROM broker_adapters WHERE id=?", (broker_id,)).fetchone())


def bind_account(broker_id: str, account_label: str, db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM broker_adapters WHERE id=?", (broker_id,)).fetchone()
        if not r:
            raise ValueError("券商适配器不存在")
        _update_broker(conn, broker_id, account_label=(account_label or "").strip())
        return _broker_row(conn.execute("SELECT * FROM broker_adapters WHERE id=?", (broker_id,)).fetchone())


def _intent_row(r) -> dict[str, Any]:
    return {
        "id": r["id"], "code": r["code"], "side": r["side"], "qty": int(r["qty"]),
        "price": float(r["price"]), "order_type": r["order_type"],
        "strategy_id": r["strategy_id"] or "", "phase": r["phase"] or "continuous",
        "status": r["status"], "auth_level": r["auth_level"],
        "broker_id": r["broker_id"] or "", "broker_order_id": r["broker_order_id"] or "",
        "filled_price": r["filled_price"], "error": r["error"] or "",
        "conditional": bool(r["conditional"]) if "conditional" in r.keys() else False,
        "trigger_price": r["trigger_price"] if "trigger_price" in r.keys() else None,
        "trigger_direction": r["trigger_direction"] if "trigger_direction" in r.keys() else "above",
        "triggered_at": r["triggered_at"] if "triggered_at" in r.keys() else "",
        "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


def _event(conn, intent_id: str, event: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO execution_events(id,intent_id,event,detail) VALUES (?,?,?,?)",
        (_uid("evt"), intent_id, event, detail),
    )


def list_intents(limit: int = 50, db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM order_intents ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_intent_row(r) for r in rows]


def list_events(intent_id: str = "", limit: int = 50, db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    sql = "SELECT * FROM execution_events"
    args: list[Any] = []
    if intent_id:
        sql += " WHERE intent_id=?"
        args.append(intent_id)
    sql += " ORDER BY created_at DESC LIMIT ?"
    args.append(limit)
    with connect(db_path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return [{"id": r["id"], "intent_id": r["intent_id"], "event": r["event"],
             "detail": r["detail"], "created_at": r["created_at"]} for r in rows]


def _paper_fill(intent: dict[str, Any]) -> tuple[bool, str, float | None]:
    # 模拟盘：按限价成交；真实券商适配器接入后替换这里
    if intent["order_type"] != "limit":
        return False, "模拟盘只支持限价单", None
    return True, "", float(intent["price"])


def create_intent(body: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    code = str(body.get("code") or "").strip()
    if not (len(code) == 6 and code.isdigit()):
        raise ValueError("股票代码必须是 6 位数字")
    side = str(body.get("side") or "buy")
    if side not in SIDES:
        raise ValueError("side 必须是 buy/sell")
    try:
        qty = int(body.get("qty"))
        price = float(body.get("price"))
    except (TypeError, ValueError):
        raise ValueError("数量和价格必须是数字") from None
    if qty <= 0 or qty % 100 != 0:
        raise ValueError("A 股数量必须是 100 股正整数倍")
    if price <= 0:
        raise ValueError("价格必须大于 0")
    if qty * price > 100000:
        raise ValueError("单笔金额超过模拟盘上限 10 万元")
    strategy_level = str(body.get("strategy_level") or "A2")
    phase = str(body.get("phase") or "continuous")
    user = authorization.current()["level"]
    eff = authorization.effective(
        user_level=user, strategy_level=strategy_level,
        phase_level="A4" if phase in ("auction", "open", "continuous") else "A2",
        order_level="A4", broker_level="A4",
    )
    level = eff["effective"]
    if authorization.rank(level) < 2:
        raise ValueError(f"当前授权 {level}，不能下单；至少 A2 单笔确认")
    auto = authorization.rank(level) >= 3
    status = "authorized" if auto else "pending_confirm"
    conditional = bool(body.get("conditional"))
    trigger_price = body.get("trigger_price")
    if conditional:
        if authorization.rank(level) < 3:
            raise ValueError("条件单至少需要 A3 策略级预授权")
        try:
            trigger_price = float(trigger_price)
        except (TypeError, ValueError):
            raise ValueError("条件单必须给 trigger_price") from None
        if trigger_price <= 0:
            raise ValueError("触发价必须大于 0")
        status = "armed"
    broker_id = str(body.get("broker_id") or "paper")
    brokers = {b["id"]: b for b in list_brokers(db_path)}
    if broker_id not in brokers or not brokers[broker_id]["enabled"]:
        raise ValueError("券商适配器未启用")
    iid = _uid("intent")
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO order_intents
               (id,code,side,qty,price,order_type,strategy_id,phase,status,auth_level,broker_id,
                conditional,trigger_price,trigger_direction)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (iid, code, side, qty, price, str(body.get("order_type") or "limit"),
             str(body.get("strategy_id") or ""), phase, status, level, broker_id,
             1 if conditional else 0, trigger_price if conditional else None,
             str(body.get("trigger_direction") or "above")),
        )
        _event(conn, iid, "created", f"auth={level} status={status}")
        row = conn.execute("SELECT * FROM order_intents WHERE id=?", (iid,)).fetchone()
    out = _intent_row(row)
    if auto and status == "authorized":
        return submit_intent(iid, db_path)
    return out


def submit_intent(intent_id: str, db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM order_intents WHERE id=?", (intent_id,)).fetchone()
        if not r:
            raise ValueError("订单意向不存在")
        if r["status"] == "armed":
            raise ValueError("条件单未触发，不能直接提交")
        if r["status"] not in ("pending_confirm", "authorized"):
            raise ValueError(f"当前状态 {r['status']} 不能提交")
        intent = _intent_row(r)
        broker = next((b for b in list_brokers(db_path) if b["id"] == intent["broker_id"]), None)
        if broker and broker["kind"] == "custom":
            cfg = broker["config"]
            base = str(cfg.get("base_url") or "").rstrip("/")
            if not base.startswith(("http://", "https://")):
                ok, why, broker_id, fill = False, "自定义券商缺少 base_url", "", None
            else:
                body = {"client_order_id": intent_id, "code": intent["code"], "side": intent["side"],
                        "qty": intent["qty"], "price": intent["price"], "order_type": intent["order_type"]}
                req = urllib.request.Request(
                    base + str(cfg.get("orders_path") or "/orders"),
                    data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                token = str(cfg.get("token") or "")
                if token:
                    req.add_header("Authorization", "Bearer " + token)
                try:
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        raw = resp.read(8192).decode("utf-8", "replace")
                        data = json.loads(raw or "{}")
                        ok = bool(data.get("ok", 200 <= resp.status < 300))
                        broker_id = str(data.get("broker_order_id") or "")
                        fill = data.get("filled_price")
                        why = "" if ok else str(data.get("reason") or "券商拒绝")
                except Exception as e:  # noqa: BLE001
                    ok, why, broker_id, fill = False, f"{type(e).__name__}: {e}", "", None
        else:
            ok, why, fill = _paper_fill(intent)
            broker_id = "PAPER-" + intent_id[-8:]
        if not ok:
            conn.execute("UPDATE order_intents SET status='rejected', error=?, updated_at=datetime('now') WHERE id=?", (why, intent_id))
            _event(conn, intent_id, "rejected", why)
        else:
            status = "filled" if fill is not None else "submitted"
            conn.execute(
                "UPDATE order_intents SET status=?, broker_order_id=?, filled_price=?, updated_at=datetime('now') WHERE id=?",
                (status, broker_id, fill, intent_id),
            )
            _event(conn, intent_id, status, f"broker={intent['broker_id']} fill={fill}")
        row = conn.execute("SELECT * FROM order_intents WHERE id=?", (intent_id,)).fetchone()
    return _intent_row(row)


def tick_conditional(prices: dict[str, float], db_path: Path | None = None) -> list[dict[str, Any]]:
    """行情触发条件单；只处理 armed 状态。"""
    init_schema(db_path)
    fired: list[dict[str, Any]] = []
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM order_intents WHERE conditional=1 AND status='armed'"
        ).fetchall()
    for r in rows:
        intent = _intent_row(r)
        px = prices.get(intent["code"])
        if px is None:
            continue
        hit = (intent["trigger_direction"] in ("above", "cross_up") and px >= float(intent["trigger_price"])) or (
            intent["trigger_direction"] in ("below", "cross_down") and px <= float(intent["trigger_price"])
        )
        if not hit:
            continue
        with connect(db_path) as conn:
            conn.execute(
                "UPDATE order_intents SET status='authorized', triggered_at=datetime('now'), updated_at=datetime('now') WHERE id=?",
                (intent["id"],),
            )
        fired.append(submit_intent(intent["id"], db_path))
    return fired


def confirm_intent(intent_id: str, db_path: Path | None = None) -> dict[str, Any]:
    return submit_intent(intent_id, db_path)


def cancel_intent(intent_id: str, db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM order_intents WHERE id=?", (intent_id,)).fetchone()
        if not r:
            raise ValueError("订单意向不存在")
        if r["status"] not in ("pending_confirm", "authorized", "armed"):
            raise ValueError("当前状态不能取消")
        conn.execute("UPDATE order_intents SET status='cancelled', updated_at=datetime('now') WHERE id=?", (intent_id,))
        _event(conn, intent_id, "cancelled")
        row = conn.execute("SELECT * FROM order_intents WHERE id=?", (intent_id,)).fetchone()
    return _intent_row(row)


def refresh_intent(intent_id: str, db_path: Path | None = None) -> dict[str, Any]:
    """轮询自定义券商的订单状态；网络失败不改已提交状态。"""
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM order_intents WHERE id=?", (intent_id,)).fetchone()
        if not r:
            raise ValueError("订单意向不存在")
        intent = _intent_row(r)
        if intent["status"] != "submitted":
            return intent
        broker = next((b for b in list_brokers(db_path) if b["id"] == intent["broker_id"]), None)
        if not broker or broker["kind"] != "custom":
            return intent
        cfg = broker["config"]
        base = str(cfg.get("base_url") or "").rstrip("/")
        if not base.startswith(("http://", "https://")):
            return intent
        path = str(cfg.get("status_path") or "/orders/{broker_order_id}")
        path = path.replace("{broker_order_id}", intent["broker_order_id"])
        req = urllib.request.Request(base + path, headers={"Accept": "application/json"})
        token = str(cfg.get("token") or "")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read(8192).decode("utf-8", "replace") or "{}")
        except Exception as e:  # noqa: BLE001
            conn.execute(
                "UPDATE order_intents SET error=?, updated_at=datetime('now') WHERE id=?",
                (f"{type(e).__name__}: {e}", intent_id),
            )
            return _intent_row(conn.execute("SELECT * FROM order_intents WHERE id=?", (intent_id,)).fetchone())
        status = str(data.get("status") or "").lower()
        mapped = {"filled": "filled", "partial": "submitted", "submitted": "submitted",
                  "rejected": "rejected", "cancelled": "cancelled", "canceled": "cancelled"}.get(status)
        if mapped:
            fill = data.get("filled_price")
            conn.execute(
                "UPDATE order_intents SET status=?, filled_price=COALESCE(?, filled_price), "
                "error=?, updated_at=datetime('now') WHERE id=?",
                (mapped, fill, str(data.get("reason") or ""), intent_id),
            )
            _event(conn, intent_id, "status", f"broker={status} fill={fill}")
        return _intent_row(conn.execute("SELECT * FROM order_intents WHERE id=?", (intent_id,)).fetchone())


def refresh_open_intents(db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    out = []
    for intent in [x for x in list_intents(200, db_path) if x["status"] == "submitted"]:
        try:
            out.append(refresh_intent(intent["id"], db_path))
        except Exception:  # noqa: BLE001
            continue
    return out


__all__ = ["init_schema", "list_brokers", "add_broker", "test_broker", "enable_broker", "bind_account", "create_intent",
           "submit_intent", "confirm_intent", "cancel_intent", "tick_conditional",
           "list_intents", "list_events", "refresh_intent", "refresh_open_intents"]
