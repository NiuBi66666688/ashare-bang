"""数据源 Adapter 抽象层。

核心设计：**字段级能力声明**。
不是"接了某个源就全都能用"，而是每个源自报能提供哪些字段，
引擎按公式所需的字段集合去挑源、逐字段降级。

这样"用户开通哪个数据源就用哪个"才是真实现，而不是一句口号。
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any, Literal

import pandas as pd


class Field(str, Enum):
    """引擎关心的数据字段。策略 manifest 的 required_fields 用这些值。"""

    SPOT_SNAPSHOT = "spot_snapshot"    # 全市场快照（涨幅/成交额/流通市值）
    DAILY_KLINE = "daily_kline"        # 个股日 K（前复权）
    MINUTE_KLINE = "minute_kline"      # 5/15/30 分钟
    INDEX_DAILY = "index_daily"        # 指数日线
    LIMIT_POOL = "limit_pool"          # 涨停/炸板/跌停池
    SECTOR_RANK = "sector_rank"        # 行业/概念板块排名
    FUND_FLOW = "fund_flow"            # 主力资金净额
    HOT_RANK = "hot_rank"              # 人气/热搜排名
    AUCTION_TICK = "auction_tick"      # 竞价逐笔/未匹配量
    CHIP_CONCENTRATION = "chip_concentration"  # 筹码集中度 90
    DRAGON_TIGER = "dragon_tiger"      # 龙虎榜
    FINANCIALS = "financials"          # ROE / PE
    NEWS = "news"                      # 消息面（仅搜索类源）


class HealthStatus(str, Enum):
    OK = "ok"
    DEGRADED = "degraded"    # 部分字段可用 / 延迟高
    DOWN = "down"
    COOLDOWN = "cooldown"    # 熔断冷却中


@dataclass
class AdapterHealth:
    name: str
    status: HealthStatus = HealthStatus.OK
    latency_ms: int = 0
    success_rate: float = 1.0
    consecutive_failures: int = 0
    last_error: str | None = None
    last_checked: datetime | None = None
    cooldown_until: float = 0.0  # monotonic 时间戳

    def available(self) -> bool:
        return self.status in (HealthStatus.OK, HealthStatus.DEGRADED) and (
            time.monotonic() >= self.cooldown_until
        )


@dataclass
class CapabilityReport:
    """某个字段由哪个源提供、是否完整 —— 写进报告的「数据健康度」。"""

    available: dict[Field, list[str]] = field(default_factory=dict)   # 字段 -> 可用源列表
    missing: list[Field] = field(default_factory=list)

    def has(self, f: Field) -> bool:
        return bool(self.available.get(f))

    def basis_score(self, all_fields: list[Field]) -> float:
        """按可用字段占比给出评分基准，用于归一化。"""
        if not all_fields:
            return 0.0
        got = sum(1 for f in all_fields if self.has(f))
        return round(got / len(all_fields) * 100, 1)

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": {f.value: srcs for f, srcs in self.available.items()},
            "missing": [f.value for f in self.missing],
        }


class DataAdapter(ABC):
    """所有数据源实现的统一接口。

    约定：
    - 只做取数与轻量标准化，不做业务计算。
    - 返回的 DataFrame 列名必须标准化（见 STANDARD_COLUMNS）。
    - 网络失败抛 DataSourceError，由 Hub 决定重试/降级/熔断。
    """

    name: str = "base"
    tier: str = "L1"
    CAPABILITY: dict[Field, bool] = {}

    # 标准化列名
    SPOT_COLUMNS = ["code", "name", "price", "pct_chg", "amount", "turnover", "float_mv"]
    DAILY_COLUMNS = ["date", "open", "high", "low", "close", "volume", "amount"]

    def __init__(self) -> None:
        self.health = AdapterHealth(name=self.name)

    # ---------- 能力 ----------
    def supports(self, f: Field) -> bool:
        return bool(self.CAPABILITY.get(f, False)) and self.health.available()

    def capability(self) -> dict[str, bool]:
        return {f.value: self.supports(f) for f in Field}

    # ---------- 生命周期 ----------
    @abstractmethod
    def probe(self) -> AdapterHealth:
        """连通性探活。收盘批处理开跑前必须先探。"""

    # ---------- 取数（不支持的字段返回空 DataFrame，不抛异常） ----------
    def get_index_daily(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        return pd.DataFrame()

    def get_daily(self, code: str, start: date, end: date, adjust: str = "qfq") -> pd.DataFrame:
        return pd.DataFrame()

    def get_minute(self, code: str, period: Literal[5, 15, 30, 60], start: date, end: date) -> pd.DataFrame:
        return pd.DataFrame()

    def get_spot(self, trade_date: date) -> pd.DataFrame:
        return pd.DataFrame()

    def get_limit_pool(self, trade_date: date) -> pd.DataFrame:
        return pd.DataFrame()

    def get_sector_rank(self, trade_date: date) -> pd.DataFrame:
        return pd.DataFrame()

    def get_fund_flow(self, trade_date: date) -> pd.DataFrame:
        return pd.DataFrame()

    def get_chip_concentration(self, code: str) -> float | None:
        return None

    # ---------- 健康记录 ----------
    def record_success(self, latency_ms: int) -> None:
        self.health.status = HealthStatus.OK
        self.health.latency_ms = latency_ms
        self.health.consecutive_failures = 0
        self.health.last_error = None
        self.health.last_checked = datetime.now()
        # 滑动平均成功率
        self.health.success_rate = round(self.health.success_rate * 0.9 + 0.1, 3)

    def record_failure(self, err: Exception, cooldown_seconds: int = 300) -> None:
        self.health.consecutive_failures += 1
        self.health.last_error = f"{type(err).__name__}: {err}"[:200]
        self.health.last_checked = datetime.now()
        self.health.success_rate = round(self.health.success_rate * 0.9, 3)
        if self.health.consecutive_failures >= 3:
            self.health.status = HealthStatus.COOLDOWN
            self.health.cooldown_until = time.monotonic() + cooldown_seconds


class DataSourceError(RuntimeError):
    """数据源调用失败。Hub 据此决定重试与降级。"""


class FieldUnavailable(RuntimeError):
    """策略所需字段在当前数据源等级下不可用。"""
