#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A股帮面板的本地数据服务（读 + 写）。

为什么要单独起一个 HTTP 服务，而不是让界面直接读文件：
  DSH 的 client-ui 插件跑在浏览器里，**读不了本机文件**；而引擎是 stdio 的
  MCP 服务，只有对话里的模型能调。面板要展示榜单、要能改持仓，就必须有一条
  浏览器能走的通道。

为什么写操作也放在这里，而不是只做只读看板：
  持仓的增删查改是这个工具的核心动作之一。让用户「去对话里说一句」才能平仓，
  是产品上的偷懒。所以这里同时是账本的 HTTP 门面 —— 但业务逻辑一行都不重复，
  全部调用 backend/app/ledger/db.py，和对话里模型用的那套是同一份代码。

四条设计约束：
  1. **只监听回环。** 不绑 0.0.0.0，局域网里的其他机器连不上。
  2. **写操作有来源校验。** 见 `_check_write_origin`：Host 必须是回环（防 DNS
     rebinding）、Origin 必须是本地页面、且必须带自定义头（强制预检，让普通
     网页的 form POST 打不进来）。这是本机单用户工具能给出的诚实边界。
  3. **不引入第三方依赖。** 只用标准库 —— 用户机器上没装 Flask，
     而这个服务要随应用一起起来，装不上就等于面板打不开。
  4. **不崩。** 报告缺失、JSON 损坏、SQL 报错，一律返回结构化错误而不是 500，
     界面上显示「还没有数据」比一个白屏有用。

用法：
  python engine/panel_server.py                  # 默认 8765
  python engine/panel_server.py --port 0         # 让系统分配，端口写进文件
  python engine/panel_server.py --once           # 起一次、打印摘要、退出（自检）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import traceback
import uuid
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.stdout.reconfigure(encoding="utf-8")

DATA_DIR = Path(os.environ.get("ASHARE_DATA_DIR") or (Path(os.environ["LOCALAPPDATA"]) / "AShareBang"))
REPORT_DIR = DATA_DIR / "reports"
PORT_FILE = DATA_DIR / "panel.port"
BOOT_LOG = DATA_DIR / "client-boot.log"
DEFAULT_PORT = 8765
# 本进程的启动时刻。跟 pid 一起进 /api/health，用来识别残留的旧服务。
STARTED_AT = datetime.now().isoformat(timespec="seconds")
REPORT_RE = re.compile(r"^review_(\d{8})\.json$")
_QUOTE_CACHE: dict[str, tuple[float, float | None, str]] = {}
_QUOTE_LOCK = threading.Lock()

# 面板只展示这些字段。原始报告有 20 多个字段，全发过去既浪费也让前端难维护；
# 这里显式挑出来，等于给前后端定了个契约 —— 报告加字段不会自动漏到界面上。
ITEM_FIELDS = [
    "rank", "code", "name", "close", "pct_chg", "stars", "score", "score_basis",
    "final_score", "personal_boost", "personal_reasons", "hit_formulas",
    "hit_count", "mode", "stop_loss", "sector", "ma5", "ma10", "amount",
    "concentration_flag",
]

# ---------------------------------------------------------------------------
# 账本层：复用 backend 里的同一份实现
#
# 找不到就降级成只读 —— 面板打不开比面板只能看要糟得多。
# ---------------------------------------------------------------------------
BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
_ledger = None
_ledger_err = ""
try:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from app.ledger import db as _ledger  # type: ignore
except Exception as e:  # noqa: BLE001
    _ledger_err = f"{type(e).__name__}: {e}"


def ledger_ready() -> tuple[bool, str]:
    if _ledger is not None:
        return True, ""
    return False, _ledger_err or f"找不到账本模块（{BACKEND_DIR}）"


# ---------------------------------------------------------------------------
# 读：复盘报告
# ---------------------------------------------------------------------------


def latest_report() -> tuple[Path | None, str]:
    """找最新一份复盘报告。返回 (路径, 交易日)。"""
    if not REPORT_DIR.is_dir():
        return None, ""
    best: tuple[str, Path] | None = None
    for p in REPORT_DIR.iterdir():
        m = REPORT_RE.match(p.name)
        if m and p.is_file():
            if best is None or m.group(1) > best[0]:
                best = (m.group(1), p)
    if best is None:
        return None, ""
    day = best[0]
    return best[1], f"{day[:4]}-{day[4:6]}-{day[6:]}"


def read_json(path: Path) -> tuple[dict | None, str]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), ""
    except FileNotFoundError:
        return None, "报告文件不见了"
    except json.JSONDecodeError as e:
        return None, f"报告 JSON 损坏：{e}"
    except OSError as e:
        return None, f"读取失败：{e}"


def _board_dispositions(trade_date: str) -> dict[str, str]:
    if not trade_date:
        return {}
    try:
        ok, _ = ledger_ready()
        if not ok:
            return {}
        with _ledger.connect() as conn:
            rows = conn.execute(
                "SELECT code, disposition FROM recommendations WHERE trade_date=? AND disposition<>'pending'",
                (trade_date,),
            ).fetchall()
        return {str(r["code"]): str(r["disposition"]) for r in rows}
    except Exception:  # noqa: BLE001
        return {}


def build_board() -> dict:
    path, trade_date = latest_report()
    if path is None:
        return {
            "ok": False,
            "reason": "还没有复盘报告。在对话里让我跑一次「今日复盘」，或点下面的按钮。",
            "trade_date": "",
            "items": [],
        }
    raw, err = read_json(path)
    if raw is None:
        return {"ok": False, "reason": err, "trade_date": trade_date, "items": []}

    items = []
    for it in raw.get("items") or []:
        items.append({k: it.get(k) for k in ITEM_FIELDS if k in it})

    health = raw.get("data_health") or {}
    cap = health.get("capability") or {}
    return {
        "ok": bool(raw.get("ok", True)),
        "reason": raw.get("reason") or "",
        "trade_date": trade_date,
        "generated_at": raw.get("generated_at") or "",
        "elapsed_sec": raw.get("elapsed_sec"),
        "strategy": raw.get("strategy") or {},
        "persona": raw.get("persona") or {},
        "market": raw.get("market") or {},
        "data_health": {
            "tier": health.get("tier") or "?",
            "missing": (cap.get("missing") or [])[:12],
            "missing_required": (cap.get("missing_required") or []),
            "degraded": (health.get("capability_check") or {}).get("degraded"),
            "adapters": health.get("adapters") or {},
        },
        "counts": {
            "candidates": raw.get("candidates"),
            "after_persona": raw.get("after_persona"),
        },
        "items": items,
        "dispositions": _board_dispositions(trade_date),
        "disclaimer": raw.get("disclaimer") or "",
        "source": path.name,
    }


DATA_FIELDS = [
    "spot_snapshot", "minute_kline", "sector_rank", "fund_flow", "hot_rank",
    "auction_tick", "chip_concentration", "financials", "news",
]


def build_data_health() -> dict:
    """运行态数据能力：免费源 + 当前 iFinD 配置，不是报告里的静态快照。"""
    available = ["daily_kline", "index_daily", "limit_pool", "dragon_tiger"]
    sources = ["免费L1: 日线/指数/涨跌停/龙虎榜"]
    tier = "L1"
    ifind_configured = False
    ifind_tools = 0
    try:
        st = build_ifind_status()
        ifind_configured = bool(st.get("configured"))
        if ifind_configured:
            tier = "L1+L3"
            sources.append("iFinD: 已配置")
            try:
                tools = _ifind_client().list_tools("stock")
                ifind_tools = len(tools)
                names = {str(x.get("name") or "") for x in tools}
                if "get_stock_financials" in names:
                    available.append("financials")
                sources.append(f"iFinD: {ifind_tools} 个 stock 工具")
            except Exception:
                pass
    except Exception:
        pass
    spot_price, spot_source = _quote_one("600519")
    if spot_price is not None:
        available.append("spot_snapshot")
        sources.append(f"免费实时: {spot_source}")
    missing = [f for f in DATA_FIELDS if f not in set(available)]
    return {
        "ok": True,
        "tier": tier,
        "available": available,
        "missing": missing,
        "missing_count": len(missing),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "ifind_configured": ifind_configured,
        "ifind_tools": ifind_tools,
        "sources": sources,
        "quote_price": spot_price,
        "quote_source": spot_source,
    }


