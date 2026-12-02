"""金融任务与自选目标价调度器。

设计边界：
- 只在应用运行时生效；本地优先，没有云端 7x24。
- 任务幂等靠 automation_runs.run_key 唯一索引。
- 盘中价格提醒独立于任务，按最短 30 秒检查一次。
- 实时通道不调用 LLM/RAG；这里只做确定性任务。
"""
from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

from app.automation import authorization, notify, store
from app.core.trading_calendar import is_trading_day

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {
    "running": False, "started_at": "", "last_tick": "", "last_error": "",
    "ticks": 0, "runs": 0, "alerts": 0,
}
_THREAD: threading.Thread | None = None
_LAST_PRICE_CHECK = 0.0
_PRICE_CACHE: dict[str, Any] = {"at": 0.0, "rows": {}}


def _now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _task_due(task: dict[str, Any], now: datetime) -> tuple[bool, str]:
    if not task.get("enabled"):
        return False, ""
    days = str(task.get("days") or "1-5")
    weekday = now.isoweekday()
    allowed = False
    for part in days.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            if a.isdigit() and b.isdigit() and int(a) <= weekday <= int(b):
                allowed = True
        elif part.isdigit() and int(part) == weekday:
            allowed = True
    if not allowed:
        return False, ""
    hhmm = now.strftime("%H:%M")
    slots = [x.strip() for x in str(task.get("schedule") or "").split(",")]
    return (hhmm in slots, hhmm)


def _run_key(task_id: str, now: datetime) -> str:
    return f"{task_id}:{now.date().isoformat()}:{now.strftime('%H:%M')}"



def _free_spot_rows() -> list[dict[str, Any]]:
    """akshare 新浪全市场快照（L1 兜底）。约 10-15 秒，必须缓存。"""
    now = time.monotonic()
    cache = _PRICE_CACHE.get("full")
    if cache and now - float(cache.get("at") or 0) < 60:
        return cache.get("rows") or []
    try:
        import akshare as ak
        df = ak.stock_zh_a_spot()
        rows = []
        if df is not None and not df.empty:
            for _, r in df.iterrows():
                raw = str(r.get("代码") or r.get("code") or "")
                digits = "".join(ch for ch in raw if ch.isdigit())
                code = digits[-6:].zfill(6) if digits else ""
                if len(code) != 6:
                    continue
                try:
                    price = float(r.get("最新价"))
                    pct = float(r.get("涨跌幅") or 0)
                    amount = float(r.get("成交额") or 0)
                except (TypeError, ValueError):
                    continue
                if price <= 0:
                    continue
                rows.append({
                    "code": code, "name": str(r.get("名称") or ""),
                    "price": price, "pct_chg": pct, "amount": amount,
                })
        _PRICE_CACHE["full"] = {"at": now, "rows": rows}
        return rows
    except Exception:  # noqa: BLE001
        return []

def _quote_map(codes: list[str]) -> dict[str, float]:
    """免费源全市场快照；30 秒缓存。失败返回空，不阻塞。"""
    global _LAST_PRICE_CHECK
    if not codes:
        return {}
    now = time.monotonic()
    if now - float(_PRICE_CACHE.get("at") or 0) < 30 and _PRICE_CACHE.get("rows"):
        rows = _PRICE_CACHE["rows"]
        return {c: rows[c] for c in codes if c in rows}
    try:
        rows = {r["code"]: r["price"] for r in _free_spot_rows()}
        _PRICE_CACHE["at"] = now
        _PRICE_CACHE["rows"] = rows
        _LAST_PRICE_CHECK = now
        return {c: rows[c] for c in codes if c in rows}
    except Exception:  # noqa: BLE001
        return {}


