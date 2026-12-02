"""策略注册表与策略市场货架。

本版：目录、版本、审核状态、免费/付费授权、安装/启用/停用。
不执行第三方任意代码；市场策略必须是声明式 spec/skill。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.config import BUILTIN_STRATEGY_DIR
from app.ledger.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS strategy_catalog (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  version TEXT DEFAULT '',
  source TEXT NOT NULL DEFAULT 'private',
  author TEXT DEFAULT '',
  description TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'available',
  enabled INTEGER DEFAULT 0,
  price_cny REAL DEFAULT 0,
  access TEXT DEFAULT 'free',
  license TEXT DEFAULT 'private',
  review_status TEXT DEFAULT 'approved',
  review_note TEXT DEFAULT '',
  min_tier TEXT DEFAULT 'L1',
  required_fields TEXT DEFAULT '[]',
  optional_fields TEXT DEFAULT '[]',
  spec TEXT DEFAULT '{}',
  backtest TEXT DEFAULT '{}',
  tn TEXT DEFAULT '{}',
  metadata TEXT DEFAULT '{}',
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS strategy_versions (
  id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL,
  version TEXT NOT NULL,
  spec TEXT DEFAULT '{}',
  backtest TEXT DEFAULT '{}',
  tn TEXT DEFAULT '{}',
  changelog TEXT DEFAULT '',
  created_at TEXT DEFAULT (datetime('now')),
  UNIQUE(strategy_id, version)
);

CREATE TABLE IF NOT EXISTS strategy_entitlements (
  id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL,
  order_id TEXT NOT NULL,
  source TEXT DEFAULT 'manual_order',
  status TEXT DEFAULT 'active',
  granted_at TEXT DEFAULT (datetime('now')),
  expires_at TEXT DEFAULT '',
  UNIQUE(strategy_id, order_id)
);

CREATE TABLE IF NOT EXISTS strategy_reviews (
  id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL,
  action TEXT NOT NULL,
  note TEXT DEFAULT '',
  created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS strategy_orders (
  id TEXT PRIMARY KEY,
  strategy_id TEXT NOT NULL,
  order_no TEXT NOT NULL,
  amount_cny REAL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'pending',
  note TEXT DEFAULT '',
  created_at TEXT DEFAULT (datetime('now')),
  paid_at TEXT DEFAULT '',
  refunded_at TEXT DEFAULT '',
  UNIQUE(strategy_id, order_no)
);
"""

