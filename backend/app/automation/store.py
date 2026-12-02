"""金融自动化任务、自选目标价、推送通道与授权存储。

全部落本地 SQLite（复用 ledger.db）；单客户、本地优先。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from app.ledger.db import connect
from app.core.secure_json import decrypt_json, encrypt_json

SCHEMA = """
CREATE TABLE IF NOT EXISTS automation_tasks (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  type TEXT NOT NULL,
  schedule TEXT NOT NULL,
  days TEXT DEFAULT '1-5',
  timezone TEXT DEFAULT 'Asia/Shanghai',
  strategy_id TEXT DEFAULT '',
  params TEXT DEFAULT '{}',
  enabled INTEGER DEFAULT 1,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS automation_runs (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  run_key TEXT UNIQUE,
  scheduled_for TEXT,
  started_at TEXT,
  finished_at TEXT,
  status TEXT NOT NULL,
  output TEXT DEFAULT '{}',
  error TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_runs_task ON automation_runs(task_id, id DESC);

CREATE TABLE IF NOT EXISTS watch_targets (
  id TEXT PRIMARY KEY,
  code TEXT NOT NULL,
  name TEXT DEFAULT '',
  target_price REAL NOT NULL,
  direction TEXT NOT NULL DEFAULT 'above',
  note TEXT DEFAULT '',
  enabled INTEGER DEFAULT 1,
  last_triggered_at TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS push_channels (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  config TEXT DEFAULT '{}',
  enabled INTEGER DEFAULT 1,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS authorization (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  level TEXT NOT NULL DEFAULT 'A0',
  updated_at TEXT DEFAULT (datetime('now'))
);
"""

TASK_TYPES = {
    "premarket_brief", "auction_pre_scan", "auction_score", "open_execution",
    "intraday_scan", "postmarket_review", "price_alert", "news_digest", "custom",
}
DIRECTIONS = {"above", "below", "cross_up", "cross_down"}
CHANNEL_KINDS = {"system", "feishu", "wecom", "qq", "serverchan", "pushplus"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _uid(prefix: str) -> str:
    return prefix + "_" + uuid.uuid4().hex[:12]


def init_schema(db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT OR IGNORE INTO authorization(id, level) VALUES (1, 'A0')"
        )
        count = conn.execute("SELECT COUNT(*) AS n FROM automation_tasks").fetchone()["n"]
        if not count:
            for name, typ, schedule in (
                ("盘前简报", "premarket_brief", "08:30"),
                ("09:25 集合竞价打分", "auction_score", "09:25"),
                ("盘后复盘", "postmarket_review", "15:05"),
            ):
                conn.execute(
                    "INSERT INTO automation_tasks(id,name,type,schedule,days,params) "
                    "VALUES (?,?,?,?,?,?)",
                    (_uid("task"), name, typ, schedule, "1-5", "{}"),
                )


def _json(raw: str | None, default: Any) -> Any:
    try:
        return json.loads(raw or "")
    except (TypeError, json.JSONDecodeError):
        return default


def _task_row(r) -> dict[str, Any]:
    return {
        "id": r["id"],
        "name": r["name"],
        "type": r["type"],
        "schedule": r["schedule"],
        "days": r["days"],
        "timezone": r["timezone"],
        "strategy_id": r["strategy_id"] or "",
        "params": _json(r["params"], {}),
        "enabled": bool(r["enabled"]),
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def list_tasks(db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM automation_tasks ORDER BY type, schedule").fetchall()
    return [_task_row(r) for r in rows]


def get_task(task_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT * FROM automation_tasks WHERE id=?", (task_id,)).fetchone()
    return _task_row(r) if r else None


def upsert_task(payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    task_id = str(payload.get("id") or "").strip() or _uid("task")
    name = str(payload.get("name") or "").strip()
    typ = str(payload.get("type") or "").strip()
    schedule = str(payload.get("schedule") or "").strip()
    if not name:
        raise ValueError("任务名称不能为空")
    if typ not in TASK_TYPES:
        raise ValueError(f"未知任务类型：{typ}")
    if not _valid_schedule(schedule):
        raise ValueError("schedule 必须是 HH:MM 或逗号分隔的 HH:MM 列表")
    days = str(payload.get("days") or "1-5").strip()
    if not _valid_days(days):
        raise ValueError("days 必须是 1-7 或区间，例如 1-5")
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        raise ValueError("params 必须是对象")
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO automation_tasks
               (id,name,type,schedule,days,timezone,strategy_id,params,enabled,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,datetime('now'))
               ON CONFLICT(id) DO UPDATE SET
                 name=excluded.name, type=excluded.type, schedule=excluded.schedule,
                 days=excluded.days, timezone=excluded.timezone, strategy_id=excluded.strategy_id,
                 params=excluded.params, enabled=excluded.enabled, updated_at=datetime('now')""",
            (task_id, name, typ, schedule, days, str(payload.get("timezone") or "Asia/Shanghai"),
             str(payload.get("strategy_id") or ""), json.dumps(params, ensure_ascii=False),
             1 if payload.get("enabled", True) else 0),
        )
    return get_task(task_id, db_path)  # type: ignore[return-value]


def delete_task(task_id: str, db_path: Path | None = None) -> None:
    init_schema(db_path)
    with connect(db_path) as conn:
        conn.execute("DELETE FROM automation_tasks WHERE id=?", (task_id,))


def record_run(
    *, task_id: str, run_key: str, scheduled_for: str, status: str,
    output: dict[str, Any] | None = None, error: str = "", db_path: Path | None = None,
) -> dict[str, Any]:
    init_schema(db_path)
    rid = _uid("run")
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO automation_runs
               (id,task_id,run_key,scheduled_for,started_at,finished_at,status,output,error)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (rid, task_id, run_key, scheduled_for, _now(), _now(), status,
             json.dumps(output or {}, ensure_ascii=False), error),
        )
    return {"id": rid, "task_id": task_id, "status": status, "error": error}


def list_runs(limit: int = 50, db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM automation_runs ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 200)),)
        ).fetchall()
    out = []
    for r in rows:
        out.append({
            "id": r["id"], "task_id": r["task_id"], "run_key": r["run_key"],
            "scheduled_for": r["scheduled_for"], "started_at": r["started_at"],
            "finished_at": r["finished_at"], "status": r["status"],
            "output": _json(r["output"], {}), "error": r["error"] or "",
        })
    return out