def check_watch_targets(*, dry: bool = False, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now()
    targets = [t for t in store.list_targets() if t["enabled"]]
    if not targets:
        return []
    quotes = _quote_map([t["code"] for t in targets])
    fired = []
    for t in targets:
        price = quotes.get(t["code"])
        if price is None:
            continue
        target = float(t["target_price"])
        direction = t["direction"]
        hit = (direction in ("above", "cross_up") and price >= target) or (
            direction in ("below", "cross_down") and price <= target
        )
        if not hit:
            continue
        today = now.date().isoformat()
        if str(t.get("last_triggered_at") or "").startswith(today):
            continue
        title = f"{t['name'] or t['code']} 目标价提醒"
        text = (
            f"{t['code']} 现价 {price:.2f}，目标 {target:.2f}（{direction}）。"
            f"\n时间：{now.strftime('%Y-%m-%d %H:%M:%S')}"
            f"\n备注：{t.get('note') or '—'}"
        )
        results = [] if dry else notify.dispatch(None, title, text)
        if not dry:
            store.mark_target_triggered(t["id"], _now_text())
        fired.append({"target": t, "price": price, "dry": dry, "push": results})
        _STATE["alerts"] += 1
    return fired


def _latest_report() -> dict[str, Any]:
    from app.core.config import REPORT_DIR
    files = sorted(REPORT_DIR.glob("review_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return {}
    try:
        import json
        return json.loads(files[0].read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}



def _free_scan(top_n: int = 5, strategy_id: str | None = None) -> dict[str, Any]:
    """L1 免费源兜底扫描。不是策略公式，明确标记降级。"""
    raw_rows = _free_spot_rows()
    if not raw_rows:
        raise RuntimeError("免费源快照为空")
    spec = None
    strategy = strategy_id or ""
    try:
        from app.strategy.skill_compiler import SkillStore
        store = SkillStore()
        strategy = strategy or store.active()
        if strategy and strategy != "aaagu-core":
            item = store.get(strategy)
            spec = (item or {}).get("spec")
    except Exception:  # noqa: BLE001
        spec = None
    universe = (spec or {}).get("universe") or {}
    ranking = (spec or {}).get("ranking") or []
    boards = universe.get("boards") or ["main"]
    if isinstance(boards, str):
        boards = [boards]
    price_max = universe.get("price_max")
    exclude_st = universe.get("exclude_st", True)
    rows = []
    for r in raw_rows:
        code = r["code"]
        name = r["name"]
        if exclude_st and ("ST" in name.upper()):
            continue
        if price_max and r["price"] > float(price_max):
            continue
        if "all" not in boards:
            is_main = code.startswith(("60", "000", "001", "002"))
            is_gem = code.startswith("300") or code.startswith("301")
            is_star = code.startswith("688")
            is_bse = code.startswith(("8", "4", "9"))
            if ("main" in boards and not is_main) or ("gem" in boards and not is_gem) or ("star" in boards and not is_star) or ("bse" in boards and not is_bse):
                continue
        rows.append({**r, "score": r["pct_chg"] * 0.7 + min(r["amount"] / 1e8, 10.0) * 0.3})
    if ranking and rows:
        for r in rows:
            r["score"] = 0.0
        for item_rank in ranking:
            field = item_rank.get("field")
            weight = float(item_rank.get("weight") or 0)
            for r in rows:
                if field == "pct_chg":
                    r["score"] += r["pct_chg"] * weight / 100.0
                elif field == "amount_yi":
                    r["score"] += min(r["amount"] / 1e8, 100.0) * weight / 100.0
    rows.sort(key=lambda x: (-round(x["score"], 4), x["code"]))
    return {"ok": True, "source": "free_l1", "degraded": True, "strategy": strategy,
            "spec": {"slug": (spec or {}).get("slug"), "version": (spec or {}).get("version")} if spec else None,
            "note": "未配置 iFinD，使用 L1 免费快照兜底；只应用了策略的板块/价格/ST/排序子集，未执行日线公式，9:25 竞价数据可能不完整。",
            "picks": rows[:max(1, min(int(top_n or 5), 10))]}

def _execute(task: dict[str, Any], *, dry: bool, now: datetime) -> dict[str, Any]:
    typ = task.get("type")
    params = task.get("params") or {}
    channels = params.get("channels") if isinstance(params.get("channels"), list) else None
    if typ == "price_alert":
        fired = check_watch_targets(dry=dry, now=now)
        return {"ok": True, "type": typ, "fired": len(fired), "items": fired}
    if typ == "premarket_brief":
        report = _latest_report()
        text = "盘前任务已执行。"
        if report:
            text += f" 最近报告交易日：{report.get('trade_date') or '—'}；标的：{len(report.get('items') or [])} 只。"
        if not dry:
            notify.dispatch(channels, "A股帮盘前简报", text)
        return {"ok": True, "type": typ, "dry": dry, "text": text}
    if typ == "postmarket_review":
        report = _latest_report()
        text = "盘后复盘任务已执行。"
        if report:
            text += f" 最近报告：{report.get('trade_date') or '—'}；标的：{len(report.get('items') or [])} 只。"
        if not dry:
            notify.dispatch(channels, "A股帮盘后复盘", text)
        return {"ok": True, "type": typ, "dry": dry, "text": text}
    if typ in ("auction_pre_scan", "auction_score", "open_execution", "intraday_scan"):
        try:
            from app.pipeline.pick_today import pick_today
            result = pick_today(strategy=task.get("strategy_id") or None,
                               top_n=int(params.get("top_n") or 5))
        except Exception as e:  # noqa: BLE001
            try:
                result = _free_scan(int(params.get("top_n") or 5), task.get("strategy_id") or None)
                result["fallback_reason"] = f"{type(e).__name__}: {e}"
                text = f"{task['name']} 完成（L1 降级）：{len(result.get('picks') or [])} 只候选。"
                if not dry:
                    notify.dispatch(channels, "A股帮 " + task["name"], text)
                return {"ok": True, "type": typ, **result, "text": text}
            except Exception as e2:  # noqa: BLE001
                if not dry:
                    notify.dispatch(channels, "A股帮任务失败", f"{task['name']}：{type(e).__name__}: {e}；免费源：{e2}")
                return {"ok": False, "type": typ, "error": f"{type(e).__name__}: {e}；免费源：{e2}"}
        text = f"{task['name']} 完成：{len(result.get('picks') or [])} 只候选。"
        if not dry:
            notify.dispatch(channels, "A股帮 " + task["name"], text)
        return {"ok": True, "type": typ, "picks": result.get("picks") or [], "text": text}
    if typ == "news_digest":
        return {"ok": True, "type": typ, "note": "公告/新闻证据层将在 FinRAG 阶段接入"}
    return {"ok": True, "type": typ, "note": "任务模板已执行（自定义任务暂无执行器）"}


def run_task(task_id: str, *, dry: bool = False, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    task = store.get_task(task_id)
    if not task:
        raise ValueError("任务不存在")
    run_key = _run_key(task_id, now)
    if not dry:
        existing = [r for r in store.list_runs(200) if r.get("run_key") == run_key]
        if existing:
            return {"ok": True, "skipped": True, "reason": "本轮已执行", "run": existing[0]}
    try:
        output = _execute(task, dry=dry, now=now)
        status = "dry" if dry else ("ok" if output.get("ok") else "error")
        if not dry:
            record = store.record_run(task_id=task_id, run_key=run_key,
                                      scheduled_for=now.isoformat(timespec="seconds"),
                                      status=status, output=output,
                                      error=str(output.get("error") or ""))
            _STATE["runs"] += 1
            return {"ok": True, "run": record, "output": output}
        return {"ok": True, "dry": True, "output": output}
    except Exception as e:  # noqa: BLE001
        if not dry:
            store.record_run(task_id=task_id, run_key=run_key,
                             scheduled_for=now.isoformat(timespec="seconds"),
                             status="error", error=f"{type(e).__name__}: {e}")
        raise


def tick(*, now: datetime | None = None, dry: bool = False) -> dict[str, Any]:
    now = now or datetime.now()
    if not is_trading_day(now.date()):
        return {"ok": True, "skipped": "非交易日", "fired": [], "targets": []}
    fired = []
    for task in store.list_tasks():
        due, hhmm = _task_due(task, now)
        if not due:
            continue
        try:
            fired.append({"task": task["id"], "result": run_task(task["id"], dry=dry, now=now)})
        except Exception as e:  # noqa: BLE001
            fired.append({"task": task["id"], "error": f"{type(e).__name__}: {e}"})
    targets = []
    conditional = []
    if 9 * 60 + 15 <= now.hour * 60 + now.minute <= 15 * 60 + 10:
        targets = check_watch_targets(dry=dry, now=now)
        if not dry:
            try:
                from app.execution import broker as execution
                armed = [x for x in execution.list_intents(200) if x.get("conditional") and x.get("status") == "armed"]
                if armed:
                    prices = _quote_map([x["code"] for x in armed])
                    conditional = execution.tick_conditional(prices)
                try:
                    execution.refresh_open_intents()
                except Exception:  # noqa: BLE001
                    pass
            except Exception as e:  # noqa: BLE001
                _STATE["last_error"] = f"conditional: {type(e).__name__}: {e}"
    _STATE["ticks"] += 1
    _STATE["last_tick"] = now.isoformat(timespec="seconds")
    return {"ok": True, "fired": fired, "targets": targets, "conditional": conditional,
            "authorization": authorization.current()}


def _loop() -> None:
    while True:
        try:
            tick()
        except Exception as e:  # noqa: BLE001
            _STATE["last_error"] = f"{type(e).__name__}: {e}"
        time.sleep(5)


def start() -> bool:
    global _THREAD
    with _LOCK:
        if _THREAD and _THREAD.is_alive():
            return True
        _STATE["running"] = True
        _STATE["started_at"] = _now_text()
        _THREAD = threading.Thread(target=_loop, name="ashare-automation-scheduler", daemon=True)
        _THREAD.start()
        return True


def stop() -> None:
    _STATE["running"] = False


def state() -> dict[str, Any]:
    out = dict(_STATE)
    out["tasks"] = len(store.list_tasks())
    out["targets"] = len(store.list_targets())
    out["channels"] = len(store.list_channels())
    out["authorization"] = authorization.current()
    return out


__all__ = ["start", "stop", "state", "tick", "run_task", "check_watch_targets"]
