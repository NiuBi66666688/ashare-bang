"""快通道：从 iFinD 选股到 3–5 张可执行卡片。

设计目标（见 docs/A股帮-最终产品方案-v1.0.md）：
- 热路径 <1s、冷启动 <3s；
- 不让 LLM 参与关键路径；
- 先用当前策略的参数生成 iFinD 选股条件，再用实时行情做快评分；
- 日线公式/深度分析留给后台，不阻塞第一张卡片。

诚实边界：
- 快通道只用实时行情字段（价格/涨幅/成交额/换手/量比/市值）评分；
- 这不是 8 公式的完整复算；卡片会标注“快筛”，深度验证由后续任务补齐。
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from datetime import date, datetime
from typing import Any

from app.core.config import resolve_strategy_dir
from app.core.persona import load_persona_or_default
from app.datasource.ifind_mcp import IfindClient, IfindError, get_client
from app.strategy.manifest import StrategyRegistry

QUOTE_INDICATORS = "最新价,涨跌幅,成交量,成交额,换手率,量比,总市值,流通市值,市盈率TTM"
SEARCH_TTL = 60.0
QUOTE_TTL = 3.0
MAX_CODES = 60
BATCH = 10

_CACHE_LOCK = threading.Lock()
# key 里带 id(client)：换 key/换账号后不会命中旧缓存
_SEARCH_CACHE: dict[tuple[int, str], tuple[float, dict[str, Any]]] = {}
_QUOTE_CACHE: dict[tuple[int, tuple[str, ...]], tuple[float, dict[str, Any]]] = {}


class PickTodayError(RuntimeError):
    pass


def _cache_get(cache: dict, key, ttl: float):
    with _CACHE_LOCK:
        item = cache.get(key)
        if not item:
            return None
        ts, value = item
        if time.monotonic() - ts > ttl:
            cache.pop(key, None)
            return None
        return value


def _cache_set(cache: dict, key, value):
    with _CACHE_LOCK:
        if len(cache) > 200:
            cache.clear()
        cache[key] = (time.monotonic(), value)


def _num(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(",", "").replace("%", "")
    mult = 1.0
    if s.endswith("亿"):
        s, mult = s[:-1], 1e8
    elif s.endswith("万"):
        s, mult = s[:-1], 1e4
    try:
        return float(s) * mult
    except ValueError:
        return default


def _yi(value: Any) -> float:
    """归一化成“亿”。iFinD 有的字段给元，有的给亿。"""
    n = _num(value, 0.0)
    if n <= 0:
        return 0.0
    if n > 1e6:       # 元
        return n / 1e8
    return n           # 已经是亿


def _code_of(row: dict[str, Any]) -> str:
    for key in ("thscode", "code", "股票代码", "证券代码", "ticker", "symbol"):
        raw = str(row.get(key) or "").strip()
        if not raw:
            continue
        m = re.search(r"(\d{6})", raw)
        if m:
            return m.group(1)
    return ""


def _name_of(row: dict[str, Any]) -> str:
    for key in ("name", "股票简称", "证券简称", "short_name", "股票名称"):
        v = row.get(key)
        if v:
            return str(v).strip()
    return ""


def _walk_rows(obj: Any):
    if isinstance(obj, list):
        for item in obj:
            yield from _walk_rows(item)
        return
    if not isinstance(obj, dict):
        return
    code = _code_of(obj)
    if code:
        yield obj
        return
    for key in ("items", "data", "result", "tables", "rows", "list", "content"):
        if key in obj:
            yield from _walk_rows(obj[key])


def _extract_codes(result: dict[str, Any]) -> list[dict[str, str]]:
    """从 search_stocks 的 parsed/text 中尽力提取代码+名称。"""
    rows: list[dict[str, str]] = []
    seen: set[str] = set()

    parsed = result.get("parsed")
    for row in _walk_rows(parsed):
        code = _code_of(row)
        if code and code not in seen:
            seen.add(code)
            rows.append({"code": code, "name": _name_of(row)})
    if rows:
        return rows[:MAX_CODES]

    text = str(result.get("text") or "")
    for m in re.finditer(r"(?<!\d)(\d{6})(?:\.(SH|SZ|BJ))?", text):
        code = m.group(1)
        if code not in seen:
            seen.add(code)
            rows.append({"code": code, "name": ""})
        if len(rows) >= MAX_CODES:
            break
    return rows


def _quote_rows(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in _walk_rows(result.get("parsed")):
        code = _code_of(row)
        if not code:
            continue
        out[code] = row

    if out:
        return out

    # 兜底：文本里常见 “600519.SH 贵州茅台 1452 0.38 ...”
    for line in str(result.get("text") or "").splitlines():
        m = re.search(r"(?<!\d)(\d{6})(?:\.(SH|SZ|BJ))?", line)
        if not m:
            continue
        parts = re.split(r"\s+", line.strip())
        row: dict[str, Any] = {"code": m.group(1), "name": parts[1] if len(parts) > 1 else ""}
        nums = [_num(p) for p in parts[2:] if re.fullmatch(r"-?\d+(?:\.\d+)?%?", p)]
        if nums:
            row["最新价"] = nums[0]
        if len(nums) > 1:
            row["涨跌幅"] = nums[1]
        out[m.group(1)] = row
    return out


def _pick_value(row: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in row and row[k] not in (None, ""):
            return row[k]
    return None


def _limit_up_threshold(code: str, name: str = "") -> float:
    if "ST" in str(name).upper() or "退" in str(name):
        return 4.8
    if str(code).startswith(("30", "68")):
        return 19.5
    if str(code).startswith(("8", "4")):
        return 29.5
    return 9.7


def _build_query(params: dict[str, Any]) -> str:
    price_max = _num(params.get("price_max"), 0)
    mv_max = _num(params.get("float_mv_max"), 0)
    turnover_min = _num(params.get("turnover_min"), 0)
    board = str(params.get("board") or "main")
    parts = ["A股"]
    if params.get("exclude_st", True):
        parts.append("非ST")
    if board == "main":
        parts.append("主板")
    if price_max > 0:
        parts.append(f"股价小于等于{price_max:g}元")
    if mv_max > 0:
        parts.append(f"流通市值小于等于{mv_max:g}亿")
    if turnover_min > 0:
        parts.append(f"成交额大于等于{turnover_min:g}亿")
    return "，".join(parts)


def _load_params(strategy: str, store: Any | None = None) -> tuple[dict[str, Any], Any, dict[str, Any] | None]:
    persona = load_persona_or_default()

    # 客户自己的 skill.md 编译结果优先
    try:
        from app.strategy.skill_compiler import SkillStore

        st = store or SkillStore()
        custom = st.get(strategy)
    except Exception:
        custom = None
    if custom:
        spec = custom.get("spec") or {}
        u = spec.get("universe") or {}
        boards = u.get("boards") or ["main"]
        if isinstance(boards, str):
            boards = [boards]
        params = {
            "price_max": float(u.get("price_max", 12) or 12),
            "float_mv_max": float(u.get("float_mv_max", 100) or 100),
            "turnover_min": float(u.get("turnover_min", 10) or 10),
            "exclude_st": bool(u.get("exclude_st", True)),
            "board": "main" if "main" in boards else "all",
        }
        return params, persona, spec

    defaults: dict[str, Any] = {
        "price_max": 12.0,
        "float_mv_max": 100.0,
        "turnover_min": 10.0,
        "exclude_st": True,
        "board": "main",
    }
    try:
        reg = StrategyRegistry(resolve_strategy_dir())
        reg.scan()
        m = reg.get(strategy)
        if m:
            defaults.update({k: v.default for k, v in m.params_schema.items()})
    except Exception:
        pass
    params = persona.merged_params(strategy, defaults)
    return params, persona, None


def _quote_once(client: IfindClient, codes: list[str]) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for i in range(0, len(codes), BATCH):
        chunk = codes[i:i + BATCH]
        res = client.quotes(",".join(chunk), QUOTE_INDICATORS, "real_time")
        if not res.get("ok"):
            raise PickTodayError(res.get("reason") or "iFinD 行情返回失败")
        rows.update(_quote_rows(res))
    return rows


def _get_quotes(client: IfindClient, codes: list[str], use_cache: bool) -> tuple[dict[str, dict[str, Any]], float]:
    key = (id(client), tuple(codes))
    if use_cache:
        cached = _cache_get(_QUOTE_CACHE, key, QUOTE_TTL)
        if cached is not None:
            return cached, 0.0
    t0 = time.perf_counter()
    rows = _quote_once(client, codes)
    ms = (time.perf_counter() - t0) * 1000
    if use_cache:
        _cache_set(_QUOTE_CACHE, key, rows)
    return rows, ms


def _card(row: dict[str, Any], code: str, params: dict[str, Any], persona: Any, spec: dict[str, Any] | None = None) -> dict[str, Any] | None:
    name = _name_of(row)
    price = _num(_pick_value(row, "最新价", "last_price", "price", "现价"))
    pct = _num(_pick_value(row, "涨跌幅", "price_change_ratio_pct", "pct_chg", "涨幅"))
    amount_yi = _yi(_pick_value(row, "成交额", "turnover", "amount"))
    turnover = _num(_pick_value(row, "换手率", "turnover_rate", "hs"))
    volume_ratio = _num(_pick_value(row, "量比", "volume_ratio", "lb"))
    float_mv_yi = _yi(_pick_value(row, "流通市值", "float_mv", "流通市值(亿)"))
    as_of = str(_pick_value(row, "timestamp", "time", "时间") or "")

    if price <= 0:
        return None

    price_max = _num(params.get("price_max"), 0)
    mv_max = _num(params.get("float_mv_max"), 0)
    turnover_min = _num(params.get("turnover_min"), 0)
    board = str(params.get("board") or "main")
    exclude_st = bool(params.get("exclude_st", True))

    if price_max > 0 and price > price_max:
        return None
    if mv_max > 0 and float_mv_yi > 0 and float_mv_yi > mv_max:
        return None
    if turnover_min > 0 and amount_yi > 0 and amount_yi < turnover_min:
        return None
    if exclude_st and ("ST" in name.upper() or "退" in name):
        return None
    if board == "main" and not code.startswith(("60", "00")):
        return None

    missing: list[str] = []
    if amount_yi <= 0:
        missing.append("成交额")
    if float_mv_yi <= 0:
        missing.append("流通市值")
    if turnover <= 0:
        missing.append("换手率")
    if volume_ratio <= 0:
        missing.append("量比")

    pct_score = max(0.0, min(pct, 7.0)) / 7.0 * 25.0
    if pct > 9.5:
        pct_score *= 0.5
    amount_score = min(20.0, max(0.0, math.log10(max(amount_yi, 0.1) + 1.0) / 2.0 * 20.0))
    turnover_score = min(15.0, max(0.0, turnover) / 15.0 * 15.0)
    vr_score = min(15.0, max(0.0, volume_ratio) / 3.0 * 15.0)
    mv_score = 15.0 * max(0.0, 1.0 - float_mv_yi / mv_max) if mv_max > 0 and float_mv_yi > 0 else 0.0
    bonus = 5.0 if 1.0 <= pct <= 6.0 else 0.0
    score = round(pct_score + amount_score + turnover_score + vr_score + mv_score + bonus, 1)

    entry_low = round(price * 0.985, 2)
    entry_high = round(price * 1.005, 2)
    risk_cfg = (spec or {}).get("risk") or {}
    stop_pct = _num(risk_cfg.get("stop_pct"), 7.0) / 100.0
    stop_pct = min(max(stop_pct, 0.01), 0.20)
    stop = round(price * (1.0 - stop_pct), 2)
    if stop >= entry_low:
        stop = round(min(price * 0.99, entry_low - 0.01), 2)
    stop_dist = max(entry_high - stop, 0.01)
    capital = max(float(getattr(persona, "capital", 100000.0) or 100000.0), 10000.0)
    persona_cap = float(getattr(persona, "single_position_cap", lambda: 0.2)())
    spec_cap = _num(risk_cfg.get("single_position_cap"), persona_cap)
    single_cap = min(max(spec_cap, 0.05), 0.5)
    risk_per_trade = _num(risk_cfg.get("risk_per_trade"), 0.01)
    risk_per_trade = min(max(risk_per_trade, 0.001), 0.05)
    risk_amount = capital * risk_per_trade
    qty = int(risk_amount / stop_dist / 100) * 100
    cap_qty = int(capital * single_cap / max(entry_high, 0.01) / 100) * 100
    qty = max(100, min(qty, cap_qty)) if cap_qty >= 100 else 0
    position_pct = round(qty * entry_high / capital * 100, 1) if qty else 0.0

    reason_bits = [f"涨跌幅 {pct:.2f}%"]
    if volume_ratio > 0:
        reason_bits.append(f"量比 {volume_ratio:.2f}")
    if amount_yi > 0:
        reason_bits.append(f"成交额 {amount_yi:.2f} 亿")
    if float_mv_yi > 0:
        reason_bits.append(f"流通市值 {float_mv_yi:.1f} 亿")
    reason = "；".join(reason_bits) + "；符合当前策略参数"

    return {
        "code": code,
        "name": name or code,
        "price": round(price, 2),
        "pct_chg": round(pct, 2),
        "amount_yi": round(amount_yi, 2),
        "turnover": round(turnover, 2),
        "volume_ratio": round(volume_ratio, 2),
        "float_mv_yi": round(float_mv_yi, 2),
        "score": score,
        "entry_low": entry_low,
        "entry_high": entry_high,
        "stop_loss": stop,
        "qty": qty,
        "position_pct": position_pct,
        "reason": reason,
        "missing": missing,
        "as_of": as_of,
        "source": "ifind_fast",
    }


def _apply_ranking(cards: list[dict[str, Any]], ranking: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not ranking:
        return cards
    for c in cards:
        c["rank_score"] = 0.0
    for item in ranking:
        field = str(item.get("field") or "")
        weight = _num(item.get("weight"), 0.0)
        direction = str(item.get("direction") or "desc")
        vals = [abs(_num(c.get(field), 0.0)) for c in cards]
        maxv = max(vals) if vals else 0.0
        if maxv <= 0:
            continue
        for c in cards:
            norm = abs(_num(c.get(field), 0.0)) / maxv
            if direction == "asc":
                norm = 1.0 - norm
            c["rank_score"] = round(float(c.get("rank_score", 0.0)) + weight * norm, 2)
    return sorted(cards, key=lambda c: (-float(c.get("rank_score", 0.0)), -float(c.get("score", 0.0)), c["code"]))


def pick_today(
    *,
    strategy: str | None = None,
    top_n: int = 5,
    query: str | None = None,
    client: IfindClient | None = None,
    use_cache: bool = True,
    store: Any | None = None,
) -> dict[str, Any]:
    """快通道：iFinD 选股 → 批量行情 → 快评分 → 3–5 张卡。"""
    t0 = time.perf_counter()
    top_n = max(1, min(int(top_n or 5), 10))
    client = client or get_client()
    if not getattr(client, "configured", False):
        raise PickTodayError("未配置 iFinD MCP 密钥，请先到「数据源」页配置")

    from app.strategy.skill_compiler import SkillStore

    st = store or SkillStore()
    strategy = strategy or st.active()
    if strategy != "aaagu-core" and not st.get(strategy):
        raise PickTodayError(f"没有这个策略：{strategy}")
    params, persona, spec = _load_params(strategy, st)
    q = (query or "").strip() or (spec or {}).get("query") or _build_query(params)

    search_ms = 0.0
    search = None
    search_key = (id(client), q)
    if use_cache:
        search = _cache_get(_SEARCH_CACHE, search_key, SEARCH_TTL)
    if search is None:
        ts = time.perf_counter()
        search = client.smart_select(q)
        search_ms = (time.perf_counter() - ts) * 1000
        if not search.get("ok"):
            raise PickTodayError(search.get("reason") or "iFinD 选股返回失败")
        if use_cache:
            _cache_set(_SEARCH_CACHE, search_key, search)

    candidates = _extract_codes(search)
    if not candidates:
        return {
            "ok": False,
            "strategy": strategy,
            "query": q,
            "reason": "iFinD 选股没有返回可识别的股票代码；请检查条件或账号权限",
            "elapsed_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)},
        }

    codes = [c["code"] for c in candidates]
    name_map = {c["code"]: c.get("name") or "" for c in candidates}
    quotes_ms = 0.0
    try:
        rows, quotes_ms = _get_quotes(client, codes, use_cache)
    except (IfindError, PickTodayError) as e:
        raise PickTodayError(str(e)) from e

    for code, name in name_map.items():
        if code in rows and not _name_of(rows[code]):
            rows[code]["name"] = name

    score_t0 = time.perf_counter()
    cards = []
    for code in codes:
        row = rows.get(code)
        if not row:
            continue
        card = _card(row, code, params, persona, spec)
        if card:
            cards.append(card)
    ranking = (spec or {}).get("ranking") or []
    if ranking:
        cards = _apply_ranking(cards, ranking)
    else:
        cards.sort(key=lambda x: (-x["score"], x["code"]))
    # 涨停/接近涨停不作为可买候选
    before_limit = len(cards)
    cards = [c for c in cards if float(c.get("pct_chg") or 0) < _limit_up_threshold(str(c.get("code") or ""), str(c.get("name") or ""))]
    picks = cards[:top_n]
    excluded_limit = before_limit - len(cards)
    score_ms = (time.perf_counter() - score_t0) * 1000

    skill_info = None
    if spec:
        skill_info = {
            "slug": spec.get("slug"),
            "name": spec.get("name"),
            "version": spec.get("version"),
            "ranking": ranking,
        }
    return {
        "ok": True,
        "strategy": strategy,
        "skill": skill_info,
        "trade_date": str(date.today()),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": "ifind_fast",
        "query": q,
        "candidates": len(codes),
        "quoted": len(rows),
        "picks": picks,
        "excluded_limit_up": excluded_limit,
        "data_note": "快通道：实时行情 + 策略参数/排序；已排除涨停/接近涨停；日线公式深度验证未参与本次评分。",
        "elapsed_ms": {
            "search": round(search_ms, 1),
            "quotes": round(quotes_ms, 1),
            "score": round(score_ms, 1),
            "total": round((time.perf_counter() - t0) * 1000, 1),
        },
    }


__all__ = ["pick_today", "PickTodayError", "QUOTE_INDICATORS"]
