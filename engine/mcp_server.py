"""ashare-engine MCP Server（stdio，JSON-RPC 2.0）。

为什么不用官方 mcp 库：本机 pip 装不上包，且协议本身很简单。
这里手写 JSON-RPC over stdio，零依赖，DSH 的 mcp-client 可直接对接。

MCP 协议要点（stdio transport）：
- 每条消息是一行 JSON（换行分隔，不是 Content-Length 分帧）
- 方法：initialize / tools/list / tools/call
- 结果格式：{"content": [{"type": "text", "text": "..."}], "isError": false}

红线：本服务只做**确定性计算**，不调用任何 LLM。
DSH 侧拿到结构化 JSON 后，由模型负责说人话。
"""

from __future__ import annotations

import json
import sys
import traceback
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parent / "backend"
for p in (ROOT, BACKEND):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "ashare-engine", "version": "0.3.0"}


# ---------------------------------------------------------------------------
# 工具实现（延迟导入，避免启动即加载 pandas）
# ---------------------------------------------------------------------------


def _json_default(o: Any) -> Any:
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    if hasattr(o, "item"):          # numpy 标量
        return o.item()
    return str(o)


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=_json_default)


def tool_review(args: dict[str, Any]) -> dict[str, Any]:
    """生成复盘选股榜单（按当前 persona 参数计算）。"""
    from app.core.entitlement import Entitlement
    from app.pipeline.review import run_review

    strategy = str(args.get("strategy") or "aaagu-core")
    ent = Entitlement()
    chk = ent.check(strategy)
    if not chk.get("allowed"):
        return {"ok": False, "reason": chk.get("reason") or "未解锁", "entitlement": chk}

    td = args.get("trade_date")
    trade_date = date.fromisoformat(td) if td else None
    res, md_path, json_path = run_review(
        trade_date=trade_date,
        top_n=args.get("top_n"),
        strategy_slug=strategy,
    )
    if not res.ok:
        return {"ok": False, "reason": res.reason, "entitlement": ent.status()}

    ent.consume_trial(strategy)
    items = json.loads(res.ranked.to_json(orient="records", force_ascii=False)) \
        if not res.ranked.empty else []
    return {
        "ok": True,
        "trade_date": str(res.trade_date),
        "entitlement": ent.status(),
        "persona": res.persona_summary,
        "candidates": res.candidates,
        "after_persona": res.after_persona,
        "enabled_formulas": res.enabled_formulas,
        "skipped_formulas": res.skipped_formulas,
        "market": res.market,
        "data_health": {
            "tier": res.data_health.get("tier"),
            "missing": res.data_health.get("capability", {}).get("missing", []),
        },
        "top": items,
        "report_md": str(md_path),
        "report_json": str(json_path),
    }


