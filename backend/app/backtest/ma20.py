"""公开 MA20 演示策略的真实日线回测。

规则是公开技术指标，不包含个人策略参数：
- 收盘价上穿 20 日均线：产生买入信号；
- 次日开盘买入（T+1，不使用当日收盘价成交）；
- 止损/止盈/最大持有由通用回测引擎执行；
- 涨停不买、跌停不卖、停牌不交易，费用由账本 calc_fee 计算。
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from app.backtest.engine import run_signal_backtest


def _limit_threshold(code: str) -> float:
    if str(code).startswith(("30", "68")):
        return 19.5
    if str(code).startswith(("8", "4")):
        return 29.5
    return 9.7


def build_ma20_signals(records: list[dict[str, Any]]) -> list[str]:
    if not records:
        return []
    df = pd.DataFrame(records).copy()
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df = df.dropna(subset=["close"]).reset_index(drop=True)
    if len(df) < 21:
        return []
    ma20 = df["close"].rolling(20).mean()
    prev_close = df["close"].shift(1)
    prev_ma = ma20.shift(1)
    hits = df[(df["close"] > ma20) & (prev_close <= prev_ma)]
    return [str(x)[:10] for x in hits["date"].tolist()]


def prepare_bars(code: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    prev = None
    threshold = _limit_threshold(code)
    for row in records:
        close = float(row.get("close") or 0)
        pre = float(prev) if prev else close
        pct = ((close / pre) - 1.0) * 100.0 if pre > 0 else 0.0
        out.append({
            "date": str(row.get("date") or "")[:10],
            "open": float(row.get("open") or close),
            "high": float(row.get("high") or close),
            "low": float(row.get("low") or close),
            "close": close,
            "pre_close": pre,
            # 浮点容差：10.97/10.0-1 计算得 9.699999999999996，直接比较会漏判正好涨停
            "limit_up": pct >= threshold - 1e-9,
            "limit_down": pct <= -threshold + 1e-9,
            "suspended": float(row.get("volume") or 0) <= 0,
        })
        prev = close
    return out


def run_ma20_backtest(code: str, records: list[dict[str, Any]], config: dict[str, Any] | None = None) -> dict[str, Any]:
    bars = prepare_bars(code, records)
    signals = build_ma20_signals(bars)
    result = run_signal_backtest(bars, signals, config)
    result["strategy"] = "public-ma20"
    result["strategy_name"] = "公开 MA20 均线突破演示"
    result["signal_rule"] = "收盘上穿 MA20，次日开盘买入；T+1；涨停不买、跌停不卖"
    result["code"] = code
    result["signal_dates"] = signals
    return result


def run_ma20_batch(
    records_by_code: dict[str, list[dict[str, Any]]],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """等权资金分别跑 MA20，再合并净值；不是共享现金的组合同步撮合。"""
    codes = [c for c in records_by_code if records_by_code[c]]
    if not codes:
        raise ValueError("没有可用股票")
    base = dict(config or {})
    total_cash = float(base.get("initial_cash") or 100000.0)
    per_cash = total_cash / len(codes)
    results = []
    for code in codes:
        cfg = dict(base)
        cfg["initial_cash"] = per_cash
        results.append(run_ma20_backtest(code, records_by_code[code], cfg))
    # 合并净值：每只从自己的初始资金开始；缺失日期沿用上一日
    curves: dict[str, dict[str, float]] = {}
    all_dates = sorted({str(p["date"]) for r in results for p in r.get("equity_curve", [])})
    last = {r["code"]: per_cash for r in results}
    combined = []
    for d in all_dates:
        for r in results:
            for p in r.get("equity_curve", []):
                if str(p["date"]) == d:
                    last[r["code"]] = float(p.get("equity") or 0)
                    break
        total = sum(last.values())
        combined.append({"date": d, "equity": round(total, 2)})
    final = combined[-1]["equity"] if combined else total_cash
    peak = 0.0
    mdd = 0.0
    for p in combined:
        peak = max(peak, p["equity"])
        if peak > 0:
            mdd = min(mdd, p["equity"] / peak - 1.0)
    trades = []
    for r in results:
        for t in r.get("trades", []):
            trades.append(dict(t, code=r["code"]))
    wins = [t for t in trades if t.get("pnl", 0) > 0]
    items = [{"code": r["code"], "bars": r.get("bars"), "signals": r.get("signals"),
              "metrics": r.get("metrics"), "signal_dates": r.get("signal_dates", [])[:30]} for r in results]
    return {
        "ok": True,
        "strategy": "public-ma20",
        "strategy_name": "公开 MA20 均线突破演示（批量等权）",
        "codes": codes,
        "items": items,
        "bars": sum(int(r.get("bars") or 0) for r in results),
        "signals": sum(int(r.get("signals") or 0) for r in results),
        "trades": trades,
        "equity_curve": combined,
        "metrics": {
            "initial_cash": round(total_cash, 2),
            "final_equity": round(final, 2),
            "total_return_pct": round((final / total_cash - 1.0) * 100, 2) if total_cash else 0.0,
            "max_drawdown_pct": round(mdd * 100, 2),
            "trades": len(trades),
            "win_rate_pct": round(len(wins) / len(trades) * 100, 2) if trades else 0.0,
            "per_code_cash": round(per_cash, 2),
        },
        "signal_rule": "每只等权资金；收盘上穿 MA20，次日开盘买入；T+1；涨停不买、跌停不卖",
        "data_note": "批量等权回测，不是共享现金的组合同步撮合；未计滑点。",
    }


__all__ = ["build_ma20_signals", "prepare_bars", "run_ma20_backtest", "run_ma20_batch"]
