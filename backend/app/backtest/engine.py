"""最小可用的 A 股事件驱动回测。

刻意只做「单标的、单持仓、long-only」：
- 把 T+1、涨跌停、停牌、费用这些**会改变结论**的规则写死，先保证不错；
- 不做参数优化、不做组合、不做分钟级；这些在策略/数据层接好后再加；
- 输入是 bars + 买入信号日期，输出是逐笔交易和权益曲线。

回测不是预测。它只回答：如果过去按这套规则做，结果长什么样。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from app.ledger.db import calc_fee


@dataclass
class Bar:
    date: str
    open: float
    high: float
    low: float
    close: float
    pre_close: float = 0.0
    limit_up: bool = False
    limit_down: bool = False
    suspended: bool = False


@dataclass
class Config:
    initial_cash: float = 100000.0
    position_pct: float = 0.95
    stop_loss_pct: float = 7.0
    take_profit_pct: float = 20.0
    max_hold_days: int = 5


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _normalize_bars(bars: list[dict[str, Any]]) -> list[Bar]:
    out: list[Bar] = []
    for i, raw in enumerate(bars):
        if not isinstance(raw, dict):
            raise ValueError(f"bars[{i}] 必须是对象")
        d = str(raw.get("date") or raw.get("trade_date") or "").strip()
        if not d:
            raise ValueError(f"bars[{i}] 缺少 date")
        o, h, l, c = _f(raw.get("open")), _f(raw.get("high")), _f(raw.get("low")), _f(raw.get("close"))
        if min(o, h, l, c) <= 0:
            raise ValueError(f"bars[{i}] 的 OHLC 必须为正数")
        out.append(Bar(
            date=d, open=o, high=h, low=l, close=c,
            pre_close=_f(raw.get("pre_close"), c),
            limit_up=bool(raw.get("limit_up", False)),
            limit_down=bool(raw.get("limit_down", False)),
            suspended=bool(raw.get("suspended", False)),
        ))
    out.sort(key=lambda b: b.date)
    return out


def _normalize_signals(signals: list[Any]) -> list[str]:
    out = []
    for s in signals:
        if isinstance(s, dict):
            s = s.get("date") or s.get("trade_date") or ""
        s = str(s).strip()
        if s:
            out.append(s)
    return sorted(set(out))


def _max_drawdown(equity: list[float]) -> float:
    peak = 0.0
    mdd = 0.0
    for v in equity:
        peak = max(peak, v)
        if peak > 0:
            mdd = min(mdd, v / peak - 1.0)
    return round(mdd * 100, 2)


def run_signal_backtest(
    bars: list[dict[str, Any]],
    signals: list[Any],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = Config()
    if config:
        cfg.initial_cash = max(1000.0, _f(config.get("initial_cash"), cfg.initial_cash))
        cfg.position_pct = min(max(_f(config.get("position_pct"), cfg.position_pct), 0.05), 1.0)
        cfg.stop_loss_pct = min(max(_f(config.get("stop_loss_pct"), cfg.stop_loss_pct), 0.5), 30.0)
        cfg.take_profit_pct = min(max(_f(config.get("take_profit_pct"), cfg.take_profit_pct), 1.0), 200.0)
        cfg.max_hold_days = max(1, int(_f(config.get("max_hold_days"), cfg.max_hold_days)))

    rows = _normalize_bars(bars or [])
    if not rows:
        raise ValueError("bars 不能为空")
    signal_dates = set(_normalize_signals(signals or []))
    # 无信号是合法输入：返回零成交、资金曲线走平，交给调用方展示"本期没有触发"
    # （早期实现直接抛 ValueError，用户回测横盘股会看到报错而不是 0 笔交易）

    cash = cfg.initial_cash
    pos: dict[str, Any] | None = None
    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    buy_fee_total = 0.0
    sell_fee_total = 0.0
    pending_buy = False

    for i, b in enumerate(rows):
        # 先处理退出：T+1 由 i > entry_i 保证；停牌/跌停不卖
        if pos is not None and i > pos["entry_i"] and not b.suspended and not b.limit_down:
            stop = pos["entry_price"] * (1 - cfg.stop_loss_pct / 100.0)
            target = pos["entry_price"] * (1 + cfg.take_profit_pct / 100.0)
            price = 0.0
            reason = ""
            if b.open <= stop:
                price, reason = b.open, "stop_gap"
            elif b.low <= stop:
                price, reason = stop, "stop"
            elif b.open >= target:
                price, reason = b.open, "target_gap"
            elif b.high >= target:
                price, reason = target, "target"
            elif i - pos["entry_i"] >= cfg.max_hold_days:
                price, reason = b.close, "max_hold"

            if price > 0:
                qty = pos["qty"]
                fee = calc_fee(price, qty, "sell")
                proceeds = round(price * qty - fee, 2)
                cash = round(cash + proceeds, 2)
                sell_fee_total += fee
                pnl = round(proceeds - pos["cost_with_fee"], 2)
                trades.append({
                    "entry_date": pos["entry_date"],
                    "exit_date": b.date,
                    "entry_price": round(pos["entry_price"], 2),
                    "exit_price": round(price, 2),
                    "qty": qty,
                    "hold_days": i - pos["entry_i"],
                    "reason": reason,
                    "fees": round(pos["buy_fee"] + fee, 2),
                    "pnl": pnl,
                    "return_pct": round(pnl / pos["cost_with_fee"] * 100, 2) if pos["cost_with_fee"] else 0.0,
                })
                pos = None

        # 信号日只登记；下一交易日开盘才买（避免用当天开盘价看当天收盘信号）
        if pos is None and pending_buy and not b.suspended and not b.limit_up:
            price = b.open
            budget = cash * cfg.position_pct
            qty = int(budget / price / 100) * 100
            if qty >= 100:
                fee = calc_fee(price, qty, "buy")
                cost = round(price * qty, 2)
                while qty >= 100 and cost + fee > cash:
                    qty -= 100
                    cost = round(price * qty, 2)
                    fee = calc_fee(price, qty, "buy")
                if qty >= 100:
                    cash = round(cash - cost - fee, 2)
                    buy_fee_total += fee
                    pos = {
                        "entry_i": i, "entry_date": b.date, "entry_price": price,
                        "qty": qty, "buy_fee": fee, "cost_with_fee": round(cost + fee, 2),
                    }
        pending_buy = False
        if pos is None and b.date in signal_dates:
            pending_buy = True

        mark = cash + (pos["qty"] * b.close if pos else 0.0)
        equity_curve.append({"date": b.date, "equity": round(mark, 2), "cash": round(cash, 2),
                             "position": pos["qty"] if pos else 0})

    closed = trades
    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] < 0]
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    final_equity = equity_curve[-1]["equity"] if equity_curve else cash
    total_return = (final_equity / cfg.initial_cash - 1.0) * 100
    bh = (rows[-1].close / rows[0].close - 1.0) * 100 if rows[0].close > 0 else 0.0

    return {
        "ok": True,
        "config": asdict(cfg),
        "bars": len(rows),
        "signals": len(signal_dates),
        "trades": closed,
        "open_position": dict(pos) if pos else None,
        "equity_curve": equity_curve,
        "metrics": {
            "initial_cash": round(cfg.initial_cash, 2),
            "final_equity": round(final_equity, 2),
            "total_return_pct": round(total_return, 2),
            "buy_and_hold_pct": round(bh, 2),
            "max_drawdown_pct": _max_drawdown([e["equity"] for e in equity_curve]),
            "trades": len(closed),
            "win_rate_pct": round(len(wins) / len(closed) * 100, 2) if closed else 0.0,
            "avg_return_pct": round(sum(t["return_pct"] for t in closed) / len(closed), 2) if closed else 0.0,
            "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else None,
            "buy_fees": round(buy_fee_total, 2),
            "sell_fees": round(sell_fee_total, 2),
        },
        "disclaimer": "回测结果是历史规则推演，不构成投资建议；不含滑点与流动性冲击。",
    }


__all__ = ["run_signal_backtest", "Config", "Bar"]