def tool_diagnose(args: dict[str, Any]) -> dict[str, Any]:
    """个股诊断：日线结构 + 模式初判 + 止损位。"""
    from datetime import timedelta

    from app.core.config import settings
    from app.core.persona import load_persona_or_default
    from app.datasource.hub import DataHub
    from app.engine.formulas import MarketContext, build_features
    from app.engine.tradability import calc_stop_loss, check_tradable

    code = str(args.get("code", "")).strip()
    if not code:
        return {"ok": False, "reason": "缺少 code 参数"}

    persona = load_persona_or_default()
    params = persona.merged_params("aaagu-core", {"price_max": 12.0})
    hub = DataHub()
    td = date.today()
    bars = hub.daily(code, td - timedelta(days=settings.kline_lookback_days), td)
    if bars is None or bars.empty:
        return {"ok": False, "reason": f"{code} 取不到日线数据"}

    feat = build_features(code, bars, MarketContext(trade_date=td, params=params))
    if feat is None:
        return {"ok": False, "reason": f"{code} 历史数据不足 60 日，无法诊断"}

    tradable = check_tradable(feat, bars)
    mode = args.get("mode") or "default"
    stop = calc_stop_loss(feat, mode)

    signals = []
    if feat["ma_bull"]:
        signals.append("均线多头（MA5>MA10>MA20）")
    if feat["macd_water"] and feat["macd_golden"]:
        signals.append("日线 MACD 水上金叉")
    elif feat["macd_water"]:
        signals.append("日线 MACD 水上")
    if feat["lu_5d"]:
        signals.append(f"近 5 日有涨停（连板 {feat['streak']}）")
    if feat["new_high_10d"]:
        signals.append("10 日内创半年新高")
    if feat["duo_fang_pao"]:
        signals.append("多方炮形态")
    if feat["shrink_ratio"] == feat["shrink_ratio"] and feat["shrink_ratio"] < 0.34:
        signals.append(f"缩量至涨停日 {feat['shrink_ratio']:.0%}")

    risks = []
    if not tradable.ok:
        risks.append(f"不可交易：{tradable.reason}")
    if feat["close"] <= feat.get("ma10", 0):
        risks.append("已跌破 10 日线，趋势走坏")
    if not feat["macd_water"]:
        risks.append("日线 MACD 在水下，不适合做多")

    return {
        "ok": True,
        "code": code,
        "name": feat.get("name", ""),
        "close": round(float(feat["close"]), 2),
        "pct_chg": round(float(feat["pct_chg"]), 2),
        "structure": {
            "ma5": round(float(feat["ma5"]), 2) if feat["ma5"] == feat["ma5"] else None,
            "ma10": round(float(feat["ma10"]), 2) if feat["ma10"] == feat["ma10"] else None,
            "ma20": round(float(feat["ma20"]), 2) if feat["ma20"] == feat["ma20"] else None,
            "ma375": round(float(feat["ma375"]), 2) if feat["ma375"] == feat["ma375"] else None,
            "ma_bull": bool(feat["ma_bull"]),
            "macd_dif": round(float(feat["dif"]), 3),
            "macd_dea": round(float(feat["dea"]), 3),
            "macd_water": bool(feat["macd_water"]),
        },
        "signals": signals,
        "risks": risks,
        "tradable": {"ok": tradable.ok, "reason": tradable.reason},
        "stop_loss": stop,
        "suggested_mode": mode,
        "data_note": "日线级诊断（分钟级数据不可用时不做 5 分钟背离确认）",
    }


def tool_portfolio(args: dict[str, Any]) -> dict[str, Any]:
    """持仓状态 + 风险敞口 + 距止损距离。"""
    from app.core.persona import load_persona_or_default
    from app.ledger import db as ledger

    positions = ledger.open_positions()
    if not positions:
        return {"ok": True, "count": 0, "positions": [], "note": "当前无持仓"}

    persona = load_persona_or_default()
    out = []
    for p in positions:
        dist = None
        if p.get("stop_loss") and p.get("open_price"):
            dist = round((p["stop_loss"] / p["open_price"] - 1) * 100, 2)
        out.append({
            "id": p["id"], "code": p["code"], "name": p["name"],
            "open_date": p["open_date"], "open_price": p["open_price"],
            "qty": p["qty"], "stop_loss": p["stop_loss"],
            "distance_to_stop_pct": dist,
            "mode": p["mode"],
            "t1_note": "今日买入，最早次日可卖（T+1）"
                       if p["open_date"] == str(date.today()) else "",
        })

    stats = ledger.stats()
    return {
        "ok": True,
        "count": len(out),
        "positions": out,
        "stats": stats,
        "position_cap": persona.position_cap(),
        "single_cap": persona.single_position_cap(),
    }


def tool_stop_loss(args: dict[str, Any]) -> dict[str, Any]:
    """按模式给止损位。"""
    diag = tool_diagnose(args)
    if not diag.get("ok"):
        return diag
    return {
        "ok": True,
        "code": diag["code"],
        "mode": diag["suggested_mode"],
        "stop_loss": diag["stop_loss"],
        "note": "取技术位与固定百分比中更近者，且不宽于 -10%",
    }


def tool_strategy(args: dict[str, Any]) -> dict[str, Any]:
    """策略列表 / 启用 / 参数查询。"""
    from app.core.config import resolve_strategy_dir
    from app.core.entitlement import Entitlement
    from app.core.persona import load_persona_or_default
    from app.datasource.hub import DataHub
    from app.strategy.manifest import StrategyRegistry

    action = args.get("action", "list")
    reg = StrategyRegistry(resolve_strategy_dir())
    reg.scan()
    hub = DataHub()
    persona = load_persona_or_default()

    if action == "list":
        rows = []
        for slug, m in reg.manifests.items():
            try:
                cap = m.check_data(hub)
                ok, missing = True, cap.get("missing_optional", [])
            except Exception as e:  # noqa: BLE001
                ok, missing = False, [str(e)]
            rows.append({
                "id": slug, "name": m.name, "version": m.version,
                "scenarios": m.scenarios,
                "enabled": ok,
                "missing_optional": missing,
                "params": persona.merged_params(slug, m.default_params()),
                "formulas": len(reg.formulas.get(slug, {})),
            })
        return {"ok": True, "strategies": rows, "entitlement": Entitlement().status()}

    if action == "params":
        slug = args.get("strategy", "aaagu-core")
        m = reg.get(slug)
        return {
            "ok": True,
            "strategy": slug,
            "defaults": m.default_params(),
            "effective": persona.merged_params(slug, m.default_params()),
            "entitlement": Entitlement().status(),
        }

    return {"ok": False, "reason": f"未知 action: {action}"}