def build_health() -> dict:
    path, trade_date = latest_report()
    ok, why = ledger_ready()
    return {
        "ok": True,
        "service": "ashare-panel",
        # pid 与启动时间不是装饰：残留的旧服务绑同一个端口时，
        # 只有这两个字段能一眼看出"连的不是刚启动的那个"。
        "pid": os.getpid(),
        "started_at": STARTED_AT,
        "data_dir": str(DATA_DIR),
        "report_dir_exists": REPORT_DIR.is_dir(),
        "latest_report": path.name if path else None,
        "latest_trade_date": trade_date,
        "ledger_ready": ok,
        "ledger_error": why,
        "now": datetime.now().isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------------
# 读：持仓与推荐
# ---------------------------------------------------------------------------


def _parse_summary_price(answer: str, code: str) -> float | None:
    lines = [x.strip() for x in str(answer or "").splitlines() if x.strip().startswith("|")]
    if not lines:
        return None
    def cells(line: str) -> list[str]:
        return [x.strip() for x in line.strip().strip("|").split("|")]
    header = cells(lines[0])
    idx = None
    for key in ("收盘价", "最新价", "现价"):
        if key in header:
            idx = header.index(key)
            break
    if idx is None:
        return None
    for line in lines[2:]:
        row = cells(line)
        if row and code in row[0] and idx < len(row):
            raw = row[idx].replace(",", "")
            try:
                return float(raw)
            except ValueError:
                continue
    return None


def _quote_one(code: str) -> tuple[float | None, str]:
    """免费 L1 单票实时快照（新浪），约 0.2 秒；iFinD 不参与持仓现价。"""
    now = time.time()
    with _QUOTE_LOCK:
        hit = _QUOTE_CACHE.get(code)
    if hit and now - hit[0] < 60:
        return hit[1], hit[2]
    price = None
    source = ""
    try:
        import urllib.request
        symbol = ("sh" if code.startswith("6") else "sz") + code
        req = urllib.request.Request(
            "https://hq.sinajs.cn/list=" + symbol,
            headers={"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"},
        )
        raw = urllib.request.urlopen(req, timeout=6).read().decode("gbk", "replace")
        body = raw.split('="', 1)[1].rsplit('"', 1)[0] if '="' in raw else ""
        fields = body.split(",")
        if len(fields) >= 4:
            value = float(fields[3])
            if value > 0:
                price, source = value, "免费L1"
    except Exception:
        price, source = None, ""
    with _QUOTE_LOCK:
        _QUOTE_CACHE[code] = (now, price, source)
    return price, source


def _enrich_positions(items: list[dict]) -> list[dict]:
    out = []
    for it in items:
        row = dict(it)
        if row.get("status") == "open":
            price, source = _quote_one(str(row.get("code") or "").zfill(6))
            row["current_price"] = price
            row["quote_source"] = source
            if price is not None:
                cost = float(row.get("open_price") or 0)
                qty = int(row.get("qty") or 0)
                row["market_value"] = round(price * qty, 2)
                row["unrealized_pnl"] = round((price - cost) * qty, 2)
                row["unrealized_pct"] = round((price / cost - 1) * 100, 2) if cost else None
        else:
            row["current_price"] = None
            row["quote_source"] = ""
        out.append(row)
    return out


def _market_summary(items: list[dict], pf: dict) -> dict:
    opened = [x for x in items if x.get("status") == "open" and x.get("current_price") is not None]
    market = sum(float(x.get("market_value") or 0) for x in opened)
    unreal = sum(float(x.get("unrealized_pnl") or 0) for x in opened)
    cost = float(pf.get("cost") or 0)
    no_quote = bool(pf.get("open_count")) and not opened
    return {
        "market_value": None if no_quote else round(market, 2),
        "unrealized_pnl": None if no_quote else round(unreal, 2),
        "unrealized_pct": None if no_quote else (round(unreal / cost * 100, 2) if cost else 0.0),
        "total_pnl": round(float(pf.get("realized_pnl") or 0) + unreal, 2),
    }


def build_positions(q: dict) -> dict:
    ok, why = ledger_ready()
    if not ok:
        return {"ok": False, "reason": f"账本不可用：{why}", "items": [], "portfolio": {}}
    status = (q.get("status") or ["all"])[0]
    if status not in ("all", "open", "closed"):
        status = "all"
    items = _enrich_positions(_ledger.list_positions(status))
    pf = _ledger.portfolio()
    pf.update(_market_summary(items, pf))
    return {"ok": True, "status": status, "items": items, "portfolio": pf}


def build_position(pid: int) -> dict:
    ok, why = ledger_ready()
    if not ok:
        return {"ok": False, "reason": f"账本不可用：{why}"}
    row = _ledger.get_position(pid)
    if row is None:
        return {"ok": False, "reason": f"没有 id={pid} 的持仓"}
    return {"ok": True, "item": row}


def build_recommendations(q: dict) -> dict:
    ok, why = ledger_ready()
    if not ok:
        return {"ok": False, "reason": f"账本不可用：{why}", "items": []}
    day = (q.get("date") or [""])[0]
    rows = _ledger.recent_recommendations()
    if day:
        rows = [r for r in rows if r.get("trade_date") == day]
    for r in rows:
        raw = r.get("reasons")
        if isinstance(raw, str):
            try:
                r["reasons"] = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                r["reasons"] = {}
        hf = r.get("hit_formulas")
        r["hit_formulas"] = [x for x in (hf or "").split(",") if x]
    return {
        "ok": True,
        "items": rows[:200],
        "stats": _ledger.disposition_stats(),
    }


# ---------------------------------------------------------------------------
# 读：策略 / 诊断 / 告警 / 引导
#
# 这四个都**惰性 import** backend：面板服务要在 backend 装不上时也能起，
# 只是这几页降级成「不可用 + 原因」，而不是整个面板白屏。
# ---------------------------------------------------------------------------


def _persona():
    from app.core.persona import load_persona_or_default

    return load_persona_or_default()


def _license_status() -> dict:
    """试用/付费状态。未激活是正常状态，但 8 公式会按试用/锁定处理。"""
    try:
        from app.core.entitlement import Entitlement

        st = Entitlement().status()
        return {
            "activated": bool(st.get("activated")),
            "mode": st.get("mode"),
            "trial_used": st.get("trial_used"),
            "trial_limit": st.get("trial_limit"),
            "trial_remaining": st.get("trial_remaining"),
            "licensee": st.get("license_id") or "",
            "expires": st.get("expires") or "",
            "reason": st.get("reason") or "",
            "license_error": st.get("license_error") or "",
            "price_cny": 588,
        }
    except Exception as e:  # noqa: BLE001
        return {"activated": False, "mode": "locked", "reason": f"{type(e).__name__}: {e}"}


def build_release() -> dict:
    try:
        from app.core.release import status

        return status()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def build_license_status() -> dict:
    return {"ok": True, **_license_status()}


def activate_license_route(body: dict) -> tuple[dict, int]:
    data = body.get("license")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            return {"ok": False, "reason": "license 不是有效 JSON"}, 400
    if not isinstance(data, dict):
        return {"ok": False, "reason": "缺少 license 对象"}, 400
    try:
        from app.core.entitlement import Entitlement

        st = Entitlement().activate(data)
        return {"ok": True, "status": st}, 200
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": str(e)}, 400


def activate_license_online_route(body: dict) -> tuple[dict, int]:
    try:
        from app.core.entitlement import Entitlement

        server_url = str(body.get("server_url") or "").strip()
        order_id = str(body.get("order_id") or "").strip()
        activation_key = str(body.get("activation_key") or "")
        if not server_url or not order_id:
            return {"ok": False, "reason": "缺少 server_url 或 order_id"}, 400
        st = Entitlement().activate_online(server_url, order_id, activation_key)
        return {"ok": True, "status": st}, 200
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": str(e)}, 400


def build_strategies() -> dict:
    try:
        from app.core.config import resolve_strategy_dir
        from app.core.persona import PARAM_BOUNDS
        from app.datasource.hub import DataHub
        from app.strategy.manifest import StrategyRegistry
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"策略模块不可用：{e}", "items": []}

    try:
        reg = StrategyRegistry(resolve_strategy_dir())
        reg.scan()
        persona = _persona()
        hub = DataHub()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "items": []}

    items = []
    for slug, m in reg.manifests.items():
        try:
            cap = m.check_data(hub)
            enabled, missing = True, cap.get("missing_optional", [])
        except Exception as e:  # noqa: BLE001
            enabled, missing = False, [str(e)]
        defaults = m.default_params()
        effective = persona.merged_params(slug, defaults)
        schema = []
        for k, spec in m.params_schema.items():
            schema.append({
                "key": k,
                "label": spec.label or k,
                "type": spec.type,
                "default": spec.default,
                "enum": spec.enum,
                "bounds": list(PARAM_BOUNDS[k]) if k in PARAM_BOUNDS else None,
                "overridden": k in (persona.params.get(slug) or {}),
            })
        items.append({
            "id": slug,
            "name": m.name,
            "version": m.version,
            "author": m.author,
            "description": (m.description or "").strip(),
            "min_data_tier": m.min_data_tier,
            "scenarios": m.scenarios,
            "required_fields": [f.value for f in m.required_fields],
            "enabled": enabled,
            "disabled_reason": "" if enabled else "；".join(missing),
            "missing_optional": missing,
            "formulas": sorted(reg.formulas.get(slug, {}).keys()),
            "schema": schema,
            "defaults": defaults,
            "effective": effective,
        })
    return {"ok": True, "items": items, "license": _license_status(), "release": build_release()}


# ---------------------------------------------------------------------------
# iFinD MCP：每个客户在自己机器上配置自己的密钥
#
# 密钥用 Windows DPAPI 加密后落 APP_DIR/ifind.cred；这里只读写密文，
# 永远不回传完整 token。对外提供「配置/测试/工具/选股」四类接口。
# ---------------------------------------------------------------------------

IFIND_CRED_FILE = DATA_DIR / "ifind.cred"


def _ifind_credentials():
    from app.core.ifind_store import IfindCredentials

    return IfindCredentials(IFIND_CRED_FILE)


def _ifind_client():
    from app.datasource.ifind_mcp import get_client

    return get_client(credentials=_ifind_credentials())


def _llm_creds():
    from app.core.llm_store import LLMCredentials
    return LLMCredentials()


def build_llm_status() -> dict:
    try:
        st = _llm_creds().status()
        st["ok"] = True
        return st
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "configured": False, "reason": f"{type(e).__name__}: {e}"}


def test_llm_config(body: dict) -> tuple[dict, int]:
    import time as _time
    import urllib.error
    import urllib.request
    data = dict(body or {})
    key = str(data.get("api_key") or "").strip()
    if not key:
        saved = _llm_creds().load() or {}
        key = str(saved.get("api_key") or "")
        for k in ("base_url", "model", "provider"):
            if not data.get(k):
                data[k] = saved.get(k)
    base = str(data.get("base_url") or "").rstrip("/")
    model = str(data.get("model") or "").strip()
    if not base.startswith(("http://", "https://")):
        return {"ok": False, "reason": "base_url 必须是 http/https"}, 400
    if not key:
        return {"ok": False, "reason": "缺少 API Key"}, 400
    if not model:
        return {"ok": False, "reason": "缺少模型名"}, 400
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"
    payload = json.dumps({"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1, "temperature": 0}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST", headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    t0 = _time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read(4096).decode("utf-8", "replace")
            status = resp.status
        return {"ok": 200 <= status < 300, "http_status": status, "latency_ms": round((_time.perf_counter() - t0) * 1000, 1), "preview": raw[:300]}, 200
    except urllib.error.HTTPError as e:
        return {"ok": False, "http_status": e.code, "reason": f"HTTP {e.code}"}, 400
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 400


def save_llm_config(body: dict) -> tuple[dict, int]:
    try:
        creds = _llm_creds()
        test, _ = test_llm_config(body)
        if not test.get("ok"):
            return {"ok": False, "reason": "连接测试失败：" + str(test.get("reason") or test.get("http_status"))}, 400
        creds.save(body)
        return {"ok": True, "status": creds.status(), "test": test}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500


def set_active_llm(body: dict) -> tuple[dict, int]:
    try:
        creds = _llm_creds()
        creds.set_active(str(body.get("id") or ""))
        return {"ok": True, "status": creds.status()}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500


def delete_llm(body: dict) -> tuple[dict, int]:
    try:
        creds = _llm_creds()
        creds.delete(str(body.get("id") or ""))
        return {"ok": True, "status": creds.status()}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500


def clear_llm_config(_body: dict | None = None) -> tuple[dict, int]:
    try:
        creds = _llm_creds(); creds.clear()
        return {"ok": True, "status": creds.status()}, 200
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500


def build_ifind_status() -> dict:
    try:
        st = _ifind_client().status()
        st["ok"] = True
        return st
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "configured": False,
            "reason": f"{type(e).__name__}: {e}",
        }


def build_ifind_tools(q: dict) -> dict:
    server = (q.get("server") or ["stock"])[0]
    try:
        from app.datasource.ifind_mcp import SERVER_LABELS

        tools = _ifind_client().list_tools(server)
        return {
            "ok": True,
            "server_type": server,
            "label": SERVER_LABELS.get(server, server),
            "tools": [
                {"name": t.get("name"), "description": t.get("description", "")}
                for t in tools
            ],
        }
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "server_type": server,
            "reason": f"{type(e).__name__}: {e}",
            "tools": [],
        }


def save_ifind_config(body: dict) -> tuple[dict, int]:
    token = str(body.get("token") or "").strip()
    agent_name = str(body.get("agent_name") or "AshareBang").strip() or "AshareBang"
    if not token:
        return {"ok": False, "reason": "密钥不能为空"}, 400

    from app.datasource.ifind_mcp import IfindClient, reset_client

    creds = _ifind_credentials()
    try:
        test = IfindClient(
            token=token,
            agent_name=agent_name,
            credentials=creds,
        ).test()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"连接/鉴权失败：{e}"}, 400

    try:
        creds.save(token, agent_name)
        reset_client()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"保存失败：{e}"}, 500
    return {"ok": True, "test": test, "status": creds.status()}, 200


def test_ifind(_body: dict | None = None) -> tuple[dict, int]:
    try:
        client = _ifind_client()
        return {"ok": True, "test": client.test(), "status": client.status()}, 200
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 400


def clear_ifind(_body: dict | None = None) -> tuple[dict, int]:
    try:
        from app.datasource.ifind_mcp import reset_client

        creds = _ifind_credentials()
        creds.clear()
        reset_client()
        return {"ok": True, "status": creds.status()}, 200
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500


def smart_select_ifind(body: dict) -> tuple[dict, int]:
    query = str(body.get("query") or "").strip()
    searchtype = str(body.get("searchtype") or "stock").strip() or "stock"
    if not query:
        return {"ok": False, "reason": "选股条件不能为空"}, 400
    try:
        res = _ifind_client().smart_select(query, searchtype)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 502
    return {
        "ok": bool(res.get("ok")),
        "query": query,
        "searchtype": searchtype,
        "result": res,
        "reason": res.get("reason", ""),
    }, 200


def call_ifind(body: dict) -> tuple[dict, int]:
    server = str(body.get("server_type") or "stock").strip()
    tool = str(body.get("tool_name") or "").strip()
    params = body.get("params") or {}
    if not tool:
        return {"ok": False, "reason": "缺少 tool_name"}, 400
    if not isinstance(params, dict):
        return {"ok": False, "reason": "params 必须是对象"}, 400
    try:
        res = _ifind_client().call(server, tool, params)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 502
    return {
        "ok": bool(res.get("ok")),
        "result": res,
        "reason": res.get("reason", ""),
    }, 200


def _skill_store():
    from app.strategy.skill_compiler import SkillStore

    return SkillStore()


def build_skill_list() -> dict:
    try:
        store = _skill_store()
        skills = [{"slug": "aaagu-core", "name": "内置策略", "builtin": True, "version": ""}]
        skills.extend([{**s, "builtin": False} for s in store.list()])
        return {"ok": True, "active": store.active(), "skills": skills}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "skills": []}


