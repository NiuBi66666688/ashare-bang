"""K 线预处理：涨跌停、停牌、缺字段的补齐口径。"""
from __future__ import annotations

from app.backtest.ma20 import prepare_bars


def _bar(date: str, close: float, volume: float = 1000.0, **kw) -> dict:
    row = {"date": date, "close": close, "open": close, "high": close, "low": close, "volume": volume}
    row.update(kw)
    return row


def test_first_bar_uses_itself_as_pre_close() -> None:
    bars = prepare_bars("600519", [_bar("2026-01-05", 10.0)])
    assert bars[0]["pre_close"] == 10.0
    assert bars[0]["limit_up"] is False
    assert bars[0]["limit_down"] is False


def test_main_board_limit_up_at_9_7_percent() -> None:
    bars = prepare_bars("600519", [_bar("2026-01-05", 10.0), _bar("2026-01-06", 10.97)])
    assert bars[1]["limit_up"] is True
    assert bars[1]["limit_down"] is False


def test_main_board_9_percent_is_not_limit_up() -> None:
    bars = prepare_bars("600519", [_bar("2026-01-05", 10.0), _bar("2026-01-06", 10.9)])
    assert bars[1]["limit_up"] is False


def test_chinext_15_percent_is_not_limit_up_but_19_5_is() -> None:
    bars = prepare_bars("300750", [_bar("2026-01-05", 100.0), _bar("2026-01-06", 115.0)])
    assert bars[1]["limit_up"] is False
    bars = prepare_bars("300750", [_bar("2026-01-05", 100.0), _bar("2026-01-06", 119.5)])
    assert bars[1]["limit_up"] is True


def test_limit_down_detected() -> None:
    bars = prepare_bars("600519", [_bar("2026-01-05", 10.0), _bar("2026-01-06", 9.03)])
    assert bars[1]["limit_down"] is True
    assert bars[1]["limit_up"] is False


def test_zero_volume_marks_suspended() -> None:
    bars = prepare_bars("600519", [_bar("2026-01-05", 10.0, volume=0)])
    assert bars[0]["suspended"] is True


def test_missing_ohlc_falls_back_to_close() -> None:
    bars = prepare_bars("600519", [{"date": "2026-01-05T00:00:00", "close": 12.5}])
    assert bars[0]["open"] == 12.5
    assert bars[0]["high"] == 12.5
    assert bars[0]["low"] == 12.5
    assert bars[0]["suspended"] is True  # volume 缺省为 0


def test_date_is_truncated_to_day() -> None:
    bars = prepare_bars("600519", [_bar("2026-01-05T15:00:00", 10.0)])
    assert bars[0]["date"] == "2026-01-05"
