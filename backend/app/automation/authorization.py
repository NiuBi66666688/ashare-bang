"""授权等级 A0–A4 与有效权限计算。

用户授权在前；策略/阶段/订单/券商只能收窄，不能提权。
"""
from __future__ import annotations

from typing import Any

from app.automation import store

LEVELS = {"A0": 0, "A1": 1, "A2": 2, "A3": 3, "A4": 4}
LEVEL_LABELS = {
    "A0": "只读",
    "A1": "提醒",
    "A2": "单笔确认",
    "A3": "策略级预授权",
    "A4": "阶段级受限自动",
}


def rank(level: str) -> int:
    return LEVELS.get(str(level), 0)


def effective(
    *,
    user_level: str,
    strategy_level: str = "A0",
    phase_level: str = "A0",
    order_level: str = "A0",
    broker_level: str = "A0",
) -> dict[str, Any]:
    levels = {
        "user": str(user_level or "A0"),
        "strategy": str(strategy_level or "A0"),
        "phase": str(phase_level or "A0"),
        "order": str(order_level or "A0"),
        "broker": str(broker_level or "A0"),
    }
    bad = [k for k, v in levels.items() if v not in LEVELS]
    if bad:
        raise ValueError(f"未知授权等级：{bad}")
    effective_level = min(levels, key=lambda k: rank(levels[k]))
    effective_level = levels[effective_level]
    return {
        "effective": effective_level,
        "label": LEVEL_LABELS[effective_level],
        "levels": levels,
        "can_order": rank(effective_level) >= 2,
        "can_auto": rank(effective_level) >= 3,
    }


def current() -> dict[str, Any]:
    auth = store.get_authorization()
    return {
        **auth,
        "label": LEVEL_LABELS.get(auth["level"], "只读"),
        "levels": LEVEL_LABELS,
    }


def set_level(level: str) -> dict[str, Any]:
    store.set_authorization(level)
    return current()


__all__ = ["LEVELS", "LEVEL_LABELS", "rank", "effective", "current", "set_level"]