def build_skill_get(slug: str) -> dict:
    try:
        from app.core.config import BUILTIN_STRATEGY_DIR, resolve_strategy_dir

        store = _skill_store()
        custom = store.get(slug)
        if custom:
            return {"ok": True, "slug": slug, "builtin": False,
                    "spec": custom["spec"], "text": custom["text"]}
        p = resolve_strategy_dir() / slug / "SKILL.md"
        if not p.is_file():
            p = BUILTIN_STRATEGY_DIR / slug / "SKILL.md"
        if p.is_file():
            return {"ok": True, "slug": slug, "builtin": True, "spec": None,
                    "text": p.read_text(encoding="utf-8")}
        return {"ok": False, "reason": f"没有这个策略：{slug}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def build_skill_template() -> dict:
    try:
        from app.strategy.skill_compiler import SKILL_TEMPLATE

        return {"ok": True, "text": SKILL_TEMPLATE}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def compile_skill_route(body: dict) -> tuple[dict, int]:
    try:
        from app.strategy.skill_compiler import compile_skill

        text = str(body.get("text") or "")
        if not text.strip():
            return {"ok": False, "reason": "缺少 text（skill.md 全文）"}, 400
        return compile_skill(text), 200
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500


def save_skill_route(body: dict) -> tuple[dict, int]:
    try:
        from app.strategy.skill_compiler import compile_skill

        text = str(body.get("text") or "")
        if not text.strip():
            return {"ok": False, "reason": "缺少 text（skill.md 全文）"}, 400
        compiled = compile_skill(text)
        if not compiled.get("ok"):
            return compiled, 400
        if not bool(body.get("confirm")):
            return {
                "ok": True,
                "saved": False,
                "preview": compiled.get("spec"),
                "warnings": compiled.get("warnings") or [],
                "reason": "预览模式；传 confirm=true 才写入本机策略本",
            }, 200
        store = _skill_store()
        spec = compiled["spec"]
        d = store.save(spec, text)
        if bool(body.get("activate", True)):
            store.activate(spec["slug"])
        return {
            "ok": True,
            "saved": True,
            "spec": spec,
            "warnings": compiled.get("warnings") or [],
            "dir": str(d),
            "active": store.active(),
        }, 200
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500


def activate_skill_route(body: dict) -> tuple[dict, int]:
    try:
        slug = str(body.get("slug") or "").strip().lower()
        if not slug:
            return {"ok": False, "reason": "缺少 slug"}, 400
        store = _skill_store()
        store.activate(slug)
        return {"ok": True, "active": store.active()}, 200
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 400


def _limit_up_threshold(code: str, name: str = "") -> float:
    if "ST" in str(name).upper() or "退" in str(name):
        return 4.8
    if str(code).startswith(("30", "68")):
        return 19.5
    if str(code).startswith(("8", "4")):
        return 29.5
    return 9.7


def free_smart_pick(body: dict) -> tuple[dict, int]:
    """iFinD 限流时的免费 L1 降级选股：全市场快照 + 策略参数过滤。"""
    import math
    try:
        from app.automation.scheduler import _free_spot_rows
        from app.pipeline.pick_today import _load_params
        strategy = str(body.get("strategy") or "aaagu-core")
        top_n = max(1, min(int(body.get("top_n") or 10), 30))
        params, persona, spec = _load_params(strategy)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"免费降级不可用：{type(e).__name__}: {e}"}, 503
    rows = _free_spot_rows()
    if not rows:
        return {"ok": False, "reason": "免费 L1 快照不可用"}, 503
    price_max = float(params.get("price_max") or 0)
    amount_min = float(params.get("turnover_min") or 0) * 1e8
    board = str(params.get("board") or "main")
    exclude_st = bool(params.get("exclude_st", True))
    picks = []
    for row in rows:
        code = str(row.get("code") or "").zfill(6)
        name = str(row.get("name") or "")
        price = float(row.get("price") or 0)
        pct = float(row.get("pct_chg") or 0)
        amount = float(row.get("amount") or 0)
        if price <= 0 or amount <= 0:
            continue
        if exclude_st and ("ST" in name.upper() or "退" in name):
            continue
        if board == "main" and not code.startswith(("60", "00")):
            continue
        if board == "gem" and not code.startswith(("30", "68")):
            continue
        if price_max > 0 and price > price_max:
            continue
        if amount_min > 0 and amount < amount_min:
            continue
        if pct >= _limit_up_threshold(code, name):
            continue
        amount_yi = amount / 1e8
        score = round(min(100.0, 45.0 + max(0.0, pct) * 3.0 + min(20.0, math.log10(max(amount_yi, 0.1) + 1.0) * 6.0)), 1)
        picks.append({
            "code": code, "name": name, "price": round(price, 2),
            "pct_chg": round(pct, 2), "amount_yi": round(amount_yi, 2),
            "score": score, "entry_low": round(price * 0.985, 2),
            "entry_high": round(price * 1.005, 2), "stop_loss": round(price * 0.93, 2),
            "qty": 100, "position_pct": 0,
            "reason": "免费 L1 快照降级；成交额/涨幅快筛，未复算日线公式",
            "missing": ["float_mv", "minute_kline", "sector_rank"],
            "as_of": datetime.now().isoformat(timespec="seconds"),
            "source": "free_fast",
        })
    picks.sort(key=lambda x: (-x["score"], -x["amount_yi"], x["code"]))
    return {"ok": True, "strategy": strategy, "source": "free_fast",
            "picks": picks[:top_n], "candidates": len(rows),
            "matched": len(picks), "data_note": "iFinD 限流降级：免费 L1 快照，按策略价格/成交额/板块过滤，已排除涨停/接近涨停，未复算日线公式。"}, 200


def pick_today_route(body: dict) -> tuple[dict, int]:
    """快通道：iFinD 选股 → 行情 → 快评分 → 3–5 张卡。"""
    try:
        from app.pipeline.pick_today import PickTodayError, pick_today
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"快通道模块不可用：{e}"}, 503

    strategy = str(body.get("strategy") or "").strip() or None
    try:
        top_n = int(body.get("top_n") or 5)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "top_n 必须是数字"}, 400
    query = body.get("query")
    try:
        res = pick_today(
            strategy=strategy,
            top_n=top_n,
            query=query,
            client=_ifind_client(),
        )
    except PickTodayError as e:
        return {"ok": False, "reason": str(e)}, 400
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500
    return {"ok": True, **res}, 200


def patch_strategy_params(sid: str, body: dict) -> tuple[dict, int]:
    """改策略参数。三道校验：schema 里有这个键 / 类型能转 / 在安全边界内。"""
    try:
        from app.core.config import resolve_strategy_dir
        from app.core.persona import PARAM_BOUNDS, PersonaError
        from app.strategy.manifest import StrategyRegistry, StrategyError
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"策略模块不可用：{e}"}, 503

    raw = body.get("params")
    if not isinstance(raw, dict) or not raw:
        return {"ok": False, "reason": "缺少 params（要一个键值对象）"}, 400

    try:
        reg = StrategyRegistry(resolve_strategy_dir())
        reg.scan()
        m = reg.get(sid)
    except StrategyError as e:
        return {"ok": False, "reason": str(e)}, 404
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 503

    unknown = [k for k in raw if k not in m.params_schema]
    if unknown:
        return {
            "ok": False,
            "reason": f"策略 {sid} 没有这些参数：{unknown}（可选：{sorted(m.params_schema)}）",
        }, 400

    try:
        persona = _persona()
        cur = dict(persona.params.get(sid) or {})
        before = dict(cur)
        for k, v in raw.items():
            spec = m.params_schema[k]
            if spec.enum and v not in spec.enum:
                raise PersonaError(f"{k} 只能是 {spec.enum} 之一，收到 {v!r}")
            val = spec.coerce(v)
            if k in PARAM_BOUNDS and isinstance(val, (int, float)):
                lo, hi = PARAM_BOUNDS[k]
                if not (lo <= float(val) <= hi):
                    raise PersonaError(f"{k} = {val} 超出安全范围 [{lo}, {hi}]")
            cur[k] = val
        persona.params[sid] = cur
        persona.validate()
        persona.save()
    except PersonaError as e:
        return {"ok": False, "reason": str(e)}, 400
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500

    # 参数改动留痕：复盘时能回答"当时是什么参数下的结论"
    if _ledger is not None:
        try:
            with _ledger.connect() as conn:
                for k, v in raw.items():
                    if before.get(k) == cur.get(k):
                        continue
                    conn.execute(
                        "INSERT INTO param_history (strategy_id, key, old_value, new_value) "
                        "VALUES (?,?,?,?)",
                        (sid, k, str(before.get(k, "")), str(cur.get(k))),
                    )
        except Exception:  # noqa: BLE001
            pass  # 留痕失败不影响参数已生效这个事实

    return {
        "ok": True,
        "strategy": sid,
        "effective": persona.merged_params(sid, m.default_params()),
        "changed": {k: cur.get(k) for k in raw},
    }, 200


# ---------------------------------------------------------------------------
# 策略之间的对比
#
# 和"改参数后重跑对比"是两件事：
#   重跑对比回答「我调了这几个数，榜单变了吗」；
#   策略对比回答「这两个策略口径差在哪，我该启用哪个」。
# 后者不跑行情，只比 manifest —— 所以是毫秒级的，不需要作业。
# ---------------------------------------------------------------------------

def build_strategy_compare(q: dict) -> dict:
    a = (q.get("a") or [""])[0].strip()
    b = (q.get("b") or [""])[0].strip()
    if not a or not b:
        return {"ok": False, "reason": "要给 a 和 b 两个策略 id（?a=xx&b=yy）"}
    try:
        from app.core.config import resolve_strategy_dir
        from app.strategy.manifest import StrategyError, StrategyRegistry

        reg = StrategyRegistry(resolve_strategy_dir())
        reg.scan()
        ma, mb = reg.get(a), reg.get(b)
    except StrategyError as e:
        return {"ok": False, "reason": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"策略模块不可用：{type(e).__name__}: {e}"}

    def brief(m) -> dict:
        return {
            "id": m.id,
            "name": m.name,
            "version": m.version,
            "author": m.author,
            "description": (m.description or "").strip(),
            "min_data_tier": m.min_data_tier,
            "scenarios": list(m.scenarios or []),
            "formulas": sorted((reg.formulas.get(m.id) or {}).keys()),
            "params": m.default_params(),
            "required_fields": [f.value for f in m.required_fields],
            "optional_fields": [f.value for f in m.optional_fields],
        }

    A, B = brief(ma), brief(mb)
    fa, fb = set(A["formulas"]), set(B["formulas"])
    pa, pb = set(A["params"]), set(B["params"])
    shared_p = sorted(pa & pb)
    differ = [
        {"key": k, "a": A["params"][k], "b": B["params"][k]}
        for k in shared_p
        if A["params"][k] != B["params"][k]
    ]
    rfa, rfb = set(A["required_fields"]), set(B["required_fields"])
    return {
        "ok": True,
        # 同一个 id 对比自己是没有意义的，但也不能报错 —— 前端下拉框可能
        # 默认两边都选第一项，如实标出来比弹一个错误有用。
        "same_strategy": A["id"] == B["id"],
        "a": A,
        "b": B,
        "diff": {
            "formulas": {
                "only_a": sorted(fa - fb),
                "only_b": sorted(fb - fa),
                "shared": sorted(fa & fb),
            },
            "params": {
                "only_a": sorted(pa - pb),
                "only_b": sorted(pb - pa),
                "shared": shared_p,
                "defaults_differ": differ,
            },
            "fields": {
                "only_a": sorted(rfa - rfb),
                "only_b": sorted(rfb - rfa),
                "shared": sorted(rfa & rfb),
            },
            "tier_same": A["min_data_tier"] == B["min_data_tier"],
        },
    }


# ---------------------------------------------------------------------------
# 策略重跑与对比
#
# 改参数本身是毫秒级的（只是写 persona.yaml），但"改完到底有没有用"必须重跑
# 才知道。一次重跑缓存命中约 20 秒、冷启动要 4 分钟 —— 远超任何 HTTP 客户端的
# 等待耐心，所以做成后台作业 + 轮询，而不是让 PATCH 阻塞在那里。
#
# 对比的基准是**重跑前的榜单快照**。注意重跑会覆盖当天的报告文件，所以快照
# 必须在起线程之前就取好，不能等跑完再读 —— 那时候读到的已经是新榜单了。
# ---------------------------------------------------------------------------

_RERUN_LOCK = threading.Lock()
_RERUN_JOBS: dict[str, dict] = {}
RERUN_KEEP = 8          # 只留最近 8 个作业，长时间开着面板也不会把内存堆满
RERUN_MAX_SEC = 900     # 超过 15 分钟还没结束就判超时，别让界面一直转圈


def _board_snapshot() -> dict:
    """把当前榜单压成 code -> {rank, name, score} 的快照，用于事后 diff。"""
    path, day = latest_report()
    if path is None:
        return {"trade_date": "", "items": {}}
    raw, _err = read_json(path)
    snap: dict[str, dict] = {}
    for it in (raw or {}).get("items") or []:
        code = str(it.get("code") or "")
        if not code:
            continue
        snap[code] = {
            "rank": it.get("rank"),
            "name": it.get("name") or "",
            "score": it.get("final_score", it.get("score")),
            "stars": it.get("stars"),
            "close": it.get("close"),
        }
    return {"trade_date": day, "items": snap}


def diff_boards(before: dict, after: dict) -> dict:
    """两份榜单快照的差异：新进 / 掉出 / 名次变动。"""
    b = before.get("items") or {}
    a = after.get("items") or {}
    added = [dict(code=c, **a[c]) for c in a if c not in b]
    removed = [dict(code=c, **b[c]) for c in b if c not in a]
    moved = []
    kept = 0
    for c in a:
        if c not in b:
            continue
        kept += 1
        rb, ra = b[c].get("rank"), a[c].get("rank")
        if rb != ra:
            moved.append({
                "code": c,
                "name": a[c].get("name") or b[c].get("name") or "",
                "from": rb,
                "to": ra,
            })
    moved.sort(key=lambda x: x["to"] if isinstance(x["to"], int) else 10 ** 6)
    return {
        "before_date": before.get("trade_date") or "",
        "after_date": after.get("trade_date") or "",
        "count_before": len(b),
        "count_after": len(a),
        "added": added,
        "removed": removed,
        "kept": kept,
        "moved": moved,
    }


