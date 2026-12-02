"""DataHub：能力路由 + 逐字段降级 + 熔断 + 全局缓存。

职责比"选个源"多得多：
1. 能力路由 —— 按字段挑源，不是按源挑字段
2. 全局缓存 —— 一份行情服务全平台（多用户成本 O(1) 的基础）
3. 熔断     —— 连续失败进入冷却，自动切备源
4. 对账     —— 关键价格用第二源核对，拦脏数据
5. 健康上报 —— 生成 CapabilityReport，写进每份报告
"""

from __future__ import annotations

import logging
import threading
from datetime import date
from pathlib import Path
from typing import Callable, Iterable, TypeVar

import pandas as pd

from app.core.config import CACHE_DIR, DataTier, settings
from app.datasource.base import (
    CapabilityReport,
    DataAdapter,
    DataSourceError,
    Field,
    FieldUnavailable,
)

log = logging.getLogger(__name__)

T = TypeVar("T")


class DataHub:
    def __init__(self, adapters: Iterable[DataAdapter] | None = None) -> None:
        if adapters is None:
            from app.datasource.free_adapter import FreeAdapter  # 延迟导入，避免循环

            adapters = [FreeAdapter()]
        self.adapters: list[DataAdapter] = list(adapters)
        self._lock = threading.Lock()

    # ---------- 注册 ----------
    def register(self, adapter: DataAdapter) -> None:
        with self._lock:
            self.adapters.append(adapter)

    def tier(self) -> DataTier:
        """取当前最高可用等级，用于评分基准与能力提示。"""
        order = {DataTier.L3_INST: 3, DataTier.L2_PRO: 2, DataTier.L1_FREE: 1}
        best = DataTier.L1_FREE
        for a in self.adapters:
            if not a.health.available():
                continue
            t = DataTier(a.tier)
            if order[t] > order[best]:
                best = t
        return best

    # ---------- 能力探测 ----------
    def capability_report(self, required: Iterable[Field] = ()) -> CapabilityReport:
        rep = CapabilityReport()
        for f in Field:
            srcs = [a.name for a in self.adapters if a.supports(f)]
            if srcs:
                rep.available[f] = srcs
            else:
                rep.missing.append(f)
        return rep

    def ensure(self, fields: Iterable[Field]) -> None:
        """策略启用前的硬校验：所需字段缺一个就不许启用。"""
        rep = self.capability_report()
        missing = [f.value for f in fields if not rep.has(f)]
        if missing:
            raise FieldUnavailable(
                "当前数据源无法满足策略所需字段：" + "、".join(missing)
                + "。请开通对应数据源等级后重试。"
            )

    # ---------- 路由执行 ----------
    def _route(self, field: Field, call: Callable[[DataAdapter], T]) -> T:
        """按字段能力依次尝试各源，失败即熔断切下一个。"""
        errors: list[str] = []
        for adapter in self.adapters:
            if not adapter.supports(field):
                continue
            try:
                result = call(adapter)
                if result is None or (hasattr(result, "empty") and result.empty):
                    errors.append(f"{adapter.name}:空结果")
                    continue
                return result
            except DataSourceError as e:
                errors.append(f"{adapter.name}:{e}")
                continue
        raise DataSourceError(
            f"字段 {field.value} 所有源均失败 -> " + " | ".join(errors)
        )

    # ---------- 对外取数 ----------
    def index_daily(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        return self._route(Field.INDEX_DAILY, lambda a: a.get_index_daily(symbol, start, end))

    def daily(self, code: str, start: date, end: date) -> pd.DataFrame:
        """优先读本地缓存，只补缺失区间 —— 这是"每天跑得完"的关键。"""
        cached = self._cache_read(code, start, end)
        if cached is not None and self._cache_covered(cached, start, end):
            return cached
        fresh = self._route(Field.DAILY_KLINE, lambda a: a.get_daily(code, start, end))
        self._cache_write(code, fresh)
        return fresh

    def limit_pool(self, trade_date: date) -> pd.DataFrame:
        return self._route(Field.LIMIT_POOL, lambda a: a.get_limit_pool(trade_date))

    def minute(self, code: str, period: int, start: date, end: date) -> pd.DataFrame:
        try:
            return self._route(Field.MINUTE_KLINE, lambda a: a.get_minute(code, period, start, end))
        except DataSourceError:
            return pd.DataFrame()  # 分钟级缺失是常态，不阻塞主流程

    def sector_rank(self, trade_date: date) -> pd.DataFrame:
        try:
            return self._route(Field.SECTOR_RANK, lambda a: a.get_sector_rank(trade_date))
        except DataSourceError:
            return pd.DataFrame()

    def fund_flow(self, trade_date: date) -> pd.DataFrame:
        try:
            return self._route(Field.FUND_FLOW, lambda a: a.get_fund_flow(trade_date))
        except DataSourceError:
            return pd.DataFrame()

    # ---------- 缓存（分区文件，一份数据服务全平台） ----------
    @staticmethod
    def _parquet_available() -> bool:
        """pyarrow / fastparquet 都没装时自动退回 CSV —— 缓存不能成为硬依赖。"""
        try:
            import pyarrow  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            try:
                import fastparquet  # noqa: F401
                return True
            except Exception:  # noqa: BLE001
                return False

    def _cache_path(self, code: str) -> Path:
        suffix = ".parquet" if self._parquet_available() else ".csv"
        p = CACHE_DIR / "daily" / f"{code}{suffix}"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def _cache_read(self, code: str, start: date, end: date) -> pd.DataFrame | None:
        p = self._cache_path(code)
        if not p.exists():
            return None
        try:
            if p.suffix == ".parquet":
                df = pd.read_parquet(p)
            else:
                df = pd.read_csv(p)
            df["date"] = pd.to_datetime(df["date"]).dt.date
            return df[(df["date"] >= start) & (df["date"] <= end)].reset_index(drop=True)
        except Exception as e:  # noqa: BLE001
            log.warning("缓存读取失败 %s: %s", code, e)
            return None

    def _cache_write(self, code: str, df: pd.DataFrame) -> None:
        if df is None or df.empty:
            return
        p = self._cache_path(code)
        try:
            if p.exists():
                old = pd.read_parquet(p) if p.suffix == ".parquet" else pd.read_csv(p)
                old["date"] = pd.to_datetime(old["date"]).dt.date
                df = pd.concat([old, df], ignore_index=True)
                df = df.drop_duplicates(subset=["date"], keep="last").sort_values("date")
            if p.suffix == ".parquet":
                df.to_parquet(p, index=False)
            else:
                df.to_csv(p, index=False)
        except Exception as e:  # noqa: BLE001
            log.warning("缓存写入失败 %s: %s", code, e)

    @staticmethod
    def _cache_covered(df: pd.DataFrame, start: date, end: date) -> bool:
        """缓存是否覆盖了 [start, end] 全区间。

        必须同时检查首尾：只查尾端会导致"缓存太短但看起来够新"，
        永远不回溯补历史，MA375 这类长周期指标就一直是 NaN。
        """
        if df is None or df.empty:
            return False
        first = min(df["date"])
        last = max(df["date"])
        end_ok = (end - last).days <= 3          # 尾部允许节假日间隙
        start_ok = (first - start).days <= 15    # 头部允许节假日间隙
        return end_ok and start_ok

    # ---------- 对账（防脏数据） ----------
    def reconcile(self, code: str, expect_close: float, tol: float = 0.005) -> bool:
        """用第二源核对收盘价，偏差超阈值返回 False 并告警。"""
        if len(self.adapters) < 2:
            return True
        for adapter in self.adapters[1:]:
            if not adapter.supports(Field.DAILY_KLINE):
                continue
            try:
                df = adapter.get_daily(code, date.today(), date.today())
                if df is None or df.empty:
                    continue
                actual = float(df.iloc[-1]["close"])
                if abs(actual - expect_close) / max(expect_close, 1e-9) > tol:
                    log.error("对账不一致 %s: 主源 %.3f vs 备源 %.3f", code, expect_close, actual)
                    return False
                return True
            except Exception:  # noqa: BLE001
                continue
        return True

    # ---------- 健康 ----------
    def health_snapshot(self) -> dict:
        return {
            "tier": self.tier().value,
            "adapters": {
                a.name: {
                    "status": a.health.status.value,
                    "latency_ms": a.health.latency_ms,
                    "success_rate": a.health.success_rate,
                    "last_error": a.health.last_error,
                }
                for a in self.adapters
            },
            "capability": self.capability_report().to_dict(),
        }