def _target_row(r) -> dict[str, Any]:
    return {
        "id": r["id"], "code": r["code"], "name": r["name"] or "",
        "target_price": float(r["target_price"]), "direction": r["direction"],
        "note": r["note"] or "", "enabled": bool(r["enabled"]),
        "last_triggered_at": r["last_triggered_at"] or "",
        "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


def list_targets(db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM watch_targets ORDER BY code, target_price").fetchall()
    return [_target_row(r) for r in rows]


def upsert_target(payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    code = str(payload.get("code") or "").strip()
    if not (len(code) == 6 and code.isdigit()):
        raise ValueError("股票代码必须是 6 位数字")
    try:
        price = float(payload.get("target_price"))
    except (TypeError, ValueError):
        raise ValueError("目标价必须是数字") from None
    if price <= 0:
        raise ValueError("目标价必须大于 0")
    direction = str(payload.get("direction") or "above")
    if direction not in DIRECTIONS:
        raise ValueError("direction 必须是 above/below/cross_up/cross_down")
    tid = str(payload.get("id") or "").strip() or _uid("watch")
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO watch_targets
               (id,code,name,target_price,direction,note,enabled,updated_at)
               VALUES (?,?,?,?,?,?,?,datetime('now'))
               ON CONFLICT(id) DO UPDATE SET
                 code=excluded.code, name=excluded.name, target_price=excluded.target_price,
                 direction=excluded.direction, note=excluded.note, enabled=excluded.enabled,
                 updated_at=datetime('now')""",
            (tid, code.zfill(6), str(payload.get("name") or ""), price, direction,
             str(payload.get("note") or ""), 1 if payload.get("enabled", True) else 0),
        )
        r = conn.execute("SELECT * FROM watch_targets WHERE id=?", (tid,)).fetchone()
    return _target_row(r)


def delete_target(target_id: str, db_path: Path | None = None) -> None:
    init_schema(db_path)
    with connect(db_path) as conn:
        conn.execute("DELETE FROM watch_targets WHERE id=?", (target_id,))


def mark_target_triggered(target_id: str, when: str, db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE watch_targets SET last_triggered_at=?, updated_at=datetime('now') WHERE id=?",
            (when, target_id),
        )


def _channel_row(r) -> dict[str, Any]:
    return {
        "id": r["id"], "kind": r["kind"], "name": r["name"],
        "config": decrypt_json(r["config"] or "{}"), "enabled": bool(r["enabled"]),
        "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


def list_channels(db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM push_channels ORDER BY kind, name").fetchall()
    return [_channel_row(r) for r in rows]


def upsert_channel(payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    kind = str(payload.get("kind") or "").strip()
    if kind not in CHANNEL_KINDS:
        raise ValueError(f"未知推送通道：{kind}")
    name = str(payload.get("name") or kind).strip()
    config = payload.get("config") or {}
    if not isinstance(config, dict):
        raise ValueError("config 必须是对象")
    cid = str(payload.get("id") or "").strip() or _uid("push")
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO push_channels(id,kind,name,config,enabled,updated_at)
               VALUES (?,?,?,?,?,datetime('now'))
               ON CONFLICT(id) DO UPDATE SET
                 kind=excluded.kind, name=excluded.name, config=excluded.config,
                 enabled=excluded.enabled, updated_at=datetime('now')""",
            (cid, kind, name, encrypt_json(config),
             1 if payload.get("enabled", True) else 0),
        )
        r = conn.execute("SELECT * FROM push_channels WHERE id=?", (cid,)).fetchone()
    return _channel_row(r)


def delete_channel(cid: str, db_path: Path | None = None) -> None:
    init_schema(db_path)
    with connect(db_path) as conn:
        conn.execute("DELETE FROM push_channels WHERE id=?", (cid,))


def get_authorization(db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        r = conn.execute("SELECT level, updated_at FROM authorization WHERE id=1").fetchone()
    return {"level": r["level"] if r else "A0", "updated_at": r["updated_at"] if r else ""}


def set_authorization(level: str, db_path: Path | None = None) -> dict[str, Any]:
    if level not in {"A0", "A1", "A2", "A3", "A4"}:
        raise ValueError("授权等级必须是 A0–A4")
    init_schema(db_path)
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO authorization(id,level,updated_at) VALUES (1,?,datetime('now')) "
            "ON CONFLICT(id) DO UPDATE SET level=excluded.level, updated_at=datetime('now')",
            (level,),
        )
    return get_authorization(db_path)


def _valid_schedule(raw: str) -> bool:
    for part in raw.split(","):
        bit = part.strip()
        if len(bit) != 5 or bit[2] != ":":
            return False
        hh, mm = bit[:2], bit[3:]
        if not (hh.isdigit() and mm.isdigit()):
            return False
        if not (0 <= int(hh) <= 23 and 0 <= int(mm) <= 59):
            return False
    return bool(raw.strip())


def _valid_days(raw: str) -> bool:
    for part in raw.split(","):
        bit = part.strip()
        if "-" in bit:
            a, b = bit.split("-", 1)
            if not (a.isdigit() and b.isdigit() and 1 <= int(a) <= int(b) <= 7):
                return False
        elif not (bit.isdigit() and 1 <= int(bit) <= 7):
            return False
    return bool(raw.strip())


__all__ = [
    "TASK_TYPES", "DIRECTIONS", "CHANNEL_KINDS", "init_schema",
    "list_tasks", "get_task", "upsert_task", "delete_task",
    "record_run", "list_runs", "list_targets", "upsert_target",
    "delete_target", "mark_target_triggered", "list_channels",
    "upsert_channel", "delete_channel", "get_authorization", "set_authorization",
]