def start_rerun(sid: str, body: dict) -> tuple[dict, int]:
    """起一个后台重跑作业。同一策略同时只允许一个在跑。"""
    top_n = body.get("top_n")
    if top_n is not None:
        try:
            top_n = int(top_n)
        except (TypeError, ValueError):
            return {"ok": False, "reason": "top_n 必须是整数"}, 400
        if not 1 <= top_n <= 100:
            return {"ok": False, "reason": "top_n 超出安全范围 [1, 100]"}, 400

    # 先确认策略存在，别让用户等一分钟后才被告知"没这个策略"
    try:
        from app.core.config import resolve_strategy_dir
        from app.strategy.manifest import StrategyRegistry, StrategyError

        reg = StrategyRegistry(resolve_strategy_dir())
        reg.scan()
        reg.get(sid)
    except StrategyError as e:
        return {"ok": False, "reason": str(e)}, 404
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"策略模块不可用：{type(e).__name__}: {e}"}, 503

    try:
        from app.core.entitlement import Entitlement

        ent = Entitlement()
        chk = ent.check(sid)
        if not chk.get("allowed"):
            return {"ok": False, "reason": chk.get("reason") or "未解锁", "entitlement": chk}, 402
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"授权状态不可用：{type(e).__name__}: {e}"}, 503

    with _RERUN_LOCK:
        for j in _RERUN_JOBS.values():
            if j.get("strategy") == sid and j.get("state") == "running":
                return {
                    "ok": False,
                    "reason": "这个策略正在重跑，等它跑完再说（重复点会白等一轮）",
                    "job_id": j["id"],
                }, 409
        jid = uuid.uuid4().hex[:12]
        _RERUN_JOBS[jid] = {
            "id": jid,
            "strategy": sid,
            "state": "running",
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "finished_at": "",
            "elapsed": None,
            "before": _board_snapshot(),   # 必须在起线程前取，跑完就被覆盖了
            "after": None,
            "diff": None,
            "reason": "",
        }
        if len(_RERUN_JOBS) > RERUN_KEEP:
            olds = sorted(_RERUN_JOBS.values(), key=lambda x: x["started_at"])
            for old in olds[: len(_RERUN_JOBS) - RERUN_KEEP]:
                if old.get("state") != "running":
                    _RERUN_JOBS.pop(old["id"], None)

    threading.Thread(target=_run_rerun, args=(jid, sid, top_n), daemon=True).start()
    return {
        "ok": True,
        "job_id": jid,
        "state": "running",
        "hint": "缓存命中约 20 秒；首次要逐只拉日线，可能 3~5 分钟",
    }, 202


def _run_rerun(jid: str, sid: str, top_n) -> None:
    job = _RERUN_JOBS.get(jid)
    if job is None:
        return
    t0 = time.time()
    try:
        from app.pipeline.review import run_review

        result, _md, _js = run_review(top_n=top_n, strategy_slug=sid, persist=True)
        job["elapsed"] = round(time.time() - t0, 1)
        if not getattr(result, "ok", False):
            job["state"] = "failed"
            job["reason"] = getattr(result, "reason", "") or "重跑没跑出结果"
        else:
            after = _board_snapshot()
            job["after"] = after
            job["diff"] = diff_boards(job["before"], after)
            job["state"] = "done"
            job["reason"] = getattr(result, "reason", "") or ""
            try:
                from app.core.entitlement import Entitlement

                Entitlement().consume_trial(sid)
            except Exception:
                pass
    except Exception as e:  # noqa: BLE001 — 作业线程不能把异常抛出去
        job["state"] = "failed"
        job["elapsed"] = round(time.time() - t0, 1)
        job["reason"] = f"{type(e).__name__}: {e}"
    finally:
        job["finished_at"] = datetime.now().isoformat(timespec="seconds")


def get_rerun_job(jid: str) -> dict:
    job = _RERUN_JOBS.get(jid)
    if job is None:
        return {"ok": False, "reason": "没有这个作业（面板重启过，作业记录已清空）"}
    out = dict(job)
    out["ok"] = True
    if job["state"] == "running" and job.get("elapsed") is None:
        try:
            started = datetime.fromisoformat(job["started_at"])
            out["elapsed"] = round((datetime.now() - started).total_seconds(), 1)
            if out["elapsed"] > RERUN_MAX_SEC:
                out["hint"] = "已经跑了很久，可能是数据源在重试。可以再点一次「重跑」。"
        except (ValueError, TypeError):
            pass
    return out


def _known_name(code: str) -> str:
    """从本地已有数据里找股票名。

    诊断只取日线，而日线不带名称（新浪日线只有价格量）。但复盘报告和
    推荐留痕里都有名称 —— 为了显示一个名字再打一次网络请求，不值得。
    """
    try:
        path, _ = latest_report()
        if path is not None:
            raw, _err = read_json(path)
            for it in (raw or {}).get("items") or []:
                if str(it.get("code")) == code and it.get("name"):
                    return str(it["name"])
    except Exception:  # noqa: BLE001
        pass
    if _ledger is not None:
        try:
            with _ledger.connect() as conn:
                for sql in (
                    "SELECT name FROM recommendations WHERE code=? AND name IS NOT NULL "
                    "AND name<>'' ORDER BY trade_date DESC LIMIT 1",
                    "SELECT name FROM positions WHERE code=? AND name IS NOT NULL "
                    "AND name<>'' ORDER BY id DESC LIMIT 1",
                ):
                    row = conn.execute(sql, (code,)).fetchone()
                    if row and row["name"]:
                        return str(row["name"])
        except Exception:  # noqa: BLE001
            pass
    return ""


def run_backtest(body: dict) -> tuple[dict, int]:
    """公开 MA20 演示回测：单票或 2–5 只等权批量，真实日线。"""
    import re as _re
    from datetime import date as _date, timedelta as _timedelta
    raw = body.get("codes")
    if raw is None:
        raw = body.get("code")
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list):
        raw = [raw]
    codes = []
    for x in raw:
        c = _re.sub(r"\D", "", str(x or ""))
        if len(c) == 6 and c not in codes:
            codes.append(c)
    if not codes:
        return {"ok": False, "reason": "至少给一个 6 位股票代码"}, 400
    if len(codes) > 5:
        return {"ok": False, "reason": "单次最多 5 只"}, 400
    try:
        end = _date.fromisoformat(str(body.get("end") or _date.today()))
        start = _date.fromisoformat(str(body.get("start") or (end - _timedelta(days=730))))
    except ValueError:
        return {"ok": False, "reason": "日期格式要 YYYY-MM-DD"}, 400
    if start >= end:
        return {"ok": False, "reason": "开始日期必须早于结束日期"}, 400
    if (end - start).days > 365 * 5:
        return {"ok": False, "reason": "单次回测最多 5 年"}, 400
    try:
        from app.backtest.ma20 import run_ma20_backtest, run_ma20_batch
        from app.datasource.hub import DataHub
        hub = DataHub()
        cfg = {k: body.get(k) for k in ("initial_cash", "position_pct", "stop_loss_pct", "take_profit_pct", "max_hold_days") if body.get(k) not in (None, "")}
        records_by_code = {}
        missing = []
        for code in codes:
            df = hub.daily(code, start, end)
            if df is None or df.empty or len(df) < 25:
                missing.append(code)
                continue
            records_by_code[code] = df.to_dict("records")
        if not records_by_code:
            return {"ok": False, "reason": "日线不足：" + ",".join(missing)}, 422
        if len(records_by_code) == 1:
            code = next(iter(records_by_code))
            result = run_ma20_backtest(code, records_by_code[code], cfg)
        else:
            result = run_ma20_batch(records_by_code, cfg)
        result["ok"] = True
        result["start"] = str(start)
        result["end"] = str(end)
        if missing:
            result["missing"] = missing
        result["data_note"] = "真实日线回测；T+1、涨跌停、停牌、佣金/印花税已计入；未计滑点和流动性冲击。"
        return result, 200
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"回测失败：{type(e).__name__}: {e}"}, 500


def build_diagnose(q: dict) -> dict:
    """个股诊断。会联网取日线，所以带一个短缓存 —— 反复点不该反复拉数据。"""
    code = (q.get("code") or [""])[0]
    mode = (q.get("mode") or ["default"])[0] or "default"
    digits = re.sub(r"\D", "", code)
    if len(digits) != 6:
        return {"ok": False, "reason": f"股票代码要 6 位数字，收到 {code!r}"}

    key = (digits, mode)
    hit = _DIAG_CACHE.get(key)
    if hit and time.time() - hit[0] < DIAG_TTL:
        out = dict(hit[1])
        out["cached"] = True
        return out

    try:
        if str(BACKEND_DIR) not in sys.path:
            sys.path.insert(0, str(BACKEND_DIR))
        from app.engine.formulas import MarketContext, build_features
        from app.core.config import settings
        from app.datasource.hub import DataHub
        from app.engine.tradability import calc_stop_loss, check_tradable
        from datetime import timedelta
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"引擎模块不可用：{e}"}

    try:
        persona = _persona()
        params = persona.merged_params("aaagu-core", {"price_max": 12.0})
        hub = DataHub()
        td = date.today()
        bars = hub.daily(digits, td - timedelta(days=settings.kline_lookback_days), td)
        if bars is None or bars.empty:
            return {"ok": False, "reason": f"{digits} 取不到日线数据（代码写错或数据源不可用）"}
        live_price, live_source = _quote_one(digits)
        live_used = False
        if live_price is not None:
            import pandas as pd
            bars = bars.copy()
            last_date = str(bars.iloc[-1].get("date") or "")[:10]
            if last_date == str(td):
                bars.loc[bars.index[-1], "close"] = float(live_price)
            else:
                row = bars.iloc[-1].copy()
                row["date"] = td
                row["open"] = float(live_price)
                row["high"] = float(live_price)
                row["low"] = float(live_price)
                row["close"] = float(live_price)
                bars = pd.concat([bars, pd.DataFrame([row])], ignore_index=True)
            live_used = True
        feat = build_features(digits, bars, MarketContext(trade_date=td, params=params))
        if feat is None:
            return {"ok": False, "reason": f"{digits} 历史数据不足 60 日，无法诊断"}
        tradable = check_tradable(feat, bars)
        stop = calc_stop_loss(feat, mode)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"诊断失败：{type(e).__name__}: {e}"}

    def num(v):
        try:
            f = float(v)
            return None if f != f else round(f, 2)
        except (TypeError, ValueError):
            return None

    signals, risks = [], []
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
    sr = feat["shrink_ratio"]
    if sr == sr and sr < 0.34:
        signals.append(f"缩量至涨停日 {sr:.0%}")

    if not tradable.ok:
        risks.append(f"不可交易：{tradable.reason}")
    ma10 = feat.get("ma10", 0) or 0
    if ma10 and feat["close"] <= ma10:
        risks.append("已跌破 10 日线，趋势走坏")
    if not feat["macd_water"]:
        risks.append("日线 MACD 在水下，不适合做多")

    out = {
        "ok": True,
        "code": digits,
        "name": feat.get("name", "") or _known_name(digits),
        "close": num(feat["close"]),
        "pct_chg": num(feat["pct_chg"]),
        "structure": {
            "ma5": num(feat["ma5"]),
            "ma10": num(feat["ma10"]),
            "ma20": num(feat["ma20"]),
            "ma375": num(feat["ma375"]),
            "ma_bull": bool(feat["ma_bull"]),
            "macd_dif": round(float(feat["dif"]), 3),
            "macd_dea": round(float(feat["dea"]), 3),
            "macd_water": bool(feat["macd_water"]),
        },
        "signals": signals,
        "risks": risks,
        "tradable": {"ok": tradable.ok, "reason": tradable.reason},
        "stop_loss": stop,
        "mode": mode,
        "data_note": ("日线级诊断；实时价 " + str(num(live_price)) + "（" + live_source + "）已并入当日 K" if live_used else "日线级诊断；实时价不可用，结构基于最近收盘"),
        "quote_source": live_source if live_used else "",
        "live_quote": live_used,
        "cached": False,
    }
    _DIAG_CACHE[key] = (time.time(), out)
    if len(_DIAG_CACHE) > 64:
        _DIAG_CACHE.clear()
    return out


ALERT_KINDS = {
    "stop_loss": "跌破止损位",
    "break_ma": "跌破均线",
    "daily_report": "收盘报告",
}
ALERT_CHANNELS = ("system", "feishu", "wecom", "serverchan", "email")

# 每类规则**真正用得到**的字段。三条规则共用一个表单会让人以为
# 「跌破止损位」也有均线周期 —— 那只是模板复用，不是真实参数。
# 止损看的是持仓里记的止损价，和均线、和时刻都无关；
# 破均线只看均线周期；收盘报告只看发车时刻。
ALERT_FIELDS = {
    "stop_loss": [],
    "break_ma": ["ma"],
    "daily_report": ["time"],
}


def _scheduler():
    """延迟导入告警调度。它依赖 backend，导入失败也只影响告警页。"""
    try:
        if str(Path(__file__).resolve().parent) not in sys.path:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
        import alert_scheduler  # type: ignore

        return alert_scheduler, ""
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"