SOURCES = {"platform", "certified", "private"}
STATUSES = {"available", "installed", "disabled", "review"}
REVIEW_STATES = {"pending", "approved", "rejected"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _uid(prefix: str) -> str:
    return prefix + "_" + uuid.uuid4().hex[:12]


def _loads(raw: str | None, default: Any) -> Any:
    try:
        return json.loads(raw or "")
    except (TypeError, json.JSONDecodeError):
        return default


def _ensure_columns(conn) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(strategy_catalog)").fetchall()}
    for name, ddl in (
        ("access", "TEXT DEFAULT 'free'"),
        ("review_status", "TEXT DEFAULT 'approved'"),
        ("review_note", "TEXT DEFAULT ''"),
        ("backtest", "TEXT DEFAULT '{}'"),
        ("tn", "TEXT DEFAULT '{}'"),
    ):
        if name not in cols:
            conn.execute(f"ALTER TABLE strategy_catalog ADD COLUMN {name} {ddl}")


def _row(r) -> dict[str, Any]:
    return {
        "id": r["id"], "name": r["name"], "version": r["version"],
        "source": r["source"], "author": r["author"] or "",
        "description": r["description"] or "", "status": r["status"],
        "enabled": bool(r["enabled"]), "price_cny": float(r["price_cny"] or 0),
        "access": r["access"] or "free", "license": r["license"] or "private",
        "review_status": r["review_status"] or "approved",
        "review_note": r["review_note"] or "",
        "min_tier": r["min_tier"] or "L1",
        "required_fields": _loads(r["required_fields"], []),
        "optional_fields": _loads(r["optional_fields"], []),
        "spec": _loads(r["spec"], {}),
        "backtest": _loads(r["backtest"], {}), "tn": _loads(r["tn"], {}),
        "metadata": _loads(r["metadata"], {}),
        "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


def init_schema(db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        _ensure_columns(conn)


def _upsert(conn, item: dict[str, Any]) -> None:
    review = item.get("review_status")
    if not review:
        review = "pending" if item.get("source") == "certified" else "approved"
    conn.execute(
        """INSERT INTO strategy_catalog
           (id,name,version,source,author,description,status,enabled,price_cny,access,license,
            review_status,review_note,min_tier,required_fields,optional_fields,spec,backtest,tn,metadata,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
           ON CONFLICT(id) DO UPDATE SET
             name=excluded.name, version=excluded.version, source=excluded.source,
             author=excluded.author, description=excluded.description,
             status=excluded.status, price_cny=excluded.price_cny, access=excluded.access,
             license=excluded.license, review_status=excluded.review_status,
             review_note=excluded.review_note, min_tier=excluded.min_tier,
             required_fields=excluded.required_fields, optional_fields=excluded.optional_fields,
             spec=excluded.spec, backtest=excluded.backtest, tn=excluded.tn,
             metadata=excluded.metadata, updated_at=datetime('now')""",
        (
            item["id"], item["name"], item.get("version") or "", item.get("source") or "private",
            item.get("author") or "", item.get("description") or "", item.get("status") or "available",
            1 if item.get("enabled") else 0, float(item.get("price_cny") or 0),
            item.get("access") or ("paid" if float(item.get("price_cny") or 0) > 0 else "free"),
            item.get("license") or "private",
            review, item.get("review_note") or "", item.get("min_tier") or "L1",
            json.dumps(item.get("required_fields") or [], ensure_ascii=False),
            json.dumps(item.get("optional_fields") or [], ensure_ascii=False),
            json.dumps(item.get("spec") or {}, ensure_ascii=False),
            json.dumps(item.get("backtest") or {}, ensure_ascii=False),
            json.dumps(item.get("tn") or {}, ensure_ascii=False),
            json.dumps(item.get("metadata") or {}, ensure_ascii=False),
        ),
    )
    conn.execute(
        """INSERT OR IGNORE INTO strategy_versions
           (id,strategy_id,version,spec,backtest,tn,changelog)
           VALUES (?,?,?,?,?,?,?)""",
        (_uid("ver"), item["id"], item.get("version") or "0.0.0",
         json.dumps(item.get("spec") or {}, ensure_ascii=False),
         json.dumps(item.get("backtest") or {}, ensure_ascii=False),
         json.dumps(item.get("tn") or {}, ensure_ascii=False),
         item.get("changelog") or ""),
    )


def sync(db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    added = 0
    with connect(db_path) as conn:
        mf = BUILTIN_STRATEGY_DIR / "aaagu-core" / "manifest.yaml"
        if mf.is_file():
            try:
                import yaml
                raw = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}
                _upsert(conn, {
                    "id": "aaagu-core", "name": raw.get("name") or "A股自适应交易系统",
                    "version": str(raw.get("version") or "1.0.0"), "source": "platform",
                    "author": raw.get("author") or "A股帮平台",
                    "description": raw.get("description") or "平台内置策略",
                    "status": "installed", "price_cny": 0, "access": "free",
                    "license": "platform", "review_status": "approved",
                    "min_tier": raw.get("min_data_tier") or "L1",
                    "required_fields": raw.get("required_fields") or [],
                    "optional_fields": raw.get("optional_fields") or [],
                    "spec": raw, "metadata": {"kind": "builtin"},
                })
                added += 1
            except Exception:  # noqa: BLE001
                pass
        try:
            from app.strategy.skill_compiler import SkillStore
            st = SkillStore()
            active = st.active()
            for item in st.list():
                spec_item = st.get(item["slug"]) or {}
                spec = spec_item.get("spec") or {}
                _upsert(conn, {
                    "id": item["slug"], "name": item.get("name") or item["slug"],
                    "version": str(item.get("version") or "1.0.0"), "source": "private",
                    "author": "客户", "description": "客户私有策略",
                    "status": "installed", "enabled": item["slug"] == active,
                    "price_cny": 0, "access": "free", "license": "private",
                    "review_status": "approved", "min_tier": "L1", "spec": spec,
                    "metadata": {"kind": "skill", "query": item.get("query") or ""},
                })
                added += 1
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "synced": added}


def has_entitlement(strategy_id: str, db_path: Path | None = None) -> bool:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM strategy_catalog WHERE id=?", (strategy_id,)).fetchone()
        if not r:
            return False
        if float(r["price_cny"] or 0) <= 0:
            return True
        ent = conn.execute(
            "SELECT 1 FROM strategy_entitlements WHERE strategy_id=? AND status='active' "
            "AND (expires_at='' OR expires_at > datetime('now')) LIMIT 1",
            (strategy_id,),
        ).fetchone()
        return ent is not None


def list_items(*, source: str | None = None, market: bool = False,
               db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    sql = "SELECT * FROM strategy_catalog"
    params: list[Any] = []
    where = []
    if source:
        where.append("source = ?")
        params.append(source)
    if market:
        where.append("source IN ('platform','certified')")
        where.append("review_status='approved'")
        where.append("status IN ('available','installed')")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY CASE source WHEN 'platform' THEN 0 WHEN 'certified' THEN 1 ELSE 2 END, name"
    with connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    out = [_row(r) for r in rows]
    for x in out:
        x["entitled"] = has_entitlement(x["id"], db_path)
        x["can_install"] = x["review_status"] == "approved" and (x["entitled"] or float(x["price_cny"] or 0) <= 0)
    return out


def upsert_item(item: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    if item.get("source") not in SOURCES:
        raise ValueError("source 必须是 platform/certified/private")
    if item.get("status") and item["status"] not in STATUSES:
        raise ValueError("status 必须是 available/installed/disabled/review")
    if item.get("review_status") and item["review_status"] not in REVIEW_STATES:
        raise ValueError("review_status 必须是 pending/approved/rejected")
    if not item.get("id"):
        item["id"] = _uid("strategy")
    with connect(db_path) as conn:
        _upsert(conn, item)
    return next(x for x in list_items(db_path=db_path) if x["id"] == item["id"])


def install(strategy_id: str, db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM strategy_catalog WHERE id=?", (strategy_id,)).fetchone()
        if not r:
            raise ValueError("策略不存在")
        if (r["review_status"] or "approved") != "approved":
            raise ValueError("策略尚未审核通过，不能安装")
        if float(r["price_cny"] or 0) > 0 and not has_entitlement(strategy_id, db_path):
            raise ValueError("这是付费策略，需要先购买/授权")
        conn.execute("UPDATE strategy_catalog SET status='installed', updated_at=datetime('now') WHERE id=?", (strategy_id,))
    return next(x for x in list_items(db_path=db_path) if x["id"] == strategy_id)


def _order_row(r) -> dict[str, Any]:
    return {
        "id": r["id"], "strategy_id": r["strategy_id"], "order_no": r["order_no"],
        "amount_cny": float(r["amount_cny"] or 0), "status": r["status"],
        "note": r["note"] or "", "created_at": r["created_at"],
        "paid_at": r["paid_at"] or "", "refunded_at": r["refunded_at"] or "",
    }


def list_orders(strategy_id: str = "", db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    sql = "SELECT * FROM strategy_orders"
    params: list[Any] = []
    if strategy_id:
        sql += " WHERE strategy_id=?"
        params.append(strategy_id)
    sql += " ORDER BY created_at DESC"
    with connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_order_row(r) for r in rows]


def create_order(strategy_id: str, order_no: str, note: str = "",
                 db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    order_no = (order_no or "").strip()
    if not order_no:
        raise ValueError("缺少订单号")
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM strategy_catalog WHERE id=?", (strategy_id,)).fetchone()
        if not r:
            raise ValueError("策略不存在")
        if (r["review_status"] or "approved") != "approved":
            raise ValueError("策略尚未审核通过，不能下单")
        price = float(r["price_cny"] or 0)
        if price <= 0:
            raise ValueError("免费策略不需要订单")
        oid = _uid("order")
        conn.execute(
            "INSERT INTO strategy_orders(id,strategy_id,order_no,amount_cny,status,note) "
            "VALUES (?,?,?,?, 'pending', ?)",
            (oid, strategy_id, order_no, price, note or ""),
        )
        row = conn.execute("SELECT * FROM strategy_orders WHERE id=?", (oid,)).fetchone()
    return _order_row(row)


def confirm_order(order_id: str, db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM strategy_orders WHERE id=?", (order_id,)).fetchone()
        if not r:
            raise ValueError("订单不存在")
        if r["status"] == "paid":
            return _order_row(r)
        if r["status"] != "pending":
            raise ValueError("只有待支付订单能确认")
        conn.execute(
            "UPDATE strategy_orders SET status='paid', paid_at=datetime('now') WHERE id=?",
            (order_id,),
        )
        conn.execute(
            "INSERT OR IGNORE INTO strategy_entitlements(id,strategy_id,order_id,source,status) "
            "VALUES (?,?,?,'manual_order','active')",
            (_uid("ent"), r["strategy_id"], r["order_no"]),
        )
        row = conn.execute("SELECT * FROM strategy_orders WHERE id=?", (order_id,)).fetchone()
    return _order_row(row)


def refund_order(order_id: str, db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM strategy_orders WHERE id=?", (order_id,)).fetchone()
        if not r:
            raise ValueError("订单不存在")
        if r["status"] != "paid":
            raise ValueError("只有已支付订单能退款")
        conn.execute(
            "UPDATE strategy_orders SET status='refunded', refunded_at=datetime('now') WHERE id=?",
            (order_id,),
        )
        conn.execute(
            "UPDATE strategy_entitlements SET status='refunded' WHERE strategy_id=? AND order_id=?",
            (r["strategy_id"], r["order_no"]),
        )
        row = conn.execute("SELECT * FROM strategy_orders WHERE id=?", (order_id,)).fetchone()
    return _order_row(row)


def purchase(strategy_id: str, order_id: str, db_path: Path | None = None) -> dict[str, Any]:
    """本地手工订单：创建 pending 后立即确认。真实支付网关后续替换此入口。"""
    order = create_order(strategy_id, order_id, "本地手工订单", db_path)
    order = confirm_order(order["id"], db_path)
    return {"ok": True, "strategy_id": strategy_id, "order": order, "entitled": True}


def review(strategy_id: str, action: str, note: str = "", db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    action = (action or "").strip().lower()
    if action not in {"submit", "approve", "reject"}:
        raise ValueError("action 必须是 submit/approve/reject")
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM strategy_catalog WHERE id=?", (strategy_id,)).fetchone()
        if not r:
            raise ValueError("策略不存在")
        if action == "submit":
            review_status, status = "pending", "review"
        elif action == "approve":
            review_status, status = "approved", "available"
        else:
            review_status, status = "rejected", "review"
        conn.execute(
            "UPDATE strategy_catalog SET review_status=?, review_note=?, status=?, updated_at=datetime('now') WHERE id=?",
            (review_status, note or "", status, strategy_id),
        )
        conn.execute(
            "INSERT INTO strategy_reviews(id,strategy_id,action,note) VALUES (?,?,?,?)",
            (_uid("review"), strategy_id, action, note or ""),
        )
    return next(x for x in list_items(db_path=db_path) if x["id"] == strategy_id)


def set_enabled(strategy_id: str, enabled: bool, db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM strategy_catalog WHERE id=?", (strategy_id,)).fetchone()
        if not r:
            raise ValueError("策略不存在")
        if enabled:
            if (r["review_status"] or "approved") != "approved":
                raise ValueError("策略尚未审核通过，不能启用")
            if r["source"] == "certified":
                raise ValueError("认证第三方执行引擎尚未接入，当前只能安装/查看，不能启用")
            if r["source"] not in ("platform", "private"):
                raise ValueError("该来源策略暂不支持启用")
            if not _loads(r["spec"], {}):
                raise ValueError("该策略没有可执行的声明式 spec")
            if not has_entitlement(strategy_id, db_path):
                raise ValueError("付费策略未授权，不能启用")
            conn.execute("UPDATE strategy_catalog SET enabled=0")
            conn.execute("UPDATE strategy_catalog SET enabled=1, status='installed' WHERE id=?", (strategy_id,))
            try:
                from app.strategy.skill_compiler import SkillStore
                st = SkillStore()
                if strategy_id == "aaagu-core" or st.get(strategy_id):
                    st.activate(strategy_id)
            except Exception:  # noqa: BLE001
                pass
        else:
            conn.execute("UPDATE strategy_catalog SET enabled=0, status='disabled' WHERE id=?", (strategy_id,))
    return next(x for x in list_items(db_path=db_path) if x["id"] == strategy_id)


def set_metrics(strategy_id: str, backtest: dict[str, Any] | None,
                tn: dict[str, Any] | None, db_path: Path | None = None) -> dict[str, Any]:
    """写入已核验的回测/T+N 数据；不在这里生成数字。"""
    init_schema(db_path)
    if backtest is not None and not isinstance(backtest, dict):
        raise ValueError("backtest 必须是对象")
    if tn is not None and not isinstance(tn, dict):
        raise ValueError("tn 必须是对象")
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM strategy_catalog WHERE id=?", (strategy_id,)).fetchone()
        if not r:
            raise ValueError("策略不存在")
        conn.execute(
            "UPDATE strategy_catalog SET backtest=?, tn=?, updated_at=datetime('now') WHERE id=?",
            (json.dumps(backtest or {}, ensure_ascii=False),
             json.dumps(tn or {}, ensure_ascii=False), strategy_id),
        )
        conn.execute(
            "UPDATE strategy_versions SET backtest=?, tn=? WHERE strategy_id=? AND version=?",
            (json.dumps(backtest or {}, ensure_ascii=False),
             json.dumps(tn or {}, ensure_ascii=False), strategy_id, r["version"]),
        )
    return next(x for x in list_items(db_path=db_path) if x["id"] == strategy_id)


def versions(strategy_id: str, db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM strategy_versions WHERE strategy_id=? ORDER BY created_at DESC",
            (strategy_id,),
        ).fetchall()
    return [
        {"id": r["id"], "version": r["version"],
         "backtest": _loads(r["backtest"], {}), "tn": _loads(r["tn"], {}),
         "changelog": r["changelog"] or "", "created_at": r["created_at"]}
        for r in rows
    ]


__all__ = ["sync", "list_items", "upsert_item", "install", "purchase", "review",
           "set_enabled", "versions", "has_entitlement", "init_schema"]
