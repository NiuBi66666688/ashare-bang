"""免费数据源 Adapter（L1）。

基于本机实测结论（见 skill `ashare-data-fallback`）：
- ❌ push2*.eastmoney.com 系永久不通：全市场快照、个股 K 线、板块排名、资金流、筹码
- ✅ 可用：新浪指数日线 / 新浪个股日线（逐只 ~1s）/ 东财涨停池（走 push2ex）/ 龙虎榜 / 交易日历

因此本 Adapter 的 CAPABILITY 如实声明：
- 有：daily_kline / index_daily / limit_pool / dragon_tiger
- 无：spot_snapshot / minute_kline / sector_rank / fund_flow / hot_rank / auction_tick / chip

推论（必须让用户知道）：免费版没有全市场快照，候选池只能靠
「涨停池 + 强势池 + 炸板池 + 昨日涨停池」拼出约 150-200 只。
这不是 bug，是免费版的硬边界。
"""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from typing import Any, Literal

import pandas as pd

from app.core.config import settings
from app.datasource.base import (
    AdapterHealth,
    DataAdapter,
    DataSourceError,
    Field,
    HealthStatus,
)


def _prepare_network() -> None:
    """Windows 上清环境变量无法真正禁代理（requests 会回退读注册表）。

    必须在 import akshare 之前调用，且显式 monkeypatch getproxies。
    """
    import urllib.request

    urllib.request.getproxies = lambda: {}
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
        os.environ.pop(k, None)


