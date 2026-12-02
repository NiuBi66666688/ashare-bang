"""本地 A 股交易日历。

数据来自 akshare 的 tool_trade_date_hist_sina，已固化成 data/trade_days_cn.json：
覆盖 2025-01 至 2026-12（未来年份数据源还没有）。
- 文件覆盖的年份：按真实交易日判断（节假日不算）；
- 未覆盖的年份：回退到“周一至周五”，并在返回里说明 source=weekday_fallback。

这样试用计数至少不会把 2026 国庆、春节算成交易日。
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parents[1] / "data" / "trade_days_cn.json"

_DAYS: set[str] | None = None
_YEARS: set[int] = set()


def _load() -> set[str]:
    global _DAYS, _YEARS
    if _DAYS is not None:
        return _DAYS
    try:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        days = {str(x)[:10] for x in raw if str(x)[:4].isdigit()}
    except (OSError, json.JSONDecodeError):
        days = set()
    _DAYS = days
    _YEARS = {int(x[:4]) for x in days if len(x) >= 4 and x[:4].isdigit()}
    return days


def is_trading_day(d: date) -> bool:
    days = _load()
    if days and d.year in _YEARS:
        return d.isoformat() in days
    return d.weekday() < 5


def source(d: date) -> str:
    days = _load()
    return "local_calendar" if days and d.year in _YEARS else "weekday_fallback"


def covered_years() -> list[int]:
    _load()
    return sorted(_YEARS)


__all__ = ["is_trading_day", "source", "covered_years", "DATA_FILE"]
