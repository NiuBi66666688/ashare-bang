"""可交易性校验 + A股现实约束。

审计发现的方法层缺口，这里补上：
- T+1：当天买入当天不能卖 → 止损只能次日执行，告警文案必须写清
- 一字板：买不进 → 推荐了也没用
- 跌停封死：卖不出 → 止损价形同虚设
- 停牌：价格不更新，均线失真
- 次新股：无 60 日以上均线，所有均线条件失效
- 成交额过低：冲击成本高，买不到量
- 除权除息：止损价需按复权因子调整，否则误触发
- 税费：收益计算必须计入，否则回测系统性虚高
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from app.core.config import (
    FEE_COMMISSION_RATE,
    FEE_MIN_COMMISSION,
    FEE_STAMP_DUTY,
    FEE_TRANSFER_RATE,
)

MIN_AMOUNT = 5e7          # 成交额下限 5000 万
MIN_LISTED_DAYS = 60      # 上市未满 60 个交易日视为次新


@dataclass
class TradableResult:
    ok: bool
    reason: str = "OK"

    def __bool__(self) -> bool:
        return self.ok


def check_tradable(row: pd.Series, bars: pd.DataFrame | None = None) -> TradableResult:
    """推荐前的硬闸门：任一不满足就不进榜，避免推荐买不进/卖不出的票。"""
    amount = float(row.get("amount", 0) or 0)
    if amount < MIN_AMOUNT:
        return TradableResult(False, f"成交额 {amount/1e8:.2f} 亿过低，冲击成本高")

    if bool(row.get("is_suspended", False)):
        return TradableResult(False, "停牌")

    if bars is not None and len(bars) < MIN_LISTED_DAYS:
        return TradableResult(False, f"上市仅 {len(bars)} 个交易日，次新，均线无效")

    pct = float(row.get("pct_chg", 0) or 0)
    code = str(row.get("code", ""))
    limit = 19.8 if code.startswith(("30", "68")) else 29.7 if code.startswith(("8", "4", "9")) else 9.8

    # 一字板：涨停 + 全天振幅极小 → 买不进
    amplitude = float(row.get("amplitude", 0) or 0)
    if pct >= limit and 0 <= amplitude <= 0.5:
        return TradableResult(False, "一字板，买不进")

    # 跌停封死：卖不出，止损无效
    if pct <= -limit:
        return TradableResult(False, "跌停，卖不出，止损无法执行")

    return TradableResult(True, "OK")


def calc_stop_loss(row: pd.Series, mode: str = "default") -> float:
    """按模式给止损位。原则：取「技术位」与「固定百分比」中更近的那个。"""
    close = float(row.get("close", 0) or 0)
    if close <= 0:
        return 0.0

    candidates: list[float] = []

    if mode in ("龙头低吸", "容量剧本", "default"):
        ma5 = float(row.get("ma5", 0) or 0)
        ma10 = float(row.get("ma10", 0) or 0)
        if ma5 > 0:
            candidates.append(ma5 * 0.99)
        if ma10 > 0:
            candidates.append(ma10 * 0.99)

    if mode in ("弹跳模式", "两点半"):
        candidates.append(close * 0.95)   # 短线 5%

    if mode in ("波段选股", "懒韭菜", "小波动"):
        candidates.append(close * 0.90)   # 波段 10%

    if not candidates:
        candidates.append(close * 0.92)

    # 技术位优先，但不允许超过 -10%（风控上限）
    stop = max(candidates)
    return round(min(stop, close * 0.90), 2)


def adjust_stop_loss_for_ex_right(stop: float, factor: float) -> float:
    """除权除息后调整止损价。factor = 除权后价格 / 除权前价格。

    不做这一步，分红送股当天会因价格跳变误触发止损。
    """
    return round(stop * factor, 2)


def can_sell_today(open_date: date, today: date) -> tuple[bool, str]:
    """T+1 校验。当天买入的持仓当天不能卖 —— 止损只能次日执行。"""
    if open_date >= today:
        return False, "T+1 限制：今日买入，最早次日可卖，止损需次日开盘执行"
    return True, "可卖"


def net_pnl(buy_price: float, sell_price: float, qty: int, is_sh: bool = True) -> dict:
    """计入真实费用的收益。佣金双边 + 印花税卖出 + 过户费（沪市）。"""
    buy_amt = buy_price * qty
    sell_amt = sell_price * qty

    commission_buy = max(buy_amt * FEE_COMMISSION_RATE, FEE_MIN_COMMISSION)
    commission_sell = max(sell_amt * FEE_COMMISSION_RATE, FEE_MIN_COMMISSION)
    stamp = sell_amt * FEE_STAMP_DUTY
    transfer = (buy_amt + sell_amt) * FEE_TRANSFER_RATE if is_sh else 0.0

    fee = commission_buy + commission_sell + stamp + transfer
    gross = sell_amt - buy_amt
    net = gross - fee
    return {
        "gross_pnl": round(gross, 2),
        "fee": round(fee, 2),
        "net_pnl": round(net, 2),
        "net_pct": round(net / buy_amt * 100, 2) if buy_amt else 0.0,
        "gross_pct": round(gross / buy_amt * 100, 2) if buy_amt else 0.0,
        "fee_drag_pct": round(fee / buy_amt * 100, 3) if buy_amt else 0.0,
    }


def check_portfolio_concentration(
    picks: pd.DataFrame, max_per_sector: int = 2
) -> pd.DataFrame:
    """防伪分散：同板块超过 N 只，只保留评分最高的 N 只，其余标记降权。

    "分散 3-5 只不同板块"如果不做相关性校验，同买 3 只 CPO 就是 3 倍单押。
    """
    if picks.empty or "sector" not in picks:
        return picks

    out = picks.copy()
    out["concentration_flag"] = ""
    keep_idx: list[int] = []

    for sector, group in out.groupby("sector", dropna=False):
        if not sector:
            keep_idx.extend(group.index.tolist())
            continue
        ordered = group.sort_values("score", ascending=False)
        keep_idx.extend(ordered.head(max_per_sector).index.tolist())
        for idx in ordered.tail(max(0, len(ordered) - max_per_sector)).index:
            out.at[idx, "concentration_flag"] = f"同板块超 {max_per_sector} 只，降权"

    result = out.loc[sorted(keep_idx)].sort_values("score", ascending=False)
    return result.reset_index(drop=True)