class FreeAdapter(DataAdapter):
    name = "free"
    tier = "L1"

    CAPABILITY = {
        Field.DAILY_KLINE: True,
        Field.INDEX_DAILY: True,
        Field.LIMIT_POOL: True,
        Field.DRAGON_TIGER: True,
        Field.SPOT_SNAPSHOT: False,
        Field.MINUTE_KLINE: False,
        Field.SECTOR_RANK: False,
        Field.FUND_FLOW: False,
        Field.HOT_RANK: False,
        Field.AUCTION_TICK: False,
        Field.CHIP_CONCENTRATION: False,
        Field.FINANCIALS: False,
        Field.NEWS: False,
    }

    def __init__(self) -> None:
        super().__init__()
        self._ak = None

    # ---------- akshare 延迟加载 ----------
    @property
    def ak(self) -> Any:
        if self._ak is None:
            _prepare_network()
            try:
                import akshare as ak  # noqa: PLC0415
            except ModuleNotFoundError as e:  # pragma: no cover
                raise DataSourceError(
                    "未安装 akshare。免费源需要：pip install akshare pandas numpy"
                ) from e
            self._ak = ak
        return self._ak

    def probe(self) -> AdapterHealth:
        """开跑前探活：只测真正会用到的三个接口。"""
        checks = [
            ("指数日线", lambda: self.ak.stock_zh_index_daily(symbol="sh000001")),
            (
                "个股日线",
                lambda: self.ak.stock_zh_a_daily(symbol="sh600519", adjust="qfq"),
            ),
            ("涨停池", lambda: self.ak.stock_zt_pool_em(date=date.today().strftime("%Y%m%d"))),
        ]
        ok, fail = 0, []
        t0 = time.perf_counter()
        for label, fn in checks:
            try:
                df = fn()
                if df is None or len(df) == 0:
                    fail.append(f"{label}:空")
                else:
                    ok += 1
            except Exception as e:  # noqa: BLE001
                fail.append(f"{label}:{type(e).__name__}")
        latency = int((time.perf_counter() - t0) * 1000)
        self.health.latency_ms = latency
        self.health.last_checked = datetime.now()
        if ok == len(checks):
            self.health.status = HealthStatus.OK
        elif ok > 0:
            self.health.status = HealthStatus.DEGRADED
        else:
            self.health.status = HealthStatus.DOWN
        self.health.last_error = "; ".join(fail) if fail else None
        return self.health

    # ---------- 取数 ----------
    def get_index_daily(self, symbol: str = "sh000001", start: date | None = None,
                        end: date | None = None) -> pd.DataFrame:
        t0 = time.perf_counter()
        try:
            df = self.ak.stock_zh_index_daily(symbol=symbol)
            df = df.rename(columns={"date": "date"})
            df["date"] = pd.to_datetime(df["date"]).dt.date
            if start:
                df = df[df["date"] >= start]
            if end:
                df = df[df["date"] <= end]
            self.record_success(int((time.perf_counter() - t0) * 1000))
            return df.reset_index(drop=True)
        except Exception as e:  # noqa: BLE001
            self.record_failure(e)
            raise DataSourceError(f"指数日线获取失败: {e}") from e

    def get_daily(self, code: str, start: date | None = None, end: date | None = None,
                  adjust: str = "qfq") -> pd.DataFrame:
        """逐只日线。约 1s/只，必须配合本地缓存增量更新，不可每次全量重拉。"""
        t0 = time.perf_counter()
        symbol = self._to_sina_symbol(code)
        try:
            df = self.ak.stock_zh_a_daily(symbol=symbol, adjust=adjust)
            if df is None or df.empty:
                raise DataSourceError(f"{code} 日线为空")
            df["date"] = pd.to_datetime(df["date"]).dt.date
            if start:
                df = df[df["date"] >= start]
            if end:
                df = df[df["date"] <= end]
            self.record_success(int((time.perf_counter() - t0) * 1000))
            return df.reset_index(drop=True)
        except Exception as e:  # noqa: BLE001
            self.record_failure(e)
            raise DataSourceError(f"{code} 日线获取失败: {e}") from e

    def get_daily_batch(self, codes: list[str], start: date | None = None,
                        end: date | None = None) -> dict[str, pd.DataFrame]:
        """多线程批量拉日线。单只失败不阻塞整体，返回成功部分。"""
        out: dict[str, pd.DataFrame] = {}
        with ThreadPoolExecutor(max_workers=settings.max_workers) as pool:
            futures = {pool.submit(self.get_daily, c, start, end): c for c in codes}
            for fut in as_completed(futures):
                code = futures[fut]
                try:
                    out[code] = fut.result()
                except Exception:  # noqa: BLE001
                    continue
        return out

    def get_limit_pool(self, trade_date: date) -> pd.DataFrame:
        """涨停池 + 炸板池 + 昨日涨停池拼候选池（免费版无全市场快照的替代）。"""
        d = trade_date.strftime("%Y%m%d")
        frames: list[pd.DataFrame] = []
        for label, fn in (
            ("涨停", self.ak.stock_zt_pool_em),
            ("炸板", self.ak.stock_zt_pool_zbgc_em),
            ("强势", self.ak.stock_zt_pool_strong_em),
        ):
            try:
                df = fn(date=d)
                if df is not None and not df.empty:
                    df = df.copy()
                    df["pool"] = label
                    frames.append(df)
                time.sleep(settings.batch_api_interval)
            except Exception:  # noqa: BLE001
                continue
        if not frames:
            return pd.DataFrame()
        merged = pd.concat(frames, ignore_index=True)
        merged = merged.drop_duplicates(subset=["代码"], keep="first")
        return merged.rename(
            columns={
                "代码": "code",
                "名称": "name",
                "涨跌幅": "pct_chg",
                "最新价": "price",
                "成交额": "amount",
                "换手率": "turnover",
                "流通市值": "float_mv",
                "连板数": "streak",
            }
        )

    def get_dragon_tiger(self, start: date, end: date) -> pd.DataFrame:
        try:
            return self.ak.stock_lhb_detail_em(
                start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d")
            )
        except Exception as e:  # noqa: BLE001
            self.record_failure(e)
            return pd.DataFrame()

    # ---------- 工具 ----------
    @staticmethod
    def _to_sina_symbol(code: str) -> str:
        code = code.strip()
        if code[:2].lower() in ("sh", "sz", "bj"):
            return code.lower()
        if code.startswith(("60", "68", "51", "58", "11")):
            return f"sh{code}"
        if code.startswith(("00", "30", "12", "15", "16")):
            return f"sz{code}"
        if code.startswith(("8", "4", "9")):
            return f"bj{code}"
        return f"sh{code}"

    @staticmethod
    def trade_calendar(start: date, end: date) -> list[date]:
        """交易日历。非交易日必须跳过，不要空跑。"""
        _prepare_network()
        try:
            import akshare as ak  # noqa: PLC0415

            df = ak.tool_trade_date_hist_sina()
            days = pd.to_datetime(df["trade_date"]).dt.date
            return [d for d in days if start <= d <= end]
        except Exception:  # noqa: BLE001
            # 兜底：周一到周五
            out, cur = [], start
            while cur <= end:
                if cur.weekday() < 5:
                    out.append(cur)
                cur += timedelta(days=1)
            return out