def tool_alert(args: dict[str, Any]) -> dict[str, Any]:
    """告警规则与历史。"""
    from app.core.persona import load_persona_or_default

    persona = load_persona_or_default()
    if args.get("action", "list") == "list":
        return {
            "ok": True,
            "rules": {
                k: {"enabled": v.enabled, "channels": list(v.channels),
                    "ma": v.ma, "time": v.time}
                for k, v in persona.alerts.items()
            },
            "quiet_hours": ["11:30-13:00", "22:00-08:00"],
        }
    return {"ok": False, "reason": "目前仅支持 list"}


def tool_skill(args: dict[str, Any]) -> dict[str, Any]:
    """策略本：列出/读取/编译/保存/启用客户的 skill.md。"""
    try:
        from app.core.config import resolve_strategy_dir
        from app.strategy.skill_compiler import SKILL_TEMPLATE, SkillStore, compile_skill
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"策略本模块不可用：{e}"}

    action = str(args.get("action") or "list").strip().lower()
    store = SkillStore()

    if action == "template":
        return {"ok": True, "text": SKILL_TEMPLATE}

    if action == "list":
        skills = [{"slug": "aaagu-core", "name": "内置策略", "builtin": True, "version": ""}]
        skills.extend([{**s, "builtin": False} for s in store.list()])
        return {"ok": True, "active": store.active(), "skills": skills}

    if action == "get":
        slug = str(args.get("slug") or "").strip().lower()
        if not slug:
            return {"ok": False, "reason": "缺少 slug"}
        custom = store.get(slug)
        if custom:
            return {"ok": True, "slug": slug, "builtin": False, "spec": custom["spec"], "text": custom["text"]}
        p = resolve_strategy_dir() / slug / "SKILL.md"
        if p.is_file():
            return {"ok": True, "slug": slug, "builtin": True, "spec": None,
                    "text": p.read_text(encoding="utf-8")}
        return {"ok": False, "reason": f"没有这个策略：{slug}"}

    if action == "compile":
        text = str(args.get("text") or "")
        if not text.strip():
            return {"ok": False, "reason": "缺少 text（skill.md 全文）"}
        return compile_skill(text)

    if action == "save":
        text = str(args.get("text") or "")
        if not text.strip():
            return {"ok": False, "reason": "缺少 text（skill.md 全文）"}
        compiled = compile_skill(text)
        if not compiled.get("ok"):
            return compiled
        if not bool(args.get("confirm")):
            return {
                "ok": True,
                "saved": False,
                "preview": compiled.get("spec"),
                "warnings": compiled.get("warnings") or [],
                "reason": "预览模式；用户确认后传 confirm=true 才会写入本机策略本",
            }
        spec = compiled["spec"]
        d = store.save(spec, text)
        activated = False
        if bool(args.get("activate", True)):
            store.activate(spec["slug"])
            activated = True
        return {
            "ok": True,
            "saved": True,
            "spec": spec,
            "warnings": compiled.get("warnings") or [],
            "dir": str(d),
            "activated": activated,
            "active": store.active(),
        }

    if action == "activate":
        slug = str(args.get("slug") or "").strip().lower()
        if not slug:
            return {"ok": False, "reason": "缺少 slug"}
        try:
            store.activate(slug)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "reason": str(e)}
        return {"ok": True, "active": store.active()}

    return {"ok": False, "reason": f"未知 action：{action}"}