def _automation():
    """延迟导入金融自动化模块；失败不影响面板主功能。"""
    try:
        backend = Path(__file__).resolve().parents[1] / "backend"
        if str(backend) not in sys.path:
            sys.path.insert(0, str(backend))
        from app.automation import authorization, notify, scheduler, store  # type: ignore
        store.init_schema()
        return store, scheduler, notify, authorization, ""
    except Exception as e:  # noqa: BLE001
        return None, None, None, None, f"{type(e).__name__}: {e}"



def _strategy_registry():
    try:
        backend = Path(__file__).resolve().parents[1] / "backend"
        if str(backend) not in sys.path:
            sys.path.insert(0, str(backend))
        from app.strategy import registry  # type: ignore
        return registry, ""
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"



def save_strategy_metrics(body: dict) -> tuple[dict, int]:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "item": reg.set_metrics(
            str(body.get("id") or ""), body.get("backtest"), body.get("tn")
        )}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def create_strategy_order(body: dict) -> tuple[dict, int]:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "order": reg.create_order(
            str(body.get("id") or ""), str(body.get("order_no") or ""), str(body.get("note") or "")
        )}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def confirm_strategy_order(body: dict) -> tuple[dict, int]:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "order": reg.confirm_order(str(body.get("order_id") or ""))}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def refund_strategy_order(body: dict) -> tuple[dict, int]:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "order": reg.refund_order(str(body.get("order_id") or ""))}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def purchase_strategy(body: dict) -> tuple[dict, int]:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, **reg.purchase(str(body.get("id") or ""), str(body.get("order_id") or ""))}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def review_strategy(body: dict) -> tuple[dict, int]:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "item": reg.review(
            str(body.get("id") or ""), str(body.get("action") or ""), str(body.get("note") or "")
        )}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400



def _finrag():
    try:
        backend = Path(__file__).resolve().parents[1] / "backend"
        if str(backend) not in sys.path:
            sys.path.insert(0, str(backend))
        from app.finrag import store  # type: ignore
        store.init_schema()
        return store, ""
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


def build_finrag(q: dict) -> dict:
    store, err = _finrag()
    if store is None:
        return {"ok": False, "reason": err, "docs": [], "stats": {}}
    try:
        return {"ok": True, "stats": store.stats(), "docs": store.list_docs(limit=30),
                "source_tiers": ["official", "exchange", "broker", "media", "social", "unknown"]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "docs": [], "stats": {}}


def search_finrag(q: dict) -> dict:
    store, err = _finrag()
    if store is None:
        return {"ok": False, "reason": err, "results": []}
    query = (q.get("q") or [""])[0]
    code = (q.get("code") or [""])[0]
    as_of = (q.get("as_of") or [""])[0]
    try:
        limit = int((q.get("limit") or ["8"])[0])
    except ValueError:
        limit = 8
    try:
        return store.search(query, code=code, limit=limit, as_of=as_of)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "results": []}


def context_finrag(q: dict) -> dict:
    store, err = _finrag()
    if store is None:
        return {"ok": False, "reason": err, "context": "", "conflicts": []}
    query = (q.get("q") or [""])[0]
    code = (q.get("code") or [""])[0]
    as_of = (q.get("as_of") or [""])[0]
    try:
        limit = int((q.get("limit") or ["5"])[0])
    except ValueError:
        limit = 5
    try:
        return store.evidence_context(query, code=code, as_of=as_of, limit=limit)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "context": "", "conflicts": []}


def ingest_finrag(body: dict) -> tuple[dict, int]:
    store, err = _finrag()
    if store is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "doc": store.ingest(body)}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def ingest_finrag_url(body: dict) -> tuple[dict, int]:
    store, err = _finrag()
    if store is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "doc": store.ingest_url(
            str(body.get("url") or ""), str(body.get("code") or ""),
            str(body.get("source_tier") or "media"), str(body.get("title") or ""),
            str(body.get("doc_type") or "news"), str(body.get("published_at") or ""),
            str(body.get("effective_at") or ""),
        )}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 400


def delete_finrag_doc(doc_id: str) -> tuple[dict, int]:
    store, err = _finrag()
    if store is None:
        return {"ok": False, "reason": err}, 503
    return {"ok": True, **store.delete_doc(doc_id)}, 200


def _execution():
    try:
        backend = Path(__file__).resolve().parents[1] / "backend"
        if str(backend) not in sys.path:
            sys.path.insert(0, str(backend))
        from app.execution import broker  # type: ignore
        broker.init_schema()
        return broker, ""
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


def build_execution() -> dict:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err, "brokers": [], "intents": [], "events": []}
    try:
        return {"ok": True, "brokers": ex.list_brokers(),
                "intents": ex.list_intents(50), "events": ex.list_events(limit=50),
                "authorization": __import__("app.automation.authorization", fromlist=["current"]).current()}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "brokers": [], "intents": [], "events": []}



def refresh_execution_intent(body: dict) -> tuple[dict, int]:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "intent": ex.refresh_intent(str(body.get("intent_id") or ""))}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def refresh_all_execution(body: dict | None = None) -> tuple[dict, int]:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err}, 503
    return {"ok": True, "intents": ex.refresh_open_intents()}, 200


def tick_execution(body: dict) -> tuple[dict, int]:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err}, 503
    prices = body.get("prices")
    if not isinstance(prices, dict):
        return {"ok": False, "reason": "prices 必须是对象"}, 400
    try:
        clean = {str(k): float(v) for k, v in prices.items()}
        return {"ok": True, "fired": ex.tick_conditional(clean)}, 200
    except (TypeError, ValueError) as e:
        return {"ok": False, "reason": str(e)}, 400


def test_execution_broker(broker_id: str, body: dict | None = None) -> tuple[dict, int]:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "broker": ex.test_broker(broker_id)}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def enable_execution_broker(broker_id: str, body: dict) -> tuple[dict, int]:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "broker": ex.enable_broker(broker_id, bool(body.get("enabled")))}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def bind_execution_account(broker_id: str, body: dict) -> tuple[dict, int]:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "broker": ex.bind_account(broker_id, str(body.get("account_label") or ""))}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def _record_paper_fill(intent: dict, body: dict | None = None) -> int | None:
    """模拟盘买入成交后落账本；按 intent id 幂等，不重复建仓。"""
    if not intent or intent.get("side") != "buy" or intent.get("broker_id") != "paper":
        return None
    if intent.get("status") != "filled":
        return None
    iid = str(intent.get("id") or "")
    if not iid:
        return None
    try:
        ok, _ = ledger_ready()
        if not ok:
            return None
        for row in _ledger.list_positions("open"):
            if iid in str(row.get("note") or ""):
                return int(row.get("id"))
        body = body or {}
        price = float(intent.get("filled_price") or intent.get("price") or 0)
        qty = int(intent.get("qty") or 0)
        if price <= 0 or qty <= 0:
            return None
        pid = _ledger.add_position(
            code=str(intent.get("code") or ""),
            name=str(body.get("name") or intent.get("code") or ""),
            open_price=price,
            qty=qty,
            stop_loss=body.get("stop_loss") if body else None,
            target=body.get("target") if body else None,
            strategy_id=str(intent.get("strategy_id") or ""),
            note="模拟买入 " + iid,
        )
        return int(pid)
    except Exception:
        return None


def create_execution_intent(body: dict) -> tuple[dict, int]:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err}, 503
    try:
        intent = ex.create_intent(body)
        pid = _record_paper_fill(intent, body)
        return {"ok": True, "intent": intent, "position_id": pid}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def confirm_execution_intent(intent_id: str, body: dict | None = None) -> tuple[dict, int]:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err}, 503
    try:
        intent = ex.confirm_intent(intent_id)
        pid = _record_paper_fill(intent, body)
        return {"ok": True, "intent": intent, "position_id": pid}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def cancel_execution_intent(intent_id: str, body: dict | None = None) -> tuple[dict, int]:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "intent": ex.cancel_intent(intent_id)}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def add_execution_broker(body: dict) -> tuple[dict, int]:
    ex, err = _execution()
    if ex is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "broker": ex.add_broker(body)}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def import_strategy_index(body: dict) -> tuple[dict, int]:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err}, 503
    url = str(body.get("url") or "").strip()
    if not url:
        return {"ok": False, "reason": "缺少索引 URL"}, 400
    try:
        from app.strategy.index_source import import_index
        return import_index(url), 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"导入失败：{type(e).__name__}: {e}"}, 500


def build_strategy_registry() -> dict:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err, "items": [], "market": []}
    try:
        reg.sync()
        items = reg.list_items()
        market = reg.list_items(market=True)
        pending = [x for x in items if x.get("review_status") == "pending"]
        return {"ok": True, "items": items, "market": market,
                "pending": pending, "orders": reg.list_orders()}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "items": [], "market": []}


def build_strategy_versions(q: dict) -> dict:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err, "items": []}
    sid = (q.get("id") or [""])[0]
    if not sid:
        return {"ok": False, "reason": "缺少 id", "items": []}
    try:
        return {"ok": True, "items": reg.versions(sid)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "items": []}


def install_strategy(body: dict) -> tuple[dict, int]:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "item": reg.install(str(body.get("id") or ""))}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def toggle_strategy(body: dict) -> tuple[dict, int]:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "item": reg.set_enabled(str(body.get("id") or ""), bool(body.get("enabled")))}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def sync_strategy_registry(_body: dict | None = None) -> tuple[dict, int]:
    reg, err = _strategy_registry()
    if reg is None:
        return {"ok": False, "reason": err}, 503
    return {"ok": True, **reg.sync()}, 200


def build_automation() -> dict:
    store, sched, notify, auth, err = _automation()
    if store is None:
        return {"ok": False, "reason": f"自动化模块不可用：{err}", "tasks": [], "targets": [], "channels": []}
    return {
        "ok": True,
        "tasks": store.list_tasks(),
        "runs": store.list_runs(30),
        "targets": store.list_targets(),
        "channels": store.list_channels(),
        "authorization": auth.current(),
        "scheduler": sched.state() if sched else {},
    }


def save_automation_task(body: dict) -> tuple[dict, int]:
    store, sched, notify, auth, err = _automation()
    if store is None:
        return {"ok": False, "reason": err}, 503
    try:
        task = store.upsert_task(body)
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    return {"ok": True, "task": task}, 200


def delete_automation_task(task_id: str) -> tuple[dict, int]:
    store, *_ = _automation()
    if store is None:
        return {"ok": False, "reason": "自动化模块不可用"}, 503
    store.delete_task(task_id)
    return {"ok": True}, 200


def run_automation_task(task_id: str, body: dict) -> tuple[dict, int]:
    store, sched, notify, auth, err = _automation()
    if sched is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "result": sched.run_task(task_id, dry=bool(body.get("dry")))}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500


def save_watch_target(body: dict) -> tuple[dict, int]:
    store, *_ = _automation()
    if store is None:
        return {"ok": False, "reason": "自动化模块不可用"}, 503
    try:
        return {"ok": True, "target": store.upsert_target(body)}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def delete_watch_target(target_id: str) -> tuple[dict, int]:
    store, *_ = _automation()
    if store is None:
        return {"ok": False, "reason": "自动化模块不可用"}, 503
    store.delete_target(target_id)
    return {"ok": True}, 200


def save_push_channel(body: dict) -> tuple[dict, int]:
    store, *_ = _automation()
    if store is None:
        return {"ok": False, "reason": "自动化模块不可用"}, 503
    try:
        return {"ok": True, "channel": store.upsert_channel(body)}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def delete_push_channel(channel_id: str) -> tuple[dict, int]:
    store, *_ = _automation()
    if store is None:
        return {"ok": False, "reason": "自动化模块不可用"}, 503
    store.delete_channel(channel_id)
    return {"ok": True}, 200


def test_push_channel(channel_id: str) -> tuple[dict, int]:
    store, sched, notify, auth, err = _automation()
    if notify is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "result": notify.test(channel_id)}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 404


def save_authorization(body: dict) -> tuple[dict, int]:
    store, sched, notify, auth, err = _automation()
    if auth is None:
        return {"ok": False, "reason": err}, 503
    try:
        return {"ok": True, "authorization": auth.set_level(str(body.get("level") or "A0"))}, 200
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400


def build_automation_runs(q: dict) -> dict:
    store, *_ = _automation()
    if store is None:
        return {"ok": False, "reason": "自动化模块不可用", "items": []}
    try:
        limit = int((q.get("limit") or ["50"])[0])
    except (TypeError, ValueError):
        limit = 50
    return {"ok": True, "items": store.list_runs(limit)}


