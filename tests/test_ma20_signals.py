"""MA20 信号：只在“昨日在线下、今日收上线上”这一天产生买入信号。"""
from __future__ import annotations

from app.backtest.ma20 import build_ma20_signals


def _series(closes: list[float], start_day: int = 1) -> list[dict]:
    return [
        {"date": f"2026-01-{d:02d}", "close": c, "open": c, "high": c, "low": c, "volume": 1000}
        for d, c in enumerate(closes, start=start_day)
    ]


def test_empty_input_returns_no_signals() -> None:
    assert build_ma20_signals([]) == []


def test_fewer_than_21_bars_returns_no_signals() -> None:
    assert build_ma20_signals(_series([10.0] * 20)) == []


def test_flat_series_has_no_cross() -> None:
    assert build_ma20_signals(_series([10.0] * 30)) == []


def test_cross_above_ma20_emits_one_signal() -> None:
    # 先 25 天横盘，再拉一根大阳线站上均线
    closes = [10.0] * 25 + [12.0]
    signals = build_ma20_signals(_series(closes))
    assert signals == ["2026-01-26"]


def test_close_below_ma20_does_not_emit() -> None:
    closes = [10.0] * 25 + [9.0]
    assert build_ma20_signals(_series(closes)) == []


def test_signals_are_date_only() -> None:
    closes = [10.0] * 25 + [12.0]
    records = [dict(r, date=r["date"] + "T15:00:00") for r in _series(closes)]
    assert build_ma20_signals(records) == ["2026-01-26"]


def test_non_numeric_close_is_dropped() -> None:
    closes = [10.0] * 25 + [12.0]
    records = _series(closes)
    records.append({"date": "2026-02-01", "close": "N/A", "open": 1, "high": 1, "low": 1, "volume": 1})
    assert build_ma20_signals(records) == ["2026-01-26"]
