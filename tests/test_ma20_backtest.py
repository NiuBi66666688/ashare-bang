"""MA20 回测端到端：T+1 买入、涨停不买、持仓周期与资金记账。"""
from __future__ import annotations

from app.backtest.ma20 import run_ma20_backtest


def _bars(closes: list[float], volumes: list[float] | None = None) -> list[dict]:
    vols = volumes or [1000.0] * len(closes)
    return [
        {
            "date": f"2026-01-{d:02d}",
            "open": c,
            "high": c,
            "low": c,
            "close": c,
            "volume": v,
        }
        for d, (c, v) in enumerate(zip(closes, vols), start=1)
    ]


def test_result_is_marked_ok_and_labelled() -> None:
    res = run_ma20_backtest("600519", _bars([10.0] * 25 + [12.0]))
    assert res["ok"] is True
    assert res["code"] == "600519"
    assert res["strategy"] == "public-ma20"
    assert "MA20" in res["strategy_name"]


def test_signal_detected_on_cross_day() -> None:
    res = run_ma20_backtest("600519", _bars([10.0] * 25 + [12.0]))
    assert res["signals"] == 1
    assert res["signal_dates"] == ["2026-01-26"]


def test_no_signal_means_no_trade_and_flat_equity() -> None:
    res = run_ma20_backtest("600519", _bars([10.0] * 30))
    assert res["signals"] == 0
    assert res["trades"] == []
    assert res["open_position"] is None
    equities = {round(p["equity"], 2) for p in res["equity_curve"]}
    assert equities == {100000.0}


def test_equity_curve_length_matches_bars() -> None:
    closes = [10.0] * 25 + [12.0]
    res = run_ma20_backtest("600519", _bars(closes))
    # bars 字段是 K 线数量，equity_curve 每个交易日一个点
    assert res["bars"] == len(closes)
    assert len(res["equity_curve"]) == len(closes)


def test_too_few_bars_returns_empty_result() -> None:
    res = run_ma20_backtest("600519", _bars([10.0] * 5))
    assert res["signals"] == 0
    assert res["trades"] == []


def test_limit_up_bar_cannot_be_bought() -> None:
    # 第 26 天直接涨停跳空：信号日收盘 12.0 相对前收 10.0 是 +20%，属于不可买
    res = run_ma20_backtest("600519", _bars([10.0] * 25 + [12.0]))
    assert res["signals"] == 1
    # 涨停日不应产生成交
    assert all(t.get("entry_date") != "2026-01-26" for t in res["trades"])