def build_fired_alerts(limit: int = 20) -> dict:
    """最近发过的告警。这是"我到底有没有收到"的唯一可靠答案。"""
    if _ledger is None:
        return {"ok": False, "reason": f"账本不可用：{_ledger_err}", "items": []}
    try:
        with _ledger.connect() as conn:
            rows = conn.execute(
                "SELECT kind, code, payload, channel, sent_at FROM alerts_sent "
                "ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "items": []}

    items = []
    for r in rows:
        try:
            payload = json.loads(r["payload"] or "{}")
        except (json.JSONDecodeError, TypeError):
            payload = {}
        items.append({
            "kind": r["kind"],
            "code": r["code"] or "",
            "title": payload.get("title") or "",
            "channel": r["channel"] or "",
            "sent_at": r["sent_at"] or "",
        })
    sched, serr = _scheduler()
    return {
        "ok": True,
        "items": items,
        "scheduler": sched.state() if sched else {"running": False, "reason": serr},
    }


def build_fired_alerts_q(q: dict) -> dict:
    raw = (q.get("limit") or ["20"])[0]
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        limit = 20
    return build_fired_alerts(limit)


def run_alert_tick(body: dict) -> tuple[dict, int]:
    """手动跑一轮。dry=true 只算不发 —— 用来回答"现在到底会发什么"。

    at / kinds 是给预演用的：想在下午三点看"晚上 15:35 会发什么"，
    或者只想看收盘报告而懒得连带查一遍行情，都需要这两个旋钮。
    """
    sched, err = _scheduler()
    if sched is None:
        return {"ok": False, "reason": f"告警调度不可用：{err}"}, 503
    dry = bool(body.get("dry"))

    now = None
    at = str(body.get("at") or "").strip()
    if at:
        if not _valid_hhmm(at):
            return {"ok": False, "reason": f"at 要是 HH:MM 的真实时间，收到 {at!r}"}, 400
        hh, mm = (int(x) for x in at.split(":"))
        now = datetime.now().replace(hour=hh, minute=mm, second=0, microsecond=0)

    kinds = body.get("kinds")
    if kinds is not None:
        if not isinstance(kinds, list) or not all(isinstance(k, str) for k in kinds):
            return {"ok": False, "reason": "kinds 要是字符串数组"}, 400
        bad = [k for k in kinds if k not in ALERT_KINDS]
        if bad:
            return {"ok": False, "reason": f"未知告警类型：{bad}（可选：{sorted(ALERT_KINDS)}）"}, 400

    try:
        return sched.tick(now=now, dry=dry, kinds=kinds), 200
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500


def build_alerts() -> dict:
    try:
        from app.core.config import settings

        persona = _persona()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "rules": []}

    # 通道可用性必须如实报：webhook 没配却显示"已启用"，等于骗用户
    configured = {
        "system": True,
        "feishu": bool(settings.feishu_webhook),
        "wecom": bool(settings.wecom_webhook),
        "serverchan": bool(settings.serverchan_key),
        # 邮件要「服务器 + 收件人」两个都齐才算能用 —— 只填了 host 发不出去
        "email": bool(settings.smtp_host and settings.smtp_to),
    }
    channel_hints = {
        "system": "始终可用，记录写在本地，面板可见",
        "feishu": "填 FEISHU_WEBHOOK（群机器人地址）",
        "wecom": "填 WECOM_WEBHOOK（群机器人地址）",
        "serverchan": "填 SERVERCHAN_KEY（微信推送）",
        "email": "填 SMTP_HOST / SMTP_USER / SMTP_PASSWORD / SMTP_TO",
    }
    rules = []
    for kind, label in ALERT_KINDS.items():
        cfg = persona.alerts.get(kind)
        rules.append({
            "kind": kind,
            "label": label,
            "enabled": bool(cfg.enabled) if cfg else False,
            "channels": list(cfg.channels) if cfg else ["system"],
            "ma": cfg.ma if cfg else 5,
            "time": cfg.time if cfg else "15:35",
            "fields": ALERT_FIELDS.get(kind, []),
            "present": cfg is not None,
        })
    sched, serr = _scheduler()
    st = sched.state() if sched else {}
    if sched is None:
        dispatcher = f"调度不可用：{serr}"
    elif st.get("running"):
        dispatcher = (
            f"常驻调度运行中（每 {st.get('tick_sec', 60)} 秒一次，"
            f"上次 {st.get('last_tick') or '还没跑过'}，已发 {st.get('sent', 0)} 条）"
        )
    else:
        dispatcher = "调度没在跑（只在这个面板服务里启动，重启应用会自动恢复）"

    return {
        "ok": True,
        "rules": rules,
        "channels": [
            # hint 两种情况都给：没配时告诉用户填哪个变量，配好了也说明它靠什么工作
            {"id": c, "configured": configured[c], "hint": channel_hints.get(c, "")}
            for c in ALERT_CHANNELS
        ],
        "quiet_hours": ["11:30-13:00", "22:00-08:00"],
        "dispatcher": dispatcher,
        "scheduler": st,
    }


def _valid_hhmm(s: str) -> bool:
    """真的校验时间，不是只校验"两位冒号两位"。

    第一版用 `\\d{2}:\\d{2}` 就放过了 `25:99` —— 这种正则只能保证形状像时间，
    保证不了它是一个时间。定时任务拿到 25:99 会在半夜静默不触发。
    """
    if not re.fullmatch(r"\d{2}:\d{2}", s):
        return False
    h, m = s.split(":")
    return 0 <= int(h) <= 23 and 0 <= int(m) <= 59


def patch_alert(kind: str, body: dict) -> tuple[dict, int]:
    try:
        from app.core.persona import AlertConfig, PersonaError

        persona = _persona()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 503

    if kind not in ALERT_KINDS:
        return {"ok": False, "reason": f"未知告警类型 {kind!r}（可选：{list(ALERT_KINDS)}）"}, 400

    old = persona.alerts.get(kind) or AlertConfig(enabled=False)
    ch = body.get("channels", list(old.channels))
    if not isinstance(ch, list):
        return {"ok": False, "reason": "channels 要是数组"}, 400
    bad = [c for c in ch if c not in ALERT_CHANNELS]
    if bad:
        return {"ok": False, "reason": f"未知通道 {bad}（可选：{list(ALERT_CHANNELS)}）"}, 400

    try:
        ma = int(body.get("ma", old.ma))
        if not (2 <= ma <= 250):
            raise PersonaError(f"均线周期要在 2~250，收到 {ma}")
        tm = str(body.get("time", old.time))
        if not _valid_hhmm(tm):
            raise PersonaError(f"时间要 HH:MM 且在 00:00~23:59 内，收到 {tm!r}")
        persona.alerts[kind] = AlertConfig(
            enabled=bool(body.get("enabled", old.enabled)),
            channels=tuple(ch) or ("system",),
            ma=ma,
            time=tm,
        )
        persona.validate()
        persona.save()
    except PersonaError as e:
        return {"ok": False, "reason": str(e)}, 400
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500

    return {"ok": True, "kind": kind, "rules": build_alerts().get("rules", [])}, 200


def build_onboard() -> dict:
    """首次启动引导的 4 步状态。

    判据全部来自**真实数据**，不是"点过就算完成"：
    跑没跑过复盘看报告文件，配没配档案看 persona 是否被改过默认值。
    """
    steps = []

    try:
        persona = _persona()
        custom = (
            persona.name not in ("我", "")
            or persona.capital != 100_000.0
            or bool(persona.watchlist)
            or bool(persona.params)
        )
        steps.append({
            "id": "profile",
            "title": "确认个人档案",
            "detail": persona.summary(),
            "done": custom,
            "hint": "档案直接参与计算（流动性下限、仓位上限、板块权限、排序加权），不是设置项。"
                    "改 %LOCALAPPDATA%\\AShareBang\\persona.yaml 或下面调参数都行。",
            "action": "strategy",
        })
    except Exception as e:  # noqa: BLE001
        steps.append({"id": "profile", "title": "确认个人档案", "detail": f"读不到：{e}",
                      "done": False, "hint": "", "action": "strategy"})

    path, trade_date = latest_report()
    steps.append({
        "id": "review",
        "title": "跑一次复盘",
        "detail": f"最新报告 {path.name}" if path else "还没有复盘报告",
        "done": path is not None,
        "hint": "在左侧对话里说「跑今天的复盘」，或直接点下面的按钮。首次建库约 4 分钟。",
        "action": "board",
    })

    try:
        n_pos = len(_ledger.list_positions("open")) if _ledger is not None else 0
    except Exception:  # noqa: BLE001
        n_pos = 0
    steps.append({
        "id": "position",
        "title": "记一笔持仓",
        "detail": f"当前 {n_pos} 笔持仓中" if n_pos else "账本还是空的",
        "done": n_pos > 0,
        "hint": "记下来的每一笔都会算盈亏和胜率。没有持仓也能用，但复盘时看不到自己的实战数据。",
        "action": "portfolio",
    })

    try:
        persona = _persona()
        any_alert = any(c.enabled for c in persona.alerts.values())
    except Exception:  # noqa: BLE001
        any_alert = False
    steps.append({
        "id": "alert",
        "title": "开一条告警",
        "detail": "已开" if any_alert else "全部关着",
        "done": any_alert,
        "hint": "跌破止损位该有人告诉你。注意：常驻调度还没接，规则能存但到点不会自动发。",
        "action": "alert",
    })

    done = sum(1 for s in steps if s["done"])
    return {"ok": True, "steps": steps, "done": done, "total": len(steps),
            "finished": done == len(steps)}


# ---------------------------------------------------------------------------
# 写：持仓的增删改
#
# 每个写函数返回 (payload, http_code)。业务校验失败一律 400 + 中文原因，
# 前端直接把 reason 显示在表单下面 —— 用户要知道"为什么不行"。
# ---------------------------------------------------------------------------


def _num(body: dict, key: str, required: bool = True) -> float | None:
    v = body.get(key)
    if v in (None, ""):
        if required:
            raise ValueError(f"缺少 {key}")
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} 必须是数字，收到 {v!r}") from None


def _int(body: dict, key: str, required: bool = True) -> int | None:
    v = body.get(key)
    if v in (None, ""):
        if required:
            raise ValueError(f"缺少 {key}")
        return None
    try:
        return int(float(v))
    except (TypeError, ValueError):
        raise ValueError(f"{key} 必须是整数，收到 {v!r}") from None


def _code(body: dict) -> str:
    raw = str(body.get("code") or "").strip()
    digits = re.sub(r"\D", "", raw)
    if len(digits) != 6:
        raise ValueError(f"股票代码要 6 位数字，收到 {raw!r}")
    return digits


def create_position(body: dict) -> tuple[dict, int]:
    ok, why = ledger_ready()
    if not ok:
        return {"ok": False, "reason": f"账本不可用：{why}"}, 503
    try:
        code = _code(body)
        price = _num(body, "price")
        qty = _int(body, "qty")
        if qty <= 0:
            raise ValueError("数量必须大于 0")
        if price <= 0:
            raise ValueError("价格必须大于 0")
        if qty % 100 != 0:
            raise ValueError(f"A 股买入必须是 100 股整数倍，收到 {qty}")
        open_date = str(body.get("open_date") or date.today())
        try:
            date.fromisoformat(open_date)
        except ValueError:
            raise ValueError(f"建仓日期格式要 YYYY-MM-DD，收到 {open_date!r}") from None
        pid = _ledger.add_position(
            code=code,
            name=str(body.get("name") or code),
            open_price=price,
            qty=qty,
            open_date=date.fromisoformat(open_date),
            stop_loss=_num(body, "stop_loss", required=False),
            target=_num(body, "target", required=False),
            note=str(body.get("note") or ""),
        )
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    return {"ok": True, "id": pid, "item": _ledger.get_position(pid)}, 201


def patch_position(pid: int, body: dict) -> tuple[dict, int]:
    ok, why = ledger_ready()
    if not ok:
        return {"ok": False, "reason": f"账本不可用：{why}"}, 503
    try:
        row = _ledger.update_position(
            pid,
            stop_loss=_num(body, "stop_loss", required=False),
            target=_num(body, "target", required=False),
            note=(str(body["note"]) if "note" in body else None),
        )
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    return {"ok": True, "item": row}, 200


def delete_position_route(pid: int) -> tuple[dict, int]:
    ok, why = ledger_ready()
    if not ok:
        return {"ok": False, "reason": f"账本不可用：{why}"}, 503
    if not _ledger.delete_position(pid):
        return {"ok": False, "reason": f"没有 id={pid} 的持仓"}, 404
    return {"ok": True, "id": pid}, 200


def buy_more(pid: int, body: dict) -> tuple[dict, int]:
    """加仓。走加权平均成本，手续费摊进成本。"""
    ok, why = ledger_ready()
    if not ok:
        return {"ok": False, "reason": f"账本不可用：{why}"}, 503
    try:
        price = _num(body, "price")
        qty = _int(body, "qty")
        if qty <= 0:
            raise ValueError("数量必须大于 0")
        if qty % 100 != 0:
            raise ValueError(f"A 股买入必须是 100 股整数倍，收到 {qty}")
        fee = _num(body, "fee", required=False)
        if fee is None:
            fee = _ledger.calc_fee(price, qty, "buy")
        with _ledger.connect() as conn:
            _ledger._ensure_extra_columns(conn)
            res = _ledger._recalc_after_buy(conn, pid, price, qty, fee)
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    return {"ok": True, "result": res, "item": _ledger.get_position(pid)}, 200


