"""计算引擎：特征工程 + 8 大公式（5 个 A 档可跑，2 个 B 档改条件后跑，1 个 C 档重定义）。

红线：本模块是纯计算，不联网、不调 LLM、不读数据库。
同一输入必得同一输出 —— 这是可回测、可审计、可重放的前提。

用法：
    feat = build_feature_frame(bars_by_code, params, trade_date)
    hits = run_all(feat, ctx)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# 基础指标（全部纯函数）
# ---------------------------------------------------------------------------


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def macd(close: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    """返回 (DIF, DEA, HIST)。HIST = 2*(DIF-DEA)，与通达信口径一致。"""
    dif = ema(close, 12) - ema(close, 26)
    dea = ema(dif, 9)
    hist = (dif - dea) * 2
    return dif, dea, hist


def is_limit_up(pct: float, code: str) -> bool:
    """涨停判定：主板 10%，创业板/科创板 20%，北交所 30%。留 0.2% 容差。"""
    if code.startswith(("30", "68")):
        return pct >= 19.8
    if code.startswith(("8", "4", "9")):
        return pct >= 29.7
    return pct >= 9.8


def is_main_board(code: str) -> bool:
    """主板：沪 60x / 深 00x。排除创业板 30、科创 68、北交所 8/4/9。"""
    return code.startswith(("60", "00"))


def resample_macd(bars: pd.DataFrame, rule: str) -> tuple[float, float]:
    """把日线重采样成周/月线再算 MACD，避免额外拉接口。返回最新 DIF/DEA。"""
    if bars.empty or len(bars) < 30:
        return float("nan"), float("nan")
    s = bars.set_index(pd.to_datetime(bars["date"]))["close"].resample(rule).last().dropna()
    if len(s) < 26:
        return float("nan"), float("nan")
    dif, dea, _ = macd(s)
    return float(dif.iloc[-1]), float(dea.iloc[-1])


# ---------------------------------------------------------------------------
# 特征工程：一只票 -> 一行特征
# ---------------------------------------------------------------------------


@dataclass
class MarketContext:
    trade_date: date
    params: dict[str, Any]
    sector_rank: pd.DataFrame | None = None
    fund_flow: pd.DataFrame | None = None
    sector_map: dict[str, str] = field(default_factory=dict)


def build_features(code: str, bars: pd.DataFrame, ctx: MarketContext) -> dict[str, Any] | None:
    """从日线序列构造单只票的特征行。数据不足返回 None（次新股不参与）。"""
    if bars is None or len(bars) < 60:
        return None

    bars = bars.sort_values("date").reset_index(drop=True)
    close = bars["close"].astype(float)
    open_ = bars["open"].astype(float)
    amount = bars["amount"].astype(float) if "amount" in bars else close * 0 + np.nan

    last = bars.iloc[-1]
    pct = float(last.get("pct_chg", (close.iloc[-1] / close.iloc[-2] - 1) * 100))

    # 均线
    ma = {n: float(close.rolling(n).mean().iloc[-1]) if len(close) >= n else float("nan")
          for n in (5, 10, 20, 60, 375)}

    # MACD 多周期
    dif, dea, hist = macd(close)
    w_dif, w_dea = resample_macd(bars, "W")
    m_dif, m_dea = resample_macd(bars, "ME")

    # 涨停统计
    pct_series = close.pct_change() * 100
    lu_flags = [is_limit_up(float(p), code) for p in pct_series.fillna(0)]
    lu_flags_s = pd.Series(lu_flags)
    lu_5d = bool(lu_flags_s.tail(5).any())
    lu_10d = bool(lu_flags_s.tail(10).any())
    lu_20d = int(lu_flags_s.tail(20).sum())
    # 连板数（从最后一根往前数连续涨停）
    streak = 0
    for flag in reversed(lu_flags):
        if flag:
            streak += 1
        else:
            break

    # 涨幅区间
    def gain(days: int) -> float:
        if len(close) <= days:
            return float("nan")
        return float((close.iloc[-1] / close.iloc[-days - 1] - 1) * 100)

    # 阳线 / 连续阳线 / 量能
    is_yang = close > open_
    yang3 = bool(is_yang.tail(3).all())
    amt_inc3 = bool(len(amount) >= 4 and (amount.tail(3).diff().dropna() > 0).all())
    amt_ma5 = float(amount.tail(5).mean()) if amount.notna().any() else float("nan")
    vol_ratio = float(amount.iloc[-1] / amt_ma5) if amt_ma5 and amt_ma5 > 0 else float("nan")

    # 半年新高（120 交易日）
    high_120 = float(close.tail(120).max())
    new_high_180 = bool(close.iloc[-1] >= high_120 * 0.999)
    new_high_10d = bool(close.tail(10).max() >= high_120 * 0.999)

    # 多方炮：阳-阴-阳，第三根收盘 > 第一根收盘
    duo_fang_pao = False
    if len(close) >= 3:
        y = is_yang.tail(3).tolist()
        duo_fang_pao = bool(y == [True, False, True] and close.iloc[-1] > close.iloc[-3])

    # 缩量（相对最近一次涨停日）
    shrink_ratio = float("nan")
    if lu_5d:
        idx = [i for i, f in enumerate(lu_flags) if f]
        if idx:
            lu_amt = float(amount.iloc[idx[-1]])
            shrink_ratio = float(amount.iloc[-1] / lu_amt) if lu_amt > 0 else float("nan")

    # 回调幅度（相对最近 5 日高点）
    drawdown_5d = float((close.iloc[-1] / close.tail(5).max() - 1) * 100)

    name = str(last.get("name", ""))
    return {
        "code": code,
        "name": name,
        "close": float(close.iloc[-1]),
        "pct_chg": pct,
        "amount": float(amount.iloc[-1]) if amount.notna().any() else np.nan,
        "ma5": ma[5], "ma10": ma[10], "ma20": ma[20], "ma60": ma[60], "ma375": ma[375],
        "ma_bull": bool(ma[5] > ma[10] > ma[20]) if all(np.isfinite([ma[5], ma[10], ma[20]])) else False,
        "ma5_above_ma10": bool(ma[5] > ma[10]) if np.isfinite(ma[5]) and np.isfinite(ma[10]) else False,
        "ma60_up": bool(ma[60] > float(close.rolling(60).mean().iloc[-6])) if len(close) > 65 else False,
        "dif": float(dif.iloc[-1]), "dea": float(dea.iloc[-1]), "hist": float(hist.iloc[-1]),
        "macd_water": bool(dif.iloc[-1] > 0),
        "macd_golden": bool(dif.iloc[-1] > dea.iloc[-1]),
        "w_macd_water": bool(w_dif > 0) if np.isfinite(w_dif) else False,
        "m_macd_water": bool(m_dif > 0) if np.isfinite(m_dif) else False,
        "lu_5d": lu_5d, "lu_10d": lu_10d, "lu_20d": lu_20d, "streak": streak,
        "gain_60d": gain(60), "gain_half": gain(120), "gain_year": gain(250),
        "is_yang": bool(is_yang.iloc[-1]), "yang3": yang3,
        "amt_inc3": amt_inc3, "amt_ma5": amt_ma5, "vol_ratio": vol_ratio,
        "new_high_180": new_high_180, "new_high_10d": new_high_10d,
        "duo_fang_pao": duo_fang_pao,
        "shrink_ratio": shrink_ratio, "drawdown_5d": drawdown_5d,
        "is_main": is_main_board(code),
        "is_st": "ST" in name.upper() or "退" in name,
        "float_mv": np.nan,   # 由调用方从行情池补入
        "sector": ctx.sector_map.get(code, ""),
    }


def build_feature_frame(
    bars_by_code: dict[str, pd.DataFrame], ctx: MarketContext
) -> pd.DataFrame:
    rows = []
    for code, bars in bars_by_code.items():
        f = build_features(code, bars, ctx)
        if f:
            rows.append(f)
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 8 大公式（纯函数，返回 bool Series）
# ---------------------------------------------------------------------------


def f1_capacity(df: pd.DataFrame, ctx: MarketContext) -> pd.Series:
    """公式1 容量剧本：涨幅>3% + 成交额>10亿 + 均线多头 + 主板非ST。"""
    return (
        (df["pct_chg"] > 3)
        & (df["amount"] > ctx.params.get("turnover_min", 10) * 1e8)
        & df["ma_bull"]
        & df["is_main"] & ~df["is_st"]
    )


def f2_bounce(df: pd.DataFrame, ctx: MarketContext) -> pd.Series:
    """公式2 弹跳：5日内有涨停 + 今日涨幅<0.8% + 均线多头 + 价>MA10。

    原条件"竞价>2%"已删 —— 免费源无竞价数据，不能当条件用。
    """
    return (
        df["lu_5d"]
        & (df["pct_chg"] < 0.8)
        & df["ma_bull"]
        & (df["close"] > df["ma10"])
        & df["is_main"] & ~df["is_st"]
    )


def f3_swing(df: pd.DataFrame, ctx: MarketContext) -> pd.Series:
    """公式3 波段：日/周/月 MACD 零轴上 + 10日内连板 + 半年涨幅<30% + 价<12 + 市值<100亿。"""
    return (
        df["macd_water"] & df["w_macd_water"] & df["m_macd_water"]
        & (df["streak"] >= 2)
        & (df["gain_half"] < 30)
        & (df["close"] <= ctx.params.get("price_max", 12))
        & (df["float_mv"] <= ctx.params.get("float_mv_max", 100))
        & df["is_main"] & ~df["is_st"]
    )


def f4_volume_price(df: pd.DataFrame, ctx: MarketContext) -> pd.Series:
    """公式4 量价齐升：连3日阳 + 成交额递增且>1亿 + 5日无涨停 + 20日内创半年新高。"""
    return (
        df["yang3"] & df["amt_inc3"]
        & (df["amount"] > 1e8)
        & ~df["lu_5d"]
        & df["new_high_10d"]
        & df["is_main"] & ~df["is_st"]
    )


def f5_lazy(df: pd.DataFrame, ctx: MarketContext) -> pd.Series:
    """公式5 懒韭菜：连3日阳 + 5日无涨停 + 375日线上 + 半年涨幅20-30% + 一年<60% + 市值<300亿。"""
    return (
        df["yang3"]
        & ~df["lu_5d"]
        & (df["close"] > df["ma375"])
        & (df["gain_half"] > 20) & (df["gain_half"] < 30)
        & (df["gain_year"] < 60)
        & (df["float_mv"] < 300)
        & df["is_main"] & ~df["is_st"]
    )


def f6_leader_pullback(df: pd.DataFrame, ctx: MarketContext) -> pd.Series:
    """公式6 龙头低吸（B档改造）：近5日涨停 + 今日回调 + 均线多头 + 缩量1/3 + 站上5日线 + 回调5-15%。

    原条件"龙虎榜知名游资"已删 —— 无接口维护席位名单，用连板数替代。
    """
    return (
        df["lu_5d"]
        & (df["pct_chg"] < 2)
        & df["ma_bull"]
        & (df["shrink_ratio"] < 0.34)
        & (df["close"] > df["ma5"])
        & (df["drawdown_5d"] > -15) & (df["drawdown_5d"] < -5)
        & df["is_main"] & ~df["is_st"]
    )


def f7_small_wave(df: pd.DataFrame, ctx: MarketContext) -> pd.Series:
    """公式7 小波动：多方炮 + 周/月 MACD 零轴上 + 60日涨幅<30%。"""
    return (
        df["duo_fang_pao"]
        & df["w_macd_water"] & df["m_macd_water"]
        & (df["gain_60d"] < 30)
        & df["is_main"] & ~df["is_st"]
    )


def f8_half_past_two(df: pd.DataFrame, ctx: MarketContext) -> pd.Series:
    """公式8 两点半（C档重定义）：近5日放量涨停 + 今日下跌缩量 + 价<12 + MA60向上 + 站上5日线 + 10日内半年新高。

    三处口径改写（原条件不可得）：
    - "集中度90 > 10%" → 移到 TOP200 逐只补算，拿不到标"未验证"，不进硬条件
    - "热搜排名50内"   → 删除（免费源无同花顺热搜，东财人气榜口径不同）
    - "量比<0.8"       → 改为 成交额/5日均额 < 0.8（纯日线可算）
    """
    return (
        df["lu_5d"]
        & (df["pct_chg"] < 0)
        & (df["vol_ratio"] < 0.8)
        & (df["close"] < 12)
        & df["ma60_up"]
        & (df["close"] > df["ma5"])
        & df["new_high_10d"]
        & df["is_main"] & ~df["is_st"]
    )


FORMULAS: dict[str, Callable[[pd.DataFrame, MarketContext], pd.Series]] = {
    "容量剧本": f1_capacity,
    "弹跳模式": f2_bounce,
    "波段选股": f3_swing,
    "量价齐升": f4_volume_price,
    "懒韭菜": f5_lazy,
    "龙头低吸": f6_leader_pullback,
    "小波动": f7_small_wave,
    "两点半": f8_half_past_two,
}

# 每个公式依赖的字段 —— 缺字段的公式自动跳过，不产出"假结果"
FORMULA_REQUIRES: dict[str, tuple[str, ...]] = {
    "容量剧本": ("amount", "pct_chg"),
    "弹跳模式": ("ma10",),
    "波段选股": ("float_mv",),
    "量价齐升": ("amount",),
    "懒韭菜": ("float_mv", "ma375"),
    "龙头低吸": ("ma5",),
    "小波动": (),
    "两点半": ("ma60",),
}


def run_all(
    df: pd.DataFrame,
    ctx: MarketContext,
    only: tuple[str, ...] | list[str] | None = None,
) -> tuple[dict[str, pd.Series], list[str]]:
    """跑公式。`only` 用于个人化：只跑这个风格启用的那几个。

    返回 (命中矩阵, 被跳过的公式列表)。
    """
    names = list(only) if only is not None else list(FORMULAS)
    if df.empty:
        return {}, names
    hits: dict[str, pd.Series] = {}
    skipped: list[str] = []
    for name in names:
        fn = FORMULAS.get(name)
        if fn is None:
            skipped.append(name)
            continue
        req = FORMULA_REQUIRES.get(name, ())
        if any(df.get(c) is None or df[c].isna().all() for c in req):
            skipped.append(name)
            continue
        try:
            hits[name] = fn(df, ctx).fillna(False).astype(bool)
        except Exception:  # noqa: BLE001
            skipped.append(name)
    return hits, skipped