def tool_release(args: dict[str, Any]) -> dict[str, Any]:
    """当前版本、发布通道、灰度 bucket、是否有更新。"""
    try:
        from app.core.release import status

        return status()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def tool_backtest(args: dict[str, Any]) -> dict[str, Any]:
    """纯本地事件驱动回测：T+1、涨跌停、费用、止损/止盈。"""
    try:
        from app.backtest.engine import run_signal_backtest
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"回测模块不可用：{e}"}

    bars = args.get("bars")
    signals = args.get("signals")
    cfg = args.get("config")
    if not isinstance(bars, list) or not bars:
        return {"ok": False, "reason": "bars 必须是非空数组"}
    if not isinstance(signals, list) or not signals:
        return {"ok": False, "reason": "signals 必须是非空数组"}
    try:
        return run_signal_backtest(bars, signals, cfg if isinstance(cfg, dict) else None)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def tool_pick_today(args: dict[str, Any]) -> dict[str, Any]:
    """快通道：按当前策略跑 iFinD 选股 → 行情 → 3–5 张可执行卡。"""
    try:
        from app.pipeline.pick_today import PickTodayError, pick_today
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"快通道模块不可用：{e}"}

    strategy = str(args.get("strategy") or "").strip() or None
    try:
        top_n = int(args.get("top_n") or 5)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "top_n 必须是数字"}
    query = args.get("query")

    from app.core.entitlement import Entitlement
    from app.strategy.skill_compiler import SkillStore

    store = SkillStore()
    resolved = strategy or store.active()
    ent = None
    if resolved == "aaagu-core":
        ent = Entitlement()
        chk = ent.check("aaagu-core")
        if not chk.get("allowed"):
            return {"ok": False, "reason": chk.get("reason") or "未解锁", "entitlement": chk}
    elif not store.get(resolved):
        return {"ok": False, "reason": f"没有这个策略：{resolved}"}

    try:
        res = pick_today(strategy=resolved, top_n=top_n, query=query)
        if res.get("ok") and ent is not None:
            ent.consume_trial("aaagu-core")
            res["entitlement"] = ent.status()
        elif ent is None:
            res["entitlement"] = {"mode": "free", "reason": "客户自己的策略免费"}
        return res
    except PickTodayError as e:
        return {"ok": False, "reason": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------------------
# iFinD MCP：动态选股 + 数据查询
#
# 这是“客户带自己的 iFinD 密钥”这条产品路线的工具入口。
# 密钥由面板「数据源」页写入 DPAPI；这里只读密文，不返回 token。
# ---------------------------------------------------------------------------


def _ifind_client():
    from app.datasource.ifind_mcp import get_client

    return get_client()


def tool_ifind_status(args: dict[str, Any]) -> dict[str, Any]:
    """查询 iFinD MCP 配置状态（不返回密钥）。"""
    try:
        st = _ifind_client().status()
        st["ok"] = True
        return st
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def tool_ifind_tools(args: dict[str, Any]) -> dict[str, Any]:
    """列出当前账号在某个 iFinD 服务下可用的工具。"""
    server = str(args.get("server_type") or "stock")
    try:
        tools = _ifind_client().list_tools(server)
        return {
            "ok": True,
            "server_type": server,
            "tools": [
                {"name": t.get("name"), "description": t.get("description", "")}
                for t in tools
            ],
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "server_type": server, "reason": f"{type(e).__name__}: {e}"}


def tool_ifind_smart_select(args: dict[str, Any]) -> dict[str, Any]:
    """iFinD 智能选股：把自然语言条件变成股票列表。"""
    query = str(args.get("query") or "").strip()
    if not query:
        return {"ok": False, "reason": "缺少 query（自然语言选股条件）"}
    try:
        res = _ifind_client().smart_select(query, str(args.get("searchtype") or "stock"))
        return {
            "ok": bool(res.get("ok")),
            "query": query,
            "result": res,
            "reason": res.get("reason", ""),
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def tool_ifind_quote(args: dict[str, Any]) -> dict[str, Any]:
    """iFinD A股实时快照 / 高频序列。"""
    symbols = str(args.get("symbols") or "").strip()
    indicators = str(args.get("indicators") or "").strip()
    data_mode = str(args.get("data_mode") or "real_time")
    if not symbols or not indicators:
        return {"ok": False, "reason": "缺少 symbols 或 indicators"}
    interval = args.get("interval")
    try:
        res = _ifind_client().quotes(symbols, indicators, data_mode, interval)
        return {
            "ok": bool(res.get("ok")),
            "symbols": symbols,
            "indicators": indicators,
            "data_mode": data_mode,
            "result": res,
            "reason": res.get("reason", ""),
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def tool_ifind_call(args: dict[str, Any]) -> dict[str, Any]:
    """高级：调用 iFinD MCP 的任意已授权工具。"""
    server = str(args.get("server_type") or "stock")
    tool = str(args.get("tool_name") or "").strip()
    params = args.get("params") or {}
    if not tool:
        return {"ok": False, "reason": "缺少 tool_name"}
    if not isinstance(params, dict):
        return {"ok": False, "reason": "params 必须是对象"}
    try:
        res = _ifind_client().call(server, tool, params)
        return {
            "ok": bool(res.get("ok")),
            "result": res,
            "reason": res.get("reason", ""),
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------------------
# 工具注册表
# ---------------------------------------------------------------------------


def _automation_modules():
    """延迟导入自动化模块；MCP 不可用时返回明确原因。"""
    try:
        from app.automation import authorization, notify, scheduler, store  # type: ignore
        store.init_schema()
        return store, scheduler, notify, authorization, ""
    except Exception as e:  # noqa: BLE001
        return None, None, None, None, f"{type(e).__name__}: {e}"


def tool_automation(args: dict[str, Any]) -> dict[str, Any]:
    store, sched, notify_mod, auth, err = _automation_modules()
    if store is None:
        return {"ok": False, "reason": err}
    action = str(args.get("action") or "list")
    if action == "list":
        return {"ok": True, "tasks": store.list_tasks(), "runs": store.list_runs(20),
                "authorization": auth.current()}
    if action == "create":
        task = args.get("task")
        if not isinstance(task, dict):
            return {"ok": False, "reason": "task 必须是对象"}
        try:
            return {"ok": True, "task": store.upsert_task(task)}
        except ValueError as e:
            return {"ok": False, "reason": str(e)}
    if action == "run":
        task_id = str(args.get("task_id") or "")
        if not task_id:
            return {"ok": False, "reason": "缺少 task_id"}
        dry = not bool(args.get("confirm"))
        try:
            return {"ok": True, "result": sched.run_task(task_id, dry=dry)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "reason": f"{type(e).__name__}: {e}"}
    if action == "delete":
        if not args.get("confirm"):
            return {"ok": False, "reason": "删除任务需要 confirm=true"}
        store.delete_task(str(args.get("task_id") or ""))
        return {"ok": True}
    return {"ok": False, "reason": f"未知 action：{action}"}


def tool_watch(args: dict[str, Any]) -> dict[str, Any]:
    store, sched, notify_mod, auth, err = _automation_modules()
    if store is None:
        return {"ok": False, "reason": err}
    action = str(args.get("action") or "list")
    if action == "list":
        return {"ok": True, "targets": store.list_targets()}
    if action == "add":
        try:
            return {"ok": True, "target": store.upsert_target(args.get("target") or {})}
        except ValueError as e:
            return {"ok": False, "reason": str(e)}
    if action == "delete":
        if not args.get("confirm"):
            return {"ok": False, "reason": "删除目标价需要 confirm=true"}
        store.delete_target(str(args.get("target_id") or ""))
        return {"ok": True}
    return {"ok": False, "reason": f"未知 action：{action}"}


def tool_notify(args: dict[str, Any]) -> dict[str, Any]:
    store, sched, notify_mod, auth, err = _automation_modules()
    if store is None:
        return {"ok": False, "reason": err}
    action = str(args.get("action") or "list")
    if action == "list":
        return {"ok": True, "channels": store.list_channels()}
    if action == "add":
        try:
            return {"ok": True, "channel": store.upsert_channel(args.get("channel") or {})}
        except ValueError as e:
            return {"ok": False, "reason": str(e)}
    if action == "test":
        try:
            return {"ok": True, "result": notify_mod.test(str(args.get("channel_id") or ""))}
        except ValueError as e:
            return {"ok": False, "reason": str(e)}
    if action == "delete":
        if not args.get("confirm"):
            return {"ok": False, "reason": "删除推送通道需要 confirm=true"}
        store.delete_channel(str(args.get("channel_id") or ""))
        return {"ok": True}
    return {"ok": False, "reason": f"未知 action：{action}"}


def tool_authorization(args: dict[str, Any]) -> dict[str, Any]:
    store, sched, notify_mod, auth, err = _automation_modules()
    if auth is None:
        return {"ok": False, "reason": err}
    action = str(args.get("action") or "get")
    if action == "get":
        return {"ok": True, "authorization": auth.current()}
    if action == "set":
        if not args.get("confirm"):
            return {"ok": False, "reason": "修改授权等级需要 confirm=true"}
        try:
            return {"ok": True, "authorization": auth.set_level(str(args.get("level") or "A0"))}
        except ValueError as e:
            return {"ok": False, "reason": str(e)}
    return {"ok": False, "reason": f"未知 action：{action}"}


def _finrag_store():
    try:
        backend = Path(__file__).resolve().parents[1] / "backend"
        if str(backend) not in sys.path:
            sys.path.insert(0, str(backend))
        from app.finrag import store  # type: ignore
        store.init_schema()
        return store, ""
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


def tool_finrag(args: dict[str, Any]) -> dict[str, Any]:
    """金融证据库：search/ingest/list/delete/stats。检索结果必须带引用。"""
    store, err = _finrag_store()
    if store is None:
        return {"ok": False, "reason": err}
    action = str(args.get("action") or "search")
    try:
        if action == "search":
            return store.search(
                str(args.get("q") or ""),
                code=str(args.get("code") or ""),
                limit=int(args.get("limit") or 8),
                as_of=str(args.get("as_of") or ""),
            )
        if action == "context":
            return store.evidence_context(
                str(args.get("q") or ""), code=str(args.get("code") or ""),
                as_of=str(args.get("as_of") or ""), limit=int(args.get("limit") or 5),
            )
        if action == "ingest":
            return {"ok": True, "doc": store.ingest({
                "title": str(args.get("title") or ""),
                "content": str(args.get("content") or ""),
                "code": str(args.get("code") or ""),
                "doc_type": str(args.get("doc_type") or "announcement"),
                "source": str(args.get("source") or ""),
                "source_tier": str(args.get("source_tier") or "unknown"),
                "url": str(args.get("url") or ""),
                "published_at": str(args.get("published_at") or ""),
                "effective_at": str(args.get("effective_at") or ""),
                "claims": args.get("claims") or [],
            })}
        if action == "ingest_url":
            return {"ok": True, "doc": store.ingest_url(
                str(args.get("url") or ""), str(args.get("code") or ""),
                str(args.get("source_tier") or "media"), str(args.get("title") or ""),
                str(args.get("doc_type") or "news"), str(args.get("published_at") or ""),
                str(args.get("effective_at") or ""),
            )}
        if action == "list":
            return {"ok": True, "docs": store.list_docs(str(args.get("code") or ""), int(args.get("limit") or 30))}
        if action == "delete":
            if not args.get("confirm"):
                return {"ok": False, "reason": "删除证据需要 confirm=true"}
            return {"ok": True, **store.delete_doc(str(args.get("doc_id") or ""))}
        if action == "stats":
            return {"ok": True, "stats": store.stats()}
        return {"ok": False, "reason": f"未知 action：{action}"}
    except ValueError as e:
        return {"ok": False, "reason": str(e)}


TOOLS: list[dict[str, Any]] = [
    {
        "name": "ashare_review",
        "description": "生成指定交易日的复盘选股榜单，按当前个人档案(persona)的参数计算。"
                       "返回结构化榜单、数据健康度、启用的公式。所有数字由代码计算，勿自行推算。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "trade_date": {"type": "string", "description": "YYYY-MM-DD，默认今天"},
                "top_n": {"type": "integer", "description": "返回条数，默认 20"},
                "strategy": {"type": "string", "description": "策略 id，默认 aaagu-core"},
            },
        },
        "handler": tool_review,
    },
    {
        "name": "ashare_diagnose",
        "description": "个股诊断：多周期结构、模式初判、止损位、可交易性。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "6 位股票代码"},
                "mode": {"type": "string", "description": "止损模式，如 龙头低吸/弹跳模式"},
            },
            "required": ["code"],
        },
        "handler": tool_diagnose,
    },
    {
        "name": "ashare_portfolio",
        "description": "查询持仓状态、距止损距离、T+1 提示与长期统计。",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_portfolio,
    },
    {
        "name": "ashare_stop_loss",
        "description": "按模式计算止损位。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "mode": {"type": "string"},
            },
            "required": ["code"],
        },
        "handler": tool_stop_loss,
    },
    {
        "name": "ashare_strategy",
        "description": "策略列表与参数查询（含数据能力校验结果）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "params"], "default": "list"},
                "strategy": {"type": "string"},
            },
        },
        "handler": tool_strategy,
    },
    {
        "name": "ashare_alert",
        "description": "告警规则列表与静默时段。",
        "inputSchema": {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": ["list"], "default": "list"}},
        },
        "handler": tool_alert,
    },
    {
        "name": "ashare_release",
        "description": "当前版本、发布通道（stable/beta/canary）、灰度 bucket、是否符合升级条件；不下载更新。",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_release,
    },
    {
        "name": "ashare_backtest",
        "description": "纯本地事件驱动回测：输入 bars + 买入信号日期，计入 T+1、涨跌停/停牌、佣金印花税、止损/止盈/最大持有；返回逐笔交易、权益曲线和指标。不取数据、不构成投资建议。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bars": {"type": "array", "description": "[{date, open, high, low, close, pre_close?, limit_up?, limit_down?, suspended?}]"},
                "signals": {"type": "array", "description": "买入信号日期数组，或 [{date}]"},
                "config": {"type": "object", "description": "initial_cash / position_pct / stop_loss_pct / take_profit_pct / max_hold_days"},
            },
            "required": ["bars", "signals"],
        },
        "handler": tool_backtest,
    },
    {
        "name": "ashare_skill",
        "description": "策略本：list/get/template/compile/save/activate 客户的 skill.md。compile 只预览不落盘；save 必须先预览，用户确认后传 confirm=true。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "get", "template", "compile", "save", "activate"], "default": "list"},
                "slug": {"type": "string"},
                "text": {"type": "string", "description": "skill.md 全文"},
                "claims": {"type": "array", "description": "可选 claim 列表：key/value/unit/period；用于多来源冲突检测"},
                "confirm": {"type": "boolean", "default": False},
                "activate": {"type": "boolean", "default": True},
            },
        },
        "handler": tool_skill,
    },
    {
        "name": "ashare_pick_today",
        "description": "一句话荐股：按当前策略调用 iFinD 智能选股 + 实时行情 + 快评分，返回 3–5 张可执行卡（现价/买入区间/止损/仓位/理由）。只调这一个工具，不要连续调多个工具。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "strategy": {"type": "string", "description": "不填则用当前启用的策略"},
                "top_n": {"type": "integer", "default": 5},
                "query": {"type": "string", "description": "可选：覆盖默认 iFinD 选股条件"},
            },
        },
        "handler": tool_pick_today,
    },
    {
        "name": "ashare_ifind_status",
        "description": "查询 iFinD MCP 是否已配置、绑定的 agent 名称与尾号；不返回完整密钥。",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_ifind_status,
    },
    {
        "name": "ashare_ifind_tools",
        "description": "列出当前 iFinD 账号在某个服务下可用的工具（stock/fund/edb/news/bond/global_stock/index/future/enterprise/law）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "server_type": {"type": "string", "default": "stock"},
            },
        },
        "handler": tool_ifind_tools,
    },
    {
        "name": "ashare_ifind_smart_select",
        "description": "iFinD 智能选股：用自然语言条件筛选 A 股，返回股票列表。等价于策略本的动态选股。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "自然语言选股条件，例如：今日涨幅大于5%且市值小于100亿"},
                "searchtype": {"type": "string", "default": "stock"},
            },
            "required": ["query"],
        },
        "handler": tool_ifind_smart_select,
    },
    {
        "name": "ashare_ifind_quote",
        "description": "iFinD A股实时快照或高频序列；单次最多 10 个标的、10 个指标。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {"type": "string", "description": "逗号分隔，最多 10 个，如 600519.SH,000001.SZ"},
                "indicators": {"type": "string", "description": "逗号分隔，最多 10 个，如 最新价,涨跌幅,成交量"},
                "data_mode": {"type": "string", "enum": ["real_time", "highfreq"], "default": "real_time"},
                "interval": {"type": "integer", "enum": [1, 3, 5, 10, 15, 30, 60]},
            },
            "required": ["symbols", "indicators"],
        },
        "handler": tool_ifind_quote,
    },
    {
        "name": "ashare_ifind_call",
        "description": "高级：调用 iFinD MCP 的任意已授权工具；先用 ashare_ifind_tools 查工具名和参数。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "server_type": {"type": "string", "default": "stock"},
                "tool_name": {"type": "string"},
                "params": {"type": "object", "description": "工具参数对象"},
            },
            "required": ["tool_name"],
        },
        "handler": tool_ifind_call,
    },
    {
        "name": "ashare_automation",
        "description": "金融自动化任务：list/create/run/delete。run 默认 dry-run；真正执行必须 confirm=true。任务类型：premarket_brief/auction_pre_scan/auction_score/open_execution/intraday_scan/postmarket_review/price_alert/news_digest/custom。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "create", "run", "delete"], "default": "list"},
                "task": {"type": "object", "description": "create 时的任务对象：name/type/schedule/days/strategy_id/params"},
                "task_id": {"type": "string"},
                "confirm": {"type": "boolean", "default": False},
            },
        },
        "handler": tool_automation,
    },
    {
        "name": "ashare_watch",
        "description": "自选目标价：list/add/delete。盘中触达目标价后按用户配置通道推送；同一目标价每天只触发一次。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "add", "delete"], "default": "list"},
                "target": {"type": "object", "description": "add 时的目标：code/name/target_price/direction(above|below|cross_up|cross_down)/note"},
                "target_id": {"type": "string"},
                "confirm": {"type": "boolean", "default": False},
            },
        },
        "handler": tool_watch,
    },
    {
        "name": "ashare_notify",
        "description": "用户自定义推送通道：list/add/test/delete。支持 feishu/wecom/qq/serverchan/pushplus/system；配置加密落本机。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "add", "test", "delete"], "default": "list"},
                "channel": {"type": "object", "description": "add 时的通道：kind/name/config"},
                "channel_id": {"type": "string"},
                "confirm": {"type": "boolean", "default": False},
            },
        },
        "handler": tool_notify,
    },
    {
        "name": "ashare_authorization",
        "description": "自动交易授权等级 A0–A4：get/set。set 必须 confirm=true；默认 A0，策略不能自行提权。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "set"], "default": "get"},
                "level": {"type": "string", "enum": ["A0", "A1", "A2", "A3", "A4"]},
                "confirm": {"type": "boolean", "default": False},
            },
        },
        "handler": tool_authorization,
    },
    {
        "name": "ashare_finrag",
        "description": "金融证据库 FinRAG：search/ingest/list/delete/stats。检索公告/新闻/政策文本，返回标题、来源等级、时间、URL、chunk 引用。所有结论必须带 citation，不得把摘录当实时行情。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["search", "context", "ingest", "ingest_url", "list", "delete", "stats"], "default": "search"},
                "q": {"type": "string", "description": "检索关键词"},
                "code": {"type": "string", "description": "6 位股票代码，可空"},
                "as_of": {"type": "string", "description": "YYYY-MM-DD，只用该日期前已生效/发布的证据"},
                "limit": {"type": "integer", "default": 8},
                "title": {"type": "string"},
                "content": {"type": "string"},
                "doc_type": {"type": "string", "enum": ["announcement", "news", "policy", "research", "filing", "other"]},
                "source": {"type": "string"},
                "source_tier": {"type": "string", "enum": ["official", "exchange", "broker", "media", "social", "unknown"]},
                "url": {"type": "string"},
                "published_at": {"type": "string"},
                "effective_at": {"type": "string"},
                "doc_id": {"type": "string"},
                "confirm": {"type": "boolean", "default": False},
            },
        },
        "handler": tool_finrag,
    },
]

HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    t["name"]: t["handler"] for t in TOOLS
}


# ---------------------------------------------------------------------------
# JSON-RPC 分发
# ---------------------------------------------------------------------------


def _ok(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _err(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle(req: dict[str, Any]) -> dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    if method == "initialize":
        return _ok(req_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        })

    if method in ("notifications/initialized", "initialized"):
        return None   # 通知无响应

    if method == "ping":
        return _ok(req_id, {})

    if method == "tools/list":
        return _ok(req_id, {
            "tools": [
                {"name": t["name"], "description": t["description"],
                 "inputSchema": t["inputSchema"]}
                for t in TOOLS
            ]
        })

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        handler = HANDLERS.get(name)
        if handler is None:
            return _err(req_id, -32602, f"未知工具: {name}")
        try:
            result = handler(args)
            return _ok(req_id, {
                "content": [{"type": "text", "text": _dump(result)}],
                "isError": not bool(result.get("ok", True)),
            })
        except Exception as e:  # noqa: BLE001
            tb = traceback.format_exc(limit=3)
            return _ok(req_id, {
                "content": [{"type": "text",
                             "text": _dump({"ok": False, "reason": f"{type(e).__name__}: {e}",
                                            "trace": tb})}],
                "isError": True,
            })

    return _err(req_id, -32601, f"未知方法: {method}")


def serve() -> None:
    """stdio 主循环：一行一条 JSON。"""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            sys.stdout.write(_dump(_err(None, -32700, "JSON 解析失败")) + "\n")
            sys.stdout.flush()
            continue

        # 批量请求
        if isinstance(req, list):
            resp = [r for r in (handle(x) for x in req) if r is not None]
            if resp:
                sys.stdout.write(_dump(resp) + "\n")
        else:
            resp = handle(req)
            if resp is not None:
                sys.stdout.write(_dump(resp) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    serve()