def sell_part(pid: int, body: dict) -> tuple[dict, int]:
    """减仓。卖光自动转已平仓；当日买入的部分不可卖（T+1）。"""
    ok, why = ledger_ready()
    if not ok:
        return {"ok": False, "reason": f"账本不可用：{why}"}, 503
    try:
        price = _num(body, "price")
        qty = _int(body, "qty")
        fee = _num(body, "fee", required=False)
        res = _ledger.reduce_position(
            pid, price, qty,
            fee=fee,
            exit_reason=str(body.get("exit_reason") or ""),
        )
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    return {"ok": True, "result": res, "item": _ledger.get_position(pid)}, 200


def set_disposition_route(rec_id: int, body: dict) -> tuple[dict, int]:
    ok, why = ledger_ready()
    if not ok:
        return {"ok": False, "reason": f"账本不可用：{why}"}, 503
    d = str(body.get("disposition") or "")
    if d not in DISPOSITIONS:
        return {"ok": False, "reason": f"disposition 只能是 {'/'.join(DISPOSITIONS)}，收到 {d!r}"}, 400
    try:
        with _ledger.connect() as conn:
            cur = conn.execute(
                "UPDATE recommendations SET disposition=? WHERE id=?", (d, rec_id)
            )
            if cur.rowcount == 0:
                return {"ok": False, "reason": f"没有 id={rec_id} 的推荐"}, 404
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500
    return {"ok": True, "id": rec_id, "disposition": d}, 200


def disposition_by_code(body: dict) -> tuple[dict, int]:
    """按 (交易日, 代码) 记录处置。

    榜单页拿到的是**复盘报告里的条目**，不是数据库行，所以没有 recommendations.id。
    多一条按业务键写入的路径，界面就不用为了一个按钮先去查一遍 id。
    """
    ok, why = ledger_ready()
    if not ok:
        return {"ok": False, "reason": f"账本不可用：{why}"}, 503
    d = str(body.get("disposition") or "")
    if d not in DISPOSITIONS:
        return {"ok": False, "reason": f"disposition 只能是 {'/'.join(DISPOSITIONS)}，收到 {d!r}"}, 400
    day = str(body.get("trade_date") or "").strip()
    try:
        date.fromisoformat(day)
    except ValueError:
        return {"ok": False, "reason": f"trade_date 要 YYYY-MM-DD，收到 {day!r}"}, 400
    try:
        code = _code(body)
    except ValueError as e:
        return {"ok": False, "reason": str(e)}, 400
    try:
        strategy_id = str(body.get("strategy_id") or "aaagu-core")
        with _ledger.connect() as conn:
            conn.execute(
                """INSERT INTO recommendations
                   (trade_date,code,name,strategy_id,strategy_version,score,score_basis,
                    hit_formulas,mode,entry_low,entry_high,stop_loss,reasons,disposition,generated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
                   ON CONFLICT(trade_date,code,strategy_id) DO UPDATE SET
                     disposition=excluded.disposition,
                     name=COALESCE(NULLIF(excluded.name,''), recommendations.name)""",
                (day, code, str(body.get("name") or ""), strategy_id,
                 str(body.get("strategy_version") or ""), body.get("score"),
                 body.get("score_basis"), ",".join(body.get("hit_formulas") or []),
                 str(body.get("mode") or ""), body.get("entry_low"), body.get("entry_high"),
                 body.get("stop_loss"), json.dumps(body.get("reasons") or {}, ensure_ascii=False), d),
            )
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}, 500
    return {"ok": True, "trade_date": day, "code": code, "disposition": d}, 200


# ---------------------------------------------------------------------------
# 前端加载证据：浏览器侧代码执行时打一个点
#
# 为什么要这个：面板到底有没有被浏览器加载，靠截图和读 HTML 都证明不了
# （Electron 的页面是 JS 渲染的，HTML 里没有面板内容）。让 client.js 在
# apply 里发一次请求，服务端收到就说明"注册代码真的在浏览器里跑过了"。
# ---------------------------------------------------------------------------


def record_boot(body: dict) -> tuple[dict, int]:
    """记一行上报。

    除了已知字段，**其余字段也原样保留** —— 第一版只挑固定几个键写，
    结果新加的 `health` 自检结果被静默吞掉，看起来像"前端没传"，
    查了半天才发现是服务端丢了。诊断日志就该照单全收。
    """
    line: dict = {"at": datetime.now().isoformat(timespec="seconds")}
    line["via"] = body.get("via") or "POST"
    for k, v in body.items():
        if k == "via":
            continue
        line[str(k)[:40]] = str(v)[:200] if v is not None else None
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with BOOT_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass  # 证据链是辅助手段，写不了不影响面板
    return {"ok": True, "recorded": line}, 200


def record_boot_get(q: dict) -> dict:
    """GET 版上报：**不需要预检**，因此不受 CORS 影响。

    为什么两条通道都要有：POST 带自定义头会先发 OPTIONS 预检，
    如果哪天跨源配置又出问题，POST 会被浏览器静默拦掉、日志一个字都没有，
    看起来就像"面板没加载"。GET 是简单请求，一定发得出去 ——
    只要服务端收到，就证明浏览器里那段代码真的执行了。

    这个接口只写一行诊断日志、不改任何业务数据，所以不需要写操作那三道校验。
    """
    payload = {k: (v[0] if v else "") for k, v in q.items()}
    payload["via"] = "GET"
    record_boot(payload)
    return {"ok": True}


def build_boot_report() -> dict:
    lines: list[dict] = []
    if BOOT_LOG.is_file():
        try:
            for raw in BOOT_LOG.read_text(encoding="utf-8").splitlines()[-50:]:
                if raw.strip():
                    lines.append(json.loads(raw))
        except (OSError, json.JSONDecodeError):
            pass
    return {"ok": True, "count": len(lines), "lines": lines}


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------

GET_ROUTES: dict[str, object] = {
    "/api/health": lambda q: build_health(),
    "/api/data-health": lambda q: build_data_health(),
    "/api/board": lambda q: build_board(),
    "/api/positions": build_positions,
    "/api/recommendations": build_recommendations,
    "/api/booted": lambda q: build_boot_report(),
    "/api/booted/ping": record_boot_get,
    "/api/strategies": lambda q: build_strategies(),
    "/api/strategies/compare": build_strategy_compare,
    "/api/diagnose": build_diagnose,
    "/api/alerts": lambda q: build_alerts(),
    "/api/alerts/fired": build_fired_alerts_q,
    "/api/onboard": lambda q: build_onboard(),
    "/api/ifind/status": lambda q: build_ifind_status(),
    "/api/llm/status": lambda q: build_llm_status(),
    "/api/ifind/tools": build_ifind_tools,
    "/api/skills": lambda q: build_skill_list(),
    "/api/skills/template": lambda q: build_skill_template(),
    "/api/license/status": lambda q: build_license_status(),
    "/api/release": lambda q: build_release(),
    "/api/automation": lambda q: build_automation(),
    "/api/automation/runs": build_automation_runs,
    "/api/strategy-registry": lambda q: build_strategy_registry(),
    "/api/strategy-registry/versions": build_strategy_versions,
    "/api/execution": lambda q: build_execution(),
    "/api/finrag": build_finrag,
    "/api/finrag/search": search_finrag,
    "/api/finrag/context": context_finrag,
}

POS_RE = re.compile(r"^/api/positions/(\d+)$")
POS_ACTION_RE = re.compile(r"^/api/positions/(\d+)/(buy|sell)$")
REC_DISPO_RE = re.compile(r"^/api/recommendations/(\d+)/disposition$")
STRAT_PARAMS_RE = re.compile(r"^/api/strategies/([A-Za-z0-9_\-]{1,64})/params$")
STRAT_RERUN_RE = re.compile(r"^/api/strategies/([A-Za-z0-9_\-]{1,64})/rerun$")
RERUN_JOB_RE = re.compile(r"^/api/strategies/jobs/([0-9a-f]{6,32})$")
ALERT_RE = re.compile(r"^/api/alerts/([a-z_]{1,32})$")
SKILL_RE = re.compile(r"^/api/skills/([a-z0-9_-]{2,49})$")
AUTO_TASK_RUN_RE = re.compile(r"^/api/automation/tasks/([A-Za-z0-9_-]{1,64})/run$")
AUTO_TASK_RE = re.compile(r"^/api/automation/tasks/([A-Za-z0-9_-]{1,64})$")
AUTO_TARGET_RE = re.compile(r"^/api/automation/targets/([A-Za-z0-9_-]{1,64})$")
AUTO_CHANNEL_RE = re.compile(r"^/api/automation/channels/([A-Za-z0-9_-]{1,64})$")
AUTO_CHANNEL_TEST_RE = re.compile(r"^/api/automation/channels/([A-Za-z0-9_-]{1,64})/test$")

WRITE_HEADER = "X-AShare-Panel"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}

# 个人处置的合法取值。它同时是个人化学习的数据源 ——
# 采纳/跳过的统计会进 persona，影响下一轮排序。
DISPOSITIONS = ("pending", "adopted", "skipped", "watch", "rejected")

# 个股诊断要联网取日线，一次 1~3 秒。点两下不该拉两次数据，
# 但缓存时间也不能长 —— 盘中价格会变，拿旧结论看盘是危险的。
_DIAG_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
DIAG_TTL = 90.0

# 面板页面的来源**不是** http://127.0.0.1，而是 Electron 的自定义协议
# `dsh-app://app`（桌面壳用 protocol.handle 把前端挂在它下面）。
# 只放行回环地址会让面板自己的每一个请求都被 CORS 挡掉 —— 界面看起来
# 就是"连不上数据服务"，而且写操作的上报日志一个字都不会有。
DESKTOP_ORIGINS = {"dsh-app://app"}


def origin_allowed(origin: str | None) -> bool:
    if not origin:
        return False
    if origin in DESKTOP_ORIGINS:
        return True
    try:
        host = urlparse(origin).hostname or ""
    except ValueError:
        return False
    return host in LOOPBACK_HOSTS


class Handler(BaseHTTPRequestHandler):
    server_version = "ASharePanel/0.2"
    protocol_version = "HTTP/1.1"

    # -- 基础设施 ---------------------------------------------------------

    def _cors(self) -> None:
        """只回显受信任的来源。

        写成 `*` 会让任意网页都能读这个服务的返回（持仓、盈亏都是隐私）。
        面板页面的来源是桌面壳的 `dsh-app://app`，加上回环地址就够用。
        """
        origin = self.headers.get("Origin") or ""
        if origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", f"Content-Type, {WRITE_HEADER}")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _check_write_origin(self) -> tuple[bool, str]:
        """写操作的来源校验。三道，任何一道不过就拒。

        1. Host 必须是回环 —— 防 DNS rebinding（恶意域名解析到 127.0.0.1）。
        2. Origin 必须是受信任的本地页面（回环地址或桌面壳的 dsh-app://app）
           —— 防任意网站跨源调这个服务。
        3. 必须带自定义头 —— 强制浏览器发预检，普通 <form> POST 打不进来。

        诚实边界：`dsh-app://app` 是个 scheme 名，本机上任何能注册同名 scheme
        的程序都能冒充它。但那种程序本来就能直接改 ledger.db，这条防线
        挡的是**网页**，不是本机进程。
        """
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host and host not in {"127.0.0.1", "localhost", "::1"}:
            return False, f"Host 不是回环地址：{host!r}"
        origin = self.headers.get("Origin")
        if origin and not origin_allowed(origin):
            return False, f"来源不被允许：{origin!r}"
        if self.headers.get(WRITE_HEADER) != "1":
            return False, f"缺少 {WRITE_HEADER}: 1 请求头"
        return True, ""

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        if n > 256 * 1024:
            raise ValueError("请求体过大")
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError(f"请求体不是合法 JSON：{e}") from None
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    # -- 方法 -------------------------------------------------------------

    def do_OPTIONS(self) -> None:  # noqa: N802 — BaseHTTPRequestHandler 的约定
        self.send_response(204)
        self._cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", f"Content-Type, {WRITE_HEADER}")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        u = urlparse(self.path)
        route = u.path.rstrip("/") or "/"
        q = parse_qs(u.query)
        try:
            m = POS_RE.match(route)
            if m:
                self._send(200, build_position(int(m.group(1))))
                return
            m = RERUN_JOB_RE.match(route)
            if m:
                self._send(200, get_rerun_job(m.group(1)))
                return
            fn = GET_ROUTES.get(route)
            if fn is None:
                m = SKILL_RE.match(route)
                if m:
                    self._send(200, build_skill_get(m.group(1)))
                    return
                self._send(404, {"ok": False, "reason": f"没有这个接口：{route}"})
                return
            self._send(200, fn(q))  # type: ignore[operator]
        except Exception as e:  # noqa: BLE001 — 面板不能因为一个接口挂掉就白屏
            self._send(200, {"ok": False, "reason": f"服务内部错误：{type(e).__name__}: {e}"})

    def _write(self, fn, *args) -> None:
        good, why = self._check_write_origin()
        if not good:
            self._send(403, {"ok": False, "reason": why})
            return
        try:
            body = self._body()
        except ValueError as e:
            self._send(400, {"ok": False, "reason": str(e)})
            return
        try:
            payload, code = fn(*args, body)
        except Exception as e:  # noqa: BLE001
            self._send(500, {
                "ok": False,
                "reason": f"服务内部错误：{type(e).__name__}: {e}",
                "trace": traceback.format_exc(limit=3),
            })
            return
        self._send(code, payload)

    def do_POST(self) -> None:  # noqa: N802
        route = urlparse(self.path).path.rstrip("/")
        if route == "/api/positions":
            self._write(lambda b: create_position(b))
            return
        if route == "/api/booted":
            self._write(lambda b: record_boot(b))
            return
        m = POS_ACTION_RE.match(route)
        if m:
            pid, act = int(m.group(1)), m.group(2)
            self._write(buy_more if act == "buy" else sell_part, pid)
            return
        m = REC_DISPO_RE.match(route)
        if m:
            self._write(set_disposition_route, int(m.group(1)))
            return
        if route == "/api/recommendations/disposition":
            self._write(lambda b: disposition_by_code(b))
            return
        m = STRAT_RERUN_RE.match(route)
        if m:
            self._write(start_rerun, m.group(1))
            return
        if route == "/api/alerts/tick":
            self._write(run_alert_tick)
            return
        if route == "/api/llm/config":
            self._write(save_llm_config)
            return
        if route == "/api/llm/test":
            self._write(test_llm_config)
            return
        if route == "/api/llm/clear":
            self._write(clear_llm_config)
            return
        if route == "/api/llm/active":
            self._write(set_active_llm)
            return
        if route == "/api/llm/delete":
            self._write(delete_llm)
            return
        if route == "/api/ifind/config":
            self._write(save_ifind_config)
            return
        if route == "/api/ifind/test":
            self._write(test_ifind)
            return
        if route == "/api/ifind/clear":
            self._write(clear_ifind)
            return
        if route == "/api/ifind/smart-select":
            self._write(smart_select_ifind)
            return
        if route == "/api/ifind/call":
            self._write(call_ifind)
            return
        if route == "/api/pick-today":
            self._write(pick_today_route)
            return
        if route == "/api/backtest":
            self._write(run_backtest)
            return
        if route == "/api/smart-fallback":
            self._write(free_smart_pick)
            return
        if route == "/api/skills/compile":
            self._write(compile_skill_route)
            return
        if route == "/api/skills/save":
            self._write(save_skill_route)
            return
        if route == "/api/skills/activate":
            self._write(activate_skill_route)
            return
        if route == "/api/license/activate":
            self._write(activate_license_route)
            return
        if route == "/api/license/activate-online":
            self._write(activate_license_online_route)
            return
        m = AUTO_TASK_RUN_RE.match(route)
        if m:
            self._write(lambda b: run_automation_task(m.group(1), b))
            return
        if route == "/api/automation/tasks":
            self._write(save_automation_task)
            return
        if route == "/api/automation/targets":
            self._write(save_watch_target)
            return
        if route == "/api/automation/channels":
            self._write(save_push_channel)
            return
        m = AUTO_CHANNEL_TEST_RE.match(route)
        if m:
            self._write(lambda b: test_push_channel(m.group(1)))
            return
        if route == "/api/automation/authorization":
            self._write(save_authorization)
            return
        if route == "/api/strategy-registry/import-index":
            self._write(import_strategy_index)
            return
        if route == "/api/strategy-registry/install":
            self._write(install_strategy)
            return
        if route == "/api/strategy-registry/toggle":
            self._write(toggle_strategy)
            return
        if route == "/api/strategy-registry/sync":
            self._write(sync_strategy_registry)
            return
        if route == "/api/strategy-registry/purchase":
            self._write(purchase_strategy)
            return
        if route == "/api/strategy-registry/review":
            self._write(review_strategy)
            return
        if route == "/api/strategy-registry/metrics":
            self._write(save_strategy_metrics)
            return
        if route == "/api/strategy-registry/orders/create":
            self._write(create_strategy_order)
            return
        if route == "/api/strategy-registry/orders/confirm":
            self._write(confirm_strategy_order)
            return
        if route == "/api/strategy-registry/orders/refund":
            self._write(refund_strategy_order)
            return
        if route == "/api/execution/intents":
            self._write(create_execution_intent)
            return
        if route == "/api/execution/brokers":
            self._write(add_execution_broker)
            return
        if route == "/api/finrag/ingest":
            self._write(ingest_finrag)
            return
        if route == "/api/finrag/ingest-url":
            self._write(ingest_finrag_url)
            return
        if route == "/api/execution/tick":
            self._write(tick_execution)
            return
        if route == "/api/execution/refresh":
            self._write(refresh_execution_intent)
            return
        if route == "/api/execution/refresh-all":
            self._write(refresh_all_execution)
            return
        if route.startswith("/api/execution/brokers/") and route.endswith("/test"):
            self._write(lambda b, bid=route.split("/")[-2]: test_execution_broker(bid, b))
            return
        if route.startswith("/api/execution/brokers/") and route.endswith("/enable"):
            self._write(lambda b, bid=route.split("/")[-2]: enable_execution_broker(bid, b))
            return
        if route.startswith("/api/execution/brokers/") and route.endswith("/bind"):
            self._write(lambda b, bid=route.split("/")[-2]: bind_execution_account(bid, b))
            return
        if route.startswith("/api/execution/intents/") and route.endswith("/confirm"):
            self._write(lambda b, iid=route.split("/")[-2]: confirm_execution_intent(iid, b))
            return
        if route.startswith("/api/execution/intents/") and route.endswith("/cancel"):
            self._write(lambda b, iid=route.split("/")[-2]: cancel_execution_intent(iid, b))
            return
        self._send(404, {"ok": False, "reason": f"没有这个接口：{route}"})

    def do_PATCH(self) -> None:  # noqa: N802
        route = urlparse(self.path).path.rstrip("/")
        m = POS_RE.match(route)
        if m:
            self._write(patch_position, int(m.group(1)))
            return
        m = STRAT_PARAMS_RE.match(route)
        if m:
            self._write(patch_strategy_params, m.group(1))
            return
        m = ALERT_RE.match(route)
        if m:
            self._write(patch_alert, m.group(1))
            return
        self._send(404, {"ok": False, "reason": f"没有这个接口：{route}"})

    def do_DELETE(self) -> None:  # noqa: N802
        route = urlparse(self.path).path.rstrip("/")
        if route.startswith("/api/finrag/docs/"):
            self._write(lambda b, did=route.rsplit("/", 1)[-1]: delete_finrag_doc(did))
            return
        m = POS_RE.match(route)
        if m:
            self._write(lambda pid, b: delete_position_route(pid), int(m.group(1)))
            return
        m = AUTO_TASK_RE.match(route)
        if m:
            self._write(lambda b: delete_automation_task(m.group(1)))
            return
        m = AUTO_TARGET_RE.match(route)
        if m:
            self._write(lambda b: delete_watch_target(m.group(1)))
            return
        m = AUTO_CHANNEL_RE.match(route)
        if m:
            self._write(lambda b: delete_push_channel(m.group(1)))
            return
        self._send(404, {"ok": False, "reason": f"没有这个接口：{route}"})

    def log_message(self, fmt: str, *args) -> None:
        # 默认实现往 stderr 打日志，被 Electron 收进日志文件会污染。
        pass


class PanelServer(ThreadingHTTPServer):
    """端口被占用时必须**报错**，不能"看起来绑成功了"。

    Python 的 `HTTPServer.allow_reuse_address = 1` 在 Linux 上是好事
    （TIME_WAIT 能立刻重用），但 Windows 的 `SO_REUSEADDR` 语义完全不同：
    它允许两个进程同时绑同一个端口，后绑的那个照样成功返回，
    而连接实际被**先绑的那个**接走。

    后果是：上一版残留的面板服务还在跑，新服务照样启动成功、日志一切正常，
    但浏览器连到的是旧服务 —— 于是"代码改了、界面没变"，
    查半天以为改动没生效。这个坑真踩过一次，所以这里显式关掉。
    """

    allow_reuse_address = False
    daemon_threads = True


def _pid_alive(pid: int) -> bool:
    """判断某个进程还在不在。用于宿主退出时把自己也收掉。"""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes

    k32 = ctypes.windll.kernel32
    SYNCHRONIZE = 0x00100000
    handle = k32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        # 87 = ERROR_INVALID_PARAMETER，说明这个 pid 根本不存在。
        # 其它错误（比如权限不足）说明进程大概率还活着，别误杀。
        return k32.GetLastError() != 87
    try:
        # WAIT_OBJECT_0(0) = 已退出；WAIT_TIMEOUT(258) = 还在跑
        return k32.WaitForSingleObject(handle, 0) == 0x102
    finally:
        k32.CloseHandle(handle)


def start_parent_watchdog(httpd) -> bool:
    """宿主进程没了就自己退出。

    为什么要这个：插件用 spawn 拉起面板服务，正常退出时 cordis 的 effect
    清理会 kill 掉子进程。但应用被强杀、渲染进程崩、effect 没跑到的时候，
    这个 python 进程会活下来继续占着 8765。下一次启动的新服务要么绑不上端口
    （见 PanelServer 的说明），要么前端连到旧服务上 —— 表现为"改了代码没生效"。
    与其依赖上层一定收得干净，不如自己看住父进程。
    """
    raw = (os.environ.get("ASHARE_PARENT_PID") or "").strip()
    if not raw.isdigit():
        return False
    pid = int(raw)
    if pid <= 0 or pid == os.getpid():
        return False

    def loop() -> None:
        while True:
            time.sleep(5)
            if not _pid_alive(pid):
                print("[ashare-panel] 宿主进程已退出，面板服务随之退出", flush=True)
                try:
                    httpd.shutdown()      # 让 serve_forever 返回，走正常收尾
                except Exception:         # noqa: BLE001
                    os._exit(0)
                return

    threading.Thread(target=loop, daemon=True).start()
    return True


def serve(port: int) -> None:
    try:
        httpd = PanelServer(("127.0.0.1", port), Handler)
    except OSError as e:
        # 10048 = WSAEADDRINUSE。说清楚是谁占着，别让人再去查代码。
        print(
            f"[ashare-panel] 端口 {port} 已被占用，本次不启动（{e}）。"
            "通常是上一版残留的面板服务还在跑，重启应用或结束那个 python 进程即可。",
            flush=True,
        )
        raise SystemExit(3)
    actual = httpd.server_address[1]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        PORT_FILE.write_text(str(actual), encoding="utf-8")
    except OSError:
        pass  # 端口文件只是给外部探测用，写不了不影响服务
    print(f"[ashare-panel] http://127.0.0.1:{actual}", flush=True)
    if start_parent_watchdog(httpd):
        print("[ashare-panel] 已看住宿主进程，宿主退出时本服务会自动结束", flush=True)

    # 告警调度随面板服务一起起来。它自己会先等 20 秒再开始，
    # 不会和数据源的预热抢资源；起不来也不影响面板本身可用。
    sched, serr = _scheduler()
    if sched is not None:
        try:
            sched.start()
            print("[ashare-panel] 告警调度已启动", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[ashare-panel] 告警调度启动失败：{e}", flush=True)
    else:
        print(f"[ashare-panel] 告警调度不可用：{serr}", flush=True)

    auto_store, auto_sched, _, _, auto_err = _automation()
    if auto_sched is not None:
        try:
            auto_sched.start()
            print("[ashare-panel] 金融自动化调度已启动", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[ashare-panel] 金融自动化调度启动失败：{e}", flush=True)
    else:
        print(f"[ashare-panel] 金融自动化不可用：{auto_err}", flush=True)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if sched is not None:
            try:
                sched.stop()
            except Exception:  # noqa: BLE001
                pass
        if auto_sched is not None:
            try:
                auto_sched.stop()
            except Exception:  # noqa: BLE001
                pass
        httpd.server_close()
        try:
            if PORT_FILE.read_text(encoding="utf-8").strip() == str(actual):
                PORT_FILE.unlink()
        except OSError:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("ASHARE_PANEL_PORT", DEFAULT_PORT)))
    ap.add_argument("--once", action="store_true", help="自检：打印 /api/board 的摘要后退出")
    args = ap.parse_args()

    if args.once:
        board = build_board()
        print(json.dumps(board, ensure_ascii=False, indent=2)[:1200])
        ok, why = ledger_ready()
        print(f"\nledger_ready={ok} {why}")
        if ok:
            print(json.dumps(_ledger.portfolio(), ensure_ascii=False))
        return 0 if board.get("items") is not None else 1

    # 端口顺延：8765 被别的程序占了就往后找。用户机器上什么都可能占端口，
    # 直接失败会让面板永久打不开，而顺延一次就能起来。
    if args.port != 0:
        for p in range(args.port, args.port + 12):
            try:
                serve(p)
                return 0
            except OSError:
                continue
        print(f"[ashare-panel] {args.port}~{args.port + 11} 全部被占用", file=sys.stderr)
        return 1
    serve(0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
